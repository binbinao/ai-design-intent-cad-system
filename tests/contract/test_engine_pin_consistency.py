"""The pin recorded in the snapshot and the pin advertised in config must agree.

Two places name the engine version: the contract snapshot (what the tests hold us
to) and `.env.example` (what a developer copies). If they disagree, someone
upgrades one and not the other and the mismatch only surfaces much later.
"""

from __future__ import annotations

from pathlib import Path

from engine_contract.cli import read_dotenv

# Independently recorded in docs/research/engine-local-verification.md §二 and
# docs/adr/0009 (measured 2026-12-06 against the released 0.56.0 CLI).
# The snapshot is *generated*, so on its own it cannot catch a regeneration run
# against the wrong binary — this literal can.
V0_56_0_COMMAND_TOTAL = 1078
V0_56_0_ENABLED = 776


def test_snapshot_matches_the_independently_recorded_0_56_0_numbers(snapshot) -> None:
    assert snapshot.locked_version == "0.56.0", (
        "this assertion carries the hand-recorded 0.56.0 numbers; when the pin moves "
        "deliberately, replace it with the new release's measured numbers"
    )
    assert snapshot.command_surface.total == V0_56_0_COMMAND_TOTAL
    assert snapshot.command_surface.enabled == V0_56_0_ENABLED


# Independently recorded in docs/research/engine-local-verification.md §二 and
# docs/adr/0009 (measured 2026-12-06 against the released 0.56.0 CLI). If a
# regeneration produces different numbers, the most likely cause is that it ran
# against the wrong binary — not that the engine changed.
V0_56_0_COMMAND_TOTAL = 1078
V0_56_0_ENABLED = 776


def test_env_example_locks_the_snapshot_version(repo_root: Path, snapshot) -> None:
    advertised = read_dotenv(repo_root / ".env.example").get("SOLIDCRAFT_VERSION")

    assert advertised == snapshot.locked_version, (
        f".env.example pins SOLIDCRAFT_VERSION={advertised!r} but the contract snapshot "
        f"locks version {snapshot.locked_version}: update .env.example together with "
        f"the snapshot, or the two pins drift apart"
    )


def test_env_example_points_at_an_absolute_cli_path(repo_root: Path) -> None:
    configured = read_dotenv(repo_root / ".env.example").get("SOLIDCRAFT_CLI", "")

    assert configured, ".env.example must document SOLIDCRAFT_CLI"
    assert Path(configured).is_absolute(), (
        f".env.example sets SOLIDCRAFT_CLI={configured!r}; it must be an absolute path, "
        f"because a bare name lets PATH decide which engine version the app runs (ADR-0009)"
    )
