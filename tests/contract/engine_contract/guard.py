"""The version guard: refuse to run against an engine we did not pin.

ADR-0009: pinning the Python package is not enough — its CLI lookup accepts any
binary on PATH that is the same minor or newer. So the guard asks the binary
itself for its version and insists on *strict* equality with the locked version,
and refuses to trust a binary that was found by name rather than by path.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from engine_contract.cli import read_engine_version


class EngineContractViolation(AssertionError):
    """The engine in use does not match the locked contract."""


def engine_version_guard_message(
    *, cli: Path, locked_version: str, actual_version: str | None
) -> str:
    return (
        f"engine version guard failed for {cli}\n"
        f"  locked version {locked_version}\n"
        f"  actual version {actual_version if actual_version is not None else '<unreadable>'}\n"
        f"  the locked version comes from tests/contract/snapshots/engine-contract.json; "
        f"either point SOLIDCRAFT_CLI back at the pinned binary, or upgrade the engine "
        f"deliberately and regenerate the snapshot"
    )


def assert_locked_engine(
    *, cli: Path, locked_version: str, env: dict[str, str] | None = None
) -> None:
    """Fail unless ``cli`` reports exactly ``locked_version``."""
    binary = Path(cli)

    if not binary.is_absolute():
        raise EngineContractViolation(
            f"engine binary must be an absolute path, got {binary!r}: a bare name lets "
            f"PATH pick up a same-minor-or-newer build, which is exactly the hole "
            f"ADR-0009 describes; set SOLIDCRAFT_CLI to an absolute path"
        )

    if not binary.is_file():
        raise EngineContractViolation(
            f"engine binary not found at {binary} (locked version {locked_version}): "
            f"check SOLIDCRAFT_CLI, and that the {locked_version} CLI has been "
            f"downloaded and chmod +x'ed"
        )

    try:
        actual_version = read_engine_version(binary, env=env)
    except (OSError, subprocess.SubprocessError) as error:
        raise EngineContractViolation(
            f"could not run {binary} --version (locked version {locked_version}): {error}"
        ) from error

    if actual_version is None:
        raise EngineContractViolation(
            f"could not read an engine version from {binary} (locked version {locked_version}): "
            f"expected output shaped like 'solidcraft-cli {locked_version}'"
        )

    if actual_version != locked_version:
        raise EngineContractViolation(
            engine_version_guard_message(
                cli=binary, locked_version=locked_version, actual_version=actual_version
            )
        )
