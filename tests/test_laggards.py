"""Unused licences, and pairing people up without naming a problem.

Four of these guard decisions that are invisible on the finished page and were
wrong in the product this report came from. Inactivity is defined by the dates
the reader chose, not by a thirty-day window baked into the code. Last use is
all-time, because a last use narrowed by the same selection that defines
"inactive" is blank by definition. A group too small to have a meaningful
average is not paired at all. And one person is never offered as everyone's
coach, however quiet their team is.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from api import laggards, usage
from api.usage import AppFilter
from shared.models import ConversationInsight, EntraUser, LicensedUser, Message
from tests._payloads import BIZCHAT
from worker.conversations import rebuild_conversations

AT = datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc)
LONG_AGO = datetime(2026, 8, 5, 9, 0, tzinfo=timezone.utc)


async def _conversation(
    session, conversation_id: str, *, user_id: str, at: datetime = AT
) -> None:
    # Copilot's reply is never retained (docs/specs/prompts-only-retention.md),
    # so a conversation here is the one message that is: a person's prompt.
    # Nothing in this file counts messages rather than conversations, so one
    # row is as meaningful as two were.
    text = "What is our leave policy?"
    session.add(
        Message(
            conversation_id=conversation_id,
            message_id=f"{conversation_id}-prompt",
            user_id=user_id,
            kind="prompt",
            created_at=at,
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


async def _person(session, user_id: str, name: str, department: str, office: str) -> None:
    session.add(
        EntraUser(
            user_id=user_id,
            display_name=name,
            department=department,
            office_location=office,
            job_title="Analyst",
            country="Australia",
        )
    )
    session.add(LicensedUser(user_id=user_id))


async def _busy(session, user_id: str, times: int, *, at: datetime = AT) -> None:
    for i in range(times):
        await _conversation(session, f"{user_id}-{i}", user_id=user_id, at=at)


async def _tenant(session) -> None:
    """Four departments, each a different shape the pairing has to handle.

    Operations has enough people and enough activity to pair properly. Support
    has one active person and twelve quiet ones, which is where the old
    product's pairing named that one person twelve times. Legal is below the
    minimum group size. Archive holds licences nobody has ever used.
    """
    await _person(session, "ops-busy-1", "Ada Mwangi", "Operations", "Melbourne")
    await _person(session, "ops-busy-2", "Ben Larsen", "Operations", "Melbourne")
    await _person(session, "ops-mid", "Cleo Hart", "Operations", "Melbourne")
    await _person(session, "ops-quiet-1", "Dev Shah", "Operations", "Melbourne")
    await _person(session, "ops-quiet-2", "Eve Bianchi", "Operations", "Sydney")
    await _person(session, "ops-quiet-3", "Finn Doyle", "Operations", "Sydney")

    await _person(session, "sup-busy", "Gita Rao", "Support", "Sydney")
    for i in range(12):
        await _person(session, f"sup-quiet-{i}", f"Support Person {i}", "Support", "Sydney")

    await _person(session, "legal-1", "Hana Suzuki", "Legal", "Melbourne")
    await _person(session, "legal-2", "Ivan Petrov", "Legal", "Melbourne")

    for i in range(5):
        await _person(session, f"arc-{i}", f"Archive Person {i}", "Archive", "Perth")

    await session.flush()

    await _busy(session, "ops-busy-1", 8)
    await _busy(session, "ops-busy-2", 5)
    await _busy(session, "ops-mid", 4)
    # Dev used Copilot once, in August — so a selection starting in September
    # says they used nothing, while their last use is still a real date.
    await _conversation(session, "ops-quiet-1-old", user_id="ops-quiet-1", at=LONG_AGO)
    await _busy(session, "sup-busy", 2)
    await session.commit()


@pytest.mark.asyncio
async def test_a_licence_holder_with_no_activity_is_on_the_list(session):
    """The whole point, and the thing the per-person Usage table cannot do: it
    is built from conversations, so somebody with none is simply absent."""
    await _tenant(session)

    report = await laggards.laggards(session, f=AppFilter(departments=["Operations"]))
    names = {p["name"] for p in report["people"]}
    assert names == {"Eve Bianchi", "Finn Doyle"}
    assert report["summary"]["licensed"] == 6
    assert report["summary"]["unused"] == 2
    assert report["summary"]["never_used"] == 2
    assert report["summary"]["unused_pct"] == pytest.approx(33.3, abs=0.1)


@pytest.mark.asyncio
async def test_inactive_means_inactive_in_the_dates_the_reader_chose(session):
    """The Usage Reporter hardcoded thirty days, so the page answered a
    question nobody on it had asked. Narrow to September onwards and Dev, who
    last used Copilot in August, is on the list."""
    await _tenant(session)

    report = await laggards.laggards(
        session,
        f=AppFilter(departments=["Operations"], date_from=date(2026, 9, 1)),
    )
    names = {p["name"] for p in report["people"]}
    assert names == {"Dev Shah", "Eve Bianchi", "Finn Doyle"}

    dev = next(p for p in report["people"] if p["name"] == "Dev Shah")
    # Last use is all-time and unfiltered. Narrowed by the same selection it
    # would be null — which is what the old page showed, a column of dashes.
    assert dev["last_used_at"].startswith("2026-08-05")
    assert dev["days_since_last"] is not None
    assert dev["conversations_ever"] == 1
    assert report["summary"]["never_used"] == 2
    assert report["summary"]["lapsed"] == 1


@pytest.mark.asyncio
async def test_the_page_can_say_which_question_it_is_answering(session):
    await _tenant(session)

    all_time = await laggards.laggards(session, f=AppFilter())
    assert all_time["window"]["all_time"] is True

    windowed = await laggards.laggards(session, f=AppFilter(date_from=date(2026, 9, 1)))
    assert windowed["window"]["all_time"] is False
    assert windowed["window"]["date_from"] == "2026-09-01"


@pytest.mark.asyncio
async def test_each_department_carries_its_own_unused_licences(session):
    """Ranked by the figure the reader came for. Ranked by adoption instead,
    Legal's two unused licences would sit above Support's twelve."""
    await _tenant(session)

    report = await laggards.laggards(session, f=AppFilter())
    depts = {d["department"]: d for d in report["departments"]}
    assert depts["Support"]["licensed"] == 13
    assert depts["Support"]["unused"] == 12
    assert depts["Operations"]["unused"] == 2
    assert depts["Archive"]["unused"] == 5
    assert [d["department"] for d in report["departments"]][0] == "Support"


@pytest.mark.asyncio
async def test_the_unused_licences_export_is_a_spreadsheet_a_person_can_read(session):
    await _tenant(session)

    report = await laggards.laggards(session, f=AppFilter(departments=["Operations"]), limit=None)
    header, rows = laggards.laggards_csv(report)
    assert header[0] == "Person"
    text = "".join(usage.csv_rows(header, rows))
    out = list(csv.reader(io.StringIO(text[len(usage.BOM):])))
    assert out[0] == header
    assert len(out) == 3
    assert len(out[1]) == len(header)


@pytest.mark.asyncio
async def test_the_export_has_every_row_even_when_the_page_is_capped(session):
    """The page says the export has all of them, so the cap must not reach it."""
    await _tenant(session)

    capped = await laggards.laggards(session, f=AppFilter(), limit=3)
    assert len(capped["people"]) == 3
    # The count stays the whole truth even when the rows are cut.
    assert capped["summary"]["unused"] == 21

    whole = await laggards.laggards(session, f=AppFilter(), limit=None)
    assert len(whole["people"]) == 21


@pytest.mark.asyncio
async def test_a_quiet_person_is_matched_with_a_colleague_who_is_not(session):
    await _tenant(session)

    report = await laggards.coaching_pairs(session, f=AppFilter(), group_by="department")
    ops = next(g for g in report["groups"] if g["group"] == "Operations")
    assert ops["licensed"] == 6
    assert ops["conversations"] == 18
    assert ops["average"] == 3
    assert ops["threshold"] == 1.5
    assert {p["name"] for p in ops["pairs"]} == {"Dev Shah", "Eve Bianchi", "Finn Doyle"}
    # Every pair names a colleague who used more, with the gap spelled out.
    for p in ops["pairs"]:
        assert p["coach_conversations"] > p["conversations"]
        assert p["gap"] == p["coach_conversations"] - p["conversations"]
    assert [c["name"] for c in ops["coaches"]] == ["Ada Mwangi", "Ben Larsen", "Cleo Hart"]


@pytest.mark.asyncio
async def test_one_colleague_is_never_everybodys_coach(session):
    """Support has one active person and twelve quiet ones. The old pairing
    cycled the leaders with a modulo and produced twelve rows all naming that
    one person, which is not a suggestion anybody can act on."""
    await _tenant(session)

    report = await laggards.coaching_pairs(session, f=AppFilter(), group_by="department")
    support = next(g for g in report["groups"] if g["group"] == "Support")
    assert len(support["pairs"]) == laggards.MAX_PER_COACH
    assert support["quiet"] == 12
    # The nine nobody can be paired with are counted and said, not dropped.
    assert support["unpaired"] == 9
    assert {p["coach_name"] for p in support["pairs"]} == {"Gita Rao"}

    counts: dict[str, int] = {}
    for g in report["groups"]:
        for p in g["pairs"]:
            counts[p["coach_name"]] = counts.get(p["coach_name"], 0) + 1
    assert max(counts.values()) <= laggards.MAX_PER_COACH


@pytest.mark.asyncio
async def test_a_group_too_small_to_have_an_average_is_not_paired(session):
    """Legal is two people. Paired, the report would hand somebody a page that
    says "you are the problem, they are the example" about one colleague."""
    await _tenant(session)

    report = await laggards.coaching_pairs(session, f=AppFilter(), group_by="department")
    assert report["min_group"] == 5
    assert "Legal" not in {g["group"] for g in report["groups"]}
    assert report["summary"]["small_groups"] >= 1


@pytest.mark.asyncio
async def test_a_group_where_nobody_used_anything_has_nobody_to_learn_from(session):
    """Archive holds five licences and no activity. There is no colleague in it
    to pair with, and inventing one would be a suggestion that cannot be
    followed — those licences belong in the unused list instead."""
    await _tenant(session)

    report = await laggards.coaching_pairs(session, f=AppFilter(), group_by="department")
    assert "Archive" not in {g["group"] for g in report["groups"]}
    assert report["summary"]["groups_without_a_coach"] == 1

    unused = await laggards.laggards(session, f=AppFilter(departments=["Archive"]))
    assert unused["summary"]["unused"] == 5


@pytest.mark.asyncio
async def test_the_thresholds_travel_with_the_payload(session):
    """The page states the rule in the reader's own words, so it has to be told
    the rule rather than repeating a number somebody typed into a component."""
    await _tenant(session)

    report = await laggards.coaching_pairs(session, f=AppFilter())
    assert report["quiet_share_pct"] == 50
    assert report["max_per_coach"] == laggards.MAX_PER_COACH
    assert report["min_group"] == 5
    assert report["group_by"] == "department"


@pytest.mark.asyncio
async def test_pairs_can_be_grouped_by_office_too(session):
    await _tenant(session)

    report = await laggards.coaching_pairs(session, f=AppFilter(), group_by="office")
    groups = {g["group"] for g in report["groups"]}
    # Melbourne is Operations' three busiest plus Legal's two, Sydney is
    # Support plus two of Operations.
    assert "Sydney" in groups
    assert all(g["licensed"] >= report["min_group"] for g in report["groups"])


@pytest.mark.asyncio
async def test_the_pairs_export_is_one_row_a_pair(session):
    await _tenant(session)

    report = await laggards.coaching_pairs(session, f=AppFilter())
    header, rows = laggards.pairs_csv(report)
    assert header[0] == "Department"
    assert len(rows) == report["summary"]["pairs"]
    text = "".join(usage.csv_rows(header, rows))
    out = list(csv.reader(io.StringIO(text[len(usage.BOM):])))
    assert out[0] == header
    assert len(out[1]) == len(header)


@pytest.mark.asyncio
async def test_activity_an_administrator_excluded_is_not_a_last_use(session):
    """A pilot marked as test activity is not activity anywhere else in the
    product, so somebody whose only conversations were the pilot is on this
    list. Their last use has to be blank as well: a date there would
    contradict the column beside it, and it would quietly drop them from
    "never used it once", which is the figure the page is for."""
    await _person(session, "pilot", "Jun Park", "Operations", "Melbourne")
    await session.flush()
    await _conversation(session, "pilot-1", user_id="pilot")
    insight = await session.get(ConversationInsight, "pilot-1")
    if insight is None:
        insight = ConversationInsight(conversation_id="pilot-1")
        session.add(insight)
    insight.excluded = True
    await session.commit()

    report = await laggards.laggards(session, f=AppFilter())
    person = next(p for p in report["people"] if p["name"] == "Jun Park")
    assert person["last_used_at"] is None
    assert person["days_since_last"] is None
    assert person["conversations_ever"] == 0
    assert report["summary"]["never_used"] == 1

    # The one switch moves both sides together: tick "include test activity"
    # and the pilot is activity again, so Jun is not on the list at all.
    with_test = await laggards.laggards(session, f=AppFilter(include_excluded=True))
    assert with_test["summary"]["unused"] == 0


@pytest.mark.asyncio
async def test_people_with_no_department_are_not_paired_with_each_other(session):
    """"No department recorded" is not a department. Everywhere else in the
    product it is one honest row, but a pair is a claim that two people are
    colleagues, and six people who share only a blank field are strangers."""
    for i in range(6):
        session.add(
            EntraUser(
                user_id=f"blank-{i}",
                display_name=f"Unfiled Person {i}",
                office_location="Perth",
                country="Australia",
            )
        )
        session.add(LicensedUser(user_id=f"blank-{i}"))
    await session.flush()
    await _busy(session, "blank-0", 6)
    await session.commit()

    report = await laggards.coaching_pairs(session, f=AppFilter(), group_by="department")
    assert report["groups"] == []
    assert report["summary"]["pairs"] == 0
    # Counted and said, rather than silently missing from the page.
    assert report["summary"]["ungrouped"] == 6

    # Grouped by office they *are* colleagues, and the same people pair.
    by_office = await laggards.coaching_pairs(session, f=AppFilter(), group_by="office")
    assert [g["group"] for g in by_office["groups"]] == ["Perth"]
    assert by_office["summary"]["ungrouped"] == 0


@pytest.mark.asyncio
async def test_a_group_where_nobody_is_quiet_is_counted_not_dropped(session):
    """Five people all using Copilot at about the same rate is the good
    outcome, and the page says so in a line of its own. Dropped silently, the
    reasons under the table would not account for every department."""
    for i in range(5):
        await _person(session, f"even-{i}", f"Even Person {i}", "Dispatch", "Perth")
    await session.flush()
    for i in range(5):
        await _busy(session, f"even-{i}", 2)
    await session.commit()

    report = await laggards.coaching_pairs(session, f=AppFilter(), group_by="department")
    assert report["groups"] == []
    assert report["summary"]["quiet"] == 0
    assert report["summary"]["groups_with_nobody_quiet"] == 1


@pytest.mark.asyncio
async def test_every_group_is_accounted_for_under_the_table(session):
    """The four reasons plus the groups on the table are every bucket there
    is — a department in none of them is one somebody will ask about."""
    await _tenant(session)

    report = await laggards.coaching_pairs(session, f=AppFilter(), group_by="department")
    s = report["summary"]
    counted = (
        s["groups"]
        + s["small_groups"]
        + s["groups_without_a_coach"]
        + s["groups_with_nobody_quiet"]
    )
    assert counted == 4  # Operations, Support, Legal, Archive
    assert s["ungrouped"] == 0


@pytest.mark.asyncio
async def test_the_slicers_narrow_both_reports(session):
    await _tenant(session)

    unused = await laggards.laggards(session, f=AppFilter(departments=["Support"]))
    assert unused["summary"]["licensed"] == 13
    assert unused["summary"]["unused"] == 12

    pairs = await laggards.coaching_pairs(
        session, f=AppFilter(departments=["Support"]), group_by="department"
    )
    assert [g["group"] for g in pairs["groups"]] == ["Support"]


# --- the same count, as a finding on the Wastage page (phase 7d) ---------------


@pytest.mark.asyncio
async def test_unused_licences_can_be_drawn_as_a_wastage_finding(session):
    """One card, in the shape ``/metrics/findings`` already sends, so the page
    concatenates the two lists and groups them by kind rather than learning a
    second payload."""
    await _tenant(session)

    report = await laggards.laggards(session, f=AppFilter(), limit=0)
    found = laggards.unused_licence_finding(report)
    assert len(found) == 1
    f = found[0]

    assert f["kind"] == laggards.UNUSED_LICENCES == "unused_licences"
    assert f["finding_id"] == f["kind"]  # only ever one, so the id is constant
    assert f["weight"] == 21
    assert f["severity"] == "high"  # 21 of 26 is well over a quarter
    assert f["headline"] == "Copilot licences nobody is using"
    assert "21 of 26 Copilot licences (80.8%)" in f["detail"]
    assert f["evidence"]["licensed"] == 26
    assert f["evidence"]["never_used"] == 21 and f["evidence"]["lapsed"] == 0
    # The thresholds travel with the payload, like the pairing report's do:
    # a rule the reader cannot see is a rule they cannot argue with.
    assert f["evidence"]["high_pct"] == laggards.UNUSED_HIGH_PCT
    assert f["evidence"]["medium_pct"] == laggards.UNUSED_MEDIUM_PCT
    # A licence is billed per seat by Microsoft, not in Cowork credits, so a
    # credit figure here would read as "this many credits wasted".
    assert f["credits"] is None

    # The departments with the most going unused, worst first and capped.
    assert f["evidence"]["departments"] == [
        {"department": "Support", "unused": 12},
        {"department": "Archive", "unused": 5},
        {"department": "Operations", "unused": 2},
    ]
    assert "Most are in Support (12), Archive (5), Operations (2)." in f["detail"]


@pytest.mark.asyncio
async def test_the_licence_finding_names_nobody(session):
    """The counts belong on Wastage and the people belong on *Laggards & pairs*,
    which is the page that prints what may and may not be done with a list of
    named colleagues above it
    (``docs/implementation/07-privacy-and-data.md`` → P3). A card that named
    people would move that list onto a page carrying no such warning."""
    await _tenant(session)

    report = await laggards.laggards(session, f=AppFilter(), limit=0)
    f = laggards.unused_licence_finding(report)[0]

    assert f["user_id"] is None and f["user_name"] is None
    assert f["department"] is None
    # Not a schedule or a task either, so the page draws no "see the runs"
    # button on it — there is nothing to open.
    assert f["schedule_id"] is None and f["conversation_id"] is None

    # And no name reaches the page by the back door, through the prose or the
    # evidence. Surnames, because "Support" is a department the detail does name.
    blob = json.dumps(f)
    for surname in ("Mwangi", "Larsen", "Hart", "Shah", "Bianchi", "Doyle", "Rao"):
        assert surname not in blob


@pytest.mark.asyncio
async def test_the_licence_finding_counts_every_copilot_app(session):
    """Acceptance 7d.1, at the level the arithmetic happens.

    Every conversation in this tenant is a Copilot Chat one and not a single
    person has handed anything over to Cowork. A count of "licence holders who
    have not used Cowork" would therefore be all 26 of them; the honest answer
    is the 21 who have used no Copilot app at all. Ada Mwangi's eight Copilot
    Chat conversations are Copilot use, and she is not on this count.

    It holds because the finding is shaped from the report :func:`laggards`
    already produced rather than from a second licence query of its own — there
    is no second definition of "active" here to drift.
    """
    await _tenant(session)

    report = await laggards.laggards(session, f=AppFilter(), limit=0)
    f = laggards.unused_licence_finding(report)[0]
    assert f["evidence"]["licensed"] == 26
    assert f["weight"] == 21
    assert "every Microsoft Copilot app, not Cowork alone" in f["detail"]


@pytest.mark.asyncio
async def test_the_licence_finding_inherits_the_selection(session):
    """Narrowed to Support, this is Support's unused licences. Left at the
    tenant's figure it would contradict every number above it on the page."""
    await _tenant(session)

    report = await laggards.laggards(
        session, f=AppFilter(departments=["Support"]), limit=0
    )
    f = laggards.unused_licence_finding(report)[0]
    assert f["weight"] == 12
    assert f["evidence"]["licensed"] == 13
    assert f["evidence"]["departments"] == [{"department": "Support", "unused": 12}]


