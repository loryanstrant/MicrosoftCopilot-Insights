"""The executive briefing: measured figures, fixed thresholds, nobody named.

``docs/vision.md`` promises a briefing that "can be read out in front of a
customer". Three things have to hold for that to be true, and each has tests
here: the same figures always produce the same words, no model is anywhere near
it, and nothing in the payload identifies a person or a group too small to hide
in.
"""
from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager
from sqlalchemy import delete

from api import briefing
from api.auth import create_access_token
from shared.db import SessionLocal
from shared.models import (
    AppConfig,
    Conversation,
    ConversationAnalysis,
    ConversationCredit,
    ConversationInsight,
    EntraUser,
    LicensedUser,
)
from worker.analysis import LEVERS
from worker.taskcredits import BASIS_MATCHED

ADMINS, ORG, EXEC = "admins-group", "org-group", "exec-group"

#: The last day anything was collected, so the default window is known: the
#: thirty days to 18 November, against the thirty before that.
LAST_DAY = date(2026, 11, 18)
IN_WINDOW = date(2026, 11, 10)
IN_PREVIOUS = date(2026, 10, 1)


@pytest_asyncio.fixture
async def client(monkeypatch):
    import api.oidc as oidc
    from api.main import app

    members = {ADMINS: {"adm-oid"}, ORG: {"org-oid"}, EXEC: {"exec-oid"}}

    async def _member(principal, group_id, session):
        return principal.object_id in members.get(group_id, set())

    monkeypatch.setattr(oidc, "is_group_member", _member)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


def _as(oid: str) -> dict[str, str]:
    token = create_access_token(
        f"{oid}@strantheavy.example", "viewer", oid=oid, upn=f"{oid}@strantheavy.example"
    )
    return {"Authorization": f"Bearer {token}"}


def _convos(s, *, user_id: str, day: date, app: str, n: int, cowork: bool = False) -> None:
    for i in range(n):
        cid = f"c-{user_id}-{app}-{day.isoformat()}-{i}"
        s.add(
            Conversation(
                conversation_id=cid,
                user_id=user_id,
                prompt_count=2,
                conversation_date=day,
                app_name=app,
                is_cowork=cowork,
            )
        )
        if cowork:
            s.add(ConversationInsight(conversation_id=cid, kind="typed"))


async def _world(*, config: bool = True) -> None:
    """Finance has six people, Legal two, and Copilot use roughly tripled.

    Shaped so every band in the briefing is exercised by one tenant: Word rose,
    Teams arrived from nothing, Cowork rose, Legal is too small to name, and
    the two people in it used nothing at all in the earlier window.
    """
    async with SessionLocal() as s:
        if config:
            s.add(
                AppConfig(
                    id=1,
                    admin_group_id=ADMINS,
                    org_view_group_id=ORG,
                    exec_view_group_id=EXEC,
                )
            )
        finance = [f"fin-{i}" for i in range(6)]
        legal = ["legal-anna", "legal-ben"]
        for oid in finance + legal:
            dept = "Finance" if oid.startswith("fin") else "Legal"
            s.add(
                EntraUser(
                    user_id=oid,
                    upn=f"{oid}@strantheavy.example",
                    display_name=f"Person {oid}",
                    department=dept,
                )
            )
            s.add(LicensedUser(user_id=oid))

        # The window being reported on.
        for oid in finance:
            _convos(s, user_id=oid, day=IN_WINDOW, app="Word", n=2)
        for oid in finance[:4]:
            _convos(s, user_id=oid, day=IN_WINDOW, app="Teams", n=3)
        for oid in finance[:3]:
            _convos(s, user_id=oid, day=IN_WINDOW, app="Cowork", n=2, cowork=True)
        for oid in legal:
            _convos(s, user_id=oid, day=IN_WINDOW, app="Word", n=2)
        # Something on the last day, so the default window ends where we expect.
        _convos(s, user_id="fin-0", day=LAST_DAY, app="Word", n=1)

        # The window before it. Legal used nothing; Teams did not exist yet.
        for oid in finance:
            _convos(s, user_id=oid, day=IN_PREVIOUS, app="Word", n=1)
        _convos(s, user_id="fin-0", day=IN_PREVIOUS, app="Cowork", n=2, cowork=True)
        await s.commit()


