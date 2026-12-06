"""The HTTP surface the browser talks to.

This is still seam A, reached over HTTP: the same deriver, the same intent
record, the same engine.  What is new here is only what the ticket's acceptance
criteria talk about in browser terms — listing templates with their parameters,
changing a parameter, getting a GLB back, and being told *why* a change failed.

The tests drive the real engine; the only thing stubbed is the transport.
"""

import json

import pytest
from fastapi.testclient import TestClient

from app.settings import Settings
from app.template import load_template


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


def test_template_list_shows_the_parameters_a_user_can_change(client, bracket_template):
    response = client.get("/api/templates")
    assert response.status_code == 200

    templates = response.json()["templates"]
    bracket = next(t for t in templates if t["id"] == "bracket")

    names = [parameter["name"] for parameter in bracket["parameters"]]
    assert "length" in names and "wall_thickness" in names

    length = next(p for p in bracket["parameters"] if p["name"] == "length")
    assert length["unit"] == "mm"
    assert length["min"] == 40
    assert length["max"] == 400
    assert length["default"] == 120

    # The template's own version travels with it, because a record has to name it.
    assert bracket["version"] == load_template(bracket_template).version


def test_opening_a_record_derives_geometry_the_browser_can_render(client):
    response = client.post("/api/records", json={"template_id": "bracket"})
    assert response.status_code == 201
    body = response.json()

    assert body["revision"] == 1
    assert body["envelope_mm"] == pytest.approx([120.0, 60.0, 30.0], abs=0.01)
    assert body["bom"]["material_grade"] == "PA66-GF30"
    assert body["violations"] == []

    glb = client.get(body["glb_url"])
    assert glb.status_code == 200
    assert glb.headers["content-type"] == "model/gltf-binary"
    assert glb.content[:4] == b"glTF"


def test_editing_one_parameter_returns_new_geometry_and_a_new_log_line(client):
    created = client.post("/api/records", json={"template_id": "bracket"}).json()
    record_id = created["record_id"]

    response = client.post(
        f"/api/records/{record_id}/parameters",
        json={"changes": {"length": "240 mm"}},
    )
    assert response.status_code == 200
    updated = response.json()

    assert updated["revision"] == 2
    assert updated["envelope_mm"] == pytest.approx([240.0, 60.0, 30.0], abs=0.01)
    assert updated["glb_url"] != created["glb_url"]
    assert updated["bom"]["mass_g"] > created["bom"]["mass_g"]

    log = client.get(f"/api/records/{record_id}/changes").json()["changes"]
    assert len(log) == 2
    assert log[-1]["source_channel"] == "direct_edit"
    assert log[-1]["changed"] == {"length": "240 mm"}
    assert log[-1]["engine_version"]
    assert log[-1]["template"]["version"]


def test_a_refused_change_never_appears_in_the_record(client):
    created = client.post("/api/records", json={"template_id": "bracket"}).json()
    record_id = created["record_id"]
    before = client.get(f"/api/records/{record_id}/changes").json()["changes"]

    for bad in ({"length": "9999 mm"}, {"wall_thickness": "12 mm"}, {"nope": "1 mm"}):
        assert client.post(f"/api/records/{record_id}/parameters", json={"changes": bad}).status_code == 422

    after = client.get(f"/api/records/{record_id}/changes").json()["changes"]
    # Byte-for-byte unchanged: no line was added and none was rewritten.
    assert after == before


def test_the_record_is_only_ever_appended_to(client):
    created = client.post("/api/records", json={"template_id": "bracket"}).json()
    record_id = created["record_id"]
    first = client.get(f"/api/records/{record_id}/changes").json()["changes"]

    client.post(f"/api/records/{record_id}/parameters", json={"changes": {"width": "80 mm"}})
    second = client.get(f"/api/records/{record_id}/changes").json()["changes"]

    assert second[: len(first)] == first
    assert len(second) == len(first) + 1


