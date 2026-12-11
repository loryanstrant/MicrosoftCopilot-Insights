"""Schedule + first-run-window behaviour (Phase: friendly schedule)."""
from __future__ import annotations

from shared.refresh_schedule import clamp_interval_hours
from worker.ingest import _INITIAL_INGEST_HOURS
from worker.main import backlog_retry_seconds


def test_clamp_interval_hours():
    assert clamp_interval_hours(None) == 24  # default = daily
    assert clamp_interval_hours(0) == 24  # invalid -> default
    assert clamp_interval_hours(-5) == 24  # negative -> default
    assert clamp_interval_hours(1) == 1  # hourly is the floor
    assert clamp_interval_hours(6) == 6
    assert clamp_interval_hours(24) == 24
    assert clamp_interval_hours(48) == 24  # never less often than daily


def test_initial_ingest_window_is_24h():
    # A scheduled/incremental first run only looks back one day.
    assert _INITIAL_INGEST_HOURS == 24


# --- backlog_retry_seconds (docs/consolidation.md -> Collection and analysis
# volume: a backlog is back-pressure, not failure, so the queue comes round
# again rather than waiting for the next collection) -----------------------
def test_backlog_retry_seconds_is_none_without_a_backlog():
    assert backlog_retry_seconds(None) is None
    assert backlog_retry_seconds({}) is None
    assert backlog_retry_seconds({"analysis": {"backlog": 0}}) is None
    assert backlog_retry_seconds({"analysis": {"backlog": 0, "retry_after_seconds": 9000}}) is None


def test_backlog_retry_seconds_floors_a_tiny_retry_after():
    # Azure said 2 seconds; retrying that fast at a service that just asked us
    # to slow down would just trip the same limit again.
    stats = {"analysis": {"backlog": 3, "retry_after_seconds": 2}}
    assert backlog_retry_seconds(stats) == 300


def test_backlog_retry_seconds_ceilings_a_huge_retry_after():
    # Azure said an hour and a half; waiting that long risks a quota that came
    # back at lunchtime going unnoticed until the next day.
    stats = {"analysis": {"backlog": 3, "retry_after_seconds": 5400}}
    assert backlog_retry_seconds(stats) == 3600


def test_backlog_retry_seconds_uses_the_floor_with_no_retry_hint():
    # A backlog with nothing from Azure to go on still gets a wait, not an
    # immediate retry.
    stats = {"analysis": {"backlog": 1}}
    assert backlog_retry_seconds(stats) == 300


def test_frustration_backlog_retries_and_honours_longest_wait():
    assert backlog_retry_seconds({"frustration": {"backlog": 3}}) == 300
    assert backlog_retry_seconds({"analysis": {"backlog": 0}, "frustration": {"backlog": 2, "retry_after_seconds": 800}}) == 800
    assert backlog_retry_seconds({"analysis": {"backlog": 1, "retry_after_seconds": 1200}, "frustration": {"backlog": 2, "retry_after_seconds": 800}}) == 1200
