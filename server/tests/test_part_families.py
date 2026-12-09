"""The template folder is the whole part family — nothing about housing is in code.

Ticket #13's load-bearing claim is that a part family is *data*: adding a second
family must not require editing the deriver.  These tests pin that claim at the
two places it could quietly stop being true:

1. **the parameter schema** — each family's declared parameters (names, ranges,
   units, order) are its own, and the API reports them without a `dict` of
   per-family knowledge anywhere in the server;
2. **the DFM thresholds** — the minimum draft angle is a property of the family,
   read from the family's own manifest, not a module constant shared by both.

The second one is not cosmetic.  A bracket and an electronics enclosure are
moulded differently; one number for both would mean that adding a family silently
re-used another family's manufacturing assumption.  The engine refuses unknown
top-level keys in `generator.toml`, so the threshold lives under the `x-` prefix
the format reserves for exactly this ("unknown keys in `generator.toml` are
refused except `x-` keys").

Everything here reads the real manifest through `load_template`; only the HTTP
tests stub the transport.
"""

from __future__ import annotations

import tomllib

import pytest
from app.settings import Settings
from app.template import load_template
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


def _manifest(repo_root, family: str) -> dict:
    path = repo_root / "generators" / family / "generator.toml"
    return tomllib.loads(path.read_text(encoding="utf-8"))


# -- the two families are separate schemas ----------------------------------


def test_the_two_families_declare_different_parameter_schemas(repo_root):
    bracket = load_template(repo_root / "generators" / "bracket")
    housing = load_template(repo_root / "generators" / "housing")

    assert bracket.template_id != housing.template_id
    assert set(bracket.parameters) != set(housing.parameters)

    # Neither schema is a superset of the other: these are two part families,
    # not one family with options.
    assert set(bracket.parameters) - set(housing.parameters) == {
        "length",
        "width",
        "height",
        "hole_diameter",
        "hole_inset",
    }
    assert set(housing.parameters) - set(bracket.parameters) == {
        "cavity_length",
        "cavity_width",
        "cavity_depth",
        "boss_diameter",
        "boss_hole_diameter",
        "boss_height",
        "closure_type",
    }

    # Order is the template's own, because the panel renders it verbatim.
    assert list(housing.parameters) == [
        "cavity_length",
        "cavity_width",
        "cavity_depth",
        "wall_thickness",
        "draft_angle",
        "boss_diameter",
        "boss_hole_diameter",
        "boss_height",
        "closure_type",
    ]


def test_both_families_are_offered_side_by_side_with_their_own_counts(client):
    templates = client.get("/api/templates").json()["templates"]
    by_id = {template["id"]: template for template in templates}

    assert {"bracket", "housing"} <= set(by_id)
    assert len(by_id["bracket"]["parameters"]) == 7
    assert len(by_id["housing"]["parameters"]) == 9

    # A family's parameters are its own: no housing key leaks into the bracket
    # payload, so the panel cannot offer a parameter that family cannot build.
    bracket_names = {spec["name"] for spec in by_id["bracket"]["parameters"]}
    housing_names = {spec["name"] for spec in by_id["housing"]["parameters"]}
    assert bracket_names.isdisjoint(housing_names - {"wall_thickness", "draft_angle"})


# -- the minimum draft threshold belongs to the family -----------------------


def test_each_family_declares_its_own_minimum_draft_threshold(repo_root):
    bracket = load_template(repo_root / "generators" / "bracket")
    housing = load_template(repo_root / "generators" / "housing")

    assert bracket.min_draft_deg > 0
    assert housing.min_draft_deg > 0

    # Read from the manifest, so changing one family's process assumption is a
    # data edit rather than a Python edit.
    assert bracket.min_draft_deg == _manifest(repo_root, "bracket")["x-min-draft-deg"]
    assert housing.min_draft_deg == _manifest(repo_root, "housing")["x-min-draft-deg"]

    # An enclosure has deeper draw and a boss to release; the MVP models that as
    # a stricter number than the shallow bracket, and the two must not collapse
    # into one shared constant.
    assert housing.min_draft_deg > bracket.min_draft_deg


def test_the_threshold_travels_to_the_panel_with_the_family(client):
    templates = {t["id"]: t for t in client.get("/api/templates").json()["templates"]}

    assert templates["bracket"]["min_draft_deg"] == 1.0
    assert templates["housing"]["min_draft_deg"] == 1.5


def test_a_template_without_a_declared_threshold_is_refused_rather_than_guessed(
    tmp_path, repo_root
):
    """Silently borrowing another family's number is the failure this prevents."""
    import shutil

    from app.errors import DerivationFailure

    copy = tmp_path / "housing"
    shutil.copytree(repo_root / "generators" / "housing", copy)
    manifest = copy / "generator.toml"
    text = manifest.read_text(encoding="utf-8")
    text = "".join(
        line for line in text.splitlines(keepends=True) if not line.startswith("x-min-draft-deg")
    )
    manifest.write_text(text, encoding="utf-8")

    with pytest.raises(DerivationFailure) as raised:
        load_template(copy)

    assert raised.value.kind.value == "invalid_parameters"
    assert "x-min-draft-deg" in raised.value.message


