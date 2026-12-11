// What the rows of the new engine features show and offer: promises, stale tasks, replies without
// an answer, suggested rules, rows selected by a notification, the weekly review.
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  DROPDOWN_SETTLES_MS, groupingChoice, hasRow, itemRowId, meetingTarget, selectTarget, waitingRowId,
} from "../src/launch.ts";
import {
  abilities, closeTitle, dismissTitle, hasStarted, isClosable, isPromise, isReplied, isSnoozed, isStale, menuBadge,
  nextMeeting, noAnswer, reviewPath, threads, withStale,
} from "../src/pure.ts";
import type { Item, Suggestion } from "../src/pure.ts";
import { ruleTarget, suggestionNote, suggestionTitle } from "../src/suggest.ts";
import { NOW, at, item, meeting, promise, waiting } from "./fixtures.ts";

/** The names of what `abilities` allows, in its order. */
const can = (i: Item) => Object.entries(abilities(i)).filter(([, yes]) => yes).map(([name]) => name);

test("a task row: what it offers as it is open, replied, snoozed, closed", () => {
  assert.deepEqual(can(item({})), ["close", "mail", "schedule", "dismiss"]);
  assert.deepEqual(can(item({ link: null, due: "2026-12-10" })), ["close", "calendar", "schedule", "dismiss"]);
  assert.deepEqual(can(item({ replied_at: at(-5) })), ["close", "mail", "keep", "schedule", "dismiss"]);
  // a snoozed task wakes; it can still be moved, not closed
  assert.deepEqual(can(item({ snoozed_until: "thread" })), ["wake", "mail", "schedule"]);
  assert.deepEqual(can(item({ status: "done" })), ["reopen", "mail"]);
  assert.deepEqual(can(item({ kind: "invite" })), ["close", "mail", "dismiss"]);
  assert.deepEqual(can(item({ kind: "important" })), ["mail", "task"]);
  // its mail has a task already: the engine would refuse another
  assert.deepEqual(can(item({ kind: "important", tasked: true })), ["mail"]);
  assert.deepEqual(can(item({ kind: "fyi", tasked: true })), ["mail"]);
  assert.deepEqual(can(item({ kind: "fyi", tasked: false })), ["mail", "task"]);
  assert.deepEqual(can(item({ kind: "fyi", link: null })), []);
  assert.deepEqual(can(item({ kind: "date", due: "2026-12-10" })), ["mail", "calendar"]);
});

test("a promise row: closed like a task, with its mail; no snooze, due date, make-task or still-open", () => {
  assert.deepEqual(can(promise()), ["close", "mail", "dismiss"]);
  assert.deepEqual(can(promise({ due: "2026-12-11" })), ["close", "mail", "calendar", "dismiss"]);
  assert.deepEqual(can(promise({ status: "done" })), ["reopen", "mail"]);
  assert.deepEqual(can(promise({ status: "dismissed" })), ["reopen", "mail"]);
  // marks a promise never carries do not give it a task's entries
  assert.deepEqual(can(promise({ replied_at: at(-5), snoozed_until: "thread", stale: true })), ["close", "mail", "dismiss"]);
  assert.equal(isPromise(promise()), true);
  assert.equal(isClosable(promise()), true);
  assert.equal(isReplied(promise({ replied_at: at(-5) })), false);
  assert.equal(isSnoozed(promise({ snoozed_until: "thread" })), false);
  assert.deepEqual(["action", "invite", "promise", "important", "fyi", "date"].map((kind) => isClosable({ kind } as Item)),
    [true, true, true, false, false, false]);
});

test("titles of closing and dismissing by kind", () => {
  assert.deepEqual([item({}), item({ kind: "invite" }), promise()].map(closeTitle), ["Mark Done", "Mark Responded", "Mark Done"]);
  assert.deepEqual([item({}), item({ kind: "invite" }), promise()].map(dismissTitle),
    ["Not a Task", "Ignore Invitation", "Not a Promise"]);
});

