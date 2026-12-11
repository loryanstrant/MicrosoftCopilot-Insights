"""A brief the Brief score has not been proven in is held back, not scored.

The framework is written, worked through and checked in English
(``docs/brief-quality.md``), so a brief in another language would come back from
the judge with a number, a weakest lever and a coaching tip that nothing has
calibrated. These cover what decides the language, what a held-back row holds,
and that the page counts those tasks in words instead of promising a score that
is never coming (:mod:`shared.language`).
"""
from __future__ import annotations

from datetime import timedelta

from api import metrics
from api.metrics import TaskFilter
from shared import language as lang
from shared.db import SessionLocal
from shared.language import (
    BASIS_LOCALE,
    BASIS_NOTHING,
    BASIS_SCRIPT,
    NOT_VALIDATED_STATUS,
    is_validated,
    language_name,
    read_language,
)
from shared.models import ConversationAnalysis, EntraUser, Message
from worker.analysis import run_analysis
from worker.derive import derive_all
from tests.test_analysis import FakeProvider
from tests.test_derive import NOW, _seed, _task

JAPANESE = "来週の役員会議の要約を作成して、財務チームに送ってください。"
RUSSIAN = "Подготовьте сводку по встрече руководства на следующей неделе."
ENGLISH = "Draft the quarterly supplier review and email it to the finance team."


# --- what decides the language ------------------------------------------------------
def test_the_characters_name_the_language_without_asking_the_client():
    # The writing system is a property of what the person typed, which is the
    # thing being judged — unlike any setting on their client.
    assert read_language([JAPANESE]) == ("ja", BASIS_SCRIPT)
    assert is_validated("ja", BASIS_SCRIPT) is False


def test_a_writing_system_several_languages_share_names_none_of_them():
    language, basis = read_language([RUSSIAN])
    assert (language, basis) == (None, BASIS_SCRIPT)
    # Cyrillic is Russian, Ukrainian, Bulgarian, Serbian and more. "Not English"
    # is all the gate needs; naming one of them would be inventing a measurement.
    assert is_validated(language, basis) is False


def test_the_client_setting_is_read_only_when_the_characters_say_nothing():
    assert read_language([ENGLISH], locale="ja-JP") == ("ja", BASIS_LOCALE)
    # And the other way round: what somebody typed outranks what their client
    # was set to, because the script is the wording and the locale is a setting.
    assert read_language([JAPANESE], locale="en-US") == ("ja", BASIS_SCRIPT)


def test_nothing_to_go_on_is_scored_rather_than_held_back():
    # A tenant whose clients send no locale would otherwise lose its coaching
    # entirely: "we do not know" must never harden into "not English".
    assert read_language([ENGLISH]) == (None, BASIS_NOTHING)
    assert is_validated(None, BASIS_NOTHING) is True
    assert is_validated(*read_language([ENGLISH], locale="en-GB")) is True


def test_a_japanese_word_in_an_english_brief_is_still_an_english_brief():
    language, basis = read_language(["Please summarise the 会議 notes for Tuesday."])
    assert (language, basis) == (None, BASIS_NOTHING)
    assert is_validated(language, basis) is True


def test_only_the_opening_of_a_long_brief_is_measured():
    # A majority measure over the opening 2,000 letters says the same thing as
    # one over 6,000, and this runs over every candidate of every run.
    long_english = "Draft the supplier review. " + "detail " * 400
    assert read_language([long_english + JAPANESE]) == (None, BASIS_NOTHING)


def test_a_language_is_named_in_words_a_person_reads():
    assert language_name("ja") == "Japanese"
    assert language_name("en-GB") == "English"
    # An unlisted tag keeps itself, which is still more use than "Other".
    assert language_name("zxx") == "zxx"


def test_a_tag_written_with_an_underscore_is_the_same_tag():
    # BCP 47 uses the hyphen and that is what Graph returns, but the POSIX form
    # turns up in client settings and in anything that has been through a system
    # locale. Split on the hyphen alone, ``zh_TW`` stays ``zh_tw``: in no table,
    # so the language goes unnamed and — worse — unrecognised as proven.
    assert language_name("zh_TW") == "Chinese"
    assert read_language([ENGLISH], locale="zh_TW") == ("zh", BASIS_LOCALE)
    assert is_validated("zh_TW", BASIS_LOCALE) is False
    assert is_validated("en_AU", BASIS_LOCALE) is True


