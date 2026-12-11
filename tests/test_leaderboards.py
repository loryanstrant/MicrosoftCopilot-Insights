"""Leaderboards rank groups without ranking them by headcount.

Two things here are easy to get wrong and impossible to spot afterwards from
the page. A board ranked on volume alone is a board ranked on how many people
are in each group, so every row carries its own adoption and its own
conversations per person. And the manager board is grouped on the manager's
id, never their name: two people in a tenant can share a display name, and
grouping on the name merges two unrelated teams into one row and then ranks
that row above both of them.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone

import pytest

from api import leaderboards, usage
from api.leaderboards import NO_MANAGER
from api.usage import AppFilter
from shared.models import EntraUser, LicensedUser, Message
from tests._payloads import BIZCHAT
from worker.conversations import rebuild_conversations

AT = datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc)


async def _conversation(
    session, conversation_id: str, *, user_id: str, at: datetime = AT, prompts: int = 1
) -> None:
    # Copilot's reply is never retained (docs/specs/prompts-only-retention.md).
    # ``prompts`` already names how many prompt rows this conversation needs,
    # so there is no reply to drop a now-trivial pairing for: it was never one
    # reply per prompt in the counts below, only the prompts themselves.
    text = "What is our leave policy?"
    for i in range(prompts):
        session.add(
            Message(
                conversation_id=conversation_id,
                message_id=f"{conversation_id}-prompt{i}",
                user_id=user_id,
                kind="prompt",
                created_at=at + timedelta(minutes=i),
                text=text,
                text_length=len(text),
                word_count=len(text.split()),
                app_class=BIZCHAT,
                conversation_type="bizchat",
                locale="en-au",
                prompt_origin="typed",
            )
        )
    await session.flush()
    await rebuild_conversations(session, [conversation_id])


async def _directory(session) -> None:
    """Two managers who share a name, and somebody whose manager has left."""
    session.add_all(
        [
            EntraUser(user_id="mgr-1", display_name="Sam Patel", office_location="Melbourne"),
            EntraUser(user_id="mgr-2", display_name="Sam Patel", office_location="Sydney"),
            EntraUser(
                user_id="alice", display_name="Alice Nguyen", department="Finance",
                office_location="Melbourne", manager_id="mgr-1",
            ),
            EntraUser(
                user_id="bob", display_name="Bob Okafor", department="Sales",
                office_location="Sydney", manager_id="mgr-2",
            ),
            EntraUser(
                user_id="dana", display_name="Dana Reyes", department="Sales",
                office_location="Sydney", manager_id="mgr-2",
            ),
            # Their manager is not in the directory any more.
            EntraUser(
                user_id="erin", display_name="Erin Walsh", department="Sales",
                office_location="Sydney", manager_id="mgr-gone",
            ),
            LicensedUser(user_id="alice"),
            LicensedUser(user_id="bob"),
            LicensedUser(user_id="dana"),
            LicensedUser(user_id="erin"),
        ]
    )
    await session.flush()


async def _activity(session) -> None:
    await _directory(session)
    await _conversation(session, "chat-1", user_id="alice")
    await _conversation(session, "chat-2", user_id="bob")
    # Dana holds a licence and used nothing.
    await _conversation(session, "chat-3", user_id="erin")
    await session.commit()


@pytest.mark.asyncio
async def test_every_row_carries_its_own_adoption_not_just_a_total(session):
    """Sales out-ranks Finance on volume and is behind it on adoption. A board
    that showed only the volume would recommend exactly the wrong thing."""
    await _activity(session)

    boards = await leaderboards.leaderboards(session, f=AppFilter())
    depts = {d["department"]: d for d in boards["departments"]}
    assert [d["department"] for d in boards["departments"]] == ["Sales", "Finance"]

    assert depts["Sales"]["conversations"] == 2
    assert depts["Sales"]["people"] == 2
    assert depts["Sales"]["licensed"] == 3
    assert depts["Sales"]["adoption_pct"] == pytest.approx(66.7, abs=0.1)
    assert depts["Sales"]["conversations_per_person"] == 1

    assert depts["Finance"]["conversations"] == 1
    assert depts["Finance"]["licensed"] == 1
    assert depts["Finance"]["adoption_pct"] == 100


@pytest.mark.asyncio
async def test_two_managers_who_share_a_name_stay_two_rows(session):
    """Grouped on the name, Sam Patel's team and Sam Patel's team become one
    team of twice the size, ranked above either of the real ones."""
    await _activity(session)

    boards = await leaderboards.leaderboards(session, f=AppFilter())
    sams = [m for m in boards["managers"] if m["manager"] == "Sam Patel"]
    assert len(sams) == 2
    assert {m["manager_id"] for m in sams} == {"mgr-1", "mgr-2"}
    by_id = {m["manager_id"]: m for m in sams}
    assert by_id["mgr-1"]["conversations"] == 1
    assert by_id["mgr-1"]["licensed"] == 1
    # Dana is on Sam Patel's team, holds a licence and used nothing, so the
    # team's adoption is half even though its one active person was busy.
    assert by_id["mgr-2"]["conversations"] == 1
    assert by_id["mgr-2"]["licensed"] == 2
    assert by_id["mgr-2"]["adoption_pct"] == 50


@pytest.mark.asyncio
async def test_people_whose_manager_has_left_are_one_honest_row(session):
    """Keyed on the manager id alone they would be a scatter of rows labelled
    "No manager recorded", one per departed manager, each ranked separately."""
    await _activity(session)

    boards = await leaderboards.leaderboards(session, f=AppFilter())
    unmanaged = [m for m in boards["managers"] if m["manager"] == NO_MANAGER]
    assert len(unmanaged) == 1
    assert unmanaged[0]["manager_id"] == NO_MANAGER
    assert unmanaged[0]["conversations"] == 1  # Erin's


@pytest.mark.asyncio
async def test_the_boards_say_how_many_rows_they_are_not_showing(session):
    """A board cut to its top row must not read as "there is one department"."""
    await _activity(session)

    boards = await leaderboards.leaderboards(session, f=AppFilter(), limit=1)
    assert len(boards["departments"]) == 1
    assert len(boards["offices"]) == 1
    assert len(boards["managers"]) == 1
    assert len(boards["people"]) == 1
    assert boards["limit"] == 1
    assert boards["totals"] == {
        "departments": 2,
        "offices": 2,
        "managers": 3,
        "people": 3,
    }


@pytest.mark.asyncio
async def test_the_offices_board_is_the_same_rollup_as_the_departments_one(session):
    await _activity(session)

    boards = await leaderboards.leaderboards(session, f=AppFilter())
    offices = {o["office"]: o for o in boards["offices"]}
    assert offices["Sydney"]["conversations"] == 2
    assert offices["Melbourne"]["conversations"] == 1
    # The two managers hold no licence and used nothing, so neither office
    # gains a phantom licence holder from them.
    assert offices["Melbourne"]["licensed"] == 1
    assert offices["Sydney"]["licensed"] == 3


@pytest.mark.asyncio
async def test_the_people_board_is_the_usage_pages_own_rows(session):
    """One shape for a person across the product, so a figure cannot disagree
    with itself between two pages."""
    await _activity(session)

    boards = await leaderboards.leaderboards(session, f=AppFilter())
    expected = await usage.usage_people(session, f=AppFilter(), limit=20)
    assert boards["people"] == expected["rows"]
    assert [p["name"] for p in boards["people"]][0] in {
        "Alice Nguyen", "Bob Okafor", "Erin Walsh"
    }


@pytest.mark.asyncio
async def test_a_board_exports_as_a_spreadsheet_a_person_can_read(session):
    await _activity(session)

    boards = await leaderboards.leaderboards(session, f=AppFilter())
    header, rows = leaderboards.board_csv("departments", boards["departments"])
    assert header[0] == "Department"
    assert header[1:] == leaderboards.ROLLUP_COLUMNS

    text = "".join(usage.csv_rows(header, rows))
    out = list(csv.reader(io.StringIO(text[len(usage.BOM):])))
    assert out[0][0] == "Department"
    assert out[1][0] == "Sales"
    assert len(out[1]) == len(header)


@pytest.mark.asyncio
async def test_the_slicers_narrow_every_board(session):
    await _activity(session)

    boards = await leaderboards.leaderboards(session, f=AppFilter(departments=["Finance"]))
    assert [d["department"] for d in boards["departments"]] == ["Finance"]
    assert [o["office"] for o in boards["offices"]] == ["Melbourne"]
    assert [p["name"] for p in boards["people"]] == ["Alice Nguyen"]


@pytest.mark.asyncio
async def test_prompt_charts_rank_before_the_conversation_table_limit(session):
    await _directory(session)
    for i in range(3):
        await _conversation(session, f"bob-{i}", user_id="bob")
    await _conversation(session, "alice-many-prompts", user_id="alice", prompts=7)

    default = await leaderboards.leaderboards(session, f=AppFilter(), limit=1)
    boards = await leaderboards.leaderboards(session, f=AppFilter(), limit=1, chart_rankings=True)
    prompts = boards.pop("by_prompts")
    assert boards == default
    assert boards["people"][0]["user_id"] == "bob"
    assert boards["departments"][0]["department"] == "Sales"
    assert [(p["user_id"], p["prompts"]) for p in prompts["people"]] == [("alice", 7), ("bob", 3)]
    assert prompts["departments"][0]["department"] == "Finance"
    assert prompts["offices"][0]["office"] == "Melbourne"
    assert [(m["manager_id"], m["prompts"]) for m in prompts["managers"]] == [
        ("mgr-1", 7), ("mgr-2", 3), (NO_MANAGER, 0),
    ]

    filtered = await leaderboards.leaderboards(
        session, f=AppFilter(departments=["Sales"]), limit=1, chart_rankings=True,
    )
    assert [p["user_id"] for p in filtered["by_prompts"]["people"]] == ["bob"]
    assert [r["department"] for r in filtered["by_prompts"]["departments"]] == ["Sales"]
