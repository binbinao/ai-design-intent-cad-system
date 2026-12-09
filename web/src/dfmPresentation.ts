/**
 * How a DFM violation is presented: one row in the list, one patch in the model.
 *
 * Wall thickness is checked in the geometry tier (ADR-0011), so its answer only
 * exists after a derivation. That has two consequences this module owns:
 *
 *  - the list row and the 3D patch must resolve to each other in *both*
 *    directions, which they do by sharing an id and a material name;
 *  - while the derivation that carries the check is in flight the UI has to say
 *    so, because the user is otherwise looking at a model with no verdict yet.
 *
 * No three.js here. The viewer paints geometry; this decides which material
 * names are allowed to be lit up, and what each row reads.
 */

import type { Highlight, PreviewState, Violation, ViolationFix } from "./previewState";

export type { Highlight, Violation };

/**
 * A violation's fix, as the server measured it.
 *
 * Every number here came from a `batch {dry_run: true}` rebuild that rolled
 * itself back, so the cost is a measurement (ADR-0007). `adoptable` is false
 * when the template's own ranges could not clear the rule: the row then has a
 * reason and no button.
 *
 * The shape is declared in `previewState` — the module that owns every payload
 * the viewer is allowed to believe — and aliased here under the name this
 * presentation code reads it by, so there is one definition, not two.
 */
export type FixSuggestion = ViolationFix;

/** One fix, split into the two lines a row shows. */
export type FixView = {
  violationId: string;
  /** "壁厚 2.5 mm → 3.5 mm", or "" when nothing is recommended. */
  changeText: string;
  /** "重量 62.58 → 89.81 g(增加 27.23 g)", or the volume when density is missing. */
  costText: string;
  /** The server's full sentence, kept for the row body. */
  detail: string;
  /** Exactly what an adopt request must send; empty when there is nothing. */
  changes: Record<string, string>;
  adoptable: boolean;
};

export type ViolationRow = {
  id: string;
  rule: string;
  /** Where it is, in words, for the row's second line. */
  location: string;
  actualText: string;
  thresholdText: string;
  /** The sentence the row leads with: actual value against the suggestion. */
  summary: string;
  /** The deriver's longer explanation, kept for the row body. */
  detail: string;
  highlightMaterial: string | null;
  highlighted: boolean;
  /** The fix for this row, or null when the server could not compute one. */
  fix: FixView | null;
};

const DIGITS: Record<string, number> = { mm: 2, deg: 1 };

/**
 * A measured value keeps its precision, a threshold does not.
 *
 * "1.50 mm" is what the engine measured and rounding it to "1.5" would throw
 * away the fact that it is just under 1.5; "2 mm" is a spec number and trailing
 * zeros there would read as false precision. Keeping the two formatters apart
 * is what makes the row's contrast — 1.50 against 2 — legible.
 */
function formatMeasured(value: number, unit: string): string {
  const digits = DIGITS[unit] ?? 2;
  return unit ? `${value.toFixed(digits)} ${unit}` : value.toFixed(digits);
}

function formatThreshold(value: number, unit: string): string {
  const text = value.toFixed(DIGITS[unit] ?? 2).replace(/\.?0+$/, "");
  return unit ? `${text} ${unit}` : text;
}

/**
 * One row per violation, in the order the deriver produced them.
 *
 * "Actual" and "threshold" are deliberately separate strings: the point of the
 * row is that they disagree, and the framing around them says "低于建议值" — below
 * the suggested value — never "不合格", because this is a design boundary and
 * not a rejection (ADR-0007).
 *
 * The row leads with the comparison it is making rather than reusing the
 * deriver's prose, so the wording the user reads is the wording the UI owns;
 * the deriver's fuller sentence rides along as `detail`.
 */
export function violationRows(violations: Violation[]): ViolationRow[] {
  return violations.map((violation) => {
    const actual = formatMeasured(violation.actual, violation.unit);
    const threshold = formatThreshold(violation.threshold, violation.unit);
    return {
      id: violation.id,
      rule: violation.rule,
      location: violation.location,
      actualText: actual,
      thresholdText: threshold,
      summary: `${actual} 低于建议值 ${threshold}`,
      detail: violation.message,
      highlightMaterial: violation.highlight?.material ?? null,
      highlighted: violation.highlight !== null,
      fix: violation.suggestion ? fixPresentation(violation.suggestion) : null,
    };
  });
}

/**
 * One fix as the two lines a row shows.
 *
 * The split is a reading decision, not a data one: the change has to be
 * scannable ("壁厚 2.5 mm → 3.5 mm") and the cost has to sit right beside it,
 * because the pair is the product value (ADR-0007).  The server's full sentence
 * is kept as `detail` so the row never paraphrases a measurement.
 */
