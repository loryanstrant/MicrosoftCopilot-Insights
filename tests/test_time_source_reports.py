"""The Source comparison timing driver's guards and its arithmetic checks.

``tests/scale/time_source_reports.py`` times the three report reads a reader
actually performs against a full tenant. Like the page driver, its value is not
that it can measure but that it refuses to produce a figure nobody should
quote — and, unlike the page driver, it also *checks* something while it
measures: the union arithmetic, on every round. Both halves are held to here.

**No timing is asserted**, for the reason ``tests/scale/test_smoke.py`` gives at
length: a timing assertion on a shared machine fails for reasons that have
nothing to do with the product. What is asserted is that the refusals fire with
messages that say what to do, that a broken union is reported as a fault, that
an unknown source count is reported as unchecked rather than as either, and
that the limits travel with the figures.

These run in the ordinary ``pytest`` job against an in-memory SQLite. The driver
refuses to *measure* SQLite; a migrated SQLite is still the honest place to
point its guards at, and it is where the pre-measurement queries get to prove
they compile.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tests.scale import run, time_source_reports as driver

REVISION = "rev-fictional-0001"
TENANT = "fictional-tenant-strant-heavy-industries"


@pytest.fixture
async def migrated():
    """An empty database with the real schema on it, migrated the harness's way."""
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        await run.setup_database(engine, fresh=True)
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def factory(migrated):
    return async_sessionmaker(bind=migrated, expire_on_commit=False)


async def configure(engine, *, tenant: str | None = TENANT, revision: str | None = REVISION):
    """The two single-row tables the report reads before it reads anything else.

    Written as SQL rather than through the models so this fixture states exactly
    the columns it depends on, and so a model gaining another required field
    does not quietly change what the guard was tested against.
    """
    async with engine.begin() as connection:
        if tenant is not None:
            await connection.execute(
                text(
                    "INSERT INTO app_config (id, tenant_id, copilot_sku_ids, backfill_days, "
                    "schedule_interval_hours, updated_at) VALUES (1, :tenant, '[]', 30, 6, "
                    "'2026-12-01 00:00:00')"
                ),
                {"tenant": tenant},
            )
        await connection.execute(
            text(
                "INSERT INTO usage_control (id, comparison_revision, reporting_enabled) "
                "VALUES (1, :revision, 0)"
            ),
            {"revision": revision},
        )


async def add_prompt(engine, *, day: int, app: str, user: str, history=True, audit=False,
                     content=True, valid=True, identity: str | None = None):
    """One canonical prompt on the staged revision. Prompts only; no response text."""
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO usage_prompts (revision, identity, tenant_id, user_id, "
                "thread_id, message_id, conversation_key, valid, history, audit, "
                "content_available, report_at, time_basis, app, app_status, usage_eligible) "
                "VALUES (:revision, :identity, :tenant, :user, :thread, :message, :key, "
                ":valid, :history, :audit, :content, :report_at, 'History send time', :app, "
                "'App confirmed', 1)"
            ),
            {
                "revision": REVISION,
                "identity": identity or f"{user}:{day}:{app}",
                "tenant": TENANT,
                "user": user,
                "thread": f"19:{user}-{day}@thread.v2",
                "message": f"m{day}",
                "key": f"19:{user}-{day}@thread.v2",
                "valid": 1 if valid else 0,
                "history": 1 if history else 0,
                "audit": 1 if audit else 0,
                "content": 1 if content else 0,
                "report_at": datetime(2026, 11, day, 9, 0, tzinfo=timezone.utc).isoformat(" "),
                "app": app,
            },
        )


# --- it refuses a database that cannot produce an honest figure ----------
async def test_refuses_a_database_with_no_configured_tenant(migrated, factory):
    """An unset tenant empties the population silently, which times fast.

    ``prompt_population`` requires the configured tenant to be present and to
    match each prompt's own tenant — a deliberate fail-closed so a foreign
    tenant's rows can never be counted. The failure mode worth guarding is that
    nothing about the resulting figure looks wrong.
    """
    await configure(migrated, tenant=None)
    async with factory() as session:
        with pytest.raises(driver.Refused) as refused:
            await driver.staged_revision(session)
    message = str(refused.value)
    assert "no configured tenant" in message
    assert "prompt_population" in message
    assert "timed against nothing" in message


