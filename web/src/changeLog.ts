/**
 * The change log, as state transitions.
 *
 * The panel and the history show one record, so the channel vocabulary must not
 * be spelled twice: `sourceLabel` is re-exported from `parameterPanel` and used
 * here, which is what keeps 「直接编辑」 identical in both places.
 *
 * The log is append-only (ADR-0023), so this module also refuses to shrink: a
 * refresh that returns fewer lines is a stale read, not a rollback.
 */

import { sourceLabel } from "./parameterPanel";

export { sourceLabel } from "./parameterPanel";

export type ChangeLinePayload = {
  sequence: number;
  recorded_at: string;
  source_channel: string;
  source_label?: string;
  changed: Record<string, string>;
  parameters: Record<string, string>;
  quality?: Record<string, unknown>;
};

export type ChangeLine = {
  sequence: number;
  at: string;
  /** The stored token, for styling by channel. */
  channel: string;
  /** The user-facing channel name, e.g. 直接编辑. */
  source: string;
  changed: { name: string; value: string }[];
  /** The mass this change produced, formatted; null when the density was unknown. */
  mass: string | null;
};

export type LogState = {
  lines: ChangeLinePayload[];
};

export function emptyLog(): LogState {
  return { lines: [] };
}

export function received(current: LogState, lines: ChangeLinePayload[]): LogState {
  if (lines.length < current.lines.length) return current;
  return { lines: [...lines] };
}

export function changeLines(state: LogState): ChangeLine[] {
  return state.lines.map(changeLine);
}

export function changeLine(payload: ChangeLinePayload): ChangeLine {
  const mass = payload.quality?.["mass_g"];
  return {
    sequence: payload.sequence,
    at: payload.recorded_at,
    channel: payload.source_channel,
    source: payload.source_label ?? sourceLabel(payload.source_channel),
    changed: Object.entries(payload.changed).map(([name, value]) => ({ name, value })),
    mass: typeof mass === "number" ? `${mass.toFixed(2)} g` : null,
  };
}
