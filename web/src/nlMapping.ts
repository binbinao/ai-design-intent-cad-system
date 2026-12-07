/**
 * The NL entry point as pure state.
 *
 * The ticket's whole point is that a sentence becomes a *visible proposal*: the
 * user reads what the system heard, before it is history.  So the shape here is
 * a small machine rather than a form handler —
 *
 *   idle → mapping → ready | refused → confirming → idle
 *
 * — and the two rules that make it safe live in the transitions, where they can
 * be tested without a browser:
 *
 *  1. nothing is written until `confirmRequest` is sent, and that only exists
 *     while a *readable* proposal is on screen;
 *  2. each proposed change can be unticked before confirming, because "it heard
 *     the length, but I meant the width" is a misunderstanding the user must be
 *     able to drop one line at a time (ADR-0016).
 *
 * ADR-0019 is visible here too: every string this module produces is either the
 * user's own sentence or the server's deterministic copy. Nothing is composed
 * from model output.
 */

/** One parameter the sentence would move, as the server described it. */
export type ProposedChange = {
  name: string;
  label: string;
  before: string;
  after: string;
  /** 「壁厚:2.5 mm → 3 mm」, assembled server-side from the schema. */
  text: string;
};

/** One parameter the template can change — the answer to "what should I say?". */
export type ParameterBrief = {
  name: string;
  label: string;
  meaning: string;
  range: string;
  current: string;
};

export type Rejection = {
  reasonCode: string;
  message: string;
  detail: string;
  /** The sentence, verbatim, so a refusal never paraphrases the user. */
  sentence: string;
  parameters: ParameterBrief[];
};

/** What `POST /nl/preview` answers. */
export type PreviewPayload = {
  sentence: string;
  mapper: string;
  outcome: "changes" | "rejected";
  changes: ProposedChange[];
  rejection: Rejection | null;
  base_revision: number;
};

export type NlStatus = "idle" | "mapping" | "ready" | "refused" | "confirming";

/**
 * What the server said when it kept a refused sentence (ADR-0016).
 *
 * A refusal has two halves, and they are different promises: "we understood you
 * and cannot do it" is an answer the user reads, "your words are now part of
 * this RFQ" is a fact about the record.  The panel may only claim the second
 * once the recording call has returned, which is why it is its own field rather
 * than a flag on the preview.
 */
export type RecordedRefusal = {
  /** The line the refusal was appended as, so the history can be pointed at. */
  revision: number;
  reasonCode: string;
};

/** The preview as the server sends it: snake_case, and more than the panel needs. */
export type BriefWire = ParameterBrief & {
  type: string;
  unit: string;
  min?: number;
  max?: number;
  values?: string[];
};

export type PreviewWire = {
  sentence: string;
  mapper: string;
  outcome: "changes" | "rejected";
  /** The change set as the server's own record spells it. Sent for callers that
   * want the map rather than the rows; the panel reads `changes` because it has
   * to show each parameter's label and previous value. */
  changes_map: Record<string, string>;
  changes: ProposedChange[];
  rejection: {
    reason_code: string;
    message: string;
    detail: string;
    unmet_requirement: { text: string; reason: string };
    parameters: BriefWire[];
  } | null;
  record_id: string;
  base_revision: number;
};

/**
 * The server's payload in the panel's own vocabulary.
 *
 * The wire is snake_case because the record is (ADR-0023: field names are spelled
 * out, and the log's spelling wins), the panel is camelCase because it is
 * TypeScript. One function does the translation so no view has to remember which
 * spelling it is holding — the same reason `rfqView.fromServer` exists.
 */
export function fromPreview(wire: PreviewWire): PreviewPayload {
  return {
    sentence: wire.sentence,
    mapper: wire.mapper,
    outcome: wire.outcome,
    changes: wire.changes,
    rejection: wire.rejection
      ? {
          reasonCode: wire.rejection.reason_code,
          message: wire.rejection.message,
          detail: wire.rejection.detail,
          sentence: wire.sentence,
          // Only the fields the panel renders are carried over: the server's row
          // also holds `type`/`min`/`max`, and copying them here would make the
          // panel's type a promise about fields nobody reads.
          parameters: wire.rejection.parameters.map((parameter) => ({
            name: parameter.name,
            label: parameter.label,
            meaning: parameter.meaning,
            range: parameter.range,
            current: parameter.current,
          })),
        }
      : null,
    base_revision: wire.base_revision,
  };
}

export type NlPanel = {
  sentence: string;
  status: NlStatus;
  /** The proposal, or null before one arrives / after it is dismissed. */
  preview: PreviewPayload | null;
  /** Which proposals are still wanted; a name absent from here is not sent. */
  kept: Record<string, boolean>;
  /** The revision the preview was computed against (ADR-0008). */
  baseRevision: number | null;
  /** Set once a refusal has been written into the RFQ and the log. */
  recordedAsUnmet: RecordedRefusal | null;
  error: string | null;
};

export function emptyNl(): NlPanel {
  return {
    sentence: "",
    status: "idle",
    preview: null,
    kept: {},
    baseRevision: null,
    recordedAsUnmet: null,
    error: null,
  };
}

/** The user changed the sentence box. A stale proposal no longer applies to it. */
export function typing(current: NlPanel, sentence: string): NlPanel {
  if (current.status === "mapping" || current.status === "confirming") {
    // The request is in flight; the box may update but the proposal still
    // describes the sentence that was sent, so it is not cleared here.
    return { ...current, sentence };
  }
  if (sentence === current.sentence) return current;
  return {
    ...current,
    sentence,
    preview: null,
    kept: {},
    status: "idle",
    // A new sentence is a new question; the last one's recording is its own fact.
    recordedAsUnmet: null,
    error: null,
  };
}

