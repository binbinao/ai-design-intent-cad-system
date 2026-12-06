/**
 * The HTTP calls the UI makes, kept apart from the DOM.
 *
 * Everything here is plain fetch and JSON. No geometry is read, computed or
 * repaired on this side: the server sends a GLB and we hand it to three.js.
 */

import type { Failure, Violation } from "./previewState";
import type { RfqRaw } from "./rfqView";

export type ParameterSpec = {
  name: string;
  type: string;
  unit: string;
  default: number | string;
  min?: number;
  max?: number;
  values?: string[];
};

export type Template = {
  id: string;
  name: string;
  version: string;
  parameters: ParameterSpec[];
};

/**
 * What the geometry-tier check measured, so the UI can explain its own copy.
 *
 * Re-exported from `previewState` so there is exactly one violation shape in the
 * app: a second structural copy would be a place for the list and the model to
 * disagree about which material a row means.
 */
export type { Violation };

export type ThicknessBody = {
  body: string;
  below_min: number;
  measured: number;
  unmeasured: number;
  thinnest: { face: number | null; point: number[]; thickness: number };
  thickest: { face: number | null; point: number[]; thickness: number };
};

/** What the geometry-tier check measured, so the UI can explain its own copy. */
export type DfmReport = {
  thickness?: { bodies: ThicknessBody[] };
  thresholds?: { min_wall_mm: number; min_draft_deg: number };
  highlighted?: { violation: string; body: string; face: number; point: number[]; material: string }[];
};

export type Bom = {
  material_grade: string;
  density_g_cm3: number | null;
  density_source: string;
  mass_g: number | null;
  volume_mm3: number;
  envelope_mm: { x: number; y: number; z: number };
  envelope_kind: string;
};

export type Revision = {
  record_id: string;
  revision: number;
  /** True when this revision is the last line in the record. */
  is_latest: boolean;
  latest_revision: number;
  template: { id: string; version: string };
  parameters: Record<string, string>;
  glb_url: string;
  step_url: string;
  envelope_mm: [number, number, number];
  volume_mm3: number;
  bom: Bom;
  violations: Violation[];
  dfm: DfmReport;
  engine_version: string;
  /** Present only on a milestone's response. */
  milestone?: { label: string };
};

export type HistoryEntry = {
  sequence: number;
  recorded_at: string;
  kind: "change" | "milestone";
  kind_hint: "change" | "milestone" | "revert";
  source_channel: string;
  channel_label: string;
  template: { id: string; version: string };
  engine_version: string;
  changed: Record<string, string>;
  parameters: Record<string, string>;
  quality: Record<string, unknown>;
  reverts_sequence: number | null;
  milestone_label: string | null;
  mass_before_g: number | null;
  mass_after_g: number | null;
  mass_delta_g: number | null;
};

export type History = {
  record_id: string;
  latest_revision: number;
  can_undo: boolean;
  can_redo: boolean;
  entries: HistoryEntry[];
};

export type ChangeLine = {
  sequence: number;
  recorded_at: string;
  source_channel: string;
  template: { id: string; version: string };
  engine_version: string;
  changed: Record<string, string>;
  parameters: Record<string, string>;
  quality: Record<string, unknown>;
};

export class ApiFailure extends Error {
  readonly failure: Failure;

  constructor(failure: Failure) {
    super(failure.message);
    this.failure = failure;
  }
}

async function readJson<T>(response: Response): Promise<T> {
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const failure: Failure =
      body && typeof body === "object" && "failure" in body
        ? (body as { failure: Failure }).failure
        : {
            kind: `http_${response.status}`,
            message: `服务端返回 ${response.status}`,
          };
    throw new ApiFailure(failure);
  }
  return body as T;
}

export async function fetchTemplates(): Promise<Template[]> {
  const body = await readJson<{ templates: Template[] }>(await fetch("/api/templates"));
  return body.templates;
}

export async function createRecord(templateId: string): Promise<Revision> {
  const response = await fetch("/api/records", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ template_id: templateId }),
  });
  return readJson<Revision>(response);
}

export async function changeParameters(
  recordId: string,
  changes: Record<string, string>,
): Promise<Revision> {
  const response = await fetch(`/api/records/${recordId}/parameters`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ changes, source_channel: "direct_edit" }),
  });
  return readJson<Revision>(response);
}

export async function createRfq(
  templateId: string,
  customer: { name: string; contact?: string; note?: string },
): Promise<RfqRaw> {
  const response = await fetch("/api/rfqs", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ template_id: templateId, customer }),
  });
  return readJson<RfqRaw>(response);
}

export async function fetchRfq(rfqId: string): Promise<RfqRaw> {
  return readJson<RfqRaw>(await fetch(`/api/rfqs/${rfqId}`));
}

export async function editCustomer(
  rfqId: string,
  fields: { name?: string; contact?: string; note?: string },
): Promise<RfqRaw> {
  const response = await fetch(`/api/rfqs/${rfqId}/customer`, {
    method: "PATCH",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(fields),
  });
  return readJson<RfqRaw>(response);
}

export async function addUnmetRequirement(
  rfqId: string,
  entry: { text: string; reason?: string },
): Promise<RfqRaw> {
  const response = await fetch(`/api/rfqs/${rfqId}/unmet-requirements`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ text: entry.text, reason: entry.reason ?? "" }),
  });
  return readJson<RfqRaw>(response);
}

/** Attaching a second design is refused by the server (ADR-0025); this surfaces it. */
export async function attachIntentRecord(rfqId: string, recordId: string): Promise<RfqRaw> {
  const response = await fetch(`/api/rfqs/${rfqId}/intent-record`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ record_id: recordId }),
  });
  return readJson<RfqRaw>(response);
}

export async function fetchRevision(recordIdOrUrl: string): Promise<Revision> {
  const url = recordIdOrUrl.startsWith("/") ? recordIdOrUrl : `/api/records/${recordIdOrUrl}`;
  return readJson<Revision>(await fetch(url));
}

export async function fetchChanges(recordId: string): Promise<ChangeLine[]> {
  const body = await readJson<{ changes: ChangeLine[] }>(
    await fetch(`/api/records/${recordId}/changes`),
  );
  return body.changes;
}

export async function fetchHistory(recordId: string): Promise<History> {
  return readJson<History>(await fetch(`/api/records/${recordId}/history`));
}

export async function replayTo(recordId: string, position: number): Promise<Revision> {
  return readJson<Revision>(await fetch(`/api/records/${recordId}/replay/${position}`));
}

export async function undo(recordId: string): Promise<Revision> {
  return readJson<Revision>(
    await fetch(`/api/records/${recordId}/undo`, { method: "POST" }),
  );
}

export async function redo(recordId: string): Promise<Revision> {
  return readJson<Revision>(
    await fetch(`/api/records/${recordId}/redo`, { method: "POST" }),
  );
}

export async function addMilestone(recordId: string, label: string): Promise<Revision> {
  return readJson<Revision>(
    await fetch(`/api/records/${recordId}/milestones`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ label }),
    }),
  );
}
