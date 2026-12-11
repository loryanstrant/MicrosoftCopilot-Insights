"""Async SQLAlchemy engine and session factory shared by the API and worker."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from shared.config import settings


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


def _pool_options() -> dict[str, Any]:
    """Connection-pool sizing, for the engines that have a pool worth sizing.

    Left to SQLAlchemy's default this is five connections plus ten overflow,
    which was ample while a request used exactly one of them at a time. It is
    not ample now: :func:`gather_reads` lets one page hold a connection per
    question it is asking, and the Administration page asks eleven. Two people
    opening that page at once would have queued against a ceiling of fifteen
    and then raised a timeout at whoever was third — trading a slow page for a
    broken one.

    The arithmetic these two numbers are sized against: one API process (the
    image runs ``uvicorn`` with no ``--workers``) and one worker process, each
    with its own engine, against PostgreSQL's own default of 100 connections.
    Ten held plus twenty more under a burst is thirty apiece, so the ceiling is
    sixty of the hundred and forty are left — enough for a ``psql`` session
    while somebody is diagnosing something, and for a second API process if
    this is ever run with one.

    Sixty is a burst ceiling, not a resting figure. ``pool_size`` is what the
    process keeps; overflow connections are opened only while more questions
    are in flight than the pool holds, and closed again afterwards. At rest
    this is ten and ten. Both are settings rather than constants precisely so a
    deployment with a different database, or more API processes, can be told
    the real numbers instead of being stuck with these.

    SQLite is excluded deliberately rather than by accident: its async driver
    is not pooled the same way, and the arguments below are rejected outright
    by the pool class SQLAlchemy picks for it.
    """
    if settings.database_url.startswith("sqlite"):
        return {}
    return {
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
    }


engine: AsyncEngine = create_async_engine(
    settings.database_url,
    echo=False,
    pool_pre_ping=True,
    future=True,
    **_pool_options(),
)

SessionLocal: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an async session with commit/rollback handling."""
    async with SessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def reads_run_concurrently() -> bool:
    """Whether :func:`gather_reads` will actually run its jobs side by side.

    False on SQLite, and this is the honest reason rather than a convenience:

    * **SQLite would gain nothing.** It is one file with one writer and no
      parallel query execution, so handing it four connections makes it do the
      same four scans in the same order, with lock contention added.
    * **The test suite would change meaning.** Dozens of tests call the report
      functions directly, passing the session they seeded through, and most of
      them never commit — ``tests/test_leaderboards.py`` commits once across
      eight such calls. Data that is pending on one session is invisible to
      every other session by definition, so a fan-out onto fresh sessions would
      not make those tests fail honestly, it would make them read an empty
      database. The gate keeps the thing they are testing — the SQL and its
      arithmetic — exactly as it was.

    The concurrent path is therefore not exercised by the SQLite suite, so two
    other things cover it: ``tests/test_gather_reads.py`` forces it on and
    checks both paths return the identical answer, and CI's *pages on
    PostgreSQL* job drives every page through a real PostgreSQL.
    """
    return engine.dialect.name != "sqlite"


async def gather_reads(
    session: AsyncSession,
    *jobs: Callable[[AsyncSession], Awaitable[Any]],
) -> list[Any]:
    """Run independent read-only queries at the same time, a session each.

    The pages this product is slowest on are not slow because any one question
    is slow. Each asks the database four to eleven separate questions, none of
    which needs another's answer, and asks them one after another — so the page
    takes the *sum* of them when it could take the longest (issue #93).

    Each job is handed its own :class:`AsyncSession`, because a single session
    is one connection with one conversation in flight: asking it two things at
    once raises rather than parallelising. The jobs must therefore be
    **read-only and self-contained** — a job that wrote would be writing in a
    transaction nothing else in the request can see or commit.

    Results come back in the order the jobs were given, never in the order they
    finished, so a caller unpacks them positionally and nothing depends on
    which question the database answered first.

    **If any job raises, every other job is cancelled and waited for before the
    exception propagates**, which is what the serial code did and what this did
    not (issue #110). ``asyncio.gather`` re-raises the first failure
    immediately and leaves its siblings running: a page that failed on one of
    its eleven questions used to return an error to the reader while the other
    ten carried on querying, each holding a pooled connection, into a request
    that no longer existed. Cancelling only *asks* a task to stop, so each one
    is awaited afterwards — until a job has finished unwinding, its session is
    still open. Catching ``BaseException`` rather than ``Exception`` covers the
    case where the request itself was cancelled, which is the one most likely
    to leave work behind.

    One limit, named rather than papered over: a *second* cancellation arriving
    while the cleanup is waiting cuts that wait short, and a job may then be
    left part-way through unwinding. The fix for that is a wait nothing can
    interrupt, which trades a rare leaked session for a shutdown that can hang
    on a job declining to stop — a worse failure, and a harder one to diagnose.
    So the wait is interruptible, and this paragraph is the record of why.

    **A job returns finished data, never a live cursor.** Its session is closed
    the moment it returns, so a ``Result`` or ``ScalarResult`` handed back
    unconsumed is a cursor over a connection that has gone: call ``.one()``,
    ``.all()`` or ``.scalar()`` inside the job. Returning ORM rows *is* allowed
    here, and for one specific reason rather than in general — nothing in
    ``shared/models.py`` declares a ``relationship``, so every attribute of
    every model is a column the query has already loaded, and reading one back
    in the request needs no connection. The day a relationship is added to that
    file, this paragraph stops being true and the jobs returning model
    instances have to start returning plain values instead.
    """
    if not reads_run_concurrently():
        return [await job(session) for job in jobs]

    async def run(job: Callable[[AsyncSession], Awaitable[Any]]) -> Any:
        async with SessionLocal() as own:
            return await job(own)

    tasks = [asyncio.create_task(run(job)) for job in jobs]
    try:
        return list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
