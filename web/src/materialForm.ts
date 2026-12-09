/**
 * The material form, as pure state.
 *
 * ADR-0018's three steps are a *decision procedure*, so they live here rather
 * than in a click handler: given what the user typed into the grade box and the
 * density box, and the built-in table, the form knows one thing the DOM must not
 * have to guess — whether it can submit at all.
 *
 * The rule that matters: a grade the table does not know **cannot** be submitted
 * without a density. Not "submit and send null by accident" — the submit button
 * stays off and the form says the density is what it needs. The one deliberate
 * exception is `materialRequest(state, { pending: true })`: a user who confirms
 * the grade without a density is stating a fact ("this compound exists, the data
 * sheet is not here yet"), and the BOM then reports no weight rather than a
 * guess.
 */

import { parseDensity } from "./bomView";

/** One row of the built-in table as the form reads it (grade → density → source). */
export type DensityRow = {
  grade: string;
  density_g_cm3: number;
  source: string;
};

export type MaterialFormState = {
  grade: string;
  /** The table row that answers this grade, or null when it does not know it. */
  lookup: DensityRow | null;
  /** True when a density has to come from the user before submitting. */
  needsDensity: boolean;
  /** The density the BOM will use, or null while it is unknown. */
  densityGCm3: number | null;
  canSubmit: boolean;
  /** Why the form will not submit yet, or null. */
  error: string | null;
  /** A sentence explaining what happened, for the hint under the inputs. */
  notice: string;
};

function norm(grade: string): string {
  return grade.replace(/\s+/g, "").toUpperCase();
}

export function findDensity(table: DensityRow[], grade: string): DensityRow | null {
  const wanted = norm(grade);
  if (!wanted) return null;
  return table.find((row) => norm(row.grade) === wanted) ?? null;
}

export function materialForm(
  grade: string,
  densityText: string,
  table: DensityRow[],
): MaterialFormState {
  const cleaned = grade.trim();
  const lookup = findDensity(table, cleaned);

  if (!cleaned) {
    return {
      grade: cleaned,
      lookup: null,
      needsDensity: false,
      densityGCm3: null,
      canSubmit: false,
      error: null,
      notice: "输入材料牌号:BOM 记的就是这个料号。",
    };
  }

  if (lookup) {
    return {
      grade: cleaned,
      lookup,
      needsDensity: false,
      densityGCm3: lookup.density_g_cm3,
      canSubmit: true,
      error: null,
      notice: `内置表查出 ${lookup.grade} 的密度 ${lookup.density_g_cm3} g/cm³(来源:${lookup.source})。`,
    };
  }

  // The table cannot answer, so the density is the user's to supply. The system
  // does not fall back to anything.
  const typed = densityText.trim();
  if (!typed) {
    return {
      grade: cleaned,
      lookup: null,
      needsDensity: true,
      densityGCm3: null,
      canSubmit: false,
      error: null,
      notice: `内置表里没有 ${cleaned},请填写它的密度(g/cm³);不填不会给出重量。`,
    };
  }

  const density = parseDensity(typed);
  if (density === null) {
    return {
      grade: cleaned,
      lookup: null,
      needsDensity: true,
      densityGCm3: null,
      canSubmit: false,
      error: "密度要填正数(g/cm³),例如 1.12。",
      notice: `内置表里没有 ${cleaned},请填写它的密度(g/cm³)。`,
    };
  }

  return {
    grade: cleaned,
    lookup: null,
    needsDensity: true,
    densityGCm3: density,
    canSubmit: true,
    error: null,
    notice: `使用你填写的密度 ${density} g/cm³(来源:用户输入)。`,
  };
}

export type MaterialRequest = {
  grade: string;
  density_g_cm3?: number | null;
};

/**
 * The body `PUT /api/rfqs/{id}/material` gets.
 *
 * A looked-up grade sends no density at all, so the server re-resolves it from
 * the table and the record's provenance is the table's, not this form's. A
 * user-supplied density is sent as theirs.
 */
export function materialRequest(
  state: MaterialFormState,
  options: { pending?: boolean } = {},
): MaterialRequest {
  if (state.lookup) return { grade: state.grade };
  if (options.pending) return { grade: state.grade, density_g_cm3: null };
  return { grade: state.grade, density_g_cm3: state.densityGCm3 };
}
