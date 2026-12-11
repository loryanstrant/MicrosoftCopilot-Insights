"""Azure cost, what a Copilot Credit costs, the credit reports — and who may
see them.

Credits are read from Microsoft (``worker.credits``) and shared out across tasks
by ``worker.taskcredits``; there is no upload, and the admin-centre CSV imports
are gone (``docs/specs/phase-8-cost-and-value.md`` -> 8d). So the fixtures here seed
the measured table, ``conversation_credits``, directly rather than loading an
export and sharing it out.
"""
from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest_asyncio
from asgi_lifespan import LifespanManager
from sqlalchemy import select

from api import metrics
from api.auth import create_access_token
from api.metrics import TaskFilter
from shared.db import SessionLocal
from shared.models import (
    COWORK_ONLY,
    AppConfig,
    AzureDailyCost,
    Conversation,
    ConversationCredit,
    CreditFundingMonth,
    EntraUser,
    JobRun,
)
from worker import costs
from worker.derive import derive_all
from worker.graph import GraphError
from worker.taskcredits import BASIS_EQUAL
from tests.test_derive import NOW, _seed

OCT = (date(2026, 10, 1), date(2026, 10, 13))

#: A sentence shaped like a quoted prompt, standing in for whatever Cost
#: Management's error body might quote back at us. It must never reach
#: ``job.stats`` — only the exception's class, status and code may
#: (``shared.diagnostics.safe_error``).
CANARY = "403: the request for the Henderson tender summary was denied"

#: The unit Microsoft returns for a credit figure, as the collector stores it.
UNIT = "copilotCredit"

#: What Bob and Alice spent in October, as the measured reports have it. The
#: report assertions below are written against these two figures.
OCTOBER_CREDITS = {"bob": 300.0, "alice": 100.0}


async def _world(s):
    await _seed(s)
    for uid, upn in (("alice", "Alice@strantheavy.example"), ("bob", "bob@strantheavy.example")):
        (await s.get(EntraUser, uid)).upn = upn
    await s.commit()
    await derive_all(s, now=NOW)


async def _measure(s, credits: dict[str, float] | None = None, period=OCT) -> int:
    """Put each person's credits onto their tasks in ``conversation_credits``.

    Every per-task credit figure the screens show is read from the measured
    table, so a test about what a report says has to seed it there. What is
    seeded is the shape :mod:`worker.taskcredits` writes now: the person's
    credits shared **equally** across their Cowork tasks in the period, under
    ``apportioned_equally``, which is the only basis that module writes.

    Nothing weights a task any more, and the fixture must not pretend
    otherwise. The share used to be proportional to how long each task worked,
    with a floor under it so a task that barely ran still carried something,
    and both figures were read from Copilot's replies — which are not stored
    (``docs/specs/prompts-only-retention.md``). An equal share says plainly
    that nothing is known about the relative size of the tasks, where a weight
    rebuilt from prompt timings would dress that ignorance up as proportion.

    The tasks are ordered by id and the last one takes the rounding remainder,
    exactly as ``worker.taskcredits._share`` does, so the seeded shares add
    back up to the total the report assertions below are written against
    instead of landing a fraction under it.

    ``conversation_credits`` carries no period, only ``usage_date``: the day of
    the billing session that paid for the task. The task's own day is that day
    for these fixtures, every one of which runs inside the period and well clear
    of midnight.
    """
    start, end = period
    written = 0
    for user_id, total in (credits or OCTOBER_CREDITS).items():
        tasks = (await s.execute(
            select(
                Conversation.conversation_id,
                Conversation.conversation_date,
            )
            .where(
                COWORK_ONLY,
                Conversation.user_id == user_id,
                Conversation.conversation_date >= start,
                Conversation.conversation_date <= end,
            )
            .order_by(Conversation.conversation_id)
        )).all()
        if not tasks:
            continue
        each = total / len(tasks)
        for i, t in enumerate(tasks):
            share = each if i < len(tasks) - 1 else total - each * (len(tasks) - 1)
            s.add(ConversationCredit(
                conversation_id=t.conversation_id,
                user_id=user_id,
                usage_date=t.conversation_date,
                credits=share,
                unit=UNIT,
                basis=BASIS_EQUAL,
            ))
            written += 1
    await s.commit()
    return written


