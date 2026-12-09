"""Turning a DFM violation into a fix, with the cost really measured.

ADR-0007 asks for one sentence per violation: *which parameter, to what value,
and what it costs in grams*.  The grams are the part that cannot be estimated.
They come from `batch {dry_run: true, report: true}`, which

* really rebuilds the part (so the thickness check is a real measurement, not a
  parameter echo), and
* then unconditionally restores its checkpoint (so the search leaves the design,
  and its undo history, exactly as it found them).

Measured on 0.56.0 — see `docs/research/solidcraft-operational-report.md` A.2.
`batch` also refuses disk-writing steps in a dry run, which is why nothing here
can accidentally export.

## How a fix is found, and why it is a search rather than a rule

For a **record-tier** violation the fix is arithmetic: the draft angle was judged
against a threshold, so the fix raises it to that threshold.

For a **geometry-tier** violation there is no such formula.  The thin place is a
*consequence* of several dimensions — the enclosure's 1.5 mm ring is boss_diameter
minus boss_hole_diameter, and no change to `wall_thickness` moves it at all (all
four wall values from 2 mm to 6 mm leave the same 1.50 mm thinnest point).  A
hand-written rule ("raise the wall") would therefore be confidently wrong, so the
search probes the template's own numeric parameters and believes only what the
engine measured.

The search is bounded and deterministic:

1. one probe per (parameter, direction) at half the distance to that bound;
2. for the frugalest parameter that cleared, bisect toward its bound so the
   suggestion is the smallest change that works;
3. every value offered to the user is a state that was actually built and
   measured — nothing is interpolated.

If nothing clears, the violation still gets a suggestion, with no recommendation
and a sentence saying what was tried.  That is the honest answer: ADR-0014's rule
about not pretending a result exists applies to a fix too.

## Two measurement modes, for one reason

`batch {..., report: true}` returns the engine's own before/after/delta per body,
which is the cleanest possible evidence — and costs about seven times a batch
that omits it (measured on 0.56.0: eight probes take 1.96 s with `report`, 0.27 s
without).  A search spends a dozen or more probes, so it cannot afford that on
every one.

So the search measures cheaply: a `measure` step *inside* the dry run reads the
hypothetical body, which is the same rebuild without the before/after bookkeeping.
The single winning candidate is then re-measured once with `report: true`, and the
suggestion quotes the engine's own delta from that confirmation.  The number the
user reads is therefore a before/after/delta reported by the engine, while the
search that found it stays inside one derivation's budget.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from app import dfm
from app.errors import DerivationFailure
from app.mass import mass_g
from app.template import Template

__all__ = ["measure_candidates", "suggest_fixes"]

#: How far toward a bound a probe goes, as a fraction of the distance from the
#: current value.  Coarse first, then bisected to a tighter value for the one
#: parameter that worked — a probe costs a real rebuild.
COARSE = 0.5
#: A hard ceiling on rebuilds per violation.  The search stops rather than let a
#: pathological template turn one derivation into a hundred.
MAX_PROBES = 40
#: Decimal places a probe value is rounded to; the template's own numbers are
#: quoted to three, and a suggestion should not claim more precision than that.
_DIGITS = 3


@dataclass(frozen=True)
class Probe:
    """One hypothetical state that was really built and then rolled back."""

    parameter: str
    value: float
    cleared: bool
    volume_mm3: float
    #: `below_min` summed over every body, so "did it make another wall thin?"
    thin_points: int
    #: The engine's own before/after/delta, present only on a confirming probe.
    reported: dict[str, Any] | None = None


def suggest_fixes(
    engine: Any,
    *,
    template: Template,
    parameters: dict[str, Any],
    violations: list[dfm.Violation],
    component: Any,
    density_g_cm3: float | None,
    volume_mm3: float,
) -> list[dfm.Violation]:
    """Attach a suggestion to every violation, in the order they arrived.

    `engine` is the live session that already holds this design, and `parameters`
    are the numbers it was built with.  Nothing here mutates the design: every
    probe is a dry run, and the last thing each one does is roll back.

    The geometry-tier search runs at most once per derivation however many wall
    violations there are — two thin bodies are the same problem seen twice, and
    paying a dozen rebuilds for the second copy would double a derivation's
    latency for no new information.
    """
    if component is None:
        # Without a component handle there is nothing to vary.  Saying "no fix"
        # is better than leaving the row silently empty.
        return [
            dfm.replace_suggestion(
                violation,
                _unfixable(template, violation, volume_mm3, density_g_cm3),
            )
            for violation in violations
        ]

    wall_fix: dfm.FixSuggestion | None = None
    fixed: list[dfm.Violation] = []
    for violation in violations:
        if violation.rule == "min_wall_thickness":
            if wall_fix is None:
                wall_fix = _wall_fix(
                    engine,
                    template=template,
                    parameters=parameters,
                    component=component,
                    violation=violation,
                    density_g_cm3=density_g_cm3,
                    volume_mm3=volume_mm3,
                )
            # Re-pointed at this violation: the id is what an adopt request keys
            # on, and two thin bodies are two rows in the list.
            fixed.append(
                dfm.replace_suggestion(
                    violation, _repoint(wall_fix, violation)
                )
            )
            continue

        if violation.rule == "min_draft":
            suggestion = _draft_fix(
                engine,
                template=template,
                parameters=parameters,
                component=component,
                violation=violation,
                density_g_cm3=density_g_cm3,
                volume_mm3=volume_mm3,
            )
        else:
            suggestion = _unfixable(template, violation, volume_mm3, density_g_cm3)
        fixed.append(dfm.replace_suggestion(violation, suggestion))
    return fixed


def _repoint(suggestion: dfm.FixSuggestion, violation: dfm.Violation) -> dfm.FixSuggestion:
    """The same fix, attached to a different violation row."""
    if suggestion.violation_id == violation.id:
        return suggestion
    return replace(suggestion, violation_id=violation.id)


# -- the record tier: the fix is the threshold -------------------------------


def _draft_fix(
    engine: Any,
    *,
    template: Template,
    parameters: dict[str, Any],
    component: Any,
    violation: dfm.Violation,
    density_g_cm3: float | None,
    volume_mm3: float,
) -> dfm.FixSuggestion:
    """Raise the draft to the threshold, and measure what that costs."""
    spec = template.parameters.get("draft_angle")
    label = _label(template, "draft_angle")
    current = _value(parameters.get("draft_angle"))

    target = float(violation.threshold)
    if spec is not None and spec.maximum is not None:
        target = min(target, float(spec.maximum))
    target = round(target, _DIGITS)
    if current is None or target <= current:
        return _unfixable(template, violation, volume_mm3, density_g_cm3, parameter="draft_angle")

    probe = _probe(engine, component, "draft_angle", target, report=True)
    if probe is None:
        return _unfixable(template, violation, volume_mm3, density_g_cm3, parameter="draft_angle")

    return _suggestion(
        template,
        violation,
        parameter="draft_angle",
        label=label,
        before=current,
        after=target,
        unit=_unit(template, "draft_angle"),
        volume_before_mm3=volume_mm3,
        volume_after_mm3=probe.volume_mm3,
        density_g_cm3=density_g_cm3,
        reported=probe.reported,
    )


# -- the geometry tier: the fix has to be found ------------------------------


def _wall_fix(
    engine: Any,
    *,
    template: Template,
    parameters: dict[str, Any],
    component: Any,
    violation: dfm.Violation,
    density_g_cm3: float | None,
    volume_mm3: float,
) -> dfm.FixSuggestion:
    """Search the template's own knobs for a state where nothing is thin."""
    best = _search(engine, template, parameters, component, volume_mm3=volume_mm3)
    if best is None:
        return _unfixable(template, violation, volume_mm3, density_g_cm3)

    spec = template.parameters[best.parameter]
    return _suggestion(
        template,
        violation,
        parameter=best.parameter,
        label=_label(template, best.parameter),
        before=_value(parameters.get(best.parameter)),
        after=best.value,
        unit=spec.unit,
        volume_before_mm3=volume_mm3,
        volume_after_mm3=best.volume_mm3,
        density_g_cm3=density_g_cm3,
        reported=best.reported,
    )


