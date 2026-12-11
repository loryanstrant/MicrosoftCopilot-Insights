"""Tests for ``worker.insights.refresh_insights`` — the one function every
collection and every backfill hands off to once its own work is done.

Its docstring and its comments state an order and a set of dependencies that
nothing checks at runtime: Python does not enforce that credits are read
before the matching that spends them, or that analysis runs before the
catalogue it feeds. Reordering the dict literal, renaming a ``job_name``
suffix, or forgetting to thread ``analysis_since`` through would all pass a
type checker and a casual read, and would all be wrong — the comments in
``worker/insights.py`` say exactly why each stage sits where it does. These
tests pin that order, the Run history naming every caller relies on to tell
the stages apart, the one parameter that must reach only one stage, and the
shape of what is returned, so a reordering shows up as a failing test instead
of a quietly wrong production run.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from worker import insights

#: The suffix each stage's job is named with in Run history (``api.metrics``
#: reads these to group runs into the families an administrator thinks in —
#: see ``api/routers/admin.py``'s ``_JOB_FAMILIES``).
_STAGE_SUFFIXES = {
    "costs_quietly": "azure-cost",
    "collect_credits_quietly": "credits",
    "collect_policies_quietly": "policies",
    "match_task_credits_quietly": "task-credits",
    "analyse_quietly": "analysis",
    "frustration_quietly": "frustration",
    "catalogue_quietly": "catalogue",
    "opportunities_quietly": "opportunities",
}

#: The order the module's own comments require, and the dict key each stage's
#: return value must land on.
_EXPECTED_ORDER = [
    "costs_quietly",
    "collect_credits_quietly",
    "collect_policies_quietly",
    "match_task_credits_quietly",
    "analyse_quietly",
    "frustration_quietly",
    "catalogue_quietly",
    "opportunities_quietly",
]
_EXPECTED_KEYS = {
    "costs_quietly": "azure_cost",
    "collect_credits_quietly": "credits_collected",
    "collect_policies_quietly": "policies",
    "match_task_credits_quietly": "task_credits",
    "analyse_quietly": "analysis",
    "frustration_quietly": "frustration",
    "catalogue_quietly": "catalogue",
    "opportunities_quietly": "opportunities",
}


def _patch_all_stages(monkeypatch):
    """Replace all seven ``*_quietly`` stages, as imported into
    ``worker.insights``'s own namespace, with fakes that record the order
    they ran in and the keyword arguments they were called with.

    Patching the names on ``insights`` rather than on the modules the
    functions were defined in is deliberate: ``from worker.costs import
    costs_quietly`` already bound the name into ``worker.insights`` at import
    time, so patching ``worker.costs.costs_quietly`` instead would leave the
    call inside ``refresh_insights`` pointed at the original.

    Returns ``(calls, results)`` — ``calls`` is the ordered list of stage
    names as they ran, and ``results`` maps each stage name to the distinct
    sentinel its fake returned, so a test can check a returned dict value
    traces back to the one stage that produced it.
    """
    calls: list[str] = []
    results: dict[str, str] = {}
    for name in _EXPECTED_ORDER:
        sentinel = f"sentinel-{name}"
        results[name] = sentinel

        def make_fake(name=name, sentinel=sentinel):
            async def fake(*args, **kwargs):
                calls.append(name)
                fake.calls.append(kwargs)
                return sentinel

            fake.calls = []
            return fake

        monkeypatch.setattr(insights, name, make_fake())
    return calls, results


def _kwargs_for(stage_name: str) -> list[dict]:
    """The keyword arguments the fake for ``stage_name`` was called with."""
    return getattr(insights, stage_name).calls


async def test_the_stages_run_in_the_order_the_modules_comments_require(monkeypatch):
    """Credits must be read from Graph before task-credit matching, which reads
    the billing sessions credits collection just wrote; policies must be read
    after credits and before anything that turns a cap into a remaining
    figure; and analysis must run before the catalogue, which must run before
    opportunities, because opportunity evidence includes credits. Swapping any
    two of these would still type-check and still return a dict — only the
    order of side effects would be wrong, which is exactly what this pins.
    """
    calls, _ = _patch_all_stages(monkeypatch)

    await insights.refresh_insights(object(), prefix="scheduled")

    assert calls == _EXPECTED_ORDER


@pytest.mark.parametrize("prefix", ["scheduled", "backfill"])
async def test_every_stage_is_named_in_run_history_with_the_callers_prefix(monkeypatch, prefix):
    """``worker.main.insights_queue`` passes ``prefix="scheduled"`` and
    ``api.routers.admin._run_audit`` passes whatever the collection's own
    prefix was (e.g. "backfill"). Run history tells one tenant's stages apart
    by this name, so every stage must be called with exactly
    ``f"{prefix}-<suffix>"`` — not the bare suffix, and not the prefix alone.
    """
    _patch_all_stages(monkeypatch)

    await insights.refresh_insights(object(), prefix=prefix)

    for stage_name, suffix in _STAGE_SUFFIXES.items():
        [kwargs] = _kwargs_for(stage_name)
        assert kwargs["job_name"] == f"{prefix}-{suffix}"


async def test_analysis_since_reaches_both_independent_analysis_stages(monkeypatch):
    """``analysis_since`` is the backfill's analysis lookback
    (``docs/consolidation.md`` -> *Collection and analysis volume*): older
    collected history is counted but not scored. It must reach
    ``analyse_quietly`` and nothing else — the other six stages have no
    lookback concept at all, so one leaking into them would be silently
    accepted (as ``**kwargs`` or a stray filter) rather than failing loudly.
    """
    _patch_all_stages(monkeypatch)
    since = datetime(2026, 1, 1, tzinfo=timezone.utc)

    await insights.refresh_insights(object(), prefix="backfill", analysis_since=since)

    [analysis_kwargs] = _kwargs_for("analyse_quietly")
    assert analysis_kwargs["since"] == since
    assert _kwargs_for("frustration_quietly")[0]["since"] == since
    for stage_name in _EXPECTED_ORDER:
        if stage_name in ("analyse_quietly", "frustration_quietly"):
            continue
        [kwargs] = _kwargs_for(stage_name)
        assert "since" not in kwargs


async def test_analysis_gets_no_lookback_when_the_caller_names_none(monkeypatch):
    """A scheduled run (``worker.main.insights_queue``) never passes
    ``analysis_since`` at all. Analysis must then see ``since=None`` — i.e.
    "analyse everything that changed" — rather than some other default that
    would quietly narrow what a scheduled run judges.
    """
    _patch_all_stages(monkeypatch)

    await insights.refresh_insights(object(), prefix="scheduled")

    [analysis_kwargs] = _kwargs_for("analyse_quietly")
    assert analysis_kwargs["since"] is None


async def test_the_returned_dict_has_exactly_the_seven_documented_keys(monkeypatch):
    """Every caller (``worker.main.insights_queue``, ``api.routers.admin._run_audit``)
    reads specific keys back out of this dict — ``worker.main.backlog_retry_seconds``
    reads ``stats["analysis"]``, for instance. A renamed or dropped key would
    break that reader silently rather than at the call site, so the key set
    and the stage that fills each one are pinned exactly, each against a
    distinct sentinel so a value landing on the wrong key is caught too.
    """
    _, results = _patch_all_stages(monkeypatch)

    out = await insights.refresh_insights(object(), prefix="scheduled")

    assert set(out.keys()) == set(_EXPECTED_KEYS.values())
    for stage_name, key in _EXPECTED_KEYS.items():
        assert out[key] == results[stage_name]


async def test_a_real_unconfigured_tenant_survives_every_stage(session):
    """The real end-to-end case, with no monkeypatching: a freshly-created
    tenant has no Azure subscriptions, no Graph credentials and no Azure
    OpenAI endpoint configured, yet ``worker.main.insights_queue`` calls this
    after every scheduled collection regardless. Each ``*_quietly`` wrapper
    is documented to catch its own stage's failure and never undo the
    collection that triggered it — this is the test that actually drives that
    promise against the real functions rather than trusting the docstrings.
    """
    from shared.db import SessionLocal

    out = await insights.refresh_insights(SessionLocal, prefix="manual")

    assert set(out.keys()) == set(_EXPECTED_KEYS.values())


async def test_frustration_defers_paid_calls_after_brief_quota_pressure(monkeypatch):
    _patch_all_stages(monkeypatch)
    async def quota(*args, **kwargs):
        return {"backlog": 2, "waiting_for_quota": 2, "retry_after_seconds": 700}
    monkeypatch.setattr(insights, "analyse_quietly", quota)
    await insights.refresh_insights(object(), prefix="scheduled")
    assert _kwargs_for("frustration_quietly")[0]["max_tasks"] == 0
