"""Copilot spending policies: the caps, and who they apply to.

Phase 8b of ``docs/specs/phase-8-cost-and-value.md``. A spending policy is the
only place a credit *limit* exists, so a remaining-credits figure cannot be
honest without one — and the hard part is not the limit, it is the audience.

Two things shape this module:

**Membership is read per group, never per person.** A policy points at groups,
and Graph will hand over the transitive members of a group in one paged read, so
a tenant of 20,000 people with three policy groups costs three reads rather than
20,000 (8b.4). There is a per-person endpoint. It is not used.

**The delta query is a change signal, not the membership.** ``/groups/delta``
with ``$select=members`` reports *direct* members, while what is stored is the
*transitive* membership, so applying delta rows as the membership would quietly
lose everybody inside a newly added nested group. So the delta answers one
question — did anything about this group's membership change? — and nothing
else. No, and the group's member read is skipped entirely, which is the saving
8b.5 asks for. Yes, and the collector goes back to the full transitive read,
which is the answer that counts.

Everything here is paced the same way as :mod:`worker.credits`, against the same
beta API, for the same measured reason: ten concurrent workers got 99 of 150
requests throttled, so this collector gets its own single-slot client and never
the shared Graph client's concurrency.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.diagnostics import safe_error
from shared.models import (
    AppConfig,
    CreditPolicyGroup,
    CreditPolicyGroupMember,
    CreditPolicyGroupSync,
    CreditPolicyService,
    CreditSpendingPolicy,
    IngestState,
    JobRun,
)
from shared.upsert import bulk_upsert

# Imported rather than re-implemented. These four already mean one thing each in
# this package — "a number or nothing", "a time or nothing", "what to write in
# Run history", "a client paced for this API" — and a second copy of any of them
# is a second answer waiting to drift from the first.
from worker.credits import _describe, _quantity, _when, build_credits_client
from worker.graph import MEMBER_WALK_BOUND, GraphError
from worker.ingest import SessionFactory

logger = logging.getLogger(__name__)

#: The two policy types Microsoft serves, as measured. Compared with the leading
#: ``#`` stripped, because the list and the single-policy read have both been
#: seen to differ on whether they include it.
ALL_USERS_TYPE = "microsoft.graph.allUsersSpendingPolicy"
SELECTED_GROUPS_TYPE = "microsoft.graph.selectedGroupsSpendingPolicy"

#: The derived ``audience`` values. NULL is the third answer and means the type
#: was not recognised.
AUDIENCE_ALL_USERS = "all_users"
AUDIENCE_SELECTED_GROUPS = "selected_groups"

#: The two limit shapes. A limited quantity carries a ``value``; an unlimited one
#: does not, and is not the same thing as a limit of zero (8b.3).
LIMITED_TYPE = "microsoft.graph.limitedCostManagementQuantity"
UNLIMITED_TYPE = "microsoft.graph.unlimitedCostManagementQuantity"

#: Everything is re-read in full once a day: etags catch a changed policy, a
#: delta link catches changed membership, and this catches whatever neither
#: noticed.
RESWEEP_AFTER = timedelta(hours=20)
RESWEEP_KEY = "policies:resweep"

#: What ``policy_for_user`` is standing on when it answers.
BASIS_SELECTED_GROUPS = "selected_groups"
BASIS_ALL_USERS = "all_users"
BASIS_NONE = "none"


def _odata_type(row: dict[str, Any], key: str = "@odata.type") -> str | None:
    value = row.get(key)
    return value if isinstance(value, str) and value else None


def _text(row: dict[str, Any], key: str) -> str | None:
    value = row.get(key)
    return value if isinstance(value, str) and value else None


def _audience(odata_type: str | None) -> str | None:
    """``all_users``, ``selected_groups``, or ``None`` for a type we do not know.

    ``None`` is deliberate and is not a failure: a policy type Microsoft adds
    tomorrow is stored with its type verbatim and an audience of "we cannot say",
    which is a true statement. Mapping it onto one of the two known answers would
    be a false one.
    """
    if odata_type is None:
        return None
    bare = odata_type.lstrip("#")
    if bare == ALL_USERS_TYPE:
        return AUDIENCE_ALL_USERS
    if bare == SELECTED_GROUPS_TYPE:
        return AUDIENCE_SELECTED_GROUPS
    return None


@dataclass(frozen=True)
class _Limit:
    """One limit block, parsed into columns without guessing."""

    odata_type: str | None = None
    value: float | None = None
    unit: str | None = None
    unlimited: bool | None = None
    note: str | None = None
    partial: bool = False


def _limit(block: Any, label: str) -> _Limit:
    if not isinstance(block, dict) or not block:
        # Absent is not unknown-shaped: the provider simply did not send this
        # limit, so there is nothing to read as a cap and nothing is wrong.
        return _Limit(note=f"The provider returned no {label}.")
    kind = _odata_type(block)
    unit = _text(block, "unit")
    bare = (kind or "").lstrip("#")
    if bare == UNLIMITED_TYPE:
        return _Limit(odata_type=kind, unit=unit, unlimited=True)
    if bare == LIMITED_TYPE:
        value = _quantity(block, "value")
        if value is None:
            return _Limit(
                odata_type=kind,
                unit=unit,
                unlimited=False,
                note=f"The {label} was marked limited but carried no value, so the cap is unknown.",
                partial=True,
            )
        # ``value`` may legitimately be 0.0 — a cap of nothing, which is the
        # opposite of unlimited.
        return _Limit(odata_type=kind, value=value, unit=unit, unlimited=False)
    return _Limit(
        odata_type=kind,
        value=_quantity(block, "value"),
        unit=unit,
        note=(
            f"The {label} arrived as {kind or 'an unnamed type'}, which this product has "
            "not seen. It is stored as returned and is not read as a cap."
        ),
        partial=True,
    )


def _thresholds(payload: Any) -> tuple[bool | None, list[dict[str, Any]] | None]:
    """The alert settings, as a flag and a list.

    An empty list means the provider said there are no thresholds. ``None`` means
    the setting was not read. A screen that cannot tell those apart would show
    "no alerts configured" for a failed request.
    """
    if not isinstance(payload, dict) or not payload:
        return None, None
    enabled = payload.get("isEnabled")
    rows = payload.get("thresholds")
    out: list[dict[str, Any]] = []
    if isinstance(rows, list):
        for item in rows:
            if isinstance(item, dict):
                out.append({"type": _odata_type(item), "value": _quantity(item, "value")})
    return (enabled if isinstance(enabled, bool) else None), out


def _recipient_ids(rows: list[dict[str, Any]]) -> list[str]:
    """Ids only.

    The provider answers this one with a whole directory record per recipient —
    every proxy address, every phone number, the lot — and none of it is needed
    to say who gets an alert. Storing the id and resolving a name from
    ``entra_users`` when a screen wants one keeps a pile of personal data out of
    a table that has no use for it.
    """
    seen: list[str] = []
    for row in rows:
        value = row.get("id") if isinstance(row, dict) else None
        if isinstance(value, str) and value and value not in seen:
            seen.append(value)
    return seen


def _delta_changed(rows: list[dict[str, Any]]) -> bool:
    """Did the delta say anything about this group's membership?

    Any membership row at all counts as a change, and that is all it is used for:
    see the module docstring on why the rows themselves are not the membership. A
    delta that mentions the group without mentioning its members — a renamed
    group, say — is not a membership change and does not cost a read.
    """
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key in ("members@delta", "members"):
            value = row.get(key)
            if isinstance(value, list) and value:
                return True
        if row.get("@removed") is not None:
            return True
    return False


def _resync_required(exc: GraphError) -> bool:
    """Has the stored delta link expired?

    Graph answers ``410`` when a delta token is too old to continue from. The
    link is then worthless and is dropped, so the next run starts a fresh one
    rather than retrying a token that can only fail again.
    """
    return exc.status_code == 410


async def _watermark(
    session: AsyncSession, key: str, *, when: datetime, status: str, detail: dict[str, Any] | None = None
) -> None:
    await bulk_upsert(
        session,
        IngestState,
        [{"key": key, "watermark": when, "last_status": status, "last_run_at": when, "detail": detail}],
        index_elements=["key"],
        update_keys=["watermark", "last_status", "last_run_at", "detail"],
    )


def _run_status(stats: dict[str, Any], errors: list[str]) -> str:
    """Three outcomes for a policies run, not two.

    "Nothing came back" for this collector means **the policy list read failed**.
    Everything else hangs off that one read — the caps, the services, the alert
    settings, the audience and every group membership are all reached through the
    policies it returns — so if it was refused, this run learned nothing and
    ``failed`` is the honest word. If it succeeded and something further down was
    refused, the caps are on the screen and the run is a ``partial``, the same
    three outcomes :mod:`worker.costs` uses when one subscription of several is
    refused.

    Deliberately *not* "no policies were read": a tenant with no spending
    policies is a complete and correct answer, and a leftover group failing its
    membership read must not turn that into a failure.
    """
    if not errors:
        return "success"
    return "partial" if stats.get("policy_list_read") else "failed"


# --- the collector -----------------------------------------------------------
async def collect_policies(
    session_factory: SessionFactory,
    *,
    job_name: str = "policies",
    client: Any = None,
    now: datetime | None = None,
    full: bool | None = None,
) -> dict[str, Any]:
    """Read every spending policy, its settings and its audience, and store them.

    Short sessions of its own, like the other collectors: a run is a paced walk
    over several endpoints and holding one transaction open across all of it
    would park a connection for the whole run.

    One read failing never retires another's data. A policy is deleted only after
    a *successful* list read — a transport failure must never silently retire a
    tenant's cap — and a sub-resource whose read failed keeps whatever was stored
    for it last time. What the run itself is called depends on whether that list
    read got through: see :func:`_run_status`.
    """
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    async with session_factory() as session:
        cfg = await session.get(AppConfig, 1)
        if cfg is None or not (cfg.tenant_id and cfg.client_id and cfg.client_secret_encrypted):
            return {"skipped": "Graph credentials are not configured."}
        last_sweep = await session.scalar(
            select(IngestState.watermark).where(IngestState.key == RESWEEP_KEY)
        )
        known = {
            row[0]: row[1]
            for row in (
                await session.execute(
                    select(CreditSpendingPolicy.policy_id, CreditSpendingPolicy.etag)
                )
            ).all()
        }
        names = {
            row[0]: row[1]
            for row in (
                await session.execute(
                    select(CreditPolicyGroup.group_id, CreditPolicyGroup.display_name)
                )
            ).all()
        }
        job = JobRun(job_name=job_name, status="running")
        session.add(job)
        await session.commit()
        job_id = job.id

    if last_sweep is not None and last_sweep.tzinfo is None:
        last_sweep = last_sweep.replace(tzinfo=timezone.utc)
    deep = full if full is not None else (last_sweep is None or (now - last_sweep) >= RESWEEP_AFTER)
    errors: list[str] = []
    stats: dict[str, Any] = {
        "full_sweep": deep,
        # Did the one read everything else hangs off succeed? :func:`_run_status`
        # is the only reader.
        "policy_list_read": False,
        "policies": 0,
        "policies_refreshed": 0,
        "policies_removed": 0,
        "all_users_policies": 0,
        "selected_groups_policies": 0,
        "unrecognised_policy_types": 0,
        "policy_services": 0,
        "policy_groups": 0,
        "groups_unchanged": 0,
        "groups_read_in_full": 0,
        "member_rows": 0,
    }
    owns = client is None
    try:
        if owns:
            client = build_credits_client(cfg)
        await _collect_policies(session_factory, client, now, known, names, deep, stats, errors)
        await _collect_membership(session_factory, client, now, deep, stats, errors)
        if deep and not errors:
            async with session_factory() as session:
                await _watermark(
                    session, RESWEEP_KEY, when=now, status="ok", detail={"policies": stats["policies"]}
                )
                await session.commit()
        if errors:
            stats["errors"] = errors
            stats["error"] = errors[0]
        async with session_factory() as session:
            job = await session.get(JobRun, job_id)
            job.status = _run_status(stats, errors)
            job.finished_at = datetime.now(timezone.utc)
            job.stats = stats
            await session.commit()
        return stats
    except Exception as exc:
        async with session_factory() as session:
            job = await session.get(JobRun, job_id)
            job.status = "failed"
            job.finished_at = datetime.now(timezone.utc)
            # Label, not message: stored on the run and read back in Run history,
            # and a Graph refusal's body quotes the request
            # (``docs/specs/prompts-only-retention.md``).
            job.stats = {**stats, "error": safe_error(exc)}
            await session.commit()
        raise
    finally:
        if owns and client is not None:
            await client.aclose()


async def _collect_policies(
    session_factory: SessionFactory,
    client: Any,
    now: datetime,
    known: dict[str, str | None],
    names: dict[str, str | None],
    deep: bool,
    stats: dict[str, Any],
    errors: list[str],
) -> None:
    """The policies themselves, their caps, their services and their groups."""
    try:
        found = [row async for row in client.iter_spending_policies()]
    except GraphError as exc:
        errors.append(f"spendingPolicies: {_describe(exc)}")
        logger.warning("The spending policy list could not be read: %s", exc)
        # Nothing is removed and nothing is marked stale. A policy that could not
        # be listed has not been shown to be gone.
        return

    # The list came back, so this run has something. An empty list counts: a
    # tenant with no spending policies answered the question.
    stats["policy_list_read"] = True

    full_rows: list[dict[str, Any]] = []
    core_rows: list[dict[str, Any]] = []
    services: list[dict[str, Any]] = []
    groups: list[dict[str, Any]] = []
    # Only the policies whose child reads actually succeeded have their child
    # rows replaced; the rest keep what was stored last time.
    services_replaced: list[str] = []
    groups_replaced: list[str] = []

    for row in found:
        policy_id = _text(row, "id")
        if policy_id is None:
            continue
        odata_type = _odata_type(row)
        audience = _audience(odata_type)
        period = _limit(row.get("periodLimit"), "period limit")
        per_user = _limit(row.get("perUserLimit"), "per-user limit")
        notes = [n for n in (period.note, per_user.note) if n]
        partial = period.partial or per_user.partial
        if audience is None:
            stats["unrecognised_policy_types"] += 1
            notes.append(
                f"The policy type arrived as {odata_type or 'an unnamed type'}, which this "
                "product has not seen, so who it applies to is not assumed."
            )
            partial = True
        elif audience == AUDIENCE_ALL_USERS:
            stats["all_users_policies"] += 1
        else:
            stats["selected_groups_policies"] += 1

        etag = _text(row, "@odata.etag")
        # The four sub-resources are re-read when the policy changed, when it is
        # new, when it carries no etag to compare, or on the daily full sweep.
        refresh = deep or policy_id not in known or etag is None or known.get(policy_id) != etag

        policy: dict[str, Any] = {
            "policy_id": policy_id,
            "odata_type": odata_type,
            "audience": audience,
            "display_name": _text(row, "displayName"),
            "status": _text(row, "status"),
            # A single string despite the plural name, as measured.
            "billing_methods": _text(row, "billingMethods"),
            "etag": etag,
            "created_date_time": _when(row.get("createdDateTime")),
            "last_modified_date_time": _when(row.get("lastModifiedDateTime")),
            "period_limit_type": period.odata_type,
            "period_limit_value": period.value,
            "period_limit_unit": period.unit,
            "period_limit_unlimited": period.unlimited,
            "per_user_limit_type": per_user.odata_type,
            "per_user_limit_value": per_user.value,
            "per_user_limit_unit": per_user.unit,
            "per_user_limit_unlimited": per_user.unlimited,
            "fetched_at": now,
        }
        stats["policies"] += 1

        if not refresh:
            policy["partial"] = partial
            policy["note"] = " ".join(notes) or None
            core_rows.append(policy)
            continue

        stats["policies_refreshed"] += 1

        # Which services this policy governs. Presence is the answer; ``state``
        # is stored and never interpreted.
        try:
            for setting in [s async for s in client.iter_policy_service_settings(policy_id)]:
                service_id = _text(setting, "serviceId")
                if service_id is None:
                    continue
                services.append(
                    {
                        "policy_id": policy_id,
                        "service_id": service_id,
                        "state": _text(setting, "state"),
                        "parent_status": _text(setting, "parentStatus"),
                        "parent_etag": _text(setting, "parentEtag"),
                        "fetched_at": now,
                    }
                )
            services_replaced.append(policy_id)
        except GraphError as exc:
            errors.append(f"serviceSettings: {_describe(exc)}")
            notes.append("The services this policy covers could not be read this time.")
            partial = True

        # The alert thresholds and who they go to. Both or neither: these three
        # columns are written as a set, so a half-read never leaves a threshold
        # list beside last week's recipients.
        email: dict[str, Any] | None = None
        try:
            threshold_payload = await client.get_policy_email_thresholds(policy_id)
            recipients = [r async for r in client.iter_policy_threshold_recipients(policy_id)]
        except GraphError as exc:
            errors.append(f"emailThresholdSettings: {_describe(exc)}")
            notes.append("The email alert settings could not be read this time.")
            partial = True
        else:
            enabled, thresholds = _thresholds(threshold_payload)
            email = {
                "email_alerts_enabled": enabled,
                "email_thresholds": thresholds,
                "email_recipient_ids": _recipient_ids(recipients),
            }

        # The audience. An all-users policy is not asked: it has no assigned
        # groups by definition, and asking answers 404.
        if audience == AUDIENCE_ALL_USERS:
            groups_replaced.append(policy_id)
        else:
            try:
                group_ids = [g async for g in client.iter_policy_assigned_group_ids(policy_id)]
            except GraphError as exc:
                errors.append(f"assignedGroups: {_describe(exc)}")
                notes.append("The groups this policy applies to could not be read this time.")
                partial = True
            else:
                for group_id in group_ids:
                    display = names.get(group_id)
                    if display is None or deep:
                        display = await _group_name(client, group_id, errors) or display
                    names[group_id] = display
                    groups.append(
                        {
                            "policy_id": policy_id,
                            "group_id": group_id,
                            "display_name": display,
                            "fetched_at": now,
                        }
                    )
                groups_replaced.append(policy_id)

        policy["partial"] = partial
        policy["note"] = " ".join(notes) or None
        if email is None:
            # The alert settings were not read, so they are left exactly as they
            # are: writing NULL over them would turn "not re-read this time" into
            # "there are none".
            core_rows.append(policy)
        else:
            policy.update(email)
            full_rows.append(policy)

    live = {r["policy_id"] for r in full_rows} | {r["policy_id"] for r in core_rows}
    gone = sorted(p for p in known if p not in live)
    stats["policy_services"] = len(services)
    stats["policy_groups"] = len(groups)

    async with session_factory() as session:
        if full_rows:
            await bulk_upsert(
                session,
                CreditSpendingPolicy,
                full_rows,
                index_elements=["policy_id"],
                update_keys=[
                    "odata_type",
                    "audience",
                    "display_name",
                    "status",
                    "billing_methods",
                    "etag",
                    "created_date_time",
                    "last_modified_date_time",
                    "period_limit_type",
                    "period_limit_value",
                    "period_limit_unit",
                    "period_limit_unlimited",
                    "per_user_limit_type",
                    "per_user_limit_value",
                    "per_user_limit_unit",
                    "per_user_limit_unlimited",
                    "email_alerts_enabled",
                    "email_thresholds",
                    "email_recipient_ids",
                    "fetched_at",
                    "partial",
                    "note",
                ],
            )
        if core_rows:
            # The policy itself, without the four sub-resource columns: nothing
            # was read for them this time, and writing NULL over what is stored
            # would turn "not re-read" into "there are none".
            await bulk_upsert(
                session,
                CreditSpendingPolicy,
                core_rows,
                index_elements=["policy_id"],
                update_keys=[
                    "odata_type",
                    "audience",
                    "display_name",
                    "status",
                    "billing_methods",
                    "etag",
                    "created_date_time",
                    "last_modified_date_time",
                    "period_limit_type",
                    "period_limit_value",
                    "period_limit_unit",
                    "period_limit_unlimited",
                    "per_user_limit_type",
                    "per_user_limit_value",
                    "per_user_limit_unit",
                    "per_user_limit_unlimited",
                    "fetched_at",
                    "partial",
                    "note",
                ],
            )
        if services_replaced:
            await session.execute(
                delete(CreditPolicyService).where(
                    CreditPolicyService.policy_id.in_(services_replaced)
                )
            )
        if services:
            await bulk_upsert(
                session,
                CreditPolicyService,
                services,
                index_elements=["policy_id", "service_id"],
                update_keys=["state", "parent_status", "parent_etag", "fetched_at"],
            )
        if groups_replaced:
            await session.execute(
                delete(CreditPolicyGroup).where(CreditPolicyGroup.policy_id.in_(groups_replaced))
            )
        if groups:
            await bulk_upsert(
                session,
                CreditPolicyGroup,
                groups,
                index_elements=["policy_id", "group_id"],
                update_keys=["display_name", "fetched_at"],
            )
        if gone:
            # The list read succeeded and these were not in it, so they have been
            # deleted in the tenant. Their caps go with them.
            await session.execute(
                delete(CreditPolicyService).where(CreditPolicyService.policy_id.in_(gone))
            )
            await session.execute(
                delete(CreditPolicyGroup).where(CreditPolicyGroup.policy_id.in_(gone))
            )
            await session.execute(
                delete(CreditSpendingPolicy).where(CreditSpendingPolicy.policy_id.in_(gone))
            )
            stats["policies_removed"] = len(gone)
        await session.commit()


async def _group_name(client: Any, group_id: str, errors: list[str]) -> str | None:
    """A group's name, best effort. A nameless group's members still count."""
    try:
        group = await client.get_group(group_id)
    except GraphError as exc:
        errors.append(f"groups/{{id}}: {_describe(exc)}")
        return None
    if not isinstance(group, dict):
        return None
    return _text(group, "displayName")


async def _collect_membership(
    session_factory: SessionFactory,
    client: Any,
    now: datetime,
    deep: bool,
    stats: dict[str, Any],
    errors: list[str],
) -> None:
    """Who is in each policy group — per group, and only when it changed."""
    async with session_factory() as session:
        live = set(
            (await session.execute(select(CreditPolicyGroup.group_id).distinct())).scalars()
        )
        stored = {
            row[0]: row[1]
            for row in (
                await session.execute(
                    select(CreditPolicyGroupSync.group_id, CreditPolicyGroupSync.delta_link)
                )
            ).all()
        }
        # A group no policy points at any more is forgotten: keeping its
        # membership would let a stale group decide who a cap applies to.
        stale = sorted(set(stored) - live)
        if stale:
            await session.execute(
                delete(CreditPolicyGroupMember).where(
                    CreditPolicyGroupMember.group_id.in_(stale)
                )
            )
            await session.execute(
                delete(CreditPolicyGroupSync).where(CreditPolicyGroupSync.group_id.in_(stale))
            )
            await session.commit()
            stats["groups_forgotten"] = len(stale)

    for group_id in sorted(live):
        delta_link = stored.get(group_id)
        new_link: str | None = None
        needs_full = True

        if delta_link and not deep:
            try:
                rows, new_link = await client.get_group_member_delta(
                    group_id, delta_link=delta_link
                )
            except GraphError as exc:
                errors.append(f"groups/delta: {_describe(exc)}")
                # An expired token is worthless; any other failure might be
                # transient, so the link is kept and the membership is read in
                # full either way.
                new_link = None if _resync_required(exc) else delta_link
            else:
                # ``None`` for the link means the delta could not be used: a
                # stored link the safety check refused, or a walk that stopped
                # before it finished. Empty rows then mean "nothing was read",
                # not "nothing changed", so the membership is read in full
                # rather than left frozen behind a link that can only be
                # refused again.
                needs_full = new_link is None or _delta_changed(rows)
                if not needs_full:
                    stats["groups_unchanged"] += 1
                    async with session_factory() as session:
                        await _sync(
                            session,
                            group_id,
                            delta_link=new_link or delta_link,
                            last_delta_at=now,
                            now=now,
                        )
                        await session.commit()
                    continue

        if new_link is None:
            # Ask for the delta link *before* reading the membership. A change
            # landing between the two is then replayed on the next run — one
            # extra read — whereas taking the link afterwards would lose it
            # silently. The rows that come back with it are discarded: the
            # transitive read below is the stronger answer.
            try:
                _rows, new_link = await client.get_group_member_delta(group_id)
            except GraphError as exc:
                errors.append(f"groups/delta: {_describe(exc)}")
                new_link = None

        try:
            members = [uid async for uid in client.iter_group_transitive_users(group_id)]
        except GraphError as exc:
            errors.append(f"transitiveMembers: {_describe(exc)}")
            async with session_factory() as session:
                await _sync(
                    session,
                    group_id,
                    delta_link=new_link,
                    error=_describe(exc),
                    note="The membership could not be read this time, so what is stored is older than this run.",
                    now=now,
                )
                await session.commit()
            continue

        stats["groups_read_in_full"] += 1
        unique = list(dict.fromkeys(members))
        # Counted before the de-duplication: a walk cut off at its page limit
        # that happened to repeat somebody would otherwise dedupe back under
        # the bound and be recorded as a complete membership.
        bounded = len(members) >= MEMBER_WALK_BOUND
        stats["member_rows"] += len(unique)

        async with session_factory() as session:
            # Replace, rather than merge: somebody who left the group has to stop
            # being in the policy's audience.
            await session.execute(
                delete(CreditPolicyGroupMember).where(
                    CreditPolicyGroupMember.group_id == group_id
                )
            )
            if unique:
                await bulk_upsert(
                    session,
                    CreditPolicyGroupMember,
                    [
                        {"group_id": group_id, "user_id": user_id, "fetched_at": now}
                        for user_id in unique
                    ],
                    index_elements=["group_id", "user_id"],
                    update_keys=["fetched_at"],
                )
            await _sync(
                session,
                group_id,
                delta_link=new_link,
                members=len(unique),
                complete=not bounded,
                last_full_read_at=now,
                last_delta_at=now if new_link else None,
                note=(
                    "The member walk hit its page limit, so this list may be short."
                    if bounded
                    else None
                ),
                now=now,
            )
            await session.commit()


async def _sync(
    session: AsyncSession,
    group_id: str,
    *,
    now: datetime,
    delta_link: str | None = None,
    members: int | None = None,
    complete: bool | None = None,
    last_full_read_at: datetime | None = None,
    last_delta_at: datetime | None = None,
    error: str | None = None,
    note: str | None = None,
) -> None:
    """Record how current one group's membership is.

    Only the columns this run actually learned something about are written: a
    delta that reported no change knows nothing new about the member count, and
    overwriting it with a zero would make a populated group look empty.
    """
    row: dict[str, Any] = {"group_id": group_id, "delta_link": delta_link, "fetched_at": now}
    keys = ["delta_link", "fetched_at", "error", "note"]
    row["error"] = error
    row["note"] = note
    if members is not None:
        row["members"] = members
        keys.append("members")
    if complete is not None:
        row["complete"] = complete
        keys.append("complete")
    if last_full_read_at is not None:
        row["last_full_read_at"] = last_full_read_at
        keys.append("last_full_read_at")
    if last_delta_at is not None:
        row["last_delta_at"] = last_delta_at
        keys.append("last_delta_at")
    await bulk_upsert(
        session, CreditPolicyGroupSync, [row], index_elements=["group_id"], update_keys=keys
    )


# --- which policy applies to a person ----------------------------------------
@dataclass(frozen=True)
class PolicyMatch:
    """Which spending policy applies to one person, and how sure that is.

    ``basis`` is ``selected_groups`` when they are in a policy group,
    ``all_users`` when they are not and the tenant has an all-users policy, and
    ``none`` when neither — which is an answer, not a blank (8b.6).

    ``ambiguous`` is true when more than one policy matched. Microsoft does not
    document which one wins, so neither does this product: both are named and the
    reader is told the order is unknown, rather than a precedence being invented
    behind a confident-looking single figure.
    """

    basis: str
    policy_ids: tuple[str, ...]
    ambiguous: bool
    detail: str


def _decide(
    matched: list[tuple[str, str | None]],
    everyone: list[tuple[str, str | None]],
    service_id: str | None,
) -> PolicyMatch:
    """Turn what was read for one person into the answer, in words.

    Separated from the reads so that one person and twenty thousand get the
    *same* answer out of the same sentences: the batch below and the
    single-person call above both end up here, and a second copy of this
    reasoning is a second product behaviour waiting to drift from the first.
    """
    if matched:
        ids = tuple(row[0] for row in matched)
        if len(ids) == 1:
            return PolicyMatch(
                BASIS_SELECTED_GROUPS,
                ids,
                False,
                f"Covered by {matched[0][1] or 'a spending policy'}, through a group they are in.",
            )
        listed = ", ".join(row[1] or row[0] for row in matched)
        return PolicyMatch(
            BASIS_SELECTED_GROUPS,
            ids,
            True,
            f"In the audience of more than one spending policy ({listed}). Microsoft does not "
            "publish which one takes precedence, so this product does not guess.",
        )

    if everyone:
        ids = tuple(row[0] for row in everyone)
        if len(ids) == 1:
            return PolicyMatch(
                BASIS_ALL_USERS,
                ids,
                False,
                f"In no policy group, so the tenant's all-users policy applies "
                f"({everyone[0][1] or 'the all-users policy'}).",
            )
        listed = ", ".join(row[1] or row[0] for row in everyone)
        return PolicyMatch(
            BASIS_ALL_USERS,
            ids,
            True,
            f"In no policy group, and this tenant has more than one all-users policy "
            f"({listed}). Microsoft does not publish which one takes precedence, so this "
            "product does not guess.",
        )

    where = f" for {service_id}" if service_id else ""
    return PolicyMatch(
        BASIS_NONE,
        (),
        False,
        f"No spending policy covers this person{where}: they are in no policy group and this "
        "tenant has no all-users policy. That is a stated answer, not a missing one.",
    )


async def policies_for_users(
    session: AsyncSession, user_ids: Sequence[str], *, service_id: str | None = None
) -> dict[str, PolicyMatch]:
    """The spending policy covering each of ``user_ids``, in two reads.

    The same answer as :func:`policy_for_user`, asked for a list of people at
    once. A screen that shows a figure per person for a whole organisation
    cannot afford a query per person — the same reason the collector reads
    membership per group and never per person (8b.4).
    """
    ids = list(dict.fromkeys(user_ids))
    if not ids:
        return {}

    service_clause = select(CreditPolicyService.policy_id).where(
        CreditPolicyService.service_id == service_id
    )

    direct = (
        select(
            CreditPolicyGroupMember.user_id,
            CreditSpendingPolicy.policy_id,
            CreditSpendingPolicy.display_name,
        )
        .join(CreditPolicyGroup, CreditPolicyGroup.policy_id == CreditSpendingPolicy.policy_id)
        .join(
            CreditPolicyGroupMember,
            CreditPolicyGroupMember.group_id == CreditPolicyGroup.group_id,
        )
        .where(CreditPolicyGroupMember.user_id.in_(ids))
        .distinct()
        .order_by(CreditPolicyGroupMember.user_id, CreditSpendingPolicy.policy_id)
    )
    if service_id:
        direct = direct.where(CreditSpendingPolicy.policy_id.in_(service_clause))
    own: dict[str, list[tuple[str, str | None]]] = {}
    for user_id, policy_id, display_name in (await session.execute(direct)).all():
        own.setdefault(user_id, []).append((policy_id, display_name))

    everyone = (
        select(CreditSpendingPolicy.policy_id, CreditSpendingPolicy.display_name)
        .where(CreditSpendingPolicy.audience == AUDIENCE_ALL_USERS)
        .order_by(CreditSpendingPolicy.policy_id)
    )
    if service_id:
        everyone = everyone.where(CreditSpendingPolicy.policy_id.in_(service_clause))
    found = [(row[0], row[1]) for row in (await session.execute(everyone)).all()]

    return {uid: _decide(own.get(uid, []), found, service_id) for uid in ids}


async def policy_for_user(
    session: AsyncSession, user_id: str, *, service_id: str | None = None
) -> PolicyMatch:
    """The spending policy covering ``user_id``, from what has been collected.

    ``service_id`` narrows to the policies that govern one service. A policy
    governs a service when it has a service-settings row for it — presence, never
    the value of ``state``, which this product stores and does not interpret.
    """
    matched = await policies_for_users(session, [user_id], service_id=service_id)
    return matched[user_id]


async def collect_policies_quietly(
    session_factory: SessionFactory, *, job_name: str = "policies"
) -> dict[str, Any] | None:
    try:
        return await collect_policies(session_factory, job_name=job_name)
    except Exception as exc:  # noqa: BLE001 - never undo the collection that triggered it
        # The label, not a traceback. This is the same exception
        # ``collect_policies`` already reduced to a label on the run, so a
        # traceback here would put back the Graph wording that handler
        # withholds. Given up deliberately, and the cost is ours: a failed
        # collection has to be placed from the label and the run's statistics.
        logger.error("Spending policy collection failed: %s", safe_error(exc))
        return None
