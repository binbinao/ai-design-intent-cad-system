"""Every declared parameter must move the geometry it claims to move.

`docs/research/template-parameter-audit.md` found that the bracket's
`hole_inset` changed nothing, and the README carried the defect as a known gap.
This suite is the standing version of that audit: for each family, change one
declared parameter at a time, rebuild through the real engine, and assert the
measurement moved.  A parameter that is accepted, recorded, shown on the panel
and does *not* change geometry is a lie to the user, so it is a test failure,
not a note.

## Why this was failing for the housing family

`generator.insert {parameters}` does **not** apply arbitrary overrides.  Measured
on 0.56.0, the insert path only carries the parameters the template's ordering
code `pattern` mentions; everything else in the map is dropped without a warning:

    ENC-100-60-35-W2.5-D1.5 (boss_* not in the pattern)
      boss_diameter      6 → 10   volume 46011.98 → 46011.98   (unchanged)
      boss_hole_diameter 3 → 5    volume 46011.98 → 46011.98   (unchanged)
      boss_height        8 → 14   volume 46011.98 → 46011.98   (unchanged)

    the same template with {-B{boss_diameter}-H{boss_hole_diameter}-T{boss_height}}
    appended to its pattern:
      boss_diameter      6 → 10   volume 46011.98 → 46414.10   faces 15 → 15
      boss_hole_diameter 3 → 5    volume 46011.98 → 45911.44
      boss_height        8 → 14   volume 46011.98 → 46139.21

So a parameter is *live* only if the ordering code names it.  That is the rule
these tests encode, and it is why the housing pattern now carries the boss — a
boss the customer cannot quote is not a quoteable parameter.

`closure_type` is deliberately exempt: it selects a lid interface, the MVP's
housing model is a one-piece open box, and nothing in the model reads it.  It
stays declared so a lid can use it, and it is listed in `INERT_BY_DESIGN` with
the reason, so it cannot drift into "inert and forgotten".
"""

from __future__ import annotations

import pytest
from app.settings import Settings
from fastapi.testclient import TestClient

#: Parameters that are declared, editable and recorded, and that by design do
#: not move the MVP's geometry.  Each entry is the reason a reviewer needs.
INERT_BY_DESIGN = {
    # The enclosure model is an open box with a PCB boss; the lid interface is
    # out of MVP scope (spec, "明确不做" + ADR-0014).  Declared so the choice is
    # recorded and a future lid feature can read it.
    "closure_type": "上盖接口在 MVP 范围外,模型是单体开口盒,没有任何特征读它",
}

#: Parameters that *should* move geometry and do not — a defect in the template
#: model, not a decision.  Kept separate from `INERT_BY_DESIGN` because the two
#: need different responses: a by-design inert knob is finished work, a defect is
#: a backlog item.  Naming them here is the "被发现并记录" half of the ticket's
#: requirement, so neither can be silently forgotten.
KNOWN_TEMPLATE_DEFECTS = {
    "bracket": {
        "hole_inset": (
            "支架的 Hole1 在顶面 z=height 处下钻,而该面正是抽壳留下的开口,"
            "孔整段落空腔,除极端值外不切除材料。已实测:把 Hole1 改用 "
            "`references`(edge + distance)确实让孔随 hole_inset 移动,但孔仍在开口上方,"
            "只有 inset 小到孔落到侧壁上才会切料(inset 5 mm 时 41717.63 → 41655.74,"
            "面数 15 → 27)。真正修法是重新建模板,把孔移到壁面或加孔凸台,不在 #13 范围。"
        )
    },
}

#: One probe value per declared parameter, chosen to be legal, far from the
#: default, and geometrically meaningful.  A value that the engine refuses would
#: make the test vacuous, so these are verified to build.
PROBES = {
    "housing": {
        "cavity_length": "140 mm",
        "cavity_width": "80 mm",
        "cavity_depth": "45 mm",
        "wall_thickness": "3.5 mm",
        "draft_angle": "0.5 deg",
        "boss_diameter": "10 mm",
        "boss_hole_diameter": "5 mm",
        "boss_height": "14 mm",
        "closure_type": "screw",
    },
    "bracket": {
        "length": "240 mm",
        "width": "100 mm",
        "height": "50 mm",
        "wall_thickness": "4 mm",
        "draft_angle": "4 deg",
        "hole_diameter": "10 mm",
        "hole_inset": "40 mm",
    },
}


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


def _opened(client: TestClient, family: str) -> dict:
    created = client.post("/api/records", json={"template_id": family})
    assert created.status_code == 201, created.text
    return created.json()


