"""App-class and agent lookups for widening collection beyond Cowork (phase 3)."""
from shared.copilot_apps import (
    agent_category,
    agent_fields,
    app_name,
    app_suffix,
    conversation_type,
    is_cowork,
    is_cowork_class,
)


def test_known_app_classes_get_product_names() -> None:
    assert app_name("IPM.SkypeTeams.Message.Copilot.BizChat") == "Copilot Chat"
    assert app_name("IPM.SkypeTeams.Message.Copilot.CoworkChat") == "Cowork"
    assert app_name("IPM.SkypeTeams.Message.Copilot.Word") == "Word"
    assert app_name("IPM.SkypeTeams.Message.Copilot.Forms") == "Forms"


def test_an_unknown_app_class_is_kept_not_dropped() -> None:
    assert app_name("IPM.SkypeTeams.Message.Copilot.Whiteboard") == "Whiteboard"
    assert app_name("Something.Else") == "Something.Else"


def test_missing_app_class() -> None:
    assert app_name(None) == "Unknown"
    assert app_name("") == "Unknown"
    assert app_suffix(None) is None


def test_cowork_is_recognised_by_class() -> None:
    assert is_cowork_class("IPM.SkypeTeams.Message.Copilot.CoworkChat")
    assert not is_cowork_class("IPM.SkypeTeams.Message.Copilot.BizChat")
    assert not is_cowork_class(None)


def test_conversation_type_is_kept_as_graph_writes_it_only_lower_cased() -> None:
    assert conversation_type(" CoworkChat ") == "coworkchat"
    assert conversation_type("appchat") == "appchat"
    assert conversation_type("") is None
    assert conversation_type(None) is None


def test_either_signal_alone_marks_a_cowork_conversation() -> None:
    """A record carrying only one of the two fields is still a Cowork task."""
    assert is_cowork(app_class="IPM.SkypeTeams.Message.Copilot.CoworkChat")
    assert is_cowork(conv_type="coworkchat")
    assert is_cowork(app_class="IPM.SkypeTeams.Message.Copilot.Word",
                     conv_type="coworkchat")
    assert not is_cowork(app_class="IPM.SkypeTeams.Message.Copilot.Word",
                         conv_type="appchat")
    assert not is_cowork()


def _record(audit: dict, ced: dict | None = None) -> dict:
    return {"auditData": {**audit, "CopilotEventData": ced or {}}}


def test_agent_fields_as_seen_live() -> None:
    """AgentName and AppIdentity on auditData, AppHost inside CopilotEventData."""
    rec = _record(
        {"AgentName": "Finance assistant", "AppIdentity": "Copilot.Studio.Default-tenant-schema"},
        {"AppHost": "Copilot Studio"},
    )
    assert agent_fields(rec) == {
        "agent_id": None,
        "agent_name": "Finance assistant",
        "agent_version": None,
        "app_identity": "Copilot.Studio.Default-tenant-schema",
        "app_host": "Copilot Studio",
    }


def test_agent_fields_as_documented_and_blank_values() -> None:
    rec = _record(
        {"AgentId": "CopilotStudio.Declarative.abc", "AgentVersion": "25.001", "AgentName": "  "},
        {"AppHost": "BizChat"},
    )
    fields = agent_fields(rec)
    assert fields["agent_id"] == "CopilotStudio.Declarative.abc"
    assert fields["agent_version"] == "25.001"
    assert fields["agent_name"] is None


def test_agent_fields_of_an_empty_record() -> None:
    assert set(agent_fields({}).values()) == {None}


def test_agent_category() -> None:
    assert agent_category(None, "CopilotStudio.Declarative.abc") == "Copilot Studio (declarative)"
    assert agent_category(None, "CopilotStudio.CustomEngine.abc") == "Copilot Studio (customengine)"
    assert agent_category("Copilot.Studio.Default-x-y") == "Copilot Studio"
    assert agent_category("Copilot.M365Copilot.CoworkChat") == "Microsoft Copilot"
    assert agent_category("ConnectedAIApp.Entra.123") == "Connected AI app"
    assert agent_category(None) == "Unknown"