async def _get(client, path: str = "/metrics/exec/briefing", who: str = "exec-oid") -> dict:
    r = await client.get(path, headers=_as(who))
    assert r.status_code == 200, r.text
    return r.json()


def _sections(body: dict) -> dict[str, dict]:
    return {s["key"]: s for s in body["sections"]}


def _text(body: dict) -> str:
    """Every sentence in the briefing, run together, for substring checks."""
    return " ".join(s["text"] for sec in body["sections"] for s in sec["sentences"])


# --- the window maths ------------------------------------------------------


def test_the_default_window_is_thirty_days_ending_at_the_last_collection():
    window, previous = briefing.windows(None, None, LAST_DAY)
    assert window == (date(2026, 10, 20), LAST_DAY)
    assert previous == (date(2026, 9, 20), date(2026, 10, 19))


def test_the_comparison_window_is_always_the_same_length():
    """A fortnight is compared with the fortnight before, not with thirty days."""
    window, previous = briefing.windows(date(2026, 11, 1), date(2026, 11, 14), LAST_DAY)
    assert window == (date(2026, 11, 1), date(2026, 11, 14))
    assert previous == (date(2026, 10, 18), date(2026, 10, 31))
    assert (previous[1] - previous[0]).days == (window[1] - window[0]).days


def test_half_a_date_range_is_still_a_range():
    assert briefing.windows(date(2026, 11, 1), None, LAST_DAY)[0] == (
        date(2026, 11, 1),
        date(2026, 11, 30),
    )
    assert briefing.windows(None, date(2026, 11, 30), LAST_DAY)[0] == (
        date(2026, 11, 1),
        date(2026, 11, 30),
    )


def test_a_tenant_with_nothing_collected_has_no_window():
    assert briefing.windows(None, None, None) == (None, None)


def test_a_backwards_range_is_read_the_right_way_round():
    window, _ = briefing.windows(date(2026, 11, 14), date(2026, 11, 1), LAST_DAY)
    assert window == (date(2026, 11, 1), date(2026, 11, 14))


# --- the fixed thresholds --------------------------------------------------


@pytest.mark.parametrize(
    "now,before,word",
    [
        (110, 100, "up sharply"),
        (105, 100, "up"),
        (103, 100, "up"),
        (101, 100, "about level"),
        (100, 100, "about level"),
        (97, 100, "about level"),
        (95, 100, "down"),
        (90, 100, "down"),
        (50, 100, "down sharply"),
    ],
)
def test_the_same_figures_always_choose_the_same_word(now, before, word):
    """The ladder is fixed, so two tenants with the same figures read the same."""
    assert briefing.move(now, before)["direction"] == word


def test_a_figure_on_a_boundary_takes_the_milder_word():
    """A briefing that rounded borderline figures up would overstate both ways."""
    assert briefing.move(110, 100)["direction"] == "up sharply"
    assert briefing.move(109, 100)["direction"] == "up"
    assert briefing.move(103, 100)["direction"] == "up"
    assert briefing.move(97, 100)["direction"] == "about level"
    assert briefing.move(90, 100)["direction"] == "down"
    assert briefing.move(89, 100)["direction"] == "down sharply"


def test_nothing_to_something_is_not_a_percentage():
    up = briefing.move(12, 0)
    assert up["direction"] == "up from none" and up["change_pct"] is None
    down = briefing.move(0, 12)
    assert down["direction"] == "down to none" and down["change_pct"] is None
    assert briefing.move(0, 0)["direction"] == "about level"


def test_a_percentage_moves_in_points_not_in_percent():
    """20% to 25% is five points, never "up 25%"."""
    m = briefing.move(25.0, 20.0, points=True)
    assert m["points"] is True and m["change"] == 5.0 and m["change_pct"] is None
    assert m["direction"] == "up"


def test_a_figure_with_nothing_to_compare_says_so():
    m = briefing.move(10, None)
    assert m["direction"] == "not comparable" and m["mark"] == "○"