# --- the run ------------------------------------------------------------------------
async def _japanese_brief(session, conversation_id: str = "jp") -> None:
    """The fixture tenant, plus one typed task written in Japanese."""
    await _seed(session)
    await _task(session, conversation_id, "alice", NOW - timedelta(days=1), JAPANESE)
    await session.commit()
    await derive_all(session, now=NOW)


async def test_a_brief_in_another_language_is_held_back_and_nothing_is_sent(session):
    await _japanese_brief(session)
    fake = FakeProvider()
    stats = await run_analysis(SessionLocal, provider=fake, model="m")
    assert stats["language_not_validated"] == 1
    # The fixture's four English candidates are judged as usual.
    assert stats["analysed"] == 4 and stats["failed"] == 0
    # Not one call carried the brief: scoring it anyway would spend money to
    # produce a number nothing has calibrated.
    assert all(JAPANESE not in (c.get("brief") or "") for c in fake.calls)

    row = await session.get(ConversationAnalysis, "jp", populate_existing=True)
    assert row.status == NOT_VALIDATED_STATUS
    assert (row.language, row.language_basis) == ("ja", BASIS_SCRIPT)
    # Nothing was judged, so no judgement is stored — not a zero, not a tip.
    assert row.delegation_score is None and row.coaching_tip is None
    # And not an error either: nothing went wrong here.
    assert row.error is None