test("promises: with their thread by conversation, an open one makes the thread open; never in the badge", () => {
  const grouped = threads([
    item({ id: 1, conversation: 10, thread: "Quiet", kind: "fyi", received: at(0) }),
    promise({ id: 2, conversation: 20, thread: "Offer", received: at(-50) }),
    item({ id: 3, conversation: 20, thread: "Offer", kind: "important", received: at(-60) }),
    item({ id: 4, conversation: 20, thread: "Offer", received: at(-70) }),
    promise({ id: 5, conversation: 30, thread: "Kept", status: "done", received: at(-10) }),
  ]);
  assert.deepEqual(grouped.map((t) => t.title), ["Offer", "Quiet", "Kept"]);
  assert.deepEqual(grouped[0].items.map((i) => i.id), [4, 2, 3]); // task, promise, note
  assert.deepEqual(grouped.map((t) => t.open), [2, 0, 0]);
  // however urgent a promise is, the badge counts tasks and invitations only
  const state = { actions: [], invites: [], waiting: [], promises: [promise({ priority: "high", due: "2026-12-01" })] };
  assert.deepEqual(menuBadge(state, "2026-12-08"), { count: 0, urgent: false, late: 0, heading: "No open actions" });
});

test("stale tasks: an open action the engine marked; Still Open is offered on it", () => {
  assert.equal(isStale(item({ stale: true })), true);
  assert.equal(isStale(item({ stale: false })), false);
  assert.equal(isStale(item({})), false); // lists other than `actions` do not say
  assert.equal(isStale(item({ stale: true, status: "done" })), false);
  assert.equal(isStale(item({ stale: true, kind: "invite" })), false);
  assert.deepEqual(can(item({ stale: true })), ["close", "mail", "keep", "schedule", "dismiss"]);
  assert.equal(abilities(item({ stale: true, snoozed_until: "thread" })).keep, false);
  assert.equal(abilities(item({ stale: true, status: "done" })).keep, false);
});

test("stale marks come from the main state's actions; nothing else of a row changes", () => {
  const actions = [item({ id: 1, stale: true, text: "old text" }), item({ id: 2, stale: false })];
  const rows = [item({ id: 1, text: "new text" }), item({ id: 2 }), item({ id: 3 })];
  const marked = withStale(rows, actions);
  assert.deepEqual(marked.map((i) => !!i.stale), [true, false, false]);
  assert.equal(marked[0].text, "new text");
  assert.equal(marked[1], rows[1]);
  assert.deepEqual(withStale(rows, undefined), rows);
});

test("waiting: they wrote back without an answer", () => {
  assert.equal(noAnswer(waiting({ replied_at: at(-30) })), true);
  assert.equal(noAnswer(waiting({ replied_at: null })), false);
  assert.equal(noAnswer({}), false); // an engine that does not say
});

const suggestion = (over: Partial<Suggestion> = {}): Suggestion =>
  ({ key: "sender:bot@x", rule: "fyi", item: 34, count: 3, label: "Notifier", address: "bot@x", ...over });

test("suggested rules: the question, why, and what the rule is made from", () => {
  const mute = suggestion({ key: "thread:20", rule: "mute", item: 35, count: 2, label: "Deploy", address: null });
  assert.equal(suggestionTitle(suggestion()), "Always FYI: Notifier?");
  assert.equal(suggestionTitle(mute), "Mute thread: Deploy?");
  assert.equal(suggestionNote(suggestion()), "You said Not a Task 3 times");
  assert.equal(suggestionNote(mute), "You said Not a Task twice");
  assert.deepEqual(ruleTarget(suggestion()), { id: 34, thread: "Notifier", sender: "Notifier", address: "bot@x" });
  assert.deepEqual(ruleTarget(mute), { id: 35, thread: "Deploy", sender: "Deploy", address: null });
});

test("launch: the row to select and the meeting to prepare for; anything else is no target", () => {
  assert.equal(selectTarget({ select: "w12" }), "w12");
  assert.equal(selectTarget({ select: "34" }), "34");
  assert.equal(selectTarget({ select: " 34 " }), "34");
  assert.equal(selectTarget({ select: 34 } as never), "34");
  for (const select of ["", "w", "x12", "12w", "w12 or 1=1", "1.5", "-3", null, {}, ["34"]]) {
    assert.equal(selectTarget({ select } as never), undefined, JSON.stringify(select));
  }
  assert.equal(selectTarget(undefined), undefined);
  assert.equal(selectTarget(null), undefined);
  assert.equal(selectTarget({ meeting: "7:1" }), undefined);
  assert.equal(meetingTarget({ meeting: "7:1000" }), "7:1000");
  for (const meeting of ["", "  ", 7, null, {}, "--uninstall", "7:1000 --install", "-x"]) assert.equal(meetingTarget({ meeting } as never), undefined);
  assert.equal(meetingTarget(undefined), undefined);
  assert.equal(meetingTarget({ select: "w12" }), undefined);
});

