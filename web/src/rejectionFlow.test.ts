/**
 * The two views ADR-0016 needs beyond the refusal itself.
 *
 * A refusal is an answer, not an error: the sentence could not be mapped, so the
 * user is told what *can* be changed and the sentence is kept.  These tests pin
 * the three things a browser has to get right about that:
 *
 *  - the refusal is shown with the template's own parameter list, and nothing
 *    about it can be confirmed (there is nothing to confirm);
 *  - the refusal is *recorded* — the panel says so, because "I was told" and
 *    "it was kept" are different promises and only the second survives the user
 *    editing their sentence;
 *  - the unmet requirements are summarised across RFQs, so 「两个部件族各自缺
 *    什么特征」 has an answer that is not one customer's page.
 */

import { describe, expect, it } from "vitest";

import {
  emptyNl,
  fromPreview,
  previewed,
  recordFailure,
  recorded,
  refusalNote,
  typing,
  type PreviewPayload,
  type PreviewWire,
} from "./nlMapping";
import { emptySummary, fromSummary, summaryLine } from "./unmetSummary";

const refusal: PreviewPayload = {
  sentence: "这里要加个卡扣",
  mapper: "rule",
  outcome: "rejected",
  changes: [],
  rejection: {
    reasonCode: "unmappable",
    message: "这句话没能对应到当前模板的可改参数,本次没有应用任何改动。",
    detail: "这句话没能对应到可改的参数。可以说得更具体些,指名某个参数和一个数值。",
    sentence: "这里要加个卡扣",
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
  base_revision: 1,
};

const wire = (): PreviewWire => ({
  sentence: "这里要加个卡扣",
  mapper: "rule",
  outcome: "rejected",
  changes_map: {},
  changes: [],
  rejection: {
    reason_code: "unmappable",
    message: refusal.rejection!.message,
    detail: refusal.rejection!.detail,
    unmet_requirement: { text: "这里要加个卡扣", reason: refusal.rejection!.message },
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
  base_revision: 1,
});

describe("a refusal is recorded, and the panel says so", () => {
  it("keeps the sentence verbatim so the customer's words are not rewritten", () => {
    const state = previewed(emptyNl(), fromPreview(wire()));

    expect(state.status).toBe("refused");
    expect(state.preview?.rejection?.sentence).toBe("这里要加个卡扣");
  });

  it("says the sentence was kept, once the server has recorded it", () => {
    const refused = previewed(emptyNl(), fromPreview(wire()));

    // Before the recording call returns, the panel must not claim it was kept.
    expect(refusalNote(refused)).toContain("没有改动任何参数");

    const kept = recorded(refused, { revision: 2, reasonCode: "unmappable" });

    const note = refusalNote(kept);
    expect(note).toContain("本次未能满足的需求");
    expect(note).not.toContain("错误");
    // Neutral wording: a fact about this RFQ, not a judgement about the asker.
    expect(note).not.toContain("无效");
  });

  it("a recorded refusal still cannot be confirmed — there is nothing to apply", () => {
    const state = recorded(previewed(emptyNl(), fromPreview(wire())), {
      revision: 2,
      reasonCode: "unmappable",
    });

    expect(state.status).toBe("refused");
    expect(state.preview?.changes).toEqual([]);
  });

  it("reports a recording failure without losing the refusal on screen", () => {
    const state = recordFailure(previewed(emptyNl(), fromPreview(wire())), "服务端返回 500");

    expect(state.status).toBe("refused");
    expect(state.error).toBe("服务端返回 500");
    expect(state.preview?.rejection?.sentence).toBe("这里要加个卡扣");
  });

  it("editing the sentence forgets that the last one was recorded", () => {
    const kept = recorded(previewed(emptyNl(), fromPreview(wire())), {
      revision: 2,
      reasonCode: "unmappable",
    });
    expect(kept.recordedAsUnmet).toEqual({ revision: 2, reasonCode: "unmappable" });

    // A new question is a new question: the previous sentence's recording is a
    // fact about *it*, and carrying the flag over would claim this one was kept.
    const retyped = typing(kept, "把壁厚改成 3mm");

    expect(retyped.recordedAsUnmet).toBeNull();
    expect(retyped.preview).toBeNull();
  });
});

describe("the unmet-requirement summary", () => {
  const payload = {
    total: 3,
    by_family: [
      {
        template_id: "bracket",
        count: 2,
        phrases: [{ text: "这里要加个卡扣", count: 2 }],
      },
      {
        template_id: "housing",
        count: 1,
        phrases: [{ text: "加个呼吸阀", count: 1 }],
      },
    ],
    items: [
      {
        template_id: "bracket",
        rfq_id: "a1b2c3d4e5f6",
        recorded_at: "2026-01-01T00:00:00Z",
        text: "这里要加个卡扣",
        reason: "这句话没能对应到当前模板的可改参数。",
        reason_code: "unmappable",
      },
    ],
  };

  it("groups what each family could not express, biggest gap first", () => {
    const summary = fromSummary(payload);

    expect(summary.total).toBe(3);
    expect(summary.families.map((family) => family.templateId)).toEqual([
      "bracket",
      "housing",
    ]);
    expect(summary.families[0]!.phrases[0]).toEqual({ text: "这里要加个卡扣", count: 2 });
  });

  it("states the summary as a fact about the families, not about the users", () => {
    const line = summaryLine(fromSummary(payload));

    expect(line).toContain("2 个部件族");
    expect(line).toContain("3 条");
  });

  it("says nothing has been recorded yet rather than showing an empty table", () => {
    expect(summaryLine(emptySummary())).toContain("还没有");
  });

  it("offers the export as a link the browser can follow", () => {
    expect(fromSummary(payload).csvHref).toBe("/api/unmet-requirements?format=csv");
  });
});
