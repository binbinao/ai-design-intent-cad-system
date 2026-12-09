"""Seam A: the fix suggestion that rides beside every DFM violation.

ADR-0007 says a violation is not a gate — it is a teaching moment: *which
parameter, to what value, and what it costs in grams*.  The grams are the part
that must not be guessed.  They come from `batch {dry_run: true, report: true}`,
which really rebuilds the part and then unconditionally restores its checkpoint,
so the sentence the user reads is a measurement, not an estimate.

Two properties are asserted here and they pull against each other:

* the suggestion is true — adopting it really does clear the violation and
  really does land on the mass it predicted;
* computing it leaves the design alone — the derivation that carries the search
  still reports the *untouched* volume, mass, envelope and STEP bytes.

Everything is external behaviour: the numbers the deriver returns, the sentence
on the suggestion, and the log line an adoption writes.  Nothing here asserts how
many probes the search spends or in what order.
"""

import pytest
from app import dfm
from app.deriver import derive
from app.intent import read_changes, start_record
from app.rfq import Material, Rfq
from app.settings import Settings
from app.template import load_template

HOUSING_DEFAULTS = {
    "cavity_length": "100 mm",
    "cavity_width": "60 mm",
    "cavity_depth": "35 mm",
    "wall_thickness": "2.5 mm",
    "draft_angle": "1.5 deg",
    "boss_diameter": "6 mm",
    "boss_hole_diameter": "3 mm",
    "boss_height": "8 mm",
    "closure_type": "lip",
}

BRACKET_DEFAULTS = {
    "length": "120 mm",
    "width": "60 mm",
    "height": "30 mm",
    "wall_thickness": "2.5 mm",
    "draft_angle": "1.5 deg",
    "hole_diameter": "6 mm",
    "hole_inset": "12 mm",
}

PA66 = Material(grade="PA66-GF30", density_g_cm3=1.36, density_source="builtin_table")
#: The benchmark geometry both tickets quote: 105 x 65 x 37.5 mm, 46011.98 mm3.
UNTOUCHED_VOLUME_MM3 = 46011.98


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
def housing_template(repo_root):
    return repo_root / "generators" / "housing"


def derive_housing(housing_template, settings, scratch, parameters=None, material=PA66, name="housing"):
    template = load_template(housing_template)
    record = scratch / f"{name}.jsonl"
    if record.exists():
        record.unlink()
    start_record(
        record,
        template_id=template.template_id,
        parameters={**HOUSING_DEFAULTS, **(parameters or {})},
        engine_version=settings.solidcraft_version,
        template_version=template.version,
    )
    return derive(
        rfq=Rfq.new("fix-test", material),
        record_path=record,
        template_dir=housing_template,
        out_dir=scratch / "out",
        settings=settings,
    )


def wall_violations(result):
    return [v for v in result.violations if v.rule == "min_wall_thickness"]


def only_wall_fix(result):
    [violation] = wall_violations(result)
    assert violation.suggestion is not None, "every violation has to carry a fix"
    return violation.suggestion


# -- one suggestion per violation, with a measured cost ----------------------


def test_a_thin_wall_violation_carries_a_fix_naming_the_parameter_and_the_value(
    housing_template, settings, scratch
):
    result = derive_housing(housing_template, settings, scratch)
    fix = only_wall_fix(result)

    template = load_template(housing_template)
    assert fix.violation_id == wall_violations(result)[0].id
    assert fix.parameter in template.parameters
    # The change is a value the record could hold: same unit the template uses.
    assert list(fix.changes) == [fix.parameter]
    value, _, unit = fix.changes[fix.parameter].partition(" ")
    assert float(value) > 0
    assert unit == template.parameters[fix.parameter].unit
    assert fix.after != fix.before


