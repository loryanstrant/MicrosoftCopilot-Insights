"""A small FastAPI service that stands in for Microsoft Graph and Purview.

The product reaches it through configuration only — the three base URLs and the
static token in ``shared/config.py`` — so no code path differs between this and
a real tenant (``docs/scale-test.md``). Every route here answers the exact
request ``worker/graph.py`` makes, including the parts of the real contract that
are easy to get wrong:

* the interactions endpoint **rejects** a date filter with only one bound, and
  rejects a request with no ``$top``, as the real one does;
* paging is by absolute ``@odata.nextLink`` carrying its own query string,
  because that is what the client follows;
* counting transitive group members needs ``ConsistencyLevel``;
* a Purview audit query is a job: it is created, then polled, then read.

The faults in ``faults.py`` are applied here, by counting calls rather than
rolling dice, so a profile produces the same run twice.
"""
from __future__ import annotations

import asyncio
import hashlib
import math
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from faults import CALM, CallStats, FaultProfile
from tenant import FakeTenant, TenantSpec

from worker.audit import POLL_SECONDS

#: The bearer the product must present. Not a secret: it is the whole point of
#: ``GRAPH_STATIC_TOKEN`` that no real credential is involved.
STATIC_TOKEN = "scale-test-not-a-real-token"


class Simulator:
    """The tenant, the faults and the call log, so the app itself holds no state."""

    def __init__(
        self,
        tenant: FakeTenant | None = None,
        profile: FaultProfile = CALM,
        *,
        sleep: Any = asyncio.sleep,
    ) -> None:
        self.tenant = tenant or FakeTenant()
        self.profile = profile
        self.stats = CallStats()
        self._sleep = sleep
        self.audit_queries: dict[str, dict[str, Any]] = {}
        # Which page requests have already been refused once, and how many of
        # the opening burst's refusals are still owed. See throttle().
        self._refused: set[str] = set()
        self._burst_remaining = profile.opening_burst
        # Worked out once: at 25,000 people, rebuilding this for every page of
        # the directory is the simulator spending more time than the product.
        self._licensed = set(self.tenant.licensed_ids)

    # -- faults ---------------------------------------------------------
    def throttle(self, path: str, *, page: str | None = None, window: str = "") -> None:
        """Raise a 429 if this call is one the profile refuses.

        Two different identities are needed, and conflating them was the first
        version's bug:

        * ``page`` is **who is refused** — the person and the offset being asked
          for. A digest of it decides, so the same people are throttled in every
          run. It carries no date, because the dates come off the clock: with
          them in, each run throttled a different set of pages and a profile
          documented as deterministic was not.
        * ``window`` makes this exact request tellable from a **retry** of it.
          One page of one window is refused at most once and then served,
          because the client retries a 429 six times and then raises. The first
          version decided each attempt from a global call counter, so a retry's
          fate depended on what every *other* request had done while it waited;
          with fifteen people collected at once a page could be refused seven
          times running and fail the run. That is the test failing, not the
          product — a real throttle clears, and what is under test is whether
          the product waits and comes back.

        Without a ``page`` — every path but the interactions one — the attempt
        count stands in for it, which is the original behaviour and cannot loop,
        because no two attempts share an identity.
        """
        count = self.stats.record(path)
        profile = self.profile
        if profile.refuse_one_in is None and not profile.opening_burst:
            return
        decide_key = f"{path}:{page}" if page is not None else f"{path}:#{count}"
        request_key = f"{decide_key}|{window}"
        if request_key in self._refused:
            return
        refuse = (
            profile.refuse_one_in is not None
            and _bucket(decide_key) % profile.refuse_one_in == 0
        )
        if not refuse and self._burst_remaining > 0:
            # The opening burst: the first few requests are refused whoever they
            # are, standing in for the moment when most of 150 concurrent calls
            # come back refused at once. It gets its own budget rather than
            # being "the first N requests", so a run's total number of refusals
            # is the same every time however the concurrent calls interleave.
            self._burst_remaining -= 1
            refuse = True
        if refuse:
            self._refused.add(request_key)
            self.stats.refusals += 1
            raise HTTPException(
                status_code=429,
                detail="Too many requests. Please retry after the time given.",
                headers={"Retry-After": str(profile.retry_after_seconds)},
            )

    async def maybe_slow(self, user_id: str) -> None:
        if self.profile.slow_page_seconds and self.profile.slow_for(user_id):
            await self._sleep(self.profile.slow_page_seconds)

    @property
    def polls_until_audit_done(self) -> int:
        """How many status polls a Purview query takes to finish.

        Expressed in polls rather than seconds because the worker is what does
        the waiting: it sleeps ``POLL_SECONDS`` between polls, so a two-minute
        delay is six polls. Counting polls means a test that injects a no-op
        sleep still goes round the loop the same number of times instead of
        spinning on a wall clock.
        """
        return max(1, math.ceil(self.profile.audit_delay_seconds / POLL_SECONDS))


