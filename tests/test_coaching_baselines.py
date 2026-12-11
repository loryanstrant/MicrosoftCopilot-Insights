"""Focused coaching reads must return the full reports' displayed figures.

Compare complete HTTP payloads, not just one average: the old path is restored
by substituting the full report readers for the focused baseline readers. Both
paths read one committed fixture with scores, credits, schedules and enough
colleagues to show both comparison groups. The baseline never changes scope.
"""
from __future__ import annotations

import pytest

from api import metrics
from shared.db import SessionLocal
from shared.models import AppConfig, Conversation, ConversationAnalysis
from tests.test_costs import _as, _measure, _world, client  # noqa: F401
from tests.test_comparison import _chat_only_colleague
from tests.test_page_queries import _analysis_world
from api.metrics import TaskFilter


async def test_every_quality_baseline_figure_matches_the_full_report(session):
    await _analysis_world(session)
    session.add(Conversation(conversation_id="chat-completion-trap", user_id="alice",
                             app_name="Copilot Chat", is_cowork=False))
    session.add(ConversationAnalysis(conversation_id="chat-completion-trap", status="ok",
                                     scored=True, delegation_score=6))
    await session.commit()
    # This chat row affects brief scores but can never lower Cowork completion.
    all_apps = TaskFilter(cowork_only=False)
    full = await metrics.analysis_report(session, f=all_apps)
    short = await metrics._quality_baseline(session, f=all_apps)
    # Not 60.0, and not 0.0 either: completed_pct is unavailable now, on both
    # readers, because how a task turned out was read from Copilot's reply and
    # nothing stores one. A null total is a different claim from "none of them
    # completed".
    assert short["completed_pct"] is None and full["completed_pct"] is None
    for f in (TaskFilter(), all_apps, TaskFilter(users=["alice"]),
              TaskFilter(exclude_users=["alice"], cowork_only=False),
              TaskFilter(departments=["Legal"]), TaskFilter(users=["nobody"])):
        full = await metrics.analysis_report(session, f=f)
        short = await metrics._quality_baseline(session, f=f)
        assert short["average_score"] == full["average_score"]
        assert short["completed_pct"] == full["completed_pct"]
        assert short["levers"] == [
            {"lever": lv["lever"], "average": lv["average"]} for lv in full["levers"]
        ]


async def test_activity_and_credit_baselines_match_the_full_reports(session):
    await _world(session)
    await _measure(session)
    for f in (TaskFilter(), TaskFilter(users=["alice"]),
              TaskFilter(exclude_users=["alice"]), TaskFilter(users=["nobody"])):
        activity = await metrics.summary(session, f=f)
        costs = await metrics.cost_report(session, f=f, with_headroom=False)
        assert await metrics._activity_baseline(session, f=f) == {
            k: activity[k] for k in ("tasks_per_person", "prompts_per_task", "follow_up_pct")
        }
        assert await metrics._credit_baseline(session, f=f) == {
            k: costs[k] for k in ("credits_per_task", "credits_per_person")
        }


async def test_the_complete_coaching_payloads_do_not_change(client, monkeypatch):  # noqa: F811
    async with SessionLocal() as session:
        await _world(session)
        for uid in ("dana", "eli", "fran", "gus", "hana"):
            await _chat_only_colleague(session, uid)
        (await session.get(AppConfig, 1)).min_group_size = 3
        await session.commit()
        await _measure(session)
    paths = ["/metrics/me/summary", "/metrics/me/analysis", "/metrics/me/costs",
             "/metrics/me/comparison"]

    async def payloads():
        result = {}
        for path in paths:
            reply = await client.get(path, headers=_as("alice"))
            assert reply.status_code == 200, reply.text
            result[path] = reply.json()
        return result

    short = await payloads()
    assert short["/metrics/me/comparison"]["team_state"] == "shown"
    assert short["/metrics/me/comparison"]["organisation_state"] == "shown"
    assert short["/metrics/me/costs"]["credits"] > 0

    async def old_quality(s, *, f):
        return await metrics.analysis_report(s, f=f)

    async def old_activity(s, *, f):
        return await metrics.summary(s, f=f)

    async def old_credits(s, *, f):
        return await metrics.cost_report(s, f=f, with_headroom=False)

    monkeypatch.setattr(metrics, "_quality_baseline", old_quality)
    monkeypatch.setattr(metrics, "_activity_baseline", old_activity)
    monkeypatch.setattr(metrics, "_credit_baseline", old_credits)
    assert await payloads() == short


