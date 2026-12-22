"""Does this app really hold the five Copilot Credits permissions?

**The app cannot read its own granted roles back.** Listing an application's own
app-role assignments needs ``Application.Read.All``, and this product
deliberately does not ask for it: a reporting tool that can read every app
registration in the tenant is a far larger grant than anything it needs to do
its job. So there is no list to compare against, and a permission check here
cannot be a lookup.

Each of the five is therefore checked the only honest way left — by **making the
cheapest real call that needs it and reading what came back**. One request per
permission, five in all, and never a page or a walk: this answers "are we
allowed to ask", which the first response settles.

Reading a response rather than a grant means the three answers have to be
separated carefully, because getting them the wrong way round tells an
administrator the opposite of the truth:

* **granted** — the call completed. An *empty* answer is still granted: the
  permission is about being allowed to ask, not about there being anything to
  find. A ``404`` carrying ``usageDataUnavailable`` is granted too — the read was
  permitted and Microsoft simply had no data for that month
  (``docs/sources/copilot-credits.md`` → *Rule 5*).
* **missing** — a ``403``, or a ``401`` that survived the client's one retry with
  a freshly minted token. Microsoft's own error code travels in the detail.
* **unknown** — everything else (a network failure, a ``500``), and a check that
  had nothing in this tenant to run against. The detail says which of the two it
  was, because "we could not check" and "there is nothing here to check" lead an
  administrator to different places.

Like :func:`worker.ingest.test_graph_connection`, this never raises: a failure is
part of the answer rather than an exception, every probe is independent so one
missing permission never hides the other four, and the client is always closed.
"""
from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any, Callable

from shared.models import AppConfig
from shared.object_ids import object_id
from worker.graph import NO_USAGE_DATA, GraphError
from worker.ingest import IngestError, build_graph_client
from worker.policies import SELECTED_GROUPS_TYPE

logger = logging.getLogger("worker.permissions")

#: The five Microsoft Graph application permissions this product asks for, in
#: the order ``install/CopilotInsights.ps1`` grants them and the Administration
#: page lists them (``docs/specs/phase-8-cost-and-value.md`` → 8d.6). Spelled
#: exactly as Microsoft spells them: four of the five carry a hyphen, and a
#: permission named with a dot where Microsoft uses a hyphen is a permission that
#: does not exist.
PERMISSIONS: tuple[tuple[str, str], ...] = (
    ("CopilotCostManagement.Read.All", "The tenant credit balance"),
    (
        "CopilotCostManagement-Reports.Read.All",
        "The monthly funding report and the usage reports",
    ),
    ("CopilotCostManagement-Policy.Read.All", "Spending policies and their caps"),
    (
        "CopilotCostManagement-Assignment.Read.All",
        "Which groups a spending policy applies to",
    ),
    ("GroupMember.Read.All", "The members of those policy groups"),
)

GRANTED = "granted"
MISSING = "missing"
UNKNOWN = "unknown"

#: ``assignedGroups`` answers ``404 spendingPolicyNotFound`` for a policy that
#: simply has no assigned groups — an all-users policy, which is most of them
#: (``worker/graph.py`` → :meth:`~worker.graph.GraphClient.iter_policy_assigned_group_ids`).
#: The read was *allowed*, so that is granted. Reading it as missing would tell
#: an administrator to go and grant a permission they already have.
_POLICY_NOT_FOUND = "spendingPolicyNotFound"

#: How many spending policies this will look at while hunting for a
#: selected-groups one for probes 4 and 5. Bounded on purpose: the permission
#: itself is settled by the first row that arrives, and this scan exists only to
#: find something to point the next two probes at. A tenant keeps a handful of
#: policies, so in practice this is inside the first page — and the bound is what
#: guarantees a permission check never turns into a collection.
_POLICY_SCAN_LIMIT = 20

