"""Fictional activated-revision checks for broad usage and content boundaries."""
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select

from api import briefing, metrics
from api.metrics import TaskFilter
from api.schemas import DirectoryUserOut
from api.usage import AppFilter
from shared.models import (
    AppConfig,
    Conversation,
    ConversationAnalysis,
    ConversationInsight,
    EntraUser,
    LicensedUser,
    Message,
    UsageCandidate,
    UsageControl,
    UsagePrompt,
    UsageReportScope,
)

AT = datetime(2026, 11, 10, 9, tzinfo=UTC)


def fact(uid, thread, mid, app="Outlook", *, history=False, at=AT, eligible=True):
    return UsagePrompt(
        revision="ready", identity=f"{uid}:{thread}:{mid}", tenant_id="fictional",
        user_id=uid, thread_id=thread, message_id=mid,
        conversation_key=f"canonical:{uid}:{thread}", valid=True,
        history=history, audit=True, content_available=history, report_at=at,
        time_basis="History send time" if history else "Audit event time",
        app=app, app_status="Confirmed", usage_eligible=eligible,
    )


async def world(s):
    s.add(UsageControl(id=1, active_revision="ready", reporting_enabled=True))
    s.add(AppConfig(id=1, min_group_size=3, tenant_id="fictional", updated_at=AT))
    for uid in ("avery", "blake", "casey", "dana"):
        s.add(EntraUser(user_id=uid, display_name=uid.title(), department="Operations",
                        country="AU", has_copilot_license=True))
        s.add(LicensedUser(user_id=uid))
    s.add(Conversation(conversation_id="history", user_id="avery", app_name="Copilot Chat",
        started_at=AT, last_activity_at=AT, conversation_date=AT.date(), prompt_count=2,
        first_prompt_id="1", conversation_type="bizchat"))
    for mid in ("1", "2"):
        s.add(Message(conversation_id="history", message_id=mid, user_id="avery", kind="prompt",
            text="Draft a fictional maintenance note", tenant_id="fictional", created_at=AT, app_class="BizChat",
            conversation_type="bizchat", prompt_origin="typed"))
    s.add(ConversationAnalysis(conversation_id="history", status="ok", scored=True,
                               delegation_score=8, goal=3, framework_version=1))
    s.add_all([fact("avery", "history", "1", history=True),
        fact("avery", "history", "2", "Word", history=True),
        fact("blake", "audit-thread", "1"),
        fact("blake", "audit-thread", "2", at=AT + timedelta(days=1))])
    for mid in ("1", "2"):
        s.add(UsageReportScope(tenant_id="fictional", user_id="blake",
            thread_id="audit-thread", message_id=mid, eligible=True,
            evidence="Fictional explicit Usage eligibility proof", checked_at=AT))
    s.add(UsageCandidate(revision="ready", record_id=1, ordinal=0, tenant_id="fictional",
        user_id="casey", source="audit", kind="unknown", reason="missing_prompt_flag",
        product_scope=True, population_scope=True, report_at=AT))
    await s.commit()


async def test_directory_counts_observed_prompts_and_marks_event_only(session):
    await world(session)
    rows = {r["user_id"]: DirectoryUserOut(**r).model_dump() for r in await metrics.directory_users(session)}
    assert rows["avery"]["prompts"] == 2
    assert rows["avery"]["apps_used"] == 2
    assert rows["blake"]["prompts"] == 2
    assert rows["blake"]["conversations"] == 1
    assert rows["blake"]["tasks"] == 0
    assert rows["blake"]["content_available_prompts"] == 0
    assert rows["casey"]["activity_status"] == "Activity recorded; prompt count unavailable"
    assert rows["dana"]["activity_status"] == "No observed prompts"
    assert await session.scalar(select(func.count()).select_from(Message)) == 2


