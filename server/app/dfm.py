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

from dataclasses import dataclass, replace
from typing import Any

#: Wall thickness below this is flagged as "below the suggested value".
#: Measured against the real engine: see `check_wall_thickness`.
MIN_WALL_MM = 2.0
#: The fallback minimum draft angle is deliberately *absent*: each part family
#: declares its own in `generator.toml` (`x-min-draft-deg`, read by
#: `template.load_template`), because a bracket and an enclosure are released by
#: different tools.  A module-level number here would be applied to whichever
#: family happened to run, which is the cross-family leak ticket #13 forbids.

#: The rules judged at the record tier, i.e. from parameter values alone.
#:
#: One set, used for two decisions that must never disagree: which violations a
#: change *produces* without a rebuild, and which inherited violations a rebuilt
#: verdict has to replace.  A rule that appears in one place and not the other
#: would either be checked twice or silently dropped.
RECORD_TIER_RULES = frozenset({"min_draft"})

#: The parameters the record-tier rules read.  A change set built only from these
#: can be judged without touching geometry (ADR-0011), which is what makes
#: `is_record_tier_only` an answer about the *verdict* and not about the volume:
#: `draft_angle` does move the geometry a little — measured, 0.5 → 4 deg shifts the
#: enclosure by −214.01 mm³ (−0.464 %) and the bracket by −139.13 mm³ (−0.333 %) —
#: but no DFM rule needs that number, so no rebuild needs to be paid for it.

#: Quality-attribute keys an intent-record line uses to say where its numbers came
#: from.  They live here, with the violations, because both modules that write
#: them (`deriver` measures, `record_tier` carries) have to spell them the same.
#:
#: `measured_at` is absent on a line that was derived — "measured" is the default
#: reading — and holds the line whose build produced the numbers otherwise.
QUALITY_MEASURED_AT = "measured_at"
#: Why those numbers are not this line's own, in a sentence the user can read.
QUALITY_STALE_BECAUSE = "stale_because"
#: The geometry-tier part of the verdict this line's geometry carries.  A
#: record-tier change cannot fix a thin wall, so that violation has to survive a
#: change that no longer rebuilds, or the list would report it as fixed.
QUALITY_VIOLATIONS = "violations"


def geometry_violations(violations: "list[Violation]") -> list[dict[str, Any]]:
    """The part of a verdict a line keeps: everything except the record-tier rules.

    The draft verdict is a function of a parameter the line already stores, so
    writing it down would be a second copy that could disagree with `check_draft`
    after a threshold change.  A wall verdict is a *measurement* of that geometry
    and cannot be recomputed without building, so it is the part worth recording.
    """
    return [
        violation.as_dict()
        for violation in violations
        if violation.rule not in RECORD_TIER_RULES
    ]
RECORD_TIER_PARAMETERS = frozenset({"draft_angle"})

#: The colour a violation's patch is painted in the preview.  One constant, so a
#: screenshot and the GLB it came from can be compared by eye.
HIGHLIGHT_COLOR = "#ff3b30"
#: Material-name prefix for a highlight patch.  `appearance.assign` names the
#: material it creates, and glTF carries that name through to the browser, which
#: is what lets a list row find its patch in the mesh.
HIGHLIGHT_PREFIX = "dfm-"


