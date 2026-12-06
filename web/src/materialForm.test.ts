import { describe, expect, it } from "vitest";

import {
  materialForm,
  materialRequest,
  type DensityRow,
} from "./materialForm";

const table: DensityRow[] = [
  { grade: "PA66-GF30", density_g_cm3: 1.36, source: "供应商数据表典型值,ISO 1183" },
  { grade: "PP-T20", density_g_cm3: 1.05, source: "供应商数据表典型值,ISO 1183" },
];

describe("the material form", () => {
  it("looks a known grade up and needs nothing from the user", () => {
    const state = materialForm("PP-T20", "", table);

    expect(state.lookup?.density_g_cm3).toBe(1.05);
    expect(state.needsDensity).toBe(false);
    expect(state.canSubmit).toBe(true);
    expect(state.notice).toContain("1.05");
  });

  it("asks for the density when the table does not know the grade", () => {
    // ADR-0018: the system must not guess. So the form asks, and the answer has
    // to come from the user before anything is derived.
    const state = materialForm("PP-T20 XZ9", "", table);

    expect(state.lookup).toBeNull();
    expect(state.needsDensity).toBe(true);
    expect(state.canSubmit).toBe(false);
  });

  it("refuses to continue while an unknown grade has no density", () => {
    const empty = materialForm("PP-T20 XZ9", "   ", table);
    expect(empty.canSubmit).toBe(false);

    const junk = materialForm("PP-T20 XZ9", "abc", table);
    expect(junk.canSubmit).toBe(false);
    expect(junk.error).toBeTruthy();

    const filled = materialForm("PP-T20 XZ9", "1.12", table);
    expect(filled.canSubmit).toBe(true);
    expect(filled.densityGCm3).toBe(1.12);
    expect(filled.error).toBeNull();
  });

  it("ignores a density typed beside a grade the table can answer for", () => {
    // The looked-up value is the one the BOM will show, so a leftover draft in
    // the density box must not become the number behind the weight.
    const state = materialForm("PP-T20", "9.9", table);

    expect(state.lookup?.density_g_cm3).toBe(1.05);
    expect(state.canSubmit).toBe(true);
    expect(materialRequest(state)).toEqual({ grade: "PP-T20" });
  });

  it("cannot submit an empty grade", () => {
    expect(materialForm("  ", "", table).canSubmit).toBe(false);
  });

  it("sends the user's density as their own, marked as such", () => {
    const state = materialForm("PP-T20 XZ9", "1.12", table);

    expect(materialRequest(state)).toEqual({
      grade: "PP-T20 XZ9",
      density_g_cm3: 1.12,
    });
  });

  it("says a grade is pending confirmation when the user has confirmed it without a density", () => {
    // A real state: the compound exists, the data sheet has not arrived. The
    // request records the grade and an explicit null, and the BOM will then
    // carry no weight at all.
    const state = materialForm("PP-T20 XZ9", "", table);

    const pending = materialRequest(state, { pending: true });

    expect(pending).toEqual({ grade: "PP-T20 XZ9", density_g_cm3: null });
  });
});
