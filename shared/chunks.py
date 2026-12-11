"""Splitting a long list of ids so one statement stays inside the database's limits.

PostgreSQL's wire protocol refuses any statement carrying more than 65,535 bound
parameters, and it refuses it outright — the error is ``number of parameters must
be between 0 and 65535``, raised before the query is planned. A ``WHERE id IN
(...)`` spends one parameter per element, so a read over a list of conversation
ids stops working once the list passes that length. SQLite's own limit is
different again and much lower on older builds, which is why this is not
something a test with a handful of rows ever shows.

``shared.upsert.bulk_upsert`` has chunked the write side since the beginning.
This is the same safety net for the read side, which did not have one: a
25,000-user scale run died inside ``worker.analysis.build_inputs`` on exactly
this, after the analysis queue had grown past the cap.

Chunking is only safe where each chunk's result can be joined to the others
without the split changing the answer — a lookup keyed by the id itself, a
count that is summed, a set that is unioned. An ``ORDER BY``, a ``LIMIT`` or an
aggregate taken across the whole list has to be done another way.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import TypeVar

#: Well under both databases' limits even for a multi-column ``IN``, and the
#: same size ``bulk_upsert`` already uses, so the two halves of the product
#: behave the same way under load.
IN_CHUNK = 500

T = TypeVar("T")


def in_chunks(values: Iterable[T], size: int = IN_CHUNK) -> Iterator[list[T]]:
    """Yield ``values`` in lists of at most ``size``, and nothing at all if empty.

    Takes any iterable — a set of ids is as common here as a list — and yields
    lists, because a bound parameter list wants a sequence.
    """
    if size < 1:
        raise ValueError("chunk size must be at least 1")
    batch: list[T] = []
    for value in values:
        batch.append(value)
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch
