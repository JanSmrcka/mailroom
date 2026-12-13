import assert from "node:assert/strict";
import { test } from "node:test";
import {
  NO_MESSAGE, ago, days, draftHud, engineError, isReplied, isTask, keywords, menuBadge, oneLine, overdue,
  messageId, personName, personOf, pollUntil, problemsOf, qualityLine, replyScript, ruleText, runFinished, short, splitReplied,
  mdPlain, mdText, threads, until, itemMarkdown, mdQuote, byThread, threadSiblings, digestLine, itemTags,
  checkOutcome, hasOpen, meetingOpen, meetingSummary, withLate, errorText,
} from "../src/pure.ts";
import type { Draft, Item, Waiting } from "../src/pure.ts";
import { NOW, at, item, meeting, promise, waiting } from "./fixtures.ts";

test("relative times", () => {
  assert.equal(ago(null, NOW), "never");
  assert.equal(ago(at(-0.2), NOW), "just now");
  assert.equal(ago(at(-25), NOW), "25 min ago");
  assert.equal(ago(at(-180), NOW), "3 h ago");
  assert.equal(ago(at(-60 * 24 * 3), NOW), "3 d ago");
  assert.equal(until(at(40), NOW), "in 40 min");
  assert.equal(until(at(0.2), NOW), "now");
  // a meeting under way is not "in 0 min"
  assert.equal(until(at(-5), NOW), "started 5 min ago");
  assert.equal(until(at(-59), NOW), "started 59 min ago");
  assert.equal(until(at(-150), NOW), "started 3 h ago");
  assert.equal(until(at(180), NOW), "in 3 h");
  assert.equal(until(at(8 * 60), NOW), "today 17:00");
  assert.equal(until(at(24 * 60), NOW), "9.12. 09:00");
  assert.equal(days(at(-60 * 24 * 2.5), NOW), 2);
});

test("overdue compares dates, with or without a time", () => {
  assert.equal(overdue({ due: "2026-12-07" }, "2026-12-08"), true);
  assert.equal(overdue({ due: "2026-12-08 08:00" }, "2026-12-08"), false);
  assert.equal(overdue({ due: null }, "2026-12-08"), false);
});

test("short and task kinds", () => {
  assert.equal(short("abcdef", 4), "abc…");
  assert.equal(short("abc", 4), "abc");
  assert.deepEqual(["action", "invite", "promise", "important", "fyi", "date"].map((kind) => isTask({ kind } as Item)),
    [true, true, false, false, false, false]);
});

test("threads: open high-priority first, then open, then by recency; tasks first inside", () => {
  const grouped = threads([
    item({ id: 1, conversation: 10, thread: "Quiet", kind: "fyi", received: at(0) }),
    item({ id: 2, conversation: 20, thread: "Open", received: at(-50) }),
    item({ id: 3, conversation: 30, thread: "Urgent", priority: "high", received: at(-90) }),
    item({ id: 4, conversation: 20, thread: "Open", kind: "important", received: at(-10), thread_state: "ignored" }),
    item({ id: 5, conversation: 30, thread: "Urgent", kind: "date", received: at(-80) }),
    item({ id: 6, conversation: 40, thread: "Closed", status: "done", received: at(-1) }),
    item({ id: 7, conversation: 20, thread: "Open", kind: "invite", received: at(-20) }),
    item({ id: 8, conversation: null, thread: "No conversation", kind: "fyi", received: at(-200) }),
  ]);
  assert.deepEqual(grouped.map((t) => t.title), ["Urgent", "Open", "Quiet", "Closed", "No conversation"]);
  assert.deepEqual(grouped[1].items.map((i) => i.id), [2, 7, 4]);
  assert.deepEqual(grouped.map((t) => t.open), [1, 2, 0, 0, 0]);
  assert.equal(grouped[4].key, "No conversation");
});

