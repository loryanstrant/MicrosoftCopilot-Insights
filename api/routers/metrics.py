"""Metrics routes for the Cowork dashboards.

Routes are split by who may see what:

``router`` — organisation-wide data. Gated by :func:`require_org_view`, so it
needs both a valid token and membership of the configured organisation-view
group (administrators too: running the app grants no data). Report routes
accept the shared slicers (date range, person, department, manager, country),
and the slicer options themselves (everyone's names and departments) live here.

``exec_router`` — the executive pages: totals and trends with nobody named.
Gated by :func:`require_exec_view` (the executive-view group, or the
organisation view). Only the date range, task type and test-activity slicers
apply; the person and directory slicers are ignored.

``common_router`` — data any signed-in user may see regardless of that group:
data freshness, the credit price and build info.

``me_router`` — the personal view. Every route derives the person from the
token, never from a client-supplied id, so one user cannot read another's
tasks by editing a URL.
"""
from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api import briefing, laggards, leaderboards, licences, locations, metrics, schedules, surfaces, usage
from api import usage_detail
from api.redact import for_org_viewer
from api.auth import (
    CurrentUser,
    can_read_prompts,
    get_current_user,
    personal_view_user_id,
    require_exec_view,
    require_org_view,
)
from api.metrics import TaskFilter
from api.schemas import CoachingFeedbackIn, DirectoryUserOut
from api.usage import AppFilter
from shared.db import get_session
from shared.models import CoachingFeedback, ConversationAnalysis

router = APIRouter(
    prefix="/metrics",
    tags=["metrics"],
    dependencies=[Depends(require_org_view)],
)

exec_router = APIRouter(
    prefix="/metrics/exec",
    tags=["metrics", "executive"],
    dependencies=[Depends(require_exec_view)],
)

common_router = APIRouter(
    prefix="/metrics",
    tags=["metrics"],
    dependencies=[Depends(get_current_user)],
)

me_router = APIRouter(prefix="/metrics/me", tags=["metrics", "personal"])


def get_filters(
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    user: list[str] | None = Query(default=None),
    department: list[str] | None = Query(default=None),
    manager: list[str] | None = Query(default=None),
    country: list[str] | None = Query(default=None),
    kind: list[str] | None = Query(default=None),
    app: list[str] | None = Query(default=None),
    include_excluded: bool = Query(default=False),
) -> TaskFilter:
    """The shared filter bar, as a Cowork-only filter.

    ``app`` is accepted here as well as on :func:`get_app_filters` because the
    slicer moved into the shared bar in phase 7b, so every page's request now
    carries it. On a Cowork-only route it is accepted and ignored rather than
    rejected: refusing it would 422 the Schedules page the moment somebody
    arrived from Usage with "Word" still chosen, and emptying the page would read
    as "there are no schedules". The bar says which pages ignore it
    (``frontend/src/components/FilterBar.tsx``, ``docs/parity.md`` row 33).
    """
    return TaskFilter(
        date_from=date_from,
        date_to=date_to,
        users=user or [],
        departments=department or [],
        managers=manager or [],
        countries=country or [],
        kinds=kind or [],
        apps=app or [],
        include_excluded=include_excluded,
    )


def get_every_app_filters(f: TaskFilter = Depends(get_filters)) -> TaskFilter:
    """The same bar, honouring the app slicer across every Copilot app.

    The pages that widened take this instead of :func:`get_filters`. Phase 7b
    brought four: Conversations, Use cases, a single use case, and Patterns
    (``docs/parity.md`` rows 82, 84, 85 and 86). Phase 7c added the organisation
    Prompt quality page (``/metrics/analysis``, row 83), whose personal
    counterparts narrow to one person inside :mod:`api.metrics` instead and so
    never pass through here.

    It is a wrapper rather than a copy of the eight query parameters so the two
    can never drift about what the bar sends.
    """
    f.cowork_only = False
    return f


