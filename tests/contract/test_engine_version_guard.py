"""The engine version the app talks to must be the one the contract was pinned against.

ADR-0009: pinning the Python package is *not* enough — the package's CLI lookup
accepts any binary on PATH that is the same minor or newer. The guard therefore
asks the binary itself (`SOLIDCRAFT_CLI --version`) and compares the answer with
the locked version recorded in the contract snapshot.
"""

from pathlib import Path

import pytest

from engine_contract.guard import EngineContractViolation, assert_locked_engine
from engine_contract.snapshot import load_snapshot

FAKE_ENGINE = Path(__file__).parent / "fixtures" / "fake-solidcraft-cli"


@pytest.fixture(scope="module")
def locked_version(repo_root: Path) -> str:
    return load_snapshot().locked_version


def test_configured_engine_matches_locked_version(engine_cli: Path, locked_version: str) -> None:
    assert_locked_engine(cli=engine_cli, locked_version=locked_version)


def test_guard_rejects_engine_of_another_version(locked_version: str) -> None:
    # A stand-in for "someone upgraded the binary without touching the lock":
    # the guard itself must refuse it, not silently accept a 0.55.x engine.
    with pytest.raises(EngineContractViolation) as excinfo:
        assert_locked_engine(
            cli=FAKE_ENGINE,
            locked_version=locked_version,
            env={"FAKE_ENGINE_VERSION": "0.55.0"},
        )

    message = str(excinfo.value)
    assert f"locked version {locked_version}" in message
    assert "actual version 0.55.0" in message
    assert str(FAKE_ENGINE) in message


def test_guard_rejects_a_same_minor_but_newer_engine(locked_version: str) -> None:
    # ADR-0009's exact failure mode: the Python package would happily accept a
    # 0.56.1 build because it is "same minor or newer". The guard must not.
    newer = f"{locked_version.rsplit('.', 1)[0]}.{int(locked_version.rsplit('.', 1)[1]) + 1}"

    with pytest.raises(EngineContractViolation) as excinfo:
        assert_locked_engine(
            cli=FAKE_ENGINE,
            locked_version=locked_version,
            env={"FAKE_ENGINE_VERSION": newer},
        )

    assert f"locked version {locked_version}" in str(excinfo.value)
    assert f"actual version {newer}" in str(excinfo.value)


def test_guard_rejects_relative_binary_path(locked_version: str) -> None:
    # A name found on PATH is exactly the "same minor or newer" hole ADR-0009
    # warns about, so the guard insists on an absolute path.
    with pytest.raises(EngineContractViolation) as excinfo:
        assert_locked_engine(cli=Path("solidcraft-cli"), locked_version=locked_version)

    assert "absolute path" in str(excinfo.value)


def test_guard_rejects_unparseable_version_output(locked_version: str) -> None:
    with pytest.raises(EngineContractViolation) as excinfo:
        assert_locked_engine(
            cli=FAKE_ENGINE,
            locked_version=locked_version,
            env={"FAKE_ENGINE_VERSION": "not-a-version"},
        )

    assert "could not read an engine version" in str(excinfo.value)
