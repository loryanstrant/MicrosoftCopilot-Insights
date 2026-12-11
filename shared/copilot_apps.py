"""Which Copilot app a conversation or audit record came from, and which agent.

Phase 3 widens collection from Cowork to every Microsoft Copilot app. These
are the pure lookups that widening needs, kept apart from the collectors so they
can be tested without Graph.

Every ``appClass`` value here was seen live (docs/research/agents-research.md,
17 November 2026). Microsoft publishes no full list, so an unknown class is
**kept** under its own name rather than dropped: losing a new app's
conversations silently is worse than showing an unfamiliar label.
"""
from __future__ import annotations

from typing import Any

_PREFIX = "IPM.SkypeTeams.Message.Copilot."

#: appClass suffix → the app name shown in the product.
APP_NAMES: dict[str, str] = {
    "BizChat": "Copilot Chat",
    "WebChat": "Copilot Chat (web)",
    "CoworkChat": "Cowork",
    "TaskChat": "Copilot tasks",
    "Word": "Word",
    "Excel": "Excel",
    "PowerPoint": "PowerPoint",
    "Outlook": "Outlook",
    "Teams": "Teams",
    "Loop": "Loop",
    "OneNote": "OneNote",
    "Forms": "Forms",
}

# Safe aggregate labels: unknown source strings are retained privately, not
# echoed as labels (they can contain addresses or URLs).
SAFE_USAGE_APP_NAMES = {
    **APP_NAMES,
    "Planner": "Planner",
    "VivaEngage": "Viva Engage",
    "OfficeCopilotSearchAnswer": "Copilot Search",
    "M365App": "M365 Copilot App",
    "CopilotCode": "Copilot Code",
    "codechat": "Copilot Code",
    "OfficeCopilotNotebook": "Copilot Workspaces",
    "Whiteboard": "Whiteboard",
    "Stream": "Stream",
    "SharePoint": "SharePoint",
    "Edge": "Edge",
}

#: The Cowork app class. A conversation in it is a Cowork task.
COWORK_SUFFIX = "CoworkChat"

# The Usage and Where it's used reports omit these automated app classes.
# Collection still stores them for the other reports that may need them.
REPORT_EXCLUDED_APP_SUFFIXES = ("m365admincenter", "predictivechat", "proactivechat")


# Reporting aliases are applied before SQL grouping, not by adding bucket totals.
# Raw source evidence and persisted revision labels remain unchanged.
REPORT_APP_ALIASES = {
    "office": "Microsoft 365 Copilot app",
    "m365app": "Microsoft 365 Copilot app",
    "m365 copilot app": "Microsoft 365 Copilot app",
    "microsoft 365 copilot": "Microsoft 365 Copilot app",
    "microsoft 365 copilot app": "Microsoft 365 Copilot app",
    "outlooksidepane": "Outlook",
    "outlook side pane": "Outlook",
    "outlook": "Outlook",
}


def report_app_name(value: str) -> str:
    """Normalise only explicit app aliases; never guess from an unknown value."""
    return REPORT_APP_ALIASES.get(value.strip().lower(), value)


def report_app_sql(column):
    """The same aliases before grouping/filtering, including old active facts."""
    from sqlalchemy import case, func

    key = func.lower(func.trim(column))
    return case(*[(key == alias, label) for alias, label in REPORT_APP_ALIASES.items()], else_=column)


def usage_app_label(value: str) -> str:
    """Report aliases plus the existing display-only Code/Workspaces names."""
    return {
        "codechat": "Copilot Code", "copilotcode": "Copilot Code",
        "officecopilotnotebook": "Copilot Workspaces", "copilot notebooks": "Copilot Workspaces",
    }.get(value.casefold(), report_app_name(value))


#: The full ``appClass`` value Graph stamps on a Cowork interaction.
COWORK_APP_CLASS = _PREFIX + COWORK_SUFFIX

#: Graph's own ``conversationType`` for Cowork. Measured values (17 November
#: 2026, docs/research/agents-research.md): ``bizchat``, ``webchat``,
#: ``coworkchat``, ``taskchat``, ``appchat``.
COWORK_CONVERSATION_TYPE = "coworkchat"

#: ``conversationType`` → the **surface** a person used Copilot from, in words
#: somebody who does not work on this would recognise.
#:
#: Related to :data:`APP_NAMES` but not the same question, which is why both
#: exist: ``appClass`` says which Copilot answered, ``conversationType`` says
#: where the person was when they asked. ``appchat`` is every in-app Copilot at
#: once — the Word, Excel and Outlook panes all report it — so it cannot be
#: mapped to one app's name, and the two together are what the Where it's used
#: page shows.
CONVERSATION_TYPE_NAMES: dict[str, str] = {
    "bizchat": "Copilot Chat at work",
    "webchat": "Copilot Chat on the web",
    "coworkchat": "Cowork",
    "taskchat": "Copilot tasks",
    "appchat": "Inside an Office app",
}

#: What to call a surface Graph did not stamp. Said in full on the page, so the
#: label itself can be short.
NO_SURFACE = "Not recorded"

#: The surfaces we have words for. Anything else is one Microsoft has added
#: since the table above was last measured.
_KNOWN_SURFACES = frozenset(CONVERSATION_TYPE_NAMES.values()) | {NO_SURFACE}


