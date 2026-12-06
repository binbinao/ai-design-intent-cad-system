"""The guard must explain a missing binary, not crash inside subprocess."""

from __future__ import annotations

from pathlib import Path

import pytest

from engine_contract.guard import EngineContractViolation, assert_locked_engine


def test_guard_reports_a_missing_binary_clearly(tmp_path: Path) -> None:
    missing = tmp_path / "solidcraft-cli-0.56.0"

    with pytest.raises(EngineContractViolation) as excinfo:
        assert_locked_engine(cli=missing, locked_version="0.56.0")

    message = str(excinfo.value)
    assert "not found" in message
    assert str(missing) in message
