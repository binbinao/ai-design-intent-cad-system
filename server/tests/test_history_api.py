"""The history surface: every change, where it came from, what it cost, and replay.

This is the ticket's user-visible claim, reached over HTTP: the customer asks
"why is this wall 2.5 mm", the user finds the line, sees whether it came from NL
or a direct edit, sees the mass on either side of it, and jumps the design back
to that moment.

Two properties are asserted as file invariants rather than as prose, because they
are what make the whole thing trustworthy:

* the record is only ever *appended* to — every operation's earlier bytes are a
  byte-prefix of the file afterwards;
* undo/redo are reverse changes in the log, not a rewrite and not a hidden stack.
"""

import json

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


@pytest.fixture
def record(client) -> dict:
    response = client.post("/api/records", json={"template_id": "bracket"})
    assert response.status_code == 201
    return response.json()


@pytest.fixture
def record_file(settings, record):
    return settings.data_dir / "records" / record["record_id"] / "intent.jsonl"


def history(client, record) -> list[dict]:
    response = client.get(f"/api/records/{record['record_id']}/history")
    assert response.status_code == 200
    return response.json()["entries"]


def edit(client, record, changes, **extra) -> dict:
    response = client.post(
        f"/api/records/{record['record_id']}/parameters",
        json={"changes": changes, **extra},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_history_lists_every_change_in_order_with_channel_and_mass_on_both_sides(
    client, record
):
    edit(client, record, {"length": "240 mm"})
    edit(client, record, {"wall_thickness": "2.0 mm"})

    entries = history(client, record)

    assert [entry["sequence"] for entry in entries] == [1, 2, 3]
    assert [entry["source_channel"] for entry in entries] == [
        "template_selected",
        "direct_edit",
        "direct_edit",
    ]
    # The panel must be able to say "direct edit" / "template default" without
    # inventing wording of its own.
    assert [entry["channel_label"] for entry in entries] == [
        "模板默认",
        "直接编辑",
        "直接编辑",
    ]

    # Every change reports the mass before and after it, so the panel can show
    # what the change cost.
    first_change = entries[1]
    assert first_change["mass_before_g"] == pytest.approx(entries[0]["mass_after_g"])
    assert first_change["mass_after_g"] == pytest.approx(103.66, abs=0.05)
    assert first_change["mass_after_g"] > first_change["mass_before_g"]

    # ... and the mass it reports agrees with what replaying that position yields.
    replay = client.get(f"/api/records/{record['record_id']}/replay/2").json()
    assert replay["bom"]["mass_g"] == pytest.approx(first_change["mass_after_g"], abs=0.01)


def test_a_change_that_came_from_natural_language_says_so(client, record):
    edit(client, record, {"length": "180 mm"}, source_channel="nl")

    entry = history(client, record)[-1]

    assert entry["source_channel"] == "nl"
    assert entry["channel_label"] == "NL"
    assert entry["changed"] == {"length": "180 mm"}


def test_an_unknown_source_channel_is_refused_instead_of_guessed(client, record):
    response = client.post(
        f"/api/records/{record['record_id']}/parameters",
        json={"changes": {"length": "180 mm"}, "source_channel": "telepathy"},
    )

    assert response.status_code == 422
    assert "telepathy" in response.json()["failure"]["message"]
    assert len(history(client, record)) == 1


def test_replaying_to_a_change_shows_that_state_and_the_latest_stays_reachable(
    client, record
):
    edit(client, record, {"length": "240 mm"})

    past = client.get(f"/api/records/{record['record_id']}/replay/1").json()

    assert past["revision"] == 1
    assert past["is_latest"] is False
    assert past["latest_revision"] == 2
    assert past["parameters"]["length"] == "120 mm"
    # The geometry reflects the replayed position, not the latest one.
    assert past["envelope_mm"] == pytest.approx([120.0, 60.0, 30.0], abs=0.01)
    assert client.get(past["glb_url"]).status_code == 200

    latest = client.get(f"/api/records/{record['record_id']}").json()
    assert latest["revision"] == 2
    assert latest["is_latest"] is True
    assert latest["parameters"]["length"] == "240 mm"
    assert latest["envelope_mm"] == pytest.approx([240.0, 60.0, 30.0], abs=0.01)


def test_replaying_past_the_end_is_refused_with_a_reason(client, record):
    response = client.get(f"/api/records/{record['record_id']}/replay/9")

    assert response.status_code == 404
    assert "9" in response.json()["failure"]["message"]


def test_undo_appends_a_reverse_change_and_leaves_the_earlier_lines_alone(
    client, record, record_file
):
    edit(client, record, {"length": "240 mm"})
    before = record_file.read_bytes()

    undone = client.post(f"/api/records/{record['record_id']}/undo").json()

    assert undone["revision"] == 3
    assert undone["parameters"]["length"] == "120 mm"
    assert undone["envelope_mm"] == pytest.approx([120.0, 60.0, 30.0], abs=0.01)
    assert undone["reverses_sequence"] == 2

    # History grows; it is never rewritten.
    assert record_file.read_bytes().startswith(before)
    entry = history(client, record)[-1]
    assert entry["source_channel"] == "undo"
    assert entry["channel_label"] == "撤销"
    assert entry["changed"] == {"length": "120 mm"}
    assert entry["reverts_sequence"] == 2

    # And the undo is itself a normal position in the log.
    replayed = client.get(f"/api/records/{record['record_id']}/replay/3").json()
    assert replayed["parameters"]["length"] == "120 mm"


def test_redo_reapplies_the_change_by_appending_again(client, record, record_file):
    edit(client, record, {"length": "240 mm"})
    client.post(f"/api/records/{record['record_id']}/undo")
    before = record_file.read_bytes()

    redone = client.post(f"/api/records/{record['record_id']}/redo").json()

    assert redone["revision"] == 4
    assert redone["parameters"]["length"] == "240 mm"
    assert redone["envelope_mm"] == pytest.approx([240.0, 60.0, 30.0], abs=0.01)

    assert record_file.read_bytes().startswith(before)
    entry = history(client, record)[-1]
    assert entry["source_channel"] == "redo"
    assert entry["channel_label"] == "重做"
    assert entry["changed"] == {"length": "240 mm"}


def test_undo_with_nothing_left_to_undo_says_so_instead_of_guessing(
    client, record
):
    response = client.post(f"/api/records/{record['record_id']}/undo")

    assert response.status_code == 409
    assert "没有可撤销" in response.json()["failure"]["message"]
    assert len(history(client, record)) == 1


def test_redo_with_nothing_undone_says_so(client, record):
    edit(client, record, {"length": "240 mm"})

    response = client.post(f"/api/records/{record['record_id']}/redo")

    assert response.status_code == 409
    assert "没有可重做" in response.json()["failure"]["message"]


def test_a_new_change_after_an_undo_discards_the_redo(client, record):
    edit(client, record, {"length": "240 mm"})
    client.post(f"/api/records/{record['record_id']}/undo")
    edit(client, record, {"wall_thickness": "2.0 mm"})

    response = client.post(f"/api/records/{record['record_id']}/redo")

    assert response.status_code == 409


def test_a_milestone_marker_is_visible_and_changes_no_parameter(client, record):
    edit(client, record, {"length": "240 mm"})
    before = client.get(f"/api/records/{record['record_id']}").json()

    marked = client.post(
        f"/api/records/{record['record_id']}/milestones",
        json={"label": "方案 A:加长版"},
    ).json()

    assert marked["revision"] == 3
    assert marked["parameters"] == before["parameters"]
    assert marked["envelope_mm"] == before["envelope_mm"]
    assert marked["milestone"] == {"label": "方案 A:加长版"}

    entry = history(client, record)[-1]
    assert entry["kind"] == "milestone"
    assert entry["milestone_label"] == "方案 A:加长版"
    assert entry["changed"] == {}
    # A marker is not a change, so it costs nothing: the mass either side is equal.
    assert entry["mass_before_g"] == pytest.approx(entry["mass_after_g"])

    # Replaying to the marker lands on the same design as the change before it.
    at_marker = client.get(f"/api/records/{record['record_id']}/replay/3").json()
    assert at_marker["parameters"] == before["parameters"]
    assert at_marker["envelope_mm"] == before["envelope_mm"]


def test_a_milestone_asked_for_without_a_name_is_refused(client, record):
    response = client.post(
        f"/api/records/{record['record_id']}/milestones", json={"label": "   "}
    )

    assert response.status_code == 422
    assert len(history(client, record)) == 1


def test_a_milestone_is_not_itself_undoable_it_is_only_a_marker(client, record):
    edit(client, record, {"length": "240 mm"})
    client.post(
        f"/api/records/{record['record_id']}/milestones", json={"label": "方案 A"}
    )

    undone = client.post(f"/api/records/{record['record_id']}/undo").json()

    # The undo reverses the *change*, not the marker: a marker has no state to
    # return to, so undoing it would be a no-op the user could not see.
    assert undone["reverses_sequence"] == 2
    assert undone["parameters"]["length"] == "120 mm"
    assert undone["revision"] == 4

    # And the marker is still in the history, exactly where it was written.
    entries = history(client, record)
    assert entries[2]["kind"] == "milestone"
    assert entries[2]["milestone_label"] == "方案 A"


def test_undo_and_redo_walk_back_and_forward_one_change_at_a_time(client, record):
    edit(client, record, {"length": "240 mm"})
    edit(client, record, {"wall_thickness": "2.0 mm"})

    first_undo = client.post(f"/api/records/{record['record_id']}/undo").json()
    assert first_undo["reverses_sequence"] == 3
    assert first_undo["parameters"]["wall_thickness"] == "2.5 mm"
    assert first_undo["parameters"]["length"] == "240 mm"

    second_undo = client.post(f"/api/records/{record['record_id']}/undo").json()
    assert second_undo["reverses_sequence"] == 2
    assert second_undo["parameters"]["length"] == "120 mm"

    # Nothing left: the template's defaults are not undoable.
    exhausted = client.post(f"/api/records/{record['record_id']}/undo")
    assert exhausted.status_code == 409

    # Redo unwinds the undos in the opposite order: the last thing undone is the
    # first thing redone.
    first_redo = client.post(f"/api/records/{record['record_id']}/redo").json()
    assert first_redo["reapplies_sequence"] == 2
    assert first_redo["parameters"]["length"] == "240 mm"

    second_redo = client.post(f"/api/records/{record['record_id']}/redo").json()
    assert second_redo["reapplies_sequence"] == 3
    # The value the change line recorded, which is the normalised form the
    # template accepted ("2 mm", not the "2.0 mm" the user typed).
    assert second_redo["parameters"]["wall_thickness"] == "2 mm"

    # History contains every step, in order, and nothing was rewritten.
    assert [entry["source_channel"] for entry in history(client, record)] == [
        "template_selected",
        "direct_edit",
        "direct_edit",
        "undo",
        "undo",
        "redo",
        "redo",
    ]
    assert history(client, record)[-1]["sequence"] == 7
    final = client.get(f"/api/records/{record['record_id']}").json()
    assert final["revision"] == 7
    assert final["parameters"]["length"] == "240 mm"
    assert final["parameters"]["wall_thickness"] == "2 mm"


def test_the_record_is_only_ever_appended_to_across_a_whole_session(
    client, record, record_file
):
    snapshots = [record_file.read_bytes()]

    edit(client, record, {"length": "240 mm"})
    snapshots.append(record_file.read_bytes())

    client.post(f"/api/records/{record['record_id']}/undo")
    snapshots.append(record_file.read_bytes())

    client.post(f"/api/records/{record['record_id']}/redo")
    snapshots.append(record_file.read_bytes())

    client.post(
        f"/api/records/{record['record_id']}/milestones", json={"label": "方案 B"}
    )
    snapshots.append(record_file.read_bytes())

    for earlier, later in zip(snapshots, snapshots[1:]):
        assert later.startswith(earlier), "历史文件被改写了,而不是追加"

    # Each line is complete JSON with the fields the record promises.
    lines = [json.loads(raw) for raw in record_file.read_text().splitlines()]
    assert len(lines) == 5
    for line in lines:
        assert line["recorded_at"].endswith("Z")
        assert line["engine_version"]
        assert line["template"]["version"]
        assert "quality" in line