def test_every_recorded_line_carries_the_mass_it_produced(client):
    created = client.post("/api/records", json={"template_id": "bracket"}).json()
    record_id = created["record_id"]

    client.post(f"/api/records/{record_id}/parameters", json={"changes": {"length": "240 mm"}})

    log = client.get(f"/api/records/{record_id}/changes").json()["changes"]
    assert [line["quality"]["mass_g"] for line in log] == pytest.approx(
        [created["bom"]["mass_g"], 103.66], abs=0.01
    )
    assert all(line["quality"]["density_g_cm3"] == 1.36 for line in log)


def test_a_rejected_parameter_reports_the_reason_and_serves_no_geometry(client):
    created = client.post("/api/records", json={"template_id": "bracket"}).json()
    record_id = created["record_id"]

    response = client.post(
        f"/api/records/{record_id}/parameters",
        json={"changes": {"length": "9999 mm"}},
    )

    assert response.status_code == 422
    failure = response.json()["failure"]
    assert failure["kind"] == "invalid_parameters"
    # Structured so the UI can point at the field instead of parsing prose.
    assert failure["fields"]["parameter"] == "length"
    assert failure["fields"]["minimum"] == "40"
    assert failure["fields"]["maximum"] == "400"
    assert failure["fields"]["value"] == "9999"

    # The previous revision's GLB is still there and unchanged — the UI refuses
    # to show it, and the server gives it no way to pretend it is current.
    assert client.get(created["glb_url"]).status_code == 200
    # Revision 2 was never built, so asking for it is a plain 404.
    assert client.get(f"/api/records/{record_id}/preview/design-0002.glb").status_code == 404

    # The refused change left no trace in the record: it never became a design.
    log = client.get(f"/api/records/{record_id}/changes").json()["changes"]
    assert len(log) == 1


def test_a_timeout_surfaces_as_a_timeout_not_as_the_previous_geometry(
    monkeypatch, engine_settings, repo_root, data_dir
):
    from app import main

    settings = Settings(
        solidcraft_cli=engine_settings["cli"],
        solidcraft_version=engine_settings["version"],
        derive_timeout_seconds=float(engine_settings["timeout"]),
        data_dir=data_dir,
        repo_root=repo_root,
    )
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    client = TestClient(main.create_app())
    created = client.post("/api/records", json={"template_id": "bracket"}).json()

    impatient = Settings(
        solidcraft_cli=settings.solidcraft_cli,
        solidcraft_version=settings.solidcraft_version,
        derive_timeout_seconds=0.001,
        data_dir=settings.data_dir,
        repo_root=settings.repo_root,
    )
    monkeypatch.setattr(main, "get_settings", lambda: impatient)

    response = client.post(
        f"/api/records/{created['record_id']}/parameters",
        json={"changes": {"length": "240 mm"}},
    )

    assert response.status_code == 504
    assert response.json()["failure"]["kind"] == "timeout"

    # No revision 2 geometry exists to be mistaken for the new one.
    assert client.get(f"/api/records/{created['record_id']}/preview/design-0002.glb").status_code == 404

    log = client.get(f"/api/records/{created['record_id']}/changes").json()["changes"]
    assert len(log) == 1


def test_an_unknown_template_is_reported_by_name(client):
    response = client.post("/api/records", json={"template_id": "no-such-family"})

    assert response.status_code == 404
    assert "no-such-family" in response.json()["failure"]["message"]


def test_the_server_refuses_to_start_without_a_usable_engine(monkeypatch, repo_root, data_dir):
    from app import main
    from app.errors import DerivationFailure, ErrorKind

    def explode():
        raise DerivationFailure(
            kind=ErrorKind.ENGINE_UNCONFIGURED,
            message="引擎未配置:SOLIDCRAFT_CLI 环境变量为空。",
        )

    monkeypatch.setattr(main, "get_settings", explode)
    client = TestClient(main.create_app())

    response = client.get("/api/templates")

    assert response.status_code == 503
    body = response.json()["failure"]
    assert body["kind"] == "engine_unconfigured"
    assert "SOLIDCRAFT_CLI" in body["message"]
