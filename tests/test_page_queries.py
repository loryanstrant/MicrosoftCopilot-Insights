"""What the page queries ask the database for, and what they do not.

Every figure in this module is identical before and after the change it pins,
by design: the headline summary, *Prompt quality*, the filter bar and
*Opportunities* all show exactly what they showed before (issue #93, wave 2).
So a test that only checked the numbers would pass on both shapes and prove
nothing. These tests check the shape as well — which statements were sent, what
they counted, and which columns never crossed the wire — and they check the
figures by recomputing them the way the old code did, from the rows it used to
fetch, rather than by hard-coding them.

Two reasons the shape is worth a test of its own rather than a benchmark:

* The property is *not* "this is faster". It is "the count happens in the
  database", and on a 25,000-person tenant those are the same sentence. A
  timing test over a fixture of forty rows would measure noise.
* PostgreSQL, which every deployment runs, refuses a statement carrying more
  than 65,535 bound parameters outright. A read that sends one parameter per
  person stops working at a size rather than getting slow
  (``tests/test_parameter_limits.py`` guards the same fault in the analysis
  queue). Counting what a statement actually sent catches that on SQLite,
  which serves it happily.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from operator import itemgetter
from typing import Any

from sqlalchemy import and_, distinct, event, select

from api import metrics
from api.metrics import TaskFilter
from shared import request_cache
from shared.db import SessionLocal
from shared.models import (
    AppConfig,
    Conversation,
    ConversationAnalysis,
    ConversationInsight,
    EntraUser,
    Opportunity,
    UseCase,
)
from worker.analysis import LEVERS
from worker.catalogue import run_catalogue
from worker.derive import derive_all
from worker.opportunities import SCHEDULED_KINDS, candidate_ids
from tests.test_breakdown import ORG, _as, client  # noqa: F401  (client is a fixture)
from tests.test_derive import NOW, _seed
from tests.test_opportunities import _analysed


# --- watching the statements ---------------------------------------------
@contextmanager
def _statements(bind: Any):
    """Every statement the database was really asked, with its parameters.

    SQLAlchemy's ``before_cursor_execute`` fires on the final statement, after
    an ``IN`` has been expanded into its placeholders — so this sees what the
    driver sees, which is the only level at which "how many parameters did that
    send" is a real question.
    """
    seen: list[tuple[str, Any]] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        seen.append((statement, parameters))

    sync = bind.sync_engine
    event.listen(sync, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(sync, "before_cursor_execute", record)


def _values(parameters: Any) -> list[Any]:
    """Every bound value in one statement's parameters, whatever shape they came in."""
    if parameters is None:
        return []
    if isinstance(parameters, dict):
        return _values(list(parameters.values()))
    if isinstance(parameters, (list, tuple)):
        out: list[Any] = []
        for p in parameters:
            out += _values(p) if isinstance(p, (list, tuple, dict)) else [p]
        return out
    return [parameters]


def _strings(seen: list[tuple[str, Any]]) -> list[str]:
    return [s for s, _ in seen]


# --- 1. the headline summary ---------------------------------------------
async def test_the_summary_counts_the_scheduled_runs_in_the_database(session):
    """``scheduled`` is counted in SQL. ``empty`` is not counted at all.

    The old shape fetched four columns for every conversation in the selection
    and added two of them up in Python. On the 25,000-person run that is the
    whole tenant's history crossing the wire so that ``scheduled`` could be
    counted — and this is the most-called function in the module (twice per
    *Your coaching* request, three times inside *How you compare*). ``empty``
    was the other half of that; now it is not a read of anything, because an
    empty run was only ever known from the wording of Copilot's reply, and no
    reply is stored.
    """
    await _seed(session)
    await derive_all(session, now=NOW)

    with _statements(session.bind) as seen:
        out = await metrics.summary(session, f=TaskFilter())

    # ``scheduled_tasks`` is unchanged (also pinned in test_derive.py).
    # ``empty_scheduled_runs`` is unavailable, never zero: nothing says every
    # scheduled run found something.
    assert out["scheduled_tasks"] == 35 and out["empty_scheduled_runs"] is None

    # No statement fetches a row per conversation any more: the medians were
    # the other reason for that fetch, and they are unavailable outright too
    # (``docs/specs/prompts-only-retention.md``), so nothing is read for them.
    assert not any("conversations.elapsed_seconds" in s for s in _strings(seen))
    assert not any("conversation_insights.active_seconds" in s for s in _strings(seen))
    # And ``empty_result`` never crosses the wire at all, in any statement —
    # there is nothing left for it to be counted into.
    assert not any("empty_result" in s for s in _strings(seen))

    # The one count that is still real happens in the database, in one
    # aggregate alongside the row total, rather than by walking a fetch.
    counted = [
        s for s in _strings(seen)
        if "conversation_insights.kind" in s and "CASE WHEN" in s
    ]
    assert len(counted) == 1, counted
    assert "count(*)" in counted[0]


