/**
 * The parameter panel as pure state transitions.
 *
 * A semi-professional must be able to point at a number and say "why is this
 * 2.5" (ADR-0008).  That makes two things non-negotiable, and both live here,
 * away from the DOM:
 *
 *  1. the panel and the intent record show the *same* value — so the only way a
 *     row's `value` changes is by adopting a server payload, and an edit in
 *     flight is a `draft` that sits beside `value` rather than replacing it;
 *  2. when the NL channel wrote the same parameter while the user was typing,
 *     the later write wins and the user is told which change it overrode.  The
 *     server decides "later" (its sequence number), so this module never
 *     compares clocks; it only reports what the server said.
 *
 * No geometry, no three.js, no fetch: `main.ts` owns the DOM and the HTTP calls
 * and asks this module what to show and what to send.
 */

import type { Failure } from "./previewState";

export type ParameterSpec = {
  name: string;
  /** The template's own word for it ("壁厚"), not the identifier. */
  label: string;
  /** One sentence on what the number means to a semi-professional. */
  meaning: string;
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
  /**
   * This family's own minimum draft angle, from its `generator.toml`.
   *
   * Optional because the type describes what the panel can render, and a family
   * that declares none must render as "undeclared" rather than borrow a number.
   */
  min_draft_deg?: number;
  /** The family's ordering-code pattern, verbatim; empty when it publishes none. */
  order_code_pattern?: string;
};

/** One change the panel missed, as the server reports it. */
export type SupersededChange = {
  sequence: number;
  recorded_at: string;
  source_channel: string;
  source_label?: string;
  changed: Record<string, string>;
  quality?: Record<string, unknown>;
};

export type Conflict = {
  expected_revision: number;
  actual_revision: number;
  message: string;
  superseded: SupersededChange[];
};

/** What the server answers after a successful change. */
export type Applied = {
  record_id: string;
  revision: number;
  parameters: Record<string, string>;
  envelope_mm: [number, number, number];
  glb_url: string;
  conflict: Conflict | null;
};

export type Refusal = {
  parameter: string;
  message: string;
  /** The legal range, spelled the way the row spells it ("40–400 mm"). */
  range: string;
  min?: string;
  max?: string;
  values?: string;
};

export type PanelState = {
  /** The template the panel is showing; `null` until one is chosen. */
  template: Template | null;
  recordId: string | null;
  revision: number;
  /** Exactly what the record replays to — never an optimistic guess. */
  values: Record<string, string>;
  /** Per-parameter text the user is typing, before it is applied. */
  drafts: Record<string, string>;
  /** Per-parameter refusals, keyed by parameter name. */
  refusals: Record<string, Refusal>;
  /** The last value handed to the queue per parameter, to drop duplicates. */
  sent: Record<string, string>;
  /** The revision being built, or null when nothing is in flight. */
  pending: number | null;
  conflict: Conflict | null;
};

export type ChangeRequest = {
  record_id: string;
  base_revision: number;
  source_channel: "direct_edit";
  changes: Record<string, string>;
};

export type Row = {
  name: string;
  label: string;
  meaning: string;
  type: string;
  unit: string;
  /** The recorded value. */
  value: string;
  /** What the user has typed but not yet committed ("" when idle). */
  draft: string;
  /** The legal range or the allowed values, in one string. */
  range: string;
  min?: number;
  max?: number;
  values?: string[];
  refusal: Refusal | null;
};

export const SOURCE_LABELS: Record<string, string> = {
  template_selected: "模板默认值",
  direct_edit: "直接编辑",
  natural_language: "自然语言",
};

export function sourceLabel(channel: string): string {
  return SOURCE_LABELS[channel] ?? channel;
}

export function emptyPanel(): PanelState {
  return {
    template: null,
    recordId: null,
    revision: 0,
    values: {},
    drafts: {},
    refusals: {},
    sent: {},
    pending: null,
    conflict: null,
  };
}

/**
 * Start a record: adopt its template and its numbers wholesale.
 *
 * Everything the previous record left behind — drafts, refusals, a conflict
 * notice, a pending revision — belongs to the old design and is dropped, so a
 * half-typed 200 mm cannot be applied to a different part family.
 */
export function opened(
  _current: PanelState,
  template: Template,
  payload: Applied,
): PanelState {
  return {
    template,
    recordId: payload.record_id,
    revision: payload.revision,
    values: { ...payload.parameters },
    drafts: {},
    refusals: {},
    sent: {},
    pending: null,
    conflict: null,
  };
}

/**
 * The user typed into one row.
 *
 * Checking the range here is not redundant with the server's check: a plainly
 * impossible number should never cost a build, and the message has to name the
 * legal range before the user has to wait for a round trip.  The server stays
 * the authority — see `refused`.
 */
export function beginEdit(current: PanelState, name: string, text: string): PanelState {
  const drafts = { ...current.drafts, [name]: text };
  const refusals = { ...current.refusals };
  delete refusals[name];
  return { ...current, drafts, refusals };
}

