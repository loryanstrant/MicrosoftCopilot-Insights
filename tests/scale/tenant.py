"""A fake tenant of any size, generated rather than stored.

The only real tenant available has fewer than 20 licensed people, so scale is
proven against a made-up one of 25,000 (``docs/scale-test.md``). Nothing here is
a fixture on disk: every person, conversation and message is derived from the
tenant's seed, so the same seed gives the same tenant every time without a
gigabyte of JSON in the repository, and two runs of the same profile are
comparable.

The company is **Strant Heavy Industries** (``strantheavy.example``), the demo
organisation this product uses everywhere. Every prompt and answer is generated
from the phrase banks below; none of it is anybody's real work.

Payload shape is not re-derived here. The interaction factory in
``tests/_payloads.py`` is the one place that records what
``getAllEnterpriseInteractions`` returns, captured from a real tenant, so this
imports it — a change in the real payload stays a change in one file.
"""
from __future__ import annotations

import random
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

# tests/ is importable under pytest but not when run.py is run as a script, so
# the path is made good either way rather than depending on how we were started.
_TESTS_DIR = Path(__file__).resolve().parent.parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

from _payloads import interaction  # noqa: E402

from worker.licensing import COPILOT_SERVICE_PLAN_ID  # noqa: E402

DOMAIN = "strantheavy.example"
COMPANY = "Strant Heavy Industries"
TENANT_ID = "00000000-0000-4000-8000-00000000f00d"

#: Microsoft 365 Copilot, from the real SKU catalogue, so licence detection runs
#: its real path (worker/licensing.py matches the service plan, not this id).
COPILOT_SKU_ID = "639dec6b-bb19-468b-871c-c5c441c4b0cb"
#: A second subscription that does not grant Copilot, so SKU detection has
#: something to reject rather than a single obvious answer.
OFFICE_SKU_ID = "6fd2c87f-b296-42f0-b197-1e91e994b900"

_PREFIX = "IPM.SkypeTeams.Message.Copilot."

#: Which app each conversation came from, and how common it is. Cowork is about
#: 3% of conversations (docs/scale-test.md); the rest is weighted towards
#: Copilot Chat, which is what a tenant of this size actually uses most.
APP_MIX: tuple[tuple[str, float], ...] = (
    (_PREFIX + "BizChat", 0.46),
    (_PREFIX + "Outlook", 0.14),
    (_PREFIX + "Teams", 0.13),
    (_PREFIX + "Word", 0.11),
    (_PREFIX + "Excel", 0.07),
    (_PREFIX + "PowerPoint", 0.04),
    (_PREFIX + "WebChat", 0.02),
    (_PREFIX + "CoworkChat", 0.03),
)

DEPARTMENTS: tuple[str, ...] = (
    "Field operations",
    "Fabrication",
    "Maintenance",
    "Procurement",
    "Health and safety",
    "Engineering",
    "Logistics",
    "Finance",
    "People",
    "Information technology",
    "Sales",
    "Quality",
)

SITES: tuple[tuple[str, str], ...] = (
    ("Melbourne", "AU"),
    ("Geelong", "AU"),
    ("Perth", "AU"),
    ("Brisbane", "AU"),
    ("Auckland", "NZ"),
    ("Singapore", "SG"),
)

TITLES: tuple[str, ...] = (
    "Coordinator",
    "Supervisor",
    "Engineer",
    "Analyst",
    "Planner",
    "Specialist",
    "Team leader",
    "Manager",
)

_FIRST_NAMES: tuple[str, ...] = (
    "Avery", "Bailey", "Cameron", "Darcy", "Eden", "Frankie", "Georgie", "Harper",
    "Indigo", "Jules", "Kai", "Lennox", "Marlow", "Nico", "Oakley", "Peyton",
    "Quinn", "Reeve", "Sage", "Tamsin", "Umber", "Vesper", "Wren", "Xan",
    "Yarra", "Zeph",
)
_LAST_NAMES: tuple[str, ...] = (
    "Ashworth", "Blackwood", "Carrow", "Denholm", "Ellery", "Fairweather",
    "Garrick", "Hollis", "Ivory", "Jarrow", "Kesteven", "Lockridge", "Marchetti",
    "Norwood", "Oleander", "Pembroke", "Quarrier", "Ravenhill", "Stirling",
    "Thorne", "Underhill", "Vasey", "Whitlock", "Xavier", "Yelverton", "Zampa",
)