def _search(
    engine: Any,
    template: Template,
    parameters: dict[str, Any],
    component: Any,
    *,
    volume_mm3: float,
) -> Probe | None:
    """The cheapest measured state in which no wall is below the suggestion.

    Cheap means the smallest |volume change| — which for a fixed density is the
    smallest |mass change|, so the comparison is on volume and the RFQ's density
    only enters the sentence the user reads.

    Each probe is a real rebuild, so the order matters as much as the answer:

    1. sweep every numeric parameter once, half-way to each bound, and keep the
       ones that clear;
    2. for the most *frugal* clearing parameter — the one whose coarse probe
       added least volume — bisect between the current value and that bound, so
       the suggestion is the smallest change that works rather than the first
       one that happened to.

    Nothing is interpolated: the value offered is always a state that was built
    and measured.  If no single move clears the rule, the answer is None and the
    caller says so instead of guessing.
    """
    coarse: list[Probe] = []
    spent = 0
    for name, spec in template.parameters.items():
        if not spec.is_numeric or name not in parameters:
            continue
        current = _value(parameters[name])
        if current is None:
            continue
        for bound in (spec.maximum, spec.minimum):
            if spent >= MAX_PROBES:
                break
            value = _toward(current, bound, COARSE)
            if value is None:
                continue
            probe = _probe(engine, component, name, value)
            spent += 1
            if probe is not None and probe.cleared:
                coarse.append(probe)

    if not coarse:
        return None

    # Refine the frugalest winner: the parameter and direction whose coarse
    # probe cost the least, narrowed by bisection to the tightest value that
    # still clears.  Only that one is refined — a second parameter would cost
    # another rebuild per step for a difference the user cannot act on better.
    seed = min(coarse, key=lambda probe: abs(probe.volume_mm3 - volume_mm3))
    refined = _bisect(engine, component, parameters, seed, budget=MAX_PROBES - spent)
    best = refined or seed

    # Re-measure the winner with the engine's own report.  The search had to be
    # cheap to fit in a derivation; the single sentence the user reads does not.
    confirmed = _probe(engine, component, best.parameter, best.value, report=True)
    return confirmed if confirmed is not None and confirmed.cleared else best


