"""Async Microsoft Graph client (app-only / client credentials).

Handles token acquisition via MSAL, ``@odata.nextLink`` paging, and Graph
throttling (honours ``429`` / ``Retry-After`` with exponential backoff). All
Graph field names stay Graph-native here; translation to the project's
Conversation/Message vocabulary happens in :mod:`worker.transforms`.

The transport rules are the ones ``docs/sources/copilot-credits.md`` → *Rule 7*
requires of anything reading a Microsoft API with a tenant's token, and they
apply to every endpoint here rather than to the credits ones alone: redirects
are refused outright, a continuation link is followed unchanged and only when it
stays on the same host and path, paging is bounded, ``Retry-After`` is honoured
in both the forms it takes, and a ``401`` is retried exactly once with a freshly
minted token.
"""
from __future__ import annotations

import asyncio
import logging
import random
import re
import urllib.parse
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
import msal

from shared.config import all_addresses_are_microsoft, settings
from shared.diagnostics import machine_code

logger = logging.getLogger("worker.graph")

# Where Microsoft's APIs live is a setting, not a constant in this file:
# `shared.config` holds the three addresses and their real defaults, and each
# client reads them in __init__. That is what lets the scale test point the
# product at a simulated Graph "through configuration only: no code paths change
# for the test" (docs/scale-test.md). Production refuses to start redirected.
_DEFAULT_SCOPE = ["https://graph.microsoft.com/.default"]
_ARM_SCOPE = ["https://management.azure.com/.default"]
COST_API_VERSION = "2024-08-01"
_MAX_RETRIES = 6
_MAX_BACKOFF_SECONDS = 60.0
#: Longest wait this client will take from a ``Retry-After`` header. Microsoft's
#: own values have been small (22 seconds, measured), but the header is the
#: provider's to set and an unclamped one would park a collection for as long as
#: it liked.
_MAX_RETRY_AFTER_SECONDS = 300.0
#: Paging is bounded. ``@odata.nextLink`` is a server-supplied URL, and a loop in
#: it — or a filter matching far more than the caller expected — would otherwise
#: page until something killed the process. Generous, because it exists to stop a
#: runaway and not to limit a legitimate read; a caller with a tighter idea of
#: how much it should be fetching passes its own ``max_pages``.
_MAX_PAGES = 1000
#: The credits reports get a much tighter bound than the directory endpoints.
#: One completed day of per-person usage is one row per person who spent a
#: credit, 100 to a page, and these pages cost about half a second each — so a
#: walk that reaches twenty pages has already read two thousand people and
#: anything beyond it is far more likely to be a loop than a tenant.
_CREDITS_MAX_PAGES = 20
#: ``usageDataUnavailable`` on a ``404`` is Microsoft saying the source reported
#: no usage for that selector. It is **not** a zero and not a missing endpoint
#: (``docs/sources/copilot-credits.md`` → *Rule 5*).
NO_USAGE_DATA = "usageDataUnavailable"
#: A spending-policy group's member walk. 999 is the largest page Graph serves
#: for a directory collection, and fifty pages is about fifty thousand people in
#: one group — far more than a spending policy is plausibly pointed at, and
#: tight enough that a server-side loop stops rather than paging all day. A walk
#: that comes back with exactly ``MEMBER_WALK_BOUND`` ids may have been cut
#: short, so the collector does not call it complete.
_MEMBERS_MAX_PAGES = 50
MEMBER_PAGE_SIZE = 999
MEMBER_WALK_BOUND = MEMBER_PAGE_SIZE * _MEMBERS_MAX_PAGES


