"""P0-2 / P1-4: the commercial layer may not invent geometry or numbers.

Two failures from the review live here, both about a *commercial* edit quietly
touching something it does not own:

* **P0-2** changing the material used to re-derive the head line and write
  `design-{head}.glb`.  When the head was a record-tier change (which by
  definition has no build of its own), that file named a build the record never
  made — two volumes for one revision, and a deliverable whose report disagreed
  with the STEP it shipped.  The BOM only ever needs `volume × density`, so a
  material change must recompute the BOM and write no geometry at all.
* **P1-4** an infinite density was accepted and `rfq.json` was written with the
  non-standard `Infinity` token.  A density that is not a finite positive number
  is not a density; it is refused, and the writer never emits non-JSON numbers.
"""

import json
import math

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


def opened(client: TestClient, family: str = "housing") -> dict:
    created = client.post("/api/records", json={"template_id": family})
    assert created.status_code == 201, created.text
    return created.json()


def derived_names(settings: Settings, record_id: str) -> list[str]:
    directory = settings.data_dir / "records" / record_id / "derived"
    return sorted(path.name for path in directory.iterdir() if path.is_file())


# -- P0-2: a material change writes no geometry ----------------------------


def test_changing_the_material_of_a_record_tier_head_writes_no_geometry(client, settings):
    """The reviewed sequence, exactly: draft-only line, then a material switch.

    Line 2 has no build of its own (ADR-0011 carries line 1's).  The material
    switch used to derive line 2 again and write `design-0002.glb`, a build the
    record never made — so revision 2 had one volume in the log and another in a
    file, and the deliverable shipped a STEP whose volume the report disagreed
    with.
    """
    record = opened(client)
    record_id = record["record_id"]
    changed = client.post(
        f"/api/records/{record_id}/parameters",
        json={"changes": {"draft_angle": "3 deg"}},
    ).json()
    assert changed["geometry_pending"]["revision"] == 1

    before = derived_names(settings, record_id)
    assert before == ["design-0001.glb", "design-0001.step"]

    switched = client.put(f"/api/rfqs/{record_id}/material", json={"grade": "PP-T20"})
    assert switched.status_code == 200, switched.text

    # Nothing was exported: the revision's geometry is whoever's build it was.
    assert derived_names(settings, record_id) == before, (
        "材料变更凭空造出了几何文件"
    )
    assert switched.json()["glb_url"].endswith("design-0001.glb")


def test_one_revision_has_exactly_one_volume_after_a_material_switch(client, settings):
    """The number the report quotes and the number the payload shows are one number."""
    record = opened(client)
    record_id = record["record_id"]
    client.post(
        f"/api/records/{record_id}/parameters",
        json={"changes": {"draft_angle": "3 deg"}},
    )

    switched = client.put(f"/api/rfqs/{record_id}/material", json={"grade": "PP-T20"}).json()
    read_back = client.get(f"/api/records/{record_id}").json()

    assert switched["revision"] == read_back["revision"] == 2
    assert switched["volume_mm3"] == pytest.approx(read_back["volume_mm3"], abs=0.01)
    # The mass follows the new density from the *same* volume: BOM arithmetic,
    # no rebuild needed.
    assert switched["bom"]["density_g_cm3"] == pytest.approx(1.05)
    assert switched["bom"]["mass_g"] == pytest.approx(
        switched["volume_mm3"] * 1.05 / 1000, abs=0.01
    )


def test_a_material_switch_on_a_marker_head_writes_no_geometry_and_no_stale_claim(
    client, settings
):
    """A marker moved nothing, so its design is the build on disk.

    Saying "the model is older than these numbers" would be false — the numbers
    *are* that model's — so the payload must not carry `geometry_pending`, and
    nothing may be exported.
    """
    record = opened(client)
    record_id = record["record_id"]
    marked = client.post(f"/api/records/{record_id}/milestones", json={"label": "方案 A"}).json()
    assert marked["geometry_pending"] is None
    before = derived_names(settings, record_id)

    switched = client.put(f"/api/rfqs/{record_id}/material", json={"grade": "PP-T20"})
    assert switched.status_code == 200, switched.text
    body = switched.json()

    assert derived_names(settings, record_id) == before
    assert body["geometry_pending"] is None
    assert body["glb_url"].endswith("design-0001.glb")
    assert body["volume_mm3"] == pytest.approx(record["volume_mm3"], abs=0.01)
    assert body["bom"]["mass_g"] == pytest.approx(record["volume_mm3"] * 1.05 / 1000, abs=0.01)


