"""The demo seed: plausible, repeatable, and never touches real rows."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import random

import pytest

from sqlalchemy import func, select

from scripts import seed_demo
from shared.db import SessionLocal
from shared.models import (
    AppConfig,
    AuditRecord,
    EntraUser,
    JobRun,
    LicenseCount,
    LicensedUser,
    Message,
    Conversation,
    Finding,
    Schedule,
    ConversationAudit,
    ConversationTool,
    CollectionCoverage,
)


def _test_shaped_title(value: str) -> bool:
    import re
    # Technical code/prose may mention tests. Emitted work labels may not name
    # a regression fixture, a bug-verification run or an issue number.
    return bool(re.search(r"(?:^|\b)(?:utc date verification|regression (?:test|check)|smoke test|fixture|test schedule|issue\s*#?\d+)(?:\b|$)", value, re.I))


async def test_demo_identity_and_work_labels_are_plausible():
    from scripts._demo_tenant import COMPANY, DOMAIN
    from shared.models import ConversationAnalysis, UseCase, Opportunity

    assert COMPANY == "Strant Heavy Industries"
    assert DOMAIN == "strantheavy.example"
    await seed_demo.seed(reset=True)
    async with SessionLocal() as s:
        people = (await s.scalars(select(EntraUser))).all()
        assert people and all(p.company_name == COMPANY for p in people)
        assert all((p.upn or "").endswith("@" + DOMAIN) for p in people)
        assert all((p.email or "").endswith("@" + DOMAIN) for p in people)
        labels = list(await s.scalars(select(Schedule.brief)))
        labels += list(await s.scalars(select(ConversationAnalysis.use_case)))
        labels += list(await s.scalars(select(UseCase.name)))
        labels += list(await s.scalars(select(Opportunity.title)))
    assert not [label for label in labels if label and _test_shaped_title(label)]
    assert _test_shaped_title("UTC date verification")
    assert _test_shaped_title("Regression test for issue 113")
    assert not _test_shaped_title("Review the platform team's testing plan")


async def _real_rows() -> None:
    async with SessionLocal() as s:
        s.add(EntraUser(user_id="2f1c0000-real-guid", display_name="Real Person"))
        s.add(LicensedUser(user_id="2f1c0000-real-guid"))
        s.add(CollectionCoverage(user_id="2f1c0000-real-guid",
                                 started_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                                 ended_at=datetime(2026, 2, 1, tzinfo=timezone.utc)))
        s.add(Conversation(conversation_id="19:real@thread.v2", user_id="2f1c0000-real-guid", prompt_count=1))
        s.add(
            Message(
                conversation_id="19:real@thread.v2", message_id="1", user_id="2f1c0000-real-guid",
                kind="prompt", text="Real",
            )
        )
        s.add(JobRun(job_name="manual", status="success", stats={"copilot": {}},
                     started_at=datetime.now(timezone.utc)))
        await s.commit()


async def _count(model, where=None) -> int:
    async with SessionLocal() as s:
        q = select(func.count()).select_from(model)
        if where is not None:
            q = q.where(where)
        return await s.scalar(q)


async def test_seed_creates_tasks_schedules_and_a_persona():
    stats = await seed_demo.seed(reset=True)
    assert stats["tasks"] > 50
    assert 10 <= stats["people"] < len(seed_demo._PERSONAS)
    # Nobody without a licence has Cowork tasks.
    async with SessionLocal() as s:
        owners = set((await s.execute(select(Conversation.user_id).distinct())).scalars())
    assert not owners & seed_demo._UNLICENSED
    assert await _count(Conversation) == stats["tasks"]
    # Quiet demo licence holders have the same declared generator window.
    assert await _count(CollectionCoverage) == len(seed_demo._PERSONAS) - len(seed_demo._UNLICENSED)

    # Scheduled runs: the same brief, word for word, in many separate tasks.
    async with SessionLocal() as s:
        repeated = (
            await s.execute(
                select(Message.text, func.count())
                .where(Message.kind == "prompt")
                .group_by(Message.text)
                .having(func.count() >= 8)
            )
        ).all()
        assert len(repeated) >= 3
        cfg = await s.get(AppConfig, 1)
        assert cfg.demo_persona_user_id == seed_demo.DEMO_PERSONA_USER_ID
        # Most Cowork tasks are matched to (fictional) audit records; the newest
        # are not. Compared against the Cowork count rather than every
        # conversation, because the seed writes no audit records for Copilot
        # Chat or the in-app Copilots — everything the audit log drives is a
        # Cowork surface.
        enriched = await s.scalar(select(func.count()).select_from(ConversationAudit))
        assert 0.7 * stats["cowork_tasks"] < enriched < stats["cowork_tasks"]
        groups = set((await s.execute(select(ConversationTool.tool_group).distinct())).scalars())
        assert {"Mail", "Skills", "Code & files"} <= groups
        # The analysis has run: schedules recognised, with their setup tasks, and
        # the wasteful hourly one and the approval fatigue flagged.
        scheds = (await s.execute(select(Schedule).where(Schedule.kind == "scheduled"))).scalars().all()
        assert len(scheds) >= 4
        assert sum(1 for x in scheds if x.setup_conversation_id) >= 4
        kinds = {(f.kind, f.user_id) for f in (await s.execute(select(Finding))).scalars()}
        assert ("approval_fatigue", "user-18") in kinds
        # The wasteful hourly schedule is still seeded and still flagged for
        # running too often. What it is no longer flagged for is empty runs:
        # that finding rested on the wording of Cowork's reply, so it is retired
        # rather than recomputed as zero (``docs/specs/prompts-only-retention.md``).
        assert ("over_frequent", "user-21") in kinds
        assert not any(kind == "empty_runs" for kind, _ in kinds)


async def test_seed_spans_every_copilot_app_with_cowork_a_minority():
    """The demo is a tenant's Copilot use, not a tenant's Cowork use.

    The Overview's most-used app, its "Copilot apps people use" chart and the
    whole Where it's used page all read ``app_class`` and ``conversation_type``.
    A demo where every conversation was Cowork left each of them a single bar
    saying Cowork, 100% — which is what this guards against.
    """
    from shared.copilot_apps import COWORK_APP_CLASS, COWORK_SUFFIX, app_suffix
    from shared.models import COWORK_ONLY

    stats = await seed_demo.seed(reset=True)
    async with SessionLocal() as s:
        apps = dict(
            (
                await s.execute(
                    select(Conversation.app_class, func.count()).group_by(Conversation.app_class)
                )
            ).all()
        )
        surfaces = set(
            (await s.execute(select(Conversation.conversation_type).distinct())).scalars()
        )
        cowork = await s.scalar(
            select(func.count()).select_from(Conversation).where(COWORK_ONLY)
        )

    # Copilot Chat, the web, tasks, Cowork and the Office panes: at least eight
    # distinct apps, each one a bar on the chart.
    assert len(apps) >= 8
    suffixes = {app_suffix(k) for k in apps}
    assert {"BizChat", "Outlook", "Teams", "Word", "Excel", COWORK_SUFFIX} <= suffixes
    # The surfaces are the other half of the Where it's used page, and the
    # in-app Copilots all report one shared value.
    assert {"bizchat", "coworkchat", "appchat"} <= surfaces

    # Cowork is present and is a minority — between a tenth and half of the
    # conversations. A range rather than a figure: the point is the shape, and
    # pinning the number would make every rate change a test change.
    share = apps[COWORK_APP_CLASS] / stats["tasks"]
    assert 0.1 < share < 0.5
    assert cowork == stats["cowork_tasks"] == apps[COWORK_APP_CLASS]
    assert stats["chat_conversations"] > stats["cowork_tasks"]

    # Somebody uses Copilot Chat every week and has never opened Cowork: the
    # person a tenant wants to find, and one no Cowork-only demo could show.
    async with SessionLocal() as s:
        chat_only = set(
            (
                await s.execute(
                    select(Conversation.user_id)
                    .where(Conversation.is_cowork.is_(False))
                    .distinct()
                )
            ).scalars()
        ) - set(
            (await s.execute(select(Conversation.user_id).where(COWORK_ONLY).distinct())).scalars()
        )
    assert chat_only


def test_no_fixture_key_shadows_another():
    """Fixtures are matched by prefix, so one key must never start another.

    ``seed_demo._analysis_for`` returns the first key the brief starts with. Add
    a key that happens to be a prefix of one already there and the longer one
    becomes unreachable — silently, with insertion order deciding the winner and
    nothing failing. That matters most in ``_PROMPT_JUDGEMENTS``, which holds the
    Cowork briefs and the chat prompts in one table, so a new chat prompt and an
    existing Cowork brief can collide across domains without either author
    looking at the other's list.
    """
    for name in ("_ANALYSES", "_CHAT_ANALYSES", "_SCHEDULE_ANALYSES", "_PROMPT_JUDGEMENTS"):
        keys = list(getattr(seed_demo, name))
        shadowed = [(a, b) for a in keys for b in keys if a != b and b.startswith(a)]
        assert not shadowed, f"{name}: {shadowed[0][0]!r} shadows {shadowed[0][1]!r}"


async def test_seed_is_repeatable_on_the_same_day():
    first = await seed_demo.seed(reset=True)
    second = await seed_demo.seed(reset=True)
    assert first == second


async def test_decision_preview_history_and_coaching():
    from api.adoption import cohorts
    from api.metrics import TaskFilter
    from shared.models import LicenseSnapshot, LicenseAssignment, ConversationAnalysis

    await seed_demo.seed(reset=True)
    async with SessionLocal() as s:
        for scope in ("all", "cowork"):
            data = await cohorts(s, f=TaskFilter(), scope=scope)
            total = data["total"]
            assert total["assigned"] == 22 and 0 < total["regular"] < total["active"] < 22
            assert data["transitions"]["newly_activated"] >= 1
            assert data["transitions"]["lapsing"] >= 1
            assert data["snapshot_date"] == data["date_to"]
        assert await s.scalar(select(ConversationAnalysis.conversation_id).where(
            ConversationAnalysis.conversation_id.like("demo-review-%"),
            ConversationAnalysis.scored.is_(True)))
    assert await _count(LicenseSnapshot) == seed_demo.DAYS
    await seed_demo.clear()
    assert not await _count(LicenseAssignment)
    assert not await _count(LicenseSnapshot)


async def test_reset_and_clear_leave_real_data_alone():
    await _real_rows()
    await seed_demo.seed(reset=True)
    await seed_demo.seed(reset=True)
    await seed_demo.clear()

    assert await _count(Conversation) == 1
    assert await _count(Message) == 1
    assert await _count(EntraUser) == 1
    assert await _count(LicensedUser) == 1
    assert await _count(JobRun) == 1
    assert await _count(CollectionCoverage) == 1
    assert await _count(AuditRecord) == 0
    assert await _count(ConversationAudit) == 0
    assert await _count(Schedule) == 0
    assert await _count(Finding) == 0
    async with SessionLocal() as s:
        assert (await s.get(AppConfig, 1)).demo_persona_user_id is None


async def test_real_credit_rows_are_never_overwritten_or_cleared():
    """The three tenant-wide credit tables hold Microsoft's own figures too.

    Nothing in them is scoped to the demo by its id, so the demo marks its own
    rows in ``note`` — and a tenant that has already collected a month, a day or
    a balance keeps exactly what Microsoft reported, through a reseed and a
    clear.
    """
    from datetime import date

    from shared.models import CreditBalance, CreditDayStatus, CreditFundingMonth

    today = date.today()
    this_month = f"{today.year:04d}-{today.month:02d}"
    async with SessionLocal() as s:
        s.add(CreditFundingMonth(period_month=this_month, funding_class="prepaid",
                                 consumed_quantity=1234.5, unit="credit"))
        s.add(CreditDayStatus(report="user", usage_date=today, complete=True, rows=7))
        s.add(CreditBalance(billing_method="prepaidCredits", purchased_quantity=9000.0,
                            consumed_quantity=10.0, remaining_quantity=8990.0, unit="credit"))
        await s.commit()

    await seed_demo.seed(reset=True)
    await seed_demo.seed(reset=True)
    async with SessionLocal() as s:
        balance = await s.get(CreditBalance, "prepaidCredits")
        assert balance.purchased_quantity == 9000.0 and balance.note is None
        funding = (await s.execute(
            select(CreditFundingMonth.consumed_quantity).where(
                CreditFundingMonth.period_month == this_month,
                CreditFundingMonth.funding_class == "prepaid",
            )
        )).scalars().all()
        assert funding == [1234.5]
        status = (await s.execute(
            select(CreditDayStatus).where(CreditDayStatus.usage_date == today)
        )).scalars().all()
        assert [x.rows for x in status] == [7]
    # The demo still wrote its own rows for everything it did not have to defer.
    assert await _count(CreditFundingMonth, CreditFundingMonth.note == seed_demo._DEMO_NOTE) > 0

    await seed_demo.clear()
    assert await _count(CreditFundingMonth) == 1
    assert await _count(CreditDayStatus) == 1
    assert await _count(CreditBalance) == 1


async def test_seed_populates_the_licences_page_and_clear_removes_it():
    """The Licences page reads only license_counts (api.licences.licence_report):
    a history to chart and at least one subscription on the latest day. Every
    other demo page is seeded already — this is the one that was empty."""
    from api.licences import licence_report

    await seed_demo.seed(reset=True)
    async with SessionLocal() as s:
        report = await licence_report(s)
    assert report["history"]
    assert report["subscriptions"]
    # The two subscriptions sum to the number of demo personas actually
    # holding a Copilot licence, so the Licences page and the directory agree.
    licensed = len(seed_demo._PERSONAS) - len(seed_demo._UNLICENSED)
    assert report["summary"]["assigned"] == licensed

    await seed_demo.clear()
    assert await _count(LicenseCount) == 0


async def test_seed_builds_a_catalogue_and_opportunities_and_clear_removes_them():
    from shared.models import Opportunity, ConversationAnalysis, UseCase, UseCaseLabel

    # A real analysed task whose use case must survive the demo coming and going.
    async with SessionLocal() as s:
        s.add(ConversationAnalysis(conversation_id="real-1", status="ok", use_case="Board paper drafting", scored=True))
        s.add(UseCase(use_case_id="board-paper-drafting", name="Board paper drafting", source="model"))
        s.add(UseCaseLabel(label_key="board paper drafting", label="Board paper drafting",
                           use_case_id="board-paper-drafting"))
        await s.commit()
    stats = await seed_demo.seed(reset=True)
    assert stats["opportunities"] >= 3
    async with SessionLocal() as s:
        merged = await s.get(UseCaseLabel, "weekly inbox review")
        assert merged.use_case_id == "inbox-review-and-summary"
        planned = await s.get(Opportunity, "contract-renewal-tracking")
        assert planned.route == "copilot_studio_agent" and planned.decision == "planned"
        # One person's schedule is wastage, not an opportunity.
        assert await s.get(Opportunity, "executive-email-alert") is None
        assert planned.input_hash == "demo"
    await seed_demo.clear()
    async with SessionLocal() as s:
        assert await s.get(UseCase, "inbox-review-and-summary") is None
        assert await s.get(Opportunity, "contract-renewal-tracking") is None
        assert await s.get(UseCase, "board-paper-drafting") is not None


@pytest.mark.parametrize("today", [date(2026, 12, 7) + timedelta(days=n) for n in range(7)])
def test_approval_fatigue_example_is_present_every_weekday(today):
    """The required example survives all day-of-week RNG paths and audit lag."""
    from worker.audit import summarise_audit
    from worker.derive import FATIGUE_PER_TASK

    messages = seed_demo._generate(today, random.Random(today.toordinal()))
    example = [m for m in messages if m["conversation_id"] == "demo-approval-fatigue"]
    assert len(example) == 1
    assert example[0]["user_id"] == "user-18"
    assert example[0]["kind"] == "prompt"
    assert example[0]["created_at"].astimezone(seed_demo.LOCAL_TZ).weekday() < 5
    assert example[0]["created_at"] <= max(m["created_at"] for m in messages) - timedelta(hours=18)
    records = seed_demo._audit_records(random.Random(0), "demo-approval-fatigue", "user-18", example, False)
    projected = summarise_audit("demo-approval-fatigue", [r["event"] for r in records])
    upload = next(a for a in projected["approvals"] if a["action"].startswith("sharepoint"))
    assert upload["requested"] == upload["granted_once"] == 18
    assert upload["granted_always"] == 0
    assert upload["granted_once"] >= FATIGUE_PER_TASK
