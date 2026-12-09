"""HTTP application: the browser's only door to the deriver.

The rules this layer enforces are the ticket's guardrails, expressed where they
are observable:

* a failed derivation answers with the failure's `kind` and message, and the
  revision it would have produced gets no GLB — there is nothing to fall back
  to, so the UI cannot show stale geometry even by accident;
* a rejected parameter change is not appended to the intent record, because a
  change that never produced a design is not part of the design's history;
* the engine is checked at startup and every request that needs it fails loudly
  with 503 if `SOLIDCRAFT_CLI` is unusable.

And the history rules, which are what ticket #5 adds:

* every change is appended *after* its geometry exists, so the record never
  needs a line rewritten — the file is byte-prefix stable across the whole
  session (`test_the_record_is_only_ever_appended_to_across_a_whole_session`);
* undo and redo are themselves appended changes naming the line they reverse;
  the undo stack is recovered from the log, never stored beside it;
* a milestone is a line with no parameter change, so marking a design option
  never disturbs replay, undo or redo.
"""

from __future__ import annotations

import csv
import functools
import io
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import dfm, intent, nlmap, parameters, record_tier
from app import materials as materials_module
from app.deliverable import build
from app.deriver import derive, derive_entry, derive_parameters, material_for
from app.errors import DerivationFailure, ErrorKind
from app.materials import table as materials_table
from app.rfq import Customer, Material, Rfq
from app.settings import Settings
from app.store import RecordPaths, RecordStore
from app.template import Template, load_template

#: The MVP's starting material.  Resolved through the built-in table rather than
#: written out here, so a newly created RFQ cannot quote a density the table
#: would disagree with (ADR-0018: the table is the one place a looked-up density
#: comes from, and its provenance is the table's).
DEFAULT_MATERIAL = materials_module.resolve_material("PA66-GF30", None)

_STATUS_BY_KIND = {
    ErrorKind.ENGINE_UNCONFIGURED: 503,
    ErrorKind.ENGINE_UNAVAILABLE: 502,
    ErrorKind.TIMEOUT: 504,
    ErrorKind.INVALID_PARAMETERS: 422,
    ErrorKind.INVALID_GEOMETRY: 422,
    ErrorKind.UNSUPPORTED: 422,
    ErrorKind.UNKNOWN_COMMAND: 500,
    ErrorKind.CORRUPT_RECORD: 404,
    ErrorKind.TEMPLATE_NOT_FOUND: 404,
    ErrorKind.EXPORT_FAILED: 500,
    ErrorKind.NOTHING_TO_UNDO: 409,
    ErrorKind.CONFLICT: 409,
    # Not a refusal: the sentence was fine, the system has no model wired up.
    # 503 because it is a deployment fault, not something the user can fix by
    # rewording.
    ErrorKind.NL_MAPPER_UNCONFIGURED: 503,
}

#: How a channel is spelled on the `/changes` payload.  The record keeps the
#: token (ADR-0023: it is a stable field, not prose); the label is derived where
#: it is shown, so adding a channel never rewrites history.  Unknown tokens fall
#: back to themselves rather than being refused — a history line written by an
#: older build must still render.
#:
#: `intent.CHANNEL_LABELS` says the same thing in the module that owns the
#: record, and is what the history panel reads (`channel_label`).  The wording of
#: the default line differs by one character (「模板默认值」 here, 「模板默认」 there)
#: and both are kept: each panel was built against its own key, and quietly
#: changing either would rewrite copy a test pins.  The *tokens* come from
#: `intent`, so one channel cannot be spelled two ways inside this file.
_SOURCE_LABELS = {
    intent.SOURCE_TEMPLATE_SELECTED: "模板默认值",
    intent.SOURCE_DIRECT_EDIT: "直接编辑",
    intent.SOURCE_NL: "自然语言",
}

#: The channels a change may claim to come from.  Deliberately a closed set:
#: a record whose provenance is "whatever the browser felt like" cannot answer
#: "was this spoken or typed?".
#:
#: `natural_language` is accepted as an alias for `nl` because the two tickets
#: that touch this channel were written in parallel and each picked a spelling.
#: It is normalised on write, so the record only ever contains one token per
#: channel (`intent.SOURCE_NL`) and history stays queryable.  The label the UI
#: reads comes from `intent.channel_label`, so the wording is spelled once, in
#: the module that owns the record (ADR-0019/0023).
_CHANNEL_ALIASES = {"natural_language": intent.SOURCE_NL}

_ENGINE_CHECKED: dict[str, str] = {}


