"""Run the Researcher identity/report regressions on an explicitly disposable DB."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from sqlalchemy.engine import make_url

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
url = make_url(os.environ.get("DATABASE_URL", "sqlite://"))
if (
    os.environ.get("COPILOT_RESEARCHER_TEST_DATABASE") != "yes"
    or url.get_backend_name() != "postgresql"
    or url.database not in {"ci", "researcher_test"}
):
    raise SystemExit(
        "Refusing: explicit throwaway PostgreSQL Researcher test database required"
    )
os.environ.update(
    RUN_MIGRATIONS_ON_STARTUP="false",
    ADMIN_USERNAME="",
    ADMIN_PASSWORD="",
    APP_ENV="test",
)

from shared.db import Base, SessionLocal, engine  # noqa: E402
import shared.models  # noqa: E402,F401
from tests import test_researcher_apps as checks  # noqa: E402


async def main():
    cases = [
        (
            "combined selectors",
            checks.test_existing_prompt_labels_and_all_selector_sources_agree,
            (True,),
        ),
        (
            "History selectors",
            checks.test_existing_prompt_labels_and_all_selector_sources_agree,
            (False,),
        ),
        (
            "source comparison",
            checks.test_researcher_source_comparison_counts_the_same_prompt_once,
            (),
        ),
        (
            "old attribution",
            checks.test_older_outside_scope_candidate_is_rechecked_without_mutating_it,
            (),
        ),
        (
            "revision and content",
            checks.test_inactive_revision_evidence_and_missing_content_do_not_cross_identity,
            (),
        ),
        (
            "compound filters",
            checks.test_researcher_filter_intersects_dates_people_and_never_widens_cowork,
            (),
        ),
    ]
    cases.append(
        (
            "legacy combined app queries",
            checks.test_legacy_combined_queries_accept_the_researcher_app_filter,
            (),
        )
    )
    cases.append(
        (
            "invalid published identity",
            checks.test_invalid_published_identity_does_not_relabel_legacy_history,
            (),
        )
    )
    cases.extend(
        [
            (
                "nested Studio exclusion",
                checks.test_empty_outer_agent_id_does_not_hide_nested_studio_identity,
                (),
            ),
            (
                "nested Researcher identity",
                checks.test_empty_outer_identity_uses_the_same_nested_fallback_as_extraction,
                (),
            ),
            (
                "numeric source totals",
                checks.test_researcher_numeric_source_counts_with_successful_read_coverage,
                (),
            ),
        ]
    )
    cases.extend(
        (
            "old sibling " + value,
            checks.test_old_scope_rejection_cannot_mask_conflicting_sibling_evidence,
            (value,),
        )
        for value in ("non_prompt", "contradiction", "thread_conflict")
    )
    cases += [
        (
            "reject " + change,
            checks.test_wrong_or_malformed_evidence_never_relabels_history,
            (change,),
        )
        for change in (
            "user",
            "thread",
            "message",
            "tenant",
            "workload",
            "operation",
            "name_only",
            "contradiction",
            "thread_conflict",
            "numeric_flag",
            "studio_agent",
        )
    ]
    cases += [
        (
            "exclude " + app,
            checks.test_excluded_history_apps_are_not_reclassified_as_researcher,
            (app,),
        )
        for app in ("ProactiveChat", "PredictiveChat", "M365AdminCenter")
    ]
    try:
        for label, check, args in cases:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.drop_all)
                await connection.run_sync(Base.metadata.create_all)
            async with SessionLocal() as session:
                await check(session, *args)
            print("PASS " + label, flush=True)
    finally:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
