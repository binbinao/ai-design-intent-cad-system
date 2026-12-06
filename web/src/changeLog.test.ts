/**
 * The change log as state transitions.
 *
 * The panel and the history are two views of one record, so the one thing this
 * module must get right is not re-spelling a channel differently in each place:
 * `sourceLabel` is the single vocabulary, and 直接编辑 must mean the same string
 * in the panel and in the log.
 */

import { describe, expect, it } from "vitest";

import {
  changeLine,
  changeLines,
  emptyLog,
  received,
  sourceLabel,
  type ChangeLinePayload,
} from "../src/changeLog";

const DIRECT: ChangeLinePayload = {
  sequence: 2,
  recorded_at: "2026-12-06T06:00:00Z",
  source_channel: "direct_edit",
  changed: { wall_thickness: "3 mm" },
  parameters: { length: "120 mm", wall_thickness: "3 mm" },
  quality: { mass_g: 60.1, volume_mm3: 44184.6 },
};

const SPOKEN: ChangeLinePayload = {
  sequence: 3,
  recorded_at: "2026-12-06T06:01:00Z",
  source_channel: "natural_language",
  changed: { wall_thickness: "2 mm" },
  parameters: { length: "120 mm", wall_thickness: "2 mm" },
  quality: { mass_g: 55.4 },
};

describe("change log", () => {
  it("starts empty and fills from the server's list", () => {
    const log = received(emptyLog(), [DIRECT, SPOKEN]);

    expect(changeLines(log).map((line) => line.sequence)).toEqual([2, 3]);
  });

  it("spells each channel the way the panel does", () => {
    const lines = changeLines(received(emptyLog(), [DIRECT, SPOKEN]));

    expect(lines[0]!.source).toBe("直接编辑");
    expect(lines[1]!.source).toBe("自然语言");
    // Same function, same words — the two views cannot drift.
    expect(sourceLabel("direct_edit")).toBe(lines[0]!.source);
  });

  it("shows what each change did and what it weighed", () => {
    const line = changeLine(DIRECT);

    expect(line.changed).toEqual([{ name: "wall_thickness", value: "3 mm" }]);
    expect(line.mass).toBe("60.10 g");
    expect(line.at).toBe("2026-12-06T06:00:00Z");
    expect(line.channel).toBe("direct_edit");
  });

  it("says the mass is unavailable rather than showing a guess", () => {
    const line = changeLine({ ...DIRECT, quality: {} });

    expect(line.mass).toBeNull();
  });

  it("marks the very first line as the template's defaults", () => {
    const line = changeLine({
      ...DIRECT,
      sequence: 1,
      source_channel: "template_selected",
      changed: { length: "120 mm", wall_thickness: "2.5 mm" },
    });

    expect(line.source).toBe("模板默认值");
    expect(line.changed).toHaveLength(2);
  });

  it("keeps the previous lines when a refresh returns fewer, so the log cannot shrink", () => {
    const log = received(received(emptyLog(), [DIRECT, SPOKEN]), [DIRECT]);

    // The record is append-only (ADR-0023); a shorter answer is a stale read,
    // not a rollback.
    expect(changeLines(log).map((line) => line.sequence)).toEqual([2, 3]);
  });
});
