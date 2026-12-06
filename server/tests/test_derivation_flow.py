"""Seam A, second slice: a parameter change produces new geometry and one log line.

This is the ticket's core claim, end to end on the server side:

    user edits one parameter
      -> the change is appended to the intent record (one JSON Lines line)
      -> the deriver rebuilds from the record
      -> the GLB is different geometry, and the BOM follows

And the guardrails the same claim depends on: a failed or timed-out derivation
must raise, never hand back the previous geometry.
"""

import json

import pytest

from app.deriver import derive
from app.errors import DerivationFailure, ErrorKind
from app.intent import append_change, read_changes, start_record
from app.rfq import Material, Rfq
from app.settings import Settings
from app.template import load_template

DEFAULTS = {
    "length": "120 mm",
    "width": "60 mm",
    "height": "30 mm",
    "wall_thickness": "2.5 mm",
    "draft_angle": "1.5 deg",
    "hole_diameter": "6 mm",
    "hole_inset": "12 mm",
}

PA66 = Material(grade="PA66-GF30", density_g_cm3=1.36, density_source="builtin_table")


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
def record(scratch, bracket_template, settings):
    template = load_template(bracket_template)
    path = scratch / "intent.jsonl"
    start_record(
        path,
        template_id=template.template_id,
        parameters=DEFAULTS,
        engine_version=settings.solidcraft_version,
        template_version=template.version,
    )
    return path


def derive_now(record, scratch, settings, bracket_template, replay_to=None):
    return derive(
        rfq=Rfq.new("derive-test-0001", PA66),
        record_path=record,
        template_dir=bracket_template,
        out_dir=scratch / "out",
        settings=settings,
        replay_to=replay_to,
    )


def test_changing_length_changes_geometry_and_the_bom_together(
    record, scratch, settings, bracket_template
):
    before = derive_now(record, scratch, settings, bracket_template)
    assert before.envelope_mm[0] == pytest.approx(120.0, abs=0.01)

    template = load_template(bracket_template)
    append_change(
        record,
        template_id=template.template_id,
        template_version=template.version,
        engine_version=settings.solidcraft_version,
        parameters={**DEFAULTS, "length": "240 mm"},
        changed={"length": "240 mm"},
        source="direct_edit",
        quality=before.quality(),
    )

    after = derive_now(record, scratch, settings, bracket_template)

    # The known-good pair from docs/research/generator-packages-verification.md:
    # 120 -> 240 mm doubles the outer length and moves the volume by exactly the
    # extended section, which is 120 x 60 x 30 minus the wall.
    assert after.envelope_mm == pytest.approx((240.0, 60.0, 30.0), abs=0.01)
    assert after.volume_mm3 == pytest.approx(76217.63, abs=0.01)
    assert after.bom.mass_g == pytest.approx(76217.63 * 1.36 / 1000, abs=0.01)
    assert after.bom.mass_g > before.bom.mass_g

    # Different geometry on disk, not a rewritten copy of the old file.
    assert before.glb_path != after.glb_path
    assert before.glb_path.read_bytes() != after.glb_path.read_bytes()


def test_each_change_appends_one_line_recording_channel_time_engine_and_template(
    record, scratch, settings, bracket_template
):
    before = derive_now(record, scratch, settings, bracket_template)
    template = load_template(bracket_template)

    append_change(
        record,
        template_id=template.template_id,
        template_version=template.version,
        engine_version=settings.solidcraft_version,
        parameters={**DEFAULTS, "wall_thickness": "1.8 mm"},
        changed={"wall_thickness": "1.8 mm"},
        source="direct_edit",
        quality=before.quality(),
    )

    lines = [json.loads(raw) for raw in record.read_text().splitlines() if raw.strip()]
    assert len(lines) == 2

    entry = lines[-1]
    assert entry["source_channel"] == "direct_edit"
    assert entry["recorded_at"].endswith("Z")
    assert entry["engine_version"] == settings.solidcraft_version
    assert entry["template"] == {
        "id": template.template_id,
        "version": template.version,
    }
    assert entry["changed"] == {"wall_thickness": "1.8 mm"}
    assert entry["parameters"]["wall_thickness"] == "1.8 mm"
    assert entry["parameters"]["length"] == "120 mm"

    # The mass the user was looking at when they made the change travels with it,
    # together with the density it was computed from (ADR-0023).
    assert entry["quality"]["mass_g"] == pytest.approx(before.bom.mass_g, abs=0.01)
    assert entry["quality"]["density_g_cm3"] == 1.36
    assert entry["quality"]["density_source"] == "builtin_table"


def test_replaying_the_same_record_twice_yields_the_same_geometry(
    record, scratch, settings, bracket_template
):
    first = derive_now(record, scratch, settings, bracket_template)
    second = derive_now(record, scratch, settings, bracket_template)

    assert first.volume_mm3 == second.volume_mm3
    assert first.bom.as_dict() == second.bom.as_dict()
    # Same content, therefore same bytes: the glTF JSON chunk names the file
    # after its stem, so we compare the payload the renderer actually consumes.
    assert _glb_payload(first.glb_path) == _glb_payload(second.glb_path)


