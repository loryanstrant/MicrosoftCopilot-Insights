"""Deterministic analysis: schedules, timing and wastage.

Runs after every collection and audit enrichment and recomputes everything
from scratch over the whole history, so conclusions are retroactive: a
schedule's first run is labelled "scheduled" as soon as its second run is
collected, and changing working hours or exclusions re-labels every task.

No model is involved. Every conclusion carries the evidence it was drawn from,
so a person can check it.

What Copilot replied is not stored (``docs/specs/prompts-only-retention.md``),
and three of the conclusions this module used to draw were drawn from it: how
long a task worked, how long it waited, and whether a run found nothing. Those
are written NULL — *not available* — and never 0 or ``False``, because a
scheduled run recorded as "did not find nothing" is a success nobody measured.
The finding that rested entirely on them, "Scheduled runs that find nothing",
is no longer published at all.
"""
from __future__ import annotations

import asyncio
import difflib
import hashlib
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import and_, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.diagnostics import safe_error
from shared.models import (
    COWORK_ONLY,
    AppConfig,
    AuditRecord,
    Finding,
    Message,
    Schedule,
    Conversation,
    ConversationApproval,
    ConversationAudit,
    ConversationInsight,
)
from shared.tools import approval_label
from shared.upsert import bulk_upsert

_lock = asyncio.Lock()

# Two briefs this similar from one person are versions of one schedule.
VERSION_SIMILARITY = 0.9
# A schedule with no run for this many intervals (min one day) has stopped.
STOPPED_AFTER_INTERVALS = 3
# Wastage thresholds — the evidence that makes something worth flagging. There
# is no empty-run threshold any more: whether a run found anything was read from
# Copilot's answer, which is not stored.
OFF_HOURS_RATE = 0.25
OFF_HOURS_MIN_RUNS = 5
OVER_FREQUENT_HOURS = 2.0
FATIGUE_PER_PERSON = 5
FATIGUE_PER_TASK = 10
STALLED_AFTER = timedelta(hours=24)
NEVER_RAN_AFTER = timedelta(days=3)


@dataclass
class Rules:
    """How the organisation works, from Settings."""

    tz: ZoneInfo = field(default_factory=lambda: ZoneInfo("UTC"))
    # Hours past midnight, half hours allowed: 8.5 is 08:30 (see
    # :func:`is_off_hours`). Whole hours still behave exactly as they did.
    work_start: float = 8
    work_end: float = 18
    work_days: frozenset[int] = frozenset({0, 1, 2, 3, 4})
    # There is no waiting threshold here any more. It separated a task's working
    # time from its waiting time using the gaps between messages, and most of
    # those messages were Cowork's own progress replies, which are not stored.
    # ``app_config.waiting_threshold_minutes`` is still accepted and still
    # stored, so nothing a tenant has saved is lost, but no derivation reads it.
    exclusions: tuple[str, ...] = ()

    @classmethod
    def from_config(cls, cfg: AppConfig | None) -> "Rules":
        if cfg is None:
            return cls()
        try:
            tz = ZoneInfo(cfg.time_zone or "UTC")
        except (ZoneInfoNotFoundError, ValueError):
            tz = ZoneInfo("UTC")
        days = cfg.work_days if cfg.work_days else [0, 1, 2, 3, 4]
        return cls(
            tz=tz,
            work_start=float(cfg.work_start_hour) if cfg.work_start_hour is not None else 8.0,
            work_end=float(cfg.work_end_hour) if cfg.work_end_hour is not None else 18.0,
            work_days=frozenset(int(d) for d in days),
            exclusions=tuple(
                p.strip().lower() for p in (cfg.exclusion_phrases or []) if p and p.strip()
            ),
        )


# --- text -------------------------------------------------------------------
_WS = re.compile(r"\s+")


def normalise(text: str | None) -> str:
    return _WS.sub(" ", (text or "").strip().lower())


def fingerprint(text: str | None) -> str | None:
    n = normalise(text)
    return hashlib.sha1(n.encode()).hexdigest()[:16] if n else None


def similarity(a: str | None, b: str | None) -> float:
    return difflib.SequenceMatcher(None, normalise(a)[:3000], normalise(b)[:3000]).ratio()