#: Briefs. Deliberately about heavy industry and deliberately uneven in quality,
#: because the analysis stage scores how well a task was briefed.
_BRIEFS: tuple[str, ...] = (
    "Summarise the open maintenance requests for the fabrication shop and tell me "
    "which ones are waiting on a part.",
    "Draft a short safety bulletin about working at height for the site noticeboard. "
    "Plain language, under 200 words, no names.",
    "Pull together last month's overtime by crew and flag anyone over 20 hours.",
    "What changed in the welding procedure since the last revision?",
    "Find the quotes we received for the conveyor rebuild and compare them on price "
    "and lead time. Put the comparison in a table.",
    "Write up the incident review actions as a one-page summary for the toolbox talk.",
    "Check my calendar for next week and tell me where the clashes are.",
    "Help me prepare for the supplier review: what have we raised with them this quarter?",
    "Make a spreadsheet of the spare parts we ordered this month with cost per line.",
    "Tidy this up and make it sound less blunt.",
    "Draft the agenda for the monthly operations meeting, based on the last three.",
    "Which jobs are at risk of missing their promised date, and why?",
    "Summarise the inspection report and list only the items rated major or worse.",
    "Write a short email asking the crew to complete their training module by Friday.",
    "Set up a weekly summary of the open corrective actions, every Monday morning.",
)

_ANSWERS: tuple[str, ...] = (
    "Here is what I found. I checked the maintenance list, the purchasing records "
    "and the last two weeks of messages.\n\n"
    "- Three requests are waiting on parts.\n"
    "- One has no owner.\n"
    "- The oldest has been open for 19 days.\n\n"
    "Would you like me to draft the chaser?",
    "I have drafted the bulletin below. It avoids naming anyone and stays under "
    "200 words.\n\n**Working at height**\n\nBefore you climb, check the ladder, "
    "check your footing, and tell someone where you are.",
    "Done. I built the comparison from the three quotes on file and put price, lead "
    "time and exclusions side by side. The cheapest is also the slowest by four weeks.",
    "I could not reach the document library, so I have summarised only what was in "
    "the messages. You may want to check the procedure folder yourself.",
    "I have scheduled this. It will run every Monday at 7am and send you the summary.",
)

_FOLLOW_UPS: tuple[str, ...] = (
    "Can you make that shorter?",
    "Add the dates.",
    "Send it to the crew leads as well.",
    "No, I meant last quarter.",
    "Thanks, that's what I needed.",
)

_TOOLS: tuple[str, ...] = (
    "mcp__outlook__SearchMail",
    "mcp__sharepoint__SearchFiles",
    "mcp__teams__SearchMessages",
    "mcp__web__Search",
    "mcp__host__SetupScheduledPrompt",
    "mcp__files__CreateDocument",
)

_MODELS: tuple[str, ...] = ("gpt-4o", "gpt-4o-mini", "gpt-5.4-mini")

_WORK_START_HOUR = 8
_WORK_END_HOUR = 18


@dataclass(frozen=True)
class TenantSpec:
    """Every number the fake tenant is built from.

    The defaults are the full-scale run in ``docs/scale-test.md``. The CI smoke
    run passes smaller ones; nothing else differs between the two.
    """

    users: int = 25_000
    #: Share of people holding a Copilot licence.
    licensed_share: float = 1.0
    #: Share of licensed people who use Copilot at all on a given working day.
    active_share: float = 0.60
    #: Mean conversations per active person per working day.
    conversations_per_active_user: float = 2.0
    #: Mean prompts per conversation (so about 6 prompts per active person).
    prompts_per_conversation: float = 3.0
    #: Share of conversations that are Cowork tasks.
    cowork_share: float = 0.03
    #: Items per page in every paged response.
    page_size: int = 100
    #: Changing this changes the whole tenant, reproducibly.
    seed: int = 20_261_119
    #: The harness can model only the declared available History window.
    history_start: datetime | None = None

    @property
    def licensed_users(self) -> int:
        return max(1, int(self.users * self.licensed_share))


def _guid(prefix: int, index: int) -> str:
    """A GUID-shaped identifier derived from an index, not a random one."""
    return f"{index:08x}-{prefix:04x}-4000-8000-{index:012x}"


def _weighted(rng: random.Random, options: tuple[tuple[str, float], ...]) -> str:
    roll = rng.random() * sum(w for _, w in options)
    for value, weight in options:
        roll -= weight
        if roll <= 0:
            return value
    return options[-1][0]


