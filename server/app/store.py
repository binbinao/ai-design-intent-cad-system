"""The record store: one RFQ directory holding a container file and a log.

For the skeleton an RFQ is a directory under `DATA_DIR`: `rfq.json` is the
commercial container (ADR-0024) and `intent.jsonl` is the design (ADR-0023).
The derived files are disposable projections of the log, named by the record
line they came from.

Nothing here is a database.  If derivation ever gets too slow to replay from the
top, ADR-0023 allows a cache on top — but the record stays the truth.

The one rule that is enforced here rather than merely documented is ADR-0025:
a container references exactly one record.  Re-pointing it at a *different*
record is refused, because the alternative — the RFQ quietly following a new
design — would sever the link between what the customer asked for and what was
built, which is the whole reason the two documents are separate.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path

from app import intent
from app import rfq as rfq_doc
from app.errors import DerivationFailure, ErrorKind
from app.rfq import Customer, IntentRecordRef, Material, Rfq, UnmetRequirement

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

    def create(
        self,
        template_id: str,
        material: Material,
        *,
        customer: Customer | None = None,
    ) -> RecordPaths:
        """Make the container; the caller then writes the first log line."""
        record_id = hashlib.sha256(
            f"{template_id}:{rfq_doc.now()}:{_now_nonce()}".encode()
        ).hexdigest()[:12]
        paths = RecordPaths(record_id=record_id, directory=self.root / record_id)
        paths.derived_dir.mkdir(parents=True, exist_ok=False)
        _write_rfq(
            paths,
            Rfq(
                rfq_id=record_id,
                created_at=rfq_doc.now(),
                customer=customer or Customer(name=""),
                material=material,
                intent_record=IntentRecordRef(id=record_id),
            ),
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

    # -- the container ----------------------------------------------------

    def rfq(self, paths: RecordPaths) -> Rfq:
        """Read the container, accepting the shape it had before it was one."""
        if not paths.meta_file.is_file():
            raise DerivationFailure(
                kind=ErrorKind.CORRUPT_RECORD,
                message=f"找不到这个 RFQ 的容器文件:{paths.record_id}",
            )
        try:
            payload = json.loads(paths.meta_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise DerivationFailure(
                kind=ErrorKind.CORRUPT_RECORD,
                message=f"RFQ 容器文件不是合法 JSON:{paths.record_id}",
                detail=str(exc),
            ) from exc
        return Rfq.from_json(payload, rfq_id=paths.record_id)

    def update_customer(
        self,
        paths: RecordPaths,
        *,
        name: str | None = None,
        contact: str | None = None,
        note: str | None = None,
    ) -> Rfq:
        """Replace the customer fields that were supplied.

        Deliberately touches only `rfq.json`: a commercial edit is not a design
        change, so it must not append to — or rewrite — the change log.

        The read-merge-write runs under the record's write lock.  Two container
        edits that arrive together (a customer note and an unmet requirement are
        the common pair) would otherwise both read the file and the later write
        would silently discard the earlier field.
        """
        with intent.record_lock(paths.intent_file):
            current = self.rfq(paths)
            merged = Customer(
                name=current.customer.name if name is None else name,
                contact=current.customer.contact if contact is None else contact,
                note=current.customer.note if note is None else note,
            )
            updated = replace(current, customer=merged)
            _write_rfq(paths, updated)
            return updated

    def update_material(self, paths: RecordPaths, material: Material) -> Rfq:
        """Replace the RFQ's material, touching only `rfq.json`.

        Swapping the material is not a design change (ADR-0024): the geometry is
        the same, so the change log is deliberately left alone.  The *next*
        derivation records the density it used in the quality attributes it
        writes (ADR-0018/0023), which is what keeps an older line's mass
        reproducible after the material moves on.
        """
        with intent.record_lock(paths.intent_file):
            current = self.rfq(paths)
            updated = replace(current, material=material)
            _write_rfq(paths, updated)
            return updated

    def add_unmet_requirement(
        self,
        paths: RecordPaths,
        *,
        text: str,
        reason: str,
        reason_code: str = "",
        source: str = "",
        template_id: str = "",
    ) -> Rfq:
        """Collect a requirement the template could not express (ADR-0016).

        Stored on the RFQ because it is part of the answer to the customer, and
        it changed no parameter — so it is not a line in the design's history.

        Repeats are recorded again, not merged.  The same sentence asked twice is
        two data points about how much that feature is wanted, and deciding that
        the second one "is the same" would silently throw away a request — which
        is the failure ADR-0016 exists to prevent.

        Appended under the record's write lock, so two sentences (or a sentence
        and a customer edit) arriving together cannot lose one another.
        """
        with intent.record_lock(paths.intent_file):
            current = self.rfq(paths)
            updated = replace(
                current,
                unmet_requirements=current.unmet_requirements
                + (
                    UnmetRequirement(
                        text=text,
                        reason=reason,
                        recorded_at=rfq_doc.now(),
                        reason_code=reason_code,
                        source=source,
                        template_id=template_id,
                    ),
                ),
            )
            _write_rfq(paths, updated)
            return updated

    def attach_intent_record(self, paths: RecordPaths, record_id: str) -> Rfq:
        """Point the container at `record_id` — allowed only if it already does.

        Re-stating the existing link is a no-op so a retried request is not an
        error; naming a different record is refused with both ids in `fields`,
        because the user has to be told which design this RFQ already holds.
        """
        current = self.rfq(paths)
        if current.intent_record.id == record_id:
            return current
        raise DerivationFailure(
            kind=ErrorKind.CONFLICT,
            message=(
                f"这个 RFQ 已经关联了一条意图记录({current.intent_record.id}),"
                "不能再关联第二条。"
            ),
            detail=(
                "MVP 中一个 RFQ 只有一条设计历史线(ADR-0025)。"
                "要改设计,请在这条历史线上继续修改。"
            ),
            fields={
                "rfq_id": paths.record_id,
                "current_record_id": current.intent_record.id,
                "requested_record_id": record_id,
            },
        )

    # -- the design ------------------------------------------------------

    def latest_revision(self, paths: RecordPaths) -> int:
        entries = intent.read_changes(paths.intent_file)
        return entries[-1].sequence

    def unmet_requirements(self) -> list[tuple[str, UnmetRequirement]]:
        """Every RFQ's unmet requirements, as (rfq_id, requirement) pairs.

        A report, not a query: the directory is walked rather than indexed, since
        the MVP has no database and the file *is* the truth (ADR-0023/0024).

        A directory that cannot be read is skipped instead of failing the whole
        report — one half-written `rfq.json` must not hide every other RFQ's
        evidence.  Anything skipped is a corrupt record, which its own RFQ read
        reports when someone opens it; that is the right place to notice it.
        """
        if not self.root.is_dir():
            return []
        collected: list[tuple[str, UnmetRequirement]] = []
        for directory in sorted(self.root.iterdir()):
            if not directory.is_dir():
                continue
            paths = RecordPaths(record_id=directory.name, directory=directory)
            try:
                document = self.rfq(paths)
            except DerivationFailure:
                continue
            for requirement in document.unmet_requirements:
                collected.append((document.rfq_id, requirement))
        return collected


def _write_rfq(paths: RecordPaths, document: Rfq) -> None:
    """Write the container as strict JSON, atomically.

    Two properties matter here.  `allow_nan=False` is the last line of defence
    behind the density check (P1-4): `Infinity` and `NaN` are Python's own
    extension, not JSON, and a file containing one cannot be read by the
    contract's other consumers.  And the write goes to a sibling temp file which
    then replaces the target, so a reader (or a crash) never sees a half-written
    container.
    """
    paths.directory.mkdir(parents=True, exist_ok=True)
    try:
        text = json.dumps(document.as_dict(), indent=2, ensure_ascii=False, allow_nan=False)
    except ValueError as exc:
        raise DerivationFailure(
            kind=ErrorKind.INVALID_PARAMETERS,
            message="RFQ 里有一个不是有限数的数值,无法写成合法 JSON",
            detail=str(exc),
            fields={"file": str(paths.meta_file)},
        ) from exc
    staged = paths.meta_file.with_suffix(".json.tmp")
    staged.write_text(text, encoding="utf-8")
    os.replace(staged, paths.meta_file)


def _now_nonce() -> str:
    return str(time.time_ns())
