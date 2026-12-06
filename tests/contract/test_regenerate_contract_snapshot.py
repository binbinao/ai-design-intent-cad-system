"""Regenerating the snapshot is a deliberate action, not a side effect.

If the environment's binary silently changes version, a bare `regenerate` must
refuse and leave the pin alone; only `--accept-version-change` moves it. The
regenerated file must also be byte-identical to what was committed for the same
engine, otherwise every run would produce a spurious diff.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

CONTRACT_DIR = Path(__file__).parents[0]
regenerate = pytest.importorskip("regenerate_contract_snapshot")
FAKE_ENGINE = Path(__file__).parent / "fixtures" / "fake-solidcraft-cli"


@pytest.fixture
def fake_engine_version(monkeypatch: pytest.MonkeyPatch) -> dict:
    env = {"FAKE_ENGINE_VERSION": "0.55.0"}
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return env


@pytest.fixture
def commands_file(tmp_path: Path, snapshot) -> Path:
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
    ]
    path = tmp_path / "commands.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def test_regenerate_for_same_engine_reproduces_committed_snapshot(
    tmp_path: Path, commands_file: Path, snapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_ENGINE_VERSION", snapshot.locked_version)
    monkeypatch.setenv("FAKE_ENGINE_COMMANDS_JSON", str(commands_file))
    target = tmp_path / "engine-contract.json"

    exit_code = regenerate.main(["--engine", str(FAKE_ENGINE), "--snapshot", str(target)])

    assert exit_code == 0
    assert target.read_text(encoding="utf-8") == (
        CONTRACT_DIR / "snapshots" / "engine-contract.json"
    ).read_text(encoding="utf-8")


def test_regenerate_refuses_to_move_the_pin(
    tmp_path: Path,
    commands_file: Path,
    fake_engine_version: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FAKE_ENGINE_COMMANDS_JSON", str(commands_file))
    target = tmp_path / "engine-contract.json"
    shutil.copy(CONTRACT_DIR / "snapshots" / "engine-contract.json", target)
    before = target.read_text(encoding="utf-8")

    exit_code = regenerate.main(["--engine", str(FAKE_ENGINE), "--snapshot", str(target)])

    assert exit_code == 2
    assert target.read_text(encoding="utf-8") == before, "the pin must not move without the flag"


def test_regenerate_moves_the_pin_with_explicit_approval(
    tmp_path: Path,
    commands_file: Path,
    fake_engine_version: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FAKE_ENGINE_COMMANDS_JSON", str(commands_file))
    target = tmp_path / "engine-contract.json"
    shutil.copy(CONTRACT_DIR / "snapshots" / "engine-contract.json", target)

    exit_code = regenerate.main(
        ["--engine", str(FAKE_ENGINE), "--snapshot", str(target), "--accept-version-change"]
    )

    assert exit_code == 0
    assert json.loads(target.read_text(encoding="utf-8"))["locked_version"] == "0.55.0"
