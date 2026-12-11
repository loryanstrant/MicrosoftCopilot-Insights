"""``POST /admin/test-groups`` — the "Who can see what" card's Test groups button.

Four things are worth pinning down, because each is a way the button could
mislead an administrator about who can see their organisation's data:

- five rows always come back, one per role, in card order. The card renders a
  result beside each input, so a missing row is a bug, and the all-blank case of
  a fresh install is the one most likely to drop rows;
- a blank group reports as blank with nothing to explain. For the four
  restricting roles that is a true statement about access, not an error;
- a failure says what to do in plain English. A raw Graph status code as the
  whole message is not a result an administrator can act on;
- testing is a read. It saves nothing, and it does not ask Graph the same
  question five times when several roles name the same group.
"""
from __future__ import annotations

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager

from api.auth import create_access_token
from api.routers import admin
from shared.crypto import encrypt
from shared.db import SessionLocal
from shared.models import AppConfig, AppUser
from shared.security import hash_password
from worker import ingest as ingest_mod
from worker.graph import GraphError

# The order the card lists the rows in, which is the order the response promises.
ROLES = ["report_access", "exec_view", "org_view", "prompt_reader", "admin"]
OID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
GROUP_ID = "33333333-3333-3333-3333-333333333333"
OTHER_ID = "44444444-4444-4444-4444-444444444444"


class _FakeGraph:
    """The subset of GraphClient a group test may call — and no more.

    ``lookups`` records what was asked of the directory, which is how the
    de-duplication is asserted rather than assumed.
    """

    def __init__(self, *, groups=None, counts=None, raises=None):
        # Keyed by object id or display name, exactly as the lookup asks.
        self.groups = groups or {}
        self.counts = counts or {}
        self.raises = raises
        self.lookups: list[str] = []
        self.closed = False

    async def get_group(self, group_id):
        self.lookups.append(group_id)
        if self.raises:
            raise self.raises
        return self.groups.get(group_id)

    async def find_groups_by_display_name(self, display_name, *, limit=5):
        self.lookups.append(display_name)
        if self.raises:
            raise self.raises
        # Graph matches a display name case-insensitively; so does this.
        folded = {k.casefold(): v for k, v in self.groups.items()}
        found = folded.get(display_name.casefold())
        if found is None:
            return []
        return found if isinstance(found, list) else [found]

    async def count_group_members(self, group_id):
        return self.counts.get(group_id)

    async def aclose(self):
        self.closed = True


def _configured(**groups) -> AppConfig:
    """A connected tenant, with whichever group fields the test cares about."""
    return AppConfig(
        id=1,
        tenant_id="t",
        client_id="c",
        client_secret_encrypted=encrypt("s"),
        copilot_sku_ids=[],
        **groups,
    )


def _rows(out) -> dict:
    assert [r.role for r in out.rows] == ROLES
    return {r.role: r for r in out.rows}


@pytest_asyncio.fixture
async def client():
    from api.main import app

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


# --------------------------------------------------------------------------- #
# Blank, which is a fresh install
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_every_group_blank_is_five_blank_rows(session, monkeypatch):
    session.add(_configured())
    await session.commit()
    fake = _FakeGraph()
    monkeypatch.setattr(ingest_mod, "build_graph_client", lambda cfg: fake)

    out = await admin.test_groups(session=session)

    rows = _rows(out)
    assert all(r.state == "blank" for r in out.rows)
    # No detail: blank needs no explanation, and the card words it itself.
    assert all(r.detail is None and r.group_id is None for r in out.rows)
    assert all(r.member_count is None for r in out.rows)
    assert fake.lookups == [], "A blank group is not a directory lookup."
    assert fake.closed is True
    assert rows["report_access"].state == "blank"

    # Nothing is saved: a test that writes would make the button dangerous.
    async with SessionLocal() as s:
        saved = await s.get(AppConfig, 1)
        assert saved.report_access_group_id is None
        assert saved.org_view_group_id is None
        assert saved.admin_group_id is None
        assert saved.updated_by is None


