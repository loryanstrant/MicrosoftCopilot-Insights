from copy import deepcopy
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.util import load_python_file
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect

from api.auth import create_access_token
from api.main import app
from api.outcomes import Target, report
from shared.models import AppConfig, AppUser


def example():
    base = dict(start="2025-01-01", end="2025-01-31", value="10", source_type="operations",
                source="Private register", validation="validated", validated_on="2025-02-01",
                validation_reference="Private review", cash=None)
    cash = dict(benefit="125.50", actual_cost="100", currency="AUD",
                benefit_source="Private receipts", cost_source="Private invoices",
                benefit_verified=True, cost_verified=True)
    follow = dict(base, start="2025-03-01", end="2025-03-31", value="7.5",
                  validated_on="2025-04-01", cash=cash)
    return dict(metric="Resolution time", unit="hours", goal="8", direction="lower",
                scope="Service desk", due="2025-05-01", active=True,
                interventions=[dict(on="2025-02-10", action="Training", owner="Private team")],
                baseline=base, follow_ups=[follow])


def auth(name):
    return {"Authorization": "Bearer " + create_access_token(name, "viewer")}


@pytest.fixture
async def client(session):
    for name, role, scope in [("edit", "admin", "org"), ("view", "viewer", "exec"),
                              ("personal", "viewer", "user"), ("adminonly", "admin", None)]:
        session.add(AppUser(username=name, password_hash="unused", role=role, view_scope=scope))
    await session.commit()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


async def test_permissions_revision_and_projection(client):
    path = "/metrics/outcomes"
    write = "/admin/outcomes"
    assert (await client.get(path)).status_code == 401
    for name in ("adminonly", "personal"):
        assert (await client.get(path, headers=auth(name))).status_code == 403
    assert (await client.get(path, headers=auth("view"))).json()["targets"] == []
    doc = example()
    assert (await client.post(write, headers=auth("view"), json=doc)).status_code == 403
    created = await client.post(write, headers=auth("edit"), json=doc)
    assert created.status_code == 201
    edit = f"{write}/{created.json()['id']}"
    assert (await client.get(edit, headers=auth("view"))).status_code == 403
    assert (await client.get(edit, headers=auth("edit"))).json()["target"] == doc
    result = await client.get(path, headers=auth("view"))
    assert "Private" not in result.text and "no-store" in result.headers["cache-control"]
    row, = result.json()["targets"]
    follow, = row["follow_ups"]
    assert row["evidence_status"] == "Validated"
    assert follow["met"] and follow["movement"] == "Improved" and follow["change"] == "-2.5"
    assert follow["roi_pct"] == "25.50" and follow["currency"] == "AUD"
    assert not {"benefit", "actual_cost", "net", "cash"}.intersection(follow)
    doc["follow_ups"][0]["cash"]["benefit"] = "0"
    url = edit + "?revision=1"
    assert (await client.put(url, headers=auth("view"), json=doc)).status_code == 403
    assert (await client.put(url, headers=auth("edit"), json=doc)).status_code == 200
    assert (await client.put(url, headers=auth("edit"), json=doc)).status_code == 409
    row, = (await client.get(path, headers=auth("view"))).json()["targets"]
    assert row["revision"] == 2 and row["follow_ups"][0]["roi_pct"] == "-100.00"
    doc["scope"] = "Another group"
    assert (await client.put(edit + "?revision=2", headers=auth("edit"), json=doc)).status_code == 409