#: Where to look for a group id when no selected-groups policy named one, in the
#: order the access model lists the roles. Any one of them is a real group in
#: this tenant, which is all probe 5 needs.
_CONFIG_GROUP_FIELDS: tuple[str, ...] = (
    "admin_group_id",
    "org_view_group_id",
    "exec_view_group_id",
    "prompt_reader_group_id",
    "report_access_group_id",
)


async def check_permissions(config: AppConfig) -> dict[str, Any]:
    """Check all five permissions and report each one by name.

    Always returns five rows, always in :data:`PERMISSIONS` order, even when no
    probe could run at all — the Administration page renders a row per
    permission, so a short list reads as a bug and a missing name defeats the
    point of the check. ``ok`` is true only when all five came back granted.
    """
    rows, result = _fresh_rows()

    try:
        graph = build_graph_client(config)
    except IngestError as exc:
        result["detail"] = (
            "Microsoft 365 isn't connected yet, so none of the five could be "
            f"checked. {exc}"
        )
        _not_checked(rows, "Microsoft 365 isn't connected yet.")
        return result

    try:
        try:
            await graph.acquire_token()
        except Exception as exc:  # noqa: BLE001 - reported, never raised
            logger.warning("Permission check could not acquire a token: %s", exc)
            result["detail"] = (
                "We couldn't sign in to Microsoft, so none of the five could be "
                "checked. Check the tenant, application ID and client secret in "
                "Settings, then try again."
            )
            _not_checked(rows, "Not checked: signing in to Microsoft failed.")
            return result

        await _probe_balance(graph, rows["CopilotCostManagement.Read.All"])
        await _probe_funding(graph, rows["CopilotCostManagement-Reports.Read.All"])
        policy_id = await _probe_policies(
            graph, rows["CopilotCostManagement-Policy.Read.All"]
        )
        group_id = await _probe_assignments(
            graph, rows["CopilotCostManagement-Assignment.Read.All"], policy_id
        )
        await _probe_group_members(
            graph, rows["GroupMember.Read.All"], group_id or _configured_group(config)
        )
    finally:
        await graph.aclose()

    result["ok"] = all(row["state"] == GRANTED for row in rows.values())
    return result


def not_configured() -> dict[str, Any]:
    """The answer for a tenant with no saved configuration row at all.

    Same shape, same five rows by name. The Administration page renders a row
    per permission, and a fresh install — which is exactly when there is no
    configuration to read — is the case most likely to be served a short list.
    """
    rows, result = _fresh_rows()
    result["detail"] = (
        "Microsoft 365 isn't connected yet, so none of the five could be "
        "checked. Save the tenant, application ID and client secret in Settings."
    )
    _not_checked(rows, "Microsoft 365 isn't connected yet.")
    return result


def _fresh_rows() -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """The five rows, named and in order, before anything has been checked.

    ``permissions`` is built from :data:`PERMISSIONS` rather than from the dict,
    so the order is the one declared there and not an artefact of how the dict
    happened to be filled. The rows are the *same objects* in both, so a probe
    writing to ``rows[name]`` updates what the caller reads.
    """
    rows: dict[str, dict[str, Any]] = {
        name: {"name": name, "purpose": purpose, "state": UNKNOWN, "detail": None}
        for name, purpose in PERMISSIONS
    }
    result: dict[str, Any] = {
        "ok": False,
        "detail": None,
        "permissions": [rows[name] for name, _ in PERMISSIONS],
    }
    return rows, result


# --- the five probes ---------------------------------------------------------
# Each one catches its own failures. A permission that is genuinely missing is a
# normal thing to find, and it must not stop the other four being reported —
# the same independence `worker.credits` gives each of its reads.
async def _probe_balance(graph: Any, row: dict[str, Any]) -> None:
    """``getTenantCreditBalance`` — one request, and the cheapest read there is.

    A tenant on pay-as-you-go comes back with no purchased or remaining figure
    at all, and a tenant that has bought nothing comes back with no rows. Both
    are granted: what is being checked is whether Microsoft answered.
    """
    try:
        await graph.get_tenant_credit_balance()
    except Exception as exc:  # noqa: BLE001 - classified, never raised
        _record_failure(row, exc, "the tenant credit balance")
    else:
        row["state"] = GRANTED


