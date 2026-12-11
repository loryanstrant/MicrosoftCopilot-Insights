"""Who is getting the most out of Copilot: departments, offices, managers, people.

The Usage Reporter's *Leaderboards* page (issue #13, ``docs/parity.md``), and
like that page it counts **every** Copilot app rather than Cowork alone.

Two things are deliberate about it.

**It is organisation-view only, and never appears on an executive page**
(``docs/consolidation.md`` → *Leaderboards*). A ranked list of named groups is
the opposite of the executive cut's promise, which is totals with nobody named
and small groups folded together. The route is gated accordingly; nothing here
folds a small group, because the viewer who can open it can already see every
person by name on the Usage page.

**Every board carries its group's own adoption, not just a raw total.** A
department of 200 will out-rank a department of 8 on conversations whatever
either does with Copilot, so a board ranked only by volume is a board ranked by
headcount. Each row also carries conversations per person and the share of that
group's licence holders who used anything, which is the figure that actually
answers "who is getting the most out of it".
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import case, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from api.usage import AppFilter, never_blank, rollup, usage_people
from shared.db import gather_reads
from shared.models import EntraUser

#: How many rows a board shows. The page asks for its own; this is the default.
DEFAULT_LIMIT = 20
GROUP_CHART_LIMIT = 10
PEOPLE_CHART_LIMIT = 15

#: Said in full on the page.
NO_OFFICE = "No office recorded"
NO_MANAGER = "No manager recorded"


async def leaderboards(
    session: AsyncSession, *, f: AppFilter, limit: int = DEFAULT_LIMIT,
    chart_rankings: bool = False,
) -> dict[str, Any]:
    """The four boards, each already ranked, each cut to ``limit`` rows.

    The manager board is grouped by the manager's **id**, not their name: two
    people in a tenant can share a display name, and grouping by the name would
    merge two unrelated teams into one row and then rank it above both.

    A manager's board row is their *team's* use — their direct reports' — and
    not their own. Their own activity sits under their own manager, one row up.
    Said plainly on the page, because the alternative reading ("my manager
    barely uses it") is the wrong one and reads as an accusation.
    """
    manager = aliased(EntraUser)
    # The manager's own directory row is what makes them a group: with it we
    # group by their id and show their name, and without it there is nobody to
    # name, so the row is one honest "no manager recorded" rather than a
    # scattering of unlabelled ids.
    manager_key = case((manager.user_id.is_not(None), manager.user_id), else_=NO_MANAGER)
    # Four questions, none of which needs another's answer — the people board
    # is a different query (:func:`usage_people`) over the same conversations,
    # and each rollup groups by its own directory attribute untouched by the
    # other three — so the page now waits for the slowest of them rather than
    # their sum (issue #93).
    reads = [
        lambda s: rollup(s, f, never_blank(EntraUser.department), key="department"),
        lambda s: rollup(
            s,
            f,
            never_blank(EntraUser.office_location, unknown=NO_OFFICE),
            key="office",
        ),
        lambda s: rollup(
            s,
            f,
            manager_key,
            display=func.coalesce(
                func.nullif(func.trim(manager.display_name), ""), manager_key
            ),
            join=(manager, manager.user_id == EntraUser.manager_id),
            key="manager",
            id_key="manager_id",
        ),
        lambda s: usage_people(s, f=f, limit=limit),
    ]
    if chart_rankings:
        reads.append(lambda s: usage_people(s, f=f, limit=PEOPLE_CHART_LIMIT, rank_by="prompts"))
    departments, offices, managers, people, *extra = await gather_reads(session, *reads)
    report = {
        "departments": departments[:limit],
        "offices": offices[:limit],
        "managers": managers[:limit],
        "people": people["rows"],
        "totals": {
            "departments": len(departments),
            "offices": len(offices),
            "managers": len(managers),
            "people": people["total"],
        },
        "limit": limit,
    }
    if chart_rankings:
        # Rank the full group set before applying the chart cap. The table
        # and its CSV stay ranked and capped by conversations as before.
        def by_prompts(rows, name):
            return sorted(rows, key=lambda row: (-row["prompts"], row[name]))[:GROUP_CHART_LIMIT]

        report["by_prompts"] = {
            "departments": by_prompts(departments, "department"),
            "offices": by_prompts(offices, "office"),
            "managers": by_prompts(managers, "manager_id"),
            "people": extra[0]["rows"],
        }
    return report


#: The boards a CSV export can ask for: the field holding the group's name, and
#: what that column is called in the file.
#:
#: The people board is deliberately absent. It is the same rows the Usage page
#: already exports at ``/metrics/usage/people.csv`` without a row cap, and a
#: second copy of them cut to twenty would be a worse export of the same thing.
BOARDS: dict[str, tuple[str, str]] = {
    "departments": ("department", "Department"),
    "offices": ("office", "Office"),
    "managers": ("manager", "Manager"),
}

#: The columns every rollup shares, after the one naming the group.
ROLLUP_COLUMNS = [
    "People who used Copilot",
    "Licence holders",
    "Adoption %",
    "Conversations",
    "Conversations per person",
    "Prompts",
    "Apps used",
    "Last used",
]


def rollup_csv(
    key: str, first_column: str, rows: list[dict[str, Any]]
) -> tuple[list[str], list[list]]:
    """Any :func:`api.usage.rollup` result as a CSV header and its rows.

    Shared with the Where it's used page's office and country tables, which are
    the same rollup asked a different question.
    """
    return [first_column, *ROLLUP_COLUMNS], [
        [
            r[key],
            r["people"],
            r["licensed"],
            r["adoption_pct"],
            r["conversations"],
            r["conversations_per_person"],
            r["prompts"],
            r["apps_used"],
            r["last_used_at"],
        ]
        for r in rows
    ]


def board_csv(board: str, rows: list[dict[str, Any]]) -> tuple[list[str], list[list]]:
    """One leaderboard as a CSV header and its rows."""
    key, first_column = BOARDS[board]
    return rollup_csv(key, first_column, rows)
