"""The use-case catalogue.

Phase 4's analysis names each task's use case on its own, so the same work
done by different people arrives under slightly different labels ("Weekly
inbox review", "Inbox status check", "Weekly inbox digest"). This module groups
those labels into one catalogue so the organisation can see how many people do
the same thing — the basis for :mod:`worker.opportunities`.

* With Azure OpenAI: the first run (or **Rebuild catalogue**) groups every
  label in one structured call; later runs only place labels not seen before,
  against the existing entries, so names stay stable.
* Without it: each label becomes its own entry, so the pages still work.

An entry's id is a slug of its name. A rebuild that keeps a name keeps the
id — and any decision an administrator recorded against it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, func, select

from shared.diagnostics import safe_error
from shared.models import AppConfig, JobRun, Opportunity, Conversation, ConversationAnalysis, UseCase, UseCaseLabel
from worker.analysis import FUNCTIONS, NO_IDENTIFIERS, TASK_TYPES, Provider
from worker.aoai import build_provider
from worker.ingest import SessionFactory

logger = logging.getLogger("worker.catalogue")

CATALOGUE_VERSION = "cat-2"
# One call handles this many labels; beyond it, the rest are placed in batches.
FULL_BATCH = 300
PLACE_BATCH = 150
# How many analysis rows :func:`label_stats` holds at once. Same number as
# :data:`worker.opportunities.STREAM_CHUNK`, kept separate rather than imported
# so neither module has to care what the other is doing.
STREAM_CHUNK = 500

_RULES = f"""Group labels that describe the same kind of work, so the catalogue shows how many people do the same thing.
- Merge when one shared solution — a prompt template, an agent, a flow — could serve everyone in the group: "Weekly inbox review", "Inbox status check", "Weekly inbox digest" and "Scheduled inbox summary" are one use case. Wording (summary, digest, review, check) and cadence (hourly, daily, weekly) don't make different work.
- Keep apart when the inputs or the result differ materially: an inbox summary is not meeting preparation; a contract register is not a contract review. A recurring briefing or monitor is not one-off research, even on the same topic.
- Don't group by business function alone, and don't create catch-alls such as "Miscellaneous" or "General tasks". A label that fits nothing stays on its own, and keeps its own wording as its name.
- Test or demo activity ("Usage simulation", "Credit consumption test") is one use case of its own.
- name: 2–5 words, generic, sentence case, no identifying details.
- description: one sentence on what the work is, written so a colleague would recognise it, with no identifying details.
- Identifying details: {NO_IDENTIFIERS}"""

FULL_PROMPT = f"""You maintain a catalogue of the kinds of work people hand to Microsoft Copilot Cowork, an agent that works across Outlook, Teams, SharePoint/OneDrive, the web and files.

You receive use-case labels. Each was written by another model for one task, with how many tasks and people carry it, the usual task type and business function, and short task summaries.

{_RULES}

Every input label must appear in exactly one entry's "labels", spelled exactly as given. Choose task_type and business_function for the entry as a whole."""

PLACE_PROMPT = f"""You maintain a catalogue of the kinds of work people hand to Microsoft Copilot Cowork.

You receive the existing catalogue entries and some new use-case labels. Place each new label in an existing entry where it is the same kind of work; otherwise create a new entry for it. Prefer existing entries — the catalogue's names should stay stable.

{_RULES}

Return one assignment per new label, spelled exactly as given. "use_case" is either an existing entry's name exactly as given, or the name of an entry in "new_use_cases"."""


def label_key(label: str) -> str:
    return " ".join((label or "").lower().split())


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s[:60] or "use-case"


def _clean_name(name: Any) -> str:
    text = " ".join(str(name or "").split())[:80]
    return text[0].upper() + text[1:] if text else ""


def _pick(value: Any, allowed: list[str]) -> str:
    return value if value in allowed else "other"


def full_schema() -> dict[str, Any]:
    entry = {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "description": {"type": "string"},
            "task_type": {"type": "string", "enum": TASK_TYPES},
            "business_function": {"type": "string", "enum": FUNCTIONS},
            "labels": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["name", "description", "task_type", "business_function", "labels"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {"use_cases": {"type": "array", "items": entry}},
        "required": ["use_cases"],
        "additionalProperties": False,
    }


def place_schema() -> dict[str, Any]:
    new = {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "description": {"type": "string"},
            "task_type": {"type": "string", "enum": TASK_TYPES},
            "business_function": {"type": "string", "enum": FUNCTIONS},
        },
        "required": ["name", "description", "task_type", "business_function"],
        "additionalProperties": False,
    }
    assignment = {
        "type": "object",
        "properties": {"label": {"type": "string"}, "use_case": {"type": "string"}},
        "required": ["label", "use_case"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "assignments": {"type": "array", "items": assignment},
            "new_use_cases": {"type": "array", "items": new},
        },
        "required": ["assignments", "new_use_cases"],
        "additionalProperties": False,
    }


