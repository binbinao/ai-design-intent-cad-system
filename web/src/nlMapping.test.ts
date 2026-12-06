/**
 * The NL panel's state machine, tested without a browser or a server.
 *
 * What these tests hold the module to is the ticket's user-visible promise: the
 * sentence becomes a proposal you can read, nothing is written until you confirm,
 * a misunderstanding can be dropped line by line or as a whole, and a refusal is
 * shown with the template's own list of what *can* be changed.
 */

import { describe, expect, it } from "vitest";

import {
  canConfirm,
  confirmFailed,
  confirmRequest,
  confirmSummary,
  confirmed,
  confirming,
  dismissed,
  emptyNl,
  fromPreview,
  keep,
  keptChanges,
  mapping,
  previewed,
  previewFailed,
  typing,
  type PreviewPayload,
  type PreviewWire,
} from "./nlMapping";

const proposal: PreviewPayload = {
  sentence: "把壁厚改成 3mm",
  mapper: "rule",
  outcome: "changes",
  changes: [
    {
      name: "wall_thickness",
      label: "壁厚",
      before: "2.5 mm",
      after: "3 mm",
      text: "壁厚:2.5 mm → 3 mm",
    },
  ],
  rejection: null,
  base_revision: 1,
};

const twoChanges: PreviewPayload = {
  ...proposal,
  sentence: "把长度改成 200mm,宽度改成 80mm",
  changes: [
    { name: "length", label: "总长", before: "120 mm", after: "200 mm", text: "总长:120 mm → 200 mm" },
    { name: "width", label: "总宽", before: "60 mm", after: "80 mm", text: "总宽:60 mm → 80 mm" },
  ],
};

const refusal: PreviewPayload = {
  sentence: "再窄一点",
  mapper: "rule",
  outcome: "rejected",
  changes: [],
  rejection: {
    reasonCode: "unmappable",
    message: "这句话没能对应到当前模板的可改参数,本次没有应用任何改动。",
    detail: "可以说得更具体些,指名某个参数和一个数值。",
    sentence: "再窄一点",
    parameters: [
      {
        name: "width",
        label: "总宽",
        meaning: "沿 Y 方向的整体宽度。",
        range: "20–250 mm",
        current: "60 mm",
      },
    ],
  },
  base_revision: 3,
};

describe("the sentence becomes a proposal", () => {
  it("shows what the number was and what it would become", () => {
    const state = previewed(typing(emptyNl(), "把壁厚改成 3mm"), proposal);

    expect(state.status).toBe("ready");
    expect(keptChanges(state).map((change) => change.text)).toEqual(["壁厚:2.5 mm → 3 mm"]);
    expect(state.baseRevision).toBe(1);
  });

  it("can carry several changes from one sentence", () => {
    const state = previewed(emptyNl(), twoChanges);

    expect(state.status).toBe("ready");
    expect(keptChanges(state)).toHaveLength(2);
    expect(canConfirm(state)).toBe(true);
  });

  it("is still idle (nothing to confirm) until a proposal arrives", () => {
    const state = typing(emptyNl(), "把壁厚改成 3mm");

    expect(state.status).toBe("idle");
    expect(canConfirm(state)).toBe(false);
    expect(confirmRequest(state)).toBeNull();
  });
});

describe("nothing is written without a confirmation", () => {
  it("offers a confirm body only when a readable proposal is on screen", () => {
    const state = previewed(emptyNl(), proposal);

    expect(confirmRequest(state)).toEqual({
      sentence: "把壁厚改成 3mm",
      changes: { wall_thickness: "3 mm" },
      base_revision: 1,
    });
  });

  it("a refusal can never be confirmed", () => {
    const state = previewed(emptyNl(), refusal);

    expect(state.status).toBe("refused");
    expect(canConfirm(state)).toBe(false);
    expect(confirmRequest(state)).toBeNull();
  });

  it("cancelling leaves nothing behind to send", () => {
    const state = dismissed(previewed(emptyNl(), proposal));

    expect(state.status).toBe("idle");
    expect(state.preview).toBeNull();
    expect(confirmRequest(state)).toBeNull();
  });

  it("editing the sentence drops the proposal it was computed against", () => {
    const state = typing(previewed(emptyNl(), proposal), "把壁厚改成 4mm");

    expect(state.preview).toBeNull();
    expect(confirmRequest(state)).toBeNull();
  });

  it("a transport failure leaves an error and no proposal", () => {
    const state = previewFailed(mapping(emptyNl()), "服务端返回 503");

    expect(state.status).toBe("idle");
    expect(state.error).toBe("服务端返回 503");
    expect(confirmRequest(state)).toBeNull();
  });
});