async def prompt_reader(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> bool:
    """Whether the caller may read other people's wording (issue #4)."""
    return await can_read_prompts(user, session)


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")


@exec_router.get("/summary")
async def get_exec_summary(
    f: TaskFilter = Depends(get_filters), session: AsyncSession = Depends(get_session)
):
    """Headline counts for the executive Overview."""
    return await metrics.summary(session, f=metrics.exec_filter(f))


@exec_router.get("/daily")
async def get_exec_daily(
    f: TaskFilter = Depends(get_filters), session: AsyncSession = Depends(get_session)
):
    return await metrics.daily(session, f=metrics.exec_filter(f))


@exec_router.get("/breakdown")
async def get_exec_breakdown(
    f: TaskFilter = Depends(get_filters), session: AsyncSession = Depends(get_session)
):
    """How use splits up, with nobody named and small departments folded."""
    return await metrics.breakdown(session, f=metrics.exec_filter(f), anonymous=True)


@exec_router.get("/adoption")
async def get_exec_adoption(
    f: TaskFilter = Depends(get_filters), session: AsyncSession = Depends(get_session)
):
    return await metrics.exec_adoption(session, f=metrics.exec_filter(f))


@exec_router.get("/adoption/cohorts")
async def get_exec_cohorts(
    scope: Literal["all", "cowork"] = "all",
    f: TaskFilter = Depends(get_filters),
    session: AsyncSession = Depends(get_session),
):
    from api.adoption import cohorts

    return await cohorts(session, f=metrics.exec_filter(f), scope=scope)


@exec_router.get("/costs")
async def get_exec_costs(
    f: TaskFilter = Depends(get_filters), session: AsyncSession = Depends(get_session)
):
    return await metrics.exec_costs(session, f=metrics.exec_filter(f))


@router.get("/breakdown")
async def get_breakdown(
    f: TaskFilter = Depends(get_filters), session: AsyncSession = Depends(get_session)
):
    """How use splits up, including the busiest people: for the Overview's charts."""
    return await metrics.breakdown(session, f=f, anonymous=False)


@router.get("/filters")
async def get_filter_options(session: AsyncSession = Depends(get_session)):
    """Everyone with Copilot activity, their departments, managers, countries and
    the Copilot apps in use.

    Every app since phase 7b, not Cowork alone: the bar now sits above pages that
    list a prompt typed into Copilot Chat, so a person who has only ever done
    that has rows on screen and must be selectable (``docs/parity.md`` row 33).

    Behind the organisation-view gate: the list names every user."""
    return await metrics.filter_options(session)


@common_router.get("/freshness")
async def get_freshness(session: AsyncSession = Depends(get_session)):
    return await metrics.freshness(session)


@common_router.get("/credit-price")
async def get_credit_price(session: AsyncSession = Depends(get_session)):
    """What a credit costs, so any page can show credits as money."""
    from worker.costs import credit_price

    p = await credit_price(session)
    return {"price": p["price"], "currency": p["currency"], "source": p["source"]}


@common_router.get("/about")
async def get_about() -> dict:
    """Version and build metadata for the About page."""
    from shared.version import APP_VERSION, BUILD_DATE, BUILD_TIME

    return {
        "version": APP_VERSION,
        "build_date": BUILD_DATE,
        "build_time": BUILD_TIME,
    }


@common_router.get("/references")
async def get_references() -> dict:
    """The research brief-quality scoring is based on, for About → Methodology.

    Open to anybody signed in rather than to the organisation view: it is a list
    of public Microsoft, model-provider and arXiv links with nothing personal
    and nobody's data in it, and the coaching pages — which are the personal
    ones — link the ``coaching`` subset of the same list
    (``docs/brief-quality.md`` → *References in the product*).
    """
    from shared.references import load_references

    return load_references()


@router.get("/people")
async def get_people(session: AsyncSession = Depends(get_session)):
    """Everybody with Cowork tasks — an organisation tool, so it sits behind the gate."""
    return await metrics.people(session)


@router.get("/users", response_model=list[DirectoryUserOut])
async def get_directory_users(
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    """The imported tenant directory, for sorting and filtering in the UI.

    Org-gated: it is a list of named colleagues with their activity against
    their names. Unpaginated on purpose — the page filters client-side.
    """
    return await metrics.directory_users(session)


@router.get("/users.csv")
async def get_directory_users_csv(session: AsyncSession = Depends(get_session)):
    """The same directory as a download, every column the page shows.

    Unfiltered, like the page's own request: the slicers on this page are the
    table's own column filters, applied in the browser, so an export that took
    the shared filter would hand back something different from what is on
    screen.
    """
    rows = await metrics.directory_users(session)
    header = [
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
    data = [
        [
            r["display_name"],
            r["user_principal_name"],
            r["job_title"],
            r["department"],
            r["office_location"],
            r["country"],
            r["manager_name"],
            "Licensed" if r["has_copilot_license"] else "Not licensed",
            None if r.get("activity_recorded") and not r["prompts"] else r["conversations"],
            None if r.get("activity_recorded") and not r["prompts"] else r["prompts"],
            r["apps_used"],
            r["last_used_at"].isoformat() if r["last_used_at"] else None,
            r["tasks"],
            r.get("activity_status"),
            r.get("content_available_prompts"),
        ]
        for r in rows
    ]
    return _csv("copilot-tenant-users", header, data)


@router.get("/summary")
async def get_summary(
    f: TaskFilter = Depends(get_filters),
    session: AsyncSession = Depends(get_session),
):
    return await metrics.summary(session, f=f)


@router.get("/daily")
async def get_daily(
    f: TaskFilter = Depends(get_filters),
    session: AsyncSession = Depends(get_session),
):
    return await metrics.daily(session, f=f)


@router.get("/by-person")
async def get_by_person(
    f: TaskFilter = Depends(get_filters),
    session: AsyncSession = Depends(get_session),
):
    return await metrics.by_person(session, f=f)


@router.get("/tools")
async def get_tools(
    f: TaskFilter = Depends(get_filters),
    session: AsyncSession = Depends(get_session),
):
    return await metrics.tools_report(session, f=f)


@router.get("/schedules")
async def get_schedules(
    f: TaskFilter = Depends(get_filters),
    include_repeated: bool = Query(default=False),
    session: AsyncSession = Depends(get_session),
    reader: bool = Depends(prompt_reader),
):
    """Schedules whose first/last run span overlaps the selected UTC days."""
    return for_org_viewer(
        await schedules.schedules_list(session, f=f, include_repeated=include_repeated),
        can_read_prompts=reader)


@router.get("/schedules/{schedule_id}")
async def get_schedule(schedule_id: str, session: AsyncSession = Depends(get_session),
    reader: bool = Depends(prompt_reader)):
    detail = await metrics.schedule_detail(session, schedule_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    return for_org_viewer(detail, can_read_prompts=reader)


@router.get("/findings")
async def get_findings(
    f: TaskFilter = Depends(get_filters),
    session: AsyncSession = Depends(get_session),
    reader: bool = Depends(prompt_reader),
):
    return for_org_viewer(await metrics.findings_list(session, f=f), can_read_prompts=reader)


@router.get("/tasks")
async def get_tasks(
    f: TaskFilter = Depends(get_every_app_filters),
    limit: int = Query(default=1000, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
    search: str | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
    reader: bool = Depends(prompt_reader),
):
    if search and not reader:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Searching prompt text needs the prompt-reader role.",
        )
    return for_org_viewer(
        await metrics.tasks_table(session, f=f, limit=limit, offset=offset, search=search),
        can_read_prompts=reader)


@router.get("/tasks/{conversation_id}")
async def get_task_detail(conversation_id: str, session: AsyncSession = Depends(get_session),
    reader: bool = Depends(prompt_reader)):
    detail = await metrics.task_detail(session, conversation_id)
    if detail is None:
        raise _not_found()
    return for_org_viewer(detail, can_read_prompts=reader)


@router.get("/costs")
async def get_costs(
    f: TaskFilter = Depends(get_filters),
    session: AsyncSession = Depends(get_session),
    reader: bool = Depends(prompt_reader),
):
    """Copilot Credits (estimated per task) and Azure spend.

    Redacted like every other organisation page. It was not, and it carries
    wording: the report's most expensive schedules keep the ``brief`` that
    ``schedules_list`` put there (``api.metrics.cost_report``), so a viewer
    without the prompt-reader role could read on this page the verbatim briefs
    that ``/metrics/schedules`` withholds from them. The executive cut
    (``exec_costs``) whitelists its fields and drops the schedules entirely,
    so it never leaked.
    """
    return for_org_viewer(await metrics.cost_report(session, f=f), can_read_prompts=reader)


# --------------------------------------------------------------------------- #
# Usage — every Copilot app
#
# These routes are the Usage Reporter pages (issue #13), which have always
# counted every app, so they take their own filter: the same slicers without the
# Cowork clause. Since phase 7b several routes above count every app too, and
# phase 7c added the coaching ones (:func:`get_every_app_filters`), so this is no
# longer the dividing line it was; what still separates the two filters is the
# default and what each page means by a row — a conversation here, and up there
# a conversation on the pages that widened or a Cowork task on the ones that
# did not.
# --------------------------------------------------------------------------- #
def get_app_filters(
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    user: list[str] | None = Query(default=None),
    department: list[str] | None = Query(default=None),
    manager: list[str] | None = Query(default=None),
    country: list[str] | None = Query(default=None),
    kind: list[str] | None = Query(default=None),
    app: list[str] | None = Query(default=None),
    include_excluded: bool = Query(default=False),
) -> AppFilter:
    return AppFilter(
        date_from=date_from,
        date_to=date_to,
        users=user or [],
        departments=department or [],
        managers=manager or [],
        countries=country or [],
        kinds=kind or [],
        apps=app or [],
        include_excluded=include_excluded,
    )


def _csv(name: str, header: list[str], rows: list[list]) -> StreamingResponse:
    """A CSV download, named with today's date so saved files don't collide."""
    filename = f"{name}-{date.today().isoformat()}.csv"
    return StreamingResponse(
        usage.csv_rows(header, rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@exec_router.get("/briefing")
async def get_exec_briefing(
    f: AppFilter = Depends(get_app_filters),
    session: AsyncSession = Depends(get_session),
):
    """A window against the window before it, in finished sentences.

    An executive route living down here with the Usage ones because it takes
    the app filter rather than the Cowork one: the briefing covers every
    Copilot app and keeps Cowork as one section of it. The Cowork half of the
    filter is derived inside :mod:`api.briefing`, so the route hands in one
    filter rather than two that could disagree about the same window.

    No wording from anybody's prompts reaches this route, and no model writes
    any of it, so there is nothing here for :func:`api.redact.for_org_viewer`
    to withhold: the payload is counts, app names and at most one department
    name, which has already been through the disclosure floor.
    """
    return await briefing.briefing(session, f=f)


@exec_router.get("/usage")
async def get_exec_usage(
    f: AppFilter = Depends(get_app_filters),
    session: AsyncSession = Depends(get_session),
):
    """The same every-Copilot-app report, with nobody named.

    The Overview shows every Copilot app above its Cowork section, and
    executives see that Overview too, so the figures need a route that is safe
    for them: :func:`api.usage.exec_app_filter` drops the person, department,
    manager and country slicers, and ``anonymous=True`` folds departments below
    the disclosure floor into one total instead of naming them.
    """
    return await usage.usage_report(
        session, f=usage.exec_app_filter(f), anonymous=True
    )


def get_source_comparison_filters(
    f: AppFilter = Depends(get_app_filters),
    office: list[str] | None = Query(default=None),
    chat_type: list[str] | None = Query(default=None),
    context: list[str] | None = Query(default=None),
) -> AppFilter:
    if f.kinds or chat_type or context:
        raise HTTPException(status_code=422, detail="Source comparison supports date, person, department, manager, country, office, app and test filters only.")
    return replace(f, offices=office or [])


@router.get("/source-comparison")
async def get_source_comparison(
    f: AppFilter = Depends(get_source_comparison_filters),
    session: AsyncSession = Depends(get_session),
):
    from api.observed_usage import source_comparison
    return await source_comparison(session, f)


@router.get("/source-comparison.csv")
async def get_source_comparison_csv(
    f: AppFilter = Depends(get_source_comparison_filters),
    session: AsyncSession = Depends(get_session),
    search: str = Query(default="", max_length=256),
    source_status: Literal["both", "audit_only", "history_only"] | None = Query(default=None),
):
    from api.observed_usage import source_comparison
    report = await source_comparison(session, f)
    fields = ("history", "audit", "both", "combined", "history_only", "audit_only", "content_available")
    if source_status and report["summary"][source_status] is None:
        raise HTTPException(status_code=422, detail="Source status cannot be filtered while source coverage is unavailable.")
    rows = []
    for row in report["apps"]:
        needle = search.strip().casefold()
        if needle not in row["label"].casefold() and needle not in row["app"].casefold():
            continue
        if source_status and not row[source_status]:
            continue
        label = row["label"]
        if label.lstrip().startswith(("=", "+", "-", "@")):
            label = "'" + label
        rows.append([label, *(row[field] for field in fields), report["mode"], report["revision"]])
    return _csv("copilot-source-comparison",
        ["App", "History prompts", "Audit prompts", "Both sources", "Combined prompts", "History only", "Audit only", "Text available", "Reporting mode", "Revision"], rows)


@router.get("/usage")
async def get_usage(
    f: AppFilter = Depends(get_app_filters),
    session: AsyncSession = Depends(get_session),
):
    """Use of every Copilot app: headline counts, per-app, monthly and by department."""
    return await usage.usage_report(session, f=f)


def get_adoption_app_filters(
    f: AppFilter = Depends(get_app_filters),
    office: list[str] | None = Query(default=None),
    chat_type: list[str] | None = Query(default=None),
) -> AppFilter:
    return replace(f, offices=office or [], chat_types=chat_type or [])


@router.get("/usage/app-trends")
async def get_app_trends(
    f: AppFilter = Depends(get_adoption_app_filters),
    session: AsyncSession = Depends(get_session),
):
    """Every Copilot app's monthly prompt and conversation counts."""
    return await usage.app_trends(session, f=f)


@router.get("/usage/app-trends/options")
async def get_app_trend_options(session: AsyncSession = Depends(get_session)):
    return await usage.app_trend_options(session)


@router.get("/usage/detail")
async def get_usage_detail(
    f: AppFilter = Depends(get_adoption_app_filters),
    session: AsyncSession = Depends(get_session),
):
    return await usage_detail.usage_detail(session, f)


@router.get("/usage/detail/options")
async def get_usage_detail_options(
    include_excluded: bool = False,
    session: AsyncSession = Depends(get_session),
):
    return await usage_detail.usage_options(session, include_excluded=include_excluded)


@router.get("/usage/detail/{table}.csv")
async def get_usage_detail_csv(
    table: Literal["apps", "users"],
    f: AppFilter = Depends(get_adoption_app_filters),
    session: AsyncSession = Depends(get_session),
):
    report = await usage_detail.usage_detail(session, f)
    if table == "apps":
        fields = ("app_name", "prompts", "conversations", "avg", "users", "last_use")
        header = ["App", "Prompts", "Conversations", "Avg per conversation", "Users", "Last use"]
    else:
        fields = ("name", "department", "prompts", "conversations", "avg", "days_since_last")
        header = ["User", "Department", "Prompts", "Conversations", "Avg per conversation", "Days since last"]

    def safe(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    return _csv(f"usage-by-{table}", header, [[safe(row[key]) for key in fields] for row in report[table]])


@router.get("/usage/people")
async def get_usage_people(
    f: AppFilter = Depends(get_app_filters),
    limit: int = Query(default=1000, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
):
    """Per-person use across every app. Org-gated: it names colleagues."""
    return await usage.usage_people(session, f=f, limit=limit, offset=offset)


@router.get("/usage/apps.csv")
async def get_usage_apps_csv(
    f: AppFilter = Depends(get_app_filters),
    session: AsyncSession = Depends(get_session),
):
    report = await usage.usage_report(session, f=f)
    return _csv(
        "copilot-usage-by-app",
        ["App", "Conversations", "Prompts", "People", "Share %", "First day", "Last day"],
        [
            [a["app_name"], a["conversations"], a["prompts"], a["people"],
             a["share_pct"], a["first_date"], a["last_date"]]
            for a in report["apps"]
        ],
    )


@router.get("/usage/people.csv")
async def get_usage_people_csv(
    f: AppFilter = Depends(get_app_filters),
    session: AsyncSession = Depends(get_session),
):
    """Every person in the selection, not just the page's first screenful.

    Uncapped on purpose: the page tells the reader the export has all of them,
    so a cap here would turn that into a false claim on exactly the tenants big
    enough to need the export. One row per person, so the size is the directory.
    """
    out = await usage.usage_people(session, f=f, limit=None, offset=0)
    return _csv(
        "copilot-usage-by-person",
        ["Name", "Job title", "Department", "Country", "Conversations", "Prompts",
         "Apps used", "Active days", "Cowork tasks", "Last used"],
        [
            [r["name"], r["job_title"], r["department"], r["country"],
             r["conversations"], r["prompts"], r["apps_used"], r["active_days"],
             r["cowork_conversations"], r["last_used_at"]]
            for r in out["rows"]
        ],
    )


@router.get("/where-used")
async def get_where_used(
    f: AppFilter = Depends(get_app_filters),
    session: AsyncSession = Depends(get_session),
):
    """Which Copilot surface people used, and where the directory says they work.

    No prompt wording and no identified person: surfaces, offices, countries
    and languages, as counts. There is no device, network or map location in
    anything we collect, and ``api/surfaces.py`` says so at length — the page
    repeats it in the reader's own words rather than implying otherwise.
    """
    return await surfaces.where_used(session, f=f)


@router.get("/where-used/locations")
async def get_where_used_locations(
    f: AppFilter = Depends(get_app_filters),
    office: list[str] | None = Query(default=None),
    chat_type: list[locations.ChatType] | None = Query(default=None),
    user_search: str | None = Query(default=None, max_length=256),
    session: AsyncSession = Depends(get_session),
):
    """The four location charts; their extra slicers stay on this page."""
    return await locations.locations(
        session, f=f, offices=office or [], chat_types=chat_type or [], user_search=user_search,
    )


@router.get("/leaderboards")
async def get_leaderboards(
    f: AppFilter = Depends(get_app_filters),
    limit: int = Query(default=leaderboards.DEFAULT_LIMIT, ge=5, le=200),
    chart_rankings: bool = False,
    session: AsyncSession = Depends(get_session),
):
    """Ranked departments, offices, managers and people.

    Organisation view only, and deliberately absent from ``exec_router``: a
    ranked list of named groups is the opposite of what the executive cut
    promises (``docs/consolidation.md`` → *Leaderboards*).
    """
    return await leaderboards.leaderboards(session, f=f, limit=limit, chart_rankings=chart_rankings)


@router.get("/where-used/{table}.csv")
async def get_where_used_csv(
    table: str,
    f: AppFilter = Depends(get_app_filters),
    session: AsyncSession = Depends(get_session),
):
    """One of the Where it's used tables as a CSV."""
    #: table → the field holding the group's name, and what to call that column.
    tables = {
        "surfaces": ("surface", "Surface"),
        "offices": ("office", "Office"),
        "countries": ("country", "Country"),
        "languages": ("language", "Language"),
    }
    if table not in tables:
        raise HTTPException(status_code=404, detail="No such table")
    key, title = tables[table]
    report = await surfaces.where_used(session, f=f)
    rows = report[table]
    if table == "surfaces":
        header = [title, "Conversations", "Prompts", "People", "Share %",
                  "First day", "Last day"]
        data = [
            [r["surface"], r["conversations"], r["prompts"], r["people"],
             r["share_pct"], r["first_date"], r["last_date"]]
            for r in rows
        ]
    elif table == "languages":
        header = [title, "Language tag", "Prompts", "People", "Share %"]
        data = [
            [r["language"], r["locale"], r["prompts"], r["people"], r["share_pct"]]
            for r in rows
        ]
    else:
        # Offices and countries are the same rollup the leaderboards use, so
        # they get the same columns rather than a second nearly-identical shape.
        header, data = leaderboards.rollup_csv(key, title, rows)
    return _csv(f"copilot-where-used-{table}", header, data)


@router.get("/leaderboards/{board}.csv")
async def get_leaderboard_csv(
    board: str,
    f: AppFilter = Depends(get_app_filters),
    limit: int = Query(default=leaderboards.DEFAULT_LIMIT, ge=5, le=200),
    session: AsyncSession = Depends(get_session),
):
    """One leaderboard as a CSV.

    The people board is not here on purpose: it is the same rows the Usage
    page's per-person export already sends, uncapped, at
    ``/metrics/usage/people.csv``.
    """
    if board not in leaderboards.BOARDS:
        raise HTTPException(status_code=404, detail="No such leaderboard")
    boards = await leaderboards.leaderboards(session, f=f, limit=limit)
    header, rows = leaderboards.board_csv(board, boards[board])
    return _csv(f"copilot-leaderboard-{board}", header, rows)


@router.get("/laggards")
async def get_laggards(
    f: AppFilter = Depends(get_app_filters),
    limit: int = Query(default=1000, ge=1, le=5000),
    session: AsyncSession = Depends(get_session),
):
    """Licence holders with nothing recorded in the selection.

    Organisation view only, like the leaderboards and for the same reason: it
    is a list of named colleagues. There is deliberately no executive version —
    an executive cut of "who used nothing" is a list of names with the numbers
    taken off.
    """
    return await laggards.laggards(session, f=f, limit=limit)


@router.get("/laggards/people.csv")
async def get_laggards_people_csv(
    f: AppFilter = Depends(get_app_filters),
    session: AsyncSession = Depends(get_session),
):
    """Every unused licence in the selection, not just the page's first screenful."""
    report = await laggards.laggards(session, f=f, limit=None)
    header, rows = laggards.laggards_csv(report)
    return _csv("copilot-unused-licences", header, rows)


@router.get("/laggards/{group}.csv")
async def get_laggards_group_csv(
    group: str,
    f: AppFilter = Depends(get_app_filters),
    session: AsyncSession = Depends(get_session),
):
    """Unused licences by department or by office, as a CSV."""
    #: group → the field holding the group's name, and what to call that column.
    groups = {"departments": ("department", "Department"), "offices": ("office", "Office")}
    if group not in groups:
        raise HTTPException(status_code=404, detail="No such table")
    key, title = groups[group]
    report = await laggards.laggards(session, f=f, limit=1)
    header, rows = laggards.unused_group_csv(key, title, report[group])
    return _csv(f"copilot-unused-licences-{group}", header, rows)


@router.get("/findings/licences")
async def get_unused_licence_finding(
    f: AppFilter = Depends(get_app_filters),
    session: AsyncSession = Depends(get_session),
    reader: bool = Depends(prompt_reader),
):
    """The one thing on Wastage that counts every Copilot app.

    A route of its own rather than a row inside ``/metrics/findings``, for two
    reasons. Every row in ``findings`` is about a Cowork schedule, run or
    approval, and ``/metrics/findings`` is checked to come back unchanged when
    a Copilot Chat conversation arrives (``tests/test_app_filter.py`` →
    ``COWORK_ONLY_PATHS``) — a check worth keeping true rather than loosening.
    And this figure takes the every-app filter, which is the filter the
    Laggards page takes, so it lives down here beside it however the path
    reads.

    **Two slicers are dropped, and both for the same reason: this figure is
    about every Copilot app, and each of them would narrow it back to Cowork
    without saying so.**

    The *Copilot app* chooser is hidden on Wastage because the page cannot
    honour it, so a choice carried in from Usage must not quietly turn this
    into "licence holders who used no Copilot Chat" — a different and much
    larger number.

    The *Task type* chooser is worse, because it is not hidden: it sits in the
    bar on every page. It reads Cowork's ``conversation_insights.kind``, and
    every other app's conversations have no insight row, so they come through
    ``coalesce(..., "typed")`` (:meth:`api.usage.AppFilter.conditions`).
    Choosing "Scheduled run" would therefore count a person who asks Copilot
    Chat something every day as a licence nobody is using — making this card
    contradict the sentence printed on it. Nothing else on Wastage honours it
    either: ``/metrics/findings`` filters on the four person slicers alone
    (:func:`api.metrics._owner_conditions`), so dropping it here is what keeps
    one page telling one story.

    Both are the filter-that-looks-applied ``docs/parity.md`` row 33 forbids,
    and the *Licences* section further down this module drops the same pair for
    the same reason. The person slicers and the dates are kept: narrowing the
    page to Finance should narrow this to Finance.
    """
    every_app = replace(f, apps=[], kinds=[])
    # ``limit=0`` because this finding is counts and never names — the people
    # are on Laggards & pairs. The rest of the report is what it is shaped
    # from: the licence denominator and the per-department rollup.
    report = await laggards.laggards(session, f=every_app, limit=0)
    return for_org_viewer(
        laggards.unused_licence_finding(report), can_read_prompts=reader
    )


@router.get("/coaching-pairs")
async def get_coaching_pairs(
    f: AppFilter = Depends(get_adoption_app_filters),
    group_by: str = Query(default="department"),
    metric: laggards.PairMeasure = Query(default="conversations"),
    find_user: str = Query(default="", max_length=120),
    session: AsyncSession = Depends(get_session),
):
    """Quiet people matched with a busy colleague in the same group."""
    if group_by not in laggards.GROUPINGS:
        raise HTTPException(status_code=404, detail="No such grouping")
    return await laggards.coaching_pairs(
        session, f=f, group_by=group_by, metric=metric, find_user=find_user,
    )


@router.get("/coaching-pairs.csv")
async def get_coaching_pairs_csv(
    f: AppFilter = Depends(get_adoption_app_filters),
    group_by: str = Query(default="department"),
    metric: laggards.PairMeasure = Query(default="conversations"),
    find_user: str = Query(default="", max_length=120),
    session: AsyncSession = Depends(get_session),
):
    """Every suggested pair, flat, one row each."""
    if group_by not in laggards.GROUPINGS:
        raise HTTPException(status_code=404, detail="No such grouping")
    report = await laggards.coaching_pairs(
        session, f=f, group_by=group_by, metric=metric, find_user=find_user,
    )
    header, rows = laggards.pairs_csv(report)
    return _csv(f"copilot-coaching-pairs-{group_by}", header, rows)


# --------------------------------------------------------------------------- #
# Licences
#
# Tenant-wide subscription seats, which is why these three take the shared
# filter and use only its dates. Microsoft reports seats for the tenant, not
# per person, so the person, department, manager, country, task-type and app
# slicers have nothing here to apply to. They are accepted and ignored — the
# filter bar is one shared control and dropping them would 422 the page the
# moment somebody arrived from Usage with a department chosen — and the page
# says in its own words which of them it honoured.
# --------------------------------------------------------------------------- #
@router.get("/licences")
async def get_licences(
    f: AppFilter = Depends(get_app_filters),
    session: AsyncSession = Depends(get_session),
):
    """Seats bought, handed out and spare, day by day. Org-gated: it is a cost."""
    return await licences.licence_report(session, date_from=f.date_from, date_to=f.date_to)


@router.get("/licences/history.csv")
async def get_licences_history_csv(
    f: AppFilter = Depends(get_app_filters),
    session: AsyncSession = Depends(get_session),
):
    """One row per day in the window, summed across the day's subscriptions."""
    report = await licences.licence_report(
        session, date_from=f.date_from, date_to=f.date_to
    )
    header, rows = licences.licence_history_csv(report)
    return _csv("copilot-licences", header, rows)


@router.get("/licences/subscriptions.csv")
async def get_licences_subscriptions_csv(
    f: AppFilter = Depends(get_app_filters),
    session: AsyncSession = Depends(get_session),
):
    """Each subscription on the latest day in the window."""
    report = await licences.licence_report(
        session, date_from=f.date_from, date_to=f.date_to
    )
    header, rows = licences.subscriptions_csv(report)
    return _csv("copilot-subscriptions", header, rows)


@router.get("/use-cases")
async def get_use_cases(
    f: TaskFilter = Depends(get_every_app_filters),
    session: AsyncSession = Depends(get_session),
    reader: bool = Depends(prompt_reader),
):
    """The use-case catalogue with usage in the selection, across every app."""
    return for_org_viewer(await metrics.use_case_catalogue(session, f=f), can_read_prompts=reader)


@router.get("/use-cases/{use_case_id}")
async def get_use_case(
    use_case_id: str,
    f: TaskFilter = Depends(get_every_app_filters),
    session: AsyncSession = Depends(get_session),
    reader: bool = Depends(prompt_reader),
):
    detail = await metrics.use_case_detail(session, use_case_id, f=f)
    if detail is None:
        raise HTTPException(status_code=404, detail="Use case not found")
    return for_org_viewer(detail, can_read_prompts=reader)


@router.get("/opportunities")
async def get_opportunities(
    include_dismissed: bool = Query(default=False),
    session: AsyncSession = Depends(get_session),
    reader: bool = Depends(prompt_reader),
):
    """Organisation-wide: candidates aren't sliced by the filters.

    Redacted like every other organisation page. It was not, and it carries
    wording: each opportunity's evidence holds ``example_briefs``, the verbatim
    opening prompts of up to three people (``worker/opportunities.py``), so a
    viewer without the prompt-reader role could read on this page what every
    other page withholds from them.
    """
    return for_org_viewer(
        await metrics.opportunities_list(session, include_dismissed=include_dismissed),
        can_read_prompts=reader,
    )


@router.get("/patterns")
async def get_patterns(
    f: TaskFilter = Depends(get_every_app_filters),
    session: AsyncSession = Depends(get_session),
):
    return await metrics.patterns(session, f=f)


@router.get("/analysis")
async def get_analysis(
    # Every Copilot app since phase 7c: this is the organisation Prompt quality
    # page, and a prompt typed into Copilot Chat is now scored on the four
    # levers it can have, so the page that reports those scores has to count
    # them or the judging is paid for and never read. It takes the app slicer
    # with the widening, so a reader who wants the Cowork-only figure the page
    # used to show can still choose Cowork and get exactly that.
    f: TaskFilter = Depends(get_every_app_filters),
    session: AsyncSession = Depends(get_session),
    reader: bool = Depends(prompt_reader),
):
    """Brief scores and use cases across the filtered conversations.

    No outcome tally, on any app. How a task turned out was read from what
    Copilot reported back, and no reply is stored
    (``docs/specs/prompts-only-retention.md``), so ``outcomes`` and
    ``completed_pct`` come back null — *not measured*, rather than a tally of
    nothing that would read as work that never completed.
    """
    return for_org_viewer(await metrics.analysis_report(session, f=f), can_read_prompts=reader)


@router.get("/personal/{user_id}/comparison")
async def get_personal_comparison(user_id: str, session: AsyncSession = Depends(get_session)):
    """A named person's comparison — org-gated like /personal."""
    return await metrics.personal_comparison(session, user_id)


@router.get("/personal/{user_id}/analysis")
async def get_personal_analysis(user_id: str, session: AsyncSession = Depends(get_session),
    reader: bool = Depends(prompt_reader)):
    """A named person's coaching — org-gated for the same reason as /personal."""
    return for_org_viewer(await metrics.personal_analysis(session, user_id), can_read_prompts=reader)


@router.get("/personal/{user_id}")
async def get_personal(user_id: str, session: AsyncSession = Depends(get_session),
    reader: bool = Depends(prompt_reader)):
    """A named person's activity — an organisation tool, not a personal one.

    It takes an arbitrary user id, so it must stay behind the gate. The
    signed-in person's own view is ``/metrics/me/summary``, which takes no id.
    """
    return for_org_viewer(await metrics.personal(session, user_id), can_read_prompts=reader)


# --------------------------------------------------------------------------- #
# Personal view
#
# Every route here scopes to the signed-in person using the object ID carried in
# their token. There is deliberately no "which user?" parameter: if the caller
# could name the user, any viewer could read anyone's tasks by editing a URL.
# --------------------------------------------------------------------------- #
async def _me_user_id(user: CurrentUser, session: AsyncSession) -> str:
    """The person this personal view belongs to, or 404.

    Normally the Entra object ID from the token. The exceptions are a local
    account given a view or bound to a demo persona, resolved in
    :func:`api.auth`. The caller still cannot name anyone.
    """
    me = await personal_view_user_id(user, session)
    if not me:
        if user.oid:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Administrators don't see reporting data. Ask for the "
                    "organisation-view group if you need it."
                ),
            )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                "There is no personal view for this account. Sign in with your "
                "work account to see your own Cowork tasks."
            ),
        )
    return me


async def _me_filters(
    user: CurrentUser, base: TaskFilter, session: AsyncSession
) -> TaskFilter:
    """Narrow the shared slicers down to just this person.

    ``users`` is overwritten — never extended — so the personal view can only
    ever narrow, not widen.
    """
    base.users = [await _me_user_id(user, session)]
    return base


async def _me_every_app_filters(
    user: CurrentUser, base: TaskFilter, session: AsyncSession
) -> TaskFilter:
    """The same narrowing to this person, across every Copilot app.

    One route uses this — ``/metrics/me/tasks``, the person's own conversation
    list — and it exists to close a real scope mismatch rather than for the
    sake of symmetry. The single-conversation route beside it,
    ``/metrics/me/tasks/{conversation_id}``, carries no filter at all: it checks
    ownership and then reads the conversation, so it has always returned a
    Copilot Chat conversation of yours quite happily. While the list route was
    Cowork-only, *Your coaching* could therefore link you to one of your own
    conversations that was nowhere in your own list — a link that works from one
    page and a row that does not exist on another, for no reason a reader could
    see. Since phase 7c the coaching above it covers every app, so the list
    does too and the two agree.

    The rest of the personal view deliberately stays Cowork, and each route
    below says so where it is not obvious: a chat conversation has no schedule,
    no tool run and no credit to report.
    """
    base.users = [await _me_user_id(user, session)]
    base.cowork_only = False
    return base


@me_router.get("/summary")
async def get_my_summary(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """This person's own Cowork activity, with organisation figures alongside.

    Cowork only, and not widened in phase 7c: these are the counts the Cowork
    half of *Your coaching* is built from — tasks, schedules, how often work
    completed — and every one of them is an answer only a handed-over task has.
    """
    return await metrics.personal(session, await _me_user_id(user, session))


@me_router.get("/comparison")
async def get_my_comparison(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """You, your team and your organisation, and what each uses Copilot for.

    Every Copilot app since phase 7c, like the coaching it sits under: the
    groups are people with any Copilot conversation, the brief score and levers
    each group is compared on count every app, and so do the use-case boards.
    The two rows that are about handed-over work — tasks per person and credits
    per task — stay Cowork figures, because a credit is charged to a Cowork task
    and nothing else charges one (:func:`api.metrics.personal_comparison`).
    """
    return await metrics.personal_comparison(session, await _me_user_id(user, session))


@me_router.get("/use-cases/{use_case_id}/suggested-prompt")
async def get_suggested_prompt(
    use_case_id: str,
    _: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """A reusable, de-identified brief for a use case, drawn from everyone's best briefs."""
    try:
        out = await metrics.suggested_prompt(session, use_case_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if out is None:
        raise HTTPException(status_code=404, detail="Use case not found")
    return out


@me_router.get("/costs")
async def get_my_costs(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """This person's estimated credits, with the organisation's per person.

    Cowork only, and not widened in phase 7c: the credit pot is scaled to the
    Cowork service total before it is shared out (``worker/costs.py``), so a
    wider denominator would thin every Cowork task's estimate by however much
    chat the person also did.
    """
    return await metrics.personal_costs(session, await _me_user_id(user, session))


@me_router.get("/analysis")
async def get_my_analysis(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """This person's prompt-quality coaching, with organisation averages alongside.

    Every Copilot app since phase 7c — no longer delegation coaching alone — so
    a prompt somebody typed into Copilot Chat is coached on the four levers it
    can have (``docs/brief-quality.md``). The person is still taken from the
    token and never from the query string, which is why this route has no filter
    dependency at all: :func:`api.metrics.personal_analysis` builds both the
    person's filter and the organisation's.
    """
    return await metrics.personal_analysis(session, await _me_user_id(user, session))


@me_router.get("/daily")
async def get_my_daily(
    user: CurrentUser = Depends(get_current_user),
    f: TaskFilter = Depends(get_filters),
    session: AsyncSession = Depends(get_session),
):
    """*Your tasks over time* — Cowork, and deliberately so.

    This is the one route here where staying narrow is not obvious, because a
    chat conversation does have a date and would happily appear on a daily
    series. It is Cowork because of what the page does with it: *Your tasks over
    time* sits beside the new *Your prompts over time*, and the pair is only
    worth drawing if one of them is the work you handed over and the other is
    everything you typed (``docs/specs/phase-7-every-app.md`` → *Your
    coaching*). Widening this one would draw the same line twice.
    """
    return await metrics.daily(session, f=await _me_filters(user, f, session))


@me_router.get("/tools")
async def get_my_tools(
    user: CurrentUser = Depends(get_current_user),
    f: TaskFilter = Depends(get_filters),
    session: AsyncSession = Depends(get_session),
):
    """Which tools and models Cowork used on this person's behalf.

    Cowork only, and nothing to widen: the rows come from the Purview audit
    record of a Cowork run. Nothing reaches for a file or runs a model on your
    behalf when you type a question into Copilot Chat, so there is no row an
    every-app version of this would find.
    """
    return await metrics.tools_report(session, f=await _me_filters(user, f, session))


@me_router.get("/tasks")
async def get_my_tasks(
    user: CurrentUser = Depends(get_current_user),
    f: TaskFilter = Depends(get_filters),
    limit: int = Query(default=1000, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
    search: str | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
):
    """Every Copilot conversation of this person's own.

    The one personal route that widened in phase 7c, and
    :func:`_me_every_app_filters` says why: the coaching above this list covers
    every app, and the detail route beside it never had a filter, so a
    Cowork-only list was the odd one out and could hide a conversation the page
    linked to.
    """
    return await metrics.tasks_table(
        session,
        f=await _me_every_app_filters(user, f, session),
        limit=limit,
        offset=offset,
        search=search,
    )


@me_router.get("/schedules")
async def get_my_schedules(
    user: CurrentUser = Depends(get_current_user),
    f: TaskFilter = Depends(get_filters),
    session: AsyncSession = Depends(get_session),
):
    """This person's recognised schedules. Cowork only, with nothing to widen:
    a schedule is a brief Cowork re-runs, and a chat turn is never re-run."""
    return await metrics.schedules_list(
        session, f=await _me_filters(user, f, session), include_repeated=False
    )


@me_router.get("/schedules/{schedule_id}")
async def get_my_schedule(
    schedule_id: str,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    me = await _me_user_id(user, session)
    if await metrics.schedule_owner(session, schedule_id) != me:
        raise HTTPException(status_code=404, detail="Schedule not found")
    return await metrics.schedule_detail(session, schedule_id)


@me_router.get("/findings")
async def get_my_findings(
    user: CurrentUser = Depends(get_current_user),
    f: TaskFilter = Depends(get_filters),
    session: AsyncSession = Depends(get_session),
):
    """This person's wastage findings. Cowork only, with nothing to widen: every
    finding is about a schedule or an approval nobody gave, and both are things
    only a handed-over task has (``docs/specs/phase-7-every-app.md`` →
    *Non-goals*). A run that found nothing is no longer among them — that was
    read from Copilot's reply (``docs/specs/prompts-only-retention.md``)."""
    return await metrics.findings_list(session, f=await _me_filters(user, f, session))


@me_router.get("/tasks/{conversation_id}")
async def get_my_task_detail(
    conversation_id: str,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """One of this person's own tasks.

    The id names a task rather than a user, but it is still somebody's data, so
    ownership is confirmed against the token before anything is returned —
    otherwise guessing ids would read other people's tasks. A task that exists
    but belongs to someone else answers exactly like one that does not.
    """
    me = await _me_user_id(user, session)
    if await metrics.task_owner(session, conversation_id) != me:
        raise _not_found()
    detail = await metrics.task_detail(session, conversation_id)
    if detail is None:
        raise _not_found()
    return detail


def _coaching_tip_hash(tip: str | None) -> str | None:
    """A short fingerprint of a coaching tip's exact wording.

    Both halves of "Was this tip useful?" go through this one function on
    purpose: the answer is written with the hash of the tip it was given for,
    and read back only while that hash still matches. Two copies of the same
    hashing would drift, and the day they drifted every stored answer would
    quietly vanish from the page.

    16 hex characters — 64 bits of the digest. This only has to answer "is this
    still the tip that was answered about?", so a full 64-character hash would
    be 48 characters of row nobody will ever compare. It is the same length,
    and for the same reason, as ``branding_asset.etag``.

    Returns ``None`` when there is no tip, which is not a hash anything can
    match: a task whose tip has gone has nothing on screen to answer about.
    """
    tip = (tip or "").strip()
    if not tip:
        return None
    return hashlib.sha256(tip.encode("utf-8")).hexdigest()[:16]


@me_router.put("/tasks/{conversation_id}/coaching-feedback")
async def put_my_coaching_feedback(
    conversation_id: str,
    body: CoachingFeedbackIn,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """"Was this tip useful?" on one of this person's own coached tasks.

    Ownership is confirmed against the token first, like
    :func:`get_my_task_detail`, so somebody else's task answers exactly as a
    task that does not exist. A task with no coaching tip answers the same way:
    an answer about a tip that was never written is a bug in whatever sent it,
    not something to store quietly and puzzle over later.

    One row per person per task, so answering again changes the answer. The hash
    of the tip is stored with it — see :class:`shared.models.CoachingFeedback`
    for why — and the commit is explicit because this route, unlike the reads
    around it, leaves something behind.
    """
    me = await _me_user_id(user, session)
    if await metrics.task_owner(session, conversation_id) != me:
        raise _not_found()
    tip = await session.scalar(
        select(ConversationAnalysis.coaching_tip).where(
            ConversationAnalysis.conversation_id == conversation_id,
            ConversationAnalysis.legacy_basis.is_(None),
        )
    )
    tip = (tip or "").strip()
    if not tip:
        raise _not_found()

    row = await session.get(CoachingFeedback, (conversation_id, me))
    if row is None:
        row = CoachingFeedback(conversation_id=conversation_id, user_id=me)
        session.add(row)
    row.useful = body.useful
    row.tip_hash = _coaching_tip_hash(tip)
    await session.commit()
    # ``answered_at`` is set by the database (server_default/onupdate), so it is
    # read back rather than guessed at from the application's own clock.
    await session.refresh(row)
    return {
        "conversation_id": conversation_id,
        "useful": row.useful,
        "answered_at": row.answered_at.isoformat() if row.answered_at else None,
    }


@me_router.get("/coaching-feedback")
async def get_my_coaching_feedback(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Every answer this person has given, so the control can show its own state.

    Its own route rather than a field on ``/metrics/me/analysis``: that one
    query already carries every coached task with its levers, tips and
    organisation averages, and a thumbs-up is the one thing on the page that
    changes while the page is open.

    **An answer to a tip that has since been re-worded is not returned.** The
    judge re-runs whenever the model or its prompt changes, so the tip under a
    task can come back saying something different; carrying the old Yes or No
    forward would show a verdict on words nobody has read. The stored hash is
    compared against the tip as it stands now, and a row that no longer matches
    reads as unanswered — the honest state, and the only reason the hash is
    stored at all. The row itself is kept: it is still a true record of what
    somebody thought of the tip they were actually given.

    A row whose hash is ``NULL`` is returned. Nothing writes one today, and
    hiding an answer whose wording is simply unknown would throw away
    something a person said.

    The join to the analysis is deliberately an outer one, so the hash
    comparison is the only thing that decides what comes back. An inner join
    would quietly withhold an answer whose analysis row had gone for some
    reason that has nothing to do with the wording, by a route nothing here
    documents — and that answer could never reappear.
    """
    me = await _me_user_id(user, session)
    rows = await session.execute(
        select(
            CoachingFeedback.conversation_id,
            CoachingFeedback.useful,
            CoachingFeedback.tip_hash,
            ConversationAnalysis.coaching_tip,
        )
        .outerjoin(
            ConversationAnalysis,
            ConversationAnalysis.conversation_id == CoachingFeedback.conversation_id,
        )
        .where(CoachingFeedback.user_id == me)
        .order_by(CoachingFeedback.conversation_id)
    )
    return {
        "feedback": [
            {"conversation_id": conversation_id, "useful": bool(useful)}
            for conversation_id, useful, tip_hash, tip in rows
            if tip_hash is None or tip_hash == _coaching_tip_hash(tip)
        ]
    }


@router.get("/frustration")
async def get_frustration(
    f: TaskFilter = Depends(get_every_app_filters),
    finding: Literal["all", "frustration", "correction", "not_assessable"] = "all",
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
):
    from api.frustration import report
    return await report(session, f, finding=finding, limit=limit, offset=offset)


@me_router.get("/frustration")
async def get_my_frustration(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    from api.frustration import report
    return await report(session, TaskFilter(users=[await _me_user_id(user, session)], cowork_only=False), personal=True)


@exec_router.get("/frustration")
async def get_exec_frustration(
    f: TaskFilter = Depends(get_every_app_filters),
    session: AsyncSession = Depends(get_session),
):
    from api.frustration import executive
    anonymous = replace(f, users=[], exclude_users=[], departments=[], managers=[], countries=[], apps=[])
    return await executive(session, anonymous, min_group=await metrics.min_group_size(session))
