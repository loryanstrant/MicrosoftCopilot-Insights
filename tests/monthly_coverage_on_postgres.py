"""Populated month evidence and simultaneous writers on PostgreSQL, not SQLite.

Run only on the throwaway CI database, after pages_on_postgres.py. Fixtures use
reserved demo ids and are removed at the end; never point this at a real tenant.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("RUN_MIGRATIONS_ON_STARTUP", "false")


async def main() -> None:
    if not os.environ.get("DATABASE_URL", "").startswith("postgresql"):
        raise SystemExit("This check needs a throwaway PostgreSQL database.")
    from sqlalchemy import delete, select
    from shared.db import Base, SessionLocal, engine
    from shared.models import CollectionCoverage, Conversation, EntraUser, IngestState, LicensedUser
    from shared.collection_coverage import record_spans, utc
    from tests.test_usage_month_gaps import (
        test_every_selected_month_includes_verified_zero_and_unknown,
        test_no_activity_still_checks_the_selected_calendar_and_population,
        test_selected_days_can_be_verified_zero_without_claiming_a_full_month,
        test_default_report_reaches_current_month_even_without_history,
    )
    from tests.test_monthly_coverage import (
        at, test_months_without_collection_evidence_are_unverified,
        test_quiet_days_do_not_make_a_gap_and_first_month_is_partial,
        test_internal_gap_does_not_merge_and_a_later_read_can_fill_it,
        test_missing_quiet_person_evidence_and_filters_are_honest,
        test_unlicensed_activity_owner_counts_and_date_selection_is_separate,
        test_adjacent_exclusive_bounds_do_not_hide_a_missing_instant,
        test_span_evidence_rolls_back_with_data,
        test_empty_coverage_population_has_no_synthetic_person,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async def clear() -> None:
        async with SessionLocal() as s:
            await s.execute(delete(CollectionCoverage).where(CollectionCoverage.user_id.in_(["user-01", "user-02"])))
            await s.execute(delete(Conversation).where(Conversation.conversation_id.like("demo-%")))
            await s.execute(delete(EntraUser).where(EntraUser.user_id.in_(["user-01", "user-02"])))
            await s.execute(delete(LicensedUser).where(LicensedUser.user_id.in_(["user-01", "user-02"])))
            await s.execute(delete(IngestState).where(IngestState.key.in_(["backfillstart:user-01", "backfill:user-01"])))
            await s.commit()

    try:
        for check in (
            test_every_selected_month_includes_verified_zero_and_unknown,
            test_no_activity_still_checks_the_selected_calendar_and_population,
            test_selected_days_can_be_verified_zero_without_claiming_a_full_month,
            test_default_report_reaches_current_month_even_without_history,
            test_months_without_collection_evidence_are_unverified,
            test_quiet_days_do_not_make_a_gap_and_first_month_is_partial,
            test_internal_gap_does_not_merge_and_a_later_read_can_fill_it,
            test_missing_quiet_person_evidence_and_filters_are_honest,
            test_unlicensed_activity_owner_counts_and_date_selection_is_separate,
            test_adjacent_exclusive_bounds_do_not_hide_a_missing_instant,
            test_span_evidence_rolls_back_with_data,
            test_empty_coverage_population_has_no_synthetic_person,
        ):
            await clear()
            async with SessionLocal() as s:
                await check(s)
            print("Checked:", check.__name__)
        await clear()
        entered = asyncio.Event()
        release = asyncio.Event()
        second_started = asyncio.Event()
        second_recorded = asyncio.Event()

        async def first() -> None:
            async with SessionLocal() as s:
                await record_spans(s, [("user-01", at("2026-07-31"), at("2026-09-15"))])
                entered.set()
                await release.wait()
                await s.commit()

        async def second() -> None:
            await entered.wait()
            async with SessionLocal() as s:
                second_started.set()
                await record_spans(s, [("user-01", at("2026-09-14"), at("2026-11-01"))])
                second_recorded.set()
                await s.commit()

        a, b = asyncio.create_task(first()), asyncio.create_task(second())
        try:
            await asyncio.wait_for(second_started.wait(), 5)
            await asyncio.sleep(0.1)
            assert not second_recorded.is_set(), "Second writer must wait for the first transaction."
            release.set()
            await asyncio.wait_for(asyncio.gather(a, b), 5)
        finally:
            release.set()
            for task in (a, b):
                if not task.done():
                    task.cancel()
            await asyncio.gather(a, b, return_exceptions=True)
        async with SessionLocal() as s:
            rows = (await s.execute(select(CollectionCoverage).where(CollectionCoverage.user_id == "user-01"))).scalars().all()
            assert len(rows) == 1
            assert utc(rows[0].started_at) == at("2026-07-31")
            assert utc(rows[0].ended_at) == at("2026-11-01")
        print("Checked: simultaneous writers retain both successful spans.")
    finally:
        await clear()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
