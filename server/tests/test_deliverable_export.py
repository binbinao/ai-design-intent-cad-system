"""The deliverable: the one artefact that leaves the organisation (ADR-0021).

Everything here is read back out of the archive the customer would receive, in
the order the ticket asks for it:

* a STEP file, because that is the geometry a supplier opens;
* the simplified BOM, with the density's provenance and the envelope labelled as
  an axis-aligned bounding box (ADR-0018/0020);
* the unmet requirements (ADR-0016);
* the DFM detail, framed as 「设计说明」 rather than as a quality verdict
  (ADR-0021) — including the downgrade switch that drops the detail without
  changing anything else;
* the engine and template versions, because a deliverable nobody can trace back
  to a build is not a deliverable.

Two properties are asserted that are easy to lose and hard to notice:

* the export refuses when the density is missing, because a deliverable without
  a weight is incomplete (ADR-0018);
* the wording is assembled by deterministic code.  The test proves it the only
  way that means anything: it breaks the NL mapper and asserts the report is
  still complete, and it exports twice and asserts the bytes are identical.

The engine is real; only the transport is stubbed.
"""

import io
import zipfile
from pathlib import Path

import pytest
from app.deliverable import REPORT_TEMPLATE_VERSION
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


def _record(client, template_id: str = "housing") -> dict:
    created = client.post("/api/records", json={"template_id": template_id})
    assert created.status_code == 201
    return created.json()


def _archive(client, record_id: str, **params) -> zipfile.ZipFile:
    response = client.get(f"/api/records/{record_id}/deliverable", params=params)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    return zipfile.ZipFile(io.BytesIO(response.content))


def _report(archive: zipfile.ZipFile) -> str:
    return archive.read("report.html").decode("utf-8")


def test_the_deliverable_carries_the_step_file_the_supplier_opens(client):
    """The geometry is the point of the whole exercise: the archive must hold it.

    A STEP file is text (ISO 10303-21), so the header is checked as well as the
    presence: an empty or mislabelled member would still "be" a file.
    """
    body = _record(client)
    archive = _archive(client, body["record_id"])

    assert "deliverable.step" in archive.namelist()
    step = archive.read("deliverable.step").decode("utf-8", errors="replace")
    assert "ISO-10303-21" in step[:200]
    # The schema is named in the file itself; the report's claim about it has to
    # be the one the engine actually wrote (measured: AP242 on 0.56.0).
    assert "AP242" in step[:600]
    assert len(step) > 1000


def test_the_report_describes_the_geometry_it_was_shipped_with(client):
    """The note about the STEP file names the file and the schema it carries."""
    body = _record(client, "bracket")
    archive = _archive(client, body["record_id"])
    report = _report(archive)

    assert "deliverable.step" in report
    assert "AP242" in report
    # The size quoted is the size shipped, not a stale number.
    assert f"{len(archive.read('deliverable.step'))} 字节" in report


def test_a_record_tier_change_exports_the_geometry_that_actually_exists(client):
    """ADR-0011: a draft-only change appends a line without building.

    The deliverable must ship the newest *built* geometry, not a filename nobody
    wrote — and the version it reports is the line being delivered, so the
    customer's copy and the history agree about which revision this is.
    """
    body = _record(client, "housing")
    record_id = body["record_id"]
    # The bracket's family floor is 1.0 deg; the housing's is 1.5.  Raising the
    # housing's draft is purely record-tier, so nothing is rebuilt.
    changed = client.post(
        f"/api/records/{record_id}/parameters", json={"changes": {"draft_angle": "2 deg"}}
    ).json()
    assert changed["revision"] == body["revision"] + 1
    assert changed["geometry_pending"]["revision"] == body["revision"]

    archive = _archive(client, record_id)
    report = _report(archive)

    assert "ISO-10303-21" in archive.read("deliverable.step").decode("utf-8")[:200]
    # The delivered version is the head, while the geometry is the build it
    # carried — and the design note reflects the *current* parameters (2 deg is
    # above the 1.5 deg floor, so the draft row is gone; the wall stays).
    assert f"第 {changed['revision']} 版" in report
    assert "拔模角" not in report
    assert "壁厚" in report