async def test_demo_and_tenant_isolation(client, session):
    headers = auth("edit")
    created = await client.post("/admin/outcomes", headers=headers, json=example())
    url = "/admin/outcomes/" + created.json()["id"]
    cfg = AppConfig(id=1, demo_persona_user_id="demo")
    session.add(cfg)
    await session.commit()
    mode = "/metrics/outcomes?mode_only=true"
    assert (await client.get(mode, headers=headers)).json() == {"demo": True}
    response = await client.get("/metrics/outcomes", headers=headers)
    assert response.json()["demo"] and "Resolution time" not in response.text
    first, second, pending = response.json()["targets"]
    assert [p["met"] for p in first["follow_ups"]] == [False, True]
    assert first["follow_ups"][-1]["roi_pct"] == "30.00"
    assert second["follow_ups"][0]["met"] is False
    assert pending["follow_ups"][0]["met"] is None
    assert "actual_cost" not in response.text and "owner" not in response.text
    assert (await client.get(url, headers=headers)).status_code == 403
    assert (await client.put(url + "?revision=1", headers=headers, json=example())).status_code == 403
    assert (await client.post("/admin/outcomes", headers=headers, json=example())).status_code == 403
    cfg.demo_persona_user_id = None
    await session.commit()
    assert (await client.get(mode, headers=headers)).json() == {"demo": False}
    assert (await client.get(url, headers=headers)).json()["target"] == example()
    cfg.tenant_id = "other"
    await session.commit()
    assert (await client.get(url, headers=headers)).status_code == 404
    assert not (await client.get("/metrics/outcomes", headers=headers)).json()["targets"]


def test_invalid_evidence():
    for change in [
        {"source": "Copilot telemetry"}, {"source_type": "usage"}, {"source": " "},
        {"start": "2025-01-31"}, {"end": "2025-02-28"}, {"end": "2999-12-31"},
        {"value": "NaN"}, {"validation_reference": None}, {"validated_on": "2025-03-01"},
        {"roi_pct": 100}, {"start": 0}, {"validation_reference": "N/A"},
    ]:
        doc = example()
        doc["follow_ups"][0].update(change)
        with pytest.raises(ValidationError):
            Target.model_validate(doc)
    for change in [{"actual_cost": -1}, {"currency": "XXX"}, {"benefit_source": "Time saved"},
                   {"benefit_verified": "true"}, {"benefit": "1.234"}, {"cost_source": ""}]:
        doc = example()
        doc["follow_ups"][0]["cash"].update(change)
        with pytest.raises(ValidationError):
            Target.model_validate(doc)


def test_no_blended_return_or_fallback_to_earlier_claim():
    doc = example()
    item = deepcopy(doc["follow_ups"][0])
    item.update(start="2025-04-01", end="2025-04-30", validated_on="2025-05-01")
    item["cash"].update(currency="USD", benefit="150")
    doc["follow_ups"].insert(0, item)
    row = report(Target.model_validate(doc))
    assert "roi_pct" not in row
    assert [(p["currency"], p["roi_pct"]) for p in row["follow_ups"]] == [
        ("AUD", "25.50"), ("USD", "50.00")]
    for change in [{"actual_cost": 0}, {"cost_verified": False}, {"benefit_verified": False}]:
        item["cash"] = dict(doc["follow_ups"][1]["cash"], **change)
        assert report(Target.model_validate(doc))["follow_ups"][-1]["roi_pct"] is None
    item.update(validation="pending", validation_reference=None, validated_on=None, cash=None)
    row = report(Target.model_validate(doc))
    assert row["evidence_status"] == "Follow-up pending"
    assert row["follow_ups"][-1]["met"] is None
    doc["active"] = False
    assert all(p["roi_pct"] is None for p in report(Target.model_validate(doc))["follow_ups"])
    item["start"] = "2025-03-31"
    with pytest.raises(ValidationError):
        Target.model_validate(doc)


def test_migration_round_trip(monkeypatch):
    migration = load_python_file(str(Path(__file__).parents[1] / "alembic" / "versions"),
                                 "0035_outcome_targets.py")
    assert migration.down_revision == "0034_adoption_history"
    with create_engine("sqlite://").begin() as conn:
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(conn)))
        for operation, exists in [(migration.upgrade, True), (migration.downgrade, False),
                                  (migration.upgrade, True)]:
            operation()
            assert inspect(conn).has_table("outcome_target_revisions") is exists
