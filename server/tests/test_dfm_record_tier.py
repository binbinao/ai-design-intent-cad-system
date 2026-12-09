"""Seam A: the record-tier DFM check, answered without any geometry (ADR-0011).

The ticket has one claim that no other suite can make: **a parameter change that
only touches the record tier must not start the engine at all.**  "The violation
appears instantly" is not proof — a fast machine can rebuild in a second.  So the
engine is replaced by an object that raises the moment it is constructed, and
every assertion below is made with that trap armed.  A passing response is then
proof that the answer exists without a rebuild.

Three consequences of ADR-0011 are pinned here and nowhere else:

* the verdict is a *parameter* fact.  A draft of 0.8 deg is reported while the
  model on screen was built at 1.5 deg — the model cannot be the source of the
  number, because the model still has the old angle;
* the record still grows by one line (ADR-0023) and that line says out loud that
  its quality numbers were carried forward rather than measured;
* the geometry-tier verdict the wall check produced at the last build is still
  true of the geometry on screen, so it must still be reported.  Dropping it
  would read as "the thin wall got fixed", which it did not.

The measured cost of not rebuilding, on the two shipped families (real engine,
0.56.0, default designs): draft 0.5 → 4 deg moves volume by −214.01 mm³
(−0.464 %) on the enclosure and −139.13 mm³ (−0.333 %) on the bracket, i.e.
0.29 g and 0.19 g of PA66-GF30.  That is the drift this ticket accepts and
labels, instead of paying a rebuild to remove.
"""

import time
from contextlib import contextmanager

import pytest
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


@contextmanager
def engine_forbidden(monkeypatch):
    """Make constructing an engine session a test failure, and count attempts.

    `derive_parameters` is the only place a session is opened, so this trap
    covers the whole derivation path — including the dry-run fix search, which
    borrows the session the derivation already holds.

    Disarmed on exit: a test may want to prove a change *does* build after proving
    an earlier one did not, and a trap left armed would turn that second half into
    a false failure.
    """
    from app import deriver

    attempts: list[str] = []
    original = deriver.EngineSession

    class _EngineSessionMustNotBeNeeded:
        def __init__(self, *args, **kwargs):
            attempts.append(repr(args[:1]))
            raise AssertionError("记录层变更不应启动引擎:这次回答不需要几何(ADR-0011)")

    monkeypatch.setattr(deriver, "EngineSession", _EngineSessionMustNotBeNeeded)
    try:
        yield attempts
    finally:
        monkeypatch.setattr(deriver, "EngineSession", original)


def opened(client: TestClient, family: str = "housing") -> dict:
    """Create a record the ordinary way: this one *does* build geometry."""
    created = client.post("/api/records", json={"template_id": family})
    assert created.status_code == 201, created.text
    return created.json()


