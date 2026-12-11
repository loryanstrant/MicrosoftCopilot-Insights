"""Time the Source comparison report's three real cases against a full tenant.

``time_pages_against.py`` opens every page in the product once unfiltered and
once with a department, an app and a 14-day date range. That covers *Source
comparison* as a page, and it is the right measurement for "does the menu still
answer in three seconds". It is not the measurement the two-source plan asks
for, which is narrower and harder: the three report reads a reader actually
performs — **a whole month**, **one app within that month**, and **one person
within that month** — against a database whose content and source joins are
populated, with the union arithmetic checked on every round rather than assumed.

Those three cases were measured once before, on 3 December 2026, against a
report-only fixture of 2.7 million facts: whole month 3.195/2.961/2.814 s, one
app 2.320/2.215/2.241 s, one person 0.061/0.033/0.031 s. That measurement has
two holes this one is written to close, and they are recorded in
``docs/implementation/dual-source-operations.md`` rather than glossed: the raw
History content and audit candidate tables were **empty**, so every content and
source join in it was a join against nothing, and one whole-month round was
over the three-second target. A report whose joins find no rows is not a fast
report, it is an unmeasured one.

So this driver is pointed at a database that a real collection filled and a
real rebuild staged, and it reports the shape of what it found as part of the
figure: how many prompts carried content, how many came from each source, how
many came from both. A timing taken against empty joins is still printed —
throwing away hours of collection because one table is thin would be its own
kind of dishonesty — but it is printed as ``◐`` with the reason, never as a
pass. That holds of the **overall** reading as well as of each line in it:
``verdict`` is the one predicate both the printed headline and the exit code
ask, so a run whose arithmetic was never checkable cannot come back as "all
cases passed" however quick the seconds were.

    python tests/scale/time_source_reports.py postgresql+psycopg://…/scale

It inherits every refusal from ``time_pages_against`` rather than restating
them: no writes (enforced by libpq's ``default_transaction_read_only``, not by
good intentions), no SQLite, no empty database, no database missing the prompt
indexes. It adds two of its own, both checked before anything is timed:

* **No staged comparison revision, or no valid prompts in it.** The report
  reads ``usage_control.comparison_revision``; without one the whole
  measurement is a well-formed report about nothing, which times fast.
* **No configured tenant.** ``prompt_population`` requires the configured
  tenant to be present and to match, so an unset tenant empties the population
  silently rather than failing.

What it does **not** do, deliberately: it does not promote, flag, enable or
record a gate. It measures, prints and saves figures. Whether those figures
satisfy the report-speed gate is a judgement made by a person reading
``docs/scale-results.md``, and the arithmetic faults this prints are the reason
that judgement needs the shape as well as the seconds.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import resource
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Any

# Importable both as a script and under pytest, the same way ``run.py`` and
# ``time_pages_against.py`` are: run as a script, nothing has put the
# repository root on the path yet.
_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent.parent
for _path in (str(_ROOT), str(_HERE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from tests.scale.time_pages_against import (  # noqa: E402  (path set above)
    DEV_SHM_UNKNOWN,
    TARGET_SECONDS,
    Measured,
    Refused,
    check_indexes,
    check_populated,
    check_url,
    read_counts,
    read_facts,
    redacted,
)

#: The three cases, in the order a reader meets them. Named as the screen names
#: them rather than as the filter object spells them, because the table these
#: produce is read by somebody deciding whether the report is usable.
WHOLE_MONTH = "Whole month"
ONE_APP = "One app, that month"
ONE_PERSON = "One person, that month"


# --- what the figures are about ------------------------------------------
@dataclass
class Shape:
    """What the measured month actually contained, counted before timing it.

    Every field is here because the 3 December report-only measurement was
    quoted without it and turned out to describe a different thing. ``content``
    is the one that matters most: it is the number of prompts whose wording was
    present, and it was zero in that fixture, so every content join in those
    timings was a join against an empty table.
    """

    revision: str = ""
    prompts: int = 0
    window_from: date | None = None
    window_to: date | None = None
    window_days_asked: int = 0
    collected_short: bool = False
    app: str = ""
    person: str = ""
    history: int | None = None
    audit: int | None = None
    both: int | None = None
    content: int | None = None

    def joins_are_populated(self) -> list[str]:
        """Which joins found nothing, in the words the reason has to be given in.

        Returned rather than raised. A thin fixture does not invalidate the
        seconds, it bounds what they are evidence of, and the only way to keep
        that distinction is to carry it alongside the figure instead of either
        refusing or forgetting.
        """
        thin = []
        if not self.content:
            thin.append(
                "no prompt in the measured month carried content, so every content "
                "join was a join against nothing — the same hole as the 3 December "
                "report-only measurement"
            )
        if not self.audit:
            thin.append(
                "no prompt in the measured month came from the audit source, so this "
                "is a one-source read and the union arithmetic is trivially satisfied"
            )
        elif not self.both:
            thin.append(
                "no prompt in the measured month was found in both sources, so the "
                "overlap that 'counts once' is never exercised"
            )
        return thin


@dataclass
class CaseTiming:
    """One case, however many rounds it was asked, and what came back.

    ``statements`` is counted rather than estimated, through SQLAlchemy's own
    cursor event, because the 3 December measurement's useful finding was a
    statement count (18 down to 7) and a seconds figure with no statement count
    next to it cannot be compared with it.
    """

    case: str = ""
    filters: str = ""
    rounds: int = 0
    seconds: list[float] = field(default_factory=list)
    statements: list[int] = field(default_factory=list)
    app_rows: int = 0
    summary: dict[str, Any] = field(default_factory=dict)
    status: str = ""
    faults: list[str] = field(default_factory=list)
    unchecked: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def median_seconds(self) -> float:
        return median(self.seconds) if self.seconds else 0.0

    @property
    def worst_seconds(self) -> float:
        return max(self.seconds) if self.seconds else 0.0

    @property
    def over_target(self) -> bool:
        return bool(self.seconds) and self.worst_seconds > TARGET_SECONDS


# --- the arithmetic, checked rather than assumed --------------------------
def arithmetic_faults(result: dict) -> tuple[list[str], list[str]]:
    """``(faults, unchecked)`` for one report read.

    Two invariants from the verification plan, asked of the organisation
    summary and of every app bucket:

    * Combined = History + Audit - Both.
    * The source-only sets partition Combined: history-only + audit-only +
      both = combined.

    A source whose coverage is unavailable has its counts blanked to ``None`` by
    the report on purpose — an unknown count must not be shown as zero — so
    those rows go to ``unchecked`` rather than to ``faults``. Reporting an
    unknown as a pass and reporting it as a failure are both wrong, and the
    distinction is the whole reason this returns two lists.
    """
    faults: list[str] = []
    unchecked: list[str] = []
    keys = ("combined", "history", "audit", "both", "history_only", "audit_only")

    def check(where: str, counts: dict) -> None:
        if any(counts.get(key) is None for key in keys):
            unchecked.append(
                f"{where}: a source count is unknown (coverage is unavailable), so the "
                "union cannot be checked here"
            )
            return
        union = counts["history"] + counts["audit"] - counts["both"]
        if counts["combined"] != union:
            faults.append(
                f"{where}: combined {counts['combined']:,} is not History "
                f"{counts['history']:,} + Audit {counts['audit']:,} - Both "
                f"{counts['both']:,} = {union:,}"
            )
        partition = counts["history_only"] + counts["audit_only"] + counts["both"]
        if counts["combined"] != partition:
            faults.append(
                f"{where}: the source-only sets do not partition combined "
                f"{counts['combined']:,} — History-only {counts['history_only']:,} + "
                f"Audit-only {counts['audit_only']:,} + Both {counts['both']:,} = "
                f"{partition:,}"
            )

    check("organisation", result.get("summary") or {})
    for row in result.get("apps") or []:
        check(f"app {row.get('label') or row.get('app')!r}", row)
    return faults, unchecked


def cross_case_faults(cases: dict[str, CaseTiming], shape: Shape) -> list[str]:
    """What must hold *between* the three cases, which no single read can show.

    A filter is supposed to narrow the population, not compute a different one.
    Two consequences are checkable here and nowhere else:

    * The one-app read must return the same counts for that app as the whole
      month's bucket for it. A different number means the app filter changed
      the population rather than selecting from it — the mistake the operations
      guide warns about from the other direction, where app buckets get summed
      into an organisation total.
    * The one-person read cannot exceed the whole month on any count.
    """
    faults: list[str] = []
    month, app, person = cases.get(WHOLE_MONTH), cases.get(ONE_APP), cases.get(ONE_PERSON)
    if not (month and month.summary):
        return faults
    if app and app.summary and shape.app:
        bucket = next(
            (row for row in month.summary.get("apps") or [] if row.get("app") == shape.app),
            None,
        )
        if bucket is None:
            faults.append(
                f"the whole month has no bucket for {shape.app!r}, the app the one-app "
                "case was measured on"
            )
        else:
            for key in ("combined", "history", "audit", "both", "content_available"):
                if bucket.get(key) != app.summary.get(key):
                    faults.append(
                        f"one app: {key} is {app.summary.get(key)!r} filtered to "
                        f"{shape.app!r} but {bucket.get(key)!r} in that app's bucket of "
                        "the whole month — the filter changed the population rather "
                        "than selecting from it"
                    )
    if person and person.summary:
        for key in ("combined", "history", "audit", "both", "content_available"):
            small, large = person.summary.get(key), month.summary.get(key)
            if isinstance(small, int) and isinstance(large, int) and small > large:
                faults.append(
                    f"one person: {key} is {small:,}, more than the whole month's "
                    f"{large:,} — one person cannot have more than the organisation"
                )
    return faults


# --- choosing the cases from the data that is there -----------------------
def measured_window(facts: Measured, window_days: int) -> tuple[date, date, bool]:
    """``(from, to, short)`` — the month to measure, taken from what was collected.

    The window ends on the last day there is data for rather than on today, and
    starts ``window_days`` before that or at the first collected day, whichever
    is later. A window asserted past the end of the data is the mistake that
    made two tables in ``docs/scale-results.md`` unquotable: the report answers
    quickly because most of the range is empty.
    """
    if facts.collected_from is None or facts.collected_to is None:
        raise Refused(
            "No conversation in this database carries a date, so there is no month to "
            "measure.\n"
            "  The three cases are a month, an app within it and a person within it; "
            "without a\n"
            "  collected span this driver would have to invent the range, and a range "
            "that runs\n"
            "  past the end of the data measures a report against empty days."
        )
    end = facts.collected_to
    start = max(facts.collected_from, end - timedelta(days=window_days - 1))
    return start, end, (end - start).days + 1 < window_days


async def staged_revision(session: Any) -> tuple[str, int]:
    """The comparison revision and how many valid prompts it holds. Reads only."""
    from sqlalchemy import func, select

    from shared.models import AppConfig, UsageControl, UsagePrompt

    config = await session.get(AppConfig, 1)
    if config is None or not (config.tenant_id or "").strip():
        raise Refused(
            "This database has no configured tenant, so the comparison population is "
            "empty.\n"
            "  observed_usage.prompt_population requires the configured tenant to be "
            "present and\n"
            "  to match each prompt's own tenant — a deliberate fail-closed, so a "
            "foreign tenant's\n"
            "  rows can never be counted. With it unset every one of the three cases "
            "would be\n"
            "  timed against nothing and answer in milliseconds."
        )
    state = await session.get(UsageControl, 1)
    revision = (state.comparison_revision if state else None) or ""
    if not revision:
        raise Refused(
            "This database has no staged comparison revision, so there is no report to "
            "time.\n"
            "  Source comparison reads usage_control.comparison_revision; with none, it "
            "returns a\n"
            "  well-formed report about nothing, quickly.\n"
            "  Stage one first — python -m worker.usage_reconcile --rebuild --chunk 1000 "
            "— and\n"
            "  measure afterwards. This driver will not build it: it does not write to "
            "the\n"
            "  database it measures."
        )
    prompts = int(
        await session.scalar(
            select(func.count())
            .select_from(UsagePrompt)
            .where(UsagePrompt.revision == revision, UsagePrompt.valid.is_(True))
        )
        or 0
    )
    if not prompts:
        raise Refused(
            f"The staged comparison revision ({revision}) holds no valid prompts.\n"
            "  A rebuild that staged a revision and reconciled nothing into it produces "
            "exactly\n"
            "  this, and the report over it is fast and meaningless. Check the rebuild's "
            "own\n"
            "  output before measuring."
        )
    return revision, prompts


async def read_shape(session: Any, revision: str, window: tuple[date, date]) -> Shape:
    """Count what the measured month holds, and pick the app and the person.

    Both are picked as the **busiest** in the window rather than the first
    alphabetically: the one-app and one-person cases exist to show the report's
    behaviour under a filter, and a filter that selects almost nothing measures
    the filter rather than the report. The person is picked from the staged
    prompts rather than from the directory for the same reason.
    """
    from sqlalchemy import case as sqlcase
    from sqlalchemy import func, select

    from shared.models import UsagePrompt

    start, end = window
    lower = datetime.combine(start, datetime.min.time(), timezone.utc)
    upper = datetime.combine(end + timedelta(days=1), datetime.min.time(), timezone.utc)
    inside = (
        UsagePrompt.revision == revision,
        UsagePrompt.valid.is_(True),
        UsagePrompt.report_at >= lower,
        UsagePrompt.report_at < upper,
    )
    counts = (
        await session.execute(
            select(
                func.coalesce(func.sum(sqlcase((UsagePrompt.history.is_(True), 1), else_=0)), 0),
                func.coalesce(func.sum(sqlcase((UsagePrompt.audit.is_(True), 1), else_=0)), 0),
                func.coalesce(
                    func.sum(
                        sqlcase(
                            ((UsagePrompt.history.is_(True)) & (UsagePrompt.audit.is_(True)), 1),
                            else_=0,
                        )
                    ),
                    0,
                ),
                func.coalesce(
                    func.sum(sqlcase((UsagePrompt.content_available.is_(True), 1), else_=0)), 0
                ),
            ).where(*inside)
        )
    ).one()
    app = await session.scalar(
        select(UsagePrompt.app)
        .where(*inside)
        .group_by(UsagePrompt.app)
        .order_by(func.count().desc(), UsagePrompt.app)
        .limit(1)
    )
    person = await session.scalar(
        select(UsagePrompt.user_id)
        .where(*inside, UsagePrompt.user_id != "")
        .group_by(UsagePrompt.user_id)
        .order_by(func.count().desc(), UsagePrompt.user_id)
        .limit(1)
    )
    if not app or not person:
        raise Refused(
            "The staged revision holds no prompt inside the measured month "
            f"({start} to {end}),\n"
            "  so there is no app and no person to filter to. Either the rebuild staged "
            "an older\n"
            "  window than the collection, or the collected span and the staged prompts "
            "do not\n"
            "  overlap. Compare the rebuild's window with the collected span before "
            "measuring."
        )
    return Shape(
        revision=revision,
        window_from=start,
        window_to=end,
        app=str(app),
        person=str(person),
        history=int(counts[0]),
        audit=int(counts[1]),
        both=int(counts[2]),
        content=int(counts[3]),
    )


# --- the measurement -----------------------------------------------------
async def time_case(
    engine: Any, case: str, filters: Any, *, rounds: int, describe: str
) -> CaseTiming:
    """Open one report ``rounds`` times, timing and checking each round.

    Each round gets its own session. On PostgreSQL ``source_comparison`` opens
    its own connection and its own repeatable-read snapshot off the engine and
    only asks the session handed to it for its bind, so a reused session would
    not share a snapshot across rounds — but it would hold an idle transaction
    open for the whole measurement, and on any other dialect the report runs on
    the session it is given, where rounds really would share one. A session per
    round is the same shape in both cases, which is the point: this measures the
    report, not the caller that happened to open it.
    """
    from sqlalchemy import event
    from sqlalchemy.ext.asyncio import AsyncSession

    from api import observed_usage

    timing = CaseTiming(case=case, filters=describe, rounds=rounds)
    counted = {"statements": 0}

    def count(*_: Any, **__: Any) -> None:
        counted["statements"] += 1

    event.listen(engine.sync_engine, "before_cursor_execute", count)
    try:
        for _ in range(rounds):
            counted["statements"] = 0
            started = time.perf_counter()
            try:
                async with AsyncSession(bind=engine) as session:
                    result = await observed_usage.source_comparison(session, filters)
            except Exception as failure:  # the figure is the failure, not a crash
                timing.errors.append(f"{type(failure).__name__}: {failure}")
                continue
            timing.seconds.append(time.perf_counter() - started)
            timing.statements.append(counted["statements"])
            faults, unchecked = arithmetic_faults(result)
            for fault in faults:
                if fault not in timing.faults:
                    timing.faults.append(fault)
            for note in unchecked:
                if note not in timing.unchecked:
                    timing.unchecked.append(note)
            timing.app_rows = len(result.get("apps") or [])
            timing.status = str(result.get("status") or "")
            # Keep the app rows on the whole-month case only: the cross-case
            # checks need that month's buckets, and keeping every row of every
            # case would put a 25,000-person report's entire table in the JSON.
            timing.summary = dict(result.get("summary") or {})
            if case == WHOLE_MONTH:
                timing.summary["apps"] = [dict(row) for row in result.get("apps") or []]
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", count)
    return timing


def fact_lines(facts: Measured, shape: Shape, *, rounds: int) -> list[str]:
    """The facts a figure needs to be quotable, shapes and words (``docs/ux.md``).

    Written here rather than taken from ``Measured.lines()``, which is the page
    driver's block: it ends with a line about a 14-day filtered pass, which is
    that harness's second pass and not this measurement at all. The facts
    themselves are still gathered by ``read_facts``, which is the expensive
    part; only the sentences differ.
    """
    indexes = "  ".join(
        f"{'●' if present else '○'} {name}" for name, present in facts.indexes.items()
    )
    head = (
        f"● {facts.migration_head}, the same as this checkout"
        if facts.head_matches
        else f"◐ {facts.migration_head}, and this checkout is at "
        f"{facts.repository_head or 'an unknown head'} — columns and indexes from the "
        "migrations in between are NOT in the database that was measured"
    )
    window = (
        f"◐ {shape.window_from} to {shape.window_to}, shorter than the "
        f"{shape.window_days_asked} days asked for — the month measured is the month "
        "collected"
        if shape.collected_short
        else f"● {shape.window_from} to {shape.window_to}, the "
        f"{shape.window_days_asked} days asked for"
    )
    thin = shape.joins_are_populated()
    joins = (
        "● populated — content, both sources and their overlap all present"
        if not thin
        else "\n".join(f"◐ {reason}" for reason in thin)
    )
    return [
        f"  database                 {facts.database}",
        f"  code measured            {facts.commit or 'unknown commit'}",
        f"  people                   {facts.people:,} in the directory, "
        f"{facts.licensed_people:,} with a Copilot licence",
        f"  conversations            {facts.conversations:,}",
        f"  messages                 {facts.messages:,}",
        f"  staged revision          {shape.revision} holding {shape.prompts:,} valid "
        "prompts",
        f"  month measured           {window}",
        f"  that month held          {shape.history or 0:,} from History, "
        f"{shape.audit or 0:,} from audit, {shape.both or 0:,} in both, "
        f"{shape.content or 0:,} with content",
        f"  joins                    {joins}",
        f"  app filtered to          {shape.app or 'none'} (the busiest that month)",
        f"  person filtered to       {shape.person or 'none'} (the busiest that month)",
        f"  migration head           {head}",
        f"  required indexes         {indexes}",
        f"  rounds per case          {rounds}",
        "  wrote to the database    "
        + (
            "● nothing — the connection refuses writes"
            if facts.read_only_enforced
            else "○ UNKNOWN — read-only was not confirmed"
        ),
        f"  work_mem                 {facts.work_mem or 'unknown'} (the server's own "
        "sort budget, read with SHOW work_mem)",
        f"  shared memory type       {facts.dynamic_shared_memory_type or 'unknown'} "
        "(the server's dynamic_shared_memory_type — related to /dev/shm, but not its "
        "size)",
        "  /dev/shm size            ○ unknown — " + DEV_SHM_UNKNOWN,
    ]


#: What these figures are not evidence of. Stated as data rather than as prose
#: in a print call so the saved JSON carries the same sentences as the terminal:
#: a figure quoted six months from now is quoted from the file.
LIMITS = [
    "One fictional tenant of one shape. Strant Heavy Industries' generated "
    "distribution is not a real tenant's, and a report's cost follows the shape of "
    "the data as much as its size.",
    "The calm fault profile only. No refused account and no failed window was in "
    "force while these were timed, so the refusal and failure paths are not measured "
    "here. Read each case's own coverage mark rather than assuming it says complete: "
    "coverage also reads partial when every read succeeded but no account's successful "
    "span reaches the end of the window asked for, and that is a different thing from "
    "a fault.",
    "The audit side is only as wide as the collection made it. An all-app audit "
    "workload is a separate requirement and is not demonstrated by these figures.",
    "Nothing here is evidence about replay. The specification asks for a measured "
    "replay policy, and a synthetic tenant cannot supply one: an artificial delay "
    "fixture proves code behaviour, not how late real evidence arrives. No "
    "replay-adequacy claim follows from these numbers in either direction.",
    "Whatever else was running on the host at the time is in these seconds. The "
    "figures are a measurement of this run, not a floor.",
]


#: The three overall readings. Separate from a case's own ``●``/``◐``/``○`` mark
#: because the whole measurement can be worth less than every line in it looks:
#: three quick cases whose arithmetic was never checkable is ``PARTIAL``.
PASSED = "pass"
PARTIAL = "partial"
FAILED = "fail"


def verdict(cases: list[CaseTiming], shape: Shape) -> tuple[str, list[str], list[str]]:
    """``(status, faults, gaps)`` for the measurement as a whole.

    One predicate, asked by both the printed headline and the exit code, because
    those two disagreeing was a real defect in this driver: the headline said
    "all cases are within the target and the union arithmetic holds on every
    round" while each case's own line underneath said its arithmetic had never
    been checked, and the exit code agreed with the headline.

    * ``faults`` are things measured to be wrong — a broken union, a filter that
      computed a different population, a round that could not be read, a case
      over the target, a case that never answered. Any of them is ``FAILED``.
    * ``gaps`` are things this run could not establish — a source count the
      report blanked because coverage was unavailable, a join against an empty
      table, a month shorter than the one asked for. They do not make the
      seconds wrong, so the seconds are still printed and still comparable with
      the next wave's; they make the reading ``PARTIAL``, which is not a pass.

    The distinction is the point. Refusing to print a figure because one table
    was thin throws away hours of collection; printing it as a pass claims a
    gate was cleared by a run that could not clear it.
    """
    faults: list[str] = []
    gaps: list[str] = []
    if not cases:
        faults.append("nothing was timed, so there is no reading")
    for item in cases:
        if not item.seconds:
            faults.append(
                f"{item.case}: no round of {item.rounds} produced a figure, so this case "
                "was not measured at all"
            )
        elif item.over_target:
            faults.append(
                f"{item.case}: worst round {item.worst_seconds:.3f}s is over the "
                f"{TARGET_SECONDS:g}-second target"
            )
        for error in item.errors:
            faults.append(f"{item.case}: a round could not be read — {error}")
        for fault in item.faults:
            faults.append(f"{item.case}: {fault}")
        for note in item.unchecked:
            gaps.append(f"{item.case}: {note}")
    faults += cross_case_faults({c.case: c for c in cases}, shape)
    gaps += shape.joins_are_populated()
    if shape.collected_short:
        gaps.append(
            f"the month measured is {shape.window_from} to {shape.window_to}, shorter than "
            f"the {shape.window_days_asked} days asked for, so this is not a whole-month "
            "figure"
        )
    if faults:
        return FAILED, faults, gaps
    return (PARTIAL if gaps else PASSED), faults, gaps


def summary(cases: list[CaseTiming], facts: Measured, shape: Shape, *, rounds: int) -> str:
    """The verdict first, then the facts, then the table — ``run.py``'s order."""
    status, _, gaps = verdict(cases, shape)
    over = [c for c in cases if c.over_target]
    broken = [c for c in cases if c.errors]
    silent = [c for c in cases if not c.seconds]
    faulty = [c for c in cases if c.faults]
    cross = cross_case_faults({c.case: c for c in cases}, shape)
    if not cases:
        headline = "Nothing was timed."
    elif status == FAILED:
        parts = []
        if over:
            parts.append(f"{len(over)} of {len(cases)} cases is over the three-second target")
        if broken:
            parts.append(f"{len(broken)} had at least one round that could not be read")
        if silent:
            parts.append(f"{len(silent)} answered in no round at all")
        if faulty or cross:
            parts.append(f"{len(faulty) + (1 if cross else 0)} has an arithmetic fault")
        headline = "Not a pass: " + ", and ".join(parts) + "."
    elif status == PARTIAL:
        headline = (
            f"Partial, not a pass: all {len(cases)} cases answered inside the three-second "
            f"target, but {len(gaps)} thing(s) this reading rests on could not be "
            "established. The seconds stand; what they are evidence of is bounded below."
        )
    else:
        headline = (
            f"All {len(cases)} report cases are within the three-second target and the "
            "union arithmetic holds on every round."
        )
    lines = [headline, "", "What was measured", *fact_lines(facts, shape, rounds=rounds), "",
             "How the report answered"]
    width = max(len(c.case) for c in cases) if cases else 0
    for case in cases:
        if not case.seconds:
            lines.append(
                f"  ○ {case.case:<{width}}  not read in any of {case.rounds} round(s): "
                + (case.errors[0] if case.errors else "no reason was recorded")
            )
            continue
        # A case that failed one round and answered the others still has figures,
        # and one of the rounds that answered may have found a broken union.
        # Printing only the error would hide that behind a transient connection
        # hiccup, which on a shared host is much the likelier of the two — so the
        # rounds that answered are reported, and the failure is reported as well
        # rather than instead.
        mark = "○" if case.errors else "◐" if case.over_target else "●"
        statements = (
            f"{case.statements[0]}" if len(set(case.statements)) == 1
            else f"{min(case.statements)}-{max(case.statements)}"
        )
        lines.append(
            f"  {mark} {case.case:<{width}}  median {case.median_seconds:.3f}s  worst "
            f"{case.worst_seconds:.3f}s  ({', '.join(f'{s:.3f}' for s in case.seconds)})"
            f"  {statements} statements  {case.app_rows} app rows  coverage "
            f"{case.status or 'unknown'}"
        )
        lines.append(f"      filters: {case.filters}")
        if case.errors:
            lines.append(
                f"      ○ {len(case.errors)} of {case.rounds} round(s) could not be read, "
                "so the figures above are only the rounds that answered: "
                + case.errors[0]
            )
        for fault in case.faults:
            lines.append(f"      ○ arithmetic: {fault}")
        for note in case.unchecked:
            lines.append(f"      ◐ not checked: {note}")
    for fault in cross:
        lines.append(f"  ○ between cases: {fault}")
    if gaps:
        lines += ["", f"What this reading could not establish ({len(gaps)}, so not a pass)"]
        lines += [f"  ◐ {gap}" for gap in gaps]
    lines += ["", "What these figures do not answer"]
    lines += [f"  - {limit}" for limit in LIMITS]
    return "\n".join(lines)


