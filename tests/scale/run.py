"""Drive the whole product against the simulated tenant and report the figures.

This is the scale test itself. It starts the simulated Microsoft
(``simulator.py``) on a loopback port, points the product's configuration at it,
and then runs the real collection in the real order — directory, backfill, daily
collection, Purview enrichment, Azure cost, analysis — against a tenant of
whatever size ``TenantSpec`` says.

**Nothing here stands in for the product.** Every stage is the same function the
scheduler calls in a deployment, and the Graph client each one uses is built by
``worker.ingest.build_graph_client`` from the stored configuration. The only
things injected are the simulated model, behind the ``Provider`` seam the
product already has (``model.py`` says why), and — in the smoke run only — a
sleep that returns at once, so the Purview poll goes round the loop the same
number of times without the minutes.

Run it:

    python tests/scale/run.py --profile calm                      # full scale, hours
    python tests/scale/run.py --profile crash --users 500 --days 1 --smoke

``docs/scale-test.md`` is the specification. ``docs/scale-results.md`` is where
the figures from a full run are written down.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import socket
import sys
import tempfile
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncIterator

# Importable both under pytest and as a plain script: run as a script, nothing
# has put the repository root or this directory on the path yet.
_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent.parent
for _path in (str(_ROOT), str(_HERE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

# Chosen before anything imports ``shared.db``, which builds its engine at import
# time (``tests/conftest.py`` does the same thing for the same reason). Under
# pytest the database has already been chosen, and setdefault leaves that alone.
os.environ.setdefault(
    "DATABASE_URL",
    f"sqlite+aiosqlite:///{Path(tempfile.gettempdir()) / 'copilot_scale.db'}",
)
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("RUN_MIGRATIONS_ON_STARTUP", "false")
if not os.environ.get("FERNET_KEY"):
    from cryptography.fernet import Fernet

    os.environ["FERNET_KEY"] = Fernet.generate_key().decode()

import uvicorn  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

from faults import PROFILES, FaultProfile, hurried, smoke  # noqa: E402
from model import SimulatedModel  # noqa: E402
from pages import PageTiming, page_figures, time_pages  # noqa: E402,F401
from resources import DatabaseSize, MemoryWatch, measure_database, rss_mb  # noqa: E402
from simulator import STATIC_TOKEN, Simulator, build_app  # noqa: E402
from tenant import COMPANY, TENANT_ID, FakeTenant, TenantSpec  # noqa: E402

from shared.config import settings  # noqa: E402
from shared.crypto import encrypt  # noqa: E402
from shared.models import (  # noqa: E402
    COWORK_ONLY,
    AppConfig,
    AuditRecord,
    AzureDailyCost,
    Conversation,
    ConversationAnalysis,
    ConversationAudit,
    EntraUser,
    LicensedUser,
    Message,
)
from worker.analysis import run_analysis  # noqa: E402
from worker.audit import run_audit  # noqa: E402
from worker.backfill import request_cancel, run_backfill  # noqa: E402
from worker.costs import collect_azure_costs  # noqa: E402
from worker.ingest import run_ingest, sync_users  # noqa: E402
from worker.licensing import copilot_granting_skus, has_copilot_license  # noqa: E402

#: Stored in the configuration so the Azure cost stage has a subscription to ask
#: about — with none it skips entirely, and the cost figure would be a silent
#: zero. Shaped like a subscription id and belonging to nothing.
SUBSCRIPTION_ID = "00000000-0000-4000-8000-000000000001"

#: The indexes a page figure is only honest with: ``ix_messages_typed_prompt``
#: from migration 0026, ``ix_messages_prompt_origin_cover`` from 0027, and
#: ``ix_messages_locale_cover`` from 0029. All three are partial indexes
#: created by raw SQL inside their migrations, so creating the model tables
#: from metadata does not produce them — which is how two published
#: page-timing tables came to be measured without the first two and had to be
#: disowned (``docs/scale-results.md``). The third was named as a follow-up
#: rather than added on the spot when 0029 shipped, specifically because
#: widening this set changes what the shared harness refuses — see the
#: 2026-11-23 entries in ``DECISIONS.md``. Named here, once, because two
#: things now refuse to work without them: this harness before it collects
#: anything, and ``time_pages_against.py`` before it times a database it did
#: not build. A second copy of this set is a second thing to keep up to date,
#: and the set being wrong in one place is exactly the failure it exists to
#: prevent.
REQUIRED_MESSAGE_INDEXES = {
    "ix_messages_typed_prompt",
    "ix_messages_prompt_origin_cover",
    "ix_messages_locale_cover",
}


def missing_message_indexes(connection: Any) -> set[str]:
    """Which of :data:`REQUIRED_MESSAGE_INDEXES` this database does not have.

    Asked of the database by reflection rather than inferred from the Alembic
    version marker, because a version marker is a record of what *ran*, not
    evidence of what *exists*: an index can be dropped out from under a
    migrated database and the marker will still read as head.

    Takes a synchronous connection, so it is called through ``run_sync`` on an
    async engine. Empty set means every required index is present.
    """
    from sqlalchemy import inspect

    names = {row["name"] for row in inspect(connection).get_indexes("messages")}
    return REQUIRED_MESSAGE_INDEXES - names


#: Enough of a tenant for ``build_graph_client`` to build a client. These are
#: made-up strings in a test harness rather than credentials: the point of
#: ``GRAPH_STATIC_TOKEN`` is that no sign-in happens at all, and ``GraphAuth``
#: refuses to use the pair against Microsoft's own address.
FAKE_TENANT_ID = TENANT_ID
FAKE_CLIENT_ID = "00000000-0000-4000-8000-00000000beef"
FAKE_CLIENT_SECRET = "no-sign-in-happens-with-a-static-token"


# --- serving the simulator ---------------------------------------------
class _QuietServer(uvicorn.Server):
    """Uvicorn without the signal handlers.

    The simulator runs inside the test process, and a server that installed its
    own SIGINT handler would take Ctrl-C away from the run — and from pytest.
    """

    def install_signal_handlers(self) -> None:
        return


@asynccontextmanager
async def serving(app: Any) -> AsyncIterator[str]:
    """Run ``app`` on a free loopback port for the life of the block.

    The socket is bound here and handed to uvicorn, rather than picking a port
    number and hoping it is still free a moment later.
    """
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = _QuietServer(
        uvicorn.Config(
            app,
            log_level="warning",
            access_log=False,
            # Five seconds is the default here, and five seconds is also httpx's
            # default ``keepalive_expiry`` — so this stand-in for Microsoft and
            # the client under test raced over who closed an idle connection,
            # and one of them lost about four hours into a 30-day run. Graph
            # does not behave this way; a harness that manufactures a transport
            # error every few hours is testing itself (issue #102).
            timeout_keep_alive=120,
        )
    )
    serve = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        deadline = time.monotonic() + 30
        while not server.started:
            if serve.done():  # it fell over starting up; let that error surface
                await serve
            if time.monotonic() > deadline:
                raise RuntimeError("The simulated Microsoft did not start.")
            await asyncio.sleep(0.01)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await serve
        sock.close()


@asynccontextmanager
async def pointed_at(base_url: str) -> AsyncIterator[None]:
    """Point the product's Microsoft endpoints at ``base_url``, and back again.

    These are the four settings ``GRAPH_BASE_URL``, ``GRAPH_BETA_URL``,
    ``ARM_BASE_URL`` and ``GRAPH_STATIC_TOKEN`` feed. They are written onto the
    live settings object rather than into the environment because that object is
    built once at import, so by the time anything can call this the environment
    has already been read. Production refuses to start with any of them set at
    all (``shared/config.py``), and that refusal is pinned by variable name in
    ``tests/test_graph_endpoints.py``.

    Always put back: a redirect left behind would quietly point the rest of a
    test session at a server that has stopped listening.
    """
    before = (
        settings.graph_base_url,
        settings.graph_beta_url,
        settings.arm_base_url,
        settings.graph_static_token,
    )
    settings.graph_base_url = f"{base_url}/v1.0"
    settings.graph_beta_url = f"{base_url}/beta"
    settings.arm_base_url = base_url
    settings.graph_static_token = STATIC_TOKEN
    try:
        yield
    finally:
        (
            settings.graph_base_url,
            settings.graph_beta_url,
            settings.arm_base_url,
            settings.graph_static_token,
        ) = before


async def write_config(session_factory: Any) -> None:
    """Save the settings an administrator would have entered.

    Written to the real ``app_config`` row, so every stage finds its credentials
    and its settings exactly where it looks for them in a deployment.
    """
    async with session_factory() as session:
        config = await session.get(AppConfig, 1)
        if config is None:
            config = AppConfig(id=1)
            session.add(config)
        config.tenant_id = FAKE_TENANT_ID
        config.client_id = FAKE_CLIENT_ID
        config.client_secret_encrypted = encrypt(FAKE_CLIENT_SECRET)
        config.org_display_name = COMPANY
        config.backfill_days = 30
        config.azure_subscription_ids = [SUBSCRIPTION_ID]
        config.cost_window_days = 10
        await session.commit()


# --- the figures --------------------------------------------------------
@dataclass
class Stage:
    """One stage of the run, how long it took, and what it reported."""

    name: str
    seconds: float
    stats: dict[str, Any] = field(default_factory=dict)
    #: Resident memory when the stage finished, so the report can show whether
    #: it stayed flat across the run rather than only how high it got.
    rss_mb: float = 0.0


@dataclass
class ScaleResult:
    """Everything the run measured, in the terms ``docs/scale-test.md`` asks for."""

    profile: str
    users: int
    days: int = 0
    stages: list[Stage] = field(default_factory=list)
    seconds: float = 0.0
    #: What the simulated per-request waits were divided by, if anything. 1.0
    #: means the profile ran exactly as written; anything higher is a discount
    #: the report and ``docs/scale-results.md`` have to state (``faults.hurried``).
    wait_scale: float = 1.0

    # What was collected
    directory_people: int = 0
    licensed_users: int = 0
    expected_licensed_users: int = 0
    conversations: int = 0
    cowork_conversations: int = 0
    messages: int = 0
    expected_messages: int = 0
    prompts: int = 0
    retained_interaction_type: str | None = None
    prompt_identity_sets_verified: bool = False
    missing_prompt_identities: int = 0
    unexpected_prompt_identities: int = 0
    non_prompt_messages: int = 0
    audit_records: int = 0
    enriched_conversations: int = 0
    #: Audit records describing a conversation that was never collected. Normal
    #: rather than a fault: Purview keeps 180 days and the audit window reaches
    #: further back than the history that was collected.
    audit_unmatched: int = 0
    cost_rows: int = 0

    # Collecting the same window twice must not store it twice
    messages_before_rerun: int = 0
    messages_after_rerun: int = 0

    # What the model was asked
    analysis_candidates: int = 0
    analysed: int = 0
    analysis_failed: int = 0
    #: Still owed when analysis ended: held over by the per-run cap, or left
    #: unsent because the deployment is rate limited or out of quota. Not a
    #: failure — ``docs/scale-test.md``'s pass criterion for the quota-exhausted
    #: profile is that this grows and is reported, not that nothing failed.
    analysis_backlog: int = 0
    model_calls: int = 0
    model_refusals: int = 0

    # What the simulated Microsoft saw
    http_calls: int = 0
    throttle_refusals: int = 0
    pages_served: int = 0

    # The crash profile only
    crash_requested: bool = False
    crash_cancelled: bool = False
    pages_before_crash: int = 0
    messages_before_crash: int = 0

    # What it cost the machine, and how the pages answered afterwards
    #: Resident memory with everything in place and nothing collected yet: the
    #: interpreter, the product's own code, the fake tenant's people and the
    #: simulated Microsoft. The pass criterion is about the *worker's* memory, and
    #: this run is one process containing both, so this is the line between them.
    simulated_microsoft_mb: float = 0.0
    peak_memory_mb: float = 0.0
    #: Whether the kernel's high-water mark belonged to this run alone. False
    #: means the peak is the highest *sample*, which can miss a spike between
    #: two of them (``resources.reset_peak_rss``).
    peak_memory_exact: bool = True
    memory_growth_mb: float = 0.0
    #: Whether the run was long enough for the flatness figure to mean
    #: anything. False means the growth figure is not a measurement.
    memory_growth_measured: bool = True
    memory_samples: list[tuple[float, float]] = field(default_factory=list)
    database: DatabaseSize | None = None
    page_timings: list[PageTiming] = field(default_factory=list)

    #: ``docs/scale-test.md``: *worker memory flat across the run, peak under
    #: 1.5 GB*.
    MEMORY_TARGET_MB = 1536.0

    @property
    def workers_memory_mb(self) -> float:
        """The most the worker's own collection can account for, in megabytes.

        The peak is the whole process, so the fake Microsoft is in it. Taking off
        what was already resident before collection started leaves the worker's
        share — generously, because the conversations the simulator makes up are
        generated inside its request handling and so are counted here rather than
        against it. An upper bound is the right direction to be wrong in for a
        criterion phrased as *under*.
        """
        if not self.peak_memory_mb:
            return 0.0
        return max(0.0, self.peak_memory_mb - self.simulated_microsoft_mb)

    @property
    def collected_everything(self) -> bool:
        return (self.retained_interaction_type == "userPrompt" and self.prompt_identity_sets_verified
                and self.messages == self.expected_messages == self.prompts
                and self.missing_prompt_identities == self.unexpected_prompt_identities == self.non_prompt_messages == 0)

    @property
    def stored_nothing_twice(self) -> bool:
        return self.messages_after_rerun == self.messages_before_rerun

    @property
    def crash_left_work(self) -> bool:
        """Whether the stop actually left anything for the restart to collect.

        Without this the crash profile can report a stop that proved nothing: if
        every person's only window had already been collected by the time the
        stop landed, the restart had nothing to resume and the run says nothing
        about resuming. The stop needs several windows per person to bite, which
        is why the crash profile is run over more days than the others.
        """
        return self.crash_cancelled and self.messages_before_crash < self.messages

    def report(self) -> str:
        """The run's own output: the verdict first, the figures under it."""
        if self.retained_interaction_type != "userPrompt":
            return "Retention population was not recorded; this result is not reinterpreted as prompts-only."
        if not self.prompt_identity_sets_verified:
            verdict = "Prompt identity verification did not complete."
        elif not self.collected_everything:
            verdict = (
                f"Prompt identity comparison found {self.missing_prompt_identities:,} missing, "
                f"{self.unexpected_prompt_identities:,} unexpected and "
                f"{self.non_prompt_messages:,} non-prompt rows."
            )
        elif not self.stored_nothing_twice:
            verdict = (
                "Collected everything, but collecting the same window again added "
                f"{self.messages_after_rerun - self.messages_before_rerun:,} "
                "duplicate messages."
            )
        else:
            verdict = (
                "Collected every expected user prompt, and collecting "
                "the same window again stored nothing twice."
            )
        lines = [
            verdict,
            "",
            f"Profile: {self.profile}",
            f"Tenant:  {self.users:,} people, {self.licensed_users:,} of them with a "
            f"Copilot licence (expected {self.expected_licensed_users:,})",
            "",
            "What it collected",
            f"  conversations            {self.conversations:,} "
            f"({self.cowork_conversations:,} of them Cowork tasks)",
            f"  retained prompt rows     {self.messages:,} of "
            f"{self.expected_messages:,} expected distinct prompts",
            f"  non-prompt rows          {self.non_prompt_messages:,}",
            f"  missing / unexpected     {self.missing_prompt_identities:,} / {self.unexpected_prompt_identities:,}",
            f"  directory people         {self.directory_people:,}",
            f"  audit records            {self.audit_records:,}, enriching "
            f"{self.enriched_conversations:,} conversations "
            f"({self.audit_unmatched:,} described a conversation that was never "
            "collected)",
            f"  daily cost rows          {self.cost_rows:,}",
            f"  conversations analysed   {self.analysed:,} of "
            f"{self.analysis_candidates:,} offered ({self.analysis_failed:,} failed, "
            f"{self.analysis_backlog:,} backlog)",
            "",
            "What the simulated Microsoft saw",
            f"  requests                 {self.http_calls:,}",
            f"  refused with 429         {self.throttle_refusals:,}",
            f"  pages served             {self.pages_served:,}",
            f"  model calls              {self.model_calls:,} "
            f"({self.model_refusals:,} refused)",
            "",
            "How long",
        ]
        for stage in self.stages:
            lines.append(
                f"  {stage.name:<26}{stage.seconds:8.1f}s"
                + (f"   {stage.rss_mb:7.0f} MB resident" if stage.rss_mb else "")
            )
        lines.append(f"  {'whole run':<26}{self.seconds:8.1f}s")
        if self.wait_scale > 1:
            lines += [
                "",
                "The waits were shortened",
                f"  every simulated Retry-After, slow page and model latency was "
                f"divided by {self.wait_scale:g}.",
                "  The same requests were refused the same number of times; only the "
                "length of",
                "  each wait changed. ``faults.hurried`` says why, and what the "
                "undiscounted",
                "  wall clock would have been.",
            ]
        if self.peak_memory_mb:
            mine = self.workers_memory_mb
            verdict_mb = (
                f"● under {self.MEMORY_TARGET_MB / 1024:g} GB"
                if mine <= self.MEMORY_TARGET_MB
                else f"○ OVER {self.MEMORY_TARGET_MB / 1024:g} GB"
            )
            lines += [
                "",
                "What it cost the machine",
                "  The run is one process: the product's collection, the simulated "
                "Microsoft",
                "  answering it, and the tenant generator making up the answers. The "
                "criterion is",
                "  about the worker, so the figure is split at the moment collection "
                "starts.",
                f"  the fake Microsoft       {self.simulated_microsoft_mb:,.0f} MB "
                "resident before collection began",
                f"  peak resident memory     {self.peak_memory_mb:,.0f} MB "
                + (
                    "(the whole process)"
                    if self.peak_memory_exact
                    else "(the whole process, highest sample — the kernel would "
                    "not reset its mark, so a spike between samples would be "
                    "missed)"
                ),
                f"  the worker's share       {mine:,.0f} MB at most  {verdict_mb}",
                "                           Generous: the conversations the "
                "simulator makes up are",
                "                           generated while it answers, so they "
                "count here too.",
                "  growth across the run    "
                + (
                    f"{self.memory_growth_mb:+,.0f} MB  "
                    + (
                        "● flat — nothing kept per person"
                        if abs(self.memory_growth_mb) < 100
                        else "○ NOT flat — something accumulates"
                    )
                    if self.memory_growth_measured
                    else "◐ not measured — the run was too short to sample a trend"
                ),
            ]
        if self.database is not None:
            lines += ["", "What it takes to store"] + self.database.lines()
        if self.page_timings:
            from pages import report as page_report

            lines += ["", "How the pages answered"] + page_report(self.page_timings)
        if self.crash_requested:
            lines += [
                "",
                "The crash",
                f"  stopped after            {self.pages_before_crash:,} pages",
                f"  stored before the stop   {self.messages_before_crash:,} messages",
                f"  stored in the end        {self.messages:,} messages",
                "  "
                + (
                    "the restart collected the rest"
                    if self.crash_left_work
                    else "THE STOP PROVED NOTHING — the backfill had already "
                    "finished, so nothing was resumed"
                ),
            ]
        return "\n".join(lines)