def test_every_direction_carries_a_shape_as_well_as_a_word():
    """Colour-blind readers: status is shapes and words, never colour alone."""
    for now, before in ((110, 100), (100, 100), (50, 100), (1, 0), (0, 1), (1, None)):
        m = briefing.move(now, before)
        assert m["mark"] and m["direction"]


def test_every_lever_has_words_for_a_sentence():
    """An eighth lever cannot arrive without a plain-English name for it."""
    assert set(briefing.LEVER_WORDS) == set(LEVERS)


# --- the briefing itself ---------------------------------------------------


@pytest.mark.asyncio
async def test_the_briefing_reports_the_window_against_the_one_before(client):
    await _world()
    body = await _get(client)
    assert body["has_data"] is True
    assert body["window"] == {"from": "2026-10-20", "to": "2026-11-18", "days": 30}
    assert body["previous"] == {"from": "2026-09-20", "to": "2026-10-19", "days": 30}
    assert body["collected_to"] == "2026-11-18"


@pytest.mark.asyncio
async def test_the_headline_is_one_sentence_an_executive_could_read_out(client):
    await _world()
    body = await _get(client)
    head = body["headline"]["text"]
    # Eight licence holders, all eight active, 35 conversations against 8.
    assert "8 of the 8 people who hold a Copilot licence used it" in head
    assert "35 conversations" in head
    assert body["headline"]["movement"]["direction"] == "up sharply"


@pytest.mark.asyncio
async def test_adoption_is_measured_against_the_licences_held(client):
    await _world()
    s = _sections(await _get(client))["adoption"]
    assert s["available"] is True
    first = s["sentences"][0]
    assert "8 of the 8 people who hold a Copilot licence" in first["text"]
    assert "most of the people who hold one" in first["text"]
    # 100% now against 75% before: twenty-five points, in points not percent.
    assert first["movement"]["points"] is True and first["movement"]["change"] == 25.0
    # The two Legal licences were unused in the earlier window and are not now.
    assert "Every Copilot licence was used at least once" in s["sentences"][1]["text"]
    assert "down from the 2 unused licences" in s["sentences"][1]["text"]
    assert s["sentences"][1]["movement"]["direction"] == "down to none"


@pytest.mark.asyncio
async def test_the_app_that_arrived_from_nothing_is_the_one_named(client):
    await _world()
    s = _sections(await _get(client))["apps"]
    assert "Word was the most used Copilot app" in s["sentences"][0]["text"]
    assert "3 different Copilot apps" in s["sentences"][1]["text"]
    mover = s["sentences"][2]
    assert "The app that moved most was Teams" in mover["text"]
    assert "up from no conversations" in mover["text"]
    assert mover["movement"]["direction"] == "up from none"


@pytest.mark.asyncio
async def test_a_small_app_cannot_be_the_biggest_mover(client):
    """Cowork tripled, from two to six — too few to be news."""
    await _world()
    s = _sections(await _get(client))["apps"]
    assert "Cowork" not in s["sentences"][2]["text"]
    assert (await _get(client))["thresholds"]["min_app_conversations"] == 10


@pytest.mark.asyncio
async def test_the_cowork_section_counts_tasks_not_conversations(client):
    await _world()
    s = _sections(await _get(client))["cowork"]
    assert "6 Cowork tasks" in s["sentences"][0]["text"]
    assert s["sentences"][0]["movement"]["direction"] == "up sharply"
    assert "ran to a schedule" in s["sentences"][1]["text"]


@pytest.mark.asyncio
async def test_sections_with_no_data_say_so_rather_than_vanishing(client):
    """A missing cost section and a collapsed one must not look the same."""
    await _world()
    sections = _sections(await _get(client))
    assert set(sections) == {
        "adoption",
        "volume",
        "departments",
        "apps",
        "cowork",
        "quality",
        "cost",
    }
    for key in ("quality", "cost"):
        assert sections[key]["available"] is False
        assert sections[key]["sentences"] == []
        assert sections[key]["note"]


