import { Alert, Toast, confirmAlert, showToast } from "@raycast/api";
import {
  Item,
  RuleTarget,
  Suggestion,
  Waiting,
  addRule,
  addToCalendar,
  declineSuggestion,
  dueChange,
  setDue,
  setStatus,
  snoozeItem,
  snoozedUntil,
  toTask,
  undoOf,
} from "./lib";
import { Run, Undo } from "./mail";
import { COMMAND } from "./plan";

// What can be done with a task, a promise or a waiting row. A change of status can be undone from
// the toast: the engine takes back exactly that change (`undoOf`).

/** Sends a change of status; `undone` is what the toast says after its Undo, where it has one. */
const change = (run: Run, title: string, id: number, command: Parameters<typeof setStatus>[1], undone?: string) => {
  const back = undoOf(command);
  const undo: Undo | undefined = back && undone ? { title: undone, job: () => setStatus(id, back) } : undefined;
  return run(title, () => setStatus(id, command), undo);
};

export const markDone = (run: Run, item: Item) =>
  change(run, item.kind === "invite" ? "Marked responded" : "Done", item.id, COMMAND.close, "Open again");

/** Closes the item and the other open ones of its thread; Undo opens them all again. */
export const markAllDone = (run: Run, items: Item[]) => {
  const each = (command: Parameters<typeof setStatus>[1]) => async () => {
    for (const i of items) await setStatus(i.id, command);
  };
  return run(`${items.length} done`, each(COMMAND.close), { title: "Open again", job: each("undo") });
};

export const dismiss = (run: Run, item: Item) => change(run, "Dismissed", item.id, COMMAND.dismiss, "Open again");

/** Opens a closed task, invitation or promise again. */
export const reopen = (run: Run, item: Item) => change(run, "Reopened", item.id, COMMAND.reopen, "Closed again");

/**
 * For a task the reader replied to, or one open for a long time: it is not done, keep it among the
 * open ones (the replied mark goes for good, "still relevant?" is not asked again for a while).
 * Nothing else changes; the engine has no way back.
 */
export const stillOpen = (run: Run, item: Item) => change(run, "Kept open", item.id, COMMAND.keep);

/**
 * Puts an open action aside until `when` (a day, a minute, or "thread"). Undo wakes it – or, for a
 * task that was already snoozed, puts back the snooze it had.
 */
export const snooze = (run: Run, item: Item, when: string) => {
  const before = item.snoozed_until;
  const undo: Undo = before
    ? { title: `Snoozed ${snoozedUntil(before)} again`, job: () => snoozeItem(item.id, before) }
    : { title: "Back among your tasks", job: () => setStatus(item.id, COMMAND.wake) };
  return run(`Snoozed ${snoozedUntil(when)}`, () => snoozeItem(item.id, when), undo);
};

/** Wakes a snoozed task now; Undo snoozes it as it was. */
export const wake = (run: Run, item: Item) => {
  const before = item.snoozed_until;
  return run(
    "Back among your tasks",
    () => setStatus(item.id, COMMAND.wake),
    before ? { title: `Snoozed ${snoozedUntil(before)}`, job: () => snoozeItem(item.id, before) } : undefined,
  );
};

/**
 * Due date by hand: "YYYY-MM-DD", or "none" to remove it. The toast says when a time of day went
 * with the old date; Undo puts back what it can – a plain day or none (`dueChange`).
 */
export const setDueDate = (run: Run, item: Item, date: string) => {
  const { title, undo } = dueChange(item.due, date);
  const back: Undo | undefined = undo ? { title: undo.title, job: () => setDue(item.id, undo.value) } : undefined;
  return run(title, () => setDue(item.id, date), back);
};

/** An important or FYI note becomes an open task; the engine has no way back. */
export const makeTask = (run: Run, item: Item) => run("Now among your tasks", () => toTask(item.id));

export const stopWaiting = (run: Run, waiting: Waiting) =>
  change(run, "No longer waiting", waiting.id, COMMAND.stopWaiting, "Waiting again");

type RuleName = "mute" | "fyi" | "high";
const REMOVE = "The rule can be removed in Mailroom Status.";
const TO_FYI = "Its stored important notes become FYI and its dates are removed; tasks stay.";
type RuleText = { done: string; ask: (item: RuleTarget) => string; effect: (item: RuleTarget) => string };
const RULES: Record<RuleName, RuleText> = {
  mute: {
    done: "Thread muted",
    ask: () => "Mute this thread?",
    effect: (item) => `“${item.thread}” goes to FYI without notifications. ${TO_FYI}`,
  },
  fyi: {
    done: "Sender is now always FYI",
    ask: (item) => `Always FYI: ${item.sender}?`,
    effect: (item) => `Mail from ${item.address} goes to FYI from now on. ${TO_FYI}`,
  },
  high: {
    done: "Sender is now always important",
    ask: (item) => `Always important: ${item.sender}?`,
    effect: (item) =>
      `Mail from ${item.address} is important from now on. Its stored notes and open tasks become high priority.`,
  },
};

/** Rules rewrite stored items, so they ask first. `item` is an item, or a suggestion standing in for one. */
export const confirmRule = (name: RuleName, item: RuleTarget) =>
  confirmAlert({
    title: RULES[name].ask(item),
    message: `${RULES[name].effect(item)} ${REMOVE}`,
    primaryAction: { title: name === "mute" ? "Mute Thread" : "Add Rule", style: Alert.ActionStyle.Default },
  });

export const applyRule = (run: Run, name: RuleName, item: RuleTarget) =>
  run(RULES[name].done, () => addRule(name, item.id));

/** "Don't Suggest Again"; the engine has no way back. */
export const declineRule = (run: Run, suggestion: Suggestion) =>
  run("It will not be suggested again", () => declineSuggestion(suggestion.key));

export async function calendar(item: Item): Promise<void> {
  try {
    await addToCalendar(item);
  } catch (e) {
    await showToast({ style: Toast.Style.Failure, title: "Could not add to Calendar", message: (e as Error).message });
  }
}
