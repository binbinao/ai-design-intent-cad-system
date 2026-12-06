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
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import intent, parameters
from app.deriver import derive, derive_parameters
from app.errors import DerivationFailure, ErrorKind
from app.rfq import Customer, Material, Rfq
from app.settings import Settings
from app.store import RecordPaths, RecordStore
from app.template import Template, load_template

#: The MVP's starting material.  Free-text grade plus a table lookup is a later
#: ticket; until then the density's provenance says exactly where it came from,
#: which is the part the BOM must not lose (ADR-0018).
DEFAULT_MATERIAL = Material(
    grade="PA66-GF30",
    density_g_cm3=1.36,
    density_source="builtin_table",
)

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
    ErrorKind.CONFLICT: 409,
}

#: How a channel is spelled on screen.  The record keeps the token (ADR-0023:
#: it is a stable field, not prose); the label is derived where it is shown, so
#: adding a channel never rewrites history.  Unknown tokens fall back to
#: themselves rather than being refused — the NL ticket chooses its own token,
#: and a history line written by an older build must still render.
_SOURCE_LABELS = {
    "template_selected": "模板默认值",
    "direct_edit": "直接编辑",
    "natural_language": "自然语言",
}

#: The channels a change may claim to come from.  Deliberately a closed set:
#: a record whose provenance is "whatever the browser felt like" cannot answer
#: "was this spoken or typed?".
#:
#: `nl` is accepted as an alias because the NL-mapping ticket is written in
#: parallel and may use either spelling; it is normalised on write, so the
#: record only ever contains one token per channel and history stays queryable.
_CHANNEL_ALIASES = {"nl": "natural_language"}
_ACCEPTED_CHANNELS = frozenset({"direct_edit", "natural_language", "nl"})

_ENGINE_CHECKED: dict[str, str] = {}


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


class UnmetRequirementRequest(BaseModel):
    text: str = Field(min_length=1)
    reason: str = ""


class ParameterChangeRequest(BaseModel):
    changes: dict[str, str] = Field(min_length=1)
    source_channel: str = "direct_edit"
    #: The revision the panel was showing when the user typed.  Optional: a
    #: caller that does not claim to have seen a specific revision cannot be
    #: in conflict with what it never saw.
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
        paths, derivation, template = _create(
            settings=get_settings(), template_id=request.template_id, customer=None
        )
        return _record_payload(paths, derivation, template, revision=1)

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
    def edit_customer(rfq_id: str, request: CustomerPatchRequest) -> dict[str, Any]:
        settings = get_settings()
        store = _store(settings)
        paths = store.get(rfq_id)
        store.update_customer(
            paths, name=request.name, contact=request.contact, note=request.note
        )
        return _rfq_payload(paths, store.rfq(paths))

    @app.post("/api/rfqs/{rfq_id}/intent-record")
    def attach_intent_record(
        rfq_id: str, request: AttachIntentRecordRequest
    ) -> dict[str, Any]:
        settings = get_settings()
        store = _store(settings)
        paths = store.get(rfq_id)
        store.attach_intent_record(paths, request.record_id)
        return _rfq_payload(paths, store.rfq(paths))

    @app.post("/api/rfqs/{rfq_id}/unmet-requirements", status_code=201)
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

    @app.get("/api/records/{record_id}")
    def read_record(record_id: str) -> dict[str, Any]:
        settings = get_settings()
        paths = _store(settings).get(record_id)
        entry = intent.replay(paths.intent_file)
        template = load_template(_template_dir(settings, entry.template_id))
        derivation = _derive(settings, paths, template, revision=entry.sequence)
        return _record_payload(paths, derivation, template, revision=entry.sequence)

    @app.post("/api/records/{record_id}/parameters")
    def change_parameters(record_id: str, request: ParameterChangeRequest) -> dict[str, Any]:
        settings = get_settings()
        paths = _store(settings).get(record_id)

        current = intent.replay(paths.intent_file)
        template = load_template(_template_dir(settings, current.template_id))

        if request.source_channel not in _ACCEPTED_CHANNELS:
            raise DerivationFailure(
                kind=ErrorKind.INVALID_PARAMETERS,
                message=(
                    f"未知的修改通道:{request.source_channel!r};"
                    f"只接受 {', '.join(sorted(_ACCEPTED_CHANNELS))}"
                ),
                fields={"source_channel": request.source_channel},
            )
        channel = _CHANNEL_ALIASES.get(request.source_channel, request.source_channel)

        # Checked against the template's declared ranges before the engine is
        # asked anything: a plainly impossible value is not worth a build, and
        # it must not reach the record.
        changes = parameters.validate(template, request.changes)
        revised = {**current.parameters, **changes}
        revision = current.sequence + 1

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
        derivation = derive_parameters(
            rfq=rfq_document,
            template_dir=template.directory,
            parameters=revised,
            sequence=revision,
            engine_version=current.engine_version,
            material=rfq_document.material,
            out_dir=paths.derived_dir,
            settings=settings,
        )

        intent.append_change(
            paths.intent_file,
            template_id=template.template_id,
            template_version=template.version,
            engine_version=current.engine_version,
            parameters=revised,
            changed=changes,
            source=channel,
            quality=derivation.quality(),
        )

        payload = _record_payload(paths, derivation, template, revision=revision)
        payload["conflict"] = conflict
        return payload

    @app.get("/api/records/{record_id}/changes")
    def list_changes(record_id: str) -> dict[str, Any]:
        settings = get_settings()
        paths = _store(settings).get(record_id)
        return {"changes": [_change_payload(entry) for entry in intent.read_changes(paths.intent_file)]}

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
        revision = intent.replay(paths.intent_file).sequence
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


