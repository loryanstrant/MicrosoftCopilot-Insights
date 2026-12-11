"""Tests for the dialect-aware bulk upsert (dedupe + idempotency)."""
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from shared.models import Message
from shared.upsert import bulk_upsert

_KEYS = ["conversation_id", "message_id"]
_UPDATE = ["text"]


def _row(task: str, mid: str, text: str) -> dict:
    return {"conversation_id": task, "message_id": mid, "user_id": "u1", "kind": "prompt", "text": text}


async def _text(session, task: str, mid: str) -> str | None:
    return await session.scalar(
        select(Message.text).where(Message.conversation_id == task, Message.message_id == mid)
    )


@pytest.mark.asyncio
async def test_dedupes_duplicate_conflict_keys_in_one_batch(session):
    # Two rows with the same composite key must not raise "cannot affect row twice".
    n = await bulk_upsert(
        session,
        Message,
        [_row("t1", "m1", "A"), _row("t1", "m1", "B"), _row("t1", "m2", "C")],
        index_elements=_KEYS,
        update_keys=_UPDATE,
    )
    await session.commit()
    assert n == 2  # de-duplicated
    assert (await session.execute(select(func.count()).select_from(Message))).scalar_one() == 2
    # Last occurrence wins for the duplicated key.
    assert await _text(session, "t1", "m1") == "B"


@pytest.mark.asyncio
async def test_same_message_id_in_another_task_is_a_different_row(session):
    await bulk_upsert(
        session, Message, [_row("t1", "m1", "A"), _row("t2", "m1", "B")],
        index_elements=_KEYS, update_keys=_UPDATE,
    )
    await session.commit()
    assert (await session.execute(select(func.count()).select_from(Message))).scalar_one() == 2


@pytest.mark.asyncio
async def test_upsert_is_idempotent_across_calls(session):
    await bulk_upsert(session, Message, [_row("t1", "m1", "A")], index_elements=_KEYS, update_keys=_UPDATE)
    await bulk_upsert(session, Message, [_row("t1", "m1", "Z")], index_elements=_KEYS, update_keys=_UPDATE)
    await session.commit()
    assert (await session.execute(select(func.count()).select_from(Message))).scalar_one() == 1
    assert await _text(session, "t1", "m1") == "Z"


@pytest.mark.asyncio
async def test_empty_rows_noop(session):
    assert await bulk_upsert(session, Message, [], index_elements=_KEYS) == 0
