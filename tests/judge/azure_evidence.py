"""Observe the shipping Azure provider without another model or endpoint route.

Only the calibration uses this wrapper. It preserves the product's request
ladder, records successful response metadata, and disables automatic SDK
retries. No credential value is written to evidence. Offline tests inject a
fake client; the command line has no fake or router-provider option.
"""
from __future__ import annotations

import os
from types import SimpleNamespace
from urllib.parse import urlsplit

from shared.llm import _AZURE_HOST_SUFFIXES, normalise_endpoint
from tests.judge.judges import azure_judge


def configuration(*, endpoint=None, deployment=None):
    endpoint = os.environ.get("JUDGE_AOAI_ENDPOINT", "") if endpoint is None else endpoint
    deployment = os.environ.get("JUDGE_AOAI_DEPLOYMENT", "") if deployment is None else deployment
    if not endpoint or not deployment:
        raise RuntimeError("Set the authorised project's JUDGE_AOAI_ENDPOINT and JUDGE_AOAI_DEPLOYMENT.")
    parts = urlsplit(endpoint)
    # Do not use the product's configurable gateway allowance to get a number
    # from another provider. Keep the shipping HTTPS/443 check as well.
    if (parts.scheme != "https" or not (parts.hostname or "").endswith(_AZURE_HOST_SUFFIXES)
            or parts.query or parts.fragment):
        raise ValueError("Calibration requires a direct Azure HTTPS endpoint without a query or fragment.")
    return {"requested_model": deployment, "endpoint": normalise_endpoint(endpoint),
            "provider": "Azure OpenAI", "cache": "no-cache and no-store request headers; SDK retries disabled"}


class AzureEvidenceJudge:
    def __init__(self, *, provider=None):
        self.config = configuration()
        self.provider = provider if provider is not None else azure_judge()
        self.label = "Azure OpenAI / " + self.config["requested_model"]
        self.observations = []
        self._rung = 0
        self._client = self.provider._client.with_options(max_retries=0, timeout=240)
        self.provider._client = SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(create=self._create)))

    async def _create(self, **kwargs):
        self._rung += 1
        if kwargs["model"] != self.config["requested_model"]:
            raise RuntimeError("The provider requested a different deployment.")
        response = await self._client.chat.completions.create(**kwargs,
            extra_headers={"Cache-Control": "no-cache, no-store"})
        self.observations.append({
            "response_id": response.id, "returned_model": response.model,
            "requested_deployment": kwargs["model"], "rung": self._rung,
            "finish_reason": response.choices[0].finish_reason,
            "usage": response.usage.model_dump() if response.usage else None,
            "raw": response.choices[0].message.content or "",
        })
        return response

    async def complete_json(self, **kwargs):
        self._rung = 0
        answer = await self.provider.complete_json(**kwargs)
        if not self.observations or self.observations[-1]["finish_reason"] != "stop":
            raise RuntimeError("The Azure judge did not return a complete answer.")
        if not isinstance(self.observations[-1]["response_id"], str) or not self.observations[-1]["response_id"].strip():
            raise RuntimeError("Azure returned no response identity.")
        if not self.observations[-1]["returned_model"]:
            raise RuntimeError("Azure returned no model identity.")
        return answer

    async def close(self):
        await self._client.close()
