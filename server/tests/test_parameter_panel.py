"""The parameter panel, seen from the browser's side of the API.

Still seam A (the deriver) reached over HTTP: these tests assert only what a
user could observe — the template's full parameter list with meaning, type,
range and unit; every parameter actually being editable; the panel and the
intent record agreeing on the value; an out-of-range value being refused with
its legal range; and what happens when the two channels (natural language and
direct edit) write the same parameter nearly at once.

ADR-0008 fixes the conflict rule: the later write wins, and both writes stay in
the record.  The mechanism here is optimistic concurrency — the panel says which
revision it was showing, and a write that was based on an older revision is
applied *on top of* what happened meanwhile and reported back as a conflict.
"""

import pytest
from fastapi.testclient import TestClient

from app.settings import Settings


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


def _create(client: TestClient, template_id: str = "bracket") -> dict:
    response = client.post("/api/records", json={"template_id": template_id})
    assert response.status_code == 201, response.text
    return response.json()


def _template(client: TestClient, template_id: str) -> dict:
    return client.get(f"/api/templates/{template_id}").json()


def _change(client: TestClient, record_id: str, **body) -> dict:
    response = client.post(f"/api/records/{record_id}/parameters", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_the_panel_lists_every_parameter_with_meaning_type_range_and_unit(client):
    bracket = _template(client, "bracket")
    specs = {spec["name"]: spec for spec in bracket["parameters"]}

    assert set(specs) == {
        "length",
        "width",
        "height",
        "wall_thickness",
        "draft_angle",
        "hole_diameter",
        "hole_inset",
    }
    assert len(bracket["parameters"]) == 7

    for name, spec in specs.items():
        # Something a semi-professional can read, not just the identifier.
        assert spec["meaning"].strip(), name
        assert spec["type"] in {"decimal", "choice"}, name
        assert spec["unit"] or spec["values"], name

    assert specs["length"]["meaning"] != specs["wall_thickness"]["meaning"]
    assert specs["length"]["min"] == 40
    assert specs["length"]["max"] == 400
    assert specs["length"]["unit"] == "mm"


def test_fixing_a_parameter_description_does_not_invalidate_a_record(bracket_template, tmp_path):
    """The template version exists so geometry replays identically (ADR-0023).

    A human-readable label is not geometry.  If editing one shifted the version,
    every old RFQ would become unopenable for a typo fix.
    """
    import shutil

    from app.template import load_template

    copy = tmp_path / "bracket"
    shutil.copytree(bracket_template, copy)
    before = load_template(copy).version

    docs = copy / "parameters.zh.toml"
    docs.write_text(docs.read_text(encoding="utf-8").replace("总长", "整体长度"), encoding="utf-8")

    later = load_template(copy)
    assert later.version == before
    assert next(s for s in later.parameters.values() if s.name == "length").meaning.startswith("沿 X")
    assert next(s for s in later.parameters.values() if s.name == "length").label == "整体长度"


def test_every_declared_parameter_has_a_label_and_a_meaning_in_both_families(repo_root):
    from app.template import load_template

    for family in ("bracket", "housing"):
        template = load_template(repo_root / "generators" / family)
        for spec in template.parameters.values():
            assert spec.label.strip(), f"{family}.{spec.name} 缺 label"
            assert spec.meaning.strip(), f"{family}.{spec.name} 缺 meaning"


def test_a_choice_parameter_states_its_values_instead_of_a_numeric_range(client):
    housing = _template(client, "housing")
    specs = {spec["name"]: spec for spec in housing["parameters"]}

    assert len(specs) == 9
    assert specs["closure_type"]["type"] == "choice"
    assert specs["closure_type"]["values"] == ["snap", "lip", "screw"]
    assert specs["closure_type"]["meaning"].strip()
    assert specs["cavity_length"]["min"] == 40
    assert specs["cavity_length"]["max"] == 300


def test_every_parameter_can_be_edited_and_the_geometry_follows(client):
    created = _create(client)
    record_id = created["record_id"]
    previous = created

    # Every one of the seven parameters is editable through the same door.
    #
    # `hole_diameter` and `hole_inset` are accepted and recorded like the rest,
    # but they do not move the volume: the bracket template drills its holes at
    # z = height, i.e. into the opening left by the top-side shell, so no
    # material is removed.  That is a defect in the template (ticket #20), not
    # in the panel — the panel must not paper over it by pretending the number
    # changed something.
    #
    # `draft_angle` is a third case again, and it is by design rather than a
    # defect: it does move the geometry (measured, 0.5 → 4 deg costs 139.13 mm³
    # on this part), but it is the record tier's own parameter, so changing it is
    # answered without a rebuild (ADR-0011, ticket #9) and the preview keeps the
    # build it already had.  `test_dfm_record_tier.py` owns that behaviour; here
    # the panel only has to accept and record the number.
    geometry_driving = {
        "length": "200 mm",
        "width": "80 mm",
        "height": "40 mm",
        "wall_thickness": "3 mm",
    }
    accepted_only = {
        "hole_diameter": "10 mm",
        "hole_inset": "20 mm",
    }

    for name, value in {**geometry_driving, **accepted_only}.items():
        response = client.post(
            f"/api/records/{record_id}/parameters",
            json={"changes": {name: value}, "source_channel": "direct_edit"},
        )
        assert response.status_code == 200, f"{name}: {response.text}"
        updated = response.json()

        assert updated["parameters"][name] == value, name
        assert updated["revision"] == previous["revision"] + 1, name
        if name in geometry_driving:
            assert updated["glb_url"] != previous["glb_url"], name
            assert abs(updated["volume_mm3"] - previous["volume_mm3"]) > 1e-6, name
        else:
            # Accepted and recorded; whether the solid moved is the template's
            # business (see `KNOWN_TEMPLATE_DEFECTS` in
            # `test_parameter_effectiveness.py`), not this panel's.
            assert updated["glb_url"] != previous["glb_url"], name
        previous = updated

    # The record tier's own parameter is the exception: accepted and recorded, and
    # answered without a rebuild (ADR-0011, ticket #9).
    draft = client.post(
        f"/api/records/{record_id}/parameters",
        json={"changes": {"draft_angle": "2 deg"}, "source_channel": "direct_edit"},
    ).json()
    assert draft["parameters"]["draft_angle"] == "2 deg"
    assert draft["geometry_pending"] is not None
    assert draft["glb_url"] == previous["glb_url"]


def test_the_panel_shows_the_value_the_record_replays_to(client):
    created = _create(client)
    record_id = created["record_id"]

    _change(client, record_id, changes={"wall_thickness": "3 mm"}, source_channel="direct_edit")
    _change(client, record_id, changes={"length": "200.0 mm"}, source_channel="direct_edit")

    replayed = client.get(f"/api/records/{record_id}").json()["parameters"]
    log = client.get(f"/api/records/{record_id}/changes").json()["changes"]

    assert replayed == log[-1]["parameters"]
    assert log[-1]["source_channel"] == "direct_edit"
    assert log[-1]["changed"] == {"length": "200 mm"}
    # Every declared parameter has a value, so the panel never has a hole in it.
    assert set(replayed) == {spec["name"] for spec in _template(client, "bracket")["parameters"]}


def test_an_edit_inside_the_range_reaches_the_record_unchanged(client):
    created = _create(client)
    record_id = created["record_id"]

    _change(client, record_id, changes={"wall_thickness": "3.0 mm"}, source_channel="direct_edit")

    log = client.get(f"/api/records/{record_id}/changes").json()["changes"]
    assert log[-1]["parameters"]["wall_thickness"] == "3 mm"
    # What the panel re-reads is the same string, not a re-formatted guess.
    assert client.get(f"/api/records/{record_id}").json()["parameters"]["wall_thickness"] == "3 mm"


def test_a_value_outside_the_range_is_refused_and_the_legal_range_is_named(client):
    created = _create(client)
    record_id = created["record_id"]

    response = client.post(
        f"/api/records/{record_id}/parameters",
        json={"changes": {"length": "9999 mm"}, "source_channel": "direct_edit"},
    )

    assert response.status_code == 422
    failure = response.json()["failure"]
    assert failure["kind"] == "invalid_parameters"
    assert "40..400 mm" in failure["message"]
    assert failure["fields"]["parameter"] == "length"
    assert failure["fields"]["minimum"] == "40"
    assert failure["fields"]["maximum"] == "400"

    low = client.post(
        f"/api/records/{record_id}/parameters",
        json={"changes": {"wall_thickness": "0.5 mm"}, "source_channel": "direct_edit"},
    )
    assert low.status_code == 422
    assert "1..6 mm" in low.json()["failure"]["message"]

    assert len(client.get(f"/api/records/{record_id}/changes").json()["changes"]) == 1


def test_a_value_outside_a_choice_lists_the_values_that_are_allowed(client):
    created = _create(client, "housing")
    record_id = created["record_id"]

    response = client.post(
        f"/api/records/{record_id}/parameters",
        json={"changes": {"closure_type": "glue"}, "source_channel": "direct_edit"},
    )

    assert response.status_code == 422
    failure = response.json()["failure"]
    assert "snap" in failure["message"] and "lip" in failure["message"]
    assert failure["fields"]["parameter"] == "closure_type"
    assert failure["fields"]["values"] == "snap, lip, screw"


def test_the_later_of_two_conflicting_writes_wins_and_both_stay_in_the_log(client):
    created = _create(client)
    record_id = created["record_id"]

    spoken = _change(
        client,
        record_id,
        changes={"wall_thickness": "3 mm"},
        source_channel="natural_language",
        base_revision=1,
    )
    assert spoken["parameters"]["wall_thickness"] == "3 mm"
    assert spoken["conflict"] is None

    typed = client.post(
        f"/api/records/{record_id}/parameters",
        json={
            "changes": {"wall_thickness": "2 mm"},
            "source_channel": "direct_edit",
            "base_revision": 1,
        },
    )
    assert typed.status_code == 200, typed.text
    body = typed.json()

    # Later write wins, and it wins over what the earlier one produced.
    assert body["parameters"]["wall_thickness"] == "2 mm"

    conflict = body["conflict"]
    assert conflict is not None
    assert conflict["expected_revision"] == 1
    assert conflict["actual_revision"] == 2
    assert len(conflict["superseded"]) == 1
    superseded = conflict["superseded"][0]
    # `natural_language` went in; the record stores the channel under one
    # spelling (`intent.SOURCE_NL`), which is what history and the panel read.
    assert superseded["source_channel"] == "nl"
    assert superseded["source_label"] == "自然语言"
    assert superseded["changed"] == {"wall_thickness": "3 mm"}
    assert conflict["message"]

    # Both changes are still in the record, in the order they happened.
    log = client.get(f"/api/records/{record_id}/changes").json()["changes"]
    assert [line["source_channel"] for line in log] == [
        "template_selected",
        "nl",
        "direct_edit",
    ]
    assert log[1]["changed"] == {"wall_thickness": "3 mm"}
    assert log[2]["changed"] == {"wall_thickness": "2 mm"}
    assert log[1]["parameters"]["wall_thickness"] == "3 mm"

    # And the design really is the later write.
    assert client.get(f"/api/records/{record_id}").json()["parameters"]["wall_thickness"] == "2 mm"


def test_a_conflict_over_different_parameters_still_keeps_both_edits(client):
    created = _create(client)
    record_id = created["record_id"]

    _change(client, record_id, changes={"width": "80 mm"}, source_channel="natural_language", base_revision=1)
    body = _change(client, record_id, changes={"length": "200 mm"}, source_channel="direct_edit", base_revision=1)

    assert body["parameters"]["width"] == "80 mm"
    assert body["parameters"]["length"] == "200 mm"
    assert body["conflict"]["superseded"][0]["changed"] == {"width": "80 mm"}


def test_an_edit_based_on_the_revision_the_panel_shows_is_not_a_conflict(client):
    created = _create(client)
    record_id = created["record_id"]

    first = _change(client, record_id, changes={"width": "80 mm"}, base_revision=1)
    assert first["conflict"] is None

    second = _change(client, record_id, changes={"length": "200 mm"}, base_revision=2)
    assert second["conflict"] is None


def test_a_client_that_does_not_state_its_revision_is_never_told_of_a_conflict(client):
    created = _create(client)
    record_id = created["record_id"]

    _change(client, record_id, changes={"width": "80 mm"})
    body = _change(client, record_id, changes={"length": "200 mm"})

    assert body["conflict"] is None


def test_each_change_names_its_channel_in_words_a_user_reads(client):
    created = _create(client)
    record_id = created["record_id"]

    _change(client, record_id, changes={"width": "80 mm"}, source_channel="direct_edit")

    log = client.get(f"/api/records/{record_id}/changes").json()["changes"]
    # The stored value stays a stable token (ADR-0023: field values are not
    # compressed, but they are also not prose) and the label travels alongside.
    assert log[-1]["source_channel"] == "direct_edit"
    assert log[-1]["source_label"] == "直接编辑"
    assert log[0]["source_label"] == "模板默认值"


def test_a_channel_outside_the_two_real_ones_is_refused(client):
    created = _create(client)
    record_id = created["record_id"]

    response = client.post(
        f"/api/records/{record_id}/parameters",
        json={"changes": {"width": "80 mm"}, "source_channel": "telepathy"},
    )

    assert response.status_code == 422
    assert response.json()["failure"]["kind"] == "invalid_parameters"
    assert len(client.get(f"/api/records/{record_id}/changes").json()["changes"]) == 1


def test_the_natural_language_channel_is_stored_under_one_spelling(client):
    created = _create(client)
    record_id = created["record_id"]

    # The NL ticket may spell its channel either way; the record must not end up
    # with two spellings for one channel.  `nl` is the stored token, so the other
    # spelling is what this exercises.
    _change(client, record_id, changes={"width": "80 mm"}, source_channel="natural_language")

    log = client.get(f"/api/records/{record_id}/changes").json()["changes"]
    assert log[-1]["source_channel"] == "nl"
    assert log[-1]["source_label"] == "自然语言"
