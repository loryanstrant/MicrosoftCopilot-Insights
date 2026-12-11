"""Audit enrichment: tool/model normalisation, record transform, per-task
rebuild, and the collection job against a fake Purview."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from shared.db import SessionLocal
from shared.models import (
    AppConfig,
    AuditRecord,
    IngestState,
    JobRun,
    Conversation,
    ConversationApproval,
    ConversationAudit,
    ConversationFile,
    ConversationTool,
)
from shared.tools import (
    CUSTOM_PLUGINS,
    approval_label,
    classify_tool,
    file_direction,
    model_key,
    model_label,
)
from worker import audit
from worker.audit import (
    rebuild_conversation_audit,
    run_audit,
    summarise_audit,
    transform_audit_record,
    windows,
)

NOW = datetime(2026, 10, 13, 2, 0, tzinfo=timezone.utc)


# --- tool & model normalisation ------------------------------------------
@pytest.mark.parametrize(
    "raw,group,label,hidden",
    [
        ("Bash", "Code & files", "Run shell command", False),
        ("TaskCreate", "Planning", "Create plan item", True),
        ("tool_search_tool", "Planning", "Find a tool", True),
        ("write_agent", "Sub-agents", "Brief a sub-agent", False),
        ("Skill", "Skills", "Load a skill", False),
        ("mcp__outlook__SendEmailWithAttachments", "Mail", "Send email with attachments", False),
        ("mcp__outlook_calendar__ListCalendarView", "Calendar", "List calendar view", False),
        ("mcp__m365_teams__ListChats", "Teams", "List chats", False),
        ("mcp__host__CreateArtifact", "Artifacts", "Create artifact", False),
        ("mcp__host__SetupScheduledPrompt", "Scheduling", "Setup scheduled prompt", False),
        ("mcp__host__ImageGenerate", "Images", "Image generate", False),
        ("mcp__memory__save_memory", "Memory", "Save memory", False),
        ("mcp__somethingnew__DoThing", "Other", "Somethingnew: Do thing", False),
        ("BrandNewTool", "Other", "Brand new tool", False),
    ],
)
def test_classify_tool(raw, group, label, hidden):
    t = classify_tool(raw)
    assert (t.group, t.label, t.hidden) == (group, label, hidden)


def test_custom_plugins_group_by_id_and_merge_spelling_variants():
    a = classify_tool("mcp__90b8b48a-35e9-4eb2-a77a-ce02c3d03e0f__Microsoft Docs Search")
    b = classify_tool("mcp__90b8b48a-35e9-4eb2-a77a-ce02c3d03e0f__microsoft_docs_search")
    assert a.group == b.group == CUSTOM_PLUGINS
    assert a.plugin_id == "90b8b48a-35e9-4eb2-a77a-ce02c3d03e0f"
    assert a.key == b.key
    assert a.label == "Microsoft docs search"


def test_model_spellings_collapse():
    assert model_key("GPT-6.1 Sol") == model_key("gpt-6.1-sol") == "gpt-6.1-sol"
    assert model_label("gpt-6.1-sol") == "GPT-6.1 Sol"
    assert model_label("opus-5.5") == "Opus 5.5"
    assert model_key("  ") is None


def test_approval_spellings_collapse():
    from shared.tools import approval_action

    assert approval_action("scheduled_prompt/mcp__scheduled_prompt__SetupScheduledPrompt") == (
        "scheduled_prompt/SetupScheduledPrompt"
    )
    assert approval_action("outlook/SendEmailWithAttachments") == "outlook/SendEmailWithAttachments"


def test_approval_and_file_helpers():
    assert approval_label("outlook/SendEmailWithAttachments") == "Mail: send email with attachments"
    assert approval_label("scheduled_prompt/SetupScheduledPrompt") == "Scheduling: setup scheduled prompt"
    assert file_direction("output/Brief.docx") == "created"
    assert file_direction("input/image.png") == "provided"
    assert file_direction("https://strantheavy.sharepoint.com/x.docx") == "read"


# --- record transform -------------------------------------------------------
def _record(rid, thread, *, plugins=(), resources=(), models=("gpt-6.1-sol",),
            host="cowork", created="2026-10-12T22:15:16Z", user="user-1"):
    return {
        "id": rid,
        "createdDateTime": created,
        "userPrincipalName": f"{user}@strantheavy.example",
        "auditData": {
            "Id": rid,
            "CreationTime": created,
            "UserKey": user,
            "AppIdentity": "Copilot.M365Copilot.CoworkChat" if host == "cowork" else "Copilot.Word",
            "AgentName": "Copilot Cowork",
            "CopilotEventData": {
                "@odata.type": "#microsoft.graph.x",
                "AppHost": host,
                "ThreadId": thread,
                "AISystemPlugin": [{"Id": p, "Name": p, "Id@odata.type": "#x"} for p in plugins],
                "AccessedResources": [
                    {"Id": rid_ + name, "Name": name, "Type": rtype} for (name, rtype), rid_ in
                    zip(resources, [f"r{i}" for i in range(len(resources))])
                ],
                "ModelTransparencyDetails": [
                    {"ModelName": m, "ModelProviderName": "OpenAI"} for m in models
                ],
                "Messages": [{"Id": "1001", "isPrompt": True}],
            },
        },
    }


def test_transform_keeps_the_record_and_strips_odata():
    row = transform_audit_record(_record("a1", "19:t", plugins=["Bash"]))
    assert row["record_id"] == "a1"
    assert row["conversation_id"] == "19:t"
    assert row["user_id"] == "user-1"
    assert row["created_at"] == datetime(2026, 10, 12, 22, 15, 16, tzinfo=timezone.utc)
    assert "@odata.type" not in row["event"]
    assert "Id@odata.type" not in row["event"]["AISystemPlugin"][0]


def test_transform_keeps_other_copilot_apps_and_names_the_app():
    """Phase 3: a Word record is stored, with the app on the row, so a page that
    wants one app asks in SQL instead of collection throwing the rest away."""
    row = transform_audit_record(_record("w1", "19:t", host="Word"))
    assert row is not None
    assert row["app_host"] == "Word"
    assert row["app_identity"] == "Copilot.Word"


def test_transform_drops_only_a_record_with_no_identifier():
    rec = _record("", "19:t")
    rec["auditData"]["Id"] = None
    assert transform_audit_record(rec) is None


def test_summarise_audit_counts_tools_files_approvals_and_models():
    events = [
        transform_audit_record(_record(
            "a1", "19:t",
            plugins=["TaskCreate", "Bash", "mcp__outlook__ListMessages", "Skill"],
            resources=[
                ("output/Brief.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
                ("outlook/SendEmailWithAttachments", "approvalRequested"),
                ("outlook/SendEmailWithAttachments", "approvalGrantedOnce"),
                ("", "browser"),
            ],
            models=["GPT-6.1 Sol"],
        ))["event"],
        transform_audit_record(_record(
            "a2", "19:t",
            plugins=["Bash", "mcp__host__SetupScheduledPrompt"],
            resources=[("input/image.png", "image/png"), ("m365_teams/PostMessage", "approvalGrantedByPriorGrant")],
            models=["gpt-6.1-sol"],
        ))["event"],
    ]
    out = summarise_audit("19:t", events)
    a = out["audit"]
    assert a["records"] == 2
    assert a["models"] == ["gpt-6.1-sol"]
    assert a["primary_model"] == "gpt-6.1-sol"
    assert a["tool_calls"] == 5  # TaskCreate is plumbing and not counted
    assert a["distinct_tools"] == 4
    assert a["files_created"] == 1 and a["files_read"] == 1
    assert a["approvals_requested"] == 1 and a["approvals_reused"] == 1
    assert a["used_skills"] is True
    assert a["set_up_schedule"] is True
    bash = next(t for t in out["tools"] if t["raw_name"] == "Bash")
    assert bash["uses"] == 2
    send = next(r for r in out["approvals"] if r["action"] == "outlook/SendEmailWithAttachments")
    assert (send["requested"], send["granted_once"]) == (1, 1)
    assert {f["file_type"] for f in out["files"]} == {"Word", "Image"}


async def test_rebuild_is_idempotent_and_replaces_stale_rows(session):
    row = transform_audit_record(_record("a1", "19:t", plugins=["Bash", "Grep"]))
    session.add(AuditRecord(**row))
    await session.commit()
    await rebuild_conversation_audit(session, ["19:t"])
    await rebuild_conversation_audit(session, ["19:t"])
    await session.commit()
    assert await session.scalar(select(func.count()).select_from(ConversationTool)) == 2

    # The record is re-read with fewer tools: the rebuild must drop Grep.
    rec = await session.get(AuditRecord, "a1")
    rec.event = {**rec.event, "AISystemPlugin": [{"Name": "Bash"}]}
    await session.commit()
    await rebuild_conversation_audit(session, ["19:t"])
    await session.commit()
    names = set((await session.execute(select(ConversationTool.raw_name))).scalars())
    assert names == {"Bash"}
    assert (await session.get(ConversationAudit, "19:t")).distinct_tools == 1


def test_windows_split_long_ranges():
    spans = windows(NOW - timedelta(days=65), NOW, days=30)
    assert len(spans) == 3
    assert spans[0][0] == NOW - timedelta(days=65) and spans[-1][1] == NOW


# --- collection job -------------------------------------------------------------
class FakePurview:
    def __init__(self, records, statuses=("notStarted", "running", "succeeded")):
        self.records = records
        self.statuses = list(statuses)
        self.queries: list[dict] = []

    async def create_audit_query(self, start, end, *, display_name, keyword=None):
        self.queries.append({"start": start, "end": end, "keyword": keyword})
        self._left = list(self.statuses)
        return f"q{len(self.queries)}"

    async def get_audit_query_status(self, query_id):
        return self._left.pop(0) if len(self._left) > 1 else self._left[0]

    async def iter_audit_records(self, query_id):
        q = self.queries[int(query_id[1:]) - 1]
        for r in self.records:
            created = datetime.fromisoformat(r["createdDateTime"].replace("Z", "+00:00"))
            if q["start"] <= created < q["end"]:
                yield r

    async def aclose(self):
        pass


async def _no_sleep(_):
    return None


def _config():
    return AppConfig(id=1, tenant_id="t", client_id="c", client_secret_encrypted="x")


async def test_run_audit_stores_enriches_and_advances_the_watermark(session):
    session.add(Conversation(conversation_id="19:t", user_id="user-1", started_at=NOW - timedelta(days=3), is_cowork=True))
    await session.commit()
    purview = FakePurview([
        _record("a1", "19:t", plugins=["Bash"], created="2026-10-11T01:00:00Z"),
        _record("w1", "19:t", host="Word", created="2026-10-11T01:00:00Z"),
        _record("a2", "19:other", plugins=["Grep"], created="2026-10-11T02:00:00Z"),
    ])
    stats = await run_audit(
        SessionLocal, graph=purview, config=_config(), now=NOW, sleep=_no_sleep
    )
    # No keyword narrowing: the record type is the whole filter, so every
    # Copilot app's records come back (phase 3, issue #18).
    assert purview.queries[0]["keyword"] is None
    # No replay proof exists yet: establish the approved month-long baseline.
    assert purview.queries[0]["start"] == NOW - timedelta(days=30, seconds=1)
    assert stats["audit_records"] == 3  # the Word record is kept too
    assert stats["conversations"] == 2
    assert stats["unmatched_conversations"] == 1  # 19:other was never collected
    async with SessionLocal() as s:
        assert await s.scalar(select(func.count()).select_from(AuditRecord)) == 3
        assert (await s.get(ConversationAudit, "19:t")).distinct_tools == 1
        wm = await s.scalar(select(IngestState.watermark).where(IngestState.key == audit.WATERMARK_KEY))
        assert wm is not None
        job = (await s.execute(select(JobRun))).scalars().one()
        assert job.status == "success"

    # The next run re-reads a day before the watermark, and stays idempotent.
    purview2 = FakePurview(purview.records)
    later = NOW + timedelta(hours=6)
    await run_audit(SessionLocal, graph=purview2, config=_config(), now=later, sleep=_no_sleep)
    assert purview2.queries[0]["start"] == NOW - audit.OVERLAP
    async with SessionLocal() as s:
        assert await s.scalar(select(func.count()).select_from(AuditRecord)) == 3


async def test_audit_hosts_are_stored_without_changing_usage_prompt_counts(session):
    from api.usage import AppFilter
    from api.usage_detail import usage_detail, usage_options
    from shared.copilot_apps import app_class
    from shared.models import Message

    sent = NOW - timedelta(days=2)
    # The rollup and stored prompts intentionally differ: Usage reads prompts.
    session.add(Conversation(
        conversation_id="19:chat", user_id="user-1", started_at=sent,
        conversation_date=sent.date(), app_name="Copilot Chat", prompt_count=4,
    ))
    session.add(Message(
        conversation_id="19:chat", message_id="stored-prompt", user_id="user-1",
        kind="prompt", app_class=app_class("BizChat"), created_at=sent,
    ))
    await session.commit()

    records = [
        _record("planner-1", "19:chat", host="Planner", created=sent.isoformat()),
        _record("planner-2", "19:chat", host="Planner", created=sent.isoformat()),
        _record("engage-1", "19:unmatched", host="VivaEngage", created=sent.isoformat()),
    ]
    for record in records:
        record["auditData"]["AppIdentity"] = "Copilot.M365Copilot"
    stats = await run_audit(
        SessionLocal, graph=FakePurview(records), config=_config(), now=NOW, sleep=_no_sleep,
    )
    assert stats["unmatched_conversations"] == 1

    async with SessionLocal() as s:
        hosts = (await s.execute(select(
            AuditRecord.record_id, AuditRecord.app_host, AuditRecord.conversation_id,
        ))).all()
        assert set(hosts) == {
            ("planner-1", "Planner", "19:chat"),
            ("planner-2", "Planner", "19:chat"),
            ("engage-1", "VivaEngage", "19:unmatched"),
        }
        messages = (await s.execute(select(
            Message.conversation_id, Message.message_id, Message.kind, Message.app_class,
        ))).all()
        assert messages == [("19:chat", "stored-prompt", "prompt", app_class("BizChat"))]
        assert (await usage_options(s))["apps"] == ["Copilot Chat"]
        report = await usage_detail(s, AppFilter(), today=NOW.date())
        assert report["rows"] == [{
            "month": "2026-10", "app_name": "Copilot Chat",
            "prompts": 1, "conversations": 1,
        }]
        for host in ("Planner", "Viva Engage"):
            filtered = await usage_detail(s, AppFilter(apps=[host]), today=NOW.date())
            assert filtered["rows"] == []


async def test_a_failed_search_is_recorded_and_reported(session):
    purview = FakePurview([], statuses=("running", "failed"))
    with pytest.raises(Exception, match="failed"):
        await run_audit(
            SessionLocal, graph=purview, config=_config(),
            since=NOW - timedelta(days=1), now=NOW, sleep=_no_sleep,
        )
    async with SessionLocal() as s:
        job = (await s.execute(select(JobRun))).scalars().one()
        assert job.status == "failed"
        assert "failed" in job.stats["error"]
    assert audit.get_progress()["status"] == "failed"


async def test_never_searches_further_back_than_purview_keeps(session):
    purview = FakePurview([])
    await run_audit(
        SessionLocal, graph=purview, config=_config(),
        since=NOW - timedelta(days=400), now=NOW, sleep=_no_sleep,
    )
    assert purview.queries[0]["start"] == NOW - timedelta(days=audit.RETENTION_DAYS)


async def test_task_detail_and_tools_report_include_the_audit(session):
    from api import metrics
    from api.metrics import TaskFilter

    session.add(Conversation(conversation_id="19:t", user_id="user-1", started_at=NOW, conversation_date=NOW.date(), prompt_count=1,
                      is_cowork=True))
    session.add(AuditRecord(**transform_audit_record(_record(
        "a1", "19:t", plugins=["Bash", "mcp__outlook__ListMessages"],
        resources=[("output/Brief.docx", "x"), ("outlook/SendEmailWithAttachments", "approvalRequested")],
    ))))
    await session.commit()
    await rebuild_conversation_audit(session, ["19:t"])
    await session.commit()

    detail = await metrics.task_detail(session, "19:t")
    assert detail["task"]["enriched"] is True
    assert {t["group"] for t in detail["audit"]["tools"]} == {"Code & files", "Mail"}
    assert detail["audit"]["models"][0]["label"] == "GPT-6.1 Sol"

    report = await metrics.tools_report(session, f=TaskFilter())
    assert report["coverage"] == {"tasks": 1, "enriched": 1, "pct": 100.0}
    assert {g["group"] for g in report["groups"]} == {"Code & files", "Mail"}
    assert report["approvals"][0]["requested"] == 1
    assert report["files"] == [{"file_type": "Word", "created": 1, "read": 0}]

    rows = await metrics.tasks_table(session, f=TaskFilter())
    assert rows[0]["tools"] == 2 and rows[0]["model"] == "GPT-6.1 Sol"
    assert (await session.scalar(select(func.count()).select_from(ConversationFile))) == 1
    assert (await session.scalar(select(func.count()).select_from(ConversationApproval))) == 1


def test_transform_keeps_the_agent_fields():
    """Issue #8: agent name, identity and host are stored so agent history builds up."""
    rec = _record("a2", "19:t", plugins=["Bash"])
    rec["auditData"]["AgentName"] = "Copilot Cowork"
    rec["auditData"]["AppIdentity"] = "Copilot.M365Copilot.CoworkChat"
    row = transform_audit_record(rec)
    assert row["agent_name"] == "Copilot Cowork"
    assert row["app_identity"] == "Copilot.M365Copilot.CoworkChat"
    assert row["app_host"] == "cowork"
    assert row["agent_id"] is None and row["agent_version"] is None


async def test_failed_initial_audit_read_retries_original_unread_start(session):
    requested = NOW - timedelta(days=90)
    with pytest.raises(Exception, match="failed"):
        await run_audit(SessionLocal, graph=FakePurview([], statuses=("failed",)), config=_config(),
                        since=requested, now=NOW, sleep=_no_sleep)
    async with SessionLocal() as fresh:
        state = await fresh.get(IngestState, audit.WATERMARK_KEY)
        assert state.watermark is None and state.last_status == "failed"
        assert await audit.default_since(fresh, NOW + timedelta(days=1)) == requested
    await run_audit(SessionLocal, graph=FakePurview([]), config=_config(), now=NOW + timedelta(days=1), sleep=_no_sleep)
    async with SessionLocal() as fresh:
        state = await fresh.get(IngestState, audit.WATERMARK_KEY)
        assert state.detail is None and state.last_status == "ok"
