"""DFM rules: the two-rule MVP set from ADR-0011.

Two tiers, and the split is the point:

* **record tier** — judged from parameter values alone, so it can answer before
  any geometry exists.  In the MVP that is the minimum draft angle.
* **geometry tier** — needs the built body, so it costs a rebuild.  That is the
  wall thickness, measured with `inspect.thickness`.

Thresholds are domain guesses pending real-part calibration (spec, "进入实现前
必须先闭合的事项"); they are named constants so calibration is a one-line change
and so the UI copy always quotes the same number the check used.

Deliberately *not* here: `inspect.draft` (it only reports view shading state,
`{angle, pull, type}`, with no per-face values) and `plastic.manage_rules`
(its `min_thickness`/`min_draft` fields feed feature defaults, they do not
report violations).  Both would look like checks and produce nothing.

## What `inspect.thickness`'s `min` compares against (measured on 0.56.0)

The spec left this open ("射线距离还是球体直径"), and a wrong answer would shift
every threshold systematically.  It is a **single-sided wall distance**: from a
point of the body's display mesh, along that face's inward normal, to the exact
face across.  Three readings from the pinned build settle it:

* the enclosure boss is two coaxial cylinders, outer r = 3.0 mm and hole
  r = 1.5 mm, so the ring is 1.5 mm.  `inspect.thickness` reports 1.4999 mm, and
  `inspect.measure` between the two faces independently reports 1.4999 mm.
* the same report's *thickest* value is 105.0 mm on a 105 x 65 x 37.5 mm part — a
  normal ray across the open cavity.  No 105 mm sphere fits in a 2.5 mm shell,
  so it cannot be a sphere diameter.
* `min` only changes `below_min`; the reported thinnest/thickest values do not
  move when it does (2 mm and 1.5 mm on the same part give 198 and 36 counts for
  the identical 1.4999 mm minimum).  `min` is a comparison threshold, not a
  measurement parameter.

So 1.5 mm of real wall reads as 1.5 mm, and `MIN_WALL_MM = 2.0` means two
millimetres of wall, not a 2 mm sphere.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: Wall thickness below this is flagged as "below the suggested value".
#: Measured against the real engine: see `check_wall_thickness`.
MIN_WALL_MM = 2.0
#: The fallback minimum draft angle is deliberately *absent*: each part family
#: declares its own in `generator.toml` (`x-min-draft-deg`, read by
#: `template.load_template`), because a bracket and an enclosure are released by
#: different tools.  A module-level number here would be applied to whichever
#: family happened to run, which is the cross-family leak ticket #13 forbids.

#: The colour a violation's patch is painted in the preview.  One constant, so a
#: screenshot and the GLB it came from can be compared by eye.
HIGHLIGHT_COLOR = "#ff3b30"
#: Material-name prefix for a highlight patch.  `appearance.assign` names the
#: material it creates, and glTF carries that name through to the browser, which
#: is what lets a list row find its patch in the mesh.
HIGHLIGHT_PREFIX = "dfm-"


@dataclass(frozen=True)
class Violation:
    """One DFM violation, in the shape the record and the UI both want.

    `id` is stable for a given rule and piece of geometry, so a list row and the
    highlighted patch in the model resolve to each other in both directions.

    `highlight` is the 3D evidence: the body, the exact face index, a point on
    that face and the material name to look for in the GLB.  Record-tier
    violations (draft, judged from a parameter) have nothing to point at and
    carry `None`, which the UI reads as "no patch for this row".
    """

    rule: str
    actual: float
    threshold: float
    unit: str
    location: str
    message: str
    id: str = ""
    highlight: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id or self.rule,
            "rule": self.rule,
            "actual": self.actual,
            "threshold": self.threshold,
            "unit": self.unit,
            "location": self.location,
            "message": self.message,
            "highlight": self.highlight,
        }


def check_draft(draft_angle_deg: float, minimum_deg: float) -> list[Violation]:
    """Record-tier check: a bare numeric comparison, no geometry involved.

    `minimum_deg` is the *part family's* threshold, taken from its template
    manifest, not a module constant: an enclosure's mould and a bracket's mould
    are different processes, and applying one family's number to the other is a
    wrong verdict that looks like a right one.
    """
    if draft_angle_deg >= minimum_deg:
        return []
    return [
        Violation(
            rule="min_draft",
            actual=draft_angle_deg,
            threshold=minimum_deg,
            unit="deg",
            location="template parameter draft_angle",
            message=(
                f"拔模角 {draft_angle_deg:g}° 低于本部件族建议值 {minimum_deg:g}°,"
                "脱模可能拉伤;建议提高到 "
                f"{minimum_deg:g}° 以上。"
            ),
            id="min_draft@draft_angle",
            # Judged from a parameter, so there is no face to paint.
            highlight=None,
        )
    ]


def check_wall_thickness(thickness_report: dict[str, Any]) -> list[Violation]:
    """Geometry-tier check over `inspect.thickness`.

    The engine reports per-body `below_min` counts and the thinnest point.  We
    report the thinnest measurement, because "the wall is 1.2 mm here" is
    actionable and "395 points are thin" is not.

    `actual` is the engine's measured thickness and `threshold` is the `min` the
    same call was given, so the two numbers in the UI provably come from one
    analysis.  A body with `below_min == 0` is compliant and contributes
    nothing — a compliant design has no violations, not empty ones.
    """
    violations: list[Violation] = []
    for body in thickness_report.get("bodies") or []:
        below = int(body.get("below_min") or 0)
        if below == 0:
            continue
        name = str(body.get("body") or "")
        thinnest = body.get("thinnest") or {}
        thickness = float(thinnest.get("thickness") or 0.0)
        point = [float(value) for value in (thinnest.get("point") or [])]
        face = thinnest.get("face")
        measured = int(body.get("measured") or 0)
        where = ", ".join(f"{value:.1f}" for value in point)
        violations.append(
            Violation(
                rule="min_wall_thickness",
                actual=round(thickness, 3),
                threshold=MIN_WALL_MM,
                unit="mm",
                location=f"body {name} at [{where}]" if where else f"body {name}",
                message=(
                    f"{name} 最薄处 {thickness:.2f} mm,"
                    f"低于建议值 {MIN_WALL_MM:g} mm"
                    f"({below}/{measured} 个测点低于阈值);"
                    "注不满的风险集中在这些位置。"
                ),
                id=f"min_wall_thickness@{name}",
                highlight={
                    "body": name,
                    "face": face,
                    "point": point,
                    # The engine names the material it creates; the browser finds
                    # the patch by this name.  Keep the two in one place.
                    "material": highlight_material_name("min_wall_thickness", name),
                }
                if name and face is not None and len(point) == 3
                else None,
            )
        )
    return violations


def highlight_material_name(rule: str, body: str) -> str:
    """The stable material name a violation's patch is painted under."""
    return f"{HIGHLIGHT_PREFIX}{rule}@{body}"