# --- what the model sees ---------------------------------------------------------
async def label_stats(session) -> dict[str, dict[str, Any]]:
    """Every distinct label, keyed by label_key, with what's known about it.

    Whose task it was comes from a join, not from a second read. This used to
    load ``conversation_id -> user_id`` for every conversation in the tenant
    into a dict — 629,395 rows at 25,000 people over 30 days, about 150 MB —
    purely to look up the far smaller set that has actually been analysed, and
    it did so in the worst possible place: the catalogue runs straight after
    scoring in the same process, so that dict landed inside the analysis run's
    own memory peak (issue #94).

    The join is **outer** on purpose. Nothing requires an analysis row's
    conversation to still exist — clearing demo data leaves analyses behind,
    which is what :func:`prune` is for — and such a row still counts towards
    its label's ``tasks``. An inner join would drop it and quietly lower the
    count, which is a changed answer, not a saving.

    Streamed for the same reason the join exists: the analysed set is small
    today only because scoring is capped per run, and issue #94 is about that
    cap not holding forever.
    """
    stmt = (
        select(
            ConversationAnalysis.use_case, ConversationAnalysis.task_type,
            ConversationAnalysis.business_function, ConversationAnalysis.summary,
            Conversation.user_id,
        )
        .outerjoin(Conversation, Conversation.conversation_id == ConversationAnalysis.conversation_id)
        .where(ConversationAnalysis.status == "ok", ConversationAnalysis.use_case.is_not(None))
        .execution_options(yield_per=STREAM_CHUNK)
    )
    groups: dict[str, dict[str, Any]] = {}
    result = await session.stream(stmt)
    async for chunk in result.partitions(STREAM_CHUNK):
        for use_case, task_type, function, summary, user_id in chunk:
            key = label_key(use_case)
            if not key:
                continue
            g = groups.setdefault(key, {
                "label": use_case, "tasks": 0, "people": set(),
                "types": Counter(), "functions": Counter(), "summaries": [],
            })
            g["tasks"] += 1
            if user_id:
                g["people"].add(user_id)
            g["types"][task_type or "other"] += 1
            g["functions"][function or "other"] += 1
            if summary and len(g["summaries"]) < 2 and summary not in g["summaries"]:
                g["summaries"].append(summary[:200])
    return groups


def _label_payload(stats: dict[str, Any]) -> dict[str, Any]:
    return {
        "label": stats["label"],
        "tasks": stats["tasks"],
        "people": len(stats["people"]),
        "task_type": stats["types"].most_common(1)[0][0],
        "business_function": stats["functions"].most_common(1)[0][0],
        "summaries": stats["summaries"],
    }


# --- turning answers into rows ---------------------------------------------------
def apply_full(labels: dict[str, dict[str, Any]], result: dict[str, Any]) -> tuple[list[dict], list[dict]]:
    """Catalogue rows and label rows from a full grouping.

    Never trusts the model: unknown labels are ignored, a label claimed twice
    stays with the first entry, and any label left out gets an entry of its own.
    """
    entries: dict[str, dict[str, Any]] = {}
    mapping: dict[str, str] = {}
    for item in result.get("use_cases") or []:
        name = _clean_name(item.get("name"))
        if not name:
            continue
        uid = slug(name)
        entries.setdefault(uid, {
            "use_case_id": uid, "name": name,
            "description": (item.get("description") or "").strip()[:400] or None,
            "task_type": _pick(item.get("task_type"), TASK_TYPES),
            "business_function": _pick(item.get("business_function"), FUNCTIONS),
            "source": "model",
        })
        for raw in item.get("labels") or []:
            key = label_key(raw)
            if key in labels and key not in mapping:
                mapping[key] = uid
    _fill_missing(labels, mapping, entries, "model")
    return list(entries.values()), _label_rows(labels, mapping)


def apply_place(
    labels: dict[str, dict[str, Any]], existing: dict[str, dict[str, Any]], result: dict[str, Any]
) -> tuple[list[dict], list[dict]]:
    """New catalogue rows and label rows from placing new labels."""
    by_name = {label_key(e["name"]): uid for uid, e in existing.items()}
    entries: dict[str, dict[str, Any]] = {}
    for item in result.get("new_use_cases") or []:
        name = _clean_name(item.get("name"))
        if not name:
            continue
        uid = slug(name)
        if uid in existing:
            by_name.setdefault(label_key(name), uid)
            continue
        entries.setdefault(uid, {
            "use_case_id": uid, "name": name,
            "description": (item.get("description") or "").strip()[:400] or None,
            "task_type": _pick(item.get("task_type"), TASK_TYPES),
            "business_function": _pick(item.get("business_function"), FUNCTIONS),
            "source": "model",
        })
        by_name[label_key(name)] = uid
    mapping: dict[str, str] = {}
    for a in result.get("assignments") or []:
        key = label_key(a.get("label"))
        target = by_name.get(label_key(a.get("use_case")))
        if key in labels and key not in mapping and target:
            mapping[key] = target
    merged = {**existing, **entries}
    _fill_missing(labels, mapping, merged, "model")
    new_entries = [e for uid, e in merged.items() if uid not in existing]
    return new_entries, _label_rows(labels, mapping)


