/**
 * The simplified BOM as rows a person reads, and the density field's parser.
 *
 * Two ADR rules are enforced here rather than in the DOM, because both are about
 * what the screen may *claim*, and a claim is worth testing without a browser:
 *
 *  - ADR-0018: when the density is missing, every density-derived output is
 *    unavailable, and the screen shows **no number at all** for it. A number
 *    from a default would teach the user to trust a figure nobody supplied.
 *  - ADR-0020: the three envelope numbers are an axis-aligned bounding box, and
 *    the label says so. Read as the part's real outline, the same numbers would
 *    mislead by 20 % on a part placed at an angle.
 */

import type { Bom } from "./api";

export type BomRow = {
  term: string;
  value: string;
  /** True when the row is a pending input rather than a measured fact. */
  pending?: boolean;
};

const SOURCE_LABELS: Record<string, string> = {
  builtin_table: "内置表",
  user_input: "用户输入",
  missing: "未填写",
};

/** Never fails: an unknown provenance is shown verbatim rather than hidden. */
export function densitySourceLabel(source: string): string {
  return SOURCE_LABELS[source] ?? source;
}

/**
 * The envelope's label, chosen from what the payload says the box *is*.
 *
 * Only the AABB claim is pre-approved (ADR-0020). Anything else keeps its own
 * name so the UI can never present a different box under the AABB label.
 */
export function envelopeLabel(kind: string): string {
  if (kind === "axis_aligned_bounding_box") return "包络(轴对齐包围盒)";
  return `包络(${kind})`;
}

/** Parse the density box. `null` means "not a density", never "use a default". */
export function parseDensity(raw: string): number | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const value = Number(trimmed);
  if (!Number.isFinite(value) || value <= 0) return null;
  return value;
}

const UNKNOWN = "不可用";
const PENDING = "未填写(重量与报价相关输出不可用)";

/**
 * The BOM table: material, density with its provenance, weight, and the envelope.
 *
 * Order matters — grade then density then weight reads as the arithmetic
 * (weight = volume × density) the user is checking, and the envelope sits last
 * because it is a separate question ("does it fit?").
 */
export function bomRows(bom: Bom): BomRow[] {
  const rows: BomRow[] = [
    { term: "材料", value: bom.material_grade || UNKNOWN },
  ];

  if (bom.density_g_cm3 === null) {
    // No number, and the row says why: the density is an input the user owes us.
    rows.push({ term: "密度", value: PENDING, pending: true });
  } else {
    rows.push({
      term: "密度",
      value: `${bom.density_g_cm3} g/cm³ (${densitySourceLabel(bom.density_source)})`,
    });
  }

  rows.push({
    term: "重量",
    value: bom.mass_g === null ? `${UNKNOWN}(缺密度)` : `${bom.mass_g.toFixed(2)} g`,
    pending: bom.mass_g === null,
  });

  rows.push({
    term: envelopeLabel(bom.envelope_kind),
    value: `${bom.envelope_mm.x} × ${bom.envelope_mm.y} × ${bom.envelope_mm.z} mm`,
  });

  rows.push({ term: "体积", value: `${bom.volume_mm3.toFixed(2)} mm³` });

  return rows;
}
