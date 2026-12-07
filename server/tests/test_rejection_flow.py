"""Seam B's refusal path, end to end: a sentence nothing can express becomes data.

ADR-0016 is the whole ticket.  When a sentence cannot be mapped to any parameter
of the current template the system must not fuzzy-match it, must not silently
drop it, and must not pretend it was heard:

* nothing about the design changes — not one parameter value;
* the user is told, in words assembled from `generator.toml`, what this template
  *can* change (name, meaning, range) so the next attempt has somewhere to start;
* the sentence is kept, verbatim, as an unmet requirement on the RFQ, with the
  reason it was refused;
* the refusal itself is one line in the append-only log, so refusals are
  replayable and countable (ADR-0015/0023) — a refusal line changes no value.

Two invariants are pinned here rather than assumed:

* **a preview writes nothing.**  Interpretation is a proposal (ADR-0019), so the
  recording is a second, explicit call — the same preview/confirm split the
  change path uses.  The client makes that second call without asking again,
  because submitting the sentence *is* the act of asking;
* **repeating a refused sentence records it again.**  Two attempts are two
  facts about what the customer wanted; de-duplicating them in silence would be
  the same failure as ignoring the first one.

The last group is the reason the field exists at all: unmet requirements are
product data ("which feature is each family missing?"), so they are summarised
across RFQs and exportable as CSV.
"""

from __future__ import annotations

import pytest
from app import nlmap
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


def _create(client: TestClient, template_id: str = "bracket") -> str:
    response = client.post("/api/records", json={"template_id": template_id})
    assert response.status_code == 201, response.text
    return response.json()["record_id"]


def _log_file(data_dir, record_id: str):
    return data_dir / "records" / record_id / "intent.jsonl"