# There were two functions here, and both read Copilot's wording:
#
# ``says_nothing_found`` decided from the final answer that a run had found
# nothing to act on, and ``split_time`` split a task's elapsed time into working
# and waiting from the gaps between messages — gaps that were mostly between
# Cowork's own two-minute progress replies. Neither has an input any more. They
# are deleted rather than left returning a default, because a default here is
# exactly the fabricated zero and fabricated success the retention decision
# ruled out (``docs/specs/prompts-only-retention.md``).


# --- time -------------------------------------------------------------------
def is_off_hours(local: datetime, rules: Rules) -> bool:
    if local.weekday() not in rules.work_days:
        return True
    # Minutes count, because the working day can start at half eight. Comparing
    # ``local.hour`` alone silently rounded a start of 8.5 down to 8, which put
    # the whole half hour from 08:00 on the wrong side of the line.
    hour = local.hour + local.minute / 60
    return not (rules.work_start <= hour < rules.work_end)


@dataclass
class Cadence:
    kind: str  # hourly | every_n_hours | daily | weekdays | weekly | irregular
    label: str
    interval_hours: float | None
    typical_time: str | None
    regular: bool


_DAYS = ["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"]


def _spread_minutes(minutes: list[int], modulo: int) -> int:
    """Largest distance from the median, on a clock that wraps at ``modulo``."""
    if not minutes:
        return 0
    med = statistics.median(minutes)
    return int(max(min(abs(m - med), modulo - abs(m - med)) for m in minutes))


def _consistent(minutes: list[int], modulo: int, tolerance: int) -> bool:
    """Times of day (or minutes past the hour) cluster within ``tolerance``.

    One clean one-hour step part-way through also counts: that is a daylight
    saving change seen from a zone that doesn't observe it.

    The step is looked for anywhere, including straight after the first run and
    straight before the last. Requiring two runs on each side meant a schedule
    whose kept history happened to begin one run before the clocks changed was
    read as irregular — true of a real weekly schedule for one week of every
    year, and of the demo's Monday schedule on the days its window starts
    there. Four runs are still needed before a step is entertained at all, so a
    one-off late start cannot buy a schedule its regularity.
    """
    if _spread_minutes(minutes, modulo) <= tolerance:
        return True
    if modulo != 1440 or len(minutes) < 4:
        return False
    for cut in range(1, len(minutes)):
        before, after = minutes[:cut], minutes[cut:]
        if (
            _spread_minutes(before, modulo) <= tolerance
            and _spread_minutes(after, modulo) <= tolerance
        ):
            step = abs(statistics.median(after) - statistics.median(before)) % 1440
            if abs(min(step, 1440 - step) - 60) <= 10:
                return True
    return False


