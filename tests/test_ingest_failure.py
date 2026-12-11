"""What a collection that fails halfway leaves behind (issue #94).

Three things are being pinned here, all of them about the unhappy path:

* a chunk of people is **committed as it lands**, so a run that dies keeps
  everyone it had already stored rather than discarding the lot;
* the failure is **recorded in Run history** even when the transaction it
  happened in can no longer be written to;
* recording that failure **never raises in place of the real failure**, which is
  what used to hide the cause.

What this file cannot show is the condition that causes the second and third of
those. PostgreSQL aborts the whole transaction when a statement fails and
refuses every statement after it; SQLite does not — measured on 2026-11-22, a
failed statement there leaves the transaction usable and the following commit
succeeds. The suite runs on SQLite (``tests/conftest.py``), so the aborted
transaction is stood in for at exactly the point PostgreSQL produces one.
``tests/ingest_on_postgres.py`` drives the same failure against a real
PostgreSQL, and CI runs it.
"""
from __future__ import annotations

import logging

import pytest
from sqlalchemy import event, select

import worker.ingest as ingest
from shared.db import SessionLocal
from shared.models import IngestState, JobRun, LicensedUser, Message
from tests.test_ingest import NOW, _config, _fake_graph


async def _two_licensed_people(session) -> None:
    session.add_all([LicensedUser(user_id="user-1"), LicensedUser(user_id="user-2")])
    await session.commit()


class _DeadTransaction:
    """A session whose transaction has already been aborted by the database.

    Stands in for what PostgreSQL does, at the one moment it matters: the commit
    that marks the job failed is refused. Only the two methods
    :func:`worker.ingest._record_failed_run` calls are implemented, so a change
    that makes it touch the dying session for anything else fails loudly here
    rather than quietly in production.
    """

    def __init__(self) -> None:
        self.rolled_back = False

    async def commit(self) -> None:
        raise RuntimeError("current transaction is aborted")

    async def rollback(self) -> None:
        self.rolled_back = True


@pytest.mark.asyncio
async def test_each_chunk_of_people_is_committed_as_it_lands(session, monkeypatch):
    """The tenant used to be written in one transaction and committed at the end."""
    monkeypatch.setattr(ingest, "_WRITE_CHUNK", 1)
    await _two_licensed_people(session)

    commits: list[int] = []
    event.listen(session.sync_session, "after_commit", lambda _s: commits.append(1))

    await ingest.sync_interactions(session, _fake_graph(), _config(), NOW)

    # One per person, because a chunk is one person here.
    assert len(commits) == 2


@pytest.mark.asyncio
async def test_a_write_failure_keeps_the_people_already_collected(session, monkeypatch):
    """The second person's write fails; the first person's rows stay stored.

    Before this, nothing was committed until the whole tenant had been written,
    so a failure on the last person threw away every person before them and the
    next run re-read the lot.
    """
    monkeypatch.setattr(ingest, "_WRITE_CHUNK", 1)
    await _two_licensed_people(session)

    real_store = ingest.store_messages

    async def store_but_refuse_the_second_person(sess, rows):
        if rows and rows[0]["user_id"] == "user-2":
            raise RuntimeError("the database refused the write")
        return await real_store(sess, rows)

    monkeypatch.setattr(ingest, "store_messages", store_but_refuse_the_second_person)

    with pytest.raises(RuntimeError):
        await ingest.sync_interactions(session, _fake_graph(), _config(), NOW)

    # Read through a different session, so what is asserted is what was
    # committed rather than what is merely pending in this one.
    async with SessionLocal() as other:
        stored = (await other.execute(select(Message.user_id))).scalars().all()
        assert set(stored) == {"user-1"}
        marked = (await other.execute(select(IngestState.key))).scalars().all()
        # The watermark is written beside the rows and in the same transaction,
        # so the next run re-reads the person it never got to and nobody else.
        from worker.replay import state_key
        assert set(marked) == {"copilot:user-1", state_key("history", _config().tenant_id, "user-1")}


@pytest.mark.asyncio
async def test_a_failed_run_is_recorded_even_when_its_transaction_is_dead():
    """Run history used to show nothing at all when the database was the fault."""
    dead = _DeadTransaction()
    job = JobRun(job_name="daily", status="running")
    # Flushed but never committed, so no such row survives the rollback.
    job.id = 999

    await ingest._record_failed_run(
        SessionLocal,
        dead,
        job,
        {"error": "the database refused the write"},
        job_name="daily",
        started_at=NOW,
    )

    assert dead.rolled_back is True
    async with SessionLocal() as s:
        row = (await s.execute(select(JobRun))).scalars().one()
        assert row.job_name == "daily"
        assert row.status == "failed"
        assert row.stats["error"] == "the database refused the write"
        assert row.finished_at is not None


@pytest.mark.asyncio
async def test_a_run_row_that_already_landed_is_updated_not_duplicated(session):
    """A chunk commits the run row on its way past; the same run is not written twice.

    The row is committed through the real ``session`` fixture and the dead one is
    passed in separately, which is not the production shape — there, both are the
    same object. It does not change what is exercised: ``_record_failed_run``
    reads ``job.id`` before it touches either, and the dying session is only ever
    asked to commit and roll back. What this pins is the branch that matters, the
    one where the row is already in the database: it is updated in place, not
    written a second time.
    """
    job = JobRun(job_name="daily", status="running", started_at=NOW)
    session.add(job)
    await session.commit()

    await ingest._record_failed_run(
        SessionLocal,
        _DeadTransaction(),
        job,
        {"error": "the database refused the write"},
        job_name="daily",
        started_at=NOW,
    )

    async with SessionLocal() as s:
        rows = (await s.execute(select(JobRun))).scalars().all()
        assert len(rows) == 1
        assert rows[0].status == "failed"


