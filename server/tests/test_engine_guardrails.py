"""The guardrails, tested where they are observable.

Each test here corresponds to one clause of the ticket that is about refusing to
be helpful in the wrong way: pointing the app at a bad engine path, or asking for
a parameter that cannot be built, must produce a specific refusal rather than a
plausible-looking result.
"""

import os
from pathlib import Path

import pytest

from app.errors import DerivationFailure, ErrorKind
from app.settings import Settings


def _base_env(tmp_path: Path) -> dict[str, str]:
    return {
        "SOLIDCRAFT_CLI": str(tmp_path / "solidcraft-cli"),
        "SOLIDCRAFT_VERSION": "0.56.0",
        "DERIVE_TIMEOUT_SECONDS": "120",
        "DATA_DIR": str(tmp_path / "data"),
    }


def test_a_missing_cli_variable_is_refused_with_a_named_variable(tmp_path):
    env = _base_env(tmp_path)
    env["SOLIDCRAFT_CLI"] = ""

    with pytest.raises(DerivationFailure) as caught:
        Settings.from_env(repo_root=tmp_path, environ=env)

    assert caught.value.kind is ErrorKind.ENGINE_UNCONFIGURED
    assert "SOLIDCRAFT_CLI" in caught.value.message


def test_a_relative_cli_path_is_refused_because_path_lookup_is_what_drifts(tmp_path):
    env = _base_env(tmp_path)
    env["SOLIDCRAFT_CLI"] = "solidcraft-cli"

    with pytest.raises(DerivationFailure) as caught:
        Settings.from_env(repo_root=tmp_path, environ=env)

    assert caught.value.kind is ErrorKind.ENGINE_UNCONFIGURED
    assert "绝对路径" in caught.value.message


def test_a_cli_path_that_does_not_exist_is_refused_before_any_derivation(tmp_path):
    env = _base_env(tmp_path)

    with pytest.raises(DerivationFailure) as caught:
        Settings.from_env(repo_root=tmp_path, environ=env)

    assert caught.value.kind is ErrorKind.ENGINE_UNCONFIGURED
    assert "不存在" in caught.value.message


def test_a_cli_that_is_not_executable_is_refused(tmp_path):
    env = _base_env(tmp_path)
    binary = Path(env["SOLIDCRAFT_CLI"])
    binary.write_text("#!/bin/sh\nexit 0\n")
    binary.chmod(0o644)

    with pytest.raises(DerivationFailure) as caught:
        Settings.from_env(repo_root=tmp_path, environ=env)

    assert caught.value.kind is ErrorKind.ENGINE_UNCONFIGURED
    assert "不可执行" in caught.value.message


def test_a_non_numeric_timeout_is_refused_instead_of_defaulting(tmp_path):
    env = _base_env(tmp_path)
    Path(env["SOLIDCRAFT_CLI"]).write_text("#!/bin/sh\n")
    Path(env["SOLIDCRAFT_CLI"]).chmod(0o755)
    env["DERIVE_TIMEOUT_SECONDS"] = "soon"

    with pytest.raises(DerivationFailure) as caught:
        Settings.from_env(repo_root=tmp_path, environ=env)

    assert caught.value.kind is ErrorKind.ENGINE_UNCONFIGURED
    assert "DERIVE_TIMEOUT_SECONDS" in caught.value.message


def test_swapping_in_a_different_engine_build_is_caught_by_the_version_check(tmp_path):
    env = _base_env(tmp_path)
    fake = Path(env["SOLIDCRAFT_CLI"])
    fake.write_text("#!/bin/sh\necho 'solidcraft-cli 0.61.2'\n")
    fake.chmod(0o755)
    settings = Settings.from_env(repo_root=tmp_path, environ=env)

    with pytest.raises(DerivationFailure) as caught:
        settings.assert_engine_version_matches()

    assert caught.value.kind is ErrorKind.ENGINE_UNAVAILABLE
    assert "0.56.0" in caught.value.message
    assert "0.61.2" in caught.value.message


def test_the_real_configured_engine_reports_the_pinned_version(engine_settings):
    settings = Settings(
        solidcraft_cli=engine_settings["cli"],
        solidcraft_version=engine_settings["version"],
        derive_timeout_seconds=float(engine_settings["timeout"]),
        data_dir=Path("/tmp/unused"),
        repo_root=Path("/tmp"),
    )

    reported = settings.assert_engine_version_matches()

    assert engine_settings["version"] in reported