export function mapping(current: NlPanel): NlPanel {
  return { ...current, status: "mapping", preview: null, kept: {}, error: null };
}

/**
 * Adopt a preview.
 *
 * Every change starts ticked: the proposal *is* the interpretation, and asking
 * the user to re-approve each line it already showed would make the confirmation
 * meaningless. Unticking is how they disagree with one line of it.
 */
export function previewed(current: NlPanel, payload: PreviewPayload): NlPanel {
  const kept: Record<string, boolean> = {};
  for (const change of payload.changes) kept[change.name] = true;

  return {
    ...current,
    sentence: payload.sentence,
    status: payload.outcome === "changes" ? "ready" : "refused",
    preview: payload,
    kept,
    baseRevision: payload.base_revision,
    // A fresh preview has not been recorded yet, whatever the last one was.
    recordedAsUnmet: null,
    error: null,
  };
}

/**
 * The server kept the refused sentence: it is now an unmet requirement (ADR-0016).
 *
 * Nothing is confirmable here and nothing needs to be — the sentence changed no
 * parameter.  What changes is only what the panel may say: "this is part of the
 * RFQ now" instead of "this is what I could not do".
 */
export function recorded(
  current: NlPanel,
  entry: RecordedRefusal,
): NlPanel {
  if (current.status !== "refused") return current;
  return { ...current, recordedAsUnmet: entry, error: null };
}

/** The recording call failed: the refusal stays on screen, with the reason. */
export function recordFailure(current: NlPanel, message: string): NlPanel {
  return { ...current, recordedAsUnmet: null, error: message };
}

/**
 * The note under a refusal.
 *
 * Two sentences, and which one appears is the difference between "your request
 * did not go through" and "we are keeping it".  Wording is neutral by design
 * (ADR-0016): 「本次未能满足的需求」 describes what this RFQ could not do, not what
 * the user did wrong.
 */
export function refusalNote(current: NlPanel): string {
  if (current.status !== "refused") return "";
  if (current.recordedAsUnmet) {
    return "这句话已记为本次未能满足的需求,会出现在 RFQ 里,并作为一条拒绝记录留在意图记录中。";
  }
  return "这句话没有改动任何参数:它没能对应到当前模板的可改参数。";
}

/** The preview request itself could not be made (transport, mapper unconfigured). */
export function previewFailed(current: NlPanel, message: string): NlPanel {
  return { ...current, status: "idle", preview: null, kept: {}, error: message };
}

/** Tick or untick one proposed change. */
export function keep(current: NlPanel, name: string, wanted: boolean): NlPanel {
  if (!current.preview) return current;
  if (!current.preview.changes.some((change) => change.name === name)) return current;
  return { ...current, kept: { ...current.kept, [name]: wanted } };
}

/** The changes that would be sent, in the order the server listed them. */
export function keptChanges(current: NlPanel): ProposedChange[] {
  if (!current.preview) return [];
  return current.preview.changes.filter((change) => current.kept[change.name]);
}

export function canConfirm(current: NlPanel): boolean {
  return current.status === "ready" && keptChanges(current).length > 0;
}

export type ConfirmBody = {
  sentence: string;
  changes: Record<string, string>;
  base_revision: number | null;
};

/**
 * The body `POST /nl/apply` gets, or null when there is nothing to confirm.
 *
 * Deliberately built from the preview that is on screen (the changes the user
 * read), not from a re-mapping: applying a re-derivation would risk writing a
 * change nobody saw — the same rule the DFM fix door follows.
 */
export function confirmRequest(current: NlPanel): ConfirmBody | null {
  if (!canConfirm(current) || !current.preview) return null;
  const changes: Record<string, string> = {};
  for (const change of keptChanges(current)) changes[change.name] = change.after;
  return {
    sentence: current.sentence,
    changes,
    base_revision: current.baseRevision,
  };
}

/** The confirmation is on its way. */
export function confirming(current: NlPanel): NlPanel {
  return { ...current, status: "confirming", error: null };
}

/** The record took the change: the proposal is spent, so the panel empties. */
export function confirmed(_current: NlPanel): NlPanel {
  return emptyNl();
}

/** The confirmation was refused: keep the proposal so the user can adjust it. */
export function confirmFailed(current: NlPanel, message: string): NlPanel {
  return { ...current, status: "ready", error: message };
}

/**
 * Dismiss the proposal.
 *
 * This is the cancel the ticket asks about: nothing was staged on the server, so
 * "cancel" is simply forgetting the proposal — the record is untouched and there
 * is nothing to undo.
 */
export function dismissed(current: NlPanel): NlPanel {
  return {
    ...current,
    preview: null,
    kept: {},
    status: "idle",
    recordedAsUnmet: null,
    error: null,
    baseRevision: null,
  };
}

/** One line of the confirmation summary: what changes are about to be written. */
export type ConfirmSummary = {
  headline: string;
  lines: string[];
};

export function confirmSummary(current: NlPanel): ConfirmSummary | null {
  const changes = keptChanges(current);
  if (changes.length === 0) return null;
  return {
    headline:
      changes.length === 1
        ? "确认这一处改动后写入意图记录:"
        : `确认这 ${changes.length} 处改动后写入意图记录:`,
    lines: changes.map((change) => change.text),
  };
}
