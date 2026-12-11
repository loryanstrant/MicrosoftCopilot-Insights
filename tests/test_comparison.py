"""You vs your team vs your organisation — groups below the floor are withheld,
never shown as zero, and only you (or the org view) can see your comparison."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql

from api import metrics
from shared.db import SessionLocal
from shared.models import AppConfig, Conversation, EntraUser, LicensedUser
from tests.test_costs import _as, _world, client  # noqa: F401  (client is a fixture)
from tests.test_cowork_only import _copilot_chat
from tests.test_derive import NOW
from worker.derive import derive_all


async def test_small_groups_are_withheld_not_zero(session):
    await _world(session)
    c = await metrics.personal_comparison(session, "alice")
    assert c["mine"] is not None
    assert c["team"] is None and c["team_state"] in ("too_small", "unknown")
    # Only Bob besides Alice — below the floor of five.
    assert c["organisation"] is None and c["organisation_state"] == "too_small"
    assert c["org_peers"] == 1 and c["min_team_peers"] == 5
    assert c["team_use_cases"] == [] and c["org_use_cases"] == []


async def test_the_floor_follows_the_setting(session):
    """Issue #19: five is the default, not a constant in the code."""
    await _world(session)
    cfg = await session.get(AppConfig, 1)
    cfg.min_group_size = 3
    await session.commit()
    c = await metrics.personal_comparison(session, "alice")
    assert c["min_team_peers"] == 3
    # Alice has one colleague in the whole organisation, so three still withholds.
    assert c["organisation"] is None and c["organisation_state"] == "too_small"
    assert c["mine"] is not None


async def _chat_only_colleague(session, uid: str, *, department: str = "Finance") -> None:
    """A colleague in the directory whose only Copilot use is a question they
    typed into Copilot Chat — no Cowork task to their name."""
    session.add(EntraUser(user_id=uid, display_name=uid.title(), department=department))
    await session.flush()
    await _copilot_chat(session, tid=f"chat-{uid}", user=uid)
    await session.commit()
    await derive_all(session, now=NOW)
    await session.commit()


async def test_a_group_average_appears_only_once_the_group_is_big_enough(session):
    """Acceptance criterion 4 of phase 7c: *How you compare* withholds a group
    average when the group is smaller than the configured minimum group size,
    and shows it once the group is big enough.

    Withheld means **withheld**: the state says so and the figures are absent.
    A zero or a dash computed from two people would be worse than nothing, and
    an average over a handful of colleagues plus the viewer's own figure beside
    it is how somebody works out an individual's.

    The colleagues added here have only ever used Copilot Chat, which pins the
    other half of 7c: the comparison is a comparison of prompt quality across
    every app now, so they are people the viewer is genuinely being compared
    with and they do help clear the floor. Before 7c they were invisible here
    and the average stayed withheld with eight people in the group.
    """
    await _world(session)
    floor = await metrics.min_group_size(session)
    assert floor == 5

    c = await metrics.personal_comparison(session, "alice")
    assert c["organisation_state"] == "too_small" and c["organisation"] is None
    assert c["team_state"] in ("too_small", "unknown") and c["team"] is None
    # Nothing about the group is given away either: no use-case board for a
    # group too small to name an average for.
    assert c["org_use_cases"] == [] and c["team_use_cases"] == []
    # Her own figures are always hers to see.
    assert c["mine"] is not None

    # Four chat-only colleagues in Alice's own department. With Bob that is five
    # people in the organisation besides her, which clears the floor — while her
    # team, which is Finance and so excludes Bob, is still one short of it.
    for uid in ("dana", "eli", "fran", "gus"):
        await _chat_only_colleague(session, uid)

    c = await metrics.personal_comparison(session, "alice")
    assert c["org_peers"] == 5
    assert c["organisation_state"] == "shown" and c["organisation"] is not None
    assert c["team_peers"] == 4
    assert c["team_state"] == "too_small" and c["team"] is None
    assert c["team_use_cases"] == []

    # One more, and the team clears it too — same floor, counted per group.
    await _chat_only_colleague(session, "hana")
    c = await metrics.personal_comparison(session, "alice")
    assert c["team_peers"] == 5 and c["team_label"] == "Finance"
    assert c["team_state"] == "shown" and c["team"] is not None
    # The brief score is the measure this page is about, and it is the every-app
    # one since 7c: a group of people who only use Copilot Chat has one.
    assert "average_score" in c["team"] and "credits_per_task" in c["team"]


