"""The Usage pages count every Copilot app, which is the opposite of everywhere else.

``tests/test_cowork_only.py`` pins the Cowork boundary from the outside: a
Copilot Chat conversation moves no figure on a Cowork page. These tests pin the
other side of the same line — :mod:`api.usage` is the one reporting module that
is *meant* to see every app (issue #13), so a stray ``COWORK_ONLY`` here would
silently turn the Usage page back into a second Cowork page, with plausible
numbers either way.
"""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone

import pytest

from api import usage
from api.usage import AppFilter
from shared.models import ConversationInsight, EntraUser, LicensedUser, Message
from tests._payloads import BIZCHAT, COWORK, WORD
from worker.conversations import rebuild_conversations

AT = datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc)


def _message(
    conversation_id: str,
    user_id: str,
    message_id: str,
    at: datetime,
    app_class: str,
    *,
    origin: str = "typed",
) -> Message:
    """One retained prompt. Copilot's reply is never stored
    (``docs/specs/prompts-only-retention.md``), so this builds only the half
    that still exists."""
    text = "What is our leave policy?"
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
        conversation_type="coworkchat" if app_class == COWORK else "bizchat",
        prompt_origin=origin,
    )


async def _conversation(
    session,
    conversation_id: str,
    *,
    user_id: str = "alice",
    app_class: str = COWORK,
    at: datetime = AT,
    prompts: int = 1,
    origin: str = "typed",
) -> None:
    """Collect one conversation the long way round: messages in, then the
    rollup the worker runs, so the conversation row says what a real one would.

    Prompts only: Copilot's reply is never retained, and ``ck_messages_prompt_only``
    refuses a ``kind='response'`` row outright (``docs/specs/prompts-only-retention.md``).
    """
    for i in range(prompts):
        session.add(
            _message(
                conversation_id, user_id, f"{conversation_id}-p{i}",
                at + timedelta(minutes=i), app_class, origin=origin,
            )
        )
    await session.flush()
    await rebuild_conversations(session, [conversation_id])


async def _directory(session) -> None:
    session.add_all(
        [
            EntraUser(user_id="alice", display_name="Alice Nguyen", department="Finance", country="AU"),
            EntraUser(user_id="bob", display_name="Bob Okafor", department="Sales", country="AU"),
            EntraUser(user_id="dana", display_name="Dana Reyes", department="Sales", country="NZ"),
            LicensedUser(user_id="alice"),
            LicensedUser(user_id="bob"),
            LicensedUser(user_id="dana"),
        ]
    )
    await session.flush()


@pytest.mark.asyncio
async def test_every_copilot_app_is_counted_and_named(session):
    await _directory(session)
    await _conversation(session, "cowork-1", app_class=COWORK)
    await _conversation(session, "chat-1", user_id="bob", app_class=BIZCHAT)
    await _conversation(session, "word-1", user_id="bob", app_class=WORD)
    await session.commit()

    report = await usage.usage_report(session, f=AppFilter())
    s = report["summary"]
    assert s["conversations"] == 3
    assert s["people"] == 2
    assert s["apps_used"] == 3
    # Cowork is one app among them, and says so rather than being the whole page.
    assert s["cowork_conversations"] == 1
    assert s["cowork_pct"] == pytest.approx(33.3, abs=0.1)

    apps = {a["app_name"]: a for a in report["apps"]}
    assert set(apps) == {"Cowork", "Copilot Chat", "Word"}
    assert apps["Word"]["people"] == 1
    assert apps["Cowork"]["first_date"] == AT.date().isoformat()


@pytest.mark.asyncio
async def test_adoption_counts_only_people_who_hold_a_licence(session):
    await _directory(session)
    await _conversation(session, "cowork-1", user_id="alice")
    # Someone with activity but no licence is activity, never adoption.
    await _conversation(session, "chat-1", user_id="erin", app_class=BIZCHAT)
    await session.commit()

    s = (await usage.usage_report(session, f=AppFilter()))["summary"]
    assert s["licensed_users"] == 3
    assert s["people"] == 2
    assert s["licensed_active"] == 1
    assert s["adoption_pct"] == pytest.approx(33.3, abs=0.1)


@pytest.mark.asyncio
async def test_licence_holders_who_used_nothing_are_their_own_band(session):
    """An engagement chart without them hides the people the licence is wasted on."""
    await _directory(session)
    await _conversation(session, "chat-1", user_id="alice", app_class=BIZCHAT)
    await session.commit()

    bands = {b["bucket"]: b["people"] for b in (await usage.usage_report(session, f=AppFilter()))["engagement"]}
    assert bands["None"] == 2  # bob and dana hold a licence and used nothing
    assert bands["1–4"] == 1
    assert bands["50 or more"] == 0


