/**
 * The parameter panel, as state transitions.
 *
 * No DOM is touched here and no test renders anything: what a semi-professional
 * sees is decided by the functions below, and the DOM layer only prints their
 * output.  The ticket's rules are pinned one test each:
 *
 *  - the panel lists *every* parameter the template declares, with a label, a
 *    meaning, a type, a legal range and a unit;
 *  - any of them can be edited, and the value the panel shows is always the one
 *    the record replays to — never an optimistic guess;
 *  - an out-of-range entry is refused with the legal range in the message;
 *  - a direct edit is recorded as 直接编辑;
 *  - when the other channel wrote first, the later write wins, both changes stay
 *    in the log, and the panel says so in words.
 */

import { describe, expect, it } from "vitest";

import {
  acknowledgeConflict,
  applied,
  beginEdit,
  cancelEdit,
  conflictNotice,
  emptyPanel,
  isSending,
  noteSent,
  opened,
  pendingRevision,
  refused,
  rows,
  sending,
  shouldSend,
  sourceLabel,
  submitEdit,
  type PanelState,
  type Template,
} from "../src/parameterPanel";

const BRACKET: Template = {
  id: "bracket",
  name: "汽车注塑支架",
  version: "sha256:abc",
  parameters: [
    {
      name: "length",
      label: "总长",
      meaning: "沿 X 方向的整体长度。",
      type: "decimal",
      unit: "mm",
      default: 120,
      min: 40,
      max: 400,
    },
    {
      name: "wall_thickness",
      label: "壁厚",
      meaning: "壳体壁的料厚。",
      type: "decimal",
      unit: "mm",
      default: 2.5,
      min: 1,
      max: 6,
    },
    {
      name: "draft_angle",
      label: "拔模角",
      meaning: "拔模面倾角。",
      type: "decimal",
      unit: "deg",
      default: 1.5,
      min: 0.5,
      max: 5,
    },
  ],
};

const HOUSING: Template = {
  id: "housing",
  name: "汽车电子件外壳",
  version: "sha256:def",
  parameters: [
    {
      name: "closure_type",
      label: "闭合方式",
      meaning: "上盖与壳体的连接方式。",
      type: "choice",
      unit: "",
      default: "lip",
      values: ["snap", "lip", "screw"],
    },
  ],
};

const DEFAULTS: Record<string, string> = {
  length: "120 mm",
  wall_thickness: "2.5 mm",
  draft_angle: "1.5 deg",
};

function open(template: Template = BRACKET): PanelState {
  return opened(emptyPanel(), template, {
    record_id: "r1",
    revision: 1,
    parameters: DEFAULTS,
    envelope_mm: [120, 60, 30],
    glb_url: "/api/records/r1/preview/design-0001.glb",
    conflict: null,
  });
}