def test_a_thin_wall_is_reported_as_a_geometry_tier_violation(
    record, scratch, settings, bracket_template
):
    result = derive_now(record, scratch, settings, bracket_template)
    assert result.violations == []

    template = load_template(bracket_template)
    append_change(
        record,
        template_id=template.template_id,
        template_version=template.version,
        engine_version=settings.solidcraft_version,
        parameters={**DEFAULTS, "wall_thickness": "1.2 mm"},
        changed={"wall_thickness": "1.2 mm"},
        source="direct_edit",
        quality=result.quality(),
    )

    thin = derive_now(record, scratch, settings, bracket_template)

    thickness = [v for v in thin.violations if v.rule == "min_wall_thickness"]
    assert len(thickness) == 1
    violation = thickness[0]
    assert violation.actual == pytest.approx(1.2, abs=0.01)
    assert violation.threshold == 2.0
    assert violation.unit == "mm"
    assert "Bracket" in violation.location

    # Violations never block the model (ADR-0007): geometry still came out.
    assert thin.glb_path.is_file()


def test_a_draft_angle_below_the_suggestion_is_reported_without_geometry(
    record, scratch, settings, bracket_template
):
    template = load_template(bracket_template)
    append_change(
        record,
        template_id=template.template_id,
        template_version=template.version,
        engine_version=settings.solidcraft_version,
        parameters={**DEFAULTS, "draft_angle": "0.6 deg"},
        changed={"draft_angle": "0.6 deg"},
        source="direct_edit",
        quality={},
    )

    result = derive_now(record, scratch, settings, bracket_template)

    draft = [v for v in result.violations if v.rule == "min_draft"]
    assert len(draft) == 1
    assert draft[0].actual == pytest.approx(0.6)
    assert draft[0].threshold == 1.0
    assert draft[0].unit == "deg"


def test_a_parameter_outside_the_template_range_fails_with_a_specific_reason(
    record, scratch, settings, bracket_template
):
    template = load_template(bracket_template)
    append_change(
        record,
        template_id=template.template_id,
        template_version=template.version,
        engine_version=settings.solidcraft_version,
        parameters={**DEFAULTS, "length": "9999 mm"},
        changed={"length": "9999 mm"},
        source="direct_edit",
        quality={},
    )

    with pytest.raises(DerivationFailure) as caught:
        derive_now(record, scratch, settings, bracket_template)

    assert caught.value.kind is ErrorKind.INVALID_PARAMETERS
    assert "40..400" in caught.value.message


def test_a_derivation_that_times_out_raises_instead_of_returning_stale_geometry(
    record, scratch, settings, bracket_template
):
    impatient = Settings(
        solidcraft_cli=settings.solidcraft_cli,
        solidcraft_version=settings.solidcraft_version,
        derive_timeout_seconds=0.001,
        data_dir=settings.data_dir,
        repo_root=settings.repo_root,
    )

    with pytest.raises(DerivationFailure) as caught:
        derive(
            rfq=Rfq.new("derive-test-0001", PA66),
            record_path=record,
            template_dir=bracket_template,
            out_dir=scratch / "out",
            settings=impatient,
        )

    assert caught.value.kind is ErrorKind.TIMEOUT
    assert not list((scratch / "out").glob("*.glb"))


def test_a_record_whose_template_version_moved_on_is_refused_not_reinterpreted(
    scratch, settings, bracket_template
):
    path = scratch / "intent.jsonl"
    start_record(
        path,
        template_id="bracket",
        parameters=DEFAULTS,
        engine_version=settings.solidcraft_version,
        template_version="sha256:0000000000000000",
    )

    with pytest.raises(DerivationFailure) as caught:
        derive_now(path, scratch, settings, bracket_template)

    assert caught.value.kind is ErrorKind.INVALID_PARAMETERS
    assert "模板版本不符" in caught.value.message


def test_replaying_an_earlier_position_returns_that_state_not_the_latest(
    record, scratch, settings, bracket_template
):
    template = load_template(bracket_template)
    append_change(
        record,
        template_id=template.template_id,
        template_version=template.version,
        engine_version=settings.solidcraft_version,
        parameters={**DEFAULTS, "length": "240 mm"},
        changed={"length": "240 mm"},
        source="direct_edit",
        quality={},
    )

    first = derive_now(record, scratch, settings, bracket_template, replay_to=1)
    last = derive_now(record, scratch, settings, bracket_template, replay_to=2)

    assert first.envelope_mm[0] == pytest.approx(120.0, abs=0.01)
    assert last.envelope_mm[0] == pytest.approx(240.0, abs=0.01)

    # The record on disk was never rewritten by replaying.
    assert len(read_changes(record)) == 2


def test_bom_reports_no_mass_when_the_density_is_unknown(
    record, scratch, settings, bracket_template
):
    unknown = Material(grade="PC-UNKNOWN", density_g_cm3=None, density_source="missing")

    result = derive(
        rfq=Rfq.new("derive-test-0001", unknown),
        record_path=record,
        template_dir=bracket_template,
        out_dir=scratch / "out",
        settings=settings,
    )

    assert result.bom.mass_g is None
    assert result.bom.as_dict()["mass_g"] is None
    # Volume and envelope stay available; only the mass-dependent outputs stop.
    assert result.bom.volume_mm3 > 0
    assert result.quality()["mass_g"] is None


def _glb_payload(path):
    """The glTF binary chunk, which is the geometry the renderer consumes."""
    data = path.read_bytes()
    json_length = int.from_bytes(data[12:16], "little")
    offset = 20 + json_length
    return data[offset:]
