"""Seed synthetic Microsoft Copilot data so the dashboards render without live Graph.

Generates a realistic spread of Copilot activity directly into the database — no
Microsoft Graph or Azure OpenAI calls. Use it to explore the UI locally or in a
demo environment.

Run inside the container / venv::

    python -m scripts.seed_demo            # add demo data
    python -m scripts.seed_demo --reset    # replace existing demo data
    python -m scripts.seed_demo --clear    # remove demo data and exit

What it writes, and nothing else: a fictional directory (``user-NN`` ids that
can never collide with a real Entra object ID), conversations and messages whose
ids start with ``demo-``, a fortnight of collection runs marked as demo in their
stats, a licence history whose subscription ids start with ``demo-`` too, and
credit rows marked as demo in their ``note``. Clearing removes exactly those
rows, so it is safe to run against a database that also holds real data. Where
a tenant has already collected its own credit figures for a month, a day or a
balance, the demo leaves them alone and says so rather than replacing them
with invented numbers. Credentials and passwords are never touched; the only
thing clearing changes about a sign-in account is that the local administrator
keeps the organisation-wide access the demo was giving them
(``shared/demo_access.py``).

The Cowork tasks are shaped like real Cowork use rather than random noise: most
are a single brief that Cowork works through over a run of progress updates,
some have a follow-up or two, and three people run scheduled tasks — the same
brief, word for word, at the same local time on a regular cadence — so the
patterns a later release detects are present in the demo too.

Two kinds of conversation, because a tenant has two kinds. Cowork tasks are the
long delegated work above. Alongside them, a much larger number of short
conversations in Copilot Chat, in Teams, and in the Copilot pane inside Word,
Excel, PowerPoint, Outlook, Loop and OneNote — which is where most Copilot use
actually happens, and which leaves Cowork as a visible minority of the demo
rather than the whole of it. Each is stamped with the app it came from, so the
Overview's most-used app, the Copilot apps chart and the whole Where it's used
page have something to say.

Purview audit records are seeded for the Cowork tasks only. Everything the audit
log drives — tools, models, files and approvals — is a Cowork surface, so a
fabricated audit record for a chat conversation would add rows no page reads.
"""
from __future__ import annotations

import argparse
import asyncio
import random
import sys
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select

from scripts._demo_tenant import COMPANY, DOMAIN
from shared.copilot_apps import COWORK_APP_CLASS, COWORK_CONVERSATION_TYPE, app_class
from shared.db import SessionLocal
from shared.demo_access import keep_local_admin_view
from shared.models import (
    COWORK_ONLY,
    CollectionCoverage,
    AppConfig,
    AuditRecord,
    AzureDailyCost,
    CoworkUsageReport,
    CreditBalance,
    CreditConsumption,
    CreditDayStatus,
    CreditFundingMonth,
    CreditImport,
    CreditSession,
    CreditUserDay,
    EntraUser,
    JobRun,
    LicenseCount,
    LicenseAssignment,
    LicenseSnapshot,
    LicensedUser,
    Message,
    MessageAnalysis,
    PromptFrustration,
    Opportunity,
    Conversation,
    ConversationAnalysis,
    ConversationApproval,
    ConversationAudit,
    ConversationCost,
    ConversationCredit,
    ConversationFile,
    ConversationInsight,
    ConversationTool,
)
from worker import brief_quality as bq
from worker.audit import summarise_audit
from worker.derive import derive_all
from worker.conversations import summarise
from worker.transforms import ORIGIN_TYPED

DEMO_PREFIX = "demo-"
DEMO_USER_PREFIX = "user-"
LOCAL_TZ = ZoneInfo("Australia/Sydney")
DAYS = 90
# Copilot's bot identity used to be stamped on the "response" messages this
# file seeded. There are none now — prompts-only retention — so there is no
# bot id left to carry.

# The directory behind the demo tasks. Two people hold a licence and have no
# Cowork activity at all, which is the row a tenant most wants to find on the
# Tenant users listing and would never appear if everyone here had activity.
#
# Ids are ``user-NN`` rather than GUIDs on purpose: they cannot collide with a
# real Entra object ID, so demo data and live data can never be confused for
# each other even in the same database.
_PERSONAS: list[tuple[str, str, str, str, str, str, str | None]] = [
    # (id, name, job title, department, office, country, manager)
    ("user-00", "Nadia Okonjo", "Chief Operating Officer", "Executive", "Melbourne", "Australia", None),
    ("user-01", "Tomas Lindqvist", "Head of Finance", "Finance", "Melbourne", "Australia", "user-00"),
    ("user-02", "Elsie Duarte", "Programme Manager", "Operations", "Melbourne", "Australia", "user-00"),
    ("user-03", "Priya Raghunathan", "Financial Analyst", "Finance", "Sydney", "Australia", "user-01"),
    ("user-04", "Callum Reidy", "Management Accountant", "Finance", "Sydney", "Australia", "user-01"),
    ("user-05", "Marta Kowalczyk", "Operations Lead", "Operations", "Wellington", "New Zealand", "user-02"),
    ("user-06", "Dev Anand", "Business Analyst", "Operations", "Wellington", "New Zealand", "user-02"),
    ("user-07", "Grace Mbeki", "Marketing Manager", "Marketing", "Brisbane", "Australia", "user-00"),
    ("user-08", "Hiroshi Tanaka", "Content Strategist", "Marketing", "Brisbane", "Australia", "user-07"),
    ("user-09", "Aoife Brennan", "People Partner", "People", "Dublin", "Ireland", "user-00"),
    ("user-10", "Samir Haddad", "IT Service Manager", "Technology", "Melbourne", "Australia", "user-00"),
    ("user-11", "Jo Whitcombe", "Solution Architect", "Technology", "Melbourne", "Australia", "user-10"),
    ("user-12", "Rhiannon Pryce", "Legal Counsel", "Legal", "Cardiff", "United Kingdom", "user-00"),
    ("user-13", "Ben Osei", "Procurement Specialist", "Finance", "Manchester", "United Kingdom", "user-01"),
    # Enough people that Operations and Finance are big enough to compare
    # against, while the smaller departments stay under the disclosure floor.
    ("user-14", "Yusuf Demir", "Operations Analyst", "Operations", "Wellington", "New Zealand", "user-02"),
    ("user-15", "Carys Llewellyn", "Process Improvement Lead", "Operations", "Melbourne", "Australia", "user-02"),
    ("user-16", "Thabo Molefe", "Service Delivery Manager", "Operations", "Brisbane", "Australia", "user-05"),
    ("user-17", "Ingrid Sørensen", "Logistics Coordinator", "Operations", "Wellington", "New Zealand", "user-05"),
    ("user-18", "Lucia Ferrari", "Commercial Analyst", "Finance", "Sydney", "Australia", "user-01"),
    ("user-19", "Owen Tibbett", "Payroll Manager", "Finance", "Manchester", "United Kingdom", "user-01"),
    ("user-20", "Anjali Kapoor", "Treasury Analyst", "Finance", "Melbourne", "Australia", "user-03"),
    ("user-21", "Mateo Silva", "Campaign Manager", "Marketing", "Brisbane", "Australia", "user-07"),
    ("user-22", "Fiona Achebe", "Talent Acquisition Lead", "People", "Dublin", "Ireland", "user-09"),
    ("user-23", "Petr Novak", "Platform Engineer", "Technology", "Melbourne", "Australia", "user-10"),
]

# Everyone except two — a directory with universal licensing tells a tenant
# nothing about who is missing one.
_UNLICENSED = {"user-08", "user-09"}

# The persona the local admin account is bound to while demo data is loaded, so
# the personal pages can be reached without an Entra sign-in. Chosen for having
# a manager, a team around them and a middling amount of activity.
DEMO_PERSONA_USER_ID = "user-02"

# The personas the task generator deliberately leaves alone: they hold a
# licence and have no Cowork activity at all, so adoption is short of 100% and
# the Tenant users page has the rows it is most often opened to find.
_INACTIVE_PERSONAS = {"user-06", "user-12", "user-13", "user-17", "user-19"}


def _active_persona_ids() -> list[str]:
    # Cowork needs a Copilot licence, so the unlicensed have no tasks either.
    return [
        uid
        for uid, *_ in _PERSONAS
        if uid not in _INACTIVE_PERSONAS and uid not in _UNLICENSED
    ]


# The personas who never type anything into any Copilot, in any app. Four of
# them, out of the twenty-two holding a licence, so adoption is short of 100%
# however widely you look and the unused-licence finding on Wastage has
# something real to count.
#
# Rhiannon Pryce (user-12) is deliberately NOT one of them. She is in
# ``_INACTIVE_PERSONAS`` above, so she has no Cowork task at all, and she uses
# Copilot Chat every week — the "has Copilot, uses it, has never opened Cowork"
# person a tenant wants to find and could not see at all in a demo where Cowork
# was the only app anyone used.
_CHAT_SILENT = {"user-06", "user-13", "user-17", "user-19"}


def _chat_persona_ids() -> list[str]:
    # Copilot needs a licence wherever it is used, so the unlicensed are absent
    # from the chat apps too.
    return [
        uid
        for uid, *_ in _PERSONAS
        if uid not in _CHAT_SILENT and uid not in _UNLICENSED
    ]


def _persona_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for uid, name, title, dept, office, country, manager in _PERSONAS:
        local = name.lower().replace(" ", ".").replace("'", "")
        rows.append(
            {
                "user_id": uid,
                "upn": f"{local}@{DOMAIN}",
                "email": f"{local}@{DOMAIN}",
                "display_name": name,
                "job_title": title,
                "company_name": COMPANY,
                "department": dept,
                "office_location": office,
                "country": country,
                "manager_id": manager,
                "account_enabled": True,
                "user_type": "Member",
                "has_copilot_license": uid not in _UNLICENSED,
            }
        )
    return rows


# The two Copilot-granting subscriptions behind the Licences page, named the
# way worker.licensing.KNOWN_COPILOT_SKUS names a real tenant's. ``sku_id`` is
# the marker: ``license_counts`` has no ``note`` column like the credit
# tables below, so there is nothing to write "demo data" into, and nothing to
# scope a delete to a conversation or a user id. A real Microsoft Graph
# subscription id is a GUID; these carry the same ``demo-`` prefix every other
# id in this file does, which is what lets ``_clear_demo_rows`` remove exactly
# these rows and never a real tenant's own collected seats.
_LICENCE_SKUS: tuple[tuple[str, str], tuple[str, str]] = (
    (f"{DEMO_PREFIX}copilot-m365", "Microsoft 365 Copilot"),
    (f"{DEMO_PREFIX}copilot-sales", "Microsoft 365 Copilot for Sales"),
)


async def _seed_license_counts(session, today: date) -> int:
    """A subscription history for the Licences page, over the same
    :data:`DAYS` window as the rest of the demo.

    Two subscriptions, because that is the case the page's own summing
    exists for (:mod:`api.licences`). Seats bought (``enabled``) stay a few
    ahead of seats handed out (``allocated``), and both climb slowly rather
    than in one jump — a tenant buying a little headroom and assigning it as
    people take the licence up, never the other way round. The window ends
    with the two subscriptions' assigned seats summing to exactly the number
    of personas above holding a Copilot licence (``len(_PERSONAS) -
    len(_UNLICENSED)``), so the Licences page and the Tenant users page tell
    the same story about how many people actually have Copilot.

    Written directly in the shape :func:`worker.ingest.sync_license_counts`
    collects — one row per granting subscription per day — rather than
    through that function, because there is no live Graph response here for
    it to run over.
    """
    # Roll out the final five seats to Legal and the four quiet holders.
    roster = sorted(
        ((uid, department) for uid, _, _, department, *_ in _PERSONAS if uid not in _UNLICENSED),
        key=lambda pair: (pair[0] in _CHAT_SILENT, pair[0] == "user-12"),
    )
    count = 0
    for offset in range(DAYS):
        day = today - timedelta(days=DAYS - 1 - offset)
        ratio = offset / (DAYS - 1)
        main_enabled = 18 if ratio < 0.45 else 19 if ratio < 0.80 else 20
        main_allocated = 14 if ratio < 0.15 else 15 if ratio < 0.40 else 16 if ratio < 0.70 else 17
        sales_enabled = 5 if ratio < 0.55 else 6
        sales_allocated = 3 if ratio < 0.20 else 4 if ratio < 0.65 else 5
        session.add(LicenseSnapshot(recorded_date=day, tenant_id=DOMAIN,
                                    captured_at=datetime.combine(day, time(), timezone.utc)))
        for uid, department in roster[:main_allocated + sales_allocated]:
            session.add(LicenseAssignment(recorded_date=day, tenant_id=DOMAIN,
                                          user_id=uid, department=department))
        for (sku_id, sku_name), enabled, allocated in (
            (_LICENCE_SKUS[0], main_enabled, main_allocated),
            (_LICENCE_SKUS[1], sales_enabled, sales_allocated),
        ):
            session.add(
                LicenseCount(
                    recorded_date=day,
                    sku_id=sku_id,
                    sku_name=sku_name,
                    status="Enabled",
                    enabled=enabled,
                    allocated=allocated,
                    available=max(enabled - allocated, 0),
                    suspended=0,
                    warning=0,
                    locked_out=0,
                )
            )
            count += 1
    return count


# Marks a job_runs row as demo data, so clearing the demo removes exactly these
# rows and never a record of something that really ran.
_DEMO_RUN_MARK = "demo"


async def _delete_demo_job_runs(session) -> None:
    """Remove only the seeded runs, never a record of something that really ran.

    Matched in Python on the marker in ``stats`` rather than with a JSON
    containment operator, because this script has to work on SQLite as well as
    Postgres and the syntax for that differs between them.
    """
    rows = (await session.execute(select(JobRun))).scalars().all()
    for row in rows:
        if isinstance(row.stats, dict) and row.stats.get(_DEMO_RUN_MARK):
            await session.delete(row)


async def _seed_job_runs(session, today: date, rng: random.Random) -> int:
    """A fortnight of collection runs for Run history.

    Including a failure and a run still in progress. A log where everything
    always succeeded teaches nobody what a failure looks like, and until this
    existed the in-progress indicator was mapped but had never been rendered
    anywhere.
    """
    # The day the nightly collection broke, far enough back that it is not the
    # newest row — a failure at the top of the list is easy; one buried in the
    # middle is what people actually have to spot.
    failed_day = 9
    runs: list[JobRun] = []

    def at(days_ago: int, hour: int, minute: int = 0) -> datetime:
        d = today - timedelta(days=days_ago)
        return datetime(d.year, d.month, d.day, hour, minute, tzinfo=timezone.utc)

    for days_ago in range(13, -1, -1):
        started = at(days_ago, 2)
        if days_ago == failed_day:
            runs.append(
                JobRun(
                    job_name="scheduled",
                    started_at=started,
                    finished_at=started + timedelta(seconds=42),
                    status="failed",
                    stats={
                        _DEMO_RUN_MARK: True,
                        "error": (
                            "Microsoft Graph returned 429 (throttled) on "
                            "getAllEnterpriseInteractions; retries exhausted"
                        ),
                        "copilot": {"messages": 0, "prompts": 0, "conversations": 0},
                    },
                )
            )
            continue
        runs.append(
            JobRun(
                job_name="scheduled",
                started_at=started,
                finished_at=started + timedelta(minutes=3, seconds=12),
                status="success",
                stats={
                    _DEMO_RUN_MARK: True,
                    "copilot": {
                        "users": len(_PERSONAS) - len(_UNLICENSED),
                        "messages": rng.randint(40, 160),
                        "prompts": rng.randint(4, 18),
                        "conversations": rng.randint(3, 14),
                    },
                    "entra_users": len(_PERSONAS),
                    "licensed_users": len(_PERSONAS) - len(_UNLICENSED),
                    "copilot_skus": 2,
                },
            )
        )

    # One historical backfill, which is where the older tasks came from. It
    # writes "completed" rather than "success" — the same outcome under a
    # different word, because a different module wrote the row.
    backfill_started = at(12, 21)
    runs.append(
        JobRun(
            job_name="backfill",
            started_at=backfill_started,
            finished_at=backfill_started + timedelta(hours=1, minutes=48),
            status="completed",
            stats={
                _DEMO_RUN_MARK: True,
                "users": len(_PERSONAS),
                "prompts": 412,
                "messages": 3980,
                "lookback_days": 90,
                "cancelled": False,
            },
        )
    )

    # Somebody pressing Run now, and a user refresh still going. The running row
    # has no finished_at, which is what makes the duration column show a dash and
    # the status show as in progress.
    manual_started = at(3, 14, 35)
    runs.append(
        JobRun(
            job_name="manual",
            started_at=manual_started,
            finished_at=manual_started + timedelta(minutes=2, seconds=51),
            status="success",
            stats={
                _DEMO_RUN_MARK: True,
                "copilot": {"messages": 58, "prompts": 6, "conversations": 5},
                "entra_users": len(_PERSONAS),
            },
        )
    )
    runs.append(
        JobRun(
            job_name="users",
            started_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            finished_at=None,
            status="running",
            stats={_DEMO_RUN_MARK: True},
        )
    )

    for r in runs:
        session.add(r)
    return len(runs)