@dataclass(frozen=True)
class FixSuggestion:
    """The fix for one violation: which knob, to what value, costing how much.

    ADR-0007's whole claim is that "把壁厚从 1.2 改到 1.5,重量增加 12g" is
    product value — so every number here is *measured*, not estimated.  The
    volumes come from `batch {dry_run: true, report: true}`, which rebuilds the
    part for real and then restores its checkpoint; the masses are those volumes
    times the RFQ's density (`app.mass`), the same arithmetic the BOM uses.

    `changes` is exactly what an adoption would write to the intent record, so
    "adopt" is not a second, differently-computed edit: it is this dict.

    A violation the template cannot fix still gets a suggestion, with `changes`
    empty and `after` None.  The row then explains why instead of inventing a
    value — the same rule ADR-0014 applies to a result that does not exist.
    """

    violation_id: str
    parameter: str
    label: str
    before: str | None
    after: str | None
    changes: dict[str, str]
    volume_before_mm3: float
    volume_after_mm3: float | None = None
    mass_before_g: float | None = None
    mass_after_g: float | None = None
    mass_delta_g: float | None = None
    message: str = ""

    @property
    def adoptable(self) -> bool:
        """Whether clicking "adopt" would change the design."""
        return bool(self.changes)

    def as_dict(self) -> dict[str, Any]:
        return {
            "violation_id": self.violation_id,
            "parameter": self.parameter,
            "label": self.label,
            "before": self.before,
            "after": self.after,
            "changes": dict(self.changes),
            "adoptable": self.adoptable,
            "volume_before_mm3": round(self.volume_before_mm3, 2),
            "volume_after_mm3": (
                None if self.volume_after_mm3 is None else round(self.volume_after_mm3, 2)
            ),
            "mass_before_g": (
                None if self.mass_before_g is None else round(self.mass_before_g, 2)
            ),
            "mass_after_g": (
                None if self.mass_after_g is None else round(self.mass_after_g, 2)
            ),
            "mass_delta_g": (
                None if self.mass_delta_g is None else round(self.mass_delta_g, 2)
            ),
            "message": self.message,
        }


@dataclass(frozen=True)
class Violation:
    """One DFM violation, in the shape the record and the UI both want.

    `id` is stable for a given rule and piece of geometry, so a list row and the
    highlighted patch in the model resolve to each other in both directions.

    `highlight` is the 3D evidence: the body, the exact face index, a point on
    that face and the material name to look for in the GLB.  Record-tier
    violations (draft, judged from a parameter) have nothing to point at and
    carry `None`, which the UI reads as "no patch for this row".

    `suggestion` is the fix.  It is never absent: a violation the template cannot
    satisfy still carries one with no recommended change and a sentence saying
    what was searched, because an empty row would read as a bug rather than as
    an answer.
    """

    rule: str
    actual: float
    threshold: float
    unit: str
    location: str
    message: str
    id: str = ""
    highlight: dict[str, Any] | None = None
    suggestion: "FixSuggestion | None" = None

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
            "suggestion": None if self.suggestion is None else self.suggestion.as_dict(),
        }


def replace_suggestion(violation: Violation, suggestion: "FixSuggestion") -> Violation:
    """The same violation, now carrying its fix.

    A dataclass `replace` would do, but the rule that a suggestion's
    `violation_id` must match the violation it belongs to is worth stating once:
    a mismatched pair would let an "adopt" button apply one row's fix to another
    row's problem.
    """
    if suggestion.violation_id != violation.id:
        raise ValueError(
            f"修正建议属于 {suggestion.violation_id!r},不能挂到 {violation.id!r} 上"
        )
    return replace(violation, suggestion=suggestion)


def fix_message(
    *,
    label: str,
    before: str,
    after: str,
    mass_before_g: float | None,
    mass_after_g: float | None,
    mass_delta_g: float | None,
    volume_before_mm3: float,
    volume_after_mm3: float,
) -> str:
    """The sentence the user reads.  Assembled here, from measured numbers only.

    ADR-0019: this is a format string, not prose a model wrote.  Every slot is a
    value the engine measured or the template declared, which is why the wording
    can be reviewed, tested and changed in one place.
    """
    head = f"把{label}从 {before} 改到 {after}"
    if mass_before_g is not None and mass_after_g is not None and mass_delta_g is not None:
        trend = "增加" if mass_delta_g >= 0 else "减少"
        return (
            f"{head},重量 {mass_before_g:.2f} → {mass_after_g:.2f} g"
            f"({trend} {abs(mass_delta_g):.2f} g)。"
        )
    # No density means no grams (ADR-0018).  The volume cost is still real, so
    # report that and say plainly why the weight is missing.
    return (
        f"{head},体积 {volume_before_mm3:.2f} → {volume_after_mm3:.2f} mm³。"
        "未填材料密度,无法换算重量。"
    )