def _preview(client: TestClient, record_id: str, sentence: str) -> dict:
    response = client.post(
        f"/api/records/{record_id}/nl/preview", json={"sentence": sentence}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _record(client: TestClient, record_id: str, sentence: str):
    return client.post(
        f"/api/records/{record_id}/nl/reject", json={"sentence": sentence}
    )


def _log(client: TestClient, record_id: str) -> list[dict]:
    return client.get(f"/api/records/{record_id}/changes").json()["changes"]


# -- the refusal changes nothing but the log -------------------------------


def test_a_refused_sentence_appends_one_line_and_changes_no_parameter(client, data_dir):
    record_id = _create(client)
    before = client.get(f"/api/records/{record_id}").json()
    before_log = _log(client, record_id)

    response = _record(client, record_id, "再窄一点")

    assert response.status_code == 200, response.text
    after_log = _log(client, record_id)

    # Exactly one new line, and it is a refusal — not a change with an empty set.
    assert len(after_log) == len(before_log) + 1
    refusal = after_log[-1]
    assert refusal["kind"] == "rejection"
    assert refusal["changed"] == {}
    # The full parameter set is unchanged, so replay at this position still
    # produces the design that was there before the refusal (ADR-0023).
    assert refusal["parameters"] == before_log[-1]["parameters"]

    design = client.get(f"/api/records/{record_id}").json()
    assert design["parameters"] == before["parameters"]
    assert design["envelope_mm"] == before["envelope_mm"]
    assert design["volume_mm3"] == before["volume_mm3"]


def test_a_preview_of_a_refused_sentence_writes_nothing(client, data_dir):
    """The recording is its own call; interpretation stays a proposal (ADR-0019)."""
    record_id = _create(client)
    record_file = _log_file(data_dir, record_id)
    before = record_file.read_bytes()

    body = _preview(client, record_id, "再窄一点")

    assert body["outcome"] == "rejected"
    assert record_file.read_bytes() == before


def test_the_refusal_line_keeps_the_original_words_and_the_reason(client):
    record_id = _create(client)

    body = _record(client, record_id, "再窄一点").json()

    refusal = _log(client, record_id)[-1]
    # The user's words survive verbatim; nothing rephrases them (ADR-0019).
    assert refusal["nl_request"] == {"sentence": "再窄一点"}
    assert refusal["rejection"]["reason_code"] == "unmappable"
    # The reason is the deterministic copy the user was shown, not model prose.
    assert refusal["rejection"]["message"] == body["rejection"]["message"]
    assert "改动" in refusal["rejection"]["message"]


def test_the_refusal_lists_every_parameter_the_template_can_change(client):
    record_id = _create(client)

    body = _record(client, record_id, "这里要加个卡扣").json()

    parameters = {entry["name"]: entry for entry in body["rejection"]["parameters"]}
    template = client.get("/api/templates/bracket").json()
    declared = {spec["name"] for spec in template["parameters"]}

    # The whole schema, not the near misses — the answer to "what can I say?".
    assert set(parameters) == declared
    for entry in parameters.values():
        assert entry["label"]
        assert entry["meaning"].strip()
        assert entry["range"]
        assert entry["current"]


def test_the_unmet_requirement_is_visible_in_the_rfq_view(client):
    record_id = _create(client)

    body = _record(client, record_id, "这里要加个卡扣").json()

    unmet = body["unmet_requirements"]
    assert [entry["text"] for entry in unmet] == ["这里要加个卡扣"]
    assert unmet[0]["reason"]
    assert unmet[0]["reason_code"] == "unmappable"
    assert unmet[0]["source"] == "nl"
    assert unmet[0]["template_id"] == "bracket"
    assert unmet[0]["recorded_at"].endswith("Z")
    # Collected on the RFQ, read back through the RFQ surface — one document.
    again = client.get(f"/api/rfqs/{record_id}").json()
    assert [entry["text"] for entry in again["unmet_requirements"]] == ["这里要加个卡扣"]


def test_the_rfq_payload_words_the_field_neutrally(client):
    """「本次未能满足的需求」 — a fact about this RFQ, not a user error (ADR-0016)."""
    record_id = _create(client)

    payload = client.get(f"/api/rfqs/{record_id}").json()

    assert payload["unmet_requirements_title"] == "本次未能满足的需求"


# -- repeating a refusal is not a discard ----------------------------------


def test_the_same_refused_sentence_twice_records_two_unmet_requirements(client, data_dir):
    record_id = _create(client)

    _record(client, record_id, "再窄一点")
    _record(client, record_id, "再窄一点")

    unmet = client.get(f"/api/rfqs/{record_id}").json()["unmet_requirements"]
    assert [entry["text"] for entry in unmet] == ["再窄一点", "再窄一点"]

    refusals = [line for line in _log(client, record_id) if line["kind"] == "rejection"]
    assert len(refusals) == 2
    # The design is still the template's own state: two refusals changed nothing.
    design = client.get(f"/api/records/{record_id}").json()
    assert design["envelope_mm"] == pytest.approx([120.0, 60.0, 30.0], abs=0.01)


def test_a_refusal_does_not_count_as_a_change_in_the_rfq_line(client):
    """「N 条变更」 must not grow when a refusal changes nothing (ADR-0016).

    The refusal is in the log and is countable — but as a refusal, reported on
    its own field, so the RFQ's summary never overstates what the design did.
    """
    record_id = _create(client)
    client.post(
        f"/api/records/{record_id}/parameters",
        json={"changes": {"length": "200 mm"}},
    )
    before = client.get(f"/api/rfqs/{record_id}").json()["intent_record"]
    assert before["change_count"] == 2
    assert before["rejection_count"] == 0

    body = _record(client, record_id, "这里要加个卡扣").json()

    assert body["intent_record"]["change_count"] == 2
    assert body["intent_record"]["rejection_count"] == 1
    # The revision still moves: the line exists, so replays and history address it.
    assert body["intent_record"]["latest_revision"] == 3


# -- a refusal is not a change: it is not undoable --------------------------


def test_a_refusal_cannot_be_undone_because_it_changed_nothing(client):
    record_id = _create(client)
    _record(client, record_id, "再窄一点")

    history = client.get(f"/api/records/{record_id}/history").json()
    assert history["can_undo"] is False
    # The panel can say *why* the line is there without treating it as a change.
    assert history["entries"][-1]["kind_hint"] == "rejection"

    response = client.post(f"/api/records/{record_id}/undo")
    assert response.status_code == 409
    assert response.json()["failure"]["kind"] == "nothing_to_undo"


def test_a_refusal_does_not_disturb_undo_of_a_real_change(client):
    record_id = _create(client)
    client.post(
        f"/api/records/{record_id}/parameters",
        json={"changes": {"length": "200 mm"}},
    )
    _record(client, record_id, "再窄一点")

    history = client.get(f"/api/records/{record_id}/history").json()
    assert history["can_undo"] is True

    undone = client.post(f"/api/records/{record_id}/undo").json()
    assert undone["parameters"]["length"] == "120 mm"


# -- recording is only for sentences that really cannot be mapped ----------


def test_a_sentence_that_now_maps_to_changes_is_refused_instead_of_recorded(
    client, data_dir, monkeypatch
):
    """Recording a refusal the server no longer believes would be a false record.

    The mapper is consulted again on this call — the same "the server is the
    authority" rule the confirm step follows.  A sentence that maps to a change
    set is answered with a conflict, and nothing is written: the user has a
    proposal to confirm, not an unmet requirement.
    """
    from app import main

    record_id = _create(client)
    before = _log_file(data_dir, record_id).read_bytes()

    monkeypatch.setattr(
        main,
        "get_nl_mapper",
        lambda: _FixedMapper({"changes": {"width": "50 mm"}}),
    )
    response = _record(client, record_id, "再窄一点")

    assert response.status_code == 409
    assert response.json()["failure"]["kind"] == "conflict"
    assert _log_file(data_dir, record_id).read_bytes() == before
    assert client.get(f"/api/rfqs/{record_id}").json()["unmet_requirements"] == []


def test_a_blank_sentence_cannot_be_recorded_as_an_unmet_requirement(client):
    record_id = _create(client)

    response = client.post(
        f"/api/records/{record_id}/nl/reject", json={"sentence": "   "}
    )

    assert response.status_code == 422
    assert response.json()["failure"]["kind"] == "invalid_parameters"


# -- the value of the field: what is each family missing? ------------------


def test_unmet_requirements_are_summarised_across_families(client):
    bracket = _create(client, "bracket")
    housing = _create(client, "housing")

    _record(client, bracket, "这里要加个卡扣")
    _record(client, bracket, "这里要加个卡扣")
    _record(client, housing, "加个呼吸阀")

    summary = client.get("/api/unmet-requirements").json()

    assert summary["total"] == 3
    by_family = {entry["template_id"]: entry for entry in summary["by_family"]}
    assert by_family["bracket"]["count"] == 2
    assert by_family["housing"]["count"] == 1
    # Each family shows what it is missing, with the count — the evidence
    # ADR-0016 says template priorities should be set from.
    assert by_family["bracket"]["phrases"] == [{"text": "这里要加个卡扣", "count": 2}]
    assert by_family["housing"]["phrases"] == [{"text": "加个呼吸阀", "count": 1}]


def test_the_summary_can_be_exported_as_csv(client):
    bracket = _create(client, "bracket")
    _record(client, bracket, "这里要加个卡扣")

    response = client.get("/api/unmet-requirements?format=csv")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    lines = response.text.strip().splitlines()
    assert lines[0] == "template_id,rfq_id,recorded_at,text,reason,reason_code"
    assert len(lines) == 2
    assert "bracket" in lines[1]
    assert "这里要加个卡扣" in lines[1]


def test_the_summary_survives_a_record_it_cannot_read(client, data_dir):
    """One unreadable RFQ must not hide every other one (a summary is a report)."""
    bracket = _create(client, "bracket")
    _record(client, bracket, "这里要加个卡扣")
    broken = data_dir / "records" / "broken-0001"
    broken.mkdir()
    (broken / "intent.jsonl").write_text("{not json\n", encoding="utf-8")

    summary = client.get("/api/unmet-requirements").json()

    assert summary["total"] == 1


class _FixedMapper:
    """A stand-in for the model that answers exactly what the test says."""

    name = "fixed"

    def __init__(self, raw: object) -> None:
        self.raw = raw

    def propose(self, request: nlmap.MappingRequest) -> object:
        return self.raw
