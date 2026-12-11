"""What each Cowork task cost, from Microsoft's own billing sessions.

Microsoft bills Copilot Credits in *sessions*: a start, an end, a person and a
quantity. This product shows *tasks*. The two are not the same thing and there
is no key joining them, so a day's credits are **shared equally** across that
person's tasks for the day, and every figure says so: an estimate, never a
measurement.

**Why not matched by time any more.** Matching a billing session to the one task
it overlapped needs to know when the task finished running, and this product no
longer knows. It kept Copilot's replies once, and a task's end was the last of
them (``docs/specs/prompts-only-retention.md``). What is left is the last thing
the *person* typed, which is not when the work finished: a task that ran for
twenty minutes after the final prompt now looks twenty minutes shorter than it
was. A pairing computed from that window would be labelled ``matched_by_time``
and shown as what Microsoft billed for that task — a measurement made from an
interval nobody measured. So no row is matched, and none claims to be.

The same reasoning retires the old weighting. The day's credits used to be
shared in proportion to how long each task worked, which was read from the same
replies; sharing them equally says plainly that nothing is known about the
relative size of the tasks, where a weight derived from prompt timings would
dress that ignorance up as proportion.

What this costs us, written down rather than glossed over: a task that really
did have exactly one billing session to itself used to carry a measured figure
and now carries an estimate. Restoring it needs a task end measured from
something this product does keep — the Purview audit record of what Cowork did
has timestamps — and that is a decision with its own evidence to assemble, not
something to assume here.

``sourceSessionId`` on the billing session is **never joined to anything**
(``docs/specs/phase-8-cost-and-value.md`` -> 8c.3): it was measured against
every candidate identifier this product holds and matched none of them, so a
join on it would be a guess wearing a key's clothes. It is stored, and read by
nobody.

Written to ``conversation_credits``, which has exactly one writer: this module.
Microsoft's own billing figures are never altered by any of this — the sessions,
their quantities and the totals are what Microsoft sent, and a day's credits
that no task can carry are reported as exactly that rather than spread over the
tasks that happen to exist.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Iterable, Sequence

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.diagnostics import safe_error
from shared.models import (
    COWORK_ONLY,
    Conversation,
    ConversationCredit,
    CreditSession,
    JobRun,
)
from shared.upsert import bulk_upsert
from worker.ingest import SessionFactory

logger = logging.getLogger(__name__)

#: The only basis this module writes. The day's credits for one person, shared
#: equally across that person's tasks for the day.
BASIS_EQUAL = "apportioned_equally"

#: The two bases rows written before this product stopped storing Copilot's
#: replies carry. **Nothing writes either of them.** They are kept named because
#: stored rows still hold them and the read path has to recognise one when it
#: sees it, and because deleting the names would leave those rows looking like
#: current figures (``api.metrics`` publishes them as ``legacy_estimate``).
BASIS_MATCHED = "matched_by_time"
BASIS_APPORTIONED = "apportioned_by_working_time"

#: Every basis a stored row can hold, newest first. Read by the cleanup and by
#: the read path; nothing else should be writing a basis at all.
HISTORICAL_BASES = (BASIS_MATCHED, BASIS_APPORTIONED)

#: How many people's days are apportioned in one database round trip. Done in
#: Python because a day's worth of one person's sessions and tasks is small.
USER_BATCH = 200

EQUAL_NOTE = (
    "Microsoft bills Copilot Credits per session, not per task, and nothing records which "
    "task a session paid for. This person's credits for this day are shared equally across "
    "their tasks for the day. An estimate, not a measurement."
)
LEGACY_NOTE = (
    "Worked out before this product stopped storing what Copilot replied, using task end "
    "times taken from those replies. The amount is left exactly as it was recorded; it is a "
    "historical figure and not a current measurement."
)


@dataclass(frozen=True)
class _Task:
    """One task a day's credits can be shared with.

    No start, no end and no weight. There is no execution interval to hold: a
    task's end came from Copilot's last reply, and the module docstring says why
    re-deriving one from prompt timings would be an invented number.
    """

    conversation_id: str
    user_id: str


@dataclass(frozen=True)
class _Session:
    """One of Microsoft's billing sessions: what it cost and in what unit.

    Its start and end are not read. They were read to establish an overlap with
    a task, and there is no task interval left to overlap with — see the module
    docstring. They remain stored on ``credit_sessions``, untouched, because
    they are Microsoft's own record of the bill.
    """

    session_id: str
    credits: float
    unit: str | None


async def _day_sessions(
    session: AsyncSession, day: date, users: Sequence[str]
) -> dict[str, list[_Session]]:
    rows = (
        await session.execute(
            select(
                CreditSession.session_id,
                CreditSession.user_id,
                CreditSession.consumed_quantity,
                CreditSession.unit,
            ).where(CreditSession.usage_date == day, CreditSession.user_id.in_(users))
        )
    ).all()
    out: dict[str, list[_Session]] = defaultdict(list)
    for sid, user_id, qty, unit in rows:
        out[user_id].append(_Session(sid, float(qty or 0.0), unit))
    return out


async def _day_tasks(
    session: AsyncSession, day: date, users: Sequence[str]
) -> dict[str, list[_Task]]:
    """That day's Cowork tasks, for these people.

    One calendar day, where this used to read the days either side of it too.
    The neighbours were candidates for a *match* — a task that started before
    midnight and a billing session that landed after it — and there is no
    matching left to do. A day's credits are shared with the tasks dated that
    day, which is the only thing a task's own date supports.
    """
    rows = (
        await session.execute(
            select(
                Conversation.conversation_id,
                Conversation.user_id,
            ).where(
                COWORK_ONLY,
                Conversation.user_id.in_(users),
                Conversation.conversation_date == day,
            )
        )
    ).all()
    out: dict[str, list[_Task]] = defaultdict(list)
    for cid, user_id in rows:
        out[user_id].append(_Task(cid, user_id))
    return out


def _share(pool: float, tasks: Sequence[_Task]) -> dict[str, float]:
    """The day's credits, split equally between the tasks.

    Equally, and that is the whole rule. Any uneven split would have to be based
    on how big each task was, and the figures that said so were read from
    Copilot's replies. The last task takes the rounding remainder so the shares
    add back up to the pool Microsoft billed: a total that does not reconcile
    with the bill is worse than a share that is a fraction of a credit out.
    """
    if not tasks:
        return {}
    ordered = sorted(tasks, key=lambda t: t.conversation_id)
    each = pool / len(ordered)
    shares = {t.conversation_id: each for t in ordered}
    shares[ordered[-1].conversation_id] = pool - each * (len(ordered) - 1)
    return shares


class _Accumulator:
    """One row per task: its share of its day, in one unit of measure.

    Two *units of measure* are never summed: a day billed in two units gives the
    row the unit it has most credits in, marks it partial, and says in words what
    has been left out of the figure.
    """

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    def add(
        self,
        task: _Task,
        *,
        day: date,
        credits: float,
        unit: str | None,
        sessions: int,
    ) -> None:
        row = self.rows.setdefault(
            task.conversation_id,
            {
                "conversation_id": task.conversation_id,
                "user_id": task.user_id,
                "by_unit": defaultdict(float),
                "sessions": 0,
                "day": day,
            },
        )
        row["by_unit"][unit] += credits
        row["sessions"] += sessions

    def finish(self, now: datetime) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for row in self.rows.values():
            by_unit: dict[str | None, float] = dict(row["by_unit"])
            unit = max(by_unit, key=lambda u: by_unit[u])
            credits = by_unit[unit]
            dropped = {u: v for u, v in by_unit.items() if u != unit}
            notes: list[str] = [EQUAL_NOTE]
            if dropped:
                listed = ", ".join(
                    f"{v:g} in {u or 'an unnamed unit'}" for u, v in sorted(
                        dropped.items(), key=lambda kv: str(kv[0])
                    )
                )
                notes.append(
                    f"Microsoft billed this task in more than one unit of measure. This "
                    f"figure is the {unit or 'unnamed'} part only; {listed} is not included, "
                    "because two units cannot be added together."
                )
            out.append(
                {
                    "conversation_id": row["conversation_id"],
                    "user_id": row["user_id"],
                    "usage_date": row["day"],
                    "credits": credits,
                    "unit": unit,
                    "basis": BASIS_EQUAL,
                    # Always empty. Microsoft's billing session id was recorded
                    # on a row that had been matched one-to-one to that session,
                    # and nothing is matched now: a session id here would say
                    # "this is the session that paid for this task", which is
                    # exactly the claim that cannot be made.
                    "session_id": None,
                    # How many billing sessions went into the day this share came
                    # out of. Microsoft's own count, reported as context for the
                    # estimate, never as a link to this task.
                    "sessions": row["sessions"],
                    "partial": bool(dropped),
                    "note": " ".join(notes),
                    "fetched_at": now,
                }
            )
        return out


def _batched(values: Sequence[str], size: int) -> Iterable[Sequence[str]]:
    for start in range(0, len(values), size):
        yield values[start:start + size]


async def match_task_credits(
    session_factory: SessionFactory,
    *,
    job_name: str = "task-credits",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Share each day's billed credits across that day's tasks, equally.

    Only the days Microsoft has given billing sessions for are rebuilt. A day
    with no sessions collected is left exactly as it was: an empty read and a
    failed read are different claims, and retiring a day's figures because
    nothing came back for it would delete figures on the strength of a transport
    error.

    Rebuilding a day **does** replace rows written before this product stopped
    storing Copilot's replies, and replacing them is right: the new figure is
    worked out from Microsoft's billing sessions, which are untouched, and the
    row it replaces claimed a basis this product can no longer stand behind. A
    day Microsoft sends no sessions for keeps its old row, which is why the read
    path recognises an old basis rather than assuming this run has been past
    (:data:`HISTORICAL_BASES`).
    """
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    async with session_factory() as session:
        pairs = (
            await session.execute(
                select(CreditSession.usage_date, CreditSession.user_id)
                .distinct()
                .order_by(CreditSession.usage_date, CreditSession.user_id)
            )
        ).all()
        job = JobRun(job_name=job_name, status="running")
        session.add(job)
        await session.commit()
        job_id = job.id

    # No matched figures are counted, because none are produced. The keys that
    # counted them are gone rather than reported as zero: a run that says it
    # matched 0 of 400 sessions reads as a run that tried and failed, and this
    # one did not try (``AGENTS.md``: measured, not invented).
    stats: dict[str, Any] = {
        "days": 0,
        "people": 0,
        "sessions": 0,
        "tasks_apportioned": 0,
        "credits_apportioned": 0.0,
        "credits_without_tasks": 0.0,
        "basis": BASIS_EQUAL,
    }

    try:
        if not pairs:
            stats["skipped"] = (
                "No Copilot Credits billing sessions have been collected yet, so no task "
                "can be costed from one. Nothing already worked out has been removed."
            )
            await _finish(session_factory, job_id, stats, failed=False)
            return stats

        by_day: dict[date, list[str]] = defaultdict(list)
        for day, user_id in pairs:
            by_day[day].append(user_id)
        stats["days"] = len(by_day)
        stats["people"] = len({user_id for _, user_id in pairs})

        acc = _Accumulator()
        for day, users in sorted(by_day.items()):
            for batch in _batched(users, USER_BATCH):
                async with session_factory() as session:
                    sessions_by_user = await _day_sessions(session, day, batch)
                    tasks_by_user = await _day_tasks(session, day, batch)
                for user_id, user_sessions in sessions_by_user.items():
                    _apportion_one(
                        acc,
                        day,
                        user_sessions,
                        tasks_by_user.get(user_id, []),
                        stats,
                    )

        rows = acc.finish(now)
        # Counted from the rows that get written rather than from the sessions
        # that went into them, so the run's own figures say what the product
        # says.
        for row in rows:
            stats["tasks_apportioned"] += 1
            stats["credits_apportioned"] += row["credits"]

        async with session_factory() as session:
            await session.execute(
                delete(ConversationCredit).where(ConversationCredit.usage_date.in_(list(by_day)))
            )
            await bulk_upsert(
                session,
                ConversationCredit,
                rows,
                index_elements=["conversation_id"],
                update_keys=[
                    "user_id",
                    "usage_date",
                    "credits",
                    "unit",
                    "basis",
                    "session_id",
                    "sessions",
                    "partial",
                    "note",
                    "fetched_at",
                ],
            )
            await session.commit()

        stats["tasks"] = len(rows)
        stats["credits_apportioned"] = round(stats["credits_apportioned"], 6)
        stats["credits_without_tasks"] = round(stats["credits_without_tasks"], 6)
        await _finish(session_factory, job_id, stats, failed=False)
        return stats
    except Exception as exc:
        # The label, never the message. This is stored on the run and read back
        # in Run history, and every statement this module runs binds a person's
        # tasks as parameters — a SQLAlchemy error's representation carries
        # those parameters, so the message is prompt wording however it got
        # there (``docs/specs/prompts-only-retention.md``). The 500-character
        # cap it replaces kept the beginning of the text, which is where that
        # wording starts.
        await _finish(
            session_factory, job_id, {**stats, "error": safe_error(exc)}, failed=True
        )
        raise


