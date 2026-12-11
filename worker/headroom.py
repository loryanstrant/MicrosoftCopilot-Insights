"""How many Copilot Credits a person has left — an estimate, and labelled one.

Microsoft publishes a balance for the tenant's pool and the limits an
administrator set, but nowhere does it publish "this person has this much left".
That figure is assembled here, from three separate limits that can each run out
first (``docs/sources/copilot-credits.md`` -> *Working out what is left*):

* **personal** — the policy's per-person limit, less what this person has used
  this month.
* **policy** — the policy's limit for the whole period, less what its whole
  audience has used this month.
* **pool** — Microsoft's own ``remainingQuantity`` for the funding method behind
  the policy. Pay-as-you-go has no pool, and that limb is **absent rather than
  infinite** (``docs/specs/phase-8-cost-and-value.md`` -> 8c.6).

What is left is the **smallest** of the limbs that exist, and the answer says
which one that was and how current it is. Every figure here is an estimate and
says so: Microsoft's daily records only cover completed UTC days, so today's use
is missing and the true remaining figure is always a little lower than this one.
Microsoft's balance is the only figure this product presents as fact.

Nothing here is stored. A stored headroom is a figure that goes stale silently;
this one is computed when a screen asks for it, out of rows that each carry
their own watermark.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.chunks import in_chunks
from shared.models import (
    CreditBalance,
    CreditDayStatus,
    CreditPolicyGroup,
    CreditPolicyGroupMember,
    CreditServiceDay,
    CreditSpendingPolicy,
    CreditUserDay,
)
from worker.policies import (
    AUDIENCE_SELECTED_GROUPS,
    BASIS_ALL_USERS,
    BASIS_NONE,
    PolicyMatch,
    policies_for_users,
)

LIMB_PERSONAL = "personal"
LIMB_POLICY = "policy"
LIMB_POOL = "pool"

BILLING_PREPAID = "prepaidCredits"
BILLING_PAYG = "payAsYouGo"

#: Which daily report answers "has Microsoft finished reporting this day?" for a
#: person's own consumption.
USER_REPORT = "user"

PAYG_POOL_ABSENT = (
    "Pay-as-you-go has no pool of credits to run out of — use is billed as it happens — so "
    "there is no pool limit here. That is not the same as an unlimited one."
)
MIXED_LIMIT_UNITS = (
    "The spending policies covering this person set their limits in different units of "
    "measure, and two figures counted in different things cannot be compared. No limit is "
    "being read as a number here."
)
TODAY_MISSING = (
    "Today is not counted yet: Microsoft reports credit use a day at a time, and the current "
    "day is only published once it has finished. The real figure left is a little lower."
)


@dataclass(frozen=True)
class Limb:
    """One limit that could run out first, and how far it is from doing so.

    ``absent`` means this limit does not exist for this person — no per-person
    cap was set, or the funding method has no pool. That is an answer and is
    said in words. ``unreadable`` means the limit exists but could not be
    understood or has not been collected, which is the opposite claim and must
    never be shown as "no limit".
    """

    kind: str
    label: str
    limit: float | None = None
    used: float | None = None
    headroom: float | None = None
    unit: str | None = None
    as_of: date | datetime | None = None
    inferred: bool = False
    absent: bool = False
    unreadable: bool = False
    detail: str = ""


@dataclass(frozen=True)
class Headroom:
    """What one person has left, and which limit says so.

    ``estimate`` is always true. It is a field rather than a comment because
    every screen showing one of these figures has to say so, and a field cannot
    be forgotten the way a convention can.
    """

    remaining: float | None
    unit: str | None
    binds: str | None
    limbs: tuple[Limb, ...]
    period_start: date | None
    through: date | None
    policy: PolicyMatch
    detail: str
    estimate: bool = True
    notes: tuple[str, ...] = field(default_factory=tuple)


def _month_start(now: datetime) -> date:
    """Monthly credit packs reset on the first of the month at 00:00 UTC."""
    return now.astimezone(timezone.utc).date().replace(day=1)


def _say(value: date | None) -> str:
    if value is None:
        return "an unknown date"
    return f"{value.day} {value:%B}"


def _tidy(value: float | None) -> float | None:
    if value is None:
        return None
    return round(value, 6)


async def _through(session: AsyncSession, start: date) -> date | None:
    """The last UTC day Microsoft has finished reporting a person's use for."""
    return await session.scalar(
        select(func.max(CreditDayStatus.usage_date)).where(
            CreditDayStatus.report == USER_REPORT,
            CreditDayStatus.complete.is_(True),
            CreditDayStatus.usage_date >= start,
        )
    )


