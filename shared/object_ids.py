"""Microsoft Entra object IDs: the only thing the access-group settings accept.

A group's display name is not accepted anywhere. Names are neither unique nor
stable in Entra, and ``checkMemberGroups`` — the call that decides who gets in —
takes object IDs only, so a saved name could look right on screen and still
admit nobody (GitHub issue 2).
"""
from __future__ import annotations

import re

_OBJECT_ID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)

#: What an administrator is told when something else is entered.
OBJECT_ID_NEEDED = (
    "Enter the group's object ID, not its name. It looks like "
    "1a2b3c4d-1111-2222-3333-444455556666."
)


def object_id(value: str | None) -> str | None:
    """``value`` as a trimmed, lower-case object ID, or ``None`` if it isn't one.

    Lower case because Graph answers in lower case and the membership check
    compares strings: an ID pasted in capitals is the same group.

    ``None`` covers blank and not-an-ID alike, and the two must never be treated
    alike when deciding access: a blank report-access group lets anyone sign in.
    Test for blank first.
    """
    text = (value or "").strip()
    return text.lower() if _OBJECT_ID.fullmatch(text) else None
