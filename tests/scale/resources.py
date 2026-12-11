"""What the run cost the machine: memory while it ran, and storage afterwards.

Two of ``docs/scale-test.md``'s pass criteria were measured by nothing until
now, and ``docs/scale-results.md`` said so in as many words: *worker memory,
peak and flatness* ("not instrumented; the harness measures rows and time
only") and *database size per 1,000 users per month* ("not recorded; the smoke
run uses SQLite, not Postgres"). This module is those two figures.

**Memory is read from the kernel, not estimated.** ``/proc/self/status`` keeps
``VmRSS`` — resident memory right now — and ``VmHWM`` — the highest it has ever
been for this process. The peak therefore cannot be missed between samples,
however coarse the sampling is, and the samples are only there to answer the
other half of the criterion: whether memory is *flat* across the run or grows
with every person collected.

**Size is asked of the database itself.** Postgres is asked
``pg_database_size``, which counts the tables, their indexes and their TOAST
storage — the whole on-disk footprint a deployment has to provision for, not
the sum of row widths. SQLite is asked for its page count, which is the same
question in its own terms. The figure the Installation Guide needs is per 1,000
users per month, so it is divided by both here rather than by hand later.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text

#: Read once per sample; the file is a few hundred bytes of plain text.
_STATUS = "/proc/self/status"


def _kb(field_name: str) -> float:
    """One ``VmSomething`` line from ``/proc/self/status``, in kilobytes.

    Returns 0.0 where the file or the field does not exist rather than raising:
    this is instrumentation, and a run that collected 4 million messages should
    not fail at the last moment because it was asked about memory on a kernel
    that reports it differently. A zero in the report reads as "not measured
    here", which is the truth in that case.
    """
    try:
        with open(_STATUS, encoding="utf-8") as fh:
            for line in fh:
                if line.startswith(field_name):
                    return float(line.split()[1])
    except OSError:
        return 0.0
    return 0.0


def rss_mb() -> float:
    """Resident memory right now, in megabytes."""
    return _kb("VmRSS:") / 1024.0


def peak_rss_mb() -> float:
    """The highest resident memory this process has reached, in megabytes.

    ``VmHWM`` is the kernel's own high-water mark, so this is exact even if the
    peak happened between two samples.
    """
    return _kb("VmHWM:") / 1024.0


def reset_peak_rss() -> bool:
    """Set the kernel's high-water mark back to resident memory right now.

    ``VmHWM`` is the highest the *process* has ever been, and a process that
    runs five fault profiles one after another — which is what
    ``tests/scale/test_smoke.py`` does — would otherwise report the first
    profile's spike as every later profile's peak. Writing ``5`` to
    ``/proc/self/clear_refs`` is the documented way to reset it (Linux 4.0 and
    later), and it is the only way: the mark cannot be scoped to part of a
    process's life any other way.

    Returns whether it worked, because it must not be assumed: a kernel or a
    sandbox that refuses the write leaves the mark where it was, and a peak
    carried over from earlier work is exactly the sort of figure that reads as
    a measurement without being one.
    """
    try:
        with open("/proc/self/clear_refs", "w", encoding="utf-8") as fh:
            fh.write("5")
    except OSError:
        return False
    return True


@dataclass
class MemoryWatch:
    """Resident memory sampled while the run works.

    The peak comes from the kernel's high-water mark, reset as the watch starts
    so it belongs to this run and not to whatever ran before it in the same
    process; the samples answer "flat, or growing with the tenant?".
    ``growth_mb`` compares the first and last thirds of the run rather than
    first and last sample, because a single sample at either end lands wherever
    a garbage collection happened to be.
    """

    every_seconds: float = 2.0
    samples: list[tuple[float, float]] = field(default_factory=list)
    #: Whether the kernel let the high-water mark be reset when this watch
    #: started. False means ``peak_mb`` falls back to the samples, which can
    #: miss a spike between two of them — the report says so rather than
    #: presenting a sampled figure as the kernel's exact one.
    peak_is_exact: bool = False
    _task: asyncio.Task | None = None
    _started: float = 0.0

    async def _loop(self) -> None:
        while True:
            self.samples.append((time.monotonic() - self._started, rss_mb()))
            await asyncio.sleep(self.every_seconds)

    def start(self) -> None:
        self._started = time.monotonic()
        self.peak_is_exact = reset_peak_rss()
        self.samples.append((0.0, rss_mb()))
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        self.samples.append((time.monotonic() - self._started, rss_mb()))

    @property
    def peak_mb(self) -> float:
        """The highest resident memory this run reached.

        The kernel's mark where it could be reset for this run, and the highest
        sample otherwise — never the kernel's mark unreset, which would belong
        partly to whatever ran before.
        """
        if self.peak_is_exact:
            return peak_rss_mb()
        return max((mb for _, mb in self.samples), default=0.0)

    @property
    def growth_measured(self) -> bool:
        """Whether the run was long enough for flatness to mean anything.

        Six samples is twelve seconds of work. Below that there is no trend to
        read, and a run that reported "flat" on two samples would be inventing
        the one figure the criterion turns on.
        """
        return len(self.samples) >= 6

    @property
    def growth_mb(self) -> float:
        """Last third's average resident memory minus the first third's.

        Near zero is the criterion being met: the work is streamed, not
        accumulated. A figure close to the peak means something is being kept
        per person. Zero when ``growth_measured`` is false — which is not the
        same claim, and the report distinguishes them.
        """
        if not self.growth_measured:
            return 0.0
        third = max(1, len(self.samples) // 3)
        first = sum(mb for _, mb in self.samples[:third]) / third
        last = sum(mb for _, mb in self.samples[-third:]) / third
        return last - first


@dataclass
class DatabaseSize:
    """How much room the collected data takes, and what that is per 1,000 per month."""

    backend: str = ""
    total_bytes: int = 0
    #: The tables and their indexes, without the engine's own fixed overhead —
    #: a freshly created PostgreSQL database is already several megabytes of
    #: system catalogue before a single row is stored. The whole-database figure
    #: is what has to be provisioned; this is what *grows* with the tenant, and
    #: it is the one the per-1,000-users arithmetic can honestly be done on.
    data_bytes: int = 0
    biggest_tables: list[tuple[str, int]] = field(default_factory=list)
    users: int = 0
    days: int = 0

    @property
    def per_1000_users_per_month_bytes(self) -> float:
        """The Installation Guide's figure.

        A month is 30 days, which is also the window the full run collects, so
        for a standard run this divides by one month and the arithmetic is only
        the per-1,000-users part. It is written as a division anyway so a run
        over a different window still reports a comparable number.

        Derived from the data rather than the whole database, because the
        engine's fixed overhead does not repeat per thousand people: including
        it makes a small run look enormous per user and a large one look
        slightly generous, and neither is the number an administrator wants.
        """
        if not self.users or not self.days:
            return 0.0
        return self.data_bytes / (self.users / 1000.0) / (self.days / 30.0)

    def lines(self) -> list[str]:
        per = self.per_1000_users_per_month_bytes / 1024**2
        out = [
            f"  backend                  {self.backend}",
            f"  whole database           {self.total_bytes / 1024**3:,.2f} GB "
            f"({self.total_bytes:,} bytes)",
            f"  the collected data       {self.data_bytes / 1024**3:,.2f} GB "
            "(tables and indexes, without the engine's fixed overhead)",
            f"  per 1,000 users / month  {per:,.0f} MB of collected data",
        ]
        for name, size in self.biggest_tables:
            out.append(f"    {name:<22}{size / 1024**2:>10,.0f} MB")
        return out


async def measure_database(
    session_factory: Any, *, users: int, days: int
) -> DatabaseSize:
    """Ask the database how big it is, in its own terms.

    Postgres and SQLite answer different questions with different SQL, and
    neither answer is guessed from row counts: the point of the figure is the
    space an administrator has to provision, which includes every index and
    every page the engine has allocated.
    """
    from shared.config import settings

    url = settings.database_url
    size = DatabaseSize(users=users, days=days)
    async with session_factory() as session:
        if url.startswith("postgresql"):
            size.backend = "PostgreSQL"
            size.total_bytes = int(
                await session.scalar(text("SELECT pg_database_size(current_database())"))
                or 0
            )
            rows = await session.execute(
                text(
                    "SELECT c.relname, pg_total_relation_size(c.oid) AS bytes "
                    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relkind = 'r' "
                    "ORDER BY bytes DESC"
                )
            )
            every_table = [(name, int(b)) for name, b in rows.all()]
            size.data_bytes = sum(b for _, b in every_table)
            size.biggest_tables = every_table[:8]
        else:
            size.backend = "SQLite"
            pages = int(await session.scalar(text("PRAGMA page_count")) or 0)
            page_size = int(await session.scalar(text("PRAGMA page_size")) or 0)
            size.total_bytes = pages * page_size
            # SQLite's file *is* the tables: there is no separate catalogue of
            # any size to discount.
            size.data_bytes = size.total_bytes
    return size
