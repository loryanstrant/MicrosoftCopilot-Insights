"""The fake tenant's weekends, checked in seconds rather than in minutes.

The scale smoke run is anchored on a working day (``test_smoke.py``), so it no
longer exercises a weekend at all. That is deliberate — a weekend window makes
about two Cowork tasks across the whole smoke tenant, and two expected rounds
down to none often enough to fail a build for a reason unconnected to the change
under review (``DECISIONS.md``, 2026-11-23).

What must not happen is that weekend behaviour stops being tested anywhere. It is
tested here instead, against the generator on its own: no database, no simulated
Microsoft, no collection, and no reference to the real clock. Every date below is
written down, so this test gives the same answer in a year as it does today.

Deliberately *not* asserted: exact counts. ``tenant.TenantSpec.seed`` is what
fixes them, and pinning them here would mean a seed change had to be re-recorded
in two places. The claims are the ones the fixture rests on: a weekend is quiet,
a weekend is not empty, and a working day is busy enough that Cowork tasks cannot
round away.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tenant import FakeTenant, TenantSpec

#: The same size the CI smoke run uses, so the figures here are the figures that
#: decide whether that run can pass.
USERS = 500

#: One week, written down rather than derived from today. 2026-11-16 is a Monday.
_MONDAY = datetime(2026, 11, 16, 23, 0, tzinfo=timezone.utc)
WORKING_DAYS = tuple(_MONDAY + timedelta(days=n) for n in range(5))
WEEKEND_DAYS = tuple(_MONDAY + timedelta(days=n) for n in (5, 6))


@pytest.fixture(scope="module")
def tenant() -> FakeTenant:
    return FakeTenant(TenantSpec(users=USERS))


def _count(tenant: FakeTenant, day: datetime) -> tuple[int, int]:
    """Conversations on one whole UTC day, and how many were Cowork tasks."""
    conversations = 0
    cowork = 0
    for user_id in tenant.licensed_ids:
        for conversation in tenant.conversations_on(user_id, day):
            conversations += 1
            if conversation["app_class"].endswith("CoworkChat"):
                cowork += 1
    return conversations, cowork


@pytest.mark.parametrize("day", WORKING_DAYS, ids=lambda d: f"{d:%A}")
def test_a_working_day_cannot_round_its_cowork_tasks_away(
    tenant: FakeTenant, day: datetime
) -> None:
    """Every working day has Cowork tasks with room to spare.

    The smoke run asserts at least one. This asserts the margin behind that
    assertion, because *at least one* passing by luck is how the weekend failure
    went unnoticed until it bit.
    """
    conversations, cowork = _count(tenant, day)
    assert conversations > 400, f"{day:%A} made only {conversations} conversations"
    assert cowork >= 5, (
        f"{day:%A} made {cowork} Cowork tasks out of {conversations} conversations, "
        "which is close enough to none that the smoke run would be a coin toss"
    )


@pytest.mark.parametrize("day", WEEKEND_DAYS, ids=lambda d: f"{d:%A}")
def test_a_weekend_is_quiet_rather_than_empty(
    tenant: FakeTenant, day: datetime
) -> None:
    """A weekend still has people working, just far fewer of them.

    ``conversations_on`` drops the chance of being active to 15% of the usual
    share on a Saturday or Sunday. Both halves matter: a weekend that collected
    nothing at all would make a month's history look like it had gaps in it, and
    a weekend as busy as a Tuesday would not be a tenant anybody recognises.
    """
    conversations, _ = _count(tenant, day)
    assert conversations > 0, f"{day:%A} was completely empty"
    busiest = max(_count(tenant, d)[0] for d in WORKING_DAYS)
    assert conversations < busiest / 3, (
        f"{day:%A} made {conversations} conversations against a working day's "
        f"{busiest}, which is not a quiet weekend"
    )


def test_a_weekend_is_why_the_smoke_run_does_not_ask_about_one(
    tenant: FakeTenant,
) -> None:
    """The measurement the smoke run's anchor exists because of.

    Sunday 2026-11-22 produced no Cowork task at all, which is what turned the
    scale smoke job red on ``main`` and on three open pull requests at once. Held
    here so the anchor in ``test_smoke.py`` can never be quietly removed as an
    unexplained precaution: delete it and this test says what comes back.
    """
    conversations, cowork = _count(tenant, WEEKEND_DAYS[1])
    assert conversations > 0
    assert cowork == 0, (
        "this date no longer reproduces the failure the anchor exists for; if the "
        "tenant's seed changed, find the weekend day that does and record it here"
    )


# --- the smoke run's anchor, moved here from test_smoke.py ----------------
#: Moved from ``test_smoke.py`` (2026-11-23) along with the function it
#: supports: this is plain date arithmetic, needs no tenant and no database,
#: and a cheap test has no business living somewhere that marker excludes from
#: every ordinary run.
_WEDNESDAY = 2


def a_whole_working_day(now: datetime) -> datetime:
    """The end of the last complete Wednesday, UTC.

    The smoke run's fixture is generated from the days it asks about, and
    ``tenant.conversations_on`` makes a weekend *quiet rather than empty*: about
    a tenth of the usual people, so about two Cowork tasks expected across all
    500 instead of about twenty. Two expected rounds down to none often enough
    to matter, and on Sunday 2026-11-22 it did — the one-day fixture produced 81
    conversations and no Cowork task at all, so ``cowork_conversations > 0``
    failed on main and on every open branch at once.

    So the run is anchored on a weekday instead of on whichever day CI happened
    to start. Measured over the same fortnight: every weekday gives between 568
    and 644 conversations and between 6 and 26 Cowork tasks, and a weekend gives
    81 to 130 conversations and between 0 and 8.

    The anchor is the *last complete* Wednesday rather than a date written into
    the file, which would eventually age out of the 180 days of Purview history
    the audit stage asks for and fail for a second, less obvious reason. This
    way the window is never more than eight days old and never a weekend.

    The full-scale run is left on the real clock (``run.py``'s command line
    passes no ``now``): it collects a month, so it has working days in it
    whenever it starts, and the figures in ``docs/scale-results.md`` should say
    when they were taken.
    """
    end_of_day = now.replace(hour=23, minute=0, second=0, microsecond=0)
    while end_of_day >= now or end_of_day.weekday() != _WEDNESDAY:
        end_of_day -= timedelta(days=1)
    return end_of_day


@pytest.mark.parametrize("day", range(10))
def test_the_smoke_run_always_asks_about_a_working_day(day: int) -> None:
    """Whichever day CI starts on, the window it asks about is a weekday.

    Ten consecutive start days, so a Saturday and a Sunday are both in here. The
    whole point of the anchor is that a weekend cannot reach the fixture, and
    this is the assertion that says so — ``assert_collected_everything`` can
    only report the consequence, hours later, as a missing Cowork task.
    """
    started = datetime(2026, 11, 22, 18, 10, tzinfo=timezone.utc) + timedelta(days=day)
    anchor = a_whole_working_day(started)
    window_start = anchor - timedelta(days=1)

    assert anchor < started, "the run would ask about a day that has not finished"
    assert started - anchor <= timedelta(days=8), (
        "the window must stay inside the 180 days of Purview history the audit "
        "stage asks for, with room to spare"
    )
    for at in (window_start, anchor):
        assert at.weekday() < 5, f"{at:%A} is a weekend, so the fixture is nearly empty"


def test_declared_history_window_stays_bounded_during_wider_replay_reads():
    floor = _MONDAY - timedelta(days=1)
    tenant = FakeTenant(TenantSpec(users=32, history_start=floor))
    before = sum(len(tenant.interactions(uid, floor - timedelta(days=30), floor)) for uid in tenant.licensed_ids)
    assert before == 0
    expected = sum(len(tenant.interactions(uid, floor, _MONDAY)) for uid in tenant.licensed_ids)
    actual = sum(len(tenant.interactions(uid, floor - timedelta(days=30), _MONDAY)) for uid in tenant.licensed_ids)
    assert expected == actual and actual > 0


def test_audit_fixture_exposes_explicit_prompt_identities_for_generated_cowork():
    from tenant import TENANT_ID
    from shared.usage_facts import extract
    tenant = FakeTenant(TenantSpec(users=32, cowork_share=1.0))
    rows = tenant.audit_records(_MONDAY - timedelta(days=1), _MONDAY)
    assert rows
    for raw in rows:
        assert raw["auditData"]["OrganizationId"] == TENANT_ID
        candidates = extract("audit", raw, tenant_id=TENANT_ID, account_id=raw["userId"])
        assert all(c["reason"] is None and c["identity"] for c in candidates)
        assert any(c["kind"] == "prompt" for c in candidates)
