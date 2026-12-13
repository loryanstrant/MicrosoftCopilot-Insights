"""Where the Graph client sends its requests, and when it refuses to sign in.

The scale test points the product at a simulated Microsoft through
configuration only (``docs/scale-test.md``), so these tests pin both halves of
that: every outbound address comes from settings, and a real tenant token is
never acquired for an address that is not Microsoft's.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from typing import Any

import httpx
import pytest

from shared.config import Settings
from worker import graph as graph_mod
from worker.graph import (
    _MAX_RETRIES,
    _MAX_RETRY_AFTER_SECONDS,
    GraphAuth,
    GraphAuthError,
    GraphClient,
    GraphError,
    _ref_id,
)

_SIM = "http://graph-sim.test/v1.0"
_SIM_BETA = "http://graph-sim.test/beta"
_SIM_ARM = "http://arm-sim.test"


class _StubAuth:
    """Stands in for :class:`GraphAuth` without contacting anything.

    ``is_static`` says what :class:`GraphClient` needs to know: this hands out a
    fixed string, so there is no real tenant token to misdirect. Without it the
    client refuses to be pointed anywhere but Microsoft.
    """

    is_static = True

    async def token(self, scopes: list[str] | None = None, *, force: bool = False) -> str:
        return "stub-token"


async def _addresses(client: GraphClient) -> list[str]:
    """Every URL the client would call, with the network replaced by a recorder."""
    seen: list[str] = []

    async def record(url: str, **_kw: Any) -> dict[str, Any]:
        seen.append(url)
        # Enough of an answer for each caller to carry on: an audit query id and
        # a status. Nothing here is about the payloads, only the addresses.
        return {"id": "q1", "status": "succeeded", "value": []}

    client._request = record  # type: ignore[method-assign]
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    async for _ in client.iter_enterprise_interactions("user-1", now, now):
        pass
    await client.create_audit_query(now, now, display_name="x")
    await client.get_audit_query_status("q1")
    async for _ in client.iter_audit_records("q1"):
        pass
    await client.can_read_audit()
    await client.get_subscribed_skus()
    async for _ in client.iter_licensed_users(["sku-1"]):
        pass
    async for _ in client.iter_directory_users():
        pass
    await client.get_group("g1")
    await client.find_groups_by_display_name("Group")
    await client.count_group_members("g1")
    await client.get_manager_id("user-1")
    await client.get_tenant_credit_balance()
    async for _ in client.iter_service_usage(now.date()):
        pass
    async for _ in client.iter_user_usage(now.date()):
        pass
    async for _ in client.iter_group_usage(now.date()):
        pass
    await client.get_funding_usage("2026-01")
    await client.get_user_usage_detail("user-1", now, now)
    async for _ in client.iter_user_detail_services("user-1", now, now):
        pass
    async for _ in client.iter_user_detail_sessions("user-1", now, now):
        pass
    await client.query_daily_costs("sub-1", now, now)
    async for _ in client.iter_spending_policies():
        pass
    async for _ in client.iter_policy_service_settings("policy-1"):
        pass
    await client.get_policy_email_thresholds("policy-1")
    async for _ in client.iter_policy_threshold_recipients("policy-1"):
        pass
    async for _ in client.iter_policy_assigned_group_ids("policy-1"):
        pass
    async for _ in client.iter_group_transitive_users("group-1"):
        pass
    await client.get_group_member_delta("group-1")
    await client.aclose()
    return seen


async def test_every_address_is_microsofts_by_default() -> None:
    client = GraphClient(_StubAuth())  # type: ignore[arg-type]
    seen = await _addresses(client)
    assert seen, "no endpoint was exercised"
    for url in seen:
        assert url.startswith(
            ("https://graph.microsoft.com/", "https://management.azure.com/")
        ), url


async def test_redirecting_the_endpoints_moves_every_address() -> None:
    client = GraphClient(
        _StubAuth(),  # type: ignore[arg-type]
        graph_base=_SIM,
        graph_beta=_SIM_BETA,
        arm_base=_SIM_ARM,
    )
    seen = await _addresses(client)
    for url in seen:
        assert url.startswith(("http://graph-sim.test/", "http://arm-sim.test/")), url
    # Both Graph versions and the cost host are reached, so none of the three
    # settings is quietly unused.
    assert any(u.startswith(_SIM + "/") for u in seen)
    assert any(u.startswith(_SIM_BETA + "/") for u in seen)
    assert any(u.startswith(_SIM_ARM + "/") for u in seen)


async def test_a_trailing_slash_does_not_double_up() -> None:
    client = GraphClient(_StubAuth(), graph_base=_SIM + "/")  # type: ignore[arg-type]
    assert "//subscribedSkus" not in (await _addresses(client))[0]


# --- what comes back ------------------------------------------------------
@pytest.mark.parametrize("payload", [{}, {"value": [], "@odata.nextLink": _SIM + "/users"}])
async def test_incomplete_assignment_page_is_not_an_empty_snapshot(payload):
    client = GraphClient(_StubAuth(), graph_base=_SIM)

    async def page(*args, **kwargs):
        return payload

    client._request = page
    try:
        with pytest.raises(GraphError):
            _ = [u async for u in client.iter_licensed_users(["sku-1"])]
    finally:
        await client.aclose()


async def test_a_redirect_is_refused_instead_of_read_as_an_empty_answer() -> None:
    """The failure this guards against is a silent one.

    ``follow_redirects=False`` stops httpx chasing a redirect, but it still
    *returns* it — and a 3xx with no body, read as a successful empty payload,
    is indistinguishable from a day on which nobody spent a credit. So the 3xx
    is refused in its own right.
    """
    client = GraphClient(_StubAuth())  # type: ignore[arg-type]

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302, headers={"Location": "https://elsewhere.test/blob?sig=signed-url"}
        )

    await client._client.aclose()
    client._client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=False
    )
    with pytest.raises(GraphError) as caught:
        await client._request("https://graph.microsoft.com/v1.0/me")
    assert caught.value.status_code == 302
    # The destination stays out of the message: a redirect target can be a
    # signed URL, and that belongs in no log.
    message = str(caught.value)
    assert "elsewhere.test" not in message and "signed-url" not in message
    await client.aclose()


def test_retry_after_is_honoured_as_seconds_and_as_a_date() -> None:
    """Both forms the header takes. The credits API sends seconds; the spec
    requires the date form too, and an untested branch is a guess."""
    seconds = httpx.Response(429, headers={"Retry-After": "22"})
    assert GraphClient._retry_delay(seconds, 0) == 22.0

    soon = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=30), usegmt=True)
    assert 20.0 <= GraphClient._retry_delay(httpx.Response(429, headers={"Retry-After": soon}), 0) <= 31.0

    # Clamped: the provider sets the header, but not an unbounded nap.
    far = format_datetime(datetime.now(timezone.utc) + timedelta(hours=2), usegmt=True)
    assert GraphClient._retry_delay(
        httpx.Response(429, headers={"Retry-After": far}), 0
    ) == _MAX_RETRY_AFTER_SECONDS

    # A moment already past is not "retry immediately": the ordinary backoff
    # takes over, so a clock skew cannot turn into a hot loop.
    past = format_datetime(datetime.now(timezone.utc) - timedelta(seconds=10), usegmt=True)
    assert GraphClient._retry_delay(httpx.Response(429, headers={"Retry-After": past}), 0) > 0.0


# --- signing in -----------------------------------------------------------
def test_a_static_token_is_handed_out_without_contacting_entra() -> None:
    auth = GraphAuth(
        "tenant",
        "client",
        "secret",
        static_token="fake-bearer",
        endpoints_redirected=True,
    )
    assert auth._app is None


async def test_the_static_token_is_what_requests_carry() -> None:
    auth = GraphAuth(
        "tenant", "client", "secret", static_token="fake-bearer", endpoints_redirected=True
    )
    assert await auth.token() == "fake-bearer"


def test_a_redirected_endpoint_without_a_static_token_is_refused() -> None:
    # The point of the whole design: a real tenant's token must never be sent to
    # a simulator because someone set one variable and not the other.
    with pytest.raises(GraphAuthError, match="GRAPH_STATIC_TOKEN"):
        GraphAuth(
            "tenant", "client", "secret", static_token="", endpoints_redirected=True
        )


def test_a_static_token_pointed_at_real_microsoft_is_refused() -> None:
    with pytest.raises(GraphAuthError, match="simulated Graph"):
        GraphAuth(
            "tenant",
            "client",
            "secret",
            static_token="fake-bearer",
            endpoints_redirected=False,
        )


def test_a_client_pointed_elsewhere_with_a_real_sign_in_is_refused() -> None:
    """The fourth state, which the two refusals above cannot see.

    ``GraphAuth`` judges the *process* configuration; the addresses can also be
    handed to one client directly. With settings untouched, that auth would
    return a genuine tenant token — so the client itself has to refuse the
    destination.

    A real ``GraphAuth`` cannot be built here: MSAL fetches the tenant's OpenID
    configuration inside its own constructor, so building one with a made-up
    tenant contacts Entra and fails. ``is_static`` is the whole of what the
    client reads, so a stand-in that answers ``False`` tests the same contract.
    """

    class _RealTokenAuth:
        is_static = False

        async def token(self, scopes: list[str] | None = None) -> str:  # pragma: no cover
            raise AssertionError("a real token must never be asked for here")

    with pytest.raises(GraphAuthError, match="pointed away from Microsoft"):
        GraphClient(_RealTokenAuth(), graph_base=_SIM)  # type: ignore[arg-type]


def test_a_sign_in_that_does_not_declare_itself_cannot_be_redirected() -> None:
    """Fail closed: no ``is_static`` is read as "this might be a real token"."""

    class _Undeclared:
        async def token(self, scopes: list[str] | None = None) -> str:
            return "who-knows"

    with pytest.raises(GraphAuthError, match="pointed away from Microsoft"):
        GraphClient(_Undeclared(), graph_beta=_SIM_BETA)  # type: ignore[arg-type]


# --- the settings themselves ---------------------------------------------
def _settings(**overrides: str) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_nothing_reads_as_redirected_by_default() -> None:
    assert _settings().endpoints_redirected is False


@pytest.mark.parametrize(
    "variable", ["GRAPH_BASE_URL", "GRAPH_BETA_URL", "ARM_BASE_URL"]
)
def test_any_one_of_the_three_counts_as_redirected(variable: str) -> None:
    assert _settings(**{variable: "http://graph-sim.test"}).endpoints_redirected is True


@pytest.mark.parametrize(
    "overrides",
    [
        {"GRAPH_BASE_URL": _SIM, "GRAPH_STATIC_TOKEN": "fake-bearer"},
        {"GRAPH_BETA_URL": _SIM_BETA, "GRAPH_STATIC_TOKEN": "fake-bearer"},
        {"ARM_BASE_URL": _SIM_ARM, "GRAPH_STATIC_TOKEN": "fake-bearer"},
        {"GRAPH_STATIC_TOKEN": "fake-bearer"},
    ],
)
def test_production_refuses_to_start_against_a_simulated_microsoft(
    overrides: dict[str, str],
) -> None:
    from cryptography.fernet import Fernet

    with pytest.raises(ValueError, match="scale test"):
        _settings(
            APP_ENV="production",
            SECRET_KEY="x" * 64,
            FERNET_KEY=Fernet.generate_key().decode(),
            **overrides,
        )


async def test_a_stored_group_delta_link_elsewhere_is_never_called() -> None:
    """A link out of the database is checked before a tenant token goes to it.

    The link is a URL this product wrote into its own table however long ago.
    One that no longer points at Graph is refused, and the refusal comes back as
    no rows and no link — which the caller reads as "read the whole membership",
    never as "nothing changed".
    """
    client = GraphClient(_StubAuth())  # type: ignore[arg-type]
    seen: list[str] = []

    async def record(url: str, **_kw: Any) -> dict[str, Any]:
        seen.append(url)
        return {}

    client._request = record  # type: ignore[method-assign]
    rows, link = await client.get_group_member_delta(
        "group-1", delta_link="https://example.test/groups/delta?$deltatoken=x"
    )
    await client.aclose()
    assert seen == []
    assert rows == []
    assert link is None


def test_a_reference_url_gives_up_its_object_id() -> None:
    """The ``$ref`` form of a collection answers with a URL and nothing else."""
    gid = "11111111-2222-3333-4444-555555555555"
    assert _ref_id(f"https://graph.microsoft.com/v1.0/directoryObjects/{gid}") == gid
    # A type cast sits after the id on a directory reference, and is not the id.
    assert (
        _ref_id(
            f"https://graph.microsoft.com/v1.0/directoryObjects/{gid}"
            "/Microsoft.DirectoryServices.Group"
        )
        == gid
    )
    # A URL carrying no id answers with nothing rather than a guess.
    assert (
        _ref_id(
            "https://graph.microsoft.com/v1.0/directoryObjects"
            "/Microsoft.DirectoryServices.Group"
        )
        is None
    )
    assert _ref_id(None) is None
    assert _ref_id("") is None


# --- a connection that drops ----------------------------------------------
def _drops_then(responses: list[Exception | httpx.Response]):
    """A transport that hands back ``responses`` in order, raising the exceptions."""
    attempts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(request.method)
        item = responses[min(len(attempts) - 1, len(responses) - 1)]
        if isinstance(item, Exception):
            raise item
        return item

    return handler, attempts


async def _client_over(handler, monkeypatch) -> GraphClient:
    """A client whose network is ``handler`` and whose backoff does not wait."""
    client = GraphClient(_StubAuth())  # type: ignore[arg-type]
    await client._client.aclose()
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def _instant(_seconds: float) -> None:
        return None

    monkeypatch.setattr(graph_mod.asyncio, "sleep", _instant)
    return client


async def test_a_dropped_read_is_asked_again(monkeypatch) -> None:
    """The failure that used to take a whole run with it (issue #102).

    A keep-alive connection closed by the far end is ordinary traffic, not a
    fault — and it used to arrive here as a raw ``httpx.ReadError``, straight
    past every collector's ``except GraphError``, aborting a 30-day backfill
    four hours in. The answer was lost; the question can be asked again.
    """
    handler, attempts = _drops_then(
        [httpx.ReadError("closed while reading"), httpx.Response(200, json={"value": []})]
    )
    client = await _client_over(handler, monkeypatch)
    assert await client._request("https://graph.microsoft.com/v1.0/me") == {"value": []}
    assert attempts == ["GET", "GET"]
    await client.aclose()


async def test_a_post_that_may_have_arrived_is_not_sent_twice(monkeypatch) -> None:
    """Retrying is not free for a write.

    This client creates Purview audit searches and Cost Management queries with
    ``POST``. A read whose answer was lost can be asked again; a ``POST`` whose
    answer was lost may already have created a job on Microsoft's side, and
    asking again would create a second one. So it is reported, not repeated.
    """
    handler, attempts = _drops_then([httpx.ReadError("closed while reading")])
    client = await _client_over(handler, monkeypatch)
    with pytest.raises(GraphError, match="connection failed"):
        await client._request(
            "https://graph.microsoft.com/v1.0/security/auditLog/queries",
            method="POST",
            json_body={"displayName": "x"},
        )
    assert attempts == ["POST"]
    await client.aclose()


async def test_a_connection_that_never_came_up_is_retried_even_for_a_post(
    monkeypatch,
) -> None:
    """Nothing was sent, so nothing can have happened twice."""
    handler, attempts = _drops_then(
        [
            httpx.ConnectError("no route to host"),
            httpx.Response(200, json={"id": "q1"}),
        ]
    )
    client = await _client_over(handler, monkeypatch)
    out = await client._request(
        "https://graph.microsoft.com/v1.0/security/auditLog/queries",
        method="POST",
        json_body={"displayName": "x"},
    )
    assert out == {"id": "q1"}
    assert attempts == ["POST", "POST"]
    await client.aclose()


async def test_a_connection_that_keeps_dropping_ends_as_a_graph_error(
    monkeypatch,
) -> None:
    """What is left over has to be the error every collector already handles.

    A raw httpx error is exactly what nothing catches. Converted, a dead
    endpoint costs the one person or the one report it was reading, which is
    what makes a "partly done" run possible at all.
    """
    handler, attempts = _drops_then([httpx.ReadError("closed while reading")])
    client = await _client_over(handler, monkeypatch)
    with pytest.raises(GraphError) as caught:
        await client._request("https://graph.microsoft.com/v1.0/me")
    assert len(attempts) == _MAX_RETRIES + 1
    assert "ReadError" in str(caught.value)
    await client.aclose()
