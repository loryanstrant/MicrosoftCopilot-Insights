"""Tests for the Azure OpenAI **v1** client construction.

The v1 surface (see the API version lifecycle doc) takes no ``api-version``
query parameter and no deployment name in the URL path — the deployment goes in
the request body as ``model``. These tests pin that wire shape, because that is
the part that broke when the dated surface was deprecated.
"""
from __future__ import annotations

import json

import httpx
import pytest

from shared.llm import (
    AzureOpenAIProvider,
    LLMError,
    RateLimited,
    looks_rate_limited,
    normalise_endpoint,
    retry_after_seconds,
)


@pytest.mark.parametrize(
    "given",
    [
        "https://my-resource.openai.azure.com",
        "https://my-resource.openai.azure.com/",
        "https://my-resource.openai.azure.com/openai",
        "https://my-resource.openai.azure.com/openai/",
        "https://my-resource.openai.azure.com/openai/v1",
        "https://my-resource.openai.azure.com/openai/v1/",
        "  https://my-resource.openai.azure.com/openai/v1/?api-version=2025-01-01-preview  ",
        "my-resource.openai.azure.com",
        # A full old-style request URL, pasted straight out of the portal.
        (
            "https://my-resource.openai.azure.com/openai/deployments/gpt-5.4-mini"
            "/chat/completions?api-version=2025-01-01-preview"
        ),
    ],
)
def test_normalise_endpoint_accepts_what_people_paste(given: str) -> None:
    assert normalise_endpoint(given) == "https://my-resource.openai.azure.com/openai/v1/"


def test_normalise_endpoint_handles_the_services_hostname() -> None:
    assert (
        normalise_endpoint("https://my-resource.services.ai.azure.com")
        == "https://my-resource.services.ai.azure.com/openai/v1/"
    )


def test_normalise_endpoint_rejects_empty() -> None:
    with pytest.raises(LLMError):
        normalise_endpoint("   ")


def test_provider_requires_endpoint_key_and_deployment() -> None:
    with pytest.raises(LLMError):
        AzureOpenAIProvider(endpoint="", api_key="k", deployment="d")


def test_provider_uses_the_plain_openai_client_on_the_v1_base_url() -> None:
    from openai import AsyncAzureOpenAI, AsyncOpenAI

    provider = AzureOpenAIProvider(
        endpoint="https://my-resource.openai.azure.com",
        api_key="secret",
        deployment="gpt-5.4-mini",
    )
    client = provider._client
    assert isinstance(client, AsyncOpenAI)
    assert not isinstance(client, AsyncAzureOpenAI)
    assert str(client.base_url) == "https://my-resource.openai.azure.com/openai/v1/"


async def test_request_path_carries_no_api_version_and_names_the_model() -> None:
    """Drive a real request through a stub transport and inspect the wire."""
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "id": "x",
                "object": "chat.completion",
                "created": 0,
                "model": "gpt-5.4-mini",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": '{"ok": true}'},
                    }
                ],
            },
        )

    provider = AzureOpenAIProvider(
        endpoint="https://my-resource.openai.azure.com",
        api_key="secret",
        deployment="gpt-5.4-mini",
    )
    provider._client = provider._client.with_options(
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )

    out = await provider.complete_json(
        system="sys", user="usr", schema={"type": "object"}, schema_name="s"
    )

    assert out == {"ok": True}
    url = str(seen["url"])
    assert url == "https://my-resource.openai.azure.com/openai/v1/chat/completions"
    assert "api-version" not in url
    # The deployment travels in the body, not the path.
    assert "/deployments/" not in url
    assert seen["body"]["model"] == "gpt-5.4-mini"  # type: ignore[index]


