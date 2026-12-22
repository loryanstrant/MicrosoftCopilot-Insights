"""``check_permissions`` — the five Copilot Credits permissions, checked by use.

The app cannot read its own granted roles back, so each permission is judged
from what a real call answered. That makes the mapping from *response* to
*state* the whole of the feature, and getting it backwards tells an
administrator the opposite of the truth. So these hold it to the four readings
that are not obvious:

- an **empty** answer is granted. The permission is about being allowed to ask;
- ``404 usageDataUnavailable`` is granted. Microsoft answered and had no data;
- ``404 spendingPolicyNotFound`` on assigned groups is granted. That is a policy
  with no assigned groups, which is what an all-users policy *is*;
- nothing in the tenant to check against is ``unknown``, never ``missing`` — and
  the detail has to say which, because "we couldn't check" and "there's nothing
  here to check" send a reader to different places.

Plus the two shapes that must not collapse: one failing probe never stops the
other four, and a check that could not start still reports all five by name.

The last three drive ``POST /admin/test-permissions`` itself, because a check
nobody can reach is not a check: the route has to be registered, the response
model has to carry all five rows through, and the admin gate has to refuse
everybody else.

Nothing here touches the network: ``build_graph_client`` is replaced, so no
token is acquired and no HTTP client is built.
"""
from __future__ import annotations

from typing import Any

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager

from api.auth import create_access_token
from shared.crypto import encrypt
from shared.db import SessionLocal
from shared.models import AppConfig, AppUser
from shared.security import hash_password
from worker import ingest as ingest_mod
from worker import permissions as perms
from worker.graph import NO_USAGE_DATA, GraphError
from worker.permissions import check_permissions

#: The five, in the order the answer promises — Microsoft's spelling, hyphens
#: included. Written out here rather than imported from the module under test:
#: a typo in the product's own constant would otherwise be invisible.
NAMES = [
    "CopilotCostManagement.Read.All",
    "CopilotCostManagement-Reports.Read.All",
    "CopilotCostManagement-Policy.Read.All",
    "CopilotCostManagement-Assignment.Read.All",
    "GroupMember.Read.All",
]

POLICY_ID = "11111111-1111-1111-1111-111111111111"
GROUP_ID = "22222222-2222-2222-2222-222222222222"
USER_ID = "33333333-3333-3333-3333-333333333333"
OID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
SELECTED = "#microsoft.graph.selectedGroupsSpendingPolicy"
ALL_USERS = "#microsoft.graph.allUsersSpendingPolicy"


class _FakeGraph:
    """The five calls a permission check may make, and no more.

    Each probe's answer is either a value to return or an exception to raise, so
    one probe can be failed without disturbing the others. ``calls`` records what
    was asked, which is how "one request per permission" is asserted rather than
    assumed.
    """

    def __init__(
        self,
        *,
        balance: Any = None,
        funding: Any = None,
        policies: Any = None,
        assigned: Any = None,
        members: Any = None,
        token: Exception | None = None,
    ) -> None:
        self.balance = balance if balance is not None else []
        self.funding = funding if funding is not None else []
        self.policies = policies if policies is not None else []
        self.assigned = assigned if assigned is not None else []
        self.members = members if members is not None else []
        self.token = token
        self.calls: list[str] = []
        self.closed = False

    # -- the probes -------------------------------------------------------
    async def acquire_token(self) -> str:
        self.calls.append("token")
        if self.token is not None:
            raise self.token
        return "t"

    async def get_tenant_credit_balance(self) -> list[dict[str, Any]]:
        self.calls.append("balance")
        return _value(self.balance)

    async def get_funding_usage(self, month: str) -> list[dict[str, Any]]:
        self.calls.append(f"funding:{month}")
        return _value(self.funding)

    async def iter_spending_policies(self):
        self.calls.append("policies")
        for row in _value(self.policies):
            yield row

    async def iter_policy_assigned_group_ids(self, policy_id: str):
        self.calls.append(f"assigned:{policy_id}")
        for row in _value(self.assigned):
            yield row

    async def iter_group_transitive_users(self, group_id: str, **_kw: Any):
        self.calls.append(f"members:{group_id}")
        for row in _value(self.members):
            yield row

    async def aclose(self) -> None:
        self.closed = True


def _value(answer: Any) -> Any:
    """Raise what the test configured, or hand back what it configured."""
    if isinstance(answer, Exception):
        raise answer
    return answer