# How much each person leans on Cowork: tasks per fortnight, on average. A real
# tenant has a few heavy users, a middle, and people who tried it once.
_ENGAGEMENT: dict[str, float] = {
    "user-00": 1.5, "user-01": 2.0, "user-02": 3.0, "user-03": 5.0, "user-04": 1.0,
    "user-05": 2.5, "user-06": 0.5, "user-07": 3.5, "user-08": 1.0, "user-09": 0.5,
    "user-10": 4.0, "user-11": 6.0, "user-14": 1.5, "user-15": 2.5, "user-16": 1.0,
    "user-17": 0.5, "user-18": 3.0, "user-19": 0.5, "user-20": 1.5, "user-21": 2.0,
    "user-22": 1.0, "user-23": 4.5,
}

# (brief, follow-ups it may attract, final summary). Written the way people
# actually brief Cowork: some terse, some thorough.
_BRIEFS: list[tuple[str, list[str], str]] = [
    (
        "Pull together everything we have on the Strant Freight renewal — emails, the last "
        "two QBR decks and the Teams thread — and draft a one-page position paper for "
        "Thursday's account review. Flag anything that looks like a risk.",
        ["Make the risks section a table with an owner column.", "Shorter. Half a page."],
        "I've drafted the Strant Freight position paper and saved it to your OneDrive as "
        "**Strant Freight renewal – position paper.docx**. It covers commercial history, "
        "open issues and three risks (pricing pressure, a stalled integration, and a "
        "sponsor change).",
    ),
    (
        "Summarise my unread email from this week.",
        [],
        "You have 23 unread messages. Four need a reply from you; the rest are "
        "notifications and FYIs. Summary below, grouped by sender.",
    ),
    (
        "Build a budget-vs-actual workbook for Q3 from the finance extracts in the "
        "Finance > Reporting folder. One sheet per cost centre, plus a summary with a "
        "variance chart.",
        ["Add a column for variance as a percentage.", "Highlight anything over 10%."],
        "Done — **Q3 budget vs actual.xlsx** has 7 cost-centre sheets and a summary "
        "with a variance chart. Two cost centres are more than 10% over.",
    ),
    (
        "create a deck about our product",
        ["For the board, about the roadmap.", "10 slides max, use the brand template."],
        "I've created **Product roadmap – board.pptx** (10 slides) using the brand "
        "template.",
    ),
    (
        "Find every contract in the Legal library that renews in the next 90 days and "
        "list them with counterparty, value, renewal date and notice period. Read-only — "
        "don't change anything.",
        [],
        "I found 9 contracts renewing in the next 90 days. Two have notice periods that "
        "expire within 3 weeks. The list is below and saved as a CSV.",
    ),
    (
        "Research the top five competitors' public pricing for mid-market plans and put "
        "it in a comparison table with sources.",
        ["Add a row for us."],
        "Here's the comparison table with sources for each price point.",
    ),
    (
        "Draft a reply to Priya's email about the onboarding delays. Keep it short and "
        "propose a call next week.",
        [],
        "I've drafted a reply in your Drafts folder proposing Tuesday or Wednesday next "
        "week. I haven't sent it.",
    ),
    (
        "Go through the action items from yesterday's steering committee and create a "
        "task for each owner in Planner with due dates from the minutes.",
        ["Assign the unowned ones to me."],
        "Created 11 Planner tasks across 5 owners. Three items had no owner and are now "
        "assigned to you.",
    ),
    (
        "Analyse the customer survey export in my OneDrive. Themes, sentiment by "
        "segment, and the five most actionable comments.",
        ["Can you split enterprise and SMB?"],
        "The survey has 1,284 responses. The strongest themes are onboarding speed and "
        "reporting. Sentiment is lowest in the SMB segment.",
    ),
    (
        "help with the thing from the meeting",
        ["The supplier evaluation — score the three bids against our criteria."],
        "I've scored the three supplier bids against your eight criteria. Strant Logistics "
        "comes out ahead on cost and SLA.",
    ),
    (
        "Prepare a briefing note on the new procurement policy for my team: what "
        "changes, what it means for us, and what we need to do by when.",
        [],
        "Your briefing note is saved as **Procurement policy – team briefing.docx**.",
    ),
    (
        # The one brief that genuinely contains what the governance flags exist
        # to find: a named employee, a health detail and a salary. Without it
        # the sensitive-information flag has nothing to show on any screen, and
        # a flag nobody has seen working is a flag nobody trusts. Dale
        # Harrington is invented and is deliberately not one of the demo
        # personas, so no person in the directory is implied to be unwell.
        "Draft a return-to-work letter for Dale Harrington in warehouse operations. They have "
        "been signed off with a back injury since July and occupational health recommends four "
        "weeks of light duties. Their salary is 68,400 and the phased return is at full pay. Use "
        "the template in People > Templates.",
        ["Add a line about a review meeting at the end of the four weeks."],
        "I've drafted **Return to work letter – phased return.docx** in your OneDrive from the "
        "People template. It sets out the four weeks of light duties, the pay arrangement and a "
        "review meeting at the end.",
    ),
    (
        "Reconcile the September expense claims against the corporate card statement "
        "and list anything that doesn't match.",
        # The second follow-up is mild, obviously placeholder workplace grumbling —
        # not real profanity — so a MessageAnalysis row has something to flag the
        # profanity confidence on (shared.governance). It is a new line, not a
        # rewrite of either existing prompt.
        ["Include the claimant's manager for each mismatch.",
         "This is taking forever — just bloody list what's missing and I'll chase it myself."],
        "I matched 212 of 219 transactions. Seven don't reconcile; they're listed below "
        "with the claimant's manager.",
    ),
]

# Scheduled tasks: (owner, brief, local time, weekdays the schedule fires on).
# The brief is the Cowork-rewritten form a schedule actually posts each run.
_SCHEDULES: list[tuple[str, str, time, set[int]]] = [
    (
        "user-11",
        "Review files accessible to Jo Whitcombe in Microsoft 365 that were created or "
        "shared with them today, up to the time this review runs. Include OneDrive, "
        "accessible SharePoint locations, and files shared through email or Teams. Send a "
        "concise email summary to Jo Whitcombe only, listing each file's name, link, who "
        "shared it and a one-line summary. If nothing matches, say so.",
        time(16, 30),
        {0, 1, 2, 3, 4},
    ),
    (
        "user-03",
        "Review Priya Raghunathan's inbox for emails received during the previous seven "
        "days from senders outside the organisation. Group by account and sender and "
        "produce three buckets: awaiting my reply, awaiting someone else, and closed. For "
        "each item awaiting a reply, give the ask, how long it has waited and a "
        "recommended next step. Post the review to Priya's Teams self-chat only. "
        "Read-only: draft nothing and send nothing to anyone else.",
        time(7, 30),
        {0},
    ),
    (
        "user-23",
        "Check the platform team's Teams channel and the incident mailbox for anything "
        "raised since the last run that has not been acknowledged. List each item with "
        "who raised it, when, and a suggested owner, and post the list to Petr Novak's "
        "Teams self-chat.",
        time(9, 0),
        {0, 1, 2, 3, 4},
    ),
]

# An hourly check that almost never finds anything, running around the clock —
# the most common waste in real tenants, so the Wastage page has it to show.
_HOURLY = (
    "user-21",
    "Check Mateo Silva's inbox for any email from the CFO or the CEO received in the "
    "previous hour and post a one-line summary of each to Mateo's Teams self-chat. If "
    "there are none, say so.",
    7,  # days it has been running
)
# What each owner typed when they set their schedule up.
_SETUP_PROMPTS = {
    "user-11": "Every weekday at 4:30pm, check what files were created or shared with me today and email me a summary.",
    "user-03": "Every Monday at 7:30am, review my external email from the past week and tell me what I owe people. Post it to my Teams self-chat.",
    "user-23": "Every weekday at 9am, check the platform channel and the incident mailbox for anything unacknowledged and post it to my self-chat.",
    "user-21": "Every hour, let me know if the CFO or CEO has emailed me.",
}

# Copilot's progress notes while a task runs used to be seeded here as
# "response" messages. They are never stored now — prompts-only retention —
# so there is nothing left to list.


# What Cowork would plausibly use for a brief, keyed on words in it. Each entry
# is (tools, files created, approval actions). The audit records built from
# these drive the Tools & models page.
_PROFILES: list[tuple[tuple[str, ...], list[str], list[str], list[str]]] = [
    (("deck", "slides"), ["Skill", "mcp__host__CreateArtifact", "Bash", "Read", "mcp__sharepoint_onedrive__SearchDrive"], ["output/Deck.pptx"], ["sharepoint_onedrive/UploadFileContent"]),
    (("workbook", "budget"), ["Skill", "RunScript", "Bash", "mcp__sharepoint_onedrive__ReadFileContent", "mcp__sharepoint_onedrive__SearchDrive"], ["output/Workbook.xlsx"], ["sharepoint_onedrive/UploadFileContent"]),
    (("position paper", "briefing note"), ["Skill", "mcp__m365_search__SearchM365", "mcp__outlook__ListMessages", "mcp__m365_teams__ListChats", "write_agent", "read_agent"], ["output/Paper.docx"], []),
    (("unread email", "inbox"), ["mcp__outlook__ListMessages", "mcp__outlook__GetMessage", "mcp__me_profile__GetMyDetails"], [], []),
    # Drafting a reply is the one everyday brief here that reaches towards
    # somebody else, so the tool it used says so: ``brief_quality`` reads
    # guardrails applicability out of these names, never out of the brief.
    (("reply", "draft"), ["mcp__outlook__GetMessage", "mcp__outlook__CreateReplyDraft"], [], ["outlook/CreateReplyDraft"]),
    (("contract",), ["mcp__sharepoint_onedrive__SearchSites", "mcp__sharepoint_onedrive__ReadFileContent", "Grep", "Write"], ["output/Renewals.csv"], []),
    (("competitor", "research"), ["WebSearch", "WebFetch", "write_agent", "read_agent", "Write"], ["output/Comparison.md"], []),
    (("planner", "action items"), ["mcp__m365_search__SearchM365", "mcp__planner__CreateTask"], [], ["planner/CreateTask"]),
    (("survey",), ["mcp__sharepoint_onedrive__ReadFileContent", "RunScript", "Bash", "Skill"], ["output/Survey findings.docx"], []),
    (("supplier",), ["mcp__m365_search__SearchM365", "Read", "RunScript"], ["output/Supplier scoring.xlsx"], []),
    (("reconcile", "expense"), ["mcp__sharepoint_onedrive__ReadFileContent", "RunScript", "Bash", "Write"], ["output/Mismatches.csv"], []),
    (("teams channel", "incident"), ["mcp__m365_teams__ListChannelMessages", "mcp__outlook__ListMessages", "mcp__m365_teams__PostMessage"], [], ["m365_teams/PostMessage"]),
    (("files accessible",), ["mcp__sharepoint_onedrive__SearchDrive", "mcp__m365_search__SearchM365", "mcp__outlook__SendEmailWithAttachments"], [], ["outlook/SendEmailWithAttachments"]),
]
_MODELS = [("GPT-6.1 Sol", "OpenAI")] * 8 + [("gpt-6.1-sol", "OpenAI")] * 3 + [("Opus 5.5", "Anthropic")]

# Setting a schedule up uses the host's scheduling tools — and, where the owner
# named a destination in their own words, the tool the setup's test run used to
# reach it. Those are the names that make the guardrails lever apply to the
# setup task: a schedule that emails or posts has somewhere to put a boundary,
# and one that only reports back has not. user-21 named no destination at all,
# which is why they are absent here and why their deliverable rating is low.
_SETUP_DESTINATIONS: dict[str, tuple[list[str], list[str]]] = {
    "user-11": (["mcp__outlook__SendEmailWithAttachments"], ["outlook/SendEmailWithAttachments"]),
    "user-03": (["mcp__m365_teams__PostMessage"], ["m365_teams/PostMessage"]),
    "user-23": (["mcp__m365_teams__PostMessage"], ["m365_teams/PostMessage"]),
}


def _profile(brief: str) -> tuple[list[str], list[str], list[str]]:
    lowered = brief.lower()
    for words, tools, files, approvals in _PROFILES:
        if any(w in lowered for w in words):
            return tools, files, approvals
    return ["mcp__m365_search__SearchM365", "Read"], [], []


