"""The per-request cache: on inside a request, absent everywhere else.

Both halves matter. Inside one request a tenant-wide baseline is worked out
once, which is why *How you compare* no longer reads the credit price and the
use-case catalogue three times over. Outside a request there is no cache at
all, so the worker and a direct call into :mod:`api.metrics` see live data —
and no answer ever outlives the response it was computed for, which is the
property that keeps every headline figure live.

The second half is the harder one to hold, because a task spawned inside a
request is handed a copy of the context and does not notice the parent putting
the context variable back. The tests from
:func:`test_a_task_that_outlives_its_request_cannot_reuse_its_answers` onwards
drive exactly that shape — spawn, end the request, then let the child go — and
are the ones that would fail if the cache's lifetime went back to being a
context variable rather than a flag on the object both sides share (issue #110).
"""
from __future__ import annotations

import asyncio
import logging

import pytest

from shared import request_cache
from shared.db import SessionLocal
from shared.models import AppConfig
from tests.test_comparison import _chat_only_colleague
from tests.test_costs import _as, _world, client  # noqa: F401  (client is a fixture)


async def test_nothing_is_cached_outside_a_request() -> None:
    calls: list[int] = []

    async def compute() -> int:
        calls.append(1)
        return len(calls)

    assert not request_cache.active()
    assert await request_cache.once("baseline", compute) == 1
    assert await request_cache.once("baseline", compute) == 2


async def test_one_request_computes_a_baseline_once_and_the_next_recomputes() -> None:
    calls: list[int] = []

    async def compute() -> int:
        calls.append(1)
        return len(calls)

    with request_cache.scope():
        assert request_cache.active()
        assert await request_cache.once("baseline", compute) == 1
        assert await request_cache.once("baseline", compute) == 1
        assert await request_cache.once("other", compute) == 2
    # The next request does not inherit it: a figure that changed in between has
    # to show, which is why this is request-scoped and not process-scoped.
    with request_cache.scope():
        assert await request_cache.once("baseline", compute) == 3
    assert not request_cache.active()


async def test_a_none_answer_is_cached_like_any_other() -> None:
    calls: list[int] = []

    async def compute() -> None:
        calls.append(1)
        return None

    with request_cache.scope():
        assert await request_cache.once("nothing", compute) is None
        assert await request_cache.once("nothing", compute) is None
    assert len(calls) == 1


@pytest.mark.parametrize("answer", [None, 17])
async def test_two_concurrent_callers_compute_the_same_key_once(answer) -> None:
    """Hold the first lookup open until the second caller has reached once()."""
    entered = asyncio.Event()
    release = asyncio.Event()
    second_started = asyncio.Event()
    calls = 0

    async def compute():
        nonlocal calls
        calls += 1
        entered.set()
        await release.wait()
        return answer

    async def second():
        second_started.set()
        return await request_cache.once("shared", compute)

    with request_cache.scope():
        first = asyncio.create_task(request_cache.once("shared", compute))
        await asyncio.wait_for(entered.wait(), 1)
        other = asyncio.create_task(second())
        await asyncio.wait_for(second_started.wait(), 1)
        try:
            # second() cannot yield between its event and entering once(), so
            # both callers really are in flight here, not merely queued later.
            assert calls == 1
            assert not first.done() and not other.done()
        finally:
            release.set()
            results = await asyncio.gather(first, other)
        assert results == [answer, answer]
        assert await request_cache.once("shared", compute) == answer
    assert calls == 1


async def test_different_keys_and_nested_lookups_do_not_block_each_other() -> None:
    entered = asyncio.Event()
    release = asyncio.Event()

    async def slow():
        entered.set()
        await release.wait()
        return "slow"

    async def nested():
        return await request_cache.once("inner", lambda: asyncio.sleep(0, result="nested"))

    with request_cache.scope():
        pending = asyncio.create_task(request_cache.once("slow", slow))
        await asyncio.wait_for(entered.wait(), 1)
        try:
            assert await asyncio.wait_for(request_cache.once("outer", nested), 1) == "nested"
            assert not pending.done()
        finally:
            release.set()
            await pending


async def test_a_failed_calculation_can_be_retried() -> None:
    calls = 0

    async def compute():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ValueError("lookup failed")
        return 23

    with request_cache.scope():
        with pytest.raises(ValueError, match="lookup failed"):
            await request_cache.once("retry", compute)
        assert await request_cache.once("retry", compute) == 23
        assert await request_cache.once("retry", compute) == 23
    assert calls == 2


async def test_a_cancelled_calculation_releases_its_key_for_a_waiting_caller() -> None:
    entered = asyncio.Event()
    waiting = asyncio.Event()
    calls = 0

    async def compute():
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            await asyncio.Event().wait()
        return 31

    with request_cache.scope():
        first = asyncio.create_task(request_cache.once("cancel", compute))
        await asyncio.wait_for(entered.wait(), 1)
        async def second():
            waiting.set()
            return await request_cache.once("cancel", compute)

        other = asyncio.create_task(second())
        await asyncio.wait_for(waiting.wait(), 1)
        assert calls == 1 and not other.done()
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        assert await asyncio.wait_for(other, 1) == 31
        assert await request_cache.once("cancel", compute) == 31
    assert calls == 2


