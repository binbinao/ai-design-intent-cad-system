"""Which build belongs to which line — stated, not guessed from filenames.

The four P0s from the review share one root cause: 「哪一版的几何属于哪一行」 was
inferred by scanning `derived/` for the newest `.glb`, rather than from the facts
the line itself carries.  Three of them are pinned here:

* **P0-1** replaying to position N must serve a build at or before N.  The
  earlier version passed *every* line to the settlement step, so replaying a
  record-tier change at position 2 returned the geometry built at position 3 —
  parameters, volume and model all describing different designs;
* **P0-4** a build that fails mid-export must leave nothing behind.  The GLB used
  to be written before the STEP, so a failed STEP left an orphan `.glb` that the
  next settlement could adopt;
* **P1-1** reading an already-built head must not rebuild it (it used to, on every
  page load).

P1-3 is here too: a deliverable whose STEP is missing on disk is a corrupt
record, not a 500.

The engine is real.  Where a *failure* has to be produced (P0-4) the fault is
injected at one seam — the STEP export call — while every other engine call runs
for real.
"""

import pytest
from app import intent, record_tier
from app.errors import DerivationFailure, ErrorKind
from app.rfq import Material
from app.settings import Settings
from app.template import load_template
from fastapi.testclient import TestClient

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
def client(settings, monkeypatch):
    from app import main

    monkeypatch.setattr(main, "get_settings", lambda: settings)
    return TestClient(main.create_app())


def opened(client: TestClient, family: str = "housing") -> dict:
    created = client.post("/api/records", json={"template_id": family})
    assert created.status_code == 201, created.text
    return created.json()


def derived_files(settings: Settings, record_id: str) -> list[str]:
    directory = settings.data_dir / "records" / record_id / "derived"
    return sorted(path.name for path in directory.iterdir() if path.is_file())