async def _probe_funding(graph: Any, row: dict[str, Any]) -> None:
    """``fundingUsageRecords`` for the current UTC month — a single request.

    The month is the one in progress, which is the cheapest selector that is
    certainly valid; the API refuses a future month. Early in a month Microsoft
    often has nothing for it yet and says so with ``usageDataUnavailable``, which
    is an answer and therefore a granted read.
    """
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    try:
        await graph.get_funding_usage(month)
    except GraphError as exc:
        if exc.status_code == 404 and NO_USAGE_DATA in (exc.code, exc.inner_code):
            row["state"] = GRANTED
            row["detail"] = (
                f"Microsoft has no funding data for {month} yet. The read was "
                "allowed, which is what this checks."
            )
            return
        _record_failure(row, exc, "the monthly funding report")
    except Exception as exc:  # noqa: BLE001 - classified, never raised
        _record_failure(row, exc, "the monthly funding report")
    else:
        row["state"] = GRANTED


async def _probe_policies(graph: Any, row: dict[str, Any]) -> str | None:
    """``spendingPolicies`` — and, while we are in there, a policy for probe 4.

    The permission is settled by the first row that arrives (or by an empty list
    that completed, which is a tenant with no policies rather than a refusal).
    The returned id is the first **selected-groups** policy found inside
    :data:`_POLICY_SCAN_LIMIT` rows, because that is the only policy type with
    assigned groups to read.
    """
    try:
        found = await _walk(
            graph.iter_spending_policies(),
            limit=_POLICY_SCAN_LIMIT,
            stop=_is_selected_groups,
        )
    except Exception as exc:  # noqa: BLE001 - classified, never raised
        _record_failure(row, exc, "the spending policies")
        return None
    row["state"] = GRANTED
    policy_id = (found or {}).get("id")
    return policy_id if isinstance(policy_id, str) and policy_id else None


async def _probe_assignments(
    graph: Any, row: dict[str, Any], policy_id: str | None
) -> str | None:
    """``assignedGroups/$ref`` on one selected-groups policy — the first id only.

    Returns the group id it found, which saves probe 5 having to fall back to a
    configured access group. ``404`` here is granted, not missing: see
    :data:`_POLICY_NOT_FOUND`.
    """
    if policy_id is None:
        row["state"] = UNKNOWN
        row["detail"] = (
            "There is no selected-groups spending policy in this tenant to check "
            "this against."
        )
        return None
    try:
        group_id = await _walk(
            graph.iter_policy_assigned_group_ids(policy_id), limit=1, stop=_anything
        )
    except GraphError as exc:
        if exc.status_code == 404:
            row["state"] = GRANTED
            row["detail"] = (
                "That policy has no assigned groups — which is what Microsoft's "
                f"{_POLICY_NOT_FOUND!r} means on this read. The read itself was "
                "allowed."
            )
            return None
        _record_failure(row, exc, "a policy's assigned groups")
        return None
    except Exception as exc:  # noqa: BLE001 - classified, never raised
        _record_failure(row, exc, "a policy's assigned groups")
        return None
    row["state"] = GRANTED
    return group_id if isinstance(group_id, str) and group_id else None


async def _probe_group_members(
    graph: Any, row: dict[str, Any], group_id: str | None
) -> None:
    """``transitiveMembers`` on one group — the first person only, never a walk.

    One page of 999 would be a real walk of a real group, and this needs to know
    one thing: whether Microsoft will answer at all.
    """
    if group_id is None:
        row["state"] = UNKNOWN
        row["detail"] = (
            "No group is configured to check this against — set an access group "
            "in Settings, or add a selected-groups spending policy."
        )
        return
    try:
        await _walk(
            graph.iter_group_transitive_users(group_id), limit=1, stop=_anything
        )
    except GraphError as exc:
        if exc.status_code == 404:
            # Not a refusal: the group has most likely been deleted, or the ID
            # was mistyped, which says nothing about the permission.
            row["state"] = UNKNOWN
            row["detail"] = (
                "We couldn't find that group in the directory, so there was "
                "nothing to check this against. Check the access groups in "
                "Settings."
            )
            return
        _record_failure(row, exc, "a group's members")
    except Exception as exc:  # noqa: BLE001 - classified, never raised
        _record_failure(row, exc, "a group's members")
    else:
        row["state"] = GRANTED


