"""The Azure template tells the dashboard its own public https address.

Container Apps ingress sends ``X-Forwarded-Proto`` but not ``X-Forwarded-Host``,
so without ``PUBLIC_BASE_URL`` the app has to infer its address. An inferred
``http`` redirect URI is one Entra refuses (GitHub issue 1). The compiled
``azuredeploy.json`` is what the Azure installer actually deploys, so it is
checked as well as the Bicep source it is compiled from.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _container_env(template: dict, app_key: str) -> str:
    """The raw ``env`` expression of one container app in the compiled template."""
    for resource in template["resources"]:
        if resource.get("type") != "Microsoft.App/containerApps":
            continue
        if f"variables('names').{app_key}" not in resource.get("name", ""):
            continue
        return resource["properties"]["template"]["containers"][0]["env"]
    raise AssertionError(f"no container app named {app_key} in azuredeploy.json")


def test_compiled_template_sets_https_public_address_on_the_dashboard():
    template = json.loads((ROOT / "infra/azuredeploy.json").read_text())
    env = _container_env(template, "api")
    assert "'PUBLIC_BASE_URL'" in env
    assert "format('https://{0}.{1}', variables('names').api" in env
    assert ".defaultDomain" in env


def test_compiled_template_does_not_give_the_worker_a_public_address():
    template = json.loads((ROOT / "infra/azuredeploy.json").read_text())
    assert "PUBLIC_BASE_URL" not in _container_env(template, "worker")


def test_bicep_source_matches_the_compiled_template():
    source = (ROOT / "infra/resources.bicep").read_text()
    assert "var apiPublicUrl = 'https://${names.api}.${containerEnv.properties.defaultDomain}'" in source
    assert "{ name: 'PUBLIC_BASE_URL', value: apiPublicUrl }" in source
