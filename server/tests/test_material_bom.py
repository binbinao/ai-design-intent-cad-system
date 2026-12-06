"""Material density and the simplified BOM, through the API the browser uses.

ADR-0018 fixes the three-step shape this file pins from outside: the grade is
free text, the density comes from a built-in table when the table knows the
grade, and when it does not the *user* must supply it — the system never guesses
a default.  ADR-0020 fixes the envelope: the numbers in the BOM are an
axis-aligned bounding box and the payload says so.

Every test here drives the real engine through the real HTTP layer, because the
claim being tested is the user-visible one: "this part weighs X g, out of this
material, and here is where that density came from".
"""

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


def create_bracket(client) -> str:
    response = client.post("/api/records", json={"template_id": "bracket"})
    assert response.status_code == 201
    return response.json()["record_id"]


def test_a_grade_from_the_builtin_table_brings_its_density(client):
    record_id = create_bracket(client)

    response = client.put(f"/api/rfqs/{record_id}/material", json={"grade": "PP-T20"})

    assert response.status_code == 200
    material = response.json()["material"]
    assert material["grade"] == "PP-T20"
    assert material["density_g_cm3"] == pytest.approx(1.05, abs=1e-9)
    assert material["density_source"] == "builtin_table"

    # The BOM follows the RFQ's material without a second edit by the user.
    bom = client.get(f"/api/records/{record_id}").json()["bom"]
    assert bom["material_grade"] == "PP-T20"
    assert bom["density_g_cm3"] == pytest.approx(1.05, abs=1e-9)
    assert bom["density_source"] == "builtin_table"
    assert bom["mass_g"] == pytest.approx(bom["volume_mm3"] * 1.05 / 1000, abs=0.01)


def test_an_unknown_grade_is_refused_until_the_user_supplies_the_density(client):
    record_id = create_bracket(client)

    refused = client.put(f"/api/rfqs/{record_id}/material", json={"grade": "PP-T20 XZ9"})

    assert refused.status_code == 422
    failure = refused.json()["failure"]
    assert failure["kind"] == "invalid_parameters"
    # The refusal names the input to fill, not just "bad request", and it says
    # the grade it could not look up.
    assert failure["fields"]["field"] == "material.density_g_cm3"
    assert failure["fields"]["grade"] == "PP-T20 XZ9"
    assert "密度" in failure["message"]

    # Refused, not half-applied: the RFQ still quotes what it quoted, and no
    # mass was invented from a guessed density.
    unchanged = client.get(f"/api/rfqs/{record_id}").json()
    assert unchanged["material"]["grade"] == "PA66-GF30"
    assert client.get(f"/api/records/{record_id}").json()["bom"]["mass_g"] is not None

    supplied = client.put(
        f"/api/rfqs/{record_id}/material",
        json={"grade": "PP-T20 XZ9", "density_g_cm3": 1.12},
    )

    assert supplied.status_code == 200
    material = supplied.json()["material"]
    assert material["grade"] == "PP-T20 XZ9"
    assert material["density_g_cm3"] == pytest.approx(1.12, abs=1e-9)
    # Provenance is the user's, not the table's: the BOM has to be able to say so.
    assert material["density_source"] == "user_input"

    bom = supplied.json()["bom"]
    assert bom["density_source"] == "user_input"
    assert bom["mass_g"] == pytest.approx(bom["volume_mm3"] * 1.12 / 1000, abs=0.01)