test("threads: items without a message get one neutral group, not a (no subject) thread", () => {
  const loose = { sender: null, address: null, subject: null, link: null, received: null, conversation: null,
    sent: null, thread: "(no subject)", thread_state: null };
  const grouped = threads([
    item({ id: 1, kind: "date", ...loose }),
    item({ id: 2, kind: "date", ...loose }),
    // a real mail with an empty subject keeps its own conversation
    item({ id: 3, conversation: 50, subject: "", thread: "(no subject)", kind: "fyi" }),
    item({ id: 4, conversation: null, subject: "", thread: "(no subject)", kind: "fyi" }),
  ]);
  const group = grouped.find((t) => t.title === NO_MESSAGE)!;
  assert.deepEqual(group.items.map((i) => i.id), [1, 2]);
  assert.equal(group.state, null);
  assert.deepEqual(grouped.filter((t) => t.title === "(no subject)").map((t) => t.items.map((i) => i.id)), [[3], [4]]);
});

test("replied tasks: still open, but split from what is to do", () => {
  const actions = [
    item({ id: 1 }),
    item({ id: 2, replied_at: at(-30) }),
    item({ id: 3, priority: "high" }),
    item({ id: 4, replied_at: at(-5), priority: "high" }),
  ];
  const { todo, replied } = splitReplied(actions);
  assert.deepEqual(todo.map((i) => i.id), [1, 3]);
  assert.deepEqual(replied.map((i) => i.id), [2, 4]);
  assert.equal(todo.length + replied.length, actions.length); // nothing drops out of sight
  assert.equal(isReplied(item({ replied_at: at(-5), status: "done" })), false);
  assert.equal(isReplied(item({ replied_at: at(-5), kind: "important" })), false);
});

test("menu bar: counts what is to do, red only for it, late waiting, neutral without data", () => {
  const waiting = (late: boolean): Waiting =>
    ({ id: 1, sent_at: at(-5000), recipient: "Bob", subject: "Offer", question: "Price?", link: null, person_id: null, late });
  const state = (actions: Item[], invites: Item[] = [], waits: Waiting[] = []) =>
    menuBadge({ actions, invites, waiting: waits }, "2026-12-08");

  assert.deepEqual(menuBadge(undefined), { count: 0, urgent: false, late: 0, heading: "Mailroom" });
  assert.deepEqual(state([]), { count: 0, urgent: false, late: 0, heading: "No open actions" });
  assert.deepEqual(
    state([item({ id: 1 }), item({ id: 2, replied_at: at(-5) })], [item({ id: 3, kind: "invite" })], [waiting(true), waiting(false)]),
    { count: 2, urgent: false, late: 1, heading: "Action required" });
  // a replied task neither counts nor turns the icon red, however urgent it was
  assert.deepEqual(state([item({ replied_at: at(-5), priority: "high", due: "2026-12-01" })]),
    { count: 0, urgent: false, late: 0, heading: "No open actions" });
  assert.equal(state([item({ priority: "high" })]).urgent, true);
  assert.equal(state([item({ due: "2026-12-07" })]).urgent, true);
  assert.equal(state([item({ due: "2026-12-08" })]).urgent, false);
});

test("problems and engine messages", () => {
  assert.deepEqual(problemsOf(undefined), []);
  assert.deepEqual(problemsOf({ problems: ["Ollama is not running"] }), ["Ollama is not running"]);
  assert.deepEqual(problemsOf({ problems: ["old"] }, new Error("Chybný config")), ["The state cannot be loaded: Chybný config"]);
  assert.equal(oneLine(" Chyba:\n  druhý řádek \n"), "Chyba: druhý řádek");
  assert.equal(engineError("Chyba v configu:\n  schedule musí být číslo\n", "Command failed"), "Chyba v configu:\n  schedule musí být číslo");
  assert.equal(engineError("Traceback (most recent call last):\n  File x\nKeyError: 'a'\n", "x"), "KeyError: 'a'");
  assert.equal(engineError("", "Command failed: python3 \n"), "Command failed: python3");
  assert.equal(engineError(undefined, "spawn ENOENT"), "spawn ENOENT");
});

test("search keywords: whole texts and their words, no blanks or repeats", () => {
  assert.deepEqual(keywords("Jan Novák", "jan.novak@example.com", null, " Offer 2027 ", undefined, ""),
    ["Jan Novák", "jan.novak@example.com", "Offer 2027", "Jan", "Novák", "jan.novak", "example.com", "Offer", "2027"]);
  assert.deepEqual(keywords("Deploy", "Deploy"), ["Deploy"]);
});

