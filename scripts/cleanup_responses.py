"""Guarded, count-only preparation and cleanup of stored Copilot responses.

Dry run is the default. This tool cleans one quiescent application database,
not exports or backups. No Graph/model calls, migrations or reporting activation.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
import hashlib
import json
import re
from typing import Any

import sqlalchemy as sa

from shared.prompt_only import NOT_PROMPT, PromptOnlyViolation, retained_envelope, strip_audit_text

CONFIRMATION = "REMOVE_STORED_RESPONSES"
BATCH = 100
TABLES = (
    "messages", "message_analysis", "conversations", "conversation_insights", "schedules",
    "findings", "conversation_analysis", "prompt_frustration", "audit_records",
    "usage_source_records", "usage_observations", "usage_candidates", "usage_prompt_sources",
    "usage_prompts", "usage_revisions", "usage_control", "usage_read_staging",
    "ingest_state", "job_runs", "conversation_credits", "conversation_costs", "app_config", "alembic_version",
)
LEGACY_TEXT = ("outcome", "outcome_reason", "summary", "insight", "coaching_tip", "better_prompt")
NULL_FIELDS = {
    "conversations": ("response_count", "empty_response_count", "elapsed_seconds"),
    "conversation_insights": ("empty_result", "waited_for_approval", "active_seconds", "waiting_seconds", "longest_wait_seconds"),
    "schedules": ("empty_runs", "active_seconds"),
}
STATS_KEYS = frozenset("""
analysed failed unchanged restamped deferred backlog candidates not_assessable
language_not_validated rate_limited waiting_for_quota retry_after_seconds
first_error error error_type status source from to retry_since retry_until
people users licensed_users prompts messages records audit_records conversations
windows windows_total windows_done windows_skipped scanned stored updated inserted
pages batches completed skipped cancelled duration_seconds elapsed_ms
history audit content_tenant_stamped superseded not_typed analysis analysis_mode
prompts_judged schedule_representatives pending eligible current complete
text_fields_removed unrecognised_field invalid_metadata_item invalid_audit_payload
""".split())
DATE_TEXT = re.compile(r"^\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2}))?$")


class CleanupError(RuntimeError):
    """A count-only refusal; never includes a row, URL or provider wording."""


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


def safe_diagnostic(value: Any, *, field: str | None = None) -> Any:
    """Keep typed machine counters/status/date fields, not arbitrary wording."""
    if isinstance(value, dict):
        return {k: safe_diagnostic(v, field=k) for k, v in value.items() if k in STATS_KEYS}
    if isinstance(value, list):
        return [safe_diagnostic(v, field=field) for v in value if isinstance(v, (dict, int, float, bool))]
    if isinstance(value, str):
        if field in {"from", "to", "retry_since", "retry_until"}:
            return value if DATE_TEXT.fullmatch(value) else None
        allowed = {
            "status": {"ok", "success", "failed", "throttled", "running", "complete", "partial", "idle", "cancelled", "interrupted"},
            "source": {"history", "audit"}, "analysis_mode": {"merged", "split"},
        }
        errors = {"RuntimeError", "ValueError", "TypeError", "TimeoutError", "ConnectionError",
                  "PermissionError", "HTTPStatusError", "GraphError", "IngestError"}
        if field in {"error", "first_error", "error_type"}:
            return value if value in errors else None
        return value if value in allowed.get(field, set()) else None
    return value if value is None or isinstance(value, (bool, int, float)) else None


def _prompt_bodies(value: Any) -> list[str]:
    found = []
    if isinstance(value, dict):
        if value.get("interactionType") == "userPrompt":
            found.append(_json({k: value.get(k) for k in ("id", "sessionId", "body", "createdDateTime")}))
        for item in value.values():
            found.extend(_prompt_bodies(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_prompt_bodies(item))
    return sorted(found)


def _clean_prompt(value: Any) -> Any:
    try:
        cleaned = retained_envelope(value)
    except PromptOnlyViolation:
        raise CleanupError("Ambiguous response-like envelope requires inspection") from None
    if _prompt_bodies(value) != _prompt_bodies(cleaned):
        raise CleanupError("Nested prompt preservation could not be established")
    return cleaned


def _response_reference(value):
    if isinstance(value, dict):
        if value.get("interactionType") == "aiResponse" or value.get("role") == "assistant":
            return True
        for key, item in value.items():
            if key in ("intervening_response", "response_text", "response_body", "response", "answer"):
                return True
            if _response_reference(item):
                return True
    elif isinstance(value, list):
        return any(_response_reference(item) for item in value)
    return False


async def _tables(session) -> dict[str, sa.Table]:
    def reflect(connection):
        existing = set(sa.inspect(connection).get_table_names())
        required = {"messages", "conversation_analysis", "app_config"}
        if not required <= existing:
            raise CleanupError("Required application tables are missing")
        meta = sa.MetaData()
        inspector = sa.inspect(connection)
        for name in TABLES:
            if name not in existing:
                continue
            primary = set(inspector.get_pk_constraint(name).get("constrained_columns") or [])
            columns = [sa.Column(column["name"], column["type"],
                                 nullable=column["nullable"], primary_key=column["name"] in primary)
                       for column in inspector.get_columns(name)]
            sa.Table(name, meta, *columns)
        return dict(meta.tables)
    connection = await session.connection()
    return await connection.run_sync(reflect)


async def _rows(session, table, condition=None):
    keys = list(table.primary_key.columns)
    if not keys:
        raise CleanupError("A cleanup table has no stable key")
    cursor = None
    while True:
        query = sa.select(table).order_by(*keys).limit(BATCH)
        if condition is not None:
            query = query.where(condition)
        if cursor is not None:
            query = query.where(keys[0] > cursor[0] if len(keys) == 1 else sa.tuple_(*keys) > cursor)
        batch = (await session.execute(query)).mappings().all()
        if not batch:
            return
        for row in batch:
            yield row
        cursor = tuple(batch[-1][key.name] for key in keys)


def _key(table, row):
    return sa.and_(*(column == row[column.name] for column in table.primary_key.columns))


async def _change(session, table, row, values, *, apply):
    values = {k: v for k, v in values.items() if k in table.c and row[k] != v}
    if not values:
        return False
    if apply:
        # Reflection omits application-level onupdate defaults. Explicitly pin
        # timestamps too, so cleanup is never mistaken for new source content.
        values.update({name: table.c[name] for name in ("ingested_at", "analysed_at", "updated_at", "fetched_at") if name in table.c})
        await session.execute(sa.update(table).where(_key(table, row)).values(**values))
    return True


async def _fingerprint(session, tables):
    digest = hashlib.sha256()
    for name in ("messages", "conversation_analysis", "conversation_credits", "conversation_costs", "app_config"):
        table = tables.get(name)
        if table is None:
            continue
        condition = table.c.kind == "prompt" if name == "messages" else None
        async for row in _rows(session, table, condition):
            kept = dict(row)
            if name == "messages":
                kept["raw_json"] = _clean_prompt(kept.get("raw_json"))
            if name == "conversation_analysis":
                for field in (*LEGACY_TEXT, "legacy_basis", "lever_detail", "error"):
                    kept.pop(field, None)
            if name == "conversation_credits":
                kept.pop("note", None)
            digest.update(_json([name, kept]).encode())
            digest.update(b"\n")
    return digest.hexdigest()


async def _delete_envelope(session, tables, record_id):
    for name in ("usage_prompt_sources", "usage_candidates", "usage_observations"):
        table = tables.get(name)
        if table is not None:
            await session.execute(sa.delete(table).where(table.c.record_id == record_id))
    table = tables["usage_source_records"]
    await session.execute(sa.delete(table).where(table.c.id == record_id))


async def _reconcile_current(session, affected):
    # Old rule revisions remain frozen and cannot be promoted by the current
    # product. Only compatible revisions can be reprojected after evidence removal.
    from shared.models import UsageCandidate, UsagePrompt, UsagePromptSource, UsageRevision
    from shared.usage_facts import RULE_VERSION, reconcile
    for revision, identity in sorted(affected):
        version = await session.get(UsageRevision, revision)
        if version is None or version.rule_version != RULE_VERSION:
            continue
        candidates = list((await session.scalars(sa.select(UsageCandidate).where(
            UsageCandidate.revision == revision, UsageCandidate.identity == identity
        ).order_by(UsageCandidate.record_id, UsageCandidate.ordinal))).all())
        dictionaries = []
        for row in candidates:
            dictionaries.append({c.name if c.name != "metadata" else "metadata_":
                                 getattr(row, c.name if c.name != "metadata" else "metadata_")
                                 for c in UsageCandidate.__table__.columns})
        fact = reconcile(dictionaries)
        old = await session.get(UsagePrompt, (revision, identity))
        if fact and old:
            for key, value in fact.items():
                setattr(old, key, value)
        elif fact:
            session.add(UsagePrompt(revision=revision, **fact))
        elif old:
            await session.delete(old)
        await session.execute(sa.delete(UsagePromptSource).where(
            UsagePromptSource.revision == revision, UsagePromptSource.identity == identity))
        if fact:
            session.add_all(UsagePromptSource(revision=revision, identity=identity,
                            record_id=r.record_id, ordinal=r.ordinal) for r in candidates)
    await session.flush()


async def _plan(session, tables, *, apply=False):
    from worker.frustration import VERSION
    counts = Counter()
    messages = tables["messages"]
    async for row in _rows(session, messages):
        if row["kind"] == "response":
            raw = row.get("raw_json")
            if _prompt_bodies(raw):
                counts["ambiguous_response_rows"] += 1
                if apply:
                    raise CleanupError("A response row also contains a prompt record")
            counts["response_rows"] += 1
            analyses = tables.get("message_analysis")
            if analyses is not None:
                attached = await session.scalar(sa.select(sa.func.count()).select_from(analyses).where(
                    analyses.c.conversation_id == row["conversation_id"], analyses.c.message_id == row["message_id"]))
                if attached:
                    counts["response_message_judgements"] += attached
            if apply:
                analyses = tables.get("message_analysis")
                if analyses is not None:
                    await session.execute(sa.delete(analyses).where(
                        analyses.c.conversation_id == row["conversation_id"], analyses.c.message_id == row["message_id"]))
                await session.execute(sa.delete(messages).where(_key(messages, row)))
        elif row["kind"] == "prompt":
            counts["preserved_prompts"] += 1
            raw = row.get("raw_json")
            if isinstance(raw, dict) and raw.get("interactionType") == "aiResponse":
                counts["ambiguous_prompt_rows"] += 1
                if apply:
                    raise CleanupError("A retained prompt contradicts its original interaction type")
            cleaned = _clean_prompt(raw)
            if await _change(session, messages, row, {"raw_json": cleaned}, apply=apply):
                counts["prompt_envelopes_cleaned"] += 1
        else:
            counts["unknown_message_kinds"] += 1
            if apply:
                raise CleanupError("Unknown message kinds need separate inspection")

    sources = tables.get("usage_source_records")
    if sources is not None:
        async for row in _rows(session, sources):
            raw = row["payload"]
            if row["source"] == "history":
                kind = raw.get("interactionType") if isinstance(raw, dict) else None
                if kind == "aiResponse":
                    counts["response_envelopes"] += 1
                    for name in ("usage_observations", "usage_candidates", "usage_prompt_sources"):
                        related = tables.get(name)
                        if related is not None:
                            attached = await session.scalar(sa.select(sa.func.count()).select_from(related).where(
                                related.c.record_id == row["id"]))
                            if attached:
                                counts[name + "_removed"] += attached
                    if _prompt_bodies(raw):
                        counts["ambiguous_response_envelopes"] += 1
                        if apply:
                            raise CleanupError("A response envelope contains prompt records")
                    if apply:
                        affected = set()
                        candidate = tables.get("usage_candidates")
                        if candidate is not None:
                            pairs = (await session.execute(sa.select(candidate.c.revision, candidate.c.identity).where(
                                candidate.c.record_id == row["id"], candidate.c.identity.is_not(None)))).all()
                            affected.update(pairs)
                        await _delete_envelope(session, tables, row["id"])
                        if affected:
                            await _reconcile_current(session, affected)
                elif kind == "userPrompt":
                    if await _change(session, sources, row, {"payload": _clean_prompt(raw)}, apply=apply):
                        counts["history_envelopes_cleaned"] += 1
                else:
                    counts["unknown_history_envelopes"] += 1
                    if apply:
                        raise CleanupError("Unknown History envelopes need separate inspection")
            elif row["source"] == "audit":
                cleaned, removed = strip_audit_text(raw)
                counts.update({"audit_field_" + field: n for field, n in removed.items()})
                if await _change(session, sources, row, {"payload": cleaned}, apply=apply):
                    counts["audit_envelopes_cleaned"] += 1

            else:
                counts["unknown_source_types"] += 1
                if apply:
                    raise CleanupError("Unknown source types need separate inspection")

    audit = tables.get("audit_records")
    if audit is not None:
        async for row in _rows(session, audit):
            values = {}
            for field, scope in (("raw_payload", "envelope"), ("event", "event")):
                if field in row and row[field] is not None:
                    values[field], removed = strip_audit_text(row[field], scope=scope)
                    counts.update({"audit_field_" + name: n for name, n in removed.items()})
            if await _change(session, audit, row, values, apply=apply):
                counts["audit_rows_cleaned"] += 1

    for name, fields in NULL_FIELDS.items():
        table = tables.get(name)
        if table is not None:
            async for row in _rows(session, table):
                if await _change(session, table, row, {k: None for k in fields}, apply=apply):
                    counts[name + "_cleared"] += 1

    analysis = tables["conversation_analysis"]
    async for row in _rows(session, analysis):
        values = {"error": None}
        if "legacy_basis" in analysis.c and row.get("legacy_basis") not in (None, "response_visible"):
            counts["unknown_analysis_provenance"] += 1
            if apply:
                raise CleanupError("Unknown analysis provenance requires inspection")
        if "legacy_basis" not in analysis.c or row.get("legacy_basis") == "response_visible":
            values.update({field: None for field in LEGACY_TEXT})
            detail = row.get("lever_detail")
            if isinstance(detail, dict):
                conversations = tables.get("conversations")
                owner = (await session.scalar(sa.select(conversations.c.user_id).where(
                    conversations.c.conversation_id == row["conversation_id"]))) if conversations is not None else None
                config = tables["app_config"]
                tenant = await session.scalar(sa.select(config.c.tenant_id).where(config.c.id == 1))
                prompts = []
                if owner and tenant and "tenant_id" in messages.c:
                    prompts = list((await session.scalars(sa.select(messages.c.text).where(
                        messages.c.conversation_id == row["conversation_id"], messages.c.kind == "prompt",
                        messages.c.user_id == owner, messages.c.tenant_id == tenant))).all())
                revised = {}
                for lever, info in detail.items():
                    if not isinstance(info, dict):
                        continue
                    kept = {}
                    if type(info.get("applies")) is bool:
                        kept["applies"] = info["applies"]
                    checks = info.get("checks")
                    if isinstance(checks, dict):
                        kept["checks"] = {k: v for k, v in checks.items()
                                          if k in ("present", "specific", "actionable") and type(v) is bool}
                    if type(info.get("rating")) is int and 0 <= info["rating"] <= 3:
                        kept["rating"] = info["rating"]
                    quote = info.get("quote")
                    if isinstance(quote, str) and quote and any(quote in text for text in prompts if text):
                        kept["quote"] = quote
                    revised[lever] = kept
                values["lever_detail"] = revised
        if await _change(session, analysis, row, values, apply=apply):
            counts["legacy_analysis_or_error_cleared"] += 1

    frustration = tables.get("prompt_frustration")
    if frustration is not None:
        async for row in _rows(session, frustration):
            if row["classifier_version"] != VERSION or _response_reference(row.get("evidence")):
                counts["legacy_frustration_rows"] += 1
                if apply:
                    await session.execute(sa.delete(frustration).where(_key(frustration, row)))
            elif await _change(session, frustration, row, {"error": None}, apply=apply):
                counts["frustration_errors_cleared"] += 1

    finding = tables.get("findings")
    if finding is not None:
        count = await session.scalar(sa.select(sa.func.count()).select_from(finding).where(finding.c.kind == "empty_runs"))
        counts["empty_run_findings"] += count or 0
        if apply:
            await session.execute(sa.delete(finding).where(finding.c.kind == "empty_runs"))
    staging = tables.get("usage_read_staging")
    if staging is not None:
        counts["staging_rows"] = await session.scalar(sa.select(sa.func.count()).select_from(staging)) or 0
        if apply:
            await session.execute(sa.delete(staging))
    candidates = tables.get("usage_candidates")
    if candidates is not None:
        async for row in _rows(session, candidates, candidates.c.kind == "response"):
            counts["non_prompt_references_renamed"] += 1
            if apply:
                if row["source"] == "history":
                    links = tables.get("usage_prompt_sources")
                    if links is not None:
                        await session.execute(sa.delete(links).where(
                            links.c.revision == row["revision"], links.c.record_id == row["record_id"],
                            links.c.ordinal == row["ordinal"]))
                    await session.execute(sa.delete(candidates).where(_key(candidates, row)))
                else:
                    await _change(session, candidates, row, {"kind": NOT_PROMPT, "content_available": False}, apply=True)
                if row["identity"]:
                    await _reconcile_current(session, {(row["revision"], row["identity"])})
    for name, field in (("ingest_state", "detail"), ("job_runs", "stats")):
        table = tables.get(name)
        if table is not None:
            async for row in _rows(session, table):
                if await _change(session, table, row, {field: safe_diagnostic(row[field])}, apply=apply):
                    counts[name + "_diagnostics_cleaned"] += 1
    credits = tables.get("conversation_credits")
    if credits is not None:
        async for row in _rows(session, credits):
            if await _change(session, credits, row, {"note": None}, apply=apply):
                counts["credit_notes_cleared"] += 1
    return dict(sorted(counts.items()))


async def run_cleanup(session_factory, *, apply=False, confirmation=None, expected_prompts=None,
                      maintenance_confirmed=False, bootstrap_sqlite=False, lock_timeout_ms=5000):
    if type(lock_timeout_ms) is not int or not 50 <= lock_timeout_ms <= 5000:
        raise CleanupError("Cleanup lock timeout is outside its safe range")
    if apply and (confirmation != CONFIRMATION or expected_prompts is None or not maintenance_confirmed):
        raise CleanupError("Apply requires confirmation, expected prompt count and maintenance attestation")
    async with session_factory() as session:
        async with session.begin():
            dialect = session.get_bind().dialect.name
            if not apply and dialect == "postgresql":
                await session.execute(sa.text("SET TRANSACTION READ ONLY"))
            tables = await _tables(session)
            messages = tables["messages"]
            actual = await session.scalar(sa.select(sa.func.count()).select_from(messages).where(messages.c.kind == "prompt"))
            if apply:
                from worker.usage_reconcile import lock_usage
                if dialect == "postgresql":
                    await session.execute(sa.text("SELECT set_config('lock_timeout', :timeout, true)"),
                                          {"timeout": f"{lock_timeout_ms}ms"})
                await lock_usage(session)
                if dialect == "postgresql":
                    # Keep readers available, but freeze all relevant writers.
                    # Take the same advisory lock as collection first.
                    names = ", ".join(session.get_bind().dialect.identifier_preparer.quote(name) for name in tables)
                    await session.execute(sa.text(f"LOCK TABLE {names} IN SHARE ROW EXCLUSIVE MODE"))
                jobs = tables.get("job_runs")
                if jobs is not None and await session.scalar(sa.select(sa.func.count()).select_from(jobs).where(
                    jobs.c.status == "running")):
                    raise CleanupError("Active jobs must finish before cleanup")
                control = tables.get("usage_control")
                if control is not None and await session.scalar(sa.select(sa.func.count()).select_from(control).where(
                    sa.or_(control.c.reporting_enabled.is_(True), control.c.active_revision.is_not(None)))):
                    raise CleanupError("Combined reporting must already be disabled")
                # Re-read after acquiring the writer locks, not before them.
                actual = await session.scalar(sa.select(sa.func.count()).select_from(messages).where(messages.c.kind == "prompt"))
                if actual != expected_prompts:
                    raise CleanupError("Retained prompt count changed since approval")
                ledger = tables.get("alembic_version")
                if ledger is None and dialect == "postgresql":
                    raise CleanupError("Migration 0033 is required before full cleanup")
                if ledger is not None:
                    versions = set((await session.scalars(sa.select(ledger.c.version_num))).all())
                    allowed = [{"0033"}]
                    if dialect == "sqlite" and bootstrap_sqlite:
                        allowed.append({"0032"})
                    if versions not in allowed:
                        raise CleanupError("Migration 0033 is required; unsupported schema version")
            if bootstrap_sqlite:
                if dialect != "sqlite":
                    raise CleanupError("SQLite bootstrap is not a PostgreSQL operation")
                before = await _fingerprint(session, tables) if apply else None
                removed = 0
                async for row in _rows(session, messages, messages.c.kind != "prompt"):
                    if row["kind"] != "response" or _prompt_bodies(row.get("raw_json")):
                        raise CleanupError("Ambiguous rows prevent SQLite bootstrap")
                    removed += 1
                    if apply:
                        analyses = tables.get("message_analysis")
                        if analyses is not None:
                            await session.execute(sa.delete(analyses).where(
                                analyses.c.conversation_id == row["conversation_id"], analyses.c.message_id == row["message_id"]))
                        await session.execute(sa.delete(messages).where(_key(messages, row)))
                if apply and await _fingerprint(session, tables) != before:
                    raise CleanupError("Preservation check failed; cleanup rolled back")
                return {"mode": "sqlite_bootstrap_apply" if apply else "sqlite_bootstrap_dry_run",
                        "counts": {"response_rows": removed, "preserved_prompts": actual},
                        "preservation_verified": bool(apply), "constraint_validated": False,
                        "complete": False, "migration_then_full_cleanup_required": True,
                        "exports_and_backups_cleaned": False}
            if apply:
                if "legacy_basis" not in tables["conversation_analysis"].c:
                    raise CleanupError("Migration 0033 is required before full cleanup")
                if any(not tables[name].c[field].nullable for name, fields in NULL_FIELDS.items()
                       if name in tables for field in fields if field in tables[name].c):
                    raise CleanupError("Nullable-field migration is required before full cleanup")
            before = await _fingerprint(session, tables) if apply else None
            counts = await _plan(session, tables, apply=apply)
            if apply and await _fingerprint(session, tables) != before:
                raise CleanupError("Preservation check failed; cleanup rolled back")
            validated = False
            if apply and dialect == "postgresql":
                await session.execute(sa.text("ALTER TABLE messages VALIDATE CONSTRAINT ck_messages_prompt_only"))
                validated = True
            migration_required = "legacy_basis" not in tables["conversation_analysis"].c or any(
                not tables[name].c[field].nullable for name, fields in NULL_FIELDS.items()
                if name in tables for field in fields if field in tables[name].c)
            return {"mode": "apply" if apply else "dry_run", "counts": counts,
                    "migration_required": migration_required,
                    "preservation_verified": bool(apply), "constraint_validated": validated,
                    "complete": bool(apply), "exports_and_backups_cleaned": False}


async def _main(args):
    try:
        from shared.db import SessionLocal
        result = await run_cleanup(SessionLocal, apply=args.apply, confirmation=args.confirm,
                                   expected_prompts=args.expected_prompts, maintenance_confirmed=args.maintenance_confirmed,
                                   bootstrap_sqlite=args.bootstrap_sqlite)
    except Exception as exc:
        # Provider/SQL exceptions may embed values. Never print their text or traceback.
        codes = {
            "Apply requires confirmation, expected prompt count and maintenance attestation": "confirmation_required",
            "Retained prompt count changed since approval": "prompt_count_changed",
            "Active jobs must finish before cleanup": "active_jobs",
            "Combined reporting must already be disabled": "reporting_active",
            "Migration 0033 is required before full cleanup": "migration_required",
            "Migration 0033 is required; unsupported schema version": "unsupported_schema",
            "Nullable-field migration is required before full cleanup": "migration_required",
            "Preservation check failed; cleanup rolled back": "preservation_failed",
            "Unknown analysis provenance requires inspection": "unknown_provenance",
            "Ambiguous response-like envelope requires inspection": "ambiguous_envelope",
        }
        code = codes.get(str(exc), "cleanup_refused") if isinstance(exc, CleanupError) else "runtime_failure"
        print(_json({"status": "refused", "error_type": type(exc).__name__, "error_code": code}))
        return 1
    print(_json(result))
    return 0


def main():
    parser = argparse.ArgumentParser(description="Count stored response cleanup by default; never collect or call a model.")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm")
    parser.add_argument("--expected-prompts", type=int)
    parser.add_argument("--maintenance-confirmed", action="store_true")
    parser.add_argument("--bootstrap-sqlite", action="store_true",
                        help="Development only: remove response message rows, then migrate and run full cleanup separately.")
    raise SystemExit(asyncio.run(_main(parser.parse_args())))


if __name__ == "__main__":
    main()
