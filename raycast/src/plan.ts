// What every row offers and in which order – without how it is done, so it can be tested with
// plain `node --test`. entries.tsx gives each step its icon and its job.

import type { KeyName } from "./keys";
import { abilities, closeTitle, dismissTitle, hasStarted, isReplied, personOf } from "./pure";
import type { Attendee, Item, Meeting, PersonThread, Suggestion, Waiting } from "./types";

/** One thing a row offers: `act` says what, `key` is its shortcut (the same on every row). */
export type Step<A extends string = string> = { act: A; title: string; key?: KeyName; hint?: string };

/** The steps that ask the local model for something; ↵ never starts one. */
export const MODEL_ACTS = ["draft", "thread"];

/** ↵ on a row with nothing safe to do: it only copies the row's title. */
export const COPY_TITLE: Step<"copy"> = { act: "copy", title: "Copy Title" };

/**
 * A row's panel: ↵ = `first`, ⌘↵ = Show Actions… (the list of all, always the second), then `rest`
 * with their keys. A row without entries gets `fallback` (Copy Title), so there is always a first
 * and ↵ / ⌘↵ never fall through to the shared actions (Open Note, Check Mail Now).
 */
export function panelOrder<T>(entries: T[], fallback: T): { first: T; rest: T[] } {
  const [first, ...rest] = entries.length ? entries : [fallback];
  return { first, rest };
}

const orCopy = <A extends string>(steps: Step<A>[]): Step<A | "copy">[] => (steps.length ? steps : [COPY_TITLE]);

const MAIL: Step<"mail"> = { act: "mail", title: "Open in Mail", key: "mail" };
const CATCH_UP: Step<"thread"> = {
  act: "thread",
  title: "Catch Me Up on This Thread",
  key: "thread",
  hint: "summary of the whole conversation",
};

/** Everything the reader has with one person. */
export const personStep = (name: string, hint?: string): Step<"person"> => ({
  act: "person",
  title: `Show Everything with ${name}`,
  key: "person",
  hint,
});

export type ItemAct =
  | "wake"
  | "close"
  | "closeAll"
  | "reopen"
  | "mail"
  | "draft"
  | "thread"
  | "calendar"
  | "keep"
  | "snooze"
  | "due"
  | "task"
  | "dismiss"
  | "person"
  | "copy";

/**
 * What can be done with an item, in the order of the keys (keys.ts); which of it applies says
 * `abilities` (a promise closes like a task, but is not snoozed or given a due date). `self` is the
 * address of the person whose view the row is in: it does not offer that person again. `siblings`
 * = how many other open tasks and promises its thread has (`threadSiblings`).
 */
export function itemSteps(item: Item, self?: string, siblings = 0): Step<ItemAct>[] {
  const can = abilities(item);
  const address = personOf(item);
  const other = !!address && address.toLowerCase() !== self?.toLowerCase();
  const steps: (Step<ItemAct> | false)[] = [
    can.wake && { act: "wake", title: "Wake Now", hint: "back among the open tasks" },
    can.close && { act: "close", title: closeTitle(item) },
    can.close &&
      siblings > 0 && {
        act: "closeAll",
        title: `Mark All ${siblings + 1} in Thread Done`,
        key: "all",
        hint: "this one and the other open ones of its thread",
      },
    can.reopen && { act: "reopen", title: "Reopen" },
    can.mail && MAIL,
    can.mail && {
      act: "draft",
      title: "Draft Reply",
      key: "draft",
      hint: "local model writes it, Mail opens the reply",
    },
    can.mail && CATCH_UP,
    can.calendar && { act: "calendar", title: "Add to Calendar", key: "calendar", hint: item.due ?? undefined },
    can.keep && {
      act: "keep",
      title: "Still Open",
      key: "keep",
      hint: isReplied(item)
        ? "the reply did not settle it – keep it among the open tasks"
        : "still relevant – keep it among the open tasks",
    },
    can.schedule && {
      act: "snooze",
      title: "Snooze…",
      key: "snooze",
      hint: "it comes back by itself and tells you",
    },
    can.schedule && {
      act: "due",
      title: "Set Due Date…",
      key: "due",
      hint: item.due ? `now ${item.due}` : undefined,
    },
    can.task && {
      act: "task",
      title: "Make It a Task",
      key: "task",
      hint: "the model missed it – it joins your open tasks",
    },
    can.dismiss && {
      act: "dismiss",
      title: dismissTitle(item),
      key: "dismiss",
      hint: "hide it and remember the decision",
    },
    other && personStep(item.sender ?? address, address),
  ];
  return orCopy(steps.filter((s) => s !== false));
}