async def test_nested_scopes_restore_the_outer_answer_and_locks() -> None:
    calls = 0

    async def compute():
        nonlocal calls
        calls += 1
        return calls

    with request_cache.scope():
        assert await request_cache.once("nested", compute) == 1
        with request_cache.scope():
            assert await request_cache.once("nested", compute) == 2
        assert await request_cache.once("nested", compute) == 1
    assert not request_cache.active()


async def test_cancelling_a_waiter_does_not_cancel_the_calculation() -> None:
    entered, release, waiting = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls = 0

    async def compute():
        nonlocal calls
        calls += 1
        entered.set()
        await release.wait()
        return 41

    async def second():
        waiting.set()
        return await request_cache.once("waiter", compute)

    with request_cache.scope():
        first = asyncio.create_task(request_cache.once("waiter", compute))
        await asyncio.wait_for(entered.wait(), 1)
        other = asyncio.create_task(second())
        await asyncio.wait_for(waiting.wait(), 1)
        other.cancel()
        with pytest.raises(asyncio.CancelledError):
            await other
        assert not first.done() and calls == 1
        release.set()
        assert await first == 41
        assert await request_cache.once("waiter", compute) == 41


@pytest.mark.parametrize("indirect", [False, True])
async def test_a_recursive_lookup_raises_instead_of_deadlocking(indirect) -> None:
    async def recurse():
        if indirect:
            return await request_cache.once("middle", again)
        return await again()

    async def again():
        return await request_cache.once("recursive", recurse)

    with request_cache.scope():
        with pytest.raises(RuntimeError, match="recursive"):
            await asyncio.wait_for(request_cache.once("recursive", recurse), 1)
        # The error also clears the dependency marker and releases both locks.
        assert await request_cache.once("recursive", lambda: asyncio.sleep(0, result=43)) == 43


async def test_a_task_that_outlives_its_request_cannot_reuse_its_answers(caplog) -> None:
    """The shape issue #110 is about, driven deterministically.

    The child is spawned inside the scope, so it inherits a context pointing at
    that scope. It is then held at an event until after the request has ended,
    which is the thing a real detached task does by accident. Wrong if it reads
    the request's answer back, or reports the request as still open: both were
    true while the lifetime lived in a context variable, because resetting that
    variable in the parent never reached the copy the child was given.
    """
    resume = asyncio.Event()
    calls = 0

    async def compute() -> int:
        nonlocal calls
        calls += 1
        return calls

    async def detached() -> tuple[bool, int]:
        await resume.wait()
        return request_cache.active(), await request_cache.once("baseline", compute)

    with caplog.at_level(logging.WARNING, logger="shared.request_cache"):
        with request_cache.scope():
            assert await request_cache.once("baseline", compute) == 1
            child = asyncio.create_task(detached())
            await asyncio.sleep(0)  # let it reach the event, still inside the scope
            assert not child.done()
        resume.set()
        still_open, answer = await asyncio.wait_for(child, 1)

    assert still_open is False
    # 2, not the 1 the request computed: worked out again, from live data.
    assert answer == 2
    assert calls == 2
    # And the operator is told, because nothing here is supposed to do this.
    assert "after its request had ended" in caplog.text


async def test_a_late_task_puts_nothing_back_into_the_cache_it_inherited() -> None:
    """Wrong if the detached task writes its answer into the ended request's
    mapping: that is a cached figure with nobody left to own its lifetime, and
    the ORM rows inside it stay alive for as long as the stray task does."""
    resume = asyncio.Event()

    async def detached() -> str:
        await resume.wait()
        return await request_cache.once("late", lambda: asyncio.sleep(0, result="fresh"))

    with request_cache.scope() as answers:
        await request_cache.once("early", lambda: asyncio.sleep(0, result="kept"))
        assert answers == {"early": "kept"}
        child = asyncio.create_task(detached())
        await asyncio.sleep(0)

    resume.set()
    assert await asyncio.wait_for(child, 1) == "fresh"
    assert answers == {}


async def test_an_answer_that_lands_after_the_request_ended_is_not_kept() -> None:
    """The narrower race: the lookup started inside the request and was still
    being worked out when the response went out. The caller that asked for it
    gets it — throwing it away would turn a slow query into an error — but the
    ended request keeps nothing."""
    entered = asyncio.Event()
    release = asyncio.Event()

    async def slow() -> str:
        entered.set()
        await release.wait()
        return "late"

    with request_cache.scope() as answers:
        child = asyncio.create_task(request_cache.once("slow", slow))
        await asyncio.wait_for(entered.wait(), 1)

    release.set()
    assert await asyncio.wait_for(child, 1) == "late"
    assert answers == {}