async def test_refuses_a_database_with_no_staged_comparison_revision(migrated, factory):
    await configure(migrated, revision=None)
    async with factory() as session:
        with pytest.raises(driver.Refused) as refused:
            await driver.staged_revision(session)
    message = str(refused.value)
    assert "no staged comparison revision" in message
    # It names the command that stages one, and says it will not run it itself.
    assert "worker.usage_reconcile --rebuild" in message
    assert "does not write" in message


async def test_refuses_a_staged_revision_holding_no_valid_prompts(migrated, factory):
    """A rebuild that staged a revision and reconciled nothing into it.

    The report over that revision is fast and meaningless, so this is refused
    rather than measured. An invalid prompt does not count: the report reads
    ``valid`` rows only.
    """
    await configure(migrated)
    await add_prompt(migrated, day=3, app="Word", user="u1", valid=False)
    async with factory() as session:
        with pytest.raises(driver.Refused) as refused:
            await driver.staged_revision(session)
    assert "holds no valid prompts" in str(refused.value)


async def test_accepts_a_staged_revision_and_counts_its_prompts(migrated, factory):
    await configure(migrated)
    await add_prompt(migrated, day=3, app="Word", user="u1")
    await add_prompt(migrated, day=4, app="Word", user="u1")
    await add_prompt(migrated, day=5, app="Teams", user="u2", valid=False)
    async with factory() as session:
        revision, prompts = await driver.staged_revision(session)
    assert (revision, prompts) == (REVISION, 2)


# --- it measures the month that was collected, not the one asked for -----
def test_refuses_a_database_whose_conversations_carry_no_date():
    with pytest.raises(driver.Refused) as refused:
        driver.measured_window(driver.Measured(rounds=3, window_days=30), 30)
    message = str(refused.value)
    assert "no month to measure" in message
    assert "past the end of the data" in message


def test_the_window_ends_on_the_last_collected_day_not_today():
    """A window asserted past the end of the data measures empty days.

    That is the mistake that made two tables in ``docs/scale-results.md``
    unquotable, so the month measured is taken from the span that was collected.
    """
    facts = driver.Measured(
        rounds=3, window_days=30, collected_from=date(2026, 11, 1), collected_to=date(2026, 11, 30)
    )
    assert driver.measured_window(facts, 30) == (date(2026, 11, 1), date(2026, 11, 30), False)
    # A 30-day window over five collected days is five days, and says so.
    short = driver.Measured(
        rounds=3, window_days=30, collected_from=date(2026, 11, 26), collected_to=date(2026, 11, 30)
    )
    start, end, flagged = driver.measured_window(short, 30)
    assert (start, end) == (date(2026, 11, 26), date(2026, 11, 30))
    assert flagged is True


# --- it picks the busiest app and person, and counts the joins -----------
async def test_picks_the_busiest_app_and_person_inside_the_window(migrated, factory):
    """A filter that selects almost nothing measures the filter, not the report."""
    await configure(migrated)
    for day in (3, 4, 5):
        await add_prompt(migrated, day=day, app="Teams", user="busy", audit=True)
    await add_prompt(migrated, day=6, app="Word", user="quiet")
    async with factory() as session:
        shape = await driver.read_shape(session, REVISION, (date(2026, 11, 1), date(2026, 11, 30)))
    assert (shape.app, shape.person) == ("Teams", "busy")
    assert (shape.history, shape.audit, shape.both, shape.content) == (4, 3, 3, 4)