def test_the_mass_cost_is_measured_not_estimated(housing_template, settings, scratch):
    """Before/after/delta all come from the same dry-run measurement."""
    result = derive_housing(housing_template, settings, scratch)
    fix = only_wall_fix(result)

    # "Before" is the design that exists now, so it must agree with the BOM.
    assert fix.mass_before_g == pytest.approx(result.bom.mass_g, abs=0.01)
    assert fix.volume_before_mm3 == pytest.approx(result.volume_mm3, abs=0.01)

    # Thickening a wall adds material: the sign is a real measurement, and the
    # delta is the difference of the two measured values, not a separate guess.
    assert fix.volume_after_mm3 > fix.volume_before_mm3
    assert fix.mass_after_g > fix.mass_before_g
    assert fix.mass_delta_g == pytest.approx(
        fix.mass_after_g - fix.mass_before_g, abs=0.01
    )
    # Mass is volume x this RFQ's density — the same arithmetic as the BOM, so
    # the two numbers can never disagree about what a gram is.
    assert fix.mass_after_g == pytest.approx(
        fix.volume_after_mm3 * 1.36 / 1000, abs=0.01
    )


def test_adopting_the_predicted_value_really_clears_the_violation(
    housing_template, settings, scratch
):
    """The suggestion is worth reading only if it is true."""
    result = derive_housing(housing_template, settings, scratch)
    fix = only_wall_fix(result)

    fixed = derive_housing(
        housing_template, settings, scratch, {**HOUSING_DEFAULTS, **fix.changes}, name="fixed"
    )

    assert wall_violations(fixed) == []
    # And it lands on the mass the suggestion promised.
    assert fixed.bom.mass_g == pytest.approx(fix.mass_after_g, abs=0.02)


# -- the search must not disturb the design it is advising about -------------


def test_the_derivation_that_computed_the_fix_still_reports_the_untouched_design(
    housing_template, settings, scratch
):
    """A dry run that leaked would show up here as the *fixed* geometry."""
    result = derive_housing(housing_template, settings, scratch)
    assert only_wall_fix(result) is not None, "the search really ran"

    assert result.volume_mm3 == pytest.approx(UNTOUCHED_VOLUME_MM3, abs=0.01)
    assert result.envelope_mm == pytest.approx((105.0, 65.0, 37.5), abs=0.01)
    assert result.bom.mass_g == pytest.approx(UNTOUCHED_VOLUME_MM3 * 1.36 / 1000, abs=0.01)

    # The production file is the untouched design's: two derivations of the same
    # record must agree byte for byte even though both ran the search.
    again = derive_housing(housing_template, settings, scratch, name="again")
    assert result.step_path.read_bytes() == again.step_path.read_bytes()
    assert result.glb_path.read_bytes() == again.glb_path.read_bytes()


def test_the_search_rolls_the_live_design_back_before_the_export_runs(
    housing_template, settings, scratch, monkeypatch
):
    """The dry runs must leave the session exactly as they found it.

    The derivation-level assertions above can only see what reached the export,
    so they would also pass if a probe leaked and something later re-built the
    part.  This one watches the live session: every probe is bracketed by a
    `measure`, and the volume a probe reads after itself has to be the untouched
    one.
    """
    from app import deriver, fixes
    from app.engine import EngineSession

    template = load_template(housing_template)
    record = scratch / "rollback.jsonl"
    if record.exists():
        record.unlink()
    start_record(
        record,
        template_id=template.template_id,
        parameters=HOUSING_DEFAULTS,
        engine_version=settings.solidcraft_version,
        template_version=template.version,
    )

    probes: list[float | None] = []
    real_probe = fixes._probe

    def watched(engine, component, parameter, value, *, report=False):
        result = real_probe(engine, component, parameter, value, report=report)
        # Read the design *after* the probe: a dry run has to have rolled back.
        measured = engine.call_tool("measure", {"summary": True})
        probes.append(measured["total"]["volume_mm3"])
        return result

    monkeypatch.setattr(fixes, "_probe", watched)
    monkeypatch.setattr(deriver.fixes, "_probe", watched)

    result = derive(
        rfq=Rfq.new("fix-test", PA66),
        record_path=record,
        template_dir=housing_template,
        out_dir=scratch / "out",
        settings=settings,
    )

    assert probes, "the search really ran"
    # Every single probe left the design at its own volume — not one leak.
    for volume in probes:
        assert volume == pytest.approx(UNTOUCHED_VOLUME_MM3, abs=0.01)
    assert result.volume_mm3 == pytest.approx(UNTOUCHED_VOLUME_MM3, abs=0.01)


