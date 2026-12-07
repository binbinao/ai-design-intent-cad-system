import { describe, expect, it } from "vitest";

import {
  SWITCH_LABEL,
  deliverableHref,
  deliverableState,
  toggleViolations,
} from "./deliverableExport";

const ready = (overrides: Partial<Parameters<typeof deliverableState>[0]> = {}) =>
  deliverableState({
    rfqId: "abc123",
    material: { grade: "PA66-GF30", densityGCm3: 1.36 },
    ...overrides,
  });

describe("the deliverable control", () => {
  it("offers the export when the density is known", () => {
    const state = ready();

    expect(state.canExport).toBe(true);
    expect(state.blockedReason).toBeNull();
    expect(state.href).toBe("/api/records/abc123/deliverable");
  });

  it("includes the design note by default, and says so", () => {
    // ADR-0021: the default is the ADR's decision, not an accident of a default
    // argument nobody read.
    const state = ready();

    expect(state.includeViolations).toBe(true);
    expect(state.switchLabel).toBe(SWITCH_LABEL);
    expect(state.switchLabel).toContain("默认开启");
    expect(state.note).toContain("设计说明");
    // The plain address is the one that carries the note: the server defaults to
    // including it, so an export link never has to pass a flag to be correct.
    expect(state.href).not.toContain("include_violations");
  });

  it("asks for the same archive minus the detail when the switch is off", () => {
    const state = toggleViolations(ready(), "abc123");

    expect(state.includeViolations).toBe(false);
    expect(state.href).toBe("/api/records/abc123/deliverable?include_violations=false");
    // The note states what is *different*; the rest of the deliverable is
    // unchanged, and the copy has to say so or the user will fear it is not.
    expect(state.note).toContain("其余不变");
    expect(state.note).toContain("不含 DFM 明细");
    // Toggling must not change anything but the switch.
    expect(state.canExport).toBe(true);
    expect(state.blockedReason).toBeNull();
  });

  it("toggles back to exactly the state it started from", () => {
    const on = ready();
    const off = toggleViolations(on, "abc123");
    const again = toggleViolations(off, "abc123");

    expect(again).toEqual(on);
  });

  it("refuses to export while the density is unfilled, and names what is missing", () => {
    // ADR-0018: a deliverable whose BOM has no weight is incomplete, so the
    // control is unavailable rather than producing one with a hole in it.
    const state = ready({ material: { grade: "PP-T20 XZ9", densityGCm3: null } });

    expect(state.canExport).toBe(false);
    expect(state.blockedReason).toContain("PP-T20 XZ9");
    expect(state.blockedReason).toContain("密度");
    expect(state.blockedReason).toContain("重量");
    // Still a switch, still on: the downgrade decision is independent of the
    // material being incomplete.
    expect(state.includeViolations).toBe(true);
  });

  it("keeps the switch's position across the density being filled in", () => {
    const blocked = deliverableState({
      rfqId: "abc123",
      material: { grade: "PP-T20 XZ9", densityGCm3: null },
      includeViolations: false,
    });
    const filled = ready({
      material: { grade: "PP-T20 XZ9", densityGCm3: 1.12 },
      includeViolations: blocked.includeViolations,
    });

    expect(filled.canExport).toBe(true);
    expect(filled.includeViolations).toBe(false);
    expect(filled.href).toBe("/api/records/abc123/deliverable?include_violations=false");
  });

  it("escapes the record id it is given", () => {
    expect(deliverableHref("a b", true)).toBe("/api/records/a%20b/deliverable");
  });
});
