"""Seam A: the deriver entry point.

Input:  an RFQ (whose material and unmet requirements travel with the design)
        plus an intent record, a replay target and a template folder.
Output: GLB, STEP, a simplified BOM, DFM violations — and the provenance that
        makes the record reproducible.

These tests drive the real engine.  They assert external behaviour only: the
numbers the engine reports for a known design, the files that come out, and the
failure modes the user must see.  Nothing here asserts *how many* engine calls
are made or in what order.
"""

import json

import pytest

from app.deriver import derive
from app.intent import append_change, read_changes, start_record
from app.rfq import Material, Rfq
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


PLA_Grade = Material(grade="PA66-GF30", density_g_cm3=1.36, density_source="builtin_table")


def test_derive_default_bracket_produces_geometry_bom_and_no_violations(
    settings, bracket_template, scratch
):
    template = load_template(bracket_template)
    record = scratch / "intent.jsonl"
    start_record(
        record,
        template_id=template.template_id,
        parameters={
            "length": "120 mm",
            "width": "60 mm",
            "height": "30 mm",
            "wall_thickness": "2.5 mm",
            "draft_angle": "1.5 deg",
            "hole_diameter": "6 mm",
            "hole_inset": "12 mm",
        },
        engine_version=settings.solidcraft_version,
        template_version=template.version,
    )

    result = derive(
        rfq=Rfq.new("derive-test-0001", PLA_Grade),
        record_path=record,
        template_dir=bracket_template,
        out_dir=scratch / "out",
        settings=settings,
    )

    # Geometry facts measured against this engine build, recorded in
    # docs/research/generator-packages-verification.md.
    assert result.envelope_mm == pytest.approx((120.0, 60.0, 30.0), abs=0.01)
    assert result.volume_mm3 == pytest.approx(41717.63, abs=0.01)

    # Simplified BOM: weight is volume x the density the caller supplied, and the
    # density's provenance travels with it (ADR-0018).
    assert result.bom.grade == "PA66-GF30"
    assert result.bom.density_g_cm3 == 1.36
    assert result.bom.density_source == "builtin_table"
    assert result.bom.mass_g == pytest.approx(41717.63 * 1.36 / 1000, abs=0.01)
    assert result.bom.envelope_mm == pytest.approx((120.0, 60.0, 30.0), abs=0.01)

    # A 2.5 mm wall on this template is above the 2 mm suggestion, so the only
    # possible violation is draft, and 1.5 deg exceeds the 1 deg suggestion.
    assert result.violations == []

    # The export is a real glTF binary and a real STEP file.
    assert result.glb_path.read_bytes()[:4] == b"glTF"
    assert b"ISO-10303-21" in result.step_path.read_bytes()[:200]

    assert result.engine_version == settings.solidcraft_version
