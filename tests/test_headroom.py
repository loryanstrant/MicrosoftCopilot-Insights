"""Estimated remaining credits per person (8c.4 - 8c.8).

The product has no authoritative per-person balance: Microsoft's own needs a
permission this tenant does not hold. So the figure is assembled from three
limits that can each run out first, and the whole point of these tests is that
it never pretends to be more than it is — it says which limit binds, how current
it is, what was inferred rather than read, and what is missing.

Offline: these read rows, not Graph.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from shared.models import (
    CreditBalance,
    CreditDayStatus,
    CreditPolicyGroup,
    CreditPolicyGroupMember,
    CreditServiceDay,
    CreditSpendingPolicy,
    CreditUserDay,
)
from worker.headroom import (
    LIMB_PERSONAL,
    LIMB_POLICY,
    LIMB_POOL,
    headroom_for_user,
)
from worker.policies import BASIS_ALL_USERS, BASIS_NONE, BASIS_SELECTED_GROUPS

NOW = datetime(2026, 11, 19, 6, 0, tzinfo=timezone.utc)
MONTH_START = date(2026, 11, 1)
THROUGH = date(2026, 11, 18)
UNIT = "copilotCredit"


def _complete_day(session, day: date = THROUGH, *, report: str = "user") -> None:
    session.add(
        CreditDayStatus(report=report, usage_date=day, complete=True, rows=1)
    )


def _policy(
    session,
    policy_id: str = "policy-finance",
    *,
    audience: str = "selected_groups",
    name: str = "Finance credit cap",
    period: float | None = 5000.0,
    period_unlimited: bool | None = False,
    per_user: float | None = 100.0,
    per_user_unlimited: bool | None = False,
    groups: list[str] | None = None,
    unit: str = UNIT,
) -> None:
    session.add(
        CreditSpendingPolicy(
            policy_id=policy_id,
            audience=audience,
            display_name=name,
            period_limit_value=period,
            period_limit_unit=unit if period is not None else None,
            period_limit_unlimited=period_unlimited,
            per_user_limit_value=per_user,
            per_user_limit_unit=unit if per_user is not None else None,
            per_user_limit_unlimited=per_user_unlimited,
        )
    )
    for group_id in groups or []:
        session.add(
            CreditPolicyGroup(policy_id=policy_id, group_id=group_id, display_name=group_id)
        )


def _member(session, group_id: str, user_id: str) -> None:
    session.add(CreditPolicyGroupMember(group_id=group_id, user_id=user_id))


def _used(session, user_id: str, amount: float, *, day: date = THROUGH) -> None:
    session.add(
        CreditUserDay(
            usage_date=day, user_id=user_id, consumed_quantity=amount, unit=UNIT
        )
    )


def _service_used(session, amount: float, *, day: date = THROUGH) -> None:
    session.add(
        CreditServiceDay(
            usage_date=day, service_id="cowork", consumed_quantity=amount, unit=UNIT
        )
    )


def _balance(
    session,
    *,
    method: str = "prepaidCredits",
    purchased: float | None = 10000.0,
    consumed: float | None = 1000.0,
    remaining: float | None = 9000.0,
) -> None:
    session.add(
        CreditBalance(
            billing_method=method,
            purchased_quantity=purchased,
            consumed_quantity=consumed,
            remaining_quantity=remaining,
            unit=UNIT,
            provider_as_of=datetime(2026, 11, 19, 3, 30, tzinfo=timezone.utc),
        )
    )


def _limb(result, kind: str):
    return next(limb for limb in result.limbs if limb.kind == kind)


# --- which limit binds (8c.4) ------------------------------------------------
async def test_the_smallest_of_the_three_limits_is_the_one_shown(session) -> None:
    _complete_day(session)
    _policy(session, groups=["group-finance"])
    _member(session, "group-finance", "user-1")
    _used(session, "user-1", 40.0)
    _balance(session, remaining=20.0)
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    # Personal: 100 - 40 = 60. Policy: 5000 - 40 = 4960. Pool: 20.
    assert result.remaining == 20.0
    assert result.binds == LIMB_POOL
    assert result.unit == UNIT
    assert _limb(result, LIMB_PERSONAL).headroom == 60.0
    assert _limb(result, LIMB_POLICY).headroom == 4960.0


async def test_the_answer_says_which_limit_binds_and_how_current_it_is(session) -> None:
    _complete_day(session)
    _policy(session, groups=["group-finance"], per_user=50.0)
    _member(session, "group-finance", "user-1")
    _used(session, "user-1", 10.0)
    _balance(session)
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    assert result.remaining == 40.0
    assert result.binds == LIMB_PERSONAL
    assert result.period_start == MONTH_START
    assert result.through == THROUGH
    assert "their own limit" in result.detail
    assert "18 November" in result.detail


async def test_a_person_in_two_of_one_policys_groups_is_counted_once(session) -> None:
    # Both groups are in the same policy's audience. Summing the policy's *group*
    # records would charge this person's use twice; summing its distinct members
    # cannot.
    _complete_day(session)
    _policy(session, groups=["group-a", "group-b"], per_user=None, per_user_unlimited=True)
    _member(session, "group-a", "user-1")
    _member(session, "group-b", "user-1")
    _used(session, "user-1", 300.0)
    _balance(session)
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    policy = _limb(result, LIMB_POLICY)
    assert policy.used == 300.0
    assert policy.headroom == 4700.0
    assert "1 person" in policy.detail


# --- inferred, not read (8c.5) ----------------------------------------------
async def test_an_all_users_policys_headroom_is_labelled_inferred(session) -> None:
    _complete_day(session)
    _policy(
        session,
        "policy-everyone",
        audience="all_users",
        name="Everyone",
        period=1000.0,
        per_user=None,
        per_user_unlimited=True,
    )
    # A separate policy covering named groups, whose consumption has to come out
    # of the tenant total before the all-users audience can be worked out.
    _policy(session, "policy-finance", groups=["group-finance"], period=500.0)
    _member(session, "group-finance", "user-finance")
    _used(session, "user-finance", 120.0)
    _used(session, "user-1", 30.0)
    _service_used(session, 150.0)
    _balance(session)
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    assert result.policy.basis == BASIS_ALL_USERS
    policy = _limb(result, LIMB_POLICY)
    assert policy.inferred is True
    # 150 across the tenant, 120 of it inside the named-groups policy.
    assert policy.used == 30.0
    assert policy.headroom == 970.0
    assert "Inferred, not read" in policy.detail


async def test_an_inferred_headroom_with_no_tenant_total_says_so(session) -> None:
    _complete_day(session)
    _policy(
        session,
        "policy-everyone",
        audience="all_users",
        period=1000.0,
        per_user=None,
        per_user_unlimited=True,
    )
    _balance(session, remaining=25.0)
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    policy = _limb(result, LIMB_POLICY)
    assert policy.unreadable is True
    assert policy.headroom is None
    # The pool is still a real limit, so an answer is still given.
    assert result.remaining == 25.0
    assert result.binds == LIMB_POOL


# --- pay-as-you-go has no pool (8c.6) ---------------------------------------
async def test_pay_as_you_go_has_no_pool_limb_rather_than_an_infinite_one(
    session,
) -> None:
    _complete_day(session)
    _policy(session, groups=["group-finance"])
    _member(session, "group-finance", "user-1")
    _used(session, "user-1", 25.0)
    _balance(
        session,
        method="payAsYouGo",
        purchased=None,
        consumed=400.0,
        remaining=None,
    )
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    pool = _limb(result, LIMB_POOL)
    assert pool.absent is True
    assert pool.headroom is None
    assert "no pool of credits to run out of" in pool.detail
    assert "not the same as an unlimited one" in pool.detail
    # The limits that do exist still answer.
    assert result.remaining == 75.0
    assert result.binds == LIMB_PERSONAL


async def test_a_balance_that_has_not_been_collected_is_not_read_as_plenty(
    session,
) -> None:
    _complete_day(session)
    _policy(session, groups=["group-finance"])
    _member(session, "group-finance", "user-1")
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    pool = _limb(result, LIMB_POOL)
    assert pool.unreadable is True
    assert pool.absent is False
    assert "not the same as there being plenty" in pool.detail


# --- a cap is never invented (8c.7, 8c.8) -----------------------------------
async def test_purchased_credits_are_never_treated_as_the_remaining_figure(
    session,
) -> None:
    # Microsoft's own remaining figure disagrees with purchased less consumed,
    # because purchased is not a cap and non-billable use does not come out of a
    # paid pool. The published figure wins.
    _complete_day(session)
    _balance(session, purchased=1000.0, consumed=100.0, remaining=50.0)
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    pool = _limb(result, LIMB_POOL)
    assert pool.headroom == 50.0
    assert result.remaining == 50.0


async def test_an_unlimited_per_person_limit_is_absent_not_a_cap(session) -> None:
    _complete_day(session)
    _policy(
        session,
        groups=["group-finance"],
        per_user=None,
        per_user_unlimited=True,
    )
    _member(session, "group-finance", "user-1")
    _used(session, "user-1", 10.0)
    _balance(session)
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    personal = _limb(result, LIMB_PERSONAL)
    assert personal.absent is True
    assert personal.headroom is None
    assert "sets no limit on one person" in personal.detail
    assert result.binds == LIMB_POLICY


async def test_a_limit_shape_that_could_not_be_read_is_never_shown_as_no_limit(
    session,
) -> None:
    # ``unlimited`` of NULL is the collector saying "this came back in a shape we
    # have not seen". Showing that as "no limit" would turn an unread cap into a
    # green light.
    _complete_day(session)
    _policy(
        session,
        groups=["group-finance"],
        per_user=None,
        per_user_unlimited=None,
    )
    _member(session, "group-finance", "user-1")
    _balance(session)
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    personal = _limb(result, LIMB_PERSONAL)
    assert personal.unreadable is True
    assert personal.absent is False
    assert personal.headroom is None


async def test_every_answer_says_it_is_an_estimate_and_that_today_is_missing(
    session,
) -> None:
    _complete_day(session)
    _policy(session, groups=["group-finance"])
    _member(session, "group-finance", "user-1")
    _balance(session)
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    assert result.estimate is True
    assert any("Today is not counted yet" in note for note in result.notes)
    assert result.detail.startswith("An estimate")


async def test_no_completed_day_this_month_gives_no_figure_rather_than_a_wrong_one(
    session,
) -> None:
    # A day Microsoft has not finished reporting, and one from last month.
    session.add(CreditDayStatus(report="user", usage_date=THROUGH, complete=False, rows=0))
    _complete_day(session, date(2026, 10, 31))
    _policy(session, groups=["group-finance"])
    _member(session, "group-finance", "user-1")
    _balance(session)
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    assert result.remaining is None
    assert result.through is None
    assert result.limbs == ()
    assert "not finished reporting any day of this month" in result.detail


async def test_somebody_no_policy_covers_still_gets_an_answer_in_words(
    session,
) -> None:
    _complete_day(session)
    _balance(session, remaining=77.0)
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    assert result.policy.basis == BASIS_NONE
    personal = _limb(result, LIMB_PERSONAL)
    assert personal.absent is True
    assert "No spending policy covers this person" in personal.detail
    # The shared pool still binds them, because they still draw on it.
    assert result.remaining == 77.0
    assert result.binds == LIMB_POOL


async def test_two_policies_covering_one_person_use_the_tighter_limit(session) -> None:
    _complete_day(session)
    _policy(session, "policy-a", groups=["group-a"], per_user=100.0, period=5000.0)
    _policy(session, "policy-b", groups=["group-b"], per_user=30.0, period=4000.0)
    _member(session, "group-a", "user-1")
    _member(session, "group-b", "user-1")
    _used(session, "user-1", 10.0)
    _balance(session)
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    assert result.policy.basis == BASIS_SELECTED_GROUPS
    assert result.policy.ambiguous is True
    # Microsoft does not publish which policy wins, so the tightest limit is
    # used and the ambiguity is reported rather than resolved.
    assert _limb(result, LIMB_PERSONAL).headroom == 20.0
    assert any("tightest" in note for note in result.notes)


async def test_two_limits_in_different_units_are_not_compared(session) -> None:
    # The smaller number is not the tighter limit when the two are counted in
    # different things. "Could not be read" is the honest answer, and it is
    # never shown as "no limit".
    _complete_day(session)
    _policy(session, "policy-a", groups=["group-a"], per_user=100.0, period=5000.0)
    _policy(
        session,
        "policy-b",
        groups=["group-b"],
        per_user=30.0,
        period=4000.0,
        unit="somethingElse",
    )
    _member(session, "group-a", "user-1")
    _member(session, "group-b", "user-1")
    _used(session, "user-1", 10.0)
    _balance(session, remaining=5000.0)
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    personal = _limb(result, LIMB_PERSONAL)
    assert personal.unreadable is True
    assert personal.absent is False
    assert personal.headroom is None
    assert "different units of measure" in personal.detail
    # The pool is still readable, so an answer is still given — from the limit
    # that could be read, not from a comparison that could not be made.
    assert result.binds == LIMB_POOL
    assert result.remaining == 5000.0


async def test_use_before_this_month_is_not_counted_against_this_months_limit(
    session,
) -> None:
    _complete_day(session)
    _policy(session, groups=["group-finance"], per_user=100.0)
    _member(session, "group-finance", "user-1")
    _used(session, "user-1", 90.0, day=date(2026, 10, 20))
    _used(session, "user-1", 5.0)
    _balance(session)
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    # Monthly packs reset on the first at 00:00 UTC.
    assert _limb(result, LIMB_PERSONAL).used == 5.0
    assert result.remaining == 95.0


async def test_a_day_microsoft_has_not_finished_is_not_counted(session) -> None:
    _complete_day(session)
    session.add(
        CreditDayStatus(report="user", usage_date=date(2026, 11, 19), complete=False, rows=0)
    )
    _policy(session, groups=["group-finance"], per_user=100.0)
    _member(session, "group-finance", "user-1")
    _used(session, "user-1", 5.0)
    _used(session, "user-1", 50.0, day=date(2026, 11, 19))
    _balance(session)
    await session.commit()

    result = await headroom_for_user(session, "user-1", now=NOW)

    assert result.through == THROUGH
    assert _limb(result, LIMB_PERSONAL).used == 5.0