def conversation_type_name(value: str | None) -> str:
    """What to call the surface a conversation happened on.

    An unmeasured value keeps its own name, for the same reason
    :func:`app_name` does: a surface Microsoft adds should show up under an
    unfamiliar label rather than silently join "Unknown".
    """
    kind = conversation_type(value)
    if not kind:
        return NO_SURFACE
    return CONVERSATION_TYPE_NAMES.get(kind, kind)


def pretty_surface(label: str) -> str:
    """Tidy an unmeasured surface for reading: ``copilotstudio`` → ``Copilotstudio``.

    A measured surface already has a sentence written for it and is returned
    untouched. An unmeasured one is Microsoft's own internal token, and a table
    of properly worded surfaces with a bare lower-case token sitting among them
    reads like a bug rather than like news. Capitalising it is the whole change:
    the token is not reinterpreted, not mapped onto a guess, and not merged with
    anything — the page's own note says a new surface appears under its own name.

    It lives beside the names table rather than in :mod:`api.surfaces`, where it
    started, because the Conversations page needs it too and :mod:`api.surfaces`
    imports from :mod:`api.metrics`: reaching back the other way would be a cycle.
    """
    if label in _KNOWN_SURFACES:
        return label
    return label[:1].upper() + label[1:] if label else NO_SURFACE


def surface_name(value: str | None) -> str:
    """Graph's raw ``conversationType`` → the surface, ready to read.

    The two halves in one call, for a row that is labelled in Python rather than
    in SQL. :data:`api.surfaces.SURFACE_LABEL` is the SQL half of the same
    answer and has to stay SQL, because the Where it's used page counts distinct
    people per surface and folding the labels together afterwards would count
    somebody twice. One conversation at a time has no such problem.
    """
    return pretty_surface(conversation_type_name(value))


def app_suffix(app_class: str | None) -> str | None:
    """``IPM.SkypeTeams.Message.Copilot.Word`` → ``Word``; anything else unchanged."""
    if not app_class:
        return None
    value = app_class.strip()
    return value[len(_PREFIX):] if value.startswith(_PREFIX) else value


def app_class(suffix: str) -> str:
    """``Word`` → ``IPM.SkypeTeams.Message.Copilot.Word``; the inverse of
    :func:`app_suffix`.

    Exists so nothing outside this module has to know the prefix. A caller that
    builds the string itself — the demo seed did — has the prefix written down
    in a second place, and the day Microsoft changes it one of them is wrong.
    """
    return _PREFIX + suffix


def app_name(app_class: str | None) -> str:
    """The product's name for an app class. Unknown classes keep their own name."""
    suffix = app_suffix(app_class)
    if not suffix:
        return "Unknown"
    return APP_NAMES.get(suffix, suffix)


def is_cowork_class(app_class: str | None) -> bool:
    return app_suffix(app_class) == COWORK_SUFFIX


def conversation_type(value: str | None) -> str | None:
    """Graph's ``conversationType``, folded to lower case, or ``None``.

    Kept as Graph writes it rather than mapped to an app name: the two are
    related but not the same (``appchat`` covers every in-app Copilot), and the
    app name already comes from ``appClass``.
    """
    if not value:
        return None
    text = str(value).strip().lower()
    return text or None


def is_cowork(*, app_class: str | None = None, conv_type: str | None = None) -> bool:
    """True when either signal says this conversation is a Cowork task.

    Either alone is enough. ``appClass`` is what the collector has always read,
    and ``conversationType`` is the field Graph also sets; a record carrying
    only one of them is still a Cowork task.
    """
    if is_cowork_class(app_class):
        return True
    return conversation_type(conv_type) == COWORK_CONVERSATION_TYPE


# --- Agents, from Purview CopilotInteraction audit records -----------------


def agent_fields(record: dict[str, Any]) -> dict[str, str | None]:
    """The agent fields of a Graph ``auditLogRecord``, wherever Purview put them.

    Live records carry ``AgentName`` and ``AppIdentity`` on ``auditData`` and
    ``AppHost`` inside ``CopilotEventData``; the documentation also describes
    ``AgentId`` and ``AgentVersion``, which the live tenant didn't populate. Each
    is read from either level, so a schema shuffle doesn't lose it.
    """
    audit = record.get("auditData") or {}
    ced = audit.get("CopilotEventData") or {}

    def pick(key: str) -> str | None:
        value = audit.get(key) or ced.get(key)
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    return {
        "agent_id": pick("AgentId"),
        "agent_name": pick("AgentName"),
        "agent_version": pick("AgentVersion"),
        "app_identity": pick("AppIdentity"),
        "app_host": pick("AppHost"),
    }


def agent_category(app_identity: str | None, agent_id: str | None = None) -> str:
    """A coarse category for the version 2 Agents page.

    From ``AgentId``'s prefix when present (``CopilotStudio.Declarative.<id>``),
    otherwise from ``AppIdentity`` (``workload.appGroup.appName``).
    """
    if agent_id and agent_id.count(".") >= 2:
        workload, kind = agent_id.split(".")[:2]
        if workload == "CopilotStudio":
            return f"Copilot Studio ({kind.lower()})"
        return f"{workload} ({kind.lower()})"
    if not app_identity:
        return "Unknown"
    parts = app_identity.split(".")
    if parts[0] == "Copilot" and len(parts) > 1:
        if parts[1] == "Studio":
            return "Copilot Studio"
        if parts[1] in {"M365Copilot", "MicrosoftCopilot"}:
            return "Microsoft Copilot"
    if parts[0] == "ConnectedAIApp":
        return "Connected AI app"
    return parts[0]