# --------------------------------------------------------------------------- #
# A mixed answer, which is the normal one
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_found_not_found_and_blank_in_one_answer(session, monkeypatch):
    session.add(
        _configured(
            report_access_group_id="Copilot reporting",
            org_view_group_id="Group that moved",
        )
    )
    await session.commit()
    fake = _FakeGraph(
        groups={"Copilot reporting": {"id": GROUP_ID, "displayName": "Copilot reporting"}},
        counts={GROUP_ID: 42},
    )
    monkeypatch.setattr(ingest_mod, "build_graph_client", lambda cfg: fake)

    rows = _rows(await admin.test_groups(session=session))

    assert rows["report_access"].state == "found"
    assert rows["report_access"].member_count == 42
    assert rows["report_access"].detail is None
    assert rows["report_access"].group_id == "Copilot reporting"

    assert rows["org_view"].state == "not_found"
    assert rows["org_view"].detail == "We couldn't find a group with that name."
    assert rows["org_view"].member_count is None

    assert [rows[r].state for r in ("exec_view", "prompt_reader", "admin")] == [
        "blank",
        "blank",
        "blank",
    ]


@pytest.mark.asyncio
async def test_a_guid_is_looked_up_by_id_and_a_name_by_name(session, monkeypatch):
    """The inputs are plain text fields, so both shapes have to work."""
    session.add(
        _configured(admin_group_id=GROUP_ID, prompt_reader_group_id="Prompt readers")
    )
    await session.commit()
    fake = _FakeGraph(
        groups={
            GROUP_ID: {"id": GROUP_ID, "displayName": "Administrators"},
            "Prompt readers": {"id": OTHER_ID, "displayName": "Prompt readers"},
        },
        counts={GROUP_ID: 3, OTHER_ID: 1},
    )
    monkeypatch.setattr(ingest_mod, "build_graph_client", lambda cfg: fake)

    rows = _rows(await admin.test_groups(session=session))

    assert rows["admin"].state == "found" and rows["admin"].member_count == 3
    assert rows["prompt_reader"].state == "found"
    assert rows["prompt_reader"].member_count == 1
    assert fake.lookups == ["Prompt readers", GROUP_ID]


@pytest.mark.asyncio
async def test_an_unknown_identifier_is_reported_as_not_found(session, monkeypatch):
    session.add(_configured(admin_group_id=GROUP_ID))
    await session.commit()
    monkeypatch.setattr(ingest_mod, "build_graph_client", lambda cfg: _FakeGraph())

    rows = _rows(await admin.test_groups(session=session))

    assert rows["admin"].state == "not_found"
    assert rows["admin"].detail == "We couldn't find a group with that identifier."


@pytest.mark.asyncio
async def test_an_ambiguous_name_says_which_setting_is_in_doubt(session, monkeypatch):
    """Two groups of one name admit different people; guessing is not an option."""
    session.add(_configured(org_view_group_id="Reporting"))
    await session.commit()
    fake = _FakeGraph(
        groups={
            "Reporting": [
                {"id": GROUP_ID, "displayName": "Reporting"},
                {"id": OTHER_ID, "displayName": "Reporting"},
            ]
        }
    )
    monkeypatch.setattr(ingest_mod, "build_graph_client", lambda cfg: fake)

    rows = _rows(await admin.test_groups(session=session))

    assert rows["org_view"].state == "error"
    assert "More than one group" in rows["org_view"].detail
    assert "Reporting" in rows["org_view"].detail
    assert rows["org_view"].member_count is None


# --------------------------------------------------------------------------- #
# Failures, reported as prose
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_missing_directory_permission_is_named_as_such(session, monkeypatch):
    session.add(_configured(org_view_group_id="Copilot reporting"))
    await session.commit()
    fake = _FakeGraph(
        raises=GraphError(
            "Graph 403: {'code':'Authorization_RequestDenied'}", status_code=403
        )
    )
    monkeypatch.setattr(ingest_mod, "build_graph_client", lambda cfg: fake)

    rows = _rows(await admin.test_groups(session=session))

    assert rows["org_view"].state == "no_permission"
    assert rows["org_view"].detail == (
        "We don't have permission to read groups. Check the directory "
        "permission in setup."
    )
    # The status code and the Graph response are logged, not shown.
    assert "403" not in rows["org_view"].detail