# --- the run ------------------------------------------------------------
async def _timed(result: ScaleResult, name: str, work: Any) -> dict[str, Any]:
    """Await ``work``, record how long it took, and return what it reported."""
    stage = Stage(name, 0.0)
    result.stages.append(stage)
    started = time.monotonic()
    try:
        reported = await work
    finally:
        stage.seconds = time.monotonic() - started
        # Read after the stage rather than sampled during it: this answers "was
        # it still this big when the stage ended", which is the flatness half of
        # the criterion. The peak comes from the kernel's high-water mark.
        stage.rss_mb = rss_mb()
    stage.stats = reported if isinstance(reported, dict) else {}
    return stage.stats


async def _no_wait(_seconds: float) -> None:
    """A sleep that does not sleep, for the smoke run's Purview poll."""
    return None


async def _stored_messages(session_factory: Any) -> int:
    async with session_factory() as session:
        return int(await session.scalar(select(func.count()).select_from(Message)) or 0)


async def _cancel_after_pages(sim: Simulator, pages: int) -> int:
    """Stop the worker once the simulator has served ``pages`` pages.

    This uses the product's own cooperative stop
    (``worker.backfill.request_cancel``) rather than killing a process, because a
    scale run has to be repeatable and a kill lands somewhere slightly different
    every time. What is under test is whether the backfill carries on from where
    it stopped and stores nothing twice, and the cooperative stop reaches that
    same state. Recorded in ``DECISIONS.md``.

    It has to run as a task alongside the backfill rather than before it, because
    ``run_backfill`` clears the cancel flag when it starts.
    """
    while sim.stats.pages_served < pages:
        await asyncio.sleep(0.01)
    served = sim.stats.pages_served
    request_cancel()
    return served