describe("parameter panel", () => {
  it("lists every declared parameter with label, meaning, type, range and unit", () => {
    const listed = rows(open());

    expect(listed.map((row) => row.name)).toEqual(["length", "wall_thickness", "draft_angle"]);
    expect(listed[0]).toMatchObject({
      label: "总长",
      meaning: "沿 X 方向的整体长度。",
      type: "decimal",
      unit: "mm",
      range: "40–400 mm",
    });
    // Not just the identifier repeated: the label is the template's own word.
    expect(listed[1]!.label).toBe("壁厚");
    expect(listed[1]!.range).toBe("1–6 mm");
    expect(listed[2]!.range).toBe("0.5–5 deg");
  });

  it("states the allowed values instead of a range for a choice parameter", () => {
    const row = rows(open(HOUSING))[0]!;

    expect(row.type).toBe("choice");
    expect(row.range).toBe("snap / lip / screw");
    expect(row.value).toBe("lip");
  });

  it("shows the value the record holds, falling back to the template default", () => {
    const listed = rows(open());

    expect(listed.map((row) => row.value)).toEqual(["120 mm", "2.5 mm", "1.5 deg"]);
    // An untouched panel already has a value in every row: it is showing the
    // state the record replays to, which for a new record is the defaults.
    expect(listed.every((row) => row.value !== "")).toBe(true);
  });

  it("lets any parameter be edited and asks the server to re-derive it", () => {
    for (const [name, value] of [
      ["length", "200 mm"],
      ["wall_thickness", "3 mm"],
      ["draft_angle", "2 deg"],
    ] as const) {
      const request = submitEdit(beginEdit(open(), name, value), name);

      expect(request).toEqual({
        record_id: "r1",
        base_revision: 1,
        source_channel: "direct_edit",
        changes: { [name]: value },
      });
    }
  });

  it("fills in the unit when the user types only a number", () => {
    const request = submitEdit(beginEdit(open(), "length", "200"), "length");

    expect(request!.changes).toEqual({ length: "200 mm" });
  });

  it("drops a draft that the user abandoned", () => {
    const typed = beginEdit(open(), "length", "200 mm");

    expect(rows(cancelEdit(typed, "length"))[0]!.draft).toBe("");
    expect(rows(cancelEdit(typed, "length"))[0]!.value).toBe("120 mm");
  });

  it("says which version is being built while the edit is in flight", () => {
    const inFlight = sending(beginEdit(open(), "length", "200 mm"));

    expect(isSending(inFlight)).toBe(true);
    expect(pendingRevision(inFlight)).toBe(2);
    // The draft is visible, but the row's `value` is still the recorded one, so
    // the panel never claims a number the design does not have.
    const row = rows(inFlight)[0]!;
    expect(row.draft).toBe("200 mm");
    expect(row.value).toBe("120 mm");
  });

  it("refuses an out-of-range entry before it becomes a request, naming the range", () => {
    const tooLong = beginEdit(open(), "length", "9999 mm");

    expect(submitEdit(tooLong, "length")).toBeNull();
    const row = rows(tooLong)[0]!;
    expect(row.refusal).not.toBeNull();
    expect(row.refusal!.message).toContain("40–400 mm");
    expect(row.refusal!.parameter).toBe("length");
    // The field goes back to the value the design actually has: an input that
    // keeps showing 9999 would be a number the record does not contain.
    expect(row.draft).toBe("");
    expect(row.value).toBe("120 mm");
  });

  it("refuses an out-of-range entry in the other direction too", () => {
    const tooThin = beginEdit(open(), "wall_thickness", "0.5 mm");

    expect(submitEdit(tooThin, "wall_thickness")).toBeNull();
    expect(rows(tooThin)[1]!.refusal!.message).toContain("1–6 mm");
  });

  it("refuses text that is not a number", () => {
    const garbage = beginEdit(open(), "length", "长一点");

    expect(submitEdit(garbage, "length")).toBeNull();
    expect(rows(garbage)[0]!.refusal!.message).toContain("40–400 mm");
  });

  it("refuses a value outside a choice's list, naming the values", () => {
    const bad = beginEdit(open(HOUSING), "closure_type", "glue");

    expect(submitEdit(bad, "closure_type")).toBeNull();
    expect(rows(bad)[0]!.refusal!.message).toContain("snap");
  });

  it("takes the legal range from the server when the server is the one refusing", () => {
    const inFlight = sending(beginEdit(open(), "length", "120 mm"));

    const after = refused(inFlight, {
      kind: "invalid_parameters",
      message: "参数 length 的取值 9999 超出范围 40..400 mm",
      fields: {
        parameter: "length",
        value: "9999",
        minimum: "40",
        maximum: "400",
        unit: "mm",
      },
    });

    const row = rows(after)[0]!;
    expect(row.refusal).not.toBeNull();
    expect(row.refusal!.range).toBe("40–400 mm");
    expect(row.refusal!.message).toContain("40..400");
    // The draft is dropped: the field goes back to the value that exists.
    expect(row.draft).toBe("");
    expect(row.value).toBe("120 mm");
    expect(isSending(after)).toBe(false);
  });

  it("records a direct edit under the 直接编辑 channel", () => {
    const request = submitEdit(beginEdit(open(), "length", "200 mm"), "length")!;

    expect(request.source_channel).toBe("direct_edit");
    expect(sourceLabel(request.source_channel)).toBe("直接编辑");
    expect(sourceLabel("natural_language")).toBe("自然语言");
  });

  it("adopts the server's numbers, so the panel and the record agree", () => {
    const inFlight = sending(beginEdit(open(), "wall_thickness", "3 mm"));

    const after = applied(inFlight, {
      record_id: "r1",
      revision: 2,
      parameters: { ...DEFAULTS, wall_thickness: "3 mm" },
      envelope_mm: [120, 60, 30],
      glb_url: "/api/records/r1/preview/design-0002.glb",
      conflict: null,
    });

    expect(after.values.wall_thickness).toBe("3 mm");
    expect(after.revision).toBe(2);
    expect(rows(after)[1]!.value).toBe("3 mm");
    expect(rows(after)[1]!.draft).toBe("");
    expect(isSending(after)).toBe(false);
    expect(conflictNotice(after)).toBeNull();
  });

  it("adopts the server's normalised spelling rather than the typed one", () => {
    // The server answers "3 mm" for a typed "3.0 mm"; the panel must show the
    // recorded string, because that is what replay produces.
    const after = applied(sending(beginEdit(open(), "wall_thickness", "3.0 mm")), {
      record_id: "r1",
      revision: 2,
      parameters: { ...DEFAULTS, wall_thickness: "3 mm" },
      envelope_mm: [120, 60, 30],
      glb_url: "/api/records/r1/preview/design-0002.glb",
      conflict: null,
    });

    expect(rows(after)[1]!.value).toBe("3 mm");
  });

  it("ignores a late reply to an older request instead of rolling the panel back", () => {
    const atTwo = applied(sending(beginEdit(open(), "length", "200 mm")), {
      record_id: "r1",
      revision: 2,
      parameters: { ...DEFAULTS, length: "200 mm" },
      envelope_mm: [200, 60, 30],
      glb_url: "/api/records/r1/preview/design-0002.glb",
      conflict: null,
    });

    const staleReply = applied(atTwo, {
      record_id: "r1",
      revision: 2,
      parameters: { ...DEFAULTS, length: "150 mm" },
      envelope_mm: [150, 60, 30],
      glb_url: "/api/records/r1/preview/design-0002.glb",
      conflict: null,
    });

    expect(staleReply).toBe(atTwo);
    expect(staleReply.values.length).toBe("200 mm");
  });

  it("applies the later write when the other channel got there first, and says so", () => {
    // The panel is showing revision 1; meanwhile NL changed the wall to 3 mm.
    const typing = sending(beginEdit(open(), "wall_thickness", "2 mm"));

    const after = applied(typing, {
      record_id: "r1",
      revision: 3,
      parameters: { ...DEFAULTS, wall_thickness: "2 mm" },
      envelope_mm: [120, 60, 30],
      glb_url: "/api/records/r1/preview/design-0003.glb",
      conflict: {
        expected_revision: 1,
        actual_revision: 2,
        message: "第 2 版(自然语言)把 wall_thickness 改成 3 mm。",
        superseded: [
          {
            sequence: 2,
            recorded_at: "2026-12-06T06:00:00Z",
            source_channel: "natural_language",
            source_label: "自然语言",
            changed: { wall_thickness: "3 mm" },
            quality: { mass_g: 60.1 },
          },
        ],
      },
    });

    // The later write wins...
    expect(after.values.wall_thickness).toBe("2 mm");
    // ...and the user is told, in words, which change it overrode.
    const notice = conflictNotice(after)!;
    expect(notice.message).toContain("自然语言");
    expect(notice.lines).toHaveLength(1);
    expect(notice.lines[0]).toEqual({
      sequence: 2,
      source: "自然语言",
      changed: { wall_thickness: "3 mm" },
      mass: "60.10 g",
    });
  });

  it("keeps the conflict on screen until the user acknowledges it", () => {
    const conflicting = applied(sending(beginEdit(open(), "wall_thickness", "2 mm")), {
      record_id: "r1",
      revision: 3,
      parameters: { ...DEFAULTS, wall_thickness: "2 mm" },
      envelope_mm: [120, 60, 30],
      glb_url: "/api/records/r1/preview/design-0003.glb",
      conflict: {
        expected_revision: 1,
        actual_revision: 2,
        message: "第 2 版(自然语言)把 wall_thickness 改成 3 mm。",
        superseded: [],
      },
    });

    expect(conflictNotice(conflicting)).not.toBeNull();
    expect(conflictNotice(acknowledgeConflict(conflicting))).toBeNull();
  });

  it("does not report a conflict when the panel was showing the latest revision", () => {
    const after = applied(sending(beginEdit(open(), "length", "200 mm")), {
      record_id: "r1",
      revision: 2,
      parameters: { ...DEFAULTS, length: "200 mm" },
      envelope_mm: [200, 60, 30],
      glb_url: "/api/records/r1/preview/design-0002.glb",
      conflict: null,
    });

    expect(conflictNotice(after)).toBeNull();
  });

  it("carries no drafts or conflicts from one design into the next", () => {
    const typing = applied(
      sending(beginEdit(open(), "length", "200 mm")),
      {
        record_id: "r1",
        revision: 2,
        parameters: { ...DEFAULTS, length: "200 mm" },
        envelope_mm: [200, 60, 30],
        glb_url: "/api/records/r1/preview/design-0002.glb",
        conflict: {
          expected_revision: 1,
          actual_revision: 1,
          message: "冲突",
          superseded: [],
        },
      },
    );

    const switched = opened(beginEdit(typing, "length", "300 mm"), HOUSING, {
      record_id: "r2",
      revision: 1,
      parameters: { closure_type: "lip" },
      envelope_mm: [105, 65, 37.5],
      glb_url: "/api/records/r2/preview/design-0001.glb",
      conflict: null,
    });

    expect(switched.template!.id).toBe("housing");
    expect(switched.values).toEqual({ closure_type: "lip" });
    expect(switched.drafts).toEqual({});
    expect(switched.conflict).toBeNull();
    expect(rows(switched).map((row) => row.name)).toEqual(["closure_type"]);
  });

  it("shows no rows at all before a template is chosen", () => {
    expect(rows(emptyPanel())).toEqual([]);
  });

  it("does not send a commit for a value the record already has", () => {
    const state = open();

    // Pressing Enter on an untouched field is not a change.
    expect(shouldSend(state, "length", "120 mm")).toBe(false);
    expect(shouldSend(state, "length", "200 mm")).toBe(true);
  });

  it("does not send the same draft twice while it is already building", () => {
    const inFlight = sending(beginEdit(open(), "length", "200 mm"));

    // The input handler re-renders, which fires `blur`, which commits again.
    // One edit must reach the record once, not twice.
    expect(shouldSend(inFlight, "length", "200 mm")).toBe(false);
    // A genuinely different value still has to wait its turn.
    expect(shouldSend(inFlight, "length", "240 mm")).toBe(true);
  });

  it("drops the second half of a duplicate commit while nothing is in flight", () => {
    const drafted = beginEdit(open(), "length", "200 mm");

    // Enter commits, then the re-render's blur calls back with the same value.
    const afterFirst = noteSent(drafted, "length", "200 mm");
    expect(shouldSend(afterFirst, "length", "200 mm")).toBe(false);
    // A different value is a new request.
    expect(shouldSend(afterFirst, "length", "240 mm")).toBe(true);
  });
});
