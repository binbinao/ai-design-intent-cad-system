"""The record store: one intent record per RFQ, on disk, as JSON Lines.

For the skeleton an RFQ is just a directory under `DATA_DIR`; the intent record
inside it is the design (ADR-0023) and the derived files are disposable
projections of it, named by the record line they came from.

Nothing here is a database.  If derivation ever gets too slow to replay from the
top, ADR-0023 allows a cache on top — but the record stays the truth.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from app import intent
from app.errors import DerivationFailure, ErrorKind

_ID_SAFE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")


@dataclass(frozen=True)
class RecordPaths:
    record_id: str
    directory: Path

    @property
    def intent_file(self) -> Path:
        return self.directory / "intent.jsonl"

    @property
    def derived_dir(self) -> Path:
        return self.directory / "derived"

    @property
    def meta_file(self) -> Path:
        return self.directory / "rfq.json"

    def glb_for(self, revision: int) -> Path:
        return self.derived_dir / f"design-{revision:04d}.glb"

    def step_for(self, revision: int) -> Path:
        return self.derived_dir / f"design-{revision:04d}.step"


class RecordStore:
    def __init__(self, root: Path):
        self.root = root

    def create(self, template_id: str, material: dict[str, object]) -> RecordPaths:
        record_id = hashlib.sha256(
            f"{template_id}:{_now_nonce()}".encode()
        ).hexdigest()[:12]
        paths = RecordPaths(record_id=record_id, directory=self.root / record_id)
        paths.derived_dir.mkdir(parents=True, exist_ok=False)
        paths.meta_file.write_text(
            json.dumps({"record_id": record_id, "template_id": template_id, "material": material},
                       indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return paths

    def get(self, record_id: str) -> RecordPaths:
        if not _ID_SAFE.match(record_id or ""):
            raise DerivationFailure(
                kind=ErrorKind.CORRUPT_RECORD,
                message=f"记录编号非法:{record_id!r}",
            )
        directory = self.root / record_id
        if not (directory / "intent.jsonl").is_file():
            raise DerivationFailure(
                kind=ErrorKind.CORRUPT_RECORD,
                message=f"找不到这条意图记录:{record_id}",
            )
        return RecordPaths(record_id=record_id, directory=directory)

    def material_of(self, paths: RecordPaths) -> dict[str, object]:
        payload = json.loads(paths.meta_file.read_text(encoding="utf-8"))
        return dict(payload.get("material") or {})

    def latest_revision(self, paths: RecordPaths) -> int:
        entries = intent.read_changes(paths.intent_file)
        return entries[-1].sequence


def _now_nonce() -> str:
    import time

    return str(time.time_ns())