# -- switching families does not carry anything over -------------------------


def test_switching_family_uses_the_new_familys_parameter_set_and_threshold(client):
    bracket = client.post("/api/records", json={"template_id": "bracket"}).json()
    housing = client.post("/api/records", json={"template_id": "housing"}).json()

    assert set(bracket["parameters"]) == {
        "length",
        "width",
        "height",
        "wall_thickness",
        "draft_angle",
        "hole_diameter",
        "hole_inset",
    }
    assert set(housing["parameters"]) == {
        "cavity_length",
        "cavity_width",
        "cavity_depth",
        "wall_thickness",
        "draft_angle",
        "boss_diameter",
        "boss_hole_diameter",
        "boss_height",
        "closure_type",
    }

    # Different thresholds, quoted with each family's own violations.
    assert bracket["dfm"]["thresholds"]["min_draft_deg"] == 1.0
    assert housing["dfm"]["thresholds"]["min_draft_deg"] == 1.5

    # Both defaults sit at or above their own family's limit, so a fresh record
    # is compliant — the threshold is a floor the template respects, not a trap.
    assert [v for v in bracket["violations"] if v["rule"] == "min_draft"] == []
    assert [v for v in housing["violations"] if v["rule"] == "min_draft"] == []

    # And each record names its own template version, so the log documents
    # which family's template produced which geometry.
    assert bracket["template"]["id"] == "bracket"
    assert housing["template"]["id"] == "housing"
    assert bracket["template"]["version"] != housing["template"]["version"]


def test_the_same_draft_value_can_pass_one_family_and_fail_the_other(client):
    """The cross-family leak this ticket forbids, seen from the user's side.

    1.2 deg sits above the bracket's floor and below the enclosure's.  If one
    threshold were shared, this value would get the same verdict on both — and
    whichever family it was borrowed from would be getting the wrong answer.
    """
    bracket = client.post("/api/records", json={"template_id": "bracket"}).json()
    housing = client.post("/api/records", json={"template_id": "housing"}).json()

    def draft_verdict(opened: dict, value: str) -> dict | None:
        response = client.post(
            f"/api/records/{opened['record_id']}/parameters",
            json={"changes": {"draft_angle": value}, "source_channel": "direct_edit"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        drafts = [v for v in body["violations"] if v["rule"] == "min_draft"]
        return drafts[0] if drafts else None

    # 1.2 deg: fine on a bracket (floor 1.0), too steep for an enclosure (floor 1.5).
    assert draft_verdict(bracket, "1.2 deg") is None
    violated = draft_verdict(housing, "1.2 deg")
    assert violated is not None
    assert violated["actual"] == pytest.approx(1.2)
    assert violated["threshold"] == 1.5

    # 0.8 deg: fails both, each against its own number.
    low_bracket = draft_verdict(bracket, "0.8 deg")
    assert low_bracket is not None and low_bracket["threshold"] == 1.0


def test_a_parameter_from_the_other_family_is_refused_by_name(client):
    """The panel must not accept a housing knob on a bracket record."""
    bracket = client.post("/api/records", json={"template_id": "bracket"}).json()
    housing = client.post("/api/records", json={"template_id": "housing"}).json()

    response = client.post(
        f"/api/records/{bracket['record_id']}/parameters",
        json={"changes": {"cavity_length": "140 mm"}, "source_channel": "direct_edit"},
    )
    assert response.status_code == 422
    failure = response.json()["failure"]
    assert failure["kind"] == "invalid_parameters"
    assert "cavity_length" in failure["message"]

    response = client.post(
        f"/api/records/{housing['record_id']}/parameters",
        json={"changes": {"hole_inset": "30 mm"}, "source_channel": "direct_edit"},
    )
    assert response.status_code == 422
    assert "hole_inset" in response.json()["failure"]["message"]

    # Neither refusal reached either record.
    assert len(client.get(f"/api/records/{bracket['record_id']}/changes").json()["changes"]) == 1
    assert len(client.get(f"/api/records/{housing['record_id']}/changes").json()["changes"]) == 1


# -- the deriver has no per-family code --------------------------------------


def test_the_deriver_never_branches_on_a_family_id(repo_root):
    """Adding a family must not need a new `if template_id == ...`.

    This is the ticket's "家族是数据而非代码" criterion, checked where a
    regression would actually show up: the modules that own derivation, DFM and
    template loading must not contain a family identifier as a *string literal*.
    Prose that names a family when explaining a measurement is documentation and
    is deliberately not flagged — only a literal in code could be compared
    against, which is what a branch would need.
    """
    import ast

    family_ids = {"bracket", "housing"}
    watched = ["deriver.py", "dfm.py", "template.py", "parameters.py"]

    offenders: list[str] = []
    for name in watched:
        source = (repo_root / "server" / "app" / name).read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if node.value in family_ids:
                    offenders.append(f"{name}:{node.lineno} 出现族名字面量 {node.value!r}")

    assert offenders == [], (
        "推导器代码里出现了具体部件族的名字面量;部件族应只存在于它自己的模板目录:"
        f"{offenders}"
    )
