"""Pure extraction and attribution rules for observed prompts.

IDs are opaque. No clock, content similarity, URL or current UPN lookup can
establish identity. Directory/population proof is supplied by reconciliation.

A reference to an interaction that is **not** a user prompt is still recorded —
as :data:`~shared.prompt_only.NOT_PROMPT`, carrying an opaque id and a flag and
never any wording — because two sources disagreeing about whether the same
interaction was a prompt is what quarantines an identity. Nothing here is a
stored reply (``docs/specs/prompts-only-retention.md``).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from shared.copilot_apps import APP_NAMES, SAFE_USAGE_APP_NAMES, REPORT_EXCLUDED_APP_SUFFIXES, app_name, app_suffix, is_cowork
from shared.prompt_only import NON_PROMPT_INTERACTIONS, NOT_PROMPT, PROMPT_INTERACTION
from shared.researcher import is_researcher_identity

# 3 — prompts-only retention. The stored candidate vocabulary changed: what was
# recorded as "response" is now NOT_PROMPT, and a non-prompt's body is no longer
# read. Leaving earlier revisions readable by the current rules would silently
# un-quarantine every identity whose conflict was recorded under the old word,
# so revisions built before this version are unsupported and must be rebuilt —
# which the reconciler already refuses to promote or roll back to.
RULE_VERSION = 3


def opaque(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def identity_key(*parts: str) -> str:
    # JSON framing prevents delimiter collisions without rewriting opaque IDs.
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def utc_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    # Source dates without an offset are not proven UTC instants.
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else None


def history_app(value: str | None) -> str | None:
    suffix = app_suffix(value)
    if not suffix:
        return None
    if suffix.lower() in {"bizchat", "webchat", "privatechat"}:
        return "Copilot Chat"
    known = {k.lower(): v for k, v in SAFE_USAGE_APP_NAMES.items()}
    known.update({"vivaengage": "Viva Engage", "officecopilotsearchanswer": "Copilot Search"})
    return known.get(suffix.lower(), "Unrecognised History app")


def host_app(value: Any) -> str | None:
    host = opaque(value)
    if not host:
        return None
    names = {k.lower(): v for k, v in SAFE_USAGE_APP_NAMES.items()}
    names.update({
        "copilot": "Copilot Chat", "bizchat": "Copilot Chat", "webchat": "Copilot Chat",
        "m365chat": "Copilot Chat", "microsoft365copilot": "Copilot Chat", "cowork": "Cowork",
        "outlooksidepane": "Outlook side pane", "outlook side pane": "Outlook side pane",
        "office": "Office", "vivaengage": "Viva Engage", "planner": "Planner",
    })
    return names.get(host.casefold())


def audit_product_scope(audit: dict, event: dict) -> tuple[bool, str | None]:
    application = opaque(audit.get("AppIdentity") or event.get("AppIdentity"))
    agent = opaque(audit.get("AgentId") or event.get("AgentId"))
    if agent and agent.casefold().startswith("copilotstudio."):
        return False, "outside_product_scope"
    if not application:
        return False, "application_identity_missing"
    family = application.casefold()
    allowed = any(family == prefix or family.startswith(prefix + ".")
                  for prefix in ("copilot.m365copilot", "copilot.microsoftcopilot"))
    if not (allowed or is_researcher_identity(application)):
        return False, "outside_product_scope"
    workload = audit.get("Workload")
    if workload != "Copilot":
        return False, "workload_not_confirmed"
    return True, None


def extract(source: str, payload: dict, *, tenant_id: str, account_id: str | None) -> list[dict]:
    """Retain every message reference and a reason, never convert an event to a prompt."""
    if source == "history":
        raw = payload
        thread, message = opaque(raw.get("sessionId")), opaque(raw.get("id"))
        itype = raw.get("interactionType")
        kind = ("prompt" if itype == PROMPT_INTERACTION
                else NOT_PROMPT if itype in NON_PROMPT_INTERACTIONS else "unknown")
        # Only a prompt's body is read. Collection no longer retains any other
        # envelope, but a legacy stored one can still be here until the cleanup
        # has run, and it must be recognised without its wording being touched.
        body = (raw.get("body") or {}) if kind == "prompt" else {}
        content = body.get("content")
        klass = opaque(raw.get("appClass"))
        application = (raw.get("from") or {}).get("application") or {}
        rows = [{
            "thread_id": thread, "message_id": message, "kind": kind,
            "reason": None if kind != "unknown" else "unknown_history_type",
            "report_at": utc_time(raw.get("createdDateTime")),
            "app_label": history_app(klass), "host": None,
            "product_scope": bool(klass and klass.startswith("IPM.SkypeTeams.Message.Copilot.")),
            "content_available": isinstance(content, str) and bool(content.strip()),
            "metadata_": {"app_class": klass, "conversation_type": raw.get("conversationType"),
                          "prompt_origin": "system" if application.get("id") or application.get("displayName") else "typed",
                          "locale": raw.get("locale"),
                          "is_cowork": is_cowork(app_class=klass, conv_type=raw.get("conversationType")),
                          "usage_scope_verified": True,
                          "usage_eligible": bool(klass) and (app_suffix(klass) or "").lower() not in REPORT_EXCLUDED_APP_SUFFIXES},
        }]
    elif source == "audit":
        audit = payload.get("auditData") or {}
        event = audit.get("CopilotEventData") or {}
        product, product_reason = audit_product_scope(audit, event)
        event_type = audit.get("Operation") or payload.get("operation")
        if event_type != "CopilotInteraction":
            product, product_reason = False, "event_type_not_confirmed"
        thread = opaque(event.get("ThreadId"))
        stamp = utc_time(audit.get("CreationTime") or payload.get("createdDateTime"))
        messages = event.get("Messages")
        event_only = not isinstance(messages, list) or not messages
        if event_only:
            messages = [{}]
        rows = []
        for item in messages:
            item = item if isinstance(item, dict) else {}
            flag = item.get("isPrompt")
            kind = ("event" if event_only else "prompt" if flag is True
                    else NOT_PROMPT if flag is False else "unknown")
            flag_reason = "prompt_flag_not_boolean" if type(flag) is not bool else None
            if flag is True and item.get("isResponse") is True:
                flag_reason = "contradictory_prompt_flags"
            if opaque(item.get("ThreadId")) and item["ThreadId"] != thread:
                flag_reason = "thread_conflict"
            rows.append({
                "thread_id": thread, "message_id": opaque(item.get("Id")), "kind": kind,
                "reason": product_reason or flag_reason,
                "report_at": stamp, "app_label": None,
                "host": opaque(event.get("AppHost") or audit.get("AppHost")),
                "product_scope": product, "content_available": False,
                "metadata_": {"app_identity": audit.get("AppIdentity") or event.get("AppIdentity"),
                              "workload": audit.get("Workload"), "usage_eligible": False, "usage_scope_verified": False},
            })
    else:
        raise ValueError("Unknown usage source")
    for ordinal, row in enumerate(rows):
        row.update(ordinal=ordinal, source=source, tenant_id=tenant_id,
                   user_id=account_id, population_scope=(source == "history"))
        reason = row["reason"]
        if row["kind"] == "event":
            reason = "messages_not_recorded"
        if not opaque(tenant_id):
            reason = "tenant_missing"
        elif not account_id:
            reason = "account_unresolved"
        elif row["kind"] == "event":
            pass
        elif not row["thread_id"]:
            reason = "thread_missing"
        elif not row["message_id"]:
            reason = "message_id_missing"
        row["reason"] = reason
        row["identity"] = (identity_key(tenant_id, account_id, row["thread_id"], row["message_id"])
                           if tenant_id and account_id and row["thread_id"] and row["message_id"] else None)
    return rows


def reconcile(candidates: list[dict], *, exclusion_phrases: bool = False) -> dict | None:
    """Project exactly one complete identity. Supporting evidence is never mutated."""
    prompts = [r for r in candidates if r["kind"] == "prompt"]
    if not prompts:
        return None
    first = prompts[0]
    history = [r for r in prompts if r["source"] == "history" and not r["reason"] and r["product_scope"]]
    audit = [r for r in prompts if r["source"] == "audit" and not r["reason"] and r["product_scope"]
             and (r["population_scope"] or history)]
    admitted = history + audit
    # A sound reference saying this same interaction was *not* a prompt
    # quarantines the identity, but malformed flags and non-prompt-only events
    # never provide a prompt's host. Audit evidence still raises this, from its
    # ``isPrompt`` flag alone. History evidence no longer can once the cleanup
    # has run: reply envelopes are not retained, so a History-side contradiction
    # is unobservable rather than absent (``docs/specs/prompts-only-retention.md``).
    conflicts = any((r["kind"] == NOT_PROMPT and r["product_scope"] and not r["reason"])
                    or r["reason"] in {"contradictory_prompt_flags", "thread_conflict"} for r in candidates)
    times = [r["report_at"] for r in history if r["report_at"]]
    basis = "History send time" if times else "Audit event time"
    if not times:
        times = [r["report_at"] for r in audit if r["report_at"]]
    stamp = min(times) if times else None
    labels = {r["app_label"] for r in history if r["app_label"]}
    label = next(iter(labels)) if len(labels) == 1 else "Multiple History apps" if labels else None
    hosts = {resolved_host for r in audit if (resolved_host := host_app(r["host"]))}
    researcher = any(is_researcher_identity((r.get("metadata_") or {}).get("app_identity")) for r in audit)
    excluded_history = any(not (r.get("metadata_") or {}).get("usage_eligible", False) for r in history)
    if researcher and not excluded_history:
        app, status = "Researcher", "App confirmed"
    elif len(hosts) == 1:
        app, status = next(iter(hosts)), "App confirmed"
    elif len(hosts) > 1:
        app, status = label or "App uncertain", "App uncertain"
    else:
        app, status = label or "App not recorded", "App not confirmed" if label else "App not recorded"
    reason = ("conflicting_types" if conflicts else "population_scope_unproven" if not admitted
              else "time_missing" if not stamp else None)
    # History metadata is selected deterministically by immutable source order.
    selected = min(history, key=lambda r: (r["report_at"] is None, r["report_at"] or datetime.max.replace(tzinfo=timezone.utc), r["record_id"])) if history else None
    meta = dict((selected or {}).get("metadata_") or {})
    meta["history_labels"] = sorted(labels)
    meta["audit_hosts"] = sorted(hosts)
    meta["rule_version"] = RULE_VERSION
    return {
        "identity": first["identity"], "tenant_id": first["tenant_id"], "user_id": first["user_id"],
        "thread_id": first["thread_id"], "message_id": first["message_id"],
        "conversation_key": identity_key(first["tenant_id"], first["user_id"], first["thread_id"]),
        "valid": reason is None, "reason": reason,
        "history": bool(history), "audit": bool(audit),
        "content_available": any(r["content_available"] for r in history),
        "report_at": stamp, "time_basis": basis, "app": app, "app_status": status,
        "usage_eligible": (all((r.get("metadata_") or {}).get("usage_eligible", False) for r in history)
                           if history else any((r.get("metadata_") or {}).get("usage_scope_verified", False)
                              and (r.get("metadata_") or {}).get("usage_eligible", False) for r in audit)),
        "metadata_": meta,
    }
