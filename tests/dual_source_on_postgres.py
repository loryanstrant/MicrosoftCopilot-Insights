"""Populated source/revision/concurrency checks in an isolated throwaway schema.

The schema is created and removed by this script. No Graph/tenant/model calls.
Run with DATABASE_URL pointing at the throwaway PostgreSQL CI service only.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import resource
import os
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("RUN_MIGRATIONS_ON_STARTUP", "false")


async def check(users: int, days: int = 1) -> dict:
    from sqlalchemy import func, select, text
    from shared.db import Base, SessionLocal, engine
    from shared.models import (
        AppConfig, EntraUser, IngestState, LicensedUser, UsageAccountScope, UsageControl,
        UsagePrompt, UsageReadStaging, UsageRevision, UsageSourceRecord,
    )
    from tests.test_dual_source_usage import NOW, TENANT, audit, history, put, seed_account
    from tests import test_dual_source_usage as source_tests
    from tests import test_observed_usage_reports as report_tests
    from worker.usage_reconcile import rebuild, store_source_records
    from api.observed_usage import source_comparison
    from api.usage import AppFilter

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    async def clear():
        # Only this script's freshly-created schema is on this connection's path.
        async with engine.begin() as connection:
            names = ", ".join('"' + table.name + '"' for table in Base.metadata.sorted_tables)
            await connection.execute(text("TRUNCATE " + names + " RESTART IDENTITY"))

    # Execute the same structural checks on production's database dialect.
    for name in (
        "test_audit_only_then_history_updates_same_identity_and_invalidates_both_days",
        "test_upn_reassignment_requires_verified_historical_interval",
        "test_conflicting_types_quarantine_but_host_conflicts_preserve_prompt",
        "test_rebuild_restart_catches_new_writes_publishes_only_complete_and_repeat_is_identical",
        "test_contradictory_boolean_flags_quarantine_matching_history",
        "test_later_history_rechecks_unresolved_stable_audit_account_without_manual_rebuild",
        "test_coverage_disjoint_reads_are_partial_and_retry_retires_failure",
        "test_collection_freezes_older_revisions_but_retains_evidence_for_fresh_rebuild",
    ):
        await clear()
        async with SessionLocal() as session:
            await getattr(source_tests, name)(session)
        print("Checked PostgreSQL:", name, flush=True)
    for app in ("SharePoint", "Edge"):
        await clear()
        async with SessionLocal() as session:
            await source_tests.test_known_history_and_exact_audit_apps_preserve_counts_and_source_labels(session, app)
        print("Checked PostgreSQL: known History and exact audit app:", app, flush=True)
    await clear()
    async with SessionLocal() as session:
        await source_tests.test_rebuild_refuses_resuming_an_older_attribution_rule(session)
    print("Checked PostgreSQL: older-rule rebuild resume is refused.", flush=True)
    for order in (("history", "audit"), ("audit", "history")):
        await clear()
        async with SessionLocal() as session:
            await source_tests.test_three_history_two_audit_one_shared_counts_four_prompts(session, order)
        print("Checked PostgreSQL: three History plus two Audit, one shared, counts four:", order, flush=True)
    for name in (
        "test_active_usage_location_export_populations_agree_and_apps_overlap",
        "test_event_only_is_neither_unused_nor_an_inactive_coaching_target",
        "test_configured_tenant_switch_never_attaches_previous_tenant_content",
        "test_no_config_canonical_read_fails_closed_and_raw_host_labels_stay_private",
        "test_audit_only_report_scope_is_not_inferred_from_known_host",
        "test_shared_thread_different_accounts_never_merges_legacy_content",
    ):
        await clear()
        async with SessionLocal() as session:
            await getattr(report_tests, name)(session)
        print("Checked PostgreSQL:", name, flush=True)

    from tests import test_report_app_aliases as alias_tests
    for name in (
        "test_ingested_history_aliases_keep_groups_when_combined_reporting_activates",
        "test_existing_active_apps_merge_before_distinct_counts_and_filters",
        "test_conversations_and_comparison_share_merged_labels",
        "test_history_fallback_uses_same_aliases_without_changing_raw_classes",
    ):
        await clear()
        async with SessionLocal() as session:
            await getattr(alias_tests, name)(session)
        print("Checked PostgreSQL:", name, flush=True)

    from tests import test_source_comparison_contract as contract_tests
    for name in (
        "test_gap_counts_filtered_valid_identities_not_repeated_evidence",
        "test_known_report_exclusions_are_not_identity_diagnostics_or_gaps",
        "test_stale_proof_is_a_scope_gap_without_invalidating_prompt_identity",
    ):
        await clear()
        async with SessionLocal() as session:
            await getattr(contract_tests, name)(session)
        print("Checked PostgreSQL:", name, flush=True)

    for different in ("tenant_id", "user_id", "thread_id", "message_id"):
        await clear()
        async with SessionLocal() as session:
            await contract_tests.test_scope_join_requires_complete_identity_and_preserves_prompt_totals(session, different)
    print("Checked PostgreSQL: scope join preserves complete identities, exclusions and timestamp boundaries.", flush=True)

    from tests import test_legacy_stored_import as legacy_tests
    for name in (
        "test_attested_import_restores_wording_context_and_exclusion",
        "test_repeating_the_import_adds_no_prompt_envelope_or_stamp",
        "test_content_already_owned_by_the_attested_tenant_is_left_alone",
        "test_no_attestation_or_a_different_configured_tenant_writes_nothing",
    ):
        await clear()
        async with SessionLocal() as session:
            await getattr(legacy_tests, name)(session)
        print("Checked PostgreSQL:", name, flush=True)

    for prior_owner in (None, ""):
        await clear()
        async with SessionLocal() as session:
            await legacy_tests.test_ownership_only_import_preserves_every_other_message_field(session, prior_owner)
    print("Checked PostgreSQL: ownership-only import preserves source timestamps and reread observations.", flush=True)

    import pytest
    for name in (
        "test_content_owned_by_another_tenant_refuses_the_whole_import",
        "test_a_tenant_changed_midway_binds_nothing_further",
        "test_foreign_ownership_appearing_mid_import_preserves_committed_chunks",
    ):
        await clear()
        with pytest.MonkeyPatch.context() as patch:
            async with SessionLocal() as session:
                await getattr(legacy_tests, name)(session, patch)
        print("Checked PostgreSQL:", name, flush=True)

    from tests.legacy_import_on_postgres import check_import_races
    await check_import_races(SessionLocal, clear)

    await clear()
    async with SessionLocal() as session:
        await seed_account(session)
    revision = await rebuild(SessionLocal)

    async def writer(source):
        async with SessionLocal() as session:
            await put(session, source, [history() if source == "history" else audit()])

    await asyncio.wait_for(asyncio.gather(writer("history"), writer("audit")), 15)
    async with SessionLocal() as session:
        fact = (await session.scalars(select(UsagePrompt).where(UsagePrompt.revision == revision))).one()
        assert fact.valid and fact.history and fact.audit
        first_revision = revision
        second_revision = await rebuild(SessionLocal)
        state = await session.get(UsageControl, 1, populate_existing=True)
        state.active_revision, state.previous_revision, state.reporting_enabled = second_revision, first_revision, True
        await session.commit()
        from worker.usage_reconcile import rollback
        await rollback(session)
        await session.commit()
        assert (await session.get(UsageControl, 1, populate_existing=True)).active_revision == first_revision
        assert await session.scalar(select(func.count()).select_from(UsageSourceRecord)) == 2
    print("Checked PostgreSQL: concurrent source writers retain one union identity; rollback retains sources.", flush=True)

    # A comparison must not mix statement snapshots when a writer publishes
    # evidence and a new completed revision between the cards and app rows.
    await clear()
    async with SessionLocal() as session:
        await seed_account(session)
        await put(session, "history", [history("snapshot-one")])
    before_revision = await rebuild(SessionLocal)
    from sqlalchemy.ext.asyncio import AsyncSession
    original_execute = AsyncSession.execute
    published = {}

    async def publish_between_reads(own, statement, *args, **kwargs):
        result = await original_execute(own, statement, *args, **kwargs)
        columns = getattr(statement, "selected_columns", None)
        if not published and columns is not None and {"combined", "content_available"}.issubset(columns.keys()):
            published["started"] = True
            async with SessionLocal() as writer_session:
                await put(writer_session, "history", [history("snapshot-two")])
            published["revision"] = await rebuild(SessionLocal)
        return result

    AsyncSession.execute = publish_between_reads
    try:
        async with SessionLocal() as session:
            pending_owner = EntraUser(user_id="uncommitted-report-owner", display_name="Fictional pending owner")
            session.add(pending_owner)
            caller_transaction = session.get_transaction()
            report = await source_comparison(session, AppFilter())
            assert session.get_transaction() is caller_transaction and pending_owner in session.new
    finally:
        AsyncSession.execute = original_execute
    assert published.get("revision") and published["revision"] != before_revision
    assert report["revision"] == before_revision
    assert report["summary"]["combined"] == 1
    assert sum(row["combined"] for row in report["apps"]) == 1, "Cards and table read different publication snapshots"
    async with SessionLocal() as session:
        after = await source_comparison(session, AppFilter())
    assert after["revision"] == published["revision"] and after["summary"]["combined"] == 2
    print("Checked PostgreSQL: comparison cards, rows and revision retain one snapshot during concurrent publication.", flush=True)

    # A delayed audit iterator must not block a separate History source writer.
    from worker.audit import run_audit
    await clear()
    async with SessionLocal() as session:
        await seed_account(session)
    paused, release = asyncio.Event(), asyncio.Event()

    class DelayedAudit:
        async def create_audit_query(self, *args, **kwargs):
            return "fictional-query"
        async def get_audit_query_status(self, query_id):
            return "succeeded"
        async def iter_audit_records(self, query_id):
            for i in range(250):
                yield audit(f"staged-{i}")
            paused.set()
            await release.wait()
            yield audit("last-staged")
        async def aclose(self):
            pass

    task = asyncio.create_task(run_audit(SessionLocal, graph=DelayedAudit(), now=source_tests.NOW,
        since=source_tests.NOW - __import__("datetime").timedelta(days=1)))
    try:
        await asyncio.wait_for(paused.wait(), 15)
        await asyncio.wait_for(writer("history"), 5)
        async with SessionLocal() as session:
            assert await session.scalar(select(func.count()).select_from(UsageSourceRecord).where(UsageSourceRecord.source == "audit")) == 0
        release.set()
        await asyncio.wait_for(task, 30)
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count()).select_from(UsageReadStaging)) == 0
    print("Checked PostgreSQL: network pagination does not hold publication lock; incomplete pages stay unpublished.", flush=True)

    class FailedAudit(DelayedAudit):
        async def iter_audit_records(self, query_id):
            for i in range(251):
                yield audit(f"failed-{i}")
            raise RuntimeError("Fictional pagination failure")

    await clear()
    async with SessionLocal() as session:
        await seed_account(session)
    try:
        await run_audit(SessionLocal, graph=FailedAudit(), now=source_tests.NOW,
                        since=source_tests.NOW - __import__("datetime").timedelta(days=1))
    except RuntimeError as exc:
        assert str(exc) == "Fictional pagination failure"
    else:
        raise AssertionError("Failed pagination must report the original failure")
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count()).select_from(UsageSourceRecord)) == 0
        assert await session.scalar(select(func.count()).select_from(UsageReadStaging)) == 0
        retry_state = await session.get(IngestState, "audit:tenant")
        assert retry_state.watermark is None and retry_state.last_status == "failed"
    print("Checked PostgreSQL: database-loaded config rollback preserves original error and successful checkpoint.", flush=True)

    from tests import test_usage_replay_collectors as replay_tests
    for source in ("history", "audit"):
        await clear()
        async with SessionLocal() as session:
            await replay_tests.test_scheduled_catchup_recovers_late_prompt_and_explicit_replay_is_idempotent(session, source)
        print("Checked PostgreSQL: late publication and bounded replay:", source, flush=True)
    await clear()
    async with SessionLocal() as session:
        await replay_tests.test_audit_replay_preserves_replaced_message_references(session)
    print("Checked PostgreSQL: audit replay retains changed message references.", flush=True)

    from tests import test_source_coverage as coverage_tests
    for source in ("history", "audit"):
        for overlap in (False, True):
            await clear()
            async with SessionLocal() as session:
                await coverage_tests.test_adjacent_history_reads_leave_gap_but_audit_can_abut(session, source, overlap)
        await clear()
        async with SessionLocal() as session:
            await coverage_tests.test_covered_retry_retires_failure_without_bounding_across_gaps(session, source)
    for name in ("test_open_bounds_and_stale_reads_keep_observed_owners_and_unknown_sources",
                 "test_both_sources_share_one_coverage_statement",
                 "test_comparison_counts_prompts_only_and_preserves_all_source_partitions",
                 "test_coverage_preserves_person_slicers_for_licensed_and_historical_owners"):
        await clear()
        async with SessionLocal() as session:
            await getattr(coverage_tests, name)(session)
    print("Checked PostgreSQL: shared coverage query preserves gaps, retries, stale reads and account scope.", flush=True)

    from tests import test_replay_policy as policy_tests
    policy_tests.test_planner_preserves_unread_start_and_does_not_repeat_daily_work_hourly()
    for source in ("history", "audit"):
        for name in ("test_checkpoint_survives_new_sessions_and_respects_daily_weekly_cadence",
                     "test_weekly_replay_recovers_fourteen_day_late_prompt_without_duplicates",
                     "test_policy_does_not_claim_to_recover_publication_older_than_thirty_days"):
            await clear()
            async with SessionLocal() as session:
                await getattr(policy_tests, name)(session, source)
    for cancelled in (False, True):
        await clear()
        async with SessionLocal() as session:
            await policy_tests.test_failed_or_cancelled_audit_pages_do_not_publish_replay_success(session, cancelled)
    for name in ("test_refused_history_keeps_its_replay_clock_and_original_retry_span",
                 "test_partial_audit_catchup_does_not_mark_the_whole_month_successful",
                 "test_manual_audit_range_never_rewinds_primary_or_automatic_replay_clocks",
                 "test_older_history_publication_does_not_regress_existing_checkpoints",
                 "test_new_manual_failure_does_not_shorten_legacy_retry_end",
                 "test_expired_audit_retry_is_not_an_endless_deep_scan"):
        await clear()
        async with SessionLocal() as session:
            await getattr(policy_tests, name)(session)
    for legacy in (False, True):
        await clear()
        async with SessionLocal() as session:
            await policy_tests.test_manual_audit_success_preserves_unrelated_outstanding_retry(session, legacy)
    print("Checked PostgreSQL: daily/weekly replay clocks, failures, restarts and manual-range safety.", flush=True)

    await clear()
    from datetime import timedelta
    from worker.usage_reconcile import record_read
    started = time.perf_counter()
    async with SessionLocal() as session:
        session.add(AppConfig(id=1, tenant_id=TENANT))
        session.add_all(EntraUser(user_id=f"scale-{i}", display_name=f"Fictional person {i}", department="Fictional department") for i in range(users))
        session.add_all(LicensedUser(user_id=f"scale-{i}") for i in range(users))
        session.add_all(UsageAccountScope(tenant_id=TENANT, user_id=f"scale-{i}", valid_from=NOW - timedelta(days=days + 1),
            valid_until=NOW + timedelta(days=1), evidence="Fictional scale interval") for i in range(users))
        await session.commit()
    # Constant-size source batches regardless of tenant size.
    for day in range(days):
        stamp = NOW - timedelta(days=day)
        for start in range(0, users, 100):
            async with SessionLocal() as session:
                audit_rows = []
                for i in range(start, min(start + 100, users)):
                    uid, thread = f"scale-{i}", f"scale-thread-{day}-{i}"
                    await store_source_records(session, "history", [history(thread=thread, stamp=stamp)], tenant_id=TENANT, account_id=uid)
                    audit_rows += [audit(f"scale-a-{day}-{i}", thread=thread, uid=uid, stamp=stamp),
                                   audit(f"scale-b-{day}-{i}", mid="m2", thread=thread, uid=uid, host="Word", stamp=stamp)]
                    await record_read(session, tenant_id=TENANT, source="history", account_id=uid,
                        started_at=stamp - timedelta(hours=12, seconds=1), ended_at=stamp + timedelta(hours=12, seconds=1), fetched_at=NOW)
                await store_source_records(session, "audit", audit_rows, tenant_id=TENANT)
                await session.commit()
        print(json.dumps({"loaded_day": day + 1, "days": days, "users": users}), flush=True)
    async with SessionLocal() as session:
        await record_read(session, tenant_id=TENANT, source="audit", started_at=NOW - timedelta(days=days),
                          ended_at=NOW + timedelta(days=1), fetched_at=NOW)
        await session.commit()
    revision = await rebuild(SessionLocal)
    reconciliation_seconds = time.perf_counter() - started
    timings = []
    for _ in range(3):
        async with SessionLocal() as session:
            start = time.perf_counter()
            report = await source_comparison(session, AppFilter())
            timings.append(time.perf_counter() - start)
            assert report["summary"]["combined"] == users * days * 2
            assert report["summary"]["both"] == users * days and report["summary"]["audit_only"] == users * days
            assert sum(row["combined"] for row in report["apps"]) == users * days * 2
            assert report["mode"] == "validation_only"
            assert all(read["unread_accounts"] == 0 for read in report["coverage"].values())
    from tests.scale.test_usage_replay import replay_measurements
    async with SessionLocal() as session:
        source_records = int(await session.scalar(select(func.count()).select_from(UsageSourceRecord)))
        canonical_prompts = int(await session.scalar(select(func.count()).select_from(UsagePrompt).where(
            UsagePrompt.revision == revision, UsagePrompt.valid.is_(True))))
        assert source_records == users * days * 3
        assert canonical_prompts == users * days * 2
    result = {"users": users, "days": days, "canonical_prompts": canonical_prompts, "source_records": source_records,
        "load_and_reconcile_seconds": round(reconciliation_seconds, 3),
        "peak_process_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
        "comparison_seconds": [round(t, 3) for t in timings], "page_target_met": max(timings) < 3,
        "replay": replay_measurements(), "production_replay_adequate": False}
    print(json.dumps(result, sort_keys=True), flush=True)
    assert result["page_target_met"], "Comparison exceeds the existing three-second page target; rollout remains blocked."
    await engine.dispose()
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--users", type=int, default=500)
    parser.add_argument("--days", type=int, default=1)
    args = parser.parse_args()
    if not 1 <= args.users <= 25000:
        raise SystemExit("users must be between 1 and 25000")
    if not 1 <= args.days <= 30:
        raise SystemExit("days must be between 1 and 30")
    url = os.environ.get("DATABASE_URL", "")
    if not url.startswith("postgresql"):
        raise SystemExit("This check needs a throwaway PostgreSQL database.")
    import psycopg
    schema = "dual_source_" + uuid.uuid4().hex
    dsn = url.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute('CREATE SCHEMA "' + schema + '"')
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    query["options"] = "-csearch_path=" + schema
    os.environ["DATABASE_URL"] = urlunsplit(parts._replace(query=urlencode(query)))
    try:
        asyncio.run(check(args.users, args.days))
    finally:
        with psycopg.connect(dsn, autocommit=True) as connection:
            connection.execute('DROP SCHEMA "' + schema + '" CASCADE')


if __name__ == "__main__":
    main()
