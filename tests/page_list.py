"""Every page in the product, and the requests it makes when it opens.

One list, in one place, because two things need it and they must not disagree:
``tests/pages_on_postgres.py`` opens every page against a real PostgreSQL to
prove none of them is built on SQL that only SQLite tolerates, and the scale
harness times every page against a full tenant. A page added to one copy and
not the other is a page nobody checks, which is how the Usage page's PostgreSQL
failure survived a green build.

Named the way the product's own navigation names them, in the navigation's
order, so a report built from this list reads like the menu rather than like a
routing table. ``page_request_url`` fills ``{filters}`` with the filter bar's query string —
empty when the page opens unfiltered — and ``{persona}`` with the directory id
of the person whose coaching is being looked at.
"""
from __future__ import annotations

PAGES: list[tuple[str, list[str]]] = [
    ("Your coaching", [
        "/metrics/me/summary",
        "/metrics/me/tasks?limit=1000",
        "/metrics/me/daily",
        "/metrics/me/tools",
        "/metrics/me/schedules",
        "/metrics/me/findings",
        "/metrics/me/analysis",
        "/metrics/me/frustration",
        "/metrics/me/costs",
        "/metrics/me/comparison",
        "/metrics/me/coaching-feedback",
    ]),
    ("Overview", [
        "/metrics/summary{filters}",
        "/metrics/daily{filters}",
        "/metrics/breakdown{filters}",
        "/metrics/usage{filters}",
    ]),
    # The same screen as above, as somebody with the executive view and not the
    # organisation view sees it: ``OverviewPage.tsx`` swaps the whole prefix to
    # ``/metrics/exec`` for them. Listed separately because those are different
    # routes running different queries — ``/metrics/exec/usage`` goes through
    # ``usage.exec_app_filter`` and folds small groups together — and the Usage
    # page's PostgreSQL failure was in exactly that module. A page nobody opens
    # in the check is a page the check does not cover.
    ("Overview (executive view)", [
        "/metrics/exec/summary{filters}",
        "/metrics/exec/daily{filters}",
        "/metrics/exec/breakdown{filters}",
        "/metrics/exec/usage{filters}",
    ]),
    ("Executive briefing", ["/metrics/exec/briefing{filters}"]),
    ("Adoption", [
        "/metrics/exec/adoption{filters}",
        "/metrics/exec/frustration{filters}",
        "/metrics/exec/summary{filters}",
        "/metrics/exec/breakdown{filters}",
    ]),
    ("Cost summary", ["/metrics/exec/costs{filters}"]),
    ("Usage", ["/metrics/usage/detail{filters}", "/metrics/usage/detail/options"]),
    ("Where it's used", ["/metrics/where-used/locations{filters}"]),
    # Task-type/context filters are intentionally unsupported here. Their
    # rejection and supported comparison filters have dedicated regressions.
    ("Source comparison", ["/metrics/source-comparison"]),
    ("Leaderboards", ["/metrics/leaderboards?limit=20&chart_rankings=true{filters}"]),
    ("Laggards", ["/metrics/laggards{filters}"]),
    ("Coaching pairs", [
        "/metrics/usage/app-trends/options",
        "/metrics/coaching-pairs?group_by=department&metric=prompts{filters}",
    ]),
    ("Conversations", ["/metrics/tasks{filters}"]),
    ("Frustrated prompts", ["/metrics/frustration{filters}"]),
    ("Prompt quality", ["/metrics/analysis{filters}"]),
    ("People coaching", ["/metrics/personal/{persona}/analysis"]),
    ("Use cases", ["/metrics/use-cases{filters}"]),
    ("Opportunities", ["/metrics/opportunities"]),
    ("Patterns", ["/metrics/patterns{filters}"]),
    ("Cost", ["/metrics/costs{filters}"]),
    ("Licences", ["/metrics/licences{filters}"]),
    ("Tools & models", ["/metrics/tools{filters}"]),
    ("Schedules", ["/metrics/schedules{filters}"]),
    ("Wastage", [
        "/metrics/findings{filters}",
        "/metrics/findings/licences{filters}",
    ]),
    ("Tenant users", ["/metrics/users"]),
    ("Administration", ["/admin/overview"]),
    ("Run history", ["/admin/run-history"]),
    ("Backfill", [
        "/admin/backfill/coverage",
        "/admin/backfill/progress",
        "/admin/backfill/history",
    ]),
    ("About", ["/metrics/freshness", "/metrics/about"]),
]


def page_request_url(path: str, *, filters: str, persona: str) -> str:
    """Fill the request template without losing any fixed page parameters."""
    if filters and "?" in path:
        filters = "&" + filters.removeprefix("?")
    return path.format(filters=filters, persona=persona)