def expected_prompt_identities(tenant: FakeTenant, user_id: str,
                               since: datetime, until: datetime) -> set[tuple[str, str, str, str]]:
    """Declared Graph prompt identities, independent of the ingest transform."""
    return {(TENANT_ID, user_id, raw["sessionId"], raw["id"])
            for raw in tenant.interactions(user_id, since, until)
            if raw.get("interactionType") == "userPrompt"}


def expected_messages(tenant: FakeTenant, user_ids: list[str], since: datetime, until: datetime) -> int:
    """Retained distinct user prompts; simulator answers are deliberately excluded.

    The historic JSON key remains expected_messages, but new figures explicitly
    declare retained_interaction_type=userPrompt. Earlier response-inclusive
    artefacts are historical evidence, not reinterpreted or rewritten here.
    """
    return sum(len(expected_prompt_identities(tenant, uid, since, until)) for uid in user_ids)


async def verify_prompt_identities(session_factory: Any, tenant: FakeTenant, user_ids: list[str],
                                   since: datetime, until: datetime) -> tuple[int, int, int, int]:
    """Complete identity equality without keeping a whole tenant's ids in memory.

    Each account's fixture truth is compared with its stored namespace. Actual
    accounts outside the declared population count as unexpected too, even if
    a mistaken licence assignment happened to preserve the overall headcount.
    """
    expected_users = set(user_ids)
    seen = set()
    expected_count = missing = unexpected = 0
    async with session_factory() as session:
        actual_users = await session.stream_scalars(select(Message.user_id).distinct().order_by(Message.user_id))
        async for batch in actual_users.partitions(100):
            for uid in batch:
                expected = expected_prompt_identities(tenant, uid, since, until) if uid in expected_users else set()
                actual = {tuple(row) for row in (await session.execute(select(
                    Message.tenant_id, Message.user_id, Message.conversation_id, Message.message_id
                ).where(Message.user_id == uid))).all()}
                expected_count += len(expected)
                missing += len(expected - actual)
                unexpected += len(actual - expected)
                seen.add(uid)
        for uid in expected_users - seen:
            expected = expected_prompt_identities(tenant, uid, since, until)
            expected_count += len(expected)
            missing += len(expected)
        non_prompts = int(await session.scalar(select(func.count()).select_from(Message).where(Message.kind != "prompt")) or 0)
    return expected_count, missing, unexpected, non_prompts


