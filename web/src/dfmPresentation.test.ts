import { describe, expect, it } from "vitest";

import {
  activeHighlightMaterials,
  geometryCheck,
  highlightFor,
  selectViolation,
  violationRows,
} from "../src/dfmPresentation";
import { empty, failed, startLoading, succeeded } from "../src/previewState";
import type { Violation } from "../src/dfmPresentation";

const WALL: Violation = {
  id: "min_wall_thickness@Housing",
  rule: "min_wall_thickness",
  actual: 1.4999,
  threshold: 2,
  unit: "mm",
  location: "body Housing at [11.4, 15.3, 10.5]",
  message: "Housing 最薄处 1.50 mm",
  highlight: {
    body: "Housing",
    face: 11,
    point: [11.395715871314396, 15.289364903187295, 10.5],
    material: "dfm-min-wall-thickness@Housing",
  },
};

const DRAFT: Violation = {
  id: "min_draft@draft_angle",
  rule: "min_draft",
  actual: 0.6,
  threshold: 1,
  unit: "deg",
  location: "template parameter draft_angle",
  message: "拔模角 0.6° 低于建议值 1°",
  highlight: null,
};

describe("violation rows", () => {
  it("gives each violation a row keyed by the same id as its highlight", () => {
    const rows = violationRows([WALL, DRAFT]);

    expect(rows.map((row) => row.id)).toEqual([WALL.id, DRAFT.id]);
    expect(rows[0]?.highlightMaterial).toBe(WALL.highlight?.material);
    expect(rows[0]?.highlighted).toBe(true);
  });

  it("quotes the actual value and the threshold, so the row says both", () => {
    const [row] = violationRows([WALL]);
    if (!row) throw new Error("expected one row");

    expect(row.actualText).toBe("1.50 mm");
    expect(row.thresholdText).toBe("2 mm");
    expect(row.summary).toContain("低于建议值");
    // "below the suggested value", never "failed" — this is a design boundary.
    expect(row.summary).not.toContain("不合格");
  });

  it("marks a record-tier violation as having nowhere to point in the model", () => {
    const [row] = violationRows([DRAFT]);
    if (!row) throw new Error("expected one row");

    expect(row.highlightMaterial).toBeNull();
    expect(row.highlighted).toBe(false);
  });

  it("shows no rows when the design is compliant", () => {
    expect(violationRows([])).toEqual([]);
  });
});

describe("highlight selection", () => {
  it("shows nothing highlighted until a row is picked", () => {
    expect(highlightFor([WALL, DRAFT], null)).toBeNull();
    expect(activeHighlightMaterials([WALL, DRAFT], null)).toEqual([]);
  });

  it("returns the picked violation's patch so the list row and model agree", () => {
    expect(highlightFor([WALL, DRAFT], WALL.id)).toEqual(WALL.highlight);
    expect(activeHighlightMaterials([WALL, DRAFT], WALL.id)).toEqual([
      WALL.highlight!.material,
    ]);
  });

  it("picking the same row again clears it, so the highlight does not stick", () => {
    expect(selectViolation(WALL.id, WALL.id)).toBeNull();
    expect(selectViolation(null, WALL.id)).toBe(WALL.id);
  });

  it("a row with no patch in the model still selects without inventing one", () => {
    expect(highlightFor([WALL, DRAFT], DRAFT.id)).toBeNull();
    expect(activeHighlightMaterials([WALL, DRAFT], DRAFT.id)).toEqual([]);
  });

  it("an unknown id selects nothing rather than leaking another violation's patch", () => {
    expect(highlightFor([WALL], "gone")).toBeNull();
  });
});

describe("geometry-tier loading state", () => {  it("is idle before anything runs", () => {
    expect(geometryCheck(empty()).phase).toBe("idle");
  });

  it("is visibly running while the derivation that carries the check is in flight", () => {
    const status = geometryCheck(startLoading(empty()));

    expect(status.phase).toBe("running");
    // The user has to be able to tell the delay is the wall-thickness check.
    expect(status.label).toContain("壁厚");
  });

  it("is done once geometry and its violations are back together", () => {
    const ready = succeeded(
      startLoading(empty()),
      {
        revision: 2,
        glbUrl: "/api/records/r1/preview/2.glb",
        envelopeMm: [105, 65, 37.5],
        violations: [WALL],
      },
    );

    const status = geometryCheck(ready);
    expect(status.phase).toBe("done");
    expect(status.violationCount).toBe(1);
  });

  it("does not carry an old revision's violations into a new one", () => {
    const ready = succeeded(empty(), {
      revision: 1,
      glbUrl: "/api/records/r1/preview/1.glb",
      envelopeMm: [105, 65, 37.5],
      violations: [WALL],
    });
    const reloading = startLoading(ready, 2);

    // In flight, the verdict about the model on screen must not be shown.
    expect(geometryCheck(reloading).phase).toBe("running");
    expect(geometryCheck(reloading).violationCount).toBe(0);
  });

  it("does not count a record-tier violation as something the wall check found", () => {
    // The label names the wall check, so counting a draft verdict in it would be
    // attributing one rule's answer to another (ADR-0011 keeps the tiers apart).
    const ready = succeeded(empty(), {
      revision: 3,
      glbUrl: "/api/records/r1/preview/2.glb",
      envelopeMm: [105, 65, 37.5],
      violations: [DRAFT],
    });

    const status = geometryCheck(ready);
    expect(status.violationCount).toBe(0);
    expect(status.label).toContain("通过");
    expect(status.label).not.toContain("1 处");
  });

  it("reports the failure instead of claiming the check finished", () => {
    const broken = failed(
      startLoading(empty()),
      { kind: "timeout", message: "引擎推导超时" },
      2,
    );

    expect(geometryCheck(broken).phase).toBe("failed");
    expect(geometryCheck(broken).label).toContain("超时");
  });
});
