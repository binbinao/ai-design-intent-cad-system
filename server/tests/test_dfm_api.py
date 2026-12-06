"""The wall-thickness verdict as the browser receives it.

Seam A again, but read through the one door the UI actually uses.  What matters
here is only what the browser needs in order to do its two jobs: show a row with
an actual value against a threshold, and light up the matching patch of model.

The engine is real; only the transport is stubbed.
"""

import json

import pytest
from app.settings import Settings
from fastapi.testclient import TestClient


@pytest.fixture
def settings(engine_settings, repo_root, data_dir) -> Settings:
    return Settings(
        solidcraft_cli=engine_settings["cli"],
        solidcraft_version=engine_settings["version"],
        derive_timeout_seconds=float(engine_settings["timeout"]),
        data_dir=data_dir,
        repo_root=repo_root,
    )


@pytest.fixture
def client(settings, monkeypatch):
    from app import main

    monkeypatch.setattr(main, "get_settings", lambda: settings)
    return TestClient(main.create_app())


def _thin_enclosure(client) -> dict:
    """The enclosure whose boss wall is 1.5 mm against a 2 mm suggestion."""
    created = client.post("/api/records", json={"template_id": "housing"})
    assert created.status_code == 201
    return created.json()


def test_the_browser_receives_the_measured_thickness_with_its_threshold(client):
    body = _thin_enclosure(client)

    walls = [item for item in body["violations"] if item["rule"] == "min_wall_thickness"]
    assert len(walls) == 1
    violation = walls[0]

    assert violation["actual"] == pytest.approx(1.4999, abs=0.01)
    assert violation["threshold"] == 2.0
    assert violation["unit"] == "mm"
    assert violation["id"], "a row needs a key stable across a re-derivation"
    assert violation["highlight"]["material"].startswith("dfm-")


def test_the_highlight_name_the_browser_is_given_is_the_one_in_the_glb(client):
    body = _thin_enclosure(client)
    violation = next(
        item for item in body["violations"] if item["rule"] == "min_wall_thickness"
    )

    glb = client.get(body["glb_url"])
    assert glb.status_code == 200
    json_length = int.from_bytes(glb.content[12:16], "little")
    gltf = json.loads(glb.content[20 : 20 + json_length])

    assert violation["highlight"]["material"] in {
        material["name"] for material in gltf["materials"]
    }


def test_the_payload_reports_what_the_geometry_tier_measured(client):
    body = _thin_enclosure(client)

    dfm = body["dfm"]
    assert dfm["thresholds"]["min_wall_mm"] == 2.0

    housing = next(item for item in dfm["thickness"]["bodies"] if item["body"] == "Housing")
    assert housing["below_min"] == 198
    assert housing["measured"] == 396
    assert housing["thinnest"]["thickness"] == pytest.approx(1.4999, abs=0.01)

    # The check ran, and it is the geometry tier: it can only be reported
    # together with a model, which is exactly why it carries the rebuild delay.
    assert body["glb_url"]
    assert [item["material"] for item in dfm["highlighted"]] == [
        item["highlight"]["material"]
        for item in body["violations"]
        if item["highlight"] is not None
    ]


def test_a_compliant_bracket_comes_back_with_no_wall_violation(client):
    created = client.post("/api/records", json={"template_id": "bracket"})
    assert created.status_code == 201
    body = created.json()

    assert [item for item in body["violations"] if item["rule"] == "min_wall_thickness"] == []
    bracket = next(item for item in body["dfm"]["thickness"]["bodies"] if item["body"] == "Bracket")
    assert bracket["below_min"] == 0
    assert body["dfm"]["highlighted"] == []


def test_a_thin_design_still_serves_its_model(client):
    """ADR-0007 over HTTP: the violation is a report, not a refusal."""
    body = _thin_enclosure(client)

    assert body["violations"], "this design is supposed to be thin"
    assert client.get(body["glb_url"]).status_code == 200
    assert client.get(f"/api/records/{body['record_id']}/export/step").status_code == 200
    assert body["bom"]["mass_g"] > 0
