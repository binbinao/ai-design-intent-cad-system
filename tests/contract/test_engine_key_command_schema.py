"""The parameter schema of the commands the deriver depends on is part of our contract.

The engine's ``commands`` listing returns each command's parameters as *prose*
parameter declarations, not JSON Schema, so the snapshot stores that text verbatim
and the failure message shows the pinned text next to the engine's text.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from engine_contract.drift import key_command_drift, render_key_command_drift
from engine_contract.snapshot import load_snapshot
from engine_contract.surface import fetch_command_catalog

# Recorded by hand from the issue's acceptance criteria and the derivation path
# the spec depends on. Deliberately *not* imported from `KEY_COMMANDS`, so that
# dropping a command from the pinned set fails here instead of quietly shrinking
# what the snapshot covers.
REQUIRED_COMMANDS = (
    "generator.insert",  # deterministic derivation entry point
    "generator.check",  # template validation
    "generator.parse",  # ordering code -> parameter field values
    "inspect.thickness",  # geometry-tier wall-thickness DFM check
    "inspect.measure",  # volume, mass, bbox, envelope
    "inspect.parameter_variants",  # <=12 numeric variant comparison
    "inspect.draft",  # pinned although it only reports view shading, not per-face values
    "solid.draft",  # template geometry construction
    "solid.shell",  # template geometry construction
    "plastic.boss",  # template geometry construction
    "model.faces",  # face names the templates reference
    "file.export",  # STEP / GLB export
    "parameters.change",  # parameter edits on non-linked designs
    "component.set_link_parameters",  # parameter edits on inserted components
)


@pytest.fixture(scope="module")
def catalog(engine_cli: Path) -> dict:
    return fetch_command_catalog(engine_cli)


@pytest.fixture(scope="module")
def snapshot(repo_root: Path):
    return load_snapshot()


def test_snapshot_covers_every_command_the_deriver_needs(snapshot) -> None:
    missing = [
        command_id for command_id in REQUIRED_COMMANDS if command_id not in snapshot.key_commands
    ]
    assert not missing, (
        f"the contract snapshot does not pin these commands the deriver depends on: {missing}"
    )


def test_key_command_params_match_snapshot(catalog: dict, snapshot) -> None:
    drifts = key_command_drift(snapshot, catalog)

    assert not drifts, (
        f"engine key command contract drifted (locked version {snapshot.locked_version}):\n"
        f"{render_key_command_drift(drifts, locked_version=snapshot.locked_version)}"
    )


def test_key_commands_are_enabled(catalog: dict, snapshot) -> None:
    disabled = [
        command_id
        for command_id, pinned in snapshot.key_commands.items()
        if pinned.enabled and not catalog[command_id]["enabled"]
    ]

    assert not disabled, (
        f"commands the deriver depends on are disabled in the engine "
        f"(locked version {snapshot.locked_version}): "
        f"{[(command_id, catalog[command_id]['disabled_reason']) for command_id in disabled]}"
    )