async def test_a_held_back_brief_is_counted_and_named_rather_than_left_awaiting(session):
    await _japanese_brief(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    r = await metrics.analysis_report(session, f=TaskFilter())
    # Nothing is owed on it and no later run will score it, so it is not in the
    # awaiting count — a banner that is always on is a banner nobody reads.
    assert r["pending"] == 0
    coverage = r["coverage"]
    assert coverage["awaiting"] == 0
    assert coverage["not_validated"] == 1
    assert coverage["not_validated_languages"] == ["Japanese"]
    # It still narrows what the average rests on, so the page says so.
    assert coverage["complete"] is False
    assert coverage["analysed"] == 4


async def test_an_unnameable_writing_system_is_counted_without_being_named(session):
    await _seed(session)
    await _task(session, "ru", "alice", NOW - timedelta(days=1), RUSSIAN)
    await session.commit()
    await derive_all(session, now=NOW)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")

    row = await session.get(ConversationAnalysis, "ru")
    assert row.status == NOT_VALIDATED_STATUS
    assert row.language is None and row.language_basis == BASIS_SCRIPT
    coverage = (await metrics.analysis_report(session, f=TaskFilter()))["coverage"]
    assert coverage["not_validated"] == 1
    # Counted above, named nowhere: the characters prove it is not English
    # without naming what it is.
    assert coverage["not_validated_languages"] == []


async def test_the_clients_display_language_holds_back_a_latin_script_brief(session):
    await _seed(session)
    await _task(session, "jp-client", "alice", NOW - timedelta(days=1),
                "Shiryou wo matomete kudasai, mata shuumatsu made ni okutte kudasai.")
    msg = await session.get(Message, ("jp-client", "jp-client-p"))
    msg.locale = "ja-JP"
    await session.commit()
    await derive_all(session, now=NOW)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")

    row = await session.get(ConversationAnalysis, "jp-client")
    assert row.status == NOT_VALIDATED_STATUS
    # Stored as read from the setting, not from the wording, because the screen
    # says which of the two it was.
    assert (row.language, row.language_basis) == ("ja", BASIS_LOCALE)


async def test_a_gate_never_overwrites_a_score_a_task_already_had(session):
    await _seed(session)
    await _task(session, "changed", "alice", NOW - timedelta(days=1), ENGLISH)
    await session.commit()
    await derive_all(session, now=NOW)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    scored = await session.get(ConversationAnalysis, "changed")
    assert scored.status == "ok" and scored.delegation_score is not None

    # The same task, collected again with its brief now in Japanese: changed
    # input means it is planned again, and the gate holds it back.
    msg = await session.get(Message, ("changed", "changed-p"))
    msg.text = JAPANESE
    await session.commit()
    stats = await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    # A score that was produced is better than a task that looks unexamined, so
    # the row stays as it is — the same rule a failed call follows.
    assert "language_not_validated" not in stats
    row = await session.get(ConversationAnalysis, "changed", populate_existing=True)
    assert row.status == "ok" and row.delegation_score is not None


async def test_widening_the_proven_languages_reopens_the_gate_on_the_next_run(session, monkeypatch):
    await _japanese_brief(session)
    first = await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    assert first["language_not_validated"] == 1

    # Nothing re-examines it while the framework has not been checked in it: the
    # held-back task is skipped, not sent again at model cost.
    again = await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    assert again["analysed"] == 0 and again["unchanged"] == 5
    assert "language_not_validated" not in again

    # Somebody calibrates the framework in Japanese. A gate nobody can reopen is
    # a gate that outlives the reason for it, so this needs no forced re-run.
    monkeypatch.setattr(lang, "VALIDATED_LANGUAGES", frozenset({"en", "ja"}))
    stats = await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    assert stats["analysed"] == 1
    row = await session.get(ConversationAnalysis, "jp", populate_existing=True)
    assert row.status == "ok" and row.delegation_score is not None
    assert (row.language, row.language_basis) == ("ja", BASIS_SCRIPT)


# --- what the task says for itself --------------------------------------------------
async def test_the_task_says_in_words_why_it_has_no_score(session):
    await _japanese_brief(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    analysis = (await metrics.task_detail(session, "jp"))["analysis"]
    assert analysis["status"] == NOT_VALIDATED_STATUS
    # Named, so the drawer says which language rather than "not English".
    assert analysis["language_name"] == "Japanese"
    assert analysis["language_basis"] == BASIS_SCRIPT
    # Not a failure, so there is no error for a reader to go hunting after.
    assert "error" not in analysis


async def test_a_persons_own_page_is_told_the_hold_rather_than_promised_coaching(session):
    """The one case the "nothing yet" message gets wrong (#17).

    Somebody every one of whose typed briefs was held back has no score, so the
    coaching card falls to its empty state — which said coaching "appears here
    once you've typed a brief". They have typed briefs, and no later run will
    score them, so that message is both false and a dead end. The card can only
    say otherwise if this endpoint hands it the count.
    """
    await _seed(session)
    session.add(EntraUser(user_id="chiyo", display_name="Chiyo Nakamura", department="Finance"))
    await _task(session, "jp-only", "chiyo", NOW - timedelta(days=1), JAPANESE)
    await session.commit()
    await derive_all(session, now=NOW)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")

    mine = await metrics.personal_analysis(session, "chiyo")
    assert mine["scored"] == 0
    # Not "we haven't got to it yet": nothing is owed on it.
    assert mine["pending"] == 0
    assert mine["not_validated"] == 1
    assert mine["not_validated_languages"] == ["Japanese"]

    # And somebody whose briefs were scored carries a zero, so the card keeps
    # its ordinary empty state for the ordinary reasons.
    alice = await metrics.personal_analysis(session, "alice")
    assert alice["not_validated"] == 0 and alice["not_validated_languages"] == []


async def test_a_scored_brief_records_what_it_was_judged_as(session):
    await _seed(session)
    await _task(session, "en-client", "alice", NOW - timedelta(days=1), ENGLISH)
    msg = await session.get(Message, ("en-client", "en-client-p"))
    msg.locale = "en-US"
    await session.commit()
    await derive_all(session, now=NOW)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")

    row = await session.get(ConversationAnalysis, "en-client")
    # A score is a score in a language, and the row says which one it was read
    # as — on a good analysis, not only on a held-back one.
    assert row.status == "ok"
    assert (row.language, row.language_basis) == ("en", BASIS_LOCALE)
    # The fixture's own briefs carry no client setting, and "we do not know" is
    # stored as itself rather than as English.
    typed = await session.get(ConversationAnalysis, "typed")
    assert (typed.language, typed.language_basis) == (None, BASIS_NOTHING)
