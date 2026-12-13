"""The executive pages: totals and trends for senior leaders, nobody named."""
from __future__ import annotations

from datetime import date

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager

from api.auth import create_access_token
from shared.db import SessionLocal
from shared.models import AppConfig, EntraUser, LicensedUser, Conversation, ConversationAnalysis, ConversationInsight

ADMINS, ORG, EXEC = "admins-group", "org-group", "exec-group"


@pytest_asyncio.fixture
async def client(monkeypatch):
    import api.oidc as oidc
    from api.main import app

    members = {ADMINS: {"adm-oid", "adm-exec-oid"}, ORG: {"org-oid"}, EXEC: {"exec-oid", "adm-exec-oid"}}

    async def _member(principal, group_id, session):
        return principal.object_id in members.get(group_id, set())

    monkeypatch.setattr(oidc, "is_group_member", _member)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def _world(*, exec_group: str | None = EXEC) -> None:
    """Finance has six people (shown); Legal has two (folded together)."""
    async with SessionLocal() as s:
        s.add(AppConfig(id=1, admin_group_id=ADMINS, org_view_group_id=ORG, exec_view_group_id=exec_group))
        people = [(f"fin-{i}", "Finance") for i in range(6)] + [("legal-anna", "Legal"), ("legal-ben", "Legal")]
        for n, (oid, dept) in enumerate(people):
            s.add(EntraUser(user_id=oid, upn=f"{oid}@strantheavy.example", display_name=f"Person {oid}", department=dept))
            s.add(LicensedUser(user_id=oid))
            s.add(Conversation(conversation_id=f"t-{oid}", user_id=oid, prompt_count=2, conversation_date=date(2026, 10, 5 + n % 3),
                       is_cowork=True))
            s.add(ConversationInsight(conversation_id=f"t-{oid}", kind="typed"))
        await s.commit()


def _as(oid: str) -> dict[str, str]:
    token = create_access_token(f"{oid}@strantheavy.example", "viewer", oid=oid, upn=f"{oid}@strantheavy.example")
    return {"Authorization": f"Bearer {token}"}


EXEC_PATHS = (
    "/metrics/exec/summary",
    "/metrics/exec/daily",
    "/metrics/exec/adoption",
    "/metrics/exec/adoption/cohorts",
    "/metrics/exec/costs",
    "/metrics/exec/usage",
)


@pytest.mark.asyncio
async def test_executives_see_the_executive_pages_only(client):
    await _world()
    h = _as("exec-oid")
    me = (await client.get("/auth/me", headers=h)).json()
    assert me["can_view_exec"] is True and me["can_view_org"] is False and me["has_personal_view"] is True
    for path in EXEC_PATHS:
        assert (await client.get(path, headers=h)).status_code == 200, path
    for path in ("/metrics/summary", "/metrics/tasks", "/metrics/by-person", "/metrics/filters", "/metrics/costs"):
        assert (await client.get(path, headers=h)).status_code == 403, path


@pytest.mark.asyncio
async def test_the_organisation_view_sees_them_too_and_others_do_not(client):
    await _world()
    for path in EXEC_PATHS:
        assert (await client.get(path, headers=_as("org-oid"))).status_code == 200
        assert (await client.get(path, headers=_as("fin-0"))).status_code == 403
        assert (await client.get(path, headers=_as("adm-oid"))).status_code == 403


@pytest.mark.asyncio
async def test_an_admin_in_the_executive_group_gets_them_and_their_coaching(client):
    await _world()
    h = _as("adm-exec-oid")
    me = (await client.get("/auth/me", headers=h)).json()
    assert me["role"] == "admin" and me["can_view_exec"] is True and me["has_personal_view"] is True
    assert (await client.get("/metrics/exec/summary", headers=h)).status_code == 200
    assert (await client.get("/metrics/summary", headers=h)).status_code == 403


@pytest.mark.asyncio
async def test_a_blank_executive_group_admits_nobody(client):
    await _world(exec_group=None)
    assert (await client.get("/metrics/exec/summary", headers=_as("exec-oid"))).status_code == 403