async def _used_by_users(
    session: AsyncSession, user_ids: Sequence[str] | None, start: date, through: date
) -> tuple[float | None, str | None]:
    """Month-to-date consumption, from the per-person daily records.

    ``user_ids`` of ``None`` means everybody who has a record. Per-group records
    are never summed for this: somebody in two of a policy's groups appears in
    both, and adding those up charges them twice.
    """
    def read(chunk: Sequence[str] | None):
        stmt = select(
            func.sum(CreditUserDay.consumed_quantity), func.min(CreditUserDay.unit)
        ).where(CreditUserDay.usage_date >= start, CreditUserDay.usage_date <= through)
        return stmt if chunk is None else stmt.where(CreditUserDay.user_id.in_(chunk))

    if user_ids is not None and not user_ids:
        return 0.0, None
    # A policy's membership can be the whole tenant, which is more people than a
    # single statement may carry parameters for. A sum of sums is the same sum,
    # and the unit is the smallest of the chunks' smallest — the same answer the
    # one read gave, arrived at in pieces.
    chunks: list[Sequence[str] | None] = (
        [None] if user_ids is None else list(in_chunks(user_ids))
    )
    total: float | None = None
    seen_units: list[str] = []
    for chunk in chunks:
        row = (await session.execute(read(chunk))).one()
        if row[0] is not None:
            total = (total or 0.0) + float(row[0])
        if row[1] is not None:
            seen_units.append(row[1])
    return total, (min(seen_units) if seen_units else None)


async def _policy_members(
    session: AsyncSession, policy_ids: Sequence[str]
) -> list[str]:
    """Everybody a selected-groups policy covers, counted once.

    The measured recipe says to sum the policy's *group* records. This product
    sums the policy's *distinct members* instead, which it can do because the
    membership is collected per group and de-duplicated. The two agree whenever
    nobody is in two of that policy's groups, and where somebody is, only this
    one is right.
    """
    if not policy_ids:
        return []
    rows = (
        await session.execute(
            select(CreditPolicyGroupMember.user_id)
            .join(
                CreditPolicyGroup,
                CreditPolicyGroup.group_id == CreditPolicyGroupMember.group_id,
            )
            .where(CreditPolicyGroup.policy_id.in_(list(policy_ids)))
            .distinct()
        )
    ).all()
    return [row[0] for row in rows]


async def _tenant_used(
    session: AsyncSession, start: date, through: date
) -> tuple[float | None, str | None]:
    """The whole tenant's month-to-date use, from the per-service daily records.

    The service report is the one that totals to the tenant, which is why it and
    not the per-person report is used here: a person with no record at all is
    invisible to the per-person report but their service use is not.
    """
    row = (
        await session.execute(
            select(
                func.sum(CreditServiceDay.consumed_quantity),
                func.min(CreditServiceDay.unit),
            ).where(
                CreditServiceDay.usage_date >= start,
                CreditServiceDay.usage_date <= through,
            )
        )
    ).one()
    return (float(row[0]) if row[0] is not None else None), row[1]


