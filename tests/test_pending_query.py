"""The pending count's nullable-kind rewrite preserves the entire report."""
from __future__ import annotations

import pytest
from sqlalchemy import func
from api import metrics
from api.metrics import TaskFilter
from shared.models import ConversationInsight
from tests.test_page_queries import _analysis_world


async def test_pending_report_matches_the_coalesced_kind_query(session, monkeypatch):
    await _analysis_world(session)
    original_or = metrics.or_

    def old_kind(*conditions):
        # Recreate only the exact expression changed in the pending count;
        # every other report query and arithmetic stays the real implementation.
        if len(conditions) == 2 and str(conditions[0]) == "conversation_insights.kind IS NULL":
            return func.coalesce(ConversationInsight.kind, "typed").in_(("typed", "repeated"))
        return original_or(*conditions)

    cuts = [TaskFilter(), TaskFilter(cowork_only=False), TaskFilter(users=["alice"]),
            TaskFilter(users=["nobody"]), TaskFilter(kinds=["scheduled"])]
    new = [await metrics.analysis_report(session, f=f) for f in cuts]
    monkeypatch.setattr(metrics, "or_", old_kind)
    old = [await metrics.analysis_report(session, f=f) for f in cuts]
    assert old == new
    assert new[0]["pending"] > 0
