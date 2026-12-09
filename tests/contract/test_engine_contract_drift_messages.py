"""What the operator reads when the engine drifts.

Acceptance requires the failure text to name both sides of the comparison:
"locked version vs actual version" for the version guard, and "old schema vs
new schema" for a parameter declaration that moved. These tests drive real
engine-shaped catalogs (built the same way the regeneration script builds them),
because the real engine does not drift on cue.
"""

from __future__ import annotations

import difflib
import json

import pytest

from engine_contract.drift import (
    command_surface_drift,
    key_command_drift,
    render_command_surface_drift,
    render_key_command_drift,
)
from engine_contract.snapshot import EngineContractSnapshot, load_snapshot
from engine_contract.snapshot_writer import (
    KEY_COMMANDS,
    build_snapshot,
    render_snapshot,
    write_snapshot,
)

LOCKED = "0.56.0"

THICKNESS_PARAMS = "min?: a length (default 1 mm); max?: a length; clear?: true"
INSERT_PARAMS = "generator: an installed package's id; code?: the ordering code"


def _catalog(*, overrides: dict[str, str] | None = None, enabled: set[str] | None = None) -> dict:
    """A tiny engine catalog: command ID -> parameter declaration text."""
    params = {command_id: f"params of {command_id}" for command_id in KEY_COMMANDS}
    params["inspect.thickness"] = THICKNESS_PARAMS
    params["generator.insert"] = INSERT_PARAMS
    params.update(overrides or {})
    enabled = set(params) if enabled is None else enabled
    return {
        command_id: {
            "id": command_id,
            "enabled": command_id in enabled,
            "label": command_id,
            "panel": "",
            "disabled_reason": None if command_id in enabled else "planned",
            "params": text,
        }
        for command_id, text in params.items()
    }


@pytest.fixture(scope="module")
def pinned_raw() -> dict:
    return build_snapshot(locked_version=LOCKED, catalog=_catalog())


@pytest.fixture(scope="module")
def pinned(pinned_raw: dict, tmp_path_factory: pytest.TempPathFactory) -> EngineContractSnapshot:
    path = tmp_path_factory.mktemp("snapshot") / "engine-contract.json"
    write_snapshot(pinned_raw, path)
    return load_snapshot(path)


def test_unchanged_engine_reports_no_drift(pinned: EngineContractSnapshot) -> None:
    catalog = _catalog()

    assert not command_surface_drift(pinned, catalog)
    assert key_command_drift(pinned, catalog) == ()
    assert render_command_surface_drift(command_surface_drift(pinned, catalog)) is None
    assert render_key_command_drift((), locked_version=LOCKED) is None


def test_added_and_removed_commands_are_listed(pinned: EngineContractSnapshot) -> None:
    catalog = _catalog(overrides={"inspect.new_tool": "whatever", "solid.rib": "whatever"})
    del catalog["inspect.thickness"]

    message = render_command_surface_drift(command_surface_drift(pinned, catalog))

    assert message is not None
    assert f"locked version {LOCKED}" in message
    assert "removed: inspect.thickness" in message
    assert "added: inspect.new_tool, solid.rib" in message


def test_command_total_change_reports_both_numbers(pinned: EngineContractSnapshot) -> None:
    catalog = _catalog(overrides={"inspect.extra": "x"})
    snapshot_total = pinned.command_surface.total

    message = render_command_surface_drift(command_surface_drift(pinned, catalog))

    assert message is not None
    assert f"snapshot {snapshot_total} → engine {snapshot_total + 1}" in message
    assert "added: inspect.extra" in message


def test_newly_disabled_command_is_reported(pinned: EngineContractSnapshot) -> None:
    catalog = _catalog(enabled=set(_catalog()) - {"generator.check"})

    message = render_command_surface_drift(command_surface_drift(pinned, catalog))

    assert message is not None
    assert "newly disabled: generator.check" in message


def test_schema_drift_shows_old_and_new_schema(pinned: EngineContractSnapshot) -> None:
    catalog = _catalog(
        overrides={"inspect.thickness": "min?: a length (default 2 mm); clear?: true"}
    )

    message = render_key_command_drift(key_command_drift(pinned, catalog), locked_version=LOCKED)

    assert message is not None
    assert "inspect.thickness" in message
    assert "old schema" in message and "new schema" in message
    assert THICKNESS_PARAMS in message
    assert "default 2 mm" in message


def test_disabled_key_command_is_reported(pinned: EngineContractSnapshot) -> None:
    catalog = _catalog(enabled=set(_catalog()) - {"inspect.thickness"})

    message = render_key_command_drift(key_command_drift(pinned, catalog), locked_version=LOCKED)

    assert message is not None
    assert "inspect.thickness" in message
    assert "disabled" in message
    assert "planned" in message


def test_missing_key_command_is_reported(pinned: EngineContractSnapshot) -> None:
    catalog = _catalog()
    del catalog["generator.insert"]

    message = render_key_command_drift(key_command_drift(pinned, catalog), locked_version=LOCKED)

    assert message is not None
    assert "missing" in message
    assert "generator.insert" in message


def test_regeneration_is_deterministic_and_diffs_readably(pinned_raw: dict) -> None:
    again = json.loads(render_snapshot(pinned_raw))
    assert render_snapshot(again) == render_snapshot(pinned_raw)

    drifted = build_snapshot(
        locked_version=LOCKED, catalog=_catalog(overrides={"inspect.new_tool": "x"})
    )
    assert render_snapshot(json.loads(render_snapshot(drifted))) == render_snapshot(drifted)

    changed = [
        line
        for line in difflib.unified_diff(
            render_snapshot(pinned_raw).splitlines(),
            render_snapshot(drifted).splitlines(),
            lineterm="",
            n=0,
        )
        if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
    ]
    assert any("inspect.new_tool" in line for line in changed), changed
    # A one-command addition shows up as: the total, the enabled count, and the
    # ID itself — a diff a reviewer can read in a few seconds.
    assert len(changed) <= 5, f"a one-command change should stay a tiny diff, got {changed}"