def change(client: TestClient, record: dict, **changes: str) -> dict:
    response = client.post(
        f"/api/records/{record['record_id']}/parameters",
        json={"changes": changes, "source_channel": "direct_edit"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def draft_violations(body: dict) -> list[dict]:
    return [item for item in body["violations"] if item["rule"] == "min_draft"]


# -- the answer exists without building anything ----------------------------


def test_a_low_draft_produces_the_violation_without_the_engine_running(client, monkeypatch):
    record = opened(client)

    with engine_forbidden(monkeypatch) as attempts:
        started = time.perf_counter()
        body = change(client, record, draft_angle="0.8 deg")
        elapsed = time.perf_counter() - started

    assert attempts == [], "engine construction attempts"
    # The whole round trip, engine or no engine, has to be a UI-visible instant.
    assert elapsed < 1.0, f"记录层变更用了 {elapsed:.2f}s,不像是不重建的路径"

    violations = draft_violations(body)
    assert len(violations) == 1
    violation = violations[0]

    # Actual, threshold and the suggested value — the three numbers the row shows.
    assert violation["actual"] == pytest.approx(0.8)
    assert violation["threshold"] == pytest.approx(1.5)
    assert violation["unit"] == "deg"
    suggestion = violation["suggestion"]
    assert suggestion is not None
    assert suggestion["after"] == "1.5 deg"
    assert suggestion["changes"] == {"draft_angle": "1.5 deg"}


def test_no_new_model_is_written_so_the_preview_is_the_geometries_it_already_had(
    client, monkeypatch
):
    record = opened(client)
    before = client.get(record["glb_url"])
    assert before.status_code == 200

    with engine_forbidden(monkeypatch):
        body = change(client, record, draft_angle="0.8 deg")

    # Same revision of geometry, not a new one: the URL still names the build
    # that exists, and its bytes did not move.
    assert body["glb_url"] == record["glb_url"]
    assert client.get(body["glb_url"]).content == before.content
    assert body["revision"] == record["revision"] + 1


# -- the record still grows, and says what it did not measure ---------------


def test_the_change_is_still_appended_and_the_line_admits_it_was_not_measured(
    client, monkeypatch
):
    record = opened(client)

    with engine_forbidden(monkeypatch):
        change(client, record, draft_angle="0.8 deg")

    log = client.get(f"/api/records/{record['record_id']}/changes").json()["changes"]
    assert len(log) == 2, "ADR-0023: the change is a line, rebuild or no rebuild"
    line = log[-1]
    assert line["changed"] == {"draft_angle": "0.8 deg"}
    assert line["source_channel"] == "direct_edit"

    # The numbers are the previous build's, and the line says so rather than
    # presenting a carried figure as a measurement of this state.
    quality = line["quality"]
    assert quality["measured_at"] == record["revision"]
    assert "记录层" in quality["stale_because"]
    assert quality["volume_mm3"] == pytest.approx(record["volume_mm3"], abs=0.01)
    assert quality["mass_g"] == pytest.approx(record["bom"]["mass_g"], abs=0.01)


def test_the_payload_names_the_geometry_the_numbers_belong_to(client, monkeypatch):
    record = opened(client)

    with engine_forbidden(monkeypatch):
        body = change(client, record, draft_angle="0.8 deg")

    pending = body["geometry_pending"]
    assert pending is not None
    assert pending["revision"] == record["revision"]
    # The user has to be able to read *why* the model did not move.
    assert "draft_angle" in pending["note"]
    assert str(record["revision"]) in pending["note"]

    # And a design with nothing pending says so, so the UI can rely on the key.
    assert record["geometry_pending"] is None


# -- compliant values produce nothing ---------------------------------------


def test_a_compliant_draft_produces_no_violation(client, monkeypatch):
    record = opened(client)

    with engine_forbidden(monkeypatch):
        body = change(client, record, draft_angle="2 deg")

    assert draft_violations(body) == []
    assert body["parameters"]["draft_angle"] == "2 deg"


def test_the_threshold_itself_is_compliant(client, monkeypatch):
    """`>=`, not `>`: the template's own default sits exactly on the floor."""
    record = opened(client)
    assert draft_violations(record) == []

    with engine_forbidden(monkeypatch):
        body = change(client, record, draft_angle="1.5 deg")

    assert draft_violations(body) == []


def test_the_previous_geometry_tier_verdict_is_still_reported(client, monkeypatch):
    """A draft edit cannot fix a thin wall, so the thin wall must not vanish."""
    record = opened(client)
    walls = [item for item in record["violations"] if item["rule"] == "min_wall_thickness"]
    assert walls, "the enclosure's boss wall is the design this test is about"

    with engine_forbidden(monkeypatch):
        body = change(client, record, draft_angle="0.8 deg")

    carried = [item for item in body["violations"] if item["rule"] == "min_wall_thickness"]
    assert carried == walls
    assert body["volume_mm3"] == pytest.approx(record["volume_mm3"], abs=0.01)
    assert body["envelope_mm"] == pytest.approx(record["envelope_mm"], abs=0.01)


# -- the verdict is a parameter fact, not a geometric one -------------------


def test_the_verdict_follows_the_parameter_while_the_model_keeps_its_old_angle(
    client, monkeypatch
):
    """The proof that the check reads the record and not the built body.

    The model on screen was built at 1.5 deg and never changes across these two
    edits.  If the check looked at geometry, both edits would report the same
    thing; because it reads the parameter, the same untouched body is judged
    compliant at 3 deg and violating at 0.8 deg.
    """
    record = opened(client)

    with engine_forbidden(monkeypatch):
        low = change(client, record, draft_angle="0.8 deg")
        high = change(client, low, draft_angle="3 deg")

    assert low["glb_url"] == high["glb_url"] == record["glb_url"]
    assert low["volume_mm3"] == pytest.approx(high["volume_mm3"], abs=1e-9)

    assert draft_violations(low) and not draft_violations(high)


@pytest.mark.parametrize(
    ("family", "value", "threshold", "violated"),
    [
        ("bracket", "1.2 deg", 1.0, False),
        ("housing", "1.2 deg", 1.5, True),
        ("bracket", "0.8 deg", 1.0, True),
        ("housing", "1.6 deg", 1.5, False),
    ],
)
def test_each_family_is_judged_against_its_own_threshold(
    client, monkeypatch, family, value, threshold, violated
):
    record = opened(client, family)

    with engine_forbidden(monkeypatch):
        body = change(client, record, draft_angle=value)

    found = draft_violations(body)
    if not violated:
        assert found == []
        return
    assert len(found) == 1
    assert found[0]["threshold"] == pytest.approx(threshold)


# -- reads of a line that was never measured do not build either -----------


def test_reading_the_record_back_serves_the_carried_answer(client, monkeypatch):
    record = opened(client)
    with engine_forbidden(monkeypatch):
        changed = change(client, record, draft_angle="0.8 deg")

        read = client.get(f"/api/records/{record['record_id']}")
        assert read.status_code == 200
        body = read.json()
        assert body["revision"] == changed["revision"]
        assert draft_violations(body)
        assert body["geometry_pending"]["revision"] == record["revision"]


def test_replaying_a_record_tier_line_serves_its_own_numbers(client, monkeypatch):
    record = opened(client)
    with engine_forbidden(monkeypatch):
        change(client, record, draft_angle="0.8 deg")

        replayed = client.get(f"/api/records/{record['record_id']}/replay/2")
        assert replayed.status_code == 200
        body = replayed.json()
        assert body["parameters"]["draft_angle"] == "0.8 deg"
        assert draft_violations(body)


def test_the_production_exports_still_resolve_to_real_files(client, monkeypatch):
    """The STEP of a stale head is the last built one, not a file that never was."""
    record = opened(client)
    with engine_forbidden(monkeypatch):
        change(client, record, draft_angle="0.8 deg")

        step = client.get(f"/api/records/{record['record_id']}/export/step")
        assert step.status_code == 200
        assert b"ISO-10303-21" in step.content[:200]

        rfq = client.get(f"/api/rfqs/{record['record_id']}")
        assert rfq.status_code == 200
        pointing = rfq.json()["design"]
        assert client.get(pointing["glb_url"]).status_code == 200


# -- the suggestion a record-tier violation carries ------------------------


def test_the_draft_fix_names_the_threshold_and_admits_the_weight_is_unmeasured(
    client, monkeypatch
):
    """A fix that would need a build to cost must not imply it was costed."""
    record = opened(client)

    with engine_forbidden(monkeypatch):
        body = change(client, record, draft_angle="0.8 deg")

    suggestion = draft_violations(body)[0]["suggestion"]
    assert suggestion["changes"] == {"draft_angle": "1.5 deg"}
    assert suggestion["after"] == "1.5 deg"
    # What the part weighs now is a carried fact and is still quotable.
    assert suggestion["mass_before_g"] == pytest.approx(record["bom"]["mass_g"], abs=0.01)
    # What it would weigh afterwards is unknown until the rebuild, and says so.
    assert suggestion["mass_after_g"] is None
    assert suggestion["mass_delta_g"] is None
    assert "重建" in suggestion["message"]

    # Adopting it is an ordinary change, which also needs no rebuild: the fix is
    # a draft value, judged the same way the violation was.
    adopted = client.post(
        f"/api/records/{record['record_id']}/dfm-fixes/adopt",
        json={"changes": suggestion["changes"], "violation_id": suggestion["violation_id"]},
    )
    assert adopted.status_code == 200
    fixed = adopted.json()
    assert fixed["parameters"]["draft_angle"] == "1.5 deg"
    assert [item for item in fixed["violations"] if item["rule"] == "min_draft"] == []

    # And the next change that needs geometry does rebuild, so the debt clears.
    settled = change(client, fixed, wall_thickness="3 mm")
    assert settled["geometry_pending"] is None
    assert settled["glb_url"] != record["glb_url"]


# -- a geometry-affecting change still rebuilds, and clears the debt --------


def test_a_geometry_change_after_a_record_tier_one_rebuilds_and_catches_up(client):
    record = opened(client)
    changed = change(client, record, draft_angle="0.8 deg")
    assert changed["geometry_pending"] is not None

    rebuilt = change(client, changed, wall_thickness="3 mm")

    assert rebuilt["geometry_pending"] is None
    assert rebuilt["glb_url"] != record["glb_url"]
    # The rebuild used the draft the record now holds, so the carried-forward
    # numbers are replaced by measured ones.
    log = client.get(f"/api/records/{record['record_id']}/changes").json()["changes"]
    assert "measured_at" not in log[-1]["quality"]
    assert rebuilt["volume_mm3"] != pytest.approx(record["volume_mm3"], abs=1e-6)