async def test_ending_a_request_releases_what_it_cached() -> None:
    """Wrong if the answers survive the request: a cached entry can be a list of
    ORM rows, and anything still holding the scope keeps them all alive."""
    with request_cache.scope() as answers:
        await request_cache.once("rows", lambda: asyncio.sleep(0, result=[object()] * 3))
        assert len(answers) == 1

    assert answers == {}
    assert not request_cache.active()


async def test_a_request_that_fails_still_ends_its_cache() -> None:
    """Closing is in a ``finally``, so the error path is the same as the happy
    one. Wrong if a 500 leaves its cache readable by whatever it spawned."""
    resume = asyncio.Event()

    async def detached() -> bool:
        await resume.wait()
        return request_cache.active()

    child: asyncio.Task[bool] | None = None
    with pytest.raises(ValueError, match="request failed"):
        with request_cache.scope():
            child = asyncio.create_task(detached())
            await asyncio.sleep(0)
            raise ValueError("request failed")

    resume.set()
    assert child is not None
    assert await asyncio.wait_for(child, 1) is False


async def test_closing_an_inner_scope_does_not_end_the_outer_one() -> None:
    """Nested scopes close one at a time. Wrong if the inner one's close is
    taken for the whole request's: the outer scope would stop caching halfway
    through, and a task spawned in the inner one would keep reading."""
    resume = asyncio.Event()
    calls = 0

    async def compute() -> int:
        nonlocal calls
        calls += 1
        return calls

    async def detached() -> tuple[bool, int]:
        await resume.wait()
        return request_cache.active(), await request_cache.once("key", compute)

    with request_cache.scope():
        assert await request_cache.once("key", compute) == 1
        with request_cache.scope():
            child = asyncio.create_task(detached())
            await asyncio.sleep(0)
        # Still inside the outer request, which is unaffected by the inner close.
        assert request_cache.active()
        resume.set()
        still_open, answer = await asyncio.wait_for(child, 1)
        assert still_open is False
        assert answer == 2  # worked out fresh; neither scope's answer
        assert await request_cache.once("key", compute) == 1  # the outer one kept its own

    assert calls == 2


async def test_the_api_opens_a_scope_for_every_request() -> None:
    """The middleware is what bounds the cache's life, so it is pinned here."""
    from api.main import request_scope

    seen: dict[str, bool] = {}

    async def call_next(_request: object) -> str:
        seen["active"] = request_cache.active()
        return "response"

    assert not request_cache.active()
    assert await request_scope(object(), call_next) == "response"
    assert seen["active"] is True
    assert not request_cache.active()


async def test_the_scope_really_reaches_the_metrics_layer(client, monkeypatch, caplog):  # noqa: F811
    """One real request: the catalogue read once, and nothing asked afterwards.

    The test above calls the middleware itself, which is not enough and would
    have passed on a cache that never fires in production. A context variable is
    carried into a task by the copy taken when that task is spawned, and
    Starlette runs the route in a task spawned by ``BaseHTTPMiddleware`` — so
    whether the scope opened in :mod:`api.main` is visible three layers down in
    :mod:`api.metrics` is a fact about Starlette's task handling, not about this
    module, and the only honest way to know it is to drive a real endpoint.

    *How you compare* builds a team use-case board and an organisation board.
    Both need the same catalogue. Focused group ratios no longer need the
    credit-price lookup, so the assertion watches the catalogue calculation.
    """
    async with SessionLocal() as s:
        await _world(s)
        for uid in ("dana", "eli", "fran", "gus"):
            await _chat_only_colleague(s, uid)
        # Low enough that all three groups clear the disclosure floor, so all
        # three group reports really do run and there is something to memoise.
        (await s.get(AppConfig, 1)).min_group_size = 2
        await s.commit()

    reads: list[bool] = []
    real = request_cache.once

    async def counting(key, compute):
        if key != "use_case_entries":
            return await real(key, compute)

        async def counted():
            reads.append(request_cache.active())
            return await compute()

        return await real(key, counted)

    monkeypatch.setattr(request_cache, "once", counting)

    with caplog.at_level(logging.WARNING, logger="shared.request_cache"):
        r = await client.get("/metrics/me/comparison", headers=_as("alice"))
    assert r.status_code == 200
    body = r.json()
    # All three groups shown, so this is the three-report case.
    assert body["team_state"] == "shown" and body["organisation_state"] == "shown"
    # Once, inside a scope. Two means the scope did not reach the metrics layer.
    assert reads == [True], f"catalogue read {len(reads)} times in one request"
    # And the same real request, driven through the real middleware, leaves
    # nothing asking the cache afterwards. Starlette's ``BaseHTTPMiddleware``
    # returns from ``call_next`` once the response has *started*, so the route's
    # task is briefly still alive outside the scope — this asserts it does no
    # lookups there, rather than assuming it (issue #110).
    assert "after its request had ended" not in caplog.text