test("launch: a row is a target only while the list by type shows it", () => {
  const state = {
    actions: [item({ id: 34 })], promises: [promise({ id: 9 })], invites: [], waiting: [waiting({ id: 12 })],
    upcoming: [item({ id: 50, kind: "date" })], important: [], snoozed: [item({ id: 60, snoozed_until: "thread" })],
    done: [item({ id: 70, status: "done" })],
  };
  assert.deepEqual(["34", "9", "w12", "50", "60", "70"].map((id) => hasRow(state, id)), [true, true, true, true, true, true]);
  // an item and a waiting row may share a number: the "w" tells them apart
  assert.deepEqual(["12", "w34", "w9", "99", "w99"].map((id) => hasRow(state, id)), [false, false, false, false, false]);
  assert.equal(hasRow(undefined, "34"), false);
  assert.equal(hasRow({ actions: [item({ id: 34 })] }, "34"), true); // a state cached from an older engine
  assert.equal(hasRow({ actions: [item({ id: 34 })] }, "w12"), false);
  assert.equal(itemRowId(34), "34");
  assert.equal(waitingRowId(12), "w12");
});

test("launch: By Type forced by a notification sticks once the user picks it", () => {
  const later = DROPDOWN_SETTLES_MS + 1;
  // another grouping than the shown one is always a choice
  assert.equal(groupingChoice("conversation", "type", false, 0), "conversation");
  assert.equal(groupingChoice("conversation", "type", true, 0), "conversation");
  assert.equal(groupingChoice("type", "conversation", false, later), "type");
  // the shown one again: nothing to store …
  assert.equal(groupingChoice("type", "type", false, later), null);
  assert.equal(groupingChoice("conversation", "conversation", false, later), null);
  // … unless it is only shown because the launch forced it: then it becomes the stored choice
  assert.equal(groupingChoice("type", "type", true, later), "type");
  // the dropdown reporting its own value as the list appears is no choice: the stored grouping stays
  assert.equal(groupingChoice("type", "type", true, 0), null);
  assert.equal(groupingChoice("type", "type", true, DROPDOWN_SETTLES_MS), null);
  assert.equal(groupingChoice("", "type", true, later), null);
  assert.equal(groupingChoice("other", "type", false, later), null);
});

test("meetings: one that began is not prepared for, and is not the menu bar's next meeting", () => {
  assert.equal(hasStarted({ start: at(1) }, NOW), false);
  assert.equal(hasStarted({ start: at(0) }, NOW), true);
  assert.equal(hasStarted({ start: at(-20) }, NOW), true);
  const started = meeting({ key: "a", start: at(-20) });
  const soon = meeting({ key: "b", start: at(90) });
  const far = meeting({ key: "c", start: at(4 * 60) });
  const idle = meeting({ key: "d", start: at(30), actions: [], waiting: [] });
  assert.equal(nextMeeting([started, idle, soon, far], NOW)?.key, "b");
  assert.equal(nextMeeting([started], NOW), undefined);
  assert.equal(nextMeeting([started, far], NOW), undefined); // more than 3 hours away
  assert.equal(nextMeeting([idle], NOW), undefined); // nothing open with its people
  assert.equal(nextMeeting([meeting({ key: "e", start: at(30), actions: [], waiting: [12] })], NOW)?.key, "e");
  assert.equal(nextMeeting(undefined, NOW), undefined);
});

test("weekly review: where the note was written", () => {
  assert.equal(reviewPath("Hotovo: /Users/me/Notes/2026-W50 Mail review.md\n"), "/Users/me/Notes/2026-W50 Mail review.md");
  assert.equal(reviewPath("warning\nHotovo:   /n/a b.md  \n"), "/n/a b.md");
  assert.equal(reviewPath(""), null);
  assert.equal(reviewPath("Hotovo:\n"), null);
  assert.equal(reviewPath("Not Hotovo: /x"), null);
});
