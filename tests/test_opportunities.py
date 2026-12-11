"""Use-case catalogue, opportunities, patterns — and who may see and change them.

A fake provider stands in for Azure OpenAI for every call, so these run
offline and deterministically.
"""
from __future__ import annotations

import json
from datetime import date, timedelta

import httpx
import pytest_asyncio
from asgi_lifespan import LifespanManager
from sqlalchemy import select

from api import metrics
from api.auth import create_access_token
from api.metrics import TaskFilter
from shared.db import SessionLocal
from shared.models import AppConfig, Opportunity, ConversationAnalysis, UseCase, UseCaseLabel
from worker.analysis import LEVERS, run_analysis
from worker.catalogue import apply_full, apply_place, label_key, run_catalogue, slug
from worker.derive import derive_all
from worker.opportunities import (
    aggregate,
    candidate_ids,
    evidence_hash,
    fetch_rows,
    run_opportunities,
    schedule_labels,
    trend,
)
from tests.test_derive import NOW, _seed, _task

# Which use case each brief gets from the fake analysis.
USE_CASES = {
    "Every hour": "Inbox digest",
    "Summarize emails": "Inbox summary",
    "Summarise my unread": "Inbox summary",
    "Review files": "Daily file summary",
    "Draft the board paper": "Board paper drafting",
}


class Fake:
    """Answers every kind of call the pipeline makes."""

    def __init__(self, *, fail_opportunities: bool = False):
        self.calls: list[str] = []
        self.fail_opportunities = fail_opportunities

    async def complete_json(self, *, system, user, schema, schema_name):
        self.calls.append(schema_name)
        payload = json.loads(user)
        if schema_name == "cowork_task_analysis":
            use = next((v for k, v in USE_CASES.items() if payload["brief"].startswith(k)), "Other work")
            scored = payload["scored"]
            return {
                **({lv: 7 for lv in LEVERS} if scored else {lv: 0 for lv in LEVERS}),
                "weakest_lever": "none",
                "task_type": "summarise", "business_function": "operations", "use_case": use,
                "data_sources": ["email"], "destinations": ["chat_reply"], "complexity": "low",
                "summary": f"{use}.", "sensitive_info": False, "coaching_tip": "", "better_prompt": "",
            }
        if schema_name == "use_case_catalogue":
            # "Daily file summary" is left out on purpose: it must still get an entry.
            return {"use_cases": [
                {"name": "inbox review", "description": "Reviewing one's own inbox.",
                 "task_type": "triage_inbox", "business_function": "personal_productivity",
                 "labels": ["Inbox summary", "Inbox digest", "Not a real label"]},
                {"name": "Board papers", "description": "Drafting board papers.",
                 "task_type": "create_document", "business_function": "executive",
                 "labels": ["Board paper drafting", "Inbox summary"]},
            ]}
        if schema_name == "use_case_placement":
            return {
                "assignments": [{"label": l["label"], "use_case": "Inbox review"} for l in payload["new_labels"]],
                "new_use_cases": [],
            }
        if schema_name == "centralisation_opportunity":
            if self.fail_opportunities:
                raise RuntimeError("deployment not found")
            return {
                "title": "One shared inbox review", "route": "cowork_skill",
                "route_reason": "Personal data; share the brief.", "alternative_route": "cowork_skill",
                "alternative_reason": "Same.", "proposal": "Publish a skill.",
                "shared_part": "The brief.", "personal_part": "The mailbox.", "existing_feature": "Outlook",
                "benefit": "Consistency.", "effort": "low", "confidence": "extreme",
            }
        raise AssertionError(schema_name)


async def _world(s, *, min_people: int = 2):
    """test_derive's world plus a second person summarising their inbox."""
    await _seed(s)
    await _task(s, "alice-inbox", "alice", NOW - timedelta(days=2), "Summarise my unread email.")
    cfg = await s.get(AppConfig, 1)
    cfg.opportunity_min_people = min_people
    await s.commit()
    await derive_all(s, now=NOW)


async def _analysed(s, fake: Fake | None = None) -> Fake:
    await _world(s)
    fake = fake or Fake()
    await run_analysis(SessionLocal, provider=fake, model="m")
    return fake


# --- pure helpers ---------------------------------------------------------------------
def test_label_key_and_slug():
    assert label_key("  Weekly   Inbox review ") == "weekly inbox review"
    assert slug("Inbox review & digest!") == "inbox-review-digest"


def _labels(*names):
    from collections import Counter

    return {label_key(n): {"label": n, "tasks": 1, "people": {"a"}, "types": Counter({"summarise": 1}),
                           "functions": Counter({"operations": 1}), "summaries": []} for n in names}


