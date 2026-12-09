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

Three kinds of line share the format, and `kind` is what tells them apart:

``change``
    A parameter change (a template's defaults, a direct edit, an NL mapping, an
    undo or a redo).  It carries the full parameter set after it.
``milestone``
    A方案分界 marker: a name attached to the state the design is in, changing no
    parameter.  This is how "a design option starts here" stays inside the log
    instead of becoming a second source of truth.
``rejection``
    A sentence that could not be mapped to any parameter (ADR-0016).  It carries
    the current parameter set unchanged and the sentence plus the reason, and it
    exists so refusals can be replayed and counted — "how often is this family
    asked for something it cannot express" is a fact about the log, not about a
    side table.  It is *not* a change: undo never reaches past it (see
    `_applied_changes`).

Undo and redo are *changes* whose ``reverts_sequence`` names the line they
reverse.  There is no undo stack anywhere: the stack is recovered by replaying
the log (see `undo_target` / `redo_target`), which is the whole point of
ADR-0015 — undo is a consequence of the log, not a parallel mechanism that can
disagree with it.
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.errors import DerivationFailure, ErrorKind

SCHEMA_VERSION = 2

# -- one writer per record (P0-3) -------------------------------------------
#
# A line's `sequence` is derived by counting the lines already in the file, and
# the line itself is written later, after its geometry exists.  Without a lock
# two writers can both read "1 line so far" and both claim sequence 2 — which the
# log cannot represent and `_applied_changes` silently collapses (its dict is
# keyed on `sequence`), so undo/redo and replay go wrong without an error.
#
# ADR-0008 makes "two channels edit almost at once" a normal case and ADR-0009
# allows the engine to hold only one design, so serialising per record is not a
# compromise: it is the shape the system already assumes.  One lock per record,
# not one global lock, so two RFQs stay independent.
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def record_lock(path: Path) -> threading.RLock:
    """The mutex for one record's write path, created on first use.

    Held across `read_changes → prepare_change → derive → append_entry`, because
    splitting it would let the sequence be read and the line be written against
    different versions of the file.  Re-entrant so `append_entry` can take it
    itself and protect callers that do not hold it (a script, a test, a repair).
    """
    key = str(Path(path).resolve())
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
        return lock


# -- source channels (ADR-0008: two editing channels, one record) -----------

SOURCE_TEMPLATE_SELECTED = "template_selected"
SOURCE_DIRECT_EDIT = "direct_edit"
SOURCE_NL = "nl"
SOURCE_UNDO = "undo"
SOURCE_REDO = "redo"
SOURCE_MILESTONE = "milestone"

#: The channels a *user action* may claim.  Anything else is a bug in the caller,
#: not a new kind of edit, so it is refused rather than recorded.
USER_SOURCES = (SOURCE_DIRECT_EDIT, SOURCE_NL)

#: Human wording for each channel, so the history panel quotes the log rather
#: than inventing its own vocabulary (ADR-0019: copy is assembled by
#: deterministic code).
CHANNEL_LABELS = {
    SOURCE_TEMPLATE_SELECTED: "模板默认",
    SOURCE_DIRECT_EDIT: "直接编辑",
    SOURCE_NL: "NL",
    SOURCE_UNDO: "撤销",
    SOURCE_REDO: "重做",
    SOURCE_MILESTONE: "方案分界",
}

# -- line kinds -------------------------------------------------------------

KIND_CHANGE = "change"
KIND_MILESTONE = "milestone"
KIND_REJECTION = "rejection"

#: Kinds that carry a parameter change.  Anything else is appended for its own
#: sake and must be invisible to undo/redo — a refusal that changed no value is
#: not something "undo" can reverse.
CHANGE_KINDS = (KIND_CHANGE,)


