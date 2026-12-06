import { describe, expect, it } from "vitest";

import {
  canRedo,
  canUndo,
  channelLabel,
  emptyHistory,
  entryAt,
  historyFromServer,
  latestPosition,
  refreshed,
  replayTarget,
  selectedEntry,
  withSelection,
  type ServerHistory,
} from "./historyPanel";

const server: ServerHistory = {
  record_id: "abc123",
  latest_revision: 4,
  can_undo: true,
  can_redo: false,
  entries: [
    {
      sequence: 1,
      recorded_at: "2026-12-06T04:00:00Z",
      kind: "change",
      kind_hint: "change",
      source_channel: "template_selected",
      channel_label: "模板默认",
      engine_version: "0.56.0",
      template: { id: "bracket", version: "sha256:abc" },
      changed: { length: "120 mm" },
      parameters: { length: "120 mm", wall_thickness: "2.5 mm" },
      quality: { mass_g: 56.74 },
      mass_before_g: null,
      mass_after_g: 56.74,
      mass_delta_g: null,
      reverts_sequence: null,
      milestone_label: null,
    },
    {
      sequence: 2,
      recorded_at: "2026-12-06T04:05:00Z",
      kind: "change",
      kind_hint: "change",
      source_channel: "nl",
      channel_label: "NL",
      engine_version: "0.56.0",
      template: { id: "bracket", version: "sha256:abc" },
      changed: { wall_thickness: "2.5 mm" },
      parameters: { length: "120 mm", wall_thickness: "2.5 mm" },
      quality: { mass_g: 61.2 },
      mass_before_g: 56.74,
      mass_after_g: 61.2,
      mass_delta_g: 4.46,
      reverts_sequence: null,
      milestone_label: null,
    },
    {
      sequence: 3,
      recorded_at: "2026-12-06T04:06:00Z",
      kind: "milestone",
      kind_hint: "milestone",
      source_channel: "milestone",
      channel_label: "方案分界",
      engine_version: "0.56.0",
      template: { id: "bracket", version: "sha256:abc" },
      changed: {},
      parameters: { length: "120 mm", wall_thickness: "2.5 mm" },
      quality: { mass_g: 61.2 },
      mass_before_g: 61.2,
      mass_after_g: 61.2,
      mass_delta_g: 0,
      reverts_sequence: null,
      milestone_label: "方案 A:加厚版",
    },
    {
      sequence: 4,
      recorded_at: "2026-12-06T04:10:00Z",
      kind: "change",
      kind_hint: "revert",
      source_channel: "undo",
      channel_label: "撤销",
      engine_version: "0.56.0",
      template: { id: "bracket", version: "sha256:abc" },
      changed: { wall_thickness: "2.0 mm" },
      parameters: { length: "120 mm", wall_thickness: "2.0 mm" },
      quality: { mass_g: 58.9 },
      mass_before_g: 61.2,
      mass_after_g: 58.9,
      mass_delta_g: -2.3,
      reverts_sequence: 2,
      milestone_label: null,
    },
  ],
};