async def test_the_summarys_scheduled_counts_agree_with_counting_the_rows(session):
    """The SQL ``scheduled`` count against the Python the old shape did, over four cuts.

    Two rows in this world exist so that the two forms disagree if the
    translation is careless: a conversation with no insight row at all (``kind``
    is NULL, and NULL is in no tuple), and the schedule's setup task, whose kind
    is ``schedule_setup`` and which is not a run. (A third row used to sit here
    for the ``empty_result`` count — a *typed* conversation that found nothing —
    but that count is gone outright now, not just moved into SQL, so there is
    nothing left for that row to catch.)
    """
    await _seed(session)
    await derive_all(session, now=NOW)
    # A conversation with no insight row at all: kind NULL.
    session.add(
        Conversation(
            conversation_id="lonely", user_id="alice", is_cowork=True,
            conversation_date=date(2026, 10, 2), prompt_count=1, elapsed_seconds=60,
        )
    )
    await session.commit()

    cuts = [
        TaskFilter(),
        TaskFilter(users=["bob"]),
        TaskFilter(departments=["Finance"]),
        TaskFilter(date_from=date(2026, 10, 6), date_to=date(2026, 10, 6)),
    ]
    for f in cuts:
        out = await metrics.summary(session, f=f)
        rows = (
            await session.execute(metrics._task_query(f, ConversationInsight.kind))
        ).all()
        # Exactly what summary() used to do with this column.
        scheduled = sum(1 for (k,) in rows if k in SCHEDULED_KINDS)
        assert out["scheduled_tasks"] == scheduled, f
        # Unavailable outright, never zero: nothing says every scheduled run
        # found something.
        assert out["empty_scheduled_runs"] is None, f

    # Not a vacuous comparison: the unfiltered cut has both awkward rows in it,
    # and the figure is the one on screen.
    everything = await metrics.summary(session, f=TaskFilter())
    assert everything["scheduled_tasks"] == 35
    assert everything["empty_scheduled_runs"] is None
    # 30 hourly runs + 5 weekday runs + the setup + the typed task + lonely.
    assert everything["tasks"] == 38
    mine = await metrics.summary(session, f=TaskFilter(users=["alice"]))
    assert mine["tasks"] == 7 and mine["empty_scheduled_runs"] is None


# --- 2. the analysis report ----------------------------------------------
def _old_columns() -> tuple[Any, ...]:
    """The columns ``analysis_report`` used to fetch for every analysed row.

    The tests below recompute the levers, the framework stamp and the weekly
    series from these, the way the old code did, and compare.
    """
    return (
        Conversation.user_id,
        Conversation.conversation_date,
        ConversationAnalysis.scored,
        ConversationAnalysis.delegation_score.label("score"),
        *(getattr(ConversationAnalysis, lever) for lever in LEVERS),
        ConversationAnalysis.weakest_lever,
        ConversationAnalysis.framework_version,
        ConversationAnalysis.analysed_at,
    )


