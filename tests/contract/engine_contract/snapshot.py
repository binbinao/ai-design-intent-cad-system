"""Read-only access to the committed engine contract snapshot."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

SNAPSHOT_PATH = Path(__file__).resolve().parents[1] / "snapshots" / "engine-contract.json"


@dataclass(frozen=True)
class CommandSurface:
    """The engine's command-ID surface, as committed."""

    total: int
    enabled: int
    disabled: int
    command_ids: tuple[str, ...]
    disabled_command_ids: tuple[str, ...]

    @property
    def enabled_command_ids(self) -> frozenset[str]:
        return frozenset(self.command_ids) - frozenset(self.disabled_command_ids)


@dataclass(frozen=True)
class KeyCommand:
    """A command the deriver depends on, with its pinned parameter declaration."""

    enabled: bool
    params: str


@dataclass(frozen=True)
class EngineContractSnapshot:
    """The engine behaviour we depend on, as committed to the repo."""

    locked_version: str
    command_surface: CommandSurface
    key_commands: dict[str, KeyCommand]
    mcp_only_tools: tuple[str, ...]


def load_snapshot(path: Path | None = None) -> EngineContractSnapshot:
    source = path or SNAPSHOT_PATH
    raw = json.loads(source.read_text(encoding="utf-8"))
    surface = raw["command_surface"]
    return EngineContractSnapshot(
        locked_version=raw["locked_version"],
        command_surface=CommandSurface(
            total=surface["total"],
            enabled=surface["enabled"],
            disabled=surface["disabled"],
            command_ids=tuple(surface["command_ids"]),
            disabled_command_ids=tuple(surface["disabled_command_ids"]),
        ),
        key_commands={
            command_id: KeyCommand(enabled=entry["enabled"], params=entry["params"])
            for command_id, entry in raw["key_commands"].items()
        },
        mcp_only_tools=tuple(raw["mcp_only_tools"]),
    )
