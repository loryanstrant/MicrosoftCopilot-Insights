"""Copilot Credits, read from Microsoft Graph instead of an uploaded export.

Six reads, in this order: the tenant balance, the funding split for every month
the window touches, then per-day service, per-person and per-group usage, and
finally the per-person detail that carries session times.

Three things shape the whole module, and all three are measured rather than
assumed (``docs/sources/copilot-credits.md`` is the contract, written from a
live tenant):

* **It throttles on rate, not concurrency.** Ten concurrent workers had 99 of
  150 calls refused inside 1.4 seconds. So this collector gets its own client at
  one request at a time with half a second between them, and never borrows the
  shared ingest client's fifteen slots.
* **An empty answer and a missing answer are different facts.** A list report
  that paged to the end with no rows is a zero. A ``404 usageDataUnavailable``
  is *no data* and is never written as a zero. A read that failed is neither. All
  three are recorded in ``credit_day_status``, one row per report per day, which
  is what lets a page say "nothing was spent" rather than showing a blank that
  could mean anything.
* **Microsoft revises completed days.** Every reading is stored with its fetch
  time and the latest wins; the trailing seven days are re-read once a day, and
  a day whose read failed is retried on the next run whether or not a day has
  passed.

What this never does: sum the per-group figures to a tenant total (a person in
two policy groups is in both), compute a remaining figure as purchased minus
consumed, take overage from anywhere but the funding report, or invent a
timestamp for a report that came without one.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.models import (
    AppConfig,
    CreditBalance,
    CreditDayStatus,
    CreditFundingMonth,
    CreditGroupDay,
    CreditServiceDay,
    CreditSession,
    CreditUserDay,
    CreditUserService,
    IngestState,
    JobRun,
)
from shared.crypto import decrypt
from shared.diagnostics import safe_error
from shared.upsert import bulk_upsert
from worker.graph import NO_USAGE_DATA, GraphAuth, GraphClient, GraphError
from worker.ingest import IngestError, SessionFactory

logger = logging.getLogger("worker.credits")

#: The unit every credit figure is expected to be in. The only provider string
#: this module checks at all (contract → *Rule 2*): everything else —
#: ``billingMethod``, ``fundingClass``, ``serviceId`` — is stored verbatim as a
#: key, because an unrecognised one is a tenant this product has not seen yet
#: and not an error. An unexpected unit is different: a figure in some other unit
#: added to credits would be wrong arithmetic, so the row is marked partial and
#: the unit kept as returned.
CREDIT_UNIT = "copilotCredit"
#: How many completed days are re-read. Microsoft revises completed days, so the
#: trailing window is read again rather than trusted once.
RE_READ_DAYS = 7
#: How long before the whole trailing window is read again. The collector runs
#: hourly; a day that is new, or whose last read failed or was partial, is picked
#: up on every run, and the full seven-day sweep happens once a day as the
#: contract's *Rule 4* asks.
RESWEEP_AFTER = timedelta(hours=20)
#: How many (person, day) pairs get the per-person detail read in one run. This
#: is the only read that costs a call per person — three, in fact: the root, its
#: services and its sessions — so it is bounded, newest day first and biggest
#: spender first, and the run records who it reached and who it did not. A tenant
#: of 20,000 people must not become 20,000 requests.
DETAIL_PEOPLE_CAP = 40
#: Watermark keys in ``ingest_state``. Per report, plus the sweep clock.
WATERMARK_PREFIX = "credits:"
RESWEEP_KEY = "credits:resweep"
#: Pages of 100 bounded by the client's own credits page limit. A read that comes
#: back with exactly that many rows cannot be called complete: the bound may have
#: cut it short, and "not seen" is never "there is no more".
_PAGE_SIZE = 100
_PAGE_BOUND = 20 * _PAGE_SIZE


def build_credits_client(config: AppConfig) -> GraphClient:
    """A Graph client paced for the credits API: one call at a time, two a second.

    Deliberately not :func:`worker.ingest.build_graph_client`, which hands out
    fifteen concurrent slots. That setting is right for the directory and wrong
    here, and sharing one client would mean the credits reads inherit whatever
    the directory needs next.
    """
    if not (config.tenant_id and config.client_id and config.client_secret_encrypted):
        raise IngestError("Graph credentials are not fully configured.")
    auth = GraphAuth(config.tenant_id, config.client_id, decrypt(config.client_secret_encrypted))
    return GraphClient(auth, concurrency=1, min_interval=0.5)


# --- reading one value out of a provider row ---------------------------------
def _quantity(row: dict[str, Any], key: str = "consumedQuantity") -> float | None:
    """A quantity as a number, or ``None`` when the row does not carry one.

    Absent is not zero. Pay-as-you-go comes back with a consumed figure and no
    purchased or remaining at all, and writing those as zeroes would say the
    tenant has nothing left when the truth is that the question does not apply.
    """
    value = row.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _unit(row: dict[str, Any]) -> tuple[str | None, bool, str | None]:
    """The row's unit, whether that makes the reading partial, and why.

    Contract → *Rule 2*: the unit is the one provider string that is checked, and
    an unknown one marks the reading partial instead of being treated as credits.
    """
    unit = row.get("unit")
    unit = unit if isinstance(unit, str) and unit else None
    if unit is None:
        return None, True, "The provider returned no unit for this figure."
    if unit != CREDIT_UNIT:
        return unit, True, f"The unit was {unit!r}, not {CREDIT_UNIT!r}, so this is not counted as credits."
    return unit, False, None


def _when(value: Any) -> datetime | None:
    """An ISO-8601 timestamp from the provider, or ``None``.

    ``None`` for anything unparseable, and nothing is substituted: a report with
    no timestamp of its own gets none invented for it (contract → *Rule 3*).
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _data_status(row: dict[str, Any], *keys: str) -> datetime | None:
    """Microsoft's own watermark for a payload, from its ``dataStatus``.

    The field is named differently per report — ``lastModifiedDateTime`` on the
    balance, ``latestSourceDateTime`` on funding and user detail — so the caller
    names the ones that apply rather than this guessing.
    """
    status = row.get("dataStatus")
    if not isinstance(status, dict):
        return None
    for key in keys:
        found = _when(status.get(key))
        if found is not None:
            return found
    return None


