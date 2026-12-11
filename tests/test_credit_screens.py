"""The funding split, the freshness watermarks, the estimate-vs-historical task
basis, and estimated remaining credits per person — the credit screens' contract
(``docs/specs/phase-8-cost-and-value.md`` -> 8c.1-8c.8).

Reuses the fixtures already in the suite rather than inventing a new harness:
``_world`` from test_costs.py puts Bob and Alice's Cowork tasks in place and
``_measure`` puts their credits on those tasks in the measured table, and
``_seed`` from test_derive.py is the raw conversation seed when no per-task
credit figure is needed.

``cost_report`` and ``personal_costs`` call ``worker.headroom.headroom_for_users``
with no way to pin ``now`` from here, so the headroom fixtures below anchor to
the real UTC "today" rather than a fixed date — the same month-start arithmetic
``worker.headroom`` itself uses. Pinning them to a fixed past date would make
every one of these tests fail once that date falls out of "this month".
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from api import metrics
from api.metrics import BETA_SOURCE_NOTE, TaskFilter
from shared.models import (
    ConversationCredit,
    CreditBalance,
    CreditDayStatus,
    CreditFundingMonth,
    CreditPolicyGroup,
    CreditPolicyGroupMember,
    CreditServiceDay,
    CreditSpendingPolicy,
    CreditUserDay,
)
from worker import headroom as headroom_mod
from worker.headroom import LIMB_PERSONAL, LIMB_POLICY
from worker.taskcredits import BASIS_APPORTIONED, BASIS_EQUAL, BASIS_MATCHED
from tests.test_costs import _measure, _world
from tests.test_derive import _seed

UNIT = "copilotCredit"


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _month() -> str:
    return _today().strftime("%Y-%m")


def _complete_today(session, day: date | None = None) -> None:
    session.add(CreditDayStatus(report="user", usage_date=day or _today(), complete=True, rows=1))


def _service_used(session, amount: float, day: date | None = None) -> None:
    session.add(
        CreditServiceDay(usage_date=day or _today(), service_id="cowork", consumed_quantity=amount, unit=UNIT)
    )


def _used(session, user_id: str, amount: float, day: date | None = None) -> None:
    session.add(
        CreditUserDay(usage_date=day or _today(), user_id=user_id, consumed_quantity=amount, unit=UNIT)
    )


def _balance(
    session,
    *,
    method: str = "prepaidCredits",
    purchased: float | None = 10000.0,
    consumed: float | None = 1000.0,
    remaining: float | None = 9000.0,
    provider_as_of: datetime | None = None,
    fetched_at: datetime | None = None,
) -> None:
    kwargs = dict(
        billing_method=method, purchased_quantity=purchased, consumed_quantity=consumed,
        remaining_quantity=remaining, unit=UNIT, provider_as_of=provider_as_of,
    )
    if fetched_at is not None:
        kwargs["fetched_at"] = fetched_at
    session.add(CreditBalance(**kwargs))


def _policy_groups(session, policy_id: str, group_id: str, *, per_user: float = 100.0, period: float = 5000.0) -> None:
    session.add(
        CreditSpendingPolicy(
            policy_id=policy_id, audience="selected_groups", display_name="Finance credit cap",
            period_limit_value=period, period_limit_unit=UNIT, period_limit_unlimited=False,
            per_user_limit_value=per_user, per_user_limit_unit=UNIT, per_user_limit_unlimited=False,
        )
    )
    session.add(CreditPolicyGroup(policy_id=policy_id, group_id=group_id, display_name=group_id))


def _policy_all_users(session, policy_id: str = "policy-everyone", *, period: float = 1000.0) -> None:
    # No per-person limit at all: only the policy's own period limit can bind.
    session.add(
        CreditSpendingPolicy(
            policy_id=policy_id, audience="all_users", display_name="Everyone",
            period_limit_value=period, period_limit_unit=UNIT, period_limit_unlimited=False,
            per_user_limit_value=None, per_user_limit_unit=None, per_user_limit_unlimited=True,
        )
    )


def _member(session, group_id: str, user_id: str) -> None:
    session.add(CreditPolicyGroupMember(group_id=group_id, user_id=user_id))


# --- the funding split (Cost screen) -----------------------------------------
async def test_the_funding_split_is_four_rows_and_never_one_total(session) -> None:
    # Microsoft reported only two of the four measured classes this month. The
    # other two still have to appear, named, with nothing to show — never
    # folded into one total and never silently dropped.
    session.add_all([
        CreditFundingMonth(period_month=_month(), funding_class="prepaid", consumed_quantity=120.5, unit=UNIT),
        CreditFundingMonth(period_month=_month(), funding_class="overage", consumed_quantity=30.0, unit=UNIT),
    ])
    await session.commit()

    source = (await metrics.cost_report(session, f=TaskFilter()))["credits_source"]
    funding = source["funding"]

    assert [row["funding_class"] for row in funding] == ["prepaid", "payAsYouGo", "overage", "nonBillable"]
    prepaid, paygo, overage, non_billable = funding
    assert prepaid["credits"] == 120.5 and prepaid["reported"] is True
    assert overage["credits"] == 30.0 and overage["reported"] is True
    # Never reported this month, shown as such rather than as a zero.
    assert paygo["credits"] is None and paygo["reported"] is False
    assert non_billable["credits"] is None and non_billable["reported"] is False


async def test_a_funding_class_never_seen_before_is_appended_under_its_own_name(session) -> None:
    session.add_all([
        CreditFundingMonth(period_month=_month(), funding_class="prepaid", consumed_quantity=10.0, unit=UNIT),
        # A class Microsoft has not published before. It has to show up under
        # its own name — never folded into one of the four measured classes
        # and never dropped (docs/sources/copilot-credits.md -> Rule 9).
        CreditFundingMonth(period_month=_month(), funding_class="goodwillCredit", consumed_quantity=42.0, unit=UNIT),
    ])
    await session.commit()

    funding = (await metrics.cost_report(session, f=TaskFilter()))["credits_source"]["funding"]

    assert len(funding) == 5
    assert {row["funding_class"] for row in funding[:4]} == {"prepaid", "payAsYouGo", "overage", "nonBillable"}
    extra = funding[-1]
    assert extra["funding_class"] == "goodwillCredit"
    assert extra["label"] == "goodwillCredit"
    assert extra["credits"] == 42.0 and extra["reported"] is True


async def test_funding_as_of_is_microsofts_watermark_not_the_fetch_time(session) -> None:
    provider_as_of = datetime(2026, 1, 5, 3, 30, tzinfo=timezone.utc)
    fetched_at = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    session.add(CreditFundingMonth(
        period_month=_month(), funding_class="prepaid", consumed_quantity=10.0, unit=UNIT,
        provider_as_of=provider_as_of, fetched_at=fetched_at,
    ))
    await session.commit()

    source = (await metrics.cost_report(session, f=TaskFilter()))["credits_source"]

    # Microsoft's own watermark surfaces, not the time this product happened
    # to read it — the two are different claims and are measured to disagree.
    # (SQLite round-trips naive datetimes, so compare without the +00:00 tail.)
    assert source["funding_as_of"] == provider_as_of.replace(tzinfo=None).isoformat()
    assert source["funding_as_of"] != fetched_at.replace(tzinfo=None).isoformat()


async def test_balance_as_of_is_microsofts_watermark_and_non_billable_is_never_subtracted(session) -> None:
    provider_as_of = datetime(2026, 2, 1, 4, 0, tzinfo=timezone.utc)
    fetched_at = datetime(2026, 7, 1, 0, 0, tzinfo=timezone.utc)
    _balance(
        session, purchased=1000.0, consumed=200.0, remaining=800.0,
        provider_as_of=provider_as_of, fetched_at=fetched_at,
    )
    # A heap of non-billable use this month — consumption nobody paid for,
    # which must never come out of the paid balance above.
    session.add(CreditFundingMonth(period_month=_month(), funding_class="nonBillable", consumed_quantity=500.0, unit=UNIT))
    await session.commit()

    source = (await metrics.cost_report(session, f=TaskFilter()))["credits_source"]
    balance = source["balance"][0]

    assert source["balance_as_of"] == provider_as_of.replace(tzinfo=None).isoformat()
    assert source["balance_as_of"] != fetched_at.replace(tzinfo=None).isoformat()
    # 800, exactly as Microsoft published it — never 1000 - 200 - 500.
    assert balance["remaining"] == 800.0


# --- today's estimate vs the historical rows, counted separately (8c.1, 8c.2) ---
async def test_task_basis_counts_the_current_estimate_and_the_historical_rows_separately(session) -> None:
    """Rows written before the replies stopped being kept still have to count.

    Nothing is matched to a billing session any more, and nothing is shared out
    by working time, so both of those bases are historical
    (``worker.taskcredits.HISTORICAL_BASES``). The rows carrying them are still
    in the table, though — a day Microsoft sends no fresh billing sessions for
    is never rebuilt — so a read path that could not recognise them would
    simply lose their credits off the screen. They are counted under their own
    name, apart from the equal share this product writes today, so that neither
    figure is shown as though it had been worked out the other way.
    """
    await _seed(session)
    session.add_all([
        # The only basis written now: this person's credits for the day, shared
        # equally across their tasks for the day.
        ConversationCredit(conversation_id="h2", user_id="bob", usage_date=date(2026, 10, 6),
                            credits=2.5, unit=UNIT, basis=BASIS_EQUAL),
        # Two tasks each matched to their own billing session by time, back when
        # a task's end was known from Copilot's last reply.
        ConversationCredit(conversation_id="h0", user_id="bob", usage_date=date(2026, 10, 6),
                            credits=5.0, unit=UNIT, basis=BASIS_MATCHED),
        ConversationCredit(conversation_id="h1", user_id="bob", usage_date=date(2026, 10, 6),
                            credits=4.0, unit=UNIT, basis=BASIS_MATCHED),
        # And one shared out in proportion to working time, read from those same
        # replies — a third way of arriving at a figure, and historical too.
        ConversationCredit(conversation_id="typed", user_id="alice", usage_date=date(2026, 10, 1),
                            credits=3.0, unit=UNIT, basis=BASIS_APPORTIONED),
    ])
    await session.commit()

    basis = (await metrics.cost_report(session, f=TaskFilter()))["credits_source"]["task_basis"]

    assert basis["estimated_tasks"] == 1 and basis["estimated_credits"] == 2.5
    assert basis["legacy_tasks"] == 3 and basis["legacy_credits"] == 12.0
    # The flag a screen reads to caption those three as historical rather than
    # standing them beside today's estimate unlabelled.
    assert basis["legacy_estimate"] is True
    assert basis["unit"] == UNIT


# --- an empty answer is not an error (8a) ------------------------------------
async def test_credits_source_says_collected_is_false_when_nothing_has_been_collected(session) -> None:
    report = await metrics.cost_report(session, f=TaskFilter())

    assert report["credits_source"]["collected"] is False
    # Nothing has been read from Microsoft at all — not a crash, and not a
    # zero that could be mistaken for "nobody spent a credit".
    assert report["credits"] == 0
    assert report["people_rows"] == []


# --- remaining credits per person (8c.4-8c.8) --------------------------------
async def test_people_rows_remaining_matches_the_one_at_a_time_answer(session) -> None:
    await _world(session)
    # The people table is built from the tasks that have a credit figure, and
    # that figure is read from the measured table.
    await _measure(session)
    _complete_today(session)
    _policy_groups(session, "policy-finance", "group-finance", per_user=100.0, period=5000.0)
    _member(session, "group-finance", "alice")
    _member(session, "group-finance", "bob")
    _used(session, "alice", 10.0)
    _used(session, "bob", 20.0)
    _balance(session, remaining=500.0)
    await session.commit()

    report = await metrics.cost_report(session, f=TaskFilter())
    rows = {row["user_id"]: row for row in report["people_rows"]}
    assert set(rows) == {"alice", "bob"}  # the two people with a credit figure

    for user_id in rows:
        # headroom_for_users is the only implementation now — the batch path
        # and asking one person at a time have to agree, which is the whole
        # point of this test.
        one = await headroom_mod.headroom_for_user(session, user_id)
        assert rows[user_id]["remaining"] == one.remaining
        assert rows[user_id]["remaining_unit"] == one.unit
        assert rows[user_id]["binds"] == one.binds


async def test_an_all_users_only_cap_marks_remaining_inferred(session) -> None:
    await _world(session)
    await _measure(session)
    _complete_today(session)
    # The only cap in the tenant is an all-users policy: Microsoft does not
    # report what it has used directly, so the figure has to be inferred from
    # the tenant total (8c.5), and that has to be labelled, not just computed.
    _policy_all_users(session, period=1000.0)
    _service_used(session, 50.0)
    await session.commit()

    report = await metrics.cost_report(session, f=TaskFilter())
    alice = next(row for row in report["people_rows"] if row["user_id"] == "alice")

    assert alice["binds"] == LIMB_POLICY
    assert alice["remaining_inferred"] is True


async def test_personal_costs_remaining_is_an_estimate_naming_what_binds(session) -> None:
    await _world(session)
    _complete_today(session)
    _policy_groups(session, "policy-finance", "group-finance", per_user=50.0, period=500.0)
    _member(session, "group-finance", "alice")
    _used(session, "alice", 10.0)
    _balance(session, remaining=200.0)
    await session.commit()

    result = await metrics.personal_costs(session, "alice")

    assert result["remaining"]["estimate"] is True
    # Personal (50 - 10 = 40) is tighter than policy (500 - 10 = 460) and pool
    # (Microsoft's own 200), so personal is the one that binds.
    assert result["remaining"]["binds"] == LIMB_PERSONAL
    assert result["remaining"]["credits"] == 40.0
    assert result["credits_source"]["note"] == BETA_SOURCE_NOTE


async def test_personal_costs_works_out_one_persons_remaining_and_not_everybodys(
    session, monkeypatch
) -> None:
    # Your costs compares one person with the organisation, so it asks for the
    # organisation's whole cost report — but it shows a remaining figure for one
    # person only. Working one out for every person in the tenant and throwing
    # them away would make this page cost more the bigger the organisation is,
    # which is the opposite of what the batching above is for.
    await _world(session)
    await _measure(session)
    _complete_today(session)
    _policy_groups(session, "policy-finance", "group-finance", per_user=50.0, period=500.0)
    _member(session, "group-finance", "alice")
    _used(session, "alice", 10.0)
    await session.commit()

    asked: list[list[str]] = []
    real = headroom_mod.headroom_for_users

    async def spy(sess, user_ids, **kwargs):
        asked.append(list(user_ids))
        return await real(sess, user_ids, **kwargs)

    monkeypatch.setattr(headroom_mod, "headroom_for_users", spy)
    result = await metrics.personal_costs(session, "alice")

    assert result["remaining"]["credits"] == 40.0
    assert asked == [["alice"]]


# --- one task's own figure (8c.1, 8c.2) --------------------------------------
async def test_task_detail_reports_matched_and_apportioned_credits_bases(session) -> None:
    await _seed(session)
    session.add_all([
        ConversationCredit(conversation_id="h0", user_id="bob", usage_date=date(2026, 10, 6),
                            credits=12.34, unit=UNIT, basis=BASIS_MATCHED),
        ConversationCredit(conversation_id="typed", user_id="alice", usage_date=date(2026, 10, 1),
                            credits=1.5, unit=UNIT, basis=BASIS_APPORTIONED),
    ])
    await session.commit()

    matched = await metrics.task_detail(session, "h0")
    assert matched["task"]["credits_basis"] == BASIS_MATCHED
    assert matched["task"]["credits"] == 12.34
    assert "credits_measured" not in matched["task"]
    assert matched["task"]["credits_note"] == "Historical estimate; the stored amount is unchanged."

    apportioned = await metrics.task_detail(session, "typed")
    assert apportioned["task"]["credits_basis"] == BASIS_APPORTIONED
    assert apportioned["task"]["credits"] == 1.5
    assert "credits_measured" not in apportioned["task"]
    assert apportioned["task"]["credits_note"] == "Historical estimate; the stored amount is unchanged."