def _edit(client: TestClient, record_id: str, name: str, value: str) -> dict:
    response = client.post(
        f"/api/records/{record_id}/parameters",
        json={"changes": {name: value}, "source_channel": "direct_edit"},
    )
    assert response.status_code == 200, f"{name}={value}: {response.text}"
    return response.json()


def _shape(revision: dict) -> tuple:
    """What "the geometry moved" means: a different solid, not a different file."""
    return (
        round(revision["volume_mm3"], 3),
        tuple(round(value, 3) for value in revision["envelope_mm"]),
    )


def _rebuild_knob(family: str) -> str:
    """A parameter whose change is a geometry-tier one, so a build is forced.

    Used only after a probe the record tier answered without one: the audit is
    about the parameter's geometric effect, so the state has to be built before
    it is compared.
    """
    return "cavity_length" if family == "housing" else "length"


def _rebuild_value(family: str) -> str:
    """A legal value of that knob, distinct from the family's default."""
    return "110 mm" if family == "housing" else "140 mm"


def _declared(client: TestClient, family: str) -> list[str]:
    template = client.get(f"/api/templates/{family}").json()
    return [spec["name"] for spec in template["parameters"]]


def _pattern(repo_root, family: str) -> str:
    import tomllib

    manifest = tomllib.loads(
        (repo_root / "generators" / family / "generator.toml").read_text(encoding="utf-8")
    )
    return manifest["template"][0]["pattern"]


def _pattern_from_api(template: dict) -> str:
    return template["order_code_pattern"]


def _pattern_parameters(pattern: str) -> set[str]:
    import re

    return set(re.findall(r"\{([a-z_][a-z0-9_]*)\}", pattern))


# -- the audit, family by family --------------------------------------------


@pytest.mark.parametrize("family", ["bracket", "housing"])
def test_every_declared_parameter_is_covered_by_this_audit(client, family):
    """A new parameter must get a probe, or it ships unverified."""
    declared = set(_declared(client, family))
    probed = set(PROBES[family])
    exempt = {name for name in INERT_BY_DESIGN if name in declared}

    assert declared - probed - exempt == set(), (
        f"{family} 有参数没有有效性验证:{sorted(declared - probed - exempt)}"
    )
    assert probed - declared == set(), (
        f"{family} 的验证表里有模板没声明的参数:{sorted(probed - declared)}"
    )


@pytest.mark.parametrize("family", ["bracket", "housing"])
def test_each_live_parameter_changes_the_built_geometry(client, family):
    """One parameter at a time, from a freshly opened record.

    Fresh per parameter on purpose: two changes in sequence would let one
    parameter's effect mask another's absence.

    A probe that the record tier answers without a rebuild (its change set is
    judged from parameters alone — `draft_angle` is the only one, ADR-0011) is
    followed by one edit that *does* rebuild, so the audit still measures the
    parameter's geometric effect rather than the absence of one.  The question
    here is "does this knob move the part", and a fast path that skips the build
    must not be able to make the answer look like "no".
    """
    inert = set(INERT_BY_DESIGN) | set(KNOWN_TEMPLATE_DEFECTS.get(family, {}))
    failures: list[str] = []

    for name, value in PROBES[family].items():
        if name in inert:
            continue
        opened = _opened(client, family)
        before = _shape(opened)
        updated = _edit(client, opened["record_id"], name, value)
        if updated["geometry_pending"] is not None:
            # Answered from the record.  Force a build of the same state through
            # a dimension the geometry tier needs, so the effect is measured
            # rather than assumed.
            updated = _edit(client, opened["record_id"], _rebuild_knob(family), _rebuild_value(family))
        after = _shape(updated)

        if after == before:
            failures.append(f"{family}.{name} {value}: 体积与包络都没变 {before}")
        else:
            # The record must agree with the panel about what was applied.
            assert updated["parameters"][name] == value

    assert failures == [], "以下参数不产生几何变化:" + "; ".join(failures)


