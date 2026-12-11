"""Migration 0014's backfills and its watermark rename.

The CI round-trip job proves ``upgrade`` and ``downgrade`` both run. It cannot
prove they put the right values in the rows, and the watermark rename is the
part with teeth: get it wrong and a running deployment forgets where every user
was up to and re-reads a day of interactions on the next collection.

So the three helpers are driven here against a real database, over more rows
than one batch holds, and the values they write are pinned against the
application's own constants.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import sqlalchemy as sa

from shared.copilot_apps import COWORK_APP_CLASS, COWORK_CONVERSATION_TYPE, app_name
from worker.ingest import WATERMARK_PREFIX
from worker.transforms import ORIGIN_TYPED

_PATH = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0014_every_copilot_app.py"
_spec = importlib.util.spec_from_file_location("migration_0014", _PATH)
assert _spec and _spec.loader
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)

_META = sa.MetaData()
_MESSAGES = sa.Table(
    "messages", _META,
    sa.Column("task_id", sa.Text(), primary_key=True),
    sa.Column("message_id", sa.Text(), primary_key=True),
    sa.Column("kind", sa.Text()),
    sa.Column("app_class", sa.Text()),
    sa.Column("conversation_type", sa.Text()),
    sa.Column("prompt_origin", sa.Text()),
)
_TASKS = sa.Table(
    "tasks", _META,
    sa.Column("task_id", sa.Text(), primary_key=True),
    sa.Column("app_class", sa.Text()),
    sa.Column("app_name", sa.Text()),
    sa.Column("conversation_type", sa.Text()),
    sa.Column("is_cowork", sa.Boolean(), server_default=sa.text("0"), nullable=False),
)
_INGEST_STATE = sa.Table(
    "ingest_state", _META,
    sa.Column("key", sa.Text(), primary_key=True),
    sa.Column("watermark", sa.Text()),
)


def _db() -> sa.engine.Engine:
    engine = sa.create_engine("sqlite://")
    _META.create_all(engine)
    return engine


def test_the_constants_still_match_the_application():
    """A migration spells its values out instead of importing them, so nothing
    stops the two drifting apart — except this."""
    assert m._COWORK_APP_CLASS == COWORK_APP_CLASS
    assert m._COWORK_APP_NAME == app_name(COWORK_APP_CLASS)
    assert m._COWORK_CONVERSATION_TYPE == COWORK_CONVERSATION_TYPE
    assert m._ORIGIN_TYPED == ORIGIN_TYPED
    assert m._NEW_WATERMARK_PREFIX == WATERMARK_PREFIX


def test_every_collected_message_is_backfilled_as_cowork_across_batches():
    """More rows than one batch, because the keyset pagination is the risk: a
    broken loop leaves the tail of the table unstamped, or never ends."""
    engine = _db()
    count = m._BATCH_SIZE * 2 + 7
    with engine.begin() as bind:
        bind.execute(_MESSAGES.insert(), [
            {"task_id": f"19:t{i // 3}", "message_id": f"{i:08d}",
             "kind": "prompt" if i % 3 == 0 else "response"}
            for i in range(count)
        ])
        m._backfill_messages(bind)

    with engine.connect() as bind:
        assert bind.scalar(
            sa.select(sa.func.count()).select_from(_MESSAGES)
            .where(_MESSAGES.c.app_class == m._COWORK_APP_CLASS)
            .where(_MESSAGES.c.conversation_type == m._COWORK_CONVERSATION_TYPE)
        ) == count
        # Only prompts get an origin: nobody wrote a response.
        origins = bind.execute(
            sa.select(_MESSAGES.c.kind, _MESSAGES.c.prompt_origin).distinct()
        ).all()
        assert set(origins) == {("prompt", m._ORIGIN_TYPED), ("response", None)}


def test_every_collected_conversation_becomes_a_cowork_task_across_batches():
    engine = _db()
    count = m._BATCH_SIZE + 5
    with engine.begin() as bind:
        bind.execute(_TASKS.insert(), [
            {"task_id": f"19:t{i:08d}", "is_cowork": False} for i in range(count)
        ])
        m._backfill_tasks(bind)

    with engine.connect() as bind:
        assert bind.scalar(
            sa.select(sa.func.count()).select_from(_TASKS)
            .where(_TASKS.c.is_cowork.is_(True))
            .where(_TASKS.c.app_name == m._COWORK_APP_NAME)
            .where(_TASKS.c.app_class == m._COWORK_APP_CLASS)
            .where(_TASKS.c.conversation_type == m._COWORK_CONVERSATION_TYPE)
        ) == count


def test_a_row_that_already_knows_its_app_is_left_alone():
    """The backfill claims "every row here was collected as Cowork", which is
    only true of rows written before this migration. It walks the table in key
    ranges rather than row by row, so a conversation written into a range it
    has not reached yet would otherwise be relabelled as Cowork. Guarding on
    "no app yet" also makes a second run do nothing."""
    engine = _db()
    word = "IPM.SkypeTeams.Message.Copilot.Word"
    with engine.begin() as bind:
        # Every key spelled out on both rows: a bulk insert compiles its column
        # list from the first dictionary, so a key only the second one carries
        # is silently dropped.
        bind.execute(_MESSAGES.insert(), [
            {"task_id": "19:a", "message_id": "1", "kind": "prompt",
             "app_class": None, "conversation_type": None, "prompt_origin": None},
            {"task_id": "19:b", "message_id": "1", "kind": "prompt",
             "app_class": word, "conversation_type": "appchat", "prompt_origin": "typed"},
        ])
        bind.execute(_TASKS.insert(), [
            {"task_id": "19:a", "is_cowork": False, "app_class": None,
             "app_name": None, "conversation_type": None},
            {"task_id": "19:b", "is_cowork": False, "app_class": word,
             "app_name": "Word", "conversation_type": "appchat"},
        ])
        for _ in range(2):  # twice: the second pass must change nothing
            m._backfill_messages(bind)
            m._backfill_tasks(bind)

    with engine.connect() as bind:
        msgs = dict(bind.execute(
            sa.select(_MESSAGES.c.task_id, _MESSAGES.c.app_class)).all())
        tasks = dict(bind.execute(
            sa.select(_TASKS.c.task_id, _TASKS.c.is_cowork)).all())
    assert msgs == {"19:a": m._COWORK_APP_CLASS, "19:b": word}
    assert tasks == {"19:a": True, "19:b": False}


def test_only_the_per_user_interaction_watermarks_are_renamed():
    engine = _db()
    keys = ["cowork:user-1", "cowork:user-2", "audit:tenant",
            "backfill:user-1", "backfillstart:user-1"]
    with engine.begin() as bind:
        bind.execute(_INGEST_STATE.insert(),
                     [{"key": k, "watermark": "2026-11-01T00:00:00Z"} for k in keys])
        m._rename_watermarks(bind, m._OLD_WATERMARK_PREFIX, m._NEW_WATERMARK_PREFIX)

    with engine.connect() as bind:
        rows = dict(bind.execute(sa.select(_INGEST_STATE.c.key, _INGEST_STATE.c.watermark)).all())
    assert set(rows) == {"copilot:user-1", "copilot:user-2", "audit:tenant",
                         "backfill:user-1", "backfillstart:user-1"}
    # Renamed, not reset: the collector carries on from where it was.
    assert rows["copilot:user-1"] == "2026-11-01T00:00:00Z"


def test_a_downgrade_puts_the_watermarks_back():
    """The old collector reads the old prefix, so leaving them renamed would
    make every user look unseen."""
    engine = _db()
    with engine.begin() as bind:
        bind.execute(_INGEST_STATE.insert(), [{"key": "copilot:user-1", "watermark": "w"}])
        m._rename_watermarks(bind, m._NEW_WATERMARK_PREFIX, m._OLD_WATERMARK_PREFIX)

    with engine.connect() as bind:
        assert bind.scalars(sa.select(_INGEST_STATE.c.key)).all() == ["cowork:user-1"]