# --- reading Azure's own rows ----------------------------------------------------------
def test_cost_rows_sum_per_key_and_read_usage_dates():
    pages = [{
        "columns": [{"name": "Cost"}, {"name": "UsageDate"}, {"name": "ResourceGroupName"},
                    {"name": "MeterCategory"}, {"name": "Currency"}],
        "rows": [[1.5, 20261005, "RG-Copilot", "Microsoft Copilot", "AUD"],
                 [2.0, 20261005, "rg-copilot", "Microsoft Copilot", "AUD"],
                 [9.0, 20261005, "rg-web", "Virtual Machines", "AUD"],
                 [1.0, "bad", "rg", "x", "AUD"]],
    }]
    rows = costs.cost_rows("sub", pages)
    copilot = next(r for r in rows if r["resource_group"] == "rg-copilot")
    assert copilot["cost"] == 3.5 and copilot["cost_date"] == date(2026, 10, 5)
    assert len(rows) == 2
    cfg = AppConfig(cost_meter_keywords=["copilot"], cost_resource_groups=[])
    assert costs.is_copilot_cost(copilot, cfg)
    assert not costs.is_copilot_cost(next(r for r in rows if r["resource_group"] == "rg-web"), cfg)
    assert not costs.is_copilot_cost(copilot, AppConfig(cost_resource_groups=["rg-other"]))


# --- price -------------------------------------------------------------------------------
async def test_price_comes_from_settings_azure_or_the_list_price(session):
    session.add(AppConfig(id=1, cost_currency="AUD"))
    await session.commit()
    # Nothing to go on: Microsoft's list price, in US dollars even though
    # Settings says AUD — a US price must never be labelled as another currency.
    assert await costs.credit_price(session) == {"price": 0.01, "currency": "USD", "source": "list", "months": []}
    (await session.get(AppConfig, 1)).cost_currency = None
    session.add(CreditFundingMonth(period_month="2026-10", funding_class="payAsYouGo",
                                   consumed_quantity=450.0, unit=UNIT))
    session.add_all([
        AzureDailyCost(cost_date=date(2026, 10, 5), subscription_id="s", resource_group="rg",
                       meter_category="Microsoft Copilot", cost=4.5, currency="AUD"),
        AzureDailyCost(cost_date=date(2026, 10, 5), subscription_id="s", resource_group="rg",
                       meter_category="Storage", cost=100, currency="AUD"),
    ])
    await session.commit()
    implied = await costs.credit_price(session)
    # Only the Copilot meter counts: 4.50 over 450 pay-as-you-go credits.
    assert implied["source"] == "implied" and round(implied["price"], 6) == 0.01
    assert implied["currency"] == "AUD"
    cfg = await session.get(AppConfig, 1)
    cfg.credit_price = 0.015
    cfg.cost_currency = "USD"
    await session.commit()
    assert await costs.credit_price(session) == {"price": 0.015, "currency": "USD", "source": "settings", "months": []}


async def test_the_implied_price_divides_copilot_spend_by_the_credits_microsoft_billed_for(session):
    """Where the implied price comes from now: Microsoft's own monthly funding
    report, not an uploaded export.

    Only the pay-as-you-go class is money that went through Azure, so only that
    class may be divided into Azure spend. Prepaid credits were bought up front
    and are not in this month's Azure bill at all — counting them would halve a
    price that is meant to say what a credit cost.
    """
    session.add_all([
        AzureDailyCost(cost_date=date(2026, 10, 9), subscription_id="s", resource_group="rg",
                       meter_category="Microsoft Copilot", cost=8.0, currency="AUD"),
        AzureDailyCost(cost_date=date(2026, 10, 10), subscription_id="s", resource_group="rg",
                       meter_category="Microsoft Copilot", cost=4.0, currency="AUD"),
        AzureDailyCost(cost_date=date(2026, 10, 10), subscription_id="s", resource_group="rg",
                       meter_category="Storage", cost=250.0, currency="AUD"),
        CreditFundingMonth(period_month="2026-10", funding_class="payAsYouGo",
                           consumed_quantity=600.0, unit=UNIT),
        CreditFundingMonth(period_month="2026-10", funding_class="prepaid",
                           consumed_quantity=600.0, unit=UNIT),
    ])
    await session.commit()

    price = await costs.credit_price(session)

    assert price["source"] == "implied"
    # 12.00 of Copilot spend over the 600 pay-as-you-go credits — not over the
    # 1200 that counting prepaid as well would have given.
    assert round(price["price"], 6) == 0.02
    assert price["currency"] == "AUD"
    assert len(price["months"]) == 1
    month = price["months"][0]
    assert month["month"] == "2026-10"
    assert month["spend"] == 12.0
    assert month["paygo_credits"] == 600.0
    assert round(month["price"], 6) == 0.02


