"""The two-pass rollups still add up the way the one-pass versions did.

``api.usage.rollup``, ``api.usage._apps``, ``api.usage._departments``,
``api.usage._monthly``'s ``totals`` query, ``api.surfaces._surfaces``,
``api.surfaces._languages`` and the summary query at the top of
``api.surfaces.where_used`` were all rewritten to count in two passes instead
of one, purely for speed: PostgreSQL cannot hash-aggregate a query carrying a
``COUNT(DISTINCT …)``, so it sorts every raw conversation row first, and on a
large tenant that sort dwarfs everything underneath it (measured, 1.4-2.9s of
a 1.8-3.5s statement — see *counting distinct people without sorting the
whole tenant* in ``api/usage.py``). The fix groups once by (group, person,
app) first — a plain aggregate bounded by the size of the directory — and
rolls that smaller relation up in a second pass.

That comment block argues the rewrite cannot change a single figure: a
distinct set is the same set deduped in one pass or two as long as the first
pass groups by the deduped column, a sum of sums is the sum, and a maximum of
maxima is the maximum. This file is the thing that holds the rewrite to that
argument rather than trusting it. One fixture, built with deliberate overlap
— a person in three apps and two surfaces, two people sharing a department
and an office, a licensed person missing from the directory entirely, a
blank-vs-null office pair, an excluded conversation, two prompt languages
written in part by the same person, an active person who never held a
licence, and two people who report to a third — and every expected figure
below is worked out by hand from that fixture, not read back from the code.
If a number disagrees with the code, that is what this file exists to catch.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from api import leaderboards, surfaces, usage
from api.surfaces import NO_LANGUAGE, NO_OFFICE
from api.usage import AppFilter, never_blank
from shared.models import ConversationInsight, EntraUser, LicensedUser, Message
from tests._payloads import BIZCHAT, COWORK, WORD
from worker.conversations import rebuild_conversations

AT = datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc)


def _naive(iso: str) -> datetime:
    """An ISO timestamp as a plain datetime, so a test can compare it to a
    literal without caring whether SQLite round-tripped the UTC tzinfo."""
    return datetime.fromisoformat(iso).replace(tzinfo=None)


def _message(
    conversation_id: str,
    user_id: str,
    message_id: str,
    text: str,
    at: datetime,
    app_class: str,
    *,
    conv_type: str,
    locale: str | None,
) -> Message:
    """A single stored prompt. Only prompts are ever stored now
    (``docs/specs/prompts-only-retention.md``), so ``kind`` is always
    ``"prompt"`` — there is no reply row left to parametrise it for."""
    return Message(
        conversation_id=conversation_id,
        message_id=message_id,
        user_id=user_id,
        kind="prompt",
        created_at=at,
        text=text,
        text_length=len(text),
        word_count=len(text.split()),
        app_class=app_class,
        conversation_type=conv_type,
        locale=locale,
        prompt_origin="typed",
    )


async def _conversation(
    session,
    conversation_id: str,
    *,
    user_id: str,
    app_class: str,
    conv_type: str,
    locale: str | None,
    at: datetime,
    prompts: int,
) -> None:
    """Collect one conversation the long way round: messages in, then the
    rollup the worker runs, so the conversation row says what a real one would.

    Each exchange used to seed a prompt and a reply 20 seconds later; replies
    are never stored any more, so the second message is a follow-up prompt
    instead. It keeps the fixture's ``:20``-second timestamps — several
    assertions below pin ``last_used_at`` to that offset — at the cost of
    doubling every stored prompt count against ``prompts``: a conversation
    seeded with ``prompts=N`` holds ``2N`` prompt rows, and every hand-worked
    total below is worked out on that basis.
    """
    for i in range(prompts):
        session.add(
            _message(
                conversation_id, user_id, f"{conversation_id}-p{i}",
                "What is our leave policy?",
                at + timedelta(minutes=i), app_class, conv_type=conv_type, locale=locale,
            )
        )
        session.add(
            _message(
                conversation_id, user_id, f"{conversation_id}-p{i}-followup",
                "Does that include public holidays?",
                at + timedelta(minutes=i, seconds=20), app_class, conv_type=conv_type,
                locale=locale,
            )
        )
    await session.flush()
    await rebuild_conversations(session, [conversation_id])


async def _seed(session) -> None:
    """One fixture, reused by every test below, with every overlap this file needs:

    * alice is in three apps (Cowork, Copilot Chat, Word) and two surfaces
      (Cowork, Copilot Chat at work), across three dates, with three different
      prompt counts and three different ``last_activity_at`` values — and she
      wrote prompts in both "en-AU" and with no locale at all.
    * bob shares alice's department (Finance) *and* office (Melbourne), and his
      second conversation is the latest activity in both groups — so a group's
      ``last_used_at`` has to come from the right person, not just the first one.
    * carol is in a different department, office and country (Marketing, Sydney,
      New Zealand), and one of her conversations is excluded.
    * dave holds a licence but has no row in the directory at all — the LEFT
      JOIN case — so his department/office/country all fold to "Unknown".
    * erin's office is a blank string, not NULL, which has to land in the same
      "No office recorded" group as dave's missing one rather than its own.
    * frank holds a licence, sits in his own office (Perth), and has no
      conversations whatsoever — the zero-activity row a rollup must still show.
    * grace shares carol's department, office and country but never holds a
      licence at all — so a group's ``people`` and its ``licensed_active`` have
      to disagree when an active person is not a licence holder, which nobody
      else in this fixture would catch.
    * alice and bob both report to carol, so the manager board's ``join=`` /
      ``display=`` path in :func:`api.usage.rollup` has a real team to roll up
      rather than an empty one.
    """
    session.add_all(
        [
            EntraUser(
                user_id="alice", display_name="Alice Nguyen", department="Finance",
                office_location="Melbourne", country="Australia", manager_id="carol",
            ),
            EntraUser(
                user_id="bob", display_name="Bob Okafor", department="Finance",
                office_location="Melbourne", country="Australia", manager_id="carol",
            ),
            EntraUser(
                user_id="carol", display_name="Carol Whitmore", department="Marketing",
                office_location="Sydney", country="New Zealand",
            ),
            EntraUser(
                user_id="erin", display_name="Erin Walsh", department="Marketing",
                office_location="  ", country=None,
            ),
            EntraUser(
                user_id="frank", display_name="Frank Ibori", department="Operations",
                office_location="Perth", country="Australia",
            ),
            EntraUser(
                user_id="grace", display_name="Grace Oduya", department="Marketing",
                office_location="Sydney", country="New Zealand",
            ),
            # dave is deliberately absent: a licence with no directory row.
            LicensedUser(user_id="alice"),
            LicensedUser(user_id="bob"),
            LicensedUser(user_id="carol"),
            LicensedUser(user_id="erin"),
            LicensedUser(user_id="frank"),
            LicensedUser(user_id="dave"),
            # grace is deliberately unlicensed: active without ever holding a
            # Copilot licence.
        ]
    )
    await session.flush()

    await _conversation(
        session, "alice-cowork-1", user_id="alice", app_class=COWORK,
        conv_type="coworkchat", locale="en-AU", at=AT, prompts=2,
    )
    await _conversation(
        session, "alice-bizchat-1", user_id="alice", app_class=BIZCHAT,
        conv_type="bizchat", locale="en-AU", at=AT + timedelta(days=10), prompts=1,
    )
    await _conversation(
        session, "alice-word-1", user_id="alice", app_class=WORD,
        conv_type="bizchat", locale=None, at=AT + timedelta(days=18), prompts=3,
    )
    await _conversation(
        session, "bob-bizchat-1", user_id="bob", app_class=BIZCHAT,
        conv_type="bizchat", locale="en-AU", at=AT + timedelta(days=1), prompts=4,
    )
    await _conversation(
        session, "bob-bizchat-2", user_id="bob", app_class=BIZCHAT,
        conv_type="bizchat", locale="en-AU", at=AT + timedelta(days=30), prompts=2,
    )
    await _conversation(
        session, "carol-bizchat-1", user_id="carol", app_class=BIZCHAT,
        conv_type="webchat", locale="fr-FR", at=AT + timedelta(days=5), prompts=2,
    )
    await _conversation(
        session, "carol-excluded-1", user_id="carol", app_class=BIZCHAT,
        conv_type="bizchat", locale="en-AU", at=AT + timedelta(days=6), prompts=1,
    )
    session.add(ConversationInsight(conversation_id="carol-excluded-1", kind="typed", excluded=True))
    await _conversation(
        session, "dave-bizchat-1", user_id="dave", app_class=BIZCHAT,
        conv_type="bizchat", locale="en-GB", at=AT + timedelta(days=3), prompts=1,
    )
    await _conversation(
        session, "erin-bizchat-1", user_id="erin", app_class=BIZCHAT,
        conv_type="bizchat", locale="es-ES", at=AT + timedelta(days=9), prompts=1,
    )
    await _conversation(
        session, "grace-bizchat-1", user_id="grace", app_class=BIZCHAT,
        conv_type="bizchat", locale="en-AU", at=AT + timedelta(days=7), prompts=2,
    )
    await session.commit()


@pytest.mark.asyncio
async def test_a_department_rollup_counts_each_person_once_and_sums_their_conversations(session):
    """Wrong if Finance's people/apps_used double-count alice across her three
    conversations, or if the conversation/prompt sums miss one of her or bob's,
    or if Marketing's licensed_active climbs to match its people instead of
    staying at 2 now that grace is active without ever holding a licence."""
    await _seed(session)
    rows = await usage.rollup(session, AppFilter(), never_blank(EntraUser.department), key="department")
    by_name = {r["department"]: r for r in rows}

    finance = by_name["Finance"]
    assert finance["conversations"] == 5       # alice 3 + bob 2
    # Doubled against the old prompt-and-reply fixture: each exchange is now
    # two stored prompts, not one of each. alice 4+2+6 + bob 8+4.
    assert finance["prompts"] == 24
    assert finance["people"] == 2
    assert finance["apps_used"] == 3           # Cowork, Copilot Chat, Word
    assert finance["licensed"] == 2
    assert finance["licensed_active"] == 2
    assert _naive(finance["last_used_at"]) == datetime(2026, 11, 1, 9, 1, 20)

    marketing = by_name["Marketing"]
    assert marketing["conversations"] == 3     # carol 1 (excluded one doesn't count) + erin 1 + grace 1
    assert marketing["prompts"] == 10          # carol 4 + erin 2 + grace 4
    assert marketing["people"] == 3            # carol, erin, grace
    assert marketing["apps_used"] == 1
    assert marketing["licensed"] == 2          # carol and erin hold a licence; grace never does
    # grace is active but holds no licence at all, so licensed_active (2) stays
    # below people (3) rather than rising to match it.
    assert marketing["licensed_active"] == 2
    assert _naive(marketing["last_used_at"]) == datetime(2026, 10, 11, 9, 0, 20)

    unknown = by_name["Unknown"]
    assert unknown["conversations"] == 1
    assert unknown["prompts"] == 2             # dave's one exchange, now two stored prompts
    assert unknown["people"] == 1
    assert unknown["licensed"] == 1
    assert unknown["licensed_active"] == 1


@pytest.mark.asyncio
async def test_an_office_rollup_folds_a_blank_and_a_missing_person_into_one_group(session):
    """Wrong if Melbourne's shared-office pair is counted as two groups, or if
    dave's missing directory row and erin's blank office land in two different
    "no office" rows instead of one, or if Sydney's licensed_active climbs to
    match its people instead of staying at 1 now that grace — active, never
    licensed — shares the office with carol."""
    await _seed(session)
    rows = await usage.rollup(
        session, AppFilter(), never_blank(EntraUser.office_location, unknown=NO_OFFICE),
        key="office",
    )
    by_name = {r["office"]: r for r in rows}

    melbourne = by_name["Melbourne"]
    assert melbourne["conversations"] == 5
    assert melbourne["prompts"] == 24          # same people as Finance, doubled the same way
    assert melbourne["people"] == 2
    assert melbourne["apps_used"] == 3
    assert _naive(melbourne["last_used_at"]) == datetime(2026, 11, 1, 9, 1, 20)

    sydney = by_name["Sydney"]
    assert sydney["conversations"] == 2    # carol 1 + grace 1
    assert sydney["prompts"] == 8          # carol 4 + grace 4
    assert sydney["people"] == 2           # carol, grace
    assert sydney["licensed"] == 1         # only carol holds a licence
    # grace is active but holds no licence, so licensed_active (1) stays below
    # people (2) rather than rising to match it.
    assert sydney["licensed_active"] == 1

    no_office = by_name[NO_OFFICE]
    assert no_office["conversations"] == 2     # dave (missing directory row) + erin (blank)
    assert no_office["prompts"] == 4           # dave 2 + erin 2
    assert no_office["people"] == 2
    assert no_office["licensed"] == 2
    assert _naive(no_office["last_used_at"]) == datetime(2026, 10, 11, 9, 0, 20)


@pytest.mark.asyncio
async def test_a_licensed_office_with_no_activity_still_gets_a_zero_row(session):
    """Wrong if Perth — frank's office, which holds a licence and used nothing —
    is dropped from the table instead of shown with zeros, or if its zero
    conversations leak into another group's total."""
    await _seed(session)
    rows = await usage.rollup(
        session, AppFilter(), never_blank(EntraUser.office_location, unknown=NO_OFFICE),
        key="office",
    )
    perth = next(r for r in rows if r["office"] == "Perth")
    assert perth["conversations"] == 0
    assert perth["prompts"] == 0
    assert perth["people"] == 0
    assert perth["apps_used"] == 0
    assert perth["licensed"] == 1
    assert perth["licensed_active"] == 0
    assert perth["last_used_at"] is None

    total_conversations = sum(r["conversations"] for r in rows)
    assert total_conversations == 9