@pytest.mark.asyncio
async def test_narrowing_to_a_department_narrows_the_licence_count_too(session):
    """Otherwise the band for people who used nothing is the whole tenant's
    unused licences, stacked in one chart against one department's active
    people — and Finance's excellent adoption reads as a company-wide failure.

    Alice is the only person in Finance. Sales has Bob and Dana.
    """
    await _directory(session)
    await _conversation(session, "chat-1", user_id="alice", app_class=BIZCHAT)
    await session.commit()

    finance = await usage.usage_report(session, f=AppFilter(departments=["Finance"]))
    assert finance["summary"]["licensed_users"] == 1
    assert finance["summary"]["licensed_active"] == 1
    assert finance["summary"]["adoption_pct"] == 100
    bands = {b["bucket"]: b["people"] for b in finance["engagement"]}
    assert bands["None"] == 0

    # Sales holds two licences and used nothing, which is the point of the band.
    sales = await usage.usage_report(session, f=AppFilter(departments=["Sales"]))
    assert sales["summary"]["licensed_users"] == 2
    assert sales["summary"]["adoption_pct"] == 0
    assert {b["bucket"]: b["people"] for b in sales["engagement"]}["None"] == 2

    # The date range is not a person slicer: it decides who was *active*, never
    # how many people hold a licence.
    quiet = await usage.usage_report(session, f=AppFilter(date_from=date(2026, 11, 1)))
    assert quiet["summary"]["licensed_users"] == 3
    assert quiet["summary"]["licensed_active"] == 0


@pytest.mark.asyncio
async def test_the_app_slicer_is_offered_every_app_however_the_page_is_narrowed(session):
    """The choices come from every app ever collected, not from the selection.
    Built from the selection, narrowing to Finance would leave Copilot Chat as
    the only choice and no way back to Word from inside the control."""
    await _directory(session)
    await _conversation(session, "chat-1", user_id="alice", app_class=BIZCHAT)
    await _conversation(session, "word-1", user_id="bob", app_class=WORD)
    await session.commit()

    everything = await usage.usage_report(session, f=AppFilter())
    assert everything["app_names"] == ["Copilot Chat", "Word"]

    finance = await usage.usage_report(session, f=AppFilter(departments=["Finance"]))
    assert [a["app_name"] for a in finance["apps"]] == ["Copilot Chat"]
    assert finance["app_names"] == ["Copilot Chat", "Word"]

    narrowed = await usage.usage_report(session, f=AppFilter(apps=["Word"]))
    assert narrowed["app_names"] == ["Copilot Chat", "Word"]


@pytest.mark.asyncio
async def test_the_export_is_not_capped_where_the_page_is(session):
    """The page says the export has everyone, so ``limit=None`` has to mean it."""
    await _directory(session)
    await _conversation(session, "chat-1", user_id="alice", app_class=BIZCHAT)
    await _conversation(session, "chat-2", user_id="bob", app_class=BIZCHAT)
    await _conversation(session, "chat-3", user_id="dana", app_class=BIZCHAT)
    await session.commit()

    out = await usage.usage_people(session, f=AppFilter(), limit=None)
    assert out["total"] == 3
    assert len(out["rows"]) == 3


@pytest.mark.asyncio
async def test_a_person_active_twice_in_a_month_counts_once(session):
    """The monthly series groups in SQL for exactly this reason: rolled up from
    day rows, one person active on ten days would read as ten people."""
    await _directory(session)
    await _conversation(session, "chat-1", user_id="alice", app_class=BIZCHAT, at=AT)
    await _conversation(session, "chat-2", user_id="alice", app_class=BIZCHAT, at=AT + timedelta(days=3))
    await _conversation(session, "chat-3", user_id="bob", app_class=BIZCHAT, at=AT + timedelta(days=40))
    await session.commit()

    months = {m["month"]: m for m in (await usage.usage_report(session, f=AppFilter()))["monthly"]}
    assert months["2026-10"]["people"] == 1
    assert months["2026-10"]["conversations"] == 2
    assert months["2026-10"]["Copilot Chat"] == 2
    assert months["2026-11"]["people"] == 1


@pytest.mark.asyncio
async def test_the_app_slicer_narrows_to_one_app(session):
    await _directory(session)
    await _conversation(session, "cowork-1", app_class=COWORK)
    await _conversation(session, "chat-1", app_class=BIZCHAT)
    await session.commit()

    report = await usage.usage_report(session, f=AppFilter(apps=["Copilot Chat"]))
    assert report["summary"]["conversations"] == 1
    assert [a["app_name"] for a in report["apps"]] == ["Copilot Chat"]


