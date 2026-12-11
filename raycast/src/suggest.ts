// Rules the engine proposes after repeated "Not a Task". No Raycast imports.

import type { Item, Suggestion } from "./types";

/** "Always FYI: Notifier?" / "Mute thread: Deploy?" – the question a suggestion row asks. */
export const suggestionTitle = (s: Pick<Suggestion, "rule" | "label">) =>
  `${s.rule === "fyi" ? "Always FYI" : "Mute thread"}: ${s.label}?`;

/** Why it is suggested. */
export const suggestionNote = (s: Pick<Suggestion, "count">) =>
  `You said Not a Task ${s.count === 2 ? "twice" : `${s.count} times`}`;

/** What a rule is made from and described with – an item, or a suggestion standing in for its item. */
export type RuleTarget = Pick<Item, "id" | "thread" | "sender" | "address">;

export const ruleTarget = (s: Suggestion): RuleTarget => ({
  id: s.item,
  thread: s.label,
  sender: s.label,
  address: s.address,
});
