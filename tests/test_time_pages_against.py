"""The page-timing driver's guards, which are the whole of what it promises.

``tests/scale/time_pages_against.py`` times the pages against a database
somebody else populated. Its value is not that it can measure — ``time_pages``
already could — but that it refuses to produce a figure nobody should quote,
and this is where those refusals are held to.

**No timing is asserted here, deliberately**, for the reason
``tests/scale/test_smoke.py`` gives at length: a timing assertion on a shared
machine fails for reasons that have nothing to do with the product. What is
asserted is that each refusal fires, and that its message says what was checked
and what to do about it — a guard that stops the run with an unhelpful message
gets worked around, which leaves the guard and loses the point of it.

These run in the ordinary ``pytest`` job rather than behind the ``scale``
marker (``pyproject.toml`` excludes that marker by default), because every one
of them is a few milliseconds against an in-memory SQLite and a guard nobody
runs is not a guard. The driver refuses to *measure* SQLite; it is still the
honest place to build a real migrated schema to point the guards at.
"""
from __future__ import annotations

import re
import tempfile
from dataclasses import fields
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.scale import run, time_pages_against as driver

#: The URL ``tests/scale/run.py`` falls back to when DATABASE_URL is unset,
#: written the same way it writes it. This is the one somebody measures by
#: accident, so it is the one pinned here rather than a hand-typed lookalike.
HARNESS_SQLITE_DEFAULT = (
    f"sqlite+aiosqlite:///{Path(tempfile.gettempdir()) / 'copilot_scale.db'}"
)


@pytest.fixture
async def migrated():
    """An empty database with the real schema on it, migrated the harness's way."""
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        await run.setup_database(engine, fresh=True)
        yield engine
    finally:
        await engine.dispose()


# --- it refuses the SQLite default --------------------------------------
def test_refuses_the_harness_sqlite_default():
    with pytest.raises(driver.Refused) as refused:
        driver.check_url(HARNESS_SQLITE_DEFAULT)
    message = str(refused.value)
    assert "SQLite" in message
    # The refusal has to say why, not just no: concurrent reads are off on
    # SQLite, so the figure would describe a path the product does not run.
    assert "reads_run_concurrently" in message
    assert "PostgreSQL" in message


def test_refuses_any_sqlite_not_merely_that_one_path():
    with pytest.raises(driver.Refused, match="SQLite"):
        driver.check_url("sqlite+aiosqlite:///./some_other_scratch.db")


def test_refuses_measuring_whatever_was_lying_around():
    with pytest.raises(driver.Refused) as refused:
        driver.check_url("   ")
    assert "DATABASE_URL" in str(refused.value)


def test_refuses_a_driver_that_would_ignore_the_read_only_option():
    # asyncpg does not take libpq's ``options``, so the no-writes guarantee
    # would silently not apply. Refused rather than claimed and not enforced.
    with pytest.raises(driver.Refused) as refused:
        driver.check_url("postgresql+asyncpg://someone@host:5432/scale")
    assert "default_transaction_read_only" in str(refused.value)


def options(url: str) -> str:
    """The libpq ``options`` psycopg will actually be handed.

    Asserted on the parsed value rather than on the rendered URL: the renderer
    percent-encodes the ``=`` and writes the space as ``+``, so a string match
    on the URL would be checking the spelling instead of the setting.
    """
    from sqlalchemy.engine import make_url

    return str(make_url(url).query.get("options", ""))


def test_accepts_postgresql_and_makes_the_connection_read_only():
    url = driver.check_url("postgresql+psycopg://someone:hunter2@host:5432/scale")
    assert options(url) == driver.READ_ONLY_OPTION
    # A bare scheme is pinned to the driver this project actually installs.
    assert driver.check_url("postgresql://someone@host:5432/scale").startswith(
        "postgresql+psycopg://"
    )


def test_read_only_is_added_once_and_keeps_any_existing_options():
    once = driver.check_url("postgresql+psycopg://someone@host/scale")
    assert driver.check_url(once) == once
    kept = driver.check_url(
        "postgresql+psycopg://someone@host/scale?options=-c%20search_path%3Dreporting"
    )
    # Someone else's search_path is not quietly dropped — that would point the
    # measurement at a different schema from the one they asked for.
    assert options(kept) == f"-c search_path=reporting {driver.READ_ONLY_OPTION}"


def test_the_password_is_never_printed():
    shown = driver.redacted("postgresql+psycopg://someone:hunter2@host:5432/scale")
    assert "hunter2" not in shown
    assert "someone" in shown and "scale" in shown


