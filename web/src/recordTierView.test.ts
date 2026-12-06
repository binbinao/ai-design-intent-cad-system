/**
 * The DFM panel's record-tier copy and row split.
 *
 * The ticket's browser-facing criterion is "the violation is visible beside the
 * parameter panel without the user asking for a check".  That has a second half
 * which is easy to lose: while the draft verdict is fresh, the wall verdict is
 * *old*, and the panel has to say which is which.  These tests pin the wording
 * and the split, not any DOM.
 */

import { describe, expect, it } from "vitest";

import type { Revision } from "../src/api";
import type { Violation } from "../src/dfmPresentation";
import {
  dfmSummary,
  geometryAge,
  isInherited,
  keepsModelWhilePending,
  previewStatus,
  recordTierNotice,
  rowHint,
  splitByTier,
} from "../src/recordTierView";

const DRAFT: Violation = {
  id: "min_draft@draft_angle",
  rule: "min_draft",
  actual: 0.8,
  threshold: 1.5,
  unit: "deg",
  location: "template parameter draft_angle",
  message: "拔模角 0.8° 低于本部件族建议值 1.5°",
  highlight: null,
};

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
    point: [11.4, 15.3, 10.5],
    material: "dfm-min-wall-thickness@Housing",
  },
};

const built: Revision = {
  record_id: "r1",
  revision: 2,
  is_latest: true,
  latest_revision: 2,
  template: { id: "housing", version: "sha256:abc" },
  parameters: {},
  envelope_mm: [105, 65, 37.5],
  glb_url: "/api/records/r1/preview/design-0001.glb",
  step_url: "/x",
  conflict: null,
  volume_mm3: 46011.98,
  bom: {
    material_grade: "PA66-GF30",
    density_g_cm3: 1.36,
    density_source: "builtin_table",
    mass_g: 62.58,
    volume_mm3: 46011.98,
    envelope_mm: { x: 105, y: 65, z: 37.5 },
    envelope_kind: "axis_aligned_bounding_box",
  },
  violations: [DRAFT, WALL],
  dfm: {},
  engine_version: "0.56.0",
};

const carried: Revision = {
  ...built,
  revision: 3,
  latest_revision: 3,
  geometry_pending: {
    revision: 2,
    note: "几何停在第 2 版:第 3 版只改了 draft_angle,属于记录层判定,不需要重建。",
  },
};

describe("geometry age", () => {
  it("reports a freshly built revision as its own geometry", () => {
    const age = geometryAge(built);

    expect(age.carried).toBe(false);
    expect(age.measuredAt).toBeNull();
    // An ordinary revision must not be dressed up as a warning.
    expect(recordTierNotice(age)).toBeNull();
  });

  it("names the build a carried revision is showing", () => {
    const age = geometryAge(carried);

    expect(age.carried).toBe(true);
    expect(age.measuredAt).toBe(2);
    expect(age.note).toContain("第 3 版");
  });
});

describe("the record-tier notice", () => {
  it("says the draft was judged from the record and that nothing was rebuilt", () => {
    const notice = recordTierNotice(geometryAge(carried));

    if (!notice) throw new Error("expected a notice");
    expect(notice).toContain("无需重建");
    expect(notice).toContain("第 2 版");
    // The claim it must not make: that this is a measurement of the new state.
    expect(notice).not.toContain("刚刚实测");
  });
});

describe("which rows are inherited", () => {
  it("treats the wall rows as inherited once the model is older than the numbers", () => {
    const age = geometryAge(carried);

    expect(isInherited("min_wall_thickness", age)).toBe(true);
    // The draft verdict is the one the change actually produced.
    expect(isInherited("min_draft", age)).toBe(false);
  });

  it("treats nothing as inherited when the geometry is this revision's own", () => {
    const age = geometryAge(built);

    expect(isInherited("min_wall_thickness", age)).toBe(false);
    expect(isInherited("min_draft", age)).toBe(false);
  });
});