async def test_broad_summary_days_and_people_share_canonical_prompt_time(session):
    await world(session)
    f = TaskFilter(cowork_only=False)
    summary = await metrics.summary(session, f=f)
    assert (summary["tasks"], summary["prompts"], summary["people"]) == (2, 4, 2)
    assert summary["active_days"] == 2
    assert summary["adoption_pct"] == 50.0
    assert summary["prompts_per_task"] == 2.0
    assert summary["content_available_prompts"] == 2
    assert [r["prompts"] for r in await metrics.daily(session, f=f)] == [3, 1]
    assert {r["user_id"] for r in await metrics.by_person(session, f=f)} == {"avery", "blake"}
    narrowed = await metrics.summary(session, f=TaskFilter(cowork_only=False, apps=["Outlook"]))
    assert (narrowed["tasks"], narrowed["prompts"]) == (2, 3)
    assert (await metrics.summary(session, f=TaskFilter()))["tasks"] == 0


async def test_quality_uses_corrected_apps_but_only_content_conversations(session):
    await world(session)
    report = await metrics.analysis_report(session, f=TaskFilter(cowork_only=False, apps=["Outlook"]))
    assert report["scored"] == 1 and report["average_score"] == 8
    assert report["pending"] == 0
    assert report["coverage"]["awaiting"] == 0
    assert len(report["people"]) == 1
    report = await metrics.analysis_report(session, f=TaskFilter(cowork_only=False, users=["blake"]))
    assert report["scored"] == 0 and report["average_score"] is None
    assert report["pending"] == 0


async def test_pickers_and_patterns_include_audit_users_without_inventing_heatmap(session):
    await world(session)
    options = await metrics.filter_options(session)
    assert set(options["apps"]) == {"Outlook", "Word"}
    assert {r["id"] for r in options["users"]} == {"avery", "blake"}
    report = await metrics.patterns(session, f=TaskFilter(cowork_only=False))
    dept = report["departments"][0]
    assert (dept["tasks"], dept["active"], dept["licensed"]) == (2, 2, 4)
    assert dept["average_score"] == 8
    assert sum(r["typed"] + r["scheduled"] for r in report["heatmap"]) == 0


async def test_test_exclusion_and_broader_report_population_are_preserved(session):
    await world(session)
    session.add(ConversationInsight(conversation_id="history", excluded=True))
    session.add(fact("dana", "admin", "1", "Admin centre", eligible=False))
    await session.commit()
    f = TaskFilter(cowork_only=False)
    assert (await metrics.summary(session, f=f))["prompts"] == 3
    assert (await metrics.summary(session, f=TaskFilter(cowork_only=False, include_excluded=True)))["prompts"] == 5
    # Broad reports keep their historical population. Prompt-specific Usage
    # reports still apply the extra proactive/admin-centre eligibility rules.
    from api.observed_usage import prompt_population
    assert await session.scalar(select(func.count()).select_from(prompt_population(f))) == 2
    assert (await metrics.analysis_report(session, f=f))["scored"] == 0
    assert "Word" not in (await metrics.filter_options(session))["apps"]


async def test_briefing_event_only_is_not_an_unused_licence(session):
    await world(session)
    now = await briefing._usage_window(session, AppFilter())
    assert now["summary"]["event_only_licensed"] == 1
    adoption = briefing._adoption(now, now, "this window", "the window before")
    text = " ".join(r["text"] for r in adoption["sentences"])
    assert "1 licence recorded no Copilot use at all" in text
    assert "Activity recorded; prompt count unavailable" in text
    assert "2 licences recorded no Copilot use at all" not in text


async def test_briefing_valid_audit_usage_without_restricted_proof_is_not_unused(session):
    await world(session)
    from sqlalchemy import delete
    await session.execute(delete(UsageReportScope))
    await session.commit()
    now = await briefing._usage_window(session, AppFilter())
    # Broad adoption already covers validated prompts without restricted Usage proof.
    assert now["summary"]["licensed_active"] == 2
    assert now["summary"]["event_only_licensed"] == 1
    adoption = briefing._adoption(now, now, "this window", "the window before")
    text = " ".join(r["text"] for r in adoption["sentences"])
    assert "1 licence recorded no Copilot use at all" in text
    assert "2 licences recorded no Copilot use at all" not in text
    narrowed = await briefing._usage_window(session, AppFilter(users=["blake"]))
    assert narrowed["summary"]["licensed_active"] == 1
    assert narrowed["summary"]["event_only_licensed"] == 0
    assert "Every Copilot licence was used at least once" in " ".join(
        r["text"] for r in briefing._adoption(narrowed, narrowed, "this window", "before")["sentences"])