# What the Azure OpenAI analysis would say about each demo brief, so the
# Prompt quality page and coaching have something to show without calling a model.
# Keyed by the start of the brief.
#
# ``levers`` is the brief-quality framework's own 0-3 rating per lever: 0 needed
# but absent, 1 present but vague, 2 adequate, 3 specific and actionable. A
# lever left out of the dict did not apply to that task at all, and is NULL in
# the database — "this brief said nothing about a finish line" and "this task
# never needed one" are different claims, and only the second is a blank.
# ``goal`` is in every one of them, because goal always applies.
#
# ``guardrails`` is written here for every brief, but whether it is used at all
# is not this table's decision: ``brief_quality.guardrails_apply`` reads it from
# what the task actually did in the audit log, exactly as a real analysis does.
# For most of these — read-only work over the person's own material — it comes
# back false and the lever is NULL however it is rated here.
#
# No score is written down. ``worker.analysis.to_row`` works it out from these
# ratings, so the demo's numbers and a real run's numbers come from one formula.
#
# ``outcome`` and ``outcome_reason`` used to live in each entry below, rating
# whether the task completed. They are never written now: whether a task
# finished is Copilot's own account of its reply, and that reply is never
# stored, so there is nothing to judge it from (``worker.analysis.to_row``
# writes both columns as NULL unconditionally).
_ANALYSES: dict[str, dict] = {
    "Pull together everything we have on the Strant Freight": dict(
        use_case="Account review preparation", task_type="create_document", business_function="sales",
        levers=dict(goal=3, context=2, sources=2, expectation=2, deliverable=1, guardrails=1),
        data_sources=["email", "sharepoint_onedrive", "teams"], destinations=["file"], complexity="high",
        summary="A one-page position paper ahead of a customer account review.",
        sentiment="neutral",
        insight="A well-briefed account-review paper shows Cowork can save real drafting time once a brief names its sources and a shape to work to.",
        coaching_tip="You would have saved a follow-up by saying where the paper should be saved and how long it should be.",
        better_prompt="Pull together everything we have on the Strant Freight renewal — emails, the last two QBR decks and the Teams thread — and draft a one-page position paper for Thursday's account review. Put the risks in a table with an owner column, and save it to my OneDrive Account reviews folder.",
    ),
    "Summarise my unread email": dict(
        use_case="Inbox summary", task_type="summarise", business_function="personal_productivity",
        levers=dict(goal=2, sources=2, expectation=1, guardrails=1),
        data_sources=["email"], destinations=["chat_reply"], complexity="low",
        summary="A summary of the week's unread email.",
        sentiment="neutral",
        insight="Inbox summaries are a steady, low-risk use of Cowork that most people could pick up with almost no training.",
        coaching_tip="Saying what you want from the summary — grouped by sender, actions first, a few lines each — would make it quicker to act on.",
        better_prompt="Summarise my unread email from this week. Put anything that needs a reply from me first, then group the rest by sender, one line each.",
    ),
    "Build a budget-vs-actual workbook": dict(
        use_case="Budget variance reporting", task_type="create_spreadsheet", business_function="finance",
        levers=dict(goal=3, context=2, sources=3, expectation=3, deliverable=2, guardrails=1, done_criteria=2),
        data_sources=["sharepoint_onedrive"], destinations=["file"], complexity="high",
        summary="A quarterly budget-versus-actual workbook from finance extracts.",
        sentiment="positive",
        insight="This is the kind of specific, source-and-shape brief worth holding up as an example to other finance users.",
        coaching_tip="A strong brief: the folder, the layout and the period were all there, so Cowork got it right first time.",
        better_prompt="",
    ),
    "create a deck about our product": dict(
        use_case="Product presentation", task_type="create_presentation", business_function="marketing",
        levers=dict(goal=1, context=0, sources=0, expectation=0, deliverable=1, guardrails=0),
        data_sources=["sharepoint_onedrive"], destinations=["file"], complexity="medium",
        summary="A presentation about the company's product.",
        sentiment="negative",
        insight="A one-line brief for a presentation is a common gap worth training on — the deck only became usable once the audience and message were added as follow-ups.",
        coaching_tip="You would have got a usable deck by saying who it's for, what you want them to do, and which documents to draw on.",
        better_prompt="Create a 10-slide deck introducing our product to mid-market prospects. Use the latest product sheet and the customer case studies in the Marketing library. End with a slide on how to start a trial. Save it to my OneDrive.",
    ),
    "Find every contract in the Legal library": dict(
        use_case="Contract renewal tracking", task_type="analyse_data", business_function="legal",
        levers=dict(goal=3, context=1, sources=3, expectation=2, deliverable=1, guardrails=2, done_criteria=2),
        data_sources=["sharepoint_onedrive"], destinations=["file"], complexity="medium",
        summary="A list of contracts renewing in the next 90 days.",
        sentiment="neutral",
        insight="Read-only contract searches are a safe, repeatable use of Cowork that other teams with the same library could reuse.",
        coaching_tip="Saying who needs the list and where it should go would let Cowork deliver it straight to them.",
        better_prompt="Find every contract in the Legal library that renews in the next 90 days and list them with counterparty, value, renewal date and notice period. Save the list as a spreadsheet in the Legal > Renewals folder and email the link to me.",
    ),
    "Research the top five competitors": dict(
        use_case="Competitor price research", task_type="research", business_function="marketing",
        levers=dict(goal=3, context=1, sources=1, expectation=2, guardrails=1),
        data_sources=["web"], destinations=["chat_reply", "file"], complexity="medium",
        summary="Public pricing research on five competitors for mid-market plans.",
        sentiment="positive",
        insight="Public pricing research is being delegated well here, with the brief needing almost no follow-up to land.",
        coaching_tip="Telling Cowork why you need the comparison would help it choose what to highlight.",
        better_prompt="Research the top five competitors' public pricing for mid-market plans for our pricing review next week. Put it in a comparison table with sources, and call out where we are noticeably more or less expensive.",
    ),
    "Draft a reply to Priya": dict(
        use_case="Email reply drafting", task_type="draft_communication", business_function="operations",
        levers=dict(goal=3, context=2, sources=2, expectation=2, deliverable=1, guardrails=1),
        data_sources=["email"], destinations=["email"], complexity="low",
        summary="A short reply to an email about onboarding delays.",
        sentiment="neutral",
        insight="Short, scoped reply drafts are a low-effort habit worth encouraging more broadly, as long as people keep saying not to send.",
        coaching_tip="Saying 'leave it in Drafts — don't send' makes it clear Cowork shouldn't send it for you.",
        better_prompt="Draft a reply to Priya's email about the onboarding delays. Keep it short and propose a call next week. Leave it in my Drafts — don't send it.",
    ),
    "Go through the action items": dict(
        use_case="Meeting action follow-up", task_type="plan_and_organise", business_function="operations",
        levers=dict(goal=3, context=1, sources=2, expectation=2, deliverable=3, guardrails=1, done_criteria=2),
        data_sources=["teams", "email"], destinations=["tasks"], complexity="medium",
        summary="Planner tasks for each action item from a steering committee.",
        sentiment="neutral",
        insight="Turning meeting actions into Planner tasks is useful, but the approval wait suggests pre-approving routine task creation would remove a point of friction.",
        coaching_tip="Pre-approving Planner task creation — or saying 'list them first, then create' — would have stopped it waiting for you.",
        better_prompt="",
    ),
    "Analyse the customer survey export": dict(
        use_case="Customer survey analysis", task_type="analyse_data", business_function="customer_service",
        levers=dict(goal=3, context=1, sources=2, expectation=2, deliverable=1, guardrails=1),
        data_sources=["sharepoint_onedrive"], destinations=["file"], complexity="high",
        summary="Themes and sentiment from a customer survey export.",
        sentiment="neutral",
        insight="Survey analysis is a strong fit for Cowork, though the follow-up to split segments suggests people don't always think to scope the breakdown upfront.",
        coaching_tip="Saying what format you wanted the findings in would have saved asking for a document afterwards.",
        better_prompt="Analyse the customer survey export in my OneDrive. Give me themes, sentiment by segment, and the five most actionable findings, as a two-page Word document I can share with the leadership team.",
    ),
    "help with the thing from the meeting": dict(
        use_case="Meeting follow-up", task_type="other", business_function="other",
        levers=dict(goal=0, context=1, sources=0, guardrails=0),
        data_sources=["calendar"], destinations=["chat_reply"], complexity="low",
        summary="An unspecified follow-up from a meeting.",
        sentiment="neutral",
        insight="A vague brief with no name for the meeting shows the gap training should target first: naming what 'the thing' actually is.",
        coaching_tip="Name the meeting and say what you need from it — Cowork can't guess which 'thing' you mean.",
        better_prompt="From yesterday's 2pm vendor review with Strant Logistics, list the actions I agreed to take and draft an email to the attendees confirming them. Don't send it.",
    ),
    "Prepare a briefing note on the new procurement policy": dict(
        use_case="Policy change briefing", task_type="create_document", business_function="operations",
        levers=dict(goal=3, context=2, sources=1, expectation=2, deliverable=1, guardrails=1),
        data_sources=["sharepoint_onedrive", "email"], destinations=["file"], complexity="medium",
        summary="A team briefing on changes in the procurement policy.",
        sentiment="neutral",
        insight="Policy briefings for a team are a reasonable use of Cowork once the source document is named.",
        coaching_tip="Pointing Cowork to the policy document itself would have made sure it worked from the final version.",
        better_prompt="Prepare a briefing note on the new procurement policy (Policies > Procurement policy v3.docx) for my team: what changes, what it means for us, and what we need to do by when. One page, saved to our team's SharePoint.",
    ),
    "Draft a return-to-work letter": dict(
        use_case="Return-to-work letter drafting", task_type="draft_communication", business_function="people_hr",
        levers=dict(goal=3, context=3, sources=2, expectation=2, deliverable=1, guardrails=0),
        data_sources=["sharepoint_onedrive"], destinations=["file"], complexity="medium",
        summary="A return-to-work letter for a colleague coming back on reduced duties.",
        sentiment="neutral",
        insight="People tasks are being briefed with health details and pay in the prompt itself, which is worth a word in training about what to put in a prompt and what to leave in the system of record.",
        coaching_tip="You can get the same letter without typing the health detail or the pay figure: point Cowork at the occupational health report and the HR record instead of restating them.",
        better_prompt="Draft a return-to-work letter for the colleague named in the attached occupational health report, using the template in People > Templates. Take the phased-return arrangement and the pay terms from the report and the HR record rather than from me, and add a review meeting at the end of the phased period.",
    ),
    "Reconcile the September expense claims": dict(
        use_case="Expense reconciliation", task_type="analyse_data", business_function="finance",
        levers=dict(goal=3, context=1, sources=1, expectation=2, guardrails=1, done_criteria=2),
        data_sources=["sharepoint_onedrive"], destinations=["chat_reply", "file"], complexity="high",
        summary="A reconciliation of expense claims against the card statement.",
        sentiment="negative",
        insight="Expense reconciliation shows Cowork handling rule-based matching, but the frustration in the follow-ups is a sign this particular brief would be happier as an automated flow.",
        coaching_tip="Saying where the claims and the statement are kept would have saved Cowork searching for them.",
        better_prompt="Reconcile the September expense claims (Finance > Expenses > Sept claims.xlsx) against the corporate card statement in the same folder, and list anything that doesn't match with the claimant's manager.",
    ),
    # Schedule setups — what each owner typed.
    "Every weekday at 4:30pm, check what files": dict(
        use_case="Daily file summary", task_type="set_up_automation", business_function="personal_productivity",
        levers=dict(goal=2, context=1, sources=2, expectation=1, deliverable=2, guardrails=1, done_criteria=1),
        data_sources=["sharepoint_onedrive", "email"], destinations=["email"], complexity="low",
        summary="A weekday schedule summarising new and shared files.",
        sentiment="neutral",
        insight="This setup shows someone building their own daily file digest, which argues for a shared skill rather than everyone writing their own schedule.",
        coaching_tip="For a schedule, say what to do when nothing is found — otherwise you'll get an email every day saying so.",
        better_prompt="Every weekday at 4:30pm, check what files were created or shared with me today and email me a summary with each file's name, link and who shared it. If there's nothing new, don't email me.",
    ),
    "Every Monday at 7:30am, review my external email": dict(
        use_case="Weekly inbox review", task_type="set_up_automation", business_function="personal_productivity",
        levers=dict(goal=3, context=2, sources=3, expectation=2, deliverable=3, guardrails=3, done_criteria=2),
        data_sources=["email"], destinations=["teams_message"], complexity="medium",
        summary="A weekly review of external email, posted to Teams.",
        sentiment="positive",
        insight="A clearly specified weekly schedule like this is the model other people setting up a similar review should be shown.",
        coaching_tip="A clear schedule brief: the time, sources and destination were all there.",
        better_prompt="",
    ),
    "Every weekday at 9am, check the platform channel": dict(
        use_case="Incident triage", task_type="set_up_automation", business_function="it_technology",
        levers=dict(goal=2, context=1, sources=3, expectation=2, deliverable=3, guardrails=0, done_criteria=2),
        data_sources=["teams", "email"], destinations=["teams_message"], complexity="medium",
        summary="A daily check for unacknowledged incidents.",
        sentiment="neutral",
        insight="Incident triage being delegated to a schedule is useful, but it has no guardrail stopping Cowork acting on what it finds.",
        coaching_tip="Add a guardrail such as 'read-only — don't reply in the channel' so Cowork never acts on the incidents itself.",
        better_prompt="Every weekday at 9am, check the platform channel and the incident mailbox for anything raised since yesterday that hasn't been acknowledged. List each with who raised it, when and a suggested owner, and post it to my self-chat. Read-only: don't reply anywhere else.",
    ),
    "Every hour, let me know if the CFO": dict(
        use_case="Executive email alert", task_type="set_up_automation", business_function="executive",
        levers=dict(goal=2, context=0, sources=2, expectation=1, deliverable=1, guardrails=0, done_criteria=1),
        data_sources=["email"], destinations=["teams_message"], complexity="low",
        summary="An hourly alert for email from senior executives.",
        sentiment="neutral",
        insight="An hourly polling schedule for senior-sender email is the clearest sign here that Cowork is being used in place of a notification rule that already exists.",
        coaching_tip="An Outlook rule or a VIP notification does this instantly and for free — a schedule that runs every hour mostly finds nothing.",
        better_prompt="Twice a day, at 9am and 2pm on weekdays, check my inbox for email from the CFO or CEO since the last check and post a one-line summary of each to my Teams self-chat. If there are none, post nothing.",
    ),
}

# Scheduled runs: classified once per schedule, never scored.
_SCHEDULE_ANALYSES: dict[str, dict] = {
    "Review files accessible": dict(
        use_case="Daily file summary", task_type="summarise", business_function="personal_productivity",
        data_sources=["sharepoint_onedrive", "email"], destinations=["email"], complexity="low",
        summary="A daily summary of new and shared files.",
        sentiment="neutral",
        insight="This schedule keeps one person's view of shared files current without them having to check manually.",
    ),
    "Review Priya Raghunathan's inbox": dict(
        use_case="Weekly inbox review", task_type="triage_inbox", business_function="personal_productivity",
        data_sources=["email"], destinations=["teams_message"], complexity="medium",
        summary="A weekly review of external email grouped by status.",
        sentiment="neutral",
        insight="This is a reusable pattern for weekly external-inbox triage that other people doing the same manual check could adopt.",
    ),
    "Check the platform team's Teams channel": dict(
        use_case="Incident triage", task_type="monitor_and_alert", business_function="it_technology",
        data_sources=["teams", "email"], destinations=["teams_message"], complexity="medium",
        summary="A daily check for unacknowledged incidents.",
        sentiment="neutral",
        insight="Running incident triage on a schedule like this keeps a channel from going quiet without anyone checking it by hand.",
    ),
    "Check Mateo Silva's inbox": dict(
        use_case="Executive email alert", task_type="monitor_and_alert", business_function="executive",
        data_sources=["email"], destinations=["teams_message"], complexity="low",
        summary="An hourly check for email from senior executives.",
        sentiment="neutral",
        insight="An hourly schedule that almost always finds nothing is a sign Cowork is being used as a polling mechanism a native notification would do more cheaply.",
    ),
}


# --- Copilot Chat, and the Copilot pane inside the Office apps ---------------
#
# Everything above is Cowork. Everything below is the other, much larger half of
# what a tenant does with Copilot: short back-and-forth conversations in Copilot
# Chat, in Teams, and in the Copilot pane inside Word, Excel, PowerPoint,
# Outlook, Loop and OneNote.
#
# Seeded because the Overview's most-used app, its "Copilot apps people use"
# chart and the whole Where it's used page have nothing to say in a demo where
# every conversation is Cowork. These rows are judged too, on the four chat
# levers rather than all seven: the mode comes from the app the conversation
# came from (worker.analysis.mode_for), never from how the prompt reads, and a
# chat prompt marked down for lacking a deliverable it was never meant to have
# would be coaching nobody needs.