def test_a_record_whose_parameters_the_model_refuses_is_reported_not_swallowed(
    housing_template, settings, scratch
):
    """A record the part cannot build must fail loudly, not derive something else.

    `boss_diameter` and `boss_hole_diameter` are both carried by the ordering
    code since the housing pattern was completed, so this pair now reaches the
    engine instead of being dropped: the build itself refuses a hole wider than
    its boss and reports `invalid_geometry`.  Either kind is a loud failure; what
    the test guards is that the design is never silently built from the defaults
    while the record claims otherwise, and that the engine's own words reach the
    user.
    """
    from app.errors import DerivationFailure

    with pytest.raises(DerivationFailure) as failure:
        derive_housing(
            housing_template,
            settings,
            scratch,
            {"boss_diameter": "5 mm", "boss_hole_diameter": "7 mm"},
        )

    assert failure.value.kind in {"invalid_parameters", "invalid_geometry"}
    # The engine's own words reach the user: it is the only diagnosis available.
    assert "boss" in failure.value.message.lower()


def test_the_suggestion_moves_the_design_nothing_by_itself(
    housing_template, settings, scratch
):
    """ADR-0007: it is a suggestion.  Nothing is applied until the user says so."""
    template = load_template(housing_template)
    record = scratch / "untouched.jsonl"
    start_record(
        record,
        template_id=template.template_id,
        parameters=HOUSING_DEFAULTS,
        engine_version=settings.solidcraft_version,
        template_version=template.version,
    )
    before = derive(
        rfq=Rfq.new("fix-test", PA66),
        record_path=record,
        template_dir=housing_template,
        out_dir=scratch / "out",
        settings=settings,
    )
    assert only_wall_fix(before) is not None

    # One line: the template's defaults.  Producing a suggestion never appended
    # anything to the design's history.
    entries = read_changes(record)
    assert [entry.source for entry in entries] == ["template_selected"]
    assert entries[-1].parameters == HOUSING_DEFAULTS


# -- the copy is assembled, not written -------------------------------------


def test_the_suggestion_sentence_is_the_template_with_the_measured_numbers_in_it(
    housing_template, settings, scratch
):
    """ADR-0019: no model writes this.  The wording is a format string."""
    result = derive_housing(housing_template, settings, scratch)
    fix = only_wall_fix(result)
    spec = load_template(housing_template).parameters[fix.parameter]

    assert spec.label, "the panel's wording comes from the template sidecar"
    assert fix.label == spec.label
    assert fix.message == (
        f"把{spec.label}从 {fix.before} 改到 {fix.after},"
        f"重量 {fix.mass_before_g:.2f} → {fix.mass_after_g:.2f} g"
        f"(增加 {fix.mass_delta_g:.2f} g)。"
    )
    # The sentence has to name the consequence, not a rule number.
    assert "不自动应用" not in fix.message


# -- the record tier: draft angle -------------------------------------------


def test_a_draft_violation_suggests_raising_the_angle_and_costs_it_out(
    housing_template, settings, scratch
):
    result = derive_housing(housing_template, settings, scratch, {"draft_angle": "0.6 deg"})
    draft = next(v for v in result.violations if v.rule == "min_draft")
    fix = draft.suggestion

    assert fix is not None
    assert fix.parameter == "draft_angle"
    # The target is the violation's own threshold, which comes from the part
    # family's manifest (ADR-0011): an enclosure's floor is not a bracket's.
    assert fix.after == f"{draft.threshold:g} deg"
    assert fix.before == "0.6 deg"
    # Even a draft change has a mass cost, and it is measured the same way.
    assert fix.mass_before_g == pytest.approx(result.bom.mass_g, abs=0.01)
    assert fix.volume_after_mm3 != pytest.approx(fix.volume_before_mm3, abs=1e-6)
    assert fix.message.startswith("把拔模角从")