/** Abandon a draft, e.g. when the row loses focus without a change. */
export function cancelEdit(current: PanelState, name: string): PanelState {
  const drafts = { ...current.drafts };
  delete drafts[name];
  return { ...current, drafts };
}

/**
 * Turn one row's draft into a change request.
 *
 * Returns null when the draft is not a legal value for that row; the refusal is
 * then on `state.refusals` for the caller to show, and nothing is sent — so an
 * invalid number never reaches the record.
 */
export function submitEdit(current: PanelState, name: string): ChangeRequest | null {
  const text = current.drafts[name];
  const spec = current.template?.parameters.find((entry) => entry.name === name);
  if (text === undefined || current.recordId === null || !spec) return null;

  const refusal = refuseLocally(spec, text);
  if (refusal) {
    // The draft is dropped as well as refused: leaving "9999 mm" in the box
    // would show a number the record does not contain, right next to the
    // message saying it was not accepted.
    current.refusals[name] = refusal;
    delete current.drafts[name];
    return null;
  }

  return {
    record_id: current.recordId,
    // The revision the panel is showing. The server compares it with its own
    // and reports anything that happened in between.
    base_revision: current.revision,
    source_channel: "direct_edit",
    changes: { [name]: normalizedFor(spec, text.trim()) },
  };
}

/** The request is on its way: a newer revision is being built. */
export function sending(current: PanelState): PanelState {
  // Entering this state means the drafts are now on their way; recording them
  // is what lets a duplicate commit be dropped while they build.
  const sent = { ...current.sent };
  for (const [name, draft] of Object.entries(current.drafts)) {
    const spec = current.template?.parameters.find((entry) => entry.name === name);
    sent[name] = normalizedFor(spec, draft.trim());
  }

  return { ...current, sent, pending: current.revision + 1, conflict: null };
}

/**
 * Adopt the server's answer — the only way `values` changes.
 *
 * An answer for a revision that is not newer than what is on screen is a late
 * reply to a question already moved past; adopting it would roll the panel back
 * to a design the user has left, and would contradict the record.
 */
export function applied(current: PanelState, payload: Applied): PanelState {
  if (payload.revision <= current.revision) return current;

  return {
    ...current,
    recordId: payload.record_id,
    revision: payload.revision,
    values: { ...payload.parameters },
    drafts: {},
    refusals: {},
    // Keep `sent`: a reply can arrive while a duplicate commit is still queued
    // behind it, and that duplicate must stay deduplicated.
    pending: null,
    conflict: payload.conflict,
  };
}

/**
 * The server refused: drop the draft so the row shows the value the design
 * actually has, and keep the reason (with the legal range) on that row.
 */
export function refused(
  current: PanelState,
  failure: Failure & { fields?: Record<string, string> },
): PanelState {
  const fields = failure.fields ?? {};
  const parameter = fields.parameter ?? "";
  if (!parameter) {
    return { ...current, pending: null };
  }

  const drafts = { ...current.drafts };
  delete drafts[parameter];

  return {
    ...current,
    drafts,
    refusals: {
      ...current.refusals,
      [parameter]: {
        parameter,
        message: failure.message,
        range: formatRangeFromFields(fields),
        min: fields.minimum,
        max: fields.maximum,
        values: fields.values,
      },
    },
    pending: null,
  };
}

export function isSending(state: PanelState): boolean {
  return state.pending !== null;
}

/**
 * Should this commit be sent at all?
 *
 * The panel re-renders on every keystroke, which takes focus off the input and
 * fires `blur` — and `blur` is a commit.  Without this check one edit would
 * reach the record twice, and the log would show a change nobody made.  Two
 * cases are therefore not new work:
 *
 *  - the value is the one the record already holds;
 *  - the same draft is already being built (`sent` remembers the last one).
 */
export function shouldSend(state: PanelState, name: string, value: string): boolean {
  const draft = state.drafts[name];
  const normalized = normalizedFor(
    state.template?.parameters.find((entry) => entry.name === name),
    value.trim(),
  );

  if (state.sent[name] === normalized && draft === value) return false;
  if (draft === undefined && state.values[name] === normalized) return false;
  return true;
}

/** Remember that a commit for this value has been handed to the queue. */
export function noteSent(state: PanelState, name: string, value: string): PanelState {
  const spec = state.template?.parameters.find((entry) => entry.name === name);
  return { ...state, sent: { ...state.sent, [name]: normalizedFor(spec, value.trim()) } };
}

export function pendingRevision(state: PanelState): number | null {
  return state.pending;
}

export function acknowledgeConflict(state: PanelState): PanelState {
  return { ...state, conflict: null };
}

export type ConflictNotice = {
  message: string;
  lines: {
    sequence: number;
    source: string;
    changed: Record<string, string>;
    mass: string | null;
  }[];
};