def _bisect(
    engine: Any,
    component: Any,
    parameters: dict[str, Any],
    seed: Probe,
    *,
    budget: int,
) -> Probe | None:
    """The tightest clearing value between the current value and `seed.value`.

    A monotone assumption, stated rather than hidden: for the parameter that
    cleared, we assume intermediate values are no worse than the ones further
    out.  That is true for the wall-thickness family (a bigger boss ring is
    monotonically thicker) and it is only ever used to *shrink* a change that was
    already measured to work — if the assumption fails on some other family, the
    result is merely a larger fix than necessary, never an unsafe one.
    """
    current = _value(parameters.get(seed.parameter))
    if current is None or budget <= 0:
        return None

    low, high = current, seed.value  # `low` does not clear, `high` does
    best = seed
    for _ in range(min(3, budget)):
        middle = round((low + high) / 2, _DIGITS)
        if abs(middle - low) < 1e-9 or abs(middle - high) < 1e-9:
            break
        probe = _probe(engine, component, seed.parameter, middle)
        if probe is None:
            # An unsupported middle value is not a reason to give up on the
            # fix we already have; stop narrowing and keep the outer answer.
            break
        if probe.cleared:
            best = probe
            high = middle
        else:
            low = middle
    return best


def _toward(current: float, bound: float | None, fraction: float) -> float | None:
    """A value `fraction` of the way from `current` to `bound`, or None."""
    if bound is None:
        return None
    delta = (float(bound) - current) * fraction
    value = round(current + delta, _DIGITS)
    if abs(value - current) < 1e-9:
        return None
    return value


# -- one rebuild, then roll back --------------------------------------------


def _probe(
    engine: Any, component: Any, parameter: str, value: float, *, report: bool = False
) -> Probe | None:
    """Build `parameter = value` hypothetically, measure it, and roll back.

    Returns None when the engine refused the value — a template can constrain its
    parameters (`the boss hole must fit inside the boss`), and a value that will
    not build is not a suggestion.

    `report=True` asks the engine for its own before/after/delta, which is the
    strongest evidence available and also the most expensive (see the module
    docstring).  The search uses the cheap form and only the winning candidate is
    re-measured with the report.
    """
    try:
        result = engine.call_tool(
            "batch",
            {
                "commands": [
                    {
                        "command": "component.set_link_parameters",
                        # `merge: true` changes only this knob, leaving the link's
                        # other parameters as the derivation left them.  Without
                        # it the engine *replaces* the link's parameter set, which
                        # would silently drop every other override and make the
                        # probe measure a different design than the user's.
                        "params": {
                            "component": component,
                            "parameters": {parameter: value},
                            "merge": True,
                        },
                    },
                    {"command": "inspect.thickness", "params": {"min": _min_expression()}},
                    {"command": "measure", "params": {"summary": True}},
                ],
                "dry_run": True,
                "verbose": False,
                **({"report": True} if report else {}),
            },
        )
    except DerivationFailure:
        # Refused, or the whole probe timed out.  Either way this candidate is
        # not a fix; the design is untouched because a dry run rolls back.
        return None
    if not isinstance(result, dict) or not result.get("ok"):
        return None

    bodies = _bodies_from(result)
    if bodies is None:
        return None
    thin = sum(int(body.get("below_min") or 0) for body in bodies)
    volume = _after_volume(result)
    if volume is None:
        return None
    return Probe(
        parameter=parameter,
        value=value,
        cleared=thin == 0,
        volume_mm3=volume,
        thin_points=thin,
        reported=result.get("report"),
    )


def _min_expression() -> str:
    return f"{dfm.MIN_WALL_MM:g} mm"