async def _analysis_world(s) -> None:
    """test_derive's world with the analyses written by hand.

    Deliberately awkward, because the arithmetic has to survive all of it: two
    framework versions, a lever that applied to nothing (every rating NULL), a
    lever rated zero on one brief (absent is not the same as rated 0), a
    classified run that was never scored, a failed analysis that must read as
    not analysed at all, and two ISO weeks.
    """
    await _seed(s)
    await derive_all(s, now=NOW)
    at = datetime(2026, 10, 10, 9, 0, tzinfo=timezone.utc)
    rows = [
        # Alice's typed brief, a week before everything else (1 October).
        # ``outcome`` used to sit on each of these rows. It is no longer judged
        # or published (the row builder always writes it NULL now, and
        # ``analysis_report`` answers it null on every row and on the report
        # itself), and nothing below reads it, so it is gone from the fixture
        # too rather than being carried as a value nobody checks.
        dict(conversation_id="typed", scored=True, delegation_score=8, framework_version=1,
             analysed_at=at, goal=3, context=2, sources=None, expectation=3,
             deliverable=2, guardrails=None, done_criteria=1, weakest_lever="done_criteria",
             task_type="create_document", business_function="executive",
             use_case="Board paper drafting"),
        # Her weekday runs, scored under two versions (5-7 October).
        dict(conversation_id="w5", scored=True, delegation_score=4, framework_version=2,
             analysed_at=at + timedelta(hours=1), goal=1, context=None, sources=None,
             expectation=1, deliverable=None, guardrails=0, done_criteria=2,
             weakest_lever="guardrails", task_type="summarise",
             business_function="operations", use_case="Daily file summary"),
        dict(conversation_id="w6", scored=True, delegation_score=5, framework_version=2,
             analysed_at=at + timedelta(hours=2), goal=2, context=2, sources=None,
             expectation=2, deliverable=2, guardrails=None, done_criteria=None,
             weakest_lever="goal", task_type="summarise",
             business_function="operations", use_case="Daily file summary"),
        dict(conversation_id="w7", scored=True, delegation_score=7, framework_version=1,
             analysed_at=at - timedelta(days=1), goal=3, context=3, sources=None,
             expectation=2, deliverable=3, guardrails=None, done_criteria=3,
             weakest_lever="expectation", task_type="summarise",
             business_function="operations", use_case="Daily file summary"),
        # Classified and never scored: a schedule's representative run.
        dict(conversation_id="h0", scored=False, delegation_score=None, framework_version=None,
             analysed_at=at, task_type="triage_inbox",
             business_function="personal_productivity", use_case="Inbox summary"),
        # Scored but failed, so invisible through the ok-only join. A 10 here
        # would move every average and every lever if it ever counted, and its
        # framework version 9 would become the report's stamp.
        dict(conversation_id="w8", status="failed", scored=True, delegation_score=10,
             framework_version=9, analysed_at=at + timedelta(days=5), goal=3, context=3,
             sources=3, expectation=3, deliverable=3, guardrails=3, done_criteria=3,
             weakest_lever="goal", use_case="Daily file summary"),
    ]
    for row in rows:
        s.add(ConversationAnalysis(**{"status": "ok", **row}))
    await s.commit()


async def test_the_analysis_report_sums_the_levers_in_the_database(session):
    await _analysis_world(session)

    with _statements(session.bind) as seen:
        out = await metrics.analysis_report(session, f=TaskFilter())

    assert out["analysed"] == 5 and out["scored"] == 4

    # Every statement that reads a lever rating adds it up; none fetches it.
    lever_reads = [s for s in _strings(seen) if "conversation_analysis.goal" in s]
    assert lever_reads, "nothing read the levers at all"
    for stmt in lever_reads:
        assert "CASE WHEN" in stmt and "sum(" in stmt, stmt

    # One row-per-conversation fetch survives (most_common's tie-break needs
    # it), and these columns are no longer on it.
    fetches = [
        s for s in _strings(seen)
        if "conversation_analysis.use_case" in s and "count(" not in s and "max(" not in s
    ]
    assert len(fetches) == 1, fetches
    row_fetch = fetches[0]
    for gone in (
        "conversation_analysis.goal",
        "conversation_analysis.framework_version",
        "conversation_analysis.analysed_at",
        "conversations.conversation_date",
    ):
        assert gone not in row_fetch, f"{gone} is back on the row fetch"
    # The framework stamp and the weekly series are grouped, not walked.
    assert any(
        "conversation_analysis.framework_version" in s and "max(" in s and "GROUP BY" in s
        for s in _strings(seen)
    )
    assert any(
        "conversations.conversation_date" in s and "GROUP BY" in s and "sum(" in s
        for s in _strings(seen)
    )