def test_the_deliverable_report_and_its_step_describe_the_same_geometries(client, settings):
    """P0-2's customer-visible consequence, asserted on the archive.

    The report's volume must be the volume of the file next to it.  The STEP is
    line 1's build, so the report must quote line 1's volume — not a number from
    a phantom rebuild of line 2.
    """
    import io
    import zipfile

    record = opened(client)
    record_id = record["record_id"]
    original_volume = record["volume_mm3"]
    client.post(
        f"/api/records/{record_id}/parameters",
        json={"changes": {"draft_angle": "3 deg"}},
    )
    step_before = (
        settings.data_dir / "records" / record_id / "derived" / "design-0001.step"
    ).read_bytes()

    client.put(f"/api/rfqs/{record_id}/material", json={"grade": "PP-T20"})

    archive = client.get(f"/api/records/{record_id}/deliverable")
    assert archive.status_code == 200, archive.text
    package = zipfile.ZipFile(io.BytesIO(archive.content))
    report = package.read("report.html").decode("utf-8")

    assert package.read("deliverable.step") == step_before
    assert f"{original_volume:.2f} mm³" in report
    assert "1.05 g/cm³" in report


# -- P1-4: the density has to be a real number -----------------------------


@pytest.mark.parametrize("bad", [float("inf"), float("nan")])
def test_a_non_finite_density_is_refused_and_writes_nothing(client, settings, bad):
    record = opened(client, "bracket")
    record_id = record["record_id"]
    document_path = settings.data_dir / "records" / record_id / "rfq.json"
    before = document_path.read_bytes()

    response = client.put(
        f"/api/rfqs/{record_id}/material",
        json={"grade": "PP-T20 XZ9", "density_g_cm3": bad},
    )

    assert response.status_code == 422, response.text
    failure = response.json()["failure"]
    assert failure["kind"] == "invalid_parameters"
    assert failure["fields"]["field"] == "material.density_g_cm3"
    assert document_path.read_bytes() == before, "被拒绝的密度仍然写进了 rfq.json"


def test_every_written_rfq_is_strict_json(data_dir):
    """`allow_nan=False` at the writer, so a bad value can never leak to disk."""
    from app import rfq as rfq_doc
    from app.errors import DerivationFailure
    from app.rfq import Customer, IntentRecordRef, Material
    from app.store import RecordPaths, _write_rfq

    directory = data_dir / "strict-0001"
    paths = RecordPaths(record_id="strict-0001", directory=directory)
    document = rfq_doc.Rfq(
        rfq_id="strict-0001",
        created_at="2026-01-01T00:00:00Z",
        customer=Customer(name="某客户"),
        material=Material(
            grade="PP-T20", density_g_cm3=float("inf"), density_source="user_input"
        ),
        intent_record=IntentRecordRef(id="strict-0001"),
    )

    with pytest.raises((DerivationFailure, ValueError)):
        _write_rfq(paths, document)

    # Refused before the file was replaced: nothing on disk carries a token that
    # is not JSON.
    assert not paths.meta_file.exists() or "Infinity" not in paths.meta_file.read_text(
        encoding="utf-8"
    )


def test_a_well_formed_rfq_is_readable_by_a_strict_json_parser(data_dir):
    """The positive half: a normal write passes the same strict parser."""
    from app import rfq as rfq_doc
    from app.rfq import Customer, IntentRecordRef, Material
    from app.store import RecordPaths, _write_rfq

    paths = RecordPaths(record_id="strict-0002", directory=data_dir / "strict-0002")
    _write_rfq(
        paths,
        rfq_doc.Rfq(
            rfq_id="strict-0002",
            created_at="2026-01-01T00:00:00Z",
            customer=Customer(name="某客户"),
            material=Material(grade="PP-T20", density_g_cm3=1.05, density_source="user_input"),
            intent_record=IntentRecordRef(id="strict-0002"),
        ),
    )

    parsed = json.loads(
        paths.meta_file.read_text(encoding="utf-8"), parse_constant=_reject_constant
    )
    assert parsed["material"]["density_g_cm3"] == pytest.approx(1.05)


def _reject_constant(name: str):
    raise AssertionError(f"非标准 JSON 常量落盘:{name}")


def test_a_sane_density_is_still_accepted(client):
    record = opened(client, "bracket")
    response = client.put(
        f"/api/rfqs/{record['record_id']}/material", json={"grade": "PA6-GF15"}
    )
    assert response.status_code == 200
    assert math.isfinite(response.json()["material"]["density_g_cm3"])
