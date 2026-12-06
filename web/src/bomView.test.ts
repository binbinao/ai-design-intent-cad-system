import { describe, expect, it } from "vitest";

import { bomRows, envelopeLabel, parseDensity } from "./bomView";
import type { Bom } from "./api";

const bom = (overrides: Partial<Bom> = {}): Bom => ({
  material_grade: "PA66-GF30",
  density_g_cm3: 1.36,
  density_source: "builtin_table",
  mass_g: 56.74,
  volume_mm3: 41717.63,
  envelope_mm: { x: 120, y: 60, z: 30 },
  envelope_kind: "axis_aligned_bounding_box",
  ...overrides,
});

const row = (rows: ReturnType<typeof bomRows>, term: string) => {
  const found = rows.find((entry) => entry.term.includes(term));
  if (!found) throw new Error(`no row for ${term}`);
  return found;
};

describe("the simplified BOM", () => {
  it("shows the grade, the density, where the density came from, and the weight", () => {
    const rows = bomRows(bom());

    expect(row(rows, "材料").value).toBe("PA66-GF30");
    expect(row(rows, "密度").value).toContain("1.36");
    expect(row(rows, "密度").value).toContain("g/cm³");
    // ADR-0018: the user has to be able to tell a looked-up density from one
    // they typed, so the source is spelled out beside the number.
    expect(row(rows, "密度").value).toContain("内置表");
    expect(row(rows, "重量").value).toContain("56.74");
  });

  it("says a user-supplied density came from the user, not the table", () => {
    const rows = bomRows(
      bom({ material_grade: "PP-T20 XZ9", density_g_cm3: 1.12, density_source: "user_input" }),
    );

    expect(row(rows, "密度").value).toContain("1.12");
    expect(row(rows, "密度").value).toContain("用户输入");
    expect(row(rows, "密度").value).not.toContain("内置表");
  });

  it("shows no weight at all when the density is missing", () => {
    // ADR-0018: an unfilled density makes every density-derived output
    // unavailable. Showing "0 g" or a number from a default would be worse than
    // showing nothing, because the user would believe it.
    const rows = bomRows(
      bom({ material_grade: "PP-T20 XZ9", density_g_cm3: null, density_source: "missing", mass_g: null }),
    );

    const weight = row(rows, "重量");
    expect(weight.value).toContain("不可用");
    expect(weight.value).not.toMatch(/\d/);

    const density = row(rows, "密度");
    expect(density.value).not.toMatch(/\d/);
    expect(density.value).toContain("未填写");
  });

  it("still shows the material and the envelope when the density is missing", () => {
    const rows = bomRows(bom({ density_g_cm3: null, density_source: "missing", mass_g: null }));

    expect(row(rows, "材料").value).toBe("PA66-GF30");
    expect(row(rows, "包络").value).toBe("120 × 60 × 30 mm");
  });

  it("labels the envelope as an axis-aligned bounding box, never as the real outline", () => {
    const rows = bomRows(bom());

    const envelope = row(rows, "包络");
    expect(envelope.term).toContain("轴对齐包围盒");
    expect(envelope.value).toBe("120 × 60 × 30 mm");
  });

  it("refuses to present any other envelope kind under the AABB label", () => {
    // If the server ever reports a different box, the label must not silently
    // claim it is axis-aligned — that is the confusion ADR-0020 guards against.
    expect(envelopeLabel("axis_aligned_bounding_box")).toContain("轴对齐包围盒");
    expect(envelopeLabel("oriented_bounding_box")).not.toContain("轴对齐");
  });
});

describe("reading a density the user typed", () => {
  it("accepts a plain decimal in g/cm³", () => {
    expect(parseDensity("1.12")).toBe(1.12);
    expect(parseDensity(" 1.36 ")).toBe(1.36);
  });

  it("refuses text, zero and negatives, because none of them is a density", () => {
    expect(parseDensity("")).toBeNull();
    expect(parseDensity("abc")).toBeNull();
    expect(parseDensity("0")).toBeNull();
    expect(parseDensity("-1.1")).toBeNull();
  });
});
