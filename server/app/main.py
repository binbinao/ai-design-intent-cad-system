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
from app.deriver import Material, derive, derive_parameters
from app.errors import DerivationFailure, ErrorKind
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

_MATERIAL_RECORD = {
    "grade": DEFAULT_MATERIAL.grade,
    "density_g_cm3": DEFAULT_MATERIAL.density_g_cm3,
    "density_source": DEFAULT_MATERIAL.density_source,
}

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
}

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


class ParameterChangeRequest(BaseModel):
    changes: dict[str, str] = Field(min_length=1)
    source_channel: str = "direct_edit"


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
        settings = get_settings()
        _ensure_engine(settings)
        template = load_template(_template_dir(settings, request.template_id))

        store = RecordStore(settings.data_dir / "records")
        paths = store.create(template.template_id, _MATERIAL_RECORD)

        defaults = {
            name: _format_value(spec.default, spec.unit)
            for name, spec in template.parameters.items()
        }

        # Derive before recording: the record is append-only, so it must never
        # contain a state that failed to become geometry.
        derivation = derive_parameters(
            template_dir=template.directory,
            parameters=defaults,
            sequence=1,
            engine_version=settings.solidcraft_version,
            material=DEFAULT_MATERIAL,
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
        return _record_payload(paths, derivation, template, revision=1)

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

        # Checked against the template's declared ranges before the engine is
        # asked anything: a plainly impossible value is not worth a build, and
        # it must not reach the record.
        changes = parameters.validate(template, request.changes)
        revised = {**current.parameters, **changes}
        revision = current.sequence + 1

        # Build first, append second. The log is append-only (ADR-0023), so a
        # change that never became geometry must not be written at all — there is
        # no "insert then delete" that keeps the history honest.
        derivation = derive_parameters(
            template_dir=template.directory,
            parameters=revised,
            sequence=revision,
            engine_version=current.engine_version,
            material=DEFAULT_MATERIAL,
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
            source=request.source_channel,
            quality=derivation.quality(),
        )
        return _record_payload(paths, derivation, template, revision=revision)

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
    return derive(
        record_path=paths.intent_file,
        template_dir=template.directory,
        material=DEFAULT_MATERIAL,
        out_dir=paths.derived_dir,
        settings=settings,
        replay_to=revision,
    )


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
        "template": {"id": entry.template_id, "version": entry.template_version},
        "engine_version": entry.engine_version,
        "changed": entry.changed,
        "parameters": entry.parameters,
        "quality": entry.quality,
    }


def _drop_last_line(path: Path) -> None:
    """Kept only for the one case where a line must not survive: never used.

    The append path derives before appending, so there is no half-recorded
    change to undo. This function exists as a guard against someone
    reintroducing the write-then-derive order without noticing the cost.
    """
    raise AssertionError("intent records are append-only; a failed change must never be written")


def _derive(
    settings: Settings, paths: RecordPaths, template: Template, revision: int
) -> Any:
    return derive(
        record_path=paths.intent_file,
        template_dir=template.directory,
        material=DEFAULT_MATERIAL,
        out_dir=paths.derived_dir,
        settings=settings,
        replay_to=revision,
    )


app = create_app()
