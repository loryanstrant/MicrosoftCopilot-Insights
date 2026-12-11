"""The Overview breakdown, and its anonymous executive cut."""
from __future__ import annotations

from datetime import date

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager

from api.auth import create_access_token
from shared.db import SessionLocal
from shared.models import AppConfig, EntraUser, LicensedUser, Conversation, ConversationAnalysis, ConversationCredit, ConversationInsight
from worker.taskcredits import BASIS_MATCHED

ORG, EXEC = "org-group", "exec-group"


@pytest_asyncio.fixture
async def client(monkeypatch):
    import api.oidc as oidc
    from api.main import app

    members = {ORG: {"org-oid"}, EXEC: {"exec-oid"}}

    async def _member(principal, group_id, session):
        return principal.object_id in members.get(group_id, set())

    monkeypatch.setattr(oidc, "is_group_member", _member)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def _world() -> None:
    """Finance: six people; Legal: two. Two use cases, one done by one person only."""
    async with SessionLocal() as s:
        s.add(AppConfig(id=1, org_view_group_id=ORG, exec_view_group_id=EXEC))
        people = [(f"fin-{i}", "Finance") for i in range(6)] + [("legal-anna", "Legal"), ("legal-ben", "Legal")]
        for n, (oid, dept) in enumerate(people):
            s.add(EntraUser(user_id=oid, upn=f"{oid}@strantheavy.example", display_name=f"Person {oid}", department=dept))
            s.add(LicensedUser(user_id=oid))
            tid = f"t-{oid}"
            s.add(Conversation(conversation_id=tid, user_id=oid, prompt_count=1, conversation_date=date(2026, 10, 5), is_cowork=True))
            s.add(ConversationInsight(conversation_id=tid, kind="scheduled" if n == 0 else "typed"))
            # One billing session apiece, matched to the task by time: the
            # breakdown reads the measured table. ``usage_date`` is the day
            # that session landed on, which is the day the task ran.
            s.add(ConversationCredit(conversation_id=tid, user_id=oid, credits=10.0 + n,
                                     usage_date=date(2026, 10, 5), unit="copilotCredit",
                                     basis=BASIS_MATCHED))
            s.add(ConversationAnalysis(
                conversation_id=tid, status="ok", delegation_score=7,
                task_type="research", business_function="finance",
                use_case="Secret merger memo" if oid == "legal-anna" else "Inbox triage",
                goal=8, context=6,
            ))
        await s.commit()


def _as(oid: str) -> dict[str, str]:
    token = create_access_token(f"{oid}@strantheavy.example", "viewer", oid=oid, upn=f"{oid}@strantheavy.example")
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_the_organisation_breakdown_has_people_departments_and_credits(client):
    await _world()
    r = await client.get("/metrics/breakdown", headers=_as("org-oid"))
    assert r.status_code == 200, r.text
    b = r.json()
    assert {k["key"]: k["tasks"] for k in b["kinds"]} == {"typed": 7, "scheduled": 1}
    assert {d["department"]: d["people"] for d in b["departments"]} == {"Finance": 6, "Legal": 2}
    assert b["has_credits"] is True and len(b["people"]) == 8
    assert any(lv["lever"] == "goal" and lv["average"] == 8 for lv in b["levers"])
    assert {u["name"] for u in b["use_cases"]} == {"Inbox triage", "Secret merger memo"}


@pytest.mark.asyncio
async def test_the_executive_breakdown_names_nobody_and_folds_small_departments(client):
    await _world()
    r = await client.get("/metrics/exec/breakdown", headers=_as("exec-oid"))
    assert r.status_code == 200, r.text
    b = r.json()
    assert "people" not in b
    assert {d["department"] for d in b["departments"]} == {"Finance", "Smaller departments"}
    # A use case only one person does would point at them.
    assert [u["name"] for u in b["use_cases"]] == ["Inbox triage"]
    for leak in ("Person ", "strantheavy.example", "legal-anna", "Legal", "Secret merger memo"):
        assert leak not in r.text
    assert (await client.get("/metrics/breakdown", headers=_as("exec-oid"))).status_code == 403