def _tightest(
    policies: Sequence[CreditSpendingPolicy], which: str
) -> tuple[float | None, bool | None, str | None, str | None, str | None]:
    """The strictest of the matched policies' limits, and what shape it was in.

    Returns ``(value, unlimited, unit, policy_name, reason)``. When more than
    one policy covers somebody, Microsoft does not publish which wins, so this
    takes the *tightest* limit rather than inventing a precedence rule: the most
    conservative reading of an ambiguity nobody has documented. The ambiguity
    itself is still reported, by ``PolicyMatch.ambiguous``.

    Limits counted in **different units of measure are never compared**: the
    smaller number is not the tighter limit when the two are measuring different
    things. That is answered as "this could not be read", with ``reason`` saying
    why in words, and never as "no limit".
    """
    candidates: list[tuple[float, str | None, str | None]] = []
    saw_unknown = False
    for policy in policies:
        unlimited = getattr(policy, f"{which}_unlimited")
        value = getattr(policy, f"{which}_value")
        unit = getattr(policy, f"{which}_unit")
        if unlimited is None:
            saw_unknown = True
            continue
        if unlimited:
            continue
        if value is None:
            saw_unknown = True
            continue
        candidates.append((float(value), unit, policy.display_name))
    if len({unit for _, unit, _ in candidates if unit is not None}) > 1:
        return None, None, None, None, MIXED_LIMIT_UNITS
    if candidates:
        best = min(candidates, key=lambda candidate: candidate[0])
        return best[0], False, best[1], best[2], None
    if saw_unknown:
        return None, None, None, None, None
    return None, True, None, None, None


async def _pool_limb(session: AsyncSession) -> Limb:
    """Microsoft's own remaining balance for the tenant's prepaid credits.

    Decided from the **balance** report, whose billing-method strings have been
    measured, and not from the spending policy's own ``billingMethods`` field,
    whose vocabulary has not: the live capture recorded that field's shape and
    never its value, so comparing it against a guessed ``"payAsYouGo"`` would be
    this product inventing a vocabulary again. It is stored and not interpreted,
    exactly as a service setting's ``state`` is.

    A tenant with no prepaid credits at all has **no pool limb**, said in words
    (``docs/specs/phase-8-cost-and-value.md`` -> 8c.6) — absent, not infinite.
    """
    balances = {
        row.billing_method: row
        for row in (await session.execute(select(CreditBalance))).scalars()
    }
    if not balances:
        return Limb(
            LIMB_POOL,
            "Credit pool",
            unreadable=True,
            detail=(
                "Microsoft's own credit balance has not been collected yet, so how much is "
                "left in the pool is not known. That is not the same as there being plenty."
            ),
        )
    prepaid = balances.get(BILLING_PREPAID)
    if prepaid is None:
        if BILLING_PAYG in balances:
            return Limb(LIMB_POOL, "Credit pool", absent=True, detail=PAYG_POOL_ABSENT)
        return Limb(
            LIMB_POOL,
            "Credit pool",
            unreadable=True,
            detail=(
                "This tenant is funded by a method this product has not seen before, so "
                "whether it has a pool that can run out is not known."
            ),
        )
    if prepaid.remaining_quantity is None:
        return Limb(
            LIMB_POOL,
            "Credit pool",
            unreadable=True,
            detail=(
                "Microsoft reported the prepaid credits without a remaining figure, so how "
                "much is left in the pool is not known."
            ),
        )
    detail = (
        "What Microsoft says is left in the tenant's prepaid credits. This one figure is "
        "Microsoft's own, not an estimate — but it is shared with everybody else drawing on "
        "the same pool."
    )
    if BILLING_PAYG in balances:
        detail += (
            " This tenant also has pay-as-you-go funding, so some use is billed as it "
            "happens instead of coming out of this pool."
        )
    return Limb(
        LIMB_POOL,
        "Credit pool",
        limit=_tidy(prepaid.purchased_quantity),
        used=_tidy(prepaid.consumed_quantity),
        headroom=_tidy(prepaid.remaining_quantity),
        unit=prepaid.unit,
        as_of=prepaid.provider_as_of,
        detail=detail,
    )