def cadence(times: list[datetime], tz: ZoneInfo) -> Cadence:
    """Recognise how often, and when, a repeated brief runs.

    Consistency is checked in local time *and* in UTC and the better one is
    used: a schedule set "at 02:00 UTC" moves by an hour locally when daylight
    saving changes, and one set "at 4:30pm" moves by an hour in UTC.
    """
    utc = sorted(t.astimezone(timezone.utc) for t in times)
    local = [t.astimezone(tz) for t in utc]
    if len(utc) < 2:
        return Cadence("irregular", "Ran once", None, None, False)
    gaps = [(b - a).total_seconds() / 3600 for a, b in zip(utc, utc[1:])]
    med = statistics.median(gaps)

    if 0.75 <= med <= 1.5:
        kind = "hourly"
    elif 1.5 < med < 20:
        kind = "every_n_hours"
    elif 20 <= med <= 28:
        kind = "daily"
    elif 6 * 24 <= med <= 8 * 24:
        kind = "weekly"
    else:
        kind = "irregular"

    # Five-days-a-week schedules: daily gaps with the odd ~72h weekend gap. Read
    # from the gaps rather than the calendar, because "weekdays at 9am Sydney"
    # falls on Sunday to Thursday in UTC — the days depend on the time zone.
    five_day = (
        kind == "daily" and len(utc) >= 3
        and any(66 <= g <= 78 for g in gaps)
        and all(abs(g - 24) <= 6 or 66 <= g <= 78 for g in gaps)
    )
    if kind == "daily" and ({t.weekday() for t in local} <= {0, 1, 2, 3, 4} and len(utc) >= 3 or five_day):
        kind = "weekdays"
    weekday_label = "Weekdays" if {t.weekday() for t in local} <= {0, 1, 2, 3, 4} else "5 days a week"

    if kind == "irregular":
        regular = False
    else:
        # Weekend gaps (about 72h) are expected for weekday schedules.
        def fits(g: float) -> bool:
            if abs(g - med) <= 0.25 * med:
                return True
            return kind == "weekdays" and 66 <= g <= 78
        regular = sum(fits(g) for g in gaps) / len(gaps) >= 0.6

    if kind in ("hourly", "every_n_hours"):
        spread = min(
            _spread_minutes([t.minute for t in utc], 60),
            _spread_minutes([t.minute for t in local], 60),
        )
        consistent = spread <= 15
        typical = f":{int(statistics.median([t.minute for t in local])):02d}"
    else:
        local_m = [t.hour * 60 + t.minute for t in local]
        utc_m = [t.hour * 60 + t.minute for t in utc]
        spread_local = _spread_minutes(local_m, 1440)
        spread_utc = _spread_minutes(utc_m, 1440)
        consistent = _consistent(local_m, 1440, 30) or _consistent(utc_m, 1440, 30)
        use = local_m if spread_local <= spread_utc else utc_m
        m = int(statistics.median(use))
        typical = f"{m // 60:02d}:{m % 60:02d}" + ("" if spread_local <= spread_utc else " UTC")

    regular = regular and consistent
    if kind == "hourly":
        label = "Every hour"
    elif kind == "every_n_hours":
        label = f"Every {round(med)} hours"
    elif kind == "daily":
        label = f"Daily at {typical}"
    elif kind == "weekdays":
        label = f"{weekday_label} at {typical}"
    elif kind == "weekly":
        day = Counter(t.weekday() for t in local).most_common(1)[0][0]
        label = f"{_DAYS[day]} at {typical}"
    else:
        label = "Irregular"
    if not regular and kind != "irregular":
        label = f"Roughly {label[0].lower()}{label[1:]}"
    return Cadence(kind, label, round(med, 2), typical, regular)


# Times mentioned when a schedule is set up: "at 7:30am", "4:30pm", "02:00 UTC".
_TIME = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b|\b(\d{1,2}):(\d{2})\b", re.IGNORECASE)


def mentioned_times(text: str | None) -> list[int]:
    """Minutes past midnight for every clock time written in ``text``."""
    out: list[int] = []
    for m in _TIME.finditer(text or ""):
        if m.group(3):
            h, mins = int(m.group(1)) % 12, int(m.group(2) or 0)
            if m.group(3).lower() == "pm":
                h += 12
        else:
            h, mins = int(m.group(4)), int(m.group(5))
        if 0 <= h < 24 and 0 <= mins < 60:
            out.append(h * 60 + mins)
    return out


