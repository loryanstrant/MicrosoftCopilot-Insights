"""Audit retention is a metadata projection, not a wording-length detector."""
from copy import deepcopy
import json

import pytest

from shared.prompt_only import PromptOnlyViolation, long_text_fields, retained_envelopes, strip_audit_text
from shared.usage_facts import extract
from worker.audit import summarise_audit, transform_audit_record

CANARY = "FICTIONAL_REPLY_CANARY"


def envelope():
    return {
        "id": "fictional-record",
        "userId": "fictional-account",
        "userPrincipalName": "operator@strantheavy.example",
        "createdDateTime": "2026-12-01T02:00:00Z",
        "operation": "CopilotInteraction",
        "auditData": {
            "Id": "fictional-record",
            "OrganizationId": "fictional-tenant",
            "UserKey": "fictional-account",
            "UserId": "operator@strantheavy.example",
            "CreationTime": "2026-12-01T02:00:00Z",
            "Operation": "CopilotInteraction",
            "Workload": "Copilot",
            "AppIdentity": "Copilot.M365Copilot.Cowork",
            "AgentName": "Cowork",
            "AgentId": "fictional-agent",
            "AgentVersion": "1",
            "CopilotEventData": {
                "ThreadId": "fictional-thread",
                "AppHost": "Cowork",
                "Messages": [
                    {"Id": "fictional-prompt", "isPrompt": True},
                    {"Id": "fictional-other", "isPrompt": False},
                ],
                "AISystemPlugin": [{"Id": "Bash", "Name": "Bash"}],
                "ModelTransparencyDetails": [
                    {"ModelName": "fictional-model", "ModelProviderName": "fictional-provider"},
                ],
                "AccessedResources": [
                    {"Id": "file-1", "Name": "output/Brief.docx", "Type": "File"},
                    {"Name": "outlook/SendEmailWithAttachments", "Type": "approvalRequested"},
                ],
            },
        },
    }


@pytest.mark.parametrize("wording", [CANARY, CANARY * 30])
@pytest.mark.parametrize("key", ["body", "response", "UnknownPayload", CANARY])
def test_unknown_wording_never_survives_regardless_of_length(key, wording):
    raw = envelope()
    raw[key] = wording
    raw["auditData"][key] = wording
    raw["auditData"]["CopilotEventData"][key] = wording
    cleaned, counts = strip_audit_text(raw)
    assert CANARY not in json.dumps(cleaned)
    assert CANARY not in json.dumps(counts)
    assert cleaned == envelope()
    assert sum(counts.values()) == 3


@pytest.mark.parametrize("array", ["Messages", "AISystemPlugin", "AccessedResources", "ModelTransparencyDetails"])
def test_unknown_nested_objects_and_free_text_array_members_are_removed(array):
    raw = envelope()
    items = raw["auditData"]["CopilotEventData"][array]
    items[0]["UnknownPayload"] = {"name": CANARY, "items": [CANARY]}
    items.extend([CANARY, None, 1, [CANARY]])
    cleaned, counts = strip_audit_text(raw)
    assert CANARY not in json.dumps(cleaned)
    assert counts["invalid_metadata_item"] == 4
    assert cleaned == envelope()


@pytest.mark.parametrize("value", [{"Name": CANARY}, [CANARY], True, 123])
def test_metadata_string_slots_reject_other_types(value):
    raw = envelope()
    raw["auditData"]["CopilotEventData"]["AISystemPlugin"][0]["Name"] = value
    cleaned, _ = strip_audit_text(raw)
    plugin = cleaned["auditData"]["CopilotEventData"]["AISystemPlugin"][0]
    assert "Name" not in plugin
    assert plugin["Id"] == "Bash"
    assert CANARY not in json.dumps(cleaned)


@pytest.mark.parametrize("flag", [1, 0, "true", "false", {}, []])
def test_prompt_flags_require_a_literal_boolean(flag):
    raw = envelope()
    raw["auditData"]["CopilotEventData"]["Messages"] = [{"Id": "fictional-prompt", "isPrompt": flag}]
    cleaned, _ = strip_audit_text(raw)
    item = cleaned["auditData"]["CopilotEventData"]["Messages"][0]
    assert "isPrompt" not in item
    candidates = extract("audit", cleaned, tenant_id="fictional-tenant", account_id="fictional-account")
    assert all(row["kind"] != "prompt" for row in candidates)


def test_contradictory_flags_and_message_thread_are_preserved_for_quarantine():
    raw = envelope()
    item = raw["auditData"]["CopilotEventData"]["Messages"][0]
    item.update(isResponse=True, ThreadId="different-fictional-thread")
    cleaned, _ = strip_audit_text(raw)
    assert cleaned == raw
    candidates = extract("audit", cleaned, tenant_id="fictional-tenant", account_id="fictional-account")
    assert candidates[0]["reason"] == "thread_conflict"
    del item["ThreadId"]
    cleaned, _ = strip_audit_text(raw)
    candidates = extract("audit", cleaned, tenant_id="fictional-tenant", account_id="fictional-account")
    assert candidates[0]["reason"] == "contradictory_prompt_flags"


def test_long_file_urls_are_metadata_not_discarded_wording():
    raw = envelope()
    url = "https://files.strantheavy.example/" + "folder/" * 80 + "brief.docx"
    raw["auditData"]["CopilotEventData"]["AccessedResources"].append(
        {"Name": url, "Id": url, "Type": "File"},
    )
    cleaned, counts = strip_audit_text(raw)
    assert cleaned == raw
    assert counts == {}


def test_projection_does_not_mutate_input_and_is_idempotent():
    raw = envelope()
    raw["auditData"]["CopilotEventData"]["UnknownPayload"] = CANARY
    before = deepcopy(raw)
    cleaned, _ = strip_audit_text(raw)
    repeated, counts = strip_audit_text(cleaned)
    assert raw == before
    assert repeated == cleaned
    assert counts == {}