@pytest.mark.asyncio
async def test_apps_counts_people_per_app_not_per_conversation(session):
    """Wrong if the Copilot Chat app's people figure counts bob twice for his
    two conversations, or if alice's Word conversation (filed under "bizchat"
    as a surface) is miscounted as a Copilot Chat conversation because of that."""
    await _seed(session)
    apps = {a["app_name"]: a for a in await usage._apps(session, AppFilter(), total=9)}

    cowork = apps["Cowork"]
    assert cowork["conversations"] == 1
    assert cowork["prompts"] == 4
    assert cowork["people"] == 1
    assert cowork["first_date"] == "2026-10-02"
    assert cowork["last_date"] == "2026-10-02"

    chat = apps["Copilot Chat"]
    # alice, bob x2, carol, dave, erin, grace (not carol's excluded one)
    assert chat["conversations"] == 7
    # alice 2 + bob 8+4 + carol 4 + dave 2 + erin 2 + grace 4 — doubled, since
    # each exchange is now two stored prompts rather than a prompt and a reply.
    assert chat["prompts"] == 26
    assert chat["people"] == 6
    assert chat["first_date"] == "2026-10-03"
    assert chat["last_date"] == "2026-11-01"

    word = apps["Word"]
    assert word["conversations"] == 1
    assert word["prompts"] == 6
    assert word["people"] == 1
    assert word["first_date"] == "2026-10-20"
    assert word["last_date"] == "2026-10-20"