# --- helpers -----------------------------------------------------------------
def _anything(_item: Any) -> bool:
    return True


def _is_selected_groups(item: Any) -> bool:
    """Is this policy row one with assigned groups to read?

    The ``@odata.type`` is compared with the leading ``#`` stripped and against
    ``worker.policies``' own constant, because that module is where the measured
    type strings live and two copies of one would drift.
    """
    if not isinstance(item, dict):
        return False
    kind = item.get("@odata.type")
    return isinstance(kind, str) and kind.lstrip("#") == SELECTED_GROUPS_TYPE


async def _walk(
    items: AsyncIterator[Any], *, limit: int, stop: Callable[[Any], bool]
) -> Any | None:
    """The first item ``stop`` accepts, within ``limit`` items — or ``None``.

    The iterator is **closed before this returns**, on every path. These are
    async generators wrapping :meth:`~worker.graph.GraphClient._paged`, and
    abandoning one mid-walk leaves it suspended until the garbage collector gets
    to it. The page it already fetched is complete by the time anything is
    yielded, so nothing is left in flight — but a check whose job is to make one
    request should not depend on that, and an explicit close keeps it so.
    """
    found: Any | None = None
    seen = 0
    try:
        async for item in items:
            seen += 1
            if stop(item):
                found = item
                break
            if seen >= limit:
                break
    finally:
        closer = getattr(items, "aclose", None)
        if closer is not None:
            await closer()
    return found


def _configured_group(config: AppConfig) -> str | None:
    """Any group this tenant has configured, for probe 5 to read one member of.

    A name saved by an older version is passed over: it can't be read.
    """
    for field in _CONFIG_GROUP_FIELDS:
        group_id = object_id(getattr(config, field, None))
        if group_id:
            return group_id
    return None


def _not_checked(rows: dict[str, dict[str, Any]], detail: str) -> None:
    """Leave all five unknown with the same reason, for the two whole-check
    failures: no credentials, and a token that could not be acquired."""
    for row in rows.values():
        row["state"] = UNKNOWN
        row["detail"] = detail


def _record_failure(row: dict[str, Any], exc: Exception, what: str) -> None:
    """Turn one failed probe into a state and a sentence an administrator can act on.

    A ``403`` is the permission not being there. So is a ``401``: the client
    retries one of those exactly once with a freshly minted token, so a ``401``
    that reaches here is a grant that is wrong rather than a token that expired.
    Everything else — a timeout, a ``500``, a refused redirect — is *this check*
    failing and not the permission, and says so rather than sending somebody to
    the Entra portal to re-grant something they already have.

    Microsoft's own error code is carried through, read off
    :class:`~worker.graph.GraphError`'s fields rather than scraped out of the
    message. The response body never is: it is the one part of this that could
    carry a signed URL or a tenant's data.
    """
    status = getattr(exc, "status_code", None)
    code = getattr(exc, "code", None) or getattr(exc, "inner_code", None)
    logger.warning("Permission probe of %s failed: %s", what, exc)
    if status in (401, 403):
        row["state"] = MISSING
        row["detail"] = (
            f"Microsoft refused the read of {what}, so this permission isn't "
            "granted and consented."
        )
        if isinstance(code, str) and code:
            row["detail"] += f" Microsoft's error code was {code!r}."
        return
    row["state"] = UNKNOWN
    row["detail"] = (
        f"The read of {what} didn't complete"
        + (f" (HTTP {status})" if status else "")
        + ". That's a problem reaching Microsoft rather than a missing "
        "permission — try the check again."
    )