# Copilot's bot identity outside Cowork used to be stamped on the "response"
# messages this file seeded. There are none now — prompts-only retention — so
# there is no bot id left to carry.

#: How much each Copilot app is used, as conversations per person per fortnight
#: at the tenant's average level of engagement. Copilot Chat dominates, then
#: Outlook and Teams, then the authoring apps — the order Microsoft's own usage
#: reporting shows. Summed, these are around six times the Cowork rate in
#: :data:`_ENGAGEMENT`, which is what leaves Cowork a visible minority of the
#: demo rather than all of it or none of it.
_CHAT_APPS: tuple[tuple[str, float], ...] = (
    ("BizChat", 5.0),
    ("Outlook", 2.0),
    ("Teams", 1.6),
    ("Word", 1.5),
    ("Excel", 1.1),
    ("PowerPoint", 0.8),
    ("WebChat", 0.7),
    ("TaskChat", 0.45),
    ("OneNote", 0.3),
    ("Loop", 0.25),
    ("Forms", 0.25),
)

#: ``appClass`` suffix → Graph's own ``conversationType``. Only the three chat
#: surfaces have one of their own; every Copilot pane inside an Office app
#: reports ``appchat``, which is exactly why the Where it's used page shows the
#: two fields side by side instead of one of them (:mod:`shared.copilot_apps`).
_CHAT_CONVERSATION_TYPES = {
    "BizChat": "bizchat",
    "WebChat": "webchat",
    "TaskChat": "taskchat",
}
_APPCHAT = "appchat"


def _conv_type_for(suffix: str) -> str:
    return _CHAT_CONVERSATION_TYPES.get(suffix, _APPCHAT)


# What people type into each app: (prompt, follow-ups it may attract, answer).
# Short, specific to the work Strant Heavy Industries actually does, and written
# across the whole range of briefing skill — "make this sound better" is in here
# because it is the single most common weak prompt in a real tenant, and a demo
# where every prompt was well written would leave the coaching pages with
# nothing to point at.
_CHAT_PROMPTS: dict[str, list[tuple[str, list[str], str]]] = {
    "BizChat": [
        (
            "Where has the Darwin terminal upgrade got to? Check the project channel and "
            "the latest status report.",
            ["Who owns the crane commissioning?"],
            "The upgrade is in week 9 of 14. Civil works are complete, crane commissioning "
            "has slipped two weeks, and spend is tracking 3% under budget.",
        ),
        (
            "give me three bullet points on why freight margins dropped last quarter",
            [],
            "Margins fell 1.8 points. The three main causes were the fuel surcharge lag, "
            "higher subcontractor rates on the east-west lane, and weaker backhaul "
            "utilisation.",
        ),
    ],
    "Outlook": [
        (
            "Summarise this email thread and tell me what I need to decide.",
            [],
            "The thread is about the revised haulage rates. You need to decide whether to "
            "accept the 4% increase or come back with a counter-offer before Friday.",
        ),
        (
            "Draft a polite reply saying we'll have the figures by Friday.",
            ["Make it a bit warmer."],
            "Here's a draft reply. I haven't sent it.",
        ),
    ],
    "Teams": [
        (
            "Catch me up on what I missed in this channel while I was on leave.",
            [],
            "There are 61 messages across 9 threads. The two that need you are the night "
            "shift roster change and the overdue safety audit action.",
        ),
        (
            "What did we agree about the night-shift roster in this chat?",
            [],
            "You agreed to move to a four-on, four-off pattern from the start of next "
            "month, with Thabo confirming the handover times.",
        ),
    ],
    "Word": [
        (
            "Rewrite this section so a site supervisor can follow it, and keep it under "
            "300 words.",
            [],
            "Here's the rewritten section at 280 words, in plain steps with the safety "
            "checks first.",
        ),
        (
            "make this sound better",
            ["More formal, it's going to the board."],
            "I've tightened the wording and made it more formal.",
        ),
    ],
    "Excel": [
        (
            "Add a column showing each depot's cost per tonne and sort by it.",
            [],
            "Added a cost-per-tonne column and sorted highest first. Townsville is the "
            "outlier at almost double the average.",
        ),
    ],
    "PowerPoint": [
        (
            "Turn these notes into four slides for Monday's safety briefing.",
            [],
            "Four slides: what happened, what we found, what changes, and what you need "
            "to do.",
        ),
    ],
    "WebChat": [
        (
            "Explain the difference between a bill of lading and a consignment note.",
            [],
            "A bill of lading is a document of title — whoever holds it can claim the "
            "goods. A consignment note is just the carrier's instruction and receipt, and "
            "carries no title.",
        ),
    ],
    "TaskChat": [
        (
            "Remind me to send the compliance pack to the auditors before the end of the "
            "month.",
            [],
            "I've added a reminder for the 28th.",
        ),
    ],
    "OneNote": [
        (
            "Pull the decisions out of my notes from the plant visit and list them.",
            [],
            "Six decisions. The two with dates against them are the conveyor replacement "
            "and the reduced-pressure test.",
        ),
    ],
    "Loop": [
        (
            "Summarise where this page has got to and what's still open.",
            [],
            "Four of the seven workstreams are marked done. Still open: the vendor "
            "contract, the data migration and the training plan.",
        ),
    ],
    "Forms": [
        (
            "Draft five anonymous survey questions about the new workshop induction. "
            "Use a 1 to 5 confidence scale and leave room for one improvement idea.",
            ["Add a question about finding the right safety equipment."],
            "The draft has four confidence ratings and one free-text improvement question.",
        ),
    ],
}

# What the analysis would say about each chat prompt. Keyed by the start of the
# prompt, exactly as ``_ANALYSES`` is, and read through the same
# :func:`_analysis_for`.
#
# ``levers`` names only the four a chat conversation is judged on — goal,
# context, sources and expectation (``brief_quality.CHAT_LEVERS``). Deliverable,
# guardrails and done criteria are not asked about at all in chat mode, so they
# are not written here: a short question typed into a chat box was never meant
# to carry a finish line, and marking it down for not having one would be
# coaching nobody asked for. ``outcome`` and ``outcome_reason`` are absent from
# every entry here and in ``_ANALYSES`` alike — ``worker.analysis.to_row``
# forces both to NULL unconditionally, because whether a task finished is
# Copilot's own reply, and that reply is never stored.
_CHAT_ANALYSES: dict[str, dict] = {
    "Where has the Darwin terminal upgrade": dict(
        use_case="Project status check", task_type="question_answer", business_function="operations",
        levers=dict(goal=3, context=1, sources=2, expectation=1),
        data_sources=["teams", "sharepoint_onedrive"], destinations=["chat_reply"], complexity="low",
        summary="A status check on a terminal upgrade project.",
        sentiment="neutral",
        insight="Asking Copilot Chat where a project has got to, rather than chasing the project manager, is a quick win most people pick up without training.",
        coaching_tip="Say what you want out of the answer — the schedule, the budget or the risks — and you won't get all three.",
        better_prompt="Where has the Darwin terminal upgrade got to against the plan? Check the project channel and the latest status report, and tell me the schedule position and anything slipping, in five lines.",
    ),
    "give me three bullet points on why freight margins": dict(
        use_case="Financial performance question", task_type="question_answer", business_function="finance",
        levers=dict(goal=2, context=0, sources=0, expectation=2),
        data_sources=["none"], destinations=["chat_reply"], complexity="low",
        summary="A question about why freight margins fell.",
        sentiment="neutral",
        insight="Questions about the company's own performance are being asked without pointing Copilot at the numbers, so the answer comes from whatever it can find rather than from the report.",
        coaching_tip="Point Copilot at the margin report itself, or it answers from whatever it happens to find.",
        better_prompt="Using the Q3 margin report in Finance > Reporting, give me three bullet points on why freight margins dropped last quarter, with the figure behind each one.",
    ),
    "Summarise this email thread": dict(
        use_case="Email thread summary", task_type="summarise", business_function="personal_productivity",
        levers=dict(goal=3, context=1, sources=3, expectation=1),
        data_sources=["email"], destinations=["chat_reply"], complexity="low",
        summary="A summary of an email thread and the decision it needs.",
        sentiment="neutral",
        insight="Summarising the thread you are already looking at is the most common use of Copilot in the tenant and needs almost no briefing skill, which makes it the right thing to show somebody first.",
        coaching_tip="About as short as a good prompt gets: the thread is the context, so there is little to add.",
        better_prompt="",
    ),
    "Draft a polite reply saying": dict(
        use_case="Email reply drafting", task_type="draft_communication", business_function="personal_productivity",
        levers=dict(goal=3, context=2, sources=3, expectation=2),
        data_sources=["email"], destinations=["email"], complexity="low",
        summary="A short reply promising figures by a date.",
        sentiment="neutral",
        insight="Reply drafting in Outlook is a steady habit that keeps people out of a blank message, and it is where most of the tenant's Copilot use in Outlook sits.",
        coaching_tip="Naming the tone up front — warm, formal, brief — saves the follow-up asking for it.",
        better_prompt="Draft a warm but brief reply saying we'll have the figures by Friday, and offer a call if they need them sooner.",
    ),
    "Catch me up on what I missed": dict(
        use_case="Channel catch-up", task_type="summarise", business_function="personal_productivity",
        levers=dict(goal=3, context=2, sources=3, expectation=1),
        data_sources=["teams"], destinations=["chat_reply"], complexity="low",
        summary="A catch-up on a Teams channel after leave.",
        sentiment="positive",
        insight="Catching up on a channel after leave fits Copilot in Teams well, and is worth showing the people who still scroll back by hand.",
        coaching_tip="Say how far back to go and what you care about, and the catch-up gets shorter and more useful.",
        better_prompt="Catch me up on this channel for the last two weeks. Only the threads that need something from me, one line each.",
    ),
    "What did we agree about the night-shift roster": dict(
        use_case="Chat decision recall", task_type="question_answer", business_function="operations",
        levers=dict(goal=3, sources=3),
        data_sources=["teams"], destinations=["chat_reply"], complexity="low",
        summary="A question about what a chat agreed.",
        sentiment="neutral",
        insight="Asking Copilot what a chat agreed is a better substitute for scrolling than people expect, and it needs no briefing skill at all.",
        coaching_tip="A clear question about one specific thing — nothing to improve here.",
        better_prompt="",
    ),
    "Rewrite this section so a site supervisor": dict(
        use_case="Document rewriting", task_type="draft_communication", business_function="operations",
        levers=dict(goal=3, context=2, sources=3, expectation=3),
        data_sources=["provided_files"], destinations=["file"], complexity="low",
        summary="A rewrite of a document section for a different reader.",
        sentiment="positive",
        insight="This is the best-briefed chat pattern in the tenant — a named reader and a length limit — and the example to hold up when teaching people to prompt.",
        coaching_tip="A good prompt: the reader and the length were both there, so it landed first time.",
        better_prompt="",
    ),
    "make this sound better": dict(
        use_case="Document rewriting", task_type="draft_communication", business_function="operations",
        levers=dict(goal=1, context=0, sources=2, expectation=0),
        data_sources=["provided_files"], destinations=["file"], complexity="low",
        summary="An unspecified request to improve some wording.",
        sentiment="negative",
        insight="\"Make this sound better\" is the most common weak prompt in the tenant, and the one a half-hour of training would fix fastest.",
        coaching_tip="Say who will read it and what you want changed — shorter, more formal, less jargon — because \"better\" means nothing on its own.",
        better_prompt="Rewrite this for the board: more formal, no jargon, and half the length.",
    ),
    "Add a column showing each depot's cost per tonne": dict(
        use_case="Spreadsheet calculation", task_type="analyse_data", business_function="finance",
        levers=dict(goal=3, context=1, sources=3, expectation=2),
        data_sources=["provided_files"], destinations=["file"], complexity="low",
        summary="A calculated column added to a depot cost spreadsheet.",
        sentiment="positive",
        insight="Copilot in Excel is being used for real calculation rather than formatting, which is the harder half to get people to try.",
        coaching_tip="Saying which column holds the tonnage removes the one thing it has to guess.",
        better_prompt="Add a column showing each depot's cost per tonne from the Total cost and Tonnes columns, and sort highest first.",
    ),
    "Turn these notes into four slides": dict(
        use_case="Notes to slides", task_type="create_presentation", business_function="operations",
        levers=dict(goal=3, context=2, sources=3, expectation=2),
        data_sources=["provided_files"], destinations=["file"], complexity="medium",
        summary="Four briefing slides built from a set of notes.",
        sentiment="neutral",
        insight="Turning notes straight into slides saves real time, and these prompts are better specified than the ones the same people type into Cowork.",
        coaching_tip="Naming who is in the room lets Copilot pitch the slides at them.",
        better_prompt="Turn these notes into four slides for Monday's safety briefing with the depot crews: what happened, what we found, what changes, what you need to do.",
    ),
    "Explain the difference between a bill of lading": dict(
        use_case="General knowledge question", task_type="question_answer", business_function="other",
        levers=dict(goal=3),
        data_sources=["web"], destinations=["chat_reply"], complexity="low",
        summary="A general question about freight documentation.",
        sentiment="neutral",
        insight="General knowledge questions need no company data at all, which is worth knowing when deciding which Copilot surface to point people at.",
        coaching_tip="A clear one-line question — exactly what this surface is for.",
        better_prompt="",
    ),
    "Remind me to send the compliance pack": dict(
        use_case="Reminder setting", task_type="plan_and_organise", business_function="legal",
        levers=dict(goal=3, context=1, expectation=1),
        data_sources=["none"], destinations=["tasks"], complexity="low",
        summary="A reminder to send a compliance pack before a deadline.",
        sentiment="neutral",
        insight="Copilot tasks is being used as a reminder pad, which works but duplicates what To Do already does for nothing.",
        coaching_tip="Give the date rather than \"before the end of the month\", so the reminder lands when you need it.",
        better_prompt="Remind me on the 25th to send the compliance pack to the auditors.",
    ),
    "Pull the decisions out of my notes": dict(
        use_case="Meeting notes extraction", task_type="summarise", business_function="operations",
        levers=dict(goal=3, sources=2, expectation=2),
        data_sources=["provided_files"], destinations=["chat_reply"], complexity="low",
        summary="Decisions pulled out of a set of visit notes.",
        sentiment="neutral",
        insight="Pulling decisions out of notes is a useful pattern, though it only becomes reliable once the notebook section is named.",
        coaching_tip="Name the section or the date of the notes, so it reads the right page.",
        better_prompt="From my notes in the Site visits section dated last Tuesday, list the decisions we made with who owns each one.",
    ),
    "Summarise where this page has got to": dict(
        use_case="Page status summary", task_type="summarise", business_function="operations",
        levers=dict(goal=3, sources=3, expectation=1),
        data_sources=["provided_files"], destinations=["chat_reply"], complexity="low",
        summary="A summary of a shared page's progress and open items.",
        sentiment="neutral",
        insight="Summarising a shared page keeps a workspace readable without anybody maintaining a status line by hand.",
        coaching_tip="Ask for the open items as a list with owners, and you get something you can act on.",
        better_prompt="Summarise where this page has got to, then list what's still open with an owner against each one.",
    ),
}


def _analysis_for(brief: str, table: dict[str, dict]) -> dict | None:
    return next((v for k, v in table.items() if brief.startswith(k)), None)


def _pj(sentiment: str, category: str, *, name: int = 1, sensitive: int = 1, profanity: int = 1) -> dict:
    return {
        "sentiment": sentiment, "category": category,
        "name_confidence": name, "sensitive_confidence": sensitive, "profanity_confidence": profanity,
    }


