"""Pure, deterministic ingest-time transforms.

Maps Microsoft Graph vocabulary onto this project's vocabulary at ingest time:
a Graph interaction-history **session** becomes a **Conversation** (``conversation_id``) and
each **interaction** inside it becomes a **Message** — a prompt, and only ever a
prompt. What Copilot replied is not stored by this product, and this transform
is the first of the four points that enforce that
(``docs/specs/prompts-only-retention.md``).

Every app is collected, not just Copilot Cowork (phase 3, issue #18). Nothing
here decides which app a conversation belongs to beyond recording what Graph
stamped on it: the app class is kept raw and named by
:mod:`shared.copilot_apps`, so an app Microsoft adds tomorrow is stored rather
than dropped.

Every function here is a pure function of its inputs (no I/O, no clock, no
globals) so the rules can be pinned down with small JSON fixtures in the tests.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from shared.copilot_apps import app_name, conversation_type, is_cowork
from shared.prompt_only import PROMPT_INTERACTION, is_prompt_envelope, retained_envelope
from worker.licensing import KNOWN_COPILOT_SKUS

#: Kept as a local name for readability; the definition lives in
#: :mod:`shared.prompt_only` so every enforcement point shares one.
PROMPT_TYPE = PROMPT_INTERACTION

# A prompt that names an originating application was raised by something other
# than a person typing (a schedule firing, an agent acting). In measured
# records ``from.application`` appeared on replies rather than on prompts
# (docs/research/agents-research.md), so with today's evidence every collected
# prompt is "typed"; the label exists so the rule can be corrected without a
# schema change, and only typed prompts are analysed later.
ORIGIN_TYPED = "typed"
ORIGIN_SYSTEM = "system"

# Fragment (case-insensitive) in a UPN/mail that marks a non-primary account.
_ONMICROSOFT = "onmicrosoft.com"


def parse_datetime(value: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp to a timezone-aware ``datetime``."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


# Attachment markers and tags stripped out of HTML-bodied messages.
_ATTACHMENT_RE = re.compile(r"<attachment[^>]*>.*?</attachment>", re.IGNORECASE | re.DOTALL)
_SELFCLOSE_ATTACHMENT_RE = re.compile(r"<attachment[^>]*/?>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINES_RE = re.compile(r"\n{3,}")


def clean_text(content: str | None, content_type: str | None) -> str | None:
    """Return clean human-readable message text.

    HTML bodies have their ``<attachment>`` blocks and tags stripped and common
    entities unescaped. Line breaks are kept: a prompt's paragraphs are part of
    how it was written. Returns ``None`` for empty results.
    """
    if not content:
        return None
    text = content
    if (content_type or "").lower() == "html":
        text = _ATTACHMENT_RE.sub(" ", text)
        text = _SELFCLOSE_ATTACHMENT_RE.sub(" ", text)
        text = _TAG_RE.sub(" ", text)
        text = (
            text.replace("&nbsp;", " ")
            .replace("&amp;", "&")
            .replace("&lt;", "<")
            .replace("&gt;", ">")
            .replace("&quot;", '"')
            .replace("&#39;", "'")
        )
    lines = [_WS_RE.sub(" ", line).strip() for line in text.split("\n")]
    text = _BLANK_LINES_RE.sub("\n\n", "\n".join(lines)).strip()
    return text or None


def transform_message(raw: dict[str, Any], user_id: str) -> dict[str, Any] | None:
    """Turn a raw Graph interaction into a **Message** row, or ``None`` to drop.

    Every Copilot app is kept. Dropped: anything without a session or id, and
    every interaction that is not a user prompt. Unknown interaction types fail
    closed, so a type Microsoft adds tomorrow is not stored until somebody has
    looked at what it carries.
    """
    conversation_id = raw.get("sessionId")
    message_id = raw.get("id")
    if not (conversation_id and message_id) or not is_prompt_envelope(raw):
        return None

    body = raw.get("body") or {}
    text = clean_text(body.get("content"), body.get("contentType"))
    app = (raw.get("from") or {}).get("application") or {}
    app_class = (raw.get("appClass") or "").strip() or None
    return {
        "conversation_id": conversation_id,
        "message_id": str(message_id),
        "user_id": user_id,
        "kind": "prompt",
        "created_at": parse_datetime(raw.get("createdDateTime")),
        "text": text,
        "text_length": len(text or ""),
        "word_count": len((text or "").split()),
        # Always ``None`` now: the column only ever carried a value on a reply.
        # Written rather than left out, so re-collecting a conversation clears
        # the value a legacy row may still hold.
        "from_app_id": None,
        "attachment_count": len(raw.get("attachments") or []),
        "locale": raw.get("locale"),
        "app_class": app_class,
        "conversation_type": conversation_type(raw.get("conversationType")),
        "prompt_origin": (
            ORIGIN_SYSTEM if app.get("id") or app.get("displayName") else ORIGIN_TYPED
        ),
        "raw_json": retained_envelope(raw),
    }


def _commonest(values: list[str]) -> str | None:
    """The most common value, ties broken alphabetically. ``None`` if empty."""
    if not values:
        return None
    return sorted(set(values), key=lambda v: (-values.count(v), v))[0]


def conversation_app(messages: list[dict[str, Any]]) -> dict[str, Any]:
    """Which app a conversation belongs to, from its messages.

    Graph stamps the app on every interaction, so the messages agree in
    practice; the most common value wins if they ever don't, rather than
    whichever row happened to be read first. An exact tie is broken
    alphabetically, so the same conversation always lands on the same app: the
    answer sets ``is_cowork``, which decides what is analysed and what the pages
    show, and a flag that flipped between collections would move a conversation
    on and off every page for no reason anybody could see.

    The conversation type is then taken from the messages belonging to the app
    that won, not counted across the whole conversation on its own. Counted
    separately the two can contradict each other — the class saying Cowork and
    the type saying an in-app chat — and ``is_cowork`` treats either signal
    alone as enough, so a conversation spanning three apps could be called a
    Cowork task on the strength of a minority of its messages.
    """
    classes = [m["app_class"] for m in messages if m.get("app_class")]
    app_class = _commonest(classes)
    winners = [m for m in messages if not app_class or m.get("app_class") == app_class]
    conv_type = _commonest(
        [m["conversation_type"] for m in winners if m.get("conversation_type")]
    ) or _commonest(
        # Nothing stamped on the app's own messages: fall back to the
        # conversation as a whole rather than discarding what Graph did send.
        [m["conversation_type"] for m in messages if m.get("conversation_type")]
    )
    return {
        "app_class": app_class,
        "app_name": app_name(app_class) if app_class else None,
        "conversation_type": conv_type,
        "is_cowork": is_cowork(app_class=app_class, conv_type=conv_type),
    }


def is_included_entra_user(user: dict[str, Any]) -> bool:
    """Apply the directory-user inclusion filter used at ingest.

    Keep only enabled members with a real mailbox that is not an
    ``onmicrosoft.com`` account.
    """
    if (user.get("userType") or "").lower() != "member":
        return False
    if user.get("accountEnabled") is not True:
        return False
    mail = (user.get("mail") or "").strip()
    if not mail:
        return False
    upn = user.get("userPrincipalName") or ""
    if _ONMICROSOFT in mail.lower() or _ONMICROSOFT in upn.lower():
        return False
    return True


def transform_entra_user(
    user: dict[str, Any], *, has_copilot_license: bool = False
) -> dict[str, Any]:
    """Map a raw Graph user onto the ``entra_users`` column set."""
    ext = user.get("onPremisesExtensionAttributes") or {}
    row: dict[str, Any] = {
        "user_id": user.get("id"),
        "upn": user.get("userPrincipalName"),
        "email": user.get("mail"),
        "display_name": user.get("displayName"),
        "job_title": user.get("jobTitle"),
        "company_name": user.get("companyName"),
        "department": user.get("department"),
        "office_location": user.get("officeLocation"),
        "country": user.get("country"),
        "manager_id": (user.get("manager") or {}).get("id"),
        "account_enabled": user.get("accountEnabled"),
        "user_type": user.get("userType"),
        "has_copilot_license": has_copilot_license,
    }
    for i in range(1, 16):
        row[f"extension_attribute_{i}"] = ext.get(f"extensionAttribute{i}")
    return row


def transform_subscribed_sku(
    sku: dict[str, Any], recorded_date: date
) -> dict[str, Any]:
    """Map a ``subscribedSku`` entry to a ``license_counts`` row.

    ``available`` is derived as ``enabled - allocated`` (never negative).

    The subscription's own id and a readable name are kept, because more than
    one SKU can grant Copilot and a day is therefore several rows: without
    them the rows can be totalled but not told apart. The name prefers the one
    Microsoft publishes for the SKUs we know, falls back to the tenant's part
    number, and finally to the id — never to an empty cell.
    """
    prepaid = sku.get("prepaidUnits") or {}
    enabled = int(prepaid.get("enabled") or 0)
    allocated = int(sku.get("consumedUnits") or 0)
    sku_id = sku.get("skuId")
    return {
        "recorded_date": recorded_date,
        "sku_id": sku_id,
        "sku_name": (
            KNOWN_COPILOT_SKUS.get(sku_id) or sku.get("skuPartNumber") or sku_id
        ),
        "status": sku.get("capabilityStatus"),
        "enabled": enabled,
        "allocated": allocated,
        "available": max(enabled - allocated, 0),
        "suspended": int(prepaid.get("suspended") or 0),
        "warning": int(prepaid.get("warning") or 0),
        "locked_out": int(prepaid.get("lockedOut") or 0),
    }
