"""Time every page against the data the run just collected.

``docs/scale-test.md`` asks for *p95 under 3 seconds for every organisation
page, including filters*, over 30 days at 25,000 users, and *under 1 second for
Your coaching*. Nothing measured that: the harness drove collection, and
``docs/scale-results.md`` listed page response times under "not measured — the
harness drives collection, not the API". This module closes that gap.

**It drives the real API, not the functions behind it.** The app object here is
the one ``uvicorn`` serves in a deployment, reached through httpx's ASGI
transport, with a real signed token on every request. So what is timed is the
request the browser actually makes — dependencies, the organisation-view gate,
redaction and JSON serialisation included — rather than a query with the HTTP
layer taken off, which is the part that tends to be slow on a page returning
twenty thousand rows.

**Each page is timed as a page.** A page that fires four requests is not four
measurements: the browser cannot draw it until the slowest of them answers, so
the figure recorded for a page is the whole set, and the p95 is over the rounds.
Pages are timed twice over — once as the page opens, and once with the filter
bar narrowed to a department, a Copilot app and a fortnight — because "including
filters" is part of the criterion and a filtered query is a different query.

The account it signs in as is a local one with the organisation view and a
persona, created here and used for nothing else. That is the same arrangement
``scripts/local_account.py`` makes for somebody evaluating the product without
Entra, so the personal pages can be opened at all.
"""
from __future__ import annotations

import asyncio
import statistics
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

# Every page, named the way the product's own navigation names it, with the
# requests it makes when it opens, in the navigation's order, with ``{persona}``
# and ``{filters}`` as the placeholders this module fills in below. Lives in
# ``tests/page_list.py`` now, not here: ``tests/pages_on_postgres.py`` needs the
# same list, and a second copy of it in this module would be a second thing to
# keep up to date — which is how the Usage page's PostgreSQL failure survived a
# green build in the first place.
from tests.page_list import PAGES, page_request_url

#: The username the timing account uses. Not a credential: the run signs its own
#: token with the deployment's key rather than posting a password, so there is
#: nothing here to leak and no sign-in rate limit to trip.
TIMING_USERNAME = "scale-timing"


def request_batches(page: str, paths: list[str]) -> list[list[str]]:
    """The shipped pages' initial request order, not a fastest possible order.

    PersonalPage's first six calls use Promise.all; coaching, costs,
    comparison and feedback then follow serially. Overview and Adoption use
    Promise.all. Usage and Coaching pairs start choices and reports independently.
    Wastage uses allSettled; Backfill starts its reads together.
    About awaits freshness then metadata. Single-request pages are unchanged.
    Ancillary shell/config/methodology reads are outside both timing columns.
    """
    if page == "Your coaching":
        return [paths[:6], *[[path] for path in paths[6:]]]
    simultaneous = {
        "Overview", "Overview (executive view)", "Adoption", "Usage",
        "Coaching pairs", "Wastage", "Backfill",
    }
    if page in simultaneous:
        return [paths]
    return [[path] for path in paths]


async def measure_requests(client: Any, batches: list[list[str]]) -> tuple[float, list[tuple[str, Any, float]]]:
    """Measure one round, waiting for each batch exactly as the page does."""
    async def one(url):
        began = time.monotonic()
        reply = await client.get(url)
        return url, reply, time.monotonic() - began

    began = time.monotonic()
    replies = []
    for batch in batches:
        replies.extend(await asyncio.gather(*(one(url) for url in batch)))
    return time.monotonic() - began, replies