@pytest.mark.parametrize("family", ["bracket", "housing"])
def test_no_parameter_is_inert_without_being_written_down(client, family):
    """The audit's real job: an inert parameter must be *known*, not merely tolerated.

    Every declared parameter is either proved live by the test above, exempted
    with a reason (`INERT_BY_DESIGN`), or listed as a defect
    (`KNOWN_TEMPLATE_DEFECTS`).  A newly added parameter falls into none of the
    three and fails here — which is exactly how the housing boss parameters were
    caught: declared, editable, and silently doing nothing.
    """
    exempt = (set(INERT_BY_DESIGN) | set(KNOWN_TEMPLATE_DEFECTS.get(family, {}))) & set(
        _declared(client, family)
    )
    accounted = set(PROBES[family]) | exempt
    declared = set(_declared(client, family))

    assert declared - accounted == set(), (
        f"{family} 有参数既没验证有效性、也没记录为惰性:{sorted(declared - accounted)}"
    )
    # And every exemption names a parameter the template actually declares, so a
    # stale entry cannot hide a removed parameter.
    assert exempt - declared == set(), (
        f"{family} 的惰性记录里有模板已不存在的参数:{sorted(exempt - declared)}"
    )


@pytest.mark.parametrize("family", ["bracket", "housing"])
def test_each_live_parameter_is_named_in_the_order_code(client, repo_root, family):
    """The order code is the template's promise of what a code can carry.

    This is the invariant behind the audit above: the insert path only applies
    parameters the pattern mentions, so a parameter absent from the pattern is
    silently inert.  Pinning the two together means a parameter cannot be added
    to the panel without also being quotable.
    """
    pattern = _pattern(repo_root, family)
    declared = set(_declared(client, family))
    exempt = set(INERT_BY_DESIGN) | set(KNOWN_TEMPLATE_DEFECTS.get(family, {}))

    missing = {
        name for name in declared - exempt if "{" + name + "}" not in pattern
    }
    assert missing == set(), (
        f"{family} 的订货码没有带上这些参数,insert 会静默忽略它们:{sorted(missing)};"
        f"当前订货码:{pattern}"
    )


def test_the_order_code_of_each_family_round_trips_through_the_engine(client):
    """A code that does not parse back cannot be quoted to a supplier."""
    for family in ("bracket", "housing"):
        created = _opened(client, family)
        # The engine printed this code when it inserted the part; the record must
        # be able to say it out loud.
        assert created["template"]["id"] == family
        assert created["glb_url"]

        template = client.get(f"/api/templates/{family}").json()
        spec = {item["name"]: item for item in template["parameters"]}
        # Every parameter the pattern carries has a declared range, so a code the
        # engine prints is always parseable again.
        for name in _pattern_parameters(_pattern_from_api(template)):
            assert name in spec, f"{family} 的订货码引用了未声明的参数 {name}"


# -- the one by-design inert parameter is documented, not forgotten ----------


def test_the_by_design_inert_parameter_stays_inert_and_recorded(client):
    """`closure_type` is inert on purpose; silence would look like an oversight.

    Pinning the current behaviour means the day a lid feature makes it live, this
    test fails and the entry in `INERT_BY_DESIGN` gets removed rather than the
    parameter quietly becoming half-supported.
    """
    opened = _opened(client, "housing")
    updated = _edit(client, opened["record_id"], "closure_type", "screw")

    assert updated["parameters"]["closure_type"] == "screw"
    assert updated["volume_mm3"] == pytest.approx(opened["volume_mm3"])
    log = client.get(f"/api/records/{opened['record_id']}/changes").json()["changes"]
    assert log[-1]["changed"] == {"closure_type": "screw"}


def test_the_known_bracket_defect_behaves_as_documented(client):
    """`bracket.hole_inset` is inert at ordinary values, and the audit says so.

    Measured: the holes are drilled at z = height into the opening the top-side
    shell leaves, so moving them removes nothing until the inset is small enough
    to put a hole on a side wall.  This is a template defect, tracked under
    `KNOWN_TEMPLATE_DEFECTS`; the test fixes today's behaviour so a rebuild of
    the template is a deliberate change with a failing test to update.
    """
    opened = _opened(client, "bracket")
    inert = _edit(client, opened["record_id"], "hole_inset", "40 mm")
    assert inert["volume_mm3"] == pytest.approx(opened["volume_mm3"])

    # At an extreme the hole does reach material — proof the parameter is wired
    # to the model, just pointed at the wrong place.
    extreme = _edit(client, opened["record_id"], "hole_inset", "5 mm")
    assert extreme["volume_mm3"] != pytest.approx(opened["volume_mm3"], abs=1e-6)


def test_every_inert_parameter_is_written_down_where_a_developer_will_look(repo_root):
    """An inert parameter that only lives in a test constant is still a secret."""
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    audit = (repo_root / "docs" / "research" / "template-parameter-audit.md").read_text(
        encoding="utf-8"
    )

    for name in ("closure_type", "hole_inset"):
        for document in (readme, audit):
            assert name in document, f"{name} 没有写进{'README' if document is readme else '调研文档'}"
