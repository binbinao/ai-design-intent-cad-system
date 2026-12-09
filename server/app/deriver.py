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

import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from app import dfm, fixes, intent
from app.engine import EngineSession
from app.errors import DerivationFailure, ErrorKind
from app.mass import mass_g as mass_of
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

        Two additions beyond those numbers, both needed by the record tier's fast
        path (ticket #9):

        * the ordering code, because a later line that does not rebuild still has
          to be able to name the part a supplier would quote;
        * the geometry-tier part of the DFM verdict, because a change that no
          longer rebuilds cannot rediscover a thin wall — and reporting "no
          violations" after such a change would read as a fix that never happened.
        """
        return {
            "volume_mm3": round(self.volume_mm3, 2),
            "mass_g": None if self.bom.mass_g is None else round(self.bom.mass_g, 2),
            "density_g_cm3": self.bom.density_g_cm3,
            "density_source": self.bom.density_source,
            "material_grade": self.bom.grade,
            "envelope_mm": [round(value, 2) for value in self.envelope_mm],
            "order_code": self.code,
            dfm.QUALITY_VIOLATIONS: dfm.geometry_violations(self.violations),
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
    """Derive the design of `rfq` at `replay_to` (default: the last line).

    Which density is used depends on *which moment* is being shown, and the two
    cases answer different questions:

    * the latest state is the design **as it stands now**, so it is weighed with
      the material the RFQ currently quotes — switching material has to show in
      the weight immediately, even though the switch is not a design change;
    * an earlier position is a **historical fact**, so it is weighed with the
      density that line recorded (ADR-0018).  Using today's density would make
      the recorded mass unreproducible, which is the one thing the per-line
      density exists to prevent.
    """
    entry = intent.replay(record_path, replay_to)
    latest = intent.read_changes(record_path)[-1].sequence
    return derive_entry(
        entry=entry,
        template_dir=template_dir,
        material=material_for(entry, rfq, latest_sequence=latest),
        out_dir=out_dir,
        settings=settings,
        rfq=rfq,
    )


def material_for(
    entry: intent.ChangeEntry, rfq: Rfq, *, latest_sequence: int
) -> Material:
    """The material to weigh `entry` with (see `derive`).

    Falls back to the RFQ when the line predates the density being recorded, which
    keeps an old record openable instead of making its mass permanently unknown.
    """
    if entry.sequence >= latest_sequence:
        return rfq.material

    recorded = entry.quality
    grade = recorded.get("material_grade")
    if not grade or "density_g_cm3" not in recorded:
        return rfq.material
    density = recorded.get("density_g_cm3")
    return Material(
        grade=str(grade),
        density_g_cm3=None if density is None else float(density),
        density_source=str(recorded.get("density_source") or ""),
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

        # `generator.insert` only applies the parameters the *ordering code*
        # carries (measured on 0.56.0: on the enclosure that is the five
        # dimensional fields, so `boss_diameter` and friends are silently
        # dropped).  Everything else has to be pushed into the link afterwards,
        # or a parameter the panel shows would have no effect on the geometry —
        # and a fix suggestion naming that parameter could never come true.
        _apply_link_parameters(engine, inserted, template, engine_parameters)

        measured = engine.call_tool("measure", {"summary": True})
        volume = _volume_from(inserted, measured)

        # -- geometry tier, after the body exists (ADR-0011) -----------------
        thickness = engine.call_command(
            "inspect.thickness", {"min": THICKNESS_MIN_EXPRESSION}
        )

        violations = dfm.check_draft(_degrees(engine_parameters["draft_angle"]), template.min_draft_deg)
        if isinstance(thickness, dict):
            violations += dfm.check_wall_thickness(thickness)

        # ADR-0007's other half: every violation arrives with a fix whose cost
        # was measured.  This runs *before* the exports and before anything is
        # read back, because each probe is a `batch {dry_run: true}` that
        # rebuilds hypothetically and rolls itself back — the design, and the
        # numbers below, are the untouched ones.
        violations = fixes.suggest_fixes(
            engine,
            template=template,
            parameters=engine_parameters,
            violations=violations,
            component=inserted.get("component"),
            density_g_cm3=material.density_g_cm3,
            volume_mm3=volume,
        )

        # The 3D half of "where is it": paint each wall violation's face, so the
        # browser can point at the same patch the list row names.  The preview
        # GLB is exported with the paint on.
        violations, painted = _paint_highlights(engine, violations)

        # Both exports go to a staging directory inside `derived/` (the engine may
        # only write inside its allowed paths) and are moved into place only once
        # *both* exist.  A STEP failure used to leave the already-written GLB
        # behind, and the next settlement adopted that orphan as "the newest
        # build" — geometry the record never appended a line for.
        staging = Path(tempfile.mkdtemp(prefix=f".build-{stamp}-", dir=out_dir))
        try:
            staged_glb = staging / glb_path.name
            staged_step = staging / step_path.name
            _export(engine, staged_glb, "glb")

            # STEP is the production output and must not carry the preview's
            # decoration: painting a face changes the exported file's bytes even
            # though the geometry is untouched.  Un-painting (measured on 0.56.0)
            # returns the export to exactly the clean design's bytes.
            _unpaint(engine, painted)
            _export(engine, staged_step, "step")

            _commit_build(staged_glb, glb_path, staged_step, step_path)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    envelope = _envelope_from(inserted, measured)
    mass_g = mass_of(volume, material.density_g_cm3)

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
            "dfm": {
                # What the geometry tier actually measured, kept next to the
                # violations it produced so a reviewer can see the counts the
                # "198/396 points are thin" sentence came from.
                "thickness": thickness,
                "thresholds": {
                    "min_wall_mm": dfm.MIN_WALL_MM,
                    # This family's own number, so the payload cannot be read as
                    # "the app's threshold" — it is this part's.
                    "min_draft_deg": template.min_draft_deg,
                },
                "highlighted": painted,
                # The fixes, in the same order as the violations, so a client
                # that wants only the suggestions does not have to walk the
                # violation list.  Each is the measured cost of that one change.
                "suggestions": [
                    violation.suggestion.as_dict()
                    for violation in violations
                    if violation.suggestion is not None
                ],
            },
        },
    )


def _export(engine: EngineSession, path: Path, fmt: str) -> None:
    try:
        engine.call_command("file.export", {"path": str(path), "format": fmt})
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


def _commit_build(
    staged_glb: Path, glb_path: Path, staged_step: Path, step_path: Path
) -> None:
    """Move a finished build into place, GLB last.

    Both files are already complete in the staging directory, so the only failure
    left is a rename — and a rename is atomic within one filesystem.  The order
    matters: a GLB is what the preview serves, so it must never be visible for a
    revision whose STEP is not.  On any failure the staging directory is removed
    by the caller and the record's previous build is untouched.
    """
    os.replace(staged_step, step_path)
    try:
        os.replace(staged_glb, glb_path)
    except OSError:
        # Leave no half-build behind: the record has no line for this revision,
        # so a STEP with no GLB is debris rather than a build.
        step_path.unlink(missing_ok=True)
        raise


def _paint_highlights(
    engine: EngineSession, violations: list[dfm.Violation]
) -> tuple[list[dfm.Violation], list[dict[str, Any]]]:
    """Paint each violation's face, returning the violations and what was painted.

    A violation's `highlight` carries the face the engine measured, but the
    engine's paint command takes a *point* on a face, so the point comes from
    `body_topology`'s canonical pick point rather than from the display-mesh
    point that `inspect.thickness` reports.  Using the measured point works for
    planes but rounds off on cylinders, where the face is a whole surface.

    Painting is a view concern and never touches geometry: volume, mass and the
    envelope are all measured before this runs, and the assertion that they do
    not move is in `test_dfm_wall_thickness.py`.

    A violation whose face this build does not expose keeps its numbers but
    loses its `highlight`, because a wrong patch is worse than no patch — the
    same reasoning ADR-0014 applies to pretending a result exists.
    """
    updated: list[dfm.Violation] = []
    painted: list[dict[str, Any]] = []
    for violation in violations:
        highlight = violation.highlight
        if not highlight:
            updated.append(violation)
            continue
        topology = engine.call_tool("body_topology", {"body": highlight["body"]})
        faces = topology.get("faces") if isinstance(topology, dict) else None
        face = next(
            (item for item in (faces or []) if item.get("index") == highlight["face"]),
            None,
        )
        if face is None or not face.get("point"):
            updated.append(replace(violation, highlight=None))
            continue
        engine.call_command(
            "appearance.assign",
            {
                "faces": [face["point"]],
                "color": dfm.HIGHLIGHT_COLOR,
                "name": highlight["material"],
            },
        )
        painted.append(
            {
                "violation": violation.id,
                "body": highlight["body"],
                "face": highlight["face"],
                "point": face["point"],
                "material": highlight["material"],
            }
        )
        updated.append(
            replace(violation, highlight={**highlight, "point": list(face["point"])})
        )
    return updated, painted


def _unpaint(engine: EngineSession, painted: list[dict[str, Any]]) -> None:
    """Remove the preview's face paint before a production export.

    Best effort on purpose: the GLB is already written, so a failure here would
    only leave colour on a STEP file, and refusing the whole derivation over a
    cosmetic leftover would be worse for the user than a coloured STEP.
    """
    for patch in painted:
        try:
            engine.call_command(
                "appearance.assign", {"faces": [patch["point"]], "color": None}
            )
        except DerivationFailure:
            return


def _apply_link_parameters(
    engine: EngineSession,
    inserted: dict[str, Any],
    template: Template,
    engine_parameters: dict[str, Any],
) -> None:
    """Push the parameters `generator.insert` did not carry into the link.

    Measured on 0.56.0, and surprising enough to be worth stating: `insert` with
    an explicit `parameters` map applies **only the fields the ordering-code
    template mentions**.  On the enclosure that is `cavity_length`,
    `cavity_width`, `cavity_depth`, `wall_thickness` and `draft_angle`; the
    response's own `parameters` echo proves the other four were dropped, and
    changing `boss_diameter` from 6 to 10.5 through `insert` alone leaves the
    volume at 46011.98 mm³ while the same change through the link moves it to
    46478.50 mm³.

    That matters beyond cosmetics: the panel shows every declared parameter, and
    a fix suggestion can name any of them.  If a parameter never reaches the
    geometry, the design silently ignores the user's number and the suggestion's
    promised mass can never be delivered — so the link is where the rest go.

    A parameter the *design* does not declare (`closure_type` on the enclosure:
    the template documents it as recorded-but-not-driving) is dropped rather
    than fatal — there is nothing to build with it.  But a value the design *can*
    take and *refuses* (`boss_hole_diameter` wider than `boss_diameter`) is a
    real problem with the record and must be reported: deriving the defaults
    instead would show the user a model their record does not describe, which is
    exactly the stale-geometry failure ADR-0013 forbids.

    The two cases are told apart by the engine's own wording, because that is the
    only structure it offers: ``unknown parameter `x` `` means the model has no
    such knob, anything else is a build failure worth raising.
    """
    carried = {str(name) for name in (inserted.get("parameters") or {})}
    extras = {
        name: value for name, value in engine_parameters.items() if name not in carried
    }
    component = inserted.get("component")
    if not extras or component is None:
        return

    for name, value in extras.items():
        try:
            engine.call_command(
                "component.set_link_parameters",
                {"component": component, "parameters": {name: value}, "merge": True},
            )
        except DerivationFailure as failure:
            if "unknown parameter" in failure.message:
                continue
            raise DerivationFailure(
                kind=ErrorKind.INVALID_PARAMETERS,
                message=f"意图记录的参数 {name} = {value} 无法建出模型:{failure.message}",
                detail="引擎在链接参数后才报告这个组合不成立;记录里没有可用的几何。",
                fields={"parameter": name, "value": str(value)},
            ) from failure


def _volume_from(inserted: dict[str, Any], measured: Any) -> float:
    """The built body's volume, preferring the post-link measurement.

    `insert`'s own `volume_mm3` is measured before `_apply_link_parameters` ran,
    so it is only a fallback for a template whose geometry needs no extras.
    """
    if isinstance(measured, dict):
        total = (measured.get("total") or {}).get("volume_mm3")
        if total is not None:
            return float(total)
    return float(inserted.get("volume_mm3") or 0.0)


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