@pytest.mark.asyncio
async def test_the_licence_finding_says_which_question_it_answered(session):
    """The same point the page itself makes, carried into the card: with no
    dates chosen "unused" means "never, in anything collected", which is the
    harsher question. Saying the wrong one of the two is how a reader comes to
    believe a licence has never been opened when it was simply quiet in
    September."""
    await _tenant(session)

    all_time = laggards.unused_licence_finding(
        await laggards.laggards(session, f=AppFilter(), limit=0)
    )[0]
    assert "in anything collected so far" in all_time["detail"]
    assert all_time["evidence"]["all_time"] is True

    windowed = laggards.unused_licence_finding(
        await laggards.laggards(
            session, f=AppFilter(date_from=date(2026, 9, 1)), limit=0
        )
    )[0]
    assert "in the dates this page is showing" in windowed["detail"]
    assert windowed["evidence"]["date_from"] == "2026-09-01"
    # Dev Shah last used Copilot in August, so inside this window his licence is
    # one that went quiet rather than one never opened — and the card says both
    # halves rather than one number that hides the difference.
    assert windowed["evidence"]["never_used"] == 21
    assert windowed["evidence"]["lapsed"] == 1
    assert "21 have never been used once; 1 was used and went quiet" in windowed["detail"]


@pytest.mark.asyncio
async def test_nothing_unused_is_not_a_finding(session):
    """Every stored kind works this way: no row, no section, no heading. A card
    reading "0 licences unused" is a reader's attention spent on nothing."""
    for i in range(3):
        await _person(session, f"keen-{i}", f"Keen Person {i}", "Dispatch", "Perth")
    await session.flush()
    for i in range(3):
        await _busy(session, f"keen-{i}", 2)
    await session.commit()

    report = await laggards.laggards(session, f=AppFilter(), limit=0)
    assert report["summary"]["licensed"] == 3
    assert report["summary"]["unused"] == 0
    assert laggards.unused_licence_finding(report) == []


