"""Unit tests for the deterministic ingest transforms.

These pin the rules in :mod:`worker.transforms` so future refactors can't
silently change what gets stored.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from tests._payloads import BIZCHAT, COWORK, WORD, prompt, response
from worker.transforms import (
    ORIGIN_SYSTEM,
    ORIGIN_TYPED,
    clean_text,
    conversation_app,
    is_included_entra_user,
    transform_entra_user,
    transform_message,
    transform_subscribed_sku,
)


# --- transform_message ----------------------------------------------------
def test_a_cowork_prompt_becomes_a_prompt_message():
    raw = prompt("1790742516282", "2026-09-30T04:28:36.282Z", "Every Monday at 7:30am...")
    row = transform_message(raw, user_id="user-1")
    assert row is not None
    assert row["conversation_id"] == "19:task-a@thread.v2"
    assert row["message_id"] == "1790742516282"
    assert row["user_id"] == "user-1"
    assert row["kind"] == "prompt"
    assert row["created_at"] == datetime(2026, 9, 30, 4, 28, 36, 282000, tzinfo=timezone.utc)
    assert row["text"] == "Every Monday at 7:30am..."
    assert row["text_length"] == len("Every Monday at 7:30am...")
    # Whitespace split, not the character length: "Every Monday at 7:30am..."
    # is 4 words, not 25 characters.
    assert row["word_count"] == 4
    assert row["from_app_id"] is None
    # Which app it came from is recorded rather than used to drop it.
    assert row["app_class"] == COWORK
    assert row["conversation_type"] == "coworkchat"
    # No originating application on a prompt: a person typed it.
    assert row["prompt_origin"] == ORIGIN_TYPED
    # What is kept beside the prompt is the *retained* form of the envelope,
    # not the object as it arrived: a copy, with anything nested inside it that
    # declares itself a reply taken out (``shared/prompt_only.py``). Nothing is
    # nested in this one, so it survives whole.
    assert row["raw_json"] == raw
    assert row["raw_json"] is not raw


def test_a_reply_is_not_stored_at_all():
    """This replaces two tests that asserted a reply's columns.

    One covered a reply's bot id and attachment count, the other the empty
    step markers Cowork posts between steps. Neither is stored now, with or
    without wording in it (``docs/specs/prompts-only-retention.md``), so there
    are no columns left to assert: the transform answers ``None`` and the
    collector drops it before anything is written.
    """
    reply = response("2", "2026-09-30T04:30:00Z", "Done.", attachments=2)
    assert transform_message(reply, user_id="user-1") is None
    marker = response("3", "2026-09-30T04:31:00Z", "")
    assert transform_message(marker, "user-1") is None


def test_another_copilot_app_is_kept_and_says_which_app_it_is():
    """Phase 3: collection no longer throws away everything but Cowork."""
    row = transform_message(prompt("4", "2026-09-30T04:31:00Z", app_class=BIZCHAT), "u")
    assert row is not None
    assert row["app_class"] == BIZCHAT
    assert row["conversation_type"] == "bizchat"


def test_an_app_class_this_product_has_never_seen_is_still_stored():
    """An app Microsoft adds tomorrow must not vanish silently."""
    raw = prompt("5", "2026-09-30T04:31:00Z", app_class="IPM.SkypeTeams.Message.Copilot.Brandnew")
    row = transform_message(raw, "u")
    assert row is not None
    assert row["app_class"] == "IPM.SkypeTeams.Message.Copilot.Brandnew"


def test_a_prompt_raised_by_something_other_than_a_person_is_marked_system():
    """The rule exists for when Graph starts populating it; see ORIGIN_SYSTEM."""
    raw = prompt("6", "2026-09-30T04:31:00Z")
    raw["from"]["application"] = {"id": "28:scheduler", "displayName": "Scheduler"}
    assert transform_message(raw, "u")["prompt_origin"] == ORIGIN_SYSTEM


def test_rows_without_a_session_or_with_an_unknown_type_are_dropped():
    no_session = prompt("7", "2026-09-30T04:31:00Z")
    no_session["sessionId"] = None
    assert transform_message(no_session, "u") is None
    odd = prompt("8", "2026-09-30T04:31:00Z")
    odd["interactionType"] = "unknownFutureValue"
    assert transform_message(odd, "u") is None


# --- conversation_app -----------------------------------------------------
def test_a_conversation_takes_its_app_from_its_messages():
    # Every message in a conversation is a prompt now, here and below: a reply
    # never reaches this function because the transform above drops it.
    msgs = [
        transform_message(prompt("1", "2026-09-30T04:28:00Z"), "u"),
        transform_message(prompt("2", "2026-09-30T04:29:00Z"), "u"),
    ]
    assert conversation_app(msgs) == {
        "app_class": COWORK,
        "app_name": "Cowork",
        "conversation_type": "coworkchat",
        "is_cowork": True,
    }


def test_a_word_conversation_is_named_and_is_not_a_cowork_task():
    msgs = [transform_message(prompt("1", "2026-09-30T04:28:00Z", app_class=WORD), "u")]
    app = conversation_app(msgs)
    assert app["app_name"] == "Word"
    assert app["conversation_type"] == "appchat"
    assert app["is_cowork"] is False


def test_messages_that_disagree_take_the_most_common_app():
    """Graph stamps every interaction, so they agree in practice; if they ever
    don't, the answer must not be whichever row was read first."""
    msgs = [
        transform_message(prompt("1", "2026-09-30T04:28:00Z", app_class=BIZCHAT), "u"),
        transform_message(prompt("2", "2026-09-30T04:29:00Z", app_class=BIZCHAT), "u"),
        transform_message(prompt("3", "2026-09-30T04:30:00Z", app_class=WORD), "u"),
    ]
    assert conversation_app(msgs)["app_class"] == BIZCHAT