async def _used_per_user(
    session: AsyncSession, user_ids: Sequence[str], start: date, through: date
) -> tuple[dict[str, float], dict[str, str | None]]:
    """Month-to-date consumption for each of several people, in one read.

    A person with no record at all is **absent from the result**, not a zero:
    "they spent nothing" and "nothing has been collected for them" are different
    claims, and the limbs below say different things about each.
    """
    ids = list(dict.fromkeys(user_ids))
    if not ids:
        return {}, {}
    used: dict[str, float] = {}
    units: dict[str, str | None] = {}
    # One read per chunk rather than one for everybody: this is called with every
    # person who has a costed conversation, and a tenant large enough makes that
    # list longer than a single statement may carry parameters for. Each person's
    # rows land wholly inside one chunk, so the grouped totals are unaffected.
    for chunk in in_chunks(ids):
        rows = (
            await session.execute(
                select(
                    CreditUserDay.user_id,
                    func.sum(CreditUserDay.consumed_quantity),
                    func.min(CreditUserDay.unit),
                )
                .where(
                    CreditUserDay.usage_date >= start,
                    CreditUserDay.usage_date <= through,
                    CreditUserDay.user_id.in_(chunk),
                )
                .group_by(CreditUserDay.user_id)
            )
        ).all()
        used.update({row[0]: float(row[1]) for row in rows if row[1] is not None})
        units.update({row[0]: row[2] for row in rows})
    return used, units


@dataclass(frozen=True)
class _Audience:
    """Everybody one set of spending policies covers, and what they have used."""

    members: tuple[str, ...]
    used: float | None
    unit: str | None


class _Reads:
    """The reads everybody in a batch shares, each taken once.

    The tenant's own use, the credit pool, and what a given set of policies has
    used are the same figures for every person being asked about, so they are
    read once and handed round. That is what makes a remaining figure per person
    affordable for a whole organisation: the cost of the answer grows with the
    number of *spending policies*, which is small, and not with the number of
    people, which is not.
    """

    def __init__(self, session: AsyncSession, start: date, through: date) -> None:
        self._session = session
        self._start = start
        self._through = through
        self._tenant: tuple[float | None, str | None] | None = None
        self._covered: float | None = None
        self._audiences: dict[frozenset[str], _Audience] = {}

    async def tenant(self) -> tuple[float | None, str | None]:
        if self._tenant is None:
            self._tenant = await _tenant_used(self._session, self._start, self._through)
        return self._tenant

    async def covered(self) -> float:
        if self._covered is None:
            self._covered = await _selected_groups_consumption(
                self._session, self._start, self._through
            )
        return self._covered

    async def audience(self, policy_ids: Sequence[str]) -> _Audience:
        key = frozenset(policy_ids)
        found = self._audiences.get(key)
        if found is None:
            members = await _policy_members(self._session, sorted(key))
            used, unit = await _used_by_users(
                self._session, members, self._start, self._through
            )
            found = _Audience(tuple(members), used, unit)
            self._audiences[key] = found
        return found


def _personal_limb(
    match: PolicyMatch,
    policies: Sequence[CreditSpendingPolicy],
    used_person: float | None,
    person_unit: str | None,
    start: date,
    through: date,
) -> Limb:
    """The policy's limit on one person, less what that person has used."""
    limit, unlimited, limit_unit, named, reason = _tightest(policies, "per_user_limit")
    if match.basis == BASIS_NONE or not policies:
        return Limb(
            LIMB_PERSONAL,
            "Their own limit",
            used=_tidy(used_person),
            unit=person_unit,
            absent=True,
            detail=match.detail,
        )
    if unlimited is None:
        return Limb(
            LIMB_PERSONAL,
            "Their own limit",
            used=_tidy(used_person),
            unit=person_unit,
            unreadable=True,
            detail=reason or (
                "The per-person limit on this policy came back in a shape this product has "
                "not seen before, so it is not being read as a number."
            ),
        )
    if unlimited:
        return Limb(
            LIMB_PERSONAL,
            "Their own limit",
            used=_tidy(used_person),
            unit=person_unit,
            absent=True,
            detail=(
                f"{named or 'Their spending policy'} sets no limit on one person, so only "
                "the limits below can run out."
            ),
        )
    return Limb(
        LIMB_PERSONAL,
        "Their own limit",
        limit=_tidy(limit),
        used=_tidy(used_person or 0.0),
        headroom=_tidy((limit or 0.0) - (used_person or 0.0)),
        unit=limit_unit or person_unit,
        as_of=through,
        detail=(
            f"The per-person limit on {named or 'their spending policy'}, less what "
            f"they have used since {_say(start)}."
        ),
    )