def test_a_material_with_no_density_yields_no_weight_anywhere(client):
    """ADR-0018: density unfilled means the weight outputs are *unavailable*.

    A grade can be recorded with its density still unconfirmed — the user typed a
    compound and has not yet got the figure from the supplier.  The system records
    the grade and then refuses to produce any density-derived number: the BOM's
    mass is null, the log's next line records a null mass, and nothing on the
    payload carries a figure computed from a guessed default.
    """
    record_id = create_bracket(client)

    pending = client.put(
        f"/api/rfqs/{record_id}/material",
        json={"grade": "PP-T20 XZ9", "density_g_cm3": None},
    )

    assert pending.status_code == 200
    material = pending.json()["material"]
    assert material["grade"] == "PP-T20 XZ9"
    assert material["density_g_cm3"] is None
    assert material["density_source"] == "missing"

    bom = pending.json()["bom"]
    assert bom["material_grade"] == "PP-T20 XZ9"
    assert bom["density_g_cm3"] is None
    assert bom["mass_g"] is None
    # The numbers that do not depend on density stay: volume is measured, and
    # the envelope is a geometry fact.
    assert bom["volume_mm3"] > 0
    assert bom["envelope_mm"]["x"] > 0

    # A change made while the density is unknown records a null mass, not a
    # number that would later look like a quotation.
    changed = client.post(
        f"/api/records/{record_id}/parameters", json={"changes": {"length": "240 mm"}}
    ).json()
    assert changed["bom"]["mass_g"] is None

    quality = client.get(f"/api/records/{record_id}/changes").json()["changes"][-1]["quality"]
    assert quality["mass_g"] is None
    assert quality["density_g_cm3"] is None
    assert quality["density_source"] == "missing"

    # Filling the density in turns the weight back on, for the same design.
    filled = client.put(
        f"/api/rfqs/{record_id}/material",
        json={"grade": "PP-T20 XZ9", "density_g_cm3": 1.12},
    ).json()
    assert filled["bom"]["mass_g"] == pytest.approx(
        filled["bom"]["volume_mm3"] * 1.12 / 1000, abs=0.01
    )


def test_the_builtin_table_lists_grade_density_and_provenance(client):
    """ADR-0018 gives the table three columns, and the third is the one that earns trust."""
    response = client.get("/api/materials")

    assert response.status_code == 200
    body = response.json()
    rows = body["materials"]
    assert len(rows) >= 1

    for row in rows:
        assert row["grade"] and isinstance(row["grade"], str)
        assert isinstance(row["density_g_cm3"], float) and row["density_g_cm3"] > 0
        # The provenance is a real citation, not a placeholder: it has to say
        # where the number came from, because the table's job is to be credible.
        assert len(row["source"]) > 10
        assert any(token in row["source"] for token in ("ISO", "典型值", "数据表"))

    # The table is public and engine-free, so it answers without a binary.
    assert body["sources"]["builtin_table"] == "内置表"
    assert body["sources"]["user_input"] == "用户输入"

    grades = [row["grade"] for row in rows]
    assert "PA66-GF30" in grades and "PP-T20" in grades
    # Looking a row up by its grade gives the density the BOM would use.
    pp = next(row for row in rows if row["grade"] == "PP-T20")
    assert pp["density_g_cm3"] == pytest.approx(1.05)


def test_the_bom_names_its_envelope_an_axis_aligned_bounding_box(client):
    """ADR-0020: the three numbers are an AABB, and saying so is not optional.

    A user who reads "120 × 60 × 30 mm" as the part's real最大外廓 will misjudge
    whether it fits; for a part placed at an angle the two can differ by 20 %.
    """
    record_id = create_bracket(client)
    body = client.get(f"/api/records/{record_id}").json()

    bom = body["bom"]
    assert bom["envelope_kind"] == "axis_aligned_bounding_box"
    assert set(bom["envelope_mm"]) == {"x", "y", "z"}
    assert bom["envelope_mm"]["x"] == pytest.approx(120.0, abs=0.01)


def test_switching_material_is_not_a_design_change(client, data_dir):
    """ADR-0024: the material is the RFQ's, so swapping it changes no parameter."""
    record_id = create_bracket(client)
    log_file = data_dir / "records" / record_id / "intent.jsonl"
    before = log_file.read_bytes()

    response = client.put(f"/api/rfqs/{record_id}/material", json={"grade": "PP-T20"})

    assert response.status_code == 200
    # The log is byte-for-byte unchanged: no line was appended, and no line was
    # rewritten to carry the new density.
    assert log_file.read_bytes() == before
    assert "PP-T20" not in before.decode("utf-8")
    assert len(client.get(f"/api/records/{record_id}/changes").json()["changes"]) == 1

    # The design did not move either — same revision, same geometry.
    design = client.get(f"/api/records/{record_id}").json()
    assert design["revision"] == 1
    assert design["is_latest"] is True
    assert design["parameters"] == response.json()["parameters"]


def test_switching_material_does_not_rewrite_the_exported_files(client, data_dir):
    """A material change re-derives the BOM, and must leave the geometry alone.

    The preview GLB is served with an immutable cache header keyed on the
    revision's filename, so a material switch that rewrote the same file would
    leave browsers showing the previous bytes as "current".  The geometry is the
    design's; only the material's weight changes.
    """
    record_id = create_bracket(client)
    created = client.get(f"/api/records/{record_id}").json()
    derived = data_dir / "records" / record_id / "derived"
    glb = derived / f"design-{created['revision']:04d}.glb"
    before = glb.read_bytes()

    assert client.put(f"/api/rfqs/{record_id}/material", json={"grade": "PP-T20"}).status_code == 200

    assert glb.read_bytes() == before