def _configured(**extra: Any) -> AppConfig:
    """A connected tenant. Never committed: nothing here reads the database."""
    return AppConfig(
        id=1,
        tenant_id="t",
        client_id="c",
        client_secret_encrypted=encrypt("s"),
        copilot_sku_ids=[],
        **extra,
    )


def _all_granted(**extra: Any) -> _FakeGraph:
    """A tenant where every read works and there is something to read.

    ``extra`` replaces one probe's answer, which is how a single failure is
    tested without disturbing the other four.
    """
    answers: dict[str, Any] = {
        "balance": [{"billingMethod": "prepaid", "unit": "copilotCredit"}],
        "funding": [{"fundingClass": "prepaid", "unit": "copilotCredit"}],
        "policies": [{"id": POLICY_ID, "@odata.type": SELECTED}],
        "assigned": [GROUP_ID],
        "members": [USER_ID],
    }
    answers.update(extra)
    return _FakeGraph(**answers)


def _rows(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Assert the fixed order, then index by name for the assertions."""
    assert [p["name"] for p in result["permissions"]] == NAMES
    return {p["name"]: p for p in result["permissions"]}


def _use(monkeypatch: pytest.MonkeyPatch, fake: _FakeGraph) -> None:
    # Patched where `worker.permissions` looked it up, which is the name it
    # calls. Patching `worker.ingest` alone would leave the real builder bound.
    monkeypatch.setattr(perms, "build_graph_client", lambda cfg: fake)
    monkeypatch.setattr(ingest_mod, "build_graph_client", lambda cfg: fake)


# --------------------------------------------------------------------------- #
# The happy tenant
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_all_five_granted(monkeypatch):
    fake = _all_granted()
    _use(monkeypatch, fake)

    result = await check_permissions(_configured())

    rows = _rows(result)
    assert result["ok"] is True
    assert result["detail"] is None
    assert [rows[n]["state"] for n in NAMES] == ["granted"] * 5
    # Every row carries its plain-words purpose, which is what the page prints
    # beside the permission name.
    assert rows["GroupMember.Read.All"]["purpose"] == "The members of those policy groups"
    # One read per permission, in the declared order, and the group id found by
    # probe 4 is what probe 5 reads a member of.
    assert fake.calls[0] == "token"
    assert fake.calls[1] == "balance"
    assert fake.calls[2].startswith("funding:")
    assert fake.calls[3:] == ["policies", f"assigned:{POLICY_ID}", f"members:{GROUP_ID}"]
    assert fake.closed is True


@pytest.mark.asyncio
async def test_an_empty_answer_is_still_granted(monkeypatch):
    """A tenant that has bought no credits and written no policy is allowed to
    ask all the same. Reading empty as missing would send an administrator to
    re-grant permissions they already hold."""
    _use(
        monkeypatch,
        _FakeGraph(balance=[], funding=[], policies=[], members=[]),
    )

    result = await check_permissions(_configured(admin_group_id=GROUP_ID))

    rows = _rows(result)
    assert rows["CopilotCostManagement.Read.All"]["state"] == "granted"
    assert rows["CopilotCostManagement-Reports.Read.All"]["state"] == "granted"
    assert rows["CopilotCostManagement-Policy.Read.All"]["state"] == "granted"
    assert rows["GroupMember.Read.All"]["state"] == "granted"
    # No policy at all, so there is nothing to check assignment against. Not a
    # refusal, and the only one of the five that isn't granted here.
    assert rows["CopilotCostManagement-Assignment.Read.All"]["state"] == "unknown"
    assert result["ok"] is False


# --------------------------------------------------------------------------- #
# A refusal, and the four that keep going
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_a_403_on_the_balance_is_missing_and_the_others_still_report(monkeypatch):
    fake = _all_granted(
        balance=GraphError(
            "Graph 403: forbidden",
            status_code=403,
            code="Authorization_RequestDenied",
        )
    )
    _use(monkeypatch, fake)

    result = await check_permissions(_configured())

    rows = _rows(result)
    assert rows["CopilotCostManagement.Read.All"]["state"] == "missing"
    # Microsoft's own code, read off the error's field rather than the message.
    assert "Authorization_RequestDenied" in rows["CopilotCostManagement.Read.All"]["detail"]
    # One failing probe never stops another: the other four ran and answered.
    assert [rows[n]["state"] for n in NAMES[1:]] == ["granted"] * 4
    assert result["ok"] is False
    assert fake.closed is True


@pytest.mark.asyncio
async def test_a_persistent_401_is_missing_too(monkeypatch):
    """The client retries one 401 with a freshly minted token, so a 401 that
    reaches here is a wrong grant and not an expired token."""
    _use(monkeypatch, _all_granted(funding=GraphError("Graph 401", status_code=401)))

    rows = _rows(await check_permissions(_configured()))

    assert rows["CopilotCostManagement-Reports.Read.All"]["state"] == "missing"


@pytest.mark.asyncio
async def test_a_500_is_unknown_not_missing(monkeypatch):
    """A broken upstream is this check failing, not the permission failing, and
    the detail has to say so rather than pointing at the Entra portal."""
    _use(monkeypatch, _all_granted(balance=GraphError("Graph 500", status_code=500)))

    row = _rows(await check_permissions(_configured()))["CopilotCostManagement.Read.All"]

    assert row["state"] == "unknown"
    assert "reaching Microsoft" in row["detail"]


# --------------------------------------------------------------------------- #
# The two 404s that mean "allowed, but nothing there"
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_usage_data_unavailable_on_funding_is_granted(monkeypatch):
    """Early in a month Microsoft often has no funding data yet. It answered;
    the read was permitted (docs/sources/copilot-credits.md → Rule 5)."""
    _use(
        monkeypatch,
        _all_granted(
            funding=GraphError("Graph 404", status_code=404, inner_code=NO_USAGE_DATA)
        ),
    )

    result = await check_permissions(_configured())

    row = _rows(result)["CopilotCostManagement-Reports.Read.All"]
    assert row["state"] == "granted"
    assert row["detail"] and "no funding data" in row["detail"]
    # Granted on every count, so the whole check passes.
    assert result["ok"] is True


@pytest.mark.asyncio
async def test_spending_policy_not_found_on_assigned_groups_is_granted(monkeypatch):
    """``assignedGroups`` answers 404 ``spendingPolicyNotFound`` for a policy
    with no assigned groups. Reading that as missing would be wrong twice over:
    the permission is there, and so is the policy."""
    _use(
        monkeypatch,
        _all_granted(
            assigned=GraphError(
                "Graph 404", status_code=404, inner_code="spendingPolicyNotFound"
            ),
            # No group id came back, so probe 5 falls back to a configured one.
        ),
    )

    result = await check_permissions(_configured(org_view_group_id=GROUP_ID))

    rows = _rows(result)
    assert rows["CopilotCostManagement-Assignment.Read.All"]["state"] == "granted"
    assert "no assigned groups" in rows["CopilotCostManagement-Assignment.Read.All"]["detail"]
    # And the member read still happened, against the configured access group.
    assert rows["GroupMember.Read.All"]["state"] == "granted"
    assert result["ok"] is True


# --------------------------------------------------------------------------- #
# Nothing in the tenant to check against
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_no_selected_groups_policy_is_unknown_and_says_why(monkeypatch):
    """An all-users-only tenant has no assigned groups anywhere, so this
    permission cannot be exercised. Unknown, with the reason in words."""
    fake = _all_granted(policies=[{"id": POLICY_ID, "@odata.type": ALL_USERS}])
    _use(monkeypatch, fake)

    result = await check_permissions(_configured(admin_group_id=GROUP_ID))

    rows = _rows(result)
    assert rows["CopilotCostManagement-Policy.Read.All"]["state"] == "granted"
    row = rows["CopilotCostManagement-Assignment.Read.All"]
    assert row["state"] == "unknown"
    assert row["detail"] == (
        "There is no selected-groups spending policy in this tenant to check "
        "this against."
    )
    # Never asked, rather than asked with a policy that has no groups.
    assert not any(c.startswith("assigned:") for c in fake.calls)
    assert result["ok"] is False


@pytest.mark.asyncio
async def test_a_group_name_saved_by_an_older_version_is_passed_over(monkeypatch):
    """Only an object ID can be read, so the next group that has one is used."""
    fake = _all_granted(assigned=[])
    _use(monkeypatch, fake)

    result = await check_permissions(
        _configured(
            **{f: "Copilot reporting" for f in perms._CONFIG_GROUP_FIELDS[:-1]},
            **{perms._CONFIG_GROUP_FIELDS[-1]: GROUP_ID},
        )
    )

    assert f"members:{GROUP_ID}" in fake.calls
    assert not any("Copilot reporting" in call for call in fake.calls)
    assert _rows(result)["GroupMember.Read.All"]["state"] == "granted"


@pytest.mark.asyncio
async def test_no_group_anywhere_leaves_group_member_unknown(monkeypatch):
    """No policy group and no access group configured: there is no group in this
    tenant to read a member of, and the row says what to do about it."""
    fake = _all_granted(policies=[], assigned=[])
    _use(monkeypatch, fake)

    result = await check_permissions(_configured())

    rows = _rows(result)
    row = rows["GroupMember.Read.All"]
    assert row["state"] == "unknown"
    assert row["detail"] == (
        "No group is configured to check this against — set an access group in "
        "Settings, or add a selected-groups spending policy."
    )
    assert not any(c.startswith("members:") for c in fake.calls)
    assert result["ok"] is False


# --------------------------------------------------------------------------- #
# The check that could not start
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_no_token_is_five_unknown_rows_and_a_reason(monkeypatch):
    """Nothing can be concluded about any permission without a token, and
    reporting them as missing would be an invention. All five unknown, and the
    result carries the reason."""
    fake = _all_granted(token=GraphError("invalid_client"))
    _use(monkeypatch, fake)

    result = await check_permissions(_configured())

    rows = _rows(result)
    assert result["ok"] is False
    assert result["detail"] and "couldn't sign in" in result["detail"]
    assert [rows[n]["state"] for n in NAMES] == ["unknown"] * 5
    assert all(rows[n]["detail"] for n in NAMES)
    # Not one probe was attempted, and the client was closed anyway.
    assert fake.calls == ["token"]
    assert fake.closed is True


@pytest.mark.asyncio
async def test_graph_not_configured_still_names_all_five():
    """A tenant id saved with no secret: the real ``build_graph_client`` raises,
    and the five rows still come back by name — a permission the page never
    names is one nobody is told about."""
    result = await check_permissions(AppConfig(id=1, tenant_id="t", copilot_sku_ids=[]))

    rows = _rows(result)
    assert result["ok"] is False
    assert result["detail"] and "isn't connected" in result["detail"]
    assert [rows[n]["state"] for n in NAMES] == ["unknown"] * 5


# --------------------------------------------------------------------------- #
# The route, which is the only way the page can reach any of this
# --------------------------------------------------------------------------- #
@pytest_asyncio.fixture
async def client():
    from api.main import app

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def _admin_headers(client: httpx.AsyncClient) -> dict[str, str]:
    async with SessionLocal() as s:
        s.add(AppUser(username="admin", password_hash=hash_password("pw"), role="admin"))
        await s.commit()
    login = await client.post("/auth/login", json={"username": "admin", "password": "pw"})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@pytest.mark.asyncio
async def test_a_non_admin_is_refused(client):
    """Mounted on the admin router, so the router's dependency does the
    refusing. Which permissions an app holds is administrator's business."""
    token = create_access_token(
        "ada@strantheavy.example",
        "viewer",
        oid=OID,
        upn="ada@strantheavy.example",
    )
    r = await client.post(
        "/admin/test-permissions", headers={"Authorization": f"Bearer {token}"}
    )

    assert r.status_code == 403


@pytest.mark.asyncio
async def test_an_unconfigured_tenant_still_gets_five_named_rows_over_http(client):
    """A fresh install has no configuration row at all, and that is exactly when
    an administrator opens this card. All five still come back by name."""
    headers = await _admin_headers(client)

    r = await client.post("/admin/test-permissions", headers=headers)

    assert r.status_code == 200, r.text
    body = r.json()
    assert [row["name"] for row in body["permissions"]] == NAMES
    assert [row["state"] for row in body["permissions"]] == ["unknown"] * 5
    assert body["ok"] is False
    assert "isn't connected" in body["detail"]


@pytest.mark.asyncio
async def test_a_granted_tenant_reports_five_granted_over_http(client, monkeypatch):
    """End to end through the real route and the real response model, so the
    five states reach the page as the page reads them."""
    _use(monkeypatch, _all_granted())
    async with SessionLocal() as s:
        s.add(_configured())
        await s.commit()
    headers = await _admin_headers(client)

    r = await client.post("/admin/test-permissions", headers=headers)

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert [row["name"] for row in body["permissions"]] == NAMES
    assert [row["state"] for row in body["permissions"]] == ["granted"] * 5
    # The purpose travels with the row, which is the words beside each name.
    assert body["permissions"][0]["purpose"] == "The tenant credit balance"