def change(client: TestClient, record: dict, **changes: str) -> dict:
    response = client.post(
        f"/api/records/{record['record_id']}/parameters",
        json={"changes": changes, "source_channel": "direct_edit"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def log(client: TestClient, record: dict) -> list[dict]:
    return client.get(f"/api/records/{record['record_id']}/changes").json()["changes"]


# -- P0-1: replay is bounded by its own position ---------------------------


def test_replaying_a_record_tier_line_serves_a_build_at_or_before_it(client):
    """Position 2 is a draft-only change; position 3 rebuilt the body.

    The replay of 2 must not show the model built at 3.  Its parameters say
    2 deg, its volume is the number line 2 recorded, and its GLB has to be the
    newest build *at or before* position 2 — which is `design-0001`.
    """
    record = opened(client)
    carried = change(client, record, draft_angle="2 deg")
    assert carried["geometry_pending"]["revision"] == record["revision"]
    rebuilt = change(client, carried, wall_thickness="3 mm")
    assert rebuilt["glb_url"].endswith("design-0003.glb")

    lines = log(client, record)
    assert [line["sequence"] for line in lines] == [1, 2, 3]

    body = client.get(f"/api/records/{record['record_id']}/replay/2").json()

    assert body["parameters"]["draft_angle"] == "2 deg"
    # The model belongs to a build that existed at position 2, not later.
    assert body["glb_url"].endswith("design-0001.glb"), body["glb_url"]
    # ... and the volume is the one line 2 recorded, not a later measurement.
    assert body["volume_mm3"] == pytest.approx(
        lines[1]["quality"]["volume_mm3"], abs=0.01
    )
    assert body["volume_mm3"] == pytest.approx(record["volume_mm3"], abs=0.01)
    assert body["volume_mm3"] != pytest.approx(rebuilt["volume_mm3"], abs=0.01)
    assert client.get(body["glb_url"]).status_code == 200


def test_the_newest_position_still_serves_its_own_fresh_build(client):
    record = opened(client)
    change(client, record, draft_angle="2 deg")
    rebuilt = change(client, record, wall_thickness="3 mm")

    body = client.get(f"/api/records/{record['record_id']}/replay/3").json()

    assert body["glb_url"].endswith("design-0003.glb")
    assert body["volume_mm3"] == pytest.approx(rebuilt["volume_mm3"], abs=0.01)


def test_a_line_may_not_borrow_geometry_built_after_it(bracket_template, tmp_path):
    """The guard behind P0-1, stated where it can be checked directly.

    Handed an owner that comes *later* than the line it is settling, the record
    tier refuses instead of borrowing geometry the line could not have seen.
    """
    template = load_template(bracket_template)

    def line(sequence: int) -> intent.ChangeEntry:
        return intent.ChangeEntry(
            sequence=sequence,
            at="2026-01-01T00:00:00Z",
            source=intent.SOURCE_DIRECT_EDIT,
            template_id=template.template_id,
            template_version=template.version,
            engine_version="0.56.0",
            parameters={name: f"{spec.default} {spec.unit}".strip()
                        for name, spec in template.parameters.items()},
            changed={"draft_angle": "2 deg"},
            quality={
                "volume_mm3": 41717.63,
                "mass_g": 56.74,
                "envelope_mm": [120.0, 60.0, 30.0],
            },
            kind=intent.KIND_CHANGE,
        )

    with pytest.raises(DerivationFailure) as caught:
        record_tier.carried(
            entry=line(2),
            template=template,
            owner=line(3),
            material=PA66,
            out_dir=tmp_path,
        )

    assert caught.value.kind is ErrorKind.CORRUPT_RECORD
    assert "3" in caught.value.message and "2" in caught.value.message


# -- P0-4: a failed build leaves no orphan geometry ------------------------


class _StepExportFails:
    """Fault injection at exactly one seam: the STEP export call.

    The engine is real and every other call — insert, the link parameters,
    `measure`, `inspect.thickness`, the fix probes, the GLB export — runs against
    the pinned binary.  Only the call that produces the production file fails,
    which is what a full disk or a locked file produces in the field.  The seam is
    replaced at `deriver._export`, not at the engine, so the real process, the
    real GLB and the real staging directory are all still exercised.
    """

    def __init__(self, original):
        self._original = original
        self.calls: list[str] = []

    def __call__(self, engine, path, fmt):
        self.calls.append(fmt)
        if fmt == "step":
            raise DerivationFailure(
                kind=ErrorKind.EXPORT_FAILED,
                message="导出 STEP 失败:注入的磁盘错误",
                detail="test-only fault injection",
            )
        return self._original(engine, path, fmt)


def test_a_failed_step_export_leaves_nothing_for_the_next_change_to_adopt(
    client, settings, monkeypatch
):
    from app import deriver

    record = opened(client)
    record_id = record["record_id"]
    before = derived_files(settings, record_id)
    assert before == ["design-0001.glb", "design-0001.step"]

    fault = _StepExportFails(deriver._export)
    with monkeypatch.context() as injected:
        injected.setattr(deriver, "_export", fault)
        failed = client.post(
            f"/api/records/{record_id}/parameters",
            json={"changes": {"cavity_length": "140 mm"}},
        )
    assert failed.status_code == 500, failed.text
    assert failed.json()["failure"]["kind"] == "export_failed"
    assert fault.calls == ["glb", "step"], "GLB 已经导出过,失败必须让整次构建作废"

    # The half-built revision left nothing behind: no GLB without its STEP, and
    # no staging directory either.
    assert derived_files(settings, record_id) == before, (
        "失败的构建在 derived/ 留下了孤儿几何"
    )
    assert not (settings.data_dir / "records" / record_id / "derived" / "design-0002.glb").exists()
    assert not list(
        path for path in (settings.data_dir / "records" / record_id / "derived").iterdir()
        if path.is_dir()
    ), "失败的构建留下了暂存目录"

    # The next change is judged against the builds that actually exist, so the
    # record-tier edit is carried from design-0001 instead of adopting a ghost.
    carried = change(client, record, draft_angle="2 deg")
    assert carried["revision"] == 2
    assert carried["geometry_pending"]["revision"] == 1
    assert carried["glb_url"].endswith("design-0001.glb")
    assert carried["volume_mm3"] == pytest.approx(record["volume_mm3"], abs=0.01)


def test_a_build_is_only_a_build_when_both_files_are_on_disk(client, settings):
    """The other half of P0-4: a GLB alone is not geometry.

    Deleting the STEP of an otherwise complete revision must make the record stop
    treating it as the newest build — which is what the deliverable asserts below
    (P1-3), and what keeps `export/step` from naming a file nobody wrote.
    """
    record = opened(client)
    derived = settings.data_dir / "records" / record["record_id"] / "derived"
    for path in derived.glob("design-0001.step"):
        path.unlink()

    step = client.get(f"/api/records/{record['record_id']}/export/step")

    assert step.status_code == 404
    assert step.json()["failure"]["kind"] == "corrupt_record"


# -- P1-1: reading a settled head does not rebuild it ----------------------


def test_reading_the_head_serves_the_build_that_is_already_on_disk(
    client, settings, monkeypatch
):
    """A page load must not re-run the engine, nor rewrite the revision's files.

    The GLB is served with an immutable cache header keyed on its filename
    (ADR-0013), so a read that re-derived would leave the browser showing the
    previous bytes as current — and it would make the whole app need the engine
    just to open a design.
    """
    from app import deriver

    record = opened(client)
    derived = settings.data_dir / "records" / record["record_id"] / "derived"
    before = {path.name: path.read_bytes() for path in derived.iterdir() if path.is_file()}

    def refuse(*_args, **_kwargs):
        raise AssertionError("读取已建成的 head 不应启动引擎(P1-1)")

    monkeypatch.setattr(deriver, "EngineSession", refuse)

    read = client.get(f"/api/records/{record['record_id']}")
    assert read.status_code == 200
    body = read.json()
    assert body["revision"] == record["revision"]
    assert body["volume_mm3"] == pytest.approx(record["volume_mm3"], abs=0.01)
    assert body["bom"]["mass_g"] == pytest.approx(record["bom"]["mass_g"], abs=0.01)
    assert [item["rule"] for item in body["violations"]] == [
        item["rule"] for item in record["violations"]
    ]

    after = {path.name: path.read_bytes() for path in derived.iterdir() if path.is_file()}
    assert after == before


# -- P1-3: a missing STEP is a corrupt record, not a crash -----------------


def test_a_milestone_marker_mints_no_geometry_of_its_own(client, settings):
    """A marker changes nothing, so it has nothing to build.

    Building a marker writes `design-{marker}.glb` for a revision the design never
    moved through — the same phantom-build failure as P0-2, reached through the
    history panel.  It also costs an engine run to reproduce the geometry that is
    already on disk.
    """
    record = opened(client)
    record_id = record["record_id"]
    change(client, record, draft_angle="2 deg")
    before = derived_files(settings, record_id)

    marked = client.post(
        f"/api/records/{record_id}/milestones", json={"label": "方案 A"}
    )
    assert marked.status_code == 200, marked.text
    body = marked.json()

    assert body["revision"] == 3
    assert derived_files(settings, record_id) == before
    # The marker's design is the build that exists, and nothing is "pending":
    # the parameters did not move, so the numbers are not stale.
    assert body["glb_url"].endswith("design-0001.glb")
    assert body["geometry_pending"] is None
    assert body["volume_mm3"] == pytest.approx(record["volume_mm3"], abs=0.01)


def test_replaying_a_milestone_serves_the_build_it_marks(client):
    record = opened(client)
    client.post(
        f"/api/records/{record['record_id']}/parameters",
        json={"changes": {"draft_angle": "2 deg"}},
    )
    client.post(f"/api/records/{record['record_id']}/milestones", json={"label": "方案 A"})

    body = client.get(f"/api/records/{record['record_id']}/replay/3").json()

    assert body["glb_url"].endswith("design-0001.glb")
    assert body["volume_mm3"] == pytest.approx(record["volume_mm3"], abs=0.01)
    assert body["geometry_pending"] is None


def test_the_deliverable_refuses_when_the_step_it_would_ship_is_gone(client, settings):
    """`zipfile` used to raise `FileNotFoundError` through the HTTP layer (P1-3)."""
    record = opened(client)
    derived = settings.data_dir / "records" / record["record_id"] / "derived"
    for path in derived.glob("*.step"):
        path.unlink()

    response = client.get(f"/api/records/{record['record_id']}/deliverable")

    assert response.status_code == 404
    failure = response.json()["failure"]
    assert failure["kind"] == "corrupt_record"
    assert "STEP" in failure["message"] or "几何" in failure["message"]


# -- the direct log-level guard, without the API in the way ----------------


def test_a_carried_line_records_the_build_its_numbers_came_from(
    client,
):
    """The ownership record is in the line, so a reader need not guess.

    `measured_at` is what `_newest_built_entry` reads: a line without it measured
    its own geometry, a line with it names the build it borrowed.  That is the
    explicit ownership the review asked for, in place of scanning filenames.
    """
    record = opened(client)
    carried = change(client, record, draft_angle="2 deg")

    lines = log(client, record)
    assert "measured_at" not in lines[0]["quality"]
    assert lines[1]["quality"]["measured_at"] == 1
    assert carried["geometry_pending"]["revision"] == 1
