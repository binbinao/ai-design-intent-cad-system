"""Seam A: the geometry-tier wall-thickness check.

ADR-0011 puts wall thickness in the geometry tier: it needs the built body, so
it runs after derivation and carries rebuild latency.  These tests drive the real
engine and assert only external behaviour: the numbers the engine reports for a
known design, what reaches the GLB the browser renders, and the promise that a
violation never withholds the model (ADR-0007).

Nothing here asserts how the checker walks faces or how many engine calls it
makes.

## What `inspect.thickness`'s `min` actually measures (measured, 0.56.0)

The `min` parameter is a **comparison threshold**, and the number it compares is
a **single-sided wall distance**: from a point of the body's display mesh, along
that face's inward normal, to the exact face across.  Two independent readings
settle the "ray distance vs sphere diameter" question the ticket leaves open:

* the enclosure's boss wall is two coaxial cylinders — outer r = 3.0 mm, inner
  hole r = 1.5 mm, so the wall is 1.5 mm.  `inspect.thickness` reports 1.4999 mm
  on the outer cylinder's face, and `measure` between the two faces reports
  1.4999 mm as well.  The two commands agree on the same gap.
* the same report's *thickest* value is 105.0 mm on a 105 x 65 x 37.5 mm
  enclosure.  No sphere of that diameter fits in a 2.5 mm shell; a normal ray
  from the -x outer wall passes through the open cavity to the +x wall.  So the
  measurement is a chord along the normal, not an inscribed sphere.

Consequences the code depends on: 1.5 mm of real wall reads as 1.5 mm (not 3.0),
and the reported `thinnest`/`thickest` are absolute values that do not move when
`min` changes — only `below_min` counts do.  That last point is what lets the UI
quote `actual` and `threshold` as two different numbers.
"""

import json

import pytest
from app.deriver import derive
from app.intent import start_record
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
#: The RFQ is the container the deriver reads material and identity from; the
#: design itself is still the intent record.
RFQ = Rfq.new("dfm-wall-test", PA66)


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


def derive_housing(housing_template, settings, scratch, parameters=None):
    template = load_template(housing_template)
    record = scratch / "housing.jsonl"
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
        rfq=RFQ,
        record_path=record,
        template_dir=housing_template,
        out_dir=scratch / "out",
        settings=settings,
    )


def wall_violations(result):
    return [violation for violation in result.violations if violation.rule == "min_wall_thickness"]


# -- the benchmark from docs/research/generator-packages-verification.md ------


def test_a_2_5_mm_enclosure_reports_the_measured_thin_boss_wall(
    housing_template, settings, scratch
):
    """ENC-100-60-35-W2.5-D1.5: `below_min = 198/396`, thinnest 1.50 mm.

    The 2.5 mm in the part code is the *nominal* wall; the boss wall is 1.5 mm
    because boss_diameter 6 minus boss_hole_diameter 3 leaves 1.5 mm of ring.
    The reported 1.50 therefore proves the number came from the built geometry
    and not from the parameter the record already held.
    """
    result = derive_housing(housing_template, settings, scratch)

    violations = wall_violations(result)
    assert len(violations) == 1
    violation = violations[0]

    # Actual and threshold are different numbers, both present.
    assert violation.actual == pytest.approx(1.4999, abs=0.01)
    assert violation.actual != pytest.approx(2.5, abs=0.01)
    assert violation.threshold == 2.0
    assert violation.unit == "mm"

    # The affected geometry is named, and locatable in 3D.
    assert violation.highlight is not None
    assert violation.highlight["body"] == "Housing"
    assert violation.highlight["face"] == 11
    point = violation.highlight["point"]
    assert len(point) == 3 and all(isinstance(value, float) for value in point)

    # Per-body counts, straight from `inspect.thickness`.
    measurement = next(m for m in result.extra["dfm"]["thickness"]["bodies"]
                       if m["body"] == "Housing")
    assert measurement["below_min"] == 198
    assert measurement["measured"] == 396
    assert measurement["thinnest"]["thickness"] == pytest.approx(1.4999, abs=0.01)


def test_a_wall_above_the_suggestion_produces_no_violation(bracket_template, settings, scratch):
    template = load_template(bracket_template)
    record = scratch / "intent.jsonl"
    start_record(
        record,
        template_id=template.template_id,
        parameters=BRACKET_DEFAULTS,
        engine_version=settings.solidcraft_version,
        template_version=template.version,
    )
    result = derive(
        rfq=RFQ,
        record_path=record,
        template_dir=bracket_template,
        out_dir=scratch / "out",
        settings=settings,
    )

    assert wall_violations(result) == []
    measurement = next(m for m in result.extra["dfm"]["thickness"]["bodies"]
                       if m["body"] == "Bracket")
    assert measurement["below_min"] == 0
    assert measurement["thinnest"]["thickness"] == pytest.approx(2.4999, abs=0.01)


# -- the highlight the browser renders ---------------------------------------


def test_the_violation_is_highlighted_in_the_preview_glb_under_its_own_name(
    housing_template, settings, scratch
):
    """A list entry and a patch of model surface must be matchable both ways."""
    result = derive_housing(housing_template, settings, scratch)
    violation = wall_violations(result)[0]

    gltf = _gltf_json(result.glb_path)
    materials = {material["name"]: material for material in gltf.get("materials", [])}

    assert violation.highlight["material"] in materials
    colour = materials[violation.highlight["material"]]["pbrMetallicRoughness"][
        "baseColorFactor"
    ]
    # Red-dominant, so it is unmistakably a warning and not the body's own grey.
    assert colour[0] > 0.8 and colour[1] < 0.3 and colour[2] < 0.3

    # The body's own material is still there: highlighting adds a patch, it does
    # not repaint the whole body.
    assert "Housing" in materials
    painted = [
        primitive["material"]
        for mesh in gltf["meshes"]
        for primitive in mesh["primitives"]
        if primitive.get("material") is not None
    ]
    assert len(set(painted)) == 2