@pytest.mark.asyncio
async def test_nobody_is_named_and_small_departments_are_folded(client):
    await _world()
    h = _as("exec-oid")
    bodies = {p: (await client.get(p, headers=h)).text for p in EXEC_PATHS}
    for path, text in bodies.items():
        for leak in ("Person ", "strantheavy.example", "legal-anna", "fin-0", "Legal"):
            assert leak not in text, (path, leak)

    adoption = (await client.get("/metrics/exec/adoption", headers=h)).json()
    by_dept = {d["department"]: d for d in adoption["departments"]}
    assert by_dept["Finance"]["licensed"] == 6 and by_dept["Finance"]["active"] == 6
    assert by_dept["Smaller departments"]["licensed"] == 2
    assert by_dept["Smaller departments"]["average_score"] is None
    assert sum(w["people"] for w in adoption["weekly"]) == 8
    # Folded at the default minimum group size: Legal's two, not Finance's six.
    assert adoption["min_group"] == 5


@pytest.mark.asyncio
async def test_person_slicers_are_ignored(client):
    """A filter must not narrow an executive total down to one person."""
    await _world()
    h = _as("exec-oid")
    everyone = (await client.get("/metrics/exec/summary", headers=h)).json()
    one = (await client.get("/metrics/exec/summary?user=legal-anna&department=Legal", headers=h)).json()
    assert one["tasks"] == everyone["tasks"] == 8


async def _use_cases() -> None:
    """Board papers: three people. Month-end close: five."""
    async with SessionLocal() as s:
        for oid in ("fin-0", "fin-1", "fin-2"):
            s.add(ConversationAnalysis(conversation_id=f"t-{oid}", status="ok", use_case="Board papers"))
        for oid in ("fin-3", "fin-4", "fin-5", "legal-anna", "legal-ben"):
            s.add(ConversationAnalysis(conversation_id=f"t-{oid}", status="ok", use_case="Month-end close"))
        await s.commit()


def _names(body: dict) -> set[str]:
    return {u["name"] for u in body["use_cases"]}


@pytest.mark.asyncio
async def test_executive_use_cases_need_five_people_by_default(client):
    await _world()
    await _use_cases()
    body = (await client.get("/metrics/exec/breakdown", headers=_as("exec-oid"))).json()
    assert _names(body) == {"Month-end close"} and body["use_case_min_people"] == 5
    # The organisation view still sees every use case.
    org = (await client.get("/metrics/breakdown", headers=_as("org-oid"))).json()
    assert _names(org) == {"Board papers", "Month-end close"} and "use_case_min_people" not in org


@pytest.mark.asyncio
async def test_the_executive_use_case_minimum_is_a_setting(client):
    await _world()
    await _use_cases()
    adm = _as("adm-oid")
    cfg = (await client.get("/admin/config", headers=adm)).json()
    assert cfg["exec_use_case_min_people"] == 5
    put = await client.put("/admin/config", headers=adm, json={"exec_use_case_min_people": 3})
    assert put.status_code == 200 and put.json()["exec_use_case_min_people"] == 3
    assert (await client.put("/admin/config", headers=adm, json={"exec_use_case_min_people": 1})).status_code == 422

    h = _as("exec-oid")
    assert _names((await client.get("/metrics/exec/breakdown", headers=h)).json()) == {"Board papers", "Month-end close"}
    for path in ("/metrics/exec/adoption", "/metrics/exec/costs"):
        assert (await client.get(path, headers=h)).json()["use_case_min_people"] == 3

    await client.put("/admin/config", headers=adm, json={"exec_use_case_min_people": 6})
    assert _names((await client.get("/metrics/exec/breakdown", headers=h)).json()) == set()


@pytest.mark.asyncio
async def test_the_executive_overview_counts_every_copilot_app(client):
    """The Overview opens with every app, so executives need the same report.

    Same figures as the organisation's Usage page, with the two things that make
    it an executive cut: small departments folded into one total instead of
    named, and the person slicers ignored so no filter can narrow a total down
    to one colleague.
    """
    await _world()
    h, org = _as("exec-oid"), _as("org-oid")

    body = (await client.get("/metrics/exec/usage", headers=h)).json()
    assert body["summary"]["conversations"] == 8
    assert body["summary"]["licensed_users"] == 8
    assert _depts(body) == {"Finance", "Smaller departments"}
    assert body["min_group"] == 5

    # The organisation's own copy of the report names Legal.
    assert "Legal" in _depts((await client.get("/metrics/usage", headers=org)).json())

    one = (
        await client.get(
            "/metrics/exec/usage?user=legal-anna&department=Legal", headers=h
        )
    ).json()
    assert one["summary"]["conversations"] == 8


