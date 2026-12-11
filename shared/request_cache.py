"""Memoisation that lives exactly as long as one HTTP request.

Some figures are organisation-wide and identical however the page slices them:
the price of a credit, the use-case catalogue, the whole of Azure's daily spend.
*How you compare* works out three groups — you, your team, your organisation —
and before this each group's report read all of those again, so one page view
scanned the Azure table three times and loaded the catalogue five (issue #93).

**Request-scoped, and deliberately not process-scoped.** Every headline figure
in this product is live: a credit price changed in Settings, a use-case entry
renamed, a collection that has just finished has to show on the next page view,
and a cache that outlived the request would keep serving yesterday's answer
until somebody restarted the container. One request is the longest window in
which nothing can have changed underneath a reader, so that is the window.

Outside a request there is no cache at all. :data:`_scope` defaults to None —
not to an empty dict — so the worker, a script and a test that calls
:mod:`api.metrics` directly all compute every time, and nothing can be served
from a cache whose lifetime nobody bounded. The scope is opened by one
middleware in :mod:`api.main`, which is the only place that knows where a
request begins and ends.

**Ending the request has to reach work the request spawned, and a context
variable cannot do that** (issue #110). A task created inside the scope is
handed a *copy* of the context, so resetting the variable at the end of the
request changes the parent's context and not the child's: a task that outlived
the response would go on reporting a scope as open and reading answers computed
for a reader who has already gone. The lifetime therefore lives on the scope
*object*, which both sides hold the same one of. Closing it sets a flag and
empties it, so every inheriting task — nested scopes included — sees the
request end at the moment it actually ended, falls back to computing fresh, and
holds on to no ORM rows afterwards.

Nothing in this product is supposed to spawn work that outlives its response,
so a lookup arriving after the close is a bug somewhere else rather than a
situation to serve from. It is answered honestly — computed fresh, cached
nowhere — and logged once per scope, because an invisible version of this is
how a stale figure would get onto a page without anyone noticing.

Independent read branches may use separate sessions (``shared.db.gather_reads``).
They share the same cache and per-key locks, so a lookup in flight is finished
before another branch reads its answer. Memoise *lookups*, never anything a
request itself writes: a second session cannot see its sibling's uncommitted
writes. Cached ORM objects must have all required attributes loaded and must
not be mutated by their readers.
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")


@dataclass
class _Scope:
    """One request's answers and locks, and whether that request has ended.

    Held by reference rather than read from a context variable, because that is
    what makes ending the request visible to work the request spawned. Both the
    middleware closing the scope and a task that inherited it are looking at
    this same object.
    """

    answers: dict[str, Any] = field(default_factory=dict)
    locks: dict[str, asyncio.Lock] = field(default_factory=dict)
    closed: bool = False
    #: Whether a late lookup has already been logged, so one detached task
    #: asking twenty questions reports the bug once rather than twenty times.
    reported: bool = False

    def close(self) -> None:
        """End the request: nothing more is served from here, and nothing kept.

        Emptying the mappings is not tidiness. A cached answer can be a list of
        ORM rows, and anything still holding this scope — a task that outlived
        the response is exactly that — would keep them alive with it.
        """
        self.closed = True
        self.answers.clear()
        self.locks.clear()


#: The current request's scope, or None when no request is in scope.
_scope: contextvars.ContextVar[_Scope | None] = contextvars.ContextVar(
    "request_cache", default=None
)

#: Immutable, task-local dependency path: sibling callers must not share it.
_computing: contextvars.ContextVar[frozenset[str]] = contextvars.ContextVar(
    "request_cache_computing", default=frozenset()
)


@contextmanager
def scope() -> Iterator[dict[str, Any]]:
    """Open a fresh cache for the duration of one request.

    A context variable rather than something hung off the request object,
    because the callers that benefit are three layers down in
    :mod:`api.metrics` and threading a cache through every signature would put
    plumbing into functions whose argument lists are already the documentation
    of what each figure is over.

    Closing happens in a ``finally``, so a request that raised and a request
    that was cancelled end their cache exactly as one that returned a page did.
    Nested scopes each close their own object and leave the enclosing one
    untouched.
    """
    current = _Scope()
    token = _scope.set(current)
    computing_token = _computing.set(frozenset())
    try:
        yield current.answers
    finally:
        current.close()
        _computing.reset(computing_token)
        _scope.reset(token)


def active() -> bool:
    """Is a request scope open? For tests that pin the two behaviours apart.

    False inside a task that outlived the response, which is the whole point:
    the context variable it inherited still points at a scope, but that scope
    has ended.
    """
    current = _scope.get()
    return current is not None and not current.closed


def _report_late(current: _Scope, key: str) -> None:
    """Note, once per scope, that something asked after its request ended."""
    if current.reported:
        return
    current.reported = True
    logger.warning(
        "Request-cache lookup %r ran after its request had ended. It was "
        "computed fresh and cached nowhere, so the answer is correct, but work "
        "spawned inside a request is not supposed to outlive the response "
        "(issue #110).",
        key,
    )


async def once(key: str, compute: Callable[[], Awaitable[T]]) -> T:
    """``compute()``'s answer, worked out once for this request.

    With no request in scope this is a plain call: no caching, no behaviour to
    reason about. ``compute`` is a callable rather than an awaitable so that a
    cache hit never creates a coroutine it then has to throw away.

    A ``None`` answer is cached like any other — membership is tested, not
    truthiness, so "there is no credit price" is not recomputed all request.

    Concurrent callers share one per-key lock and recheck after acquiring it.
    Different keys can compute together, including nested lookups of other
    keys. Failures and cancellations are not cached: a waiting caller retries.
    A calculation re-entering its own key raises RuntimeError instead of
    waiting for a lock held by its own dependency path.

    A scope that has already closed behaves like no scope at all, and so does
    one that closes while an answer is being worked out: the caller that asked
    for it gets it, and the ended request keeps nothing.

    The recursion guard goes with the lock, so it is not in force on either of
    the uncached paths — outside a request, or inside one that has ended. That
    is deliberate rather than an oversight: the guard exists to stop a
    calculation *waiting for a lock its own dependency path is holding*, which
    is a hang, and neither uncached path takes a lock. A calculation that
    recursed into its own key there would instead run out of stack and raise
    ``RecursionError``. A different exception, but still an exception, and not
    the deadlock the guard is for.
    """
    current = _scope.get()
    if current is None:
        return await compute()
    if current.closed:
        _report_late(current, key)
        return await compute()

    cache = current.answers
    if key in cache:
        return cache[key]
    if key in _computing.get():
        raise RuntimeError(f"Recursive request-cache lookup: {key}")
    # No await between looking up and inserting the lock: all branches inherit
    # the same scope object, and cannot race its creation.
    lock = current.locks.setdefault(key, asyncio.Lock())
    async with lock:
        # Rechecked after the wait: the answer may have landed, or the request
        # may have ended, while this caller was queued for the lock.
        if key in cache:
            return cache[key]
        if current.closed:
            _report_late(current, key)
            return await compute()
        token = _computing.set(_computing.get() | {key})
        try:
            # Store only a successful answer. A failed or cancelled calculation
            # releases the lock and the next caller may retry; it is not data.
            answer = await compute()
        finally:
            _computing.reset(token)
        if current.closed:
            # The request ended while this was being worked out. Hand it to the
            # caller that asked, and put nothing into a cache nobody owns.
            _report_late(current, key)
            return answer
        cache[key] = answer
        return answer
