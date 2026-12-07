/**
 * The HTTP calls the UI makes, kept apart from the DOM and from state logic.
 *
 * Everything here is plain fetch and JSON. No geometry is read, computed or
 * repaired on this side: the server sends a GLB and we hand it to three.js
 * (ADR-0013).
 */

import type { ChangeLinePayload } from "./changeLog";
import type { ConfirmBody, PreviewWire } from "./nlMapping";
import type { Applied, Conflict, Template } from "./parameterPanel";
import type { Failure, Violation } from "./previewState";
import type { RfqRaw } from "./rfqView";
import type { UnmetSummaryRaw } from "./unmetSummary";

/**
 * The one violation shape in the app, re-exported from `previewState`.
 *
 * A second structural copy would be a place for the list and the model to
 * disagree about which material a row means, so the DFM payload below is typed
 * by the same shape the viewer highlights.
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

/**
 * What the geometry-tier check measured, so the UI can explain its own copy.
 *
 * `highlighted` is the server's own record of which patches it painted into the
 * GLB; the material name here is the string the viewer looks for.
 */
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

/**
 * One revision of a design, as both the parameter panel and the history panel
 * read it.
 *
 * `Applied` is the panel's own answer — `parameters`, `envelope_mm`, and the
 * `conflict` it renders — and the extra keys are what replay and the milestone
 * marker need from the same payload.  The server has always sent one shape for
 * both, so spelling it once keeps a replayed revision and the latest one from
 * being two different types.
 */
export type Revision = Applied & {
  /** True when this revision is the last line in the record. */
  is_latest: boolean;
  latest_revision: number;
  template: { id: string; version: string };
  step_url: string;
  volume_mm3: number;
  bom: Bom;
  violations: Violation[];
  dfm: DfmReport;
  engine_version: string;
  /**
   * Present only when the geometry shown is older than these parameters.
   *
   * A record-tier change (the draft angle, ADR-0011) is answered without a
   * rebuild, so the model, its weight and its wall verdict belong to an earlier
   * revision.  The panel has to be able to say which, rather than presenting a
   * stale model as current — that is the failure ADR-0013 rules out.
   */
  geometry_pending?: GeometryPending | null;
  /** Present only on a milestone's response. */
  milestone?: { label: string };
  /** Present only when this revision was reached by adopting a suggestion. */
  conflict?: Conflict | null;
};

/** A build the shown revision is reusing, and why nothing was rebuilt. */
export type GeometryPending = {
  /** The revision whose geometry is on screen. */
  revision: number;
  /** One sentence, assembled by the server, naming the parameter that changed. */
  note: string;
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

export class ApiFailure extends Error {
  readonly failure: Failure & { fields?: Record<string, string> };

  constructor(failure: Failure & { fields?: Record<string, string> }) {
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
        : { kind: `http_${response.status}`, message: `服务端返回 ${response.status}` };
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

export async function changeParameters(request: {
  record_id: string;
  base_revision: number;
  source_channel: string;
  changes: Record<string, string>;
}): Promise<Revision> {
  const response = await fetch(`/api/records/${request.record_id}/parameters`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      changes: request.changes,
      source_channel: request.source_channel,
      // Lets the server say what this write overrode. The outcome does not
      // depend on it: the later write wins either way (ADR-0008).
      base_revision: request.base_revision,
    }),
  });
  return readJson<Revision>(response);
}

export async function fetchRevision(recordIdOrUrl: string): Promise<Revision> {
  const url = recordIdOrUrl.startsWith("/") ? recordIdOrUrl : `/api/records/${recordIdOrUrl}`;
  return readJson<Revision>(await fetch(url));
}

export async function fetchChanges(recordId: string): Promise<ChangeLinePayload[]> {
  const body = await readJson<{ changes: ChangeLinePayload[] }>(
    await fetch(`/api/records/${recordId}/changes`),
  );
  return body.changes;
}

// -- the RFQ container (ADR-0024): reads and writes that touch no geometry --

