"""Shared fixtures for the derivation service tests.

Every test here drives the *real* solidcraft engine through `SOLIDCRAFT_CLI`
(see `server/README.md`).  There are no engine mocks: mocking the engine would
hide exactly the version drift the contract test exists to catch.
"""

import os
import shutil
from pathlib import Path

import pytest
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]

load_dotenv(REPO_ROOT / ".env", override=False)


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture(scope="session")
def engine_settings() -> dict[str, str]:
    """Engine wiring as the application sees it, read from `.env` / environment."""
    cli = os.environ.get("SOLIDCRAFT_CLI")
    if not cli:
        pytest.skip("SOLIDCRAFT_CLI is not set; the engine-backed tests need it")
    if not Path(cli).is_file():
        pytest.skip(f"SOLIDCRAFT_CLI points at a missing file: {cli}")
    return {
        "cli": cli,
        "version": os.environ.get("SOLIDCRAFT_VERSION", ""),
        "timeout": os.environ.get("DERIVE_TIMEOUT_SECONDS", "120"),
    }


@pytest.fixture
def data_dir(tmp_path, monkeypatch) -> Path:
    """An isolated DATA_DIR so tests never touch the developer's `.data`."""
    target = tmp_path / "data"
    target.mkdir()
    monkeypatch.setenv("DATA_DIR", str(target))
    return target


@pytest.fixture
def bracket_template(repo_root) -> Path:
    return repo_root / "generators" / "bracket"


@pytest.fixture
def scratch(repo_root, tmp_path) -> Path:
    """Somewhere inside the repo tree that the engine is allowed to write.

    The engine refuses to export outside the folders it was started with
    (`--allow-path`), and it is started on the repo root, so a plain
    `tmp_path` outside the repo would be rejected.  This directory is removed
    afterwards.
    """
    path = repo_root / ".data" / "test-scratch" / tmp_path.name
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)