@pytest.mark.asyncio
async def test_any_other_failure_is_a_sentence_not_an_exception(session, monkeypatch):
    session.add(_configured(exec_view_group_id="Executives"))
    await session.commit()
    fake = _FakeGraph(raises=GraphError("Graph 500: upstream exploded", status_code=500))
    monkeypatch.setattr(ingest_mod, "build_graph_client", lambda cfg: fake)

    rows = _rows(await admin.test_groups(session=session))

    assert rows["exec_view"].state == "error"
    assert "Graph 500" not in rows["exec_view"].detail
    assert rows["exec_view"].detail.endswith("then try again.")


# --------------------------------------------------------------------------- #
# Before Microsoft 365 is connected
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_graph_not_configured_still_answers_every_row(session):
    """A tenant ID saved without a secret: ``build_graph_client`` raises, and
    the card must still get five rows rather than a 500."""
    session.add(AppConfig(id=1, tenant_id="t", copilot_sku_ids=[], admin_group_id="Admins"))
    await session.commit()

    rows = _rows(await admin.test_groups(session=session))

    assert rows["admin"].state == "error"
    assert "isn't configured yet" in rows["admin"].detail
    assert rows["admin"].group_id == "Admins"
    # The other four are genuinely blank, which needs no connection to know.
    assert [rows[r].state for r in ROLES if r != "admin"] == ["blank"] * 4


@pytest.mark.asyncio
async def test_no_configuration_row_at_all_is_five_blank_rows(session):
    rows = _rows(await admin.test_groups(session=session))

    assert all(r.state == "blank" for r in rows.values())
    assert all(r.detail is None for r in rows.values())


# --------------------------------------------------------------------------- #
# One group, named twice
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_one_group_shared_by_three_roles_is_looked_up_once(session, monkeypatch):
    """Organisation view and prompt reader are commonly the same group, and the
    third spelling differs only in case — Graph matches a display name
    case-insensitively, so that is the same lookup too."""
    session.add(
        _configured(
            org_view_group_id="Copilot reporting",
            prompt_reader_group_id="Copilot reporting",
            exec_view_group_id="copilot REPORTING",
        )
    )
    await session.commit()
    fake = _FakeGraph(
        groups={"Copilot reporting": {"id": GROUP_ID, "displayName": "Copilot reporting"}},
        counts={GROUP_ID: 7},
    )
    monkeypatch.setattr(ingest_mod, "build_graph_client", lambda cfg: fake)

    rows = _rows(await admin.test_groups(session=session))

    # One lookup, in the spelling of the first row that needed it — executive
    # view is checked before the other two.
    assert fake.lookups == ["copilot REPORTING"]
    for role in ("org_view", "prompt_reader", "exec_view"):
        assert rows[role].state == "found"
        assert rows[role].member_count == 7
    # Each row still reports the value its own input holds.
    assert rows["exec_view"].group_id == "copilot REPORTING"


# --------------------------------------------------------------------------- #
# The gate
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_a_non_admin_is_refused(client):
    """Mounted on the admin router, so the dependency does the refusing — no
    group configured means admin for nobody."""
    token = create_access_token(
        "ada@strantheavy.example",
        "viewer",
        oid=OID,
        upn="ada@strantheavy.example",
    )
    r = await client.post(
        "/admin/test-groups", headers={"Authorization": f"Bearer {token}"}
    )
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_an_admin_gets_the_five_rows_over_http(client):
    """End to end through the real route, so the response model is exercised."""
    async with SessionLocal() as s:
        s.add(AppUser(username="admin", password_hash=hash_password("pw"), role="admin"))
        await s.commit()
    login = await client.post("/auth/login", json={"username": "admin", "password": "pw"})
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    r = await client.post("/admin/test-groups", headers=headers)

    assert r.status_code == 200, r.text
    body = r.json()
    assert [row["role"] for row in body["rows"]] == ROLES
    assert all(row["state"] == "blank" for row in body["rows"])
