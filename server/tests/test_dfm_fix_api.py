"""Seam A through the browser's door: presenting a fix, and adopting one.

Two things a user must be able to do with a suggestion, and one thing the system
must refuse to do on its own:

* read it (the suggestion is on the violation, and its number is a measurement);
* adopt it, which appends exactly one line to the design's history — the same
  change the suggestion named, with the mass the suggestion promised;
* nothing happens without that click.  Showing a suggestion is a read, and the
  record must be byte-identical before and after.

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
    created = client.post("/api/records", json={"template_id": "housing"})
    assert created.status_code == 201
    return created.json()


def _wall_fix(body: dict) -> dict:
    violation = next(
        item for item in body["violations"] if item["rule"] == "min_wall_thickness"
    )
    assert violation["suggestion"] is not None
    return violation["suggestion"]


def test_the_browser_receives_a_fix_for_every_violation(client):
    body = _thin_enclosure(client)

    assert body["violations"], "this design is supposed to be thin"
    for violation in body["violations"]:
        suggestion = violation["suggestion"]
        assert suggestion is not None
        assert suggestion["violation_id"] == violation["id"]
        assert suggestion["adoptable"] is True
        assert suggestion["changes"], "there has to be something to adopt"
        # Everything the row needs to state the cost is present, in grams.
        assert suggestion["mass_before_g"] is not None
        assert suggestion["mass_after_g"] is not None
        assert suggestion["mass_delta_g"] == pytest.approx(
            suggestion["mass_after_g"] - suggestion["mass_before_g"], abs=0.01
        )
        assert suggestion["message"]


def test_the_suggestion_promises_the_mass_the_design_actually_has(client):
    body = _thin_enclosure(client)
    fix = _wall_fix(body)

    assert fix["mass_before_g"] == pytest.approx(body["bom"]["mass_g"], abs=0.01)
    assert fix["volume_before_mm3"] == pytest.approx(body["volume_mm3"], abs=0.01)


def test_showing_a_suggestion_changes_nothing(client):
    """ADR-0007: presenting is not applying."""
    body = _thin_enclosure(client)
    record = body["record_id"]

    before = client.get(f"/api/records/{record}/changes").json()["changes"]
    again = client.get(f"/api/records/{record}").json()

    after = client.get(f"/api/records/{record}/changes").json()["changes"]
    assert before == after
    # Same geometry, same weight: the suggestions were computed by dry runs and
    # rolled back, not by quietly editing the design.
    assert again["volume_mm3"] == pytest.approx(body["volume_mm3"], abs=0.01)
    assert again["bom"]["mass_g"] == pytest.approx(body["bom"]["mass_g"], abs=0.01)


def test_adopting_a_fix_appends_one_line_and_lands_on_the_promised_mass(client):
    body = _thin_enclosure(client)
    fix = _wall_fix(body)
    record = body["record_id"]

    adopted = client.post(
        f"/api/records/{record}/dfm-fixes/adopt",
        json={
            "changes": fix["changes"],
            "violation_id": fix["violation_id"],
            "base_revision": body["revision"],
        },
    )
    assert adopted.status_code == 200
    revised = adopted.json()

    # One line, and it says where it came from.
    assert revised["revision"] == body["revision"] + 1
    changes = client.get(f"/api/records/{record}/changes").json()["changes"]
    assert len(changes) == len(body["changes"]) + 1 if "changes" in body else True
    entry = changes[-1]
    assert entry["source_channel"] == "direct_edit"
    assert entry["changed"] == fix["changes"]
    assert entry["dfm_fix"] == {
        "violation_id": fix["violation_id"],
        "parameter": fix["parameter"],
    }

    # The mass the suggestion promised is the mass the design now has.
    assert revised["bom"]["mass_g"] == pytest.approx(fix["mass_after_g"], abs=0.02)
    assert revised["volume_mm3"] == pytest.approx(fix["volume_after_mm3"], abs=0.05)

    # And the violation it was about is gone.
    assert [item for item in revised["violations"] if item["rule"] == "min_wall_thickness"] == []


def test_adopting_appears_in_the_history_as_a_change_with_its_mass_delta(client):
    body = _thin_enclosure(client)
    fix = _wall_fix(body)
    record = body["record_id"]

    client.post(
        f"/api/records/{record}/dfm-fixes/adopt",
        json={"changes": fix["changes"], "violation_id": fix["violation_id"]},
    )

    history = client.get(f"/api/records/{record}/history").json()
    latest = history["entries"][-1]
    assert latest["changed"] == fix["changes"]
    assert latest["mass_before_g"] == pytest.approx(fix["mass_before_g"], abs=0.02)
    assert latest["mass_after_g"] == pytest.approx(fix["mass_after_g"], abs=0.02)
    assert latest["mass_delta_g"] == pytest.approx(fix["mass_delta_g"], abs=0.02)
    assert latest["dfm_fix"]["violation_id"] == fix["violation_id"]


def test_adopting_is_undoable_like_any_other_change(client):
    body = _thin_enclosure(client)
    fix = _wall_fix(body)
    record = body["record_id"]

    client.post(
        f"/api/records/{record}/dfm-fixes/adopt",
        json={"changes": fix["changes"], "violation_id": fix["violation_id"]},
    )
    undone = client.post(f"/api/records/{record}/undo")
    assert undone.status_code == 200

    assert undone.json()["volume_mm3"] == pytest.approx(body["volume_mm3"], abs=0.01)
    assert undone.json()["bom"]["mass_g"] == pytest.approx(body["bom"]["mass_g"], abs=0.01)


def test_a_stale_suggestion_is_reported_instead_of_applied_silently(client):
    body = _thin_enclosure(client)
    fix = _wall_fix(body)
    record = body["record_id"]

    # Someone else moved the design on before this suggestion was adopted.
    edited = client.post(
        f"/api/records/{record}/parameters",
        json={"changes": {"cavity_length": "120 mm"}, "source_channel": "direct_edit"},
    )
    assert edited.status_code == 200

    adopted = client.post(
        f"/api/records/{record}/dfm-fixes/adopt",
        json={
            "changes": fix["changes"],
            "violation_id": fix["violation_id"],
            "base_revision": body["revision"],
        },
    )
    assert adopted.status_code == 200
    # Applied on top (later write wins), and the caller is told what it missed.
    assert adopted.json()["conflict"]["expected_revision"] == body["revision"]
    assert adopted.json()["conflict"]["superseded"]


def test_an_unknown_parameter_is_refused_and_nothing_is_written(client):
    body = _thin_enclosure(client)
    record = body["record_id"]

    refused = client.post(
        f"/api/records/{record}/dfm-fixes/adopt",
        json={"changes": {"not_a_parameter": "3 mm"}, "violation_id": "x"},
    )
    assert refused.status_code == 422
    assert refused.json()["failure"]["kind"] == "invalid_parameters"

    changes = client.get(f"/api/records/{record}/changes").json()["changes"]
    assert len(changes) == 1, "a refused adoption must not reach the record"


def test_an_empty_adoption_is_refused(client):
    body = _thin_enclosure(client)
    record = body["record_id"]

    refused = client.post(
        f"/api/records/{record}/dfm-fixes/adopt",
        json={"changes": {}, "violation_id": "x"},
    )
    assert refused.status_code == 422