@dataclass
class PageTiming:
    """How long one page took to answer, over however many rounds it was asked."""

    page: str
    filtered: bool
    rounds: int = 0
    seconds: list[float] = field(default_factory=list)
    # Legacy serial sums remain above. This is an independent measured round
    # using the request batches the shipped frontend actually fires.
    wall_seconds: list[float] = field(default_factory=list)
    slowest_path: str = ""
    slowest_seconds: float = 0.0
    bytes_returned: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def p50(self) -> float:
        return statistics.median(self.seconds) if self.seconds else 0.0

    @property
    def p95(self) -> float:
        """The 95th percentile, or the worst round when there are few of them.

        With a handful of rounds there is no honest interpolation to do, so the
        worst is reported rather than a percentile that would read as more
        precise than the measurement is.
        """
        if not self.seconds:
            return 0.0
        if len(self.seconds) < 20:
            return max(self.seconds)
        ordered = sorted(self.seconds)
        return ordered[int(round(0.95 * (len(ordered) - 1)))]

    @property
    def worst(self) -> float:
        return max(self.seconds) if self.seconds else 0.0

    @property
    def wall_p50(self) -> float:
        return statistics.median(self.wall_seconds) if self.wall_seconds else 0.0

    @property
    def wall_p95(self) -> float:
        if not self.wall_seconds:
            return 0.0
        if len(self.wall_seconds) < 20:
            return max(self.wall_seconds)
        ordered = sorted(self.wall_seconds)
        return ordered[int(round(0.95 * (len(ordered) - 1)))]


def page_figures(timings: list[PageTiming]) -> list[dict[str, Any]]:
    """The page timings as plain data, in the one shape every driver emits.

    Three things now write page figures as JSON — ``run.py``, which times the
    data it has just collected; ``time_pages_against.py``, which times a
    database somebody else populated; and ``time_live_pages.py``, which times a
    running deployment over the network. The whole reason the second and third
    exist is so one wave's figures can be *compared* with another's instead of
    being re-described in prose, and near-identical key sets would defeat that
    on the first diff. So the shape lives beside :class:`PageTiming`, which is
    what it is a view of, and every driver calls it. ``run.py`` re-exports the
    name it has always been imported under.
    """
    return [
        {
            "page": t.page,
            "filtered": t.filtered,
            "p50": t.p50,
            "p95": t.p95,
            "wall_p50": t.wall_p50,
            "wall_p95": t.wall_p95,
            "serial_seconds": t.seconds,
            "wall_seconds": t.wall_seconds,
            "worst": t.worst,
            "slowest_path": t.slowest_path,
            "slowest_seconds": t.slowest_seconds,
            "bytes_returned": t.bytes_returned,
            "errors": t.errors,
        }
        for t in timings
    ]


async def _options(client: Any) -> tuple[str, str]:
    """A department and a Copilot app the tenant actually has.

    Asked of the product's own slicer route rather than hard-coded, so the
    filtered pass narrows to something that exists and therefore does the work
    a real filtered query does. Empty strings if the route says nothing.
    """
    try:
        reply = await client.get("/metrics/filters")
        if reply.status_code != 200:
            return "", ""
        body = reply.json()
    except Exception:  # pragma: no cover - instrumentation, not the product
        return "", ""

    def first(key: str) -> str:
        rows = body.get(key) or []
        for row in rows:
            value = row.get("name") if isinstance(row, dict) else row
            if value:
                return str(value)
        return ""

    return first("departments"), first("apps")