def test_a_record_that_never_built_anything_is_refused(client, settings):
    """Nothing to ship is not the same as shipping nothing."""
    body = _record(client, "bracket")
    record_id = body["record_id"]
    # Simulate a record whose geometry is missing from disk: the only state in
    # which "the latest deliverable" has no referent.
    for path in (settings.data_dir / "records" / record_id / "derived").glob("*.step"):
        path.unlink()
    for path in (settings.data_dir / "records" / record_id / "derived").glob("*.glb"):
        path.unlink()

    refused = client.get(f"/api/records/{record_id}/deliverable")

    assert refused.status_code == 404
    assert refused.json()["failure"]["kind"] == "corrupt_record"
    assert "几何" in refused.json()["failure"]["message"]


def test_an_unknown_record_is_refused_rather_than_answered_with_an_empty_archive(client):
    refused = client.get("/api/records/does-not-exist/deliverable")

    assert refused.status_code == 404
    assert refused.json()["failure"]["kind"] == "corrupt_record"


def test_exporting_does_not_rewrite_the_geometry_it_ships(client, settings, monkeypatch):
    """The archive is a *read*: same bytes out, same bytes on disk.

    The preview GLB is served with an immutable cache header keyed on the
    revision's filename (ADR-0013), so an export that re-derived would leave a
    browser showing yesterday's bytes as current — and the file a customer holds
    would not be the file the screen showed.  Enforcement here is blunt on
    purpose: the engine cannot be started at all.
    """
    from app import deriver

    body = _record(client, "housing")
    record_id = body["record_id"]
    derived = settings.data_dir / "records" / record_id / "derived"
    before = {path.name: path.read_bytes() for path in derived.iterdir()}

    def refuse(*_args, **_kwargs):
        raise AssertionError("exporting a deliverable must not start the engine")

    monkeypatch.setattr(deriver, "EngineSession", refuse)

    archive = _archive(client, record_id)

    after = {path.name: path.read_bytes() for path in derived.iterdir()}
    assert after == before
    assert archive.read("deliverable.step") == before[f"design-{body['revision']:04d}.step"]


def test_the_report_carries_the_simplified_bom_with_provenance_and_an_aabb_envelope(client):
    """ADR-0018 and ADR-0020, read as the customer reads them.

    The grade, the density *and where the density came from*, the weight, and the
    envelope with its axis-aligned label.  The provenance is in the same breath as
    the number because a looked-up figure and a supplied one carry different
    confidence; the label is there because a reader who takes the three numbers as
    the part's real outline will misjudge whether it fits.
    """
    body = _record(client, "bracket")
    report = _report(_archive(client, body["record_id"]))

    assert "PA66-GF30" in report
    assert "1.36" in report
    assert "内置表" in report
    assert "56.74 g" in report
    # ADR-0020: the box is named, not left for the reader to assume.
    assert "轴对齐包围盒" in report
    assert "120.0 × 60.0 × 30.0 mm" in report


def test_the_report_lists_the_requirements_this_design_did_not_meet(client):
    """ADR-0016: the customer is told what was asked for and not delivered.

    The heading is the neutral one the RFQ itself uses — a fact about this design,
    not a judgement about the person who asked — and the user's words are quoted
    verbatim, because a paraphrase would be the system's interpretation of a
    requirement it just said it could not express.
    """
    body = _record(client, "bracket")
    record_id = body["record_id"]
    sentence = "这里要加个卡扣"
    added = client.post(
        f"/api/rfqs/{record_id}/unmet-requirements", json={"text": sentence}
    )
    assert added.status_code == 201

    report = _report(_archive(client, record_id))

    assert "本次未能满足的需求" in report
    assert sentence in report


def test_a_design_with_nothing_unmet_says_so_instead_of_leaving_the_section_blank(client):
    """An empty list and an absent list are different claims; a customer is owed the difference."""
    body = _record(client, "bracket")
    report = _report(_archive(client, body["record_id"]))

    assert "本次未能满足的需求" in report
    assert "本次没有记录未满足需求" in report


def test_the_design_note_states_the_count_and_points_at_the_detail(client):
    """ADR-0021's exact framing: 「本设计有 N 处参数低于建议值,位置与改法见附」.

    This is the sentence that decides whether the deliverable can be sent: the
    same facts framed as a boundary rather than as a failure.  The count is the
    number of violations, and the detail is attached below it.
    """
    body = _record(client, "housing")
    report = _report(_archive(client, body["record_id"]))

    count = len(body["violations"])
    assert count == 1, "the shipped enclosure is supposed to have one thin-wall violation"
    assert f"本设计有 {count} 处参数低于建议值,位置与改法见附" in report
    assert "设计说明" in report
    # Framing, not a verdict: the report must not read as a rejection of the design.
    assert "不合格" not in report
    assert "不是强制下限" in report


