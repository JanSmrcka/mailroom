// The shortcuts of the rows. Only a type comes from Raycast, so the table can be tested.

import type { Keyboard } from "@raycast/api";

export type Shortcut = { modifiers: Keyboard.KeyModifier[]; key: Keyboard.KeyEquivalent };

// One set of actions and shortcuts for every row, so the same key does the same thing everywhere:
//   ↵   closes a task or a promise (Mark Done / Mark Responded / Reopen), wakes a snoozed one (Wake
//       Now), accepts a suggested rule (it asks first); where there is nothing to close, opens the
//       mail – or the person, the meeting. Never a model action (draft, summary) and never one that
//       only declines; a row with nothing safe to do copies its title (Copy Title)
//   ⌘↵  Show Actions… – everything as a list, with the rules
//   ⌘O  Open in Mail          – every row that comes from a mail
//   ⌘E  Draft Reply / Follow-up – every row that comes from a mail
//   ⌘U  Catch Me Up on This Thread – every row that comes from a mail
//   ⇧⌘C Add to Calendar       – every row that carries a date
//   ⌘D  Not a Task / Not a Promise / Ignore Invitation / Stop Waiting / Don't Suggest Again – every
//       row that can be closed or declined
//   ⌘S  Still Open            – a task you replied to, or one open for long ("still relevant?")
//   ⇧⌘S Snooze…               – every open action (also a snoozed one, to move it)
//   ⇧⌘D Set Due Date…         – every open action
//   ⌘T  Make It a Task        – an important or FYI note from a mail that has no task yet
//   ⌘I  Show Everything with … – every row that leads to a person
//   ⇧⌘↵ Mark All in Thread Done – an open task or promise whose thread has more of them
// Raycast keeps some keys for itself and drops them from an extension without a word
// (Keyboard.Shortcut.Reserved: ⌘P, ⌘, ⌘K, ⌘W, ⌘A, ⌘Q, ⇧⌘/ …) – tests/keys.test.ts checks the table.
export type KeyName =
  | "mail"
  | "draft"
  | "thread"
  | "calendar"
  | "dismiss"
  | "keep"
  | "snooze"
  | "due"
  | "task"
  | "person"
  | "all";
export const KEYS: Record<KeyName, Shortcut> = {
  mail: { modifiers: ["cmd"], key: "o" },
  draft: { modifiers: ["cmd"], key: "e" },
  thread: { modifiers: ["cmd"], key: "u" },
  calendar: { modifiers: ["cmd", "shift"], key: "c" },
  dismiss: { modifiers: ["cmd"], key: "d" },
  keep: { modifiers: ["cmd"], key: "s" },
  snooze: { modifiers: ["cmd", "shift"], key: "s" },
  due: { modifiers: ["cmd", "shift"], key: "d" },
  task: { modifiers: ["cmd"], key: "t" },
  person: { modifiers: ["cmd"], key: "i" },
  all: { modifiers: ["cmd", "shift"], key: "enter" },
};

/**
 * Keys of what is not about one row: ⌘R Check Mail Now, ⇧⌘, Show Status, ⌘Z Undo (in the toast),
 * ⌘J Show / Hide Details.
 */
export const SHARED_KEYS: Record<"check" | "status" | "undo" | "detail", Shortcut> = {
  detail: { modifiers: ["cmd"], key: "j" },
  check: { modifiers: ["cmd"], key: "r" },
  status: { modifiers: ["cmd", "shift"], key: "," },
  undo: { modifiers: ["cmd"], key: "z" },
};