async def time_pages(
    *,
    persona_user_id: str,
    window_days: int,
    rounds: int = 3,
) -> list[PageTiming]:
    """Open every page ``rounds`` times, unfiltered and then filtered.

    Returns one row per page per pass. The caller decides what to do with a p95
    over target; this only measures.
    """
    import httpx

    from api.auth import create_access_token
    from api.main import app
    from shared.db import SessionLocal
    from shared.models import AppUser
    from shared.security import hash_password

    async with SessionLocal() as session:
        from sqlalchemy import select

        existing = await session.scalar(
            select(AppUser).where(AppUser.username == TIMING_USERNAME)
        )
        if existing is None:
            session.add(
                AppUser(
                    username=TIMING_USERNAME,
                    # Never used: the token is signed directly below. A random
                    # hash rather than a known one so the account cannot be
                    # signed into even if a run is left behind.
                    password_hash=hash_password(create_access_token("scale", "viewer")),
                    role="admin",
                    view_scope="org",
                    persona_user_id=persona_user_id,
                )
            )
        else:
            existing.persona_user_id = persona_user_id
            existing.view_scope = "org"
            existing.role = "admin"
        await session.commit()

    token = create_access_token(TIMING_USERNAME, "admin")
    # ``raise_app_exceptions=False`` makes a page that falls over a *measurement*
    # rather than the end of the run: the response comes back as a 500, the
    # report says that page could not be opened, and the other twenty-four are
    # still timed. Letting it raise would mean one broken page hid every figure
    # behind it — which is exactly what happened the first time this was run.
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    results: list[PageTiming] = []
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://scale-timing",
        headers={"Authorization": f"Bearer {token}"},
        timeout=600.0,
    ) as client:
        department, copilot_app = await _options(client)
        passes: list[tuple[bool, str]] = [(False, "")]
        narrowed = []
        if department:
            narrowed.append(f"department={quote(department)}")
        if copilot_app:
            narrowed.append(f"app={quote(copilot_app)}")
        # The last fortnight of the collected window: a different query plan from
        # the whole of it, and the range a reader actually picks most often.
        narrowed.append(f"date_from={_days_ago(min(14, window_days))}")
        passes.append((True, "?" + "&".join(narrowed)))

        for filtered, query in passes:
            for page, paths in PAGES:
                timing = PageTiming(page=page, filtered=filtered, rounds=rounds)
                urls = [
                    page_request_url(path, filters=query, persona=persona_user_id) for path in paths
                ]
                for _ in range(rounds):
                    # Two different measurements, both kept. A page's real wait
                    # is not the sum of requests it fires together.
                    serial, replies = await measure_requests(client, [[url] for url in urls])
                    timing.seconds.append(serial)
                    wall, concurrent = await measure_requests(client, request_batches(page, urls))
                    timing.wall_seconds.append(wall)
                    for url, reply, took in replies + concurrent:
                        if took > timing.slowest_seconds:
                            timing.slowest_seconds = took
                            timing.slowest_path = url
                        timing.bytes_returned = max(timing.bytes_returned, len(reply.content))
                        if reply.status_code != 200:
                            note = f"{url} -> {reply.status_code}"
                            if note not in timing.errors:
                                timing.errors.append(note)
                results.append(timing)
    return results


def _days_ago(days: int) -> str:
    from datetime import date, timedelta

    return (date.today() - timedelta(days=days)).isoformat()


def report(timings: list[PageTiming], *, target: float = 3.0) -> list[str]:
    """The page-timing table, slowest first, with the verdict on each.

    ``docs/ux.md`` forbids colour as the only signal, and a terminal report is
    no exception, so the verdict is a word and a shape rather than red or green.
    """
    lines = [
        "  Legacy sum and real wait measure different things; targets use real wait.",
        f"  {'page':<22}{'filter':<9}{'sum p95':>9}{'wait p50':>10}{'wait p95':>10}  verdict",
    ]
    for t in sorted(timings, key=lambda x: x.wall_p95 if x.wall_seconds else x.p95, reverse=True):
        goal = 1.0 if t.page == "Your coaching" else target
        if t.errors:
            verdict = "◐ could not be opened: " + "; ".join(t.errors[:2])
        elif (t.wall_p95 if t.wall_seconds else t.p95) <= goal:
            verdict = f"● under {goal:g}s"
        else:
            verdict = f"○ OVER {goal:g}s"
        lines.append(
            f"  {t.page:<22}{'narrowed' if t.filtered else 'none':<9}"
            f"{t.p95:>8.2f}s{t.wall_p50:>9.2f}s{t.wall_p95:>9.2f}s  {verdict}"
        )
    return lines