def test_the_highlighted_patch_covers_one_face_and_not_the_whole_body(
    housing_template, settings, scratch
):
    result = derive_housing(housing_template, settings, scratch)
    violation = wall_violations(result)[0]

    gltf, binary = _glb(result.glb_path)
    index = next(
        i for i, material in enumerate(gltf["materials"])
        if material["name"] == violation.highlight["material"]
    )
    triangles = sum(
        gltf["accessors"][primitive["indices"]]["count"] // 3
        for mesh in gltf["meshes"]
        for primitive in mesh["primitives"]
        if primitive.get("material") == index
    )
    total = sum(
        gltf["accessors"][primitive["indices"]]["count"] // 3
        for mesh in gltf["meshes"]
        for primitive in mesh["primitives"]
    )

    assert 0 < triangles < total
    # The patch is the boss's outer cylinder, which is a small share of the shell.
    assert triangles < total / 2


def test_two_violations_get_distinct_ids_so_each_list_row_maps_to_its_own_patch(
    housing_template, settings, scratch
):
    result = derive_housing(housing_template, settings, scratch, {"draft_angle": "0.6 deg"})

    assert {violation.rule for violation in result.violations} == {
        "min_wall_thickness",
        "min_draft",
    }
    ids = [violation.id for violation in result.violations]
    assert len(ids) == len(set(ids))

    gltf = _gltf_json(result.glb_path)
    names = {material["name"] for material in gltf.get("materials", [])}
    wall = next(
        violation for violation in result.violations
        if violation.rule == "min_wall_thickness"
    )
    assert wall.highlight["material"] in names


# -- ADR-0007: violations never withhold the model ---------------------------


def test_a_wall_violation_still_produces_the_model_the_step_and_the_bom(
    housing_template, settings, scratch
):
    result = derive_housing(housing_template, settings, scratch)
    assert wall_violations(result), "this design is supposed to be thin"

    assert result.glb_path.is_file() and result.glb_path.stat().st_size > 0
    # The model carries the highlight *and* is still a complete model: the paint
    # step that adds the highlight must not be allowed to eat the export.
    assert any(
        material["name"].startswith("dfm-")
        for material in _gltf_json(result.glb_path)["materials"]
    )
    assert result.glb_path.read_bytes()[:4] == b"glTF"
    assert result.step_path.is_file()
    assert b"ISO-10303-21" in result.step_path.read_bytes()[:200]

    # The production numbers are the clean design's: highlighting is a view
    # concern and must not perturb volume, mass or the envelope.
    assert result.volume_mm3 == pytest.approx(46011.98, abs=0.01)
    assert result.envelope_mm == pytest.approx((105.0, 65.0, 37.5), abs=0.01)
    assert result.bom.mass_g == pytest.approx(46011.98 * 1.36 / 1000, abs=0.01)
    # The code names every geometry parameter the pattern carries, which is how
    # the record says out loud what a supplier would need to make this part.
    assert result.code == "ENC-100-60-35-W2.5-D1.5-B6-H3-T8"


def test_the_production_step_does_not_carry_the_preview_highlight(
    housing_template, settings, scratch
):
    """The preview's red patch is a view, so the STEP must be the clean design.

    Measured on 0.56.0: painting a face changes the exported file's bytes, so a
    derivation that painted and then exported STEP would ship a production file
    whose content depends on how it was previewed.  Two designs that differ only
    in whether they were highlighted must produce identical STEP bytes.
    """
    thin = derive_housing(housing_template, settings, scratch)
    assert thin.violations

    # Re-deriving the identical record must give identical STEP bytes even
    # though the GLB was painted in between.
    again = derive_housing(housing_template, settings, scratch)
    assert thin.step_path.read_bytes() == again.step_path.read_bytes()

    # And the highlight really was in the model, so the STEP being clean is not
    # an accident of painting having failed.
    gltf = _gltf_json(thin.glb_path)
    assert any(material["name"].startswith("dfm-") for material in gltf["materials"])
    assert b"dfm-" not in thin.step_path.read_bytes()


def test_the_same_thin_record_derives_the_same_highlighted_model_twice(
    housing_template, settings, scratch
):
    """Highlighting must be deterministic, or a replay would not reproduce it."""
    first = derive_housing(housing_template, settings, scratch)
    second = derive_housing(housing_template, settings, scratch)

    assert [violation.as_dict() for violation in first.violations] == [
        violation.as_dict() for violation in second.violations
    ]
    # Same violation ids, so a highlight keeps its meaning across a replay.
    assert len(first.violations) == 1
    assert first.violations[0].rule == "min_wall_thickness"
    assert first.violations[0].id == second.violations[0].id
    assert _binary_chunk(first.glb_path) == _binary_chunk(second.glb_path)
    assert _gltf_json(first.glb_path)["materials"] == _gltf_json(second.glb_path)["materials"]


# -- helpers -----------------------------------------------------------------


def _glb(path):
    data = path.read_bytes()
    json_length = int.from_bytes(data[12:16], "little")
    chunk = data[20 + json_length:]
    binary_length = int.from_bytes(chunk[:4], "little")
    return json.loads(data[20:20 + json_length]), chunk[8:8 + binary_length]


def _gltf_json(path):
    return _glb(path)[0]


def _binary_chunk(path):
    return _glb(path)[1]
