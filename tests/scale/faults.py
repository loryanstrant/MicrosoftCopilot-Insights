"""The five ways the run is made to go wrong.

``docs/scale-test.md`` requires each of these to be run separately, because a
tenant of 25,000 people does not fail in one way: Graph throttles, the model
runs out of quota, some pages crawl, and the worker gets killed. A scale test
that only proves the happy path proves the least interesting thing.

Every fault here is **deterministic** — "every third page of interactions is
refused", not "refused 33% of the time". Two runs of the same profile then give
the same numbers, so a change in the figures is a change in the product rather
than a change in the dice. The throttling the real Graph does is random; what is
being measured is whether the product recovers from it, and that is testable
without the randomness.

Deterministic means *per request*, not per position in a queue: which requests
are refused is a checksum of the page being asked for, and each one is refused
once and then served. Both of those are load-bearing — see
``Simulator.throttle``, which explains what the first version got wrong.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class FaultProfile:
    """One way the simulated Microsoft misbehaves."""

    #: The name used on the command line and in docs/scale-results.md.
    name: str
    #: One line, in plain words, for the run's own output.
    description: str

    # --- Graph throttling --------------------------------------------
    #: Refuse one in every N page requests to the interactions endpoint with a
    #: 429. None means never refuse; 2 means half of them. Each refused page is
    #: served on the retry, because the client's retry budget is finite and a
    #: page refused forever tests nothing (``Simulator.throttle``).
    refuse_one_in: int | None = None
    #: What the 429 asks the caller to wait, in seconds. The measured value on a
    #: real burst was 22 (docs/scale-test.md); the smoke run uses a small one so
    #: CI finishes, because the behaviour under test is "does it wait and retry",
    #: which does not need 22 real seconds to demonstrate.
    retry_after_seconds: int = 22
    #: Refuse this many calls in a row at the very start, standing in for the
    #: burst where most of 150 concurrent calls come back refused at once.
    opening_burst: int = 0

    # --- Slow pages ---------------------------------------------------
    #: Share of people whose pages are slow (deterministic: by user id).
    slow_user_share: float = 0.0
    #: How slow, in seconds per page, for those people.
    slow_page_seconds: float = 0.0

    # --- Azure OpenAI -------------------------------------------------
    #: Every analysis call is refused for lack of quota.
    aoai_quota_exhausted: bool = False
    #: Seconds each analysis call takes when it is answered.
    aoai_latency_seconds: float = 0.0
    #: Refuse one in every N analysis calls with 429, quota intact.
    aoai_refuse_one_in: int | None = None

    # --- Crash --------------------------------------------------------
    #: Stop the worker after this many interaction pages and start it again.
    #: The product must resume rather than restart, and must not duplicate what
    #: it had already stored.
    crash_after_pages: int | None = None

    #: Audit query delay in seconds, standing in for Purview's real wait.
    audit_delay_seconds: float = 0.0

    def slow_for(self, user_id: str) -> bool:
        """Whether this person's pages are slow. Decided by their id, so the
        same people are slow on every run."""
        if self.slow_user_share <= 0:
            return False
        bucket = sum(user_id.encode()) % 100
        return bucket < self.slow_user_share * 100


CALM = FaultProfile(
    name="calm",
    description="Nothing goes wrong. The baseline every other profile is compared against.",
    audit_delay_seconds=120.0,
    aoai_latency_seconds=4.0,
)

GRAPH_THROTTLED = FaultProfile(
    name="graph-throttled",
    description=(
        "Graph refuses half the pages of interactions, and refuses the first "
        "burst outright, asking for a wait each time."
    ),
    refuse_one_in=2,
    opening_burst=20,
    retry_after_seconds=22,
    audit_delay_seconds=120.0,
    aoai_latency_seconds=4.0,
)

AOAI_QUOTA_EXHAUSTED = FaultProfile(
    name="aoai-quota-exhausted",
    description=(
        "The model has no quota left, so no conversation can be analysed. "
        "Collection must still finish and the backlog must be reported, not lost."
    ),
    aoai_quota_exhausted=True,
    audit_delay_seconds=120.0,
)

SLOW_PAGES = FaultProfile(
    name="slow-pages",
    description="One person in ten has very slow pages, so a few users hold up the run.",
    slow_user_share=0.1,
    slow_page_seconds=2.0,
    audit_delay_seconds=120.0,
    aoai_latency_seconds=4.0,
)

CRASH = FaultProfile(
    name="crash",
    description=(
        "The worker is killed part-way through the backfill and started again. "
        "It must carry on from where it stopped and store nothing twice."
    ),
    crash_after_pages=25,
    audit_delay_seconds=120.0,
    aoai_latency_seconds=4.0,
)

#: In the order they are run, calm first so there is a baseline to compare with.
PROFILES: dict[str, FaultProfile] = {
    p.name: p
    for p in (CALM, GRAPH_THROTTLED, AOAI_QUOTA_EXHAUSTED, SLOW_PAGES, CRASH)
}


def smoke(profile: FaultProfile) -> FaultProfile:
    """The same profile with the real waits taken out.

    CI runs every fault profile (``docs/scale-test.md``), which it cannot do if
    each 429 costs 22 seconds and each audit query costs a minute. The faults
    themselves are unchanged — the same calls are refused, the same pages are
    slow — only the length of each wait shrinks. Anything that depends on how
    *long* a wait was belongs in the full run, not the smoke run.
    """
    from dataclasses import replace

    return replace(
        profile,
        retry_after_seconds=min(profile.retry_after_seconds, 1),
        slow_page_seconds=min(profile.slow_page_seconds, 0.05),
        aoai_latency_seconds=min(profile.aoai_latency_seconds, 0.01),
        audit_delay_seconds=min(profile.audit_delay_seconds, 0.05),
        opening_burst=min(profile.opening_burst, 4),
    )


def hurried(profile: FaultProfile, scale: float) -> FaultProfile:
    """The same profile with its *per-request* waits divided by ``scale``.

    This exists because of an arithmetic problem the throttled profile has at
    full size, and it is worth stating plainly rather than discovering in a
    results table. At 25,000 people and 30 days there are around 140,000 page
    requests; the throttled profile refuses half of them once, each with
    ``Retry-After: 22``. The client obeys that header, as it must, so the run
    spends something like 70,000 × 22 seconds of pure waiting — spread over the
    collector's bounded concurrency, more than a day of wall clock, almost none
    of it this product doing anything.

    **That wait is Microsoft's, not ours.** What the scale test is for is
    whether the product loses or duplicates anything under throttling, whether
    it keeps its concurrency bounded, and how much work it gets through between
    the waits. Dividing the simulated ``Retry-After`` lets all of that be
    measured at the full 25,000 users, which is the part that cannot be faked,
    and the real-world wait can then be stated as the arithmetic it is.

    Only the three waits that are paid *per request* are scaled — the retry
    wait, the slow-page delay and the model's latency. The Purview audit delay
    is paid once for the whole run, so shrinking it would hide a real minute for
    no gain, and ``opening_burst`` and every ``refuse_one_in`` are untouched:
    the same requests are refused the same number of times. A run that used
    this says so in its own report, and ``docs/scale-results.md`` records the
    figure beside the discount.
    """
    from dataclasses import replace

    if scale <= 1:
        return profile
    return replace(
        profile,
        retry_after_seconds=max(1, round(profile.retry_after_seconds / scale)),
        slow_page_seconds=profile.slow_page_seconds / scale,
        aoai_latency_seconds=profile.aoai_latency_seconds / scale,
    )


@dataclass
class CallStats:
    """What the simulator was asked for, so the run can report it.

    Kept here rather than in the simulator because the run prints it and the
    smoke test asserts on it, and neither should have to reach inside a FastAPI
    app to find out what happened.
    """

    by_path: dict[str, int] = field(default_factory=dict)
    refusals: int = 0
    aoai_calls: int = 0
    aoai_refusals: int = 0
    pages_served: int = 0
    interactions_served: int = 0
    audit_records_served: int = 0

    def record(self, path: str) -> int:
        """Count a call to ``path`` and return how many there have now been.

        The return value is what makes the faults deterministic: "every second
        call" is this counter, not a dice roll.
        """
        count = self.by_path.get(path, 0) + 1
        self.by_path[path] = count
        return count

    @property
    def total(self) -> int:
        return sum(self.by_path.values())