def _no_usage_data(exc: GraphError) -> bool:
    """Is this Microsoft saying "the source reported no usage for that"?

    A ``404`` carrying ``usageDataUnavailable``. Read off the error's own codes
    and never matched in a message string, because the same status on these APIs
    also means "that endpoint does not exist".
    """
    return exc.status_code == 404 and NO_USAGE_DATA in (exc.code, exc.inner_code)


def _detail_window(day: date) -> tuple[datetime, datetime, str | None]:
    """The per-person detail window for one completed UTC day, and any caveat.

    Normally the whole day, half-open. On the last day of a month the end is
    pulled back a second, because the API rejects a window that crosses a UTC
    month and ``[1st 00:00)`` of the next month is unverified as "not crossing".
    The second that costs is stated rather than quietly dropped.
    """
    start = datetime.combine(day, time.min, tzinfo=timezone.utc)
    after = day + timedelta(days=1)
    if after.month != day.month:
        return (
            start,
            datetime.combine(day, time(23, 59, 59), tzinfo=timezone.utc),
            "The window stops a second before midnight: the API rejects a detail "
            "window that crosses a UTC month.",
        )
    return start, datetime.combine(after, time.min, tzinfo=timezone.utc), None


# --- what to read this run ---------------------------------------------------
def _completed_days(now: datetime, days: int) -> list[date]:
    """The last ``days`` completed UTC days, newest first.

    Today is excluded: the daily reports refuse it, and a part-day figure stored
    as a day's total would be wrong twice over.
    """
    yesterday = now.astimezone(timezone.utc).date() - timedelta(days=1)
    return [yesterday - timedelta(days=i) for i in range(max(1, days))]


