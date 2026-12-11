"""Where it's used says what the data can honestly say, and no more.

The page's name invites a reading the data does not support. There is no IP
address, no device and no coordinate anywhere in what we collect, so "where"
can only mean two things: which Copilot surface the person was in, and where
the directory says that person sits. These tests pin both, and pin the three
ways a rollup of a directory attribute goes quietly wrong — a blank and a null
shown as two groups, a group that holds licences and used nothing dropped off
the page, and an adoption figure whose numerator and denominator are different
populations.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from api import surfaces
from api.surfaces import NO_COUNTRY, NO_LANGUAGE, NO_OFFICE, NO_SURFACE
from api.usage import AppFilter
from shared.models import EntraUser, LicensedUser, Message
from tests._payloads import BIZCHAT
from worker.conversations import rebuild_conversations

AT = datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc)


def _message(
    conversation_id: str,
    user_id: str,
    message_id: str,
    kind: str,
    at: datetime,
    *,
    conv_type: str | None,
    locale: str | None,
) -> Message:
    text = "What is our leave policy?" if kind == "prompt" else "Twenty days a year."
    return Message(
        conversation_id=conversation_id,
        message_id=message_id,
        user_id=user_id,
        kind=kind,
        created_at=at,
        text=text,
        text_length=len(text),
        word_count=len(text.split()),
        app_class=BIZCHAT,
        conversation_type=conv_type,
        locale=locale,
        prompt_origin="typed" if kind == "prompt" else None,
    )


async def _conversation(
    session,
    conversation_id: str,
    *,
    user_id: str = "alice",
    conv_type: str | None = "bizchat",
    locale: str | None = "en-au",
    at: datetime = AT,
    prompts: int = 1,
) -> None:
    # Copilot's reply is never retained (docs/specs/prompts-only-retention.md),
    # so a conversation here is however many prompts it was asked for and no
    # reply beside them. The surfaces counts below are already read from the
    # prompt rows alone, so there is no now-trivial pairing to preserve.
    for i in range(prompts):
        session.add(
            _message(
                conversation_id, user_id, f"{conversation_id}-p{i}", "prompt",
                at + timedelta(minutes=i), conv_type=conv_type, locale=locale,
            )
        )
    await session.flush()
    await rebuild_conversations(session, [conversation_id])


async def _directory(session) -> None:
    session.add_all(
        [
            EntraUser(
                user_id="alice", display_name="Alice Nguyen", department="Finance",
                office_location="Melbourne", country="Australia",
            ),
            EntraUser(
                user_id="bob", display_name="Bob Okafor", department="Sales",
                office_location="Sydney", country="Australia",
            ),
            # A directory export is full of blanks and nulls, and to somebody
            # reading the page they are the same thing.
            EntraUser(
                user_id="dana", display_name="Dana Reyes", department="Sales",
                office_location="  ", country=None,
            ),
            EntraUser(
                user_id="erin", display_name="Erin Walsh", department="Sales",
                office_location=None, country=None,
            ),
            LicensedUser(user_id="alice"),
            LicensedUser(user_id="bob"),
            LicensedUser(user_id="dana"),
            LicensedUser(user_id="erin"),
        ]
    )
    await session.flush()


@pytest.mark.asyncio
async def test_each_surface_is_named_in_words_somebody_would_recognise(session):
    await _directory(session)
    await _conversation(session, "chat-1", conv_type="bizchat")
    await _conversation(session, "word-1", user_id="bob", conv_type="appchat")
    await _conversation(session, "web-1", user_id="bob", conv_type="webchat")
    await session.commit()

    report = await surfaces.where_used(session, f=AppFilter())
    named = {s["surface"]: s for s in report["surfaces"]}
    assert set(named) == {
        "Copilot Chat at work",
        "Inside an Office app",
        "Copilot Chat on the web",
    }
    assert named["Copilot Chat at work"]["people"] == 1
    assert named["Copilot Chat at work"]["share_pct"] == pytest.approx(33.3, abs=0.1)
    assert report["summary"]["surfaces"] == 3
    # Busiest is a tie here, so it is only that the page has one at all.
    assert report["summary"]["busiest_surface"] in named


@pytest.mark.asyncio
async def test_a_surface_microsoft_adds_later_keeps_its_own_name(session):
    """Folded into "Unknown" it would be invisible; under its own odd label a
    reader can at least see that something new has appeared.

    Its own label, capitalised and nothing else: a table of properly worded
    surfaces with a bare lower-case token sitting among them reads like a bug
    rather than like news, and mapping the token onto a guessed sentence would
    be inventing a name for something nobody here has seen yet. Two spellings
    of the new surface are one row, the same as the measured values, because
    two rows would each count the same people.
    """
    await _directory(session)
    await _conversation(session, "chat-1", conv_type="bizchat")
    await _conversation(session, "new-1", user_id="bob", conv_type="holochat")
    await _conversation(session, "new-2", user_id="bob", conv_type="HoloChat")
    await _conversation(session, "blank-1", user_id="dana", conv_type=None)
    await session.commit()

    named = {
        s["surface"]: s
        for s in (await surfaces.where_used(session, f=AppFilter()))["surfaces"]
    }
    assert "Holochat" in named
    assert "holochat" not in named
    assert named["Holochat"]["conversations"] == 2
    assert named["Holochat"]["people"] == 1
    assert named[NO_SURFACE]["conversations"] == 1


def test_a_surface_we_have_words_for_is_left_alone():
    for label in (
        "Copilot Chat at work",
        "Copilot Chat on the web",
        "Cowork",
        "Copilot tasks",
        "Inside an Office app",
        NO_SURFACE,
    ):
        assert surfaces.pretty_surface(label) == label
    # And a value that arrives empty after all still says so rather than "".
    assert surfaces.pretty_surface("") == NO_SURFACE


@pytest.mark.asyncio
async def test_a_blank_office_and_a_missing_one_are_one_group_not_two(session):
    """Two rows — one blank, one called "No office recorded" — is one group
    shown as two, and the blank one reads as a bug rather than a gap."""
    await _directory(session)
    await _conversation(session, "chat-1", user_id="dana")   # office is "  "
    await _conversation(session, "chat-2", user_id="erin")   # office is NULL
    await session.commit()

    report = await surfaces.where_used(session, f=AppFilter())
    offices = {o["office"]: o for o in report["offices"]}
    assert offices[NO_OFFICE]["conversations"] == 2
    assert offices[NO_OFFICE]["people"] == 2
    assert [o for o in offices if not o.strip()] == []
    # And the page can say how much of its own table is a directory gap.
    assert report["summary"]["conversations_without_office"] == 2
    assert report["summary"]["office_coverage_pct"] == 0
    assert report["summary"]["offices"] == 0

    countries = {c["country"]: c for c in report["countries"]}
    assert countries[NO_COUNTRY]["conversations"] == 2
    # Country carries its own coverage figure. Borrowing the office one would
    # caption a country table with a number about a different field.
    assert report["summary"]["conversations_without_country"] == 2
    assert report["summary"]["country_coverage_pct"] == 0
    assert report["summary"]["countries"] == 0


@pytest.mark.asyncio
async def test_office_and_country_coverage_are_measured_separately(session):
    """A tenant can fill in every office and leave half the countries blank.
    One coverage figure standing in for both hides whichever gap is worse."""
    await _directory(session)
    # Alice has both; this person has an office and no country.
    session.add(
        EntraUser(user_id="finn", display_name="Finn Ryan", office_location="Perth")
    )
    await session.flush()
    await _conversation(session, "chat-1", user_id="alice")
    await _conversation(session, "chat-2", user_id="finn")
    await session.commit()

    s = (await surfaces.where_used(session, f=AppFilter()))["summary"]
    assert s["conversations_without_office"] == 0
    assert s["office_coverage_pct"] == 100
    assert s["conversations_without_country"] == 1
    assert s["country_coverage_pct"] == 50


@pytest.mark.asyncio
async def test_an_office_holding_licences_that_used_nothing_is_still_a_row(session):
    """The row somebody came to this page to find. Dropped for having no
    conversations, a whole office's wasted licences are invisible."""
    await _directory(session)
    await _conversation(session, "chat-1", user_id="alice")  # Melbourne
    await session.commit()

    offices = {
        o["office"]: o
        for o in (await surfaces.where_used(session, f=AppFilter()))["offices"]
    }
    assert offices["Sydney"]["conversations"] == 0
    assert offices["Sydney"]["licensed"] == 1
    assert offices["Sydney"]["adoption_pct"] == 0
    assert offices["Sydney"]["last_used_at"] is None
    assert offices["Sydney"]["conversations_per_person"] is None
    # Busiest first, and a group with nothing cannot outrank one with something.
    assert [o["office"] for o in
            (await surfaces.where_used(session, f=AppFilter()))["offices"]][0] == "Melbourne"