def test_each_log_line_keeps_the_density_it_was_weighed_with(client):
    """A line's quality attributes carry the density used, so replay reproduces mass.

    ADR-0018: the density lives on the RFQ and can change after a line is
    written; ADR-0023: each line must still be able to answer "what did this
    design weigh?".  The two hold together only because the density used travels
    inside the line.
    """
    record_id = create_bracket(client)
    heavy = client.post(
        f"/api/records/{record_id}/parameters", json={"changes": {"length": "240 mm"}}
    ).json()
    assert heavy["bom"]["density_g_cm3"] == pytest.approx(1.36)

    # Same design, lighter material.
    switched = client.put(f"/api/rfqs/{record_id}/material", json={"grade": "PP-T20"})
    assert switched.status_code == 200

    # A change made after the switch is weighed with the new density.
    light = client.post(
        f"/api/records/{record_id}/parameters", json={"changes": {"width": "80 mm"}}
    ).json()
    assert light["bom"]["density_g_cm3"] == pytest.approx(1.05)

    entries = client.get(f"/api/records/{record_id}/changes").json()["changes"]
    assert [entry["quality"]["density_g_cm3"] for entry in entries] == [1.36, 1.36, 1.05]
    assert [entry["quality"]["material_grade"] for entry in entries] == [
        "PA66-GF30",
        "PA66-GF30",
        "PP-T20",
    ]

    # Replaying each position reproduces the mass that line recorded — the old
    # ones still 1.36 g/cm³, even though the RFQ now quotes PP-T20.
    for entry in entries:
        replayed = client.get(
            f"/api/records/{record_id}/replay/{entry['sequence']}"
        ).json()
        assert replayed["bom"]["mass_g"] == pytest.approx(
            entry["quality"]["mass_g"], abs=0.01
        ), f"position {entry['sequence']} no longer replays to its recorded mass"
        assert replayed["bom"]["density_g_cm3"] == pytest.approx(
            entry["quality"]["density_g_cm3"]
        )
        assert replayed["bom"]["material_grade"] == entry["quality"]["material_grade"]

    # The latest read is still the design as it stands *now*: same material the
    # RFQ quotes, which is what a quotation has to be built on.
    current = client.get(f"/api/records/{record_id}").json()
    assert current["bom"]["material_grade"] == "PP-T20"
    assert current["bom"]["mass_g"] == pytest.approx(light["bom"]["mass_g"], abs=0.01)


def test_undo_and_redo_are_weighed_with_the_material_the_rfq_quotes_now(client):
    """Undo appends a *new* line, so it records today's density — not an old one.

    The two material rules only look contradictory. A past position replays with
    the density its own line recorded; an undo is a new change happening now, so
    it is weighed with the material the RFQ currently quotes and records exactly
    that. Anything else would put a density in a fresh line that the RFQ never
    held.
    """
    record_id = create_bracket(client)
    client.post(
        f"/api/records/{record_id}/parameters", json={"changes": {"length": "240 mm"}}
    )
    client.put(f"/api/rfqs/{record_id}/material", json={"grade": "PP-T20"})

    undone = client.post(f"/api/records/{record_id}/undo").json()
    assert undone["bom"]["material_grade"] == "PP-T20"
    assert undone["bom"]["density_g_cm3"] == pytest.approx(1.05)
    assert undone["parameters"]["length"] == "120 mm"

    redone = client.post(f"/api/records/{record_id}/redo").json()
    assert redone["bom"]["material_grade"] == "PP-T20"
    assert redone["bom"]["density_g_cm3"] == pytest.approx(1.05)
    assert redone["parameters"]["length"] == "240 mm"

    entries = client.get(f"/api/records/{record_id}/changes").json()["changes"]
    for entry in entries[2:]:  # the two revert lines appended after the material switch
        assert entry["quality"]["material_grade"] == "PP-T20"
        assert entry["quality"]["density_g_cm3"] == pytest.approx(1.05)

    # And replaying them reproduces their mass from the density they recorded.
    latest_entry = entries[-1]
    replayed = client.get(f"/api/records/{record_id}/replay/{latest_entry['sequence']}").json()
    assert replayed["bom"]["mass_g"] == pytest.approx(latest_entry["quality"]["mass_g"], abs=0.01)