async def test_the_analysis_reports_figures_agree_with_walking_the_rows(session):
    """Levers, framework stamp and weekly series, against the old Python."""
    await _analysis_world(session)

    for f in (
        TaskFilter(),
        TaskFilter(users=["alice"]),
        TaskFilter(date_from=date(2026, 10, 5)),
        TaskFilter(departments=["Legal"]),
    ):
        out = await metrics.analysis_report(session, f=f)
        rows = (
            await session.execute(
                metrics._task_query(f, *_old_columns())
                .where(ConversationAnalysis.conversation_id.is_not(None))
            )
        ).all()
        scored = [r for r in rows if r.scored and r.score is not None]

        levers = []
        for lever in LEVERS:
            needed = [getattr(r, lever) for r in scored if getattr(r, lever) is not None]
            levers.append({
                "lever": lever,
                "average": metrics._mean(needed),
                "needed_pct": metrics._pct(len(needed), len(scored)),
                "weakest": sum(1 for r in scored if r.weakest_lever == lever),
            })
        assert out["levers"] == levers, f

        stamped = [r for r in rows if r.framework_version is not None]
        newest = max(
            stamped,
            key=lambda r: (r.analysed_at is not None, r.analysed_at, r.framework_version),
            default=None,
        )
        assert out["framework_version"] == (
            newest.framework_version if newest is not None else None
        ), f
        assert out["framework_versions"] == sorted({r.framework_version for r in stamped}), f

        weekly: dict[date, list[int]] = defaultdict(list)
        for r in scored:
            if r.conversation_date is not None:
                monday = r.conversation_date - timedelta(days=r.conversation_date.weekday())
                weekly[monday].append(r.score)
        assert out["weekly"] == [
            {"week": metrics._iso(w), "tasks": len(v), "average_score": metrics._mean(v)}
            for w, v in sorted(weekly.items())
        ], f

    # Not vacuous: the unfiltered report really does span two weeks and two
    # framework versions, and really does hold a lever nothing needed and a
    # lever rated zero.
    out = await metrics.analysis_report(session, f=TaskFilter())
    assert len(out["weekly"]) == 2 and sum(w["tasks"] for w in out["weekly"]) == 4
    assert out["framework_versions"] == [1, 2] and out["framework_version"] == 2
    levers = {lv["lever"]: lv for lv in out["levers"]}
    assert levers["goal"]["needed_pct"] == 100.0
    # Nothing needed sources: an average over no ratings is None, not 0.
    assert levers["sources"]["average"] is None and levers["sources"]["needed_pct"] == 0.0
    # One brief was rated 0 on guardrails. Absent and 0 are different facts, and
    # a sum that counted rows instead of ratings would average this to None.
    assert levers["guardrails"]["average"] == 0.0
    assert levers["guardrails"]["needed_pct"] == 25.0
    assert levers["guardrails"]["weakest"] == 1


# --- 3. the filter bar ---------------------------------------------------
async def _directory_world(s) -> None:
    """A directory where one person has no conversation, and a conversation no owner."""
    s.add_all([
        EntraUser(user_id="carol", display_name="Carol", department="Finance",
                  country="Australia", manager_id="mgr-1"),
        EntraUser(user_id="dan", display_name="Dan", department="Legal",
                  country="Wales", manager_id="mgr-2"),
        # In the directory, has never opened Copilot: none of their attributes
        # may reach the filter bar, in either form of the query.
        EntraUser(user_id="erin", display_name="Erin", department="Ghost Division",
                  country="Narnia", manager_id="mgr-3"),
        EntraUser(user_id="mgr-1", display_name="Mary"),
        EntraUser(user_id="mgr-3", display_name="Mortimer"),
    ])
    for uid in ("carol", "dan"):
        s.add(Conversation(conversation_id=f"c-{uid}", user_id=uid, is_cowork=True,
                           prompt_count=1, conversation_date=date(2026, 10, 5),
                           app_name="Microsoft 365 Copilot Cowork"))
        s.add(ConversationInsight(conversation_id=f"c-{uid}", kind="typed"))
    # A conversation whose messages carried no owner (worker.conversations).
    s.add(Conversation(conversation_id="c-nobody", user_id="", prompt_count=1,
                       conversation_date=date(2026, 10, 5)))
    await s.commit()


