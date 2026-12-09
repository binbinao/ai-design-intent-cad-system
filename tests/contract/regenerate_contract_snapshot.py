#!/usr/bin/env python3
"""Regenerate the engine contract snapshot from the configured engine binary.

This is the one deliberate, reviewable action that moves the pin (ADR-0009:
"upgrading is an explicit act"). Run it after installing a new engine, then read
the diff before committing:

    python tests/contract/regenerate_contract_snapshot.py                 # same version
    python tests/contract/regenerate_contract_snapshot.py --accept-version-change

The script refuses to change the locked version unless you say so explicitly, so
an accidental binary swap in the environment cannot silently re-bless a snapshot.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

CONTRACT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(CONTRACT_DIR))

from engine_contract.cli import read_engine_version, resolve_engine_cli  # noqa: E402
from engine_contract.snapshot import SNAPSHOT_PATH  # noqa: E402
from engine_contract.snapshot_writer import (  # noqa: E402
    build_snapshot,
    render_snapshot,
    summarize_change,
    write_snapshot,
)
from engine_contract.surface import fetch_command_catalog  # noqa: E402

REPO_ROOT = CONTRACT_DIR.parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--engine", type=Path, help="engine binary to pin (default: $SOLIDCRAFT_CLI)"
    )
    parser.add_argument(
        "--accept-version-change",
        action="store_true",
        help="allow the locked version to move (upgrade path)",
    )
    parser.add_argument("--snapshot", type=Path, default=SNAPSHOT_PATH)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the snapshot to stdout instead of writing it",
    )
    args = parser.parse_args(argv)

    engine = args.engine or resolve_engine_cli(repo_root=REPO_ROOT)
    if engine is None:
        parser.error("no engine binary: set SOLIDCRAFT_CLI or pass --engine")
    engine = engine.expanduser().resolve()
    if not engine.is_file():
        parser.error(f"engine binary not found at {engine}")

    version = read_engine_version(engine)
    if version is None:
        parser.error(f"could not read a version from {engine}")

    catalog = fetch_command_catalog(engine)
    new_snapshot = build_snapshot(locked_version=version, catalog=catalog)

    old_snapshot = None
    if args.snapshot.is_file():
        old_snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))

    if (
        old_snapshot is not None
        and old_snapshot["locked_version"] != version
        and not args.accept_version_change
    ):
        print(
            f"refusing to move the pin: snapshot locks {old_snapshot['locked_version']}, "
            f"{engine} reports {version}.\n"
            f"re-run with --accept-version-change if this upgrade is intended.",
            file=sys.stderr,
        )
        return 2

    rendered = render_snapshot(new_snapshot)
    if args.dry_run:
        sys.stdout.write(rendered)
    else:
        write_snapshot(new_snapshot, args.snapshot)

    print(f"engine: {engine}")
    print(f"locked version: {version}")
    print(f"snapshot: {args.snapshot}{' (dry run, not written)' if args.dry_run else ''}")
    for line in summarize_change(old_snapshot, new_snapshot):
        print(f"  {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