async def test_refuses_when_the_staged_prompts_fall_outside_the_measured_month(migrated, factory):
    """The rebuild's window and the collected span have to overlap.

    Without an overlap there is no app and no person to filter to, and the
    whole-month case would be a report about nothing.
    """
    await configure(migrated)
    await add_prompt(migrated, day=3, app="Word", user="u1")
    async with factory() as session:
        with pytest.raises(driver.Refused) as refused:
            await driver.read_shape(session, REVISION, (date(2026, 12, 1), date(2026, 12, 31)))
    message = str(refused.value)
    assert "no prompt inside the measured month" in message
    assert "collected span" in message


def test_a_thin_fixture_is_reported_rather_than_refused_or_forgotten():
    """The 3 December measurement's hole, carried next to the figure.

    Its content and audit tables were empty, so every content and source join
    in it joined against nothing. A thin fixture does not invalidate the
    seconds; it bounds what they are evidence of, and the only way to keep that
    distinction is to print it.
    """
    empty = driver.Shape(history=10, audit=0, both=0, content=0)
    reasons = " ".join(empty.joins_are_populated())
    assert "no prompt in the measured month carried content" in reasons
    assert "3 December" in reasons
    assert "one-source read" in reasons
    # Both sources present but never the same prompt: the overlap that "counts
    # once" is the thing the comparison exists for, so its absence is said too.
    no_overlap = driver.Shape(history=10, audit=4, both=0, content=10)
    assert "never exercised" in " ".join(no_overlap.joins_are_populated())
    assert driver.Shape(history=10, audit=4, both=2, content=10).joins_are_populated() == []


# --- the arithmetic, checked rather than assumed -------------------------
def whole(**overrides) -> dict:
    counts = {"combined": 10, "history": 8, "audit": 5, "both": 3, "history_only": 5,
              "audit_only": 2, "content_available": 7}
    return {"summary": counts | overrides, "apps": []}


def test_a_sound_report_has_no_faults_and_nothing_unchecked():
    assert driver.arithmetic_faults(whole()) == ([], [])


def test_a_broken_union_is_a_fault_naming_both_sides():
    faults, unchecked = driver.arithmetic_faults(whole(combined=11, history_only=6))
    assert unchecked == []
    assert len(faults) == 1
    assert "combined 11" in faults[0] and "History 8" in faults[0] and "Both 3" in faults[0]


def test_source_only_sets_that_do_not_partition_combined_are_a_fault():
    faults, _ = driver.arithmetic_faults(whole(history_only=4))
    assert len(faults) == 1
    assert "do not partition" in faults[0]


def test_an_unknown_source_count_is_unchecked_and_never_a_pass_or_a_fault():
    """The report blanks a source whose coverage is unavailable, on purpose.

    An unknown count must not be shown as zero, and it must not be reported as
    either a passed check or a failed one.
    """
    faults, unchecked = driver.arithmetic_faults(whole(history=None, both=None))
    assert faults == []
    assert len(unchecked) == 1
    assert "coverage is unavailable" in unchecked[0]


def test_every_app_bucket_is_checked_not_only_the_organisation_total():
    report = whole()
    report["apps"] = [
        {"app": "Word", "label": "Word", "combined": 6, "history": 5, "audit": 3, "both": 2,
         "history_only": 3, "audit_only": 1, "content_available": 4},
        {"app": "Teams", "label": "Teams", "combined": 9, "history": 3, "audit": 2, "both": 1,
         "history_only": 2, "audit_only": 1, "content_available": 3},
    ]
    faults, _ = driver.arithmetic_faults(report)
    assert len(faults) == 2  # the broken bucket fails both invariants
    assert all("Teams" in fault for fault in faults)


# --- what must hold between the three cases ------------------------------
def case(name: str, **summary) -> driver.CaseTiming:
    timing = driver.CaseTiming(case=name, rounds=1)
    timing.seconds = [0.5]
    timing.statements = [7]
    timing.summary = summary
    return timing


