"""The command surface of the engine is part of our contract.

v0.56.0 exposes 1078 command IDs (776 enabled). That number is itself the
version-drift sentinel: the same-day 0.55.0 web build had 1062 and no
``inspect.thickness``. A drift here must fail loudly, with the diff attached,
rather than quietly changing a derived weight months later.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from engine_contract.drift import command_surface_drift, render_command_surface_drift
from engine_contract.snapshot import load_snapshot
from engine_contract.surface import fetch_command_catalog


@pytest.fixture(scope="module")
def catalog(engine_cli: Path) -> dict:
    return fetch_command_catalog(engine_cli)


@pytest.fixture(scope="module")
def snapshot(repo_root: Path):
    return load_snapshot()


def test_command_total_matches_snapshot(catalog: dict, snapshot) -> None:
    surface = snapshot.command_surface
    assert len(catalog) == surface.total, (
        f"engine command count drifted: snapshot says {surface.total} commands "
        f"(locked version {snapshot.locked_version}), the engine reports {len(catalog)}\n"
        f"{render_command_surface_drift(command_surface_drift(snapshot, catalog))}"
    )


def test_command_id_set_matches_snapshot(catalog: dict, snapshot) -> None:
    surface = snapshot.command_surface
    expected_ids = set(surface.command_ids)
    actual_ids = set(catalog)

    assert expected_ids == actual_ids, (
        f"engine command ID set drifted from the snapshot (locked version "
        f"{snapshot.locked_version})\n"
        f"{render_command_surface_drift(command_surface_drift(snapshot, catalog))}"
    )


def test_enabled_and_disabled_counts_match_snapshot(catalog: dict, snapshot) -> None:
    surface = snapshot.command_surface
    enabled_count = sum(1 for entry in catalog.values() if entry["enabled"])

    assert (enabled_count, len(catalog) - enabled_count) == (surface.enabled, surface.disabled), (
        f"engine enabled/disabled split drifted: snapshot says {surface.enabled} enabled "
        f"of {surface.total} (locked version {snapshot.locked_version}), the engine "
        f"reports {enabled_count} of {len(catalog)}\n"
        f"{render_command_surface_drift(command_surface_drift(snapshot, catalog))}"
    )


def test_snapshot_command_ids_are_sorted_and_unique(snapshot) -> None:
    ids = list(snapshot.command_surface.command_ids)
    assert ids == sorted(ids), (
        "the snapshot must store command IDs sorted, so diffs stay reviewable"
    )
    assert len(ids) == len(set(ids))


def test_snapshot_disabled_ids_are_a_subset_of_command_ids(snapshot) -> None:
    surface = snapshot.command_surface
    assert set(surface.disabled_command_ids) <= set(surface.command_ids)
    assert len(surface.disabled_command_ids) == surface.disabled


def test_mcp_only_tool_names_are_not_cli_commands(catalog: dict, snapshot) -> None:
    # The MCP side and the CLI side name things differently (``measure`` vs
    # ``inspect.measure``, ``body_topology`` vs ``model.faces``; ``batch`` is
    # MCP-only). Pinning that asymmetry keeps a future CLI rename from silently
    # breaking the command mapping the deriver depends on.
    for name in snapshot.mcp_only_tools:
        assert name not in catalog, (
            f"`{name}` is recorded as an MCP-only tool name, but the engine now exposes a "
            f"CLI command with that ID (locked version {snapshot.locked_version}) — the "
            f"CLI/MCP naming map needs review"
        )
