import { describe, expect, it } from "vitest";

import {
  canAttach,
  creationRequest,
  fromServer,
  refuseAnotherDesign,
  summarise,
  type RfqReadModel,
} from "./rfqView";

const rfq = (overrides: Partial<RfqReadModel> = {}): RfqReadModel => ({
  rfqId: "a1b2c3d4e5f6",
  customer: { name: "上海某汽车零部件", contact: "张工", note: "" },
  material: { grade: "PA66-GF30", densityGCm3: 1.36, densitySource: "builtin_table" },
  unmetRequirements: [],
  unmetRequirementsTitle: "本次未能满足的需求",
  intentRecord: { id: "a1b2c3d4e5f6", changeCount: 3, latestRevision: 3 },
  design: {
    readUrl: "/api/records/a1b2c3d4e5f6",
    glbUrl: "/api/records/a1b2c3d4e5f6/preview/design-0003.glb",
    stepUrl: "/api/records/a1b2c3d4e5f6/export/step",
    template: { id: "bracket", version: "sha256:abcdef" },
    parameters: { length: "120 mm" },
  },
  ...overrides,
});

describe("RFQ view model", () => {
  it("labels the RFQ by its customer, which is what a person recognises", () => {
    expect(summarise(rfq()).heading).toBe("上海某汽车零部件");
  });

  it("says the customer is missing rather than showing an internal id", () => {
    const unnamed = summarise(
      rfq({ customer: { name: "   ", contact: "", note: "" } }),
    );

    expect(unnamed.heading).toBe("未填写客户");
    expect(unnamed.heading).not.toContain("a1b2c3d4e5f6");
  });

  it("names the design as a separate document with its change count", () => {
    const summary = summarise(rfq());

    expect(summary.designLine).toContain("a1b2c3d4e5f6");
    expect(summary.designLine).toContain("3 条变更");
    expect(summary.designLine).toContain("第 3 版");
    expect(summary.continueHref).toBe("/api/records/a1b2c3d4e5f6");
  });

  it("offers no way to attach a second design", () => {
    expect(summarise(rfq()).acceptsAnotherDesign).toBe(false);
  });

  it("carries the unmet requirements through to the screen", () => {
    const summary = summarise(
      rfq({
        unmetRequirements: [
          {
            text: "这里要加个卡扣",
            reason: "模板没有卡扣参数",
            recordedAt: "2026-01-01T00:00:00Z",
            reasonCode: "unmappable",
            source: "nl",
            templateId: "bracket",
          },
        ],
      }),
    );

    expect(summary.unmetRequirements).toEqual([
      { text: "这里要加个卡扣", reason: "模板没有卡扣参数", source: "nl", templateId: "bracket" },
    ]);
  });

  it("uses the server's neutral heading for the field", () => {
    // 「本次未能满足的需求」 is the wording ADR-0016 requires; a view that spelled
    // it differently would turn a fact about this RFQ into a judgement about the
    // person who asked (「用户提了错误要求」).
    expect(summarise(rfq()).unmetRequirementsTitle).toBe("本次未能满足的需求");
  });

  it("refuses a second design with an explanation, not a bare error", () => {
    const model = rfq();

    expect(canAttach(model, "other-record")).toBe(false);
    const message = refuseAnotherDesign(model, "other-record");

    expect(message).toBeTruthy();
    expect(message).toContain("一条");
    expect(message).toContain("a1b2c3d4e5f6");
  });

  it("treats re-stating the current design as a no-op rather than a refusal", () => {
    const model = rfq();

    expect(canAttach(model, "a1b2c3d4e5f6")).toBe(true);
    expect(refuseAnotherDesign(model, "a1b2c3d4e5f6")).toBeNull();
  });
});

describe("reading the server's RFQ payload", () => {
  it("reads the snake_case payload the server actually sends", () => {
    const model = fromServer({
      rfq_id: "a1b2c3d4e5f6",
      created_at: "2026-01-01T00:00:00Z",
      customer: { name: "上海某汽车零部件", contact: "张工", note: "" },
      material: { grade: "PA66-GF30", density_g_cm3: 1.36, density_source: "builtin_table" },
      unmet_requirements: [
        {
          text: "这里要加个卡扣",
          reason: "模板没有卡扣参数",
          recorded_at: "2026-01-02T00:00:00Z",
          reason_code: "unmappable",
          source: "nl",
          template_id: "bracket",
        },
      ],
      unmet_requirements_title: "本次未能满足的需求",
      intent_record: { id: "a1b2c3d4e5f6", change_count: 2, latest_revision: 2 },
      design: {
        read_url: "/api/records/a1b2c3d4e5f6",
        glb_url: "/api/records/a1b2c3d4e5f6/preview/design-0002.glb",
        step_url: "/api/records/a1b2c3d4e5f6/export/step",
        template: { id: "bracket", version: "sha256:abcdef" },
        parameters: { length: "120 mm" },
      },
    });

    expect(model.rfqId).toBe("a1b2c3d4e5f6");
    expect(model.customer.name).toBe("上海某汽车零部件");
    expect(model.material.densityGCm3).toBe(1.36);
    expect(model.intentRecord.changeCount).toBe(2);
    expect(model.design.readUrl).toBe("/api/records/a1b2c3d4e5f6");
    expect(model.unmetRequirements).toEqual([
      {
        text: "这里要加个卡扣",
        reason: "模板没有卡扣参数",
        recordedAt: "2026-01-02T00:00:00Z",
        reasonCode: "unmappable",
        source: "nl",
        templateId: "bracket",
      },
    ]);

    // And it summarises without a further conversion step.
    expect(summarise(model).designLine).toContain("2 条变更");
  });
});

describe("creating a container from the picker", () => {
  it("asks for a container without inventing a customer", () => {
    // Opening a part family is not the same act as naming a customer: the RFQ
    // may legitimately start unnamed (the server allows it) and be filled in
    // later. Sending a blank customer object would make the server refuse the
    // whole creation, and the user would never see a design at all.
    expect(creationRequest("bracket")).toEqual({ template_id: "bracket" });
  });

  it("does not send an empty customer name in any form", () => {
    const body = creationRequest("housing");

    expect(JSON.stringify(body)).not.toContain("customer");
  });
});