/**
 * The visible warning that the other channel wrote first.
 *
 * Worded as "this one won, that one is still in the log" because that is the
 * whole rule (ADR-0008) — a user who cannot tell which value is live will not
 * trust either number.
 */
export function conflictNotice(state: PanelState): ConflictNotice | null {
  if (!state.conflict) return null;
  return {
    message: state.conflict.message,
    lines: state.conflict.superseded.map((entry) => ({
      sequence: entry.sequence,
      source: entry.source_label ?? sourceLabel(entry.source_channel),
      changed: { ...entry.changed },
      mass: formatMass(entry.quality?.["mass_g"]),
    })),
  };
}

/** Every declared parameter, in the template's order, ready to render. */
export function rows(state: PanelState): Row[] {
  const template = state.template;
  if (!template) return [];

  return template.parameters.map((spec) => ({
    name: spec.name,
    label: spec.label || spec.name,
    meaning: spec.meaning,
    type: spec.type,
    unit: spec.unit,
    value: state.values[spec.name] ?? formatDefault(spec),
    draft: state.drafts[spec.name] ?? "",
    range: describeRange(spec),
    min: spec.min,
    max: spec.max,
    values: spec.values,
    refusal: state.refusals[spec.name] ?? null,
  }));
}

export function describeRange(spec: ParameterSpec): string {
  const unit = spec.unit ? ` ${spec.unit}` : "";
  if (spec.values?.length) return spec.values.join(" / ");
  if (spec.min !== undefined && spec.max !== undefined) return `${spec.min}–${spec.max}${unit}`;
  if (spec.min !== undefined) return `≥ ${spec.min}${unit}`;
  if (spec.max !== undefined) return `≤ ${spec.max}${unit}`;
  return spec.unit;
}

function formatDefault(spec: ParameterSpec): string {
  const value = spec.default;
  if (typeof value !== "number") return String(value);
  const unit = spec.unit ? ` ${spec.unit}` : "";
  return `${trimNumber(value)}${unit}`;
}

function formatMass(mass: unknown): string | null {
  return typeof mass === "number" ? `${mass.toFixed(2)} g` : null;
}

const NUMBER = /^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([^\d\s]*)\s*$/;

/**
 * The same rule the server applies, checked early so the user does not wait for
 * a build to learn that 9999 mm is not a length.
 */
function refuseLocally(spec: ParameterSpec, text: string): Refusal | null {
  const range = describeRange(spec);
  const label = spec.label || spec.name;

  if (spec.values?.length) {
    const choice = text.trim();
    if (!spec.values.includes(choice)) {
      return {
        parameter: spec.name,
        message: `「${choice}」不是${label}的合法取值,可选:${range}`,
        range,
        values: spec.values.join(", "),
      };
    }
    return null;
  }

  const match = NUMBER.exec(text);
  if (!match) {
    return {
      parameter: spec.name,
      message: `${label}要填数字,收到「${text}」;合法范围 ${range}`,
      range,
    };
  }

  const value = Number(match[1]);
  const unit = (match[2] ?? "").trim();
  if (unit && unit !== spec.unit) {
    return {
      parameter: spec.name,
      message: `${label}的单位是 ${spec.unit || "(无)"},收到「${unit}」;合法范围 ${range}`,
      range,
    };
  }

  if (spec.min !== undefined && value < spec.min) {
    return {
      parameter: spec.name,
      message: `${label}的取值 ${match[1]} 低于下限;合法范围 ${range}`,
      range,
      min: String(spec.min),
      max: spec.max === undefined ? undefined : String(spec.max),
    };
  }
  if (spec.max !== undefined && value > spec.max) {
    return {
      parameter: spec.name,
      message: `${label}的取值 ${match[1]} 高于上限;合法范围 ${range}`,
      range,
      min: spec.min === undefined ? undefined : String(spec.min),
      max: String(spec.max),
    };
  }
  return null;
}

/** `120` → `120 mm`; a choice stays exactly as chosen. */
function normalizedFor(spec: ParameterSpec | undefined, text: string): string {
  if (!spec || spec.values?.length) return text;
  const match = NUMBER.exec(text);
  if (!match) return text;
  const value = Number(match[1]);
  const unit = (match[2] ?? "").trim() || spec.unit;
  const number = trimNumber(value);
  return unit ? `${number} ${unit}` : number;
}

function trimNumber(value: number): string {
  return Number.isInteger(value) ? String(value) : String(Number(value.toPrecision(12)));
}

function formatRangeFromFields(fields: Record<string, string>): string {
  if (fields.values) return fields.values;
  const unit = fields.unit ? ` ${fields.unit}` : "";
  if (fields.minimum !== undefined && fields.maximum !== undefined) {
    return `${fields.minimum}–${fields.maximum}${unit}`;
  }
  if (fields.minimum !== undefined) return `≥ ${fields.minimum}${unit}`;
  if (fields.maximum !== undefined) return `≤ ${fields.maximum}${unit}`;
  return "";
}
