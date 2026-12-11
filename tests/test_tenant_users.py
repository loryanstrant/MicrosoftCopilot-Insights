"""The tenant users listing.

It joins three things people otherwise export separately and match by hand:
who is in the directory, who holds a Copilot licence, and how much each person
has actually used it.
"""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timezone

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager

from api import usage
from shared.db import SessionLocal
from shared.models import (
    AppUser,
    Conversation,
    ConversationInsight,
    EntraUser,
)
from shared.security import hash_password


AVERY_UPN = "avery.coleman.international-operations-and-planning@subsidiary.strantheavy.example"


@pytest_asyncio.fixture
async def client():
    from api.main import app

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def _org_headers(monkeypatch) -> dict[str, str]:
    """A member of the organisation-view group (administrators see no data)."""
    import api.oidc as oidc
    from api.auth import create_access_token
    from shared.models import AppConfig

    async with SessionLocal() as s:
        cfg = await s.get(AppConfig, 1)
        if cfg is None:
            s.add(AppConfig(id=1, org_view_group_id="org-group"))
        else:
            cfg.org_view_group_id = "org-group"
        await s.commit()

    async def _member(principal, group_id, session):
        return group_id == "org-group"

    monkeypatch.setattr(oidc, "is_group_member", _member)
    token = create_access_token("lead@strantheavy.example", "viewer", oid="lead-oid", upn="lead@strantheavy.example")
    return {"Authorization": f"Bearer {token}"}


async def _seed() -> None:
    async with SessionLocal() as s:
        s.add(
            EntraUser(
                user_id="mgr-1",
                upn="jordan@strantheavy.example",
                display_name="Jordan Webb",
                department="Finance",
                has_copilot_license=True,
            )
        )
        s.add(
            EntraUser(
                user_id="u-1",
                upn=AVERY_UPN,
                display_name="Avery Coleman",
                job_title="Analyst",
                department="Finance",
                office_location="Melbourne",
                manager_id="mgr-1",
                has_copilot_license=True,
            )
        )
        s.add(
            EntraUser(
                user_id="u-2",
                upn="blake@strantheavy.example",
                display_name="Blake Nguyen",
                department="Technology",
                has_copilot_license=False,
            )
        )
        for i in range(3):
            s.add(
                Conversation(
                    conversation_id=f"19:t{i}",
                    user_id="u-1",
                    started_at=datetime(2026, 9, 1 + i, 9, tzinfo=timezone.utc),
                    conversation_date=date(2026, 9, 1 + i),
                    prompt_count=1,
                    is_cowork=True,
                )
            )
        await s.commit()


@pytest.mark.asyncio
async def test_lists_directory_users_with_their_task_counts(client, monkeypatch):
    await _seed()
    r = await client.get("/metrics/users", headers=await _org_headers(monkeypatch))
    assert r.status_code == 200, r.text
    by_upn = {u["user_principal_name"]: u for u in r.json()}

    avery = by_upn[AVERY_UPN]
    assert avery["tasks"] == 3
    assert avery["last_task_at"].startswith("2026-09-03")
    assert avery["has_copilot_license"] is True
    assert avery["department"] == "Finance"


@pytest.mark.asyncio
async def test_a_user_with_no_activity_still_appears(client, monkeypatch):
    """The whole point is spotting a licence nobody is using."""
    await _seed()
    r = await client.get("/metrics/users", headers=await _org_headers(monkeypatch))
    by_upn = {u["user_principal_name"]: u for u in r.json()}
    assert by_upn["jordan@strantheavy.example"]["tasks"] == 0
    assert by_upn["jordan@strantheavy.example"]["last_task_at"] is None
    assert by_upn["jordan@strantheavy.example"]["has_copilot_license"] is True


@pytest.mark.asyncio
async def test_the_manager_is_resolved_to_a_name(client, monkeypatch):
    """manager_id is a GUID; a listing showing GUIDs is no use to anyone."""
    await _seed()
    r = await client.get("/metrics/users", headers=await _org_headers(monkeypatch))
    by_upn = {u["user_principal_name"]: u for u in r.json()}
    assert by_upn[AVERY_UPN]["manager_name"] == "Jordan Webb"
    assert by_upn["jordan@strantheavy.example"]["manager_name"] is None


