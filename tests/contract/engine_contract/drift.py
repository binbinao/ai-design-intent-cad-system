"""Comparing the engine under test with the committed contract, and saying why it fails.

Both the tests and the regeneration script go through here, so "what counts as
drift" has exactly one definition. Every rendered message names both sides of
the comparison: the snapshot's *locked version* against the engine's *actual
version*, or the pinned *old schema* against the engine's *new schema*.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from engine_contract.snapshot import EngineContractSnapshot
from engine_contract.surface import describe_id_set_diff

REGENERATE_HINT = (
    "if this change is intended, regenerate deliberately: "
    "python tests/contract/regenerate_contract_snapshot.py --accept-version-change"
)


@dataclass(frozen=True)
class CommandSurfaceDrift:
    """How the engine's command surface differs from the snapshot."""

    locked_version: str
    snapshot_total: int
    engine_total: int
    snapshot_enabled: int
    engine_enabled: int
    removed: tuple[str, ...] = ()
    added: tuple[str, ...] = ()
    newly_enabled: tuple[str, ...] = ()
    newly_disabled: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(
            self.removed
            or self.added
            or self.newly_enabled
            or self.newly_disabled
            or self.snapshot_total != self.engine_total
            or self.snapshot_enabled != self.engine_enabled
        )

    def render(self) -> str:
        locked = self.locked_version
        lines = [f"engine command surface drifted from the snapshot (locked version {locked})"]
        if self.snapshot_total != self.engine_total:
            lines.append(
                f"  command total: snapshot {self.snapshot_total} → engine {self.engine_total}"
            )
        if self.snapshot_enabled != self.engine_enabled:
            lines.append(
                f"  enabled commands: snapshot {self.snapshot_enabled} "
                f"→ engine {self.engine_enabled}"
            )
        for label, ids in (
            ("removed", self.removed),
            ("added", self.added),
            ("newly enabled", self.newly_enabled),
            ("newly disabled", self.newly_disabled),
        ):
            if ids:
                lines.append(f"  {label}: {describe_id_set_diff(ids)}")
        lines.append(f"  {REGENERATE_HINT}")
        return "\n".join(lines)


@dataclass(frozen=True)
class KeyCommandDrift:
    """One key command whose pinned declaration no longer matches the engine."""

    command_id: str
    kind: str  # "missing" | "params" | "disabled"
    detail: tuple[str, ...] = field(default_factory=tuple)

    def render(self, *, locked_version: str) -> str:
        if self.kind == "missing":
            return (
                f"  missing: `{self.command_id}` is in the snapshot "
                f"(locked version {locked_version}) but the engine does not expose it"
            )
        if self.kind == "params":
            old_schema, new_schema = self.detail
            return (
                f"  {self.command_id}: old schema (locked version {locked_version}) vs "
                f"new schema (engine):\n"
                f"    old schema: {old_schema}\n"
                f"    new schema: {new_schema}"
            )
        if self.kind == "disabled":
            (reason,) = self.detail
            return (
                f"  disabled: `{self.command_id}` was enabled in the snapshot "
                f"(locked version {locked_version}) but the engine reports it disabled "
                f"(disabled_reason: {reason!r})"
            )
        raise ValueError(f"unknown key-command drift kind: {self.kind!r}")


def command_surface_drift(
    snapshot: EngineContractSnapshot, catalog: dict[str, dict]
) -> CommandSurfaceDrift:
    surface = snapshot.command_surface
    expected_ids = set(surface.command_ids)
    actual_ids = set(catalog)
    pinned_enabled = surface.enabled_command_ids
    actual_disabled = {command_id for command_id, entry in catalog.items() if not entry["enabled"]}
    actual_enabled = actual_ids - actual_disabled

    return CommandSurfaceDrift(
        locked_version=snapshot.locked_version,
        snapshot_total=surface.total,
        engine_total=len(actual_ids),
        snapshot_enabled=surface.enabled,
        engine_enabled=len(actual_enabled),
        removed=tuple(sorted(expected_ids - actual_ids)),
        added=tuple(sorted(actual_ids - expected_ids)),
        newly_enabled=tuple(sorted(actual_enabled - pinned_enabled)),
        newly_disabled=tuple(sorted(pinned_enabled - actual_enabled)),
    )


def key_command_drift(
    snapshot: EngineContractSnapshot, catalog: dict[str, dict]
) -> tuple[KeyCommandDrift, ...]:
    drifts: list[KeyCommandDrift] = []
    for command_id, pinned in snapshot.key_commands.items():
        entry = catalog.get(command_id)
        if entry is None:
            drifts.append(KeyCommandDrift(command_id=command_id, kind="missing"))
            continue
        if entry["params"] != pinned.params:
            drifts.append(
                KeyCommandDrift(
                    command_id=command_id, kind="params", detail=(pinned.params, entry["params"])
                )
            )
        if pinned.enabled and not entry["enabled"]:
            drifts.append(
                KeyCommandDrift(
                    command_id=command_id,
                    kind="disabled",
                    detail=(str(entry.get("disabled_reason")),),
                )
            )
    return tuple(drifts)


def render_command_surface_drift(drift: CommandSurfaceDrift) -> str | None:
    return drift.render() if drift else None


def render_key_command_drift(
    drifts: tuple[KeyCommandDrift, ...], *, locked_version: str
) -> str | None:
    if not drifts:
        return None
    lines = [f"engine key command contract drifted (locked version {locked_version}):"]
    lines.extend(drift.render(locked_version=locked_version) for drift in drifts)
    lines.append(f"  {REGENERATE_HINT}")
    return "\n".join(lines)
