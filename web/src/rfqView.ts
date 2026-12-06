/**
 * What the RFQ screen may claim about the RFQ and its design.
 *
 * ADR-0024 keeps two documents apart — the RFQ is the commercial layer, the
 * intent record is the design — and the one thing the screen has to make
 * unmistakable is *which design belongs to this RFQ*. That is the whole reason
 * this module exists: the two documents share an id, so "they are the same
 * thing" is exactly the mistake a careless UI makes.
 *
 * The rules encoded here:
 *
 *  - the RFQ is labelled by its customer, because that is what a person
 *    recognises; an RFQ with no name yet says so instead of showing a hash;
 *  - the design is always shown as a separate, named document, with the number
 *    of changes behind it, so the reader can tell commercial data from
 *    design history;
 *  - a second design can never be attached (ADR-0025), so the UI offers no
 *    "add another design" affordance — it offers "continue this design".
 */

export type RfqReadModel = {
  rfqId: string;
  customer: { name: string; contact: string; note: string };
  material: { grade: string; densityGCm3: number | null; densitySource: string };
  unmetRequirements: UnmetRequirementView[];
  /** The field's own heading from the server (ADR-0016's neutral wording). */
  unmetRequirementsTitle: string;
  intentRecord: { id: string; changeCount: number; latestRevision: number };
  design: {
    readUrl: string;
    glbUrl: string;
    stepUrl: string;
    template: { id: string; version: string };
    parameters: Record<string, string>;
  };
};

/**
 * One requirement this template could not express.
 *
 * `reasonCode`, `source` and `templateId` are what turn a message into data:
 * the first says *why* the system could not do it, the other two say which
 * family could not, which is what the cross-RFQ summary groups by.
 */
export type UnmetRequirementView = {
  text: string;
  reason: string;
  recordedAt: string;
  reasonCode: string;
  source: string;
  templateId: string;
};

export type RfqRaw = {
  rfq_id: string;
  created_at: string;
  customer: { name: string; contact: string; note: string };
  material: { grade: string; density_g_cm3: number | null; density_source: string };
  unmet_requirements: {
    text: string;
    reason: string;
    recorded_at: string;
    reason_code?: string;
    source?: string;
    template_id?: string;
  }[];
  unmet_requirements_title?: string;
  intent_record: { id: string; change_count: number; latest_revision: number };
  design: {
    read_url: string;
    glb_url: string;
    step_url: string;
    template: { id: string; version: string };
    parameters: Record<string, string>;
  };
};

/** Map the server's snake_case payload onto the screen's names. */
export function fromServer(raw: RfqRaw): RfqReadModel {
  return {
    rfqId: raw.rfq_id,
    customer: {
      name: raw.customer.name,
      contact: raw.customer.contact,
      note: raw.customer.note,
    },
    material: {
      grade: raw.material.grade,
      densityGCm3: raw.material.density_g_cm3,
      densitySource: raw.material.density_source,
    },
    unmetRequirements: raw.unmet_requirements.map((entry) => ({
      text: entry.text,
      reason: entry.reason,
      recordedAt: entry.recorded_at,
      reasonCode: entry.reason_code ?? "",
      source: entry.source ?? "",
      templateId: entry.template_id ?? "",
    })),
    // The heading is the server's copy; a missing one falls back to the ADR's
    // own wording rather than to a second, invented spelling on this side.
    unmetRequirementsTitle: raw.unmet_requirements_title ?? "本次未能满足的需求",
    intentRecord: {
      id: raw.intent_record.id,
      changeCount: raw.intent_record.change_count,
      latestRevision: raw.intent_record.latest_revision,
    },
    design: {
      readUrl: raw.design.read_url,
      glbUrl: raw.design.glb_url,
      stepUrl: raw.design.step_url,
      template: raw.design.template,
      parameters: raw.design.parameters,
    },
  };
}

export type RfqSummary = {
  /** The heading: who asked, never the internal id. */
  heading: string;
  /** One line tying the container to its one design, for the detail view. */
  designLine: string;
  /** The only navigation the container offers towards its design. */
  continueHref: string;
  /** True when a second design must be refused rather than offered. */
  acceptsAnotherDesign: false;
  unmetRequirementsTitle: string;
  unmetRequirements: { text: string; reason: string; source: string; templateId: string }[];
};

const UNNAMED_CUSTOMER = "未填写客户";

export function summarise(rfq: RfqReadModel): RfqSummary {
  const name = rfq.customer.name.trim();
  const heading = name.length > 0 ? name : UNNAMED_CUSTOMER;

  return {
    heading,
    designLine: `设计 ${rfq.intentRecord.id} · ${rfq.intentRecord.changeCount} 条变更 · 第 ${rfq.intentRecord.latestRevision} 版`,
    continueHref: rfq.design.readUrl,
    acceptsAnotherDesign: false,
    unmetRequirementsTitle: rfq.unmetRequirementsTitle,
    unmetRequirements: rfq.unmetRequirements.map((entry) => ({
      text: entry.text,
      reason: entry.reason,
      source: entry.source,
      templateId: entry.templateId,
    })),
  };
}

/**
 * Whether an attempt to point this RFQ at another design can succeed.
 *
 * The server refuses it (ADR-0025) and answers 409; the UI asks first so it can
 * explain *why* instead of surfacing a bare error. Re-stating the current link
 * is not a new link, so it is allowed.
 */
export function canAttach(rfq: RfqReadModel, recordId: string): boolean {
  return recordId === rfq.intentRecord.id;
}

/** The refusal a user reads when they try to attach a second design. */
export function refuseAnotherDesign(rfq: RfqReadModel, recordId: string): string | null {
  if (canAttach(rfq, recordId)) return null;
  return (
    `这个 RFQ 已经关联了一条意图记录(${rfq.intentRecord.id}),不能再关联第二条。` +
    `一个 RFQ 只有一条设计历史线;要改设计,请在这条历史线上继续修改。`
  );
}

/**
 * The body `POST /api/rfqs` gets when a part family is opened from the picker.
 *
 * No `customer`: opening a template is not the act of naming a customer, and the
 * container may legitimately start unnamed (the server allows it and the RFQ
 * panel then reads "未填写客户"). Sending `customer: { name: "" }` looks
 * equivalent but is not — the server treats a *supplied* customer as a claim and
 * refuses an empty name, so the whole creation fails and the user never gets a
 * design to edit. Leaving the field out is the only shape that means "not known
 * yet".
 */
export function creationRequest(templateId: string): { template_id: string } {
  return { template_id: templateId };
}