def expected_licensed_users(tenant: FakeTenant) -> int:
    """How many people should come back licensed, decided the product's own way.

    Asked through ``worker.licensing`` rather than counted from the tenant's
    licensed list, because one licensed person in twenty holds the bundle with
    Copilot in ``disabledPlans`` and must not be collected.
    """
    granting = copilot_granting_skus(tenant.subscribed_skus())
    return sum(1 for person in tenant.people if has_copilot_license(person, granting))


async def _read_figures(
    session_factory: Any, result: ScaleResult, sim: Simulator
) -> None:
    """Read what ended up in the database, and what the simulator was asked for."""
    totals = {
        "directory_people": EntraUser,
        "licensed_users": LicensedUser,
        "conversations": Conversation,
        "messages": Message,
        "audit_records": AuditRecord,
        "enriched_conversations": ConversationAudit,
        "cost_rows": AzureDailyCost,
    }
    async with session_factory() as session:

        async def count(statement: Any) -> int:
            return int(await session.scalar(statement) or 0)

        for attribute, model in totals.items():
            setattr(
                result, attribute, await count(select(func.count()).select_from(model))
            )
        result.cowork_conversations = await count(
            select(func.count()).select_from(Conversation).where(COWORK_ONLY)
        )
        result.prompts = await count(
            select(func.count()).select_from(Message).where(Message.kind == "prompt")
        )
        result.analysed = await count(
            select(func.count())
            .select_from(ConversationAnalysis)
            .where(ConversationAnalysis.status == "ok")
        )
    result.expected_licensed_users = expected_licensed_users(sim.tenant)
    result.http_calls = sim.stats.total
    result.throttle_refusals = sim.stats.refusals
    result.pages_served = sim.stats.pages_served


