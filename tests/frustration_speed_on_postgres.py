"""How long the Frustrated prompts report takes on a realistic tenant, measured.

**Why this exists.** The report answered an authenticated
``GET /metrics/frustration?limit=1`` in 16.055 s on a tenant holding only 658
eligible stored prompts and no assessments at all, while Source comparison
answered in 0.119 s on the same database. A page that slow is a page nobody
opens twice, and ``tests/frustration_on_postgres.py`` cannot see it: ten prompts
are fast however the SQL is shaped.

So this seeds a fictional Strant Heavy Industries tenant at the shape that was
measured — the same prompt count, the same eligible count, the same split
between pending and not-assessable, no assessments — and times the report
against it. It is a measurement, not an invariant: the figures belong in
``docs/scale-results.md`` beside the rest of the measured history.

It also asserts the counts the report produces, so a change made for speed that
quietly moves a count fails here rather than shipping. Those assertions are the
point of running it before and after: *faster* is only an improvement if the
answer is identical.

Nothing here calls Microsoft or a model, and no row resembles a real person.

Run it against an explicitly disposable database:

    DATABASE_URL=postgresql+psycopg://postgres:pw@host:5432/frustration_speed \\
        python tests/frustration_speed_on_postgres.py --rounds 3 --explain
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_URL = os.environ.get("DATABASE_URL", "")
if not _URL.startswith("postgresql") or not _URL.endswith("/frustration_speed"):
    raise SystemExit(
        "Use only the disposable frustration_speed PostgreSQL database: this "
        "script drops and rebuilds every table it touches."
    )
os.environ.update(
    APP_ENV="test",
    RUN_MIGRATIONS_ON_STARTUP="false",
    ADMIN_USERNAME="",
    ADMIN_PASSWORD="",
    SECRET_KEY="fictional-frustration-speed-signing-key",
)
if not os.environ.get("FERNET_KEY"):
    from cryptography.fernet import Fernet

    os.environ["FERNET_KEY"] = Fernet.generate_key().decode()

from sqlalchemy import func, insert, select, text  # noqa: E402
from sqlalchemy.dialects import postgresql  # noqa: E402

import shared.models  # noqa: E402,F401  (register every table)
import shared.usage_models  # noqa: E402,F401
from tests._payloads import BIZCHAT, COWORK, WORD, prompt as prompt_payload  # noqa: E402
from shared.prompt_only import retained_envelope  # noqa: E402

#: The fictional tenant. Nothing in here is a real directory id.
TENANT = "11111111-2222-4333-8444-555555555555"
REVISION = "00000000-0000-4000-8000-000000000001"
NOW = datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc)
USERNAME = "frustration-speed-check"

#: Fictional prompt wording, long enough to be ordinary. Strant Heavy
#: Industries makes mining equipment; none of this is anybody's real work.
WORDING = [
    "Draft a maintenance update for the Kalgoorlie crusher line and keep it to five bullets.",
    "Summarise the week's shift handover notes for the Mount Isa site and list anything still open.",
    "Write a short safety briefing about working near the conveyor guard, in Australian spelling.",
    "Pull the overdue purchase orders for drill consumables into a table with supplier and value.",
    "Rewrite this toolbox talk so a new apprentice can follow it, and keep every warning.",
    "List the compliance actions still outstanding for the Tom Price workshop inspection.",
    "Turn these three fault reports into one summary for the reliability meeting on Thursday.",
    "Draft an email to the supplier asking when the replacement gearbox bearings will ship.",
]
APPS = [BIZCHAT, WORD, COWORK]


def _plan(total: int, eligible: int, no_text: int) -> list[dict]:
    """Conversations and prompts shaped like the measured tenant.

    The ineligible remainder is split across the three reasons the report
    actually excludes a prompt for, so the filtered-out rows cost what they cost
    in production rather than being absent.
    """
    if not 0 <= no_text <= eligible <= total:
        raise SystemExit("Need 0 <= no_text <= eligible <= total prompts")
    remainder = total - eligible
    system = remainder // 3
    scheduled = remainder // 3
    excluded = remainder - system - scheduled
    plan: list[dict] = []
    sizes = (2, 3, 4, 5)
    made = {"typed": 0, "system": 0, "scheduled": 0, "excluded": 0}
    index = 0

    def conversation(kind: str, size: int, *, excluded_flag: bool, insight: str) -> None:
        nonlocal index
        plan.append({
            "conversation_id": f"shi-thread-{index:05d}",
            "size": size,
            "insight": insight,
            "excluded": excluded_flag,
            "group": kind,
        })
        index += 1

    # Eligible conversations, with the system-origin prompts living inside them
    # exactly as a schedule's own prompts do in a real thread.
    while made["typed"] < eligible:
        size = sizes[index % len(sizes)]
        size = min(size, eligible - made["typed"])
        extra = 0
        if made["system"] < system:
            extra = min(1, system - made["system"])
        conversation("typed", size + extra, excluded_flag=False, insight="typed")
        plan[-1]["system_tail"] = extra
        made["typed"] += size
        made["system"] += extra
    while made["system"] < system:
        take = min(sizes[index % len(sizes)], system - made["system"])
        conversation("system", take, excluded_flag=False, insight="typed")
        plan[-1]["system_tail"] = take
        made["system"] += take
    while made["scheduled"] < scheduled:
        take = min(sizes[index % len(sizes)], scheduled - made["scheduled"])
        conversation("scheduled", take, excluded_flag=False, insight="scheduled")
        plan[-1]["system_tail"] = 0
        made["scheduled"] += take
    while made["excluded"] < excluded:
        take = min(sizes[index % len(sizes)], excluded - made["excluded"])
        conversation("excluded", take, excluded_flag=True, insight="typed")
        plan[-1]["system_tail"] = 0
        made["excluded"] += take
    return plan


async def seed(session, *, total: int, eligible: int, no_text: int, people: int) -> dict:
    from shared.models import (
        AppConfig, AppUser, Conversation, ConversationInsight, EntraUser, LicensedUser, Message,
    )
    from shared.usage_models import (
        UsageCandidate, UsageControl, UsagePrompt, UsageReportScope, UsageRevision,
        UsageSourceRecord,
    )
    from api.auth import create_access_token
    from shared.security import hash_password

    session.add(AppConfig(id=1, tenant_id=TENANT, min_group_size=5, updated_at=NOW - timedelta(days=60)))
    session.add(AppUser(
        username=USERNAME, role="admin", view_scope="org",
        password_hash=hash_password(create_access_token("unused", "viewer")),
        persona_user_id="shi-person-0",
    ))
    directory = []
    for i in range(people):
        directory.append({
            "user_id": f"shi-person-{i}",
            "display_name": f"Fictional colleague {i}",
            "upn": f"person{i}@strantheavy.example",
            "email": f"person{i}@strantheavy.example",
            "department": ["Maintenance", "Operations", "Safety", "Supply"][i % 4],
            "country": ["AU", "AU", "NZ"][i % 3],
            "office_location": ["Kalgoorlie", "Mount Isa", "Tom Price"][i % 3],
            "manager_id": f"shi-person-{i % 5}",
            "account_enabled": True,
            "has_copilot_license": True,
            "user_type": "Member",
        })
    await session.execute(insert(EntraUser), directory)
    await session.execute(insert(LicensedUser), [
        {"user_id": row["user_id"], "captured_at": NOW - timedelta(days=1)}
        for row in directory
    ])

    plan = _plan(total, eligible, no_text)
    conversations, insights, messages, canonical, scopes = [], [], [], [], []
    blanks_left = no_text
    ordinal = 0
    for position, thread in enumerate(plan):
        owner = f"shi-person-{position % people}"
        opened = NOW - timedelta(days=(position % 89) + 1, minutes=(position * 7) % 600)
        conversations.append({
            "conversation_id": thread["conversation_id"], "user_id": owner,
            "app_class": APPS[position % len(APPS)],
            "app_name": ["Copilot Chat", "Word", "Cowork"][position % 3],
            "conversation_type": ["bizchat", "appchat", "coworkchat"][position % 3],
            "is_cowork": position % 3 == 2,
            "started_at": opened, "last_activity_at": opened + timedelta(minutes=20),
            "conversation_date": opened.date(), "prompt_count": thread["size"],
            "response_count": None, "empty_response_count": None,
            "first_prompt_id": "m0", "elapsed_seconds": None,
        })
        insights.append({
            "conversation_id": thread["conversation_id"], "kind": thread["insight"],
            "schedule_id": None, "fingerprint": None,
            "active_seconds": None, "waiting_seconds": None, "longest_wait_seconds": None,
            "waited_for_approval": None, "empty_result": None, "off_hours": False,
            "stalled_on_approval": False, "excluded": thread["excluded"],
            "local_started_at": None,
        })
        tail = thread.get("system_tail", 0)
        for n in range(thread["size"]):
            is_system = n >= thread["size"] - tail
            created = opened + timedelta(minutes=3 * n)
            blank = (
                not is_system
                and thread["group"] == "typed"
                and blanks_left > 0
                and ordinal % 47 == 0
            )
            if blank:
                blanks_left -= 1
            wording = None if blank else WORDING[ordinal % len(WORDING)]
            envelope = retained_envelope(prompt_payload(
                f"m{n}", created.isoformat(), text=wording or "",
                session=thread["conversation_id"], app_class=APPS[position % len(APPS)],
                user_id=owner,
            ))
            messages.append({
                "conversation_id": thread["conversation_id"], "message_id": f"m{n}",
                "user_id": owner, "tenant_id": TENANT, "kind": "prompt",
                "created_at": created, "text": wording,
                "text_length": len(wording or ""),
                "word_count": len((wording or "").split()),
                "from_app_id": None, "attachment_count": 0, "locale": "en-au",
                "app_class": APPS[position % len(APPS)],
                "conversation_type": ["bizchat", "appchat", "coworkchat"][position % 3],
                "prompt_origin": "system" if is_system else "typed",
                "raw_json": envelope,
                "ingested_at": created + timedelta(hours=2),
            })
            # The canonical projection of the same prompt, as a completed
            # comparison revision holds it. Reporting stays validation-only, so
            # these rows are what the report does *not* read yet.
            canonical.append({
                "revision": REVISION,
                "identity": f"{TENANT}|{owner}|{thread['conversation_id']}|m{n}",
                "tenant_id": TENANT, "user_id": owner,
                "thread_id": thread["conversation_id"], "message_id": f"m{n}",
                "conversation_key": thread["conversation_id"], "valid": True, "reason": None,
                "history": True, "audit": ordinal % 5 == 0,
                "content_available": wording is not None,
                "report_at": created, "time_basis": "History send time",
                "app": ["Copilot Chat", "Word", "Cowork"][position % 3],
                "app_status": "App confirmed", "usage_eligible": True,
                "metadata_": {"locale": "en-au", "prompt_origin": "system" if is_system else "typed",
                              "is_cowork": position % 3 == 2,
                              "conversation_type": ["bizchat", "appchat", "coworkchat"][position % 3]},
            })
            if ordinal % 5 == 0:
                scopes.append({
                    "tenant_id": TENANT, "user_id": owner,
                    "thread_id": thread["conversation_id"], "message_id": f"m{n}",
                    "eligible": True, "evidence": "fictional audit host evidence",
                    "checked_at": NOW - timedelta(days=1),
                })
            ordinal += 1

    for rows, model in (
        (conversations, Conversation), (insights, ConversationInsight), (messages, Message),
        (canonical, UsagePrompt), (scopes, UsageReportScope),
    ):
        for start in range(0, len(rows), 500):
            await session.execute(insert(model), rows[start:start + 500])

    # The source side: one envelope per prompt, and the invalid diagnostic
    # candidates a real revision carries beside its valid facts.
    records = [{
        "fingerprint": f"history|{row['identity']}", "tenant_id": TENANT, "source": "history",
        "source_id": row["message_id"], "account_id": row["user_id"],
        "payload": {"retained_interaction_type": "userPrompt", "identity": row["identity"]},
        "observed_at": NOW - timedelta(days=1),
    } for row in canonical]
    for start in range(0, len(records), 500):
        await session.execute(insert(UsageSourceRecord), records[start:start + 500])
    invalid = [{
        "revision": REVISION, "record_id": i + 1, "ordinal": 1,
        "identity": None, "tenant_id": TENANT, "user_id": None, "thread_id": None,
        "message_id": None, "source": "audit", "kind": "reference",
        "reason": "population_scope_unproven", "product_scope": True, "population_scope": False,
        "report_at": NOW - timedelta(days=3), "app_label": None, "host": None,
        "content_available": False, "metadata_": None,
    } for i in range(158)]
    await session.execute(insert(UsageCandidate), invalid)
    session.add(UsageRevision(
        revision=REVISION, rule_version=3, status="ready", cursor=len(records),
        highwater=len(records), completed_at=NOW - timedelta(hours=12), validation=None,
    ))
    # Validation-only, exactly as production stands: a ready comparison
    # revision, no active revision, reporting disabled.
    session.add(UsageControl(id=1, comparison_revision=REVISION, active_revision=None,
                             previous_revision=None, reporting_enabled=False))
    await session.commit()
    return {"conversations": len(conversations), "prompts": len(messages),
            "canonical_prompts": len(canonical), "source_records": len(records),
            "invalid_candidates": len(invalid), "people": people}


async def assess(session) -> dict:
    """Give every stored prompt a current finding, watermark included.

    ``worker.frustration.current_condition`` calls a finding current when its
    ``context_updated_at`` is the newest ``ingested_at`` and its
    ``context_message_count`` the row count over the conversation's messages up
    to and including the assessed prompt, partitioned by that prompt's own owner
    and tenant. The same prefix is computed here in Python, so these rows are
    genuinely current rather than merely present: a fixture whose findings all
    read as stale would never run the expensive half of the check.

    The labels are fictional and fixed, not a model's output.
    """
    from shared.models import Message, PromptFrustration
    from worker.frustration import VERSION

    rows = (await session.execute(select(
        Message.conversation_id, Message.message_id, Message.user_id, Message.tenant_id,
        Message.created_at, Message.ingested_at,
    ))).all()
    prefixes: dict[tuple, list] = {}
    for row in rows:
        prefixes.setdefault((row.conversation_id, row.user_id, row.tenant_id), []).append(row)
    findings = []
    for position, row in enumerate(rows):
        group = prefixes[(row.conversation_id, row.user_id, row.tenant_id)]
        prefix = [other for other in group
                  if other.created_at is None or row.created_at is None
                  or other.created_at <= row.created_at]
        stamps = [other.ingested_at for other in prefix if other.ingested_at is not None]
        findings.append({
            "conversation_id": row.conversation_id, "message_id": row.message_id,
            "status": "ok", "error": None,
            "frustration": "present" if position % 7 == 0 else "absent",
            "correction": "present" if position % 11 == 0 else "absent",
            "input_hash": f"fictional-{position:06d}", "classifier_version": VERSION,
            "model": "fictional-no-model-was-called",
            "evidence": {"frustration": {"turn": 1}, "correction": {"turn": 1}},
            "language": "en", "language_basis": "fictional fixture",
            "context_updated_at": max(stamps) if stamps else None,
            "context_message_count": len(prefix),
        })
    for start in range(0, len(findings), 500):
        await session.execute(insert(PromptFrustration), findings[start:start + 500])
    await session.commit()
    return {"findings": len(findings),
            "frustration_present": sum(1 for f in findings if f["frustration"] == "present")}


async def expected_positives(session, args) -> dict[str, int]:
    """Count fixture labels independently of the report's population and CASEs."""
    from shared.models import Message, PromptFrustration

    eligible_ids = {
        (thread["conversation_id"], f"m{n}")
        for thread in _plan(args.prompts, args.eligible, args.no_text)
        if thread["group"] == "typed"
        for n in range(thread["size"] - thread.get("system_tail", 0))
    }
    rows = (await session.execute(select(
        Message.conversation_id, Message.message_id, Message.text,
        PromptFrustration.frustration, PromptFrustration.correction,
    ).join(PromptFrustration, (
        (PromptFrustration.conversation_id == Message.conversation_id)
        & (PromptFrustration.message_id == Message.message_id)
    )))).all()
    labels = [row for row in rows
              if (row.conversation_id, row.message_id) in eligible_ids
              and row.text and row.text.strip()]
    assert len(labels) == args.eligible - args.no_text, len(labels)
    return {name: sum(getattr(row, name) == "present" for row in labels)
            for name in ("frustration", "correction")}


