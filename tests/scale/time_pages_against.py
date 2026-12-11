"""Time every page against a database somebody else already populated.

``run.py`` collects a tenant and then times the pages against what it just
collected. That is the right thing when you are measuring collection, and the
wrong thing when you are measuring a page: filling a 25,000-person database
takes hours, so anybody who only wanted to know whether *Usage* still answers
in under three seconds wrote a throwaway driver against a database that was
already full, read the numbers off the terminal, and deleted the script. That
has now happened in every measurement wave this repository has recorded, and it
is why ``docs/scale-results.md`` holds tables that cannot be compared with each
other: no two waves measured the same way, and none of them can be run again.

**This is that driver, committed.** It is the same apparatus ``run.py`` uses —
the same ``time_pages``, the same request batches, the same real signed token
against the real ASGI app, the same median-and-worst-of-N arithmetic, the same
3-second target and the same 1-second target for *Your coaching* — with the
collection taken off the front. Point it at a full database, get the table.

    python tests/scale/time_pages_against.py postgresql+psycopg://…/scale

What it refuses to do, and why each refusal exists rather than a warning:

* **It never writes.** Not a seed, not a migration, not a row. This is enforced
  by the connection rather than by good intentions: the database URL is opened
  with PostgreSQL's ``default_transaction_read_only``, so a write does not
  happen and get noticed afterwards, it raises. The reason to be strict is that
  the database worth measuring is the one that took nine hours to fill, and it
  usually belongs to somebody else.
* **It refuses SQLite.** ``shared.db.reads_run_concurrently`` returns False on
  SQLite, so every page that asks its questions side by side would be timed
  asking them one after another — a figure about a code path the product does
  not run. The harness's own scratch default is a SQLite file, which makes this
  the single easiest way to publish a meaningless number.
* **It refuses a database with no data in it.** An empty database answers every
  page quickly and truthfully, and the resulting table reads exactly like a
  fast product.
* **It refuses a database missing the prompt indexes**, using the same gate as
  the harness (``run.REQUIRED_MESSAGE_INDEXES``) rather than a second copy of
  it. Those three indexes are created by raw SQL inside migrations 0026, 0027
  and 0029, so a database built from model metadata does not have them, and a
  page figure taken without them is a floor by an amount nobody measured. Two
  published tables in ``docs/scale-results.md`` had to be disowned for
  precisely this.

**And it reports the facts a figure needs to be quotable**: how many people,
conversations and messages were actually in the database, which migration head
it is at and whether that matches this checkout, which required indexes were
present, and how many rounds were run. A page timing without those is a number
with no units — the same page against a tenth of the data is a different
measurement, and it was reported as if it were not.

The table is printed and the same figures are written as JSON, in the shape
``run.py`` writes (``run.page_figures``), so the next wave diffs against this
one instead of describing it again.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

# Importable both as a script and under pytest, the same way ``run.py`` is: run
# as a script, nothing has put the repository root on the path yet.
_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent.parent
for _path in (str(_ROOT), str(_HERE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

#: Handed to libpq so the whole connection is read-only before the product's
#: first statement. Chosen over ``SET TRANSACTION READ ONLY`` per session
#: because the engine is built once at import time, inside ``shared.db``, and
#: nothing here gets a say in how each of its pooled connections begins.
READ_ONLY_OPTION = "-c default_transaction_read_only=on"

#: What the page figures are held to, restated here only so the JSON records
#: what the verdicts in the table meant. ``pages.report`` owns the arithmetic.
TARGET_SECONDS = 3.0
COACHING_TARGET_SECONDS = 1.0


# --- the guards ---------------------------------------------------------
class Refused(RuntimeError):
    """This database must not be measured, and the message says what to do.

    Its own class rather than ``RuntimeError`` so the tests can tell a refusal
    apart from the driver falling over, which is the difference between a guard
    that works and a guard that happens to crash.
    """


def redacted(url: str) -> str:
    """``url`` with any password removed, for printing and for the JSON.

    Every figure this writes names the database it came from, and a scratch
    database URL carries a password. SQLAlchemy's own renderer does the removal
    rather than a regex here, because a regex that is nearly right about URL
    parsing prints the credential it was supposed to hide.
    """
    from sqlalchemy.engine import make_url

    return make_url(url).render_as_string(hide_password=True)


def read_only_url(url: str) -> str:
    """``url`` rewritten so every connection it opens refuses to write.

    The option is added to the URL's query rather than to ``connect_args``
    because ``shared.db`` builds the engine from ``settings.database_url`` at
    import time and takes no arguments from a caller. If an ``options`` is
    already there, this one is appended to it rather than replacing it: the
    caller may have been setting a ``search_path``, and silently dropping that
    would point the measurement at a different schema.
    """
    from sqlalchemy.engine import make_url

    parsed = make_url(url)
    existing = parsed.query.get("options", "")
    if isinstance(existing, tuple):  # SQLAlchemy keeps repeats as a tuple
        existing = " ".join(existing)
    if READ_ONLY_OPTION in existing:
        return url
    combined = f"{existing} {READ_ONLY_OPTION}".strip()
    return parsed.set(query={**parsed.query, "options": combined}).render_as_string(
        hide_password=False
    )


def check_url(url: str) -> str:
    """Refuse a URL that cannot yield an honest figure; return the read-only one.

    Three refusals, in the order the mistakes actually get made:

    1. **Nothing given.** Measuring whatever ``DATABASE_URL`` happened to hold
       is how a figure gets attributed to the wrong database.
    2. **SQLite**, including the harness's own scratch default, for the reason
       in this module's docstring: concurrent reads are switched off there, so
       the pages would be timed doing something they do not do in a
       deployment.
    3. **Anything that is not PostgreSQL through psycopg.** This is not
       fussiness about drivers — the no-writes guarantee is a *PostgreSQL*
       connection option, and asyncpg does not even accept it under that name.
       A driver that quietly ignored it would leave this script claiming a
       guarantee it was not enforcing, which is worse than refusing.
    """
    if not (url or "").strip():
        raise Refused(
            "Give the database to measure, as an argument or in DATABASE_URL.\n"
            "  python tests/scale/time_pages_against.py "
            "postgresql+psycopg://user:password@host:5432/scale_db"
        )
    url = url.strip()
    scheme = url.split("://", 1)[0] if "://" in url else url
    if scheme.startswith("sqlite"):
        raise Refused(
            f"Refusing to time pages against SQLite ({scheme}).\n"
            "  shared.db.reads_run_concurrently() is False on SQLite, so every page "
            "that asks\n"
            "  its questions side by side would be timed asking them one at a time. "
            "The figure\n"
            "  would describe a code path the product does not run. The harness's own "
            "scratch\n"
            "  default is a SQLite file, so this is an easy one to do by accident.\n"
            "  Point this at the PostgreSQL database the data was collected into."
        )
    if scheme == "postgresql":
        # No async driver is implied by a bare scheme, and this project installs
        # psycopg rather than asyncpg, so say which one rather than letting
        # SQLAlchemy pick one that is not here.
        url = "postgresql+psycopg://" + url.split("://", 1)[1]
        scheme = "postgresql+psycopg"
    if scheme != "postgresql+psycopg":
        raise Refused(
            f"Refusing to measure through {scheme}.\n"
            "  The no-writes guarantee is PostgreSQL's own "
            f"default_transaction_read_only, passed as\n"
            f"  libpq options ({READ_ONLY_OPTION!r}). psycopg takes it; asyncpg does "
            "not accept it\n"
            "  under that name and would ignore it, leaving this script claiming a "
            "guarantee it\n"
            "  was not enforcing. Use postgresql+psycopg://."
        )
    return read_only_url(url)


def check_indexes(connection: Any) -> dict[str, bool]:
    """Refuse a database missing the prompt indexes; report which were there.

    The set of indexes and the reflection that looks for them are
    ``run.missing_message_indexes`` — the same gate the harness refuses to
    collect without — rather than a second copy here. A second copy is a second
    thing to keep up to date, and any of these indexes being wrong in one place
    is the exact failure the gate exists to prevent.
    """
    from tests.scale.run import REQUIRED_MESSAGE_INDEXES, missing_message_indexes

    missing = missing_message_indexes(connection)
    present = {name: name not in missing for name in sorted(REQUIRED_MESSAGE_INDEXES)}
    if missing:
        raise Refused(
            "This database is missing "
            f"{len(missing)} required index(es): {', '.join(sorted(missing))}.\n"
            "  They are partial indexes created by raw SQL inside migrations 0026, 0027 "
            "and 0029, so a\n"
            "  database built from model metadata does not have them. A page figure "
            "taken without\n"
            "  them is a floor by an amount nobody measured, and two tables in\n"
            "  docs/scale-results.md had to be disowned for exactly that.\n"
            "  Run the migrations on this database to head — alembic upgrade head — "
            "and measure\n"
            "  again. This script will not create them: it does not write to the "
            "database it\n"
            "  measures, and an index built now would also change the timing of the "
            "very run that\n"
            "  built it."
        )
    return present


def check_populated(counts: dict[str, int], where: str) -> None:
    """Refuse a database with nothing in it; the message names what the gate checks.

    Only ``conversations``, ``messages`` and ``licensed_people`` have to be nonzero to
    pass. An empty database answers every page quickly and honestly, and the table that
    comes out reads exactly like a fast product — which is the failure mode worth
    guarding, because nothing about it looks wrong. ``people`` (the directory count) is
    counted and shown alongside the others for context, but is not part of the gate: a
    directory count of zero with licensed people still present is odd, not a reason to
    refuse an otherwise-measurable database.
    """
    if counts.get("conversations") and counts.get("messages") and counts.get(
        "licensed_people"
    ):
        return
    raise Refused(
        f"Refusing to time pages against an empty database ({where}): conversations, "
        "messages\n"
        "  and licensed people must all be nonzero, and at least one is not.\n"
        "  Counted: "
        + ", ".join(f"{value:,} {name.replace('_', ' ')}" for name, value in counts.items())
        + ".\n"
        "  This script measures a database somebody else populated; it runs no "
        "seeding and no\n"
        "  migrations by design. Collect a tenant into it first —\n"
        "  python tests/scale/run.py --users 25000 --days 30 --no-pages — and point "
        "this at that\n"
        "  database afterwards."
    )


# --- the facts a figure needs to be quotable -----------------------------
#: Why the ``/dev/shm`` size is reported as unknown rather than filled in. A
#: module constant and not a field on ``Measured``, deliberately: it is the one
#: load-bearing sentence in this report that must never be edited into a claim,
#: and a field could be constructed with different wording — including wording
#: that quotes a number. Written into the saved JSON by ``as_json`` so a file
#: with a null size still explains itself to whoever reads it later.
DEV_SHM_UNKNOWN = (
    "PostgreSQL has no setting that reports /dev/shm's size, and this driver holds "
    "only a database connection, never shell access to the container, so it cannot "
    "be read from here. Run `df -h /dev/shm` inside the database's own container to "
    "see it."
)


@dataclass
class Measured:
    """What was measured, and everything needed to judge the figures.

    Every field here exists because a page figure was once quoted without it
    and turned out to mean something else: the counts because the same page
    against a tenth of the data is a different measurement, the migration head
    because a database behind this checkout is missing indexes the pages are
    written to use, the index flags because that was the floor two disowned
    tables were measured against, the rounds because the p95 is the worst
    of N while N is under twenty, and the collected span because a window
    measured against less history than it assumes is a floor nobody saw
    either — the same category of mistake as the two disowned tables, just
    asserted instead of measured.

    ``work_mem`` and ``dev_shm_bytes`` exist for the same reason the rest of
    this class does: measurement on 2026-11-23 proved both the server's sort
    budget and the container's ``/dev/shm`` size change page timings by whole
    seconds, so two saved runs could otherwise disagree with no way to tell
    why. They move together — raising ``work_mem`` while ``/dev/shm`` stays at
    Docker's 64 MB default makes pages fail outright with "could not resize
    shared memory segment … No space left on device" (``docs/scale-results.md``,
    2026-11-23, has the figures). ``dev_shm_bytes`` is always ``None``: Postgres
    has no setting that exposes it, and this driver holds only a database
    connection, never shell access to the container, so it is reported as
    unknown rather than guessed at or stood in for by a related setting. The
    sentence explaining that is ``DEV_SHM_UNKNOWN`` above, not a field here, so
    it cannot be set per run to something that claims more than this knows.
    """

    database: str = ""
    commit: str = ""
    rounds: int = 0
    window_days: int = 0
    people: int = 0
    licensed_people: int = 0
    conversations: int = 0
    messages: int = 0
    analysed_conversations: int = 0
    migration_head: str = ""
    repository_head: str = ""
    indexes: dict[str, bool] = field(default_factory=dict)
    persona_user_id: str = ""
    read_only_enforced: bool = False
    collected_from: date | None = None
    collected_to: date | None = None
    work_mem: str = ""
    dynamic_shared_memory_type: str = ""
    dev_shm_bytes: int | None = None

    @property
    def head_matches(self) -> bool:
        return bool(self.migration_head) and self.migration_head == self.repository_head

    @property
    def collected_days(self) -> int:
        """How many days the collected history actually spans; 0 if unknown."""
        if self.collected_from is None or self.collected_to is None:
            return 0
        return (self.collected_to - self.collected_from).days + 1

    def lines(self) -> list[str]:
        """The facts block, shapes and words rather than colour (``docs/ux.md``)."""
        indexes = "  ".join(
            f"{'●' if present else '○'} {name}" for name, present in self.indexes.items()
        )
        head = (
            f"● {self.migration_head}, the same as this checkout"
            if self.head_matches
            else f"◐ {self.migration_head}, and this checkout is at "
            f"{self.repository_head or 'an unknown head'} — indexes and columns from "
            "the\n                           migrations in between are NOT in the "
            "database that was measured"
        )
        if self.collected_from is None or self.collected_to is None:
            span = "○ unknown — no conversation carries a date to measure the span from"
        elif self.collected_days >= self.window_days:
            span = (
                f"● {self.collected_days} day(s) collected ({self.collected_from} to "
                f"{self.collected_to}), covers the {self.window_days}-day window asked "
                "for"
            )
        else:
            span = (
                f"◐ {self.collected_days} day(s) collected ({self.collected_from} to "
                f"{self.collected_to}), less than the {self.window_days}-day window "
                "asked for — both passes read a shorter history than the figures claim"
            )
        return [
            f"  database                 {self.database}",
            f"  code measured            {self.commit or 'unknown commit'}",
            f"  people                   {self.people:,} in the directory, "
            f"{self.licensed_people:,} with a Copilot licence",
            f"  conversations            {self.conversations:,}",
            f"  messages                 {self.messages:,}",
            f"  conversations analysed   {self.analysed_conversations:,}",
            f"  migration head           {head}",
            f"  required indexes         {indexes}",
            f"  rounds per page          {self.rounds}"
            + ("  (p95 is the worst round, not an interpolation)" if self.rounds < 20 else ""),
            f"  collected span           {span}",
            f"  filter window            last {min(14, self.window_days)} days of a "
            f"{self.window_days}-day window",
            "  wrote to the database    "
            + (
                "● nothing — the connection refuses writes"
                if self.read_only_enforced
                else "○ UNKNOWN — read-only was not confirmed"
            ),
            f"  work_mem                 {self.work_mem or 'unknown'} (the server's own "
            "sort budget, read with SHOW work_mem)",
            f"  shared memory type       {self.dynamic_shared_memory_type or 'unknown'} "
            "(the server's dynamic_shared_memory_type — related to /dev/shm, but "
            "not its size)",
            "  /dev/shm size            ○ unknown — " + DEV_SHM_UNKNOWN,
        ]


async def read_counts(session: Any) -> dict[str, int]:
    """How much data is actually in there: the four figures a page figure needs.

    Counted through the product's own models rather than hand-written SQL, so
    these count the tables the pages read rather than a table name that was
    right three migrations ago. Separate from :func:`read_facts` because this
    is what :func:`check_populated` judges, and the guard is worth being able
    to test without a PostgreSQL to hand.
    """
    from sqlalchemy import func, select

    from shared.models import Conversation, EntraUser, LicensedUser, Message

    async def count(model: Any) -> int:
        return int(await session.scalar(select(func.count()).select_from(model)) or 0)

    return {
        "people": await count(EntraUser),
        "licensed_people": await count(LicensedUser),
        "conversations": await count(Conversation),
        "messages": await count(Message),
    }


async def read_collected_span(session: Any) -> tuple[date | None, date | None]:
    """The earliest and latest ``conversation_date`` actually collected.

    The measured counterpart to the requested ``--window-days``: a database
    that only ever collected a week of history, read with the default 30-day
    window, must have that gap visible rather than assumed away. Read through
    the product's own model, like :func:`read_counts`, and able to be tested
    without a PostgreSQL to hand for the same reason that function is.
    ``None, None`` when no conversation carries a date — nullable in the model,
    so not impossible.
    """
    from sqlalchemy import func, select

    from shared.models import Conversation

    return (
        await session.execute(
            select(
                func.min(Conversation.conversation_date),
                func.max(Conversation.conversation_date),
            )
        )
    ).one()


async def read_facts(session: Any, *, rounds: int, window_days: int) -> Measured:
    """Read the counts, the migration head and the read-only state. Reads only."""
    from sqlalchemy import func, select, text

    from shared.models import ConversationAnalysis
    from tests.scale.run import repository_commit

    facts = Measured(rounds=rounds, window_days=window_days, commit=repository_commit())
    for name, value in (await read_counts(session)).items():
        setattr(facts, name, value)
    facts.analysed_conversations = int(
        await session.scalar(select(func.count()).select_from(ConversationAnalysis)) or 0
    )
    # The window asked for is only meaningful next to how much history was
    # actually collected, so that span is measured here rather than assumed —
    # in the same pass and the same session as the counts above, not a second
    # connection.
    facts.collected_from, facts.collected_to = await read_collected_span(session)
    facts.migration_head = str(
        await session.scalar(text("SELECT version_num FROM alembic_version")) or ""
    )
    facts.repository_head = _repository_head()
    # Asked of the connection rather than assumed from the URL: the option is
    # only a request until libpq has accepted it, and a guarantee that was
    # silently dropped is the one worth checking.
    facts.read_only_enforced = (
        str(await session.scalar(text("SHOW transaction_read_only"))).lower() == "on"
    )
    # Reported as the database reports them — ``SHOW`` rather than a parsed
    # ``pg_settings`` row — because the point is to match what an operator
    # would see typing the same command, not to normalise it into a unit this
    # driver picked. ``dev_shm_bytes`` is left at its default of ``None``:
    # Postgres has nothing that exposes the container's /dev/shm size, and this
    # driver only has a database connection, never shell access to the
    # container that holds it.
    facts.work_mem = str(await session.scalar(text("SHOW work_mem")) or "")
    facts.dynamic_shared_memory_type = str(
        await session.scalar(text("SHOW dynamic_shared_memory_type")) or ""
    )
    return facts


def _repository_head() -> str:
    """The migration head this checkout's ``alembic/`` would upgrade to.

    Read from the scripts, not from the database, because the comparison worth
    printing is "is the data behind the code". Empty string if Alembic cannot
    be asked, which is reported as unknown rather than as a match.
    """
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        config = Config()
        config.set_main_option("script_location", str(_ROOT / "alembic"))
        return str(ScriptDirectory.from_config(config).get_current_head() or "")
    except Exception:  # pragma: no cover - a checkout with no migrations
        return ""


async def apparatus_persona(session: Any) -> str:
    """The persona ``time_pages`` can be handed without writing a row.

    This is the one place where measuring read-only is genuinely awkward, so it
    is worth saying plainly what is going on. ``pages.time_pages`` needs an
    account with the organisation view to sign its token as, and it *creates or
    updates* one — ``app_users``, username ``scale-timing`` — before it times
    anything. That is one row, and it is apparatus rather than data, but it is
    still a write to a database this script promises not to write to.

    The way out is not a flag that permits the write. It is to hand
    ``time_pages`` exactly the values the account already holds, so SQLAlchemy's
    unit of work finds nothing changed and emits no UPDATE at all. That was
    observed against a real 620,709-conversation database rather than assumed,
    and the read-only connection is the backstop if SQLAlchemy's behaviour ever
    differs: the write raises instead of landing.

    So a database the harness has already timed can be timed again for nothing,
    and one that has never been timed is refused with instructions. There is
    deliberately no ``--force``: a flag that lets this write is a flag somebody
    will use against the database that took nine hours to fill.
    """
    from sqlalchemy import select

    from shared.models import AppUser, LicensedUser
    from tests.scale.pages import TIMING_USERNAME

    account = await session.scalar(
        select(AppUser).where(AppUser.username == TIMING_USERNAME)
    )
    advice = (
        "\n  The timing account is made by the harness itself, so a database that has "
        "been\n"
        "  through 'python tests/scale/run.py' already has it. On a database filled "
        "another\n"
        "  way, run the harness once against it with --no-pages, or create the account "
        "with\n"
        "  scripts/local_account.py giving it the organisation view, then measure."
    )
    if account is None:
        raise Refused(
            f"This database has no {TIMING_USERNAME!r} account, and creating one would "
            "be a write.\n"
            "  pages.time_pages signs its requests as a local account with the "
            "organisation view;\n"
            "  with no such account it would INSERT one, and this script does not write "
            "to the\n"
            "  database it measures." + advice
        )
    wrong = {
        name: getattr(account, name)
        for name, wanted in (("role", "admin"), ("view_scope", "org"))
        if getattr(account, name) != wanted
    }
    if wrong:
        raise Refused(
            f"The {TIMING_USERNAME!r} account is not set up the way time_pages needs "
            "it, and\n"
            "  correcting it would be a write: "
            + ", ".join(f"{name} is {value!r}" for name, value in wrong.items())
            + " (wanted role 'admin', view_scope 'org')." + advice
        )
    persona = str(account.persona_user_id or "")
    still_licensed = persona and await session.scalar(
        select(LicensedUser.user_id).where(LicensedUser.user_id == persona)
    )
    if not still_licensed:
        raise Refused(
            f"The {TIMING_USERNAME!r} account's persona "
            f"({persona or 'unset'}) is not a licensed person in\n"
            "  this database, so time_pages would overwrite it — a write. Without a "
            "persona who\n"
            "  was actually collected, 'Your coaching' would be timed against an empty "
            "page and\n"
            "  report a figure that means nothing." + advice
        )
    return persona


# --- the run ------------------------------------------------------------
def summary(timings: list[Any], facts: Measured) -> str:
    """The verdict first, then the facts, then the table — ``run.py``'s order."""
    from tests.scale.pages import report

    over = [
        t
        for t in timings
        if not t.errors
        and (t.wall_p95 if t.wall_seconds else t.p95)
        > (COACHING_TARGET_SECONDS if t.page == "Your coaching" else TARGET_SECONDS)
    ]
    broken = [t for t in timings if t.errors]
    if not timings:
        verdict = "Nothing was timed."
    elif over or broken:
        verdict = (
            f"{len(over)} of {len(timings)} page passes are over target"
            + (f", and {len(broken)} could not be opened" if broken else "")
            + "."
        )
    else:
        verdict = f"All {len(timings)} page passes are within target."
    return "\n".join(
        [verdict, "", "What was measured", *facts.lines(), "", "How the pages answered",
         *report(timings, target=TARGET_SECONDS)]
    )