@pytest.mark.asyncio
async def test_listing_is_organisation_data_and_needs_the_org_gate(client):
    """It is a list of named colleagues, so it must not be open to everyone."""
    await _seed()
    r = await client.get("/metrics/users")
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_a_viewer_outside_the_org_group_is_refused(client):
    """Signing in is not enough: the listing sits behind the same organisation
    gate as the person picker, because it names colleagues."""
    from api.auth import create_access_token
    from shared.models import AppConfig

    await _seed()
    group = "cccccccc-cccc-cccc-cccc-cccccccccccc"
    async with SessionLocal() as s:
        s.add(AppConfig(id=1, org_view_group_id=group))
        await s.commit()

    import api.oidc as oidc

    async def _never(principal, group_id, session):
        return False

    oidc_is_member = oidc.is_group_member
    oidc.is_group_member = _never
    try:
        token = create_access_token(
            "ada@strantheavy.example",
            "viewer",
            oid="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            upn="ada@strantheavy.example",
        )
        r = await client.get(
            "/metrics/users", headers={"Authorization": f"Bearer {token}"}
        )
    finally:
        oidc.is_group_member = oidc_is_member
    assert r.status_code == 403


# --------------------------------------------------------------------------- #
# Every Copilot app, not Cowork alone
#
# The listing used to count Cowork tasks and nothing else, which reads as
# "nobody uses Copilot" on a tenant that mostly uses Chat. These cover the
# widened figures and the Cowork pair kept alongside them.
# --------------------------------------------------------------------------- #
#: Priya's Cowork task, and the Chat conversation she had four days later.
COWORK_AT = datetime(2026, 10, 1, 9, 0, tzinfo=timezone.utc)
COWORK_LAST = datetime(2026, 10, 1, 9, 30, tzinfo=timezone.utc)
CHAT_AT = datetime(2026, 10, 5, 11, 0, tzinfo=timezone.utc)
CHAT_LAST = datetime(2026, 10, 5, 11, 20, tzinfo=timezone.utc)


async def _seed_two_apps() -> None:
    """One person across two Copilot apps, and a colleague who has used none.

    Priya's most recent conversation is deliberately the Chat one, so the
    all-app and the Cowork-only "last" figures cannot coincide.
    """
    async with SessionLocal() as s:
        s.add_all(
            [
                EntraUser(
                    user_id="u-10",
                    upn="priya@strantheavy.example",
                    display_name="Priya Raman",
                    job_title="Site Engineer",
                    department="Operations",
                    company_name="Strant Heavy Industries",
                    office_location="Geelong",
                    country="Australia",
                    has_copilot_license=True,
                ),
                EntraUser(
                    user_id="u-11",
                    upn="dana@strantheavy.example",
                    display_name="Dana Okafor",
                    job_title="Scheduler",
                    department="Operations",
                    company_name="Strant Heavy Industries",
                    office_location="Geelong",
                    country="Australia",
                    has_copilot_license=True,
                ),
                Conversation(
                    conversation_id="19:cowork-1",
                    user_id="u-10",
                    app_name="Cowork",
                    app_class="Cowork",
                    is_cowork=True,
                    started_at=COWORK_AT,
                    last_activity_at=COWORK_LAST,
                    conversation_date=COWORK_AT.date(),
                    prompt_count=4,
                ),
                Conversation(
                    conversation_id="19:chat-1",
                    user_id="u-10",
                    app_name="Copilot Chat",
                    app_class="BizChat",
                    is_cowork=False,
                    started_at=CHAT_AT,
                    last_activity_at=CHAT_LAST,
                    conversation_date=CHAT_AT.date(),
                    prompt_count=7,
                ),
            ]
        )
        await s.commit()