@pytest.mark.asyncio
async def test_a_groups_adoption_counts_licence_holders_on_both_sides(session):
    """Somebody active without a licence is activity, never adoption. Counted
    in the numerator against a denominator of licence holders, one unlicensed
    guest in a small office can push its adoption over 100%."""
    await _directory(session)
    session.add(EntraUser(user_id="guest", display_name="Guest", office_location="Melbourne"))
    await session.flush()
    await _conversation(session, "chat-1", user_id="alice")
    await _conversation(session, "chat-2", user_id="guest")
    await session.commit()

    melbourne = next(
        o for o in (await surfaces.where_used(session, f=AppFilter()))["offices"]
        if o["office"] == "Melbourne"
    )
    assert melbourne["people"] == 2          # both used Copilot
    assert melbourne["licensed"] == 1        # only one holds a licence
    assert melbourne["licensed_active"] == 1
    assert melbourne["adoption_pct"] == 100


@pytest.mark.asyncio
async def test_two_tags_that_share_a_language_stay_separate_rows(session):
    """Merged after the fact, a person who used both would be counted twice in
    the merged row's people figure."""
    await _directory(session)
    await _conversation(session, "chat-1", user_id="alice", locale="en-AU", prompts=2)
    await _conversation(session, "chat-2", user_id="bob", locale="en-us")
    await _conversation(session, "chat-3", user_id="dana", locale="fr-fr")
    await _conversation(session, "chat-4", user_id="erin", locale=None)
    await session.commit()

    report = await surfaces.where_used(session, f=AppFilter())
    langs = {(r["language"], r["locale"]): r for r in report["languages"]}
    assert ("English", "en-AU") in langs
    assert ("English", "en-US") in langs
    assert langs[("English", "en-AU")]["prompts"] == 2
    assert langs[("French", "fr-FR")]["prompts"] == 1
    assert langs[(NO_LANGUAGE, None)]["prompts"] == 1

    s = report["summary"]
    assert s["prompts_counted"] == 5
    assert s["prompts_with_language"] == 4
    assert s["language_coverage_pct"] == 80
    # Three tags carry a language; the unrecorded one is not one of them.
    assert s["languages"] == 3


def test_a_language_tag_is_tidied_for_reading_not_reinterpreted():
    assert surfaces.pretty_tag("en-gb") == "en-GB"
    assert surfaces.pretty_tag("zh-hans") == "zh-Hans"
    assert surfaces.pretty_tag("zh-hant-hk") == "zh-Hant-HK"
    # An unfamiliar shape is left exactly as the client sent it.
    assert surfaces.pretty_tag("x-pseudo") == "x-pseudo"
    assert surfaces.language_name("pt-br") == "Portuguese"
    assert surfaces.language_name("tlh") == "tlh"


@pytest.mark.asyncio
async def test_the_slicers_narrow_the_page(session):
    await _directory(session)
    await _conversation(session, "chat-1", user_id="alice")   # Finance, Melbourne
    await _conversation(session, "chat-2", user_id="bob")     # Sales, Sydney
    await session.commit()

    finance = await surfaces.where_used(session, f=AppFilter(departments=["Finance"]))
    assert finance["summary"]["conversations"] == 1
    assert [o["office"] for o in finance["offices"]] == ["Melbourne"]