@pytest.mark.asyncio
async def test_the_date_and_department_slicers_apply_across_apps(session):
    await _directory(session)
    await _conversation(session, "chat-1", user_id="alice", app_class=BIZCHAT, at=AT)
    await _conversation(session, "chat-2", user_id="bob", app_class=BIZCHAT, at=AT + timedelta(days=10))
    await session.commit()

    sales = await usage.usage_report(session, f=AppFilter(departments=["Sales"]))
    assert sales["summary"]["conversations"] == 1

    early = await usage.usage_report(session, f=AppFilter(date_to=date(2026, 10, 5)))
    assert early["summary"]["conversations"] == 1

    depts = {d["department"]: d for d in (await usage.usage_report(session, f=AppFilter()))["departments"]}
    assert depts["Finance"]["people"] == 1
    assert depts["Sales"]["conversations"] == 1


@pytest.mark.asyncio
async def test_test_activity_is_left_out_unless_asked_for(session):
    await _directory(session)
    await _conversation(session, "chat-1", app_class=BIZCHAT)
    session.add(ConversationInsight(conversation_id="chat-1", kind="typed", excluded=True))
    await session.commit()

    assert (await usage.usage_report(session, f=AppFilter()))["summary"]["conversations"] == 0
    everything = await usage.usage_report(session, f=AppFilter(include_excluded=True))
    assert everything["summary"]["conversations"] == 1


@pytest.mark.asyncio
async def test_prompts_split_by_who_wrote_them(session):
    await _directory(session)
    await _conversation(session, "chat-1", app_class=BIZCHAT, prompts=2, origin="typed")
    await _conversation(session, "chat-2", app_class=BIZCHAT, prompts=1, origin="system")
    await session.commit()

    s = (await usage.usage_report(session, f=AppFilter()))["summary"]
    assert s["prompts"] == 3
    assert s["typed_prompts"] == 2
    assert s["system_prompts"] == 1


@pytest.mark.asyncio
async def test_a_conversation_collected_before_the_widening_is_still_called_cowork(session):
    """Cowork conversations collected in phase 2 have no ``app_name``. Labelled
    from the column alone they would appear as a mystery app on the Usage page."""
    await _directory(session)
    await _conversation(session, "cowork-1", app_class=COWORK)
    conv = await session.get(usage.Conversation, "cowork-1")
    conv.app_name = None
    await session.commit()

    apps = [a["app_name"] for a in (await usage.usage_report(session, f=AppFilter()))["apps"]]
    assert apps == ["Cowork"]


@pytest.mark.asyncio
async def test_the_people_table_is_busiest_first_and_counts_apps(session):
    await _directory(session)
    await _conversation(session, "chat-1", user_id="alice", app_class=BIZCHAT)
    await _conversation(session, "cowork-1", user_id="alice", app_class=COWORK)
    await _conversation(session, "chat-2", user_id="bob", app_class=BIZCHAT)
    await session.commit()

    out = await usage.usage_people(session, f=AppFilter())
    assert out["total"] == 2
    assert [r["name"] for r in out["rows"]] == ["Alice Nguyen", "Bob Okafor"]
    alice = out["rows"][0]
    assert alice["conversations"] == 2
    assert alice["apps_used"] == 2
    assert alice["cowork_conversations"] == 1
    assert alice["department"] == "Finance"


@pytest.mark.asyncio
async def test_the_people_table_pages(session):
    await _directory(session)
    await _conversation(session, "chat-1", user_id="alice", app_class=BIZCHAT)
    await _conversation(session, "chat-2", user_id="bob", app_class=BIZCHAT)
    await session.commit()

    page = await usage.usage_people(session, f=AppFilter(), limit=1, offset=1)
    assert page["total"] == 2
    assert len(page["rows"]) == 1


def test_the_export_is_utf8_csv_a_spreadsheet_can_open():
    text = "".join(
        usage.csv_rows(
            ["Name", "Conversations"],
            [["Nguyen, Alice", 4], ["Ola Ødegård", None]],
        )
    )
    assert text.startswith(usage.BOM)
    rows = list(csv.reader(io.StringIO(text[len(usage.BOM):])))
    assert rows[0] == ["Name", "Conversations"]
    # A comma in a name must not become a new column, and a missing value is
    # blank rather than the word "None".
    assert rows[1] == ["Nguyen, Alice", "4"]
    assert rows[2] == ["Ola Ødegård", ""]