class FakeTenant:
    """A tenant of ``spec.users`` people, with the conversations they had.

    Everything is a pure function of ``(spec.seed, who, which day)``, so the
    simulator can answer the same question twice with the same answer, and a
    killed-and-restarted backfill is comparable with an uninterrupted one.
    """

    def __init__(self, spec: TenantSpec | None = None) -> None:
        self.spec = spec or TenantSpec()
        self._people = [self._person(i) for i in range(self.spec.users)]
        self._by_id = {p["id"]: p for p in self._people}
        # Position as well as person: at 25,000 people, searching the list for
        # somebody on every group-membership question is the simulator becoming
        # the bottleneck instead of the product.
        self._index_by_id = {p["id"]: i for i, p in enumerate(self._people)}
        licensed_count = self.spec.licensed_users
        self._licensed_ids = [p["id"] for p in self._people[:licensed_count]]

    # -- people ---------------------------------------------------------
    def _person(self, index: int) -> dict[str, Any]:
        rng = random.Random(f"{self.spec.seed}:person:{index}")
        first = _FIRST_NAMES[index % len(_FIRST_NAMES)]
        last = _LAST_NAMES[(index // len(_FIRST_NAMES)) % len(_LAST_NAMES)]
        department = DEPARTMENTS[index % len(DEPARTMENTS)]
        site, country = SITES[index % len(SITES)]
        handle = f"{first}.{last}{index}".lower()
        licensed = index < self.spec.licensed_users
        # One person in twenty holds the bundle with Copilot switched off, which
        # is the case a SKU-only licence check gets wrong.
        copilot_disabled = licensed and index % 20 == 19
        return {
            "id": _guid(1, index),
            "userPrincipalName": f"{handle}@{DOMAIN}",
            "mail": f"{handle}@{DOMAIN}",
            "displayName": f"{first} {last}",
            "userType": "Member",
            "accountEnabled": True,
            "jobTitle": f"{department.split()[0]} {rng.choice(TITLES)}",
            "companyName": COMPANY,
            "department": department,
            "officeLocation": site,
            "country": country,
            "manager": None if index == 0 else {"id": _guid(1, self._manager_index(index))},
            "assignedLicenses": (
                [
                    {
                        "skuId": COPILOT_SKU_ID,
                        "disabledPlans": (
                            [COPILOT_SERVICE_PLAN_ID] if copilot_disabled else []
                        ),
                    }
                ]
                if licensed
                else [{"skuId": OFFICE_SKU_ID, "disabledPlans": []}]
            ),
            "onPremisesExtensionAttributes": {
                f"extensionAttribute{i}": None for i in range(1, 16)
            }
            | {"extensionAttribute1": department[:3].upper()},
        }

    def _manager_index(self, index: int) -> int:
        """A believable three-deep line: everyone reports to their department's
        lead, each lead reports to person zero."""
        department_lead = index % len(DEPARTMENTS)
        return 0 if index == department_lead else department_lead

    @property
    def people(self) -> list[dict[str, Any]]:
        return self._people

    @property
    def licensed_ids(self) -> list[str]:
        return self._licensed_ids

    @property
    def collection_user_ids(self) -> list[str]:
        """Fixture truth: licence holders except the declared disabled-plan rows.

        This is independent of the product's licence matcher: _person marks
        every twentieth bundled account disabled, so those accounts have no
        expected retained prompts even though the simulator can return them.
        """
        return [uid for index, uid in enumerate(self._licensed_ids) if index % 20 != 19]

    def person(self, user_id: str) -> dict[str, Any] | None:
        return self._by_id.get(user_id)

    def subscribed_skus(self) -> list[dict[str, Any]]:
        licensed = len(self._licensed_ids)
        return [
            {
                "skuId": COPILOT_SKU_ID,
                "skuPartNumber": "Microsoft_365_Copilot",
                "capabilityStatus": "Enabled",
                "consumedUnits": licensed,
                "prepaidUnits": {
                    "enabled": licensed + 500,
                    "suspended": 0,
                    "warning": 0,
                    "lockedOut": 0,
                },
                "servicePlans": [
                    {
                        "servicePlanId": COPILOT_SERVICE_PLAN_ID,
                        "servicePlanName": "M365_COPILOT_BUSINESS_CHAT",
                        "provisioningStatus": "Success",
                    }
                ],
            },
            {
                "skuId": OFFICE_SKU_ID,
                "skuPartNumber": "ENTERPRISEPACK",
                "capabilityStatus": "Enabled",
                "consumedUnits": self.spec.users,
                "prepaidUnits": {
                    "enabled": self.spec.users,
                    "suspended": 0,
                    "warning": 0,
                    "lockedOut": 0,
                },
                "servicePlans": [
                    {
                        "servicePlanId": "5dbe027f-2339-4123-9542-606e4d348a72",
                        "servicePlanName": "SHAREPOINTSTANDARD",
                        "provisioningStatus": "Success",
                    }
                ],
            },
        ]

    # -- groups ---------------------------------------------------------
    def groups(self) -> list[dict[str, Any]]:
        return [
            {"id": _guid(2, 1), "displayName": "Copilot reporting"},
            {"id": _guid(2, 2), "displayName": "Copilot reporting — executives"},
        ]

    def group_member_count(self, group_id: str) -> int:
        if group_id == _guid(2, 2):
            return len(DEPARTMENTS)
        return len(self._licensed_ids)

    def member_of(self, user_id: str, group_ids: list[str]) -> list[str]:
        """Everyone licensed is in the reporting group; department leads are also
        in the executive one."""
        person_index = self._index_of(user_id)
        if person_index is None:
            return []
        out = []
        if _guid(2, 1) in group_ids and person_index < len(self._licensed_ids):
            out.append(_guid(2, 1))
        if _guid(2, 2) in group_ids and person_index < len(DEPARTMENTS):
            out.append(_guid(2, 2))
        return out

    def _index_of(self, user_id: str) -> int | None:
        return self._index_by_id.get(user_id)

    # -- conversations --------------------------------------------------
    def conversations_on(self, user_id: str, day: datetime) -> list[dict[str, Any]]:
        """One person's conversations on one UTC day, as whole conversations.

        Returned as ``{"session", "app_class", "messages": [...]}`` so the audit
        side can describe the same conversations the interaction side returns.
        """
        spec = self.spec
        stamp = day.strftime("%Y%m%d")
        rng = random.Random(f"{spec.seed}:day:{user_id}:{stamp}")
        if day.weekday() >= 5:
            # A weekend is quiet rather than empty.
            if rng.random() > spec.active_share * 0.15:
                return []
        elif rng.random() > spec.active_share:
            return []

        count = _around(rng, spec.conversations_per_active_user)
        out: list[dict[str, Any]] = []
        for n in range(count):
            app_class = self._app_class(rng)
            session = f"19:{user_id[:8]}-{stamp}-{n}@thread.v2"
            prompts = max(1, _around(rng, spec.prompts_per_conversation))
            started = day.replace(
                hour=rng.randrange(_WORK_START_HOUR, _WORK_END_HOUR),
                minute=rng.randrange(0, 60),
                second=rng.randrange(0, 60),
                microsecond=0,
            )
            messages: list[dict[str, Any]] = []
            at = started
            for turn in range(prompts):
                text = (
                    rng.choice(_BRIEFS) if turn == 0 else rng.choice(_FOLLOW_UPS)
                )
                messages.append(
                    interaction(
                        _message_id(at),
                        _iso(at),
                        session=session,
                        kind="userPrompt",
                        text=text,
                        app_class=app_class,
                        user_id=user_id,
                        attachments=1 if rng.random() < 0.08 else 0,
                    )
                )
                at = at + timedelta(seconds=rng.randrange(20, 240))
                messages.append(
                    interaction(
                        _message_id(at),
                        _iso(at),
                        session=session,
                        kind="aiResponse",
                        text=rng.choice(_ANSWERS),
                        app_class=app_class,
                        user_id=user_id,
                    )
                )
                at = at + timedelta(seconds=rng.randrange(30, 600))
            out.append(
                {"session": session, "app_class": app_class, "messages": messages}
            )
        return out

    def _app_class(self, rng: random.Random) -> str:
        """Pick an app, honouring ``cowork_share`` exactly rather than the
        weight baked into APP_MIX, so the share stays configurable."""
        if rng.random() < self.spec.cowork_share:
            return _PREFIX + "CoworkChat"
        others = tuple(
            (name, weight)
            for name, weight in APP_MIX
            if name != _PREFIX + "CoworkChat"
        )
        return _weighted(rng, others)

    def interactions(
        self, user_id: str, since: datetime, until: datetime
    ) -> list[dict[str, Any]]:
        """Every interaction for one person strictly inside ``(since, until)``.

        Strictly, because that is what the real filter says: ``createdDateTime
        gt since and createdDateTime lt until``.
        """
        if self.spec.history_start is not None:
            since = max(since, self.spec.history_start)
        out: list[dict[str, Any]] = []
        for day in _days(since, until):
            for conversation in self.conversations_on(user_id, day):
                for message in conversation["messages"]:
                    at = datetime.fromisoformat(
                        message["createdDateTime"].replace("Z", "+00:00")
                    )
                    if since < at < until:
                        out.append(message)
        out.sort(key=lambda m: (m["createdDateTime"], m["id"]))
        return out

    # -- audit ----------------------------------------------------------
    def audit_records(self, since: datetime, until: datetime) -> list[dict[str, Any]]:
        """Purview records for the Cowork conversations in the window.

        Only Cowork conversations get them: that is what the audit log is
        enriching, and generating a record for all 1.5 million conversations of
        a full run would measure the simulator rather than the product.
        """
        out: list[dict[str, Any]] = []
        for day in _days(since, until):
            for user_id in self._licensed_ids:
                for conversation in self.conversations_on(user_id, day):
                    if not conversation["app_class"].endswith("CoworkChat"):
                        continue
                    first = conversation["messages"][0]
                    at = datetime.fromisoformat(
                        first["createdDateTime"].replace("Z", "+00:00")
                    )
                    if not since < at < until:
                        continue
                    out.append(self._audit_record(user_id, conversation, at))
        return out

    def _audit_record(
        self, user_id: str, conversation: dict[str, Any], at: datetime
    ) -> dict[str, Any]:
        rng = random.Random(f"{self.spec.seed}:audit:{conversation['session']}")
        person = self._by_id[user_id]
        record_id = _guid(3, abs(hash(conversation["session"])) % 10**9)
        tools = rng.sample(_TOOLS, rng.randrange(1, 4))
        return {
            "id": record_id,
            "userId": user_id,
            "userPrincipalName": person["userPrincipalName"],
            "createdDateTime": _iso(at),
            "auditData": {
                "Id": record_id,
                "OrganizationId": TENANT_ID,
                "Workload": "Copilot",
                "CreationTime": _iso(at),
                "UserId": person["userPrincipalName"],
                "UserKey": user_id,
                "Operation": "CopilotInteraction",
                "AgentName": "Cowork",
                "AppIdentity": "Copilot.M365Copilot.CoworkChat",
                "CopilotEventData": {
                    "ThreadId": conversation["session"],
                    "AppHost": "CoworkChat",
                    "Messages": [{"Id": message["id"], "isPrompt": message["interactionType"] == "userPrompt"}
                                 for message in conversation["messages"]],
                    "AISystemPlugin": [
                        {"Name": name, "Id": name} for name in tools
                    ],
                    "ModelTransparencyDetails": [
                        {"ModelName": rng.choice(_MODELS)}
                    ],
                    "AccessedResources": _accessed_resources(rng),
                },
            },
        }


def _accessed_resources(rng: random.Random) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [
        {"Type": "websearchquery", "Name": "site safety requirements"},
    ]
    for n in range(rng.randrange(0, 3)):
        out.append(
            {
                "Type": "File",
                "Name": f"maintenance-summary-{n}.docx",
                "Id": f"file-{n}",
            }
        )
    if rng.random() < 0.3:
        out.append({"Type": "ApprovalRequested", "Name": "send_email"})
        out.append({"Type": "ApprovalGrantedOnce", "Name": "send_email"})
    return out


def _around(rng: random.Random, mean: float) -> int:
    """A small whole number averaging ``mean``.

    Real usage is uneven — some people have one conversation, some have four —
    so this spreads by one either side. The spread averages zero, so the totals
    still come out at the configured mean.
    """
    whole = int(mean)
    count = whole + (1 if rng.random() < mean - whole else 0)
    count += rng.choice((-1, 0, 0, 1))
    return max(0, count)


def _days(since: datetime, until: datetime) -> Iterator[datetime]:
    day = since.astimezone(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    end = until.astimezone(timezone.utc)
    while day <= end:
        yield day
        day += timedelta(days=1)


def _message_id(at: datetime) -> str:
    """Graph's message ids are millisecond timestamps — never unique on their
    own, which is why messages are keyed on (conversation, message)."""
    return str(int(at.timestamp() * 1000))


def _iso(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")
