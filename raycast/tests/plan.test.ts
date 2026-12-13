// What each kind of row offers: which entries, in which order, what ↵ is and which keys they have.
import assert from "node:assert/strict";
import { test } from "node:test";
import { KEYS } from "../src/keys.ts";
import {
  COMMAND, COPY_TITLE, MODEL_ACTS, attendeeSteps, itemSteps, meetingSteps, panelOrder, personStep, ruleSteps, suggestionSteps,
  threadSteps, waitingSteps,
} from "../src/plan.ts";
import type { Step } from "../src/plan.ts";
import { undoOf } from "../src/pure.ts";
import type { Suggestion } from "../src/pure.ts";
import { NOW, at, item, meeting, promise, waiting } from "./fixtures.ts";

const MODS = { cmd: "⌘", shift: "⇧", opt: "⌥", ctrl: "⌃", alt: "⌥", windows: "⌘" };
/** "⇧⌘S" – a key as the action panel shows it. */
const shown = (name: keyof typeof KEYS) => {
  const { modifiers, key } = KEYS[name];
  return ["ctrl", "opt", "shift", "cmd"].filter((m) => modifiers.includes(m as never)).map((m) => MODS[m as never]).join("") + key.toUpperCase();
};
/** A row as a list: "close", "mail ⌘O" … – the first is ↵. */
const row = (steps: Step[]) => steps.map((s) => (s.key ? `${s.act} ${shown(s.key)}` : s.act));
const titles = (steps: Step[]) => steps.map((s) => s.title);

const MAILED = ["mail ⌘O", "draft ⌘E", "thread ⌘U"];
const suggestion = (over: Partial<Suggestion> = {}): Suggestion =>
  ({ key: "sender:bot@x", rule: "fyi", item: 34, count: 3, label: "Notifier", address: "bot@x", ...over });
const loose = { link: null, sender: null, address: null, conversation: null, subject: null };

test("task rows: ↵ closes, wakes or reopens; then the mail, the date, the schedule, ⌘D and the person", () => {
  assert.deepEqual(row(itemSteps(item({}))), ["close", ...MAILED, "snooze ⇧⌘S", "due ⇧⌘D", "dismiss ⌘D", "person ⌘I"]);
  assert.deepEqual(titles(itemSteps(item({}))), ["Mark Done", "Open in Mail", "Draft Reply", "Catch Me Up on This Thread",
    "Snooze…", "Set Due Date…", "Not a Task", "Show Everything with Alice"]);
  assert.deepEqual(row(itemSteps(item({ due: "2026-12-10", replied_at: at(-5) }))),
    ["close", ...MAILED, "calendar ⇧⌘C", "keep ⌘S", "snooze ⇧⌘S", "due ⇧⌘D", "dismiss ⌘D", "person ⌘I"]);
  assert.deepEqual(row(itemSteps(item({ stale: true }))),
    ["close", ...MAILED, "keep ⌘S", "snooze ⇧⌘S", "due ⇧⌘D", "dismiss ⌘D", "person ⌘I"]);
  // snoozed: it wakes and can be moved, not closed
  assert.deepEqual(row(itemSteps(item({ snoozed_until: "thread" }))), ["wake", ...MAILED, "snooze ⇧⌘S", "due ⇧⌘D", "person ⌘I"]);
  assert.deepEqual(row(itemSteps(item({ status: "done" }))), ["reopen", ...MAILED, "person ⌘I"]);
  assert.deepEqual(row(itemSteps(item({ status: "dismissed" }))), ["reopen", ...MAILED, "person ⌘I"]);
  // without a mail nothing is drafted or summed up
  assert.deepEqual(row(itemSteps(item({ ...loose }))), ["close", "snooze ⇧⌘S", "due ⇧⌘D", "dismiss ⌘D"]);
});

test("invitation and promise rows: closed like a task, never scheduled; a promise leads to no person", () => {
  const invite = itemSteps(item({ kind: "invite", due: "2026-12-12 10:00" }));
  assert.deepEqual(row(invite), ["close", ...MAILED, "calendar ⇧⌘C", "dismiss ⌘D", "person ⌘I"]);
  assert.deepEqual([titles(invite)[0], titles(invite)[5]], ["Mark Responded", "Ignore Invitation"]);
  assert.deepEqual(row(itemSteps(promise())), ["close", ...MAILED, "dismiss ⌘D"]);
  assert.equal(titles(itemSteps(promise())).at(-1), "Not a Promise");
  assert.deepEqual(row(itemSteps(promise({ status: "done" }))), ["reopen", ...MAILED]);
});

