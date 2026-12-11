"""The scale test, shrunk to something CI can run on every commit.

``docs/scale-test.md`` says the full run — 25,000 people, a month of history —
takes hours and belongs before a release, not in every build. What belongs in
every build is proof that the harness still works and that collection still
behaves under each of the five fault profiles: 500 people, one day, every
profile, every wait shrunk.

Marked ``scale`` and excluded from the default run (``pyproject.toml``), because
these take minutes where every other test takes seconds. CI runs them as their
own job. To run them here:

    pytest -m scale -s tests/scale

Each profile is run **once** and everything is asserted about that one run,
because the throttled profile takes minutes and running it twice to make two
assertions buys nothing.

What is deliberately *not* asserted: how long anything took. A timing assertion
on a shared CI runner fails for reasons that have nothing to do with the
product. The figures are printed instead, and ``docs/scale-results.md`` records
them along with the machine they came from.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from faults import PROFILES, smoke
from run import ScaleResult, run_profile, setup_database
from tenant import TenantSpec

from shared.db import SessionLocal, engine

# The anchor's own date arithmetic needs no tenant and no database, so it
# moved to test_tenant_days.py (2026-11-23), along with the test that checked
# it; this file only still needs the function itself, for ``_run`` below.
from test_tenant_days import a_whole_working_day

pytestmark = pytest.mark.scale

#: Small enough for CI; big enough to page several times over, to run more
#: people than the ingest concurrency allows at once, and to produce Cowork
#: conversations at a 3% share.
USERS = 500

#: Days of history per profile. The crash profile needs several windows, because
#: the stop is checked between them and a one-window backfill finishes before it
#: can land — which would report a crash that tested nothing.
DAYS = {"crash": 21}


async def _run(profile_name: str) -> ScaleResult:
    # conftest creates metadata tables; replace this throwaway fixture schema
    # with the deployment migrations, including the partial prompt indexes
    # that `run.REQUIRED_MESSAGE_INDEXES` names.
    await setup_database(engine, fresh=True)
    result = await run_profile(
        SessionLocal,
        spec=TenantSpec(users=USERS),
        profile=smoke(PROFILES[profile_name]),
        lookback_days=DAYS.get(profile_name, 1),
        now=a_whole_working_day(datetime.now(timezone.utc)),
        real_waits=False,
    )
    print("\n" + result.report())
    return result


def assert_collected_everything(result: ScaleResult) -> None:
    """The claim the whole scale test exists to make, asserted every time.

    Throttling, slow pages, a dead model and a killed worker change how long
    collection takes and what gets analysed — never what gets stored. Every
    profile is held to this, so it lives here rather than in one test.
    """
    assert result.messages == result.expected_messages
    assert result.licensed_users == result.expected_licensed_users
    # Collecting a window the backfill already covered must add nothing.
    assert result.messages_after_rerun == result.messages_before_rerun
    assert result.directory_people == USERS
    assert result.conversations > 0
    assert result.cowork_conversations > 0
    assert 0 < result.prompts == result.messages
    assert result.retained_interaction_type == "userPrompt"
    assert result.prompt_identity_sets_verified
    assert result.missing_prompt_identities == result.unexpected_prompt_identities == result.non_prompt_messages == 0
    assert result.collected_everything
    assert result.cost_rows > 0
    assert result.audit_records > 0


@pytest.mark.parametrize("profile_name", ["calm", "slow-pages"])
async def test_collection_misses_nothing_and_stores_nothing_twice(
    profile_name: str,
) -> None:
    """The baseline, and the one where a few people hold the run up.

    The three profiles with something else to prove have their own tests below,
    and each of those asserts this same claim; no profile is run twice, because
    the throttled one takes minutes.
    """
    assert_collected_everything(await _run(profile_name))


async def test_throttling_was_survived_rather_than_avoided() -> None:
    """The throttled profile has to have been throttled to prove anything."""
    result = await _run("graph-throttled")

    assert result.throttle_refusals > 0, "nothing was refused, so nothing was survived"
    assert result.analysed > 0, "collection recovered but analysis did not run"
    assert_collected_everything(result)


async def test_exhausted_quota_backlogs_analysis_not_collection() -> None:
    """With no Azure OpenAI quota, collection still finishes and the backlog shows.

    There is no cost ceiling in the app (``docs/consolidation.md``): exhausted
    quota is back-pressure, not failure. Nothing is analysed and nothing is
    written against a conversation as failed — the owed work shows up as a
    backlog instead, to be re-planned and drained once quota returns. Collection
    itself must be unaffected.
    """
    result = await _run("aoai-quota-exhausted")

    assert result.model_calls > 0
    assert result.model_refusals == result.model_calls
    assert result.analysed == 0
    assert result.analysis_candidates > 0
    assert result.analysis_failed == 0, "exhausted quota is back-pressure, not a conversation failure"
    assert result.analysis_backlog == result.analysis_candidates, "every offered conversation should be owed, not lost"
    assert_collected_everything(result)


async def test_a_stopped_backfill_resumes_and_duplicates_nothing() -> None:
    """Stopped part-way, started again: the rest arrives and nothing doubles."""
    result = await _run("crash")

    assert result.crash_requested, "the stop was never requested"
    assert result.crash_cancelled, "the backfill did not report stopping early"
    assert result.crash_left_work, (
        "the backfill finished before the stop landed, so nothing was resumed "
        "and this run proved nothing about resuming"
    )
    assert_collected_everything(result)


def test_the_fake_tenant_uses_the_recorded_payload() -> None:
    """The fake tenant is built from the recorded payload, not a copy of it.

    ``tests/_payloads.py`` is the one place that records what
    ``getAllEnterpriseInteractions`` returns. If the fake tenant ever stopped
    using it, the scale test would keep passing against a payload shape the
    product no longer meets. The model's answers are checked against the real
    schema the same way, inside ``model.py``.
    """
    import _payloads
    import tenant as tenant_module

    assert tenant_module.interaction is _payloads.interaction