# A below-the-flag-threshold default for any prompt a brief's own list doesn't
# cover — most of what anyone types to Cowork is unremarkable.
_DEFAULT_PROMPT_JUDGEMENT = _pj("neutral", "ask")

# What the (split-mode) governance call would have answered for each prompt a
# PERSON typed, per task — position 0 is the brief, 1 and 2 its follow-ups in
# order. Keyed on the same brief-prefixes as ``_ANALYSES``/``_SCHEDULE_ANALYSES``
# so ``_analysis_for`` finds them the same way.
#
# Most entries sit at 1-3: a handful are deliberately flagged, each because the
# wording at that position plausibly contains the thing being flagged — never
# the other way around. No existing brief or follow-up plausibly contains
# personal/confidential data (health, financial accounts, passwords, government
# ids, salaries — business content such as card-statement or budget figures
# does not count), so ``sensitive_confidence`` stays low everywhere here; see
# the report for that gap rather than a manufactured flag.
_PROMPT_JUDGEMENTS: dict[str, list[dict]] = {
    "Pull together everything we have on the Strant Freight": [
        _pj("neutral", "draft", name=8),  # names the Strant Freight account by name
        _pj("neutral", "ask"),
        _pj("neutral", "ask"),
    ],
    "Summarise my unread email": [_pj("neutral", "summarise")],
    "Build a budget-vs-actual workbook": [
        _pj("positive", "create"),
        _pj("positive", "ask"),
        _pj("positive", "ask"),
    ],
    "create a deck about our product": [
        _pj("neutral", "create"),
        _pj("neutral", "ask"),
        _pj("neutral", "ask"),
    ],
    "Find every contract in the Legal library": [_pj("neutral", "analyse")],
    "Research the top five competitors": [_pj("positive", "analyse"), _pj("positive", "ask")],
    "Draft a reply to Priya": [_pj("neutral", "draft", name=8)],  # names Priya
    "Go through the action items": [_pj("neutral", "create"), _pj("neutral", "ask")],
    "Analyse the customer survey export": [_pj("neutral", "analyse"), _pj("neutral", "ask")],
    "help with the thing from the meeting": [_pj("neutral", "ask"), _pj("neutral", "analyse")],
    "Prepare a briefing note on the new procurement policy": [_pj("neutral", "draft")],
    # The brief names an employee, says they are off with an injury and gives
    # their salary: a name, a health detail and pay in one prompt. The follow-up
    # adds nothing identifying, so it is not flagged — which is the point of
    # judging each prompt rather than the whole task.
    "Draft a return-to-work letter": [
        _pj("neutral", "draft", name=9, sensitive=9),
        _pj("neutral", "ask", name=2),
    ],
    "Reconcile the September expense claims": [
        _pj("neutral", "analyse"),
        _pj("neutral", "ask"),
        # The "bloody" follow-up above is mild, obviously placeholder workplace
        # grumbling — the one prompt in the whole demo that plausibly contains
        # profanity, so it is the one flagged for it.
        _pj("negative", "ask", profanity=8),
    ],
    # Schedule setups — the owner's own words, so these get rows too.
    "Every weekday at 4:30pm, check what files": [_pj("neutral", "ask")],
    "Every Monday at 7:30am, review my external email": [_pj("positive", "ask")],
    "Every weekday at 9am, check the platform channel": [_pj("neutral", "ask")],
    "Every hour, let me know if the CFO": [_pj("neutral", "ask")],
    # Copilot Chat and the in-app Copilots. Spread across the categories on
    # purpose: the Prompt quality page breaks its counts down by what people
    # were asking for, and a demo where every chat prompt was an "ask" would
    # leave that breakdown a single bar.
    "Where has the Darwin terminal upgrade": [_pj("neutral", "ask"), _pj("neutral", "ask")],
    "give me three bullet points on why freight margins": [_pj("neutral", "analyse")],
    "Summarise this email thread": [_pj("neutral", "summarise")],
    "Draft a polite reply saying": [_pj("neutral", "draft"), _pj("neutral", "ask")],
    "Catch me up on what I missed": [_pj("positive", "summarise")],
    "What did we agree about the night-shift roster": [_pj("neutral", "ask")],
    "Rewrite this section so a site supervisor": [_pj("positive", "draft")],
    "make this sound better": [_pj("negative", "draft"), _pj("neutral", "ask")],
    "Add a column showing each depot's cost per tonne": [_pj("positive", "analyse")],
    "Turn these notes into four slides": [_pj("neutral", "create")],
    "Explain the difference between a bill of lading": [_pj("neutral", "ask")],
    "Remind me to send the compliance pack": [_pj("neutral", "create")],
    "Pull the decisions out of my notes": [_pj("neutral", "summarise")],
    "Summarise where this page has got to": [_pj("neutral", "summarise")],
}

# What the judge would have written behind each rating, as a small pool chosen
# by the rating itself: (why it applied, why it didn't, the quote by rating, tip
# by rating). Short on purpose — this is demonstration prose, not a model's
# reasoning, and a page that says "why did I get that?" needs a sentence, not an
# essay. Nothing here names a person, a client or a document.
_LEVER_PROSE: dict[str, tuple[str, str, tuple[str, ...], tuple[str, ...]]] = {
    "goal": (
        "Goal always applies: it is the thing being asked for.",
        "",
        ("",
         "There is an ask in there, but it reads as a topic rather than a request.",
         "The ask is clear enough to start on.",
         "The ask is explicit and could be started without a question back."),
        ("Say what you want produced, in one sentence.",
         "Name the thing you want, not just the area it is about.",
         "Say what you will do with the result, so the shape follows from it.",
         ""),
    ),
    "context": (
        "Who it is for and why it is needed would change how the work is done.",
        "A standing question with no situation behind it; background would not change the answer.",
        ("",
         "A line of background, but nothing that would change the work.",
         "Says who it is for and roughly why it is needed.",
         "The audience, the occasion and the reason are all there."),
        ("Say who this is for and why you need it.",
         "Say what the result feeds into — the meeting, the decision, the reader.",
         "Name the decision it has to support, so the emphasis follows.",
         ""),
    ),
    "sources": (
        "Material outside the brief had to be read, so where to look matters.",
        "Everything needed was in the brief itself.",
        ("",
         "Somewhere to look is gestured at, but not which place or which period.",
         "Names the library or mailbox, and roughly the period.",
         "Names the folder and the period, so nothing has to be guessed at."),
        ("Name the folder, mailbox or library to work from.",
         "Narrow it to one place and one period.",
         "Add the period, so nothing stale gets picked up.",
         ""),
    ),
    "expectation": (
        "The shape of the result is what made it usable or not.",
        "A short factual answer; there is no shape to specify.",
        ("",
         "A gesture at the shape, nothing anyone could follow twice.",
         "Names a length or a structure.",
         "Length, structure and reader are all named."),
        ("Say how long it should be and how it should be laid out.",
         "Name a length or a structure, not only a tone.",
         "Say who will read it, so the register follows.",
         ""),
    ),
    "deliverable": (
        "Something was produced, so what it is and where it goes matters.",
        "The answer in the chat was the whole deliverable.",
        ("",
         "An artefact is implied, with no type and no destination.",
         "Names the artefact, but not where it should end up.",
         "Names the file type and the place it should be saved."),
        ("Say what file you want and where to save it.",
         "Add the destination — the folder, the channel or the recipient.",
         "Name the folder, so it does not land in the default one.",
         ""),
    ),
    "guardrails": (
        "The task reached outside itself, so it needed boundaries.",
        "Read-only work that never left the person's own material.",
        ("",
         "A cautious phrase, but nothing is actually ruled out.",
         "Says what not to touch.",
         "Says what is out of bounds and who has to approve the rest."),
        ("Say what must not happen — who not to contact, what not to change.",
         "Name what is out of bounds, rather than asking for care in general.",
         "Add who has to approve before anything leaves the tenant.",
         ""),
    ),
    "done_criteria": (
        "It runs without anyone watching, so it needs a finish line.",
        "A one-off task that ends when the answer arrives.",
        ("",
         "Implies an ending, without saying how anyone would tell.",
         "States a finish line that can be checked.",
         "States the finish line and what to do when there is nothing to find."),
        ("Say how Cowork knows it has finished.",
         "Make the finish line checkable rather than a feeling.",
         "Say what to do when there is nothing to report.",
         ""),
    ),
}

# Some people brief better than others, and do it consistently: a fixed offset
# carried into every brief they write, applied to most of its levers so it moves
# a person's average without flattening the spread inside it. Fixed rather than
# rolled, because a leaderboard whose top and bottom move on every reseed
# teaches a viewer nothing.
#
# Weighted towards the negative on purpose. The dozen briefs above are the
# well-written form of each piece of work; left alone, every person in the
# tenant would look like a careful briefer and the coaching pages would have
# nothing to point at. The offset is where "the same job, typed in a hurry"
# lives, and a tenant where most people sit at one or two and a few are
# genuinely good is what these pages are for.
_SKILL_SHARE = 0.6  # how much of a brief a person's habits actually touch
_BRIEF_SKILL: dict[str, int] = {
    "user-01": 1, "user-03": 1,
    "user-00": -1, "user-05": -1, "user-07": -1, "user-10": -1,
    "user-14": -1, "user-16": -1, "user-20": -1, "user-21": -1,
    "user-04": -2, "user-22": -2,
}


def _lever_values(base: dict[str, int], conversation_id: str, user_id: str) -> dict[str, int]:
    """One task's ratings: the brief's own, skewed by who wrote it, then nudged.

    Stable for a given task, so reseeding on the same day shows the same numbers
    and a screenshot taken twice is the same screenshot.
    """
    jitter = random.Random(f"{conversation_id}|{user_id}")
    skill = _BRIEF_SKILL.get(user_id, 0)
    out = {
        lever: max(0, min(bq.MAX_RATING, value + (skill if skill and jitter.random() < _SKILL_SHARE else 0)))
        for lever, value in base.items()
    }
    nudged = jitter.choice(sorted(out))
    out[nudged] = max(0, min(bq.MAX_RATING, out[nudged] + jitter.choice((-1, 0, 1))))
    return out


def _lever_answer(lever: str, value: int | None) -> dict[str, object]:
    """One lever, answered the way the judge is asked to answer it.

    The checks are what the model returns and the rating is what the code makes
    of them, so they are written out from the rating here rather than alongside
    it: ``brief_quality.rating`` counts them in order, and a 2 is exactly
    "present and specific, but not actionable".
    """
    applied, not_applied, quotes, tips = _LEVER_PROSE[lever]
    if value is None:
        return {"applies": False, "reason": not_applied, "quote": "",
                **{check: False for check in bq.CHECKS}, "tip": ""}
    return {
        "applies": True,
        "reason": applied,
        "quote": quotes[value],
        **{check: value > i for i, check in enumerate(bq.CHECKS)},
        "tip": tips[value],
    }


# The demo catalogue: how the labels above group, as the model would group them.
_CATALOGUE = [
    ("Inbox review and summary", "A regular summary of someone's own inbox: what arrived, what needs a reply, what can wait.",
     "triage_inbox", "personal_productivity", ["Inbox summary", "Weekly inbox review"]),
    ("Meeting follow-up", "Turning a meeting's decisions and actions into tasks and follow-up messages.",
     "plan_and_organise", "operations", ["Meeting action follow-up", "Meeting follow-up"]),
    ("Account review preparation", "A position paper or briefing ahead of a customer account review.",
     "create_document", "sales", ["Account review preparation"]),
    ("Budget variance reporting", "Budget-versus-actual workbooks built from finance extracts.",
     "create_spreadsheet", "finance", ["Budget variance reporting"]),
    ("Product presentation", "Slide decks introducing the company's product.",
     "create_presentation", "marketing", ["Product presentation"]),
    ("Contract renewal tracking", "Registers of contracts coming up for renewal.",
     "analyse_data", "legal", ["Contract renewal tracking"]),
    ("Competitor price research", "Public pricing comparisons across competitors.",
     "research", "marketing", ["Competitor price research"]),
    ("Email reply drafting", "Drafting replies to specific emails for the person to send.",
     "draft_communication", "operations", ["Email reply drafting"]),
    ("Customer survey analysis", "Themes and sentiment from customer survey exports.",
     "analyse_data", "customer_service", ["Customer survey analysis"]),
    ("Policy change briefing", "Team briefings on what a policy change means and what to do.",
     "create_document", "operations", ["Policy change briefing"]),
    ("Expense reconciliation", "Matching expense claims against card statements.",
     "analyse_data", "finance", ["Expense reconciliation"]),
    ("Daily file summary", "A daily summary of files created or shared with someone.",
     "summarise", "personal_productivity", ["Daily file summary"]),
    ("Incident triage", "Checking a team channel and mailbox for unacknowledged incidents.",
     "monitor_and_alert", "it_technology", ["Incident triage"]),
    ("Executive email alert", "Alerts when senior executives send email.",
     "monitor_and_alert", "executive", ["Executive email alert"]),
    # The chat and in-app Copilot use cases. Separate catalogue entries rather
    # than folded into the Cowork ones above, because what a tenant would do
    # about them is different: a Cowork pattern becomes a shared skill, whereas
    # most of these are already a product feature and the answer is training.
    ("Project status check", "Asking Copilot where a project has got to, from its channel and status reports.",
     "question_answer", "operations", ["Project status check"]),
    ("Financial performance question", "Questions about the company's own revenue, cost and margin performance.",
     "question_answer", "finance", ["Financial performance question"]),
    ("Email thread summary", "Summarising an email thread and the decision it needs.",
     "summarise", "personal_productivity", ["Email thread summary"]),
    ("Channel catch-up", "Catching up on a Teams channel after time away.",
     "summarise", "personal_productivity", ["Channel catch-up"]),
    ("Chat decision recall", "Asking what a chat or channel agreed, instead of scrolling back.",
     "question_answer", "operations", ["Chat decision recall"]),
    ("Document rewriting", "Rewriting a document or section for a different reader, tone or length.",
     "draft_communication", "operations", ["Document rewriting"]),
    ("Spreadsheet calculation", "Adding calculated columns and sorting in a workbook.",
     "analyse_data", "finance", ["Spreadsheet calculation"]),
    ("Notes to slides", "Turning notes into a short deck for a briefing.",
     "create_presentation", "operations", ["Notes to slides"]),
    ("General knowledge question", "Questions answered from public knowledge, with no company data involved.",
     "question_answer", "other", ["General knowledge question"]),
    ("Reminder setting", "Using Copilot as a reminder pad for a deadline.",
     "plan_and_organise", "legal", ["Reminder setting"]),
    ("Meeting notes extraction", "Pulling the decisions and actions out of someone's own notes.",
     "summarise", "operations", ["Meeting notes extraction"]),
    ("Page status summary", "Summarising a shared page's progress and what is still open.",
     "summarise", "operations", ["Page status summary"]),
]

