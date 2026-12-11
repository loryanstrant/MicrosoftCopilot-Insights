"""Classification freshness must follow content changes, not identical rereads."""
from datetime import datetime, timedelta, timezone

from shared.models import Message
from shared.upsert import bulk_upsert
from worker.ingest import MESSAGE_UPDATE_KEYS


async def test_message_upserts_keep_identical_rereads_stable_and_stamp_changed_context(session):
    old = datetime(2026, 1, 1, tzinfo=timezone.utc)
    row = dict(conversation_id="fictional", message_id="p", user_id="author", tenant_id="tenant",
               kind="prompt", created_at=old, text="Use Australian spelling.", text_length=24,
               word_count=3, from_app_id=None, attachment_count=0, locale="en-au",
               app_class="Word", conversation_type="appchat", prompt_origin="typed", raw_json=None)
    session.add(Message(**row, ingested_at=old))
    await session.commit()
    await bulk_upsert(session, Message, [row], index_elements=["conversation_id", "message_id"], update_keys=MESSAGE_UPDATE_KEYS)
    await session.commit()
    m = await session.get(Message, ("fictional", "p"), populate_existing=True)
    assert m.ingested_at.replace(tzinfo=timezone.utc) == old
    for key, value in (("text", "Use British spelling."), ("locale", "fr-fr"), ("created_at", old + timedelta(seconds=1))):
        row = {**row, key: value}
        await bulk_upsert(session, Message, [row], index_elements=["conversation_id", "message_id"], update_keys=MESSAGE_UPDATE_KEYS)
        await session.commit()
        m = await session.get(Message, ("fictional", "p"), populate_existing=True)
        assert m.ingested_at.replace(tzinfo=timezone.utc) > old


async def test_word_count_only_upsert_does_not_invalidate_wording(session):
    old = datetime(2026, 1, 1, tzinfo=timezone.utc)
    session.add(Message(conversation_id="fictional", message_id="p", user_id="author", kind="prompt", text="Hello", ingested_at=old))
    await session.commit()
    await bulk_upsert(session, Message, [dict(conversation_id="fictional", message_id="p", user_id="author", kind="prompt", word_count=1)],
                      index_elements=["conversation_id", "message_id"], update_keys=["word_count"])
    await session.commit()
    m = await session.get(Message, ("fictional", "p"), populate_existing=True)
    assert m.word_count == 1 and m.ingested_at.replace(tzinfo=timezone.utc) == old
