"""The engine command contract: a deliberate implementation-coupled snapshot test.

ADR-0009 pins an exact engine version because solidcraft's 0.x releases change
the command surface.  A snapshot of the command IDs is the cheapest sentinel:
if someone swaps `SOLIDCRAFT_CLI` for another build, this test says so before a
geometry silently changes.

The count (1078 for 0.56.0) is the specific number measured in
`docs/research/engine-local-verification.md`.
"""

import json
from pathlib import Path

import pytest

from app.engine import EngineProcess

REQUIRED_COMMANDS = [
    "generator.insert",
    "generator.parse",
    "generator.check",
    "inspect.thickness",
    "file.export",
    "inspect.measure",
]

SNAPSHOT = Path(__file__).parent / "snapshots" / "engine_commands.json"


@pytest.fixture(scope="module")
def catalog(engine_settings):
    return EngineProcess.catalog(
        cli=Path(engine_settings["cli"]),
        timeout_seconds=float(engine_settings["timeout"]),
    )


def test_engine_command_count_matches_the_pinned_version(catalog):
    assert len(catalog) == 1078


def test_every_command_the_deriver_relies_on_is_present_and_enabled(catalog):
    by_id = {entry["id"]: entry for entry in catalog}
    missing = [cid for cid in REQUIRED_COMMANDS if cid not in by_id]
    assert missing == [], f"engine lost commands the deriver needs: {missing}"

    disabled = [cid for cid in REQUIRED_COMMANDS if not by_id[cid]["enabled"]]
    assert disabled == [], f"commands the deriver needs are disabled: {disabled}"


def test_command_ids_match_the_recorded_snapshot(catalog):
    recorded = json.loads(SNAPSHOT.read_text())
    live = sorted(entry["id"] for entry in catalog)
    assert live == recorded["command_ids"], (
        "engine command surface drifted from the snapshot; upgrade is an explicit "
        "decision (ADR-0009), not a side effect of changing SOLIDCRAFT_CLI"
    )