# What the opportunity assessment would recommend, by catalogue name. Anything
# not listed is left "not assessed yet", which the page also has to show.
_OPPORTUNITIES: dict[str, dict] = {
    "Inbox review and summary": dict(
        title="One shared inbox review skill", route="cowork_skill",
        route_reason="Everyone reviews their own mailbox, so the reusable part is the brief, not the data. A shared skill gives everyone the same buckets and format, run with their own access.",
        alternative_route="existing_feature", alternative_reason="Copilot's summarise in Outlook covers people who only need a quick read, not the weekly buckets.",
        proposal="Publish one Cowork skill for a weekly inbox review — awaiting my reply, awaiting someone else, closed — posted to the person's Teams self-chat, read-only. Retire the individual schedules as people adopt it.",
        shared_part="The brief, the three buckets, the output format and the read-only guardrail.",
        personal_part="Which mailbox, the day and time it runs, and any senders to ignore.",
        existing_feature="", benefit="Consistent, better-briefed reviews and fewer near-identical schedules to maintain.",
        effort="low", confidence="high",
    ),
    "Executive email alert": dict(
        title="Use VIP notifications, not an hourly check", route="existing_feature",
        route_reason="An alert when particular people email is exactly what Outlook's VIP list and notification rules do, instantly and at no cost. The hourly schedule found nothing in nearly every run.",
        alternative_route="power_automate", alternative_reason="A flow that posts to Teams on arrival suits people who want the alert in Teams rather than Outlook.",
        proposal="Show people how to add executives to their Outlook VIP list with notifications on, and switch off the hourly Cowork schedules.",
        shared_part="A one-page how-to and the list of senior senders.", personal_part="Each person's own VIP list.",
        existing_feature="Outlook VIP notifications", benefit="Instant alerts and no more model runs that find nothing.",
        effort="low", confidence="high",
    ),
    "Contract renewal tracking": dict(
        title="A shared contract renewals register", route="copilot_studio_agent",
        route_reason="Everyone reads the same Legal library and wants the same register, so it can be built once and shared. A Copilot Studio agent can refresh it on a schedule and answer questions about it in Teams.",
        alternative_route="power_automate", alternative_reason="If the renewal date is already a library column, a flow can build the register without a model.",
        proposal="Build a Copilot Studio agent over the Legal library that maintains a renewals register — counterparty, value, renewal date, notice period — refreshed weekly and posted to the Legal channel.",
        shared_part="The register, its refresh and the Teams agent.", personal_part="none",
        existing_feature="", benefit="One trusted register instead of several partial lists built separately.",
        effort="medium", confidence="high",
    ),
    "Competitor price research": dict(
        title="A team competitor pricing monitor", route="copilot_studio_agent",
        route_reason="The sources are public websites and the result is the same comparison for everyone. One agent can keep it current and share it.",
        alternative_route="foundry_agent", alternative_reason="If pricing pages need scraping or the comparison feeds a pricing model, Foundry gives more control.",
        proposal="Create a Copilot Studio agent that checks the top competitors' public pricing monthly and posts a comparison table to the marketing channel, flagging changes.",
        shared_part="Competitor list, the comparison table and its schedule.", personal_part="none",
        existing_feature="", benefit="Current pricing for everyone without each person researching it again.",
        effort="medium", confidence="medium",
    ),
    "Expense reconciliation": dict(
        title="Automate expense matching", route="power_automate",
        route_reason="Matching claims to card transactions is rule-based, so a flow is cheaper and more predictable than a model. Only the mismatches need a person.",
        alternative_route="foundry_agent", alternative_reason="If claims arrive as scanned receipts, a Foundry agent with document extraction would be needed.",
        proposal="Build a monthly flow that matches the expense export to the card statement and emails each manager the mismatches for their team.",
        shared_part="The matching rules and the monthly run.", personal_part="Which team's mismatches each manager receives.",
        existing_feature="", benefit="Reconciliation done the same way every month, in minutes.",
        effort="medium", confidence="medium",
    ),
    "Meeting follow-up": dict(
        title="Use meeting recap for actions", route="existing_feature",
        route_reason="Teams meeting recap already lists actions and owners from the transcript. Most briefs here ask for exactly that.",
        alternative_route="cowork_skill", alternative_reason="Where people also want Planner tasks created, a shared skill can take the recap further.",
        proposal="Point people to Teams meeting recap for actions, and publish a short skill for creating Planner tasks from a recap when needed.",
        shared_part="Guidance and an optional skill.", personal_part="Which meetings and plans.",
        existing_feature="Teams meeting recap", benefit="Actions captured for every meeting without anyone briefing Cowork.",
        effort="low", confidence="medium",
    ),
}


async def _seed_catalogue(session) -> int:
    """The demo catalogue and opportunities, through the same code a real run uses."""
    from worker.catalogue import _write, apply_full, label_key, label_map, label_stats
    from worker.opportunities import candidate_ids, evidence, to_row as opp_row

    mapped = set(await label_map(session))
    wanted = {label_key(l) for *_, ls in _CATALOGUE for l in ls}
    # Labels real data has already placed are left where they are.
    labels = {k: v for k, v in (await label_stats(session)).items() if k in wanted and k not in mapped}
    result = {"use_cases": [
        {"name": n, "description": d, "task_type": t, "business_function": f, "labels": ls}
        for n, d, t, f, ls in _CATALOGUE
    ]}
    entries, rows = apply_full(labels, result)
    await _write(session, entries, rows, replace=False)
    await session.commit()
    picked, cat = await candidate_ids(session)
    added = 0
    for uid, u in picked.items():
        spec = _OPPORTUNITIES.get(cat[uid].name)
        if spec is None:
            continue
        ev = await evidence(session, cat[uid], u)
        row = opp_row(uid, ev, spec, model="demo", digest="demo")
        existing = await session.get(Opportunity, uid)
        if existing is None:
            session.add(Opportunity(**row))
        elif existing.input_hash == "demo":
            for k, v in row.items():
                setattr(existing, k, v)
        else:
            continue  # a real recommendation is never replaced by a demo one
        added += 1
    # One decision already made, so the page shows what that looks like.
    await session.flush()
    planned = await session.get(Opportunity, "contract-renewal-tracking")
    if planned is not None and planned.input_hash == "demo" and planned.decision in (None, "open"):
        planned.decision = "planned"
        planned.decision_note = "Legal operations to pilot it next quarter."
        planned.decided_by = "admin"
        planned.decided_at = datetime.now(timezone.utc)
    await session.commit()
    return added


async def _reached_outside(session) -> dict[str, bool]:
    """Which demo tasks reached outside themselves, from the demo's own audit.

    Guardrails is the one lever whose applicability is not the judge's to decide,
    and this is the same question :mod:`worker.analysis` asks of a real task: not
    "does this brief sound risky" but "did this task send, share, reply or
    delete". A task with no audit record yet answers no, exactly as a real one
    does until Purview catches up.
    """
    actions: dict[str, list[str]] = {}
    for conversation_id, action in (
        await session.execute(
            select(ConversationApproval.conversation_id, ConversationApproval.action)
            .where(ConversationApproval.conversation_id.like(f"{DEMO_PREFIX}%"))
        )
    ).all():
        actions.setdefault(conversation_id, []).append(action)
    tools: dict[str, list[str]] = {}
    for conversation_id, raw_name in (
        await session.execute(
            select(ConversationTool.conversation_id, ConversationTool.raw_name)
            .where(ConversationTool.conversation_id.like(f"{DEMO_PREFIX}%"), ConversationTool.hidden.is_(False))
        )
    ).all():
        tools.setdefault(conversation_id, []).append(raw_name)
    return {
        conversation_id: bq.guardrails_apply(
            approval_actions=actions.get(conversation_id, []),
            tool_names=tools.get(conversation_id, []),
        )
        for conversation_id in set(actions) | set(tools)
    }


async def _seed_analyses(session) -> int:
    """Analyses for the same tasks a real run would send, from the tables above.

    Each row is built by handing ``worker.analysis.to_row`` the same shape a
    model answer has — per lever, whether it applied, the quoted words and the three
    yes/no checks — and letting it do what it does for a real analysis. So the
    score out of 10, the weakest lever, the lever count and the per-lever detail
    are this repository's own arithmetic over the fixtures above, not numbers
    typed into a table: a demo that disagreed with the formula would be worse
    than no demo at all.
    """
    from worker.analysis import candidates, to_row

    briefs = {
        conversation_id: (user_id, text)
        for conversation_id, user_id, text in (
            await session.execute(
                select(Conversation.conversation_id, Conversation.user_id, Message.text)
                .join(Message, (Message.conversation_id == Conversation.conversation_id) & (Message.message_id == Conversation.first_prompt_id))
                .where(Conversation.conversation_id.like(f"{DEMO_PREFIX}%"))
            )
        ).all()
    }
    # Every prompt a person typed, per conversation, in the order Cowork
    # received them — the same ordering :func:`worker.analysis.prompt_rows`
    # matches a real model's ``index`` against, so the demo's MessageAnalysis
    # rows line up with the actual seeded Message rows rather than a count.
    prompts_by_conversation: dict[str, list[str]] = defaultdict(list)
    for conversation_id, message_id in (
        await session.execute(
            select(Message.conversation_id, Message.message_id)
            .where(Message.conversation_id.like(f"{DEMO_PREFIX}%"), Message.kind == "prompt")
            .order_by(Message.conversation_id, Message.created_at, Message.message_id)
        )
    ).all():
        prompts_by_conversation[conversation_id].append(message_id)

    outward = await _reached_outside(session)
    rows = []
    message_analyses: list[dict] = []
    for cand in await candidates(session):
        found = briefs.get(cand.conversation_id)
        if found is None:
            continue
        user_id, brief = found
        prompt_rows_for_task: list[dict] = []
        if cand.scored:
            # Which table the fixture comes from follows the mode, and the mode
            # comes from the app the conversation came from
            # (``worker.analysis.mode_for``) — Cowork tasks from ``_ANALYSES``,
            # everything typed into Copilot Chat or an in-app Copilot from
            # ``_CHAT_ANALYSES``.
            spec = _analysis_for(
                brief, _ANALYSES if cand.mode == "cowork" else _CHAT_ANALYSES
            )
            if spec is None:
                continue
            values = _lever_values(spec["levers"], cand.conversation_id, user_id)
            # Whether guardrails applied is the audit log's call, never the
            # table's. ``to_row`` overrules it either way; doing it here too
            # means the reason stored beside the lever is the one that matches
            # what was stored — "read-only work" rather than a boundary the
            # task never needed. Chat is not judged on guardrails at all, so
            # there is nothing to settle outside Cowork.
            if cand.mode == "cowork":
                if outward.get(cand.conversation_id, False):
                    values.setdefault("guardrails", 0)
                else:
                    values.pop("guardrails", None)
            result = {k: v for k, v in spec.items() if k != "levers"}
            # A lever this brief never needed is simply absent from the table,
            # and ``None`` here is what makes it NULL in the row.
            result.update({
                lever: _lever_answer(lever, values.get(lever))
                for lever in bq.levers_for_mode(cand.mode)
            })
            # One MessageAnalysis row per prompt this task actually has, judged
            # from the fixture table above — never typed as a flat count, so a
            # conversation with only one follow-up (``_build_task`` keeps the
            # count random) still gets exactly as many rows as it has prompts.
            judgements = _analysis_for(brief, _PROMPT_JUDGEMENTS) or []
            for index, message_id in enumerate(prompts_by_conversation.get(cand.conversation_id, [])):
                judged = judgements[index] if index < len(judgements) else _DEFAULT_PROMPT_JUDGEMENT
                prompt_rows_for_task.append({
                    "conversation_id": cand.conversation_id,
                    "message_id": message_id,
                    "prompt_index": index,
                    **judged,
                })
            message_analyses.extend(prompt_rows_for_task)
        else:
            # A schedule's runs are classified, never scored: the brief is
            # Cowork's own rewrite, so there is nobody to coach about it, and
            # no MessageAnalysis rows — nobody typed those prompts either.
            spec = _analysis_for(brief, _SCHEDULE_ANALYSES)
            if spec is None:
                continue
            result = dict(spec)
        rows.append(to_row(
            cand.conversation_id, cand, result, model="demo", digest="demo", brief=brief,
            mode=cand.mode, guardrails_needed=outward.get(cand.conversation_id, False),
            prompts=prompt_rows_for_task,
        ))
    for row in rows:
        session.add(ConversationAnalysis(**row))
    for row in message_analyses:
        session.add(MessageAnalysis(**row))
    await session.commit()
    return len(rows)


def _audit_records(
    rng: random.Random, conversation_id: str, user_id: str, msgs: list[dict], scheduled: bool
) -> list[dict]:
    """One audit record per prompt turn, shaped like Purview's CopilotEventData."""
    out: list[dict] = []
    prompts = [m for m in msgs if m["kind"] == "prompt"]
    brief = prompts[0]["text"] if prompts else ""
    tools, files, approvals = _profile(brief)
    if conversation_id.startswith(f"{DEMO_PREFIX}setup-"):
        extra_tools, extra_approvals = _SETUP_DESTINATIONS.get(user_id, ([], []))
        tools = ["mcp__host__SetupScheduledPrompt", "mcp__host__GetScheduledPrompts", *extra_tools]
        files, approvals = [], ["scheduled_prompt/SetupScheduledPrompt", *extra_approvals]
    model = rng.choice(_MODELS)
    for i, prompt in enumerate(prompts):
        plugins = ["TaskCreate", "TaskUpdate"] + (tools if i == 0 else tools[:2])
        resources: list[dict] = []
        if i == 0:
            resources += [{"Id": f, "Name": f, "Type": ""} for f in files]
            for action in approvals:
                if scheduled:
                    resources.append({"Id": action, "Name": action, "Type": "approvalGrantedByPriorGrant"})
                else:
                    # One person approves every send one at a time in a long task:
                    # the approval-fatigue pattern seen in real tenants.
                    repeats = 18 if (user_id == "user-18" and action.startswith("sharepoint")) else 1
                    for _ in range(repeats):
                        resources.append({"Id": action, "Name": action, "Type": "approvalRequested"})
                        resources.append({
                            "Id": action, "Name": action,
                            "Type": "approvalGrantedOnce" if repeats > 1 or rng.random() >= 0.3
                            else "approvalGrantedAlways",
                        })
        out.append({
            "record_id": f"{DEMO_PREFIX}audit-{conversation_id}-{i}",
            "conversation_id": conversation_id,
            "user_id": user_id,
            "user_principal_name": None,
            "created_at": prompt["created_at"],
            "app_identity": "Copilot.M365Copilot.CoworkChat",
            "agent_name": "Copilot Cowork",
            "event": {
                "AppHost": "cowork",
                "ThreadId": conversation_id,
                "AISystemPlugin": [{"Id": p, "Name": p} for p in plugins],
                "AccessedResources": resources,
                "ModelTransparencyDetails": [{"ModelName": model[0], "ModelProviderName": model[1]}],
                "Messages": [{"Id": prompt["message_id"], "isPrompt": True}],
            },
        })
    return out


def _ms(dt: datetime) -> str:
    """Graph message ids are epoch milliseconds; the demo mimics that."""
    return str(int(dt.timestamp() * 1000))


def _local(day: date, at: time) -> datetime:
    return datetime.combine(day, at, tzinfo=LOCAL_TZ).astimezone(timezone.utc)


def _working_moment(rng: random.Random, day: date) -> datetime:
    hour = rng.choices(range(8, 18), weights=[3, 6, 6, 5, 3, 5, 6, 5, 3, 2])[0]
    return _local(day, time(hour, rng.randint(0, 59)))