async def _collect_history(
    session_factory: Any,
    result: ScaleResult,
    sim: Simulator,
    profile: FaultProfile,
    *,
    lookback_days: int,
    now: datetime,
) -> None:
    """Collect the history — stopping and restarting it on the crash profile."""

    def backfill() -> Any:
        return run_backfill(session_factory, lookback_days=lookback_days, now=now)

    if not profile.crash_after_pages:
        await _timed(result, "backfill", backfill())
        return

    watcher = asyncio.create_task(_cancel_after_pages(sim, profile.crash_after_pages))
    try:
        stopped = await _timed(result, "backfill (stopped)", backfill())
        # Reported as it happened rather than assumed. ``cancelled`` is the
        # backfill's own word for having stopped early; a run that finished
        # before the stop landed has not tested resuming, and ``crash_left_work``
        # is what says so.
        if watcher.done():
            result.crash_requested = True
            result.pages_before_crash = watcher.result()
        result.crash_cancelled = bool(stopped.get("cancelled"))
        result.messages_before_crash = int(stopped.get("messages") or 0)
    finally:
        watcher.cancel()
    await _timed(result, "backfill (restarted)", backfill())


async def run_profile(
    session_factory: Any,
    *,
    spec: TenantSpec | None = None,
    profile: FaultProfile,
    lookback_days: int = 1,
    now: datetime | None = None,
    analysis_max_tasks: int | None = None,
    real_waits: bool = True,
) -> ScaleResult:
    """Run every collection stage against a fake tenant, and measure it.

    ``real_waits`` keeps the Purview poll on a real clock, which a full run wants
    and CI cannot afford.
    """
    spec = spec or TenantSpec()
    # To the whole second, because that is the resolution Graph's interaction
    # filter accepts (``worker.graph._iso``). A run anchored on a time carrying
    # microseconds asks the product for a window it cannot express, and then
    # holds it to a ground truth measured on the microseconds it never got —
    # which is one half of what issue #54 turned out to be.
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    since = now - timedelta(days=lookback_days)
    tenant = FakeTenant(replace(spec, history_start=since))
    sim = Simulator(tenant, profile)
    model = SimulatedModel(profile, stats=sim.stats)
    result = ScaleResult(profile=profile.name, users=spec.users, days=lookback_days,
                         retained_interaction_type="userPrompt")
    whole_run = time.monotonic()
    # Read here, with the tenant built and the simulator ready but before a
    # single person has been collected: everything resident now belongs to the
    # harness and the fake Microsoft, and everything above it is the product's.
    result.simulated_microsoft_mb = rss_mb()
    # Started before the first stage and stopped after the last, so "flat across
    # the run" is measured over the run and not over part of it.
    memory = MemoryWatch()
    memory.start()

    async with serving(build_app(sim)) as base_url, pointed_at(base_url):
        await write_config(session_factory)

        # 1. Who exists, and who holds a licence. First, because the backfill
        #    reads the licensed people out of the database.
        await _timed(result, "read the people", sync_users(session_factory))

        # 2. The history.
        await _collect_history(
            session_factory, result, sim, profile,
            lookback_days=lookback_days, now=now,
        )

        # 3. The daily run, over a window the backfill has already covered.
        #    Nothing new should be stored: that is the upsert's idempotency,
        #    measured at scale rather than asserted on three rows.
        result.messages_before_rerun = await _stored_messages(session_factory)
        await _timed(result, "daily collection", run_ingest(session_factory, now=now))
        result.messages_after_rerun = await _stored_messages(session_factory)

        # 4. Purview enrichment for the Cowork conversations.
        audit = await _timed(
            result,
            "audit enrichment",
            run_audit(
                session_factory,
                now=now,
                sleep=asyncio.sleep if real_waits else _no_wait,
            ),
        )

        # 5. What Azure charged.
        await _timed(result, "azure cost", collect_azure_costs(session_factory, now=now))

        # 6. Analysis, through the simulated model.
        analysis = await _timed(
            result,
            "analysis",
            run_analysis(
                session_factory,
                provider=model,
                model="simulated-gpt-5.4-mini",
                max_tasks=analysis_max_tasks,
            ),
        )

    await memory.stop()
    result.peak_memory_mb = memory.peak_mb
    result.peak_memory_exact = memory.peak_is_exact
    result.memory_growth_mb = memory.growth_mb
    result.memory_growth_measured = memory.growth_measured
    result.memory_samples = list(memory.samples)

    result.audit_unmatched = int(audit.get("unmatched_conversations") or 0)
    result.analysis_candidates = int(analysis.get("candidates") or 0)
    result.analysis_failed = int(analysis.get("failed") or 0)
    result.analysis_backlog = int(analysis.get("backlog") or 0)
    result.model_calls = model.stats.aoai_calls
    result.model_refusals = model.stats.aoai_refusals
    result.seconds = time.monotonic() - whole_run

    await _read_figures(session_factory, result, sim)
    (result.expected_messages, result.missing_prompt_identities,
     result.unexpected_prompt_identities, result.non_prompt_messages) = await verify_prompt_identities(
        session_factory, tenant, tenant.collection_user_ids, since, now)
    result.prompt_identity_sets_verified = True
    return result