def _fill_missing(
    labels: dict[str, dict[str, Any]], mapping: dict[str, str], entries: dict[str, dict], source: str = "fallback"
) -> None:
    """Give every unplaced label an entry of its own. ``source`` is "model" when
    the model saw the label and left it on its own, "fallback" when there was
    no model to ask — only those are regrouped once one is available."""
    for key, stats in labels.items():
        if key in mapping:
            continue
        name = _clean_name(stats["label"])
        uid = slug(name)
        entries.setdefault(uid, {
            "use_case_id": uid, "name": name, "description": None,
            "task_type": stats["types"].most_common(1)[0][0] if stats.get("types") else "other",
            "business_function": stats["functions"].most_common(1)[0][0] if stats.get("functions") else "other",
            "source": source,
        })
        mapping[key] = uid


def _label_rows(labels: dict[str, dict[str, Any]], mapping: dict[str, str]) -> list[dict]:
    return [
        {"label_key": key, "label": labels[key]["label"], "use_case_id": uid}
        for key, uid in mapping.items()
    ]


# --- the job ----------------------------------------------------------------------
_lock = asyncio.Lock()


def is_running() -> bool:
    return _lock.locked()


async def _write(session, entries: list[dict], label_rows: list[dict], *, replace: bool) -> None:
    if replace:
        await session.execute(delete(UseCaseLabel))
        await session.execute(delete(UseCase))
        await session.flush()
    known = set((await session.execute(select(UseCase.use_case_id))).scalars())
    for e in entries:
        if e["use_case_id"] not in known:
            session.add(UseCase(**e))
            known.add(e["use_case_id"])
    mapped = {
        r.label_key: r for r in (await session.execute(select(UseCaseLabel))).scalars()
    }
    for row in label_rows:
        if row["label_key"] in mapped:
            mapped[row["label_key"]].use_case_id = row["use_case_id"]
            mapped[row["label_key"]].label = row["label"]
        else:
            session.add(UseCaseLabel(**row))
    # Entries nothing points at any more are dropped.
    used = set(
        (await session.execute(select(UseCaseLabel.use_case_id).distinct())).scalars()
    ) | {r["use_case_id"] for r in label_rows}
    await session.flush()
    await session.execute(delete(UseCase).where(UseCase.use_case_id.not_in(used or {""})))