async def _rows_by_upn(client, monkeypatch) -> dict[str, dict]:
    r = await client.get("/metrics/users", headers=await _org_headers(monkeypatch))
    assert r.status_code == 200, r.text
    return {u["user_principal_name"]: u for u in r.json()}


@pytest.mark.asyncio
async def test_conversations_count_every_app_and_tasks_stay_cowork(client, monkeypatch):
    """The headline of the merge: a Cowork-only figure under-reports.

    Priya has two conversations, one of them a Cowork task. ``conversations``
    is both; ``tasks`` is the one; ``apps_used`` is two.
    """
    await _seed_two_apps()
    priya = (await _rows_by_upn(client, monkeypatch))["priya@strantheavy.example"]

    assert priya["conversations"] == 2
    assert priya["tasks"] == 1
    assert priya["apps_used"] == 2


@pytest.mark.asyncio
async def test_prompts_are_summed_across_every_app(client, monkeypatch):
    """4 prompts in Cowork plus 7 in Chat is 11, not 4."""
    await _seed_two_apps()
    priya = (await _rows_by_upn(client, monkeypatch))["priya@strantheavy.example"]

    assert priya["prompts"] == 11


@pytest.mark.asyncio
async def test_last_used_is_the_latest_across_apps_and_outruns_the_last_task(
    client, monkeypatch
):
    """Her newest conversation was Chat, so "last used" must be ahead of
    "last task" — the two columns answer different questions."""
    await _seed_two_apps()
    priya = (await _rows_by_upn(client, monkeypatch))["priya@strantheavy.example"]

    # last_used_at is max(last_activity_at) over every app: the Chat one.
    assert priya["last_used_at"].startswith("2026-10-05T11:20:00")
    # last_task_at is max(started_at) over the Cowork ones only.
    assert priya["last_task_at"].startswith("2026-10-01T09:00:00")
    assert datetime.fromisoformat(priya["last_used_at"]) > datetime.fromisoformat(
        priya["last_task_at"]
    )


@pytest.mark.asyncio
async def test_an_excluded_conversation_counts_towards_nothing(client, monkeypatch):
    """A conversation an administrator marked as a test is not somebody's use
    of Copilot, so it must not touch any of the four all-app figures.

    It is the newest conversation Priya has, in an app she has used nowhere
    else, with more prompts than everything else put together — so counting it
    would move every one of them.
    """
    await _seed_two_apps()
    async with SessionLocal() as s:
        s.add(
            Conversation(
                conversation_id="19:word-1",
                user_id="u-10",
                app_name="Copilot in Word",
                app_class="Word",
                is_cowork=False,
                started_at=datetime(2026, 11, 2, 8, 0, tzinfo=timezone.utc),
                last_activity_at=datetime(2026, 11, 2, 8, 45, tzinfo=timezone.utc),
                conversation_date=date(2026, 11, 2),
                prompt_count=50,
            )
        )
        s.add(ConversationInsight(conversation_id="19:word-1", excluded=True))
        await s.commit()

    priya = (await _rows_by_upn(client, monkeypatch))["priya@strantheavy.example"]

    assert priya["conversations"] == 2
    assert priya["prompts"] == 11
    assert priya["apps_used"] == 2
    assert priya["last_used_at"].startswith("2026-10-05T11:20:00")


@pytest.mark.asyncio
async def test_somebody_who_has_used_nothing_is_still_a_row(client, monkeypatch):
    """Why the query starts from the directory: a licence nobody has touched
    is the row this page is most often opened to find, and it only exists if
    the directory, not the conversations, is the left-hand side."""
    await _seed_two_apps()
    dana = (await _rows_by_upn(client, monkeypatch))["dana@strantheavy.example"]

    assert dana["has_copilot_license"] is True
    assert dana["conversations"] == 0
    assert dana["prompts"] == 0
    assert dana["apps_used"] == 0
    assert dana["tasks"] == 0
    assert dana["last_used_at"] is None
    assert dana["last_task_at"] is None