def _expect(counts: dict, total_rows: int, args, *, assessed: bool,
            positives: dict[str, int] | None = None) -> None:
    """The exact answer this fixture must produce, before and after any change.

    A faster report that moves a count is a broken report, so every measurement
    checks the answer first. Which answer is right depends only on whether
    findings have been seeded yet, so the same check serves both states.
    """
    assessable = args.eligible - args.no_text
    assert counts["eligible"] == args.eligible, counts
    assert counts["not_assessable"] == args.no_text, counts
    assert total_rows == args.eligible, total_rows
    if assessed:
        assert counts["pending"] == 0, counts
        assert counts["checked"] == assessable, counts
        assert counts["frustration_assessable"] == assessable, counts
        assert counts["correction_assessable"] == assessable, counts
        assert positives is not None, "Assessed counts need independent fixture expectations"
        assert counts["frustration"] == positives["frustration"], counts
        assert counts["correction"] == positives["correction"], counts
        expected_percentage = round(100 * positives["frustration"] / assessable, 1) if assessable else None
        assert counts["percentage"] == expected_percentage, counts
    else:
        assert counts["pending"] == assessable, counts
        assert counts["checked"] == 0, counts
        assert counts["frustration"] == 0 and counts["correction"] == 0, counts
        assert counts["frustration_assessable"] == 0, counts
        assert counts["correction_assessable"] == 0, counts
        assert counts["percentage"] is None, counts