@pytest.mark.asyncio
async def test_recording_the_failure_never_raises_in_place_of_the_failure(caplog):
    """The caller is about to re-raise the real error; nothing here may replace it."""
    caplog.set_level(logging.ERROR)

    def the_database_is_gone():
        raise RuntimeError("could not connect")

    job = JobRun(job_name="daily", status="running")
    job.id = 42

    await ingest._record_failed_run(
        the_database_is_gone,
        _DeadTransaction(),
        job,
        {"error": "the database refused the write"},
        job_name="daily",
        started_at=NOW,
    )

    assert "could not be recorded at all" in caplog.text


@pytest.mark.asyncio
async def test_refused_person_does_not_discard_other_people_or_advance_coverage(session):
    from datetime import timedelta, timezone
    from shared.models import CollectionCoverage
    from worker.graph import GraphError

    await ingest.run_ingest(SessionLocal, graph=_fake_graph(), config=_config(), now=NOW)
    later = NOW + timedelta(days=1)
    graph = _fake_graph()
    original = graph.iter_enterprise_interactions

    async def with_one_refusal(uid, since, until, **kwargs):
        if uid == 'user-1':
            # A page succeeded before Graph refused the rest: none of this
            # incomplete read may be marked as complete.
            from tests._payloads import prompt
            yield prompt('never-store', later.isoformat(), session='19:incomplete')
            raise GraphError('User does not have a valid Copilot license.', status_code=403, code='Forbidden')
        async for row in original(uid, since, until, **kwargs):
            yield row

    graph.iter_enterprise_interactions = with_one_refusal
    stats = await ingest.run_ingest(SessionLocal, graph=graph, config=_config(), now=later)
    assert stats['copilot']['users_failed'] == 1
    assert stats['copilot']['users_succeeded'] == 1
    # One prompt lands this run, not two: user-1's read is refused partway
    # through and discarded whole (``worker/ingest.py``'s ``sync_interactions``,
    # the ``isinstance(result, GraphError)`` branch), so "never-store" never
    # reaches storage either way. That leaves user-2's two interactions, and
    # only the prompt among them is kept — ``transform_message`` drops
    # anything that is not a ``userPrompt`` envelope (``worker/transforms.py``
    # line 101), so the reply ("2002") is not counted.
    assert stats['copilot']['messages'] == 1
    async with SessionLocal() as s:
        jobs = (await s.scalars(select(JobRun).order_by(JobRun.id))).all()
        assert jobs[-1].status == 'partial'
        assert jobs[-1].stats['error']
        refused = await s.get(IngestState, 'copilot:user-1')
        assert refused.watermark.replace(tzinfo=timezone.utc) == NOW
        assert refused.last_status == 'failed'
        assert refused.detail['code'] == 'Forbidden'
        assert await s.scalar(select(Message).where(Message.message_id == 'never-store')) is None
        # Two, not four: the first (successful) run's prompts for user-1 —
        # "1001" and "1004" — are the only ones ever stored for them. The
        # fixture's other two interactions for user-1 ("1002", "1003") are
        # replies, which ``transform_message`` drops (``worker/transforms.py``
        # line 101), and the refused second run stored nothing at all.
        assert len((await s.scalars(select(Message).where(Message.user_id == 'user-1'))).all()) == 2
        coverage = (await s.scalars(select(CollectionCoverage).where(CollectionCoverage.user_id == 'user-1'))).all()
        assert max(x.ended_at.replace(tzinfo=timezone.utc) for x in coverage) == NOW
    retry = _fake_graph({})
    await ingest.run_ingest(SessionLocal, graph=retry, config=_config(), now=later + timedelta(hours=1))
    assert next(c for c in retry.calls if c['user'] == 'user-1')['since'] == later - timedelta(days=7, seconds=1)


@pytest.mark.asyncio
async def test_all_refused_is_failed_and_first_read_is_retried_without_a_gap():
    from datetime import timedelta
    from worker.graph import GraphError

    graph = _fake_graph()
    async def refused(*args, **kwargs):
        raise GraphError('Insufficient privileges.', status_code=403, code='Authorization_RequestDenied')
        yield  # pragma: no cover
    graph.iter_enterprise_interactions = refused
    stats = await ingest.run_ingest(SessionLocal, graph=graph, config=_config(), now=NOW)
    assert stats['copilot']['users_failed'] == 2
    async with SessionLocal() as s:
        job = (await s.scalars(select(JobRun))).one()
        assert job.status == 'failed'
        assert (await s.get(IngestState, 'copilot:user-1')).watermark is None
    retry = _fake_graph({})
    await ingest.run_ingest(SessionLocal, graph=retry, config=_config(), now=NOW + timedelta(days=2))
    assert all(c['since'] == NOW - timedelta(days=30, seconds=1) for c in retry.calls)


@pytest.mark.asyncio
@pytest.mark.parametrize('cancelled', [False, True])
async def test_non_graph_failures_and_cancellation_still_propagate(cancelled):
    import asyncio
    graph = _fake_graph()
    completed = []
    async def fail_or_finish(uid, *args, **kwargs):
        if uid == 'user-1':
            if cancelled:
                raise asyncio.CancelledError()
            raise RuntimeError('unexpected transform failure')
        await asyncio.sleep(0)
        completed.append(uid)
        if False:
            yield {}
    graph.iter_enterprise_interactions = fail_or_finish
    expected = asyncio.CancelledError if cancelled else RuntimeError
    with pytest.raises(expected):
        await ingest.run_ingest(SessionLocal, graph=graph, config=_config(), now=NOW)
    assert completed == ['user-2']
