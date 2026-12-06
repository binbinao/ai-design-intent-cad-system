"""Shared setup for the engine contract tests.

These tests are the one deliberate exception to the repo's "test behaviour, not
implementation" rule (spec §Testing Decisions): they pin the *external* contract
of the solidcraft engine — its version, its command-ID set and the parameter
schema text of the commands we depend on.
"""

import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "engine: requires a real solidcraft-cli binary (skipped when unavailable)",
    )


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture(scope="session")
def snapshot():
    """The committed engine contract snapshot."""
    from engine_contract.snapshot import load_snapshot

    return load_snapshot()


@pytest.fixture(scope="session")
def engine_cli() -> Path:
    """The engine binary under contract, as configured by the environment."""
    from engine_contract.cli import resolve_engine_cli

    cli = resolve_engine_cli(repo_root=REPO_ROOT)
    if cli is None:
        if os.environ.get("ENGINE_CONTRACT_REQUIRE_ENGINE") == "1":
            pytest.fail(
                "SOLIDCRAFT_CLI is not configured but ENGINE_CONTRACT_REQUIRE_ENGINE=1: "
                "the engine contract tests must run against a real engine binary",
                pytrace=False,
            )
        pytest.skip("no solidcraft-cli binary configured (set SOLIDCRAFT_CLI to an absolute path)")
    return cli