def _exclusive_write(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Serialise one record's write path: read → prepare → derive → append.

    A line's `sequence` is computed from the lines already in the file and the
    line is appended only after its geometry exists, so two writers that
    interleave both read the same file and both claim the same number.  ADR-0008
    treats "two channels editing almost at once" as a normal case, and ADR-0009
    already limits the engine to one design, so one lock per record is the shape
    the system assumes rather than a new constraint.

    The lock is taken on the record the request names, so two RFQs stay
    independent.  Re-entrant, so the helpers below may take it again if they ever
    need to be called directly.
    """

    @functools.wraps(handler)
    def guarded(*args: Any, **kwargs: Any) -> Any:
        # `record_id` on the design routes, `rfq_id` on the commercial one: the
        # two documents share one directory, so they share one lock.
        record_id = kwargs.get("record_id") or kwargs.get("rfq_id")
        if not isinstance(record_id, str) and args and isinstance(args[0], str):
            record_id = args[0]
        if not isinstance(record_id, str):
            return handler(*args, **kwargs)
        paths = _store(get_settings()).get(record_id)
        with intent.record_lock(paths.intent_file):
            return handler(*args, **kwargs)

    return guarded


def get_settings() -> Settings:
    """Resolved once per process; tests replace this."""
    cached = getattr(get_settings, "_cached", None)
    if cached is None:
        cached = Settings.from_env()
        setattr(get_settings, "_cached", cached)
    return cached


class CreateRecordRequest(BaseModel):
    template_id: str


class CustomerFields(BaseModel):
    name: str = ""
    contact: str = ""
    note: str = ""


class CreateRfqRequest(BaseModel):
    template_id: str
    customer: CustomerFields | None = None


class CustomerPatchRequest(BaseModel):
    """Only the fields that are present change; a partial edit stays partial."""

    name: str | None = None
    contact: str | None = None
    note: str | None = None


class AttachIntentRecordRequest(BaseModel):
    record_id: str


class MaterialRequest(BaseModel):
    """A free-text grade, and a density only when the user is supplying one.

    The presence of `density_g_cm3` is itself meaningful, which is why this model
    distinguishes "absent" from "present and null" (see the route).  Absent means
    "look it up, and ask me if you cannot"; present means "this is my answer",
    and `null` is a legitimate answer: the grade is confirmed but its density is
    not yet.  ADR-0018 allows that state — it just switches every weight output
    off rather than filling in a guessed number.
    """

    grade: str
    density_g_cm3: float | None = None


class UnmetRequirementRequest(BaseModel):
    text: str = Field(min_length=1)
    reason: str = ""


class ParameterChangeRequest(BaseModel):
    changes: dict[str, str] = Field(min_length=1)
    source_channel: str = intent.SOURCE_DIRECT_EDIT
    #: The revision the panel was showing when the user typed.  Optional: a
    #: caller that does not claim to have seen a specific revision cannot be
    #: in conflict with what it never saw.
    base_revision: int | None = None


class MilestoneRequest(BaseModel):
    label: str


class NlPreviewRequest(BaseModel):
    """One Chinese sentence, to be interpreted but not applied (ADR-0019).

    There is no `changes` here on purpose: the caller has not seen the mapping
    yet, so it cannot name the parameters.  A preview that accepted a change set
    would be a second way to write, which is exactly what the confirm step is for.
    """

    sentence: str = Field(min_length=1)


class NlApplyRequest(BaseModel):
    """The sentence, plus the change set the user actually saw and confirmed.

    The changes travel back from the preview rather than being re-derived here:
    re-running the mapper would risk applying an interpretation nobody read
    (the same rule the DFM fix door follows).  `base_revision` lets the server
    report what arrived while the confirmation sat on screen (ADR-0008).
    """

    sentence: str = Field(min_length=1)
    changes: dict[str, str] = Field(min_length=1)
    base_revision: int | None = None


class NlRejectRequest(BaseModel):
    """A sentence the preview could not map, offered for recording (ADR-0016).

    Only the sentence: the reason is re-derived server-side from the same seam,
    so a caller cannot store a refusal the system never made.
    """

    sentence: str = Field(min_length=1)


class AdoptFixRequest(BaseModel):
    """Adopting one suggestion: the change, and which line it came from.

    The parameters travel with the request rather than being looked up from the
    previous response, because the record may have grown since the suggestion was
    shown — and a suggestion computed against revision N must not be silently
    applied to revision N+3.  `base_revision` is how that is noticed.
    """

    changes: dict[str, str] = Field(min_length=1)
    violation_id: str = ""
    base_revision: int | None = None


def create_app() -> FastAPI:
    app = FastAPI(title="AI design-intent CAD system", version="0.1.0")

    @app.exception_handler(DerivationFailure)
    async def _derivation_failure(_request: Request, failure: DerivationFailure):
        return JSONResponse(
            status_code=_STATUS_BY_KIND.get(failure.kind, 500),
            content={"failure": failure.as_dict},
        )

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        settings = get_settings()
        _ensure_engine(settings)
        return {"status": "ok", "engine_version": settings.solidcraft_version}

    @app.get("/api/templates")
    def list_templates() -> dict[str, Any]:
        settings = get_settings()
        _ensure_engine(settings)
        return {"templates": [_describe(path) for path in _template_dirs(settings)]}

    @app.get("/api/templates/{template_id}")
    def one_template(template_id: str) -> dict[str, Any]:
        settings = get_settings()
        return _describe(_template_dir(settings, template_id))

    @app.post("/api/records", status_code=201)
    def create_record(request: CreateRecordRequest) -> dict[str, Any]:
        """Create the RFQ container and its one design, then derive revision 1.

        Answers with the *design* payload, which is the shape this route has
        always had; `POST /api/rfqs` is the same creation seen as a container.
        """
        settings = get_settings()
        paths, derivation, template = _create(
            settings=settings, template_id=request.template_id, customer=None
        )
        entries = intent.read_changes(paths.intent_file)
        return _record_payload(
            paths, derivation, template, entries[-1].sequence, entries=entries
        )

    @app.post("/api/rfqs", status_code=201)
    def create_rfq(request: CreateRfqRequest) -> dict[str, Any]:
        customer = None
        if request.customer is not None:
            customer = _customer_from(request.customer)
        settings = get_settings()
        paths, _derivation, _template = _create(
            settings=settings, template_id=request.template_id, customer=customer
        )
        return _rfq_payload(paths, _store(settings).rfq(paths))

    # -- the commercial layer: reads and writes that touch no geometry ----

    @app.get("/api/rfqs/{rfq_id}")
    def read_rfq(rfq_id: str) -> dict[str, Any]:
        settings = get_settings()
        store = _store(settings)
        paths = store.get(rfq_id)
        return _rfq_payload(paths, store.rfq(paths))

    @app.patch("/api/rfqs/{rfq_id}/customer")
    @_exclusive_write
    def edit_customer(rfq_id: str, request: CustomerPatchRequest) -> dict[str, Any]:
        settings = get_settings()
        store = _store(settings)
        paths = store.get(rfq_id)
        store.update_customer(
            paths, name=request.name, contact=request.contact, note=request.note
        )
        return _rfq_payload(paths, store.rfq(paths))

    @app.post("/api/rfqs/{rfq_id}/intent-record")
    @_exclusive_write
    def attach_intent_record(
        rfq_id: str, request: AttachIntentRecordRequest
    ) -> dict[str, Any]:
        settings = get_settings()
        store = _store(settings)
        paths = store.get(rfq_id)
        store.attach_intent_record(paths, request.record_id)
        return _rfq_payload(paths, store.rfq(paths))

    @app.get("/api/materials")
    def materials() -> dict[str, Any]:
        """The built-in density table, with each row's provenance (ADR-0018).

        Public and engine-free: it is a static asset, and the material form has
        to be able to show "these are the grades we can look up" before the user
        types anything.
        """
        return {
            "materials": materials_table(),
            "sources": materials_module.SOURCE_LABELS,
        }

    @app.put("/api/rfqs/{rfq_id}/material")
    @_exclusive_write
    def set_material(rfq_id: str, request: MaterialRequest) -> dict[str, Any]:
        """Record the material this RFQ quotes, and re-weigh the BOM.

        Two rules meet here.  ADR-0018: the grade is free text, the density comes
        from the built-in table, and a grade the table does not know is refused
        until the user supplies the density — the system never guesses one.
        ADR-0024: the material belongs to the RFQ, so this writes `rfq.json` and
        appends nothing to the change log.  Swapping the material is not a change
        of *design*.

        Nothing is built and nothing is exported.  The volume and envelope are
        facts about geometry that did not move, so they come from the build that
        exists; only the mass is recomputed (`volume × density`).  Deriving here
        used to write `design-{head}.glb`, and when the head was a record-tier
        change — a line that has no build of its own — that named a build the
        record never made, giving one revision two different volumes and a
        deliverable whose report disagreed with its STEP (P0-2).
        """
        settings = get_settings()
        store = _store(settings)
        paths = store.get(rfq_id)

        density = request.density_g_cm3
        if density is None and "density_g_cm3" not in request.model_fields_set:
            # Not supplied at all: look it up, and refuse if the table cannot
            # answer.  An explicit `null` means the user is telling us the grade
            # is real but its density is not confirmed yet — recorded as such,
            # with every density-derived output switched off.
            material = materials_module.resolve_material(request.grade, None)
        elif density is None:
            material = materials_module.unconfirmed_material(request.grade)
        else:
            material = materials_module.resolve_material(request.grade, density)

        entries = intent.read_changes(paths.intent_file)
        current = entries[-1]
        template = load_template(_template_dir(settings, current.template_id))
        owner = _newest_built_entry(paths, entries, up_to=current.sequence)
        if owner is None:
            raise DerivationFailure(
                kind=ErrorKind.CORRUPT_RECORD,
                message="这条记录还没有可重新计重的几何:从未建成过模型",
            )

        store.update_material(paths, material)

        derivation = _weighed_with(
            current=current,
            owner=owner,
            template=template,
            material=material,
            out_dir=paths.derived_dir,
        )
        payload = _record_payload(
            paths, derivation, template, current.sequence, entries=entries
        )
        payload["material"] = material.as_dict()
        payload["material_label"] = materials_module.source_label(material.density_source)
        payload["rfq"] = _rfq_payload(paths, store.rfq(paths))
        return payload

    @app.post("/api/rfqs/{rfq_id}/unmet-requirements", status_code=201)
    @_exclusive_write
    def record_unmet_requirement(
        rfq_id: str, request: UnmetRequirementRequest
    ) -> dict[str, Any]:
        """Collect a requirement the template could not express (ADR-0016).

        It lands on the RFQ, not in the change log: nothing about the design
        changed, and the deliverable reads it from here.
        """
        settings = get_settings()
        store = _store(settings)
        paths = store.get(rfq_id)
        store.add_unmet_requirement(paths, text=request.text, reason=request.reason)
        return _rfq_payload(paths, store.rfq(paths))

    @app.get("/api/unmet-requirements")
    def unmet_requirement_summary(format: str = "json"):
        """What this shop keeps being asked for and cannot express (ADR-0016).

        The field's second purpose, stated in the ADR: 「两个部件族各自缺什么特征」
        is the evidence template work should be prioritised from.  Answering that
        needs a view across every RFQ, not one customer's page — so requirements
        are grouped by family and, inside a family, by the sentence itself with a
        count.  Grouping is exact (the user's words, verbatim): merging near
        matches here would be the same fuzzy matching the refusal path refuses.

        `?format=csv` is the same data as a file, because a product decision is
        taken in a spreadsheet, not by reading JSON.
        """
        settings = get_settings()
        pairs = _store(settings).unmet_requirements()

        by_family: dict[str, dict[str, Any]] = {}
        rows: list[dict[str, str]] = []
        for rfq_id, requirement in pairs:
            family = requirement.template_id or "unknown"
            bucket = by_family.setdefault(
                family, {"template_id": family, "count": 0, "phrases": []}
            )
            bucket["count"] += 1
            phrase = next(
                (entry for entry in bucket["phrases"] if entry["text"] == requirement.text),
                None,
            )
            if phrase is None:
                phrase = {"text": requirement.text, "count": 0}
                bucket["phrases"].append(phrase)
            phrase["count"] += 1
            rows.append(
                {
                    "template_id": family,
                    "rfq_id": rfq_id,
                    "recorded_at": requirement.recorded_at,
                    "text": requirement.text,
                    "reason": requirement.reason,
                    "reason_code": requirement.reason_code,
                }
            )

        families = sorted(by_family.values(), key=lambda entry: entry["template_id"])
        for bucket in families:
            bucket["phrases"].sort(key=lambda entry: (-entry["count"], entry["text"]))

        if format.lower() == "csv":
            return _csv_response(rows)

        return {"total": len(pairs), "by_family": families, "items": rows}

    @app.get("/api/records/{record_id}")
    def read_record(record_id: str) -> dict[str, Any]:
        settings = get_settings()
        paths = _store(settings).get(record_id)
        entries = intent.read_changes(paths.intent_file)
        entry = entries[-1]
        template = load_template(_template_dir(settings, entry.template_id))
        derivation = _derive_head(settings, paths, template, entry, entries)
        return _record_payload(
            paths, derivation, template, entry.sequence, entries=entries
        )

    @app.post("/api/records/{record_id}/parameters")
    @_exclusive_write
    def change_parameters(record_id: str, request: ParameterChangeRequest) -> dict[str, Any]:
        settings = get_settings()
        paths = _store(settings).get(record_id)

        # One gate, not two: the alias is resolved first so `natural_language`
        # and `nl` are the same channel everywhere below, and everything that is
        # not a user-writable channel is refused with the set of names it could
        # have used.
        channel = _CHANNEL_ALIASES.get(request.source_channel, request.source_channel)
        if channel not in intent.USER_SOURCES:
            raise DerivationFailure(
                kind=ErrorKind.INVALID_PARAMETERS,
                message=(
                    f"未知的变更来源通道:{request.source_channel!r};"
                    f"可用的是:{', '.join(intent.USER_SOURCES)}"
                ),
                fields={"source_channel": request.source_channel},
            )

        entries = intent.read_changes(paths.intent_file)
        current = entries[-1]
        template = load_template(_template_dir(settings, current.template_id))

        # Checked against the template's declared ranges before the engine is
        # asked anything: a plainly impossible value is not worth a build, and
        # it must not reach the record.
        changes = parameters.validate(template, request.changes)
        revised = {**current.parameters, **changes}

        # ADR-0008: two channels write the same parameter set, the later write
        # wins, and both writes stay in the record.  "Later" is decided by the
        # server's own sequence, not by the browser's clock — the write that
        # arrives second is the one that wins.  The panel's `base_revision` is
        # only used to *notice* that something arrived in between; it never
        # changes the outcome.
        conflict = _conflict(paths.intent_file, request.base_revision, current.sequence)

        # Build first, append second. The log is append-only (ADR-0023), so a
        # change that never became geometry must not be written at all — there is
        # no "insert then delete" that keeps the history honest.
        #
        # The material comes from the RFQ, not from a constant: a change must be
        # weighed with the material this RFQ actually quotes (ADR-0024/0018).
        rfq_document = _store(settings).rfq(paths)
        entry = intent.prepare_change(
            paths.intent_file,
            template_id=template.template_id,
            template_version=template.version,
            engine_version=current.engine_version,
            parameters=revised,
            changed=changes,
            source=channel,
        )
        # The record tier's whole point (ADR-0011) is that some verdicts need no
        # geometry.  When this change is one of those, the answer is assembled
        # from the record and the template alone — no engine, no new GLB — and
        # the numbers that belong to the older build travel with it, labelled.
        derivation = _settle(
            settings,
            paths,
            template,
            entry,
            [*entries, entry],
            material=rfq_document.material,
        )
        entry = _with_quality(entry, derivation)
        intent.append_entry(paths.intent_file, entry)

        payload = _record_payload(
            paths, derivation, template, entry.sequence, entries=[*entries, entry]
        )
        payload["conflict"] = conflict
        return payload

    @app.post("/api/records/{record_id}/dfm-fixes/adopt")
    @_exclusive_write
    def adopt_fix(record_id: str, request: AdoptFixRequest) -> dict[str, Any]:
        """Apply one suggestion, as one line of history (ADR-0007).

        Mechanically this is a parameter change — the suggestion's `changes` are
        exactly what a direct edit would carry — so it goes through the same
        build-then-append path and is undoable, redoable and replayable like any
        other edit.  What makes it its own door is the bookkeeping: the line
        records which violation it came from, so the answer to "why is this wall
        3 mm now" points at a measured suggestion rather than at a hand edit.

        The suggestion is *not* re-derived here.  Recomputing it would risk
        applying a fix nobody read; instead the caller sends back the change it
        showed the user, and `base_revision` lets the response say what arrived
        in between (ADR-0008: the later write still wins).
        """
        settings = get_settings()
        paths = _store(settings).get(record_id)

        entries = intent.read_changes(paths.intent_file)
        current = entries[-1]
        template = load_template(_template_dir(settings, current.template_id))

        changes = parameters.validate(template, request.changes)
        revised = {**current.parameters, **changes}
        conflict = _conflict(paths.intent_file, request.base_revision, current.sequence)

        rfq_document = _store(settings).rfq(paths)
        entry = intent.prepare_change(
            paths.intent_file,
            template_id=template.template_id,
            template_version=template.version,
            engine_version=current.engine_version,
            parameters=revised,
            changed=changes,
            source=intent.SOURCE_DIRECT_EDIT,
            dfm_fix={
                "violation_id": request.violation_id,
                # One suggestion recommends exactly one parameter (measured:
                # the search varies one at a time), so naming it is unambiguous.
                "parameter": next(iter(changes)),
            },
        )
        derivation = _settle(
            settings,
            paths,
            template,
            entry,
            [*entries, entry],
            material=rfq_document.material,
        )
        entry = _with_quality(entry, derivation)
        intent.append_entry(paths.intent_file, entry)

        payload = _record_payload(
            paths, derivation, template, entry.sequence, entries=[*entries, entry]
        )
        payload["conflict"] = conflict
        return payload

    @app.post("/api/records/{record_id}/nl/preview")
    def preview_mapping(record_id: str, request: NlPreviewRequest) -> dict[str, Any]:
        """Interpret one sentence, and answer with what it *would* change.

        Nothing is written: this is the step that makes 「再窄一点」 safe, because
        the interpretation is a proposal the user reads before it becomes history
        (ADR-0016).  A refusal answers 200 with `outcome: "rejected"` — the
        request was understood and handled, it simply became no change; a 4xx here
        would make a perfectly normal case look like a fault.

        The mapper is only reached for a non-blank sentence: a blank one is not a
        sentence the system failed to understand, it is a missing input.
        """
        settings = get_settings()
        paths = _store(settings).get(record_id)

        sentence = request.sentence.strip()
        if not sentence:
            raise DerivationFailure(
                kind=ErrorKind.INVALID_PARAMETERS,
                message="这句话是空的,没有可映射的内容。",
                detail="用一句中文说出想改什么,例如「把壁厚改成 3mm」。",
                fields={"field": "sentence"},
            )

        entries = intent.read_changes(paths.intent_file)
        current = entries[-1]
        template = load_template(_template_dir(settings, current.template_id))

        mapping_request = nlmap.MappingRequest.from_template(
            template, current.parameters, sentence=sentence
        )
        result = nlmap.map_sentence(template, mapping_request, get_nl_mapper())
        payload = result.as_dict()
        payload["record_id"] = paths.record_id
        payload["base_revision"] = current.sequence
        return payload

    @app.post("/api/records/{record_id}/nl/apply")
    @_exclusive_write
    def apply_mapping(record_id: str, request: NlApplyRequest) -> dict[str, Any]:
        """Confirm a mapping: build it, then append it as one `nl` line.

        Mechanically the same build-then-append path as a direct edit (ADR-0023:
        a change that never became geometry must not be written).  What makes it
        its own door is the provenance: the line says `nl` and carries the sentence
        that produced it, so the answer to "why is this wall 3 mm" points at what
        the user said, not at a number nobody remembers typing.

        The change set is re-validated here even though the preview checked it —
        the record may have moved on since, and a request is not trusted to be the
        preview's own output.
        """
        settings = get_settings()
        paths = _store(settings).get(record_id)

        sentence = request.sentence.strip()
        entries = intent.read_changes(paths.intent_file)
        current = entries[-1]
        template = load_template(_template_dir(settings, current.template_id))

        changes = parameters.validate(template, request.changes)
        revised = {**current.parameters, **changes}
        conflict = _conflict(paths.intent_file, request.base_revision, current.sequence)

        rfq_document = _store(settings).rfq(paths)
        entry = intent.prepare_change(
            paths.intent_file,
            template_id=template.template_id,
            template_version=template.version,
            engine_version=current.engine_version,
            parameters=revised,
            changed=changes,
            source=intent.SOURCE_NL,
            nl_request={"sentence": sentence},
        )
        derivation = _settle(
            settings,
            paths,
            template,
            entry,
            [*entries, entry],
            material=rfq_document.material,
        )
        entry = _with_quality(entry, derivation)
        intent.append_entry(paths.intent_file, entry)

        payload = _record_payload(
            paths, derivation, template, entry.sequence, entries=[*entries, entry]
        )
        payload["sentence"] = sentence
        payload["changes_map"] = changes
        payload["conflict"] = conflict
        return payload

    @app.post("/api/records/{record_id}/nl/reject")
    @_exclusive_write
    def record_rejection(record_id: str, request: NlRejectRequest) -> dict[str, Any]:
        """Keep a sentence the template cannot express, as data (ADR-0016).

        This is the other half of the preview/confirm split.  A preview that says
        "nothing here can be changed" writes nothing; submitting the sentence
        *is* the act of asking, so the client records the refusal without a
        second question.  Two documents grow by one entry each:

        * the **RFQ** gains an unmet requirement — the user's words verbatim, the
          reason the system gave, the family that could not express it;
        * the **intent record** gains one `rejection` line, so refusals are
          replayable and countable (ADR-0015), carrying the parameter set it did
          *not* change.

        Nothing is derived and no parameter moves: the design on disk is already
        the design this sentence could not alter.  The line therefore copies the
        current quality, which is what makes replay at that position reproduce
        the same geometry (ADR-0023).

        The sentence is mapped again rather than trusted.  Recording "unmappable"
        for a sentence the system can now read would be a false entry in the
        product data; the honest answer is a conflict, plus the proposal it
        should have been confirmed as.
        """
        settings = get_settings()
        paths = _store(settings).get(record_id)

        sentence = request.sentence.strip()
        if not sentence:
            raise DerivationFailure(
                kind=ErrorKind.INVALID_PARAMETERS,
                message="这句话是空的,没有可记录的内容。",
                detail="未满足需求记的是用户的原话,空句没有可保留的信息。",
                fields={"field": "sentence"},
            )

        entries = intent.read_changes(paths.intent_file)
        current = entries[-1]
        template = load_template(_template_dir(settings, current.template_id))

        result = nlmap.map_sentence(
            template,
            nlmap.MappingRequest.from_template(
                template, current.parameters, sentence=sentence
            ),
            get_nl_mapper(),
        )
        if result.outcome != nlmap.OUTCOME_REJECTED or result.rejection is None:
            raise DerivationFailure(
                kind=ErrorKind.CONFLICT,
                message="这句话现在能映射到参数改动了,不再算作未满足需求。",
                detail="先确认它带来的改动;未满足需求只记当前模板确实做不到的话。",
                fields={"sentence": sentence, "outcome": result.outcome},
            )
        rejection = result.rejection

        store = _store(settings)
        store.add_unmet_requirement(
            paths,
            text=sentence,
            reason=rejection.message,
            reason_code=rejection.reason_code,
            source=intent.SOURCE_NL,
            template_id=template.template_id,
        )

        # Appended after the RFQ write, and with the *current* parameters: a
        # refusal is a fact about the log, and the log never learns a value the
        # design does not have.
        entry = intent.prepare_change(
            paths.intent_file,
            template_id=template.template_id,
            template_version=template.version,
            engine_version=current.engine_version,
            parameters=dict(current.parameters),
            changed={},
            source=intent.SOURCE_NL,
            quality=current.quality,
            kind=intent.KIND_REJECTION,
            nl_request={"sentence": sentence},
            rejection={
                "reason_code": rejection.reason_code,
                "message": rejection.message,
                "detail": rejection.detail,
            },
        )
        intent.append_entry(paths.intent_file, entry)

        payload = _rfq_payload(paths, store.rfq(paths))
        payload["revision"] = entry.sequence
        payload["rejection"] = {
            **rejection.as_dict,
            "sentence": sentence,
        }
        return payload

    @app.get("/api/records/{record_id}/history")
    def history(record_id: str) -> dict[str, Any]:
        settings = get_settings()
        paths = _store(settings).get(record_id)
        entries = intent.read_changes(paths.intent_file)
        undoing = intent.undo_target(entries)
        redoing = intent.redo_target(entries)
        return {
            "record_id": paths.record_id,
            "latest_revision": entries[-1].sequence,
            "can_undo": undoing is not None,
            "can_redo": redoing is not None,
            "entries": [_history_entry(entry, previous, kind_hint) for entry, previous, kind_hint in _history_pairs(entries)],
        }

    @app.get("/api/records/{record_id}/replay/{position}")
    def replay(record_id: str, position: int) -> dict[str, Any]:
        settings = get_settings()
        paths = _store(settings).get(record_id)
        entries = intent.read_changes(paths.intent_file)
        entry = intent.replay(paths.intent_file, position)
        template = load_template(_template_dir(settings, entry.template_id))
        # A past position is weighed with the density its own line recorded
        # (ADR-0018), so the mass on screen matches the mass in the log — even
        # after the RFQ has moved on to another material.  A line that never
        # built also reads without building, for the same reason it was written
        # without one.
        derivation = _settle(
            settings,
            paths,
            template,
            entry,
            entries,
            material=material_for(
                entry, _store(settings).rfq(paths), latest_sequence=entries[-1].sequence
            ),
        )
        return _record_payload(
            paths, derivation, template, entry.sequence, entries=entries
        )

    @app.post("/api/records/{record_id}/undo")
    @_exclusive_write
    def undo(record_id: str) -> dict[str, Any]:
        settings = get_settings()
        paths = _store(settings).get(record_id)
        entries = intent.read_changes(paths.intent_file)

        target = intent.undo_target(entries)
        if target is None:
            raise DerivationFailure(
                kind=ErrorKind.NOTHING_TO_UNDO,
                message="没有可撤销的变更:记录里只有模板默认状态。",
                detail="撤销本身也是一条变更;先做一次改动才有东西可撤销。",
            )

        template = load_template(_template_dir(settings, target.template_id))
        reversed_values = intent.reverse_of(target, entries)
        current = entries[-1]

        entry = intent.prepare_change(
            paths.intent_file,
            template_id=template.template_id,
            template_version=template.version,
            engine_version=current.engine_version,
            parameters={**current.parameters, **reversed_values},
            changed=reversed_values,
            source=intent.SOURCE_UNDO,
            quality=current.quality,
            reverts_sequence=target.sequence,
        )
        derivation = _derive_entry(settings, paths, template, entry)
        entry = _with_quality(entry, derivation)
        intent.append_entry(paths.intent_file, entry)

        payload = _record_payload(
            paths, derivation, template, entry.sequence, entries=[*entries, entry]
        )
        payload["reverses_sequence"] = target.sequence
        return payload

    @app.post("/api/records/{record_id}/redo")
    @_exclusive_write
    def redo(record_id: str) -> dict[str, Any]:
        settings = get_settings()
        paths = _store(settings).get(record_id)
        entries = intent.read_changes(paths.intent_file)

        target = intent.redo_target(entries)
        anchor = intent.redo_anchor(entries)
        if target is None or anchor is None:
            raise DerivationFailure(
                kind=ErrorKind.NOTHING_TO_UNDO,
                message="没有可重做的变更:最近一次改动之后没有撤销。",
                detail="重做只在撤销之后才有意义;新改动会丢弃未重做的撤销。",
            )

        template = load_template(_template_dir(settings, target.template_id))
        current = entries[-1]

        entry = intent.prepare_change(
            paths.intent_file,
            template_id=template.template_id,
            template_version=template.version,
            engine_version=current.engine_version,
            parameters={**current.parameters, **target.changed},
            changed=dict(target.changed),
            source=intent.SOURCE_REDO,
            quality=current.quality,
            reverts_sequence=anchor,
        )
        derivation = _derive_entry(settings, paths, template, entry)
        entry = _with_quality(entry, derivation)
        intent.append_entry(paths.intent_file, entry)

        payload = _record_payload(
            paths, derivation, template, entry.sequence, entries=[*entries, entry]
        )
        payload["reapplies_sequence"] = target.sequence
        return payload

    @app.post("/api/records/{record_id}/milestones")
    @_exclusive_write
    def add_milestone(record_id: str, request: MilestoneRequest) -> dict[str, Any]:
        settings = get_settings()
        paths = _store(settings).get(record_id)
        entries = intent.read_changes(paths.intent_file)

        label = request.label.strip()
        if not label:
            raise DerivationFailure(
                kind=ErrorKind.INVALID_PARAMETERS,
                message="方案分界需要一个名字,否则历史面板里无法定位到它。",
                fields={"parameter": "label"},
            )

        current = entries[-1]
        template = load_template(_template_dir(settings, current.template_id))

        # A marker changes nothing, so it must not produce geometry either: the
        # same state is already measured, and building it again would mint a
        # `design-{marker}.glb` for a revision the design never moved through —
        # exactly the phantom-build failure P0-2/P0-4 share.  `_settle` carries
        # the existing build and fills in the quality the panel shows beside the
        # marker.
        entry = intent.prepare_change(
            paths.intent_file,
            template_id=current.template_id,
            template_version=current.template_version,
            engine_version=current.engine_version,
            parameters=dict(current.parameters),
            changed={},
            source=intent.SOURCE_MILESTONE,
            quality=current.quality,
            kind=intent.KIND_MILESTONE,
            milestone=label,
        )
        derivation = _settle(
            settings,
            paths,
            template,
            entry,
            [*entries, entry],
            material=_store(settings).rfq(paths).material,
        )
        entry = _with_quality(entry, derivation)
        intent.append_entry(paths.intent_file, entry)

        payload = _record_payload(
            paths, derivation, template, entry.sequence, entries=[*entries, entry]
        )
        payload["milestone"] = {"label": label}
        return payload

    @app.get("/api/records/{record_id}/changes")
    def list_changes(record_id: str) -> dict[str, Any]:
        settings = get_settings()
        paths = _store(settings).get(record_id)
        entries = intent.read_changes(paths.intent_file)
        return {"changes": [_change_payload(entry) for entry in entries]}

    @app.get("/api/records/{record_id}/preview/{filename}")
    def preview(record_id: str, filename: str):
        settings = get_settings()
        paths = _store(settings).get(record_id)
        candidate = (paths.derived_dir / filename).resolve()
        if candidate.parent != paths.derived_dir.resolve() or not candidate.is_file():
            raise DerivationFailure(
                kind=ErrorKind.CORRUPT_RECORD,
                message=f"没有这份预览:{filename}",
            )
        media_type = "model/gltf-binary" if candidate.suffix == ".glb" else "application/octet-stream"
        # Derived files are immutable per revision, so they can be cached hard.
        return FileResponse(
            candidate,
            media_type=media_type,
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    @app.get("/api/records/{record_id}/export/{kind}")
    def export(record_id: str, kind: str):
        settings = get_settings()
        paths = _store(settings).get(record_id)
        entries = intent.read_changes(paths.intent_file)
        # The newest *built* revision, not the head: a record-tier change appends
        # a line without producing geometry (ADR-0011), and "the latest export"
        # is still the model that exists.
        revision = _newest_built_sequence(paths, entries)
        if revision is None:
            raise DerivationFailure(
                kind=ErrorKind.CORRUPT_RECORD,
                message=f"这条记录还没有可导出的 {kind.upper()}:几何从未建成",
            )
        if kind == "glb":
            path = paths.glb_for(revision)
        elif kind == "step":
            path = paths.step_for(revision)
        else:
            raise DerivationFailure(
                kind=ErrorKind.CORRUPT_RECORD,
                message=f"未知的导出格式:{kind}",
            )
        if not path.is_file():
            raise DerivationFailure(
                kind=ErrorKind.CORRUPT_RECORD,
                message=f"最新一版没有导出 {kind.upper()}",
            )
        return FileResponse(path, media_type="application/octet-stream", filename=path.name)

    @app.get("/api/records/{record_id}/deliverable")
    def deliverable(record_id: str, include_violations: bool = True):
        """The artefact that leaves the organisation (ADR-0021).

        A zip of the STEP file and a report the customer opens in a browser —
        see `app.deliverable` for why that shape and not a PDF.

        `include_violations` is ADR-0021's downgrade switch and defaults to *on*:
        the ADR decided the design note should be there, and the switch exists
        only for the case where a real customer refuses it.  Turning it off
        removes the DFM detail and nothing else — the archive keeps the same
        members in the same order, so a recipient who saw one deliverable
        recognises the next.
        """
        settings = get_settings()
        store = _store(settings)
        paths = store.get(record_id)
        entries = intent.read_changes(paths.intent_file)

        # Nothing to ship is not the same as shipping nothing: a record whose
        # geometry was never built has no deliverable, and saying "no" is the
        # only honest answer (ADR-0014's rule about results that do not exist).
        if _newest_built_sequence(paths, entries) is None:
            raise DerivationFailure(
                kind=ErrorKind.CORRUPT_RECORD,
                message="这条记录还没有可交付的几何:从未建成过模型",
            )

        # The head, not the newest build: the deliverable is the design as it
        # stands now.  A record-tier change (ADR-0011) left the geometry at an
        # earlier revision, and `_settle_for_delivery` carries that build forward —
        # so the archive ships files that exist while the report and the design
        # note describe the current parameters.
        entry = entries[-1]
        template = load_template(_template_dir(settings, entry.template_id))
        document = store.rfq(paths)

        # A deliverable without a weight is incomplete (ADR-0018): the BOM would
        # carry a null mass and the customer would quote off a number nobody
        # supplied.  Refused here, with the input to fill named, rather than
        # exported with a hole in it.
        if document.material.density_g_cm3 is None:
            raise DerivationFailure(
                kind=ErrorKind.INVALID_PARAMETERS,
                message=f"{document.material.grade} 的密度未填写,无法导出交付物。",
                detail=(
                    "交付物里的重量 = 体积 × 密度;密度未填时重量不可用,"
                    "交付物就不完整(ADR-0018)。请先填写材料密度,再导出。"
                ),
                fields={
                    "field": "material.density_g_cm3",
                    "grade": document.material.grade,
                },
            )

        derivation = _settle_for_delivery(
            settings, paths, template, entry, entries, material=document.material
        )

        package = build(
            derivation=derivation,
            rfq=document,
            template=template,
            revision=entry.sequence,
            include_violations=include_violations,
        )
        filename = f"{paths.record_id}-deliverable.zip"
        return Response(
            content=package.payload,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    static_dir = Path(__file__).resolve().parents[2] / "web" / "dist"
    if static_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="ui")

    return app


# -- helpers ---------------------------------------------------------------


def _store(settings: Settings) -> RecordStore:
    return RecordStore(settings.data_dir / "records")


def _ensure_engine(settings: Settings) -> None:
    """Check the engine binary once per process, and fail loudly if it is unusable.

    Cached by CLI path so the check does not spawn a process per request, but
    keyed on the path so a test that swaps the setting still re-checks.
    """
    key = f"{settings.solidcraft_cli}:{settings.solidcraft_version}"
    if key not in _ENGINE_CHECKED:
        _ENGINE_CHECKED[key] = settings.assert_engine_version_matches()


#: Where a real model is wired in.  `NL_MAPPER=llm` builds `nlmap.LlmMapper` with
#: this function as its `complete`; left `None` the mapper refuses loudly instead
#: of guessing.  Assign it at startup (or in a test) to plug in a provider —
#: prompt in, text out is the whole contract (ADR-0019: one call site, swappable).
NL_LLM_COMPLETE: Callable[[str], str] | None = None


def get_nl_mapper() -> nlmap.Mapper:
    """The mapper this process uses; tests replace this."""
    return nlmap.mapper_named(get_settings().nl_mapper, complete=NL_LLM_COMPLETE)


def _template_dirs(settings: Settings) -> list[Path]:
    root = settings.templates_dir
    if not root.is_dir():
        raise DerivationFailure(
            kind=ErrorKind.INVALID_PARAMETERS,
            message=f"模板目录不存在:{root}",
        )
    return sorted(
        path for path in root.iterdir() if path.is_dir() and (path / "generator.toml").is_file()
    )


def _template_dir(settings: Settings, template_id: str) -> Path:
    available = _template_dirs(settings)
    for directory in available:
        if load_template(directory).template_id == template_id:
            return directory
    raise DerivationFailure(
        kind=ErrorKind.TEMPLATE_NOT_FOUND,
        message=f"没有这个模板:{template_id}",
        detail="可用模板:" + ", ".join(load_template(d).template_id for d in available),
        fields={"template_id": template_id},
    )


def _describe(directory: Path) -> dict[str, Any]:
    return load_template(directory).describe()


def _format_value(value: Any, unit: str) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return f"{value:g} {unit}".strip()
    return str(value)


def _derive_entry(
    settings: Settings,
    paths: RecordPaths,
    template: Template,
    entry: intent.ChangeEntry,
    *,
    material: Material | None = None,
) -> Any:
    """Derive the design one log line describes, using this RFQ's material.

    Two things are being held together here, and both matter:

    * the material comes from the RFQ on disk, not from a constant — the mass in
      the BOM must be the mass of *this* RFQ's material (ADR-0024/0018);
    * the line is derived *before* it is appended, so the record never has to be
      rewritten to carry the quality attributes (ADR-0023).
    """
    document = _store(settings).rfq(paths)
    return derive_entry(
        entry=entry,
        template_dir=template.directory,
        material=material or document.material,
        out_dir=paths.derived_dir,
        settings=settings,
        rfq=document,
    )


def _settle(
    settings: Settings,
    paths: RecordPaths,
    template: Template,
    entry: intent.ChangeEntry,
    entries: list[intent.ChangeEntry],
    *,
    material: Material | None = None,
) -> Any:
    """Settle one line: carry the existing geometry, or build a new one.

    The choice is the whole of ADR-0011 made operational.  A change whose entire
    effect is judged from parameters (`record_tier.is_record_tier_only`) gets its
    answer without the engine — that is what makes the violation appear in the
    same round trip as the edit.  A line that changed nothing at all (a milestone
    marker, a refusal) does too: it describes the same design, so rebuilding it
    would both cost an engine run and mint `design-{that line}.glb` for a revision
    the design never moved through.  Everything else still builds.

    "Carry" is only allowed when the geometry it borrows is *known*: that line's
    build has to be on disk (both files) and it has to have recorded the
    geometry-tier verdict.  A record written before that field existed therefore
    rebuilds once and then takes the fast path forever after — the alternative
    would be reporting "no violations" for a wall nobody measured (ADR-0014).

    The owner is taken from the lines up to and including `entry`, so replaying an
    earlier position can never resolve to geometry built afterwards (P0-1).
    """
    if not _needs_its_own_build(entry):
        owner = _newest_built_entry(paths, entries, up_to=entry.sequence)
        if owner is not None and record_tier.has_recorded_verdict(owner):
            document = _store(settings).rfq(paths)
            material = material or document.material
            if entry.changed:
                # A record-tier change moved a parameter the record can judge, so
                # it was answered without a build and its numbers are the older
                # build's — labelled as such.
                return record_tier.carried(
                    entry=entry,
                    template=template,
                    owner=owner,
                    material=material,
                    out_dir=paths.derived_dir,
                )
            # A line that changed nothing describes the design that is already on
            # disk; nothing is stale, so nothing is claimed to be.
            return record_tier.unchanged(
                entry=entry,
                template=template,
                owner=owner,
                material=material,
                out_dir=paths.derived_dir,
            )
        return _derive_entry(settings, paths, template, entry, material=material)

    return _derive_entry(settings, paths, template, entry, material=material)


def _needs_its_own_build(entry: intent.ChangeEntry) -> bool:
    """Whether this line's design has to exist as geometry of its own.

    Two kinds do not: a record-tier change (ADR-0011 judged it from parameters)
    and a line that changed nothing at all — a milestone marker, or a refusal,
    which copies the current quality because the design did not move.  Everything
    else is a change whose numbers only a build can supply.

    Getting this wrong is not cosmetic: treating a marker or a refusal as "needs a
    build" writes `design-{marker}.glb` for a revision the user never changed, and
    then that phantom build becomes the newest geometry.
    """
    if not entry.is_change or not entry.changed:
        return False
    return not record_tier.is_record_tier_only(entry.changed)


def _derive_head(
    settings: Settings,
    paths: RecordPaths,
    template: Template,
    entry: intent.ChangeEntry,
    entries: list[intent.ChangeEntry],
) -> Any:
    """Read the head the same way it was written: carry if it was carried.

    Reading an already-settled line must not build, or the fast path would only
    last until the next page load.  Three cases, in order:

    * the head's own build is on disk and recorded its verdict — read it
      (`record_tier.read`), which starts no engine and touches no file;
    * the head is a record-tier change, so an earlier line owns the geometry —
      carry it, exactly as writing that line did;
    * the head's verdict is unknown (a record written before it was stored), so
      `_settle` rebuilds it exactly once.
    """
    document = _store(settings).rfq(paths)
    if _build_is_complete(paths, entry) and record_tier.has_recorded_verdict(entry):
        return record_tier.read(
            entry=entry,
            template=template,
            material=document.material,
            out_dir=paths.derived_dir,
        )
    return _settle(
        settings, paths, template, entry, entries, material=document.material
    )


def _weighed_with(
    *,
    current: intent.ChangeEntry,
    owner: intent.ChangeEntry,
    template: Template,
    material: Material,
    out_dir: Path,
) -> Any:
    """The head's design, weighed with `material` and built by nobody.

    A material switch changes no dimension (ADR-0024), so the answer is the
    geometry that already exists and a mass recomputed from it.  Which helper is
    used says only one thing: whether the head's numbers are that build's own.
    Three cases, and only the middle one is "pending":

    * the head owns its build — read it, nothing is pending;
    * the head changed nothing (a marker, a refusal) — the design of this
      revision *is* the earlier build, so nothing is pending either;
    * the head is a record-tier change — its numbers are the older build's and
      the payload says so.

    Neither path exports anything (P0-2).
    """
    if owner.sequence == current.sequence:
        # The head owns its own build: same geometry, same revision, only the
        # weight moves.  Nothing is pending, so the payload does not claim the
        # model is older than the numbers beside it.
        return record_tier.read(
            entry=current,
            template=template,
            material=material,
            out_dir=out_dir,
        )
    if not current.changed:
        # A marker or a refusal: it moved no parameter, so the geometry on disk
        # is this revision's design and calling it stale would be false.
        return record_tier.unchanged(
            entry=current,
            template=template,
            owner=owner,
            material=material,
            out_dir=out_dir,
        )
    return record_tier.reweigh(
        entry=current,
        template=template,
        owner=owner,
        material=material,
        out_dir=out_dir,
        note=(
            "材料变更不影响几何:重量按同一份几何的体积重新计算,"
            f"模型仍是第 {owner.sequence} 版的那一份。"
        ),
    )


def _settle_for_delivery(
    settings: Settings,
    paths: RecordPaths,
    template: Template,
    entry: intent.ChangeEntry,
    entries: list[intent.ChangeEntry],
    *,
    material: Material,
) -> Any:
    """The head as the deliverable reads it.

    The archive ships the files that are already on disk, so this must not write
    new ones: rewriting `design-NNNN.glb`/`.step` would break the immutable cache
    the browser is given (ADR-0013), and the bytes a previewed page shows could
    drift from the bytes a customer received.

    Three cases:

    * the head's own build is on disk and recorded its geometry-tier verdict —
      read it (`record_tier.read`), after checking the STEP it will ship is
      really there: a missing file is a corrupt record, not a `FileNotFoundError`
      out of `zipfile` (P1-3);
    * the head is a record-tier change, so an earlier line owns the geometry —
      carry it, exactly as the preview does (`record_tier.carried`);
    * the head was built by a build that predates the recorded verdict.  Its wall
      verdict is genuinely unknown, so it is derived once — the same
      once-and-forever rebuild `_settle` documents, and the only honest
      alternative to reporting "no violations" for a wall nobody measured.
    """
    owner = _newest_built_entry(paths, entries, up_to=entry.sequence)
    if owner is None:
        raise DerivationFailure(
            kind=ErrorKind.CORRUPT_RECORD,
            message="这条记录还没有可交付的几何:从未建成过模型",
        )

    if owner.sequence == entry.sequence and record_tier.has_recorded_verdict(owner):
        _require_shippable(paths, entry)
        return record_tier.read(
            entry=entry,
            template=template,
            material=material,
            out_dir=paths.derived_dir,
        )
    if record_tier.has_recorded_verdict(owner):
        _require_shippable(paths, owner)
        if entry.changed:
            return record_tier.carried(
                entry=entry,
                template=template,
                owner=owner,
                material=material,
                out_dir=paths.derived_dir,
            )
        # A marker or a refusal at the head: the design being delivered *is* the
        # earlier build, so the report must not say the geometry is behind the
        # parameters — nothing moved.
        return record_tier.unchanged(
            entry=entry,
            template=template,
            owner=owner,
            material=material,
            out_dir=paths.derived_dir,
        )

    # A build with no recorded verdict: measure it, once, and let the caller see
    # the numbers the files on disk actually contain.
    document = _store(settings).rfq(paths)
    return derive_entry(
        entry=entry,
        template_dir=template.directory,
        material=material,
        out_dir=paths.derived_dir,
        settings=settings,
        rfq=document,
    )


def _require_shippable(paths: RecordPaths, entry: intent.ChangeEntry) -> None:
    """The deliverable is about to zip this build's STEP; refuse if it is gone."""
    step_path = paths.step_for(entry.sequence)
    if not step_path.is_file():
        raise DerivationFailure(
            kind=ErrorKind.CORRUPT_RECORD,
            message=f"第 {entry.sequence} 版的 STEP 不在磁盘上,无法交付",
            detail=(
                "这条记录说有几何,但随附文件缺失;交付一份没有 STEP 的归档,"
                "或者补写一个数字,都是在假装结果存在(ADR-0014)。"
            ),
            fields={"sequence": str(entry.sequence), "missing": str(step_path.name)},
        )


def _build_files(paths: RecordPaths, sequence: int) -> tuple[Path, Path]:
    return paths.glb_for(sequence), paths.step_for(sequence)


def _build_is_complete(paths: RecordPaths, entry: intent.ChangeEntry) -> bool:
    """Whether this line has a *finished* build on disk (both files, non-empty).

    A GLB on its own is not a build: the exports are staged and only moved into
    place as a pair, and an older failure mode could leave one behind.  Treating
    a lone GLB as a build is what let an orphan be adopted as "the newest
    geometry" (P0-4).
    """
    glb_path, step_path = _build_files(paths, entry.sequence)
    return (
        glb_path.is_file()
        and step_path.is_file()
        and glb_path.stat().st_size > 0
        and step_path.stat().st_size > 0
    )


def _owns_its_build(paths: RecordPaths, entry: intent.ChangeEntry) -> bool:
    """Whether this line's own build is what its numbers came from.

    Two facts have to agree, and together they are the explicit ownership record
    the review asked for:

    * the line says it measured its own numbers — a carried or refused line names
      an earlier revision in `measured_at`, so it owns nothing;
    * the pair of files exists on disk, so the claim is checkable rather than
      taken on faith.
    """
    if dfm.QUALITY_MEASURED_AT in entry.quality:
        return False
    return _build_is_complete(paths, entry)


def _newest_built_entry(
    paths: RecordPaths, entries: list[intent.ChangeEntry], *, up_to: int | None = None
) -> intent.ChangeEntry | None:
    """The newest line at or before `up_to` whose own build is on disk.

    "Newest" is bounded by the question being answered: replaying position 2 must
    resolve to a build that existed at position 2, never to one made later
    (P0-1).  For the write path the bound is the line being written; for a read it
    is the head.

    Ownership is decided by the line's own facts — `measured_at` plus both files
    being present — not by scanning `derived/` for the largest filename number.
    That distinction is the shared root cause of P0-1/P0-2/P0-4.
    """
    for item in reversed(entries):
        if up_to is not None and item.sequence > up_to:
            continue
        if _owns_its_build(paths, item):
            return item
    return None


def _newest_built_sequence(
    paths: RecordPaths, entries: list[intent.ChangeEntry], *, up_to: int | None = None
) -> int | None:
    """The newest revision at or before `up_to` whose build exists, or None.

    A *build* means both the preview GLB and the production STEP: the export path
    serves either, and a revision that only produced one is a failed build.
    """
    owner = _newest_built_entry(paths, entries, up_to=up_to)
    return None if owner is None else owner.sequence


def _with_quality(entry: intent.ChangeEntry, derivation: Any) -> intent.ChangeEntry:
    """The same line, with the quality attributes its derivation produced.

    This happens *before* the append, so the file is written once and never
    reopened — the property the whole log depends on.

    A line whose geometry was carried rather than built says so in the same
    place, because that is where a reader looks: `measured_at` names the build
    its numbers are, and `stale_because` says in a sentence why they are not this
    line's own.  A derived line carries neither key, so "measured" stays the
    unmarked default.
    """
    quality = derivation.quality()
    pending = derivation.extra.get("pending_geometry")
    if pending is not None:
        quality = {
            **quality,
            dfm.QUALITY_MEASURED_AT: pending["revision"],
            dfm.QUALITY_STALE_BECAUSE: pending["note"],
        }
    return replace(entry, quality=quality)


def _customer_from(fields: CustomerFields) -> Customer:
    name = fields.name.strip()
    if not name:
        # The only field a customer cannot do without: an RFQ nobody can be
        # asked about is not a commercial document.  Structured so the UI can
        # mark the input rather than parse prose.
        raise DerivationFailure(
            kind=ErrorKind.INVALID_PARAMETERS,
            message="客户名称不能为空",
            detail="RFQ 至少要记下客户是谁,否则这份询价无从对账。",
            fields={"field": "customer.name"},
        )
    return Customer(name=name, contact=fields.contact.strip(), note=fields.note.strip())


def _create(
    settings: Settings, *, template_id: str, customer: Customer | None
) -> tuple[RecordPaths, Any, Template]:
    """Make the container, derive revision 1, then record it.

    Derive before recording, deliberately: the intent record is append-only
    (ADR-0023), so it must never contain a state that failed to become geometry.
    """
    _ensure_engine(settings)
    template = load_template(_template_dir(settings, template_id))
    material = DEFAULT_MATERIAL

    store = _store(settings)
    paths = store.create(template.template_id, material, customer=customer)

    defaults = {
        name: _format_value(spec.default, spec.unit)
        for name, spec in template.parameters.items()
    }

    derivation = derive_parameters(
        template_dir=template.directory,
        parameters=defaults,
        sequence=1,
        engine_version=settings.solidcraft_version,
        material=material,
        out_dir=paths.derived_dir,
        settings=settings,
    )

    intent.start_record(
        paths.intent_file,
        template_id=template.template_id,
        template_version=template.version,
        engine_version=settings.solidcraft_version,
        parameters=defaults,
        quality=derivation.quality(),
    )
    return paths, derivation, template


def _csv_response(rows: list[dict[str, str]]) -> PlainTextResponse:
    """The summary as CSV, with the header the columns actually have.

    Written by hand rather than with `csv` because every field here is Chinese
    text a spreadsheet must read back exactly; quoting through the stdlib is
    fine, but the header order has to be stated somewhere either way.
    """
    columns = ["template_id", "rfq_id", "recorded_at", "text", "reason", "reason_code"]
    buffer = io.StringIO()
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return PlainTextResponse(
        buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="unmet-requirements.csv"'},
    )


def _rfq_payload(paths: RecordPaths, document: Rfq) -> dict[str, Any]:
    """The container plus a pointer to the one design it holds (ADR-0024/0025).

    Two documents, reported side by side and never merged: the customer fields,
    material and unmet requirements are the RFQ's; the parameters are the
    design's, and the `design` block says where to read the rest of it.

    Nothing here derives geometry.  A commercial read or write — opening the
    RFQ, renaming the customer, collecting an unmet requirement — must work
    without the engine, both because it is faster and because a customer's name
    has no reason to depend on a 584 MB binary being executable.
    """
    entry = intent.replay(paths.intent_file)
    changes = intent.read_changes(paths.intent_file)
    # `change_count` counts the lines that moved something, because the panel
    # reads it as 「N 条变更」.  A refusal is a line in the log and explicitly not a
    # change (ADR-0016), so counting it here would overstate what the design went
    # through — the refusals are reported separately, and in full.
    applied_changes = [line for line in changes if line.is_change]
    refusals = [line for line in changes if line.is_rejection]
    # The head may be a line that was never built (ADR-0011's record tier, or a
    # marker that changed nothing), so the preview URL has to name the newest
    # geometry that actually exists — bounded by the head, so it can never name a
    # build from a line later than the one being shown.
    built = _newest_built_sequence(paths, changes, up_to=entry.sequence) or entry.sequence
    return {
        "rfq_id": paths.record_id,
        "created_at": document.created_at,
        "customer": document.customer.as_dict(),
        "material": document.material.as_dict(),
        "unmet_requirements": [item.as_dict() for item in document.unmet_requirements],
        # The field's own heading travels with it, so no view has to invent
        # wording: ADR-0016 requires the neutral 「本次未能满足的需求」, and a
        # browser that spelled it differently would turn a fact about this RFQ
        # into a judgement about the person who asked.
        "unmet_requirements_title": "本次未能满足的需求",
        "intent_record": {
            "id": document.intent_record.id,
            "change_count": len(applied_changes),
            "latest_revision": entry.sequence,
            # Refusals are in the record and counted, but never as 变更 — the
            # panel would otherwise say the design took N steps when N-1 of them
            # changed nothing (ADR-0016).
            "rejection_count": len(refusals),
        },
        "design": {
            "read_url": f"/api/records/{paths.record_id}",
            "glb_url": (
                f"/api/records/{paths.record_id}/preview/"
                f"{paths.glb_for(built).name}"
            ),
            "step_url": f"/api/records/{paths.record_id}/export/step",
            "template": {"id": entry.template_id, "version": entry.template_version},
            "parameters": entry.parameters,
        },
    }


def _record_payload(
    paths: RecordPaths,
    derivation: Any,
    template: Template,
    revision: int,
    entries: list[intent.ChangeEntry],
) -> dict[str, Any]:
    latest = entries[-1].sequence
    return {
        "record_id": paths.record_id,
        "revision": revision,
        "is_latest": revision == latest,
        "latest_revision": latest,
        "template": {"id": template.template_id, "version": template.version},
        "parameters": derivation.parameters,
        "glb_url": f"/api/records/{paths.record_id}/preview/{derivation.glb_path.name}",
        "step_url": f"/api/records/{paths.record_id}/export/step",
        "envelope_mm": [round(value, 2) for value in derivation.envelope_mm],
        "volume_mm3": round(derivation.volume_mm3, 2),
        "bom": derivation.bom.as_dict(),
        "violations": [violation.as_dict() for violation in derivation.violations],
        # What the geometry-tier evidence travels with, so the UI can explain
        # "198 of 396 points are thin" without a second trip or a second rebuild.
        "dfm": derivation.extra.get("dfm", {}),
        # Present only when the numbers above belong to an earlier build: the
        # geometry on screen is older than the parameters, and the UI has to be
        # able to say so instead of letting a stale model read as current
        # (ADR-0011's record tier is *why* nothing was rebuilt).
        "geometry_pending": derivation.extra.get("pending_geometry"),
        "engine_version": derivation.engine_version,
    }


def _change_payload(entry: intent.ChangeEntry) -> dict[str, Any]:
    """One log line as the API spells it.

    `entry.as_dict()` is the record's own vocabulary (`source_channel` plus the
    `channel_label` the history panel reads), and `source_label` is added here
    because the two endpoints that show a line — `/changes` and the conflict
    notice — have always spelled the default channel 「模板默认值」.  Carrying
    both keys means the browser reads one shape from either door instead of
    discovering that two payloads describe the same line.
    """
    payload = entry.as_dict()
    payload["source_label"] = _SOURCE_LABELS.get(entry.source, entry.source)
    return payload


def _history_pairs(
    entries: list[intent.ChangeEntry],
) -> list[tuple[intent.ChangeEntry, intent.ChangeEntry | None, str]]:
    """Each entry with the line before it, so the panel can show mass on both sides.

    `kind_hint` is "change" / "milestone" / "revert" / "rejection" — the last two
    marking an undo, a redo or a refusal so the panel can say *why* a line exists,
    which is different from deciding how to label its channel.  A refusal is
    listed like any other line (it is in the log, and countable), but it is never
    a change: nothing about the design moved, so nothing above may imply it did.
    """
    pairs: list[tuple[intent.ChangeEntry, intent.ChangeEntry | None, str]] = []
    for index, entry in enumerate(entries):
        previous = entries[index - 1] if index else None
        if entry.is_milestone:
            hint = "milestone"
        elif entry.is_rejection:
            # A refusal is not a change: the panel says so, so nobody looks for
            # the value it changed or offers to undo it.
            hint = "rejection"
        elif entry.source in (intent.SOURCE_UNDO, intent.SOURCE_REDO):
            hint = "revert"
        else:
            hint = "change"
        pairs.append((entry, previous, hint))
    return pairs


def _history_entry(
    entry: intent.ChangeEntry, previous: intent.ChangeEntry | None, hint: str
) -> dict[str, Any]:
    payload = entry.as_dict()
    payload["kind_hint"] = hint
    payload["mass_before_g"] = previous.mass_g if previous is not None else None
    payload["mass_after_g"] = entry.mass_g
    payload["mass_delta_g"] = (
        None
        if payload["mass_before_g"] is None or payload["mass_after_g"] is None
        else round(payload["mass_after_g"] - payload["mass_before_g"], 2)
    )
    return payload


def _drop_last_line(path: Path) -> None:
    """Kept only for the one case where a line must not survive: never used.

    Every write path derives before appending, so there is no half-recorded
    change to undo. This function exists as a guard against someone
    reintroducing the write-then-derive order without noticing the cost.
    """
    raise AssertionError("intent records are append-only; a failed change must never be written")


def _conflict(
    intent_file: Path, base_revision: int | None, actual_revision: int
) -> dict[str, Any] | None:
    """What the caller missed while it was typing, or `None`.

    A conflict is reported, never resolved by refusing: the later write is
    applied on top of the earlier one (ADR-0008).  The panel needs to be able to
    say *which* change it just overwrote, so the lines the caller had not seen
    are listed with their channel, their changed values and their mass — the
    same three things the history panel shows.
    """
    if base_revision is None or base_revision >= actual_revision:
        return None

    missed = [
        entry
        for entry in intent.read_changes(intent_file)
        if entry.sequence > base_revision
    ]
    if not missed:
        return None

    return {
        "expected_revision": base_revision,
        "actual_revision": actual_revision,
        "superseded": [_change_payload(entry) for entry in missed],
        "message": (
            f"你手上的面板停在第 {base_revision} 版,记录已经到第 {actual_revision} 版:"
            + ";".join(
                f"第 {entry.sequence} 版({_SOURCE_LABELS.get(entry.source, entry.source)})把 "
                + ", ".join(f"{name} 改成 {value}" for name, value in entry.changed.items())
                for entry in missed
            )
            + "。本次修改按「后写入者生效」覆盖了它,两条变更都留在记录里。"
        ),
    }



app = create_app()
