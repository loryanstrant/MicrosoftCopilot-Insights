"""Adaptive, resumable backfill engine.

Walks each licensed user's Copilot history — every app, not just Cowork — in
time windows so a long backfill is:
- **adaptive**: concurrency scales with the licensed-user count (bounded by
  ``INGEST_CONCURRENCY``);
- **throttle-aware**: the Graph client honours ``429`` / ``Retry-After`` and a
  semaphore applies back-pressure;
- **resumable**: a per-user ``backfill:{id}`` watermark advances per window, so a
  re-run continues where it stopped;
- **cancellable**: cooperative cancellation between windows;
- **observable**: live progress is exposed for the admin UI.
"""
from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from shared.collection_coverage import record_spans
from shared.config import settings
from shared.diagnostics import safe_error
from shared.models import IngestState, JobRun, LicensedUser
from shared.upsert import bulk_upsert
from worker.ingest import (
    GraphLike,
    FetchedMessages,
    IngestError,
    SessionFactory,
    build_graph_client,
    fetch_messages,
    load_app_config,
    store_messages,
)

logger = logging.getLogger("worker.backfill")

_WINDOW_DAYS = 7


@dataclass
class BackfillProgress:
    # idle | running | completed | partial | cancelled | failed
    status: str = "idle"
    users_total: int = 0
    users_done: int = 0
    prompts: int = 0
    messages: int = 0
    lookback_days: int = 0
    requested_from: str | None = None
    requested_until: str | None = None
    user_windows_queried: int = 0
    user_windows_skipped: int = 0
    user_windows_empty: int = 0
    started_at: str | None = None
    updated_at: str | None = None
    detail: str | None = None


_progress = BackfillProgress()
_cancel = asyncio.Event()


def get_progress() -> dict[str, Any]:
    return asdict(_progress)


def request_cancel() -> None:
    """Ask a running backfill to stop after the current window."""
    _cancel.set()


def is_running() -> bool:
    return _progress.status == "running"


def adaptive_concurrency(user_count: int, cap: int) -> int:
    """Scale concurrency with the number of users, bounded by ``cap``."""
    if user_count <= 0:
        return 1
    return max(2, min(cap, math.ceil(user_count / 4)))


#: The resolution Graph's interaction filter actually works at. Each bound
#: reaches Graph through ``worker.graph._iso``, which formats to the whole
#: second, so anything finer is thrown away on the way out.
_RESOLUTION = timedelta(seconds=1)


def iter_windows(
    since: datetime, until: datetime, window_days: int = _WINDOW_DAYS
) -> Iterator[tuple[datetime, datetime]]:
    """Yield windows covering ``[since, until)``, overlapping by one second.

    Two things stop a message falling between two windows, and the scale test
    found both the hard way (issue #54 — one message of 55,264):

    * **Whole seconds.** A boundary carrying microseconds asks Graph for a
      slightly different instant than the one it was handed, because the
      formatter truncates. The edges are rounded here, where it is visible,
      rather than silently in the client.
    * **An overlap of one second.** Graph's filter is strictly exclusive at
      both ends — ``createdDateTime gt ... and createdDateTime lt ...``, and
      Microsoft documents no inclusive operator for this endpoint — so two
      windows that abut exactly ask for neither the second they share. Every
      window after the first therefore starts a second early. The duplicate
      that costs is collapsed by the upsert, which is the same bargain the
      daily collection already makes (``worker.ingest.OVERLAP``).

    The first window is left where it was asked to start, so a backfill never
    reads earlier than the range it was given.
    """
    since = since.replace(microsecond=0)
    until = until.replace(microsecond=0)
    if since >= until:
        return
    step = timedelta(days=window_days)
    start = since
    while start < until:
        end = min(start + step, until)
        yield (start if start == since else start - _RESOLUTION), end
        start = end


def _ensure_aware(dt: datetime) -> datetime:
    """Treat naive datetimes (e.g. from SQLite) as UTC."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


#: How many distinct failure messages a run records. One line per *kind* of
#: failure, not per person: 25,000 people behind one dead endpoint produce
#: 25,000 identical messages, and this blob is stored on the run and read back
#: on every visit to Run history.
_MAX_RECORDED_ERRORS = 5


def _distinct_errors(failures: list[BaseException]) -> list[str]:
    """The failure messages a run met, de-duplicated and capped."""
    seen: list[str] = []
    for exc in failures:
        # The label, not the message. This blob is stored on the run and read
        # back on screen, and a Graph refusal's body can quote what was sent
        # (``docs/specs/prompts-only-retention.md``). It is also what makes the
        # de-duplication above honest: one line per *kind* of failure.
        text = safe_error(exc)
        if text not in seen:
            seen.append(text)
        if len(seen) >= _MAX_RECORDED_ERRORS:
            break
    return seen


def _failure_summary(failures: list[BaseException]) -> str | None:
    """One line for Run history's Detail column, or ``None`` if nothing failed."""
    if not failures:
        return None
    people = "person" if len(failures) == 1 else "people"
    return (
        f"{len(failures)} {people} could not be read: {_distinct_errors(failures)[0]}"
    )