def test_full_grouping_never_trusts_the_model():
    labels = _labels("Inbox summary", "Inbox digest", "Board paper drafting", "Daily file summary")
    entries, rows = apply_full(labels, {"use_cases": [
        {"name": "inbox review", "description": "x", "task_type": "nonsense", "business_function": "finance",
         "labels": ["Inbox summary", "INBOX DIGEST", "Made up"]},
        {"name": "Board papers", "description": "y", "task_type": "create_document",
         "business_function": "executive", "labels": ["Board paper drafting", "Inbox summary"]},
    ]})
    mapping = {r["label_key"]: r["use_case_id"] for r in rows}
    assert mapping["inbox summary"] == "inbox-review"          # first claim wins
    assert mapping["inbox digest"] == "inbox-review"           # matched case-insensitively
    assert mapping["daily file summary"] == "daily-file-summary"  # left out -> its own entry
    by_id = {e["use_case_id"]: e for e in entries}
    assert by_id["inbox-review"]["name"] == "Inbox review"
    assert by_id["inbox-review"]["task_type"] == "other"
    assert by_id["daily-file-summary"]["source"] == "model"  # seen, kept apart
    assert len(rows) == 4


def test_placing_prefers_existing_names_and_falls_back():
    existing = {"inbox-review": {"use_case_id": "inbox-review", "name": "Inbox review", "description": ""}}
    labels = _labels("Inbox check", "Expense matching", "Mystery")
    entries, rows = apply_place(labels, existing, {
        "assignments": [
            {"label": "Inbox check", "use_case": "inbox REVIEW"},
            {"label": "Expense matching", "use_case": "Expense reconciliation"},
            {"label": "Mystery", "use_case": "Does not exist"},
        ],
        "new_use_cases": [{"name": "Expense reconciliation", "description": "z",
                           "task_type": "analyse_data", "business_function": "finance"}],
    })
    mapping = {r["label_key"]: r["use_case_id"] for r in rows}
    assert mapping == {"inbox check": "inbox-review", "expense matching": "expense-reconciliation",
                       "mystery": "mystery"}
    assert {e["use_case_id"] for e in entries} == {"expense-reconciliation", "mystery"}


def test_trend_compares_people_in_the_last_four_weeks_with_the_four_before():
    today = date(2026, 10, 13)
    old = today - timedelta(days=200)
    assert trend(1, 0, today - timedelta(days=3), today) == "new"
    assert trend(4, 2, old, today) == "growing"
    assert trend(1, 4, old, today) == "declining"
    assert trend(3, 3, old, today) == "steady"
    assert trend(0, 0, old, today) == "quiet"


# --- the catalogue job ----------------------------------------------------------------
async def test_catalogue_groups_once_then_only_places_new_labels(session):
    fake = await _analysed(session)
    stats = await run_catalogue(SessionLocal, provider=fake)
    assert stats["mode"] == "rebuild" and fake.calls.count("use_case_catalogue") == 1
    names = {u.use_case_id: u.name for u in (await session.execute(select(UseCase))).scalars()}
    assert set(names) == {"inbox-review", "board-papers", "daily-file-summary"}

    # Nothing new: no call at all.
    again = await run_catalogue(SessionLocal, provider=fake)
    assert again["new_labels"] == 0 and fake.calls.count("use_case_placement") == 0

    # A new label is placed against the existing entries, not regrouped.
    session.add(ConversationAnalysis(conversation_id="x1", status="ok", use_case="Inbox check", scored=True))
    await session.commit()
    placed = await run_catalogue(SessionLocal, provider=fake)
    assert placed["mode"] == "place" and placed["new_labels"] == 1
    assert (await session.get(UseCaseLabel, "inbox check")).use_case_id == "inbox-review"
    assert fake.calls.count("use_case_catalogue") == 1


async def test_without_azure_openai_each_label_is_its_own_entry_until_a_model_arrives(session):
    fake = await _analysed(session)
    stats = await run_catalogue(SessionLocal)
    assert stats["mode"] == "fallback"
    entries = (await session.execute(select(UseCase))).scalars().all()
    assert len(entries) == 4 and {e.source for e in entries} == {"fallback"}
    # Once a model is available the placeholders are regrouped properly.
    await run_catalogue(SessionLocal, provider=fake)
    sources = {e.use_case_id: e.source for e in (await session.execute(select(UseCase))).scalars()}
    assert sources["inbox-review"] == "model" and "inbox-summary" not in sources