def _bodies_from(result: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The `inspect.thickness` step's per-body report, if the batch produced one."""
    for step in result.get("results") or []:
        if isinstance(step, dict) and "bodies" in step:
            bodies = step.get("bodies")
            if isinstance(bodies, list) and all(
                isinstance(body, dict) and "below_min" in body for body in bodies
            ):
                return bodies
    return None


def _after_volume(result: dict[str, Any]) -> float | None:
    """The hypothetical design's volume, from the engine's own report or a step.

    Prefers `report.bodies.changed[*].volume_mm3.after` (a confirming probe) and
    falls back to the `measure` step's total (a search probe, which omits the
    report for speed).
    """
    report = result.get("report") or {}
    changed = ((report.get("bodies") or {}).get("changed")) or []
    for body in changed:
        volume = body.get("volume_mm3") or {}
        if isinstance(volume, dict) and volume.get("after") is not None:
            return float(volume["after"])
    for step in result.get("results") or []:
        if isinstance(step, dict) and isinstance(step.get("total"), dict):
            total = step["total"].get("volume_mm3")
            if total is not None:
                return float(total)
    return None


# -- assembling the suggestion ----------------------------------------------


def _suggestion(
    template: Template,
    violation: dfm.Violation,
    *,
    parameter: str,
    label: str,
    before: float | None,
    after: float | None,
    unit: str,
    volume_before_mm3: float,
    volume_after_mm3: float,
    density_g_cm3: float | None,
    reported: dict[str, Any] | None = None,
) -> dfm.FixSuggestion:
    """Assemble the suggestion, quoting the engine's own delta when it has one.

    `reported` is the `report` block of a confirming dry run.  When present, the
    before/after pair comes from the *engine*, not from our two measurements —
    the engine's numbers are a single before/after of one rebuild, so a reader
    cannot be left wondering whether the two sides were measured the same way.
    """
    engine_delta = _volume_delta(reported)
    if engine_delta is not None:
        volume_before_mm3 = engine_delta[0]
        volume_after_mm3 = engine_delta[1]

    mass_before = mass_g(volume_before_mm3, density_g_cm3)
    mass_after = mass_g(volume_after_mm3, density_g_cm3)
    delta = None if mass_before is None or mass_after is None else mass_after - mass_before
    before_text = None if before is None else f"{before:g} {unit}".strip()
    after_text = None if after is None else f"{after:g} {unit}".strip()
    message = dfm.fix_message(
        label=label,
        before=before_text or "",
        after=after_text or "",
        mass_before_g=mass_before,
        mass_after_g=mass_after,
        mass_delta_g=delta,
        volume_before_mm3=volume_before_mm3,
        volume_after_mm3=volume_after_mm3,
    )
    return dfm.FixSuggestion(
        violation_id=violation.id,
        parameter=parameter,
        label=label,
        before=before_text,
        after=after_text,
        changes={parameter: after_text or ""},
        volume_before_mm3=volume_before_mm3,
        volume_after_mm3=volume_after_mm3,
        mass_before_g=mass_before,
        mass_after_g=mass_after,
        mass_delta_g=delta,
        message=message,
    )


def _volume_delta(reported: dict[str, Any] | None) -> tuple[float, float] | None:
    """The engine's own (before, after) volume for the one body it changed."""
    if not isinstance(reported, dict):
        return None
    changed = ((reported.get("bodies") or {}).get("changed")) or []
    for body in changed:
        volume = body.get("volume_mm3") or {}
        if isinstance(volume, dict) and volume.get("before") is not None and volume.get("after") is not None:
            return float(volume["before"]), float(volume["after"])
    return None


def _unfixable(
    template: Template,
    violation: dfm.Violation,
    volume_mm3: float,
    density_g_cm3: float | None,
    *,
    parameter: str = "",
) -> dfm.FixSuggestion:
    label = _label(template, parameter) if parameter else ""
    return dfm.FixSuggestion(
        violation_id=violation.id,
        parameter=parameter,
        label=label,
        before=None,
        after=None,
        changes={},
        volume_before_mm3=volume_mm3,
        mass_before_g=mass_g(volume_mm3, density_g_cm3),
        message=dfm.unfixable_message(
            label=label,
            template_id=template.template_id,
            threshold=violation.threshold,
            unit=violation.unit,
        ),
    )


def _label(template: Template, name: str) -> str:
    spec = template.parameters.get(name)
    if spec is None:
        return name
    return spec.label or name


def _unit(template: Template, name: str) -> str:
    spec = template.parameters.get(name)
    return spec.unit if spec is not None else ""


def _value(raw: Any) -> float | None:
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def measure_candidates(
    engine: Any, component: Any, parameter: str, value: float
) -> Probe | None:
    """Exposed for tests and for callers that want one hypothesis measured."""
    return _probe(engine, component, parameter, value, report=True)