async def test_the_filter_bar_never_sends_the_people_back_as_a_list(session):
    """The three directory slicers ask ``EXISTS``, not ``IN (25,000 ids)``.

    ``/metrics/filters`` loads on every page. Asked as a list it sent one bound
    parameter per person per statement — 75,000 of them on the 25,000-person
    tenant, against PostgreSQL's hard limit of 65,535 in any one statement. The
    control at the end of this test asks the same question the old way, and it
    is what makes the assertion above evidence rather than an artefact of how
    the parameters are inspected: a list really does put the ids on the wire.
    """
    await _directory_world(session)
    people = {"carol", "dan", "erin", "mgr-1", "mgr-3"}

    with _statements(session.bind) as seen:
        out = await metrics.filter_options(session)

    for stmt, params in seen:
        sent = people & {str(v) for v in _values(params)}
        assert not sent, f"{sorted(sent)} went to the database as bound parameters: {stmt}"
    assert any("EXISTS" in s for s in _strings(seen)), "no correlated EXISTS anywhere"

    # The control: the same question, asked as a list of ids.
    with _statements(session.bind) as control:
        await session.execute(
            select(distinct(EntraUser.department)).where(
                EntraUser.user_id.in_(sorted(people))
            )
        )
    assert people & {str(v) for v in _values(control[0][1])}

    # And the answer is unchanged, including who is left out of it.
    assert out["departments"] == ["Finance", "Legal"]
    assert out["countries"] == ["Australia", "Wales"]
    assert sorted(out["managers"], key=itemgetter("id")) == [
        {"id": "mgr-1", "name": "Mary"},      # named from the directory
        {"id": "mgr-2", "name": "mgr-2"},     # a manager who is not in it
    ]
    assert sorted(u["id"] for u in out["users"]) == ["", "carol", "dan"]


async def test_the_filter_bars_three_slicers_answer_what_the_id_list_answered(session):
    """Payload parity with the old form, slicer by slicer."""
    await _directory_world(session)
    out = await metrics.filter_options(session)
    user_ids = [u["id"] for u in out["users"]]

    def old(column):
        return select(distinct(column)).where(
            EntraUser.user_id.in_(user_ids), column.is_not(None)
        )

    assert out["departments"] == sorted(
        d for (d,) in (await session.execute(old(EntraUser.department))).all() if d
    )
    assert out["countries"] == sorted(
        c for (c,) in (await session.execute(old(EntraUser.country))).all() if c
    )
    mgr_rows = (
        await session.execute(
            select(distinct(EntraUser.manager_id), metrics._Mgr.display_name)
            .outerjoin(metrics._Mgr, metrics._Mgr.user_id == EntraUser.manager_id)
            .where(EntraUser.user_id.in_(user_ids), EntraUser.manager_id.is_not(None))
        )
    ).all()
    # Neither form has an ORDER BY, so the set is the claim and not the order.
    assert sorted(out["managers"], key=itemgetter("id")) == sorted(
        ({"id": mid, "name": name or mid} for mid, name in mgr_rows if mid),
        key=itemgetter("id"),
    )


# --- 4. the opportunities sweep ------------------------------------------
async def test_the_opportunities_page_sweeps_the_tenant_once(client, monkeypatch):  # noqa: F811
    """One real request to the page, and the organisation's history read once.

    Driven through the route rather than by calling the function, for two
    reasons. The memo lives in a context variable opened by a middleware in
    :mod:`api.main`, so whether it reaches the metrics layer at all is a fact
    about Starlette's task handling (``tests/test_request_cache.py`` makes the
    same point). And ``api/main.py`` ends with an SPA catch-all that answers
    *any* unknown path with index.html and HTTP 200 — so a probe endpoint
    invented for a test would pass while running none of this code.
    """
    async with SessionLocal() as s:
        fake = await _analysed(s)
        await run_catalogue(SessionLocal, provider=fake)
        cfg = await s.get(AppConfig, 1)
        cfg.org_view_group_id = ORG
        cfg.opportunity_min_people = 2
        # Decided, and below the threshold: one person drafts board papers. This
        # is the case that made the old shape sweep the whole tenant twice.
        s.add(Opportunity(use_case_id="board-papers", status="ok", decision="planned",
                          route="cowork_skill", title="One shared board pack"))
        await s.commit()

    calls: list[Any] = []
    # The sweep goes through ``stream_rows``, not ``fetch_rows``: the rows are
    # read off a server cursor a chunk at a time so that what the opportunities
    # job holds follows how much Cowork there is rather than how long the
    # product has been collecting. Counting the wrong one of the two reads nought
    # and passes, which is what made this test need watching when streaming
    # landed — so the counter sits on the function the page actually calls.
    real = metrics.opp_mod.stream_rows

    async def counting(session, conditions=None):
        calls.append(conditions)
        async for row in real(session, conditions):
            yield row

    monkeypatch.setattr(metrics.opp_mod, "stream_rows", counting)

    r = await client.get("/metrics/opportunities", headers=_as("org-oid"))
    assert r.status_code == 200, r.text
    body = r.json()
    rows = {i["use_case_id"]: i for i in body["items"]}
    # Both are listed: one over the threshold, one decided below it.
    assert rows["inbox-review"]["below_threshold"] is False
    assert rows["board-papers"]["below_threshold"] is True
    assert rows["board-papers"]["people"] == 1 and rows["inbox-review"]["people"] == 2
    assert rows["board-papers"]["opportunity"]["decision"] == "planned"
    # Once. Twice is the whole organisation's conversation history, read again.
    assert len(calls) == 1, f"the tenant was swept {len(calls)} times in one request"
    # And the one sweep is still every app and every person. What it now also
    # carries is ``worker.opportunities._can_be_counted``: the conversations no
    # use case could ever claim are left in the database rather than read and
    # dropped. That it changes nothing about the answer is what the two people
    # counts above check — they are the same figures this asserted when the
    # sweep read the whole table.
    swept = str(and_(*calls[0]))
    assert "is_cowork" not in swept, f"the one sweep was narrowed to Cowork: {swept}"
    assert "use_case IS NOT NULL" in swept, f"the sweep still reads uncountable rows: {swept}"


