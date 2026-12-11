"""Current filtered awaiting work is not the last run's organisation-wide snapshot."""
from datetime import datetime, timezone
from pathlib import Path
from api import metrics
from api.metrics import TaskFilter
from shared.models import (
    AppConfig, Conversation, ConversationAnalysis, ConversationInsight,
    EntraUser, JobRun, Message,
)


async def test_report_preserves_current_count_and_recorded_snapshot_separately(session):
    session.add(AppConfig(id=1))
    session.add_all([EntraUser(user_id="alice", display_name="Alice"),
                     EntraUser(user_id="bob", display_name="Bob")])
    for cid, uid, cowork, analysed, kind in [
        ("cowork-ok", "alice", True, True, "typed"),
        ("cowork-wait", "alice", True, False, "typed"),
        ("chat-ok", "bob", False, True, None),
        ("chat-wait", "bob", False, False, None),
        ("scheduled", "bob", True, False, "scheduled"),
    ]:
        session.add(Conversation(conversation_id=cid, user_id=uid, is_cowork=cowork,
                                 app_name="Cowork" if cowork else "Copilot Chat",
                                 first_prompt_id="p", prompt_count=1))
        session.add(Message(conversation_id=cid, message_id="p", user_id=uid,
                            kind="prompt", text="Summarise the supplied notes.", prompt_origin="typed"))
        if kind is not None:
            session.add(ConversationInsight(conversation_id=cid, kind=kind))
        if analysed:
            session.add(ConversationAnalysis(conversation_id=cid, status="ok", scored=True,
                                             delegation_score=6, framework_version=1))
    session.add(JobRun(job_name="analysis", status="throttled",
                       started_at=datetime(2026, 11, 22, tzinfo=timezone.utc),
                       stats={"backlog":30, "waiting_for_quota":5}))
    await session.commit()
    # Expected numbers are fixture facts, not aliases compared with each other.
    for f, analysed, awaiting in [
        (TaskFilter(), 1, 1),
        (TaskFilter(cowork_only=False), 2, 2),
        (TaskFilter(users=["alice"], cowork_only=False), 1, 1),
        (TaskFilter(users=["bob"], cowork_only=False), 1, 1),
        (TaskFilter(users=["nobody"], cowork_only=False), 0, 0),
        (TaskFilter(apps=["Copilot Chat"], cowork_only=False), 1, 1),
        (TaskFilter(kinds=["scheduled"]), 0, 0),
    ]:
        report = await metrics.analysis_report(session, f=f)
        assert report["analysed"] == report["coverage"]["analysed"] == analysed
        assert report["pending"] == report["coverage"]["awaiting"] == awaiting
        assert report["coverage"]["backlog"] == 30
        assert report["coverage"]["waiting_for_quota"] == 5


def test_page_uses_explicit_count_formatter_and_snapshot_wording():
    page = (Path(__file__).resolve().parents[1]/"frontend/src/pages/PromptQualityPage.tsx").read_text()
    assert "coveragePercent(report.coverage.analysed, report.coverage.awaiting)" in page
    assert "lastRunBacklog(c.backlog, c.waiting_for_quota)" in page
    assert "In this selection," in page
    assert "still owed from the last run" not in page
    assert "been analysed" in page
    assert "What the Brief score means" in page
