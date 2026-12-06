"""Reading the engine's command surface.

``solidcraft-cli commands`` prints a JSON array; each entry carries ``id``,
``label``, ``enabled``, ``params``, ``panel`` and ``disabled_reason``. The
``params`` field is prose-style parameter declaration text, not JSON Schema —
that text is exactly what the snapshot pins.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Iterable
from pathlib import Path

_COMMANDS_TIMEOUT_SECONDS = 300
_DIFF_PREVIEW = 12


class EngineInvocationError(RuntimeError):
    """The engine could not be asked for its command surface."""


def fetch_command_catalog(cli: Path, env: dict[str, str] | None = None) -> dict[str, dict]:
    """Return the engine's commands keyed by command ID."""
    completed = subprocess.run(
        [str(cli), "commands"],
        capture_output=True,
        text=True,
        timeout=_COMMANDS_TIMEOUT_SECONDS,
        env={**os.environ, **(env or {})},
        check=False,
    )
    if completed.returncode != 0:
        raise EngineInvocationError(
            f"`{cli} commands` exited {completed.returncode}: {completed.stderr.strip()[:500]}"
        )

    try:
        entries = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise EngineInvocationError(f"`{cli} commands` did not print JSON: {error}") from error

    catalog: dict[str, dict] = {}
    for entry in entries:
        catalog[entry["id"]] = entry
    return catalog


def describe_id_set_diff(command_ids: Iterable[str], limit: int = _DIFF_PREVIEW) -> str:
    """A short, reviewable listing of an ID delta."""
    ordered = sorted(command_ids)
    if not ordered:
        return "(none)"
    shown = ordered[:limit]
    suffix = "" if len(ordered) == len(shown) else f", … (+{len(ordered) - len(shown)} more)"
    return ", ".join(shown) + suffix
