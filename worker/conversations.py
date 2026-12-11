"""Conversation rollups.

A :class:`~shared.models.Conversation` is a summary of its messages: which Copilot app
it belongs to, when it started, when it last moved, how many prompts it holds.
What Copilot replied is not stored, so the reply columns are written as NULL —
meaning *not available*, never zero
(``docs/specs/prompts-only-retention.md``). Rather than being
updated piecemeal as messages arrive (they arrive out of order, across several
collection runs and backfill windows), each touched conversation is rebuilt wholesale
from its messages. That keeps the rollup idempotent: rebuilding twice, or after
a partial run, always lands on the same row.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.models import Message, Conversation
from shared.upsert import bulk_upsert
from worker.transforms import conversation_app

_CONVERSATION_UPDATE_KEYS = [
    "user_id",
    "app_class",
    "app_name",
    "conversation_type",
    "is_cowork",
    "started_at",
    "last_activity_at",
    "conversation_date",
    "prompt_count",
    "response_count",
    "empty_response_count",
    "first_prompt_id",
    "elapsed_seconds",
]
_CHUNK = 500


def _aware(dt: datetime | None) -> datetime | None:
    """Treat naive datetimes (SQLite) as UTC so comparisons never mix kinds."""
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def summarise(conversation_id: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
    """Build one conversation row from its messages. Pure; exercised directly in tests."""
    stamped = sorted(
        (m for m in messages if m.get("created_at") is not None),
        key=lambda m: _aware(m["created_at"]),
    )
    prompts = [m for m in stamped if m["kind"] == "prompt"]
    started = _aware(stamped[0]["created_at"]) if stamped else None
    last = _aware(stamped[-1]["created_at"]) if stamped else None
    # A conversation's owner is whoever its messages were collected for; they are all
    # the same person, but take the most common in case a row was ever mis-keyed.
    owners = [m["user_id"] for m in messages if m.get("user_id")]
    user_id = max(set(owners), key=owners.count) if owners else ""
    return {
        "conversation_id": conversation_id,
        "user_id": user_id,
        # Which Copilot app this conversation belongs to, from its messages.
        **conversation_app(messages),
        "started_at": started,
        "last_activity_at": last,
        "conversation_date": started.date() if started else None,
        # Counted by kind rather than taken as the row count, so the number is
        # right while a database still holds reply rows a cleanup has not
        # reached yet.
        "prompt_count": sum(1 for m in messages if m["kind"] == "prompt"),
        # Not available, and written as NULL on every rebuild so a conversation
        # that is collected again loses whatever a reply-era row still held.
        # Never 0: "no replies" and "replies were never kept" are different
        # statements, and only the second one is true.
        "response_count": None,
        "empty_response_count": None,
        "first_prompt_id": prompts[0]["message_id"] if prompts else None,
        # Also not available. The span between the first and last *prompt* is a
        # real measurement, but it is not how long the work took, and putting it
        # in a column every page reads as elapsed time would be inventing an
        # answer rather than losing one.
        "elapsed_seconds": None,
    }


async def rebuild_conversations(session: AsyncSession, conversation_ids: Iterable[str]) -> int:
    """Recompute the rollup for each conversation id from its stored messages."""
    ids = sorted({t for t in conversation_ids if t})
    written = 0
    for i in range(0, len(ids), _CHUNK):
        chunk = ids[i : i + _CHUNK]
        rows = (
            await session.execute(
                select(
                    Message.conversation_id,
                    Message.message_id,
                    Message.user_id,
                    Message.kind,
                    Message.created_at,
                    Message.text_length,
                    Message.app_class,
                    Message.conversation_type,
                ).where(Message.conversation_id.in_(chunk))
            )
        ).mappings().all()
        grouped: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            grouped.setdefault(r["conversation_id"], []).append(dict(r))
        conversations = [summarise(tid, msgs) for tid, msgs in grouped.items()]
        written += await bulk_upsert(
            session,
            Conversation,
            conversations,
            index_elements=["conversation_id"],
            update_keys=_CONVERSATION_UPDATE_KEYS,
        )
    return written