async def test_falls_back_to_json_object_when_json_schema_is_rejected() -> None:
    """The pre-existing Structured Outputs fallback must survive the migration."""
    formats: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        fmt = body.get("response_format", {}).get("type")
        formats.append(fmt)
        if fmt == "json_schema":
            return httpx.Response(
                400, json={"error": {"message": "response_format not supported"}}
            )
        return httpx.Response(
            200,
            json={
                "id": "x",
                "object": "chat.completion",
                "created": 0,
                "model": "gpt-5.4-mini",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": '{"ok": 1}'},
                    }
                ],
            },
        )

    provider = AzureOpenAIProvider(
        endpoint="https://my-resource.openai.azure.com",
        api_key="secret",
        deployment="gpt-5.4-mini",
    )
    provider._client = provider._client.with_options(
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    out = await provider.complete_json(
        system="sys", user="usr", schema={"type": "object"}, schema_name="s"
    )

    assert out == {"ok": 1}
    # Both schema rungs are tried before giving up on Structured Outputs: the
    # second drops temperature, which is the only thing some models object to.
    assert formats == ["json_schema", "json_schema", "json_object"]


async def test_a_model_that_refuses_temperature_still_gets_a_schema() -> None:
    """The reasoning models reject ``temperature`` and accept the schema.

    Dropping straight to ``json_object`` for those would throw away the
    guarantee that the answer matches the schema, so the ladder keeps the
    schema and drops the setting instead.
    """
    attempts: list[tuple[str | None, bool]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        has_temperature = "temperature" in body
        attempts.append((body.get("response_format", {}).get("type"), has_temperature))
        if has_temperature:
            return httpx.Response(
                400,
                json={"error": {"message": "Unsupported parameter: 'temperature'"}},
            )
        return httpx.Response(
            200,
            json={
                "id": "x",
                "object": "chat.completion",
                "created": 0,
                "model": "gpt-5.4-mini",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": '{"ok": 2}'},
                    }
                ],
            },
        )

    provider = AzureOpenAIProvider(
        endpoint="https://my-resource.openai.azure.com",
        api_key="secret",
        deployment="gpt-5.4-mini",
    )
    provider._client = provider._client.with_options(
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    out = await provider.complete_json(
        system="sys", user="usr", schema={"type": "object"}, schema_name="s"
    )

    assert out == {"ok": 2}
    assert attempts == [("json_schema", True), ("json_schema", False)]


@pytest.mark.parametrize(
    "given",
    [
        "http://my-resource.openai.azure.com",  # not https
        "https://evil.example.com",
        "https://my-resource.openai.azure.com.evil.example.com",  # suffix trick
        "https://evilopenai.azure.com",  # no dot before the suffix
        "https://169.254.169.254",  # instance metadata service
        "https://localhost",
        "https://my-resource.openai.azure.com:8443",  # non-standard port
        "https://my-resource.openai.azure.com@evil.example.com",  # userinfo trick
        "https://user:pw@my-resource.openai.azure.com",
        "https://openai.azure.com",  # apex, not a resource
        "ftp://my-resource.openai.azure.com",
    ],
)
def test_normalise_endpoint_rejects_non_azure_targets(given: str) -> None:
    with pytest.raises(LLMError):
        normalise_endpoint(given)


@pytest.mark.parametrize(
    "given",
    [
        "https://my-resource.cognitiveservices.azure.com",
        "https://MY-RESOURCE.OPENAI.AZURE.COM/",
        "https://my-resource.openai.azure.com:443",
    ],
)
def test_normalise_endpoint_accepts_azure_hostnames(given: str) -> None:
    assert normalise_endpoint(given).endswith("/openai/v1/")


# --- rate-limit detection and back-pressure (docs/consolidation.md -> Collection
# and analysis volume: a rate limit is back-pressure, not a bad task) -------
class _Status429(Exception):
    def __init__(self, message: str, *, status_code: int | None = None, status: int | None = None,
                 response: object | None = None) -> None:
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code
        if status is not None:
            self.status = status
        if response is not None:
            self.response = response


class RateLimitError(Exception):
    """Stands in for an SDK exception recognised by class name alone."""


class _Response:
    def __init__(self, headers: dict[str, str]) -> None:
        self.headers = headers


@pytest.mark.parametrize(
    "exc",
    [
        RateLimited("slow down"),
        _Status429("busy", status_code=429),
        _Status429("busy", status=429),
        RateLimitError("whatever this says"),
        RuntimeError("HTTP 429 Too Many Requests"),
        RuntimeError("Rate limit reached for requests"),
        RuntimeError("too many requests, please slow down"),
        RuntimeError("quota exceeded for this deployment"),
    ],
)
def test_looks_rate_limited_recognises_every_shape(exc: BaseException) -> None:
    assert looks_rate_limited(exc) is True


@pytest.mark.parametrize(
    "exc",
    [
        RuntimeError("boom"),
        _Status429("Internal error", status_code=500),
    ],
)
def test_looks_rate_limited_is_false_for_an_ordinary_error(exc: BaseException) -> None:
    assert looks_rate_limited(exc) is False


def test_retry_after_seconds_prefers_the_rate_limited_attribute() -> None:
    assert retry_after_seconds(RateLimited("slow down", retry_after=12.5)) == 12.5


def test_retry_after_seconds_reads_the_response_headers() -> None:
    exc = _Status429("busy", status_code=429, response=_Response({"retry-after": "7"}))
    assert retry_after_seconds(exc) == 7.0


def test_retry_after_seconds_parses_the_message_text() -> None:
    exc = RuntimeError("Rate limited; please Retry-After: 42 seconds.")
    assert retry_after_seconds(exc) == 42.0


def test_retry_after_seconds_is_none_when_nothing_is_there() -> None:
    assert retry_after_seconds(RuntimeError("boom")) is None


async def test_a_rate_limit_short_circuits_the_model_ladder() -> None:
    """A 429 says the deployment is busy, not that these parameters were
    wrong — trying the next two rungs would just spend two more calls on a
    service that already asked us to stop."""
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(
            429,
            headers={"retry-after": "30"},
            json={"error": {"message": "Rate limit reached for requests"}},
        )

    provider = AzureOpenAIProvider(
        endpoint="https://my-resource.openai.azure.com",
        api_key="secret",
        deployment="gpt-5.4-mini",
    )
    provider._client = provider._client.with_options(
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    with pytest.raises(RateLimited):
        await provider.complete_json(
            system="sys", user="usr", schema={"type": "object"}, schema_name="s"
        )
    assert attempts == 1  # not 3 - the ladder was never tried


async def test_a_genuine_error_still_steps_down_every_rung() -> None:
    """The contrast with the short-circuit above: an ordinary rejection (not
    rate-limit shaped) must still try all three rungs before giving up."""
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(400, json={"error": {"message": "model does not support this"}})

    provider = AzureOpenAIProvider(
        endpoint="https://my-resource.openai.azure.com",
        api_key="secret",
        deployment="gpt-5.4-mini",
    )
    provider._client = provider._client.with_options(
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    with pytest.raises(LLMError):
        await provider.complete_json(
            system="sys", user="usr", schema={"type": "object"}, schema_name="s"
        )
    assert attempts == 3


def test_extra_hosts_can_be_allow_listed_for_a_gateway(monkeypatch) -> None:
    from shared.config import settings

    with pytest.raises(LLMError):
        normalise_endpoint("https://strantheavy.azure-api.net")
    monkeypatch.setattr(settings, "aoai_extra_host_suffixes", "strantheavy.azure-api.net")
    assert normalise_endpoint("https://strantheavy.azure-api.net") == "https://strantheavy.azure-api.net/openai/v1/"
    # Listing one gateway does not open up its neighbours.
    with pytest.raises(LLMError):
        normalise_endpoint("https://strantfreight.azure-api.net")


# --- a gateway's path belongs to the gateway ------------------------------
# Azure's path layout is fixed, so we rebuild it. A gateway's is not, and
# assuming it made a whole class of gateway unreachable: the OpenAI-compatible
# routers (LiteLLM and most others) serve /v1 and return a server error on
# /openai/v1, so a rebuilt path could only ever fail. Measured 2026-11-23 against
# the homelab router, which is why these tests exist.
@pytest.mark.parametrize(
    ("given", "expected"),
    [
        # Nothing typed: Azure's layout, which is what an API Management front
        # end in front of Azure OpenAI serves. This is the old behaviour, kept.
        ("https://ai.strantheavy.example", "https://ai.strantheavy.example/openai/v1/"),
        ("https://ai.strantheavy.example/", "https://ai.strantheavy.example/openai/v1/"),
        # An OpenAI-compatible router: the typed path survives.
        ("https://ai.strantheavy.example/v1", "https://ai.strantheavy.example/v1/"),
        ("https://ai.strantheavy.example/v1/", "https://ai.strantheavy.example/v1/"),
        # A full request URL, pasted out of somebody's curl command.
        (
            "https://ai.strantheavy.example/v1/chat/completions",
            "https://ai.strantheavy.example/v1/",
        ),
        # A gateway that mounts the model surface somewhere of its own choosing.
        ("https://ai.strantheavy.example/llm/v1", "https://ai.strantheavy.example/llm/v1/"),
        # And one that really does mirror Azure, typed out in full.
        (
            "https://ai.strantheavy.example/openai/v1",
            "https://ai.strantheavy.example/openai/v1/",
        ),
        # "/openai" on its own is the path the Azure portal shows, so it means
        # Azure's layout rather than a gateway serving the model at /openai/.
        # Before this change it produced /openai/v1/, and it still does.
        ("https://ai.strantheavy.example/openai", "https://ai.strantheavy.example/openai/v1/"),
        ("https://ai.strantheavy.example/openai/", "https://ai.strantheavy.example/openai/v1/"),
        (
            "https://ai.strantheavy.example/openai/chat/completions",
            "https://ai.strantheavy.example/openai/v1/",
        ),
        # A gateway serving the model at its root, entered as the full request
        # URL. Trimming leaves nothing, and nothing is what it serves on.
        ("https://ai.strantheavy.example/chat/completions", "https://ai.strantheavy.example/"),
        # A path with "openai" inside a longer word is not Azure's path.
        (
            "https://ai.strantheavy.example/myopenai/v1",
            "https://ai.strantheavy.example/myopenai/v1/",
        ),
        # A stale query goes, as it does for Azure.
        (
            "https://ai.strantheavy.example/v1?api-version=2025-01-01-preview",
            "https://ai.strantheavy.example/v1/",
        ),
    ],
)
def test_an_allow_listed_gateway_keeps_the_path_it_was_given(
    monkeypatch, given: str, expected: str
) -> None:
    from shared.config import settings

    monkeypatch.setattr(settings, "aoai_extra_host_suffixes", "ai.strantheavy.example")
    assert normalise_endpoint(given) == expected


@pytest.mark.parametrize(
    "given",
    [
        "http://ai.strantheavy.example/v1",  # not https
        "https://ai.strantheavy.example:8443/v1",  # non-standard port
        "https://user:pw@ai.strantheavy.example/v1",  # userinfo
        "https://ai.strantheavy.example.evil.example/v1",  # suffix trick
    ],
)
def test_allow_listing_a_gateway_does_not_relax_anything_else(
    monkeypatch, given: str
) -> None:
    """Honouring the path is the only thing that changed.

    Every other check — https, no credentials in the URL, the standard port, and
    the host itself — applies to a gateway exactly as it applies to Azure. The
    key and every task brief are sent to this host from inside the deployment's
    network, so this is the test that says the allow-list is still a gate.
    """
    from shared.config import settings

    monkeypatch.setattr(settings, "aoai_extra_host_suffixes", "ai.strantheavy.example")
    with pytest.raises(LLMError):
        normalise_endpoint(given)


def test_a_gateway_path_reaches_the_wire_unchanged(monkeypatch) -> None:
    """The point of all of the above: the request goes where the operator said.

    ``normalise_endpoint`` returning the right string is not the claim that
    matters — the claim is that the client built from it calls
    ``<gateway>/v1/chat/completions``, which is the address the router answers
    on.
    """
    from shared.config import settings

    monkeypatch.setattr(settings, "aoai_extra_host_suffixes", "ai.strantheavy.example")
    provider = AzureOpenAIProvider(
        endpoint="https://ai.strantheavy.example/v1",
        api_key="secret",
        deployment="chatgpt/gpt-6.1-sol",
    )
    assert str(provider._client.base_url) == "https://ai.strantheavy.example/v1/"