def _sql(f: metrics.TaskFilter) -> str:
    """One of this module's selections as PostgreSQL would receive it, ids and
    all. ``literal_binds`` is what makes an ``IN`` list visible: left as bound
    parameters it is one placeholder whether it holds one id or 25,000."""
    return str(
        metrics._task_query(f, func.count()).compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )


async def test_the_organisation_group_is_everybody_but_you(session):
    """The group you are compared with is every other person — and the query
    says so as a predicate instead of listing them.

    Both halves are pinned here, because a figures-only test would pass either
    way and the shape of the SQL is the whole point of the change. This used to
    read every distinct ``user_id`` in the tenant and render all of them into an
    ``IN`` clause: the same population, written in a way no index can serve, and
    1.9 seconds for one page view on the 25,000-person run (issue #93).

    The population must not move with it. A blank owner — a conversation whose
    messages carried no user, stored with an empty ``user_id`` by
    ``worker.conversations`` — stays out of the group either way: it belongs to
    nobody rather than to somebody else.
    """
    await _world(session)
    for uid in ("dana", "eli", "fran", "gus"):
        await _chat_only_colleague(session, uid)
    everyone_else = sorted(
        u
        for u in (await session.execute(select(Conversation.user_id).distinct())).scalars()
        if u and u != "alice"
    )
    assert everyone_else == ["bob", "dana", "eli", "fran", "gus"]

    listed = metrics.TaskFilter(users=everyone_else, cowork_only=False)
    predicate = metrics.TaskFilter(exclude_users=["alice"], cowork_only=False)

    # One population, two ways of saying it: every figure identical, the licence
    # counts included — those narrow a population rather than activity, so they
    # have to narrow by the same people or a group's adoption describes a
    # different group from its numerator.
    assert await metrics.summary(session, f=predicate) == await metrics.summary(session, f=listed)
    was = await metrics.analysis_report(session, f=listed)
    now = await metrics.analysis_report(session, f=predicate)
    for key in ("analysed", "scored", "average_score", "levers", "completed_pct"):
        assert now[key] == was[key]

    # Her colleagues, not everybody: Alice's own work is not in the group she is
    # compared with.
    whole = await metrics.summary(session, f=metrics.TaskFilter(cowork_only=False))
    hers = await metrics.summary(session, f=metrics.TaskFilter(users=["alice"], cowork_only=False))
    theirs = await metrics.summary(session, f=predicate)
    assert hers["tasks"] > 0
    assert theirs["tasks"] == whole["tasks"] - hers["tasks"]
    assert theirs["people"] == len(everyone_else)

    # The statement names the viewer and nobody else, however big the tenant is.
    sql = _sql(predicate)
    assert "'alice'" in sql
    assert [uid for uid in everyone_else if f"'{uid}'" in sql] == []
    # The shape being left behind, for contrast: one id per person in the tenant.
    assert all(f"'{uid}'" in _sql(listed) for uid in everyone_else)

    # End to end, with the floor low enough to show the group.
    cfg = await session.get(AppConfig, 1)
    cfg.min_group_size = 2
    await session.commit()
    c = await metrics.personal_comparison(session, "alice")
    assert c["org_peers"] == 5 and c["organisation_state"] == "shown"
    assert c["organisation"] == metrics._group_figures(
        await metrics.analysis_report(session, f=listed),
        await metrics.cost_report(
            session, f=metrics.TaskFilter(users=everyone_else), with_headroom=False
        ),
        await metrics.summary(session, f=metrics.TaskFilter(users=everyone_else)),
    )