@pytest.mark.asyncio
async def test_departments_counts_people_and_apps_used_per_department(session):
    """Wrong if Finance's apps_used comes out as anything but 3 (alice alone
    covers all three), or if Marketing's three people collapse into fewer."""
    await _seed(session)
    depts = {d["department"]: d for d in await usage._departments(session, AppFilter(), min_group=1, anonymous=False)}

    finance = depts["Finance"]
    assert finance["conversations"] == 5
    assert finance["prompts"] == 24            # alice 4+2+6 + bob 8+4
    assert finance["people"] == 2
    assert finance["apps_used"] == 3

    marketing = depts["Marketing"]
    assert marketing["conversations"] == 3     # carol 1 + erin 1 + grace 1
    assert marketing["prompts"] == 10          # carol 4 + erin 2 + grace 4
    assert marketing["people"] == 3            # carol, erin, grace
    assert marketing["apps_used"] == 1

    unknown = depts["Unknown"]
    assert unknown["conversations"] == 1
    assert unknown["prompts"] == 2             # dave's one exchange, now two stored prompts
    assert unknown["people"] == 1
    assert unknown["apps_used"] == 1


@pytest.mark.asyncio
async def test_surfaces_counts_alices_two_surfaces_without_merging_them(session):
    """Wrong if alice's two conversations on "Copilot Chat at work" (bizchat-1
    and word-1, different apps but the same surface) are counted as two people
    there, or if her Cowork conversation leaks into that same row."""
    await _seed(session)
    named = {s["surface"]: s for s in await surfaces._surfaces(session, AppFilter())}

    cowork = named["Cowork"]
    assert cowork["conversations"] == 1
    assert cowork["prompts"] == 4
    assert cowork["people"] == 1

    at_work = named["Copilot Chat at work"]
    assert at_work["conversations"] == 7   # alice x2, bob x2, dave, erin, grace
    # alice 2+6, bob 8+4, dave 2, erin 2, grace 4 — doubled, since each exchange
    # is now two stored prompts rather than a prompt and a reply.
    assert at_work["prompts"] == 28
    assert at_work["people"] == 5          # alice, bob, dave, erin, grace

    on_web = named["Copilot Chat on the web"]
    assert on_web["conversations"] == 1
    assert on_web["prompts"] == 4
    assert on_web["people"] == 1


