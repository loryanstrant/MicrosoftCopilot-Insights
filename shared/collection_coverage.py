"""Merge successful read spans in the caller's data transaction, never commit."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timezone

from sqlalchemy import delete, false, func, literal, select, union_all, update
from sqlalchemy.ext.asyncio import AsyncSession

from shared.models import CollectionCoverage
from shared.upsert import bulk_upsert

Span = tuple[str, datetime, datetime]


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


async def record_spans(session: AsyncSession, spans: Sequence[Span]) -> None:
    """Keep disjoint spans and merge only strictly overlapping reads.

    Exact adjacency is NOT overlap: Graph excludes both edges, so two reads
    abutting at one instant do not prove that instant was read. Reads are
    rounded to seconds like Graph's wire formatter. Empty successful reads
    count; a failed fetch or rolled-back write must never call/commit this.

    Batched per 500 people, never per message. PostgreSQL serialises writers
    for these people using transaction advisory locks, in stable id order;
    incremental ingest and backfill must both acquire these locks here before
    touching coverage. SQLite acquires its writer lock before reading spans.
    The caller retains the lock until its data transaction commits or rolls back.
    """
    grouped: dict[str, list[tuple[datetime, datetime]]] = defaultdict(list)
    for uid, start, end in spans:
        start, end = utc(start).replace(microsecond=0), utc(end).replace(microsecond=0)
        if start < end:
            grouped[uid].append((start, end))
    users = sorted(grouped)
    # Acquire all locks in stable order BEFORE changing any span. Licence
    # snapshots are deleted/rebuilt during ingest, so they cannot be lock rows.
    if users and session.get_bind().dialect.name == "postgresql":
        for offset in range(0, len(users), 500):
            ordered = union_all(*[select(literal(uid).label("uid"))
                                  for uid in users[offset:offset + 500]]).subquery()
            await session.execute(select(func.pg_advisory_xact_lock(
                func.hashtextextended(ordered.c.uid, 124)
            )).select_from(ordered).order_by(ordered.c.uid.collate("C")))
    elif users:
        # A SQLite SELECT may not begin a database transaction. Acquire its
        # writer lock before reading, so concurrent read/replace cannot lose
        # another caller's spans. No row is changed by this statement.
        await session.execute(update(CollectionCoverage).where(false()).values(
            ended_at=CollectionCoverage.ended_at
        ))
    for offset in range(0, len(users), 500):
        batch = users[offset:offset + 500]
        existing = (await session.execute(select(
            CollectionCoverage.user_id, CollectionCoverage.started_at, CollectionCoverage.ended_at
        ).where(CollectionCoverage.user_id.in_(batch)))).all()
        for uid, start, end in existing:
            grouped[uid].append((utc(start), utc(end)))
        rows = []
        for uid in batch:
            merged: list[tuple[datetime, datetime]] = []
            for start, end in sorted(grouped[uid]):
                if merged and start < merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], end))
                elif merged and (start, end) == merged[-1]:
                    continue
                else:
                    merged.append((start, end))
            rows.extend({"user_id": uid, "started_at": start, "ended_at": end}
                        for start, end in merged)
        await session.execute(delete(CollectionCoverage).where(CollectionCoverage.user_id.in_(batch)))
        await bulk_upsert(session, CollectionCoverage, rows,
                          index_elements=["user_id", "started_at"], update_keys=["ended_at"])