@pytest.mark.asyncio
async def test_the_thresholds_that_chose_the_words_travel_with_them(client):
    await _world()
    t = (await _get(client))["thresholds"]
    assert t["window_days"] == 30 and t["min_group"] == 5
    assert [m["word"] for m in t["moves"]] == [
        "up sharply",
        "up",
        "about level",
        "down",
        "down sharply",
    ]
    assert all(m["mark"] for m in t["moves"])
    assert t["adoption"][0] == {"at_least": 75.0, "phrase": "most of the people who hold one"}


# --- the sentences read like sentences -------------------------------------


@pytest.mark.asyncio
async def test_a_percentage_is_never_compared_against_a_bare_number(client):
    """"up 25 points on the 75%", never "on 75" — which reads as 75 people."""
    await _world()
    await _scores()
    body = await _get(client)
    for sec in body["sections"]:
        for line in sec["sentences"]:
            m = line["movement"]
            if m and m["points"] and m["previous"] is not None:
                assert f"{briefing._n(m['previous'])}%" in line["text"], line["text"]


@pytest.mark.asyncio
async def test_every_comparison_names_what_the_earlier_figure_was(client):
    """A score of 8 against "the 4 before" reads as four briefs without a noun."""
    await _world()
    await _scores()
    s = _sections(await _get(client))["quality"]
    assert "up 100% on the 4 out of 10 in the 30 days before" in s["sentences"][0]["text"]


@pytest.mark.asyncio
async def test_a_single_unused_licence_is_not_called_one_licences(client):
    """Counted nouns agree with their number, at one as well as at many."""
    await _world()
    async with SessionLocal() as s:
        s.add(EntraUser(user_id="fin-9", upn="fin-9@strantheavy.example",
                        display_name="Person fin-9", department="Finance"))
        s.add(LicensedUser(user_id="fin-9"))
        await s.commit()
    s = _sections(await _get(client))["adoption"]
    assert "1 licence recorded no Copilot use at all" in s["sentences"][1]["text"]
    assert "1 licences" not in s["sentences"][1]["text"]


@pytest.mark.asyncio
async def test_nothing_unused_in_either_window_is_said_once_not_compared(client):
    """"0 licences recorded no use — about level with the 0 unused licences"
    is a double negative compared against itself. Say it plainly instead."""
    await _world()
    async with SessionLocal() as s:
        # Give Legal something in the earlier window too, so nothing is unused.
        for oid in ("legal-anna", "legal-ben"):
            _convos(s, user_id=oid, day=IN_PREVIOUS, app="Word", n=1)
        await s.commit()
    line = _sections(await _get(client))["adoption"]["sentences"][1]["text"]
    assert line == (
        "Every Copilot licence was used at least once, in the 30 days to "
        "18 November 2026 and in the 30 days before."
    )


def test_a_count_agrees_with_its_noun():
    """One of anything is singular, including the irregular nouns."""
    assert briefing._count(1, "licence") == "1 licence"
    assert briefing._count(2, "licence") == "2 licences"
    assert briefing._count(0, "licence") == "0 licences"
    assert briefing._count(1, "person", "people") == "1 person"
    assert briefing._count(3, "person", "people") == "3 people"


def test_the_comparison_half_agrees_with_its_noun_too():
    """The earlier figure is a count as well, and "the 1 conversations" is wrong."""
    one = briefing.move(5, 1)
    assert briefing.phrase(one, ("conversation", "conversations"), "the 30 days before") == (
        "up 400% on the 1 conversation in the 30 days before"
    )
    many = briefing.move(5, 4)
    assert "the 4 conversations" in briefing.phrase(
        many, ("conversation", "conversations"), "the 30 days before"
    )
    # Nothing at all is plural whatever the noun agrees with elsewhere.
    arrived = briefing.move(12, 0)
    assert briefing.phrase(arrived, ("conversation", "conversations"), "the 30 days before") == (
        "up from no conversations in the 30 days before"
    )


def test_a_noun_that_does_not_count_things_is_never_pluralised_from_nothing():
    """"up from no out of 10" is not a sentence, and any score that rose from
    zero reached it. Only a noun given as a pair counts things."""
    arrived = briefing.move(8.0, 0.0)
    assert briefing.phrase(arrived, "out of 10", "the 30 days before") == (
        "up from none in the 30 days before"
    )
    assert briefing.phrase(arrived, "", "the 30 days before") == (
        "up from none in the 30 days before"
    )


def test_the_busiest_department_does_not_claim_more_than_it_won():
    """Everything too small to name, added up, can beat the named winner.

    "used Copilot most of the departments large enough to name" can be read as
    *most of the departments*, so the qualified form is a whole clause instead.
    """
    top = {"department": "Finance", "conversations": 40}
    assert briefing._department_lead(top, None) == "Finance used Copilot most"
    assert briefing._department_lead(top, {"conversations": 10}) == (
        "Finance used Copilot most"
    )
    assert briefing._department_lead(top, {"conversations": 90}) == (
        "Finance used Copilot more than any other department large enough to name"
    )


def test_a_one_day_window_is_not_called_one_days():
    """The filter bar can be set to a single date, and every sentence embeds it."""
    assert briefing._labels(1, LAST_DAY) == (
        "the 1 day to 18 November 2026",
        "the 1 day before",
    )
    assert briefing._labels(30, LAST_DAY) == (
        "the 30 days to 18 November 2026",
        "the 30 days before",
    )


def test_an_app_people_stopped_using_beats_one_that_arrived():
    """Neither has a percentage, so the conversations that moved decide it.

    Teams losing five hundred conversations is the news; Excel gaining twelve
    is not, and ranking the two by their position in the list said the opposite.
    """
    apps = [{"app_name": "Excel", "conversations": 12}]
    before = {"Teams": {"app_name": "Teams", "conversations": 500}}
    name, m = briefing._biggest_mover(apps, before)
    assert name == "Teams" and m["direction"] == "down to none"


def test_a_chart_shows_an_app_people_stopped_using_as_a_fall():
    """Apps are never withheld, so absent from this window really is nothing.

    A chart that dropped the row would show the fall as an absence, which looks
    like the app was never there. The order is this window's, busiest first, so
    an app that stopped sits at the bottom with its earlier bar still drawn.
    """
    rows = briefing._paired(
        [{"app_name": "Excel", "conversations": 12}],
        [{"app_name": "Teams", "conversations": 500}],
        name_key="app_name",
    )
    assert rows == [
        {"name": "Excel", "now": 12, "was": 0},
        {"name": "Teams", "now": 0, "was": 500},
    ]


def test_a_department_chart_never_names_a_department_that_is_now_too_small():
    """The naming floor is applied per window, so a group can cross it.

    Finance being nameable in the earlier window and folded into *Smaller
    departments* in this one means it is under the floor **now** — so the chart
    must leave it out entirely rather than name it with a zero beside it.
    """
    rows = briefing._paired(
        [{"department": "Smaller departments", "conversations": 40}],
        [
            {"department": "Finance", "conversations": 187},
            {"department": "Smaller departments", "conversations": 9},
        ],
        name_key="department",
        folded=True,
    )
    assert [r["name"] for r in rows] == ["Smaller departments"]


def test_a_department_with_nothing_to_compare_against_is_not_called_zero():
    """Folded away is not measured at zero, and a bar would say it was.

    Finance growing past the floor this window has no earlier figure to show:
    its earlier conversations are inside *Smaller departments* and cannot be
    pulled back out. ``None`` draws no bar; ``0`` would draw a claim.
    """
    rows = briefing._paired(
        [{"department": "Finance", "conversations": 165}],
        [{"department": "Smaller departments", "conversations": 9}],
        name_key="department",
        folded=True,
    )
    assert rows == [{"name": "Finance", "now": 165, "was": None}]