describe("history rows", () => {
  /** `noUncheckedIndexedAccess` is on, so indexing is checked; the fixtures fix the length. */
  const row = (panel: ReturnType<typeof historyFromServer>, index: number) => {
    const found = panel.rows[index];
    if (!found) throw new Error(`no row ${index}`);
    return found;
  };

  it("lists every change in the order the log records", () => {
    const panel = historyFromServer(server);

    expect(panel.rows.map((row) => row.position)).toEqual([1, 2, 3, 4]);
  });

  it("says which channel each change came from, in words", () => {
    const panel = historyFromServer(server);

    expect(panel.rows.map((row) => row.channelLabel)).toEqual([
      "模板默认",
      "NL",
      "方案分界",
      "撤销",
    ]);
  });

  it("shows the mass on both sides of a change, so the panel can show its cost", () => {
    const panel = historyFromServer(server);

    expect(row(panel, 1).massBefore).toBe(56.74);
    expect(row(panel, 1).massAfter).toBe(61.2);
    expect(row(panel, 1).massDelta).toBe(4.46);
  });

  it("marks an undo as a reversal of the line it names", () => {
    const panel = historyFromServer(server);

    expect(row(panel, 3).reverts).toBe(2);
  });

  it("surfaces a milestone marker with its name and no parameter change", () => {
    const milestone = row(historyFromServer(server), 2);

    expect(milestone.isMilestone).toBe(true);
    expect(milestone.label).toBe("方案 A:加厚版");
    expect(milestone.changed).toEqual({});
  });

  it("falls back to the raw channel when the log names one it does not know", () => {
    expect(channelLabel("from_import")).toBe("from_import");
    expect(channelLabel("direct_edit")).toBe("直接编辑");
  });

  it("shows a refusal as a refusal, not as a change that did nothing", () => {
    // ADR-0016: a refused sentence is a line in the log, but it moved no value.
    // The panel must not offer it for undo, nor read it as `changed: {}` — the
    // two are different facts about the same record.
    const withRefusal: ServerHistory = {
      ...server,
      latest_revision: 5,
      entries: [
        ...server.entries,
        {
          sequence: 5,
          recorded_at: "2026-12-06T04:12:00Z",
          kind: "rejection",
          kind_hint: "rejection",
          source_channel: "nl",
          channel_label: "NL",
          engine_version: "0.56.0",
          template: { id: "bracket", version: "sha256:abc" },
          changed: {},
          parameters: { length: "120 mm", wall_thickness: "2.0 mm" },
          quality: { mass_g: 58.9 },
          mass_before_g: 58.9,
          mass_after_g: 58.9,
          mass_delta_g: 0,
          reverts_sequence: null,
          milestone_label: null,
        },
      ],
    };

    const refusal = row(historyFromServer(withRefusal), 4);

    expect(refusal.isRejection).toBe(true);
    expect(refusal.isMilestone).toBe(false);
    expect(refusal.changed).toEqual({});
    expect(refusal.isLatest).toBe(true);
  });

  it("keeps a refusal's own words and reason, so the line can be read", () => {
    const withRefusal: ServerHistory = {
      ...server,
      latest_revision: 5,
      entries: [
        ...server.entries,
        {
          sequence: 5,
          recorded_at: "2026-12-06T04:12:00Z",
          kind: "rejection",
          kind_hint: "rejection",
          source_channel: "nl",
          channel_label: "NL",
          engine_version: "0.56.0",
          template: { id: "bracket", version: "sha256:abc" },
          changed: {},
          parameters: { length: "120 mm", wall_thickness: "2.0 mm" },
          quality: {},
          reverts_sequence: null,
          milestone_label: null,
          nl_request: { sentence: "这里要加个卡扣" },
          rejection: {
            reason_code: "unmappable",
            message: "这句话没能对应到当前模板的可改参数,本次没有应用任何改动。",
          },
        },
      ],
    };

    const refusal = row(historyFromServer(withRefusal), 4);

    expect(refusal.sentence).toBe("这里要加个卡扣");
    expect(refusal.rejectionReason).toContain("没能对应");
    // A confirmed change carries its sentence too — the same field, not a
    // second one that could disagree.
    expect(row(historyFromServer(server), 1).sentence).toBeNull();
  });
});

describe("choosing a position to replay to", () => {
  it("starts on the latest position, so opening the panel shows the current design", () => {
    const panel = historyFromServer(server);

    expect(panel.selected).toBe(4);
    expect(latestPosition(panel)).toBe(4);
    expect(selectedEntry(panel)?.isLatest).toBe(true);
  });

  it("replays to the chosen row, and the chosen row knows it is not the latest", () => {
    const panel = withSelection(historyFromServer(server), 1);

    expect(replayTarget(panel)).toBe(1);
    expect(entryAt(panel, 1)?.isLatest).toBe(false);
  });

  it("can go back to the latest state after replaying into the past", () => {
    const panel = withSelection(historyFromServer(server), 1);

    expect(replayTarget(panel)).toBe(1);
    const latest = latestPosition(panel);
    expect(latest).toBe(4);
    expect(entryAt(withSelection(panel, latest ?? 0), 4)?.isLatest).toBe(true);
  });

  it("ignores a selection that is not a position in the log", () => {
    const panel = withSelection(historyFromServer(server), 99);

    expect(replayTarget(panel)).toBe(4);
  });
});

describe("undo and redo availability", () => {
  it("reports what the server says is possible rather than guessing", () => {
    const panel = historyFromServer(server);

    expect(canUndo(panel)).toBe(true);
    expect(canRedo(panel)).toBe(false);
  });

  it("is empty before a record exists, and offers nothing", () => {
    const panel = emptyHistory();

    expect(panel.rows).toEqual([]);
    expect(panel.selected).toBeNull();
    expect(canUndo(panel)).toBe(false);
    expect(canRedo(panel)).toBe(false);
    expect(replayTarget(panel)).toBeNull();
  });
});

describe("adopting a fresh read of the log", () => {
  it("shows the lines the server just returned", () => {
    const panel = refreshed(emptyHistory(), server);

    expect(panel.rows.map((row) => row.position)).toEqual([1, 2, 3, 4]);
  });

  it("keeps what is on screen when a refresh returns fewer lines", () => {
    // The record is append-only (ADR-0023): a shorter answer is a stale read,
    // not a rollback.  Adopting it would make an undo or a milestone vanish
    // from the panel while the file still contains it.
    const shown = refreshed(emptyHistory(), server);
    const stale = { ...server, entries: server.entries.slice(0, 2), latest_revision: 2 };

    const after = refreshed(shown, stale);

    expect(after.rows.map((row) => row.position)).toEqual([1, 2, 3, 4]);
    expect(after).toBe(shown);
  });
});