export function fixPresentation(suggestion: FixSuggestion): FixView {
  const changeText =
    suggestion.before && suggestion.after
      ? `${suggestion.label} ${suggestion.before} → ${suggestion.after}`
      : "";

  let costText: string;
  if (
    suggestion.mass_before_g !== null &&
    suggestion.mass_after_g !== null &&
    suggestion.mass_delta_g !== null
  ) {
    const trend = suggestion.mass_delta_g >= 0 ? "增加" : "减少";
    costText =
      `重量 ${suggestion.mass_before_g.toFixed(2)} → ${suggestion.mass_after_g.toFixed(2)} g` +
      `(${trend} ${Math.abs(suggestion.mass_delta_g).toFixed(2)} g)`;
  } else if (suggestion.volume_after_mm3 !== null) {
    // No density means no grams (ADR-0018).  The volume cost is still real.
    costText =
      `体积 ${suggestion.volume_before_mm3.toFixed(2)} → ` +
      `${suggestion.volume_after_mm3.toFixed(2)} mm³;未填材料密度,无法换算重量`;
  } else {
    costText = "";
  }

  return {
    violationId: suggestion.violation_id,
    changeText,
    costText,
    detail: suggestion.message,
    changes: suggestion.changes,
    adoptable: suggestion.adoptable && Object.keys(suggestion.changes).length > 0,
  };
}

/**
 * One sentence about the fixes as a group, or null when there are none.
 *
 * "3 条里有 2 条能一键改" is the thing a semi-professional needs before reading
 * row by row: it says the advice is actionable, and it says so without calling
 * anything a failure.
 */
export function fixSummary(suggestions: FixSuggestion[]): string | null {
  if (suggestions.length === 0) return null;
  const adoptable = suggestions.filter(
    (suggestion) => suggestion.adoptable && Object.keys(suggestion.changes).length > 0,
  ).length;
  if (adoptable === suggestions.length) {
    return `${suggestions.length} 条低于建议值的项都有可直接采纳的改法。`;
  }
  return `${suggestions.length} 条低于建议值的项里,${adoptable} 条有可直接采纳的改法,其余需要在模板外权衡。`;
}

/** The violation the user last picked, or null when nothing is picked. */
export function selectViolation(
  current: string | null,
  picked: string,
): string | null {
  return current === picked ? null : picked;
}

/**
 * The patch to light up for a picked row.
 *
 * An unknown id and a row with no patch both resolve to null: selecting a
 * record-tier violation must not leave some other violation's face glowing.
 */
export function highlightFor(
  violations: Violation[],
  selectedId: string | null,
): Highlight | null {
  if (selectedId === null) return null;
  return violations.find((violation) => violation.id === selectedId)?.highlight ?? null;
}

/**
 * Material names a viewer should emphasise.
 *
 * The GLB names each painted patch after its violation, so this is the whole
 * link between the list and the mesh: same string on both sides.
 */
export function activeHighlightMaterials(
  violations: Violation[],
  selectedId: string | null,
): string[] {
  const highlight = highlightFor(violations, selectedId);
  return highlight ? [highlight.material] : [];
}

export type GeometryCheckStatus =
  | { phase: "idle"; label: string; violationCount: 0 }
  | { phase: "running"; label: string; violationCount: 0 }
  | { phase: "done"; label: string; violationCount: number }
  | { phase: "failed"; label: string; violationCount: 0 };

/**
 * The DFM rules judged from the record rather than from the built body (ADR-0011).
 *
 * One copy, read by both views that need the distinction: this module must not
 * count a draft verdict in a sentence about the wall check, and
 * `recordTierView` must not mark a draft row as inherited.  Two copies would let
 * a new record-tier rule be counted in one place and labelled in the other.
 */
export const RECORD_TIER_RULES: ReadonlySet<string> = new Set(["min_draft"]);

/**
 * What to say about the geometry-tier check right now.
 *
 * The check cannot run before the body exists, so it shares the derivation's
 * latency (ADR-0011). Presenting that as "idle" would read as "checked, nothing
 * found", which is a different and wrong claim, so an in-flight derivation is
 * reported as running with the rule named.
 *
 * When a derivation finishes, the violations that belong to *that* revision are
 * the ones on the ready state — never a list carried over from an earlier one.
 */
export function geometryCheck(state: PreviewState): GeometryCheckStatus {
  switch (state.status) {
    case "empty":
      return { phase: "idle", label: "壁厚检查尚未运行", violationCount: 0 };
    case "loading":
      return {
        phase: "running",
        label: "正在检查壁厚(几何层检查,需重建)",
        violationCount: 0,
      };
    case "ready": {
      // Only the geometry tier's rows: this sentence names the wall check, so a
      // draft verdict — answered from the record, with no geometry involved —
      // would be another rule's answer wearing this rule's name.
      const count = state.violations.filter(
        (violation) => !RECORD_TIER_RULES.has(violation.rule),
      ).length;
      return {
        phase: "done",
        label: count === 0 ? "壁厚检查通过" : `壁厚检查发现 ${count} 处低于建议值`,
        violationCount: count,
      };
    }
    case "failed":
      return {
        phase: "failed",
        label: `壁厚检查未完成:${state.failure.message}`,
        violationCount: 0,
      };
    default: {
      const exhaustive: never = state;
      return exhaustive;
    }
  }
}