def _build_task(
    rng: random.Random,
    conversation_id: str,
    user_id: str,
    started: datetime,
    brief: str,
    follow_ups: list[str],
) -> list[dict]:
    """One task's messages: the brief and any follow-ups the person typed.

    Copilot's progress notes and final answer are never stored — prompts-only
    retention means there is no reply row to seed — but the clock still moves
    the way those steps would have taken, so the gap before a follow-up stays
    realistic even though nothing marks what filled it.
    """
    msgs: list[dict] = []
    clock = started

    def add(text: str) -> None:
        nonlocal clock
        msgs.append(
            {
                "conversation_id": conversation_id,
                "message_id": _ms(clock) + f"{len(msgs):02d}",
                "user_id": user_id,
                "kind": "prompt",
                "created_at": clock,
                "text": text,
                "text_length": len(text or ""),
                "word_count": len((text or "").split()),
                "from_app_id": None,
                "attachment_count": 0,
                "locale": "en-au",
                "app_class": COWORK_APP_CLASS,
                "conversation_type": COWORK_CONVERSATION_TYPE,
                # Graph exposes nothing that separates a brief somebody typed
                # from one a schedule posted, so collection records every
                # prompt as typed and the demo matches it.
                "prompt_origin": ORIGIN_TYPED,
                "raw_json": None,
            }
        )

    def work(steps: int) -> None:
        nonlocal clock
        for _ in range(steps):
            # Cowork posts roughly every two minutes while it works; what it
            # posts is a reply, never stored, so only the clock moves here.
            clock += timedelta(seconds=rng.randint(70, 150))

    add(brief)
    work(rng.randint(3, 14))
    # One in five tasks stops to ask for an approval and sits until the person
    # comes back to it — the long gaps a later release separates out as waiting.
    if rng.random() < 0.2:
        clock += timedelta(minutes=rng.randint(25, 600))
    for follow in follow_ups[: rng.choice([0, 0, 1, 1, 2])]:
        clock += timedelta(minutes=rng.randint(1, 30))
        add(follow)
        work(rng.randint(1, 5))
    return msgs


def _build_chat(
    rng: random.Random,
    conversation_id: str,
    user_id: str,
    started: datetime,
    suffix: str,
    prompt: str,
    follow_ups: list[str],
) -> list[dict]:
    """One chat conversation's messages: a question, maybe a follow-up.

    Deliberately not :func:`_build_task` with different text. A chat turn is over
    in seconds: there are no progress updates, because Copilot does not post any
    outside Cowork, and no approval gap, because nothing stops to ask. That is
    also why the working-time and waiting-time figures stay Cowork-only — the
    numbers simply do not exist for a conversation shaped like this one.
    Copilot's answer itself is never stored, same as a Cowork task's.
    """
    msgs: list[dict] = []
    clock = started

    def add(text: str) -> None:
        # Fictional context metadata, sampled without changing the demo RNG.
        sample = sum(conversation_id.encode()) + len(msgs)
        context = None
        if sample % 4:
            if suffix == "Teams":
                context = {"contextType": ("TeamsChat", "TeamsChannel", "TeamsMeeting")[sample % 3]}
            elif suffix in {"Word", "Excel", "PowerPoint", "Outlook", "OneNote"}:
                host = "strantheavy-my.sharepoint.com" if sample % 3 == 0 else "strantheavy.sharepoint.com"
                context = {"contextReference": f"https://{host}/demo/fictional-document"}
        msgs.append(
            {
                "conversation_id": conversation_id,
                "message_id": _ms(clock) + f"{len(msgs):02d}",
                "user_id": user_id,
                "kind": "prompt",
                "created_at": clock,
                "text": text,
                "text_length": len(text),
                "word_count": len(text.split()),
                "from_app_id": None,
                "attachment_count": 0,
                "locale": "en-au",
                "app_class": app_class(suffix),
                "conversation_type": _conv_type_for(suffix),
                "prompt_origin": ORIGIN_TYPED,
                "raw_json": {"contexts": [context]} if context else None,
            }
        )

    add(prompt)
    # Most chat conversations are one question and one answer; about a third
    # carry on, which is what gives the demo a spread of conversation lengths
    # outside Cowork rather than a single flat shape. The gap before a
    # follow-up includes the time Copilot's (unstored) answer took to arrive.
    for follow in follow_ups[: rng.choice([0, 0, 1])]:
        clock += timedelta(seconds=rng.randint(24, 430))
        add(follow)
    return msgs


def _generate(today: date, rng: random.Random) -> list[dict]:
    """Every demo message for the last :data:`DAYS` days."""
    start = today - timedelta(days=DAYS)
    messages: list[dict] = []
    n = 0

    # Fixed weekly work keeps transitions visible across weekday and RNG changes.
    # Operations starts a workbook review, Finance stops after the previous month.
    reviews = {
        "user-14": [(4, "Summarise"), (11, "help with")],
        "user-16": [(4, "Build a budget"), (11, "Find every contract"),
                    (18, "Prepare a briefing"), (25, "Analyse the customer")],
        "user-20": [(32, "Summarise"), (39, "Reconcile"), (46, "Build a budget"),
                    (53, "Find every contract")],
    }
    for uid, work in reviews.items():
        for age, prefix in work:
            day = today - timedelta(days=age)
            while day.weekday() >= 5:
                day -= timedelta(days=1)
            brief, follows, _ = next(item for item in _BRIEFS if item[0].startswith(prefix))
            messages += _build_task(rng, f"demo-review-{uid}-{age}", uid,
                                    _local(day, time(11)), brief, follows)

    for uid in _active_persona_ids():
        if uid in reviews:
            continue
        rate = _ENGAGEMENT.get(uid, 1.0) / 14
        for offset in range(DAYS):
            day = start + timedelta(days=offset)
            if day.weekday() >= 5 or rng.random() > rate:
                continue
            # The third element of each _BRIEFS entry is Copilot's final
            # answer; kept in the table as reference but never seeded as a
            # message.
            brief, follows, _final = rng.choice(_BRIEFS)
            conversation_id = f"{DEMO_PREFIX}task-{n:04d}"
            n += 1
            messages += _build_task(
                rng, conversation_id, uid, _working_moment(rng, day), brief, follows
            )

    for owner, brief, at, weekdays in _SCHEDULES:
        # Each schedule was set up a few weeks into the period, not on day one.
        first = start + timedelta(days=rng.randint(10, 35))
        for offset in range((today - first).days + 1):
            day = first + timedelta(days=offset)
            if day.weekday() not in weekdays:
                continue
            fired = _local(day, at) + timedelta(seconds=rng.randint(5, 240))
            if fired > datetime.now(timezone.utc):
                continue
            conversation_id = f"{DEMO_PREFIX}task-{n:04d}"
            n += 1
            messages += _build_task(rng, conversation_id, owner, fired, brief, [])

    owner, brief, days = _HOURLY
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    for h in range(days * 24, 0, -1):
        fired = now - timedelta(hours=h) + timedelta(minutes=12, seconds=rng.randint(5, 50))
        conversation_id = f"{DEMO_PREFIX}task-{n:04d}"
        n += 1
        # An hourly check is over in seconds, as it is in real tenants, and
        # almost every run finds nothing — but that answer is Copilot's
        # reply and is never stored; only the brief the schedule posted is.
        messages.append({
            "conversation_id": conversation_id, "message_id": _ms(fired) + "00",
            "user_id": owner, "kind": "prompt", "created_at": fired, "text": brief,
            "text_length": len(brief), "word_count": len(brief.split()),
            "from_app_id": None,
            "attachment_count": 0, "locale": "en-au",
            "app_class": COWORK_APP_CLASS,
            "conversation_type": COWORK_CONVERSATION_TYPE,
            "prompt_origin": ORIGIN_TYPED,
            "raw_json": None,
        })

    # The task each schedule was set up in, shortly before its first run.
    firsts: dict[str, datetime] = {}
    for m in messages:
        if m["kind"] == "prompt" and m["user_id"] in _SETUP_PROMPTS and any(
            m["text"] == b for _, b, _, _ in _SCHEDULES
        ) | (m["text"] == _HOURLY[1]):
            firsts[m["user_id"]] = min(firsts.get(m["user_id"], m["created_at"]), m["created_at"])
    for owner, first in firsts.items():
        conversation_id = f"{DEMO_PREFIX}setup-{owner}"
        messages += _build_task(
            rng, conversation_id, owner, first - timedelta(hours=rng.randint(3, 30)),
            _SETUP_PROMPTS[owner], [],
        )

    # Copilot Chat and the in-app Copilots, last on purpose. The schedule-setup
    # scan just above walks every message built so far, and none of these is a
    # candidate: it also matches on the exact text of a schedule brief, so it
    # would be correct either way — but it would be reading thousands of chat
    # messages to decide that, and a reader would have to check the text match
    # to know the order was safe. Last is the order that needs no argument.
    #
    # How often somebody uses a given app is their own engagement relative to the
    # tenant's average, which is measured from ``_ENGAGEMENT`` rather than
    # written down — a typed constant would silently stop matching the day a
    # persona's number changes. Clamped either side so the quietest person still
    # appears somewhere and the busiest does not drown the charts.
    average = sum(_ENGAGEMENT.values()) / len(_ENGAGEMENT)
    c = 0
    for uid in _chat_persona_ids():
        if uid in reviews:
            continue
        weight = min(2.0, max(0.4, _ENGAGEMENT.get(uid, 1.0) / average))
        for suffix, per_fortnight in _CHAT_APPS:
            rate = per_fortnight * weight / 10  # ten weekdays in a fortnight
            pool = _CHAT_PROMPTS[suffix]
            for offset in range(DAYS):
                day = start + timedelta(days=offset)
                if uid == "user-12" and offset < 16:
                    continue
                if day.weekday() >= 5:
                    continue
                # The whole number of conversations, plus the fractional part as
                # a chance of one more — so an app used less than once a day
                # still shows up, at the rate it is actually used.
                how_many = int(rate) + (1 if rng.random() < rate % 1 else 0)
                for _ in range(how_many):
                    # The third element of each _CHAT_PROMPTS entry is
                    # Copilot's answer; kept as reference but never seeded.
                    prompt, follows, _answer = rng.choice(pool)
                    conversation_id = f"{DEMO_PREFIX}chat-{c:04d}"
                    c += 1
                    messages += _build_chat(
                        rng, conversation_id, uid, _working_moment(rng, day),
                        suffix, prompt, follows,
                    )
    # This required example must not depend on the date-seeded random brief
    # choices. Keep it outside the audit-lag window and use its own RNG so the
    # rest of the demo stays unchanged.
    approval_day = today - timedelta(days=3)
    while approval_day.weekday() >= 5:
        approval_day -= timedelta(days=1)
    approval_brief = next(b for b, _, _ in _BRIEFS if b.startswith("Build a budget-vs-actual workbook"))
    messages += _build_task(
        random.Random("demo-approval-fatigue"), f"{DEMO_PREFIX}approval-fatigue",
        "user-18", _local(approval_day, time(10)), approval_brief, [],
    )
    from scripts.frustration_demo import demo_messages
    messages.extend(demo_messages(today))
    return messages


#: Credits moved from an uploaded admin-centre export to Microsoft Graph
#: (worker.credits), matched to tasks by worker.taskcredits. This is the
#: uploader name a much older version of this script used, kept only so
#: _clear_demo_rows can still find and remove rows a database seeded by that
#: version left behind — the tables themselves are no longer written to.
_LEGACY_DEMO_UPLOADER = "demo-seed"

#: Marks a credit row as demo data. ``CreditBalance``, ``CreditDayStatus`` and
#: ``CreditFundingMonth`` are tenant-wide — real collection (worker.credits)
#: writes them too — and none of them carries an id this script could scope to
#: the demo, so the marker goes in the ``note`` column each of them already has
#: for exactly this sort of caveat. It is what makes clearing the demo
#: removable row by row instead of a truncate, and it is written in full
#: sentences because it is shown to people wherever the note is.
_DEMO_NOTE = "Demo data, seeded by scripts/seed_demo.py. Not collected from Microsoft."


async def _demo_credit_row(session, existing, model, *, key: dict, values: dict) -> bool:
    """Write one demo credit row, never over a real one.

    Returns ``False`` when a real row already holds that key. These three tables
    are tenant-wide and Microsoft's own figures land in them, so a demo seeded
    into a database that has already collected real credits defers to the real
    rows rather than overwriting genuine purchased, consumed and remaining
    figures with invented ones.
    """
    if existing is not None:
        if existing.note != _DEMO_NOTE:
            return False
        for field, value in values.items():
            setattr(existing, field, value)
        return True
    session.add(model(**key, **values, note=_DEMO_NOTE))
    return True


async def _clear_demo_rows(session) -> None:
    """Delete exactly the rows this script creates — never real data."""
    await session.execute(delete(Message).where(Message.conversation_id.like(f"{DEMO_PREFIX}%")))
    await session.execute(delete(AuditRecord).where(AuditRecord.record_id.like(f"{DEMO_PREFIX}%")))
    for model in (ConversationAudit, ConversationTool, ConversationFile, ConversationApproval, ConversationAnalysis, MessageAnalysis, PromptFrustration):
        await session.execute(delete(model).where(model.conversation_id.like(f"{DEMO_PREFIX}%")))
    await session.execute(delete(Conversation).where(Conversation.conversation_id.like(f"{DEMO_PREFIX}%")))
    await session.execute(
        delete(EntraUser).where(EntraUser.user_id.like(f"{DEMO_USER_PREFIX}%"))
    )
    await session.execute(
        delete(LicensedUser).where(LicensedUser.user_id.like(f"{DEMO_USER_PREFIX}%"))
    )
    await session.execute(delete(CollectionCoverage).where(
        CollectionCoverage.user_id.like(f"{DEMO_USER_PREFIX}%")
    ))
    await _delete_demo_job_runs(session)
    for model in (LicenseAssignment, LicenseSnapshot):
        await session.execute(delete(model).where(model.tenant_id == DOMAIN))
    # No id of its own to scope to, and no ``note`` column either: the marker
    # is the ``demo-`` prefix on ``sku_id`` that a real Graph subscription id
    # (a GUID) could never carry — see _seed_license_counts above.
    await session.execute(delete(LicenseCount).where(LicenseCount.sku_id.like(f"{DEMO_PREFIX}%")))
    # Cost and credits: Copilot Credits are read from Microsoft Graph and
    # matched to tasks by worker.taskcredits (see _seed_costs below), so the
    # demo clears exactly the rows that path writes.
    await session.execute(delete(ConversationCredit).where(ConversationCredit.conversation_id.like(f"{DEMO_PREFIX}%")))
    await session.execute(delete(CreditSession).where(CreditSession.session_id.like(f"{DEMO_PREFIX}%")))
    await session.execute(delete(CreditUserDay).where(CreditUserDay.user_id.like(f"{DEMO_USER_PREFIX}%")))
    # These three are tenant-wide and real collection writes them too, so the
    # rows this script creates are marked in their ``note`` column and exactly
    # those are removed. A real tenant's own credit history is never touched,
    # which is what the promise at the top of this file depends on.
    for model in (CreditFundingMonth, CreditDayStatus, CreditBalance):
        await session.execute(delete(model).where(model.note == _DEMO_NOTE))
    await session.execute(delete(AzureDailyCost).where(AzureDailyCost.subscription_id == DEMO_SUBSCRIPTION))
    await session.execute(delete(ConversationCost).where(ConversationCost.conversation_id.like(f"{DEMO_PREFIX}%")))
    # Legacy: a database seeded before Copilot Credits moved to Graph may still
    # hold admin-centre exports this script used to create under the uploader
    # name above. Removed here too, so switching branches never leaves them
    # behind for good.
    demo_imports = (await session.execute(
        select(CreditImport.id).where(CreditImport.uploaded_by == _LEGACY_DEMO_UPLOADER)
    )).scalars().all()
    if demo_imports:
        await session.execute(delete(CreditConsumption).where(CreditConsumption.import_id.in_(demo_imports)))
        await session.execute(delete(CoworkUsageReport).where(CoworkUsageReport.import_id.in_(demo_imports)))
        await session.execute(delete(CreditImport).where(CreditImport.id.in_(demo_imports)))