@pytest.mark.asyncio
async def test_languages_keeps_alices_two_locales_as_separate_rows(session):
    """Wrong if alice's "en-AU" prompts and her locale-less ones get merged into
    one row, or if either row's people figure counts someone who didn't write
    in that locale."""
    await _seed(session)
    rows = await surfaces._languages(session, AppFilter())
    by_locale = {r["locale"]: r for r in rows}

    en_au = by_locale["en-AU"]
    assert en_au["prompts"] == 22    # alice 4+2, bob 8+4, grace 4 — doubled
    assert en_au["people"] == 3      # alice, bob, grace

    blank = by_locale[None]
    assert blank["prompts"] == 6     # alice's word-1, doubled
    assert blank["people"] == 1
    assert [r["language"] for r in rows if r["locale"] is None] == [NO_LANGUAGE]

    fr_fr = by_locale["fr-FR"]
    assert fr_fr["prompts"] == 4
    assert fr_fr["people"] == 1
    assert fr_fr["language"] == "French"


@pytest.mark.asyncio
async def test_where_used_summary_sums_everyone_once(session):
    """Wrong if the summary's people figure double-counts bob's two
    conversations or alice's three, or if carol's excluded conversation
    still finds its way into the conversation/prompt totals."""
    await _seed(session)
    report = await surfaces.where_used(session, f=AppFilter())
    summary = report["summary"]
    assert summary["conversations"] == 9
    assert summary["people"] == 6
    assert summary["prompts"] == 36    # doubled: every exchange is now two stored prompts