def channel_label(source: str) -> str:
    """Never fails: an unknown channel is shown verbatim, not hidden."""
    return CHANNEL_LABELS.get(source, source)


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
    kind: str = KIND_CHANGE
    #: The line this one reverses (undo → the change, redo → the undo).
    reverts_sequence: int | None = None
    #: Only on `kind == "milestone"`: the name the user gave the option.
    milestone: str | None = None
    #: Only when the line came from adopting a DFM fix suggestion (ADR-0007).
    #: Which violation, and which parameter — enough to answer "why did this
    #: change?" without re-running the check on an old revision.
    dfm_fix: dict[str, str] | None = None
    #: Only when the line came from a confirmed NL mapping (ADR-0019): the
    #: sentence the user wrote, verbatim.  Stored so "why is this wall 3 mm" can
    #: be answered from the record alone — the request that motivated the change
    #: is part of what the change *means*.
    nl_request: dict[str, str] | None = None
    #: Only on `kind == "rejection"` (ADR-0016): why the sentence could not be
    #: mapped, and which parameters the template offered instead.  The design is
    #: deliberately absent — the line carries the parameter set it did not change.
    rejection: dict[str, Any] | None = None

    @property
    def is_milestone(self) -> bool:
        return self.kind == KIND_MILESTONE

    @property
    def is_rejection(self) -> bool:
        return self.kind == KIND_REJECTION

    @property
    def is_change(self) -> bool:
        """A line that moved (or set) parameters — the only kind undo can reach."""
        return self.kind in CHANGE_KINDS

    @property
    def mass_g(self) -> float | None:
        return self.quality.get("mass_g")

    def as_dict(self) -> dict[str, Any]:
        """The record's own vocabulary, for the API and the history panel."""
        return {
            "sequence": self.sequence,
            "recorded_at": self.at,
            "kind": self.kind,
            "source_channel": self.source,
            "channel_label": channel_label(self.source),
            "template": {"id": self.template_id, "version": self.template_version},
            "engine_version": self.engine_version,
            "changed": self.changed,
            "parameters": self.parameters,
            "quality": self.quality,
            "reverts_sequence": self.reverts_sequence,
            "milestone_label": self.milestone,
            "dfm_fix": self.dfm_fix,
            "nl_request": self.nl_request,
            "rejection": self.rejection,
        }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def start_record(
    path: Path,
    *,
    template_id: str,
    parameters: dict[str, str],
    engine_version: str,
    template_version: str,
    source: str = SOURCE_TEMPLATE_SELECTED,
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


def prepare_change(
    path: Path,
    *,
    template_id: str,
    template_version: str,
    engine_version: str,
    parameters: dict[str, str],
    changed: dict[str, str],
    source: str,
    quality: dict[str, Any] | None = None,
    kind: str = KIND_CHANGE,
    reverts_sequence: int | None = None,
    milestone: str | None = None,
    dfm_fix: dict[str, str] | None = None,
    nl_request: dict[str, str] | None = None,
    rejection: dict[str, Any] | None = None,
) -> ChangeEntry:
    """Build the line that *would* be appended, without writing it.

    Separated from `append_entry` so a caller can derive geometry from the
    prospective state first and only then append — a line in the record must
    never describe a design that was never built.
    """
    return ChangeEntry(
        sequence=_next_sequence(path),
        at=_now(),
        source=source,
        template_id=template_id,
        template_version=template_version,
        engine_version=engine_version,
        parameters=dict(parameters),
        changed=dict(changed),
        quality=dict(quality or {}),
        kind=kind,
        reverts_sequence=reverts_sequence,
        milestone=milestone,
        dfm_fix=dict(dfm_fix) if dfm_fix else None,
        nl_request=dict(nl_request) if nl_request else None,
        rejection=dict(rejection) if rejection else None,
    )


def append_entry(path: Path, entry: ChangeEntry) -> ChangeEntry:
    """Append one already-built line.

    The write is a single `O_APPEND` write of one newline-terminated line, so a
    concurrent reader never sees a half line.  Nothing else in the file is
    touched, which is what makes the prefix-immutability property hold.

    The line's `sequence` is re-checked against the file just before writing, and
    a mismatch is refused rather than written.  A duplicate sequence is the one
    corruption this format cannot survive — `_applied_changes` keys on it, so a
    collision makes a change vanish from the undo stack and silently takes both
    lines out on undo — and it used to be produced purely by two writers reading
    the same file (P0-3).  Refusing makes that a loud failure instead of a quiet
    one; with the record lock held it should never be reachable.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(_entry_to_json(entry), ensure_ascii=False, sort_keys=False) + "\n"

    with record_lock(path):
        expected = _next_sequence(path)
        if entry.sequence != expected:
            raise DerivationFailure(
                kind=ErrorKind.CONFLICT,
                message=(
                    f"意图记录已经写到第 {expected - 1} 行,这一行却声称自己是"
                    f"第 {entry.sequence} 行:同一版本号不能出现两次"
                ),
                detail="编号由记录自身的行数决定;重复编号会让撤销与回放悄悄错位。",
                fields={"sequence": str(entry.sequence), "expected": str(expected)},
            )
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        try:
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)
    return entry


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
    kind: str = KIND_CHANGE,
    reverts_sequence: int | None = None,
    milestone: str | None = None,
    dfm_fix: dict[str, str] | None = None,
    nl_request: dict[str, str] | None = None,
    rejection: dict[str, Any] | None = None,
) -> ChangeEntry:
    """Append one change line, creating the file if needed.

    The number is read and the line is written under the record's own lock, so
    two callers that arrive together get 2 and 3 rather than 2 and 2 (P0-3).
    A caller that already holds the lock — the HTTP write path, which has to keep
    the *derivation* inside it too — pays nothing for this: the lock is
    re-entrant.
    """
    with record_lock(path):
        return append_entry(
            path,
            prepare_change(
                path,
                template_id=template_id,
                template_version=template_version,
                engine_version=engine_version,
                parameters=parameters,
                changed=changed,
                source=source,
                quality=quality,
                kind=kind,
                reverts_sequence=reverts_sequence,
                milestone=milestone,
                dfm_fix=dfm_fix,
                nl_request=nl_request,
                rejection=rejection,
            ),
        )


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
    """The design state at `upto` (1-based line number), default the last line.

    Replay is *from the top*: the state at a position is the full parameter set
    that line recorded, which is itself the result of every line before it.  No
    separate state table exists to disagree with (ADR-0015/0023).
    """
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


# -- undo / redo, recovered from the log -----------------------------------
#
# The "stacks" below are not stored anywhere; they are recomputed from the
# record every time.  That is deliberate: a stored stack would be a second
# source of truth that could drift from the log after a crash.


def undo_target(entries: list[ChangeEntry]) -> ChangeEntry | None:
    """The change an undo would reverse, or None when there is nothing to undo.

    The template's defaults line is not undoable — there is no earlier state to
    return to, and "undo the template" is not a user-level action.
    """
    applied = _applied_changes(entries)
    return applied[-1] if applied else None


def redo_target(entries: list[ChangeEntry]) -> ChangeEntry | None:
    """The change a redo would re-apply, or None when nothing was undone."""
    undone = _undone_changes(entries)
    return undone[-1][0] if undone else None


def redo_anchor(entries: list[ChangeEntry]) -> int | None:
    """The undo line a redo would answer, so the redo line can name it."""
    undone = _undone_changes(entries)
    return undone[-1][1] if undone else None


def reverse_of(entry: ChangeEntry, entries: list[ChangeEntry]) -> dict[str, str]:
    """The parameter values that undo `entry`: what each key was just before it.

    Every line records the full parameter set after it, so "just before" is the
    previous line's parameters — no separate diff chain to reconstruct.
    """
    before = entries[entry.sequence - 2] if entry.sequence >= 2 else None
    if before is None:
        return {}
    return {
        name: before.parameters[name]
        for name in entry.changed
        if name in before.parameters
    }


def _applied_changes(entries: list[ChangeEntry]) -> list[ChangeEntry]:
    by_sequence = {entry.sequence: entry for entry in entries}
    applied: list[int] = []
    undone: list[int] = []

    for entry in entries:
        if not entry.is_change:
            continue  # a marker or a refusal is not a change; undo/redo unaffected
        if entry.source == SOURCE_UNDO:
            target = entry.reverts_sequence
            if target in applied:
                applied.remove(target)
                undone.append(target)
        elif entry.source == SOURCE_REDO:
            undo_line = by_sequence.get(entry.reverts_sequence or -1)
            target = undo_line.reverts_sequence if undo_line else None
            if target in undone:
                undone.remove(target)
                applied.append(target)
        elif entry.source != SOURCE_TEMPLATE_SELECTED:
            applied.append(entry.sequence)
            undone.clear()  # a new change discards the redo path

    return [by_sequence[sequence] for sequence in applied if sequence in by_sequence]


def _undone_changes(entries: list[ChangeEntry]) -> list[tuple[ChangeEntry, int]]:
    """Changes undone and still redoable, paired with the undo line that undid them."""
    by_sequence = {entry.sequence: entry for entry in entries}
    undone: list[tuple[int, int]] = []

    for entry in entries:
        if not entry.is_change:
            continue
        if entry.source == SOURCE_UNDO:
            target = entry.reverts_sequence
            if target is not None and all(target != sequence for sequence, _ in undone):
                undone.append((target, entry.sequence))
        elif entry.source == SOURCE_REDO:
            undo_line = by_sequence.get(entry.reverts_sequence or -1)
            target = undo_line.reverts_sequence if undo_line else None
            undone = [(s, u) for s, u in undone if s != target]
        elif entry.source != SOURCE_TEMPLATE_SELECTED:
            undone.clear()

    return [(by_sequence[sequence], undo) for sequence, undo in undone if sequence in by_sequence]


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
        "kind": entry.kind,
        "source_channel": entry.source,
        "template": {"id": entry.template_id, "version": entry.template_version},
        "engine_version": entry.engine_version,
        "parameters": entry.parameters,
        "changed": entry.changed,
        "quality": entry.quality,
        "reverts_sequence": entry.reverts_sequence,
        "milestone": entry.milestone,
        "dfm_fix": entry.dfm_fix,
        "nl_request": entry.nl_request,
        "rejection": entry.rejection,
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
            # Lines written before these fields existed are plain changes; the
            # defaults keep an old RFQ replayable instead of unreadable.
            kind=payload.get("kind") or KIND_CHANGE,
            reverts_sequence=payload.get("reverts_sequence"),
            milestone=payload.get("milestone"),
            dfm_fix=payload.get("dfm_fix"),
            nl_request=payload.get("nl_request"),
            rejection=payload.get("rejection"),
        )
    except (KeyError, TypeError) as exc:
        raise DerivationFailure(
            kind=ErrorKind.CORRUPT_RECORD,
            message=f"意图记录第 {number} 行缺少必要字段",
            detail=f"{exc!r}",
        ) from exc
