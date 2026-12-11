"""Fail a collection against a real PostgreSQL and check what it left behind.

**Why this exists.** The suite runs on SQLite (``tests/conftest.py`` forces it,
so no database server is needed) and every deployment runs PostgreSQL. The two
behave differently in exactly the way that matters here: PostgreSQL aborts the
**whole transaction** when a statement fails and refuses every statement after
it, while SQLite leaves the transaction usable. Measured on 2026-11-22 against
PostgreSQL 16 and against the suite's SQLite, in both directions.

So the bug this guards (issue #94) cannot be reproduced by the suite at all:

* the collection wrote everything in one transaction and committed at the end,
  so a write failure anywhere discarded every person already collected;
* the ``except`` that records the failure in ``job_runs`` committed into that
  aborted transaction, which raises ``InternalError`` — and **that** exception
  travelled out in place of the real one, so Run history showed no failed run
  and the log named the wrong cause.

A third measured detail is why the fix verifies rather than assumes: in an
aborted transaction with nothing pending, PostgreSQL answers ``COMMIT`` with
``ROLLBACK``. It succeeds silently and discards everything, so a commit that did
not raise is not evidence that anything was stored.

This drives a real collection with a fake Graph, makes the second person's write
fail with a genuine database error, and checks all three. It cleans up after
itself and can be run twice.

Run it (CI does, in the PostgreSQL job):

    DATABASE_URL=postgresql+psycopg://user:pw@host:5432/db \\
        python tests/ingest_on_postgres.py
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
# Run as a script rather than through pytest, so neither the project nor this
# directory is on the path yet.
for _path in (str(_ROOT), str(_HERE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("RUN_MIGRATIONS_ON_STARTUP", "false")
os.environ.setdefault("ADMIN_USERNAME", "")
os.environ.setdefault("ADMIN_PASSWORD", "")
if not os.environ.get("FERNET_KEY"):
    from cryptography.fernet import Fernet

    os.environ["FERNET_KEY"] = Fernet.generate_key().decode()

#: Named so this check's own rows can be found and removed again.
JOB_NAME = "postgres-failure-check"

#: The two people ``tests.test_ingest._fake_graph`` hands out, and the
#: conversations their messages belong to.
PEOPLE = ("user-1", "user-2")
CONVERSATIONS = ("19:a", "19:b", "19:c")


async def _clean(session) -> None:
    """Remove everything this check writes, so it can run again."""
    from sqlalchemy import delete

    from shared.models import (
        CollectionCoverage,
        Conversation,
        EntraUser,
        IngestState,
        JobRun,
        LicensedUser,
        Message,
    )

    await session.execute(delete(CollectionCoverage).where(CollectionCoverage.user_id.in_(PEOPLE)))
    await session.execute(delete(Message).where(Message.user_id.in_(PEOPLE)))
    await session.execute(
        delete(Conversation).where(Conversation.conversation_id.in_(CONVERSATIONS))
    )
    from worker.replay import state_key
    from tests.test_ingest import _config
    await session.execute(
        delete(IngestState).where(IngestState.key.in_(
            [f"copilot:{uid}" for uid in PEOPLE] +
            [state_key("history", _config().tenant_id, uid) for uid in PEOPLE]))
    )
    await session.execute(delete(LicensedUser).where(LicensedUser.user_id.in_(PEOPLE)))
    await session.execute(delete(EntraUser).where(EntraUser.user_id.in_(PEOPLE)))
    await session.execute(delete(JobRun).where(JobRun.job_name == JOB_NAME))
    await session.commit()


async def main() -> int:
    url = os.environ.get("DATABASE_URL", "")
    if not url.startswith("postgresql"):
        print(
            "DATABASE_URL is not a PostgreSQL database, so this check would "
            "prove nothing — SQLite aborts no transactions. Point it at one.\n"
            f"  it is currently: {url.split('://')[0] or '(unset)'}"
        )
        return 2

    from sqlalchemy import select, text
    from sqlalchemy.exc import ProgrammingError

    import shared.models  # noqa: F401  (register every table)
    import worker.ingest as ingest
    from shared.db import Base, SessionLocal, engine
    from shared.models import CollectionCoverage, IngestState, JobRun, Message
    from tests.test_ingest import NOW, _config, _fake_graph

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with SessionLocal() as session:
        await _clean(session)

    # One person per chunk, so "the first chunk survived" is a statement about
    # a named person rather than about a boundary that two people never cross.
    ingest._WRITE_CHUNK = 1
    real_store = ingest.store_messages

    async def store_but_refuse_the_second_person(sess, rows):
        if rows and rows[0]["user_id"] == "user-2":
            # A genuine database error, not a raised Python one: it is the
            # database aborting the transaction that this check is about.
            await sess.execute(text("SELECT 1 FROM a_table_that_does_not_exist"))
        return await real_store(sess, rows)

    ingest.store_messages = store_but_refuse_the_second_person

    escaped: BaseException | None = None
    try:
        await ingest.run_ingest(
            SessionLocal,
            graph=_fake_graph(),
            config=_config(),
            job_name=JOB_NAME,
            now=NOW,
        )
    except BaseException as exc:  # noqa: BLE001 - the point of the check
        escaped = exc
    finally:
        ingest.store_messages = real_store

    problems: list[str] = []

    def check(ok: bool, good: str, bad: str) -> None:
        if ok:
            print(f"  ● {good}")
        else:
            problems.append(bad)
            print(f"  ○ {bad}")

    check(
        isinstance(escaped, ProgrammingError),
        "the error that came out is the write that failed",
        "the error that came out is not the write that failed: "
        f"{type(escaped).__name__}: {str(escaped)[:120]}",
    )

    async with SessionLocal() as s:
        stored = set(
            (await s.execute(select(Message.user_id).distinct())).scalars().all()
        )
        check(
            "user-1" in stored,
            "the person collected before the failure is still stored",
            "the person collected before the failure was discarded with it",
        )
        check(
            "user-2" not in stored,
            "the person whose write failed stored nothing",
            "the person whose write failed stored rows anyway",
        )

        # Only this check's own two keys: the database it runs against is not
        # required to be empty, and reporting somebody else's watermarks would
        # bury the answer.
        ours = [f"copilot:{uid}" for uid in PEOPLE]
        marked = set(
            (await s.execute(select(IngestState.key).where(IngestState.key.in_(ours))))
            .scalars()
            .all()
        )
        check(
            "copilot:user-1" in marked and "copilot:user-2" not in marked,
            "only the person who was stored is marked as collected",
            "the watermarks do not match what was stored, so the next run "
            f"resumes in the wrong place: {sorted(marked)}",
        )

        from worker.replay import state_key
        replay_keys = {uid: state_key("history", _config().tenant_id, uid) for uid in PEOPLE}
        replayed = set((await s.scalars(select(IngestState.key).where(
            IngestState.key.in_(replay_keys.values())))).all())
        check(replayed == {replay_keys["user-1"]},
            "only the successfully stored person has a replay checkpoint",
            "replay checkpoints claim a failed or discarded write succeeded")

        coverage_owners = set((await s.execute(select(CollectionCoverage.user_id).where(
            CollectionCoverage.user_id.in_(PEOPLE)
        ))).scalars().all())
        check(
            coverage_owners == {"user-1"},
            "only the successfully stored person has collection coverage",
            "collection coverage claims a failed or discarded write succeeded",
        )

        runs = (
            (await s.execute(select(JobRun).where(JobRun.job_name == JOB_NAME)))
            .scalars()
            .all()
        )
        check(
            len(runs) == 1,
            "the run is recorded once",
            f"the run is recorded {len(runs)} times, not once",
        )
        failed = [r for r in runs if r.status == "failed"]
        check(
            bool(failed),
            "Run history shows the collection failed",
            "Run history shows no failed run, so nobody is told collection stopped",
        )
        if failed:
            check(
                bool((failed[0].stats or {}).get("error")),
                "the recorded run says what went wrong",
                "the recorded run has no error in it",
            )

        await _clean(s)

    print()
    if problems:
        print(f"{len(problems)} thing(s) a failed collection got wrong on PostgreSQL:")
        for note in problems:
            print(f"  {note}")
        return 1
    print(
        "A failed collection keeps what it already stored, records the failure "
        "in Run history, and raises the real error."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