async def test_a_credit_figure_in_an_unexpected_unit_never_implies_a_price(session):
    """``partial`` marks a figure Microsoft returned in an unexpected unit, and a
    figure in an unknown unit must never be used in arithmetic (spec criterion
    8a.9). So the month it belongs to implies no price at all, and the published
    list price is shown instead — which says "we do not know what yours cost"
    rather than quoting a division by an unknown quantity.
    """
    session.add_all([
        AzureDailyCost(cost_date=date(2026, 10, 9), subscription_id="s", resource_group="rg",
                       meter_category="Microsoft Copilot", cost=12.0, currency="AUD"),
        CreditFundingMonth(period_month="2026-10", funding_class="payAsYouGo",
                           consumed_quantity=600.0, unit="somethingElse", partial=True),
    ])
    await session.commit()

    price = await costs.credit_price(session)

    assert price["source"] == "list"
    assert price["price"] == costs.LIST_PRICE
    assert price["currency"] == costs.LIST_CURRENCY
    assert price["months"] == []


# --- Azure collection -------------------------------------------------------------------------
class FakeArm:
    def __init__(self, fail: set[str] | None = None):
        self.fail = fail or set()

    async def query_daily_costs(self, sub, start, end):
        if sub in self.fail:
            # A real Cost Management refusal is a GraphError carrying the
            # status and code as fields, not as text — the canary stands in
            # for wording the body could quote back at us.
            raise GraphError(CANARY, status_code=403, code="AuthorizationFailed")
        return [{"columns": [{"name": "Cost"}, {"name": "UsageDate"}, {"name": "ResourceGroupName"},
                             {"name": "MeterCategory"}, {"name": "Currency"}],
                 "rows": [[2.0, int(end.strftime("%Y%m%d")), "rg-copilot", "Microsoft Copilot", "AUD"]]}]

    async def aclose(self):
        pass


async def test_azure_window_is_replaced_and_one_failure_isnt_all(session):
    session.add(AppConfig(id=1, azure_subscription_ids=["a", "b"], cost_window_days=5))
    session.add(AzureDailyCost(cost_date=NOW.date() - timedelta(days=1), subscription_id="a",
                               resource_group="old", meter_category="x", cost=9))
    await session.commit()
    stats = await costs.collect_azure_costs(SessionLocal, client=FakeArm({"b"}), now=NOW)
    # Which subscription was refused is ours to record; what Azure said about it
    # is not, so the recorded error is the subscription plus the failure's
    # class, status and code (``shared.diagnostics.safe_error``) — never Cost
    # Management's own wording, and the canary proves that directly rather
    # than trusting the label alone.
    assert stats["rows"] == 1
    assert stats["errors"][0] == "b: GraphError http_403 AuthorizationFailed"
    assert CANARY not in str(stats)
    rows = (await session.execute(select(AzureDailyCost))).scalars().all()
    assert [(r.subscription_id, r.resource_group) for r in rows] == [("a", "rg-copilot")]


async def _run_rows(session) -> list[dict]:
    """What Run history would put on the screen for the runs so far."""
    session.expire_all()
    return await metrics.run_history(session)


async def test_run_history_says_partly_done_when_one_subscription_was_refused(session):
    """The cost figure is quietly short, and the screen has to say so.

    A collection that read one of two subscriptions and was refused the other
    used to be recorded as a plain success, so Run history showed a solid
    "Succeeded" against a total that is missing a whole subscription's spend.
    The only way to find out was to open the run and read its statistics, which
    nobody does for a run that says it worked. It is now its own outcome, shown
    as "Partly done" — a half circle and a word, never colour alone.
    """
    session.add(AppConfig(id=1, azure_subscription_ids=["a", "b"], cost_window_days=5))
    await session.commit()

    stats = await costs.collect_azure_costs(SessionLocal, client=FakeArm({"b"}), now=NOW)

    # Some spend did land, so this is not a failed run…
    assert stats["rows"] == 1
    job = (await session.execute(select(JobRun))).scalars().one()
    assert job.status == "partial"
    # …and the error is kept on the run, so the screen can name what was refused
    # rather than only saying that something was — the subscription, the
    # status and the code, never the body Cost Management sent with it.
    assert job.stats["errors"][0] == "b: GraphError http_403 AuthorizationFailed"
    assert CANARY not in str(job.stats)
    assert job.finished_at is not None

    row = (await _run_rows(session))[0]
    assert row["state"] == "partial"


async def test_run_history_says_failed_only_when_every_subscription_was_refused(session):
    """Nothing came back at all, so there is no figure — that is a failure."""
    session.add(AppConfig(id=1, azure_subscription_ids=["a", "b"], cost_window_days=5))
    await session.commit()

    stats = await costs.collect_azure_costs(SessionLocal, client=FakeArm({"a", "b"}), now=NOW)

    assert stats["rows"] == 0
    job = (await session.execute(select(JobRun))).scalars().one()
    assert job.status == "failed"
    assert job.stats["error"] == "a: GraphError http_403 AuthorizationFailed"
    assert CANARY not in str(job.stats)
    assert (await _run_rows(session))[0]["state"] == "failed"