def _combine(
    limbs: Sequence[Limb],
    match: PolicyMatch,
    start: date,
    through: date,
) -> Headroom:
    """The smallest limit that could run out, and which one it was."""
    notes: list[str] = [TODAY_MISSING]
    if match.ambiguous:
        notes.append(
            "More than one spending policy covers this person and Microsoft does not publish "
            "which one wins, so the tightest of their limits is the one used here."
        )

    live = [limb for limb in limbs if limb.headroom is not None]
    unit = next((limb.unit for limb in live if limb.unit), None)
    comparable = [limb for limb in live if limb.unit is None or limb.unit == unit]
    if len(comparable) != len(live):
        notes.append(
            "One of these limits is counted in a different unit of measure, so it is shown "
            "but not compared against the others."
        )

    if not comparable:
        return Headroom(
            remaining=None,
            unit=unit,
            binds=None,
            limbs=tuple(limbs),
            period_start=start,
            through=through,
            policy=match,
            detail=(
                "No limit that could run out has been collected for this person, so there is "
                "no remaining figure to show. Their use is still counted."
            ),
            notes=tuple(notes),
        )

    # ``comparable`` only holds limbs that have a headroom, so the fallback in
    # the key is for the type checker and never fires on a real ``None``.
    binding = min(comparable, key=lambda limb: limb.headroom or 0.0)
    return Headroom(
        remaining=_tidy(binding.headroom),
        unit=binding.unit or unit,
        binds=binding.kind,
        limbs=tuple(limbs),
        period_start=start,
        through=through,
        policy=match,
        detail=(
            f"An estimate. The limit that runs out first is {binding.label.lower()}, counted "
            f"from {_say(start)} to {_say(through)} — the last day Microsoft has finished "
            "reporting."
        ),
        notes=tuple(notes),
    )


async def headroom_for_users(
    session: AsyncSession,
    user_ids: Sequence[str],
    *,
    now: datetime | None = None,
    service_id: str | None = None,
) -> dict[str, Headroom]:
    """What each of ``user_ids`` has left this month, and which limit says so.

    One answer per person, in a number of reads that does not grow with the
    number of people: the organisation view shows this figure for everybody at
    once, and a query per person would make a 20,000-person tenant unanswerable
    (the same constraint the collector is built around).
    """
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    start = _month_start(now)
    ids = list(dict.fromkeys(user_ids))
    if not ids:
        return {}
    through = await _through(session, start)
    matches = await policies_for_users(session, ids, service_id=service_id)

    if through is None:
        return {
            user_id: Headroom(
                remaining=None,
                unit=None,
                binds=None,
                limbs=(),
                period_start=start,
                through=None,
                policy=matches[user_id],
                detail=(
                    "Microsoft has not finished reporting any day of this month yet, so there "
                    "is nothing to work a remaining figure out from."
                ),
            )
            for user_id in ids
        }

    wanted = sorted({pid for match in matches.values() for pid in match.policy_ids})
    by_id: dict[str, CreditSpendingPolicy] = {}
    if wanted:
        by_id = {
            policy.policy_id: policy
            for policy in (
                await session.execute(
                    select(CreditSpendingPolicy).where(
                        CreditSpendingPolicy.policy_id.in_(wanted)
                    )
                )
            ).scalars()
        }
    used_by_user, unit_by_user = await _used_per_user(session, ids, start, through)
    # One pool for the whole tenant, so one read for the whole batch.
    pool = await _pool_limb(session)
    reads = _Reads(session, start, through)

    out: dict[str, Headroom] = {}
    for user_id in ids:
        match = matches[user_id]
        policies = [by_id[pid] for pid in match.policy_ids if pid in by_id]
        limbs = [
            _personal_limb(
                match,
                policies,
                used_by_user.get(user_id),
                unit_by_user.get(user_id),
                start,
                through,
            ),
            await _policy_limb(match, policies, start, through, reads),
            pool,
        ]
        out[user_id] = _combine(limbs, match, start, through)
    return out


