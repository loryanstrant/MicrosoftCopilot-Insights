"""Model smoke tests: the core tables round-trip under the test database."""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import func, select

from shared.models import AppConfig, Message, Conversation


async def test_task_and_message_roundtrip(session):
    started = datetime(2026, 10, 1, 9, 0, tzinfo=timezone.utc)
    session.add(
        Conversation(
            conversation_id="19:a@thread.v2",
            user_id="u1",
            started_at=started,
            conversation_date=date(2026, 10, 1),
            prompt_count=1,
            response_count=0,
        )
    )
    session.add(
        Message(
            conversation_id="19:a@thread.v2",
            message_id="1001",
            user_id="u1",
            kind="prompt",
            created_at=started,
            text="Summarise my week.",
            text_length=18,
            raw_json={"id": "1001"},
        )
    )
    await session.commit()

    assert await session.scalar(select(func.count()).select_from(Conversation)) == 1
    msg = await session.scalar(select(Message).where(Message.message_id == "1001"))
    assert msg.conversation_id == "19:a@thread.v2"
    assert msg.raw_json == {"id": "1001"}


async def test_the_same_message_id_can_exist_in_two_tasks(session):
    """Graph ids are millisecond timestamps, so two people can share one."""
    for task in ("19:a", "19:b"):
        session.add(Message(conversation_id=task, message_id="1001", user_id=task, kind="prompt"))
    await session.commit()
    assert await session.scalar(select(func.count()).select_from(Message)) == 2


async def test_app_config_defaults(session):
    session.add(AppConfig(id=1))
    await session.commit()
    cfg = await session.get(AppConfig, 1)
    assert cfg.backfill_days == 30
    assert cfg.schedule_interval_hours == 24
    assert cfg.aoai_deployment == "gpt-5.4-mini"
    assert list(cfg.copilot_sku_ids) == []