@pytest.mark.asyncio
async def test_a_conversation_with_no_app_name_is_counted_but_names_no_app(
    client, monkeypatch
):
    """Graph sometimes hands back a session with no app on it. It is still a
    conversation the person had, but "apps used" means apps we can name, so a
    blank one must not inflate it to three."""
    await _seed_two_apps()
    async with SessionLocal() as s:
        s.add(
            Conversation(
                conversation_id="19:unknown-1",
                user_id="u-10",
                app_name=None,
                app_class=None,
                is_cowork=False,
                started_at=datetime(2026, 10, 3, 14, 0, tzinfo=timezone.utc),
                last_activity_at=datetime(2026, 10, 3, 14, 10, tzinfo=timezone.utc),
                conversation_date=date(2026, 10, 3),
                prompt_count=2,
            )
        )
        await s.commit()

    priya = (await _rows_by_upn(client, monkeypatch))["priya@strantheavy.example"]

    assert priya["conversations"] == 3
    assert priya["prompts"] == 13
    assert priya["apps_used"] == 2


# --------------------------------------------------------------------------- #
# The download
# --------------------------------------------------------------------------- #
#: Every column the page shows, in the order the export writes them.
CSV_HEADER = [
    "Name",
    "Sign-in name",
    "Job title",
    "Department",
    "Office",
    "Country",
    "Manager",
    "Licence",
    "Copilot conversations",
    "Prompts",
    "Apps used",
    "Last used",
    "Cowork tasks",
    "Activity status",
    "Prompt text available",
]


def _csv_rows(text: str) -> list[list[str]]:
    """The export, minus the byte-order mark Excel needs to read it."""
    return list(csv.reader(io.StringIO(text[len(usage.BOM):])))


@pytest.mark.asyncio
async def test_the_directory_downloads_as_a_spreadsheet(client, monkeypatch):
    await _seed_two_apps()
    r = await client.get("/metrics/users.csv", headers=await _org_headers(monkeypatch))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert 'filename="copilot-tenant-users-' in r.headers["content-disposition"]

    rows = _csv_rows(r.text)
    assert rows[0] == CSV_HEADER

    by_upn = {row[1]: row for row in rows[1:]}
    priya = by_upn["priya@strantheavy.example"]
    assert len(priya) == len(CSV_HEADER)
    assert priya[0] == "Priya Raman"
    assert priya[2] == "Site Engineer"
    # The licence is words, not a true/false a reader has to decode.
    assert priya[7] == "Licensed"
    assert priya[8] == "2"   # Copilot conversations, both apps
    assert priya[9] == "11"  # Prompts, both apps
    assert priya[10] == "2"  # Apps used
    assert priya[11].startswith("2026-10-05T11:20:00")
    assert priya[12] == "1"  # Cowork tasks

    # Somebody who has used nothing is in the export too, same as on the page.
    dana = by_upn["dana@strantheavy.example"]
    assert dana[7] == "Licensed"
    assert dana[8:] == ["0", "0", "0", "", "0", "", ""]


@pytest.mark.asyncio
async def test_the_download_sits_behind_the_same_gate_as_the_listing(client):
    """It is the same named colleagues, so it is gated the same way the other
    CSV routes on this router are: signed out is 401, signed in without the
    organisation-view group is 403."""
    from api.auth import create_access_token
    from shared.models import AppConfig

    await _seed_two_apps()
    group = "dddddddd-dddd-dddd-dddd-dddddddddddd"
    async with SessionLocal() as s:
        s.add(AppConfig(id=1, org_view_group_id=group))
        await s.commit()

    import api.oidc as oidc

    async def _never(principal, group_id, session):
        return False

    oidc_is_member = oidc.is_group_member
    oidc.is_group_member = _never
    try:
        assert (await client.get("/metrics/users.csv")).status_code == 401
        token = create_access_token(
            "ada@strantheavy.example",
            "viewer",
            oid="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            upn="ada@strantheavy.example",
        )
        r = await client.get(
            "/metrics/users.csv", headers={"Authorization": f"Bearer {token}"}
        )
    finally:
        oidc.is_group_member = oidc_is_member
    assert r.status_code == 403
