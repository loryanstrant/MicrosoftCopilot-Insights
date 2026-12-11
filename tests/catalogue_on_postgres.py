"""Build the catalogue's label tally against a real PostgreSQL, with rows in it.

**Why this exists.** The suite runs on SQLite (``tests/conftest.py`` forces it,
so no database server is needed) and every deployment runs PostgreSQL. The two
are not interchangeable, which is the whole reason ``tests/pages_on_postgres.py``
exists — but that check walks the pages a browser can ask for, and the catalogue
is not one of them. It is rebuilt by the worker, so nothing in the page walk ever
reaches :func:`worker.catalogue.label_stats` and nothing in CI ever opened a real
PostgreSQL connection for the statement behind it.

That statement is worth running for itself (issue #94). It is a **left outer
join** streamed with ``yield_per``, and both halves of that are load-bearing:

* the join is outer because an analysis row can outlive the conversation it was
  about — ``ConversationAnalysis.conversation_id`` carries no foreign key, and
  clearing demo data leaves analyses behind, which is what
  :func:`worker.catalogue.prune` is for. Such a row still counts towards its
  label, with nobody attached to it;
* ``yield_per`` asks psycopg for a server-side cursor. SQLite has no such thing,
  so the suite exercises the *shape* of the code and not the mechanism.

**It needs data, unlike the page walk.** A planning error would be caught by an
empty table; getting the join's answer wrong would not. So this writes a handful
of rows — including the orphan — reads the tally back, and removes them again, so
it can be run twice against the same database.

Run it (CI does, in the PostgreSQL job):

    DATABASE_URL=postgresql+psycopg://user:pw@host:5432/db \\
        python tests/catalogue_on_postgres.py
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

#: Prefixed so this check's own rows can be found and removed again, and so it
#: says nothing about a database that already has a tenant in it.
PREFIX = "pg-catalogue-check:"

#: Two people share a label and one of them does it twice, so "tasks" and
#: "people" cannot be confused for each other by a tally that got one wrong.
#: The fourth row is the orphan: analysed, with no conversation behind it.
#:
#: The labels name this check rather than describing real work, because the
#: database it runs against is not required to be empty — a tenant already in
#: there must not be able to land on the same label and change the count.
LABEL = "Pg catalogue check inbox review"
OTHER = "Pg catalogue check expense reconciliation"
CONVERSATIONS = (
    (f"{PREFIX}a", "person-1"),
    (f"{PREFIX}b", "person-2"),
    (f"{PREFIX}c", "person-1"),
    (f"{PREFIX}d", "person-2"),
)
ANALYSES = (
    (f"{PREFIX}a", LABEL, "summarise", "operations", "Reads the inbox."),
    (f"{PREFIX}b", LABEL, "summarise", "finance", "Reads the inbox too."),
    (f"{PREFIX}c", LABEL, "draft", "operations", "Reads the inbox again."),
    (f"{PREFIX}d", OTHER, "extract", "finance", "Matches the receipts."),
    # No conversation with this id is ever written. An inner join drops it.
    (f"{PREFIX}gone", LABEL, "summarise", "operations", "Collected, then deleted."),
)


async def _clean(session) -> None:
    """Remove everything this check writes, so it can run again."""
    from sqlalchemy import delete

    from shared.models import Conversation, ConversationAnalysis

    await session.execute(
        delete(ConversationAnalysis).where(
            ConversationAnalysis.conversation_id.like(f"{PREFIX}%")
        )
    )
    await session.execute(
        delete(Conversation).where(Conversation.conversation_id.like(f"{PREFIX}%"))
    )
    await session.commit()


async def main() -> int:
    url = os.environ.get("DATABASE_URL", "")
    if not url.startswith("postgresql"):
        print(
            "DATABASE_URL is not a PostgreSQL database, so this check would "
            "prove nothing — the suite already runs this on SQLite. Point it "
            "at one.\n"
            f"  it is currently: {url.split('://')[0] or '(unset)'}"
        )
        return 2

    import shared.models  # noqa: F401  (register every table)
    from shared.db import Base, SessionLocal, engine
    from shared.models import Conversation, ConversationAnalysis
    from worker.catalogue import label_key, label_stats

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with SessionLocal() as session:
        await _clean(session)
        for conversation_id, user_id in CONVERSATIONS:
            session.add(
                Conversation(conversation_id=conversation_id, user_id=user_id)
            )
        for conversation_id, use_case, task_type, function, summary in ANALYSES:
            session.add(
                ConversationAnalysis(
                    conversation_id=conversation_id,
                    status="ok",
                    use_case=use_case,
                    task_type=task_type,
                    business_function=function,
                    summary=summary,
                    model="pg-catalogue-check",
                )
            )
        await session.commit()

    problems: list[str] = []

    def check(ok: bool, good: str, bad: str) -> None:
        if ok:
            print(f"  ● {good}")
        else:
            problems.append(bad)
            print(f"  ○ {bad}")

    async with SessionLocal() as session:
        # The statement itself. A join PostgreSQL will not plan, or a cursor it
        # will not give us, fails here rather than in a deployment.
        try:
            groups = await label_stats(session)
        except Exception as exc:  # noqa: BLE001 - the point of the check
            print(f"  ○ the tally would not run on PostgreSQL: "
                  f"{type(exc).__name__}: {str(exc)[:200]}")
            async with SessionLocal() as s:
                await _clean(s)
            return 1

        counted = groups.get(label_key(LABEL))
        check(
            counted is not None,
            f"the tally found {LABEL!r}",
            f"the tally did not find {LABEL!r} at all",
        )
        if counted is not None:
            check(
                counted["tasks"] == 4,
                "the orphaned analysis still counts towards its label (4 tasks)",
                "the analysis whose conversation is gone was dropped: the label "
                f"counts {counted['tasks']} tasks, not 4 — the join went inner",
            )
            check(
                counted["people"] == {"person-1", "person-2"},
                "the owners came back from the join, and the orphan added nobody",
                f"the people behind the label are {sorted(counted['people'])}, "
                "not ['person-1', 'person-2']",
            )
            check(
                counted["types"]["summarise"] == 3 and counted["types"]["draft"] == 1,
                "the task types tallied the same as the rows written",
                f"the task types are {dict(counted['types'])}, not "
                "{'summarise': 3, 'draft': 1}",
            )

        other = groups.get(label_key(OTHER))
        check(
            other is not None and other["tasks"] == 1,
            "a second label is kept apart from the first",
            "the second label did not come back on its own",
        )

    async with SessionLocal() as session:
        await _clean(session)

    print()
    if problems:
        print(
            f"{len(problems)} thing(s) the catalogue's label tally got wrong on "
            "PostgreSQL that the SQLite suite cannot see:"
        )
        for note in problems:
            print(f"  {note}")
        return 1
    print(
        "The catalogue's label tally ran as one streamed outer join on "
        "PostgreSQL, and kept the analysis whose conversation is gone."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