# --- it refuses an empty database ---------------------------------------
async def test_refuses_an_empty_database_naming_what_it_counted(migrated):
    """The failure mode worth guarding: nothing about the output looks wrong.

    An empty database answers every page quickly and truthfully, so the table
    reads exactly like a fast product.
    """
    from shared.db import Base  # noqa: F401  (models are registered on import)

    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(bind=migrated, expire_on_commit=False)
    async with factory() as session:
        counts = await driver.read_counts(session)
    assert counts == {
        "people": 0,
        "licensed_people": 0,
        "conversations": 0,
        "messages": 0,
    }
    with pytest.raises(driver.Refused) as refused:
        driver.check_populated(counts, "postgresql+psycopg://someone@host/scale")
    message = str(refused.value)
    # It says what it checked, not only what failed.
    for named in ("0 people", "0 licensed people", "0 conversations", "0 messages"):
        assert named in message
    assert "tests/scale/run.py" in message


def test_accepts_a_populated_database():
    driver.check_populated(
        {"people": 25000, "licensed_people": 23750, "conversations": 620709,
         "messages": 3721259},
        "postgresql+psycopg://someone@host/scale",
    )


@pytest.mark.parametrize("empty", ["licensed_people", "conversations", "messages"])
def test_any_one_of_the_three_being_zero_is_enough_to_refuse(empty):
    counts = {"people": 25000, "licensed_people": 23750, "conversations": 620709,
              "messages": 3721259}
    counts[empty] = 0
    with pytest.raises(driver.Refused, match="empty database"):
        driver.check_populated(counts, "postgresql+psycopg://someone@host/scale")


# --- it refuses a database missing the indexes --------------------------
async def test_accepts_a_database_with_all_three_required_indexes(migrated):
    async with migrated.connect() as connection:
        present = await connection.run_sync(driver.check_indexes)
    assert present == dict.fromkeys(sorted(run.REQUIRED_MESSAGE_INDEXES), True)
    assert present == {
        "ix_messages_locale_cover": True,
        "ix_messages_prompt_origin_cover": True,
        "ix_messages_typed_prompt": True,
    }


async def test_refuses_a_database_missing_a_required_index(migrated):
    """A page figure taken without these is a floor by an unmeasured amount.

    Two tables in ``docs/scale-results.md`` had to be disowned for exactly
    this, which is why it is a refusal and not a footnote.
    """
    async with migrated.begin() as connection:
        await connection.execute(text("DROP INDEX ix_messages_prompt_origin_cover"))
    with pytest.raises(driver.Refused) as refused:
        async with migrated.connect() as connection:
            await connection.run_sync(driver.check_indexes)
    message = str(refused.value)
    assert "ix_messages_prompt_origin_cover" in message
    # Names what to do about it, and says it will not do it itself.
    assert "alembic upgrade head" in message
    assert "does not write" in message


async def test_the_index_gate_is_the_harness_gate_not_a_second_copy(migrated):
    """One owner for the set, so it cannot be right in one place and wrong here."""
    assert run.REQUIRED_MESSAGE_INDEXES == {
        "ix_messages_typed_prompt",
        "ix_messages_prompt_origin_cover",
        "ix_messages_locale_cover",
    }
    async with migrated.begin() as connection:
        await connection.execute(text("DROP INDEX ix_messages_typed_prompt"))
    async with migrated.connect() as connection:
        missing = await connection.run_sync(run.missing_message_indexes)
    assert missing == {"ix_messages_typed_prompt"}


async def test_refuses_a_database_missing_the_locale_index(migrated):
    """The widened gate: ``ix_messages_locale_cover`` is required too, from migration 0029."""
    async with migrated.begin() as connection:
        await connection.execute(text("DROP INDEX ix_messages_locale_cover"))
    with pytest.raises(driver.Refused) as refused:
        async with migrated.connect() as connection:
            await connection.run_sync(driver.check_indexes)
    message = str(refused.value)
    assert "ix_messages_locale_cover" in message
    assert "alembic upgrade head" in message
    assert "does not write" in message