test("note and date rows: ↵ opens the mail; ⌘T only while the mail has no task", () => {
  assert.deepEqual(row(itemSteps(item({ kind: "important" }))), [...MAILED, "task ⌘T", "person ⌘I"]);
  assert.deepEqual(row(itemSteps(item({ kind: "fyi", tasked: false }))), [...MAILED, "task ⌘T", "person ⌘I"]);
  assert.deepEqual(row(itemSteps(item({ kind: "fyi", tasked: true }))), [...MAILED, "person ⌘I"]);
  assert.deepEqual(row(itemSteps(item({ kind: "important", tasked: true }))), [...MAILED, "person ⌘I"]);
  assert.deepEqual(row(itemSteps(item({ kind: "date", due: "2026-12-10" }))), [...MAILED, "calendar ⇧⌘C", "person ⌘I"]);
  assert.deepEqual(row(itemSteps(item({ kind: "date", due: "2026-12-10", ...loose }))), ["calendar ⇧⌘C"]);
  // a note without a mail: the person when there is one, else nothing but its title
  assert.deepEqual(row(itemSteps(item({ kind: "fyi", link: null }))), ["person ⌘I"]);
  assert.deepEqual(itemSteps(item({ kind: "fyi", ...loose })), [COPY_TITLE]);
  assert.deepEqual(itemSteps(item({ kind: "important", tasked: true, ...loose })), [COPY_TITLE]);
});

test("a person's own view does not offer that person again", () => {
  assert.equal(row(itemSteps(item({}), "ALICE@x")).includes("person ⌘I"), false);
  assert.equal(row(itemSteps(item({}), "bob@x")).includes("person ⌘I"), true);
  assert.deepEqual(itemSteps(item({ kind: "fyi", link: null }), "alice@x"), [COPY_TITLE]);
  assert.equal(row(waitingSteps(waiting({ link: "message://1" }), 3)).includes("person ⌘I"), false);
  assert.equal(row(waitingSteps(waiting({ link: "message://1" }), 4)).includes("person ⌘I"), true);
});

test("waiting rows: with a mail ↵ opens it; without one nothing is drafted and ↵ only copies", () => {
  const mailed = waitingSteps(waiting({ link: "message://1" }));
  assert.deepEqual(row(mailed), [...MAILED, "dismiss ⌘D", "person ⌘I"]);
  assert.deepEqual(titles(mailed), ["Open in Mail", "Draft Follow-up", "Catch Me Up on This Thread", "Stop Waiting",
    "Show Everything with Bob"]);
  assert.deepEqual(row(waitingSteps(waiting({ link: null }))), ["copy", "dismiss ⌘D", "person ⌘I"]);
  assert.deepEqual(row(waitingSteps(waiting({ link: null, person_id: null }))), ["copy", "dismiss ⌘D"]);
  assert.deepEqual(row(waitingSteps(waiting({ link: null }), 3)), ["copy", "dismiss ⌘D"]);
});

test("suggestion, thread, attendee and meeting rows", () => {
  assert.deepEqual(row(suggestionSteps(suggestion())), ["accept", "decline ⌘D", "person ⌘I"]);
  assert.deepEqual(titles(suggestionSteps(suggestion())), ["Always FYI: Notifier", "Don't Suggest Again", "Show Everything with Notifier"]);
  const mute = suggestionSteps(suggestion({ rule: "mute", label: "Deploy", address: null }));
  assert.deepEqual([row(mute), titles(mute)], [["accept", "decline ⌘D"], ["Mute This Thread", "Don't Suggest Again"]]);

  assert.deepEqual(row(threadSteps({ link: "message://1", item: 5 })), ["mail ⌘O", "thread ⌘U"]);
  assert.deepEqual(row(threadSteps({ link: "message://1", item: null })), ["mail ⌘O"]);
  assert.deepEqual(row(threadSteps({ link: null, item: 5 })), ["copy", "thread ⌘U"]); // ↵ never asks the model
  assert.deepEqual(threadSteps({ link: null, item: null }), [COPY_TITLE]);

  assert.deepEqual(attendeeSteps({ name: "Eva", email: "eva@x", person: 4 }, "Eva"),
    [{ act: "person", title: "Show Everything with Eva", key: "person", hint: "eva@x" }]);
  assert.deepEqual(attendeeSteps({ name: "Eva", email: "eva@x", person: null }, "Eva"), [COPY_TITLE]);

  assert.deepEqual(meetingSteps(meeting({ start: at(30) }), NOW),
    [{ act: "prepare", title: "Prepare for the Meeting", hint: "Alice, Bob" }]);
  // a meeting that began has no preparation (the engine refuses it)
  assert.deepEqual(meetingSteps(meeting({ start: at(0) }), NOW), [COPY_TITLE]);
  assert.deepEqual(meetingSteps(meeting({ start: at(-30) }), NOW), [COPY_TITLE]);
});

