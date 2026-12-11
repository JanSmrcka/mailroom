// What a notification asks the list command to show (its launch context). No Raycast imports.

import type { Launch, State } from "./types";

/** Row ids of the lists, so a launch can select one: an item by its id, a waiting row with "w". */
export const itemRowId = (id: number) => String(id);
export const waitingRowId = (id: number) => `w${id}`;

/** The row a launch asks to select ("34", "w12"); anything else is no target. */
export function selectTarget(launch: Launch | null | undefined): string | undefined {
  const id = launch?.select as unknown;
  const text = typeof id === "number" ? String(id) : typeof id === "string" ? id.trim() : "";
  return /^w?\d+$/.test(text) ? text : undefined;
}

/** The meeting a launch asks to prepare for: a key of the engine ("481:1000"); anything else is no target. */
export function meetingTarget(launch: Launch | null | undefined): string | undefined {
  const key = launch?.meeting as unknown;
  return typeof key === "string" && /^\d+:\d+$/.test(key.trim()) ? key.trim() : undefined;
}

type Rows = Pick<State, "actions" | "promises" | "invites" | "waiting" | "upcoming" | "important" | "snoozed" | "done">;

/** Is the row among those the list by type shows? */
export function hasRow(state: Partial<Rows> | undefined, id: string): boolean {
  if (!state) return false;
  if (id.startsWith("w")) return !!state.waiting?.some((w) => waitingRowId(w.id) === id);
  const { actions, promises, invites, upcoming, important, snoozed, done } = state;
  return [actions, promises, invites, upcoming, important, snoozed, done].some((list) =>
    list?.some((i) => itemRowId(i.id) === id),
  );
}

export type Grouping = "type" | "conversation";

/** For this long after the list appears its dropdown may report the value it was given; that is no choice. */
export const DROPDOWN_SETTLES_MS = 1000;

/**
 * What a change reported by the Group By dropdown stores as the user's choice (null = nothing).
 * The value already `shown` coming back is no choice – unless a launch `forced` By Type over the
 * stored grouping: picking "By Type" then says "keep it so", and it is stored. `age` = ms since
 * the list appeared (see DROPDOWN_SETTLES_MS).
 */
export function groupingChoice(value: string, shown: Grouping, forced: boolean, age: number): Grouping | null {
  if (value !== "type" && value !== "conversation") return null;
  if (value !== shown) return value;
  return forced && age > DROPDOWN_SETTLES_MS ? value : null;
}
