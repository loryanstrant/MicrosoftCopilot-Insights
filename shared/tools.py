"""Normalising what the audit log says a Cowork task used.

The audit log lists tools by their raw internal names — ``Bash``,
``mcp__outlook__SendEmailWithAttachments``, ``mcp__90b8…__microsoft_docs_search``
— and the same model under several spellings ("GPT-6.1 Sol", "gpt-6.1-sol").
Shown raw, a tools report is unreadable and double-counts. Everything here is a
pure function so the mapping is pinned down by tests.

Groups answer "what kind of work was this": Mail, Teams, Code & files,
Sub-agents… Internal plumbing (task lists, tool search) is kept but marked
hidden: it is counted, never charted.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# Built-in tools, by lowercased name.
_BUILTIN: dict[str, tuple[str, str, bool]] = {
    # name: (group, label, hidden)
    "taskcreate": ("Planning", "Create plan item", True),
    "taskupdate": ("Planning", "Update plan item", True),
    "tasklist": ("Planning", "List plan items", True),
    "taskget": ("Planning", "Read plan item", True),
    "tool_search_tool": ("Planning", "Find a tool", True),
    "builtin": ("Planning", "Built-in", True),
    "list_agents": ("Sub-agents", "List sub-agents", True),
    "read_bash": ("Code & files", "Read shell output", True),
    "bash": ("Code & files", "Run shell command", False),
    "runscript": ("Code & files", "Run script", False),
    "read": ("Code & files", "Read file", False),
    "write": ("Code & files", "Write file", False),
    "edit": ("Code & files", "Edit file", False),
    "apply_patch": ("Code & files", "Apply patch", False),
    "glob": ("Code & files", "Find files", False),
    "grep": ("Code & files", "Search in files", False),
    "notebookedit": ("Code & files", "Edit notebook", False),
    "write_agent": ("Sub-agents", "Brief a sub-agent", False),
    "read_agent": ("Sub-agents", "Read a sub-agent's result", False),
    "agent": ("Sub-agents", "Run a sub-agent", False),
    "skill": ("Skills", "Load a skill", False),
    "renderartifact": ("Artifacts", "Render artifact", False),
    "websearch": ("Web", "Search the web", False),
    "webfetch": ("Web", "Fetch a web page", False),
}

# First-party MCP servers, by server name.
_SERVERS: dict[str, str] = {
    "outlook": "Mail",
    "outlook_calendar": "Calendar",
    "m365_teams": "Teams",
    "sharepoint_onedrive": "SharePoint & OneDrive",
    "me_profile": "People",
    "m365_search": "Microsoft 365 search",
    "graph": "Microsoft Graph",
    "powerplatform": "Power Platform",
    "memory": "Memory",
    "scheduled_prompt": "Scheduling",
    "word": "Word",
    "excel": "Excel",
    "powerpoint": "PowerPoint",
    "planner": "Planner",
    "web": "Web",
}

# Actions on the host server that belong to a more specific group than "Host".
_HOST_ACTIONS: dict[str, str] = {
    "createartifact": "Artifacts",
    "editartifact": "Artifacts",
    "getartifactmodel": "Artifacts",
    "renderartifact": "Artifacts",
    "imagegenerate": "Images",
    "setupscheduledprompt": "Scheduling",
    "getscheduledprompts": "Scheduling",
    "updatescheduledprompt": "Scheduling",
    "deletescheduledprompt": "Scheduling",
}

CUSTOM_PLUGINS = "Custom plugins"
OTHER = "Other"

_GUID = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


@dataclass(frozen=True)
class Tool:
    key: str  # stable identity: case- and separator-insensitive
    group: str
    label: str
    hidden: bool = False
    plugin_id: str | None = None


def humanise(action: str) -> str:
    """``ListMessages`` / ``list_messages`` / ``Microsoft Docs Search`` → "List messages"."""
    words = _CAMEL.sub(" ", action).replace("_", " ").replace("-", " ").split()
    if not words:
        return action
    text = " ".join(w.lower() if not w.isupper() or len(w) == 1 else w for w in words)
    return text[0].upper() + text[1:]


def _key(*parts: str) -> str:
    return "/".join(re.sub(r"[^a-z0-9]", "", p.lower()) for p in parts)


def classify_tool(raw: str) -> Tool:
    """Map one raw tool name from ``AISystemPlugin`` to a :class:`Tool`."""
    name = (raw or "").strip()
    if name.startswith("mcp__"):
        _, _, rest = name.partition("mcp__")
        server, _, action = rest.partition("__")
        action = action or server
        if _GUID.match(server):
            # A plugin the person installed. Its display name is not available
            # without Agent 365 licensing, so it is grouped by id and the action
            # is humanised; variants like "Microsoft Docs Search" and
            # "microsoft_docs_search" collapse to one key.
            return Tool(
                key=_key("plugin", server, action),
                group=CUSTOM_PLUGINS,
                label=humanise(action),
                plugin_id=server.lower(),
            )
        if server == "host":
            group = _HOST_ACTIONS.get(action.lower(), "Cowork host")
            return Tool(key=_key(server, action), group=group, label=humanise(action))
        group = _SERVERS.get(server.lower())
        if group:
            return Tool(key=_key(server, action), group=group, label=humanise(action))
        return Tool(key=_key(server, action), group=OTHER, label=f"{humanise(server)}: {humanise(action)}")

    builtin = _BUILTIN.get(name.lower())
    if builtin:
        group, label, hidden = builtin
        return Tool(key=_key(name), group=group, label=label, hidden=hidden)
    return Tool(key=_key(name), group=OTHER, label=humanise(name) if name else "Unknown")


def model_key(name: str | None) -> str | None:
    """"GPT-6.1 Sol" and "gpt-6.1-sol" are the same model."""
    if not name or not name.strip():
        return None
    return re.sub(r"[\s_]+", "-", name.strip().lower())


_UPPER_WORDS = {"gpt", "o1", "o3", "o4"}


def model_label(key: str | None) -> str:
    """``gpt-6.1-sol`` → "GPT-6.1 Sol"; ``opus-5.5`` → "Opus 5.5"."""
    if not key:
        # Some audit records carry no model details (often very short runs).
        return "Not recorded"
    parts = key.split("-")
    out: list[str] = []
    for i, p in enumerate(parts):
        if p in _UPPER_WORDS:
            out.append(p.upper())
        elif re.fullmatch(r"[\d.]+", p) and out and out[-1].isupper():
            out[-1] = f"{out[-1]}-{p}"  # keep "GPT-6.1" together
        else:
            out.append(p.capitalize() if not re.fullmatch(r"[\d.]+", p) else p)
    return " ".join(out)


# Approval outcomes, by the audit log's AccessedResources.Type.
APPROVAL_TYPES = {
    "approvalrequested": "requested",
    "approvalgrantedonce": "granted_once",
    "approvalgrantedalways": "granted_always",
    "approvalgrantedbypriorgrant": "reused_grant",
    "approvalpreempted": "preempted",
    "approvaldenied": "denied",
    "approvalrejected": "denied",
}


def approval_outcome(resource_type: str | None) -> str | None:
    return APPROVAL_TYPES.get((resource_type or "").lower())


def approval_action(name: str | None) -> str:
    """One spelling per approved action.

    The audit log names the same action both ``scheduled_prompt/SetupScheduledPrompt``
    and ``scheduled_prompt/mcp__scheduled_prompt__SetupScheduledPrompt``.
    """
    server, sep, verb = (name or "unknown").partition("/")
    if verb.startswith("mcp__"):
        verb = verb.rsplit("__", 1)[-1]
    return f"{server}{sep}{verb}" if sep else server


def approval_label(action: str) -> str:
    """``outlook/SendEmailWithAttachments`` → "Mail: Send email with attachments"."""
    server, _, verb = (action or "").partition("/")
    if not verb:
        return humanise(action)
    group = _SERVERS.get(server.lower()) or (
        "Scheduling" if server == "scheduled_prompt" else humanise(server)
    )
    return f"{group}: {humanise(verb)[0].lower() + humanise(verb)[1:]}"


def file_direction(name: str) -> str:
    """Cowork works in a scratch folder: ``output/`` is what it made."""
    lowered = (name or "").lower()
    if lowered.startswith("output/"):
        return "created"
    if lowered.startswith("input/"):
        return "provided"
    return "read"


_EXT_TYPES = {
    "docx": "Word", "doc": "Word", "xlsx": "Excel", "xls": "Excel", "csv": "CSV",
    "pptx": "PowerPoint", "ppt": "PowerPoint", "pdf": "PDF", "md": "Markdown",
    "txt": "Text", "html": "HTML", "htm": "HTML", "json": "JSON", "png": "Image",
    "jpg": "Image", "jpeg": "Image", "gif": "Image", "svg": "Image",
}


def file_type(name: str, mime: str | None = None) -> str:
    ext = name.rsplit(".", 1)[-1].lower() if "." in (name or "") else ""
    if ext in _EXT_TYPES:
        return _EXT_TYPES[ext]
    if mime and "/" in mime:
        return mime.split("/", 1)[1].split(".")[-1].upper()
    return "Other"
