"""Factories for Graph interaction-history payloads, shaped like the real thing.

Modelled on the fields ``getAllEnterpriseInteractions`` returns for Microsoft
Copilot (captured from a lab tenant), with synthetic content. Kept in one place
so a change in the real payload is a change here, not in every test.
"""
from __future__ import annotations

from typing import Any

COWORK = "IPM.SkypeTeams.Message.Copilot.CoworkChat"
BIZCHAT = "IPM.SkypeTeams.Message.Copilot.BizChat"
WORD = "IPM.SkypeTeams.Message.Copilot.Word"
COWORK_BOT = "28:6ab48b67-cd74-4ad4-81af-5932984589be"

# Graph's own ``conversationType`` beside each ``appClass``, as measured
# (docs/research/agents-research.md, 17 November 2026). Every in-app Copilot
# shares ``appchat``, which is why the app name comes from ``appClass``.
_CONVERSATION_TYPES = {
    COWORK: "coworkchat",
    BIZCHAT: "bizchat",
    WORD: "appchat",
}


def interaction(
    message_id: str,
    created: str,
    *,
    session: str = "19:task-a@thread.v2",
    kind: str = "userPrompt",
    text: str | None = "Summarise my week.",
    app_class: str = COWORK,
    user_id: str = "user-1",
    attachments: int = 0,
) -> dict[str, Any]:
    is_prompt = kind == "userPrompt"
    return {
        "id": message_id,
        "sessionId": session,
        "requestId": None,
        "appClass": app_class,
        "interactionType": kind,
        "conversationType": _CONVERSATION_TYPES.get(app_class, "appchat"),
        "etag": message_id,
        "createdDateTime": created,
        "locale": "en-us",
        "contexts": [],
        "from": {
            "@odata.type": "#microsoft.graph.chatMessageFromIdentitySet",
            "application": None
            if is_prompt
            else {"id": COWORK_BOT, "displayName": COWORK_BOT},
            "device": None,
            "user": {"id": user_id, "userIdentityType": "aadUser"} if is_prompt else None,
        },
        "body": {"contentType": "text", "content": text or ""},
        "attachments": [
            {"attachmentId": None, "contentType": "reference", "name": "unknown-file-name"}
            for _ in range(attachments)
        ],
        "links": [],
        "mentions": [],
    }


def prompt(message_id: str, created: str, text: str = "Summarise my week.", **kw):
    return interaction(message_id, created, kind="userPrompt", text=text, **kw)


def response(message_id: str, created: str, text: str | None = None, **kw):
    return interaction(message_id, created, kind="aiResponse", text=text, **kw)