async def test_run_history_says_succeeded_when_nothing_was_refused(session):
    """The third outcome, so the two above are a distinction and not the default."""
    session.add(AppConfig(id=1, azure_subscription_ids=["a", "b"], cost_window_days=5))
    await session.commit()

    stats = await costs.collect_azure_costs(SessionLocal, client=FakeArm(), now=NOW)

    assert stats["rows"] == 2 and "errors" not in stats
    job = (await session.execute(select(JobRun))).scalars().one()
    assert job.status == "success"
    assert (await _run_rows(session))[0]["state"] == "succeeded"


# --- reports ------------------------------------------------------------------------------
async def test_cost_report_rolls_up_and_prices_the_estimate(session):
    await _world(session)
    cfg = await session.get(AppConfig, 1)
    cfg.credit_price = 0.01
    await session.commit()
    await _measure(session)
    r = await metrics.cost_report(session, f=TaskFilter())
    assert r["credits"] == 400 and r["cost"] == 4.0 and r["people"] == 2
    assert r["people_rows"][0]["name"] == "Bob" and r["people_rows"][0]["scheduled_pct"] > 80
    # Bob's hourly schedule carries most of his credits, because most of his
    # tasks are its runs.
    assert r["schedules"][0]["credits"] > 200
    # Null means nobody measured what those runs came back with — not that none
    # of the money was wasted. Whether a run found anything was read from
    # Copilot's reply, and no reply is stored, so ``cost_report`` publishes
    # ``"empty_run_credits": None`` (``api/metrics.py`` line 3183) and the
    # schedule rows it ranks keep seven named keys, none of them the empty
    # credits (line 3144) — the share of empty runs comes through unavailable
    # as well (``_schedule_row``, line 1691).
    assert r["empty_run_credits"] is None
    assert "empty_credits" not in r["schedules"][0]
    assert r["schedules"][0]["empty_pct"] is None
    findings = await metrics.findings_list(session, f=TaskFilter())
    # The finding itself is retired, not emptied: it said a schedule keeps
    # coming back with nothing, which only the replies could say.
    assert not any(x["kind"] == "empty_runs" for x in findings)
    tasks = await metrics.tasks_table(session, f=TaskFilter(users=["alice"]))
    assert all(t["credits"] is not None for t in tasks if t["started_at"] >= "2026-10")
    # The filters apply to the estimate.
    assert (await metrics.cost_report(session, f=TaskFilter(users=["alice"])))["credits"] == 100


# --- who may see it -------------------------------------------------------------------
@pytest_asyncio.fixture
async def client():
    from api.main import app

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


def _as(oid: str, role: str = "viewer") -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(oid, role, oid=oid)}"}


async def test_the_organisation_cost_page_is_gated_and_a_persons_own_costs_are_not(client):
    async with SessionLocal() as s:
        await _world(s)
        await _measure(s)
        # An organisation-view group Alice is not in. A blank group admits
        # nobody either (``api.auth.can_view_org`` fails closed), so naming one
        # is what makes this a test of the gate rather than of the default.
        (await s.get(AppConfig, 1)).org_view_group_id = "some-group"
        await s.commit()

    # The whole organisation's credits are not hers to read…
    assert (await client.get("/metrics/costs", headers=_as("alice"))).status_code == 403
    # …and her own are, with her own figure on them — so the refusal above is
    # the gate working and not an empty world agreeing with itself.
    mine = await client.get("/metrics/me/costs", headers=_as("alice"))
    assert mine.status_code == 200
    assert mine.json()["credits"] == 100


async def test_settings_validate_subscription_ids(client):
    admin = _as("root", "admin")
    r = await client.put("/admin/config", json={"azure_subscription_ids": ["not-a-guid"]}, headers=admin)
    assert r.status_code == 422
    good = "11111111-2222-3333-4444-555555555555"
    r = await client.put("/admin/config", json={
        "azure_subscription_ids": [f" {good.upper()} ,{good}"], "cost_meter_keywords": [],
        "credit_price": 0.01, "cost_currency": "aud",
    }, headers=admin)
    body = r.json()
    assert body["azure_subscription_ids"] == [good] and body["cost_meter_keywords"] == ["copilot"]
    assert body["credit_price"] == 0.01 and body["cost_currency"] == "AUD"
    cleared = (await client.put("/admin/config", json={"credit_price": 0}, headers=admin)).json()
    assert cleared["credit_price"] is None


async def test_off_hours_findings_cost_only_their_off_hours_runs(session):
    await _world(session)
    await _measure(session)
    findings = {x["kind"]: x for x in await metrics.findings_list(session, f=TaskFilter())}
    sched = (await metrics.cost_report(session, f=TaskFilter()))["schedules"][0]
    off = findings["off_hours"]["credits"]
    assert off is not None and 0 < off < sched["credits"]
