/**
 * 「本次未能满足的需求」, read as what the two families are missing.
 *
 * ADR-0016 gives the unmet-requirement field a second job beyond telling one
 * user what happened: it is the evidence template work should be prioritised
 * from.  That reading needs a view across RFQs, so this module turns the
 * server's cross-RFQ summary into something a person can act on —
 *
 *  - grouped by part family, because a template gap belongs to a family;
 *  - inside a family, by the sentence itself with a count, so a phrase asked ten
 *    times reads as stronger evidence than ten unrelated ones;
 *  - grouped *exactly*: near matches are not merged, because deciding that two
 *    different sentences "mean the same thing" is the fuzzy matching the refusal
 *    path exists to avoid.  Counting is evidence; interpreting is not this
 *    module's job.
 *
 * The export link is part of the read model rather than the view, so the
 * address a spreadsheet opens is decided in one place.
 */

export type UnmetPhrase = { text: string; count: number };

export type UnmetFamily = {
  templateId: string;
  count: number;
  phrases: UnmetPhrase[];
};

export type UnmetItem = {
  templateId: string;
  rfqId: string;
  recordedAt: string;
  text: string;
  reason: string;
  reasonCode: string;
};

export type UnmetSummary = {
  total: number;
  families: UnmetFamily[];
  items: UnmetItem[];
  csvHref: string;
};

export type UnmetSummaryRaw = {
  total: number;
  by_family: {
    template_id: string;
    count: number;
    phrases: { text: string; count: number }[];
  }[];
  items: {
    template_id: string;
    rfq_id: string;
    recorded_at: string;
    text: string;
    reason: string;
    reason_code: string;
  }[];
};

export const UNMET_CSV_HREF = "/api/unmet-requirements?format=csv";

export function emptySummary(): UnmetSummary {
  return { total: 0, families: [], items: [], csvHref: UNMET_CSV_HREF };
}

export function fromSummary(raw: UnmetSummaryRaw): UnmetSummary {
  return {
    total: raw.total,
    families: raw.by_family.map((family) => ({
      templateId: family.template_id,
      count: family.count,
      phrases: family.phrases.map((phrase) => ({ text: phrase.text, count: phrase.count })),
    })),
    items: raw.items.map((item) => ({
      templateId: item.template_id,
      rfqId: item.rfq_id,
      recordedAt: item.recorded_at,
      text: item.text,
      reason: item.reason,
      reasonCode: item.reason_code,
    })),
    csvHref: UNMET_CSV_HREF,
  };
}

/**
 * The one-line verdict above the table.
 *
 * A fact about the families ("what we could not build") and never about the
 * people ("what they asked for badly") — the same neutrality the field's own
 * heading carries.
 */
export function summaryLine(summary: UnmetSummary): string {
  if (summary.total === 0) {
    return "还没有记录任何未满足需求:到目前为止,用户说的话都落到了参数上。";
  }
  const families = summary.families.length;
  return `共 ${summary.total} 条本次未能满足的需求,分布在 ${families} 个部件族;按部件族看,这是模板还缺哪些特征的直接证据。`;
}