def _depts(body: dict) -> set[str]:
    return {d["department"] for d in body["departments"]}


async def test_rolling_adoption_cohorts(client):
    await _world()
    async with SessionLocal() as s:
        # Window starts on Thursday 1 October. The first two starts and
        # existing 5 October task all belong to the same block.
        for i, day in enumerate((1, 7, 8, 28, 29)):
            s.add(Conversation(conversation_id=f"other-{i}", user_id="fin-0",
                               conversation_date=date(2026, 10, day), is_cowork=False))
        s.add(Conversation(conversation_id="left", user_id="former",
                           conversation_date=date(2026, 10, 27), is_cowork=True))
        s.add(Conversation(conversation_id="test", user_id="fin-1",
                           conversation_date=date(2026, 10, 25), is_cowork=True))
        s.add(ConversationInsight(conversation_id="test", excluded=True))
        for i in range(3):
            s.add(LicensedUser(user_id=f"missing-{i}"))
        await s.commit()

    path = "/metrics/exec/adoption/cohorts"
    h = _as("exec-oid")
    url = path + "?date_to=2026-10-28&department=Legal&user=fin-1&app=Word"
    body = (await client.get(url, headers=h)).json()
    assert body["date_from"] == "2026-10-01"
    assert body["total"] == {"assigned": 11, "active": 8, "regular": 1}
    assert _depts(body) == {"Finance", "Smaller departments"}
    assert sum(d["assigned"] for d in body["departments"]) == 11
    assert (await client.get(url + "&scope=cowork", headers=h)).json()["total"]["regular"] == 0
    assert (await client.get(url + "&kind=scheduled", headers=h)).json()["total"]["active"] == 0
    assert (await client.get(url + "&date_from=2026-10-02", headers=h)).json()["reason"] == "short_range"
    assert (await client.get(path, headers=h)).json()["date_to"] == "2026-10-29"
    assert (await client.get(path + "?scope=invalid", headers=h)).status_code == 422
    await client.put("/admin/config", headers=_as("adm-oid"), json={"min_group_size": 12})
    withheld = (await client.get(url, headers=h)).json()
    assert withheld["total"] is None and withheld["departments"] == []
    assert (await client.get(path, headers=h)).json()["date_to"] is None


@pytest.mark.asyncio
async def test_the_minimum_group_size_is_a_setting(client):
    """Issue #19: the floor that protects small groups is configurable, 3..50."""
    await _world()
    adm, h = _as("adm-oid"), _as("exec-oid")
    assert (await client.get("/admin/config", headers=adm)).json()["min_group_size"] == 5

    # At the default of five: Finance's six is shown, Legal's two is folded.
    adoption = (await client.get("/metrics/exec/adoption", headers=h)).json()
    assert _depts(adoption) == {"Finance", "Smaller departments"} and adoption["min_group"] == 5

    # Above Finance's six, every department folds — and the response says why.
    put = await client.put("/admin/config", headers=adm, json={"min_group_size": 7})
    assert put.status_code == 200 and put.json()["min_group_size"] == 7
    adoption = (await client.get("/metrics/exec/adoption", headers=h)).json()
    assert _depts(adoption) == {"Smaller departments"} and adoption["min_group"] == 7
    assert adoption["departments"][0]["licensed"] == 8
    for path in ("/metrics/exec/costs", "/metrics/exec/breakdown"):
        assert (await client.get(path, headers=h)).json()["min_group"] == 7, path

    # The floor is three, deliberately one higher than the use-case minimum's
    # two: below three, a group's average plus your own figure names a
    # colleague. The ceiling is fifty.
    for bad in (1, 2, 51):
        r = await client.put("/admin/config", headers=adm, json={"min_group_size": bad})
        assert r.status_code == 422, bad
    assert (await client.get("/admin/config", headers=adm)).json()["min_group_size"] == 7

    # Back to the floor: Finance is shown again, Legal's two still is not.
    assert (await client.put("/admin/config", headers=adm, json={"min_group_size": 3})).status_code == 200
    adoption = (await client.get("/metrics/exec/adoption", headers=h)).json()
    assert _depts(adoption) == {"Finance", "Smaller departments"} and adoption["min_group"] == 3
