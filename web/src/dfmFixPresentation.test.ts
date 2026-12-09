/**
 * How a fix suggestion is presented: one line of consequence per violated row.
 *
 * The wording of what to change is the *server's* (ADR-0019: assembled by
 * deterministic code from measured numbers), so this module owns exactly two
 * decisions:
 *
 *   - which parts of that sentence a row leads with, and which it keeps as
 *     detail — the cost has to be scannable without hiding the measurement;
 *   - whether an "adopt" control exists at all.  A suggestion the template
 *     cannot satisfy recommends nothing, and a control that would do nothing is
 *     a lie about what is available.
 */

import { describe, expect, it } from "vitest";

import { fixPresentation, fixSummary } from "../src/dfmPresentation";
import type { FixSuggestion } from "../src/dfmPresentation";

const MASS_FIX: FixSuggestion = {
  violation_id: "min_wall_thickness@Housing",
  parameter: "wall_thickness",
  label: "壁厚",
  before: "2.5 mm",
  after: "3.5 mm",
  changes: { wall_thickness: "3.5 mm" },
  adoptable: true,
  volume_before_mm3: 46011.98,
  volume_after_mm3: 66033.19,
  mass_before_g: 62.58,
  mass_after_g: 89.81,
  mass_delta_g: 27.23,
  message: "把壁厚从 2.5 mm 改到 3.5 mm,重量 62.58 → 89.81 g(增加 27.23 g)。",
};

const NO_MASS_FIX: FixSuggestion = {
  ...MASS_FIX,
  mass_before_g: null,
  mass_after_g: null,
  mass_delta_g: null,
  message: "把壁厚从 2.5 mm 改到 3.5 mm,体积 46011.98 → 66033.19 mm³。未填材料密度,无法换算重量。",
};

const NO_FIX: FixSuggestion = {
  violation_id: "min_wall_thickness@Housing",
  parameter: "",
  label: "",
  before: null,
  after: null,
  changes: {},
  adoptable: false,
  volume_before_mm3: 46011.98,
  volume_after_mm3: null,
  mass_before_g: 62.58,
  mass_after_g: null,
  mass_delta_g: null,
  message: "在模板 housing 的可调范围里逐个试过单个参数,没有一处改动能让这一项达到建议值 2 mm;建议改用其他部件族。",
};

describe("fix presentation", () => {
  it("leads with the change and states the measured cost", () => {
    const fix = fixPresentation(MASS_FIX);

    expect(fix.changeText).toBe("壁厚 2.5 mm → 3.5 mm");
    expect(fix.costText).toBe("重量 62.58 → 89.81 g(增加 27.23 g)");
    // The sentence the server assembled is still available verbatim.
    expect(fix.detail).toBe(MASS_FIX.message);
  });

  it("says the cost is unavailable rather than leaving it blank when density is missing", () => {
    const fix = fixPresentation(NO_MASS_FIX);

    expect(fix.costText).toContain("体积");
    expect(fix.costText).toContain("密度");
    expect(fix.costText).not.toContain("重量 62.58");
  });

  it("offers no adopt control when there is nothing to adopt", () => {
    const fix = fixPresentation(NO_FIX);

    expect(fix.adoptable).toBe(false);
    expect(fix.changes).toEqual({});
    // The reason still reaches the user: an empty row would read as a bug.
    expect(fix.changeText).toBe("");
    expect(fix.detail).toContain("模板");
  });

  it("exposes exactly the change an adopt request must send", () => {
    const fix = fixPresentation(MASS_FIX);

    expect(fix.adoptable).toBe(true);
    expect(fix.changes).toEqual({ wall_thickness: "3.5 mm" });
    expect(fix.violationId).toBe(MASS_FIX.violation_id);
  });

  it("summarises nothing for a design with no violations", () => {
    expect(fixSummary([])).toBeNull();
  });

  it("summarises how many fixes are adoptable out of how many rows", () => {
    const summary = fixSummary([MASS_FIX, NO_FIX]);

    if (!summary) throw new Error("expected a summary");
    expect(summary).toContain("2");
    expect(summary).toContain("1");
  });
});
