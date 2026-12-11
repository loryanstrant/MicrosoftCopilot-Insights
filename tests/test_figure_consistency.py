"""Display contracts: identical named figures must not acquire a second source.

The API's seeded arithmetic is checked separately. These guards catch a UI
repricing a rounded value, and KPI labels reused for another field even when
today's fixture happens to give both fields the same number.
"""
from pathlib import Path
import re

import json
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "frontend" / "src"


def test_cost_summary_uses_the_server_priced_amount_in_both_breakdowns():
    text = (SRC / "pages" / "ExecCostPage.tsx").read_text()
    assert "fmtCreditsMoney" not in text, "Do not reprice display-rounded credits; use each row's server cost."
    assert "fmtMoney(d.cost, cur)" in text
    assert "fmtMoney(u.cost, cur)" in text


def test_percentage_scale_is_never_guessed_from_the_value():
    # Prompt quality was the last call site, and with it migrated the helper
    # itself is gone (#132). Anything reintroducing a value-inferred scale,
    # helper or page, fails here rather than waiting for the next audit.
    offenders = []
    for p in [*SRC.rglob("*.tsx"), *SRC.rglob("*.ts")]:
        if re.search(r"\bpctSmart\b", p.read_text()):
            offenders.append(str(p.relative_to(SRC)))
    assert not offenders, f"Prove each scale and use sharePct or pct: {offenders}"


def _figure_sources(*args):
    return json.loads(subprocess.check_output(
        ["node", str(ROOT / "tests" / "figure_sources.mjs"), *args], cwd=ROOT, text=True,
    ))


def _conflicts(figures):
    seen, conflicts = {}, []
    for f in figures:
        key = (f["file"], f["label"])
        if key in seen and seen[key] != f["source"]:
            conflicts.append(f)
        seen[key] = f["source"]
    return conflicts


def test_named_figure_components_do_not_repeat_a_label_from_another_source():
    # AST, not a regex over angle brackets: nested JSX and expressions are parsed.
    # Covers KpiCard, Gauge, Stat and Donut centres; prose/table semantics still
    # need the audit matrix and seeded reconciliation, never inferred from labels.
    if not (ROOT / "frontend/node_modules/typescript").exists():
        pytest.skip("AST check runs in frontend CI after npm ci; no compiler installed here")
    assert not _conflicts(_figure_sources()), "Same named figure uses two sources on one page"
    assert _conflicts(_figure_sources("--self-test")), "Detector must reject a duplicated Waiting figure"


async def test_seeded_additive_figures_and_shared_counts_reconcile(session):
    from datetime import date, timedelta
    from scripts.seed_demo import seed
    from api import metrics, usage, surfaces, licences
    from sqlalchemy import func, select
    from shared.models import Conversation

    await seed(reset=True)
    end = await session.scalar(select(func.max(Conversation.conversation_date)))
    cuts = [{}, {"date_from": end - timedelta(days=29), "date_to": end},
            {"departments": ["Finance"]}, {"users": ["user-02"]},
            {"kinds": ["scheduled"]}, {"apps": ["Word"]}]
    for cut in cuts:
        app = usage.AppFilter(**cut)
        report = await usage.usage_report(session, f=app)
        total = report["summary"]["conversations"]
        assert sum(r["conversations"] for r in report["apps"]) == total
        assert sum(r["conversations"] for r in report["monthly"]) == total
        assert sum(r["conversations"] for r in report["departments"]) == total
        people = await usage.usage_people(session, f=app, limit=None)
        assert sum(r["conversations"] for r in people["rows"]) == total
        assert (await surfaces.where_used(session, f=app))["summary"]["conversations"] == total
        f = metrics.TaskFilter(**cut)
        summary = await metrics.summary(session, f=f)
        assert sum(r["tasks"] for r in await metrics.daily(session, f=f)) == summary["tasks"]
        breakdown = await metrics.breakdown(session, f=f, anonymous=False)
        assert sum(r["tasks"] for r in breakdown["kinds"]) == summary["tasks"]
        quality = await metrics.analysis_report(session, f=metrics.TaskFilter(**cut, cowork_only=False))
        assert sum(r["tasks"] for r in quality["score_distribution"]) == quality["scored"]
        cost = await metrics.cost_report(session, f=f, with_headroom=False)
        # Each part is display-rounded separately; permit only the mathematical
        # rounding budget, never a missing row's worth of cost.
        parts = cost["departments"]
        assert abs(sum(r["credits"] for r in parts) - cost["credits"]) <= (len(parts) + 1) * 0.05 + 1e-8
        executive = await metrics.exec_costs(session, f=f)
        for row in executive["use_cases"]:
            original = next(r for r in cost["use_cases"] if r["name"] == row["name"])
            assert row["cost"] == original["cost"]
    seats = await licences.licence_report(session)
    for key in ("seats", "assigned", "unassigned"):
        assert sum(r[key] for r in seats["subscriptions"]) == seats["summary"][key]


def test_the_personal_page_names_its_two_populations_separately():
    text = (SRC / "pages" / "PersonalPage.tsx").read_text()
    assert 'label="Your Cowork tasks"' in text
    assert 'Your conversations<InfoTip>Every Copilot conversation' in text
    assert "showPerson: false, showApp: true" in text
    assert 'label="Your tasks"' not in text


def test_patterns_names_the_heatmap_population_not_the_table_population():
    text = (SRC / "pages" / "PatternsPage.tsx").read_text()
    assert 'title="When Cowork is used"' in text
    assert "Cowork only · day and hour" in text


def test_admin_analysis_percentage_uses_the_count_backed_boundary():
    text = (SRC / "pages" / "AdminOverviewPage.tsx").read_text()
    assert "const pct = countShare" in text
    assert "Math.round" not in text


def test_pricing_guard_discriminates_the_rounding_error():
    # The two arithmetic paths really can disagree. No mock model or tenant.
    original, price = 413.97, 0.0175
    assert round(original * price, 2) == 7.24
    assert round(round(original, 1) * price, 2) == 7.25