def _bucket(key: str) -> int:
    """A stable, evenly spread number for a request key.

    A digest rather than ``hash()``, which is salted per process and would make
    the profile differ between runs, and rather than a CRC, whose low bits are a
    linear function of the input: over keys as alike as these — same prefix,
    same shape, one field different — ``crc32(key) % 2`` refused a quarter of
    them rather than half, so the profile did not do what it says.
    """
    return int.from_bytes(hashlib.blake2b(key.encode(), digest_size=8).digest(), "big")


def build_app(sim: Simulator) -> FastAPI:
    app = FastAPI(title="Simulated Microsoft", docs_url=None, redoc_url=None)

    def check(authorization: str | None) -> None:
        """Refuse anything not carrying the static token, as Graph would."""
        if authorization != f"Bearer {STATIC_TOKEN}":
            raise HTTPException(status_code=401, detail="Unauthorised")

    # --- directory ----------------------------------------------------
    @app.get("/v1.0/users")
    async def users(request: Request, authorization: str = Header(None)) -> Any:
        check(authorization)
        sim.stats.record("users")
        q = request.query_params
        people = sim.tenant.people
        if "assignedLicenses" in (q.get("$filter") or ""):
            # iter_licensed_users: only the people holding a granting SKU, and
            # only the three fields it selects.
            people = [
                {
                    "id": p["id"],
                    "userPrincipalName": p["userPrincipalName"],
                    "assignedLicenses": p["assignedLicenses"],
                }
                for p in people
                if p["id"] in sim._licensed
            ]
        return _page(request, people, default_top=999)

    @app.get("/v1.0/users/{user_id}")
    async def user(user_id: str, authorization: str = Header(None)) -> Any:
        check(authorization)
        sim.stats.record("user")
        person = sim.tenant.person(user_id)
        if person is None:
            raise HTTPException(status_code=404, detail="No such user")
        return person

    @app.post("/v1.0/users/{user_id}/checkMemberGroups")
    async def check_member_groups(
        user_id: str, body: dict[str, Any], authorization: str = Header(None)
    ) -> Any:
        check(authorization)
        sim.stats.record("checkMemberGroups")
        return {"value": sim.tenant.member_of(user_id, body.get("groupIds") or [])}

    @app.get("/v1.0/subscribedSkus")
    async def subscribed_skus(authorization: str = Header(None)) -> Any:
        check(authorization)
        sim.stats.record("subscribedSkus")
        return {"value": sim.tenant.subscribed_skus()}

    # --- groups -------------------------------------------------------
    @app.get("/v1.0/groups")
    async def groups(request: Request, authorization: str = Header(None)) -> Any:
        check(authorization)
        sim.stats.record("groups")
        wanted = _display_name_filter(request.query_params.get("$filter"))
        found = [
            g
            for g in sim.tenant.groups()
            if wanted is None or g["displayName"] == wanted
        ]
        return {"value": found}

    @app.get("/v1.0/groups/{group_id}")
    async def group(group_id: str, authorization: str = Header(None)) -> Any:
        check(authorization)
        sim.stats.record("group")
        for g in sim.tenant.groups():
            if g["id"] == group_id:
                return g
        raise HTTPException(status_code=404, detail="No such group")

    @app.get("/v1.0/groups/{group_id}/transitiveMembers")
    async def transitive_members(
        group_id: str,
        request: Request,
        authorization: str = Header(None),
        consistencylevel: str = Header(None),
    ) -> Any:
        check(authorization)
        sim.stats.record("transitiveMembers")
        if request.query_params.get("$count") == "true" and not consistencylevel:
            # Graph's own rule: counting is an advanced query and it refuses
            # without the header. The product sends it; this proves it.
            raise HTTPException(
                status_code=400,
                detail="Request with $count requires ConsistencyLevel: eventual",
            )
        return {
            "@odata.count": sim.tenant.group_member_count(group_id),
            "value": [],
        }

    # --- interaction history -------------------------------------------
    @app.get(
        "/v1.0/copilot/users/{user_id}/interactionHistory/getAllEnterpriseInteractions"
    )
    async def interactions(
        user_id: str, request: Request, authorization: str = Header(None)
    ) -> Any:
        check(authorization)
        q = request.query_params
        # Who is refused: this person, at this offset. Which request it is: that
        # plus the window being asked for, so a retry is recognised — and a
        # retry carries the identical query string, whether it came from the
        # caller's own parameters or from a nextLink.
        sim.throttle(
            "interactions",
            page=f"{user_id}@{q.get('$skiptoken') or '0'}",
            window=q.get("$filter") or "",
        )
        since, until = _both_bounds(q.get("$filter"))
        top = q.get("$top")
        if not top:
            raise HTTPException(
                status_code=400,
                detail="$top is required for getAllEnterpriseInteractions",
            )
        await sim.maybe_slow(user_id)
        items = sim.tenant.interactions(user_id, since, until)
        sim.stats.pages_served += 1
        page = _page(request, items, default_top=int(top))
        sim.stats.interactions_served += len(page["value"])
        return page

    # --- Purview audit -------------------------------------------------
    @app.post("/beta/security/auditLog/queries")
    async def create_audit_query(
        body: dict[str, Any], authorization: str = Header(None)
    ) -> Any:
        check(authorization)
        sim.stats.record("createAuditQuery")
        query_id = f"audit-{len(sim.audit_queries) + 1}"
        sim.audit_queries[query_id] = {
            "id": query_id,
            "displayName": body.get("displayName"),
            "filterStartDateTime": body.get("filterStartDateTime"),
            "filterEndDateTime": body.get("filterEndDateTime"),
            "status": "notStarted",
            "polls": 0,
        }
        return {"id": query_id, "status": "notStarted"}

    @app.get("/beta/security/auditLog/queries")
    async def list_audit_queries(authorization: str = Header(None)) -> Any:
        check(authorization)
        sim.stats.record("listAuditQueries")
        return {"value": list(sim.audit_queries.values())}

    @app.get("/beta/security/auditLog/queries/{query_id}")
    async def audit_query(query_id: str, authorization: str = Header(None)) -> Any:
        check(authorization)
        sim.stats.record("auditQueryStatus")
        query = sim.audit_queries.get(query_id)
        if query is None:
            raise HTTPException(status_code=404, detail="No such query")
        query["polls"] += 1
        query["status"] = (
            "succeeded" if query["polls"] >= sim.polls_until_audit_done else "running"
        )
        return {"id": query_id, "status": query["status"]}

    @app.get("/beta/security/auditLog/queries/{query_id}/records")
    async def audit_records(
        query_id: str, request: Request, authorization: str = Header(None)
    ) -> Any:
        check(authorization)
        sim.stats.record("auditRecords")
        query = sim.audit_queries.get(query_id)
        if query is None:
            raise HTTPException(status_code=404, detail="No such query")
        if query["status"] != "succeeded":
            raise HTTPException(
                status_code=400, detail="The query has not finished running"
            )
        # Worked out once per query and kept: a 30-day window holds tens of
        # thousands of records, and regenerating them for each page of 500
        # would make the simulator the slowest part of the run.
        if "records" not in query:
            query["records"] = sim.tenant.audit_records(
                _parse(query["filterStartDateTime"]),
                _parse(query["filterEndDateTime"]),
            )
        page = _page(request, query["records"], default_top=500)
        sim.stats.audit_records_served += len(page["value"])
        return page

    # --- Azure Cost Management ----------------------------------------
    @app.post("/subscriptions/{subscription_id}/providers/Microsoft.CostManagement/query")
    async def costs(
        subscription_id: str, body: dict[str, Any], authorization: str = Header(None)
    ) -> Any:
        check(authorization)
        sim.stats.record("costs")
        period = body.get("timePeriod") or {}
        start = _parse(period.get("from") or "1970-01-01T00:00:00Z")
        end = _parse(period.get("to") or "1970-01-01T00:00:00Z")
        rows: list[list[Any]] = []
        day = start.replace(hour=0, minute=0, second=0, microsecond=0)
        while day <= end:
            stamp = int(day.strftime("%Y%m%d"))
            rows.append([41.55, stamp, "rg-copilot", "Azure OpenAI", "AUD"])
            rows.append([3.10, stamp, "rg-copilot", "Storage", "AUD"])
            day += timedelta(days=1)
        return {
            "properties": {
                "columns": [
                    {"name": "Cost", "type": "Number"},
                    {"name": "UsageDate", "type": "Number"},
                    {"name": "ResourceGroupName", "type": "String"},
                    {"name": "MeterCategory", "type": "String"},
                    {"name": "Currency", "type": "String"},
                ],
                "rows": rows,
            }
        }

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException) -> JSONResponse:
        """Graph's own error envelope, because the product reads the body text."""
        return JSONResponse(
            status_code=exc.status_code,
            headers=exc.headers,
            content={
                "error": {"code": str(exc.status_code), "message": str(exc.detail)}
            },
        )

    return app