def test_the_credit_chart_stops_at_the_months_the_windows_touch():
    """Azure's cost table is never sliced by the filter, so it must be clipped.

    ``api.metrics.cost_report`` unions the credit months with every month Azure
    has ever billed. Unclipped, the briefing would draw a year of empty bars
    around the two months it is about.
    """
    report = {
        "monthly": [
            {"month": "2026-01", "credits": 0},
            {"month": "2026-05", "credits": 0},
            {"month": "2026-10", "credits": 500.2},
            {"month": "2026-11", "credits": 2643.2},
        ]
    }
    rows = briefing._credit_months(
        report,
        {"monthly": []},
        (date(2026, 10, 25), date(2026, 11, 23)),
        (date(2026, 9, 25), date(2026, 10, 24)),
    )
    assert [r["month"] for r in rows] == ["2026-10", "2026-11"]
    # The month the window opens in is the one marked, and it is marked once.
    assert [r["starts_window"] for r in rows] == [True, False]


def test_a_month_in_both_windows_is_added_up_not_listed_twice():
    """A thirty-day window rarely starts on the first, so one month holds both.

    Fractions of a credit are kept: added as floats and rounded once, because a
    tenant spending a fraction a month would otherwise see a chart of zeroes
    beside a sentence naming a real figure.
    """
    rows = briefing._credit_months(
        {"monthly": [{"month": "2026-10", "credits": 1.4}]},
        {"monthly": [{"month": "2026-10", "credits": 0.3}]},
        (date(2026, 10, 25), date(2026, 11, 23)),
        (date(2026, 9, 25), date(2026, 10, 24)),
    )
    assert rows == [{"month": "2026-10", "credits": 1.7, "starts_window": True}]


def test_money_is_whole_units_not_one_decimal_place():
    """"about AUD 38.0" is neither a whole amount nor cents, and reads wrong."""
    assert briefing._money(38.046) == "38"
    assert briefing._money(2536.5) == "2,536"
    # Under a unit, cents — so a small spend is not rounded away to nothing.
    assert briefing._money(0.42) == "0.42"


@pytest.mark.asyncio
async def test_a_tenant_with_no_licences_yet_counts_people_instead(client):
    """Licence sync can lag the usage collection, and the two halves must agree.

    "0 of the 0 people who hold a Copilot licence used it" directly above "No
    Copilot licences were found for this tenant" is two sentences that cannot
    both be read out in front of a customer.
    """
    await _world()
    async with SessionLocal() as s:
        await s.execute(delete(LicensedUser))
        await s.commit()
    body = await _get(client)
    head = body["headline"]["text"]
    assert "hold a Copilot licence" not in head
    assert "8 people used Copilot, across 35 conversations" in head
    assert _sections(body)["adoption"]["available"] is False


@pytest.mark.asyncio
async def test_the_comparison_word_is_not_said_twice(client):
    """The shape and the word carry "sharply"; repeating it in the sentence
    reads as emphasis the figures did not ask for."""
    await _world()
    body = await _get(client)
    assert "sharply" not in _text(body)
    assert "sharply" not in body["headline"]["text"]
    assert body["headline"]["movement"]["direction"] == "up sharply"


# --- nobody named ----------------------------------------------------------


@pytest.mark.asyncio
async def test_nobody_is_named_and_a_small_department_is_not_either(client):
    await _world()
    r = await client.get("/metrics/exec/briefing", headers=_as("exec-oid"))
    for leak in ("Person ", "strantheavy.example", "legal-anna", "fin-0", "Legal"):
        assert leak not in r.text, leak
    # Finance has six people, so it can be named; Legal's two cannot.
    assert "Finance used Copilot most" in _text(r.json())


@pytest.mark.asyncio
async def test_no_department_is_named_when_the_biggest_is_still_too_small(client):
    await _world()
    adm = _as("adm-oid")
    assert (
        await client.put("/admin/config", headers=adm, json={"min_group_size": 7})
    ).status_code == 200
    s = _sections(await _get(client))["departments"]
    assert s["available"] is False
    assert "7 or more people" in s["note"]
    assert "Finance" not in s["note"]


@pytest.mark.asyncio
async def test_the_person_slicers_cannot_narrow_the_briefing_to_one_person(client):
    await _world()
    everyone = await _get(client)
    one = await _get(
        client, "/metrics/exec/briefing?user=legal-anna&department=Legal"
    )
    assert one["headline"]["text"] == everyone["headline"]["text"]