def _report(unused: int, licensed: int) -> dict:
    """A laggards report carrying only the fields the finding reads."""
    return {
        "summary": {
            "licensed": licensed,
            "unused": unused,
            "unused_pct": round(100 * unused / licensed, 1),
            "never_used": unused,
            "lapsed": 0,
        },
        "departments": [],
        "window": {"date_from": None, "date_to": None, "all_time": True},
    }


def test_how_loud_the_licence_finding_is_follows_the_share_not_the_count():
    """A hundred unused licences out of a hundred thousand is not the loudest
    thing on anybody's page; a hundred out of two hundred is. Both thresholds
    are checked on their boundary, because those are the two numbers the page
    prints in words beside the card."""

    def sev(unused: int, licensed: int) -> str:
        return laggards.unused_licence_finding(_report(unused, licensed))[0]["severity"]

    assert sev(25, 100) == "high"  # exactly a quarter
    assert sev(24, 100) == "medium"
    assert sev(10, 100) == "medium"  # exactly a tenth
    assert sev(9, 100) == "low"
    # The same count, loud on a small selection and quiet on a large one.
    assert sev(100, 200) == "high"
    assert sev(100, 100_000) == "low"


def test_the_licence_finding_reads_as_one_licence_when_there_is_one():
    """Singular and plural, because the card is a sentence somebody reads and
    "1 of 1 Copilot licences" is the sort of thing that makes a reader stop
    trusting the rest of the figure."""
    one = laggards.unused_licence_finding(_report(1, 1))[0]
    assert "1 of 1 Copilot licence (100.0%)" in one["detail"]
    assert "1 has never been used once" in one["detail"]
