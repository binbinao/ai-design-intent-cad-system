/**
 * The HTTP calls the UI makes, kept apart from the DOM and from state logic.
 *
 * Everything here is plain fetch and JSON. No geometry is read, computed or
 * repaired on this side: the server sends a GLB and we hand it to three.js
 * (ADR-0013).
 */

import type { ChangeLinePayload } from "./changeLog";
import type { Applied, Template } from "./parameterPanel";
import type { Failure } from "./previewState";

export type Violation = {
  rule: string;
  actual: number;
  threshold: number;
  unit: string;
  location: string;
  message: string;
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

export type Revision = Applied & {
  template: { id: string; version: string };
  step_url: string;
  volume_mm3: number;
  bom: Bom;
  violations: Violation[];
  engine_version: string;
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

export async function changeParameters(
  request: { record_id: string; base_revision: number; source_channel: string; changes: Record<string, string> },
): Promise<Revision> {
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

export async function fetchChanges(recordId: string): Promise<ChangeLinePayload[]> {
  const body = await readJson<{ changes: ChangeLinePayload[] }>(
    await fetch(`/api/records/${recordId}/changes`),
  );
  return body.changes;
}