const ROWS: Step[][] = [
  ...[
    {}, { replied_at: at(-5) }, { stale: true }, { due: "2026-12-10" }, { snoozed_until: "thread" }, { status: "done" as const },
    { kind: "invite" as const }, { kind: "important" as const }, { kind: "fyi" as const }, { kind: "fyi" as const, tasked: true },
    { kind: "date" as const, due: "2026-12-10" },
  ].flatMap((over) => [itemSteps(item(over)), itemSteps(item({ ...over, link: null })), itemSteps(item({ ...over, ...loose }))]),
  itemSteps(promise()), itemSteps(promise({ status: "done" })), itemSteps(promise({ link: null })),
  itemSteps(item({}), undefined, 2), itemSteps(promise(), undefined, 1),
  waitingSteps(waiting({ link: "message://1" })), waitingSteps(waiting()), waitingSteps(waiting({ person_id: null })),
  suggestionSteps(suggestion()), suggestionSteps(suggestion({ rule: "mute", address: null })),
  threadSteps({ link: "message://1", item: 5 }), threadSteps({ link: null, item: 5 }), threadSteps({ link: null, item: null }),
  attendeeSteps({ name: "Eva", email: "eva@x", person: 4 }, "Eva"), attendeeSteps({ name: "", email: "eva@x", person: null }, "eva@x"),
  meetingSteps(meeting(), NOW), meetingSteps(meeting({ start: at(-1) }), NOW),
  [personStep("Alice", "alice@x")],
];

test("every row: there is a ↵, it is safe, and a key means the same everywhere", () => {
  const means: Record<string, Set<string>> = {};
  for (const steps of ROWS) {
    const what = row(steps).join(", ");
    assert.ok(steps.length > 0, "a row without entries");
    // ↵ never asks the model and never only declines
    assert.equal([...MODEL_ACTS, "dismiss", "decline"].includes(steps[0].act), false, what);
    const keys = steps.flatMap((s) => (s.key ? [s.key] : []));
    assert.equal(new Set(keys).size, keys.length, `a key twice: ${what}`);
    assert.equal(new Set(titles(steps)).size, steps.length, `a title twice: ${what}`);
    for (const s of steps) if (s.key) (means[s.key] ??= new Set()).add(s.act);
  }
  assert.deepEqual(Object.fromEntries(Object.entries(means).map(([key, acts]) => [key, [...acts].sort().join(" / ")])), {
    mail: "mail", draft: "draft", thread: "thread", calendar: "calendar", keep: "keep", snooze: "snooze", due: "due",
    task: "task", dismiss: "decline / dismiss", person: "person", all: "closeAll",
  });
  assert.deepEqual(Object.keys(means).sort(), Object.keys(KEYS).sort()); // no key of the table is unused
});

test("a row's panel: ↵ = the first entry, the rest after Show Actions…; without entries ↵ copies the title", () => {
  assert.deepEqual(panelOrder(["close", "mail", "dismiss"], "copy"), { first: "close", rest: ["mail", "dismiss"] });
  assert.deepEqual(panelOrder(["person"], "copy"), { first: "person", rest: [] });
  // never empty: with no first entry the shared actions (Open Note, Check Mail Now) would become ↵ and ⌘↵
  assert.deepEqual(panelOrder([], "copy"), { first: "copy", rest: [] });
  assert.deepEqual(COPY_TITLE, { act: "copy", title: "Copy Title" });
});

test("what a change of status sends to the engine, and what its Undo sends", () => {
  const sent = Object.fromEntries(Object.entries(COMMAND).map(([act, command]) => [act, `${command} → ${undoOf(command)}`]));
  assert.deepEqual(sent, {
    close: "done → undo", // Mark Done, Mark Responded
    dismiss: "dismiss → undo", // Not a Task, Ignore Invitation, Not a Promise
    reopen: "reopen → undo", // Reopen on a closed row
    keep: "keep → null", // Still Open: not a reopen, and nothing to take back
    wake: "wake → null", // its Undo snoozes again (tasks.ts)
    stopWaiting: "unwait → rewait",
  });
  // an Undo is the engine's own way back, never a reopen; and it cannot be undone itself
  assert.equal(Object.values(COMMAND).some((c) => undoOf(c) === ("reopen" as string)), false);
  assert.deepEqual(["undo", "rewait", "snooze", "due", "task", ""].map(undoOf), [null, null, null, null, null, null]);
});

test("a thread with more open tasks: Mark All in Thread Done right after Mark Done, never ↵", () => {
  assert.deepEqual(row(itemSteps(item({}), undefined, 2)).slice(0, 3), ["close", "closeAll ⇧⌘ENTER", "mail ⌘O"]);
  assert.equal(titles(itemSteps(item({}), undefined, 2))[1], "Mark All 3 in Thread Done");
  assert.ok(!row(itemSteps(item({ status: "done" }), undefined, 2)).some((s) => s.startsWith("closeAll")));
  assert.ok(!row(itemSteps(item({ snoozed_until: "thread" }), undefined, 2)).some((s) => s.startsWith("closeAll")));
});

test("rules from an item: mute needs a thread, FYI and important a sender – not the reader's own mail", () => {
  assert.deepEqual(ruleSteps(item({})), [
    { act: "mute", title: "Mute This Thread", hint: "its mail goes to FYI, no notifications" },
    { act: "fyi", title: "Always FYI: Alice", hint: "alice@x" },
    { act: "high", title: "Always Important: Alice", hint: "alice@x" },
  ]);
  assert.deepEqual(row(ruleSteps(item({ conversation: null }))), ["fyi", "high"]);
  assert.deepEqual(row(ruleSteps(promise())), ["mute"]);
  assert.deepEqual(ruleSteps(item({ ...loose })), []);
});