export type RuleAct = "mute" | "fyi" | "high";

/**
 * Rules made from an item (⌘↵ list, "From now on"): they change how its thread or sender is treated
 * from now on. Muting needs a thread; FYI and important need a sender – not the reader's own mail.
 */
export function ruleSteps(item: Pick<Item, "conversation" | "sender" | "address" | "sent">): Step<RuleAct>[] {
  const address = personOf(item);
  const steps: (Step<RuleAct> | false)[] = [
    !!item.conversation && { act: "mute", title: "Mute This Thread", hint: "its mail goes to FYI, no notifications" },
    !!address && { act: "fyi", title: `Always FYI: ${item.sender}`, hint: address },
    !!address && { act: "high", title: `Always Important: ${item.sender}`, hint: address },
  ];
  return steps.filter((s) => s !== false);
}

export type WaitingAct = "mail" | "draft" | "thread" | "dismiss" | "person" | "copy";

/**
 * What can be done with a reply you are waiting for – the same keys as on an item. Without a mail
 * to open there is nothing to draft or to sum up, and ↵ only copies the question: it never stops
 * the waiting. `self` is the people id of the person whose view the row is in.
 */
export function waitingSteps(w: Waiting, self?: number): Step<WaitingAct>[] {
  const mailed: Step<WaitingAct>[] = [
    MAIL,
    { act: "draft", title: "Draft Follow-up", key: "draft", hint: "a polite reminder, Mail opens the reply" },
    CATCH_UP,
  ];
  return [
    ...(w.link ? mailed : [COPY_TITLE]),
    { act: "dismiss", title: "Stop Waiting", key: "dismiss", hint: "can be undone" },
    ...(w.person_id != null && w.person_id !== self ? [personStep(w.recipient)] : []),
  ];
}

export type SuggestionAct = "accept" | "decline" | "person";

/** A suggested rule: ↵ makes it (it asks first, as every rule does), ⌘D declines it for good. */
export function suggestionSteps(s: Suggestion): Step<SuggestionAct>[] {
  return [
    s.rule === "fyi"
      ? { act: "accept", title: `Always FYI: ${s.label}`, hint: s.address ?? undefined }
      : { act: "accept", title: "Mute This Thread", hint: "its mail goes to FYI, no notifications" },
    {
      act: "decline",
      title: "Don't Suggest Again",
      key: "dismiss",
      hint: "nothing changes, and it is not offered any more",
    },
    ...(s.rule === "fyi" && s.address ? [personStep(s.label, s.address)] : []),
  ];
}

export type ThreadAct = "mail" | "thread" | "copy";

/** A thread shared with a person: its newest mail, its summary (↵ only with a mail to open). */
export function threadSteps(t: Pick<PersonThread, "link" | "item">): Step<ThreadAct>[] {
  return [...(t.link ? [MAIL] : [COPY_TITLE]), ...(t.item != null ? [CATCH_UP] : [])];
}

/** Someone who comes to a meeting: everything with them, when the engine knows them. */
export function attendeeSteps(a: Attendee, name: string): Step<"person" | "copy">[] {
  return orCopy(a.person != null ? [personStep(name, a.email)] : []);
}

/** A meeting: its preparation – while it has not started (the engine refuses after that). */
export function meetingSteps(m: Pick<Meeting, "start" | "attendees">, now = Date.now()): Step<"prepare" | "copy">[] {
  return orCopy(
    hasStarted(m, now) ? [] : [{ act: "prepare", title: "Prepare for the Meeting", hint: m.attendees.join(", ") }],
  );
}

/** What an entry that changes a status sends to the engine (its Undo: `undoOf`). */
export const COMMAND = {
  close: "done",
  dismiss: "dismiss",
  reopen: "reopen",
  keep: "keep",
  wake: "wake",
  stopWaiting: "unwait",
} as const;