describe("whether the model may stay on screen while a change is in flight", () => {
  const ready = { status: "ready", glbUrl: "/api/records/r1/preview/design-0002.glb" };

  it("keeps the model for a draft-only change, because nothing will be rebuilt", () => {
    expect(
      keepsModelWhilePending(ready, {
        names: ["draft_angle"],
        lastBuiltUrl: ready.glbUrl,
      }),
    ).toBe(true);
  });

  it("overlays the model for a change that will rebuild", () => {
    expect(
      keepsModelWhilePending(ready, {
        names: ["wall_thickness"],
        lastBuiltUrl: ready.glbUrl,
      }),
    ).toBe(false);
  });

  it("treats a mixed change as a rebuild: one geometry parameter is enough", () => {
    expect(
      keepsModelWhilePending(ready, {
        names: ["draft_angle", "wall_thickness"],
        lastBuiltUrl: ready.glbUrl,
      }),
    ).toBe(false);
  });

  it("never keeps a model that is not the one the change was made against", () => {
    expect(
      keepsModelWhilePending(ready, {
        names: ["draft_angle"],
        lastBuiltUrl: "/api/records/r1/preview/design-0001.glb",
      }),
    ).toBe(false);
  });

  it("keeps nothing when there is no model yet", () => {
    expect(
      keepsModelWhilePending({ status: "loading" }, { names: ["draft_angle"], lastBuiltUrl: null }),
    ).toBe(false);
  });
});

describe("the preview's status line", () => {
  it("does not claim the model updated when only a parameter was judged", () => {
    const status = previewStatus(3, geometryAge(carried), false);

    expect(status.text).not.toContain("已更新到");
    expect(status.text).toContain("仍是第 2 版");
    expect(status.text).toContain("不重建");
    expect(status.tone).toBe("carried");
  });

  it("says it updated when the geometry really is this revision's", () => {
    expect(previewStatus(2, geometryAge(built), false)).toEqual({
      text: "已更新到第 2 版",
      tone: "ready",
    });
  });

  it("still prefers the history warning, which is about a bigger problem", () => {
    const status = previewStatus(2, geometryAge(carried), true);

    expect(status.tone).toBe("history");
    expect(status.text).toContain("非最新");
  });
});

describe("the hint a parameter row carries", () => {
  it("names the family's threshold and the user's actual value on the offending row", () => {
    const hint = rowHint("draft_angle", [DRAFT]);

    if (!hint) throw new Error("expected a hint");
    expect(hint).toContain("1.5");
    expect(hint).toContain("0.8");
  });

  it("says nothing on a row no record-tier rule is unhappy with", () => {
    expect(rowHint("draft_angle", [WALL])).toBeNull();
    expect(rowHint("wall_thickness", [DRAFT])).toBeNull();
    expect(rowHint("draft_angle", [])).toBeNull();
  });
});

describe("splitting the list by tier", () => {  it("separates the record-only verdict from the one about the model", () => {
    const split = splitByTier([DRAFT, WALL]);

    expect(split.fromRecord.map((item) => item.id)).toEqual([DRAFT.id]);
    expect(split.fromGeometry.map((item) => item.id)).toEqual([WALL.id]);
  });
});

describe("the summary line", () => {
  it("counts the two tiers separately so one number cannot imply one measurement", () => {
    const summary = dfmSummary([DRAFT, WALL], geometryAge(carried));

    expect(summary).toContain("拔模角 1 项");
    expect(summary).toContain("壁厚 1 项");
    expect(summary).toContain("第 2 版");
  });

  it("says the wall number is carried rather than re-measured when nothing is wrong", () => {
    const summary = dfmSummary([], geometryAge(carried));

    expect(summary).toContain("拔模角");
    expect(summary).toContain("沿用上一版");
  });

  it("claims a clean design plainly when its geometry is current", () => {
    expect(dfmSummary([], geometryAge(built))).toBe("没有参数低于建议值。");
  });
});