async def headroom_for_user(
    session: AsyncSession,
    user_id: str,
    *,
    now: datetime | None = None,
    service_id: str | None = None,
) -> Headroom:
    """What ``user_id`` has left this month, and which limit binds them."""
    found = await headroom_for_users(
        session, [user_id], now=now, service_id=service_id
    )
    return found[user_id]


async def _policy_limb(
    match: PolicyMatch,
    policies: Sequence[CreditSpendingPolicy],
    start: date,
    through: date,
    reads: _Reads,
) -> Limb:
    """The limit on the whole policy, less what its whole audience has used."""
    limit, unlimited, limit_unit, named, reason = _tightest(policies, "period_limit")
    label = "Their policy's limit"
    if not policies:
        return Limb(LIMB_POLICY, label, absent=True, detail=match.detail)
    if unlimited is None:
        return Limb(
            LIMB_POLICY,
            label,
            unreadable=True,
            detail=reason or (
                "The limit on this policy came back in a shape this product has not seen "
                "before, so it is not being read as a number."
            ),
        )
    if unlimited:
        return Limb(
            LIMB_POLICY,
            label,
            absent=True,
            detail=(
                f"{named or 'Their spending policy'} sets no limit for the period, so it "
                "cannot run out."
            ),
        )

    if match.basis == BASIS_ALL_USERS:
        # Microsoft publishes no consumption figure for an all-users policy's
        # audience, so it is the tenant's total less what the policies that name
        # their own groups have used. That is a subtraction, not a reading, and
        # it is labelled inferred wherever it appears (8c.5).
        tenant, tenant_unit = await reads.tenant()
        covered = await reads.covered()
        if tenant is None:
            return Limb(
                LIMB_POLICY,
                label,
                limit=_tidy(limit),
                unit=limit_unit,
                unreadable=True,
                inferred=True,
                detail=(
                    "Working out what the all-users policy has used needs the tenant's own "
                    "total, and that has not been collected for this month yet."
                ),
            )
        used = max(0.0, tenant - covered)
        return Limb(
            LIMB_POLICY,
            label,
            limit=_tidy(limit),
            used=_tidy(used),
            headroom=_tidy((limit or 0.0) - used),
            unit=limit_unit or tenant_unit,
            as_of=through,
            inferred=True,
            detail=(
                "Inferred, not read: Microsoft does not report what an all-users policy has "
                "used, so this is the whole tenant's use less what the policies covering named "
                "groups have used."
            ),
        )

    audience = await reads.audience([p.policy_id for p in policies])
    members, used, used_unit = audience.members, audience.used, audience.unit
    return Limb(
        LIMB_POLICY,
        label,
        limit=_tidy(limit),
        used=_tidy(used or 0.0),
        headroom=_tidy((limit or 0.0) - (used or 0.0)),
        unit=limit_unit or used_unit,
        as_of=through,
        detail=(
            f"The limit on {named or 'their spending policy'} for this period, less what "
            f"everyone it covers ({len(members)} "
            f"{'person' if len(members) == 1 else 'people'}) has used since {_say(start)}."
        ),
    )


async def _selected_groups_consumption(
    session: AsyncSession, start: date, through: date
) -> float:
    """What every policy naming its own groups has used, counted once each."""
    policy_ids = [
        row[0]
        for row in (
            await session.execute(
                select(CreditSpendingPolicy.policy_id).where(
                    CreditSpendingPolicy.audience == AUDIENCE_SELECTED_GROUPS
                )
            )
        ).all()
    ]
    members = await _policy_members(session, policy_ids)
    if not members:
        return 0.0
    used, _ = await _used_by_users(session, members, start, through)
    return used or 0.0
