/**
 * The part-family picker, as state.
 *
 * Ticket #13's user-visible requirement is blunt: both families are offered side
 * by side, and choosing either one lets the user change parameters, see geometry,
 * see DFM violations and see the BOM without learning a second workflow.  Two
 * things follow from that and are decided here rather than in the DOM:
 *
 *  1. each family is presented with *its own* facts — parameter count, minimum
 *     draft angle, order-code shape — so a user can tell them apart before
 *     clicking, and so the numbers on screen are the numbers that family uses;
 *  2. switching families starts from nothing.  A half-typed 140 mm cavity length
 *     must not survive into a bracket, and a bracket's 1.0° floor must not be
 *     quoted beside an enclosure's violations.
 *
 * No DOM, no fetch: `main.ts` renders these decisions.
 */

import type { Template } from "./parameterPanel";

/** A family as the picker shows it. */
export type FamilyChoice = {
  id: string;
  name: string;
  /** How many parameters the family declares, so the two are comparable at a glance. */
  parameterCount: number;
  /** This family's own minimum draft angle, in degrees. */
  minDraftDeg: number;
  /** The ordering-code shape, verbatim, when the family publishes one. */
  orderCodePattern: string;
  /** True for the family currently open. */
  active: boolean;
  /** One line a semi-professional can decide with. */
  summary: string;
};

/**
 * Every family the server offers, in the server's order.
 *
 * The order is not sorted here: a template directory listing is a deliberate,
 * stable ordering on the server, and re-sorting it in the browser would mean two
 * places to change when a family is added.
 */
export function familyChoices(
  templates: Template[],
  activeId: string | null,
): FamilyChoice[] {
  return templates.map((template) => ({
    id: template.id,
    name: template.name,
    parameterCount: template.parameters.length,
    minDraftDeg: template.min_draft_deg ?? 0,
    orderCodePattern: template.order_code_pattern ?? "",
    active: template.id === activeId,
    summary: summarise(template),
  }));
}

/**
 * The sentence under a family's name.
 *
 * Deliberately quotes the draft floor: it is the one number that differs between
 * the two families and that changes a verdict, so it is the fastest way to see
 * that these are not interchangeable parts.
 */
function summarise(template: Template): string {
  const count = template.parameters.length;
  const draft = template.min_draft_deg;
  const floor =
    draft === undefined || draft === 0
      ? "未声明最小拔模角"
      : `最小拔模 ${trim(draft)}°`;
  return `${count} 个参数 · ${floor}`;
}

function trim(value: number): string {
  return Number.isInteger(value) ? String(value) : String(Number(value.toPrecision(6)));
}

/**
 * Is this a switch to a different family?
 *
 * `main.ts` uses this to decide whether to reset the panel, the log and the
 * preview.  Clicking the family already open must not wipe the design the user
 * is looking at — that would make the active button feel like a hazard.
 */
export function isSwitch(currentId: string | null, chosenId: string): boolean {
  return currentId !== chosenId;
}

/**
 * The family's draft floor, or null when the family did not declare one.
 *
 * Null rather than a fallback number on purpose: the DFM panel must not invent a
 * threshold for a family that did not state its own, because a made-up number
 * reads exactly like a real one.
 */
export function draftFloor(template: Template | null): number | null {
  if (!template) return null;
  const value = template.min_draft_deg;
  return value === undefined || value === 0 ? null : value;
}