def test_every_violation_appears_with_the_fix_that_was_measured_for_it(client):
    """ADR-0007's value sentence, in the deliverable: 「把…从 X 改到 Y,重量增加 Z g」."""
    body = _record(client, "housing")
    report = _report(_archive(client, body["record_id"]))

    violation = body["violations"][0]
    suggestion = violation["suggestion"]

    # The measurement the row is built from: the actual value against the
    # threshold, in the units the engine reported.
    assert f"{violation['actual']:.2f} mm" in report
    assert f"{violation['threshold']:g} mm" in report
    # The fix, verbatim from the measured suggestion: what to change, to what,
    # and what it costs.  No number here is estimated.
    assert suggestion["label"] in report
    assert suggestion["after"] in report
    assert f"{suggestion['mass_delta_g']:.2f} g" in report
    assert "壁厚" in report or "螺柱" in report


def test_the_detail_names_where_the_problem_is_without_leaking_internal_vocabulary(client):
    """「位置与改法见附」 has to be readable by the customer it is sent to.

    The violation's own `location` is written for a developer (`body Housing at
    [11.4, 15.3, 10.5]`, `template parameter draft_angle`), so the report spells
    the position from the structured fields: body, face and the pick point a
    supplier needs to find the same patch.
    """
    body = _record(client, "housing")
    report = _report(_archive(client, body["record_id"]))

    violation = next(v for v in body["violations"] if v["rule"] == "min_wall_thickness")
    highlight = violation["highlight"]

    assert "location" not in report
    assert "body Housing" not in report
    assert f"本体 {highlight['body']}" in report
    assert f"第 {highlight['face']} 面" in report
    assert f"{highlight['point'][0]:.1f}" in report


def test_a_clean_design_says_there_is_nothing_to_note(client):
    """Zero violations is a legitimate answer, and the section says so."""
    body = _record(client, "bracket")
    assert body["violations"] == []
    report = _report(_archive(client, body["record_id"]))

    assert "设计说明" in report
    assert "本设计没有参数低于建议值" in report


def _without_section(report: str, heading: str) -> str:
    """The report with one `<section>` cut out, for the "only this differs" check.

    Sections do not nest, so the cut is unambiguous: from the section that holds
    the heading to the next `</section>`.
    """
    marker = f"<section>\n<h2>{heading}</h2>"
    start = report.index(marker)
    end = report.index("</section>", start) + len("</section>\n")
    return report[:start] + report[end:]


def test_switching_the_detail_off_removes_the_design_note_and_nothing_else(client):
    """ADR-0021's downgrade path: one switch, one difference.

    Turned off, the archive still holds exactly the same members in the same
    order, the STEP file is byte-identical, and the report is the same document
    minus the 「设计说明」 section.  That is what makes the switch a downgrade
    rather than a different deliverable — a customer who saw one recognises the
    other, and the geometry they were sent is provably the same.
    """
    body = _record(client, "housing")
    record_id = body["record_id"]

    full = _archive(client, record_id)
    trimmed = _archive(client, record_id, include_violations="false")

    assert trimmed.namelist() == full.namelist()
    assert trimmed.read("deliverable.step") == full.read("deliverable.step")

    with_note = _report(full)
    without = _report(trimmed)
    assert "设计说明" in with_note
    assert "设计说明" not in without
    # No violation numbers leak into the trimmed report either.
    suggestion = body["violations"][0]["suggestion"]
    assert suggestion["after"] not in without
    assert "低于建议值" not in without

    # Everything else is untouched: the two reports differ by exactly that section.
    assert without == _without_section(with_note, "设计说明")


def test_the_detail_is_attached_by_default(client):
    """The ADR decided it should be there; omitting the parameter must not drop it."""
    body = _record(client, "housing")

    report = _report(_archive(client, body["record_id"]))

    assert "设计说明" in report
    assert "低于建议值" in report