# --- it refuses to write the one row the apparatus needs ----------------
async def test_refuses_rather_than_creating_the_timing_account(migrated):
    """``time_pages`` would INSERT an account; this script will not write one.

    The read-only connection makes that write impossible in practice, so the
    point of this guard is the message: it has to explain why a database that
    was never timed by the harness is being refused, rather than surfacing as a
    psycopg error about a read-only transaction from somewhere inside the
    timing apparatus.
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(bind=migrated, expire_on_commit=False)
    async with factory() as session:
        with pytest.raises(driver.Refused) as refused:
            await driver.apparatus_persona(session)
    message = str(refused.value)
    assert "scale-timing" in message
    assert "INSERT" in message and "does not write" in message
    assert "local_account.py" in message


async def test_refuses_a_timing_account_without_the_organisation_view(migrated):
    """Correcting the account would be a write, and signing with it anyway is a false figure.

    ``time_pages`` signs its requests as this account under the organisation
    view; an account that holds a narrower one would have every page answered
    as if the data in scope were smaller than it actually is — or refused by
    the page itself — and the figure that came out would describe neither the
    product nor the account, which is worse than refusing to produce one.
    """
    async with migrated.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO app_users (username, password_hash, role, view_scope, "
                "persona_user_id) VALUES ('scale-timing', 'unused-test-hash', 'user', "
                "'own', 'nobody-collected')"
            )
        )
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(bind=migrated, expire_on_commit=False)
    async with factory() as session:
        with pytest.raises(driver.Refused) as refused:
            await driver.apparatus_persona(session)
    message = str(refused.value)
    assert "not set up the way time_pages needs it" in message
    assert "role is 'user'" in message and "view_scope is 'own'" in message
    assert "wanted role 'admin', view_scope 'org'" in message
    assert "local_account.py" in message


async def test_refuses_a_timing_account_whose_persona_was_never_collected(migrated):
    """Correcting the persona would be a write, and leaving it is a false figure.

    With a persona nobody collected, *Your coaching* is timed against an empty
    page and reports a figure that means nothing — which is the reason
    ``run.py`` picks a collected person in the first place.
    """
    async with migrated.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO app_users (username, password_hash, role, view_scope, "
                "persona_user_id) VALUES ('scale-timing', 'unused-test-hash', 'admin', "
                "'org', 'nobody-collected')"
            )
        )
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(bind=migrated, expire_on_commit=False)
    async with factory() as session:
        with pytest.raises(driver.Refused) as refused:
            await driver.apparatus_persona(session)
    assert "not a licensed person" in str(refused.value)


# --- the facts beside the figures ---------------------------------------
def test_the_report_says_when_the_database_is_behind_the_checkout():
    """A figure from a database at an older head is a figure with a caveat.

    Indexes the pages are written to use may simply not be there, so this is
    stated in the facts block rather than left for somebody to notice.
    """
    behind = driver.Measured(migration_head="0028", repository_head="0029", rounds=1)
    assert not behind.head_matches
    block = "\n".join(behind.lines())
    assert "0028" in block and "0029" in block
    assert "NOT in the" in block
    level = driver.Measured(migration_head="0029", repository_head="0029", rounds=1)
    assert level.head_matches
    assert "same as this checkout" in "\n".join(level.lines())


def test_the_facts_block_says_whether_it_wrote_and_how_many_rounds():
    quiet = driver.Measured(read_only_enforced=True, rounds=1, window_days=30)
    block = "\n".join(quiet.lines())
    assert "nothing — the connection refuses writes" in block
    # Shapes and words, never colour alone (docs/ux.md).
    assert "●" in block
    assert "worst round, not an interpolation" in block
    noisy = "\n".join(driver.Measured(read_only_enforced=False, rounds=30).lines())
    assert "UNKNOWN" in noisy and "○" in noisy
    assert "worst round" not in noisy


def test_the_facts_block_reports_work_mem_as_the_database_reports_it():
    """``work_mem`` is printed verbatim, not reformatted into a different unit."""
    facts = driver.Measured(work_mem="64MB", rounds=1, window_days=30)
    block = "\n".join(facts.lines())
    assert "64MB" in block
    unknown = "\n".join(driver.Measured(rounds=1, window_days=30).lines())
    assert "work_mem                 unknown" in unknown


def test_the_facts_block_never_labels_a_related_setting_as_the_shm_size():
    """``dynamic_shared_memory_type`` is the one genuinely relevant related setting,
    but it is not the ``/dev/shm`` size and must not be printed as if it were.
    """
    facts = driver.Measured(
        work_mem="64MB", dynamic_shared_memory_type="posix", rounds=1, window_days=30
    )
    block = "\n".join(facts.lines())
    assert "posix" in block
    assert "not its size" in block
    # The /dev/shm line says in words that it could not be read from inside the
    # database, and names the command an operator would run to see it.
    assert "/dev/shm size" in block
    assert "○ unknown" in block
    assert "df -h /dev/shm" in block
    assert "PostgreSQL has no setting" in block


def test_the_unknown_shm_sentence_cannot_be_set_per_run():
    """It is a module constant, not a field, so no run can reword it into a claim.

    The sentence is the only thing standing between a null size and a reader who
    assumes somebody checked. A field could be constructed with wording that
    quotes a number, which is the exact failure the null exists to avoid.
    """
    assert "dev_shm_note" not in {f.name for f in fields(driver.Measured)}
    assert "df -h /dev/shm" in driver.DEV_SHM_UNKNOWN


def test_every_facts_line_puts_its_value_in_the_same_column():
    """One ragged row makes the block hard to read down, which is the point of it."""
    facts = driver.Measured(
        database="postgresql://x",
        work_mem="64MB",
        dynamic_shared_memory_type="posix",
        indexes=dict.fromkeys(sorted(run.REQUIRED_MESSAGE_INDEXES), True),
        rounds=1,
        window_days=30,
    )
    # The label is everything up to the first run of two or more spaces; the
    # padding is that run. Labels contain single spaces, values contain them
    # too, so the double space is what separates the two.
    starts = set()
    for line in facts.lines():
        split = re.match(r"( +\S.*?)( {2,})\S", line)
        assert split is not None, f"no label/value split in {line!r}"
        starts.add(len(split.group(1)) + len(split.group(2)))
    assert len(starts) == 1, f"values start at differing columns: {sorted(starts)}"


async def test_the_facts_block_measures_the_collected_span_not_the_requested_one(migrated):
    """The requested window is judged against data that was actually measured.

    A database that only ever collected a handful of days, read with the
    harness's default 30-day window, must say so: the measured span is its own
    fact, and a requested window wider than it is a caveat, not a silent floor.
    This is the category of mistake that got two tables in
    ``docs/scale-results.md`` disowned — context asserted rather than measured.
    """
    from datetime import date

    from sqlalchemy.ext.asyncio import async_sessionmaker

    from shared.models import Conversation

    factory = async_sessionmaker(bind=migrated, expire_on_commit=False)
    async with factory() as session:
        for day in range(1, 6):  # five days of history: the 1st through the 5th
            session.add(
                Conversation(
                    conversation_id=f"19:day{day}@thread.v2",
                    user_id="u1",
                    conversation_date=date(2026, 1, day),
                    prompt_count=1,
                    response_count=1,
                )
            )
        await session.commit()

        collected_from, collected_to = await driver.read_collected_span(session)

    wider = driver.Measured(
        rounds=1, window_days=30, collected_from=collected_from, collected_to=collected_to
    )
    narrower = driver.Measured(
        rounds=1, window_days=5, collected_from=collected_from, collected_to=collected_to
    )

    wider_block = "\n".join(wider.lines())
    assert "5 day" in wider_block
    assert "2026-01-01" in wider_block and "2026-01-05" in wider_block
    assert "◐" in wider_block
    assert "less than the 30-day window" in wider_block
    assert "both passes read a shorter history than the figures claim" in wider_block
    # The existing filter-window wording is untouched by the new fact.
    assert "last 14 days of a 30-day window" in wider_block

    narrower_block = "\n".join(narrower.lines())
    assert "5 day" in narrower_block
    assert "covers the 5-day window asked for" in narrower_block
    assert "●" in narrower_block


def test_the_json_carries_the_facts_and_the_harness_page_shape():
    """The point of the JSON is comparison, so the shape must match the harness."""
    import json

    from tests.scale.pages import PageTiming

    timing = PageTiming(page="Usage", filtered=False, rounds=2)
    timing.seconds = [1.0, 2.0]
    timing.wall_seconds = [0.5, 0.75]
    written = json.loads(
        driver.as_json([timing], driver.Measured(messages=3721259, rounds=2))
    )
    assert written["measured"]["messages"] == 3721259
    assert written["pages"] == run.page_figures([timing])
    assert set(written["pages"][0]) >= {
        "page", "filtered", "p50", "p95", "wall_p50", "wall_p95", "errors",
    }
    assert written["targets"] == {"seconds": 3.0, "your_coaching_seconds": 1.0}


def test_the_json_carries_the_new_memory_settings_with_dev_shm_unknown():
    """Two saved runs that disagree need these to tell why — but ``/dev/shm`` itself
    is honestly unknown, never stood in for by a related setting.
    """
    import json

    written = json.loads(
        driver.as_json(
            [],
            driver.Measured(
                work_mem="64MB", dynamic_shared_memory_type="posix", rounds=1
            ),
        )
    )
    measured = written["measured"]
    assert measured["work_mem"] == "64MB"
    assert measured["dynamic_shared_memory_type"] == "posix"
    assert measured["dev_shm_bytes"] is None
    assert measured["dev_shm_note"]  # the explanation is never blank