def test_the_one_app_case_must_match_that_app_s_bucket_in_the_whole_month():
    """A filter selects from the population; it does not compute a different one."""
    month = case(driver.WHOLE_MONTH, combined=10, history=8, audit=5, both=3,
                 content_available=7, apps=[{"app": "Word", "combined": 6, "history": 5,
                                             "audit": 3, "both": 2, "content_available": 4}])
    agreeing = case(driver.ONE_APP, combined=6, history=5, audit=3, both=2, content_available=4)
    shape = driver.Shape(app="Word", person="u1")
    assert driver.cross_case_faults(
        {driver.WHOLE_MONTH: month, driver.ONE_APP: agreeing}, shape
    ) == []
    disagreeing = case(driver.ONE_APP, combined=7, history=5, audit=3, both=2, content_available=4)
    faults = driver.cross_case_faults(
        {driver.WHOLE_MONTH: month, driver.ONE_APP: disagreeing}, shape
    )
    assert len(faults) == 1
    assert "changed the population rather than selecting from it" in faults[0]


def test_one_person_cannot_hold_more_than_the_organisation():
    month = case(driver.WHOLE_MONTH, combined=10, history=8, audit=5, both=3, content_available=7)
    person = case(driver.ONE_PERSON, combined=12, history=8, audit=5, both=3, content_available=7)
    faults = driver.cross_case_faults(
        {driver.WHOLE_MONTH: month, driver.ONE_PERSON: person}, driver.Shape(person="u1")
    )
    assert len(faults) == 1
    assert "more than the whole month" in faults[0]


def test_an_app_the_whole_month_never_saw_is_a_fault_not_a_silent_pass():
    month = case(driver.WHOLE_MONTH, combined=10, apps=[{"app": "Teams", "combined": 10}])
    app = case(driver.ONE_APP, combined=4)
    faults = driver.cross_case_faults(
        {driver.WHOLE_MONTH: month, driver.ONE_APP: app}, driver.Shape(app="Word")
    )
    assert len(faults) == 1 and "no bucket for 'Word'" in faults[0]


# --- the verdict and the saved figures -----------------------------------
def facts() -> driver.Measured:
    return driver.Measured(
        database="postgresql+psycopg://someone@host/scale",
        commit="90ebf7d", rounds=3, window_days=30, people=25000, licensed_people=23750,
        conversations=620709, messages=3721259, migration_head="0029", repository_head="0029",
        indexes={"ix_messages_typed_prompt": True}, read_only_enforced=True, work_mem="64MB",
        dynamic_shared_memory_type="posix",
    )


def shape() -> driver.Shape:
    return driver.Shape(
        revision=REVISION, prompts=50000, window_from=date(2026, 11, 1),
        window_to=date(2026, 11, 30), window_days_asked=30, app="Copilot Chat", person="u1",
        history=48000, audit=12000, both=10000, content=47000,
    )


def test_the_verdict_comes_first_and_says_which_of_the_three_was_slow():
    slow = case(driver.WHOLE_MONTH, combined=10)
    slow.seconds = [3.2, 2.9, 2.8]
    quick = case(driver.ONE_PERSON, combined=1)
    block = driver.summary([slow, quick], facts(), shape(), rounds=3)
    assert block.splitlines()[0].startswith("Not a pass:")
    assert "1 of 2 cases is over the three-second target" in block
    # Shapes and words, never colour alone (docs/ux.md).
    assert "◐ Whole month" in block and "● One person" in block


def test_a_clean_run_says_so_once_and_only_when_the_arithmetic_held_too():
    block = driver.summary(
        [case(driver.WHOLE_MONTH, combined=10), case(driver.ONE_PERSON, combined=1)],
        facts(), shape(), rounds=3,
    )
    assert block.splitlines()[0].startswith("All 2 report cases are within")
    assert "union arithmetic holds on every round" in block
    faulted = case(driver.ONE_APP, combined=6)
    faulted.faults = ["app 'Word': combined 6 is not History 5 + Audit 3 - Both 1 = 7"]
    assert "arithmetic fault" in driver.summary([faulted], facts(), shape(), rounds=3)