# --- usage and candidates -------------------------------------------------------------
async def test_scheduled_runs_count_towards_their_schedules_use_case(session):
    fake = await _analysed(session)
    await run_catalogue(SessionLocal, provider=fake)
    from worker.catalogue import label_map

    use = aggregate(await fetch_rows(session), await label_map(session), await schedule_labels(session),
                    today=NOW.date())
    inbox = use["inbox-review"]
    assert inbox["people"] == {"alice", "bob"}
    # Bob's 30 hourly runs (only one analysed) plus his setup and Alice's typed task.
    assert inbox["scheduled_runs"] == 30 and inbox["typed"] == 2
    # No "empty_runs" key at all, not a zeroed one: how often a scheduled run
    # found nothing was read from Copilot's reply, and the tally this test reads
    # (``worker.opportunities._accumulate``) dropped the tally rather than
    # keeping it at a stale figure.
    assert "empty_runs" not in inbox


async def test_candidates_need_enough_people_and_skip_test_activity(session):
    fake = await _analysed(session)
    await run_catalogue(SessionLocal, provider=fake)
    picked, _ = await candidate_ids(session, 2)
    assert set(picked) == {"inbox-review"}
    assert (await candidate_ids(session, 3))[0] == {}
    (await session.get(UseCase, "inbox-review")).task_type = "test_or_demo"
    await session.commit()
    assert (await candidate_ids(session, 2))[0] == {}


# --- the opportunities job --------------------------------------------------------------
async def test_opportunities_are_assessed_once_and_decisions_survive(session):
    fake = await _analysed(session)
    await run_catalogue(SessionLocal, provider=fake)
    stats = await run_opportunities(SessionLocal, provider=fake, model="m")
    assert stats == {"candidates": 1, "assessed": 1, "unchanged": 0, "failed": 0}
    o = await session.get(Opportunity, "inbox-review")
    assert o.route == "cowork_skill" and o.confidence == "medium"  # invalid enum -> default
    assert o.alternative_route is None          # same as the route -> dropped
    assert o.existing_feature is None           # only kept for existing_feature
    assert o.evidence["people"] == 2 and o.evidence["data_scope"] == "each person's own Microsoft 365 data"

    o.decision = "planned"
    await session.commit()
    assert (await run_opportunities(SessionLocal, provider=fake, model="m"))["unchanged"] == 1
    await run_opportunities(SessionLocal, provider=fake, model="m", force=True)
    await session.refresh(o)
    assert o.decision == "planned"

    # A failure never replaces a good recommendation.
    failing = Fake(fail_opportunities=True)
    bad = await run_opportunities(SessionLocal, provider=failing, model="m", force=True)
    assert bad["failed"] == 1
    await session.refresh(o)
    assert o.status == "ok" and o.route == "cowork_skill"


async def test_demo_rows_are_never_sent_to_a_model(session):
    fake = await _analysed(session)
    await run_catalogue(SessionLocal, provider=fake)
    session.add(Opportunity(use_case_id="inbox-review", status="ok", input_hash="demo", route="cowork_skill"))
    row = await session.get(ConversationAnalysis, "typed")
    row.input_hash = "demo"
    await session.commit()
    calls = len(fake.calls)
    stats = await run_analysis(SessionLocal, provider=fake, model="m", force=True)
    assert stats["unchanged"] >= 1 and "typed" not in [c for c in fake.calls[calls:]]
    assert (await run_opportunities(SessionLocal, provider=fake, model="m", force=True))["assessed"] == 0


def test_evidence_hash_ignores_a_little_more_of_the_same():
    # No "outcomes" and no "empty_run_pct" key: opp-6 took task outcomes and the
    # empty-run rate out of the evidence together, because both were read from
    # Copilot's reply and nothing stores one now.
    ev = {"use_case": "Inbox review", "people": 4, "tasks_typed": 9, "scheduled_runs": 100,
          "average_brief": 6.4, "summaries": ["a"],
          "tool_groups": ["Mail", "Teams"]}
    same = {**ev, "tasks_typed": 10, "scheduled_runs": 110,
            "average_brief": 6.2, "summaries": ["b"], "tool_groups": ["Teams", "Mail"]}
    assert evidence_hash(ev, "m") == evidence_hash(same, "m")
    assert evidence_hash(ev, "m") != evidence_hash({**ev, "people": 5}, "m")
    assert evidence_hash(ev, "m") != evidence_hash(ev, "other")