async def test_a_threshold_of_zero_and_the_cut_applied_here_pick_the_same_use_cases(session):
    """The equivalence ``opportunities_list`` now depends on.

    It asks :func:`worker.opportunities.candidate_ids` for no threshold and
    applies the minimum itself, so that the usage it already has can answer the
    below-threshold rows too. That is the same page only if the worker's
    threshold is nothing but a filter on the people count — which is what this
    checks. A change to the worker's selection rule fails here, rather than
    quietly listing different use cases on the page.
    """
    fake = await _analysed(session)
    await run_catalogue(SessionLocal, provider=fake)

    usable, entries = await candidate_ids(session, 0)
    assert usable, "no candidates at all: this would pass on anything"
    for n in (0, 1, 2, 3, 4):
        picked, entries_n = await candidate_ids(session, n)
        assert set(picked) == {uid for uid, u in usable.items() if len(u["people"]) >= n}, n
        assert set(entries_n) == set(entries), n
    assert set((await candidate_ids(session, 2))[0]) == {"inbox-review"}
    assert (await candidate_ids(session, 4))[0] == {}


async def test_the_tenant_sweep_is_worked_out_once_per_request(session, monkeypatch):
    """The memo: one key for the whole-tenant question, and nothing else on it."""
    fake = await _analysed(session)
    await run_catalogue(SessionLocal, provider=fake)

    calls: list[Any] = []
    real = metrics.opp_mod.usage

    async def counting(s, conditions=None):
        calls.append(conditions)
        return await real(s, conditions)

    monkeypatch.setattr(metrics.opp_mod, "usage", counting)

    with request_cache.scope():
        first = await metrics._tenant_usage(session)
        second = await metrics._tenant_usage(session)
        # The same mapping handed out twice, not two equal ones: the second
        # caller paid nothing. ``first`` is non-empty, so this is identity over
        # something real rather than two empty dicts comparing equal.
        assert first and first is second
        assert calls == [None]
        # A sweep narrowed by the filter bar is a different question, and must
        # never be answered from, or write to, the tenant-wide entry.
        await metrics.use_case_catalogue(session, f=TaskFilter(users=["alice"]))
        assert len(calls) == 2 and calls[1] is not None
        assert await metrics._tenant_usage(session) is first

    # Outside a request there is no cache at all: the worker and a direct call
    # into this module see live data (shared/request_cache.py).
    await metrics._tenant_usage(session)
    await metrics._tenant_usage(session)
    assert len(calls) == 4


async def test_the_suggested_prompt_reads_the_memoised_sweep(session, monkeypatch):
    """The other caller of the tenant-wide sweep shares the one entry.

    The use case asked for here is real but nobody has done it, so the sweep is
    asked and answers nothing about that one — which is the point. What is
    pinned is which sweep this reads, not what it returned; a use case with
    usage would go on to call Azure OpenAI.
    """
    fake = await _analysed(session)
    await run_catalogue(SessionLocal, provider=fake)
    session.add(UseCase(use_case_id="ghost", name="Nobody does this"))
    await session.commit()

    calls: list[Any] = []
    real = metrics.opp_mod.usage

    async def counting(s, conditions=None):
        calls.append(conditions)
        return await real(s, conditions)

    monkeypatch.setattr(metrics.opp_mod, "usage", counting)
    with request_cache.scope():
        tenant = await metrics._tenant_usage(session)
        assert tenant and "ghost" not in tenant
        assert await metrics.suggested_prompt(session, "ghost") is None
        # One sweep, the tenant-wide one, for both callers.
        assert calls == [None], calls