@pytest.mark.asyncio
async def test_monthly_totals_count_a_person_once_in_a_month_they_used_twice(session):
    """Wrong if October's people figure counts alice three times — once per
    conversation, since she has three in that month — instead of once, or if
    its conversations figure drops or double-counts any of the month's six
    conversations."""
    await _seed(session)
    # total only feeds each app's share_pct, which this test never reads.
    apps = await usage._apps(session, AppFilter(), total=1)
    months = {
        m["month"]: m
        for m in await usage._monthly(
            session, AppFilter(), apps=[a["app_name"] for a in apps]
        )
    }

    october = months["2026-10"]
    # alice alone has three conversations in October — cowork-1 (Oct 2),
    # bizchat-1 (Oct 12), word-1 (Oct 20) — which is exactly the case
    # month_grain's own (month, user_id) pass exists to get right: counted
    # naively per conversation instead of per distinct person, October's
    # people figure would read 8, not 6.
    assert october["people"] == 6          # alice, bob, carol, dave, erin, grace
    assert october["conversations"] == 8   # alice 3 + bob 1 + carol 1 + dave 1 + erin 1 + grace 1
    assert october["Cowork"] == 1
    assert october["Copilot Chat"] == 6    # alice's bizchat-1 + bob, carol, dave, erin, grace
    assert october["Word"] == 1

    november = months["2026-11"]
    assert november["people"] == 1         # bob, alone with his second conversation
    assert november["conversations"] == 1


@pytest.mark.asyncio
async def test_manager_board_groups_by_id_and_shows_the_managers_name(session):
    """Wrong if the manager board groups people by the manager's display name
    instead of their id (which would merge two different managers who happen
    to share a name), or if carol's team shows anything but the sum of her two
    reports' own figures — the ``join=``/``display=`` path in
    :func:`api.usage.rollup`, exercised the way :func:`api.leaderboards.leaderboards`
    actually calls it rather than a copy of its arguments."""
    await _seed(session)
    report = await leaderboards.leaderboards(session, f=AppFilter())
    managers = {m["manager_id"]: m for m in report["managers"]}

    carol_team = managers["carol"]
    assert carol_team["manager"] == "Carol Whitmore"
    assert carol_team["people"] == 2            # alice, bob
    assert carol_team["conversations"] == 5     # alice 3 + bob 2
    assert carol_team["prompts"] == 24          # alice 12 + bob 12 — doubled
    assert carol_team["licensed"] == 2          # alice and bob both hold a licence
    assert carol_team["licensed_active"] == 2