def _run_status(users: int, failed: int, cancelled: bool) -> str:
    """Three outcomes for a backfill, not two.

    A run that read 24,996 people and was refused four is not a failed run, and
    calling it one sends somebody looking for history that is sitting on the
    Adoption page already. It is ``partial``, the same word ``worker/credits.py``
    and ``worker/costs.py`` use for the same situation (``DECISIONS.md`` → *What
    "nothing came back" means, collector by collector*), and ``failed`` only
    when not one person could be read.

    Cancellation is checked first because it is an instruction rather than an
    outcome: somebody pressed Cancel, and what the run had managed by then is
    not the headline. The failures are still recorded in the run's stats.
    """
    if cancelled:
        return "cancelled"
    if not failed:
        return "completed"
    return "failed" if failed >= users else "partial"


async def run_backfill(
    session_factory: SessionFactory,
    *,
    graph: GraphLike | None = None,
    config: Any = None,
    lookback_days: int | None = None,
    window_days: int = _WINDOW_DAYS,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Backfill Copilot history for all licensed users over ``lookback_days``."""
    global _progress
    now = now or datetime.now(timezone.utc)
    _cancel.clear()
    owns_graph = False

    async with session_factory() as session:
        if config is None:
            config = await load_app_config(session)
            if config is None or not config.tenant_id:
                raise IngestError("Graph is not configured yet.")
        if graph is None:
            graph = build_graph_client(config)
            owns_graph = True

        lookback = lookback_days or config.backfill_days
        since0 = now - timedelta(days=lookback)
        user_ids = [
            uid
            for (uid,) in (await session.execute(select(LicensedUser.user_id))).all()
        ]
        # Per-user coverage is tracked as two boundaries so a backfill can be
        # *extended further back* later: ``backfill:{id}`` = latest covered,
        # ``backfillstart:{id}`` = earliest covered. A window is skipped only
        # when it falls fully inside an already-covered [earliest, latest] span.
        covered_latest: dict[str, datetime] = {}
        covered_earliest: dict[str, datetime] = {}
        for key, wm in (
            await session.execute(
                select(IngestState.key, IngestState.watermark).where(
                    IngestState.key.like("backfill%")
                )
            )
        ).all():
            if wm is None:
                continue
            if key.startswith("backfillstart:"):
                covered_earliest[key.split(":", 1)[1]] = _ensure_aware(wm)
            elif key.startswith("backfill:"):
                covered_latest[key.split(":", 1)[1]] = _ensure_aware(wm)
        concurrency = adaptive_concurrency(len(user_ids), settings.ingest_concurrency)

        _progress = progress = BackfillProgress(
            status="running",
            users_total=len(user_ids),
            lookback_days=lookback,
            requested_from=since0.replace(microsecond=0).isoformat(),
            requested_until=now.replace(microsecond=0).isoformat(),
            started_at=now.isoformat(),
            updated_at=now.isoformat(),
            detail=f"concurrency={concurrency}",
        )

        request = {
            "users": len(user_ids),
            "lookback_days": lookback,
            "requested_from": progress.requested_from,
            "requested_until": progress.requested_until,
        }

        def run_stats() -> dict[str, Any]:
            return {
                **request,
                "prompts": progress.prompts,
                "messages": progress.messages,
                "user_windows_queried": progress.user_windows_queried,
                "user_windows_skipped": progress.user_windows_skipped,
                "user_windows_empty": progress.user_windows_empty,
            }

        job = JobRun(job_name="backfill", status="running", stats=request)
        session.add(job)
        # Committed rather than only flushed, and that is the whole point of the
        # line: from here on this run exists on the record whatever becomes of
        # it. A flushed row lives inside whichever transaction happens to be
        # open, so one failed write later — which has to be rolled back before
        # this shared session will do anything else — used to take the run's own
        # history row down with it, and Run history then showed nothing at all
        # for a backfill that demonstrably ran.
        await session.commit()

        sem = asyncio.Semaphore(concurrency)
        write_lock = asyncio.Lock()

        async def do_user(uid: str) -> None:
            # Fill the whole requested [since0, now) range, skipping only windows
            # already fully covered by the span recorded on a PREVIOUS run. The
            # original span is held immutable for the skip test; the run's own
            # progress is tracked separately so mutating it can't collapse the gap
            # detection mid-loop.
            orig_earliest = covered_earliest.get(uid)
            orig_latest = covered_latest.get(uid)
            run_earliest = orig_earliest
            run_latest = orig_latest
            for win_start, win_end in iter_windows(since0, now, window_days):
                if _cancel.is_set():
                    return
                already_covered = (
                    orig_earliest is not None
                    and orig_latest is not None
                    and win_start >= orig_earliest
                    and win_end <= orig_latest
                )
                if already_covered:
                    progress.user_windows_skipped += 1
                    continue
                # **The slot is held across the write, not just the fetch, and
                # that is what bounds this run's memory.** Released after the
                # fetch, the semaphore limits how many people are being *read*
                # at once but not how many fetched windows are being *held*: a
                # task that has its rows then queues at ``write_lock``, which is
                # one lock over one session, so writes are serial while fetches
                # are not. Every task that is ahead of itself sits in that queue
                # holding a full window of messages, each prompt row carrying
                # the whole Graph envelope in ``raw_json``. On the 25,000-person
                # load test that is five windows each for 25,000 people, all
                # created at once, against writes that happen one at a time
                # (issue #94).
                #
                # Held across both, at most ``concurrency`` windows are *in
                # flight*. That is not the same as at most ``concurrency``
                # windows being *alive*, and an earlier version of this comment
                # claimed that it was. ``rows`` is an ordinary local, so a task
                # that finishes one window and goes round the loop is still
                # holding it while it waits for its next slot — and
                # ``asyncio.Semaphore`` is FIFO, so every person completes
                # window 1 before anybody starts window 2. At 25,000 people over
                # 30 days that is 25,000 parked frames each keeping a whole
                # window of Graph envelopes alive. One parked window measured
                # 52.4 KB, so the total is about 1.2 GB — arithmetic from a
                # measured window, not a measured total, and nothing has yet
                # re-run the load test with this fix in it (issue #94). The
                # ``del`` at the bottom of this loop is what actually makes the
                # bound above true.
                #
                # It does couple fetch to write, so against a real tenant, where
                # a fetch is slow and a write is quick, ``INGEST_CONCURRENCY`` is
                # the dial that buys back the overlap this gives up.
                async with sem:
                    # One query per user/window, not per page or HTTP retry.
                    progress.user_windows_queried += 1
                    rows, empty = await fetch_messages(graph, uid, win_start, win_end)
                    if isinstance(rows, FetchedMessages):
                        rows.tenant_id = config.tenant_id
                    if empty:
                        progress.user_windows_empty += 1
                    async with write_lock:
                        # **This window is written through its own session, not
                        # the run's.** Sharing one session meant one person's
                        # bad write left a transaction nobody else could get out
                        # of: every later writer was told its own statement had
                        # failed, and the run's ``job_runs`` row — which lives on
                        # that same session — could not record the outcome
                        # either. Catching the failure and rolling back here
                        # covered the ordinary case, but not the two that
                        # actually cost us: a rollback that itself fails, and
                        # cancellation, which is a ``BaseException`` and walks
                        # straight past ``except Exception`` leaving the
                        # transaction open behind it (issue #102).
                        #
                        # A session per window closes all of that: whatever goes
                        # wrong, the broken transaction leaves with the ``async
                        # with`` and nothing outside this window ever sees it.
                        #
                        # ``write_lock`` deliberately stays. It is held around
                        # the session, so exactly one of these is open at a time
                        # and the connection pool sees no more load than before.
                        # Dropping it would let windows write in parallel, which
                        # is a performance change with its own hazard — two
                        # ``ON CONFLICT DO UPDATE`` statements touching the same
                        # rows in different orders deadlock — and nothing has
                        # measured either half. That stays on issue #102.
                        async with session_factory() as write_session:
                            stored = await store_messages(write_session, rows)
                            await record_spans(write_session, [(uid, win_start, win_end)])
                            from worker.usage_reconcile import record_read
                            await record_read(write_session, tenant_id=config.tenant_id or "", source="history", account_id=uid,
                                started_at=win_start, ended_at=win_end, fetched_at=now, records=len(rows))
                            # Expand the *persisted* covered span to include
                            # this window.
                            #
                            # These two are widened *before* the commit that
                            # makes them true, which is only safe because a
                            # failed window kills this whole task: there is no
                            # ``try``/``continue`` anywhere in this loop, so a
                            # window that raises never lets a *later* window run
                            # for the same person. **Anyone adding per-window
                            # retry here must move this widening below
                            # ``write_session.commit()``** — otherwise a later
                            # successful window records a covered span whose
                            # earlier end was never actually stored, and the
                            # next run skips reading it.
                            run_earliest = (
                                win_start
                                if run_earliest is None
                                else min(run_earliest, win_start)
                            )
                            run_latest = (
                                win_end
                                if run_latest is None
                                else max(run_latest, win_end)
                            )
                            await bulk_upsert(
                                write_session,
                                IngestState,
                                [
                                    {
                                        "key": f"backfill:{uid}",
                                        "watermark": run_latest,
                                        "last_status": "ok",
                                        "last_run_at": now,
                                    },
                                    {
                                        "key": f"backfillstart:{uid}",
                                        "watermark": run_earliest,
                                        "last_status": "ok",
                                        "last_run_at": now,
                                    },
                                ],
                                index_elements=["key"],
                                update_keys=["watermark", "last_status", "last_run_at"],
                            )
                            await write_session.commit()
                        progress.prompts += stored["prompts"]
                        progress.messages += stored["messages"]
                        progress.updated_at = datetime.now(timezone.utc).isoformat()
                # Let this window go before queueing for the next one, rather
                # than carrying it in this frame for the whole backfill. The
                # daily collection learned the same lesson at
                # ``worker.ingest`` → ``del results``; this is the backfill's
                # copy of it, and the reason the semaphore above bounds memory
                # rather than merely bounding throughput (issue #94).
                del rows, stored
            async with write_lock:
                progress.users_done += 1

        try:
            # ``return_exceptions=True`` is load-bearing, and not for the obvious
            # reason. Without it the first person who fails re-raises here *while
            # the others are still running*, the handler below then commits, and
            # the ``async with`` closes this shared session underneath a task
            # that is mid-write. SQLAlchemy reports that as
            # ``IllegalStateChangeError: Method 'close()' can't be called here``
            # — a message about the close rather than about the read that failed
            # — and it destroyed a 30-day load test four hours in (issue #102).
            #
            # Collecting the results instead means gather waits for every task,
            # so there is never a live sibling at the moment this session is
            # closed, and one person Graph will not answer for costs that person
            # rather than all of them.
            #
            # What it does *not* do on its own is protect this session from a
            # task that dies mid-write. That is now handled where the writing
            # happens — each window commits through its own session — so a task
            # can fail, or be cancelled, without leaving a broken transaction
            # here for the run's own ``job_runs`` row to trip over.
            results = await asyncio.gather(
                *(do_user(uid) for uid in user_ids), return_exceptions=True
            )
            failures: list[BaseException] = []
            for result in results:
                if isinstance(result, asyncio.CancelledError):
                    # Not a per-person failure. The event loop is shutting this
                    # run down, and recording it as "partly done" would report a
                    # run that never finished as one that mostly worked.
                    raise result
                if isinstance(result, BaseException):
                    failures.append(result)
            cancelled = _cancel.is_set()
            progress.status = _run_status(len(user_ids), len(failures), cancelled)
            progress.detail = _failure_summary(failures) or progress.detail
            job.status = progress.status
            stats = {**run_stats(), "cancelled": cancelled}
            if failures:
                stats["users_failed"] = len(failures)
                stats["errors"] = _distinct_errors(failures)
                # ``error`` is the key Run history lifts into its Detail column.
                stats["error"] = _failure_summary(failures)
            job.stats = stats
            job.finished_at = datetime.now(timezone.utc)
            progress.updated_at = job.finished_at.isoformat()
            await session.commit()
            from worker.derive import derive_quietly

            stats["analysis"] = await derive_quietly(session_factory, logger=logger)
            job.stats = dict(stats)
            await session.commit()
            logger.info("Backfill %s: %s", progress.status, stats)
            return stats
        except Exception as exc:  # noqa: BLE001 - persisted for observability
            # The session itself may be what failed, in which case it would
            # refuse the commit below as well and the run would end with no
            # outcome recorded anywhere at all. Rolling back first costs
            # nothing — the only uncommitted work is the few lines above — and
            # makes writing the outcome possible even when the database was the
            # fault. The row survives it, having been committed when the run
            # started.
            await session.rollback()
            progress.status = "failed"
            # Label, not message, in both: the detail is shown on the backfill
            # panel and the stats are stored on the run
            # (``docs/specs/prompts-only-retention.md``).
            safe = safe_error(exc)
            progress.detail = safe
            job.status = "failed"
            job.stats = {**run_stats(), "error": safe}
            job.finished_at = datetime.now(timezone.utc)
            await session.commit()
            # The label, not a traceback: a Graph refusal's body quotes the
            # request and a database error's representation carries the
            # statement's bound parameters, so a traceback would put back what
            # the two lines above withhold. Given up deliberately, and the cost
            # is ours — a bug in this handler is harder to place from the log
            # alone.
            logger.error("Backfill failed: %s", safe)
            raise
        finally:
            if owns_graph and graph is not None:
                await graph.aclose()
