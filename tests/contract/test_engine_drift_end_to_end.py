"""A drifted engine must be caught end-to-end, not only around a stub.

The 0.55.0 web build shipped 1062 commands and no ``inspect.thickness``. This
reproduces that shape through the real catalog reader, so the comparison path
that runs in CI is exercised without needing a second 584 MB binary.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine_contract.drift import (
    command_surface_drift,
    key_command_drift,
    render_command_surface_drift,
    render_key_command_drift,
)
from engine_contract.surface import fetch_command_catalog

FAKE_ENGINE = Path(__file__).parent / "fixtures" / "fake-solidcraft-cli"
DROPPED_COMMAND = "inspect.thickness"


@pytest.fixture(scope="module")
def drifted_catalog(snapshot, tmp_path_factory: pytest.TempPathFactory) -> dict:
    """The locked catalog minus ``inspect.thickness``, as a 0.55.x build looked."""
    assert DROPPED_COMMAND in snapshot.command_surface.command_ids
    disabled = set(snapshot.command_surface.disabled_command_ids)

    entries = [
        {
            "id": command_id,
            "label": command_id,
            "enabled": command_id not in disabled,
            "params": (
                snapshot.key_commands[command_id].params
                if command_id in snapshot.key_commands
                else f"params of {command_id}"
            ),
            "panel": "",
            "disabled_reason": None if command_id not in disabled else "planned",
        }
        for command_id in snapshot.command_surface.command_ids
        if command_id != DROPPED_COMMAND
    ]

    catalog_file = tmp_path_factory.mktemp("engine") / "commands.json"
    catalog_file.write_text(json.dumps(entries), encoding="utf-8")
    return fetch_command_catalog(FAKE_ENGINE, env={"FAKE_ENGINE_COMMANDS_JSON": str(catalog_file)})


def test_drifted_engine_fails_the_surface_comparison(drifted_catalog: dict, snapshot) -> None:
    drift = command_surface_drift(snapshot, drifted_catalog)

    assert drift, "a catalog missing a command must not compare as equal"

    message = render_command_surface_drift(drift)
    assert message is not None
    assert f"locked version {snapshot.locked_version}" in message
    assert f"snapshot {snapshot.command_surface.total}" in message
    assert f"engine {snapshot.command_surface.total - 1}" in message
    assert f"removed: {DROPPED_COMMAND}" in message


def test_drifted_engine_fails_the_key_command_comparison(drifted_catalog: dict, snapshot) -> None:
    message = render_key_command_drift(
        key_command_drift(snapshot, drifted_catalog), locked_version=snapshot.locked_version
    )

    assert message is not None
    assert "missing" in message
    assert DROPPED_COMMAND in message
    assert "old schema" not in message  # it is gone, not reworded


def test_fetch_used_the_fake_binary_not_the_real_engine(drifted_catalog: dict, snapshot) -> None:
    assert len(drifted_catalog) == snapshot.command_surface.total - 1
    assert DROPPED_COMMAND not in drifted_catalog
