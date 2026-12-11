"""The shipped reference list: the file itself, the loader, and that it ships.

``docs/research/references.json`` is the canonical list behind brief-quality
scoring (``DECISIONS.md`` → *The research is shipped, not just filed*), and
``shared.references`` is what About → Methodology and the coaching pages render.
Three separate things can go wrong, so all three are checked here: the file can
be edited into a shape the loader does not expect, the loader can group it
wrongly, and — the one nothing else would notice — the file can be left out of
the container image, which goes wrong in production only.
"""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest_asyncio
from asgi_lifespan import LifespanManager

from api.auth import create_access_token
from shared.references import GROUPS, REFERENCES_PATH, load_references

REPO_ROOT = Path(__file__).resolve().parents[1]

#: The only keys an entry may have. ``tags`` decides where a reference is shown
#: and the other five are what is shown, so an entry carrying anything else is
#: either a typo or a field somebody expected the product to read.
FIELDS = {"id", "kind", "publisher", "title", "url", "tags"}

#: What the list holds today, per group, in GROUPS order. Hard-coded on purpose:
#: a count asserted against the file it came from asserts nothing, and these
#: numbers are quoted in ``docs/brief-quality.md``.
EXPECTED = {"microsoft": 7, "provider": 7, "paper": 14}


def _raw() -> dict:
    return json.loads(Path(REFERENCES_PATH).read_text(encoding="utf-8"))


# --- the file ---------------------------------------------------------------
def test_the_loader_reads_the_canonical_file_not_a_copy():
    assert Path(REFERENCES_PATH) == REPO_ROOT / "docs" / "research" / "references.json"


def test_every_entry_carries_exactly_the_fields_the_product_reads():
    for entry in _raw()["references"]:
        assert set(entry) == FIELDS, entry.get("id")
        for field in FIELDS - {"tags"}:
            assert isinstance(entry[field], str) and entry[field].strip(), entry["id"]
        assert isinstance(entry["tags"], list) and entry["tags"], entry["id"]


def test_ids_are_unique_and_every_link_is_https():
    entries = _raw()["references"]
    ids = [e["id"] for e in entries]
    assert len(set(ids)) == len(ids)
    # Not just "starts with http": a page we send somebody to as evidence is not
    # one the browser is allowed to fetch in the clear.
    assert [e["id"] for e in entries if not e["url"].startswith("https://")] == []


def test_every_kind_is_one_of_the_three_groups():
    keys = {key for key, _ in GROUPS}
    assert {e["kind"] for e in _raw()["references"]} <= keys
    assert set(EXPECTED) == keys


# --- the loader -------------------------------------------------------------
def test_the_loader_groups_the_list_in_the_order_about_shows_it():
    out = load_references()
    assert [g["key"] for g in out["groups"]] == [key for key, _ in GROUPS]
    assert [g["label"] for g in out["groups"]] == [label for _, label in GROUPS]
    assert {g["key"]: len(g["references"]) for g in out["groups"]} == EXPECTED
    assert out["count"] == sum(EXPECTED.values()) == 28
    assert out["checked"] == "17 November 2026"
    # Only the four fields a link needs; ``kind`` and ``tags`` were placement.
    first = out["groups"][0]["references"][0]
    assert set(first) == {"id", "publisher", "title", "url"}


def test_the_coaching_subset_puts_microsofts_own_guidance_first():
    out = load_references()
    assert out["coaching"], "coaching tips have no references to link"
    microsoft = {r["id"] for r in out["groups"][0]["references"]}
    # docs/brief-quality.md: the advice points people at material their own
    # organisation already trusts, so Microsoft's guidance leads.
    assert out["coaching"][0]["id"] in microsoft
    ids = {r["id"] for r in out["coaching"]}
    assert ids <= {r["id"] for g in out["groups"] for r in g["references"]}


def test_a_missing_file_degrades_rather_than_breaking_the_about_page(monkeypatch):
    monkeypatch.setattr(
        "shared.references.REFERENCES_PATH", str(REPO_ROOT / "docs" / "research" / "nope.json")
    )
    load_references.cache_clear()
    try:
        out = load_references()
    finally:
        load_references.cache_clear()
    assert out["count"] == 0 and out["checked"] is None and out["coaching"] == []
    assert [g["key"] for g in out["groups"]] == [key for key, _ in GROUPS]
    assert all(g["references"] == [] for g in out["groups"])


# --- that it ships ----------------------------------------------------------
def test_dockerignore_lets_the_reference_list_back_into_the_image():
    """The one failure nothing else here would catch.

    ``docs/`` and ``*.md`` are excluded from the image, so the file is only
    shipped because of the exception line below. An exception that came *before*
    its exclusion would be overridden by it, and the result is an About page
    that lists no references in production while every test on this page passes
    — so the order is asserted, not just the presence.
    """
    lines = [
        line.strip()
        for line in (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert "docs/" in lines
    assert "!docs/research/references.json" in lines
    assert lines.index("!docs/research/references.json") > lines.index("docs/")


# --- who may read it --------------------------------------------------------
@pytest_asyncio.fixture
async def client():
    from api.main import app

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


def _as(oid: str, role: str = "viewer") -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(oid, role, oid=oid)}"}


async def test_any_signed_in_person_may_read_the_reference_list(client):
    """No organisation-view group is set, so the gated pages 403 — and this one
    still answers, because it is public research and nobody's data."""
    r = await client.get("/metrics/references", headers=_as("alice"))
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == 28 and len(body["groups"]) == len(GROUPS)
    assert (await client.get("/metrics/references")).status_code == 401