def _sid(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


# --- the whole-history pass ------------------------------------------------------
@dataclass
class _Audit:
    """The four audit figures the rules below read, without the rest of the row.

    :class:`ConversationAudit` has fourteen columns and only these four are ever
    looked at here, so loading the mapped entity held the model-name list and
    the timestamps for every Cowork conversation alive for nothing. How much
    that was on the 25,000-person run is not measured separately — the
    message-table read dominated it — so this is hygiene with a test behind it
    rather than a quantified saving.
    """

    tool_calls: int = 0
    files_created: int = 0
    approvals_requested: int = 0
    set_up_schedule: bool = False


@dataclass
class _T:
    conversation_id: str
    user_id: str
    started: datetime | None
    #: The last thing that is *evidence* this conversation moved: the later of
    #: its last stored prompt and its last audit record. Not the conversation
    #: row's ``last_activity_at``, which counts every message — so before the
    #: cleanup has run it can still be the timestamp of a reply.
    last: datetime | None
    prompts: int
    first_prompt: str | None
    prompt_texts: list[str] = field(default_factory=list)
    audit: _Audit | None = None


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def _load(session: AsyncSession) -> dict[str, _T]:
    # Cowork tasks only, deliberately. Every rule below is written about Cowork:
    # a schedule is recognised from repeated briefs and their timestamps, and
    # wastage is counted from approvals and tool calls. (It used to read a
    # working step off an empty response as well; no reply is stored, so that
    # rule is gone — ``docs/specs/prompts-only-retention.md``.) A Word or
    # Outlook conversation has none of that, so letting them in would invent
    # findings about them. Widening the analysis per app is phase 7
    # (docs/parity.md), not a side-effect of widening collection. One shared
    # clause, ``COWORK_ONLY``, so a grep finds every reader at once.
    #
    # All four queries here carry that clause *in SQL*, and the two largest are
    # streamed: the one over ``messages`` below, whose result grows with the
    # message count, and the one over ``conversation_audit`` after it, which has
    # a row per conversation of every Copilot app. The other two are per-Cowork
    # conversation and small. This function used to read the whole ``messages`` table with
    # no ``WHERE`` and materialise it, then throw away the 97% that is not Cowork
    # one line later — which is where the 2.3 GB in issue #94 came from, and why
    # memory tracked how much history had been collected rather than how many
    # people there are. Three rules follow from that and all three matter:
    # filter in the database and not in Python, select the columns that are read
    # and not the mapped entity, and stream a result set whose size follows the
    # message count. Keep the queries in this order: on SQLite a streaming result
    # may not overlap another statement on the same session, so each one is
    # finished before the next begins.
    first = (
        select(Message.conversation_id, Message.text)
        .join(Conversation, and_(Conversation.conversation_id == Message.conversation_id, Conversation.first_prompt_id == Message.message_id))
        .where(COWORK_ONLY)
    )
    first_text = dict((await session.execute(first)).all())
    tasks: dict[str, _T] = {}
    conversations = await session.execute(
        select(
            Conversation.conversation_id,
            Conversation.user_id,
            Conversation.started_at,
            Conversation.prompt_count,
        ).where(COWORK_ONLY)
    )
    for conversation_id, user_id, started_at, prompt_count in conversations.all():
        tasks[conversation_id] = _T(
            conversation_id=conversation_id,
            user_id=user_id,
            started=_aware(started_at),
            last=None,
            prompts=prompt_count,
            first_prompt=first_text.get(conversation_id),
        )
    rows = await session.stream(
        select(Message.conversation_id, Message.kind, Message.created_at, Message.text)
        .join(Conversation, Conversation.conversation_id == Message.conversation_id)
        .where(COWORK_ONLY)
        .order_by(Message.conversation_id, Message.created_at, Message.message_id)
    )
    async for conversation_id, kind, created, text in rows:
        t = tasks.get(conversation_id)
        if t is None:
            continue
        # ``kind`` is still read, and a row that is not a prompt is still
        # skipped, because between the migration and the cleanup a deployed
        # database still holds reply rows. Counting one as activity would mean a
        # task that stalled last March looked like it moved when Cowork last
        # posted a progress message.
        if kind != "prompt":
            continue
        if text:
            t.prompt_texts.append(text)
        when = _aware(created)
        if when and (t.last is None or when > t.last):
            t.last = when
    # The other half of "has anything happened since": an audit record is
    # metadata, not wording, so it is retained and it is honest evidence that
    # the conversation was still doing something after its last prompt.
    audit_times = await session.execute(
        select(AuditRecord.conversation_id, func.max(AuditRecord.created_at))
        .join(Conversation, Conversation.conversation_id == AuditRecord.conversation_id)
        .where(COWORK_ONLY)
        .group_by(AuditRecord.conversation_id)
    )
    for conversation_id, seen in audit_times.all():
        t = tasks.get(conversation_id)
        when = _aware(seen)
        if t is not None and when and (t.last is None or when > t.last):
            t.last = when
    audits = await session.stream(
        select(
            ConversationAudit.conversation_id,
            ConversationAudit.tool_calls,
            ConversationAudit.files_created,
            ConversationAudit.approvals_requested,
            ConversationAudit.set_up_schedule,
        )
        .join(Conversation, Conversation.conversation_id == ConversationAudit.conversation_id)
        .where(COWORK_ONLY)
    )
    async for conversation_id, tool_calls, files_created, approvals, set_up in audits:
        t = tasks.get(conversation_id)
        if t is None:
            continue
        t.audit = _Audit(
            tool_calls=tool_calls or 0,
            files_created=files_created or 0,
            approvals_requested=approvals or 0,
            set_up_schedule=bool(set_up),
        )
    return tasks


def analyse(
    tasks: dict[str, _T],
    approvals: list[ConversationApproval],
    rules: Rules,
    now: datetime,
) -> tuple[list[dict], list[dict], list[dict]]:
    """Pure core of :func:`derive_all` → (insights, schedules, findings)."""
    insights: dict[str, dict[str, Any]] = {}
    pending = Counter()
    for a in approvals:
        outcomes = a.granted_once + a.granted_always + a.denied + a.preempted + a.reused_grant
        if a.requested > outcomes:
            pending[a.conversation_id] += a.requested - outcomes

    for t in tasks.values():
        local = t.started.astimezone(rules.tz) if t.started else None
        stalled = bool(pending.get(t.conversation_id)) and t.last is not None and now - t.last > STALLED_AFTER
        excluded = any(p in normalise(t.first_prompt) for p in rules.exclusions)
        insights[t.conversation_id] = {
            "conversation_id": t.conversation_id,
            "kind": "typed",
            "schedule_id": None,
            "fingerprint": fingerprint(t.first_prompt),
            # Five values that were measured from Copilot's replies, written
            # NULL rather than 0 or False. ``waited_for_approval`` is NULL even
            # where an approval was requested: the audit log says it was asked
            # for, and nothing retained says how long anybody waited.
            "active_seconds": None,
            "waiting_seconds": None,
            "longest_wait_seconds": None,
            "waited_for_approval": None,
            "empty_result": None,
            "off_hours": bool(local and is_off_hours(local, rules)),
            "stalled_on_approval": stalled,
            "excluded": excluded,
            "local_started_at": local.strftime("%Y-%m-%d %H:%M") if local else None,
        }

    # Setup tasks: the audit log shows the schedule tool or its approval.
    setups = [t for t in tasks.values() if t.audit and t.audit.set_up_schedule]
    for s in setups:
        insights[s.conversation_id]["kind"] = "schedule_setup"

    # Group each person's tasks by their exact opening prompt.
    groups: dict[tuple[str, str], list[_T]] = defaultdict(list)
    for t in tasks.values():
        fp = insights[t.conversation_id]["fingerprint"]
        if fp and t.started and insights[t.conversation_id]["kind"] != "schedule_setup":
            groups[(t.user_id, fp)].append(t)
    repeated = {k: sorted(v, key=lambda t: t.started) for k, v in groups.items() if len(v) >= 2}

    # Merge near-identical briefs from one person: an edited schedule.
    by_user: dict[str, list[tuple[str, list[_T]]]] = defaultdict(list)
    for (user, fp), members in repeated.items():
        by_user[user].append((fp, members))
    chains: list[tuple[str, list[str], list[_T]]] = []
    for user, items in by_user.items():
        items.sort(key=lambda it: it[1][0].started)
        merged: list[tuple[list[str], list[_T]]] = []
        for fp, members in items:
            for chain in merged:
                if similarity(chain[1][-1].first_prompt, members[0].first_prompt) >= VERSION_SIMILARITY:
                    chain[0].append(fp)
                    chain[1].extend(members)
                    break
            else:
                merged.append(([fp], list(members)))
        chains.extend((user, fps, sorted(ms, key=lambda t: t.started)) for fps, ms in merged)

    schedules: list[dict[str, Any]] = []
    used_setups: set[str] = set()
    for user, fps, members in chains:
        cad = cadence([m.started for m in members], rules.tz)
        kind = "scheduled" if cad.regular else "repeated"
        sid = _sid(user, fps[0])
        first, last = members[0].started, members[-1].started
        setup = next(
            (
                s for s in sorted(setups, key=lambda s: s.started, reverse=True)
                if s.user_id == user and s.conversation_id not in used_setups
                and s.started <= first and first - s.started <= timedelta(days=8)
            ),
            None,
        )
        if setup and kind == "scheduled":
            used_setups.add(setup.conversation_id)
        interval = timedelta(hours=cad.interval_hours or 24)
        active_now = now - last <= max(interval * STOPPED_AFTER_INTERVALS, timedelta(days=1))
        ins = [insights[m.conversation_id] for m in members]
        for i in ins:
            i["kind"] = kind
            i["schedule_id"] = sid
        schedules.append({
            "schedule_id": sid,
            "user_id": user,
            "kind": kind,
            "brief": members[-1].first_prompt,
            "fingerprints": fps,
            "versions": len(fps),
            "cadence": cad.kind,
            "cadence_label": cad.label,
            "interval_hours": cad.interval_hours,
            "typical_time": cad.typical_time,
            "runs": len(members),
            "first_run": first,
            "last_run": last,
            "active": active_now,
            "setup_conversation_id": setup.conversation_id if setup and kind == "scheduled" else None,
            # Sums of two values that are not available per run, so they are not
            # available per schedule either. Summing NULLs as zero would report
            # that a schedule has never had an empty run and never worked for a
            # second, which are both claims about evidence that is gone.
            "empty_runs": None,
            "off_hours_runs": sum(i["off_hours"] for i in ins),
            "stalled_runs": sum(i["stalled_on_approval"] for i in ins),
            "tool_calls": sum((m.audit.tool_calls if m.audit else 0) for m in members),
            "active_seconds": None,
            "excluded": all(i["excluded"] for i in ins),
            "suggestion": None,
        })

    # A schedule that has run only once can't be recognised by repetition. If
    # someone set one up and their next one-prompt task started at the time
    # they asked for, it is very likely that first run.
    for s in setups:
        if s.conversation_id in used_setups:
            continue
        times = set()
        for text in s.prompt_texts:
            times.update(mentioned_times(text))
        if not times:
            continue
        for t in sorted(tasks.values(), key=lambda t: t.started or now):
            i = insights[t.conversation_id]
            if (
                t.user_id == s.user_id and t.started and t.started > s.started
                and t.started - s.started <= timedelta(days=8)
                and t.prompts == 1 and i["kind"] == "typed"
            ):
                local = t.started.astimezone(rules.tz)
                utc = t.started.astimezone(timezone.utc)
                mins = {local.hour * 60 + local.minute, utc.hour * 60 + utc.minute}
                if any(abs(m - want) <= 15 for m in mins for want in times):
                    i["kind"] = "likely_scheduled"
                    used_setups.add(s.conversation_id)
                    break

    findings = _findings(schedules, insights, tasks, approvals, now)

    # A schedule was set up but no run has ever been seen.
    never: dict[str, list[_T]] = defaultdict(list)
    for s in setups:
        if s.conversation_id not in used_setups and not insights[s.conversation_id]["excluded"] and now - s.started > NEVER_RAN_AFTER:
            never[s.user_id].append(s)
    for user, ss in never.items():
        pending_setup = sum(1 for s in ss if insights[s.conversation_id]["stalled_on_approval"])
        detail = (
            f"{len(ss)} schedule{'s' if len(ss) != 1 else ''} set up "
            f"{'have' if len(ss) != 1 else 'has'} no runs since."
        )
        if pending_setup:
            detail += f" {pending_setup} stopped at an unanswered approval."
        findings.append({
            "finding_id": _sid("never_ran", user),
            "kind": "never_ran", "severity": "low", "user_id": user, "schedule_id": None,
            "conversation_id": ss[0].conversation_id, "title": "Schedules that never ran", "detail": detail,
            "suggestion": "Check the schedule exists in Cowork and its approval was given; "
                          "remove it if it is no longer wanted.",
            "weight": len(ss), "evidence": {"setup_tasks": [s.conversation_id for s in ss]},
        })
    # The strongest finding about a schedule supplies its suggestion.
    rank = {"over_frequent": 0, "off_hours": 1}
    by_sched: dict[str, dict] = {}
    for f in findings:
        sid = f["schedule_id"]
        if sid and f["kind"] in rank and (sid not in by_sched or rank[f["kind"]] < rank[by_sched[sid]["kind"]]):
            by_sched[sid] = f
    for s in schedules:
        f = by_sched.get(s["schedule_id"])
        s["suggestion"] = f["suggestion"] if f else None
    return list(insights.values()), schedules, findings


def _pct(n: int, d: int) -> str:
    return f"{round(100 * n / d)}%" if d else "0%"


def _findings(
    schedules: list[dict], insights: dict[str, dict], tasks: dict[str, _T],
    approvals: list[ConversationApproval], now: datetime,
) -> list[dict]:
    out: list[dict] = []

    def add(kind, severity, *, user=None, schedule=None, task=None, key="", title, detail,
            suggestion, weight, evidence):
        out.append({
            "finding_id": _sid(kind, user or "", schedule or "", task or "", key),
            "kind": kind, "severity": severity, "user_id": user, "schedule_id": schedule,
            "conversation_id": task, "title": title, "detail": detail, "suggestion": suggestion,
            "weight": int(weight), "evidence": evidence,
        })

    for s in schedules:
        if s["excluded"] or s["kind"] != "scheduled":
            continue
        runs, off = s["runs"], s["off_hours_runs"]
        frequent = (s["interval_hours"] or 99) <= OVER_FREQUENT_HOURS
        # "Scheduled runs that find nothing" was published here. It counted the
        # runs whose final answer said nothing was found, so with the replies
        # gone there is nothing to count — and a count of zero would say every
        # run found something. It is not published, not recomputed as zero, and
        # the rows it already wrote are removed by the cleanup
        # (``docs/specs/prompts-only-retention.md``). A schedule that runs far
        # too often is still visible below, from its cadence alone.
        if frequent and runs >= 24:
            add(
                "over_frequent", "medium", user=s["user_id"], schedule=s["schedule_id"],
                title="A very frequent schedule",
                detail=f"{s['cadence_label']} — {runs} runs so far.",
                suggestion="Check whether anything changes that often; a daily or "
                           "working-hours schedule usually serves the same need.",
                weight=runs, evidence={"runs": runs, "cadence": s["cadence_label"]},
            )
        if runs >= OFF_HOURS_MIN_RUNS and off / runs >= OFF_HOURS_RATE:
            add(
                "off_hours", "medium" if off >= 20 else "low",
                user=s["user_id"], schedule=s["schedule_id"],
                title="Runs outside working hours",
                detail=f"{off} of {runs} runs ({_pct(off, runs)}) were outside working hours "
                       "or on non-working days.",
                suggestion="Limit the schedule to working hours and days, unless someone "
                           "needs the result overnight.",
                weight=off, evidence={"runs": runs, "off_hours_runs": off},
            )

    # Approval fatigue: the same action allowed one at a time, again and again.
    # One finding per person and action, citing the worst task, so a habit
    # repeated across many tasks reads as one thing to fix, not many.
    owner = {t.conversation_id: t.user_id for t in tasks.values()}
    per_person: dict[tuple[str, str], dict[str, Any]] = {}
    for a in approvals:
        if insights.get(a.conversation_id, {}).get("excluded"):
            continue
        user = owner.get(a.conversation_id)
        if user is None:
            continue
        c = per_person.setdefault(
            (user, a.action), {"once": 0, "always": 0, "tasks": 0, "worst": 0, "worst_task": None}
        )
        c["once"] += a.granted_once
        c["always"] += a.granted_always
        c["tasks"] += 1 if a.granted_once else 0
        if a.granted_once > c["worst"]:
            c["worst"], c["worst_task"] = a.granted_once, a.conversation_id
    for (user, action), c in per_person.items():
        heavy_task = c["worst"] >= FATIGUE_PER_TASK
        habit = c["once"] >= FATIGUE_PER_PERSON and c["always"] == 0 and c["tasks"] >= 2
        if not (heavy_task or habit):
            continue
        label = approval_label(action)
        if c["tasks"] <= 1:
            detail = (
                f"\u201c{label}\u201d was allowed one at a time {c['worst']} times in a single task."
            )
        else:
            detail = (
                f"\u201c{label}\u201d was allowed one at a time {c['once']} times across "
                f"{c['tasks']} tasks"
                + (f" — {c['worst']} in one of them." if heavy_task else ".")
            )
        if c["always"]:
            detail += f" \u201cAlways allow\u201d was chosen {c['always']} time{'s' if c['always'] != 1 else ''}."
        add(
            "approval_fatigue", "high" if heavy_task else "medium",
            user=user, task=c["worst_task"], key=action,
            title="The same approval, clicked through again and again",
            detail=detail,
            suggestion="Choose \u201cAlways allow\u201d for this action when Cowork asks, or "
                       "ask for it to be allowed for routine use.",
            weight=c["once"],
            evidence={"action": action, "granted_once": c["once"], "granted_always": c["always"],
                      "tasks": c["tasks"], "worst_task": c["worst_task"], "worst": c["worst"]},
        )

    # Tasks that stopped at an unanswered approval, per person.
    stalled: dict[str, list[str]] = defaultdict(list)
    for tid, i in insights.items():
        if i["stalled_on_approval"] and not i["excluded"]:
            stalled[owner[tid]].append(tid)
    for user, ids in stalled.items():
        add(
            "stalled", "low", user=user,
            title="Tasks left waiting for an approval",
            detail=f"{len(ids)} task{'s' if len(ids) != 1 else ''} asked for an approval "
                   "that was never answered, so the work stopped there.",
            suggestion="Approve or cancel pending requests — or, for schedules, allow the "
                       "action ahead of time so runs don't stall.",
            weight=len(ids), evidence={"tasks": ids[:20]},
        )

    # Two active schedules from one person doing nearly the same thing.
    live = [s for s in schedules if s["kind"] == "scheduled" and s["active"] and not s["excluded"]]
    for i, a in enumerate(live):
        for b in live[i + 1:]:
            if a["user_id"] == b["user_id"] and similarity(a["brief"], b["brief"]) >= 0.75:
                add(
                    "duplicate", "medium", user=a["user_id"], schedule=a["schedule_id"],
                    title="Two schedules doing nearly the same thing",
                    detail=f"{a['cadence_label']} and {b['cadence_label']} have briefs that "
                           "are almost identical.",
                    suggestion="Keep one of them.", weight=min(a["runs"], b["runs"]),
                    evidence={"other_schedule": b["schedule_id"]},
                )
    return out


async def derive_all(session: AsyncSession, *, now: datetime | None = None) -> dict[str, int]:
    """Recompute every task's insight, every schedule and every finding."""
    now = now or datetime.now(timezone.utc)
    async with _lock:
        cfg = await session.get(AppConfig, 1)
        rules = Rules.from_config(cfg)
        tasks = await _load(session)
        # Cowork only, for the same reason every query in ``_load`` is: an
        # approval on a Word conversation is dropped by ``_findings`` anyway,
        # because ``owner`` is built from ``tasks``. Dropping it in SQL instead
        # of in Python is the same answer without the rows.
        approvals = list((await session.execute(
            select(ConversationApproval)
            .join(Conversation, Conversation.conversation_id == ConversationApproval.conversation_id)
            .where(COWORK_ONLY)
        )).scalars())
        insights, schedules, findings = analyse(tasks, approvals, rules, now)

        for model in (ConversationInsight, Schedule, Finding):
            await session.execute(delete(model))
        await bulk_upsert(session, ConversationInsight, insights, index_elements=["conversation_id"], update_keys=[])
        await bulk_upsert(session, Schedule, schedules, index_elements=["schedule_id"], update_keys=[])
        await bulk_upsert(session, Finding, findings, index_elements=["finding_id"], update_keys=[])
        await session.commit()
        return {
            "tasks": len(insights),
            "schedules": sum(1 for s in schedules if s["kind"] == "scheduled"),
            "repeated": sum(1 for s in schedules if s["kind"] == "repeated"),
            "findings": len(findings),
        }


async def derive_quietly(session_factory, *, logger=None) -> dict[str, int] | None:
    """Run :func:`derive_all` in its own session; never let it fail a caller."""
    try:
        async with session_factory() as session:
            return await derive_all(session)
    except Exception as exc:  # noqa: BLE001 - analysis must never undo a collection
        if logger:
            logger.error("Schedule and wastage analysis failed: %s", safe_error(exc))
        return None


__all__ = [
    "Cadence", "Rules", "analyse", "cadence", "derive_all", "derive_quietly",
    "fingerprint", "is_off_hours", "mentioned_times", "normalise", "similarity",
]

