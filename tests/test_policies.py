"""Spending policies, their caps, and who they apply to (phase 8b).

Offline, like every other test in this phase: a hand-written fake stands in for
Graph, logs every call it is asked to make, and nothing here reaches the network.
The call log is the point of several of these tests — "membership is read per
group, never per person" is a claim about *which requests happen*, and the only
honest way to pin it is to count them.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select

from api import metrics
from shared.db import SessionLocal
from shared.models import (
    AppConfig,
    CreditPolicyGroup,
    CreditPolicyGroupMember,
    CreditPolicyGroupSync,
    CreditPolicyService,
    CreditSpendingPolicy,
    JobRun,
)
from worker import policies
from worker.graph import GraphError

NOW = datetime(2026, 11, 21, 6, 0, tzinfo=timezone.utc)

SELECTED_GROUPS = "#microsoft.graph.selectedGroupsSpendingPolicy"
ALL_USERS = "#microsoft.graph.allUsersSpendingPolicy"


def _limited(value: float) -> dict[str, Any]:
    return {
        "@odata.type": "#microsoft.graph.limitedCostManagementQuantity",
        "unit": "copilotCredit",
        "value": value,
    }


def _unlimited() -> dict[str, Any]:
    return {
        "@odata.type": "#microsoft.graph.unlimitedCostManagementQuantity",
        "unit": "copilotCredit",
    }


def _policy(
    policy_id: str = "policy-finance",
    *,
    odata_type: str = SELECTED_GROUPS,
    name: str = "Finance credit cap",
    period: dict[str, Any] | None = None,
    per_user: dict[str, Any] | None = None,
    etag: str = 'W/"1"',
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "@odata.type": odata_type,
        "@odata.etag": etag,
        "id": policy_id,
        "displayName": name,
        "status": "active",
        # A single string despite the plural name, as measured.
        "billingMethods": "prepaid",
        "createdDateTime": "2026-10-01T00:00:00Z",
        "lastModifiedDateTime": "2026-11-01T00:00:00Z",
        "periodLimit": period if period is not None else _limited(5000.0),
        "perUserLimit": per_user if per_user is not None else _unlimited(),
    }
    return row


#: One recipient, as the provider actually sends it: a whole directory record.
#: Only the id is wanted.
FAT_RECIPIENT = {
    "id": "user-cfo",
    "displayName": "Strant Heavy Industries CFO",
    "userPrincipalName": "cfo@strantheavy.example",
    "mail": "cfo@strantheavy.example",
    "proxyAddresses": ["SMTP:cfo@strantheavy.example", "smtp:finance@strantheavy.example"],
    "businessPhones": ["+61 3 5550 0000"],
    "officeLocation": "Dandenong",
}


class FakeGraph:
    """A stand-in for the paced Graph client, with a log of every call."""

    def __init__(
        self,
        *,
        policies: list[dict[str, Any]] | None = None,
        services: dict[str, list[dict[str, Any]]] | None = None,
        thresholds: dict[str, dict[str, Any]] | None = None,
        recipients: dict[str, list[dict[str, Any]]] | None = None,
        groups: dict[str, list[str]] | None = None,
        members: dict[str, list[str]] | None = None,
        changed: dict[str, list[dict[str, Any]]] | None = None,
        names: dict[str, str] | None = None,
        fail: set[str] | None = None,
        refuse_delta: set[str] | None = None,
    ) -> None:
        self.policies = policies if policies is not None else [_policy()]
        self.services = services or {}
        self.thresholds = thresholds or {}
        self.recipients = recipients or {}
        self.groups = groups or {}
        self.members = members or {}
        # What a delta call returns when it is given a stored link. Empty means
        # "nothing changed".
        self.changed = changed or {}
        self.names = names or {}
        self.fail = fail or set()
        # Groups whose stored link the client refuses, as the real one refuses a
        # link that no longer points at Graph: nothing read, no link back.
        self.refuse_delta = refuse_delta or set()
        self.calls: list[tuple[str, str]] = []

    def _check(self, kind: str, key: str) -> None:
        self.calls.append((kind, key))
        if kind in self.fail:
            raise GraphError(f"Graph 403: {kind} forbidden", status_code=403, code="forbidden")

    async def iter_spending_policies(self):
        self._check("policies", "-")
        for row in self.policies:
            yield row

    async def iter_policy_service_settings(self, policy_id: str):
        self._check("services", policy_id)
        for row in self.services.get(policy_id, []):
            yield row

    async def get_policy_email_thresholds(self, policy_id: str) -> dict[str, Any]:
        self._check("thresholds", policy_id)
        return self.thresholds.get(policy_id, {})

    async def iter_policy_threshold_recipients(self, policy_id: str):
        self._check("recipients", policy_id)
        for row in self.recipients.get(policy_id, []):
            yield row

    async def iter_policy_assigned_group_ids(self, policy_id: str):
        self._check("groups", policy_id)
        for group_id in self.groups.get(policy_id, []):
            yield group_id

    async def iter_group_transitive_users(self, group_id: str, **_kwargs: Any):
        self._check("members", group_id)
        for user_id in self.members.get(group_id, []):
            yield user_id

    async def get_group_member_delta(
        self, group_id: str, *, delta_link: str | None = None, **_kwargs: Any
    ) -> tuple[list[dict[str, Any]], str | None]:
        self._check("delta", group_id)
        if delta_link is None:
            return [], f"https://graph.microsoft.com/beta/groups/delta?$deltatoken={group_id}"
        if group_id in self.refuse_delta:
            return [], None
        return list(self.changed.get(group_id, [])), delta_link

    async def get_group(self, group_id: str) -> dict[str, Any] | None:
        self._check("group", group_id)
        name = self.names.get(group_id)
        return {"id": group_id, "displayName": name} if name else {"id": group_id}

    async def aclose(self) -> None:
        pass


async def _configured(session) -> None:
    session.add(
        AppConfig(
            id=1, tenant_id="tenant", client_id="client", client_secret_encrypted="encrypted"
        )
    )
    await session.commit()


async def _run(client: FakeGraph, *, now: datetime = NOW, **kwargs: Any) -> dict[str, Any]:
    return await policies.collect_policies(SessionLocal, client=client, now=now, **kwargs)


async def _run_rows(session) -> list[dict[str, Any]]:
    """What Run history would put on the screen for the runs so far."""
    session.expire_all()
    return await metrics.run_history(session)


def _reads(client: FakeGraph, kind: str) -> list[str]:
    return [key for call_kind, key in client.calls if call_kind == kind]


# --- what gets stored --------------------------------------------------------
async def test_both_policy_types_are_stored_with_their_type_verbatim(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[
            _policy("policy-finance", odata_type=SELECTED_GROUPS),
            _policy("policy-everyone", odata_type=ALL_USERS, name="Everyone"),
        ],
        groups={"policy-finance": ["group-finance"]},
        members={"group-finance": ["user-1"]},
    )
    stats = await _run(client)

    rows = {
        row.policy_id: row
        for row in (await session.execute(select(CreditSpendingPolicy))).scalars()
    }
    assert rows["policy-finance"].odata_type == SELECTED_GROUPS
    assert rows["policy-finance"].audience == "selected_groups"
    assert rows["policy-everyone"].odata_type == ALL_USERS
    assert rows["policy-everyone"].audience == "all_users"
    assert rows["policy-everyone"].display_name == "Everyone"
    assert rows["policy-finance"].billing_methods == "prepaid"
    assert stats["all_users_policies"] == 1
    assert stats["selected_groups_policies"] == 1


async def test_an_all_users_policy_is_never_asked_for_assigned_groups(session) -> None:
    await _configured(session)
    client = FakeGraph(policies=[_policy("policy-everyone", odata_type=ALL_USERS)])
    await _run(client)

    # The provider answers 404 to that question, which is it saying the question
    # does not apply. Not asking is cheaper and just as correct.
    assert _reads(client, "groups") == []


async def test_a_limit_of_zero_is_not_unlimited(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[
            _policy("policy-zero", period=_limited(0.0), per_user=_limited(0.0)),
        ],
    )
    await _run(client)

    row = (await session.execute(select(CreditSpendingPolicy))).scalars().one()
    assert row.period_limit_value == 0.0
    assert row.period_limit_unlimited is False
    assert row.per_user_limit_value == 0.0
    assert row.per_user_limit_unlimited is False
    assert row.partial is False


async def test_an_unlimited_limit_carries_no_value(session) -> None:
    await _configured(session)
    client = FakeGraph(policies=[_policy("policy-open", per_user=_unlimited())])
    await _run(client)

    row = (await session.execute(select(CreditSpendingPolicy))).scalars().one()
    assert row.per_user_limit_unlimited is True
    assert row.per_user_limit_value is None
    assert row.per_user_limit_type == "#microsoft.graph.unlimitedCostManagementQuantity"
    # The limited one beside it still has its value.
    assert row.period_limit_unlimited is False
    assert row.period_limit_value == 5000.0


async def test_an_unrecognised_limit_shape_is_stored_and_not_read_as_a_cap(session) -> None:
    await _configured(session)
    odd = {"@odata.type": "#microsoft.graph.someNewQuantity", "unit": "copilotCredit", "value": 9.0}
    client = FakeGraph(policies=[_policy("policy-new", period=odd)])
    await _run(client)

    row = (await session.execute(select(CreditSpendingPolicy))).scalars().one()
    assert row.period_limit_type == "#microsoft.graph.someNewQuantity"
    assert row.period_limit_unlimited is None
    assert row.partial is True
    assert "has not seen" in (row.note or "")
    # The number is kept exactly as it arrived, and the tri-state is what gates
    # it: nothing may read the value as a cap without first seeing that
    # ``period_limit_unlimited`` is NULL.
    assert row.period_limit_value == 9.0


async def test_an_unrecognised_policy_type_does_not_get_an_audience_guessed(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-new", odata_type="#microsoft.graph.someNewSpendingPolicy")]
    )
    stats = await _run(client)

    row = (await session.execute(select(CreditSpendingPolicy))).scalars().one()
    assert row.odata_type == "#microsoft.graph.someNewSpendingPolicy"
    assert row.audience is None
    assert row.partial is True
    assert stats["unrecognised_policy_types"] == 1


async def test_alert_recipients_are_stored_as_ids_only(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        thresholds={
            "policy-finance": {
                "isEnabled": True,
                "thresholds": [
                    {"@odata.type": "#microsoft.graph.percentageThreshold", "value": 80.0}
                ],
            }
        },
        recipients={"policy-finance": [FAT_RECIPIENT]},
        groups={"policy-finance": []},
    )
    await _run(client)

    row = (await session.execute(select(CreditSpendingPolicy))).scalars().one()
    assert row.email_alerts_enabled is True
    assert row.email_thresholds == [
        {"type": "#microsoft.graph.percentageThreshold", "value": 80.0}
    ]
    # The id, and nothing else the provider volunteered.
    assert row.email_recipient_ids == ["user-cfo"]


async def test_no_thresholds_is_an_empty_list_not_a_blank(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        thresholds={"policy-finance": {"isEnabled": False, "thresholds": []}},
        groups={"policy-finance": []},
    )
    await _run(client)

    row = (await session.execute(select(CreditSpendingPolicy))).scalars().one()
    assert row.email_alerts_enabled is False
    # The provider said there are none. That is different from not having asked.
    assert row.email_thresholds == []


async def test_service_state_is_stored_and_never_interpreted(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        services={
            "policy-finance": [
                {
                    "serviceId": "cowork",
                    # A value this product has never seen. Presence is what says
                    # the policy governs the service; the string is not read.
                    "state": "somethingNobodyHasDocumented",
                    "parentStatus": "active",
                    "parentEtag": 'W/"1"',
                }
            ]
        },
        groups={"policy-finance": ["group-finance"]},
        members={"group-finance": ["user-1"]},
    )
    await _run(client)

    row = (await session.execute(select(CreditPolicyService))).scalars().one()
    assert row.state == "somethingNobodyHasDocumented"

    match = await policies.policy_for_user(session, "user-1", service_id="cowork")
    assert match.policy_ids == ("policy-finance",)
    assert match.basis == "selected_groups"


# --- membership: per group, never per person ---------------------------------
async def test_membership_is_read_per_group_never_per_person(session) -> None:
    await _configured(session)
    people = {
        "group-finance": [f"user-{i}" for i in range(400)],
        "group-engineering": [f"user-{i}" for i in range(400, 800)],
        "group-field": [f"user-{i}" for i in range(800, 1200)],
    }
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        groups={"policy-finance": list(people)},
        members=people,
    )
    stats = await _run(client)

    # Three groups, three member reads — not 1,200.
    assert _reads(client, "members") == [
        "group-engineering",
        "group-field",
        "group-finance",
    ]
    assert len(_reads(client, "members")) == len(people)
    assert stats["member_rows"] == 1200
    stored = await session.scalar(select(func.count()).select_from(CreditPolicyGroupMember))
    assert stored == 1200


async def test_a_group_that_did_not_change_costs_no_member_read(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        groups={"policy-finance": ["group-finance", "group-engineering"]},
        members={"group-finance": ["user-1"], "group-engineering": ["user-2"]},
    )
    await _run(client)
    assert sorted(_reads(client, "members")) == ["group-engineering", "group-finance"]

    client.calls.clear()
    stats = await _run(client, now=NOW + timedelta(hours=1))

    # The delta said nothing changed, so neither group's membership was re-read.
    assert _reads(client, "members") == []
    assert stats["groups_unchanged"] == 2
    assert stats["groups_read_in_full"] == 0
    # And the membership is still there.
    stored = await session.scalar(select(func.count()).select_from(CreditPolicyGroupMember))
    assert stored == 2


async def test_a_changed_group_is_re_read_in_full(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        groups={"policy-finance": ["group-finance", "group-engineering"]},
        members={"group-finance": ["user-1"], "group-engineering": ["user-2"]},
    )
    await _run(client)

    # Somebody joined the finance group. The delta reports the direct change; the
    # collector answers it with a full transitive read, which is what catches
    # anybody inside a nested group too.
    client.changed = {"group-finance": [{"id": "group-finance", "members@delta": [{"id": "user-9"}]}]}
    client.members["group-finance"] = ["user-1", "user-9", "user-10"]
    client.calls.clear()
    stats = await _run(client, now=NOW + timedelta(hours=1))

    assert _reads(client, "members") == ["group-finance"]
    assert stats["groups_read_in_full"] == 1
    assert stats["groups_unchanged"] == 1
    members = set(
        (
            await session.execute(
                select(CreditPolicyGroupMember.user_id).where(
                    CreditPolicyGroupMember.group_id == "group-finance"
                )
            )
        ).scalars()
    )
    assert members == {"user-1", "user-9", "user-10"}


async def test_somebody_who_left_the_group_stops_being_covered(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        groups={"policy-finance": ["group-finance"]},
        members={"group-finance": ["user-1", "user-2"]},
    )
    await _run(client)

    client.changed = {"group-finance": [{"id": "group-finance", "members@delta": [{"id": "user-2", "@removed": {"reason": "deleted"}}]}]}
    client.members["group-finance"] = ["user-1"]
    await _run(client, now=NOW + timedelta(hours=1))

    match = await policies.policy_for_user(session, "user-2")
    assert match.basis == "none"


async def test_a_delta_link_is_taken_before_the_first_member_read(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        groups={"policy-finance": ["group-finance"]},
        members={"group-finance": ["user-1"]},
    )
    await _run(client)

    kinds = [kind for kind, _key in client.calls if kind in {"delta", "members"}]
    # Asking for the link first means a change landing mid-read is replayed next
    # run rather than lost.
    assert kinds == ["delta", "members"]
    sync = (await session.execute(select(CreditPolicyGroupSync))).scalars().one()
    assert sync.delta_link is not None
    assert sync.members == 1
    assert sync.complete is True


async def test_a_refused_delta_link_does_not_freeze_the_membership(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        groups={"policy-finance": ["group-finance"]},
        members={"group-finance": ["user-1"]},
    )
    await _run(client)

    # From here on the stored link is refused, which is what the real client
    # does with a link that no longer points at Graph. Somebody joins while it
    # is being refused.
    client.refuse_delta = {"group-finance"}
    client.members["group-finance"] = ["user-1", "user-2"]
    client.calls.clear()
    await _run(client, now=NOW + timedelta(hours=1))

    # Nothing read is not nothing changed: the group is read in full and gets a
    # usable link again, so its membership cannot quietly freeze.
    assert _reads(client, "members") == ["group-finance"]
    match = await policies.policy_for_user(session, "user-2")
    assert match.policy_ids == ("policy-finance",)
    sync = (await session.execute(select(CreditPolicyGroupSync))).scalars().one()
    assert sync.delta_link is not None
    assert sync.members == 2


async def test_a_member_walk_cut_off_at_its_limit_is_not_called_complete(
    session, monkeypatch
) -> None:
    await _configured(session)
    monkeypatch.setattr(policies, "MEMBER_WALK_BOUND", 3)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        groups={"policy-finance": ["group-finance"]},
        # Three rows came back and one is a repeat. The walk still reached its
        # limit, so the list is short even though only two people are stored.
        members={"group-finance": ["user-1", "user-2", "user-1"]},
    )
    await _run(client)

    sync = (await session.execute(select(CreditPolicyGroupSync))).scalars().one()
    assert sync.members == 2
    assert sync.complete is False
    assert "page limit" in (sync.note or "")


async def test_a_group_no_policy_points_at_is_forgotten(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        groups={"policy-finance": ["group-finance", "group-engineering"]},
        members={"group-finance": ["user-1"], "group-engineering": ["user-2"]},
    )
    await _run(client)

    client.groups = {"policy-finance": ["group-finance"]}
    await _run(client, now=NOW + timedelta(hours=1), full=True)

    remaining = set(
        (await session.execute(select(CreditPolicyGroupMember.group_id))).scalars()
    )
    assert remaining == {"group-finance"}
    match = await policies.policy_for_user(session, "user-2")
    assert match.basis == "none"


# --- which policy applies to a person ----------------------------------------
async def test_no_policy_is_a_stated_answer(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        groups={"policy-finance": ["group-finance"]},
        members={"group-finance": ["user-1"]},
    )
    await _run(client)

    match = await policies.policy_for_user(session, "user-nobody")
    assert match.basis == "none"
    assert match.policy_ids == ()
    assert match.ambiguous is False
    # Words, not a blank: the page has something to print.
    assert "no spending policy covers this person" in match.detail.lower()


async def test_somebody_in_no_group_falls_to_the_all_users_policy(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[
            _policy("policy-finance"),
            _policy("policy-everyone", odata_type=ALL_USERS, name="Everyone"),
        ],
        groups={"policy-finance": ["group-finance"]},
        members={"group-finance": ["user-1"]},
    )
    await _run(client)

    outsider = await policies.policy_for_user(session, "user-nobody")
    assert outsider.basis == "all_users"
    assert outsider.policy_ids == ("policy-everyone",)
    assert "Everyone" in outsider.detail

    # Being in a policy group beats the all-users policy.
    insider = await policies.policy_for_user(session, "user-1")
    assert insider.basis == "selected_groups"
    assert insider.policy_ids == ("policy-finance",)


async def test_two_policies_covering_one_person_are_called_ambiguous(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[
            _policy("policy-finance", name="Finance credit cap"),
            _policy("policy-wider", name="Whole-company cap"),
        ],
        groups={"policy-finance": ["group-finance"], "policy-wider": ["group-everyone"]},
        members={"group-finance": ["user-1"], "group-everyone": ["user-1", "user-2"]},
    )
    await _run(client)

    match = await policies.policy_for_user(session, "user-1")
    assert match.basis == "selected_groups"
    assert match.policy_ids == ("policy-finance", "policy-wider")
    assert match.ambiguous is True
    assert "does not publish which one takes precedence" in match.detail


async def test_a_service_filter_only_matches_policies_that_govern_it(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        services={"policy-finance": [{"serviceId": "cowork", "state": "enabled"}]},
        groups={"policy-finance": ["group-finance"]},
        members={"group-finance": ["user-1"]},
    )
    await _run(client)

    assert (await policies.policy_for_user(session, "user-1", service_id="cowork")).basis == (
        "selected_groups"
    )
    other = await policies.policy_for_user(session, "user-1", service_id="researcher")
    assert other.basis == "none"
    assert "researcher" in other.detail


# --- failure, and what it must not destroy -----------------------------------
async def test_a_failed_list_read_retires_nothing(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        groups={"policy-finance": ["group-finance"]},
        members={"group-finance": ["user-1"]},
    )
    await _run(client)

    client.fail = {"policies"}
    stats = await _run(client, now=NOW + timedelta(hours=1))

    assert "errors" in stats
    # The cap is still there. A transport failure is not a deleted policy.
    row = (await session.execute(select(CreditSpendingPolicy))).scalars().one()
    assert row.policy_id == "policy-finance"
    assert (await policies.policy_for_user(session, "user-1")).basis == "selected_groups"
    runs = [
        run.status
        for run in (await session.execute(select(JobRun).order_by(JobRun.id))).scalars()
    ]
    # ``failed``, not ``partial``: the list read is the one everything else hangs
    # off, so a run that was refused it learned nothing this time.
    assert runs == ["success", "failed"]


async def test_a_policy_deleted_in_the_tenant_is_removed(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance"), _policy("policy-old", name="Last year")],
        groups={"policy-finance": ["group-finance"], "policy-old": ["group-old"]},
        members={"group-finance": ["user-1"], "group-old": ["user-2"]},
    )
    await _run(client)

    client.policies = [_policy("policy-finance")]
    stats = await _run(client, now=NOW + timedelta(hours=1), full=True)

    assert stats["policies_removed"] == 1
    left = set((await session.execute(select(CreditSpendingPolicy.policy_id))).scalars())
    assert left == {"policy-finance"}
    assert set((await session.execute(select(CreditPolicyGroup.policy_id))).scalars()) == {
        "policy-finance"
    }


async def test_a_failed_membership_read_keeps_what_was_stored(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        groups={"policy-finance": ["group-finance"]},
        members={"group-finance": ["user-1"]},
    )
    await _run(client)

    client.fail = {"members"}
    stats = await _run(client, now=NOW + timedelta(hours=1), full=True)

    assert "errors" in stats
    assert (await policies.policy_for_user(session, "user-1")).basis == "selected_groups"
    sync = (await session.execute(select(CreditPolicyGroupSync))).scalars().one()
    assert sync.error is not None
    assert "older than this run" in (sync.note or "")


async def test_a_failed_alert_read_does_not_blank_the_alert_settings(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        thresholds={"policy-finance": {"isEnabled": True, "thresholds": []}},
        recipients={"policy-finance": [FAT_RECIPIENT]},
        groups={"policy-finance": []},
    )
    await _run(client)

    client.fail = {"recipients"}
    await _run(client, now=NOW + timedelta(hours=1), full=True)

    row = (await session.execute(select(CreditSpendingPolicy))).scalars().one()
    # Still what was read last time, not NULL.
    assert row.email_recipient_ids == ["user-cfo"]
    assert row.email_alerts_enabled is True
    assert row.partial is True


async def test_an_expired_delta_link_is_dropped_and_the_group_read_in_full(session) -> None:
    await _configured(session)

    class ExpiredDelta(FakeGraph):
        async def get_group_member_delta(self, group_id, *, delta_link=None, **_kwargs):
            self.calls.append(("delta", group_id))
            if delta_link is None:
                return [], f"link-{group_id}"
            raise GraphError("Graph 410: resync required", status_code=410, code="resyncRequired")

    client = ExpiredDelta(
        policies=[_policy("policy-finance")],
        groups={"policy-finance": ["group-finance"]},
        members={"group-finance": ["user-1"]},
    )
    await _run(client)
    client.calls.clear()
    stats = await _run(client, now=NOW + timedelta(hours=1))

    # The token was too old to continue from, so the membership was read in full
    # and a fresh link taken.
    assert _reads(client, "members") == ["group-finance"]
    assert stats["groups_read_in_full"] == 1
    sync = (await session.execute(select(CreditPolicyGroupSync))).scalars().one()
    assert sync.delta_link == "link-group-finance"


# --- the run itself ----------------------------------------------------------
async def test_a_clean_run_is_recorded_as_a_success(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        groups={"policy-finance": ["group-finance"]},
        members={"group-finance": ["user-1"]},
    )
    stats = await _run(client)

    run = (await session.execute(select(JobRun))).scalars().one()
    assert run.job_name == "policies"
    assert run.status == "success"
    assert run.finished_at is not None
    assert run.stats["policies"] == 1
    assert stats["full_sweep"] is True


async def test_nothing_is_read_without_credentials() -> None:
    client = FakeGraph()
    stats = await _run(client)

    assert stats == {"skipped": "Graph credentials are not configured."}
    assert client.calls == []


async def test_an_unchanged_policy_does_not_re_read_its_sub_resources(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        services={"policy-finance": [{"serviceId": "cowork", "state": "enabled"}]},
        groups={"policy-finance": ["group-finance"]},
        members={"group-finance": ["user-1"]},
    )
    await _run(client)

    client.calls.clear()
    await _run(client, now=NOW + timedelta(hours=1))

    # The etag did not change and it is not the daily full sweep, so the four
    # sub-resources are left alone.
    assert _reads(client, "services") == []
    assert _reads(client, "groups") == []
    assert _reads(client, "thresholds") == []
    # The service row the first run stored is still there.
    assert (await session.execute(select(CreditPolicyService))).scalars().one().service_id == "cowork"


async def test_a_changed_etag_re_reads_the_sub_resources(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance", etag='W/"1"')],
        services={"policy-finance": [{"serviceId": "cowork", "state": "enabled"}]},
        groups={"policy-finance": ["group-finance"]},
        members={"group-finance": ["user-1"]},
    )
    await _run(client)

    client.policies = [_policy("policy-finance", etag='W/"2"')]
    client.services = {
        "policy-finance": [
            {"serviceId": "cowork", "state": "enabled"},
            {"serviceId": "researcher", "state": "enabled"},
        ]
    }
    client.calls.clear()
    await _run(client, now=NOW + timedelta(hours=1))

    assert _reads(client, "services") == ["policy-finance"]
    stored = set((await session.execute(select(CreditPolicyService.service_id))).scalars())
    assert stored == {"cowork", "researcher"}


# --- the three things a run can be called ------------------------------------
# "Nothing came back" for this collector means the policy list read failed. The
# caps, the services, the alert settings, the audience and every group
# membership are all reached through the policies that read returns, so if it was
# refused the run learned nothing. If it got through and something further down
# was refused, the caps are on the screen and the run is only partly done. Driven
# through to what Run history shows, like ``tests/test_costs.py`` does for the
# Azure cost collector.
async def test_run_history_says_succeeded_when_nothing_was_refused(session) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        groups={"policy-finance": ["group-finance"]},
        members={"group-finance": ["user-1"]},
    )
    stats = await _run(client)

    assert stats["policy_list_read"] is True
    job = (await session.execute(select(JobRun))).scalars().one()
    assert job.status == "success"
    rows = await _run_rows(session)
    assert [row["state"] for row in rows] == ["succeeded"]
    assert rows[0]["error"] is None


async def test_run_history_says_partly_done_when_only_the_membership_was_refused(
    session,
) -> None:
    await _configured(session)
    client = FakeGraph(
        policies=[_policy("policy-finance")],
        groups={"policy-finance": ["group-finance"]},
        members={"group-finance": ["user-1"]},
        fail={"members"},
    )
    stats = await _run(client)

    # The cap is on the Credits page: the policy, its limits, its services and
    # its assigned group all came back. Only who is *in* that group did not.
    assert stats["policy_list_read"] is True and stats["policies"] == 1
    assert stats["policy_groups"] == 1
    row = (await session.execute(select(CreditSpendingPolicy))).scalars().one()
    assert row.period_limit_value == 5000.0
    job = (await session.execute(select(JobRun))).scalars().one()
    assert job.status == "partial"
    assert job.stats["errors"][0].startswith("transitiveMembers: 403")
    assert job.finished_at is not None
    history = await _run_rows(session)
    assert history[0]["state"] == "partial"
    assert history[0]["error"].startswith("transitiveMembers")


async def test_run_history_says_failed_when_the_policy_list_was_refused(session) -> None:
    await _configured(session)
    client = FakeGraph(policies=[_policy("policy-finance")], fail={"policies"})
    stats = await _run(client)

    # Nothing was reached, because everything is reached through that one read.
    assert stats["policy_list_read"] is False and stats["policies"] == 0
    job = (await session.execute(select(JobRun))).scalars().one()
    assert job.status == "failed"
    history = await _run_rows(session)
    assert history[0]["state"] == "failed"


async def test_a_tenant_with_no_spending_policies_is_a_succeeded_run(session) -> None:
    await _configured(session)
    # Deliberately not "no policies were read means nothing came back": a tenant
    # that has no spending policies has answered the question, completely. The
    # list read is what decides, and it got through.
    stats = await _run(FakeGraph(policies=[]))

    assert stats["policy_list_read"] is True and stats["policies"] == 0
    job = (await session.execute(select(JobRun))).scalars().one()
    assert job.status == "success"
    history = await _run_rows(session)
    assert history[0]["state"] == "succeeded"
