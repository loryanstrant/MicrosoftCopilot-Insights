"""Azure OpenAI client layer.

The analysis stages (task outcome, delegation quality, use-case labelling) all
go through :class:`AzureOpenAIProvider`. This module owns only the plumbing:
endpoint normalisation, the v1 client and a Structured Outputs call with a
``json_object`` fallback. The prompts and schemas live with the stage that uses
them.

Design notes
------------
* **Model-agnostic.** The deployment name is configuration, not code. The
  default is ``gpt-5.4-mini``; swap it for any deployment in Settings without a
  code change.
* **Structured Outputs, and the lowest temperature the model allows.**
  Responses are constrained with a JSON schema (``response_format`` =
  ``json_schema``) so parsing never depends on the model "remembering" to avoid
  markdown, and asked for at temperature 0 so the same brief judged twice gets
  the same answer. Deployments vary in what they accept, so the call steps down
  a ladder: schema + temperature 0, then schema alone (the reasoning models
  refuse the parameter), then ``json_object`` + tolerant parsing.
* **Azure OpenAI v1 surface.** We talk to the ``/openai/v1`` endpoint with the
  plain ``AsyncOpenAI`` client — no ``api-version`` query parameter and no
  deployment name in the URL path (the deployment goes in the request body as
  ``model``). An OpenAI-compatible gateway allow-listed in
  ``AOAI_ALLOWED_HOST_SUFFIXES`` keeps whatever path the operator typed, because
  only Azure's own path layout is ours to assume.
* **Provider seam.** Everything goes through :class:`AnalysisProvider`; tests
  inject a fake.

The credentials and model come from the ``app_config`` row (endpoint +
deployment + Fernet-encrypted key), entered in the admin UI — they are never
baked into the image.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Protocol
from urllib.parse import urlsplit, urlunsplit

from shared.config import settings
from shared.diagnostics import safe_error

logger = logging.getLogger("shared.llm")

DEFAULT_MODEL = "gpt-5.4-mini"

#: Path suffix of the Azure OpenAI v1 API surface.
V1_PATH = "/openai/v1"


class LLMError(RuntimeError):
    """Raised when the analysis model cannot be reached or returns garbage."""


class RateLimited(LLMError):
    """The deployment asked us to slow down, or has no quota left.

    Its own class because it is the one failure that says nothing about the
    conversation being analysed. A malformed answer means *this task* could not
    be judged; a 429 means *nobody* can be judged for a while. Analysis treats
    the two differently: a failure is written against the task, a rate limit
    leaves it in the backlog to be picked up again (``docs/consolidation.md`` →
    *Collection and analysis volume*).

    ``retry_after`` is the wait Azure asked for, in seconds, when it gave one.
    """

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


#: Enough of a 429 to recognise one without importing the openai SDK here, and
#: without depending on the exact exception class a future SDK version raises.
_RATE_LIMIT_MARKERS = (
    "429",
    "rate limit",
    "rate_limit",
    "too many requests",
    "quota",
    "exceeded token rate",
)

_RETRY_AFTER_RE = re.compile(r"retry[-_ ]after[\"':\s]+(\d+(?:\.\d+)?)", re.IGNORECASE)


def retry_after_seconds(exc: BaseException) -> float | None:
    """How long the service asked us to wait, if it said.

    Read from the response headers when the SDK gives us a response, and from
    the message text otherwise — Azure puts the wait in the error body as well
    as the header, and the SDK's string form carries it.
    """
    if isinstance(exc, RateLimited) and exc.retry_after is not None:
        return exc.retry_after
    headers = getattr(getattr(exc, "response", None), "headers", None)
    if headers is not None:
        try:
            raw = headers.get("retry-after") or headers.get("Retry-After")
        except Exception:  # noqa: BLE001 - a header bag we don't recognise
            raw = None
        if raw:
            try:
                return float(raw)
            except (TypeError, ValueError):
                pass
    found = _RETRY_AFTER_RE.search(str(exc))
    return float(found.group(1)) if found else None


def looks_rate_limited(exc: BaseException) -> bool:
    """Is this failure the service asking us to back off, rather than a bad task?

    Deliberately generous. Calling a genuine failure a rate limit leaves a task
    in the backlog, where the next run tries it again; calling a rate limit a
    failure writes "this brief could not be analysed" against a conversation
    that was never looked at. The second is the one that misleads somebody.
    """
    if isinstance(exc, RateLimited):
        return True
    if getattr(exc, "status_code", None) == 429 or getattr(exc, "status", None) == 429:
        return True
    if type(exc).__name__ in ("RateLimitError", "QuotaExhausted"):
        return True
    text = str(exc).lower()
    return any(marker in text for marker in _RATE_LIMIT_MARKERS)


#: Hostnames the endpoint may use. Every task brief and the API key are sent to
#: this host, and the request is made from inside the deployment's network, so an
#: arbitrary URL here is both a data-exfiltration and a server-side-request-
#: forgery path. Subdomains only (the bare apex is not a resource).
_AZURE_HOST_SUFFIXES = (
    ".openai.azure.com",
    ".cognitiveservices.azure.com",
    ".services.ai.azure.com",
    ".openai.azure.us",
    ".cognitiveservices.azure.us",
    ".openai.azure.cn",
    ".cognitiveservices.azure.cn",
)


def _host_allowed(host: str) -> bool:
    if host.endswith(_AZURE_HOST_SUFFIXES):
        return True
    extras = [
        h.strip().lower().lstrip(".")
        for h in (settings.aoai_extra_host_suffixes or "").split(",")
        if h.strip()
    ]
    return any(host == extra or host.endswith("." + extra) for extra in extras)


def normalise_endpoint(endpoint: str) -> str:
    """Return the v1 ``base_url`` for a user-entered Azure OpenAI endpoint.

    People paste whatever the portal showed them, so accept all of these and
    return ``https://<resource>.openai.azure.com/openai/v1/``:

    * ``https://my-resource.openai.azure.com``
    * ``https://my-resource.openai.azure.com/``
    * ``https://my-resource.openai.azure.com/openai``
    * ``https://my-resource.openai.azure.com/openai/v1/``
    * ``https://my-resource.openai.azure.com/openai/deployments/my-model/chat/completions``
    * ...including a stale ``?api-version=...`` query, which is dropped.

    A **gateway** allow-listed in ``AOAI_ALLOWED_HOST_SUFFIXES`` is different:
    its paths are its own, so the path the operator typed is kept. Type no path
    and it still gets ``/openai/v1/``, which is what an Azure API Management
    front end in front of Azure OpenAI serves; type ``/openai`` and it gets the
    same, because that is the path the portal shows. Type ``/v1`` and it stays
    ``/v1/``, which is what an OpenAI-compatible router serves. A pasted
    ``/chat/completions`` is trimmed back to the base either way, so a gateway
    serving the model at its root can be entered as the full request URL.
    """
    raw = (endpoint or "").strip()
    if not raw:
        raise LLMError("Azure OpenAI endpoint is required.")
    if "://" not in raw:
        raw = f"https://{raw}"
    parts = urlsplit(raw)
    if parts.scheme.lower() != "https":
        raise LLMError("The Azure OpenAI endpoint must use https.")
    if parts.username or parts.password:
        raise LLMError("The Azure OpenAI endpoint must not contain a username or password.")
    try:
        port = parts.port
    except ValueError as exc:
        raise LLMError("The Azure OpenAI endpoint has an invalid port.") from exc
    if port not in (None, 443):
        raise LLMError("The Azure OpenAI endpoint must use the standard https port.")
    host = (parts.hostname or "").lower()
    if not _host_allowed(host):
        raise LLMError(
            "The Azure OpenAI endpoint must be an Azure hostname such as "
            "https://<resource>.openai.azure.com. To use a gateway in front of it, "
            "list its hostname in AOAI_ALLOWED_HOST_SUFFIXES."
        )
    path = typed_path = parts.path.rstrip("/")
    if host.endswith(_AZURE_HOST_SUFFIXES):
        # Azure: everything from "/openai" onwards is the old API path — drop it
        # and rebuild, so a pasted full request URL normalises like a bare
        # endpoint. Azure's own path layout is fixed, so we know it.
        marker = path.find("/openai")
        if marker != -1:
            path = path[:marker]
        path = f"{path}{V1_PATH}"
    else:
        # A gateway allow-listed in AOAI_ALLOWED_HOST_SUFFIXES. Its paths are
        # its own and we cannot know them, so the operator's path is the
        # contract: an Azure API Management front end mirrors /openai/v1, while
        # an OpenAI-compatible router (LiteLLM and most others) serves /v1 and
        # returns a server error on /openai/v1. Rebuilding the path would make
        # the second kind unreachable. Default to Azure's layout when no path
        # was typed, so an allow-listed gateway behaves as it did before.
        if path.endswith("/chat/completions"):
            path = path[: -len("/chat/completions")]
        if path.endswith("/openai"):
            # Somebody typing "/openai" into the box means Azure's layout, not a
            # gateway that genuinely serves the model at /openai/ — that is the
            # path the portal shows, and before this change it got /openai/v1/.
            path = f"{path}/v1"
        elif not path and not typed_path:
            path = V1_PATH
    # Any query/fragment (e.g. a pasted ?api-version=...) goes too.
    return urlunsplit((parts.scheme, parts.netloc, f"{path}/", "", ""))


# --------------------------------------------------------------------------
# Provider interface
# --------------------------------------------------------------------------
class AnalysisProvider(Protocol):
    """Minimal seam the engine depends on (real Azure OpenAI, or a test fake)."""

    async def complete_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        schema_name: str,
    ) -> dict[str, Any]:
        """Return a parsed JSON object honouring ``schema``."""
        ...


class AzureOpenAIProvider:
    """Concrete provider backed by the ``openai`` SDK's ``AsyncOpenAI`` client.

    Pointed at the Azure OpenAI **v1** surface (``.../openai/v1/``), which takes
    no ``api-version`` query parameter and carries the deployment name in the
    request body rather than the URL path. Against an allow-listed gateway the
    base URL is whatever :func:`normalise_endpoint` made of the operator's
    address instead — commonly ``.../v1/`` — and the wire shape is the same.
    """

    def __init__(
        self,
        *,
        endpoint: str,
        api_key: str,
        deployment: str,
    ) -> None:
        if not (endpoint and api_key and deployment):
            raise LLMError("Azure OpenAI endpoint, key and deployment are required.")
        # Imported lazily so the package is only needed where analysis runs.
        try:
            from openai import AsyncOpenAI
        except ImportError as exc:  # pragma: no cover
            raise LLMError(
                "The 'openai' package is required for analysis. Install it "
                "(it is in the project dependencies)."
            ) from exc

        self._deployment = deployment
        self._base_url = normalise_endpoint(endpoint)
        self._client = AsyncOpenAI(
            base_url=self._base_url,
            api_key=api_key,
        )

    async def complete_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        schema_name: str,
    ) -> dict[str, Any]:
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        strict = {
            "type": "json_schema",
            "json_schema": {"name": schema_name, "schema": schema, "strict": True},
        }
        # Three rungs, best first, because the deployment name is configuration
        # and we cannot know what the model behind it accepts:
        #
        # 1. a schema and temperature 0 — the brief-quality framework asks for
        #    repeatable judgements, and a validation gate measures how
        #    repeatable they are (``docs/brief-quality.md``);
        # 2. a schema without temperature — the reasoning models reject the
        #    parameter outright, and a schema matters more than a setting they
        #    pin to their own default anyway;
        # 3. json_object and tolerant parsing — older deployments that have no
        #    Structured Outputs at all.
        attempts: list[tuple[str, dict[str, Any]]] = [
            ("a schema at temperature 0", {"messages": messages, "response_format": strict, "temperature": 0}),
            ("a schema at the model's own temperature", {"messages": messages, "response_format": strict}),
            ("json_object", {
                "messages": [
                    {"role": "system", "content": system + "\nReturn ONLY valid JSON."},
                    {"role": "user", "content": user},
                ],
                "response_format": {"type": "json_object"},
            }),
        ]
        last: Exception | None = None
        for index, (what, kwargs) in enumerate(attempts):
            try:
                resp = await self._client.chat.completions.create(model=self._deployment, **kwargs)
            except Exception as exc:  # noqa: BLE001 - broad on purpose, then step down
                # A rate limit is not a rung to step down from. The ladder exists
                # because we cannot know which *parameters* a deployment accepts;
                # a 429 says the parameters were fine and the service is busy, so
                # stepping down would spend three calls on a service already
                # asking us to slow down. Stop here and let the caller back off.
                # The SDK's exception carries the service's whole response, and
                # that response quotes the brief we sent. So what goes into the
                # message and into the log is the label, never the exception's
                # own text (``docs/specs/prompts-only-retention.md`` →
                # *Diagnostics*). ``looks_rate_limited`` and
                # ``retry_after_seconds`` still read the text, in memory, to
                # decide: reading it is not keeping it.
                if looks_rate_limited(exc):
                    raise RateLimited(
                        "The analysis deployment is rate limited or out of quota "
                        f"({safe_error(exc)})",
                        retry_after=retry_after_seconds(exc),
                    ) from exc
                last = exc
                if index + 1 < len(attempts):
                    logger.warning(
                        "Analysis call with %s failed (%s); retrying with %s",
                        what, safe_error(exc), attempts[index + 1][0],
                    )
                continue
            return _loads((resp.choices[0].message.content or "").strip())
        raise LLMError(
            "The analysis model rejected every request we know how to make"
            + (f" ({safe_error(last)})" if last is not None else "")
        )


def _loads(content: str) -> dict[str, Any]:
    """Parse a model response, tolerating stray markdown fences."""
    if content.startswith("```"):
        content = content.strip("`")
        # drop a leading "json" language tag if present
        newline = content.find("\n")
        if newline != -1 and content[:newline].strip().lower() in {"json", ""}:
            content = content[newline + 1 :]
    try:
        return json.loads(content)
    except json.JSONDecodeError as exc:
        # The only exception text this module still interpolates, and
        # deliberately: ``JSONDecodeError`` reports a line, a column and a
        # character offset, and never the document it failed on. Keeping it is
        # what makes "the model answered, but not in JSON" diagnosable at all.
        raise LLMError(f"Model did not return valid JSON: {exc}") from exc