async def run_catalogue(
    session_factory: SessionFactory,
    *,
    provider: Provider | None = None,
    rebuild: bool = False,
    job_name: str = "catalogue",
) -> dict[str, Any]:
    """Place new labels in the catalogue, or rebuild it from scratch."""
    if _lock.locked():
        raise RuntimeError("The catalogue is already being updated.")
    async with _lock:
        async with session_factory() as session:
            cfg = await session.get(AppConfig, 1)
            if provider is None and cfg is not None and cfg.aoai_endpoint and cfg.aoai_key_encrypted:
                provider = build_provider(cfg)
            job = JobRun(job_name=job_name, status="running")
            session.add(job)
            await session.commit()
            job_id = job.id
        stats: dict[str, Any] = {}
        try:
            async with session_factory() as session:
                labels = await label_stats(session)
                existing_rows = (await session.execute(select(UseCase))).scalars().all()
                existing = {
                    u.use_case_id: {"use_case_id": u.use_case_id, "name": u.name, "description": u.description}
                    for u in existing_rows
                }
                mapped = set((await session.execute(select(UseCaseLabel.label_key))).scalars())
                # Fallback entries are placeholders: once a model is available,
                # their labels are placed properly.
                fallback = {u.use_case_id for u in existing_rows if u.source == "fallback"}
                if provider is not None and fallback and not rebuild:
                    stale = set(
                        (await session.execute(
                            select(UseCaseLabel.label_key).where(UseCaseLabel.use_case_id.in_(fallback))
                        )).scalars()
                    )
                    mapped -= stale
                    existing = {k: v for k, v in existing.items() if k not in fallback}
                full = rebuild or not existing
                todo = labels if full else {k: v for k, v in labels.items() if k not in mapped}
                stats = {"labels": len(labels), "new_labels": len(todo), "mode": "rebuild" if full else "place", "version": CATALOGUE_VERSION}

                if not todo:
                    entries, rows = [], []
                elif provider is None:
                    mapping: dict[str, str] = {}
                    fill: dict[str, dict] = {}
                    _fill_missing(todo, mapping, fill)
                    entries, rows = list(fill.values()), _label_rows(todo, mapping)
                    stats["mode"] = "fallback"
                elif full:
                    keys = list(todo)
                    first = {k: todo[k] for k in keys[:FULL_BATCH]}
                    result = await provider.complete_json(
                        system=FULL_PROMPT,
                        user=json.dumps({"labels": [_label_payload(v) for v in first.values()]}, ensure_ascii=False),
                        schema=full_schema(),
                        schema_name="use_case_catalogue",
                    )
                    entries, rows = apply_full(first, result)
                    existing = {e["use_case_id"]: e for e in entries}
                    for i in range(FULL_BATCH, len(keys), PLACE_BATCH):
                        batch = {k: todo[k] for k in keys[i:i + PLACE_BATCH]}
                        more_e, more_r = await _place(provider, batch, existing)
                        entries += more_e
                        rows += more_r
                        existing.update({e["use_case_id"]: e for e in more_e})
                else:
                    keys = list(todo)
                    entries, rows = [], []
                    for i in range(0, len(keys), PLACE_BATCH):
                        batch = {k: todo[k] for k in keys[i:i + PLACE_BATCH]}
                        more_e, more_r = await _place(provider, batch, existing)
                        entries += more_e
                        rows += more_r
                        existing.update({e["use_case_id"]: e for e in more_e})

                if todo:
                    await _write(session, entries, rows, replace=full and provider is not None)
                stats["use_cases"] = await session.scalar(
                    select(func.count()).select_from(UseCase)
                ) or 0
                job = await session.get(JobRun, job_id)
                job.status = "success"
                job.finished_at = datetime.now(timezone.utc)
                job.stats = stats
                await session.commit()
            logger.info("Catalogue '%s': %s", job_name, stats)
            return stats
        except Exception as exc:
            # The label, not a traceback: a model call's exception carries the
            # service's whole reply, which quotes what was sent to it, and a
            # database error's representation carries the statement's bound
            # parameters. The traceback is given up deliberately, and the cost
            # is ours — a bug in this handler is harder to place from the log
            # alone.
            safe = safe_error(exc)
            logger.error("Catalogue '%s' failed: %s", job_name, safe)
            async with session_factory() as session:
                job = await session.get(JobRun, job_id)
                job.status = "failed"
                job.finished_at = datetime.now(timezone.utc)
                # The label, never the message: a model call's exception carries
                # the service's whole reply, and this is stored on the run and
                # read back in Run history
                # (``docs/specs/prompts-only-retention.md``).
                job.stats = {**stats, "error": safe}
                await session.commit()
            raise


async def _place(provider: Provider, batch: dict[str, dict], existing: dict[str, dict]) -> tuple[list[dict], list[dict]]:
    payload = {
        "existing_use_cases": [
            {"name": e["name"], "description": e.get("description") or ""} for e in existing.values()
        ],
        "new_labels": [_label_payload(v) for v in batch.values()],
    }
    result = await provider.complete_json(
        system=PLACE_PROMPT,
        user=json.dumps(payload, ensure_ascii=False),
        schema=place_schema(),
        schema_name="use_case_placement",
    )
    return apply_place(batch, existing, result)


async def catalogue_quietly(session_factory: SessionFactory, *, job_name: str) -> dict[str, Any] | None:
    try:
        return await run_catalogue(session_factory, job_name=job_name)
    except Exception as exc:  # noqa: BLE001 - never undo what came before
        logger.error("Catalogue update failed: %s", safe_error(exc))
        return None


async def prune(session) -> None:
    """Drop labels no analysis carries any more, entries left with no labels,
    and opportunities whose entry has gone — e.g. after demo data is cleared."""
    live = {
        label_key(l) for l in (await session.execute(
            select(ConversationAnalysis.use_case).where(ConversationAnalysis.use_case.is_not(None)).distinct()
        )).scalars()
    }
    for row in (await session.execute(select(UseCaseLabel))).scalars().all():
        if row.label_key not in live:
            await session.delete(row)
    await session.flush()
    used = set((await session.execute(select(UseCaseLabel.use_case_id).distinct())).scalars())
    await session.execute(delete(UseCase).where(UseCase.use_case_id.not_in(used or {""})))
    await session.execute(delete(Opportunity).where(Opportunity.use_case_id.not_in(used or {""})))


async def label_map(session) -> dict[str, str]:
    """label_key -> use_case_id, for turning a task's label into its entry."""
    return dict((await session.execute(select(UseCaseLabel.label_key, UseCaseLabel.use_case_id))).all())