# --- command line -------------------------------------------------------
def _sqlite_clock(connection: Any, *_: Any) -> None:
    """Migration history uses PostgreSQL now(); SQLite's harness needs UTC too."""
    connection.create_function(
        "now", 0, lambda: datetime.now(timezone.utc).replace(tzinfo=None).isoformat(" ")
    )


async def setup_database(engine: Any, *, fresh: bool = False) -> None:
    """Migrate the scratch database, including indexes absent from model metadata.

    Never stamp a guessed revision onto old metadata-created tables. Without
    --fresh those are refused; with it the caller explicitly discards the whole
    scratch schema, including the old Alembic marker, before migrating again.
    A version marker alone is not evidence that migration-only indexes exist.
    """
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import MetaData, event, inspect

    if engine.dialect.name == "sqlite":
        # Checkout covers both existing pooled connections and future ones.
        # Keep this on the harness engine, not the product's database module.
        if not event.contains(engine.sync_engine, "checkout", _sqlite_clock):
            event.listen(engine.sync_engine, "checkout", _sqlite_clock)

    def migrate(connection):
        tables = set(inspect(connection).get_table_names())
        if fresh:
            metadata = MetaData()
            metadata.reflect(bind=connection)
            metadata.drop_all(bind=connection)
        elif tables and "alembic_version" not in tables:
            raise RuntimeError(
                "This harness database was made before the index checks existed. "
                "Set DATABASE_URL to a new empty scratch database and re-run to keep "
                "the old data. If you can discard every table in this scratch "
                "database, re-run with --fresh instead. No tables were deleted."
            )
        config = Config()
        config.set_main_option("script_location", str(_ROOT / "alembic"))
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
        if missing_message_indexes(connection):
            raise RuntimeError(
                "This harness database is missing required indexes. Set "
                "DATABASE_URL to a new empty scratch database and re-run to keep "
                "the old data. If you can discard every table in this scratch "
                "database, re-run with --fresh instead. No tables were deleted."
            )

    async with engine.begin() as conn:
        await conn.run_sync(migrate)