def as_json(timings: list[Any], facts: Measured) -> str:
    """The same figures as the table, in the shape ``run.py`` writes them."""
    from tests.scale.run import page_figures

    return json.dumps(
        {
            "ran_at": datetime.now(timezone.utc).isoformat(),
            # The note travels with the null it explains: a saved file read six
            # months from now has to say why the size is missing without its
            # reader having this script to hand.
            "measured": asdict(facts) | {"dev_shm_note": DEV_SHM_UNKNOWN},
            "targets": {
                "seconds": TARGET_SECONDS,
                "your_coaching_seconds": COACHING_TARGET_SECONDS,
            },
            "pages": page_figures(timings),
        },
        indent=2,
        default=str,
    )


async def _main(args: argparse.Namespace) -> int:
    # Set before anything imports ``shared.db``, which builds its engine at
    # import time: by the time this module could ask the engine for a different
    # URL it would already have connected to the old one. ``run`` is imported
    # for its side effects as much as its helpers — it supplies APP_ENV,
    # RUN_MIGRATIONS_ON_STARTUP=false and a FERNET_KEY by setdefault, which is
    # machinery worth reusing rather than copying three lines of here.
    os.environ["DATABASE_URL"] = args.database_url
    import tests.scale.run  # noqa: F401  (environment and sys.path machinery)

    from shared.db import SessionLocal, engine
    from tests.page_list import PAGES
    from tests.scale.pages import time_pages

    where = redacted(args.database_url)
    # Disposal moved to ``finally``: a refusal from the read-only check below, or
    # any exception raised inside ``time_pages``, must still release the engine's
    # connections rather than skipping disposal on every path but the happy one.
    try:
        async with engine.connect() as connection:
            indexes = await connection.run_sync(check_indexes)
        async with SessionLocal() as session:
            facts = await read_facts(session, rounds=args.rounds, window_days=args.window_days)
            facts.database = where
            facts.indexes = indexes
            check_populated(await read_counts(session), where)
            facts.persona_user_id = await apparatus_persona(session)
        if not facts.read_only_enforced:
            raise Refused(
                "This connection did not confirm it was read-only: SHOW "
                "transaction_read_only was not 'on'.\n"
                "  Refusing rather than measuring, because the only thing standing between "
                "this script\n"
                "  and the database it was pointed at is that setting."
            )

        print(
            f"Timing {len(PAGES)} pages x 2 filter passes x {args.rounds} round(s) "
            f"against {where}.\n"
            "Nothing will be collected, migrated or written.",
            flush=True,
        )
        timings = await time_pages(
            persona_user_id=facts.persona_user_id,
            window_days=args.window_days,
            rounds=args.rounds,
        )
        print("\n" + summary(timings, facts))
        Path(args.json).write_text(as_json(timings, facts), encoding="utf-8")
        print(f"\nFigures written to {args.json}")
        return 0
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Time every page against a database that is already populated. Runs no "
            "collection and no migrations, and writes nothing to the database."
        )
    )
    parser.add_argument(
        "database_url",
        nargs="?",
        default=os.environ.get("DATABASE_URL", ""),
        help=(
            "the PostgreSQL database to measure (default: DATABASE_URL). Opened "
            "read-only; SQLite is refused"
        ),
    )
    parser.add_argument(
        "--rounds", type=int, default=3,
        help="how many times to open each page (default 3, as the harness uses)",
    )
    parser.add_argument(
        "--window-days", type=int, default=30, dest="window_days",
        help=(
            "how many days of history the database holds, which decides the filtered "
            "pass's date range (default 30, as the harness collects)"
        ),
    )
    parser.add_argument(
        "--json", default="page-timings.json",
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