# --- who may read it -------------------------------------------------------


@pytest.mark.asyncio
async def test_the_executive_and_organisation_views_may_read_it_and_others_may_not(client):
    await _world()
    for who in ("exec-oid", "org-oid"):
        assert (
            await client.get("/metrics/exec/briefing", headers=_as(who))
        ).status_code == 200, who
    for who in ("fin-0", "adm-oid"):
        assert (
            await client.get("/metrics/exec/briefing", headers=_as(who))
        ).status_code == 403, who


@pytest.mark.asyncio
async def test_an_empty_tenant_gets_a_briefing_that_says_there_is_nothing(client):
    async with SessionLocal() as s:
        s.add(
            AppConfig(
                id=1,
                admin_group_id=ADMINS,
                org_view_group_id=ORG,
                exec_view_group_id=EXEC,
            )
        )
        await s.commit()
    body = await _get(client)
    assert body["has_data"] is False
    assert body["window"] is None and body["headline"] is None
    # The thresholds are still published: the page explains itself either way.
    assert body["thresholds"]["window_days"] == 30


# --- quality and cost, when there is something to report -------------------


async def _scores() -> None:
    """Score the six Cowork tasks in the window, and the two before it.

    Context is the weakest of the seven parts on every brief, so the sentence
    naming it is decided by the figures rather than by which row came first.
    """
    async with SessionLocal() as s:
        scored = [(f"c-fin-{i}-Cowork-{IN_WINDOW.isoformat()}-{j}", 8) for i in range(3) for j in range(2)]
        scored += [(f"c-fin-0-Cowork-{IN_PREVIOUS.isoformat()}-{j}", 4) for j in range(2)]
        for cid, score in scored:
            s.add(
                ConversationAnalysis(
                    conversation_id=cid,
                    status="ok",
                    scored=True,
                    delegation_score=score,
                    weakest_lever="context",
                    **{lever: (2 if lever == "context" else score) for lever in LEVERS},
                )
            )
        await s.commit()


@pytest.mark.asyncio
async def test_the_quality_section_reports_averages_and_never_a_person(client):
    await _world()
    await _scores()
    s = _sections(await _get(client))["quality"]
    assert s["available"] is True
    assert "6 Cowork briefs were scored, averaging 8 out of 10" in s["sentences"][0]["text"]
    assert "strong" in s["sentences"][0]["text"]
    # Eight now against four before: up sharply, in percent.
    assert s["sentences"][0]["movement"]["direction"] == "up sharply"
    assert "the context" in s["sentences"][1]["text"]
    for sentence in s["sentences"]:
        assert "Person " not in sentence["text"] and "fin-" not in sentence["text"]


async def _credits() -> None:
    """One Copilot Credit on each Cowork task, in both windows.

    One per task on purpose: the per-task sentence is the one place a figure of
    exactly 1 is ordinary rather than a corner case, and it read "1 credits".
    """
    async with SessionLocal() as s:
        ids = [
            f"c-fin-{i}-Cowork-{IN_WINDOW.isoformat()}-{j}"
            for i in range(3)
            for j in range(2)
        ]
        ids += [f"c-fin-0-Cowork-{IN_PREVIOUS.isoformat()}-{j}" for j in range(2)]
        for cid in ids:
            day = IN_WINDOW if IN_WINDOW.isoformat() in cid else IN_PREVIOUS
            s.add(
                ConversationCredit(
                    conversation_id=cid,
                    user_id=cid.split("-Cowork-")[0][2:],
                    credits=1.0,
                    # The day the billing session that paid for the task landed
                    # on, which is the day the task itself ran: there is no
                    # period on the measured table, only this.
                    usage_date=day,
                    unit="copilotCredit",
                    basis=BASIS_MATCHED,
                )
            )
        await s.commit()


@pytest.mark.asyncio
async def test_one_credit_a_task_is_not_called_one_credits(client):
    """A credit a task is an ordinary figure, and both halves must agree."""
    await _world()
    await _credits()
    s = _sections(await _get(client))["cost"]
    assert s["available"] is True
    line = s["sentences"][1]["text"]
    assert "That is 1 credit for every Cowork task" in line
    assert "1 credits" not in line