def test_nested_event_and_audit_forms_use_the_same_projection():
    raw = envelope()
    raw["auditData"]["CopilotEventData"]["UnknownPayload"] = CANARY
    whole, _ = strip_audit_text(raw)
    audit, _ = strip_audit_text(raw["auditData"], scope="audit")
    event, _ = strip_audit_text(raw["auditData"]["CopilotEventData"], scope="event")
    assert audit == whole["auditData"]
    assert event == audit["CopilotEventData"]


def test_valid_metadata_keeps_identity_scope_attribution_and_enrichment():
    raw = envelope()
    cleaned, counts = strip_audit_text(raw)
    assert cleaned == raw
    assert counts == {}
    assert transform_audit_record(cleaned) == transform_audit_record(raw)
    before = raw["auditData"]["CopilotEventData"]
    after = cleaned["auditData"]["CopilotEventData"]
    assert summarise_audit("fictional-thread", [after]) == summarise_audit("fictional-thread", [before])
    args = {"tenant_id": "fictional-tenant", "account_id": "fictional-account"}
    assert extract("audit", cleaned, **args) == extract("audit", raw, **args)


@pytest.mark.parametrize("payload", [None, "invalid", [CANARY], 1])
def test_invalid_audit_root_fails_closed(payload):
    cleaned, counts = strip_audit_text(payload)
    assert cleaned == {}
    assert counts == {"invalid_audit_payload": 1}


def test_odata_annotations_are_discarded_without_changing_metadata():
    raw = envelope()
    raw["@odata.type"] = "fictional-envelope"
    event = raw["auditData"]["CopilotEventData"]
    event["@odata.type"] = "fictional-event"
    event["AISystemPlugin"][0]["Id@odata.type"] = "fictional-id-type"
    cleaned, _ = strip_audit_text(raw)
    assert cleaned == envelope()


def test_history_prompt_wording_is_preserved_and_nested_response_dropped():
    prompt = {
        "id": "fictional-prompt", "sessionId": "fictional-thread",
        "interactionType": "userPrompt", "body": {"content": "Prepare a maintenance brief."},
        "related": [{"interactionType": "aiResponse", "body": {"content": CANARY}}],
    }
    reply = {"interactionType": "aiResponse", "body": {"content": CANARY}}
    original = deepcopy(prompt)
    cleaned = retained_envelopes([prompt, reply])
    assert len(cleaned) == 1
    assert cleaned[0]["body"] == prompt["body"]
    assert cleaned[0]["id"] == prompt["id"]
    assert CANARY not in json.dumps(cleaned)
    assert prompt == original


def test_bare_audit_identity_without_event_is_preserved():
    raw = {"Id": "fictional-record", "OrganizationId": "fictional-tenant", "AppIdentity": "Copilot.M365Copilot.Cowork"}
    assert strip_audit_text(raw, scope="audit") == (raw, {})


def test_diagnostic_inspection_never_echoes_arbitrary_field_names():
    counts = long_text_fields({CANARY: CANARY * 30})
    assert CANARY not in json.dumps(counts)
    assert counts == {"unrecognised_field": 1}


@pytest.mark.parametrize("extra", [{"Id": CANARY}, {"auditData": {"Id": CANARY}}, {"CopilotEventData": {"ThreadId": CANARY}}])
def test_cross_schema_keys_cannot_change_bare_event_projection(extra):
    event = envelope()["auditData"]["CopilotEventData"]
    dirty = {**event, **extra}
    cleaned, counts = strip_audit_text(dirty, scope="event")
    wrapped = envelope()
    wrapped["auditData"]["CopilotEventData"] = dirty
    whole, _ = strip_audit_text(wrapped)
    assert cleaned == event
    assert cleaned == whole["auditData"]["CopilotEventData"]
    assert CANARY not in json.dumps(cleaned)
    assert sum(counts.values()) == 1


def test_unknown_scope_is_refused_without_echoing_input():
    with pytest.raises(ValueError, match="^Unknown audit metadata scope$"):
        strip_audit_text(envelope(), scope=CANARY)


def test_a_users_own_body_is_opaque_even_when_it_quotes_response_shapes():
    body = {"content": {"role": "assistant", "response_text": "A quotation the person supplied."}}
    prompt = {"interactionType": "userPrompt", "body": body}
    assert retained_envelopes([prompt])[0]["body"] == body


@pytest.mark.parametrize("side", [{"response_text": "fictional reply"}, {"related": {"role": "assistant", "content": "fictional reply"}}])
def test_unmarked_response_metadata_is_refused_by_the_collection_boundary(side):
    prompt = {"interactionType": "userPrompt", "body": {"content": "The person's request."}, **side}
    with pytest.raises(PromptOnlyViolation):
        retained_envelopes([prompt])


@pytest.mark.parametrize("key", ["reply", "reply_text", "replyBody"])
@pytest.mark.parametrize("nested", [False, True])
def test_reply_side_fields_are_refused_without_changing_user_prompt_bodies(key, nested):
    from worker.transforms import transform_message

    body = {"content": "The person's request.", key: "A quotation supplied by the person."}
    prompt = {"id": "fictional-prompt", "sessionId": "fictional-thread",
              "interactionType": "userPrompt", "body": body}
    assert retained_envelopes([prompt])[0]["body"] == body
    before = deepcopy(prompt)
    side = {key: CANARY}
    prompt.update({"related": side} if nested else side)
    with pytest.raises(PromptOnlyViolation):
        retained_envelopes([prompt])
    with pytest.raises(PromptOnlyViolation):
        transform_message(prompt, "fictional-account")
    assert prompt["body"] == before["body"]