async def _main(args: argparse.Namespace) -> int:
    from shared.db import SessionLocal, engine

    await setup_database(engine, fresh=args.fresh)

    profile = PROFILES[args.profile]
    if args.smoke:
        profile = smoke(profile)
        # Not applied on top, and said out loud rather than silently dropped:
        # the smoke profile has already shrunk every wait, and the report's
        # discount line is written from ``result.wait_scale``, which is 1.0 for
        # a smoke run. Applying both would print a discount that is not the one
        # that happened.
        if args.wait_scale > 1:
            print(
                "--wait-scale was ignored: --smoke already shrinks every "
                "simulated wait.\n"
            )
    elif args.wait_scale > 1:
        profile = hurried(profile, args.wait_scale)
    result = await run_profile(
        SessionLocal,
        spec=TenantSpec(users=args.users),
        profile=profile,
        lookback_days=args.days,
        analysis_max_tasks=args.analysis_max,
        real_waits=not args.smoke,
    )
    result.wait_scale = args.wait_scale if not args.smoke else 1.0

    # Measured after collection, because both questions are about the data that
    # was collected: how much room it takes, and how fast the pages answer with
    # it in place.
    result.database = await measure_database(
        SessionLocal, users=args.users, days=args.days
    )
    if args.pages:
        result.page_timings = await time_pages(
            persona_user_id=await _a_collected_person(SessionLocal),
            window_days=args.days,
            rounds=args.page_rounds,
        )

    print(result.report())
    if args.json:
        Path(args.json).write_text(_as_json(result), encoding="utf-8")
        print(f"\nFigures written to {args.json}")
    return 0 if result.collected_everything and result.stored_nothing_twice else 1