# --- reports --------------------------------------------------------------------------
async def test_catalogue_detail_opportunities_and_patterns(session):
    fake = await _analysed(session)
    await run_catalogue(SessionLocal, provider=fake)
    await run_opportunities(SessionLocal, provider=fake, model="m")

    cat = await metrics.use_case_catalogue(session, f=TaskFilter())
    rows = {r["use_case_id"]: r for r in cat["use_cases"]}
    assert cat["catalogue"] == "model" and cat["min_people"] == 2
    assert rows["inbox-review"]["candidate"] and rows["inbox-review"]["route"] == "cowork_skill"
    # Not 90.0: how often a scheduled run found nothing came from Copilot's
    # reply, so this key is always unavailable now rather than a figure of
    # nothing's opposite.
    assert rows["inbox-review"]["empty_run_pct"] is None
    # The filters apply: Alice alone isn't a candidate.
    alone = await metrics.use_case_catalogue(session, f=TaskFilter(users=["alice"]))
    assert {r["use_case_id"]: r for r in alone["use_cases"]}["inbox-review"]["people"] == 1

    detail = await metrics.use_case_detail(session, "inbox-review", f=TaskFilter())
    assert detail["labels"] == ["Inbox digest", "Inbox summary"]
    assert {p["user_id"] for p in detail["people_list"]} == {"alice", "bob"}
    assert detail["opportunity"]["route"] == "cowork_skill" and len(detail["recent_tasks"]) == 12

    opps = await metrics.opportunities_list(session)
    assert [i["use_case_id"] for i in opps["items"]] == ["inbox-review"] and opps["routes"] == {"cowork_skill": 1}
    o = await session.get(Opportunity, "inbox-review")
    o.decision = "dismissed"
    await session.commit()
    assert (await metrics.opportunities_list(session))["items"] == []
    assert len((await metrics.opportunities_list(session, include_dismissed=True))["items"]) == 1

    pat = await metrics.patterns(session, f=TaskFilter())
    assert len(pat["heatmap"]) == 7 * 24
    assert sum(c["scheduled"] for c in pat["heatmap"]) == 35
    assert sum(c["typed"] for c in pat["heatmap"]) == 3


async def test_my_shared_use_cases_are_counts_only(session):
    fake = await _analysed(session)
    await run_catalogue(SessionLocal, provider=fake)
    mine = await metrics.personal_analysis(session, "alice")
    inbox = next(u for u in mine["shared_use_cases"] if u["use_case_id"] == "inbox-review")
    assert inbox == {"use_case_id": "inbox-review", "name": "Inbox review", "my_tasks": 1, "my_runs": 0,
                     "others": 1, "planned": False, "route": None, "headline": None}
    assert "bob" not in json.dumps(mine["shared_use_cases"])


# --- who may see and change it ----------------------------------------------------------
@pytest_asyncio.fixture
async def client():
    from api.main import app

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


def _as(oid: str, role: str = "viewer") -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(oid, role, oid=oid)}"}


async def test_org_pages_are_gated_and_changes_need_an_admin(client):
    async with SessionLocal() as s:
        fake = await _analysed(s)
    await run_catalogue(SessionLocal, provider=fake)
    viewer = _as("alice")
    # No organisation-view group set: nobody sees organisation pages (fail-closed).
    for path in ("/metrics/use-cases", "/metrics/use-cases/inbox-review", "/metrics/opportunities",
                 "/metrics/patterns"):
        assert (await client.get(path, headers=viewer)).status_code == 403
    async with SessionLocal() as s:
        (await s.get(AppConfig, 1)).org_view_group_id = "some-group"
        await s.commit()
    for path in ("/metrics/use-cases", "/metrics/opportunities", "/metrics/patterns"):
        assert (await client.get(path, headers=viewer)).status_code == 403
        # ...and administering doesn't open them either.
        assert (await client.get(path, headers=_as("root", "admin"))).status_code == 403

    body = {"decision": "considering", "note": "Pilot with Finance"}
    assert (await client.put("/admin/opportunities/inbox-review/decision", json=body,
                             headers=viewer)).status_code == 403
    admin = _as("root", "admin")
    r = await client.put("/admin/opportunities/inbox-review/decision", json=body, headers=admin)
    assert r.status_code == 200
    async with SessionLocal() as s:
        o = await s.get(Opportunity, "inbox-review")
        assert o.decision == "considering" and o.status == "pending" and o.decided_by == "root"
    bad = await client.put("/admin/opportunities/inbox-review/decision", json={"decision": "maybe"}, headers=admin)
    assert bad.status_code == 422

    # Merging folds one entry's labels into another and removes it.
    r = await client.post("/admin/use-cases/daily-file-summary/merge", json={"into": "inbox-review"}, headers=admin)
    assert r.status_code == 200 and r.json()["merged"] == 1
    async with SessionLocal() as s:
        assert await s.get(UseCase, "daily-file-summary") is None
        assert (await s.get(UseCaseLabel, "daily file summary")).use_case_id == "inbox-review"
    assert (await client.post("/admin/use-cases/inbox-review/merge", json={"into": "inbox-review"},
                              headers=admin)).status_code == 422