async def test_latest_briefing_day_uses_audit_only_prompts(session):
    await world(session)
    session.add(fact("blake", "late", "1", at=AT + timedelta(days=10)))
    await session.commit()
    assert await briefing._latest_day(session) == date(2026, 11, 20)


async def test_conversation_list_and_detail_keep_metadata_separate_from_content(session):
    await world(session)
    rows = await metrics.tasks_table(session, f=TaskFilter(cowork_only=False))
    by_user = {r["user_id"]: r for r in rows}
    assert set(by_user) == {"avery", "blake"}
    assert by_user["avery"]["app_name"] == "Multiple apps"
    assert by_user["blake"]["prompt_count"] == 2
    assert by_user["blake"]["kind"] is None
    detail = await metrics.task_detail(session, by_user["blake"]["conversation_id"])
    assert detail["analysis"] is None
    assert detail["task"]["content_status"] == "Prompt text not available"
    assert len(detail["messages"]) == 2
    assert all(m["text"] is None and m["judgement"] is None for m in detail["messages"])
    assert all(m["source_status"] == "Audit only" for m in detail["messages"])
    assert await metrics.task_owner(session, by_user["blake"]["conversation_id"]) == "blake"
    assert await metrics.task_owner(session, "history") == "avery"
    assert await session.scalar(select(func.count()).select_from(Message)) == 2
    original = await metrics.task_detail(session, "history")
    assert original["task"]["prompt_count"] == 2
    assert original["task"]["app_name"] == "Multiple apps"
    assert original["messages"][0]["text"] == "Draft a fictional maintenance note"


async def test_an_audit_thread_cannot_borrow_another_owners_history_content(session):
    await world(session)
    session.add(fact("blake", "history", "1"))
    await session.commit()
    detail = await metrics.task_detail(session, "canonical:blake:history")
    assert detail["task"]["user_id"] == "blake"
    assert detail["task"]["score"] is None
    assert detail["messages"][0]["text"] is None
    assert await metrics.task_owner(session, "history") == "avery"


async def test_personal_owner_and_org_text_search_gates_still_apply(session, monkeypatch):
    import httpx

    from api import oidc
    from api.auth import create_access_token
    from api.main import app

    await world(session)
    cfg = await session.get(AppConfig, 1)
    cfg.org_view_group_id = "org-group"
    cfg.prompt_reader_group_id = "reader-group"
    await session.commit()

    async def member(principal, group_id, own):
        return principal.object_id == "lead" and group_id == "org-group"

    monkeypatch.setattr(oidc, "is_group_member", member)
    headers = lambda uid: {"Authorization": "Bearer " + create_access_token(
        f"{uid}@strantheavy.example", "viewer", oid=uid, upn=f"{uid}@strantheavy.example")}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        mine = await client.get("/metrics/me/tasks/canonical:blake:audit-thread", headers=headers("blake"))
        assert mine.status_code == 200
        assert mine.json()["task"]["content_status"] == "Prompt text not available"
        other = await client.get("/metrics/me/tasks/canonical:blake:audit-thread", headers=headers("avery"))
        missing = await client.get("/metrics/me/tasks/missing", headers=headers("avery"))
        assert other.status_code == missing.status_code == 404
        assert other.json() == missing.json()
        org = await client.get("/metrics/tasks/canonical:avery:history", headers=headers("lead"))
        assert org.status_code == 200
        assert "Draft a fictional maintenance note" not in org.text
        assert (await client.get("/metrics/tasks?search=maintenance", headers=headers("lead"))).status_code == 403
        assert (await client.get("/metrics/tasks", headers=headers("blake"))).status_code == 403


async def test_later_prompt_day_and_content_do_not_invent_a_quality_backlog(session):
    await world(session)
    report = await metrics.summary(session, f=TaskFilter(cowork_only=False, date_from=date(2026, 11, 11)))
    assert (report["tasks"], report["prompts"]) == (1, 1)
    assert (await metrics.analysis_report(session, f=TaskFilter(cowork_only=False,
        date_from=date(2026, 11, 11))))["pending"] == 0


