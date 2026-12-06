"""Locating and interrogating the solidcraft engine binary.

ADR-0009: the engine is pinned through ``SOLIDCRAFT_CLI`` pointing at an absolute
path, never through the Python package or a name resolved on ``PATH``.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

ENV_VAR = "SOLIDCRAFT_CLI"
VERSION_ENV_VAR = "SOLIDCRAFT_VERSION"

_VERSION_OUTPUT = re.compile(r"^\s*(?P<name>[A-Za-z][\w.-]*)\s+v?(?P<version>\d+\.\d+\.\d+\S*)\s*$")


def read_dotenv(path: Path) -> dict[str, str]:
    """Parse a minimal ``KEY=value`` env file, ignoring comments and blanks."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def resolve_engine_cli(repo_root: Path, env: dict[str, str] | None = None) -> Path | None:
    """Return the configured engine binary, or ``None`` when unconfigured."""
    source = dict(read_dotenv(repo_root / ".env"))
    source.update(os.environ if env is None else env)

    configured = source.get(ENV_VAR, "").strip()
    if not configured:
        return None

    candidate = Path(configured).expanduser()
    if not candidate.is_absolute():
        candidate = (repo_root / candidate).resolve()
    return candidate


def read_engine_version(cli: Path, env: dict[str, str] | None = None) -> str | None:
    """Ask the binary for its own version; ``None`` if the output is unreadable."""
    completed = subprocess.run(
        [str(cli), "--version"],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, **(env or {})},
        check=False,
    )
    match = _VERSION_OUTPUT.match(completed.stdout or "")
    return match.group("version") if match else None