# --- the parallel reads -----------------------------------------------------


@pytest.mark.asyncio
async def test_the_concurrent_briefing_matches_the_serial_one(client, monkeypatch):
    """SQLite always takes the serial branch of ``gather_reads`` (``shared/db.py``
    ``reads_run_concurrently``), so every test above this one has only ever
    exercised the fallback that runs each job one after another — never the two
    rounds ``briefing()`` now asks in, nor the nine-way fan-out in the second
    of them, whose four quality and cost reads are what cost those two
    sections their early exit. Forcing concurrency on and asking the identical
    question twice is the only way this file proves the fan-out onto fresh
    sessions reassembles the same payload rather than, say, a department read
    racing ahead of the collection date it depends on.

    ``_scores`` and ``_credits`` are both seeded so quality and cost carry real
    figures instead of their "nothing recorded" note — those two sections are
    exactly the ones built from figures read beside each other rather than one
    after another, and a comparison over two empty sections would prove nothing
    about them. The test below this one covers the empty case instead, which is
    the one the early exit used to spare a read.
    """
    from shared import db

    await _world()
    await _scores()
    await _credits()

    serial = await _get(client)
    monkeypatch.setattr(db, "reads_run_concurrently", lambda: True)
    concurrent = await _get(client)

    assert concurrent == serial
    assert [sec["key"] for sec in concurrent["sections"]] == [
        "adoption",
        "volume",
        "apps",
        "departments",
        "cowork",
        "quality",
        "cost",
    ]
    quality = _sections(concurrent)["quality"]
    cost = _sections(concurrent)["cost"]
    assert quality["available"] is True and quality["sentences"]
    assert "6 Cowork briefs were scored, averaging 8 out of 10" in quality["sentences"][0]["text"]
    assert cost["available"] is True and cost["sentences"]
    assert "6 Copilot Credits" in cost["sentences"][0]["text"]


@pytest.mark.asyncio
async def test_nothing_scored_and_no_credits_still_says_so_when_the_reads_run_side_by_side(
    client, monkeypatch
):
    """The case the early exit used to cover, now that there is no early exit.

    ``_quality`` and ``_cost`` used to read the current window, return their
    "nothing recorded" note if it was empty, and only read the earlier window
    if it was not. They now read nothing at all: both windows are read beside
    each other in ``briefing()``, on sessions of their own, and the note is
    chosen afterwards from the figures. So a tenant with nothing scored and no
    credits in the window being reported on is the one tenant whose earlier
    window is read for no reason, and the only one that hands a sentence-builder
    an empty report at all.

    The test above this one seeds ``_scores`` and ``_credits``, so both of its
    windows always carry figures and neither of those two paths is ever taken.
    Without this test the concurrent fan-out would be proven only on the data
    it was built for.
    """
    from shared import db

    await _world()
    monkeypatch.setattr(db, "reads_run_concurrently", lambda: True)

    r = await client.get("/metrics/exec/briefing", headers=_as("exec-oid"))
    assert r.status_code == 200, r.text
    body = r.json()

    sections = _sections(body)
    quality, cost = sections["quality"], sections["cost"]
    assert quality["available"] is False and quality["sentences"] == []
    assert quality["note"] == (
        "No Cowork briefs have been scored in this window. Scoring is "
        "optional and runs only when the analysis model is switched on."
    )
    assert cost["available"] is False and cost["sentences"] == []
    assert cost["note"] == (
        "No Copilot Credit use has been recorded for this window. "
        "Credits are read from Microsoft on every collection run; if "
        "they are missing, the credit permission check on the "
        "Administration page says which permission is short."
    )
    # The other five still arrived, in the order a reader reads them in.
    assert [sec["key"] for sec in body["sections"]] == [
        "adoption",
        "volume",
        "apps",
        "departments",
        "cowork",
        "quality",
        "cost",
    ]
    for key in ("adoption", "volume", "departments", "apps", "cowork"):
        assert sections[key]["available"] is True, key