export async function createRfq(
  templateId: string,
  // Omitted when the customer is not known yet: the container is allowed to
  // start unnamed, and supplying an empty name would be refused.
  customer?: { name: string; contact?: string; note?: string },
): Promise<RfqRaw> {
  const response = await fetch("/api/rfqs", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(
      customer === undefined
        ? { template_id: templateId }
        : { template_id: templateId, customer },
    ),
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

// -- material and density (ADR-0018) ---------------------------------------

export type DensityRowPayload = { grade: string; density_g_cm3: number; source: string };

export type MaterialTable = {
  materials: DensityRowPayload[];
  sources: Record<string, string>;
};

/** The built-in table, with each row's provenance. Public and engine-free. */
export async function fetchMaterials(): Promise<MaterialTable> {
  return readJson<MaterialTable>(await fetch("/api/materials"));
}

/**
 * Record the material this RFQ quotes, and get the re-derived BOM back.
 *
 * `density_g_cm3` is *omitted* for a grade the table can answer for — the server
 * looks it up so the record's provenance stays the table's. It is sent (possibly
 * as `null`, meaning "grade confirmed, density not yet") when the user supplies
 * the answer.
 */
export async function setMaterial(
  rfqId: string,
  request: { grade: string; density_g_cm3?: number | null },
): Promise<Revision & { material: RfqRaw["material"]; rfq: RfqRaw }> {
  const response = await fetch(`/api/rfqs/${rfqId}/material`, {
    method: "PUT",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(request),
  });
  return readJson<Revision & { material: RfqRaw["material"]; rfq: RfqRaw }>(response);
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

// -- the NL entry point (ADR-0019) -----------------------------------------

/**
 * Interpret one sentence. Answers a *proposal*, not a change: nothing is written
 * until `applyMapping` is called, which is what makes 「再窄一点」 safe to try.
 *
 * A refusal comes back as a 200 with `outcome: "rejected"` — the request was
 * understood and handled, it just became no change, and calling that an error
 * would make the normal case look like a fault.
 */
export async function previewMapping(
  recordId: string,
  sentence: string,
): Promise<PreviewWire> {
  const response = await fetch(`/api/records/${recordId}/nl/preview`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ sentence }),
  });
  return readJson<PreviewWire>(response);
}

/**
 * Keep a sentence the template cannot express (ADR-0016).
 *
 * A second, explicit call rather than a side effect of the preview: interpretation
 * never writes (ADR-0019), and recording a requirement is a write.  The server
 * re-maps the sentence itself, so this cannot store a refusal the system would
 * not have made — it answers 409 if the sentence now maps to changes.
 */
export async function recordRefusal(
  recordId: string,
  sentence: string,
): Promise<RfqRaw & { revision: number }> {
  const response = await fetch(`/api/records/${recordId}/nl/reject`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ sentence }),
  });
  return readJson<RfqRaw & { revision: number }>(response);
}

/** The cross-RFQ view of what the templates could not express (ADR-0016). */
export async function fetchUnmetSummary(): Promise<UnmetSummaryRaw> {
  return readJson<UnmetSummaryRaw>(await fetch("/api/unmet-requirements"));
}

/**
 * Confirm a proposal: the *changes the user read* are sent back verbatim.
 *
 * The server does not re-map the sentence — re-deriving would risk writing an
 * interpretation nobody saw — so the body is the proposal itself plus the
 * revision it was computed against (ADR-0008).
 */
export async function applyMapping(
  recordId: string,
  body: ConfirmBody,
): Promise<Revision & { sentence: string; changes_map: Record<string, string> }> {
  const response = await fetch(`/api/records/${recordId}/nl/apply`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  return readJson<Revision & { sentence: string; changes_map: Record<string, string> }>(
    response,
  );
}

/**
 * Adopt one DFM fix suggestion (ADR-0007).
 *
 * `changes` is sent back verbatim: the suggestion the user read is the change
 * that gets applied, rather than a re-computed one they never saw.  `baseRevision`
 * lets the server say what arrived while this row was on screen.
 */
export async function adoptFix(request: {
  record_id: string;
  base_revision: number;
  changes: Record<string, string>;
  violation_id: string;
}): Promise<Revision> {
  const response = await fetch(`/api/records/${request.record_id}/dfm-fixes/adopt`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      changes: request.changes,
      violation_id: request.violation_id,
      base_revision: request.base_revision,
    }),
  });
  return readJson<Revision>(response);
}