def test_every_violation_gets_its_own_fix(housing_template, settings, scratch):
    result = derive_housing(housing_template, settings, scratch, {"draft_angle": "0.6 deg"})

    assert {v.rule for v in result.violations} == {"min_wall_thickness", "min_draft"}
    ids = [v.id for v in result.violations]
    assert {v.suggestion.violation_id for v in result.violations} == set(ids)
    parameters = [v.suggestion.parameter for v in result.violations]
    assert len(set(parameters)) == len(parameters), "two rows must not suggest the same knob"


# -- what it says when it cannot help ---------------------------------------


def test_a_compliant_design_has_nothing_to_suggest(bracket_template, settings, scratch):
    template = load_template(bracket_template)
    record = scratch / "bracket.jsonl"
    start_record(
        record,
        template_id=template.template_id,
        parameters=BRACKET_DEFAULTS,
        engine_version=settings.solidcraft_version,
        template_version=template.version,
    )
    result = derive(
        rfq=Rfq.new("fix-test", PA66),
        record_path=record,
        template_dir=bracket_template,
        out_dir=scratch / "out",
        settings=settings,
    )

    assert result.violations == []
    assert result.extra["dfm"]["suggestions"] == []


def test_without_a_density_the_fix_still_shows_the_volume_and_says_why_mass_is_missing(
    housing_template, settings, scratch
):
    """ADR-0018: no density, no grams — and no invention of a default either."""
    unknown = Material(grade="PA66-GF30", density_g_cm3=None, density_source="unset")
    result = derive_housing(housing_template, settings, scratch, material=unknown)
    fix = only_wall_fix(result)

    assert fix.mass_before_g is None and fix.mass_after_g is None and fix.mass_delta_g is None
    assert fix.volume_after_mm3 > fix.volume_before_mm3
    assert "密度" in fix.message
    assert fix.changes


def test_a_wall_the_template_cannot_thicken_says_so_instead_of_inventing_a_value(
    housing_template, settings, scratch
):
    """When the template's own ranges cannot reach the suggestion, say so.

    A narrowed copy of the enclosure stands in for a family whose declared
    ranges leave no way to a 2 mm wall — the shipped templates can all reach it,
    so this is the only way to exercise the honest-failure path.  The copy is
    built here, not committed: it is a fixture, not a template.
    """
    narrowed = _narrow_enclosure(housing_template, scratch)
    result = derive_housing(
        narrowed,
        settings,
        scratch,
        {"wall_thickness": "1.2 mm", "boss_diameter": "3.2 mm", "boss_hole_diameter": "3 mm"},
    )
    walls = wall_violations(result)
    assert walls, "1.2 mm of wall is below the 2 mm suggestion"
    fix = walls[0].suggestion

    assert fix is not None
    # Nothing is recommended, so an "adopt" button has nothing to apply.
    assert fix.changes == {}
    assert fix.after is None
    assert fix.adoptable is False
    # And the reason is stated: the template was searched, not ignored.
    assert "模板" in fix.message
    assert "建议值" in fix.message


def _narrow_enclosure(source, scratch):
    """A copy of the enclosure whose ranges cannot reach a 2 mm wall."""
    import shutil

    target = scratch / "narrow-housing"
    shutil.copytree(source, target, dirs_exist_ok=True)
    manifest = (target / "generator.toml").read_text(encoding="utf-8")
    manifest = manifest.replace(
        'min = 1,  max = 6,   unit = "mm", default = 2.5',
        'min = 1,  max = 1.4, unit = "mm", default = 1.2',
    ).replace(
        'min = 3,  max = 15,  unit = "mm", default = 6',
        'min = 3,  max = 3.2, unit = "mm", default = 3.2',
    )
    (target / "generator.toml").write_text(manifest, encoding="utf-8")
    return target
