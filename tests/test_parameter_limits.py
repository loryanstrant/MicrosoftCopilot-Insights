"""No single statement may carry an unbounded number of bound parameters.

PostgreSQL's wire protocol refuses a statement with more than 65,535 of them,
and it refuses it outright — ``number of parameters must be between 0 and
65535``, raised before the query is planned. A ``WHERE id IN (...)`` spends one
parameter per element, so any read over a list that grows with the tenant
eventually stops working. The 25,000-user scale run died on exactly that, inside
``worker.analysis.build_inputs``, once the analysis queue had grown past the cap.

These tests do not need a large database to catch it, and deliberately do not
use one. They count what each statement actually sends: a read that chunks keeps
that count flat however many ids it is handed, and a read that does not grows
with them. That is the property, and it is the same property on SQLite as on
PostgreSQL even though only one of the two refuses to serve it.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event

from shared.chunks import IN_CHUNK, in_chunks
from shared.models import Message
from worker.analysis import Candidate, build_inputs

#: Comfortably above one chunk, small enough that building the rows is quick.
MANY = IN_CHUNK * 3 + 7

#: What one statement may spend. One chunk and a little room for the handful of
#: parameters a query carries besides the id list — deliberately nowhere near
#: PostgreSQL's 65,535, because the property being guarded is that the figure
#: does not grow with the tenant at all. A read that stops chunking sends
#: ``MANY`` and trips this, which is checked by removing the chunking and
#: watching this test fail.
BUDGET = IN_CHUNK + 50


def test_in_chunks_covers_everything_exactly_once():
    values = [f"id-{i}" for i in range(MANY)]
    batches = list(in_chunks(values))
    assert [v for batch in batches for v in batch] == values
    assert all(len(batch) <= IN_CHUNK for batch in batches)
    assert len(batches[0]) == IN_CHUNK


def test_in_chunks_of_nothing_yields_nothing():
    # The callers loop over this instead of guarding on empty, so an empty
    # input must mean no statement at all rather than ``IN ()``.
    assert list(in_chunks([])) == []
    assert list(in_chunks(set())) == []


def test_in_chunks_takes_a_set_and_a_generator():
    assert sorted(v for batch in in_chunks({1, 2, 3}) for v in batch) == [1, 2, 3]
    assert [v for batch in in_chunks(iter("abcd"), 3) for v in batch] == list("abcd")


def test_in_chunks_refuses_a_size_that_would_never_finish():
    with pytest.raises(ValueError):
        list(in_chunks([1, 2, 3], 0))


class _Counter:
    """The largest number of bound parameters any one statement sent."""

    def __init__(self) -> None:
        self.most = 0
        self.statements = 0

    def __call__(self, conn, cursor, statement, parameters, context, executemany):
        self.statements += 1
        if executemany:
            self.most = max(self.most, max((len(p) for p in parameters), default=0))
        else:
            self.most = max(self.most, len(parameters or ()))


async def test_build_inputs_never_asks_for_more_than_one_chunk_at_a_time(session):
    """``build_inputs`` is handed every candidate a run found, with no ceiling.

    A scheduled analysis passes no ``since``, so a collection that has been
    waiting hands in everything that changed. That list is the tenant's volume,
    not a page of it, and the six reads here were spending one parameter per
    conversation on each of them.
    """
    started = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)
    cands = []
    for i in range(MANY):
        conversation_id = f"conv-{i:05d}"
        cands.append(
            Candidate(conversation_id=conversation_id, scored=True, schedule_id=None,
                      kind="task", user_id=f"user-{i % 50}", started_at=started)
        )
        session.add(
            Message(
                conversation_id=conversation_id, message_id="1", user_id=f"user-{i % 50}",
                kind="prompt", text=f"Brief number {i}", created_at=started + timedelta(minutes=i),
            )
        )
    await session.commit()

    counter = _Counter()
    event.listen(session.bind.sync_engine, "before_cursor_execute", counter)
    try:
        inputs = await build_inputs(session, cands)
    finally:
        event.remove(session.bind.sync_engine, "before_cursor_execute", counter)

    # Every conversation came back: chunking must not lose the tail.
    assert len(inputs) == MANY
    assert inputs["conv-00000"].prompts == ["Brief number 0"]
    assert inputs[f"conv-{MANY - 1:05d}"].prompts == [f"Brief number {MANY - 1}"]
    assert counter.statements > 0
    assert counter.most <= BUDGET, (
        f"one statement sent {counter.most} bound parameters for {MANY} conversations; "
        "PostgreSQL refuses anything over 65,535, so this read has to chunk"
    )