test("waiting for the agent: until a run finishes, a new error, or the cap", async () => {
  const before = { last_run: "2026-12-08T09:00:00", last_error: null };
  assert.equal(runFinished(before, before), false);
  assert.equal(runFinished(before, { last_run: "2026-12-08T09:01:00", last_error: null }), true);
  assert.equal(runFinished(before, { ...before, last_error: "Ollama neběží" }), true);
  assert.equal(runFinished({ ...before, last_error: "x" }, { ...before, last_error: null }), false); // run just started
  assert.equal(runFinished({ ...before, last_error: "x" }, { ...before, last_error: "x" }), false);

  const slept: number[] = [];
  const sleep = async (ms: number) => void slept.push(ms);
  let calls = 0;
  const probe = async () => {
    if (++calls === 2) throw new Error("database is locked"); // a busy engine is "not yet"
    return calls;
  };
  assert.equal(await pollUntil(probe, (n) => n >= 4, { every: 5000, cap: 300000, sleep }), 4);
  assert.deepEqual(slept, [5000, 5000, 5000, 5000]);

  slept.length = 0;
  assert.equal(await pollUntil(async () => 0, () => false, { every: 5000, cap: 20000, sleep }), null);
  assert.equal(slept.length, 4);
});

const draft = (over: Partial<Draft>): Draft =>
  ({ text: "", id: 1, sent: false, account: "A", mailbox: "Inbox", link: null, caution: null, ...over });

test("reply script quotes names and replies to all for own mail", () => {
  const script = replyScript(draft({ id: 30175, sent: true, account: 'My "Work"', mailbox: "Sent Items" }));
  assert.match(script, /mailbox "Sent Items" of account "My \\"Work\\"" whose id is 30175/);
  assert.match(script, /opening window yes reply to all yes/);
  assert.doesNotMatch(replyScript(draft({})), /reply to all/);
  assert.throws(() => replyScript(draft({ account: null, mailbox: null })));
  assert.throws(() => replyScript(draft({ id: null })));
});

test("reply script checks the Message-ID, so a renumbered id cannot pick another mail", () => {
  const script = replyScript(draft({ id: 7, link: "message://%3Cabc%22x%40example.com%3E" }));
  assert.match(script, /if mid is not "abc\\"x@example.com" and mid is not "<abc\\"x@example.com>" then error/);
  assert.ok(script.indexOf("mid is not") < script.indexOf("reply (item 1"));
  assert.doesNotMatch(replyScript(draft({ link: null })), /message id of/);
});

test("draft report: where the text ended up, caution first", () => {
  const hud = (stage: "pasted" | "reply" | "mail" | "clipboard", caution: string | null = null, problem: string | null = null) =>
    draftHud({ stage, caution, problem });
  assert.equal(hud("pasted"), "Draft pasted – review before sending");
  assert.match(hud("reply", null, "paste failed"), /^Draft is on the clipboard – paste it into the reply/);
  assert.match(hud("mail", null, "no window"), /^Draft is on the clipboard – Mail could not open the reply, the message is open/);
  assert.equal(hud("clipboard", null, "The message is no longer\nin Inbox"),
    "Draft is on the clipboard – Mail could not open the reply: The message is no longer in Inbox");
  assert.equal(hud("clipboard"), "Draft is on the clipboard – Mail could not open the reply");
  assert.equal(hud("pasted", "The draft contains a link – check it."),
    "Caution: The draft contains a link – check it. · Draft pasted – review before sending");
  assert.match(hud("mail", "Check it."), /^Caution: Check it\. · Draft is on the clipboard/);
});

test("rule descriptions", () => {
  assert.equal(ruleText({ kind: "thread", effect: "fyi" }), "muted thread");
  assert.equal(ruleText({ kind: "sender", effect: "high" }), "sender is always important");
});

test("quality line: only with feedback", () => {
  const q = (real: number, wrong: number, missed: number, precision: number | null) =>
    qualityLine({ days: 30, real, wrong, missed, precision });
  assert.equal(q(6, 3, 2, 0.67), "6 of 9 (67 %) · 2 missed · last 30 days");
  assert.equal(q(3, 0, 0, 1), "3 of 3 (100 %) · last 30 days");
  assert.equal(q(0, 2, 0, 0), "0 of 2 (0 %) · last 30 days");
  assert.equal(q(2, 5, 1, null), "2 of 7 (29 %) · 1 missed · last 30 days"); // counts itself when the engine does not
  assert.equal(q(0, 0, 1, null), "none judged yet · 1 missed · last 30 days");
  assert.equal(q(0, 0, 0, null), null);
  assert.equal(qualityLine(undefined), null);
});