class GraphError(RuntimeError):
    """Raised when Graph returns an unrecoverable error."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        inner_code: str | None = None,
    ) -> None:
        super().__init__(message)
        # The HTTP status, where there was one. A caller that has to tell "no
        # such group" from "not allowed to read groups" needs it, and digging it
        # back out of the message text is not a contract.
        self.status_code = status_code
        # Microsoft's own two codes, lifted off the error body. The same status
        # carries opposite meanings on these APIs — a credits ``404`` with
        # ``usageDataUnavailable`` means "the source reported no usage", which is
        # not the same claim as zero and not the same as a missing endpoint
        # (``docs/sources/copilot-credits.md`` → *Rule 5*). A caller deciding
        # between those must not be grepping a message string to do it.
        self.code = code
        self.inner_code = inner_code


class GraphAuthError(GraphError):
    """Raised when a client-credentials token cannot be acquired."""


class GraphAuth:
    """Acquires app-only Graph tokens using MSAL (with MSAL's token cache).

    One exception, for the scale test only: when the Microsoft endpoints have
    been redirected at a simulated Graph, a fixed string from
    ``GRAPH_STATIC_TOKEN`` is handed out and Entra is never contacted. The
    safety property runs the other way round and is the reason this exists —
    **a real tenant token is never acquired while the endpoints are
    redirected**, so a live credential cannot be sent to a simulator by a
    half-finished configuration.
    """

    def __init__(
        self,
        tenant_id: str,
        client_id: str,
        client_secret: str,
        *,
        static_token: str | None = None,
        endpoints_redirected: bool | None = None,
    ) -> None:
        self._static_token = (
            settings.graph_static_token if static_token is None else static_token
        ).strip()
        redirected = (
            settings.endpoints_redirected
            if endpoints_redirected is None
            else endpoints_redirected
        )
        # The two settings only make sense together, and either one alone is a
        # mistake worth stopping for: redirected with no static token would ask
        # Entra for a real tenant token and post it to whatever is on the other
        # end, and a static token pointed at Microsoft is a fake bearer sent to
        # the real Graph.
        if redirected and not self._static_token:
            raise GraphAuthError(
                "Microsoft endpoints are redirected but GRAPH_STATIC_TOKEN is "
                "empty. Refusing to acquire a real tenant token for an address "
                "that is not Microsoft's."
            )
        if self._static_token and not redirected:
            raise GraphAuthError(
                "GRAPH_STATIC_TOKEN is set while the endpoints still point at "
                "Microsoft. That token exists for the scale test's simulated "
                "Graph only."
            )
        if self._static_token:
            logger.warning(
                "Using GRAPH_STATIC_TOKEN against a simulated Graph. No real "
                "tenant is being read and Entra is not contacted."
            )
            self._app: msal.ConfidentialClientApplication | None = None
            return
        self._app = msal.ConfidentialClientApplication(
            client_id,
            authority=f"https://login.microsoftonline.com/{tenant_id}",
            client_credential=client_secret,
        )

    @property
    def is_static(self) -> bool:
        """True when this hands out the fixed test string, never a real token.

        :class:`GraphClient` asks, because it is the half of the pair that knows
        where the request is going.
        """
        return self._app is None

    async def token(
        self, scopes: list[str] | None = None, *, force: bool = False
    ) -> str:
        """Return a valid access token (cached by MSAL between calls).

        ``force`` empties MSAL's cache for this app first, so what comes back is
        newly minted. That is what one ``401`` earns and no more: a token that
        expired between two calls is ordinary and worth a second try, while a
        second ``401`` means the grant itself is wrong, which retrying cannot
        fix and must not hammer.
        """
        if self._app is None:
            return self._static_token
        if force:
            await asyncio.to_thread(self._app.remove_tokens_for_client)
        result = await asyncio.to_thread(
            self._app.acquire_token_for_client, scopes=scopes or _DEFAULT_SCOPE
        )
        token = result.get("access_token")
        if not token:
            raise GraphAuthError(
                result.get("error_description")
                or result.get("error")
                or "token acquisition failed"
            )
        return token


#: Transport failures where the request provably never reached Microsoft: no
#: connection was established, or none could be taken from the pool. Safe to
#: repeat whatever the method was, because nothing was sent.
_NEVER_SENT = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
    httpx.ProxyError,
)


def _safe_to_retry(method: str, exc: httpx.TransportError) -> bool:
    """Whether asking again risks doing the same thing twice.

    A read that failed can always be asked again — the answer was lost, not the
    question. A write whose response went missing is different: this client
    creates Purview audit searches and Cost Management queries with ``POST``,
    and a duplicate of one of those is a second job on Microsoft's side, not a
    duplicate row an upsert collapses. So a ``POST`` is retried only when the
    connection never came up at all.
    """
    if isinstance(exc, _NEVER_SENT):
        return True
    return method.upper() in {"GET", "HEAD"}


class GraphClient:
    """Thin async wrapper over the Graph endpoints this project needs."""

    def __init__(
        self,
        auth: GraphAuth,
        *,
        concurrency: int = 15,
        min_interval: float = 0.0,
        timeout: float = 60.0,
        graph_base: str | None = None,
        graph_beta: str | None = None,
        arm_base: str | None = None,
    ) -> None:
        self._auth = auth
        # Redirects are refused, explicitly, in two halves: this stops httpx
        # chasing one (a bearer token must never be replayed to wherever a
        # response points, and a safety property that holds only because of a
        # library's default is one upgrade away from not holding), and
        # ``_request`` raises on the 3xx it gets back. Both halves are needed:
        # with this flag alone httpx *returns* the redirect, and a body-less 3xx
        # read as an empty success would look exactly like a day on which
        # nothing was spent.
        self._client = httpx.AsyncClient(timeout=timeout, follow_redirects=False)
        self._sem = asyncio.Semaphore(concurrency)
        # Rate, as opposed to concurrency. Some endpoints throttle on requests
        # per second however few are in flight: the credits API answered 99 of
        # 150 requests with a 429 under ten concurrent workers
        # (``docs/sources/copilot-credits.md``), and its collector therefore
        # pairs ``concurrency=1`` with an interval. Zero means no pacing, which
        # is every other caller.
        self._min_interval = max(0.0, min_interval)
        self._pace_lock = asyncio.Lock()
        self._next_allowed = 0.0
        # Microsoft's addresses unless configuration says otherwise. Held per
        # client so a test can redirect one client without touching the process.
        self._graph_base = (graph_base or settings.graph_base_url).rstrip("/")
        self._graph_beta = (graph_beta or settings.graph_beta_url).rstrip("/")
        self._arm_base = (arm_base or settings.arm_base_url).rstrip("/")
        # The refusals in GraphAuth are about the *process* configuration. This
        # one is about this client: the addresses can also be passed straight in,
        # which would otherwise let a client built from a real Entra sign-in post
        # that tenant's token to anywhere at all. The pair is checked here
        # because this is the half that knows the destination.
        if not all_addresses_are_microsoft(
            self._graph_base, self._graph_beta, self._arm_base
        ) and not getattr(auth, "is_static", False):
            raise GraphAuthError(
                "This Graph client is pointed away from Microsoft while its "
                "sign-in would return a real tenant token. Refusing to send a "
                "live credential to an address that is not Microsoft's."
            )

    async def __aenter__(self) -> "GraphClient":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def acquire_token(self) -> str:
        """Acquire an app-only token (used by connection tests)."""
        return await self._auth.token()

    # -- low-level -------------------------------------------------------
    async def _pace(self) -> None:
        """Hold the next request back until the configured interval has passed.

        Serialised on a lock so the gap is between *requests* and not between
        each task's own two requests — one waiter being released sets the next
        waiter's turn, so N callers at a 0.5s interval make two requests a
        second between them rather than two each.
        """
        if not self._min_interval:
            return
        async with self._pace_lock:
            loop = asyncio.get_running_loop()
            wait = self._next_allowed - loop.time()
            if wait > 0:
                await asyncio.sleep(wait)
            self._next_allowed = max(loop.time(), self._next_allowed) + self._min_interval

    async def _request(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        method: str = "GET",
        json_body: dict[str, Any] | None = None,
        arm: bool = False,
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Call ``url`` with retry on 429/5xx/dropped connections.

        ``Retry-After`` is honoured where the provider sends one.

        ``arm`` uses an Azure Resource Manager token (Cost Management) instead
        of a Graph one — same app registration, different audience.
        ``extra_headers`` adds to the auth headers, for the few endpoints that
        need one (Graph's advanced queries want ``ConsistencyLevel``)."""
        refreshed = False
        force_token = False
        for attempt in range(_MAX_RETRIES + 1):
            token = await self._auth.token(
                _ARM_SCOPE if arm else None, force=force_token
            )
            force_token = False
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            if extra_headers:
                headers.update(extra_headers)
            await self._pace()
            try:
                async with self._sem:
                    resp = await self._client.request(
                        method, url, params=params, json=json_body, headers=headers
                    )
            except httpx.TransportError as exc:
                # A socket that died is not an answer, and it used to be the one
                # failure this method did not handle at all: it escaped as a raw
                # httpx error, straight past every ``except GraphError`` in every
                # collector, and took the whole run with it. One dropped
                # keep-alive connection out of about 143,000 requests destroyed a
                # 30-day backfill that way, four hours in (issue #102).
                #
                # Connections sitting idle in a pool get closed by the far end as
                # a matter of routine, so this is ordinary traffic rather than a
                # fault, and it is retried on the same curve as a 5xx. What is
                # left is reported as a ``GraphError`` like every other refusal,
                # so the collectors that already handle one keep working.
                if attempt >= _MAX_RETRIES or not _safe_to_retry(method, exc):
                    # The class name, never httpx's own message. A transport
                    # error carries no Copilot payload, so the risk here is low
                    # — but this text is persisted alongside every other
                    # recorded failure, and one rule for all of them is cheaper
                    # than a judgement at each site
                    # (``docs/specs/prompts-only-retention.md``). The type is
                    # what distinguishes the failures anyway.
                    raise GraphError(
                        f"Graph connection failed ({type(exc).__name__})"
                    ) from exc
                delay = min(2.0**attempt, _MAX_BACKOFF_SECONDS) + random.random()
                logger.warning(
                    "Graph connection failed (%s, attempt %d); retrying in %.1fs",
                    type(exc).__name__,
                    attempt + 1,
                    delay,
                )
                await asyncio.sleep(delay)
                continue

            if resp.status_code == 401 and not refreshed:
                # Once, with a freshly minted token. A token that expired
                # between two calls is ordinary; a second 401 is a wrong grant,
                # which is reported rather than retried.
                refreshed = True
                force_token = True
                logger.warning("Graph 401; retrying once with a fresh token")
                continue

            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt >= _MAX_RETRIES:
                    resp.raise_for_status()
                delay = self._retry_delay(resp, attempt)
                logger.warning(
                    "Graph %s throttled/errored (attempt %d); retrying in %.1fs",
                    resp.status_code,
                    attempt + 1,
                    delay,
                )
                await asyncio.sleep(delay)
                continue

            if 300 <= resp.status_code < 400:
                # Never followed, and never mistaken for an answer. The
                # destination is deliberately not logged: a redirect target can
                # itself be a signed URL.
                raise GraphError(
                    f"Graph {resp.status_code}: a redirect was refused "
                    "(the destination is not logged, because it can carry a "
                    "signed URL)",
                    status_code=resp.status_code,
                )

            if resp.status_code >= 400:
                code, inner_code = _error_codes(resp)
                # The body is never part of the message. Graph explains a
                # refusal in prose that can quote the request back, and on the
                # Copilot interaction-history endpoints what was sent and what
                # came back *is* the prompt wording. This message is persisted —
                # it reaches ``JobRun.stats``, ``IngestState.detail`` and
                # ``ConversationAnalysis.error``, where it outlives the run and
                # is read back on screen — which is the leak
                # ``docs/specs/prompts-only-retention.md`` forbids. The old
                # 500-character cap guarded nothing: it kept the *beginning* of
                # the body, which is where quoted content starts. So the label
                # is the status and Microsoft's own machine codes and nothing
                # else; the wording is read from Graph's logs, not ours.
                parts = [f"Graph {resp.status_code}"]
                parts.extend(
                    part for part in dict.fromkeys((code, inner_code)) if part
                )
                raise GraphError(
                    " ".join(parts),
                    status_code=resp.status_code,
                    code=code,
                    inner_code=inner_code,
                )
            if resp.status_code == 204 or not resp.content:
                return {}
            return resp.json()
        raise GraphError("exhausted retries")  # pragma: no cover

    @staticmethod
    def _retry_delay(resp: httpx.Response, attempt: int) -> float:
        """How long to wait, preferring what the provider asked for.

        ``Retry-After`` comes in two forms and both are honoured: a number of
        seconds, and an HTTP date. A provider that says how long to wait knows
        better than our own curve, and guessing shorter is how a throttled
        collector amplifies its own throttling. Clamped, because the header is
        the provider's to set.
        """
        retry_after = (resp.headers.get("Retry-After") or "").strip()
        if retry_after:
            try:
                return min(float(retry_after), _MAX_RETRY_AFTER_SECONDS)
            except ValueError:
                pass
            try:
                when = parsedate_to_datetime(retry_after)
            except (TypeError, ValueError):
                when = None
            if when is not None:
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                wait = (when - datetime.now(timezone.utc)).total_seconds()
                if wait > 0:
                    return min(wait, _MAX_RETRY_AFTER_SECONDS)
        return min(2.0**attempt, _MAX_BACKOFF_SECONDS) + random.random()

    @staticmethod
    def _safe_continuation(origin: str, url: object, seen: set[str]) -> bool:
        """Is this ``@odata.nextLink`` one we will follow with a bearer token?

        Graph hands back an absolute URL of its own composing. Following it
        unchecked would send a tenant's token wherever the response body said
        to, and a link that repeats is a server-side loop that would page for
        ever. So: same scheme, same host, and a path under the one we asked —
        and never one already followed in this walk. The scheme is compared with
        the request's own rather than pinned to HTTPS, because the only thing
        that is ever not HTTPS here is the scale test's simulator, and
        downgrading *away* from the origin is what this is guarding against.
        """
        if not isinstance(url, str) or not url or url in seen:
            return False
        here = urllib.parse.urlsplit(origin)
        there = urllib.parse.urlsplit(url)
        return (
            there.scheme == here.scheme
            and there.netloc == here.netloc
            and there.path.startswith(here.path)
            and not there.fragment
        )

    async def _paged(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        max_pages: int = _MAX_PAGES,
        require_complete: bool = False,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield items across all pages, following ``@odata.nextLink``.

        The link is followed **unchanged** — it carries its own query string and
        nothing is added to it — and only when :meth:`_safe_continuation` allows
        it. Paging stops at ``max_pages``: whatever has arrived is yielded, and
        the stop is logged, because a partial read is "not seen" and never
        "there is no more".
        """
        next_url: str | None = url
        next_params = params
        seen: set[str] = set()
        pages = 0
        while next_url:
            seen.add(next_url)
            data = await self._request(next_url, params=next_params)
            pages += 1
            if require_complete and not isinstance(data.get("value"), list):
                raise GraphError("Incomplete collection page.")
            for item in data.get("value", []):
                yield item
            link = data.get("@odata.nextLink")
            if require_complete and "@odata.nextLink" in data and (
                pages >= max_pages or not self._safe_continuation(url, link, seen)
            ):
                raise GraphError("Collection ended before the final page.")
            if not link:
                return
            if pages >= max_pages:
                logger.warning(
                    "Stopped paging %s at the %d-page bound; more was offered",
                    url,
                    max_pages,
                )
                return
            if not self._safe_continuation(url, link, seen):
                logger.warning(
                    "Refused an unsafe or repeated continuation link from %s", url
                )
                return
            next_url = link
            next_params = None  # nextLink already carries the query string

    # -- high-level endpoints -------------------------------------------
    async def iter_enterprise_interactions(
        self,
        user_id: str,
        since: datetime,
        until: datetime,
        *,
        page_size: int = 100,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield Copilot interactions for a user within ``(since, until)``.

        Every Copilot app is returned: there is no app filter (phase 3, issue
        #18), because which app a conversation came from is recorded rather than
        used to decide whether to keep it. The endpoint rejects a date filter
        that has only one bound, so both are always sent.
        """
        url = (
            f"{self._graph_base}/copilot/users/{user_id}"
            "/interactionHistory/getAllEnterpriseInteractions"
        )
        clauses = [
            f"createdDateTime gt {_iso(since)}",
            f"createdDateTime lt {_iso(until)}",
        ]
        params = {"$filter": " and ".join(clauses), "$top": page_size}
        async for item in self._paged(url, params=params, require_complete=True):
            yield item

    # -- Purview audit (asynchronous query jobs) --------------------------
    async def create_audit_query(
        self,
        start: datetime,
        end: datetime,
        *,
        display_name: str,
        keyword: str | None = None,
    ) -> str:
        """Start a ``copilotInteraction`` audit search; return its id.

        Purview runs these as background jobs that take minutes. ``keyword``
        narrows the search on the server; the caller still filters locally,
        because a keyword match is a text match, not a guarantee.
        """
        body: dict[str, Any] = {
            "displayName": display_name,
            "filterStartDateTime": _iso(start),
            "filterEndDateTime": _iso(end),
            "recordTypeFilters": ["copilotInteraction"],
        }
        if keyword:
            body["keywordFilter"] = keyword
        data = await self._request(
            f"{self._graph_beta}/security/auditLog/queries", method="POST", json_body=body
        )
        qid = data.get("id")
        if not qid:
            raise GraphError("Purview did not return an audit query id.")
        return qid

    async def get_audit_query_status(self, query_id: str) -> str:
        data = await self._request(f"{self._graph_beta}/security/auditLog/queries/{query_id}")
        return str(data.get("status") or "unknown")

    async def iter_audit_records(
        self, query_id: str, *, page_size: int = 500
    ) -> AsyncIterator[dict[str, Any]]:
        url = f"{self._graph_beta}/security/auditLog/queries/{query_id}/records"
        async for item in self._paged(url, params={"$top": page_size}):
            yield item

    async def can_read_audit(self) -> bool:
        """A cheap probe of ``AuditLogsQuery.Read.All``: list one past query."""
        await self._request(
            f"{self._graph_beta}/security/auditLog/queries", params={"$top": 1}
        )
        return True

    async def iter_licensed_users(
        self, sku_ids: list[str]
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield users holding any of the configured Copilot SKUs.

        An empty list yields nothing at all. Building the filter from no SKUs
        gives ``$filter=``, which Graph either rejects or honours as "no filter"
        and answers with the entire directory — so a tenant that owns nothing
        Copilot-bearing would pull every user it has on every ingest.
        """
        if not sku_ids:
            return
        clause = " or ".join(
            f"assignedLicenses/any(u:u/skuId eq {sku})" for sku in sku_ids
        )
        params = {
            "$select": "id,userPrincipalName,assignedLicenses",
            "$filter": clause,
        }
        async for item in self._paged(f"{self._graph_base}/users", params=params, require_complete=True):
            yield item

    async def get_subscribed_skus(self) -> list[dict[str, Any]]:
        """Return all subscribed SKUs (caller filters to Copilot)."""
        return [item async for item in self._paged(
            f"{self._graph_base}/subscribedSkus", require_complete=True
        )]

    async def check_member_groups(
        self, user_id: str, group_ids: list[str]
    ) -> list[str]:
        """Return which of ``group_ids`` the user is a (transitive) member of.

        Uses the app-only ``checkMemberGroups`` action (needs Directory.Read.All,
        which the reporter already requires). Empty ``group_ids`` returns ``[]``.

        Routed through :meth:`_request`, like every other call in this client,
        rather than posting directly: this is the one call that decides whether
        a signed-in person is let into the app at all, and a direct call got none
        of the throttle handling, ``Retry-After`` honouring, token refresh or
        error wrapping that lives there (issue #102).
        """
        if not group_ids:
            return []
        data = await self._request(
            f"{self._graph_base}/users/{user_id}/checkMemberGroups",
            method="POST",
            json_body={"groupIds": group_ids},
        )
        return list(data.get("value", []))

    async def get_group(self, group_id: str) -> dict[str, Any] | None:
        """One group by object id, or ``None`` when no group has that id."""
        try:
            return await self._request(
                f"{self._graph_base}/groups/{group_id}", params={"$select": "id,displayName"}
            )
        except GraphError as exc:
            if exc.status_code == 404:
                return None
            raise

    async def find_groups_by_display_name(
        self, display_name: str, *, limit: int = 5
    ) -> list[dict[str, Any]]:
        """Groups whose display name is exactly ``display_name``.

        More than one match is an answer, not an error: a display name is not
        unique in Entra, so the caller decides what to tell an administrator who
        named an ambiguous group.
        """
        quoted = display_name.replace("'", "''")
        data = await self._request(
            f"{self._graph_base}/groups",
            params={
                "$select": "id,displayName",
                "$filter": f"displayName eq '{quoted}'",
                "$top": limit,
            },
        )
        return data.get("value", [])

    async def count_group_members(self, group_id: str) -> int | None:
        """How many people the group holds, counting nested groups.

        Transitive, because membership is checked transitively
        (:meth:`check_member_groups`), so this is the number that decides
        access. ``None`` rather than raising when Graph won't count: a group
        that resolved is still found, and a missing number is worth less than a
        failed test.
        """
        try:
            data = await self._request(
                f"{self._graph_base}/groups/{group_id}/transitiveMembers",
                # Counting is an advanced query; Graph refuses it without the header.
                params={"$count": "true", "$top": 1},
                extra_headers={"ConsistencyLevel": "eventual"},
            )
        except GraphError as exc:
            logger.warning("Group %s member count unavailable: %s", group_id, exc)
            return None
        count = data.get("@odata.count")
        return int(count) if isinstance(count, int) else None

    async def iter_directory_users(self) -> AsyncIterator[dict[str, Any]]:
        """Yield directory users with the fields needed for ``entra_users``."""
        params = {
            "$select": (
                "id,userPrincipalName,mail,userType,jobTitle,companyName,"
                "department,officeLocation,country,displayName,accountEnabled,"
                "assignedLicenses,onPremisesExtensionAttributes"
            ),
            "$expand": "manager($select=id)",
            "$top": 999,
        }
        async for item in self._paged(f"{self._graph_base}/users", params=params, require_complete=True):
            yield item

    async def get_manager_id(self, user_id: str) -> str | None:
        """Return the user's manager id, or ``None`` if unset."""
        url = f"{self._graph_base}/users/{user_id}"
        try:
            data = await self._request(
                url, params={"$select": "id", "$expand": "manager($select=id)"}
            )
        except GraphError:
            return None
        return (data.get("manager") or {}).get("id")

    # -- Copilot credits (beta cost management) --------------------------------
    # Every path, selector name and response field below was called against a
    # real tenant and recorded in docs/sources/evidence/, and
    # docs/sources/copilot-credits.md is the contract. Nothing here is guessed:
    # the daily reports take ``startDate``/``endDate`` as a half-open range of
    # one completed UTC day, funding takes ``month`` as ``YYYY-MM``, and the
    # per-person detail takes ``startDateTime``/``endDateTime`` over at most 24
    # hours. The API rejects anything else, so an invented parameter name would
    # fail closed — but it would fail in a tenant rather than in a test, which is
    # why these are measured.
    @property
    def _credits_base(self) -> str:
        return f"{self._graph_beta}/copilot/costManagement"

    async def get_tenant_credit_balance(self) -> list[dict[str, Any]]:
        """The tenant's credit balance, one row per billing method.

        Returns Microsoft's ``billingMethodBalances`` untouched. Pay-as-you-go
        comes back with ``consumedQuantity`` alone — no purchased, no remaining —
        and that absence is a fact about pay-as-you-go rather than a zero.
        """
        data = await self._request(f"{self._credits_base}/getTenantCreditBalance")
        rows = data.get("billingMethodBalances")
        return list(rows) if isinstance(rows, list) else []

    async def iter_service_usage(
        self, day: date, *, max_pages: int = _CREDITS_MAX_PAGES
    ) -> AsyncIterator[dict[str, Any]]:
        """Credits consumed per service on one completed UTC day."""
        async for row in self._paged(
            f"{self._credits_base}/usageReports/serviceUsageRecords",
            params=_credit_day(day),
            max_pages=max_pages,
        ):
            yield row

    async def iter_user_usage(
        self, day: date, *, page_size: int = 100, max_pages: int = _CREDITS_MAX_PAGES
    ) -> AsyncIterator[dict[str, Any]]:
        """Credits consumed per person on one completed UTC day.

        Ordered by consumption descending, which is the order the collector
        wants: when a bound is hit, the people it reached are the ones who spent
        the most, and ``$top`` above 100 is rejected.
        """
        params = _credit_day(day)
        params["$top"] = min(page_size, 100)
        params["$orderby"] = "consumedQuantity desc"
        async for row in self._paged(
            f"{self._credits_base}/usageReports/userUsageRecords",
            params=params,
            max_pages=max_pages,
        ):
            yield row

    async def iter_group_usage(
        self, day: date, *, page_size: int = 100, max_pages: int = _CREDITS_MAX_PAGES
    ) -> AsyncIterator[dict[str, Any]]:
        """Credits consumed per spending-policy group on one completed UTC day.

        These are per-group figures and nothing more. They are **never** summed
        to a tenant total: a person in two policy groups is counted in both
        (``docs/sources/copilot-credits.md`` → *Rule 4*).
        """
        params = _credit_day(day)
        params["$top"] = min(page_size, 100)
        async for row in self._paged(
            f"{self._credits_base}/usageReports/groupUsageRecords",
            params=params,
            max_pages=max_pages,
        ):
            yield row

    async def get_funding_usage(self, month: str) -> list[dict[str, Any]]:
        """The funding split for one billing month, ``month`` as ``YYYY-MM``.

        Four rows — prepaid, pay-as-you-go, overage, non-billable — and the only
        place overage is reported at all. Unpaged by the API's own account, so
        this is a single request and not a walk.
        """
        data = await self._request(
            f"{self._credits_base}/usageReports/fundingUsageRecords",
            params={"month": month},
        )
        rows = data.get("value")
        return list(rows) if isinstance(rows, list) else []

    async def get_user_usage_detail(
        self, user_id: str, start: datetime, end: datetime
    ) -> dict[str, Any]:
        """One person's credit detail over a window of at most 24 hours.

        The window may not cross a UTC month, may not end in the future, and may
        not be empty; a window ending at the present moment inside today is
        accepted, which is how today-so-far is read.
        """
        return await self._request(
            f"{self._credits_base}/usageReports/userUsageDetails/{user_id}",
            params=_credit_window(start, end),
        )

    async def iter_user_detail_services(
        self, user_id: str, start: datetime, end: datetime
    ) -> AsyncIterator[dict[str, Any]]:
        """What one person spent credits on, per service, over that window.

        The service identifier on these rows is ``id`` and not ``serviceId``,
        which is what the daily service report calls the same thing. Measured,
        and the reason the collector does not share a parser between them.
        """
        async for row in self._paged(
            f"{self._credits_base}/usageReports/userUsageDetails/{user_id}/services",
            params=_credit_window(start, end),
            max_pages=_CREDITS_MAX_PAGES,
        ):
            yield row

    async def iter_user_detail_sessions(
        self, user_id: str, start: datetime, end: datetime
    ) -> AsyncIterator[dict[str, Any]]:
        """One person's billing sessions over that window, with their times.

        ``firstActivityDateTime``/``lastActivityDateTime`` are what makes a
        credit figure matchable to a task by time. ``sourceSessionId`` comes back
        too and is stored, but it matches no identifier in the interaction
        history or the audit records — 18 sessions were checked against seven
        candidate keys and nothing matched — so it is never joined on.
        """
        async for row in self._paged(
            f"{self._credits_base}/usageReports/userUsageDetails/{user_id}/sessions",
            params=_credit_window(start, end),
            max_pages=_CREDITS_MAX_PAGES,
        ):
            yield row

    # -- spending policies, and who they apply to (phase 8b) -------------------
    # Measured against a real tenant and recorded in
    # ``docs/sources/evidence/copilot-credits-live-2026-11-17.json``. Three of
    # these shapes are not what a reader would guess, and each is why the method
    # below it exists instead of one generic walk:
    #
    # * ``assignedGroups`` is only reachable through the ``$ref`` sub-resource of
    #   the collection cast to the selected-groups type. ``$expand`` of it
    #   answered ``400``, and the non-``$ref`` form answered ``403`` until
    #   ``GroupMember.Read.All`` was granted.
    # * On an **all-users** policy that same path answers ``404`` with an inner
    #   ``spendingPolicyNotFound``. That is "this policy has no assigned groups"
    #   and not a failure, so nothing is raised for it.
    # * ``emailThresholdSettings`` is a single object rather than a collection,
    #   while the ``recipients`` underneath it is a collection of whole Entra user
    #   objects — around ninety fields each.
    async def iter_spending_policies(self) -> AsyncIterator[dict[str, Any]]:
        """Every Copilot spending policy in the tenant.

        Both types come back in the one list, and each row's ``@odata.type`` is
        the only thing that tells them apart. Rows are yielded untouched so the
        caller can store that string verbatim.
        """
        async for row in self._paged(
            f"{self._credits_base}/spendingPolicies", max_pages=_CREDITS_MAX_PAGES
        ):
            yield row

    async def iter_policy_service_settings(
        self, policy_id: str
    ) -> AsyncIterator[dict[str, Any]]:
        """Which services one policy governs, with Microsoft's own ``state``.

        The state string is returned as-is and is never interpreted: one value
        for it has ever been observed, so code that treated some other value as
        "switched off" would be guessing at a meaning Microsoft has not
        published.
        """
        async for row in self._paged(
            f"{self._credits_base}/spendingPolicies/{policy_id}/serviceSettings",
            max_pages=_CREDITS_MAX_PAGES,
        ):
            yield row

    async def get_policy_email_thresholds(self, policy_id: str) -> dict[str, Any]:
        """One policy's email alert settings — a single object, not a list.

        ``{}`` when the policy has none: a ``404`` on this sub-resource is an
        absent setting and not a failed read.
        """
        try:
            return await self._request(
                f"{self._credits_base}/spendingPolicies/{policy_id}"
                "/emailThresholdSettings"
            )
        except GraphError as exc:
            if exc.status_code == 404:
                return {}
            raise

    async def iter_policy_threshold_recipients(
        self, policy_id: str
    ) -> AsyncIterator[dict[str, Any]]:
        """Who gets one policy's threshold emails.

        Each row is a whole directory user — display name, every proxy address,
        the security identifier, the lot. No ``$select`` on this sub-resource has
        been measured to work, so the reduction to an id happens in the caller
        and the full payload is never stored.
        """
        try:
            async for row in self._paged(
                f"{self._credits_base}/spendingPolicies/{policy_id}"
                "/emailThresholdSettings/recipients",
                max_pages=_CREDITS_MAX_PAGES,
            ):
                yield row
        except GraphError as exc:
            if exc.status_code == 404:
                return
            raise

    async def iter_policy_assigned_group_ids(self, policy_id: str) -> AsyncIterator[str]:
        """The group object ids a selected-groups policy is assigned to.

        Yields nothing for an all-users policy, which answers ``404``
        ``spendingPolicyNotFound`` here: that is a policy with no assigned
        groups, which is the whole point of an all-users policy. The ids are
        parsed out of each ``@odata.id``, because the ``$ref`` form returns a URL
        and nothing else.
        """
        try:
            async for row in self._paged(
                f"{self._credits_base}/spendingPolicies/{policy_id}"
                "/microsoft.graph.selectedGroupsSpendingPolicy/assignedGroups/$ref",
                max_pages=_CREDITS_MAX_PAGES,
            ):
                group_id = _ref_id(row.get("@odata.id"))
                if group_id:
                    yield group_id
        except GraphError as exc:
            if exc.status_code == 404:
                return
            raise

    async def iter_group_transitive_users(
        self,
        group_id: str,
        *,
        page_size: int = MEMBER_PAGE_SIZE,
        max_pages: int = _MEMBERS_MAX_PAGES,
    ) -> AsyncIterator[str]:
        """Every person in a group, nested groups included, as object ids.

        One walk per group, and never a question per person: a tenant of 20,000
        people whose policies point at three groups costs three reads. The cast
        to ``microsoft.graph.user`` is what keeps a nested group itself out of the
        answer while still counting the people inside it.
        """
        async for row in self._paged(
            f"{self._graph_base}/groups/{group_id}/transitiveMembers/microsoft.graph.user",
            params={"$select": "id", "$top": min(page_size, MEMBER_PAGE_SIZE)},
            max_pages=max_pages,
        ):
            user_id = row.get("id")
            if isinstance(user_id, str) and user_id:
                yield user_id

    async def get_group_member_delta(
        self,
        group_id: str,
        *,
        delta_link: str | None = None,
        max_pages: int = _CREDITS_MAX_PAGES,
    ) -> tuple[list[dict[str, Any]], str | None]:
        """What has changed in one group's membership, and the link to ask again.

        Returns ``(rows, delta_link)``. The first call — no ``delta_link`` — comes
        back with the group's current state and a link; a later call with that
        link comes back with only what has changed since. That is what stops a
        routine refresh from re-reading every member of every group.

        A **stored** link is checked before it is used, exactly as a
        ``nextLink`` is. It is a URL this product wrote into its own database
        however long ago, and a tenant's bearer token is not sent to one that no
        longer points at Graph's own ``groups/delta``. ``None`` comes back when
        there is no usable link, which the caller reads as "read the whole
        membership next time" rather than as "nothing changed".
        """
        origin = f"{self._graph_base}/groups/delta"
        if delta_link is not None and not self._safe_continuation(
            origin, delta_link, set()
        ):
            logger.warning(
                "Refused a stored group delta link that no longer points at Graph"
            )
            return [], None
        url: str | None = delta_link or origin
        params: dict[str, Any] | None = (
            None
            if delta_link
            else {"$filter": f"id eq '{group_id}'", "$select": "members"}
        )
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        pages = 0
        while url:
            seen.add(url)
            data = await self._request(url, params=params)
            params = None  # a continuation link already carries its query string
            pages += 1
            value = data.get("value")
            if isinstance(value, list):
                rows.extend(value)
            final = data.get("@odata.deltaLink")
            if isinstance(final, str) and final:
                return rows, (
                    final if self._safe_continuation(origin, final, set()) else None
                )
            link = data.get("@odata.nextLink")
            if not isinstance(link, str) or not link:
                return rows, None
            if pages >= max_pages or not self._safe_continuation(origin, link, seen):
                logger.warning(
                    "Stopped walking the group delta for %s before it finished",
                    group_id,
                )
                return rows, None
            url = link
        return rows, None

    # -- Azure Cost Management -------------------------------------------------
    async def query_daily_costs(
        self, subscription_id: str, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """Daily actual cost per resource group and meter category.

        The Query API takes at most two group-by clauses, so these two: the
        resource group is where a Copilot billing policy lands, and the meter
        category tells Copilot spend from anything else in the subscription.
        Results page through ``nextLink``; every page is returned as one list
        of ``{"columns": [...], "rows": [...]}`` payloads.
        """
        url: str | None = (
            f"{self._arm_base}/subscriptions/{subscription_id}"
            f"/providers/Microsoft.CostManagement/query?api-version={COST_API_VERSION}"
        )
        body = {
            "type": "ActualCost",
            "timeframe": "Custom",
            "timePeriod": {
                "from": start.strftime("%Y-%m-%dT00:00:00Z"),
                "to": end.strftime("%Y-%m-%dT23:59:59Z"),
            },
            "dataset": {
                "granularity": "Daily",
                "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}},
                "grouping": [
                    {"type": "Dimension", "name": "ResourceGroupName"},
                    {"type": "Dimension", "name": "MeterCategory"},
                ],
            },
        }
        pages: list[dict[str, Any]] = []
        while url and len(pages) < 50:
            data = await self._request(url, method="POST", json_body=body, arm=True)
            props = data.get("properties", data) if data else {}
            pages.append({"columns": props.get("columns") or [], "rows": props.get("rows") or []})
            url = props.get("nextLink")
        return pages


def _iso(value: datetime) -> str:
    """Format a datetime as an ISO-8601 string Graph accepts (UTC ``Z``)."""
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


_GUID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _ref_id(value: object) -> str | None:
    """The object id out of an ``@odata.id`` URL.

    The ``$ref`` form of a collection returns each member as a URL and nothing
    else, so the id has to come out of the path. A directory ``$ref`` can end in
    a type cast rather than the id — ``…/directoryObjects/{id}/
    Microsoft.DirectoryServices.Group`` — and the one measured value is redacted
    in the recorded evidence, so the last segment shaped like an object id wins
    and a URL carrying none returns ``None`` rather than a guess.
    """
    if not isinstance(value, str) or not value:
        return None
    segments = [s for s in urllib.parse.urlsplit(value).path.split("/") if s]
    for segment in reversed(segments):
        if _GUID.match(segment):
            return segment
    last = segments[-1] if segments else ""
    return last if last and "." not in last else None


def _credit_day(day: date) -> dict[str, Any]:
    """The selector for one completed UTC day on the daily credit reports.

    Half-open: ``endDate`` is the following day. The API spells this out in its
    own rejection — *"Provide one completed UTC day as date-only
    startDate/endDate [start,end)"* — and refuses a two-day range, an equal
    pair, today, and anything in the future.
    """
    return {
        "startDate": day.isoformat(),
        "endDate": (day + timedelta(days=1)).isoformat(),
    }


def _credit_window(start: datetime, end: datetime) -> dict[str, Any]:
    """The selector for a per-person credit detail window (at most 24 hours)."""
    return {"startDateTime": _iso(start), "endDateTime": _iso(end)}


def _error_codes(resp: httpx.Response) -> tuple[str | None, str | None]:
    """Microsoft's ``error.code`` and ``error.innerError.code``, if present.

    Returns ``(None, None)`` for a body that is not the shape Graph documents —
    an edge proxy's HTML, say. A failed read of the codes is not an error of its
    own; the status is still reported, and the status is now all that is reported
    alongside these, because the body itself is never recorded.

    Each code is admitted only if it belongs to the supported vocabulary
    (:func:`shared.diagnostics.machine_code`). A short one-word value is not
    trusted merely because it resembles an identifier. The field is only as narrow as whoever filled it
    in, and these two strings are written into the message that reaches the
    database, so a service answering with a sentence in ``error.code``
    contributes nothing rather than contributing the sentence
    (``docs/specs/prompts-only-retention.md``).
    """
    try:
        body = resp.json()
    except ValueError:
        return None, None
    if not isinstance(body, dict):
        return None, None
    error = body.get("error")
    if not isinstance(error, dict):
        return None, None
    code = error.get("code")
    inner = error.get("innerError")
    inner_code = inner.get("code") if isinstance(inner, dict) else None
    return machine_code(code), machine_code(inner_code)
