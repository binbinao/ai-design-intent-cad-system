"""The record tier: the DFM answer that costs no rebuild (ADR-0011).

ADR-0011's split is only worth having if it changes what a parameter change
costs.  The minimum draft angle is judged from the record's own parameter value
against the part family's threshold, so "you set 0.8° where this family needs
1.5°" is a comparison, not a measurement — and a user who changes that one number
should see the verdict in the same round trip, not after an engine rebuild.

This module is that fast path.  Two things it deliberately does *not* do:

* **it never builds.**  There is no engine object here at all, which is why a
  caller can hand it a template and a parameter set and get an answer back.  The
  test that guards this replaces the engine constructor with one that raises, so
  the property is enforced rather than merely intended.
* **it never claims a measurement it did not make.**  The geometry on screen was
  built from an earlier parameter set, so its volume, weight and wall-thickness
  verdicts are carried forward *and labelled as carried*
  (`measured_at` / `stale_because` on the line, `geometry_pending` in the
  payload).  Presenting them as fresh would be the stale-geometry failure
  ADR-0013 forbids, just wearing a different hat.

## What the drift actually is, and why carrying it is the right trade

Draft angle is not geometrically free: it changes the draft faces, so it changes
the volume.  Measured on the pinned engine (0.56.0) with the shipped families at
their defaults:

    enclosure  draft 0.5 → 4 deg:  46075.03 → 45861.02 mm³   −214.01 mm³ (−0.464 %)
    bracket    draft 0.5 → 4 deg:  41758.77 → 41619.64 mm³   −139.13 mm³ (−0.333 %)

At the default PA66-GF30 density that is 0.29 g and 0.19 g — under half a percent
of a 62 g / 57 g part, against one engine rebuild of roughly 0.2 s (bracket) to
2.5 s (enclosure) on this machine.  Two options were rejected:

* *rebuild anyway, just for the numbers* — it throws away the immediacy that is
  the entire point of the record tier (ADR-0011 says so in as many words), to
  correct a figure by 0.3 %;
* *judge "pure record" parameters by name elsewhere* — `draft_angle` is not
  volumetrically inert, so a rule keyed on "this parameter does not touch
  geometry" would be false.  The rule here is narrower and true: **no DFM rule
  reads the volume**, so the verdict needs no rebuild, and the volume is a
  carried number until the next rebuild asks for one.

The debt is therefore explicit and self-clearing: any change that *does* move a
DFM-relevant dimension rebuilds, and that rebuild replaces the carried numbers
with measured ones.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app import dfm, intent
from app import parameters as parameters_module
from app.deriver import Bom, Derivation
from app.errors import DerivationFailure, ErrorKind
from app.mass import mass_g
from app.rfq import Material
from app.template import Template

__all__ = [
    "carried",
    "has_recorded_verdict",
    "is_record_tier_only",
    "judge",
    "pending_note",
    "read",
    "reweigh",
    "unchanged",
]


def is_record_tier_only(changes: Mapping[str, str]) -> bool:
    """Can this change set be judged without building anything?

    True only when the change set is non-empty and every name it touches is read
    by a record-tier rule.  A change that mixes a draft edit with a wall edit is
    a geometry change: the wall edit needs a body, and building one answers the
    draft question in the same breath.
    """
    if not changes:
        return False
    return set(changes) <= dfm.RECORD_TIER_PARAMETERS


def judge(
    template: Template,
    parameters: Mapping[str, str],
    *,
    volume_before_mm3: float = 0.0,
    mass_before_g: float | None = None,
) -> list[dfm.Violation]:
    """Every record-tier violation this parameter set produces, with its fix.

    The fix is arithmetic here — raise the draft to the family's threshold — and
    its *new* cost is not quoted, because costing it would mean building.  The
    sentence says so instead of guessing, and adopting the fix goes through the
    ordinary change route, which does rebuild and does measure.

    `volume_before_mm3` / `mass_before_g` are the carried geometry's numbers, so
    the row can still say what the part weighs today — a fact that did not change
    and that a reader comparing with the suggestion's promise needs.
    """
    degrees = _degrees(parameters.get("draft_angle"))
    if degrees is None or not template.min_draft_deg:
        # No declared threshold means no record-tier rule for this family
        # (`load_template` refuses such a template anyway, so this is a guard,
        # not a policy: inventing a number here is the cross-family leak).
        return []
    violations = dfm.check_draft(degrees, template.min_draft_deg)
    return [
        _with_fix(template, violation, degrees, volume_before_mm3, mass_before_g)
        for violation in violations
    ]


def carried(
    *,
    entry: intent.ChangeEntry,
    template: Template,
    owner: intent.ChangeEntry,
    material: Material,
    out_dir,
) -> Derivation:
    """A record-tier change: the design it describes, geometry borrowed from `owner`.

    `owner` is the line whose build is still on disk; `material` is what that
    build should be weighed with (`deriver.material_for`: the RFQ's current
    material for the head, the recorded one for a past position).
    """
    return _state(
        entry=entry,
        template=template,
        owner=owner,
        material=material,
        out_dir=out_dir,
        pending={"revision": owner.sequence, "note": pending_note(entry, owner)},
    )


def read(
    *,
    entry: intent.ChangeEntry,
    template: Template,
    material: Material,
    out_dir,
) -> Derivation:
    """An already-built line, read without building and without touching the engine.

    The counterpart of `carried` for a line whose own geometry is on disk: undo
    nothing, borrow nothing, just report what that build measured.  Used by the
    deliverable, which must ship the files it already has — re-deriving would
    rewrite a `design-NNNN.glb` that the browser is told to cache immutably
    (ADR-0013), so the bytes a customer received and the bytes a previewed page
    shows could drift apart.  The record read uses it for the same reason: a page
    load is not an excuse to run the engine.

    The caller must check `has_recorded_verdict` first: a line whose geometry-tier
    verdict was never recorded cannot answer "is the wall thin", and reporting an
    empty list would be the false negative ADR-0014 forbids.
    """
    return _state(
        entry=entry,
        template=template,
        owner=entry,
        material=material,
        out_dir=out_dir,
        pending=None,
    )


def unchanged(
    *,
    entry: intent.ChangeEntry,
    template: Template,
    owner: intent.ChangeEntry,
    material: Material,
    out_dir,
) -> Derivation:
    """A line that changed nothing (a marker, a refused sentence): `owner`'s design.

    Different from `carried` in the one sentence that matters.  A record-tier
    change moved a parameter, so its numbers are older than the values beside
    them and the line has to say so; a marker moved nothing, so there is no gap —
    the design of this revision *is* `owner`'s build, and telling the user the
    model is stale would be false.
    """
    return _state(
        entry=entry,
        template=template,
        owner=owner,
        material=material,
        out_dir=out_dir,
        pending=None,
    )


def reweigh(
    *,
    entry: intent.ChangeEntry,
    template: Template,
    owner: intent.ChangeEntry,
    material: Material,
    out_dir,
    note: str,
) -> Derivation:
    """The same geometry, weighed with a different material — no build, no files.

    This is the material-change answer (ADR-0024: swapping material is not a
    design change).  The volume and envelope are facts about geometry that did not
    move, so they come from the build that exists, and only the mass is recomputed
    (`volume × density`).  Nothing is exported: the revision's `design-NNNN.*`
    files belong to the build, and writing a new one here is how a revision ended
    up with two different volumes.
    """
    return _state(
        entry=entry,
        template=template,
        owner=owner,
        material=material,
        out_dir=out_dir,
        pending={"revision": owner.sequence, "note": note},
    )


def _state(
    *,
    entry: intent.ChangeEntry,
    template: Template,
    owner: intent.ChangeEntry,
    material: Material,
    out_dir,
    pending: dict[str, Any] | None,
) -> Derivation:
    """The derivation `entry` describes, with numbers from `owner`'s build.

    `owner.sequence <= entry.sequence` is an invariant, not a preference: a line
    may only borrow geometry that existed when it was written.  Handing in a later
    owner is how replaying position 2 used to return the model built at position
    3 — three fields each describing a different design, with nothing failing.
    """
    if owner.sequence > entry.sequence:
        raise DerivationFailure(
            kind=ErrorKind.CORRUPT_RECORD,
            message=(
                f"意图记录第 {entry.sequence} 行不能借用第 {owner.sequence} 行的几何:"
                "晚于它的构建在写下这一行时尚不存在"
            ),
            detail="几何归属必须由记录行自己决定,不能拿更晚的构建顶替(ADR-0013/0015)。",
            fields={"sequence": str(entry.sequence), "owner_sequence": str(owner.sequence)},
        )
    volume = float(owner.quality.get("volume_mm3") or 0.0)
    recorded_envelope = tuple(
        float(value) for value in (owner.quality.get("envelope_mm") or (0.0, 0.0, 0.0))
    )
    envelope = recorded_envelope if len(recorded_envelope) == 3 else (0.0, 0.0, 0.0)
    mass = mass_g(volume, material.density_g_cm3)

    inherited = _inherited_violations(owner)
    violations = [
        *judge(
            template,
            entry.parameters,
            volume_before_mm3=volume,
            mass_before_g=mass,
        ),
        *inherited,
    ]

    extra: dict[str, Any] = {
        "dfm": {
            "thresholds": {
                "min_wall_mm": dfm.MIN_WALL_MM,
                "min_draft_deg": template.min_draft_deg,
            },
            # Where the geometry-tier verdicts in this list came from.  A
            # client that wants to say "the wall was measured at revision N"
            # does not have to infer it from the violation ids.
            "measured_at": owner.sequence,
        },
    }
    if pending is not None:
        extra["pending_geometry"] = pending

    return Derivation(
        glb_path=out_dir / f"design-{owner.sequence:04d}.glb",
        step_path=out_dir / f"design-{owner.sequence:04d}.step",
        bom=Bom(
            grade=material.grade,
            density_g_cm3=material.density_g_cm3,
            density_source=material.density_source,
            mass_g=mass,
            volume_mm3=volume,
            envelope_mm=envelope,  # type: ignore[arg-type]
        ),
        violations=violations,
        parameters=dict(entry.parameters),
        template_id=template.template_id,
        template_version=template.version,
        engine_version=entry.engine_version,
        code=str(owner.quality.get("order_code") or ""),
        volume_mm3=volume,
        envelope_mm=envelope,  # type: ignore[arg-type]
        extra=extra,
    )


def pending_note(entry: intent.ChangeEntry, owner: intent.ChangeEntry) -> str:
    """One sentence saying the model on screen is older than the numbers beside it.

    Assembled from the change itself (ADR-0019: no model writes this), and it
    names the parameters so the user can tell *why* no rebuild was needed rather
    than reading a vague "updating".
    """
    touched = ", ".join(entry.changed) or "记录层参数"
    return (
        f"几何停在第 {owner.sequence} 版:第 {entry.sequence} 版只改了 {touched},"
        "属于记录层判定,不需要重建;模型、重量与壁厚结论仍是上一版实测的结果。"
    )


# -- helpers ---------------------------------------------------------------


def _inherited_violations(owner: intent.ChangeEntry) -> list[dfm.Violation]:
    """The geometry-tier verdict `owner`'s build produced, read back.

    Empty for a line written before this field existed: an older record's DFM
    state is genuinely unknown, and `main` falls back to deriving in that case
    rather than reporting "no violations".
    """
    recorded = owner.quality.get(dfm.QUALITY_VIOLATIONS)
    if not isinstance(recorded, list):
        return []
    return [dfm.violation_from_dict(item) for item in recorded if isinstance(item, dict)]


def has_recorded_verdict(entry: intent.ChangeEntry) -> bool:
    """Whether this line's geometry recorded its geometry-tier verdict at all.

    A record written before the verdict was stored cannot answer "is the wall
    thin" without a build, so the fast path must decline rather than report an
    empty list — the same rule ADR-0014 applies to any result that does not exist.
    """
    return isinstance(entry.quality.get(dfm.QUALITY_VIOLATIONS), list)


def _with_fix(
    template: Template,
    violation: dfm.Violation,
    current: float,
    volume_before_mm3: float,
    mass_before_g: float | None,
) -> dfm.Violation:
    """Attach the arithmetic fix: raise the draft to this family's threshold."""
    spec = template.parameters.get("draft_angle")
    label = (spec.label if spec else "") or "拔模角"
    unit = (spec.unit if spec else "") or "deg"

    target = float(violation.threshold)
    if spec is not None and spec.maximum is not None:
        target = min(target, float(spec.maximum))
    if target <= current:
        return dfm.replace_suggestion(
            violation,
            dfm.FixSuggestion(
                violation_id=violation.id,
                parameter="draft_angle",
                label=label,
                before=None,
                after=None,
                changes={},
                volume_before_mm3=volume_before_mm3,
                mass_before_g=mass_before_g,
                message=dfm.unfixable_message(
                    label=label,
                    template_id=template.template_id,
                    threshold=violation.threshold,
                    unit=unit,
                ),
            ),
        )

    before = f"{current:g} {unit}".strip()
    after = f"{target:g} {unit}".strip()
    return dfm.replace_suggestion(
        violation,
        dfm.FixSuggestion(
            violation_id=violation.id,
            parameter="draft_angle",
            label=label,
            before=before,
            after=after,
            changes={"draft_angle": after},
            volume_before_mm3=volume_before_mm3,
            mass_before_g=mass_before_g,
            message=dfm.record_tier_fix_message(
                label=label, before=before, after=after, mass_before_g=mass_before_g
            ),
        ),
    )


def _degrees(raw: Any) -> float | None:
    if raw is None:
        return None
    try:
        return parameters_module.coerce_number(raw)
    except Exception:  # noqa: BLE001 - a corrupt value is reported elsewhere
        return None