def as_json(cases: list[CaseTiming], facts: Measured, shape: Shape, *, rounds: int) -> str:
    """The same figures as the table, so the next wave diffs instead of describing."""
    status, faults, gaps = verdict(cases, shape)
    return json.dumps(
        {
            "ran_at": datetime.now(timezone.utc).isoformat(),
            # The same predicate the headline and the exit code used, saved with
            # the figures: a reading quoted six months from now is quoted from
            # this file, and "partial" has to travel with it.
            "verdict": {"status": status, "faults": faults, "gaps": gaps},
            "measured": asdict(facts) | {"dev_shm_note": DEV_SHM_UNKNOWN},
            "shape": asdict(shape) | {"thin_joins": shape.joins_are_populated()},
            "targets": {"seconds": TARGET_SECONDS},
            "rounds": rounds,
            "cases": [
                asdict(case)
                | {
                    "median_seconds": case.median_seconds,
                    "worst_seconds": case.worst_seconds,
                    "over_target": case.over_target,
                }
                for case in cases
            ],
            "between_cases": cross_case_faults({c.case: c for c in cases}, shape),
            "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
            "limits": LIMITS,
        },
        indent=2,
        default=str,
    )


async def _main(args: argparse.Namespace) -> int:
    # Set before anything imports ``shared.db``, which builds its engine at
    # import time. ``run`` is imported for its environment machinery as much as
    # for its helpers, exactly as ``time_pages_against`` imports it.
    os.environ["DATABASE_URL"] = args.database_url
    import tests.scale.run  # noqa: F401  (environment and sys.path machinery)

    from api.usage import AppFilter
    from shared.db import SessionLocal, engine

    where = redacted(args.database_url)
    try:
        async with engine.connect() as connection:
            indexes = await connection.run_sync(check_indexes)
        async with SessionLocal() as session:
            facts = await read_facts(session, rounds=args.rounds, window_days=args.window_days)
            facts.database = where
            facts.indexes = indexes
            check_populated(await read_counts(session), where)
            revision, prompts = await staged_revision(session)
            start, end, short = measured_window(facts, args.window_days)
            shape = await read_shape(session, revision, (start, end))
            shape.prompts = prompts
            shape.window_days_asked = args.window_days
            shape.collected_short = short
        if not facts.read_only_enforced:
            raise Refused(
                "This connection did not confirm it was read-only: SHOW "
                "transaction_read_only was not 'on'.\n"
                "  Refusing rather than measuring, because the only thing standing "
                "between this\n"
                "  script and the database it was pointed at is that setting."
            )

        month = AppFilter(date_from=start, date_to=end)
        plan = [
            (WHOLE_MONTH, month, f"{start} to {end}, no other filter"),
            (ONE_APP, AppFilter(date_from=start, date_to=end, apps=[shape.app]),
             f"{start} to {end}, app {shape.app}"),
            (ONE_PERSON, AppFilter(date_from=start, date_to=end, users=[shape.person]),
             f"{start} to {end}, person {shape.person}"),
        ]
        print(
            f"Timing {len(plan)} Source comparison cases x {args.rounds} round(s) against "
            f"{where}.\nNothing will be collected, rebuilt, promoted or written.",
            flush=True,
        )
        cases = []
        for case, filters, describe in plan:
            print(f"  {case} …", flush=True)
            cases.append(
                await time_case(engine, case, filters, rounds=args.rounds, describe=describe)
            )
        print("\n" + summary(cases, facts, shape, rounds=args.rounds))
        Path(args.json).write_text(as_json(cases, facts, shape, rounds=args.rounds), encoding="utf-8")
        print(f"\nFigures written to {args.json}")
        # The same predicate as the headline, so a caller that reads only the
        # exit code cannot be told something the table contradicts. Only a clean
        # pass is 0; a partial reading is not a pass. 2 stays for the refusals.
        return 0 if verdict(cases, shape)[0] == PASSED else 1
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Time Source comparison's whole-month, one-app and one-person reads against "
            "a database that is already populated. Runs no collection, no rebuild and "
            "no migrations, and writes nothing to the database."
        )
    )
    parser.add_argument(
        "database_url", nargs="?", default=os.environ.get("DATABASE_URL", ""),
        help=(
            "the PostgreSQL database to measure (default: DATABASE_URL). Opened "
            "read-only; SQLite is refused"
        ),
    )
    parser.add_argument(
        "--rounds", type=int, default=3,
        help="how many times to open each case (default 3, as the harness uses)",
    )
    parser.add_argument(
        "--window-days", type=int, default=30, dest="window_days",
        help=(
            "how long the measured month is, ending on the last day data was collected "
            "for (default 30)"
        ),
    )
    parser.add_argument(
        "--json", default="source-report-timings.json",
        help="write the same figures here, so a later run can be compared to this one",
    )
    args = parser.parse_args(argv)
    try:
        args.database_url = check_url(args.database_url)
    except Refused as refusal:
        print(f"\n{refusal}\n", file=sys.stderr)
        return 2
    if args.rounds < 1:
        print("\n--rounds must be at least 1.\n", file=sys.stderr)
        return 2
    try:
        return asyncio.run(_main(args))
    except Refused as refusal:
        print(f"\n{refusal}\n", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