async def test_audit_only_people_do_not_unlock_quality_comparison(session):
    await world(session)
    peers, _, state = await metrics._team_of(session, "blake", min_peers=3)
    assert peers == ["avery"]
    assert state == "too_small"
    comparison = await metrics.personal_comparison(session, "blake")
    assert comparison["organisation_state"] == "too_small"
    assert comparison["organisation"] is None


async def test_directory_cowork_columns_remain_history_task_counts(session):
    await world(session)
    session.add(Conversation(conversation_id="cowork-no-wording", user_id="dana", is_cowork=True,
        started_at=AT, last_activity_at=AT, conversation_date=AT.date(), prompt_count=0))
    await session.commit()
    row = next(r for r in await metrics.directory_users(session) if r["user_id"] == "dana")
    assert row["prompts"] == 0
    assert row["tasks"] == 1
    assert row["last_task_at"] is not None


async def test_detail_never_returns_messages_from_a_different_tenant(session):
    await world(session)
    # A prompt, because a reply can no longer be stored at all
    # (``ck_messages_prompt_only``). What is under test is the tenant boundary,
    # and wording from a tenant we are not reporting on is the thing that must
    # not come back whichever kind of message it sat in.
    session.add(Message(conversation_id="history", message_id="old-prompt", user_id="avery",
        tenant_id="previous-fictional", kind="prompt", created_at=AT,
        text="Previous tenant wording must never appear"))
    await session.commit()
    detail = await metrics.task_detail(session, "canonical:avery:history")
    assert "Previous tenant wording" not in str(detail)
    assert len(detail["messages"]) == 2


async def test_the_reply_only_cowork_fallback_matches_nothing_once_prompts_are_stored(session):
    """The fallback is unreachable in a prompts-only database, deliberately.

    This test used to seed Cowork's own working steps, which were stored as
    replies, and check that such a task stayed openable. Nothing stores a reply
    now — the schema forbids one — so the premise is gone, and what is left to
    check is that the path handles its own obsolescence honestly rather than
    admitting the nearest thing it can find.

    ``_response_only_cowork`` requires ``prompt_count == 0`` and treats *any*
    prompt row on the conversation as disqualifying, so a task with wording in
    it does not fall through to it: ownership for one of those is proven by the
    activated audit revision, and nothing else. That was true before
    prompts-only retention as well, which is why this is not a loss of access —
    the fallback only ever covered conversations that held a reply and no
    prompt.

    So it is kept, matching nothing, for the one database where such rows still
    exist: PostgreSQL takes the new CHECK as ``NOT VALID``, so rows written
    before the upgrade survive until an approved cleanup deletes them
    (``docs/specs/prompts-only-retention.md``). Deleting the path instead would
    have turned an openable conversation into a 404 in the window between the
    deploy and that cleanup.
    """
    await world(session)
    session.add(Conversation(conversation_id="verified-tenant", user_id="dana", is_cowork=True,
        started_at=AT, last_activity_at=AT, conversation_date=AT.date(), prompt_count=1))
    session.add(Message(conversation_id="verified-tenant", message_id="step", user_id="dana",
        tenant_id="fictional", kind="prompt", created_at=AT, text="Plan the fictional shutdown"))
    await session.commit()

    # Right tenant, right owner, wording that is ours — and still refused,
    # because this conversation is not in the activated revision's population.
    assert await metrics._response_only_cowork(session, "verified-tenant") is None
    assert await metrics.task_owner(session, "verified-tenant") is None
    assert await metrics.task_detail(session, "verified-tenant") is None
    # Unchanged: the observed prompt count comes from the activated revision's
    # facts, so storing a task's wording does not add to it.
    assert (await metrics.summary(session, f=TaskFilter(cowork_only=False)))["prompts"] == 4