def unfixable_message(
    *, label: str, template_id: str, threshold: float, unit: str
) -> str:
    """What to say when no single-parameter change clears the rule.

    Deliberately not silent and deliberately not a guess: the user is told what
    was tried (every adjustable parameter, one at a time) and what the boundary
    is, so they can decide between accepting the wall and changing part family.
    """
    subject = label or "这一项"
    return (
        f"在模板 {template_id} 的可调范围里逐个试过单个参数,没有一处改动能让"
        f"{subject}达到建议值 {threshold:g} {unit};"
        "建议改用其他部件族,或接受当前取值并在设计说明里写明。"
    )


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


def record_tier_fix_message(
    *, label: str, before: str, after: str, mass_before_g: float | None
) -> str:
    """The fix for a violation judged from a parameter, with its cost honestly owed.

    Different from `fix_message` in exactly one place: the cost of raising the
    draft angle is a *geometry* measurement, and the fast path this sentence
    belongs to exists precisely to not build anything.  So the change is stated
    in full and the weight is named as still to be measured, instead of quoting
    the old weight as if it were the new one.
    """
    weight = (
        f"当前重量 {mass_before_g:.2f} g" if mass_before_g is not None else "当前重量不可用"
    )
    return (
        f"把{label}从 {before} 改到 {after};"
        "拔模角由记录层判定,不需要几何,所以这条建议不用重建就能给出;"
        f"{weight},改动后的重量要等下一次重建时实测。"
    )


def violation_from_dict(payload: dict[str, Any]) -> Violation:
    """One violation as an intent-record line carries it, read back.

    A per-line record of the geometry tier's verdict is what lets a later
    record-tier change keep reporting "the wall on screen is thin" without
    rebuilding to rediscover it (ADR-0011/0023).  The suggestion travels with it,
    because its masses are a property of that same unbuilt geometry.

    The payload is `Violation.as_dict()`, which is a *reading* of the value rather
    than a constructor argument list: it spells `adoptable` (derived from
    `changes`) and defaults `id`.  Both are reconstructed here rather than passed
    through, so the round trip stays exactly as wide as the dataclass.
    """
    suggestion = payload.get("suggestion")
    highlight = payload.get("highlight")
    return Violation(
        rule=str(payload["rule"]),
        actual=float(payload["actual"]),
        threshold=float(payload["threshold"]),
        unit=str(payload["unit"]),
        location=str(payload["location"]),
        message=str(payload["message"]),
        id=str(payload.get("id") or payload["rule"]),
        highlight=None if highlight is None else dict(highlight),
        suggestion=None if suggestion is None else _suggestion_from_dict(suggestion),
    )


def _suggestion_from_dict(payload: dict[str, Any]) -> FixSuggestion:
    """`FixSuggestion` from its `as_dict()` form, minus the derived `adoptable`."""
    return FixSuggestion(
        violation_id=str(payload.get("violation_id") or ""),
        parameter=str(payload.get("parameter") or ""),
        label=str(payload.get("label") or ""),
        before=payload.get("before"),
        after=payload.get("after"),
        changes={str(name): str(value) for name, value in (payload.get("changes") or {}).items()},
        volume_before_mm3=float(payload.get("volume_before_mm3") or 0.0),
        volume_after_mm3=(
            None
            if payload.get("volume_after_mm3") is None
            else float(payload["volume_after_mm3"])
        ),
        mass_before_g=(
            None if payload.get("mass_before_g") is None else float(payload["mass_before_g"])
        ),
        mass_after_g=(
            None if payload.get("mass_after_g") is None else float(payload["mass_after_g"])
        ),
        mass_delta_g=(
            None if payload.get("mass_delta_g") is None else float(payload["mass_delta_g"])
        ),
        message=str(payload.get("message") or ""),
    )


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
