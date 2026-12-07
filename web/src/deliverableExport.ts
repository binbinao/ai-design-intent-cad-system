/**
 * The deliverable's one control: send it, or send it without the design note.
 *
 * ADR-0021 decided that the DFM detail belongs in what the customer receives,
 * and that a downgrade switch must exist for the case where a real customer
 * refuses it. The two halves are one control here because they are one decision:
 *
 *  - the switch starts **on**, because the ADR's default is to include the note;
 *  - turned off, the request still asks for the same deliverable — only the
 *    detail is dropped — so the archive a customer gets is the same document
 *    minus one section, not a different one;
 *  - no export at all while the density is unfilled (ADR-0018). The weight would
 *    be missing from the BOM and the customer would quote off a hole, so the
 *    control is disabled with the reason stated instead of producing an
 *    incomplete deliverable and hoping nobody notices.
 *
 * Nothing here builds a path from parts: the address lives in one function so a
 * second spelling of it cannot appear somewhere else and drift.
 */

export type DeliverableState = {
  /** Whether the archive should carry the design note (ADR-0021's switch). */
  includeViolations: boolean;
  /** What the export link points at, switch included. */
  href: string;
  /** False while the RFQ holds no density: the deliverable would be incomplete. */
  canExport: boolean;
  /** Why the export is unavailable, or null when it is available. */
  blockedReason: string | null;
  /** The switch's own label, with its default stated. */
  switchLabel: string;
  /** One sentence under the switch, explaining what turning it off does. */
  note: string;
};

export type DeliverableInput = {
  rfqId: string;
  material: { grade: string; densityGCm3: number | null };
  includeViolations?: boolean;
};

export const SWITCH_LABEL = "随附 DFM 设计说明(默认开启)";

const NOTE_ON =
  "导出物含概念模型 STEP、简化 BOM、未满足需求与设计说明;客户读到的是设计边界与建议改法。";
const NOTE_OFF =
  "已关闭:导出物只含概念模型 STEP、简化 BOM 与未满足需求,不含 DFM 明细;其余不变。";

export function deliverableHref(rfqId: string, includeViolations: boolean): string {
  const base = `/api/records/${encodeURIComponent(rfqId)}/deliverable`;
  // The server's default is "include", so the flag is only spelled when it
  // differs — a link that never mentions the note reads as the normal case.
  return includeViolations ? base : `${base}?include_violations=false`;
}

export function deliverableState(input: DeliverableInput): DeliverableState {
  const includeViolations = input.includeViolations ?? true;
  const density = input.material.densityGCm3;
  const grade = input.material.grade.trim();

  if (density === null) {
    const named = grade.length > 0 ? `${grade} 的密度未填写` : "材料密度未填写";
    return {
      includeViolations,
      href: deliverableHref(input.rfqId, includeViolations),
      canExport: false,
      // Names the missing input rather than "cannot export": the user's next step
      // is one field, and they are the only one who can supply it (ADR-0018).
      blockedReason: `${named},无法导出交付物:交付物里的重量 = 体积 × 密度,缺密度时交付物不完整。请先填写材料密度。`,
      switchLabel: SWITCH_LABEL,
      note: includeViolations ? NOTE_ON : NOTE_OFF,
    };
  }

  return {
    includeViolations,
    href: deliverableHref(input.rfqId, includeViolations),
    canExport: true,
    blockedReason: null,
    switchLabel: SWITCH_LABEL,
    note: includeViolations ? NOTE_ON : NOTE_OFF,
  };
}

/** Flip the switch, keeping every other field of the state. */
export function toggleViolations(state: DeliverableState, rfqId: string): DeliverableState {
  const include = !state.includeViolations;
  return {
    ...state,
    includeViolations: include,
    href: deliverableHref(rfqId, include),
    note: include ? NOTE_ON : NOTE_OFF,
  };
}