async def _timed(label: str, call, rounds: int) -> dict:
    seconds = []
    answer = None
    for _ in range(rounds):
        began = time.perf_counter()
        answer = await call()
        seconds.append(round(time.perf_counter() - began, 3))
    return {"label": label, "seconds": seconds, "answer": answer}


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompts", type=int, default=928)
    parser.add_argument("--eligible", type=int, default=658)
    parser.add_argument("--no-text", type=int, default=14)
    parser.add_argument("--people", type=int, default=60)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--explain", action="store_true", help="print query plans")
    parser.add_argument("--explain-only", action="store_true",
                        help="skip the repeated timings and only explain the statements")
    parser.add_argument("--assess", action="store_true",
                        help="also measure with every eligible prompt assessed")
    parser.add_argument("--json", default="", help="write the measurement to this file")
    parser.add_argument("--keep", action="store_true", help="do not rebuild the schema")
    args = parser.parse_args()

    import httpx

    from api.auth import create_access_token
    from api.frustration import population, report, summary, summary_query
    from api.main import app
    from api.metrics import TaskFilter
    from shared.db import Base, SessionLocal, engine
    from shared.models import PromptFrustration

    if not args.keep:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
        async with SessionLocal() as session:
            shape = await seed(session, total=args.prompts, eligible=args.eligible,
                               no_text=args.no_text, people=args.people)
        async with engine.begin() as conn:
            await conn.execute(text("ANALYZE"))
        print("Seeded:", json.dumps(shape))

    f = TaskFilter(cowork_only=False)
    measured: dict = {"rounds": args.rounds}

    async with SessionLocal() as session:
        # A kept database may already carry the findings a previous run seeded,
        # which is the whole point of --keep: before and after are compared on
        # one unchanged body of data, not on two rebuilds.
        stored = int(await session.scalar(
            select(func.count()).select_from(PromptFrustration)) or 0)
        measured["stored_findings"] = stored
        full = await report(session, f, limit=1)
        counts = full["summary"]
        print(f"Counts ({stored} stored findings):", json.dumps(counts))
        measured["counts"] = counts
        measured["total_rows"] = full["total_rows"]
        positives = await expected_positives(session, args) if stored else None
        _expect(counts, full["total_rows"], args, assessed=stored > 0, positives=positives)

        if not args.explain_only:
            measured["report_limit_1"] = (await _timed(
                "report(limit=1)", lambda: report(session, f, limit=1), args.rounds))["seconds"]
            measured["report_limit_200"] = (await _timed(
                "report(limit=200)", lambda: report(session, f, limit=200), args.rounds))["seconds"]
            measured["summary_only"] = (await _timed(
                "summary", lambda: summary(session, population(f)), args.rounds))["seconds"]

        if args.explain or args.explain_only:
            # Three separable costs: building the expression tree in Python,
            # turning it into SQL text, and PostgreSQL answering it. Reporting a
            # total hides which one to fix, so each is timed on its own.
            began = time.perf_counter()
            p = population(f)
            build_seconds = round(time.perf_counter() - began, 3)
            rows_query = (select(
                p.c.conversation_id, p.c.message_id, p.c.created_at, p.c.app,
                p.c.user_name, p.c.frustration, p.c.correction)
                .order_by(p.c.created_at.desc(), p.c.conversation_id, p.c.message_id).limit(1))
            statements = {
                "summary": summary_query(p),
                "rows_count": select(func.count()).select_from(
                    select(p.c.conversation_id, p.c.message_id, p.c.created_at, p.c.app,
                           p.c.user_name, p.c.frustration, p.c.correction).subquery()),
                "rows_limit_1": rows_query,
            }
            measured["plans"] = {}
            measured["stages"] = {"population_build": build_seconds}
            print(f"\npopulation() expression build: {build_seconds:.3f}s")
            for name, query in statements.items():
                began = time.perf_counter()
                sql = str(query.compile(dialect=postgresql.dialect(),
                                        compile_kwargs={"literal_binds": True}))
                compile_seconds = round(time.perf_counter() - began, 3)
                began = time.perf_counter()
                await session.execute(text(sql))
                execute_seconds = round(time.perf_counter() - began, 3)
                began = time.perf_counter()
                await session.execute(query)
                orm_seconds = round(time.perf_counter() - began, 3)
                measured["stages"][name] = {
                    "compile": compile_seconds, "execute_text": execute_seconds,
                    "execute_via_sqlalchemy": orm_seconds, "sql_characters": len(sql),
                }
                print(f"  {name}: compile {compile_seconds:.3f}s, "
                      f"execute as text {execute_seconds:.3f}s, "
                      f"execute through SQLAlchemy {orm_seconds:.3f}s, "
                      f"{len(sql)} characters of SQL")
                plan = (await session.execute(text(
                    "EXPLAIN (ANALYZE, BUFFERS, SETTINGS) " + sql))).scalars().all()
                measured["plans"][name] = plan
                print(f"\n--- plan: {name} ---")
                for line in plan:
                    print(line)

    token = create_access_token(USERNAME, "admin")
    client_args = dict(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=True),
        base_url="http://frustration-speed-check",
        headers={"Authorization": f"Bearer {token}"}, timeout=600.0,
    )
    if not args.explain_only:
        async with httpx.AsyncClient(**client_args) as client:
            async def once():
                reply = await client.get("/metrics/frustration?limit=1")
                assert reply.status_code == 200, (reply.status_code, reply.text[:400])
                return reply.json()["summary"]["eligible"]
            http = await _timed("GET /metrics/frustration?limit=1", once, args.rounds)
            measured["http_frustration_limit_1"] = http["seconds"]
            assert http["answer"] == args.eligible, http

            async def comparison():
                reply = await client.get("/metrics/source-comparison")
                assert reply.status_code == 200, (reply.status_code, reply.text[:400])
                return reply.json()["summary"]["combined"]
            other = await _timed("GET /metrics/source-comparison", comparison, args.rounds)
            measured["http_source_comparison"] = other["seconds"]
            measured["comparison_combined"] = other["answer"]

    if args.assess:
        # The measured tenant held no assessments at all, which is the state a
        # tenant is in on the day the feature is switched on. Once every prompt
        # carries a finding the freshness check actually runs rather than
        # short-circuiting, so it is timed in that state too: a report that is
        # only fast while nothing has been assessed is not fixed.
        if stored:
            print(f"\nAssessed already: {stored} findings kept from an earlier run")
            measured["assessed"] = {"findings": stored, "seeded_now": False}
        else:
            async with SessionLocal() as session:
                made = await assess(session)
            print("\nAssessed:", json.dumps(made))
            measured["assessed"] = dict(made, seeded_now=True)
        async with SessionLocal() as session:
            full = await report(session, f, limit=1)
            counts = full["summary"]
            print("Counts with every prompt assessed:", json.dumps(counts))
            measured["assessed_counts"] = counts
            measured["assessed_total_rows"] = full["total_rows"]
            positives = await expected_positives(session, args)
            _expect(counts, full["total_rows"], args, assessed=True, positives=positives)
            measured["assessed_report_limit_1"] = (await _timed(
                "report(limit=1)", lambda: report(session, f, limit=1), args.rounds))["seconds"]
            measured["assessed_summary_only"] = (await _timed(
                "summary", lambda: summary(session, population(f)), args.rounds))["seconds"]
        async with httpx.AsyncClient(**client_args) as client:
            async def assessed_once():
                reply = await client.get("/metrics/frustration?limit=1")
                assert reply.status_code == 200, (reply.status_code, reply.text[:400])
                return reply.json()["summary"]["eligible"]
            http = await _timed("GET /metrics/frustration?limit=1", assessed_once, args.rounds)
            measured["assessed_http_frustration_limit_1"] = http["seconds"]
            assert http["answer"] == args.eligible, http

    print("\nMeasured seconds")
    for key in ("report_limit_1", "report_limit_200", "summary_only",
                "http_frustration_limit_1", "http_source_comparison",
                "assessed_report_limit_1", "assessed_summary_only",
                "assessed_http_frustration_limit_1"):
        if key in measured:
            print(f"  {key}: " + "/".join(f"{s:.3f}" for s in measured[key]))

    if args.json:
        Path(args.json).write_text(json.dumps(measured, indent=1, default=str))
        print(f"\nWrote {args.json}")
    await engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