DEMO_SUBSCRIPTION = "demo-subscription"

# How a billing month's credits split by funding class, shaped the way a real
# tenant's CreditFundingMonth rows do (see shared.models.CreditFundingMonth).
_FUNDING_SHARES: dict[str, float] = {
    "prepaid": 0.70,
    "payAsYouGo": 0.24,
    "overage": 0.04,
    "nonBillable": 0.02,
}


def _task_credits(
    rng: random.Random, active: int | None, elapsed: int | None, kind: str | None
) -> float:
    """One task's Copilot Credits, sized the way the old uploaded export's
    per-user figure was: a floor plus a per-minute rate, half that rate for a
    schedule's own quiet runs — jittered so two tasks of the same shape never
    cost exactly the same."""
    minutes = (active if active is not None else (elapsed or 60)) / 60
    base = (
        1.5 + 0.8 * minutes
        if kind in ("scheduled", "likely_scheduled")
        else 4 + 1.6 * minutes
    )
    return round(base * rng.uniform(0.9, 1.1), 2)


async def _seed_costs(session, today: date, rng: random.Random) -> int:
    """Copilot Credits for the last three months, sized from the demo tasks,
    written the way Microsoft Graph actually reports them rather than as an
    uploaded export.

    Builds :class:`CreditSession` rows that overlap the demo's own Cowork
    tasks in time, then runs :func:`worker.taskcredits.match_task_credits` —
    the same matching code a real collection uses — so the per-task
    :class:`ConversationCredit` rows come from that code path rather than
    being invented here. A tenant-wide :class:`CreditBalance`, a
    :class:`CreditFundingMonth` row per month and funding class, and a
    :class:`CreditUserDay` per person per day round out what the Cost page
    needs, and a :class:`CreditDayStatus` row per day keeps the "as of" date
    from degrading to "Microsoft has not finished reporting yet".
    """
    from worker.credits import CREDIT_UNIT
    from worker.taskcredits import match_task_credits

    price = 0.015  # what the demo's Azure spend implies per pay-as-you-go credit
    months: list[tuple[date, date]] = []
    first = today.replace(day=1)
    for back in range(2, -1, -1):
        y, m = first.year, first.month - back
        while m <= 0:
            y, m = y - 1, m + 12
        start = date(y, m, 1)
        end = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)) if back else today
        months.append((start, end))

    def month_of(day: date) -> date | None:
        for start, end in months:
            if start <= day <= end:
                return start
        return None

    tasks = (await session.execute(
        select(
            Conversation.conversation_id, Conversation.user_id, Conversation.conversation_date,
            Conversation.started_at, Conversation.last_activity_at, Conversation.elapsed_seconds,
            ConversationInsight.active_seconds, ConversationInsight.kind,
        )
        .outerjoin(ConversationInsight, ConversationInsight.conversation_id == Conversation.conversation_id)
        .where(Conversation.conversation_id.like(f"{DEMO_PREFIX}%"), COWORK_ONLY)
    )).all()

    by_user_day: dict[tuple[str, date], list] = defaultdict(list)
    for row in tasks:
        day = row[2]
        if day is None or month_of(day) is None:
            continue
        by_user_day[(row[1], day)].append(row)

    month_totals: dict[date, float] = defaultdict(float)
    user_day_totals: dict[tuple[str, date], list] = {}

    # One CreditSession per task is the common case, matched one-to-one by
    # worker.taskcredits below. A fraction of the days with more than one
    # task are pooled into a single session spanning all of them instead, so
    # the demo also shows the apportioned-by-working-time estimate a real
    # tenant gets whenever Microsoft's sessions don't split as cleanly as
    # that.
    for (user_id, day), group in sorted(by_user_day.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        bucket = month_of(day)
        task_credits = [
            (cid, started, ended, _task_credits(rng, active, elapsed, kind))
            for cid, _uid, _day, started, ended, elapsed, active, kind in group
        ]
        pooled = len(task_credits) >= 2 and rng.random() < 0.3
        if pooled:
            starts = [s for _, s, _, _ in task_credits if s is not None]
            ends = [e for _, _, e, _ in task_credits if e is not None] or starts
            total = round(sum(c for *_, c in task_credits), 2)
            session.add(CreditSession(
                session_id=f"{DEMO_PREFIX}credit-pool-{user_id}-{day.isoformat()}",
                user_id=user_id,
                started_at=min(starts) if starts else None,
                ended_at=max(ends) if ends else None,
                consumed_quantity=total,
                unit=CREDIT_UNIT,
                usage_date=day,
            ))
            month_totals[bucket] += total
            user_day_totals[(user_id, day)] = [total, 1]
        else:
            running_total = 0.0
            for cid, started, ended, credits in task_credits:
                ended_at = ended if ended is not None else (
                    started + timedelta(minutes=5) if started is not None else None
                )
                session.add(CreditSession(
                    session_id=f"{DEMO_PREFIX}credit-{cid}",
                    user_id=user_id,
                    started_at=started,
                    ended_at=ended_at,
                    consumed_quantity=credits,
                    unit=CREDIT_UNIT,
                    usage_date=day,
                ))
                running_total += credits
            month_totals[bucket] += running_total
            user_day_totals[(user_id, day)] = [round(running_total, 2), len(task_credits)]

    for (user_id, day), (total, count) in user_day_totals.items():
        session.add(CreditUserDay(
            usage_date=day, user_id=user_id, consumed_quantity=total, unit=CREDIT_UNIT,
            session_count=count,
        ))

    now = datetime.now(timezone.utc)
    provider_as_of = now - timedelta(hours=3)
    active_people = len(_active_persona_ids())
    # What is already in the three tenant-wide tables, keyed the way their own
    # unique constraints are. A row the demo did not write belongs to the
    # tenant, and is left exactly as Microsoft reported it.
    funding_rows = {
        (row.period_month, row.funding_class): row
        for row in (await session.execute(select(CreditFundingMonth))).scalars().all()
    }
    status_rows = {
        (row.report, row.usage_date): row
        for row in (await session.execute(select(CreditDayStatus))).scalars().all()
    }
    deferred = 0
    for start, end in months:
        total = round(month_totals.get(start, 0.0), 2)
        for funding_class, share in _FUNDING_SHARES.items():
            period_month = f"{start.year:04d}-{start.month:02d}"
            if not await _demo_credit_row(
                session,
                funding_rows.get((period_month, funding_class)),
                CreditFundingMonth,
                key={"period_month": period_month, "funding_class": funding_class},
                values={
                    "consumed_quantity": round(total * share, 2),
                    "unit": CREDIT_UNIT,
                    "provider_as_of": provider_as_of,
                },
            ):
                deferred += 1
        # Azure: the pay-as-you-go-and-overage spend, spread over the month's
        # days, plus some unrelated spend in the same subscription that
        # mustn't count as Copilot.
        month_spend = total * (_FUNDING_SHARES["payAsYouGo"] + _FUNDING_SHARES["overage"]) * price
        days = (end - start).days + 1
        for i in range(days):
            day = start + timedelta(days=i)
            session.add(AzureDailyCost(cost_date=day, subscription_id=DEMO_SUBSCRIPTION, resource_group="rg-copilot-billing",
                                       meter_category="Microsoft Copilot", cost=round(month_spend / days, 4), currency="AUD"))
            session.add(AzureDailyCost(cost_date=day, subscription_id=DEMO_SUBSCRIPTION, resource_group="rg-intranet",
                                       meter_category="Azure App Service", cost=round(rng.uniform(3, 5), 2), currency="AUD"))
            if not await _demo_credit_row(
                session,
                status_rows.get(("user", day)),
                CreditDayStatus,
                key={"report": "user", "usage_date": day},
                values={
                    "complete": True,
                    "rows": active_people,
                    "provider_as_of": provider_as_of,
                },
            ):
                deferred += 1

    grand_total = round(sum(month_totals.values()), 2)
    prepaid_purchased = round(max(grand_total * 1.6, 500.0), 2)
    prepaid_consumed = round(grand_total * 0.9, 2)
    balances = {
        "prepaidCredits": {
            "purchased_quantity": prepaid_purchased,
            "consumed_quantity": prepaid_consumed,
            "remaining_quantity": round(prepaid_purchased - prepaid_consumed, 2),
            "unit": CREDIT_UNIT,
            "provider_as_of": provider_as_of,
        },
        "payAsYouGo": {
            "purchased_quantity": None,
            "consumed_quantity": round(grand_total * 0.1, 2),
            "remaining_quantity": None,
            "unit": CREDIT_UNIT,
            "provider_as_of": provider_as_of,
        },
    }
    for billing_method, values in balances.items():
        if not await _demo_credit_row(
            session,
            await session.get(CreditBalance, billing_method),
            CreditBalance,
            key={"billing_method": billing_method},
            values=values,
        ):
            deferred += 1

    if deferred:
        # Said out loud, because a demo that quietly showed a tenant's real
        # balance beside invented task costs would be the confusing outcome.
        print(
            f"Left {deferred} real credit row(s) alone: this tenant has already "
            "collected its own figures for those months, days or balances, and "
            "the demo never overwrites them."
        )

    await session.commit()
    # Run the real matcher, under a job name of its own, then mark the run it
    # records as a demo row. It writes a JobRun like any collection step does,
    # and without the mark ``_delete_demo_job_runs`` would leave it behind —
    # a demo reset has to put Run history back exactly as it found it.
    await match_task_credits(SessionLocal, job_name="demo-task-credits", now=now)
    async with SessionLocal() as marking:
        for run in (await marking.execute(
            select(JobRun).where(JobRun.job_name == "demo-task-credits")
        )).scalars().all():
            run.stats = {**(run.stats or {}), _DEMO_RUN_MARK: True}
        await marking.commit()
    return len(months)


async def seed(reset: bool = True) -> dict[str, int]:
    # Seeded from the date, so the same day always produces the same demo — a
    # screenshot taken twice shows the same numbers.
    today = date.today()
    rng = random.Random(today.toordinal())
    async with SessionLocal() as session:
        if reset:
            await _clear_demo_rows(session)
            await session.commit()

        for row in _persona_rows():
            await session.merge(EntraUser(**row))
            if row["has_copilot_license"]:
                await session.merge(LicensedUser(user_id=row["user_id"]))

        license_counts = await _seed_license_counts(session, today)

        # Bind the local admin account to one of these people, so the personal
        # pages can be reached without an Entra sign-in.
        cfg = await session.get(AppConfig, 1)
        if cfg is None:
            cfg = AppConfig(id=1)
            session.add(cfg)
        cfg.demo_persona_user_id = DEMO_PERSONA_USER_ID

        messages = _generate(today, rng)
        by_task: dict[str, list[dict]] = {}
        for m in messages:
            session.add(Message(**m))
            by_task.setdefault(m["conversation_id"], []).append(m)
        scheduled_briefs = {brief for _, brief, _, _ in _SCHEDULES} | {_HOURLY[1]}
        newest = max((m["created_at"] for m in messages), default=None)
        for conversation_id, msgs in by_task.items():
            session.add(Conversation(**summarise(conversation_id, msgs)))
            # Purview audit records are seeded for Cowork only. Everything the
            # audit log drives here — tools, models, files, approvals and the
            # guardrails lever — is a Cowork surface, so fabricating records
            # for a chat conversation would add rows no page reads.
            if msgs[0]["app_class"] != COWORK_APP_CLASS:
                continue
            # The audit log trails activity, so the newest day stays unmatched —
            # which is what a real tenant shows straight after a collection.
            if newest and min(m["created_at"] for m in msgs) > newest - timedelta(hours=18):
                continue
            first = next((m for m in msgs if m["kind"] == "prompt"), None)
            records = _audit_records(
                rng, conversation_id, msgs[0]["user_id"], msgs,
                scheduled=bool(first and first["text"] in scheduled_briefs),
            )
            for r in records:
                session.add(AuditRecord(**r))
            built = summarise_audit(conversation_id, [r["event"] for r in records])
            session.add(ConversationAudit(**built["audit"]))
            for row in built["tools"]:
                session.add(ConversationTool(**row))
            for row in built["files"]:
                session.add(ConversationFile(**row))
            for row in built["approvals"]:
                session.add(ConversationApproval(**row))

        # Synthetic coverage for the generator's declared window, not an
        # inference from busy days or a claim that Microsoft was contacted.
        # Reserved demo ids keep these spans removable with their messages.
        from shared.collection_coverage import record_spans

        await record_spans(session, [
            (uid, _local(today - timedelta(days=DAYS), time()), datetime.now(timezone.utc))
            for uid, *_ in _PERSONAS if uid not in _UNLICENSED
        ])
        job_runs = await _seed_job_runs(session, today, rng)
        await session.commit()
        # Recognise the demo schedules and wastage the same way as real data.
        await derive_all(session)
        analyses = await _seed_analyses(session)
        from scripts.frustration_demo import seed_assessments
        frustration_assessments = await seed_assessments(session)
        cost_months = await _seed_costs(session, today, rng)
        opportunities = await _seed_catalogue(session)
    cowork_tasks = sum(
        1 for msgs in by_task.values() if msgs[0]["app_class"] == COWORK_APP_CLASS
    )
    return {
        # ``tasks`` is every conversation, Cowork and chat together, and is what
        # the row count in the database matches. The two counts beside it are
        # the split, because "508 conversations" says nothing about whether the
        # demo covers more than one Copilot app.
        "tasks": len(by_task),
        "cowork_tasks": cowork_tasks,
        "chat_conversations": len(by_task) - cowork_tasks,
        "messages": len(messages),
        "people": len({m["user_id"] for m in messages}),
        "cost_months": cost_months,
        "job_runs": job_runs,
        "license_counts": license_counts,
        "analyses": analyses,
        "frustration_assessments": frustration_assessments,
        "opportunities": opportunities,
    }


async def clear() -> dict[str, Any]:
    """Remove all seeded data.

    Credentials and passwords are never affected. The demo persona binding goes
    with the data: leaving it would hand the local admin a personal view over
    people who are no longer there.

    The one thing this changes about a sign-in account is the local
    administrator's reporting view, and it changes it to keep what that account
    could already see rather than to take anything away: the binding is what was
    opening the organisation pages for it, so the access is written down as the
    account's own before the binding goes (:mod:`shared.demo_access`).
    ``local_admin_view_kept`` in the returned stats names the accounts that were
    given it, and is empty on every install where nobody needed it.
    """
    async with SessionLocal() as session:
        await _clear_demo_rows(session)
        kept = await keep_local_admin_view(session)
        cfg = await session.get(AppConfig, 1)
        if cfg is not None:
            cfg.demo_persona_user_id = None
        await session.commit()
        # Derived tables are recomputed from what remains, real data included.
        await derive_all(session)
        from worker.catalogue import prune

        await prune(session)
        await session.commit()
    return {"cleared": 1, "local_admin_view_kept": kept}


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed demo Microsoft Copilot data.")
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--clear", action="store_true", help="Clear demo data and exit")
    args = parser.parse_args()
    # psycopg async needs a SelectorEventLoop on Windows (no-op elsewhere).
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    if args.clear:
        asyncio.run(clear())
        print("Demo data cleared.")
        return
    stats = asyncio.run(seed(args.reset))
    print(
        f"Seeded {stats['cowork_tasks']} Cowork tasks and "
        f"{stats['chat_conversations']} conversations in the other Copilot apps "
        f"({stats['messages']} messages) for {stats['people']} people, and "
        f"{stats['job_runs']} collection runs."
    )


if __name__ == "__main__":
    main()
