"""Seam A, replay family: one log, replayed to different positions.

The spec's Testing Decisions put replay correctness here rather than in a unit
test of a log parser.  What matters is the externally visible claim: a position
in the record reproduces the parameters *and* the quality attributes of that
moment, and replaying the same position twice reproduces the same design.

The record is built with `start_record`/`append_change` only — replay must work
on a plain log, not on anything the API layer remembers.
"""

import pytest

from dataclasses import replace

from app import intent
from app.deriver import derive, derive_entry
from app.rfq import Customer, Material, Rfq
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

#: The material lives on the RFQ, not on the record (ADR-0024), so replaying a
#: position needs the commercial document alongside the log.
def rfq_document(record_id: str = "history-test") -> Rfq:
    return Rfq.new(
        record_id,
        PA66,
        customer=Customer(name="回放用例"),
        created_at="2026-01-01T00:00:00Z",
    )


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
def record(scratch, settings, bracket_template):
    """Three positions: the template's defaults, a longer bracket, a thinner wall.

    Each line records the quality its own derivation produced, which is what the
    log promises (ADR-0023) and what makes "what did this change cost?" answerable
    from the file.
    """
    template = load_template(bracket_template)
    path = scratch / "intent.jsonl"

    def append(parameters, changed, source):
        entry = intent.prepare_change(
            path,
            template_id=template.template_id,
            template_version=template.version,
            engine_version=settings.solidcraft_version,
            parameters=parameters,
            changed=changed,
            source=source,
        )
        derivation = derive_entry(
            entry=entry,
            template_dir=bracket_template,
            material=PA66,
            out_dir=scratch / "out",
            settings=settings,
        )
        return intent.append_entry(path, replace(entry, quality=derivation.quality()))

    append(DEFAULTS, DEFAULTS, intent.SOURCE_TEMPLATE_SELECTED)
    append({**DEFAULTS, "length": "240 mm"}, {"length": "240 mm"}, intent.SOURCE_DIRECT_EDIT)
    append(
        {**DEFAULTS, "length": "240 mm", "wall_thickness": "1.8 mm"},
        {"wall_thickness": "1.8 mm"},
        intent.SOURCE_NL,
    )
    return path


def derive_at(record, scratch, settings, bracket_template, position):
    return derive(
        rfq=rfq_document(),
        record_path=record,
        template_dir=bracket_template,
        out_dir=scratch / "out",
        settings=settings,
        replay_to=position,
    )


def test_each_position_replays_to_the_state_the_log_records(
    record, scratch, settings, bracket_template
):
    entries = intent.read_changes(record)
    assert [entry.sequence for entry in entries] == [1, 2, 3]

    first = derive_at(record, scratch, settings, bracket_template, 1)
    second = derive_at(record, scratch, settings, bracket_template, 2)
    third = derive_at(record, scratch, settings, bracket_template, 3)

    # Parameters come from that position, not from the last line.
    assert first.parameters["length"] == "120 mm"
    assert second.parameters["length"] == "240 mm"
    assert third.parameters["wall_thickness"] == "1.8 mm"

    # ... and the geometry follows them, so "replayed to that moment" is visible
    # in the model and not only in the numbers.
    assert first.envelope_mm == pytest.approx((120.0, 60.0, 30.0), abs=0.01)
    assert second.envelope_mm == pytest.approx((240.0, 60.0, 30.0), abs=0.01)
    assert third.envelope_mm == pytest.approx((240.0, 60.0, 30.0), abs=0.01)
    assert second.volume_mm3 == pytest.approx(76217.63, abs=0.01)
    assert third.volume_mm3 < second.volume_mm3  # a thinner wall is less material


def test_replaying_the_same_position_twice_is_the_same_parameters_and_quality(
    record, scratch, settings, bracket_template
):
    for position in (1, 2, 3):
        first = derive_at(record, scratch, settings, bracket_template, position)
        second = derive_at(record, scratch, settings, bracket_template, position)

        assert second.parameters == first.parameters
        assert second.quality() == first.quality()
        assert second.bom.as_dict() == first.bom.as_dict()
        assert second.envelope_mm == first.envelope_mm
        assert _glb_payload(second.glb_path) == _glb_payload(first.glb_path)


def test_a_position_carries_the_quality_attributes_it_produced(
    record, scratch, settings, bracket_template
):
    """The mass at a position is recoverable from the record, not only from a build.

    This is what makes "what did this change cost?" answerable from the file: the
    line says what the design weighed, and deriving that line agrees.
    """
    entry = intent.read_changes(record)[1]
    replayed = derive_at(record, scratch, settings, bracket_template, 2)

    assert entry.quality["volume_mm3"] == pytest.approx(replayed.volume_mm3, abs=0.01)
    assert entry.quality["mass_g"] == pytest.approx(replayed.bom.mass_g, abs=0.01)
    # ... including the density the mass was computed with (ADR-0023).
    assert entry.quality["density_g_cm3"] == replayed.bom.density_g_cm3
    assert entry.quality["density_source"] == replayed.bom.density_source


def test_replay_never_grows_or_rewrites_the_record(
    record, scratch, settings, bracket_template
):
    before = record.read_bytes()
    derive_at(record, scratch, settings, bracket_template, 1)
    derive_at(record, scratch, settings, bracket_template, 2)

    assert record.read_bytes() == before


def _glb_payload(path):
    data = path.read_bytes()
    json_length = int.from_bytes(data[12:16], "little")
    return data[20 + json_length:]
