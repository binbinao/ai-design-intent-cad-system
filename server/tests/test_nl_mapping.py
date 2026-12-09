"""Seam B: one Chinese sentence in, a set of parameter changes out — pending confirmation.

ADR-0019 fixes the boundary this file tests.  The LLM is the only place language
is understood, its answer is a *structured change set or a refusal*, and every
word the user reads afterwards (the change list, the refusal, the reminder of what
this template can change) is assembled by deterministic code from the template's
schema.  The LLM is therefore a replaceable part: these tests drive the seam with
fixed mappers, so the whole entry point runs offline, and the shipped default
(a rule-based reader, `nlmap.RuleMapper`) is exercised through the same door.

What the ticket promises, and where:

* a sentence becomes a set of changes, shown with the value it replaces — no
  write yet (`test_a_chinese_sentence_comes_back_as_changes_to_confirm`);
* only a confirmation writes, and it lands in the record under the NL channel
  (`test_confirming_writes_one_line_on_the_natural_language_channel`);
* a cancelled preview leaves the record byte-for-byte untouched
  (`test_cancelling_a_preview_leaves_no_trace`);
* one sentence may change several parameters
  (`test_one_sentence_can_change_several_parameters`);
* a model answer that is not a change set — prose, a parameter that does not
  exist, a value outside the range — is refused, never written
  (`test_free_text_from_the_model_is_refused_not_shown`,
  `test_a_fabricated_parameter_name_is_refused_not_written`,
  `test_an_out_of_range_value_from_the_model_is_refused`);
* a vague phrase is an interpretation the user confirms, or a refusal — never a
  silent edit (`test_a_vague_phrase_is_shown_as_an_interpretation_first`,
  `test_the_default_reader_refuses_a_vague_phrase_and_says_what_to_say`);
* the confirmed change is a normal log line, so undo reverses it by appending
  (`test_a_confirmed_mapping_is_undone_by_appending_a_reverse_change`).
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import nlmap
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


@pytest.fixture
def client(settings, monkeypatch):
    from app import main

    monkeypatch.setattr(main, "get_settings", lambda: settings)
    return TestClient(main.create_app())


class FixedMapper:
    """A stand-in for the model: it answers exactly what the test tells it to.

    Deliberately dumb.  The point of the seam is that *nothing* downstream trusts
    this object, so a test can hand it prose, a fabricated parameter or an
    out-of-range number and observe what the system does about it.
    """

    def __init__(self, raw: object, name: str = "fixed") -> None:
        self.raw = raw
        self.name = name

    def propose(self, request: nlmap.MappingRequest) -> object:
        return self.raw


def _use_mapper(monkeypatch, mapper) -> None:
    from app import main

    monkeypatch.setattr(main, "get_nl_mapper", lambda: mapper)


def _create(client: TestClient, template_id: str = "bracket") -> dict:
    response = client.post("/api/records", json={"template_id": template_id})
    assert response.status_code == 201, response.text
    return response.json()


def _record_file(data_dir, record_id: str):
    return data_dir / "records" / record_id / "intent.jsonl"


def _preview(client: TestClient, record_id: str, sentence: str) -> dict:
    return client.post(
        f"/api/records/{record_id}/nl/preview", json={"sentence": sentence}
    ).json()


def _apply(client: TestClient, record_id: str, sentence: str, changes: dict, **extra):
    return client.post(
        f"/api/records/{record_id}/nl/apply",
        json={"sentence": sentence, "changes": changes, **extra},
    )


# -- the sentence becomes a change set, shown before anything is written ----


def test_a_chinese_sentence_comes_back_as_changes_to_confirm(client):
    created = _create(client)
    record_id = created["record_id"]

    body = _preview(client, record_id, "把壁厚改成 3mm")

    assert body["outcome"] == "changes"
    assert body["sentence"] == "把壁厚改成 3mm"
    assert body["mapper"] == "rule"
    assert body["changes_map"] == {"wall_thickness": "3 mm"}
    assert body["rejection"] is None

    change = body["changes"][0]
    # The panel shows what the number was, so a misunderstanding is visible
    # before it is a change (ADR-0016: never a silent edit).
    assert change["name"] == "wall_thickness"
    assert change["label"] == "壁厚"
    assert change["before"] == "2.5 mm"
    assert change["after"] == "3 mm"
    assert "壁厚" in change["text"]


def test_a_preview_writes_nothing(client, data_dir):
    created = _create(client)
    record_id = created["record_id"]
    before = _record_file(data_dir, record_id).read_bytes()

    _preview(client, record_id, "把壁厚改成 3mm")

    assert _record_file(data_dir, record_id).read_bytes() == before
    assert client.get(f"/api/records/{record_id}").json()["revision"] == 1


def test_confirming_writes_one_line_on_the_natural_language_channel(client):
    created = _create(client)
    record_id = created["record_id"]
    preview = _preview(client, record_id, "把壁厚改成 3mm")

    response = _apply(
        client, record_id, "把壁厚改成 3mm", preview["changes_map"], base_revision=1
    )
    assert response.status_code == 200, response.text
    updated = response.json()

    assert updated["revision"] == 2
    assert updated["parameters"]["wall_thickness"] == "3 mm"
    assert updated["conflict"] is None
    assert updated["sentence"] == "把壁厚改成 3mm"

    log = client.get(f"/api/records/{record_id}/changes").json()["changes"]
    assert [line["source_channel"] for line in log] == ["template_selected", "nl"]
    assert log[-1]["changed"] == {"wall_thickness": "3 mm"}
    assert log[-1]["channel_label"] == "NL"
    # The sentence travels with the line, so "why is this wall 3 mm" can be
    # answered from the record alone.
    assert log[-1]["nl_request"] == {"sentence": "把壁厚改成 3mm"}


def test_a_draft_only_sentence_is_also_answered_from_the_record(client, monkeypatch):
    """The NL channel writes the same record, so it gets the same two tiers.

    A sentence that only moves the draft angle is a record-tier change however it
    was phrased (ADR-0011/0019): confirming it must not start the engine, and the
    violation it produces must be in the same response the user confirms.
    """
    from app import deriver

    created = _create(client)
    record_id = created["record_id"]
    preview = _preview(client, record_id, "把拔模角改成 0.8 度")
    assert preview["changes_map"] == {"draft_angle": "0.8 deg"}

    class _MustNotBeConstructed:
        def __init__(self, *args, **kwargs):
            raise AssertionError("记录层的 NL 变更不应启动引擎")

    original = deriver.EngineSession
    monkeypatch.setattr(deriver, "EngineSession", _MustNotBeConstructed)
    try:
        response = _apply(
            client, record_id, "把拔模角改成 0.8 度", preview["changes_map"]
        )
    finally:
        monkeypatch.setattr(deriver, "EngineSession", original)

    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["parameters"]["draft_angle"] == "0.8 deg"
    assert updated["geometry_pending"] is not None
    draft = [item for item in updated["violations"] if item["rule"] == "min_draft"]
    assert draft and draft[0]["actual"] == 0.8

    log = client.get(f"/api/records/{record_id}/changes").json()["changes"]
    assert log[-1]["source_channel"] == "nl"
    assert log[-1]["quality"]["measured_at"] == 1


def test_cancelling_a_preview_leaves_no_trace(client, data_dir):
    created = _create(client)
    record_id = created["record_id"]
    before = _record_file(data_dir, record_id).read_bytes()

    # A preview the user then declines: the request simply is not made.  Nothing
    # is staged on the server, so there is nothing to undo either.
    _preview(client, record_id, "把壁厚改成 3mm")

    history = client.get(f"/api/records/{record_id}/history").json()
    assert history["latest_revision"] == 1
    assert len(history["entries"]) == 1
    assert history["can_undo"] is False
    assert _record_file(data_dir, record_id).read_bytes() == before


def test_one_sentence_can_change_several_parameters(client):
    created = _create(client)
    record_id = created["record_id"]

    body = _preview(client, record_id, "把长度改成 200mm,宽度改成 80mm")

    assert body["outcome"] == "changes"
    assert body["changes_map"] == {"length": "200 mm", "width": "80 mm"}
    assert [change["name"] for change in body["changes"]] == ["length", "width"]

    applied = _apply(
        client, record_id, "把长度改成 200mm,宽度改成 80mm", body["changes_map"]
    ).json()

    assert applied["revision"] == 2
    assert applied["parameters"]["length"] == "200 mm"
    assert applied["parameters"]["width"] == "80 mm"
    assert applied["envelope_mm"] == pytest.approx([200.0, 80.0, 30.0], abs=0.01)

    # One sentence is one line of history, not two (ADR-0015: the log is the
    # unit of intent, and the intent was one sentence).
    log = client.get(f"/api/records/{record_id}/changes").json()["changes"]
    assert len(log) == 2
    assert log[-1]["changed"] == {"length": "200 mm", "width": "80 mm"}


def test_a_mapping_can_use_the_panel_labels_and_the_declared_aliases(client):
    created = _create(client)
    record_id = created["record_id"]

    # 「总宽」 is the label the panel shows; 「厚度」 is a declared alias.  Both are
    # vocabulary the template itself publishes — the mapper invents nothing.
    body = _preview(client, record_id, "总宽改成 80mm,厚度改成 3mm")

    assert body["changes_map"] == {"width": "80 mm", "wall_thickness": "3 mm"}


# -- the model's answer is untrusted --------------------------------------


def test_free_text_from_the_model_is_refused_not_shown(client, data_dir, monkeypatch):
    _use_mapper(monkeypatch, FixedMapper("SURE THING! I changed the wall for you."))
    created = _create(client)
    record_id = created["record_id"]
    before = _record_file(data_dir, record_id).read_bytes()

    body = _preview(client, record_id, "把壁厚改成 3mm")

    assert body["outcome"] == "rejected"
    assert body["rejection"]["reason_code"] == "unstructured_output"
    # ADR-0019: no model-authored text ever reaches the user — not even as the
    # explanation of why it was refused.
    assert "SURE THING" not in json.dumps(body, ensure_ascii=False)
    assert body["changes_map"] == {}
    assert _record_file(data_dir, record_id).read_bytes() == before


def test_a_fabricated_parameter_name_is_refused_not_written(client, data_dir, monkeypatch):
    _use_mapper(monkeypatch, FixedMapper({"changes": {"flux_capacitor": "1 mm"}}))
    created = _create(client)
    record_id = created["record_id"]
    before = _record_file(data_dir, record_id).read_bytes()

    body = _preview(client, record_id, "加个电容")

    assert body["outcome"] == "rejected"
    assert body["rejection"]["reason_code"] == "unknown_parameter"
    # Naming the unknown parameter is deterministic copy about *structure*, not
    # the model's prose.
    assert "flux_capacitor" in body["rejection"]["message"]
    assert body["changes_map"] == {}
    assert _record_file(data_dir, record_id).read_bytes() == before


def test_an_out_of_range_value_from_the_model_is_refused(client, data_dir, monkeypatch):
    _use_mapper(monkeypatch, FixedMapper({"changes": {"wall_thickness": "12 mm"}}))
    created = _create(client)
    record_id = created["record_id"]
    before = _record_file(data_dir, record_id).read_bytes()

    body = _preview(client, record_id, "把壁厚改成 12mm")

    assert body["outcome"] == "rejected"
    assert body["rejection"]["reason_code"] == "invalid_value"
    assert "1..6 mm" in body["rejection"]["message"]
    assert _record_file(data_dir, record_id).read_bytes() == before


def test_a_whole_set_is_refused_when_one_change_in_it_is_invalid(client, monkeypatch):
    _use_mapper(
        monkeypatch,
        FixedMapper({"changes": {"length": "200 mm", "wall_thickness": "12 mm"}}),
    )
    created = _create(client)
    record_id = created["record_id"]

    body = _preview(client, record_id, "把长度改成 200mm,壁厚改成 12mm")

    # No partial application: the preview either shows a set that can be built or
    # a refusal (ADR-0016 — a half-applied sentence is a lie about what was heard).
    assert body["outcome"] == "rejected"
    assert body["changes_map"] == {}


def test_the_model_may_say_it_cannot_map_the_sentence(client, monkeypatch):
    _use_mapper(monkeypatch, FixedMapper({"reject": True}))
    created = _create(client)
    record_id = created["record_id"]

    body = _preview(client, record_id, "把这个件做成圆的")

    assert body["outcome"] == "rejected"
    assert body["rejection"]["reason_code"] == "unmappable"
    assert body["rejection"]["unmet_requirement"]["text"] == "把这个件做成圆的"


# -- the refusal tells the user what they could say instead ----------------


def test_the_default_reader_refuses_a_vague_phrase_and_says_what_to_say(client):
    created = _create(client)
    record_id = created["record_id"]

    body = _preview(client, record_id, "再窄一点")

    assert body["outcome"] == "rejected"
    assert body["rejection"]["reason_code"] == "unmappable"
    # The list is read from `generator.toml`, never from the model (ADR-0019):
    # every parameter, with what it means and its legal range.
    parameters = {entry["name"]: entry for entry in body["rejection"]["parameters"]}
    assert set(parameters) == {
        "length",
        "width",
        "height",
        "wall_thickness",
        "draft_angle",
        "hole_diameter",
        "hole_inset",
    }
    assert parameters["width"]["label"] == "总宽"
    assert parameters["width"]["meaning"].strip()
    assert parameters["width"]["range"] == "20–250 mm"
    # The original words survive verbatim, for the unmet-requirement field
    # ticket #8 owns (ADR-0016).
    assert body["rejection"]["unmet_requirement"]["text"] == "再窄一点"
    assert body["rejection"]["unmet_requirement"]["reason"]


def test_a_partly_readable_sentence_is_refused_rather_than_half_applied(client, data_dir):
    created = _create(client)
    record_id = created["record_id"]
    before = _record_file(data_dir, record_id).read_bytes()

    body = _preview(client, record_id, "把长度改成 200mm,再窄一点")

    assert body["outcome"] == "rejected"
    assert body["changes_map"] == {}
    assert _record_file(data_dir, record_id).read_bytes() == before


def test_a_vague_phrase_is_shown_as_an_interpretation_first(client, monkeypatch):
    _use_mapper(monkeypatch, FixedMapper({"changes": {"width": "50 mm"}}))
    created = _create(client)
    record_id = created["record_id"]

    body = _preview(client, record_id, "再窄一点")

    # What a language model is allowed to do with an ambiguous phrase: interpret
    # it into concrete parameters — visibly, and only as a proposal.
    assert body["outcome"] == "changes"
    assert body["changes_map"] == {"width": "50 mm"}
    assert body["changes"][0]["before"] == "60 mm"
    assert client.get(f"/api/records/{record_id}").json()["parameters"]["width"] == "60 mm"


# -- confirmation is the only writer -------------------------------------


def test_confirming_a_change_that_was_never_previewed_is_still_checked(client):
    created = _create(client)
    record_id = created["record_id"]

    response = _apply(client, record_id, "把壁厚改成 12mm", {"wall_thickness": "12 mm"})

    assert response.status_code == 422
    assert response.json()["failure"]["kind"] == "invalid_parameters"
    assert len(client.get(f"/api/records/{record_id}/changes").json()["changes"]) == 1


def test_a_blank_sentence_is_refused(client):
    created = _create(client)
    record_id = created["record_id"]

    response = client.post(
        f"/api/records/{record_id}/nl/preview", json={"sentence": "   "}
    )

    assert response.status_code == 422
    assert response.json()["failure"]["kind"] == "invalid_parameters"


def test_a_confirmed_mapping_is_undone_by_appending_a_reverse_change(client, data_dir):
    created = _create(client)
    record_id = created["record_id"]
    record_file = _record_file(data_dir, record_id)
    original = record_file.read_bytes()

    preview = _preview(client, record_id, "把长度改成 200mm,宽度改成 80mm")
    _apply(client, record_id, "把长度改成 200mm,宽度改成 80mm", preview["changes_map"])
    after_apply = record_file.read_bytes()
    assert after_apply.startswith(original)

    undone = client.post(f"/api/records/{record_id}/undo").json()

    assert undone["parameters"]["length"] == "120 mm"
    assert undone["parameters"]["width"] == "60 mm"

    log = client.get(f"/api/records/{record_id}/changes").json()["changes"]
    assert [line["source_channel"] for line in log] == ["template_selected", "nl", "undo"]
    # Appended, not rewritten: the NL line is still exactly what it was.
    assert record_file.read_bytes().startswith(after_apply)


# -- the model is swappable, and an unwired one refuses loudly -------------


def test_an_unwired_model_refuses_instead_of_guessing(engine_settings, repo_root, data_dir, monkeypatch):
    from app import main

    settings = Settings(
        solidcraft_cli=engine_settings["cli"],
        solidcraft_version=engine_settings["version"],
        derive_timeout_seconds=float(engine_settings["timeout"]),
        data_dir=data_dir,
        repo_root=repo_root,
        nl_mapper="llm",
    )
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    client = TestClient(main.create_app())
    created = _create(client)
    record_id = created["record_id"]

    response = client.post(
        f"/api/records/{record_id}/nl/preview", json={"sentence": "把壁厚改成 3mm"}
    )

    assert response.status_code == 503
    failure = response.json()["failure"]
    assert failure["kind"] == "nl_mapper_unconfigured"
    # Loud, and it says where the switch is — it does not silently fall back to
    # the rule reader and pretend the model answered.
    assert "NL_MAPPER" in failure["message"]
    assert len(client.get(f"/api/records/{record_id}/changes").json()["changes"]) == 1


def test_the_preview_payload_has_the_keys_the_browser_reads(client):
    """The panel's `fromPreview` reads these spellings; this pins them.

    The panel is TypeScript and the record is snake_case, so exactly one function
    translates between them.  If a key is renamed here without there, the panel
    silently shows nothing — which is why the shape is asserted rather than
    assumed from the route's return type.
    """
    created = _create(client)
    record_id = created["record_id"]

    changes_body = _preview(client, record_id, "把壁厚改成 3mm")
    assert set(changes_body) == {
        "sentence",
        "mapper",
        "outcome",
        "changes_map",
        "changes",
        "rejection",
        "record_id",
        "base_revision",
    }
    assert set(changes_body["changes"][0]) == {"name", "label", "before", "after", "text"}

    refused_body = _preview(client, record_id, "再窄一点")
    assert set(refused_body["rejection"]) == {
        "reason_code",
        "message",
        "detail",
        "unmet_requirement",
        "parameters",
    }
    assert set(refused_body["rejection"]["parameters"][0]) >= {
        "name",
        "label",
        "meaning",
        "range",
        "current",
    }


def test_a_sentence_may_use_the_verb_the_trade_uses(client):
    created = _create(client)
    record_id = created["record_id"]

    # 「加厚」 is how the trade says "make the wall thicker"; it is an alias the
    # template declares, not a pattern the code guesses at.
    body = _preview(client, record_id, "加厚到 3mm")

    assert body["changes_map"] == {"wall_thickness": "3 mm"}


def test_a_sentence_may_write_the_unit_in_chinese(client):
    created = _create(client)
    record_id = created["record_id"]

    # 「3 毫米」 and 「3mm」 are the same statement; only a unit *synonym* is
    # accepted, never a conversion (parameters.py: 「不要换算后再填」).
    body = _preview(client, record_id, "把壁厚改成 3 毫米")

    assert body["changes_map"] == {"wall_thickness": "3 mm"}


def test_a_degree_angle_can_be_said_in_chinese(client):
    created = _create(client)
    record_id = created["record_id"]

    body = _preview(client, record_id, "拔模角改成 2 度")

    assert body["changes_map"] == {"draft_angle": "2 deg"}


def test_a_unit_that_would_need_conversion_is_refused(client):
    created = _create(client)
    record_id = created["record_id"]

    # 3 cm is not 30 mm to this system: silently rescaling a number the user typed
    # is exactly the kind of help ADR-0016 forbids.  The refusal names the unit
    # the template declares, so the next sentence can be right.
    body = _preview(client, record_id, "把壁厚改成 3cm")

    assert body["outcome"] == "rejected"
    assert body["rejection"]["reason_code"] == "invalid_value"
    assert body["rejection"]["message"] == "参数 wall_thickness 的单位是 mm,收到 cm"
    # And it says what this template will take, in the panel's own words.
    assert "壁厚的取值范围是 1–6 mm" in body["rejection"]["detail"]


def test_the_second_part_family_maps_its_own_parameters(client):
    created = _create(client, "housing")
    record_id = created["record_id"]

    body = _preview(client, record_id, "内腔长度改成 120mm,闭合方式改成 snap")

    # Both a numeric and a choice parameter, from one family that is not the
    # bracket: nothing bracket-specific may leak into the mapping.
    assert body["changes_map"] == {"cavity_length": "120 mm", "closure_type": "snap"}


def test_the_template_says_how_its_parameters_are_said_in_chinese(repo_root):
    for family in ("bracket", "housing"):
        template = load_template(repo_root / "generators" / family)
        for spec in template.parameters.values():
            assert spec.aliases, f"{family}.{spec.name} 没有声明中文说法"


# -- seam B on its own, without the engine --------------------------------


def _bracket_request(repo_root, sentence: str) -> nlmap.MappingRequest:
    template = load_template(repo_root / "generators" / "bracket")
    values = {
        name: f"{spec.default:g} {spec.unit}".strip()
        for name, spec in template.parameters.items()
    }
    return nlmap.MappingRequest.from_template(template, values, sentence=sentence)


def test_the_prompt_carries_the_schema_and_forbids_prose(repo_root):
    request = _bracket_request(repo_root, "把长度改成 200mm")
    prompt = request.as_prompt()

    assert "把长度改成 200mm" in prompt
    for spec in load_template(repo_root / "generators" / "bracket").parameters.values():
        assert spec.name in prompt
    # The contract the answer must satisfy is stated with the schema, not
    # remembered by the model.
    assert "changes" in prompt


def test_map_sentence_refuses_a_change_set_with_an_unknown_name(repo_root):
    template = load_template(repo_root / "generators" / "bracket")
    request = _bracket_request(repo_root, "加个凸台")
    mapper = FixedMapper({"changes": {"rib_height": "3 mm"}})

    result = nlmap.map_sentence(template, request, mapper)

    assert result.outcome == "rejected"
    assert result.rejection is not None
    assert result.rejection.reason_code == "unknown_parameter"
    assert result.changes == ()


def test_map_sentence_accepts_a_clean_change_set(repo_root):
    template = load_template(repo_root / "generators" / "bracket")
    request = _bracket_request(repo_root, "把壁厚改成 3mm")

    result = nlmap.map_sentence(template, request, FixedMapper({"changes": {"wall_thickness": "3mm"}}))

    assert result.outcome == "changes"
    assert result.change_map == {"wall_thickness": "3 mm"}
    assert result.rejection is None