async def test_a_cowork_task_detail_fails_closed_for_unverified_history(session):
    await world(session)
    for thread, tenant, owner in (("other-tenant", "previous-fictional", "dana"),
        ("unknown-tenant", None, "dana"), ("other-owner", "fictional", "avery"),
        ("mixed-tenant", "fictional", "dana")):
        session.add(Conversation(conversation_id=thread, user_id="dana", is_cowork=True,
            started_at=AT, last_activity_at=AT, conversation_date=AT.date(), prompt_count=1))
        session.add(Message(conversation_id=thread, message_id="step", user_id=owner,
            tenant_id=tenant, kind="prompt", created_at=AT, text="Unverified fictional request"))
    session.add(Message(conversation_id="mixed-tenant", message_id="older", user_id="dana",
        tenant_id="previous-fictional", kind="prompt", created_at=AT, text="Older fictional request"))
    await session.commit()
    for thread in ("other-tenant", "unknown-tenant", "other-owner", "mixed-tenant"):
        assert await metrics.task_owner(session, thread) is None
        assert await metrics.task_detail(session, thread) is None


def test_briefing_qualifies_previous_window_event_only_activity():
    now = {"summary": {"licensed_users": 4, "licensed_active": 4,
        "adoption_pct": 100.0, "event_only_licensed": 0}}
    was = {"summary": {"licensed_users": 4, "licensed_active": 3,
        "adoption_pct": 75.0, "event_only_licensed": 1}}
    result = briefing._adoption(now, was, "this window", "the window before")
    text = " ".join(row["text"] for row in result["sentences"])
    assert "Every Copilot licence was used at least once, in this window and" not in text
    assert "No licences were classified as unused, in this window and in the window before" in text
    assert "1 licence in the window before: Activity recorded; prompt count unavailable" in text


async def test_parallel_reporting_mode_probe_does_not_pin_or_finish_caller_transaction(session, monkeypatch):
    from api import observed_usage
    from shared import db

    await world(session)
    monkeypatch.setattr(db, "reads_run_concurrently", lambda: True)
    assert not session.in_transaction()
    assert await observed_usage.active(session)
    assert not session.in_transaction()

    pending = EntraUser(user_id="pending-fictional", display_name="Pending fictional account")
    session.add(pending)
    transaction = session.get_transaction()
    assert await observed_usage.active(session)
    assert session.get_transaction() is transaction
    assert pending in session.new


async def test_directory_csv_keeps_event_only_and_content_qualifications(session):
    import csv
    import io

    from api.routers.metrics import get_directory_users_csv

    await world(session)
    response = await get_directory_users_csv(session)
    chunks = [chunk async for chunk in response.body_iterator]
    text = "".join(chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk for chunk in chunks)
    rows = {row["Name"]: row for row in csv.DictReader(io.StringIO(text.lstrip("\ufeff")))}
    assert rows["Casey"]["Prompts"] == ""
    assert rows["Casey"]["Copilot conversations"] == ""
    assert rows["Casey"]["Activity status"] == "Activity recorded; prompt count unavailable"
    assert rows["Casey"]["Prompt text available"] == "0"
    assert rows["Blake"]["Prompts"] == "2"
    assert rows["Blake"]["Copilot conversations"] == "1"
    assert rows["Blake"]["Activity status"] == "Observed prompts"
    assert rows["Blake"]["Prompt text available"] == "0"
    assert rows["Avery"]["Prompt text available"] == "2"
    assert rows["Dana"]["Prompts"] == "0"
    assert rows["Dana"]["Copilot conversations"] == "0"
    assert rows["Dana"]["Activity status"] == "No observed prompts"


async def test_directory_csv_does_not_invent_baseline_content_coverage(session):
    import csv
    import io

    from api.routers.metrics import get_directory_users_csv

    await world(session)
    control = await session.get(UsageControl, 1)
    control.reporting_enabled = False
    await session.commit()
    response = await get_directory_users_csv(session)
    chunks = [chunk async for chunk in response.body_iterator]
    text = "".join(chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk for chunk in chunks)
    rows = {row["Name"]: row for row in csv.DictReader(io.StringIO(text.lstrip("\ufeff")))}
    assert rows["Avery"]["Prompts"] == "2"
    assert rows["Casey"]["Prompts"] == "0"
    assert rows["Casey"]["Copilot conversations"] == "0"
    assert rows["Casey"]["Activity status"] == ""
    assert rows["Avery"]["Prompt text available"] == ""
