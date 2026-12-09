import { describe, expect, it } from "vitest";

import {
  empty,
  failed,
  startLoading,
  succeeded,
  supersedes,
  visibleModel,
} from "../src/previewState";

const GLB_A = "/api/records/r1/preview/1.glb";
const GLB_B = "/api/records/r1/preview/2.glb";

const envelope: [number, number, number] = [120, 60, 30];

describe("preview state", () => {
  it("shows nothing before the first derivation finishes", () => {
    expect(visibleModel(empty())).toBeNull();
  });

  it("keeps showing nothing while a derivation is in flight", () => {
    const loading = startLoading(empty());

    expect(loading.status).toBe("loading");
    expect(visibleModel(loading)).toBeNull();
  });

  it("stops showing the old model as soon as a new derivation starts", () => {
    const ready = succeeded(empty(), { revision: 1, glbUrl: GLB_A, envelopeMm: envelope });

    const loading = startLoading(ready);

    expect(visibleModel(loading)).toBeNull();
  });

  it("shows the new model once its derivation succeeds", () => {
    const ready = succeeded(empty(), { revision: 2, glbUrl: GLB_B, envelopeMm: envelope });

    expect(visibleModel(ready)).toBe(GLB_B);
  });

  it("shows the failure reason and no model when a derivation fails", () => {
    const ready = succeeded(empty(), { revision: 1, glbUrl: GLB_A, envelopeMm: envelope });
    const afterFailure = failed(ready, {
      kind: "invalid_parameters",
      message: "`length`: 9999 is outside 40..400",
    }, 2);

    expect(afterFailure.status).toBe("failed");
    expect(visibleModel(afterFailure)).toBeNull();
    if (afterFailure.status === "failed") {
      expect(afterFailure.failure.message).toContain("outside 40..400");
      expect(afterFailure.attemptedRevision).toBe(2);
    }
  });

  it("does not let a late reply to an older request overwrite a newer result", () => {
    const current = succeeded(empty(), { revision: 2, glbUrl: GLB_B, envelopeMm: envelope });

    expect(supersedes(current, 1)).toBe(false);
    expect(supersedes(current, 2)).toBe(true);
    expect(supersedes(current, 3)).toBe(true);
  });
});
