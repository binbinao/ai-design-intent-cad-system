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
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: Wall thickness below this is flagged as "below the suggested value".
MIN_WALL_MM = 2.0
#: Draft angle below this is flagged.  The bracket exposes 0.5–5 deg.
MIN_DRAFT_DEG = 1.0


@dataclass(frozen=True)
class Violation:
    """One DFM violation, in the shape the record and the UI both want."""

    rule: str
    actual: float
    threshold: float
    unit: str
    location: str
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "actual": self.actual,
            "threshold": self.threshold,
            "unit": self.unit,
            "location": self.location,
            "message": self.message,
        }


def check_draft(draft_angle_deg: float) -> list[Violation]:
    """Record-tier check: a bare numeric comparison, no geometry involved."""
    if draft_angle_deg >= MIN_DRAFT_DEG:
        return []
    return [
        Violation(
            rule="min_draft",
            actual=draft_angle_deg,
            threshold=MIN_DRAFT_DEG,
            unit="deg",
            location="template parameter draft_angle",
            message=(
                f"拔模角 {draft_angle_deg:g}° 低于建议值 {MIN_DRAFT_DEG:g}°,"
                "脱模可能拉伤;建议提高到 "
                f"{MIN_DRAFT_DEG:g}° 以上。"
            ),
        )
    ]


def check_wall_thickness(thickness_report: dict[str, Any]) -> list[Violation]:
    """Geometry-tier check over `inspect.thickness`.

    The engine reports per-body `below_min` counts and the thinnest point.  We
    report the thinnest measurement, because "the wall is 1.2 mm here" is
    actionable and "395 points are thin" is not.
    """
    violations: list[Violation] = []
    for body in thickness_report.get("bodies") or []:
        below = int(body.get("below_min") or 0)
        if below == 0:
            continue
        thinnest = body.get("thinnest") or {}
        thickness = float(thinnest.get("thickness") or 0.0)
        point = thinnest.get("point") or []
        where = ", ".join(f"{value:.1f}" for value in point)
        violations.append(
            Violation(
                rule="min_wall_thickness",
                actual=round(thickness, 3),
                threshold=MIN_WALL_MM,
                unit="mm",
                location=f"body {body.get('body')} at [{where}]"
                if where
                else f"body {body.get('body')}",
                message=(
                    f"{body.get('body')} 最薄处 {thickness:.2f} mm,"
                    f"低于建议值 {MIN_WALL_MM:g} mm({below} 个测点低于阈值);"
                    "注不满的风险集中在这些位置。"
                ),
            )
        )
    return violations