def test_a_failed_round_never_hides_what_the_rounds_that_answered_found():
    """One lost round must not swallow a broken union found in the other two.

    On a shared host a transient connection failure is much the likelier of the
    two, so reporting only the failure would quietly drop the finding that
    actually matters — and the JSON would hold a fault the table never showed.
    """
    partial = case(driver.ONE_APP, combined=6)
    partial.rounds = 3
    partial.seconds = [0.4, 0.5]
    partial.statements = [7, 7]
    partial.errors = ["OperationalError: server closed the connection unexpectedly"]
    partial.faults = ["app 'Word': combined 6 is not History 5 + Audit 3 - Both 1 = 7"]
    block = driver.summary([partial], facts(), shape(), rounds=3)
    assert "median 0.450s" in block
    assert "1 of 3 round(s) could not be read" in block
    assert "only the rounds that answered" in block
    assert "arithmetic: app 'Word'" in block
    assert "at least one round that could not be read" in block.splitlines()[0]


def test_a_case_that_answered_in_no_round_says_so_with_its_reason():
    lost = driver.CaseTiming(case=driver.WHOLE_MONTH, rounds=3)
    lost.errors = ["OperationalError: could not connect"]
    block = driver.summary([lost], facts(), shape(), rounds=3)
    assert "not read in any of 3 round(s): OperationalError" in block
    assert "○" in block


def test_the_facts_block_states_the_month_the_shape_and_the_thin_joins():
    block = driver.summary([case(driver.WHOLE_MONTH, combined=10)], facts(), shape(), rounds=3)
    assert "2026-11-01 to 2026-11-30" in block
    assert "48,000 from History" in block and "10,000 in both" in block
    assert "Copilot Chat (the busiest that month)" in block
    assert "● populated" in block
    thin = shape()
    thin.content = 0
    assert "◐ no prompt in the measured month carried content" in driver.summary(
        [case(driver.WHOLE_MONTH, combined=10)], facts(), thin, rounds=3
    )


def test_the_limits_are_printed_and_never_claim_replay_adequacy():
    block = driver.summary([case(driver.WHOLE_MONTH, combined=10)], facts(), shape(), rounds=3)
    assert "What these figures do not answer" in block
    assert "calm fault profile only" in block
    assert "all-app audit workload is a separate requirement" in block
    # The specification asks for a measured replay policy; a synthetic tenant
    # cannot supply one, and this must not read as though it had.
    joined = " ".join(driver.LIMITS)
    assert "Nothing here is evidence about replay" in joined
    assert "No replay-adequacy claim follows" in joined


# --- one predicate behind the headline and the exit code -----------------
def test_a_complete_known_reading_still_passes():
    """The control. Nothing below may be bought by failing a sound run.

    Every count known, both sources present and overlapping, content present,
    the whole month asked for collected, every round answered inside target.
    That is a pass, and it has to stay one.
    """
    status, faults, gaps = driver.verdict(
        [case(driver.WHOLE_MONTH, combined=10), case(driver.ONE_PERSON, combined=1)], shape()
    )
    assert (status, faults, gaps) == (driver.PASSED, [], [])


def test_unchecked_arithmetic_cannot_pass_however_quick_the_seconds_were():
    """The defect this closes: a quick run whose union was never checkable.

    ``arithmetic_faults`` blanks nothing — the *report* blanks a source whose
    coverage is unavailable, and the check then has nothing to compare. Each
    case's own line said so all along; the headline and the exit code did not.
    """
    quick = case(driver.WHOLE_MONTH, combined=10)
    quick.unchecked = ["organisation: a source count is unknown (coverage is unavailable)"]
    status, faults, gaps = driver.verdict([quick], shape())
    assert status == driver.PARTIAL
    assert faults == []
    assert len(gaps) == 1 and "coverage is unavailable" in gaps[0]
    block = driver.summary([quick], facts(), shape(), rounds=3)
    assert block.splitlines()[0].startswith("Partial, not a pass:")
    assert "could not be established" in block.splitlines()[0]
    assert "What this reading could not establish (1, so not a pass)" in block


