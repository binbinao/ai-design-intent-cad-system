/**
 * What the DFM panel says when a parameter change did not rebuild.
 *
 * ADR-0011 splits the checks by what they need: the draft angle is judged from
 * the record, so its verdict is immediate, and the wall thickness needs the built
 * body, so its verdict is as old as the model on screen.  A record-tier change
 * therefore produces a state that no earlier panel had to describe:
 *
 *  - **one rule has just been answered**, from the parameter, in this round trip;
 *  - **another rule's answer is inherited**, and it is not about the numbers the
 *    user just typed — it is about the solid that is still on screen.
 *
 * Presenting the two together without saying which is which would let "the wall
 * is thin" read as a fresh measurement of a design that changed, and would let
 * "no wall violations" read as "the wall got fixed".  Neither is true.  So the
 * separation lives here, in one place with tests, rather than in render code.
 *
 * No DOM, no fetching: `main.ts` prints these strings.
 */

import type { Revision } from "./api";
import { RECORD_TIER_RULES } from "./dfmPresentation";
import type { Violation } from "./dfmPresentation";

/** The geometry a revision is showing: its own, or an earlier build's. */
export type GeometryAge = {
  /** True when the model on screen was built from an earlier parameter set. */
  carried: boolean;
  /** The revision whose build the model is, when `carried`. */
  measuredAt: number | null;
  /** One sentence from the server saying why nothing was rebuilt. */
  note: string | null;
};

/**
 * Where the geometry a revision shows came from.
 *
 * The server decides this and sends `geometry_pending`; this only turns it into
 * the three facts a label needs.  Missing means "built for this revision", which
 * is the ordinary case and must not be rendered as a warning.
 */
export function geometryAge(revision: Pick<Revision, "geometry_pending">): GeometryAge {
  const pending = revision.geometry_pending;
  if (!pending) return { carried: false, measuredAt: null, note: null };
  return {
    carried: true,
    measuredAt: pending.revision,
    note: pending.note,
  };
}

/**
 * What the preview's status line says about the revision on screen.
 *
 * A carried revision must not read as "已更新到第 N 版": nothing about the model
 * changed, only a parameter was judged.  Saying it did is the stale-geometry
 * failure ADR-0013 forbids, and it is also just false — which is why this is a
 * pure function with a test rather than a template string in the render code.
 */
export function previewStatus(
  revision: number,
  age: GeometryAge,
  viewingHistory: boolean,
): { text: string; tone: "ready" | "history" | "carried" } {
  if (viewingHistory) {
    return { text: `正在查看第 ${revision} 条之后的状态(非最新)`, tone: "history" };
  }
  if (age.carried) {
    return {
      text: `第 ${revision} 版已记录;模型仍是第 ${age.measuredAt} 版(本次不重建)`,
      tone: "carried",
    };
  }
  return { text: `已更新到第 ${revision} 版`, tone: "ready" };
}

/**
 * The hint a parameter row carries when a record-tier rule is unhappy with it.
 *
 * The acceptance criterion is "visible beside the parameter panel, without the
 * user asking for a check" — so the row the user is editing has to say it, not
 * only a list in another panel.  Keyed by parameter name because that is what
 * the row knows; the violation itself names the parameter it read.
 */
export function rowHint(
  parameter: string,
  violations: Violation[],
): string | null {
  for (const violation of violations) {
    if (!RECORD_TIER_RULES.has(violation.rule)) continue;
    if (!violation.location.includes(parameter)) continue;
    return (
      `本族要求 ${violation.threshold} ${violation.unit} 以上,` +
      `当前 ${violation.actual} ${violation.unit}`
    );
  }
  return null;
}

/** One line under the DFM heading, or null when there is nothing unusual to say. */export function recordTierNotice(age: GeometryAge): string | null {
  if (!age.carried) return null;
  return `拔模角这一项已按记录判定,无需重建;模型与壁厚结论仍是第 ${age.measuredAt} 版的实测结果。`;
}

/**
 * Whether a row's verdict is a leftover of the model rather than this revision's.
 *
 * Used to mark inherited rows, so the list cannot imply that a thin wall was just
 * re-measured on a solid that was never rebuilt.
 */
export function isInherited(rule: string, age: GeometryAge): boolean {
  return age.carried && !RECORD_TIER_RULES.has(rule);
}

/**
 * May the model stay on screen while this change is in flight?
 *
 * A rebuild is about to replace the geometry, so showing the old model with no
 * marker would present stale geometry as current (ADR-0013) — hence the overlay.
 * A record-tier change does not rebuild: the model it leaves is the one the
 * answer is about, and blanking it would be a flicker that teaches the user the
 * opposite of the truth ("changing the draft rebuilt something").
 *
 * `preview` is read only for its URL, which is the identity of the geometry
 * already on screen.  A revision that ends up carried keeps the same URL, so a
 * change that turns out to be record-tier arrives without a reload.
 */
export function keepsModelWhilePending(
  preview: { status: string; glbUrl?: string },
  change: { names: readonly string[]; lastBuiltUrl: string | null },
): boolean {
  if (preview.status !== "ready" || !preview.glbUrl) return false;
  if (change.names.length === 0) return false;
  return (
    change.names.every((name) => RECORD_TIER_PARAMETERS.has(name)) &&
    preview.glbUrl === change.lastBuiltUrl
  );
}

/** The parameters judged from the record, i.e. whose change needs no rebuild. */
export const RECORD_TIER_PARAMETERS: ReadonlySet<string> = new Set(["draft_angle"]);

/** A revision's violations, split by whether they are about numbers or the model. */export type SplitViolations = {
  /** Judged from the parameters the record now holds. */
  fromRecord: Violation[];
  /** Measured on the geometry on screen, which is older than the parameters. */
  fromGeometry: Violation[];
};

export function splitByTier(violations: Violation[]): SplitViolations {
  return {
    fromRecord: violations.filter((violation) => RECORD_TIER_RULES.has(violation.rule)),
    fromGeometry: violations.filter((violation) => !RECORD_TIER_RULES.has(violation.rule)),
  };
}

/**
 * The sentence above the list.
 *
 * The two tiers' counts are stated separately because they answer different
 * questions ("is my parameter legal?" vs "is this solid mouldable?"), and adding
 * them into one number would suggest one measurement produced both.
 */
export function dfmSummary(violations: Violation[], age: GeometryAge): string {
  const { fromRecord, fromGeometry } = splitByTier(violations);
  if (violations.length === 0) {
    return age.carried
      ? "拔模角已按记录判定,没有低于本族建议值;壁厚结论沿用上一版实测。"
      : "没有参数低于建议值。";
  }

  const parts: string[] = [];
  if (fromRecord.length > 0) {
    parts.push(`拔模角 ${fromRecord.length} 项按记录判定,低于本族建议值`);
  }
  if (fromGeometry.length > 0) {
    parts.push(
      age.carried
        ? `壁厚 ${fromGeometry.length} 项沿用第 ${age.measuredAt} 版实测`
        : `壁厚 ${fromGeometry.length} 项低于建议值`,
    );
  }
  return `${parts.join(";")}。`;
}
