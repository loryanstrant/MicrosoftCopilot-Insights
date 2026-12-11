"""The seeded demo spreads across the Copilot apps, in the label the pages read.

``tests/test_demo_seed.py`` already checks that the seed writes more than one
``app_class``. That is the collected field, not the shown one: every page that
says "app" — the Usage KPI "Apps in use", the "Each Copilot app" table, the
"Each month, by app" chart and the per-person "Apps used" column — reads
:data:`shared.models.APP_LABEL`, which prefers ``Conversation.app_name`` and
falls back to the literal ``"Cowork"`` whenever ``is_cowork`` is set.

So a seed that stamped ``app_class`` correctly and left ``app_name`` NULL would
pass the existing test and still show one bar saying Cowork, 100%, which is
exactly what a demo tenant looked like before the apps were seeded at all. This
file asserts the thing a viewer actually sees.
"""
from __future__ import annotations

from sqlalchemy import func, select

from scripts import seed_demo
from shared.db import SessionLocal
from shared.models import APP_LABEL, Conversation, UNKNOWN_APP

#: Fewer than this and the apps visual has nothing to show. Deliberately well
#: under what the seed actually produces — the point is to catch a collapse back
#: to one app, not to pin the rate table in ``seed_demo._CHAT_APPS``.
MIN_DISTINCT_APPS = 4


async def test_seeded_demo_shows_several_copilot_apps_by_the_label_pages_read():
    from api.usage import AppFilter, app_trends
    from shared.copilot_apps import APP_NAMES

    await seed_demo.seed(reset=True)
    async with SessionLocal() as s:
        counts = dict(
            (
                await s.execute(
                    select(APP_LABEL, func.count()).group_by(APP_LABEL)
                )
            ).all()
        )
        trend = await app_trends(s, f=AppFilter())
        unnamed = await s.scalar(
            select(func.count()).select_from(Conversation).where(Conversation.app_name.is_(None))
        )

    assert {row["app_name"] for row in trend["rows"]} == set(counts)
    assert all(row["prompts"] > 0 for row in trend["rows"])
    assert len(counts) >= MIN_DISTINCT_APPS, f"only {len(counts)} app label(s): {sorted(counts)}"

    # Not just "more than one": the apps a tenant expects to recognise.
    assert {"Copilot Chat", "Cowork", "Outlook", "Teams", "Word", "Excel"} <= set(counts)

    # Nothing invented. Every label is a name the product itself knows, so the
    # demo can never teach a viewer an app that does not exist.
    assert set(counts) == set(APP_NAMES.values())
    assert UNKNOWN_APP not in counts

    # Every conversation carries its own app name. Left NULL, APP_LABEL falls
    # through to the ``is_cowork`` branch and a tenant's whole demo reads as
    # Cowork however many apps were stamped on the messages.
    assert unnamed == 0

    # Cowork is one app among many rather than the whole demo.
    cowork = counts["Cowork"] / sum(counts.values())
    assert 0.1 < cowork < 0.5, f"Cowork is {cowork:.0%} of the demo"