async def test_the_licence_denominator_is_every_holder_but_you(session):
    """One figure did move, nothing on screen shows it, and here is which.

    The old organisation group was a list of every person with a conversation,
    and ``_people_conditions`` narrowed the licence count by that same list — so
    a licence holder who has never opened Copilot was missing from adoption's
    *denominator*, which is the one population that should certainly contain
    them. Asking for "everybody except me" instead fixes that by construction:
    the denominator is now every licence holder but the viewer.

    It reaches no screen. ``_group_figures`` takes five figures from a group's
    reports and ``licensed_users`` and ``adoption_pct`` are not among them —
    ``tasks_per_person`` divides by the people who have actually done something,
    not by licence holders, so *How you compare* reads identically either way
    and is asserted so above. This test exists because the change is real,
    invisible, and would otherwise look like an accident the day somebody puts
    adoption on that page.
    """
    await _world(session)
    for uid in ("dana", "eli"):
        await _chat_only_colleague(session, uid)
    # Holds a licence, has never used Copilot: the person the old denominator
    # dropped and the new one keeps.
    session.add(LicensedUser(user_id="zoe"))
    await session.commit()

    active = sorted(
        u
        for u in (await session.execute(select(Conversation.user_id).distinct())).scalars()
        if u and u != "alice"
    )
    listed = metrics.TaskFilter(users=active, cowork_only=False)
    predicate = metrics.TaskFilter(exclude_users=["alice"], cowork_only=False)

    assert await metrics.licensed_count(session, listed) == 0
    assert await metrics.licensed_count(session, predicate) == 1

    # And the figure the page actually shows is untouched by the difference.
    was = await metrics.summary(session, f=listed)
    now = await metrics.summary(session, f=predicate)
    assert now["tasks_per_person"] == was["tasks_per_person"]
    assert "licensed_users" not in metrics._group_figures(
        {"average_score": None, "completed_pct": None, "levers": []},
        {"credits_per_task": None},
        now,
    )


async def test_every_person_slicer_honours_being_asked_for_everybody_else(session):
    """"Everybody but me" has to mean that in all three helpers, not just one.

    Three places narrow by person, and each one had to learn ``exclude_users``
    separately: ``TaskFilter.conditions`` for activity, ``_people_conditions``
    for a licence count, and ``_owner_conditions`` for a schedule's or a
    finding's owner. The third was missed at first, and the consequence is the
    kind nobody notices — the organisation group's schedule list would have
    contained the viewer's own schedules, inside a figure captioned as everybody
    but them. That is the fault `#91` had just removed from the filter bar: a
    slicer that is handed to a helper and quietly dropped.

    So this asserts the property rather than any one call site. Every one of the
    three must produce a condition when the filter asks for it.
    """
    f = metrics.TaskFilter(exclude_users=["alice"])
    assert metrics._people_conditions(f), "a licence count ignored exclude_users"
    assert metrics._owner_conditions(f), "a schedule's owner ignored exclude_users"
    # Activity: the two clauses are the exclusion and the blank owner beside it.
    assert len(f.conditions()) > len(metrics.TaskFilter().conditions())

    # And end to end: Alice's own schedule is not in the organisation's list.
    await _world(session)
    for uid in ("dana", "eli"):
        await _chat_only_colleague(session, uid)
    everyone = {r["user_id"] for r in await metrics.schedules_list(session, f=metrics.TaskFilter())}
    # There is a schedule of hers to leave out, or the assertion below is empty.
    assert "alice" in everyone
    assert "alice" not in {
        r["user_id"] for r in await metrics.schedules_list(session, f=f)
    }