def _apportion_one(
    acc: _Accumulator,
    day: date,
    user_sessions: Sequence[_Session],
    tasks: Sequence[_Task],
    stats: dict[str, Any],
) -> None:
    """One person, one day: the day's credits, split equally, per unit.

    Grouped by unit before anything else, because two units of measure are two
    different quantities and adding them produces a number that answers no
    question.
    """
    stats["sessions"] += len(user_sessions)
    by_unit: dict[str | None, list[_Session]] = defaultdict(list)
    for s in user_sessions:
        by_unit[s.unit].append(s)

    for unit, group in by_unit.items():
        pool = sum(s.credits for s in group)
        shares = _share(pool, tasks)
        if not shares:
            # Said, not swallowed: the credits are real and no task can carry
            # them. The Cost page shows this as a gap rather than quietly
            # inflating the tasks that do exist.
            stats["credits_without_tasks"] += pool
            continue
        for task in tasks:
            share = shares.get(task.conversation_id)
            if share is None:
                continue
            acc.add(
                task,
                day=day,
                credits=share,
                unit=unit,
                sessions=len(group),
            )


async def _finish(
    session_factory: SessionFactory, job_id: int, stats: dict[str, Any], *, failed: bool
) -> None:
    async with session_factory() as session:
        job = await session.get(JobRun, job_id)
        if job is not None:
            job.status = "failed" if failed else "success"
            job.finished_at = datetime.now(timezone.utc)
            job.stats = stats
        await session.commit()


async def match_task_credits_quietly(
    session_factory: SessionFactory, *, job_name: str = "task-credits"
) -> dict[str, Any] | None:
    try:
        return await match_task_credits(session_factory, job_name=job_name)
    except Exception as exc:  # noqa: BLE001 - never undo the collection that triggered it
        logger.error("Task credit matching failed: %s", safe_error(exc))
        return None