describe("the user can disagree with part of an interpretation", () => {
  it("drops an unticked change from what would be sent", () => {
    const ready = previewed(emptyNl(), twoChanges);
    const onlyWidth = keep(ready, "length", false);

    expect(keptChanges(onlyWidth).map((change) => change.name)).toEqual(["width"]);
    expect(confirmRequest(onlyWidth)?.changes).toEqual({ width: "80 mm" });
  });

  it("sends both again when the change is ticked back on", () => {
    const twice = keep(keep(previewed(emptyNl(), twoChanges), "length", false), "length", true);

    expect(confirmRequest(twice)?.changes).toEqual({ length: "200 mm", width: "80 mm" });
  });

  it("cannot confirm once every change is unticked", () => {
    const none = keep(previewed(emptyNl(), proposal), "wall_thickness", false);

    expect(canConfirm(none)).toBe(false);
    expect(confirmRequest(none)).toBeNull();
    expect(confirmSummary(none)).toBeNull();
  });

  it("ignores a tick for a parameter the proposal never mentioned", () => {
    const state = keep(previewed(emptyNl(), proposal), "length", true);

    expect(confirmRequest(state)?.changes).toEqual({ wall_thickness: "3 mm" });
  });
});

describe("a refusal is shown with what can be changed instead", () => {
  it("keeps the user's own words and the template's parameter list", () => {
    const state = previewed(emptyNl(), refusal);

    expect(state.preview?.rejection?.sentence).toBe("再窄一点");
    expect(state.preview?.rejection?.parameters[0]?.range).toBe("20–250 mm");
  });
});

describe("the confirmation summary", () => {
  it("names each change in the words the server assembled", () => {
    const summary = confirmSummary(previewed(emptyNl(), twoChanges));

    expect(summary?.headline).toBe("确认这 2 处改动后写入意图记录:");
    expect(summary?.lines).toEqual(["总长:120 mm → 200 mm", "总宽:60 mm → 80 mm"]);
  });

  it("counts only the changes still ticked", () => {
    const summary = confirmSummary(keep(previewed(emptyNl(), twoChanges), "length", false));

    expect(summary?.headline).toBe("确认这一处改动后写入意图记录:");
    expect(summary?.lines).toEqual(["总宽:60 mm → 80 mm"]);
  });
});

describe("the wire shape the server sends", () => {
  it("reads a proposal from the snake_case payload", () => {
    const wire: PreviewWire = {
      sentence: "把壁厚改成 3mm",
      mapper: "rule",
      outcome: "changes",
      changes_map: { wall_thickness: "3 mm" },
      changes: [
        {
          name: "wall_thickness",
          label: "壁厚",
          before: "2.5 mm",
          after: "3 mm",
          text: "壁厚:2.5 mm → 3 mm",
        },
      ],
      rejection: null,
      record_id: "abc",
      base_revision: 4,
    };

    const payload = fromPreview(wire);

    expect(payload.outcome).toBe("changes");
    expect(payload.base_revision).toBe(4);
    expect(payload.changes[0]?.text).toBe("壁厚:2.5 mm → 3 mm");
    expect(previewed(emptyNl(), payload).baseRevision).toBe(4);
  });

  it("reads a refusal, keeping the sentence and the parameter list", () => {
    const wire: PreviewWire = {
      sentence: "再窄一点",
      mapper: "rule",
      outcome: "rejected",
      changes_map: {},
      changes: [],
      rejection: {
        reason_code: "unmappable",
        message: "这句话没能对应到当前模板的可改参数,本次没有应用任何改动。",
        detail: "可以说得更具体些。",
        unmet_requirement: { text: "再窄一点", reason: "这句话没能对应到当前模板的可改参数。" },
        parameters: [
          {
            name: "width",
            label: "总宽",
            meaning: "沿 Y 方向的整体宽度。",
            type: "decimal",
            unit: "mm",
            range: "20–250 mm",
            current: "60 mm",
          },
        ],
      },
      record_id: "abc",
      base_revision: 2,
    };

    const payload = fromPreview(wire);

    expect(payload.outcome).toBe("rejected");
    expect(payload.rejection?.reasonCode).toBe("unmappable");
    expect(payload.rejection?.sentence).toBe("再窄一点");
    expect(payload.rejection?.parameters[0]).toEqual({
      name: "width",
      label: "总宽",
      meaning: "沿 Y 方向的整体宽度。",
      range: "20–250 mm",
      current: "60 mm",
    });
  });
});

describe("the round trip", () => {
  it("a confirmed proposal is spent", () => {
    const state = confirmed(confirming(previewed(emptyNl(), proposal)));

    expect(state.status).toBe("idle");
    expect(state.preview).toBeNull();
    expect(state.sentence).toBe("");
  });

  it("a refused confirmation keeps the proposal so it can be adjusted", () => {
    const state = confirmFailed(confirming(previewed(emptyNl(), proposal)), "参数超出范围");

    expect(state.status).toBe("ready");
    expect(state.error).toBe("参数超出范围");
    expect(canConfirm(state)).toBe(true);
  });
});