async def test_a_team_is_chosen_without_reading_every_id_in_the_tenant(session):
    """The team is the department's people who have used Copilot, and whether
    they have is asked of the database per candidate.

    The set of everybody active used to be built in Python — a distinct scan of
    every conversation in the tenant — to answer a question about the dozen
    people in one department. The membership rule itself is unchanged: a
    colleague in the department with no Copilot conversation at all is not in
    the team.
    """
    await _world(session)
    for uid in ("dana", "eli", "fran", "gus", "hana"):
        await _chat_only_colleague(session, uid)
    # In the department, in the directory, and has never used Copilot.
    session.add(EntraUser(user_id="iris", display_name="Iris", department="Finance"))
    await session.commit()

    peers, label, state = await metrics._team_of(session, "alice", min_peers=5)
    assert sorted(peers) == ["dana", "eli", "fran", "gus", "hana"]
    assert "iris" not in peers and "alice" not in peers
    assert label == "Finance" and state == "shown"

    sql = str(
        select(EntraUser.user_id)
        .where(EntraUser.department == "Finance", metrics._HAS_ANY_CONVERSATION)
        .compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
    assert "EXISTS" in sql and "conversations.user_id = entra_users.user_id" in sql


async def test_comparison_is_yours_or_org_gated(client):  # noqa: F811
    async with SessionLocal() as s:
        await _world(s)
        (await s.get(AppConfig, 1)).org_view_group_id = "some-group"
        await s.commit()
    r = await client.get("/metrics/me/comparison", headers=_as("alice"))
    assert r.status_code == 200 and r.json()["organisation_state"] == "too_small"
    assert (await client.get("/metrics/personal/bob/comparison", headers=_as("alice"))).status_code == 403
    # Administering grants no reporting data.
    assert (await client.get("/metrics/personal/bob/comparison", headers=_as("root", "admin"))).status_code == 403


async def test_suggested_prompt_is_generalised_and_cached(session, monkeypatch):
    from shared.models import UseCase
    from worker import aoai

    await _world(session)
    calls = []

    class Fake:
        async def complete_json(self, *, system, user, schema, schema_name):
            calls.append(user)
            assert "Never include names" in system
            return {"prompt": "Review [inbox] and summarise.", "tips": ["Say when", "Name the format", "x", "y"]}

    monkeypatch.setattr(aoai, "build_provider", lambda cfg: Fake())
    metrics._PROMPT_CACHE.clear()
    session.add(UseCase(use_case_id="uc1", name="Inbox review", source="model"))
    await session.commit()
    # ``typed_ids`` holds ``(started_at, user_id, conversation_id)`` triples, exactly as
    # ``worker.opportunities.usage`` builds them. This fixture used to fake them
    # as bare id strings, which is why nothing caught the id-shape bug that made
    # this endpoint answer 500 against real data.
    use = {"uc1": {
        "people": {"alice", "bob"},
        "conversation_ids": ["t1"],
        "typed_ids": [(datetime(2026, 11, 10, 9, 0), "alice", "t1")],
        "summaries": ["Sorted mail"],
    }}

    async def fake_usage(s, conditions=None):
        return use

    monkeypatch.setattr(metrics.opp_mod, "usage", fake_usage)
    uid = "uc1"
    out = await metrics.suggested_prompt(session, uid)
    assert out["prompt"] == "Review [inbox] and summarise." and len(out["tips"]) == 3
    assert await metrics.suggested_prompt(session, uid) == out and len(calls) == 1
    assert await metrics.suggested_prompt(session, "nope") is None


def test_typed_ids_really_are_triples() -> None:
    """Keep the fake above honest about the shape it is standing in for.

    ``suggested_prompt`` has to take the task id out of each ``typed_ids``
    entry. It once assumed they were bare ids, so every call bound tuples into a
    SQL ``IN`` clause and the endpoint answered 500 against real data — which no
    test saw, because the fixture faked the shape it was meant to be checking.
    """
    from types import SimpleNamespace

    from worker import opportunities

    row = SimpleNamespace(
        user_id="alice", department="Legal", credits=None, conversation_date=date(2026, 11, 10),
        empty_result=False, kind="typed", first_prompt_id="m1",
        started_at=datetime(2026, 11, 10, 9, 0), conversation_id="t1", schedule_id=None,
        use_case="Inbox review", task_type=None, business_function=None, complexity=None,
        # No outcome field: opp-6 took it out of the real row, and a row that
        # still carried one would be standing in for a shape fetch_rows no
        # longer returns.
        data_sources=None, destinations=None, scored=False, score=None,
        summary=None,
    )
    use = opportunities.aggregate(
        [row], {opportunities.label_key("Inbox review"): "uc1"}, {}, today=date(2026, 11, 11)
    )
    assert use["uc1"]["typed_ids"] == [(row.started_at, "alice", "t1")]
