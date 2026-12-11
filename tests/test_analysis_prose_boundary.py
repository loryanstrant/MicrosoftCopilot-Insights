"""Unsafe legacy prose is removed before JSON, not merely hidden by React."""
from types import SimpleNamespace
import json

import pytest
import sqlalchemy as sa

from api import metrics
from shared.models import ConversationAnalysis
from tests.test_response_cleanup import CANARY, T, seed_legacy


@pytest.mark.parametrize("basis", ["response_visible", "future_basis", ""])
async def test_task_and_personal_json_withhold_unproven_written_notes(session, basis):
    await seed_legacy(session)
    await session.execute(sa.update(ConversationAnalysis).values(legacy_basis=basis))
    await session.commit()
    session.expire_all()
    detail = await metrics.task_detail(session, "fictional-thread")
    assert detail is not None
    assert CANARY not in json.dumps(detail, default=str)
    analysis = detail["analysis"]
    assert analysis["score"] == 7 and analysis["levers"]["goal"] == 3
    assert analysis["legacy_basis"] == basis
    assert analysis["notes_withheld"] is True
    for field in ("summary", "insight", "coaching_tip", "better_prompt", "lever_detail"):
        assert analysis[field] is None
    assert "credits_measured" not in detail["task"]
    assert detail["task"]["credits_note"] == "Historical estimate; the stored amount is unchanged."
    mine = await metrics.personal_analysis(session, "fictional-user")
    assert CANARY not in json.dumps(mine, default=str)
    recent = mine["recent"][0]
    assert recent["score"] == 7 and recent["legacy_basis"] == basis
    assert recent["coaching_tip"] is None and recent["better_prompt"] is None
    assert recent["coaching_tip_withheld"] is True


async def test_verified_prompt_only_prose_remains_available(session):
    await seed_legacy(session)
    row = await session.get(ConversationAnalysis, "fictional-thread")
    row.legacy_basis = None
    row.summary = "A fictional prompt-only summary."
    row.insight = "A clearly scoped request."
    row.coaching_tip = "Name the maintenance dates."
    row.better_prompt = "Prepare a maintenance brief with specific dates."
    row.lever_detail = {"goal": {"quote": "maintenance brief", "reason": "The prompt states the deliverable."}}
    row.analysed_at = T
    await session.commit()
    detail = await metrics.task_detail(session, "fictional-thread")
    assert detail["analysis"]["summary"] == row.summary
    assert detail["analysis"]["lever_detail"] == row.lever_detail
    assert detail["analysis"]["notes_withheld"] is False
    mine = await metrics.personal_analysis(session, "fictional-user")
    assert mine["recent"][0]["coaching_tip"] == row.coaching_tip
    assert mine["recent"][0]["coaching_tip_withheld"] is False


@pytest.mark.parametrize("basis", [None, "response_visible", "future_basis"])
async def test_stored_provider_error_wording_is_never_returned(session, basis):
    await seed_legacy(session)
    row = await session.get(ConversationAnalysis, "fictional-thread")
    row.status = "failed"
    row.error = CANARY
    row.legacy_basis = basis
    await session.commit()
    await session.refresh(row)
    result = metrics._analysis_dict(row)
    assert result["status"] == "failed" and result["error"] is None
    assert CANARY not in json.dumps(result, default=str)


def test_missing_provenance_never_grants_prose():
    assert metrics._prompt_only_analysis(SimpleNamespace()) is False
    assert metrics._prompt_only_analysis(SimpleNamespace(legacy_basis=None)) is True


async def test_score_only_legacy_row_does_not_invent_withheld_notes(session):
    await seed_legacy(session)
    row = await session.get(ConversationAnalysis, "fictional-thread")
    row.summary = row.insight = row.coaching_tip = row.better_prompt = None
    row.lever_detail = {"goal": {"applies": True, "checks": {"present": True}}}
    await session.commit()
    await session.refresh(row)
    result = metrics._analysis_dict(row)
    assert result["notes_withheld"] is False
    assert result["score"] == 7
    assert result["lever_detail"] is None


async def test_suggestion_inputs_exclude_legacy_rewrites_and_summaries(session, monkeypatch):
    from shared.models import UseCase
    from worker import aoai

    await seed_legacy(session)
    session.add(UseCase(use_case_id="fictional-use-case", name="Maintenance", description=CANARY))
    await session.commit()

    async def usage(_session):
        return {"fictional-use-case": {"conversation_ids": ["fictional-thread"],
                "typed_ids": [(T, "fictional-user", "fictional-thread")],
                "summaries": [CANARY], "people": {"fictional-user"}}}

    class FakeProvider:
        def __init__(self):
            self.calls = []

        async def complete_json(self, **kwargs):
            self.calls.append(kwargs)
            assert CANARY not in kwargs["user"]
            return {"prompt": "Prepare a maintenance brief.", "tips": []}

    provider = FakeProvider()
    monkeypatch.setattr(metrics, "_tenant_usage", usage)
    monkeypatch.setattr(aoai, "build_provider", lambda _cfg: provider)
    metrics._PROMPT_CACHE.clear()
    result = await metrics.suggested_prompt(session, "fictional-use-case")
    assert len(provider.calls) == 1 and result["based_on"] == 0
    metrics._PROMPT_CACHE.clear()