def _derive(
    settings: Settings, paths: RecordPaths, template: Template, revision: int
) -> Any:
    """Derive the design of the RFQ in `paths`.

    The material comes from the RFQ on disk, not from a constant: the mass in the
    BOM must be the mass of *this* RFQ's material (ADR-0024/0018).
    """
    return derive(
        rfq=_store(settings).rfq(paths),
        record_path=paths.intent_file,
        template_dir=template.directory,
        out_dir=paths.derived_dir,
        settings=settings,
        replay_to=revision,
    )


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
    return {
        "rfq_id": paths.record_id,
        "created_at": document.created_at,
        "customer": document.customer.as_dict(),
        "material": document.material.as_dict(),
        "unmet_requirements": [item.as_dict() for item in document.unmet_requirements],
        "intent_record": {
            "id": document.intent_record.id,
            "change_count": len(changes),
            "latest_revision": entry.sequence,
        },
        "design": {
            "read_url": f"/api/records/{paths.record_id}",
            "glb_url": (
                f"/api/records/{paths.record_id}/preview/"
                f"{paths.glb_for(entry.sequence).name}"
            ),
            "step_url": f"/api/records/{paths.record_id}/export/step",
            "template": {"id": entry.template_id, "version": entry.template_version},
            "parameters": entry.parameters,
        },
    }


def _record_payload(
    paths: RecordPaths, derivation: Any, template: Template, revision: int
) -> dict[str, Any]:
    return {
        "record_id": paths.record_id,
        "revision": revision,
        "template": {"id": template.template_id, "version": template.version},
        "parameters": derivation.parameters,
        "glb_url": f"/api/records/{paths.record_id}/preview/{derivation.glb_path.name}",
        "step_url": f"/api/records/{paths.record_id}/export/step",
        "envelope_mm": [round(value, 2) for value in derivation.envelope_mm],
        "volume_mm3": round(derivation.volume_mm3, 2),
        "bom": derivation.bom.as_dict(),
        "violations": [violation.as_dict() for violation in derivation.violations],
        # The geometry-tier evidence travels with the violations it produced, so
        # the UI can explain "198 of 396 points are thin" without a second trip
        # or a second rebuild.
        "dfm": derivation.extra.get("dfm", {}),
        "engine_version": derivation.engine_version,
    }


def _change_payload(entry: intent.ChangeEntry) -> dict[str, Any]:
    return {
        "sequence": entry.sequence,
        "recorded_at": entry.at,
        "source_channel": entry.source,
        "source_label": _SOURCE_LABELS.get(entry.source, entry.source),
        "template": {"id": entry.template_id, "version": entry.template_version},
        "engine_version": entry.engine_version,
        "changed": entry.changed,
        "parameters": entry.parameters,
        "quality": entry.quality,
    }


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