def test_an_exact_tie_lands_on_the_same_app_every_time():
    """A tie is broken alphabetically, not by whichever row came back first.
    The answer sets ``is_cowork``, which decides whether the conversation is
    shown and analysed at all, so a flag that flipped between collections would
    move it on and off every page for no visible reason."""
    msgs = [
        transform_message(prompt("1", "2026-09-30T04:28:00Z", app_class=WORD), "u"),
        transform_message(prompt("2", "2026-09-30T04:29:00Z", app_class=BIZCHAT), "u"),
    ]
    assert conversation_app(msgs)["app_class"] == BIZCHAT  # "Bi" before "Wo"
    assert conversation_app(list(reversed(msgs)))["app_class"] == BIZCHAT


def test_the_conversation_type_comes_from_the_app_that_won():
    """Across three apps the type must follow the winning app class, not be
    counted on its own. Counted separately, Cowork wins the class on two of
    five messages while the type resolves to an in-app chat — and because
    either signal alone marks a conversation as a Cowork task, it would be
    analysed and reported as one on the strength of a minority of it."""
    msgs = [
        transform_message(prompt("1", "2026-09-30T04:28:00Z", app_class=WORD), "u"),
        transform_message(prompt("2", "2026-09-30T04:29:00Z", app_class=WORD), "u"),
        transform_message(prompt("3", "2026-09-30T04:30:00Z", app_class=COWORK), "u"),
        transform_message(prompt("4", "2026-09-30T04:31:00Z", app_class=COWORK), "u"),
        transform_message(prompt("5", "2026-09-30T04:32:00Z", app_class=BIZCHAT), "u"),
    ]
    app = conversation_app(msgs)
    # "IPM…Cowork" sorts before "IPM…Word", so Cowork takes the 2-2 tie.
    assert app["app_class"] == COWORK
    assert app["conversation_type"] == "coworkchat"  # Cowork's own, not "appchat"
    assert app["is_cowork"] is True


def test_a_conversation_with_no_app_stamp_is_not_guessed_at():
    assert conversation_app([{"kind": "prompt"}]) == {
        "app_class": None,
        "app_name": None,
        "conversation_type": None,
        "is_cowork": False,
    }


# --- clean_text ----------------------------------------------------------
def test_clean_text_keeps_paragraphs_but_collapses_runs():
    assert clean_text("Line one  \n\n\n\nLine   two", "text") == "Line one\n\nLine two"


def test_clean_text_strips_html_and_attachments():
    html = 'See <b>this</b><attachment id="x"></attachment> &amp; that'
    assert clean_text(html, "html") == "See this & that"


def test_clean_text_leaves_angle_brackets_in_plain_text():
    assert clean_text("if a < b then", "text") == "if a < b then"


def test_clean_text_empty_is_none():
    assert clean_text("   ", "text") is None
    assert clean_text(None, "text") is None


# --- is_included_entra_user ---------------------------------------------
def _member(**overrides):
    base = {
        "id": "u1",
        "userPrincipalName": "alice@strantheavy.example",
        "mail": "alice@strantheavy.example",
        "userType": "Member",
        "accountEnabled": True,
    }
    base.update(overrides)
    return base


def test_included_user_happy_path():
    assert is_included_entra_user(_member()) is True


@pytest.mark.parametrize(
    "overrides",
    [
        {"userType": "Guest"},
        {"accountEnabled": False},
        {"mail": ""},
        {"mail": None},
        {"mail": "svc@strantheavy.onmicrosoft.com"},
        {"userPrincipalName": "svc@strantheavy.onmicrosoft.com", "mail": "svc@strantheavy.onmicrosoft.com"},
    ],
)
def test_excluded_users(overrides):
    assert is_included_entra_user(_member(**overrides)) is False


# --- transform_entra_user -----------------------------------------------
def test_transform_entra_user_maps_fields_and_extensions():
    user = _member(
        displayName="Alice A",
        jobTitle="Engineer",
        department="R&D",
        manager={"id": "mgr-1"},
        onPremisesExtensionAttributes={"extensionAttribute1": "cost-centre-42"},
    )
    row = transform_entra_user(user, has_copilot_license=True)
    assert row["user_id"] == "u1"
    assert row["display_name"] == "Alice A"
    assert row["manager_id"] == "mgr-1"
    assert row["has_copilot_license"] is True
    assert row["extension_attribute_1"] == "cost-centre-42"
    assert row["extension_attribute_15"] is None


# --- transform_subscribed_sku -------------------------------------------
def test_transform_subscribed_sku_computes_available():
    sku = {
        "capabilityStatus": "Enabled",
        "consumedUnits": 80,
        "prepaidUnits": {"enabled": 100, "suspended": 1, "warning": 2, "lockedOut": 0},
    }
    row = transform_subscribed_sku(sku, recorded_date=date(2026, 7, 29))
    assert row["enabled"] == 100
    assert row["allocated"] == 80
    assert row["available"] == 20
    assert row["suspended"] == 1
    assert row["warning"] == 2
    assert row["status"] == "Enabled"
