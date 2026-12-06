"""The intent record: an append-only JSON Lines change log.

ADR-0023: one line per change, the file is the whole truth, and the current
design is the record replayed from the top to the last line.  Consequences this
module enforces:

* lines are only ever appended — a mistake is undone by appending the reverse
  change, never by rewriting an earlier line;
* each line is self-contained enough to replay on its own: it names the template
  *and its version*, the engine version, and the full parameter set after the
  change, so replaying a record after a template upgrade cannot silently produce
  different geometry;
* field names are spelled out rather than compressed, because human readability
  is the actual payoff of storing the design as a log.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.errors import DerivationFailure, ErrorKind

SCHEMA_VERSION = 1


@dataclass(frozen=True)
class ChangeEntry:
    """One parsed line of an intent record."""

    sequence: int
    at: str
    source: str
    template_id: str
    template_version: str
    engine_version: str
    parameters: dict[str, str]
    changed: dict[str, str]
    quality: dict[str, Any]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def start_record(
    path: Path,
    *,
    template_id: str,
    parameters: dict[str, str],
    engine_version: str,
    template_version: str,
    source: str = "template_selected",
    quality: dict[str, Any] | None = None,
) -> ChangeEntry:
    """Write the first line: the template's defaults, as the starting state."""
    return append_change(
        path,
        template_id=template_id,
        template_version=template_version,
        engine_version=engine_version,
        parameters=parameters,
        changed=dict(parameters),
        source=source,
        quality=quality,
    )


def append_change(
    path: Path,
    *,
    template_id: str,
    template_version: str,
    engine_version: str,
    parameters: dict[str, str],
    changed: dict[str, str],
    source: str,
    quality: dict[str, Any] | None = None,
) -> ChangeEntry:
    """Append one change line, creating the file if needed.

    The write is a single `O_APPEND` write of one newline-terminated line, so a
    concurrent reader never sees a half line.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = ChangeEntry(
        sequence=_next_sequence(path),
        at=_now(),
        source=source,
        template_id=template_id,
        template_version=template_version,
        engine_version=engine_version,
        parameters=dict(parameters),
        changed=dict(changed),
        quality=quality or {},
    )
    line = json.dumps(_entry_to_json(entry), ensure_ascii=False, sort_keys=False) + "\n"

    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)
    return entry


def read_changes(path: Path) -> list[ChangeEntry]:
    """Parse the whole record, failing loudly on a corrupt line."""
    if not path.is_file():
        raise DerivationFailure(
            kind=ErrorKind.CORRUPT_RECORD,
            message=f"意图记录不存在:{path}",
        )
    entries: list[ChangeEntry] = []
    with path.open("r", encoding="utf-8") as handle:
        for number, raw in enumerate(handle, start=1):
            stripped = raw.strip()
            if not stripped:
                continue
            try:
                payload = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise DerivationFailure(
                    kind=ErrorKind.CORRUPT_RECORD,
                    message=f"意图记录第 {number} 行不是合法 JSON",
                    detail=str(exc),
                ) from exc
            entries.append(_entry_from_json(payload, number))
    if not entries:
        raise DerivationFailure(
            kind=ErrorKind.CORRUPT_RECORD,
            message=f"意图记录是空的:{path}",
        )
    return entries


def replay(path: Path, upto: int | None = None) -> ChangeEntry:
    """The design state at `upto` (1-based line number), default the last line."""
    entries = read_changes(path)
    if upto is None:
        return entries[-1]
    if upto < 1 or upto > len(entries):
        raise DerivationFailure(
            kind=ErrorKind.CORRUPT_RECORD,
            message=f"回放目标 {upto} 超出记录范围(共 {len(entries)} 条)",
        )
    return entries[upto - 1]


def iter_changes(path: Path) -> Iterator[ChangeEntry]:
    return iter(read_changes(path))


def _next_sequence(path: Path) -> int:
    if not path.is_file():
        return 1
    last = 0
    with path.open("r", encoding="utf-8") as handle:
        for raw in handle:
            if raw.strip():
                last += 1
    return last + 1


def _entry_to_json(entry: ChangeEntry) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "sequence": entry.sequence,
        "recorded_at": entry.at,
        "source_channel": entry.source,
        "template": {"id": entry.template_id, "version": entry.template_version},
        "engine_version": entry.engine_version,
        "parameters": entry.parameters,
        "changed": entry.changed,
        "quality": entry.quality,
    }


def _entry_from_json(payload: dict[str, Any], number: int) -> ChangeEntry:
    try:
        template = payload["template"]
        return ChangeEntry(
            sequence=payload.get("sequence", number),
            at=payload["recorded_at"],
            source=payload["source_channel"],
            template_id=template["id"],
            template_version=template["version"],
            engine_version=payload["engine_version"],
            parameters=dict(payload["parameters"]),
            changed=dict(payload.get("changed") or {}),
            quality=dict(payload.get("quality") or {}),
        )
    except (KeyError, TypeError) as exc:
        raise DerivationFailure(
            kind=ErrorKind.CORRUPT_RECORD,
            message=f"意图记录第 {number} 行缺少必要字段",
            detail=f"{exc!r}",
        ) from exc