# --- paging ------------------------------------------------------------
def _page(
    request: Request, items: list[dict[str, Any]], *, default_top: int
) -> dict[str, Any]:
    """One page of ``items`` plus an absolute ``@odata.nextLink``.

    Absolute and carrying the whole query string, because that is what the
    client follows: it sends the nextLink with no parameters of its own.
    """
    q = dict(request.query_params)
    try:
        top = int(q.get("$top") or default_top)
    except ValueError:
        top = default_top
    top = max(1, top)
    try:
        skip = int(q.get("$skiptoken") or 0)
    except ValueError:
        skip = 0
    window = items[skip : skip + top]
    out: dict[str, Any] = {"value": window}
    if skip + top < len(items):
        q["$skiptoken"] = str(skip + top)
        q["$top"] = str(top)
        base = str(request.base_url).rstrip("/")
        out["@odata.nextLink"] = f"{base}{request.url.path}?{urlencode(q)}"
    return out


# --- the request contract ----------------------------------------------
def _both_bounds(filter_text: str | None) -> tuple[datetime, datetime]:
    """The two dates out of the filter, refusing anything one-sided.

    The real endpoint rejects a ``createdDateTime`` filter that gives only one
    bound, which is why the client always sends both. Accepting one here would
    hide the day somebody removes one.
    """
    text = filter_text or ""
    since = _clause(text, "gt")
    until = _clause(text, "lt")
    if since is None or until is None:
        raise HTTPException(
            status_code=400,
            detail=(
                "getAllEnterpriseInteractions requires a createdDateTime filter "
                "with both a lower (gt) and an upper (lt) bound"
            ),
        )
    return since, until


def _clause(text: str, operator: str) -> datetime | None:
    marker = f"createdDateTime {operator} "
    at = text.find(marker)
    if at < 0:
        return None
    rest = text[at + len(marker) :].strip()
    return _parse(rest.split(" ")[0])


def _display_name_filter(filter_text: str | None) -> str | None:
    """The name out of ``displayName eq 'Something'``."""
    text = filter_text or ""
    if "displayName eq" not in text:
        return None
    _, _, rest = text.partition("displayName eq")
    return rest.strip().strip("'").replace("''", "'")


def _parse(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(
            timezone.utc
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Bad date {value!r}") from exc