async def _days_to_read(
    session: AsyncSession, report: str, window: list[date], *, deep: bool
) -> list[date]:
    """Which of ``window`` this run reads for ``report``.

    Everything, on the daily sweep. Otherwise only the days that are not already
    recorded complete — a day that has just appeared, and any day whose last read
    failed, was cut short by the page bound, or came back as no data at all.
    """
    if deep:
        return window
    done = set(
        (
            await session.execute(
                select(CreditDayStatus.usage_date).where(
                    CreditDayStatus.report == report,
                    CreditDayStatus.usage_date.in_(window),
                    CreditDayStatus.complete.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    return [d for d in window if d not in done]


async def _status(session: AsyncSession, rows: list[dict[str, Any]]) -> None:
    """Record how each report/day read went, whether or not it brought rows."""
    if not rows:
        return
    await bulk_upsert(
        session,
        CreditDayStatus,
        rows,
        index_elements=["report", "usage_date"],
        update_keys=[
            "complete",
            "rows",
            "data_unavailable",
            "error",
            "note",
            "provider_as_of",
            "fetched_at",
        ],
    )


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


# --- how a run with some refusals in it is recorded --------------------------
#: The counters that are rows this run actually wrote. "Nothing came back" for a
#: credits run means not one of these moved.
#:
#: A run that was refused the balance but stored eight months of funding is not
#: a failure: the figures are sitting on the Credits page, so Run history saying
#: "Failed" against them sends somebody looking for data that is already there.
#: It is a ``partial``, the same three outcomes ``worker/costs.py`` uses when one
#: subscription of several is refused.
#:
#: ``no_data_days`` is deliberately not counted here. A ``404
#: usageDataUnavailable`` is Microsoft saying there was no usage, not a refusal,
#: and :func:`_no_usage_data` already keeps it out of ``errors`` — so a run that
#: only met those is a plain success and never reaches this function
#: (``docs/sources/copilot-credits.md`` → *Rules to carry over*).
#: ``detail_people`` is deliberately not one of them, and it is the subtle one.
#: It counts people whose *root* detail read came back, and it is incremented
#: before the two breakdown reads that actually produce rows — so a run refused
#: everything except those root reads would report "Partly done" having stored
#: nothing at all. That is this same misleading-status bug inverted, which is why
#: every name below is a ``bulk_upsert`` return value: a count of rows written,
#: never of calls answered.
_STORED_COUNTERS = (
    "balance_rows",
    "funding_rows",
    "service_rows",
    "user_rows",
    "group_rows",
    "detail_services",
    "detail_sessions",
)


def _run_status(stats: dict[str, Any], errors: list[str]) -> str:
    """Three outcomes for a credits run, not two."""
    if not errors:
        return "success"
    stored = sum(int(stats.get(key) or 0) for key in _STORED_COUNTERS)
    return "partial" if stored else "failed"


# --- the collector -----------------------------------------------------------
async def collect_credits(
    session_factory: SessionFactory,
    *,
    job_name: str = "credits",
    client: Any = None,
    now: datetime | None = None,
    days: int = RE_READ_DAYS,
    detail_cap: int = DETAIL_PEOPLE_CAP,
) -> dict[str, Any]:
    """Read every working credits report and store it.

    Takes a session factory and opens short sessions of its own, like the other
    collectors: a run is dozens of paced requests over a minute or two, and
    holding one transaction open across all of it would park a connection for the
    whole run.

    One endpoint failing never retires another's data. Each read is caught where
    it happens and written to ``credit_day_status`` and to the run's statistics —
    there is no upload fallback, so a failed read has to be visible as a failed
    read rather than as a page of zeroes. What the run itself is called depends
    on how much survived: see :func:`_run_status`.
    """
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    async with session_factory() as session:
        cfg = await session.get(AppConfig, 1)
        if cfg is None or not (cfg.tenant_id and cfg.client_id and cfg.client_secret_encrypted):
            return {"skipped": "Graph credentials are not configured."}
        last_sweep = await session.scalar(
            select(IngestState.watermark).where(IngestState.key == RESWEEP_KEY)
        )
        job = JobRun(job_name=job_name, status="running")
        session.add(job)
        await session.commit()
        job_id = job.id

    if last_sweep is not None and last_sweep.tzinfo is None:
        last_sweep = last_sweep.replace(tzinfo=timezone.utc)
    deep = last_sweep is None or (now - last_sweep) >= RESWEEP_AFTER
    window = _completed_days(now, days)
    errors: list[str] = []
    stats: dict[str, Any] = {
        "window_days": len(window),
        "full_sweep": deep,
        "balance_rows": 0,
        "funding_rows": 0,
        "service_rows": 0,
        "user_rows": 0,
        "group_rows": 0,
        "detail_people": 0,
        "detail_people_skipped": 0,
        "detail_services": 0,
        "detail_sessions": 0,
        "no_data_days": 0,
    }
    owns = client is None
    try:
        if owns:
            client = build_credits_client(cfg)
        await _collect_balance(session_factory, client, now, stats, errors)
        await _collect_funding(session_factory, client, now, window, stats, errors)
        await _collect_days(session_factory, client, now, window, deep, stats, errors)
        await _collect_detail(
            session_factory, client, now, window, deep, detail_cap, stats, errors
        )
        if deep:
            async with session_factory() as session:
                await _watermark(
                    session, RESWEEP_KEY, when=now, status="ok", detail={"days": len(window)}
                )
                await session.commit()
        if errors:
            stats["errors"] = errors
        async with session_factory() as session:
            job = await session.get(JobRun, job_id)
            job.status = _run_status(stats, errors)
            if errors:
                stats["error"] = errors[0]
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


async def _collect_balance(
    session_factory: SessionFactory,
    client: Any,
    now: datetime,
    stats: dict[str, Any],
    errors: list[str],
) -> None:
    """The tenant balance, one row per billing method.

    ``remainingQuantity`` is stored as Microsoft returned it and never derived
    from the other two (contract → *Rule 1*). A failed read leaves the previous
    balance exactly where it is, carrying its own watermark: a stale figure
    labelled with its real age is worth more than a blank.
    """
    try:
        found = await client.get_tenant_credit_balance()
    except GraphError as exc:  # noqa: BLE001 - one endpoint never retires another's
        errors.append(f"getTenantCreditBalance: {_describe(exc)}")
        logger.warning("Credit balance read failed: %s", exc)
        return
    rows: list[dict[str, Any]] = []
    for row in found:
        method = row.get("billingMethod")
        if not isinstance(method, str) or not method:
            continue
        unit, partial, note = _unit(row)
        rows.append(
            {
                "billing_method": method,
                "purchased_quantity": _quantity(row, "purchasedQuantity"),
                "consumed_quantity": _quantity(row, "consumedQuantity"),
                "remaining_quantity": _quantity(row, "remainingQuantity"),
                "unit": unit,
                "provider_as_of": _data_status(row, "lastModifiedDateTime", "latestSourceDateTime"),
                "fetched_at": now,
                "partial": partial,
                "note": note,
            }
        )
    async with session_factory() as session:
        stats["balance_rows"] = await bulk_upsert(
            session,
            CreditBalance,
            rows,
            index_elements=["billing_method"],
            update_keys=[
                "purchased_quantity",
                "consumed_quantity",
                "remaining_quantity",
                "unit",
                "provider_as_of",
                "fetched_at",
                "partial",
                "note",
            ],
        )
        await _watermark(session, f"{WATERMARK_PREFIX}balance", when=now, status="ok",
                         detail={"methods": [r["billing_method"] for r in rows]})
        await session.commit()


async def _collect_funding(
    session_factory: SessionFactory,
    client: Any,
    now: datetime,
    window: list[date],
    stats: dict[str, Any],
    errors: list[str],
) -> None:
    """The funding split for every month the window touches.

    This is the only report that shows **overage**, and the only place it is ever
    read from: the daily service, user and group reports count prepaid and
    pay-as-you-go consumption and exclude unbilled overage entirely, so deriving
    it from them would invent money (contract → *Rule 9*).
    """
    months = sorted({day.strftime("%Y-%m") for day in window}, reverse=True)
    status_rows: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    for month in months:
        first = datetime.strptime(f"{month}-01", "%Y-%m-%d").date()
        try:
            found = await client.get_funding_usage(month)
        except GraphError as exc:  # noqa: BLE001 - per month, so one bad month isn't all
            unavailable = _no_usage_data(exc)
            if not unavailable:
                errors.append(f"fundingUsageRecords {month}: {_describe(exc)}")
                logger.warning("Funding read failed for %s: %s", month, exc)
            else:
                stats["no_data_days"] += 1
            status_rows.append(
                {
                    "report": "funding",
                    "usage_date": first,
                    "complete": False,
                    "rows": 0,
                    "data_unavailable": unavailable,
                    "error": None if unavailable else _describe(exc),
                    "note": None,
                    "provider_as_of": None,
                    "fetched_at": now,
                }
            )
            continue
        watermark: datetime | None = None
        for row in found:
            funding_class = row.get("fundingClass") or row.get("id")
            if not isinstance(funding_class, str) or not funding_class:
                continue
            unit, partial, note = _unit(row)
            as_of = _data_status(row, "latestSourceDateTime", "lastModifiedDateTime")
            watermark = max(watermark, as_of) if watermark and as_of else (watermark or as_of)
            rows.append(
                {
                    "period_month": month,
                    "funding_class": funding_class,
                    "consumed_quantity": _quantity(row),
                    "unit": unit,
                    "provider_as_of": as_of,
                    "fetched_at": now,
                    "partial": partial,
                    "note": note,
                }
            )
        status_rows.append(
            {
                "report": "funding",
                "usage_date": first,
                "complete": True,
                "rows": len(found),
                "data_unavailable": False,
                "error": None,
                "note": None,
                "provider_as_of": watermark,
                "fetched_at": now,
            }
        )
    async with session_factory() as session:
        stats["funding_rows"] = await bulk_upsert(
            session,
            CreditFundingMonth,
            rows,
            index_elements=["period_month", "funding_class"],
            update_keys=["consumed_quantity", "unit", "provider_as_of", "fetched_at", "partial", "note"],
        )
        await _status(session, status_rows)
        await _watermark(session, f"{WATERMARK_PREFIX}funding", when=now, status="ok",
                         detail={"months": months})
        await session.commit()


#: The three daily list reports, and how each one names its subject. The model,
#: the subject field and the report name travel together so a new report is one
#: entry rather than a third copy of the same loop — but nothing is shared with
#: the per-person detail, whose ``/services`` rows call the service ``id``
#: instead of ``serviceId``. Measured, and the reason there is no common parser.
_DAILY_REPORTS: tuple[tuple[str, str, str, type, str], ...] = (
    ("service", "iter_service_usage", "serviceId", CreditServiceDay, "service_id"),
    ("user", "iter_user_usage", "userId", CreditUserDay, "user_id"),
    ("group", "iter_group_usage", "groupId", CreditGroupDay, "group_id"),
)


async def _collect_days(
    session_factory: SessionFactory,
    client: Any,
    now: datetime,
    window: list[date],
    deep: bool,
    stats: dict[str, Any],
    errors: list[str],
) -> None:
    """Per-service, per-person and per-group usage, a completed day at a time.

    The per-group figures are stored and never added up. They cover the audiences
    of selected-groups spending policies, not the tenant, and a person in two of
    those groups appears in both — so a sum of them is not a tenant total and a
    test in ``tests/test_credits.py`` holds this module to that.
    """
    for report, method, subject_field, model, subject_column in _DAILY_REPORTS:
        async with session_factory() as session:
            due = await _days_to_read(session, report, window, deep=deep)
        status_rows: list[dict[str, Any]] = []
        rows: list[dict[str, Any]] = []
        for day in due:
            try:
                found = [row async for row in getattr(client, method)(day)]
            except GraphError as exc:  # noqa: BLE001 - per day, per report
                unavailable = _no_usage_data(exc)
                if not unavailable:
                    errors.append(f"{report}UsageRecords {day.isoformat()}: {_describe(exc)}")
                    logger.warning("%s usage read failed for %s: %s", report, day, exc)
                else:
                    stats["no_data_days"] += 1
                status_rows.append(
                    {
                        "report": report,
                        "usage_date": day,
                        "complete": False,
                        "rows": 0,
                        "data_unavailable": unavailable,
                        "error": None if unavailable else _describe(exc),
                        "note": None,
                        "provider_as_of": None,
                        "fetched_at": now,
                    }
                )
                continue
            for row in found:
                subject = row.get(subject_field)
                if not isinstance(subject, str) or not subject:
                    continue
                unit, partial, note = _unit(row)
                item: dict[str, Any] = {
                    "usage_date": day,
                    subject_column: subject,
                    "consumed_quantity": _quantity(row),
                    "unit": unit,
                    "fetched_at": now,
                    "partial": partial,
                    "note": note,
                }
                if report != "service":
                    count = row.get("sessionCount")
                    item["session_count"] = int(count) if isinstance(count, int) else None
                rows.append(item)
            # A walk that came back with exactly the page bound's worth of rows
            # may have been cut short, so it is not called complete. The figures
            # it did bring are still stored; only the claim "that was all of it"
            # is withheld.
            bounded = len(found) >= _PAGE_BOUND
            status_rows.append(
                {
                    "report": report,
                    "usage_date": day,
                    "complete": not bounded,
                    "rows": len(found),
                    "data_unavailable": False,
                    "error": (
                        f"Stopped at the {_PAGE_BOUND}-row paging bound; there may be more."
                        if bounded
                        else None
                    ),
                    "note": None,
                    "provider_as_of": None,
                    "fetched_at": now,
                }
            )
        update_keys = ["consumed_quantity", "unit", "fetched_at", "partial", "note"]
        if report != "service":
            update_keys.append("session_count")
        async with session_factory() as session:
            stats[f"{report}_rows"] = await bulk_upsert(
                session,
                model,
                rows,
                index_elements=["usage_date", subject_column],
                update_keys=update_keys,
            )
            await _status(session, status_rows)
            if due:
                await _watermark(
                    session,
                    f"{WATERMARK_PREFIX}{report}",
                    when=datetime.combine(max(due), time.min, tzinfo=timezone.utc),
                    status="ok",
                    detail={"days": len(due), "rows": len(rows)},
                )
            await session.commit()


async def _collect_detail(
    session_factory: SessionFactory,
    client: Any,
    now: datetime,
    window: list[date],
    deep: bool,
    detail_cap: int,
    stats: dict[str, Any],
    errors: list[str],
) -> None:
    """Per-person detail: what they spent it on, and when the sessions ran.

    Bounded, because this is the one read that costs calls per person — three of
    them. Only people who actually consumed credits are read, newest day first
    and biggest spender first, up to ``detail_cap`` people-days; the run records
    how many it reached and how many it left. The session times are what phase 8c
    matches a Cowork task to. ``sourceSessionId`` is stored and never joined on:
    eighteen sessions were checked against seven candidate identifiers in the
    interaction history and the audit records, and it matched none of them.
    """
    if not window:
        return
    async with session_factory() as session:
        candidates = (
            await session.execute(
                select(CreditUserDay.usage_date, CreditUserDay.user_id)
                .where(
                    CreditUserDay.usage_date.in_(window),
                    CreditUserDay.consumed_quantity.is_not(None),
                    CreditUserDay.consumed_quantity > 0,
                )
                .order_by(
                    CreditUserDay.usage_date.desc(), CreditUserDay.consumed_quantity.desc()
                )
            )
        ).all()
        if not deep:
            # Between the daily sweeps, the people-days nothing has been read
            # for yet go first, so an hourly run works through the backlog
            # instead of re-reading the same top spenders and never reaching
            # anybody else. The daily sweep uses the plain ranking, which is
            # what picks up a revision. (A person-day that answers "no detail"
            # every time keeps its place in the queue; that only crowds the cap
            # if the detail endpoint is broadly unavailable, which is visible in
            # Run history in its own right.)
            already = {
                tuple(row)
                for row in (
                    await session.execute(
                        select(CreditUserService.usage_date, CreditUserService.user_id).where(
                            CreditUserService.usage_date.in_(window)
                        )
                    )
                ).all()
            }
            if already:
                candidates = [c for c in candidates if tuple(c) not in already] + [
                    c for c in candidates if tuple(c) in already
                ]
    stats["detail_people_skipped"] = max(0, len(candidates) - max(detail_cap, 0))
    if detail_cap <= 0:
        # Switched off. The count above still says how many were eligible, so
        # Run history reads "none of 14" rather than "nothing to do".
        return
    services: list[dict[str, Any]] = []
    sessions: list[dict[str, Any]] = []
    status_rows: dict[date, dict[str, Any]] = {}
    for day, user_id in candidates[:detail_cap]:
        start, end, caveat = _detail_window(day)
        status = status_rows.setdefault(
            day,
            {
                "report": "user_detail",
                "usage_date": day,
                "complete": True,
                "rows": 0,
                "data_unavailable": False,
                "error": None,
                "note": caveat,
                "provider_as_of": None,
                "fetched_at": now,
            },
        )
        try:
            root = await client.get_user_usage_detail(user_id, start, end)
        except GraphError as exc:  # noqa: BLE001 - per person, per day
            if _no_usage_data(exc):
                # Nothing to detail for that person on that day. Not a failure,
                # and not a zero either: the processed day record is the figure.
                continue
            errors.append(f"userUsageDetails {user_id[:8]}… {day.isoformat()}: {_describe(exc)}")
            logger.warning("User detail read failed for %s on %s: %s", user_id, day, exc)
            status["complete"] = False
            status["error"] = _describe(exc)
            continue
        as_of = _data_status(root, "latestSourceDateTime", "lastModifiedDateTime")
        if as_of is not None:
            known = status["provider_as_of"]
            status["provider_as_of"] = max(known, as_of) if known else as_of
        stats["detail_people"] += 1
        status["rows"] += 1
        try:
            found_services = [row async for row in client.iter_user_detail_services(user_id, start, end)]
            found_sessions = [row async for row in client.iter_user_detail_sessions(user_id, start, end)]
        except GraphError as exc:  # noqa: BLE001
            errors.append(f"userUsageDetails breakdown {user_id[:8]}… {day.isoformat()}: {_describe(exc)}")
            logger.warning("User detail breakdown failed for %s on %s: %s", user_id, day, exc)
            status["complete"] = False
            status["error"] = _describe(exc)
            continue
        for row in found_services:
            # ``id``, not ``serviceId``: the detail report names the service
            # differently from the daily one. Measured, not assumed.
            service_id = row.get("id")
            if not isinstance(service_id, str) or not service_id:
                continue
            unit, partial, note = _unit(row)
            services.append(
                {
                    "usage_date": day,
                    "user_id": user_id,
                    "service_id": service_id,
                    "consumed_quantity": _quantity(row),
                    "unit": unit,
                    "fetched_at": now,
                    "partial": partial,
                    "note": note,
                }
            )
        for row in found_sessions:
            session_id = row.get("id")
            if not isinstance(session_id, str) or not session_id:
                continue
            unit, partial, note = _unit(row)
            sessions.append(
                {
                    "session_id": session_id,
                    "user_id": user_id,
                    "source_session_id": row.get("sourceSessionId")
                    if isinstance(row.get("sourceSessionId"), str)
                    else None,
                    "started_at": _when(row.get("firstActivityDateTime")),
                    "ended_at": _when(row.get("lastActivityDateTime")),
                    "consumed_quantity": _quantity(row),
                    "unit": unit,
                    "usage_date": day,
                    "fetched_at": now,
                    "partial": partial,
                    "note": note,
                }
            )
    async with session_factory() as session:
        # Counted from what was written rather than from what came back, for the
        # reason recorded at :data:`_STORED_COUNTERS`.
        stats["detail_services"] = await bulk_upsert(
            session,
            CreditUserService,
            services,
            index_elements=["usage_date", "user_id", "service_id"],
            update_keys=["consumed_quantity", "unit", "fetched_at", "partial", "note"],
        )
        stats["detail_sessions"] = await bulk_upsert(
            session,
            CreditSession,
            sessions,
            index_elements=["session_id"],
            update_keys=[
                "user_id",
                "source_session_id",
                "started_at",
                "ended_at",
                "consumed_quantity",
                "unit",
                "usage_date",
                "fetched_at",
                "partial",
                "note",
            ],
        )
        await _status(session, list(status_rows.values()))
        if status_rows:
            await _watermark(
                session,
                f"{WATERMARK_PREFIX}user_detail",
                when=datetime.combine(max(status_rows), time.min, tzinfo=timezone.utc),
                status="ok",
                detail={
                    "people": stats["detail_people"],
                    "not_reached": stats["detail_people_skipped"],
                },
            )
        await session.commit()


def _describe(exc: GraphError) -> str:
    """What to put in Run history for a failed call: the status and the codes.

    The sentence names the failure rather than repeating Graph's own wording.
    Every caller stores this — in ``job_runs.stats``, in ``credit_day_status``
    and in ``credit_policy_group_sync`` — and Graph answers a rejected request
    with a body that can quote what was sent to it
    (``docs/specs/prompts-only-retention.md``).
    """
    parts = [str(exc.status_code) if exc.status_code else "error"]
    if exc.code:
        parts.append(exc.code)
    if exc.inner_code and exc.inner_code != exc.code:
        parts.append(exc.inner_code)
    # A GraphError's status and codes are already in ``parts``, so only name the
    # failure's type — the full label would print both a second time.
    tail = type(exc).__name__ if isinstance(exc, GraphError) else safe_error(exc)
    return " ".join(parts) + f" — {tail}"


async def collect_credits_quietly(
    session_factory: SessionFactory, *, job_name: str = "credits"
) -> dict[str, Any] | None:
    try:
        return await collect_credits(session_factory, job_name=job_name)
    except Exception as exc:  # noqa: BLE001 - never undo the collection that triggered it
        # The label, not a traceback. This is the same exception
        # ``collect_credits`` already reduced to a label on the run, so logging
        # a traceback here would put back the Graph wording that handler
        # withholds. Given up deliberately, and the cost is ours: a failed
        # collection has to be placed from the label and the run's statistics.
        logger.error("Credit collection failed: %s", safe_error(exc))
        return None
