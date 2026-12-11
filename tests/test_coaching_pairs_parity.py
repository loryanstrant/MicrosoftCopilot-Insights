"""Coaching pairs chooses by the requested measure and exports the same rows."""
from datetime import date, datetime, timezone

import pytest

from shared.db import SessionLocal
from shared.models import Conversation, ConversationInsight, EntraUser, LicensedUser
from tests.test_laggards_routes import _as, _rows, _world, client  # noqa: F401

BASE = "/metrics/coaching-pairs"
WORK = "bizchat"
WEB = "webchat"
OPTIONS = "/metrics/usage/app-trends/options"


async def _demo_pairs():
    await _world()
    async with SessionLocal() as s:
        for i, (name, office) in enumerate([
            ("Cedar Pilot", "Melbourne"), ("Maple Finch", "Melbourne"),
            ("Rowan Demo", "Melbourne"), ("Birch Sample", "Sydney"),
        ]):
            s.add(EntraUser(user_id=f"fiction-{i}", display_name=name, department="Finance",
                            office_location=office, manager_id="mgr-1", job_title="Analyst"))
            s.add(LicensedUser(user_id=f"fiction-{i}"))
        for cid, owner, count, chat in [
            ("work-1", "fiction-0", 7, "bizchat"),
            ("web-1", "fiction-1", 1, "webchat"),
            ("web-2", "fiction-1", 1, "webchat"),
            ("web-3", "fiction-1", 1, "webchat"),
            ("excluded", "fiction-2", 50, "bizchat"),
        ]:
            s.add(Conversation(conversation_id=cid, user_id=owner, conversation_type=chat,
                               conversation_date=date(2026, 10, 2), prompt_count=count,
                               last_activity_at=datetime(2026, 10, 2, 9, tzinfo=timezone.utc)))
        s.add(ConversationInsight(conversation_id="excluded", excluded=True))
        await s.commit()


@pytest.mark.asyncio
async def test_measure_changes_the_pairing_not_adoption(client):  # noqa: F811
    await _demo_pairs()
    groups = []
    for measure, leader, total, gap in [("prompts", "Cedar Pilot", 11, 7),
                                        ("conversations", "Maple Finch", 5, 3)]:
        response = await client.get(BASE, params={"metric": measure}, headers=_as("alice"))
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["metric"] == measure
        group, = report["groups"]
        assert group[measure] == total
        assert group["average"] == round(total / 6, 1)
        assert (group["active"], group["licensed"], group["adoption_pct"]) == (3, 6, 50.0)
        pair = group["pairs"][0]
        assert pair["coach_name"] == leader
        assert pair["coach_job_title"] == "Analyst"
        assert pair["coach_department"] == "Finance"
        assert pair["coach_last_used_at"].startswith("2026-10-02")
        assert pair["gap"] == gap
        assert pair[f"coach_{measure}"] - pair[measure] == gap
        assert report["summary"]["licensed_groups"] == 1
        assert report["summary"]["groups_with_pairs"] == 1
        groups.append(group)
    assert groups[0]["coaches"][0]["user_id"] != groups[1]["coaches"][0]["user_id"]


@pytest.mark.asyncio
async def test_csv_and_name_search_keep_the_same_pair_and_group_baseline(client):  # noqa: F811
    await _demo_pairs()
    user = _as("alice")
    params = {"group_by": "office", "metric": "prompts", "office": "Melbourne", "chat_type": WORK}
    full = (await client.get(BASE, params=params, headers=user)).json()
    assert full["summary"]["licensed"] == 5
    assert full["groups"][0]["active"] == 2
    assert full["groups"][0]["prompts"] == 8

    params["find_user"] = "rOwAn"
    filtered = (await client.get(BASE, params=params, headers=user)).json()
    assert filtered["summary"] == full["summary"]
    group, = filtered["groups"]
    assert group["average"] == full["groups"][0]["average"]
    row, = group["pairs"]
    assert row["name"] == "Rowan Demo"
    assert not row["last_used_at"]

    response = await client.get(f"{BASE}.csv", params=params, headers=user)
    assert response.status_code == 200, response.text
    header, values = _rows(response.text)
    assert header[0] == "Office"
    assert header[2] == "Their prompts"
    assert (values[1], values[4], values[6]) == (row["name"], row["coach_name"], str(row["gap"]))

    params["find_user"] = row["coach_name"]
    by_coach = (await client.get(BASE, params=params, headers=user)).json()
    assert row in by_coach["groups"][0]["pairs"]
    params["find_user"] = "nobody matches this"
    assert (await client.get(BASE, params=params, headers=user)).json()["groups"] == []


@pytest.mark.asyncio
async def test_pair_filter_choices_and_unsupported_measure_are_gated(client):  # noqa: F811
    await _demo_pairs()
    for path in (OPTIONS, BASE, f"{BASE}.csv"):
        assert (await client.get(path)).status_code == 401
        assert (await client.get(path, headers=_as("bob"))).status_code == 403
    options = (await client.get(OPTIONS, headers=_as("alice"))).json()
    assert options["offices"] == ["Melbourne", "Sydney"]
    assert {t["value"]: t["label"] for t in options["chat_types"]} == {
        WORK: "Copilot Chat at work", WEB: "Copilot Chat on the web",
    }
    # The department has six licence holders overall, but only one in Sydney.
    restricted = {"office": "Sydney"}
    report = (await client.get(BASE, params=restricted, headers=_as("alice"))).json()
    assert report["summary"]["small_groups"] == 1
    assert report["groups"] == []
    export = await client.get(f"{BASE}.csv", params=restricted, headers=_as("alice"))
    assert len(_rows(export.text)) == 1
    for path in (BASE, f"{BASE}.csv"):
        assert (await client.get(path, params={"metric": "credits"}, headers=_as("alice"))).status_code == 422