test("people: a name or the address; an item leads to its sender, not to the reader", () => {
  assert.equal(personName({ name: "Alice", address: "alice@x" }), "Alice");
  assert.equal(personName({ name: " ", address: "alice@x" }), "alice@x");
  assert.equal(personName({ name: null, address: "alice@x" }), "alice@x");
  assert.equal(personOf(item({})), "alice@x");
  assert.equal(personOf(item({ sent: 1 })), null);
  assert.equal(personOf(item({ address: null })), null);
});

test("mail text inside Markdown cannot render as an image, a link or HTML", () => {
  for (const hostile of ["![x](https://evil.example/p.png)", "![a\\]b](http\\://evil.example/p)", "[badge]: &#104;ttps://e.example",
    "<img\nsrc=x>", "# heading", "`code` *bold* ~~gone~~ a|b"]) {
    const shown = mdText(hostile);
    assert.doesNotMatch(shown.replace(/\\./g, ""), /[\\`*_[\]<>|~#&!]/, hostile);
    assert.ok(!shown.includes("\n"), hostile);
    assert.doesNotMatch(shown, /https?:|www\./i, hostile);
  }
  assert.equal(mdText("Re: Offer 2027 (final), 8 %."), "Re: Offer 2027 (final), 8 %.");
  assert.equal(mdPlain(mdText("`code` *bold* ~~gone~~ a|b")), "`code` *bold* ~~gone~~ a|b");
  assert.equal(mdText("Invoice https://www.evil.example/login now"), "Invoice evil.example (link in the e-mail) now");
  assert.equal(mdText("see www.evil.com/x ok"), "see evil.com (link in the e-mail) ok");
  assert.equal(mdText("Write to info@www.example.com"), "Write to info@www.example.com");
  assert.equal(mdText("see https://www.WWW.evil.com/x"), "see evil.com (link in the e-mail)");
});

test("detail pane: whole task, the mail's sentence, thread state and excerpt – all inert Markdown", () => {
  const md = itemMarkdown(item({
    text: "Send ![x](https://evil.example/p.png)", quote: "Please send it\n# now", thread_state: "Waiting on <b>you</b>",
    excerpt: "Hi,\n\nsee https://evil.example/a\n> old",
  }));
  assert.ok(!/!\[|\]\(|<b>|https?:/.test(md.replace(/\\[!\[\]<>]/g, "")), md);
  assert.match(md, /^## Send /);
  assert.match(md, /\*\*The mail says\*\*\n\n> Please send it\n> \\# now/);
  assert.match(md, /\*\*From the mail\*\*\n\n> Hi,\n>\n> see evil\.example \(link in the e-mail\)\n> \\> old$/);
  assert.equal(itemMarkdown(item({ text: "Deploy" })), "## Deploy");
  // lines of the mail stay text: no list, rule or setext heading inside the quote
  assert.equal(mdQuote("- a\n+ b\n1. c\n2) d\n---\n==="), "> \\- a\n> \\+ b\n> 1\\. c\n> 2\\) d\n> \\---\n> \\===");
});

test("rows of one thread together, in the order the thread first appears; named once", () => {
  const a = item({ id: 1, conversation: 7 }), b = item({ id: 2, conversation: 8 }), c = item({ id: 3, conversation: 7 });
  const loose1 = item({ id: 4, conversation: null, subject: null, link: null });
  const loose2 = item({ id: 5, conversation: null, subject: null, link: null });
  assert.deepEqual(byThread([a, b, c, loose1, loose2]).map(({ item, first }) => `${item.id}${first ? "*" : ""}`),
    ["1*", "3", "2*", "4*", "5*"]);
});

test("thread siblings: other open tasks and promises of the thread, not snoozed, not itself", () => {
  const me = item({ id: 1, conversation: 7 });
  const state = {
    actions: [me, item({ id: 2, conversation: 7, replied_at: at(-5) }), item({ id: 3, conversation: 7, snoozed_until: "thread" }),
      item({ id: 4, conversation: 8 })],
    promises: [promise({ id: 9, conversation: 7 })],
  };
  assert.deepEqual(threadSiblings(me, state).map((i) => i.id), [2, 9]);
  assert.deepEqual(threadSiblings(item({ id: 1, conversation: null }), state), []);
  assert.deepEqual(threadSiblings(item({ id: 1, conversation: 7, status: "done" }), state), []);
  assert.deepEqual(threadSiblings(item({ id: 1, conversation: 7, kind: "important" }), state), []);
  assert.deepEqual(threadSiblings(me, undefined), []);
});

test("menu digest: what is new today and what waits, zeros left out", () => {
  const today = "2026-12-08";
  const state = {
    actions: [item({ id: 1, created: at(-30) }), item({ id: 2, created: at(-3000) }), item({ id: 3, replied_at: at(-5) })],
    promises: [promise()], invites: [], waiting: [waiting({ late: true }), waiting({ late: false })],
  };
  assert.equal(digestLine(state, today), "1 new today · 2 to do · 1 replied · 1 promise · 1 late reply");
  assert.equal(digestLine({ actions: [], promises: [], invites: [], waiting: [] }, today), "Nothing open");
  assert.equal(digestLine(undefined, today), null);
});

test("item tags: what is known about an item, in order, each with its tone", () => {
  const tags = (over: Partial<Item>) => itemTags(item(over), NOW).map((t) => `${t.value}:${t.tone}`);
  assert.deepEqual(tags({}), []);
  assert.deepEqual(tags({ snoozed_until: "thread", priority: "high" }), ["until the thread moves:snoozed", "high:urgent"]);
  assert.deepEqual(tags({ replied_at: at(-5), stale: true }), ["replied:replied", "still relevant?:stale"]);
  assert.deepEqual(tags({ kind: "promise", due: "2026-12-07" }), ["promised:promised", "2026-12-07:urgent"]);
  assert.deepEqual(tags({ due: "2026-12-08 17:00" }), ["2026-12-08 17:00:dated"]);
  assert.deepEqual(tags({ status: "done", closed_by: "reply" }), ["replied:closed"]);
  assert.deepEqual(tags({ status: "done", closed_by: "user" }), []);
  // a closed task is no longer replied, stale or snoozed
  assert.deepEqual(tags({ status: "done", replied_at: at(-5), stale: true, snoozed_until: "thread" }), []);
  assert.equal(itemTags(item({ replied_at: at(-5) }), NOW)[0].tooltip, "You replied 5 min ago – is it done?");
});

test("waiting rows of another view take `late` from the main state", () => {
  const mine = [waiting({ id: 12 }), waiting({ id: 13 })];
  const state = { waiting: [waiting({ id: 12, late: true })] };
  assert.deepEqual(withLate(mine, state).map((w) => w.late), [true, false]);
  assert.deepEqual(withLate(mine, undefined), mine);
});

test("what is open before a meeting", () => {
  assert.equal(hasOpen(meeting()), true);
  assert.equal(hasOpen(meeting({ actions: [], waiting: [4] })), true);
  assert.equal(hasOpen(meeting({ actions: [] })), false);
  assert.equal(meetingSummary(meeting({ actions: [1, 2], waiting: [4] })), "2 open · waiting on 1");
  assert.equal(meetingSummary(meeting({ actions: [], waiting: [4] })), "waiting on 1");
  assert.equal(meetingSummary(meeting({ actions: [] })), "");
  assert.deepEqual(meetingOpen(meeting({ waiting: [4, 5] })), ["1 open", "waiting on 2"]);
});

test("how a mail check ended", () => {
  assert.deepEqual(checkOutcome({ health: { last_error: null } }), { ok: true, title: "Mail checked", message: null });
  assert.deepEqual(checkOutcome({ health: { last_error: "Mail is not running" } }),
    { ok: false, title: "Mail check failed", message: "Mail is not running" });
  assert.deepEqual(checkOutcome(null),
    { ok: false, title: "No result after 5 minutes", message: "The agent may still be running – see Mailroom Status" });
});

test("error text: the message of whatever was thrown", () => {
  assert.equal(errorText(new Error("The engine did not answer in time")), "The engine did not answer in time");
  assert.equal(errorText({ message: "launchctl failed" }), "launchctl failed");
  assert.equal(errorText("plain text"), "plain text");
  assert.equal(errorText(undefined), "undefined");
});
