"""Synthetic delayed publication is a replay diagnostic, not tenant evidence."""
from datetime import datetime, timedelta, timezone
import math

from worker.audit import OVERLAP as AUDIT_OVERLAP
from worker.ingest import OVERLAP as HISTORY_OVERLAP


def replay_measurements():
    sent = datetime(2026, 11, 1, tzinfo=timezone.utc)
    # Includes delays outside both current overlaps. These fictional examples
    # deliberately disprove any claim that those overlaps guarantee late data.
    delays = [timedelta(), timedelta(hours=2), timedelta(hours=24), timedelta(days=3), timedelta(days=14)]
    result = {}
    for name, horizon in (("history_short_overlap_only", HISTORY_OVERLAP), ("audit_short_overlap_only", AUDIT_OVERLAP),
                          ("daily_3_days", timedelta(days=3)), ("daily_14_days", timedelta(days=14))):
        seen, misses = 0, 0
        for delay in delays:
            published = sent + delay
            # Send one hour after a successful collector clock. Each daily
            # read resumes from the PREVIOUS watermark minus its overlap, not
            # from the new clock minus overlap. Longer policies use that same
            # explicit overlap definition for an identical simulation.
            previous_clock = sent - timedelta(hours=1)
            runs = max(1, math.ceil((delay.total_seconds() + 3600) / 86400))
            read_at = previous_clock + timedelta(days=runs)
            previous_watermark = read_at - timedelta(days=1)
            captured = previous_watermark - horizon < sent < read_at and published <= read_at
            seen += int(captured)
            misses += int(not captured)
        result[name] = {"captured": seen, "missed": misses, "horizon_hours": horizon.total_seconds() / 3600}
    from worker.replay import plan_read
    captured = 0
    for delay in delays:
        previous = sent - timedelta(hours=1)
        daily = weekly = None
        for day in range(1, 23):
            clock = sent - timedelta(hours=1) + timedelta(days=day)
            plan = plan_read("fictional", previous - HISTORY_OVERLAP, clock,
                             last_daily=daily, last_weekly=weekly)
            seen = plan.since < sent < clock and sent + delay <= clock
            if plan.cadence:
                daily = clock
            if plan.cadence == "weekly":
                weekly = clock
            previous = clock
            if seen:
                captured += 1
                break
    result["approved_daily7_weekly30"] = {"captured": captured, "missed": len(delays) - captured,
                                          "real_publication_limit_established": False}
    return result


def test_synthetic_replay_never_claims_existing_overlaps_cover_late_publication():
    result = replay_measurements()
    assert result["history_short_overlap_only"]["missed"] > 0
    assert result["audit_short_overlap_only"]["missed"] > 0
    assert result["daily_3_days"]["missed"] > 0
    assert result["daily_14_days"]["captured"] == 5
    assert result["approved_daily7_weekly30"]["captured"] == 5
    assert result["approved_daily7_weekly30"]["real_publication_limit_established"] is False
    # Covering all five fictional examples is still not production evidence.