async def _a_collected_person(session_factory: Any) -> str:
    """One licensed person's id, for the personal pages to be opened as.

    Any of them will do — the tenant is generated, so nobody is a special case —
    but it has to be somebody collection actually stored, or Your coaching would
    be timed against an empty page and report a second that means nothing.
    """
    async with session_factory() as session:
        found = await session.scalar(select(LicensedUser.user_id).limit(1))
    return str(found or "")


# ``page_figures`` lives in ``pages.py`` now, beside the ``PageTiming`` it is a
# view of, and is imported above so every caller that has always said
# ``run.page_figures`` still gets it. It moved when a third driver needed it:
# ``time_live_pages.py`` times a running deployment and touches no database at
# all, and importing this module to reach one function would have handed it a
# scratch DATABASE_URL, uvicorn, and every worker stage it has no use for.


def repository_commit() -> str:
    """The short commit the code being measured came from, or ``""``.

    Every set of figures has to be attributable to a build, so this is read
    rather than written down by hand. Empty string rather than an exception
    when git cannot answer: a measurement that worked should not be thrown away
    because its provenance could not be read, it should be reported without it.
    """
    import subprocess

    try:
        return subprocess.run(
            # ``safe.directory`` for this one command only. A full run is usually
            # launched into a container that shares the worktree but not the user
            # that owns it, and git then refuses the repository outright
            # ("detected dubious ownership") — which silently wrote an empty
            # commit into the figures of the very run the results table has to
            # attribute. Reading a SHA cannot damage anything, and the relaxation
            # does not outlive the subprocess.
            ["git", "-c", f"safe.directory={_ROOT}", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, cwd=_ROOT, check=True,
        ).stdout.strip()
    except Exception:  # pragma: no cover - a tarball with no git history
        return ""


def _as_json(result: ScaleResult) -> str:
    """The run's figures as JSON, for ``docs/scale-results.md`` to be written from.

    Hand-copying a dozen figures per profile out of five terminal reports is how
    a results table ends up disagreeing with the run that produced it, so the
    numbers are emitted in a form the write-up is built from.
    """
    import json

    figures = {
        key: value
        for key, value in vars(result).items()
        if key not in {"stages", "memory_samples", "database", "page_timings"}
    }
    return json.dumps(
        {
            "ran_at": datetime.now(timezone.utc).isoformat(),
            "commit": repository_commit(),
            "figures": figures,
            "collected_everything": result.collected_everything,
            "stored_nothing_twice": result.stored_nothing_twice,
            "workers_memory_mb": result.workers_memory_mb,
            "stages": [
                {"name": s.name, "seconds": s.seconds, "rss_mb": s.rss_mb}
                for s in result.stages
            ],
            "memory_samples": result.memory_samples,
            "database": vars(result.database) | {
                "per_1000_users_per_month_bytes": (
                    result.database.per_1000_users_per_month_bytes
                )
            } if result.database else None,
            "pages": page_figures(result.page_timings),
        },
        indent=2,
        default=str,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the Copilot Insights scale test against a fake tenant."
    )
    parser.add_argument(
        "--profile", default="calm", choices=sorted(PROFILES),
        help="which way the simulated Microsoft misbehaves",
    )
    parser.add_argument("--users", type=int, default=TenantSpec().users)
    parser.add_argument(
        "--days", type=int, default=30, help="days of history to collect"
    )
    parser.add_argument(
        "--analysis-max", type=int, default=None, dest="analysis_max",
        help="cap on conversations analysed (default: the product's own cap)",
    )
    parser.add_argument(
        "--smoke", action="store_true",
        help="shrink every wait, as the CI smoke run does",
    )
    parser.add_argument(
        "--fresh", action="store_true",
        help="discard EVERY table in the database's default schema, including migration history; scratch databases only",
    )
    parser.add_argument(
        "--wait-scale", type=float, default=1.0, dest="wait_scale",
        help=(
            "divide every simulated per-request wait by this, keeping every "
            "refusal (see faults.hurried). The report and the results table say "
            "so when it is used."
        ),
    )
    parser.add_argument(
        "--pages", action="store_true", default=True,
        help="time every page against the collected data (default)",
    )
    parser.add_argument(
        "--no-pages", action="store_false", dest="pages",
        help="skip the page timings",
    )
    parser.add_argument(
        "--page-rounds", type=int, default=3, dest="page_rounds",
        help="how many times to open each page",
    )
    parser.add_argument(
        "--json", default=None,
        help="write every figure to this file, for the results table",
    )
    return asyncio.run(_main(parser.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