async def test_concurrent_comparison_matches_serial_with_request_cache(session, monkeypatch):
    from shared import db, request_cache

    await _world(session)
    for uid in ("dana", "eli", "fran", "gus", "hana"):
        await _chat_only_colleague(session, uid)
    (await session.get(AppConfig, 1)).min_group_size = 3
    await session.commit()
    await _measure(session)
    with request_cache.scope():
        serial = await metrics.personal_comparison(session, "alice")
    monkeypatch.setattr(db, "reads_run_concurrently", lambda: True)
    with request_cache.scope():
        concurrent = await metrics.personal_comparison(session, "alice")
    assert concurrent == serial
    assert concurrent["mine"]["credits_per_task"] is not None
    assert concurrent["team_state"] == "shown" and concurrent["organisation_state"] == "shown"


async def test_every_patterns_department_score_matches_the_full_report(session):
    """Patterns' department average is the report's, read without the report.

    A department that was analysed but has nothing scored is absent from the
    focused read and present-with-None in the full report. Patterns looks its
    departments up with ``.get``, so both answer *not measured* — which is why
    this compares the lookup over the union of the keys, not the two dicts.
    """
    await _analysis_world(session)
    # The fixture scores one department only. A second one, scoring differently,
    # is what tells a per-department average apart from a pooled one.
    session.add(Conversation(conversation_id="legal-brief", user_id="bob",
                             app_name="Copilot Chat", is_cowork=False))
    session.add(ConversationAnalysis(conversation_id="legal-brief", status="ok",
                                     scored=True, delegation_score=2))
    await session.commit()
    every_app = TaskFilter(cowork_only=False)
    spread = await metrics._department_scores(session, f=every_app)
    assert len({v for v in spread.values() if v is not None}) > 1, spread
    for f in (TaskFilter(), every_app, TaskFilter(users=["alice"]),
              TaskFilter(departments=["Legal"]), TaskFilter(users=["nobody"])):
        full = await metrics.analysis_report(session, f=f)
        was = {d["department"]: d["average_score"] for d in full["departments"]}
        now = await metrics._department_scores(session, f=f)
        assert {d: now.get(d) for d in set(was) | set(now)} == \
               {d: was.get(d) for d in set(was) | set(now)}


async def test_patterns_never_builds_the_report_it_used_to_discard(session, monkeypatch):
    """The page read one average out of eleven queries' worth of work (#93)."""
    await _analysis_world(session)

    async def refuse(s, *, f):
        raise AssertionError("Patterns asked for the full analysis report again")

    before = await metrics.patterns(session, f=TaskFilter(cowork_only=False))
    monkeypatch.setattr(metrics, "analysis_report", refuse)
    assert await metrics.patterns(session, f=TaskFilter(cowork_only=False)) == before
    assert before["departments"], "fixture gave Patterns no departments to compare"


async def test_concurrent_patterns_matches_serial(session, monkeypatch):
    from shared import db, request_cache

    await _analysis_world(session)
    with request_cache.scope():
        serial = await metrics.patterns(session, f=TaskFilter(cowork_only=False))
    monkeypatch.setattr(db, "reads_run_concurrently", lambda: True)
    with request_cache.scope():
        concurrent = await metrics.patterns(session, f=TaskFilter(cowork_only=False))
    assert concurrent == serial
    assert concurrent["departments"] and concurrent["heatmap"]


async def test_personal_analysis_never_builds_an_organisation_pending_count(session, monkeypatch):
    await _world(session)
    real = metrics.analysis_report
    filters = []

    async def note(s, *, f):
        filters.append(f)
        return await real(s, f=f)

    monkeypatch.setattr(metrics, "analysis_report", note)
    await metrics.personal_analysis(session, "alice")
    assert len(filters) == 1 and filters[0].users == ["alice"]