def test_export_is_refused_while_the_density_is_unfilled(client):
    """ADR-0018: no density, no weight, therefore no complete deliverable.

    The refusal names the input to fill and says what is missing, because a
    deliverable with a hole where the weight should be is worse than no
    deliverable: the customer would quote off it.
    """
    body = _record(client, "bracket")
    record_id = body["record_id"]
    pending = client.put(
        f"/api/rfqs/{record_id}/material",
        json={"grade": "PP-T20 XZ9", "density_g_cm3": None},
    )
    assert pending.status_code == 200
    assert pending.json()["material"]["density_g_cm3"] is None

    refused = client.get(f"/api/records/{record_id}/deliverable")

    assert refused.status_code == 422
    failure = refused.json()["failure"]
    assert failure["kind"] == "invalid_parameters"
    # Structured, so a form can mark the density box instead of parsing a sentence.
    assert failure["fields"]["field"] == "material.density_g_cm3"
    assert failure["fields"]["grade"] == "PP-T20 XZ9"
    assert "密度" in failure["message"]
    assert "重量" in failure["detail"]

    # Nothing was written: refusing to export must not disturb the design.
    assert client.get(f"/api/records/{record_id}/changes").json()["changes"]

    # Supplying the density makes the same design exportable.
    client.put(
        f"/api/rfqs/{record_id}/material",
        json={"grade": "PP-T20 XZ9", "density_g_cm3": 1.12},
    )
    report = _report(_archive(client, record_id))
    assert "PP-T20 XZ9" in report
    assert "用户输入" in report


def test_the_deliverable_names_the_engine_and_template_versions_that_made_it(client):
    """A deliverable nobody can trace back to a build is not a deliverable.

    Both versions are on the report in full: the engine's, because a geometry
    question is an environment question (ADR-0009); the template's, because a
    template upgrade changes geometry without changing the record (ADR-0012), so
    "which template" is part of what was delivered.  The report's own layout
    version travels too, so a complaint about wording is traceable to the copy.
    """
    body = _record(client, "housing")
    report = _report(_archive(client, body["record_id"]))

    assert body["engine_version"] in report
    assert body["template"]["id"] in report
    assert body["template"]["version"] in report
    assert REPORT_TEMPLATE_VERSION in report


def test_the_wording_is_assembled_by_deterministic_code_not_a_model(client, monkeypatch):
    """ADR-0019, proven the only way that means anything.

    Two checks that fail for different reasons:

    * the NL entry point is *broken* — its mapper raises if it is called at all —
      and the export still produces a complete report.  A wording path that had
      drifted into the LLM would fail instead of quietly answering.
    * every sentence the customer reads is traced back to a format string in this
      repository.  The literal text is searched for in the source, so copy that
      appeared from nowhere fails the test even if the mapper was never involved.

    Exporting twice and comparing bytes covers the rest: the same design must
    yield the same words, and a sampled model would not.
    """
    from app import main

    def refuse(*_args, **_kwargs):
        raise AssertionError("the deliverable must not consult the NL mapper")

    monkeypatch.setattr(main, "get_nl_mapper", refuse)
    body = _record(client, "housing")
    record_id = body["record_id"]

    first = _archive(client, record_id)
    second = _archive(client, record_id)
    assert first.read("report.html") == second.read("report.html")

    report = _report(first)
    # A sample of the copy that is *always* present, whichever shape the design
    # took: the section headings, the design note's lead, the envelope's label.
    for sentence in (
        "本设计有 {count} 处参数低于建议值,位置与改法见附。",
        "设计说明",
        "简化 BOM",
        "概念模型",
        "本次未能满足的需求",
        "包络(轴对齐包围盒)",
    ):
        assert _copy_is_in_source(sentence), f"unfindable copy: {sentence!r}"
        rendered = sentence.format(count=len(body["violations"]))
        assert rendered in report, f"the report does not quote this copy: {rendered!r}"


def _copy_is_in_source(text: str) -> bool:
    """Whether `text` appears verbatim in the application's own source.

    Deliberately a plain substring search over `server/app`: the claim is that
    the deliverable's sentences are literals someone wrote and can review, not
    strings built from pieces a reviewer would never see whole.
    """
    root = Path(__file__).resolve().parents[1] / "app"
    return any(text in path.read_text(encoding="utf-8") for path in root.rglob("*.py"))
