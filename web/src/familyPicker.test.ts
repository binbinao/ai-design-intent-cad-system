/**
 * The part-family picker, as state: both families offered side by side, each
 * with its own numbers, and a switch that carries nothing across.
 *
 * Ticket #13's requirement is that a user can pick either family and then do the
 * same four things — change parameters, see geometry, see DFM violations, see the
 * BOM — without relearning the workflow.  That makes two things testable without
 * a browser:
 *
 *  1. the two families are distinguishable *before* choosing one, by the facts
 *     that actually differ (parameter count, minimum draft, order-code shape);
 *  2. switching is a clean start — no draft, refusal, conflict notice or family
 *     id from the previous design survives.
 */

import { describe, expect, it } from "vitest";

import {
  draftFloor,
  familyChoices,
  isSwitch,
} from "../src/familyPicker";
import type { Template } from "../src/parameterPanel";

const BRACKET: Template = {
  id: "bracket",
  name: "汽车注塑支架 / Automotive Injection Bracket",
  version: "sha256:aaa",
  min_draft_deg: 1.0,
  order_code_pattern:
    "BRK-{length}-{width}-{height}-W{wall_thickness}-D{draft_angle}-H{hole_diameter}-I{hole_inset}",
  parameters: [
    { name: "length", label: "总长", meaning: "沿 X 的长度。", type: "decimal", unit: "mm", default: 120, min: 40, max: 400 },
    { name: "width", label: "总宽", meaning: "沿 Y 的宽度。", type: "decimal", unit: "mm", default: 60, min: 20, max: 250 },
    { name: "height", label: "高度", meaning: "沿 Z 的高度。", type: "decimal", unit: "mm", default: 30, min: 10, max: 150 },
    { name: "wall_thickness", label: "壁厚", meaning: "料厚。", type: "decimal", unit: "mm", default: 2.5, min: 1, max: 6 },
    { name: "draft_angle", label: "拔模角", meaning: "拔模角。", type: "decimal", unit: "deg", default: 1.5, min: 0.5, max: 5 },
    { name: "hole_diameter", label: "安装孔径", meaning: "孔径。", type: "decimal", unit: "mm", default: 6, min: 2, max: 20 },
    { name: "hole_inset", label: "孔边距", meaning: "孔到边。", type: "decimal", unit: "mm", default: 12, min: 5, max: 60 },
  ],
};

const HOUSING: Template = {
  id: "housing",
  name: "汽车电子件外壳 / Automotive Electronics Enclosure",
  version: "sha256:bbb",
  min_draft_deg: 1.5,
  order_code_pattern:
    "ENC-{cavity_length}-{cavity_width}-{cavity_depth}-W{wall_thickness}-D{draft_angle}-B{boss_diameter}-H{boss_hole_diameter}-T{boss_height}",
  parameters: [
    { name: "cavity_length", label: "内腔长度", meaning: "内腔长。", type: "decimal", unit: "mm", default: 100, min: 40, max: 300 },
    { name: "cavity_width", label: "内腔宽度", meaning: "内腔宽。", type: "decimal", unit: "mm", default: 60, min: 30, max: 200 },
    { name: "cavity_depth", label: "内腔深度", meaning: "内腔深。", type: "decimal", unit: "mm", default: 35, min: 15, max: 150 },
    { name: "wall_thickness", label: "壁厚", meaning: "料厚。", type: "decimal", unit: "mm", default: 2.5, min: 1, max: 6 },
    { name: "draft_angle", label: "拔模角", meaning: "拔模角。", type: "decimal", unit: "deg", default: 1.5, min: 0.5, max: 5 },
    { name: "boss_diameter", label: "螺柱外径", meaning: "螺柱。", type: "decimal", unit: "mm", default: 6, min: 3, max: 15 },
    { name: "boss_hole_diameter", label: "螺柱底孔", meaning: "底孔。", type: "decimal", unit: "mm", default: 3, min: 1.5, max: 8 },
    { name: "boss_height", label: "螺柱高度", meaning: "螺柱高。", type: "decimal", unit: "mm", default: 8, min: 3, max: 40 },
    { name: "closure_type", label: "闭合方式", meaning: "闭合。", type: "choice", unit: "", default: "lip", values: ["snap", "lip", "screw"] },
  ],
};

const BOTH = [BRACKET, HOUSING];

describe("family picker", () => {
  it("offers both families side by side, in the server's order", () => {
    const choices = familyChoices(BOTH, null);

    expect(choices.map((choice) => choice.id)).toEqual(["bracket", "housing"]);
    expect(choices.every((choice) => choice.active === false)).toBe(true);
  });

  it("marks the open family without marking the other", () => {
    const choices = familyChoices(BOTH, "housing");

    expect(choices.find((c) => c.id === "housing")!.active).toBe(true);
    expect(choices.find((c) => c.id === "bracket")!.active).toBe(false);
  });

  it("shows each family's own parameter count and draft floor", () => {
    const choices = familyChoices(BOTH, null);
    const bracket = choices.find((c) => c.id === "bracket")!;
    const housing = choices.find((c) => c.id === "housing")!;

    expect(bracket.parameterCount).toBe(7);
    expect(housing.parameterCount).toBe(9);

    // The two numbers that differ, and that change a verdict.
    expect(bracket.minDraftDeg).toBe(1.0);
    expect(housing.minDraftDeg).toBe(1.5);
    expect(bracket.summary).toContain("1°");
    expect(housing.summary).toContain("1.5°");
  });

  it("quotes each family's own order code so the two are not mistaken for one", () => {
    const choices = familyChoices(BOTH, null);

    expect(choices[0]!.orderCodePattern).toContain("BRK-");
    expect(choices[1]!.orderCodePattern).toContain("ENC-");
    expect(choices[0]!.orderCodePattern).not.toBe(choices[1]!.orderCodePattern);
  });

  it("does not invent a draft floor for a family that declares none", () => {
    const undeclared: Template = { ...BRACKET, id: "mystery", min_draft_deg: undefined };
    const choice = familyChoices([undeclared], null)[0]!;

    expect(choice.minDraftDeg).toBe(0);
    expect(choice.summary).toContain("未声明");
    expect(draftFloor(undeclared)).toBeNull();
  });

  it("treats choosing a different family as a switch, and the open one as not", () => {
    expect(isSwitch("bracket", "housing")).toBe(true);
    expect(isSwitch("bracket", "bracket")).toBe(false);
    expect(isSwitch(null, "housing")).toBe(true);
  });
});
