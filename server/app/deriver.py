"""Seam A: the deterministic deriver.

One call turns an RFQ and its design into geometry and production data:

    RFQ (customer, material, unmet requirements) + intent record + replay target
        + template folder
        -> GLB + STEP + simplified BOM + DFM violations + unmet requirements

Note what the input is.  Since ADR-0024 the design and the commercial layer are
two documents, so the deriver takes both: the *material* (and therefore the
density behind every mass figure) comes from the RFQ, while the parameters and
their history come from the intent record.  Handing the material in separately
would let a caller derive with a material that the RFQ on disk never recorded,
which is exactly the drift ADR-0018's "record the density used" is guarding
against.

What it deliberately does *not* do:

* it never touches geometry itself — every number comes back from the engine
  child process as JSON (ADR-0009/0010);
* it never falls back to a previous result.  A timeout, a refused code or a
  failed export raises `DerivationFailure`, and the caller must show it: a
  stale preview presented as current is worse than no preview (ADR-0013);
* it does not append to the intent record.  Recording a change belongs to the
  layer that knows which channel (direct edit vs NL) produced it.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app import dfm, intent
from app.engine import EngineSession
from app.errors import DerivationFailure, ErrorKind
from app.rfq import Material, Rfq, UnmetRequirement
from app.settings import Settings
from app.template import Template, load_template

#: `inspect.thickness` needs its threshold in an expression with a unit.
THICKNESS_MIN_EXPRESSION = f"{dfm.MIN_WALL_MM:g} mm"

_NUMBER = re.compile(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Z°]*)\s*$")

__all__ = ["Bom", "Derivation", "Material", "copy_export", "derive", "derive_entry", "derive_parameters"]


@dataclass(frozen=True)
class Bom:
    grade: str
    density_g_cm3: float | None
    density_source: str
    mass_g: float | None
    volume_mm3: float
    envelope_mm: tuple[float, float, float]
    envelope_kind: str = "axis_aligned_bounding_box"

    def as_dict(self) -> dict[str, Any]:
        return {
            "material_grade": self.grade,
            "density_g_cm3": self.density_g_cm3,
            "density_source": self.density_source,
            "mass_g": None if self.mass_g is None else round(self.mass_g, 2),
            "volume_mm3": round(self.volume_mm3, 2),
            "envelope_mm": {
                "x": round(self.envelope_mm[0], 2),
                "y": round(self.envelope_mm[1], 2),
                "z": round(self.envelope_mm[2], 2),
            },
            "envelope_kind": self.envelope_kind,
        }


@dataclass(frozen=True)
class Derivation:
    glb_path: Path
    step_path: Path
    bom: Bom
    violations: list[dfm.Violation]
    parameters: dict[str, str]
    template_id: str
    template_version: str
    engine_version: str
    code: str
    volume_mm3: float
    envelope_mm: tuple[float, float, float]
    unmet_requirements: tuple[UnmetRequirement, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def mass_g(self) -> float | None:
        return self.bom.mass_g

    def quality(self) -> dict[str, Any]:
        """The quality attributes an intent-record line has to carry (ADR-0023).

        Recorded at derivation time because a later reader cannot recover them:
        density lives on the RFQ and may change, mass is the number the customer
        asked about.
        """
        return {
            "volume_mm3": round(self.volume_mm3, 2),
            "mass_g": None if self.bom.mass_g is None else round(self.bom.mass_g, 2),
            "density_g_cm3": self.bom.density_g_cm3,
            "density_source": self.bom.density_source,
            "material_grade": self.bom.grade,
            "envelope_mm": [round(value, 2) for value in self.envelope_mm],
        }


def derive(
    *,
    rfq: Rfq,
    record_path: Path,
    template_dir: Path,
    out_dir: Path,
    settings: Settings,
    replay_to: int | None = None,
) -> Derivation:
    """Derive the design of `rfq` at `replay_to` (default: the last line)."""
    entry = intent.replay(record_path, replay_to)
    return derive_entry(
        entry=entry,
        template_dir=template_dir,
        material=rfq.material,
        out_dir=out_dir,
        settings=settings,
        rfq=rfq,
    )


def derive_entry(
    *,
    entry: intent.ChangeEntry,
    template_dir: Path,
    material: Material,
    out_dir: Path,
    settings: Settings,
    rfq: Rfq | None = None,
) -> Derivation:
    """Derive the design one log line describes.

    Split out from `derive` so a caller can build the *prospective* line for a
    change, derive it, and only append it once the geometry exists.  That is what
    keeps the record append-only: no line ever needs its quality attributes
    patched in afterwards, and no line describes a design that was never built.

    `rfq` is the commercial document the design belongs to; it is only needed for
    the unmet requirements the deliverable must carry (ADR-0021), never for the
    parameters — those come from the line.
    """
    template = load_template(template_dir)

    if entry.template_id != template.template_id:
        raise DerivationFailure(
            kind=ErrorKind.INVALID_PARAMETERS,
            message=(
                f"意图记录用的是模板 {entry.template_id},"
                f"却按 {template.template_id} 推导"
            ),
        )
    if entry.template_version != template.version:
        raise DerivationFailure(
            kind=ErrorKind.INVALID_PARAMETERS,
            message=(
                f"模板版本不符:记录写的是 {entry.template_version},"
                f"当前模板是 {template.version}"
            ),
            detail="模板升级会改变几何;要按旧模板重现,请检出该版本(ADR-0012/0023)。",
        )

    return derive_parameters(
        rfq=rfq,
        template_dir=template_dir,
        parameters=entry.parameters,
        sequence=entry.sequence,
        engine_version=entry.engine_version,
        material=material,
        out_dir=out_dir,
        settings=settings,
    )


def derive_parameters(
    *,
    rfq: Rfq | None = None,
    template_dir: Path,
    parameters: dict[str, str],
    sequence: int,
    engine_version: str,
    material: Material,
    out_dir: Path,
    settings: Settings,
) -> Derivation:
    """Derive a hypothetical parameter set without consulting the record.

    Kept separate so a caller can build a design *before* deciding whether to
    record it. The intent record is append-only (ADR-0023), so a change that
    fails must never have been written — the only way to guarantee that is to
    derive first and append second, never the reverse.
    """
    template = load_template(template_dir)
    engine_parameters = _engine_parameters(template, parameters)

    out_dir.mkdir(parents=True, exist_ok=True)
    # A fresh name per revision: a half-written file from a failed run must
    # never be mistaken for this run's output.
    stamp = f"{sequence:04d}"
    glb_path = out_dir / f"design-{stamp}.glb"
    step_path = out_dir / f"design-{stamp}.step"

    with EngineSession(
        cli=settings.cli_path,
        allow_paths=[settings.repo_root, out_dir],
        timeout_seconds=settings.derive_timeout_seconds,
    ) as engine:
        inserted = engine.call_command(
            "generator.insert",
            {"generator": str(template.directory), "parameters": engine_parameters},
        )
        if not isinstance(inserted, dict) or "volume_mm3" not in inserted:
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNAVAILABLE,
                message="引擎没有返回几何数据",
                detail=repr(inserted)[:1000],
            )

        measured = engine.call_tool("measure", {"summary": True})
        thickness = engine.call_command(
            "inspect.thickness", {"min": THICKNESS_MIN_EXPRESSION}
        )

        for path, fmt in ((glb_path, "glb"), (step_path, "step")):
            try:
                engine.call_command(
                    "file.export", {"path": str(path), "format": fmt}
                )
            except DerivationFailure as failure:
                raise DerivationFailure(
                    kind=ErrorKind.EXPORT_FAILED,
                    message=f"导出 {fmt.upper()} 失败:{failure.message}",
                    detail=failure.detail,
                ) from failure
            if not path.is_file() or path.stat().st_size == 0:
                raise DerivationFailure(
                    kind=ErrorKind.EXPORT_FAILED,
                    message=f"引擎声称导出了 {fmt.upper()},但文件不存在或为空:{path}",
                )

    envelope = _envelope_from(inserted, measured)
    volume = float(inserted.get("volume_mm3") or 0.0)
    mass_g = None
    if material.density_g_cm3 is not None:
        mass_g = volume * float(material.density_g_cm3) / 1000.0

    violations = dfm.check_draft(_degrees(engine_parameters["draft_angle"]))
    if isinstance(thickness, dict):
        violations += dfm.check_wall_thickness(thickness)

    return Derivation(
        glb_path=glb_path,
        step_path=step_path,
        bom=Bom(
            grade=material.grade,
            density_g_cm3=material.density_g_cm3,
            density_source=material.density_source,
            mass_g=mass_g,
            volume_mm3=volume,
            envelope_mm=envelope,
        ),
        violations=violations,
        parameters=dict(parameters),
        template_id=template.template_id,
        template_version=template.version,
        engine_version=engine_version,
        code=str(inserted.get("code") or ""),
        volume_mm3=volume,
        envelope_mm=envelope,
        unmet_requirements=rfq.unmet_requirements if rfq is not None else (),
        extra={
            "engine_parameters": engine_parameters,
            "bodies": inserted.get("bodies") or [],
            "faces": inserted.get("faces"),
            "thickness": thickness,
        },
    )


def _engine_parameters(template: Template, recorded: dict[str, str]) -> dict[str, Any]:
    """Turn recorded, unit-bearing strings into what `generator.insert` accepts.

    Two engine-side facts, both measured on 0.56.0 and easy to get wrong:

    * `generator.insert` wants *bare numbers* for decimal parameters
      (``"length": 120``); passing ``"120 mm"`` is refused with
      ``must be a number``.  Units live in `generator.toml`.
    * it wants *every* declared parameter — a partial set is refused with
      ```width`: has no value`` — so the template's defaults fill the gaps.
    """
    missing = [name for name in template.parameters if name not in recorded]
    if missing:
        raise DerivationFailure(
            kind=ErrorKind.CORRUPT_RECORD,
            message=f"意图记录缺少参数:{', '.join(missing)}",
        )

    resolved: dict[str, Any] = {}
    for name, spec in template.parameters.items():
        raw = recorded[name]
        if spec.is_numeric:
            resolved[name] = _number(raw)
        else:
            resolved[name] = str(raw)
    return resolved


def _number(raw: str) -> float:
    match = _NUMBER.match(raw if isinstance(raw, str) else str(raw))
    if not match:
        raise DerivationFailure(
            kind=ErrorKind.CORRUPT_RECORD,
            message=f"参数值不是数字:{raw!r}",
        )
    return float(match.group(1))


def _degrees(raw: Any) -> float:
    return _number(raw)


def _envelope_from(inserted: dict[str, Any], measured: Any) -> tuple[float, float, float]:
    """The AABB, from the engine (ADR-0020: axis-aligned, never a min-volume box)."""
    bbox = inserted.get("bbox_mm")
    if isinstance(bbox, list) and len(bbox) == 3:
        return tuple(float(value) for value in bbox)  # type: ignore[return-value]
    if isinstance(measured, dict):
        bodies = measured.get("bodies") or []
        if bodies:
            low = bodies[0]["bbox"]["min"]
            high = bodies[0]["bbox"]["max"]
            return tuple(float(high[i]) - float(low[i]) for i in range(3))  # type: ignore[return-value]
    raise DerivationFailure(
        kind=ErrorKind.ENGINE_UNAVAILABLE,
        message="引擎没有返回包围盒",
        detail=repr(inserted)[:1000],
    )


def copy_export(source: Path, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    return destination
