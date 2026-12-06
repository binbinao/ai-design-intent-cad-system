/**
 * Which geometry the user is currently allowed to believe, and the DFM verdict
 * that came back with it.
 *
 * This module holds no three.js and no geometry maths: it only decides what the
 * preview may claim to be true. The rules come straight from two acceptance
 * criteria:
 *
 *  - while a derivation is in flight, the previous model must not be presented
 *    as the new one;
 *  - when a derivation fails, the failure's reason is shown and no model is
 *    shown at all — never the previous one.
 *
 * Violations live on the `ready` state rather than beside it, because a
 * violation list without the revision it describes is a claim about the wrong
 * model. The wall-thickness check is geometry-tier (ADR-0011): the verdict and
 * the geometry it is about arrive together or not at all.
 */

export type Failure = {
  kind: string;
  message: string;
  detail?: string;
};

/** Structural copy of a violation, so this module stays renderer-free. */
export type Highlight = {
  body: string;
  /** Null when the engine named a face this build does not expose. */
  face: number | null;
  point: [number, number, number];
  /** The material name the highlighted patch is painted under in the GLB. */
  material: string;
};

export type Violation = {
  /** Stable across a re-derivation of the same design; keys a list row. */
  id: string;
  rule: string;
  actual: number;
  threshold: number;
  unit: string;
  location: string;
  message: string;
  /** Null for a record-tier violation, which has no face to point at. */
  highlight: Highlight | null;
};

export type PreviewState =
  | { status: "empty" }
  | { status: "loading"; pendingRevision: number | null }
  | {
      status: "ready";
      revision: number;
      glbUrl: string;
      envelopeMm: [number, number, number];
      violations: Violation[];
    }
  | { status: "failed"; failure: Failure; attemptedRevision: number | null };

export const empty = (): PreviewState => ({ status: "empty" });

export function startLoading(_current: PreviewState, pendingRevision: number | null = null): PreviewState {
  return { status: "loading", pendingRevision };
}

export function succeeded(
  _current: PreviewState,
  payload: {
    revision: number;
    glbUrl: string;
    envelopeMm: [number, number, number];
    violations?: Violation[];
  },
): PreviewState {
  return {
    status: "ready",
    revision: payload.revision,
    glbUrl: payload.glbUrl,
    envelopeMm: payload.envelopeMm,
    violations: payload.violations ?? [],
  };
}

export function failed(
  _current: PreviewState,
  failure: Failure,
  attemptedRevision: number | null = null,
): PreviewState {
  return { status: "failed", failure, attemptedRevision };
}

/** The GLB the viewer may render, or null when it must render nothing. */
export function visibleModel(state: PreviewState): string | null {
  return state.status === "ready" ? state.glbUrl : null;
}

/**
 * A late reply to an older request must not replace a newer result.
 * Returns true when `incoming` may be applied over `current`.
 */
export function supersedes(current: PreviewState, incomingRevision: number): boolean {
  if (current.status !== "ready") return true;
  return incomingRevision >= current.revision;
}
