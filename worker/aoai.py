"""Azure OpenAI connection check.

The analysis stages arrive in a later release; until then Settings can still
store and verify the deployment, so an administrator can finish setup once.
"""
from __future__ import annotations

from typing import Any

from shared.crypto import decrypt
from shared.diagnostics import safe_error
from shared.llm import DEFAULT_MODEL, AzureOpenAIProvider
from shared.models import AppConfig

_PING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


def build_provider(config: AppConfig) -> AzureOpenAIProvider:
    """Construct the provider from stored (encrypted) settings."""
    if not (config.aoai_endpoint and config.aoai_key_encrypted):
        raise ValueError("Azure OpenAI is not configured yet.")
    return AzureOpenAIProvider(
        endpoint=config.aoai_endpoint,
        api_key=decrypt(config.aoai_key_encrypted),
        deployment=config.aoai_deployment or DEFAULT_MODEL,
    )


async def test_aoai_connection(config: AppConfig) -> dict[str, Any]:
    """Validate Azure OpenAI config with a tiny structured call. Never raises."""
    result: dict[str, Any] = {"ok": False, "detail": None}
    try:
        provider = build_provider(config)
        out = await provider.complete_json(
            system="You are a connectivity check. Reply with JSON only.",
            user='Return {"ok": true}.',
            schema=_PING_SCHEMA,
            schema_name="connectivity_check",
        )
        result["ok"] = out.get("ok") is True
        result["detail"] = (
            "Model responded with valid structured output."
            if result["ok"]
            else "Model responded, but not with the expected JSON."
        )
    except Exception as exc:  # noqa: BLE001 - reported to caller
        # Shown to the administrator in Settings, so it names the failure's
        # type, status and code instead of repeating the service's own wording
        # (``docs/specs/prompts-only-retention.md``).
        result["detail"] = safe_error(exc)
    return result
