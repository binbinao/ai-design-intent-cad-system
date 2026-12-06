/**
 * The history panel's state: which changes exist, where they came from, what
 * each one cost, and which position the design is being shown at.
 *
 * Like `previewState.ts`, this module holds no geometry and no fetching — it only
 * decides what the panel may claim. Two rules come straight from the ticket:
 *
 *  - a replayed position must be distinguishable from the latest one, so the UI
 *    can offer "back to latest" and never let a user mistake history for current
 *    (the same reason `previewState` refuses to show a stale model);
 *  - undo/redo availability is *reported from the log*, not computed here. The
 *    server recovers it by replaying; a second opinion in the browser could
 *    disagree with the record and there is no way to tell which is right.
 */

export type HistoryRow = {
  position: number;
  recordedAt: string;
  channelLabel: string;
  sourceChannel: string;
  /** Parameter values this change set, keyed by name. Empty for a marker. */
  changed: Record<string, string>;
  massBefore: number | null;
  massAfter: number | null;
  massDelta: number | null;
  isMilestone: boolean;
  /** A refusal: a line that changed nothing, kept so refusals are countable. */
  isRejection: boolean;
  /** The sentence a line came from (a confirmed change or a refusal), verbatim. */
  sentence: string | null;
  /** The reason a refusal was given, in the server's own copy. */
  rejectionReason: string | null;
  /** The name the user gave a milestone; null for ordinary changes. */
  label: string | null;
  /** For an undo or redo: the line it reverses. */
  reverts: number | null;
  isLatest: boolean;
};export type HistoryPanel = {
  recordId: string | null;
  rows: HistoryRow[];
  /** The position being shown, or null when there is no record yet. */
  selected: number | null;
  latest: number | null;
  undoAvailable: boolean;
  redoAvailable: boolean;
};

type ServerEntry = {
  sequence: number;
  recorded_at: string;
  kind?: string;
  kind_hint?: string;
  source_channel: string;
  channel_label?: string;
  template?: { id: string; version: string };
  engine_version?: string;
  changed?: Record<string, string>;
  parameters?: Record<string, string>;
  quality?: Record<string, unknown>;
  mass_before_g?: number | null;
  mass_after_g?: number | null;
  mass_delta_g?: number | null;
  reverts_sequence?: number | null;
  milestone_label?: string | null;
  /** Present on an NL line (a change or a refusal): the sentence it came from. */
  nl_request?: { sentence: string } | null;
  /** Present only on a refusal: why it could not be mapped. */
  rejection?: { reason_code: string; message: string } | null;
};

export type ServerHistory = {
  record_id: string;
  latest_revision: number;
  can_undo: boolean;
  can_redo: boolean;
  entries: ServerEntry[];
};

const CHANNEL_LABELS: Record<string, string> = {
  template_selected: "模板默认",
  direct_edit: "直接编辑",
  nl: "NL",
  undo: "撤销",
  redo: "重做",
  milestone: "方案分界",
};

/** Never fails: an unknown channel is shown verbatim rather than hidden. */
export function channelLabel(source: string): string {
  return CHANNEL_LABELS[source] ?? source;
}

export const emptyHistory = (): HistoryPanel => ({
  recordId: null,
  rows: [],
  selected: null,
  latest: null,
  undoAvailable: false,
  redoAvailable: false,
});

export function historyFromServer(payload: ServerHistory): HistoryPanel {
  const rows: HistoryRow[] = payload.entries.map((entry) => ({
    position: entry.sequence,
    recordedAt: entry.recorded_at,
    channelLabel: entry.channel_label ?? channelLabel(entry.source_channel),
    sourceChannel: entry.source_channel,
    changed: entry.changed ?? {},
    massBefore: entry.mass_before_g ?? null,
    massAfter: entry.mass_after_g ?? null,
    massDelta: entry.mass_delta_g ?? null,
    isMilestone: entry.kind === "milestone",
    isRejection: entry.kind === "rejection",
    sentence: entry.nl_request?.sentence ?? null,
    rejectionReason: entry.rejection?.message ?? null,
    label: entry.milestone_label ?? null,
    reverts: entry.reverts_sequence ?? null,
    isLatest: entry.sequence === payload.latest_revision,
  }));

  return {
    recordId: payload.record_id,
    rows,
    // Opening the panel shows the current design, never a stale position.
    selected: payload.latest_revision,
    latest: payload.latest_revision,
    undoAvailable: payload.can_undo,
    redoAvailable: payload.can_redo,
  };
}

export function latestPosition(panel: HistoryPanel): number | null {
  return panel.latest;
}

/**
 * Adopt a freshly-read log, refusing to shrink.
 *
 * The record is append-only (ADR-0023), so a read that returns fewer lines than
 * the panel already shows is a stale answer, not a rollback: adopting it would
 * make an undo or a milestone disappear from the screen while the file still
 * contains it.  This is the one rule the old `changeLog.received` carried and
 * the history panel inherits now that it renders the log.
 */
export function refreshed(panel: HistoryPanel, payload: ServerHistory): HistoryPanel {
  const next = historyFromServer(payload);
  if (next.rows.length < panel.rows.length) return panel;
  return next;
}

/** Choose a position to show; a position not in the log is ignored. */
export function withSelection(panel: HistoryPanel, position: number): HistoryPanel {
  if (!panel.rows.some((row) => row.position === position)) return panel;
  return { ...panel, selected: position };
}

export function entryAt(panel: HistoryPanel, position: number): HistoryRow | null {
  return panel.rows.find((row) => row.position === position) ?? null;
}

export function selectedEntry(panel: HistoryPanel): HistoryRow | null {
  return panel.selected === null ? null : entryAt(panel, panel.selected);
}

/** The position the deriver should be asked for, or null when there is none. */
export function replayTarget(panel: HistoryPanel): number | null {
  return panel.selected;
}

export function isViewingHistory(panel: HistoryPanel): boolean {
  return panel.selected !== null && panel.selected !== panel.latest;
}

export function canUndo(panel: HistoryPanel): boolean {
  return panel.undoAvailable;
}

export function canRedo(panel: HistoryPanel): boolean {
  return panel.redoAvailable;
}