def test_thin_joins_cannot_pass_and_are_not_reported_as_an_arithmetic_fault():
    """A join against an empty table bounds the figure; it does not break it.

    So the timing survives into the table and the JSON, the reading is
    ``partial``, and nothing is written down as a fault that was not measured
    to be wrong.
    """
    thin = shape()
    thin.content = 0
    thin.audit = 0
    thin.both = 0
    status, faults, gaps = driver.verdict([case(driver.WHOLE_MONTH, combined=10)], thin)
    assert status == driver.PARTIAL
    assert faults == []
    assert len(gaps) == 2  # no content, and a one-source read
    assert "carried content" in gaps[0] and "one-source read" in gaps[1]


def test_a_month_shorter_than_the_one_asked_for_cannot_pass_as_a_whole_month():
    short = shape()
    short.collected_short = True
    short.window_from = date(2026, 11, 26)
    status, _, gaps = driver.verdict([case(driver.WHOLE_MONTH, combined=10)], short)
    assert status == driver.PARTIAL
    assert any("shorter than the 30 days asked for" in gap for gap in gaps)


def test_a_case_with_no_successful_round_is_a_fault_not_a_gap():
    """Not measured at all is a failure, even with no error recorded.

    The branch that prints "no reason was recorded" exists, so the reading must
    not depend on an error having been captured to know a case produced nothing.
    """
    silent = driver.CaseTiming(case=driver.ONE_APP, rounds=3)
    status, faults, _ = driver.verdict([silent], shape())
    assert status == driver.FAILED
    assert len(faults) == 1 and "no round of 3 produced a figure" in faults[0]
    assert "1 answered in no round at all" in driver.summary(
        [silent], facts(), shape(), rounds=3
    ).splitlines()[0]


def test_nothing_timed_is_a_failure_not_an_empty_pass():
    status, faults, _ = driver.verdict([], shape())
    assert status == driver.FAILED
    assert faults == ["nothing was timed, so there is no reading"]


def test_the_saved_verdict_is_the_same_predicate_the_headline_used():
    """The JSON cannot say pass while the printed table says partial."""
    quick = case(driver.WHOLE_MONTH, combined=10)
    quick.unchecked = ["organisation: a source count is unknown (coverage is unavailable)"]
    written = json.loads(driver.as_json([quick], facts(), shape(), rounds=3))
    assert written["verdict"]["status"] == driver.PARTIAL
    assert written["verdict"]["faults"] == []
    assert len(written["verdict"]["gaps"]) == 1
    clean = json.loads(driver.as_json([case(driver.WHOLE_MONTH, combined=10)], facts(), shape(),
                                      rounds=3))
    assert clean["verdict"] == {"status": driver.PASSED, "faults": [], "gaps": []}


def test_the_saved_figures_carry_the_shape_the_limits_and_the_unknown_shm_note():
    timing = case(driver.WHOLE_MONTH, combined=10)
    timing.seconds = [1.0, 2.0, 3.0]
    timing.statements = [7, 7, 7]
    written = json.loads(driver.as_json([timing], facts(), shape(), rounds=3))
    assert written["measured"]["messages"] == 3721259
    assert written["measured"]["dev_shm_bytes"] is None
    assert written["measured"]["dev_shm_note"]
    assert written["shape"]["thin_joins"] == []
    assert written["cases"][0]["median_seconds"] == 2.0
    assert written["cases"][0]["worst_seconds"] == 3.0
    # Three seconds exactly is the target, not past it. The boundary is written
    # down here because a gate that quietly moved by a hair's breadth is a gate
    # whose published figures cannot be compared with the ones before it.
    assert written["cases"][0]["over_target"] is False
    assert written["cases"][0]["statements"] == [7, 7, 7]
    assert written["targets"] == {"seconds": 3.0}
    assert written["peak_rss_bytes"] > 0
    assert written["limits"] == driver.LIMITS
