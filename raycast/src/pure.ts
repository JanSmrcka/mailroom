// Logic without Raycast imports, so it can be tested with plain `node --test`.

import { snoozedUntil } from "./dates";
import type { Draft, Health, Item, Meeting, Person, Quality, Rule, RunStatus, State, Waiting } from "./types";

export type * from "./types";

export function ago(iso: string | null, now = Date.now()): string {
  if (!iso) return "never";
  const min = Math.round((now - new Date(iso).getTime()) / 60000);
  if (min < 1) return "just now";
  if (min < 60) return `${min} min ago`;
  if (min < 48 * 60) return `${Math.round(min / 60)} h ago`;
  return `${Math.round(min / 1440)} d ago`;
}

/** "in 40 min", "in 3 h", "today 17:00", "9.12. 09:00" for a meeting; "started 5 min ago" once it began. */
export function until(iso: string, now = Date.now()): string {
  const min = Math.round((new Date(iso).getTime() - now) / 60000);
  if (min < 0) return `started ${-min < 60 ? `${-min} min` : `${Math.round(-min / 60)} h`} ago`;
  if (min < 60) return min ? `in ${min} min` : "now";
  if (min < 6 * 60) return `in ${Math.round(min / 60)} h`;
  const d = new Date(iso);
  const time = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  return new Date(now).toDateString() === d.toDateString() ? `today ${time}` : `${d.getDate()}.${d.getMonth() + 1}. ${time}`;
}

/** A meeting that began: there is nothing to prepare any more (the engine refuses too). */
export const hasStarted = (meeting: Pick<Meeting, "start">, now = Date.now()) =>
  new Date(meeting.start).getTime() <= now;

/** A meeting with something open with its attendees: tasks, or replies the reader waits for. */
export const hasOpen = (meeting: Pick<Meeting, "actions" | "waiting">) =>
  meeting.actions.length > 0 || meeting.waiting.length > 0;

/** What is open before a meeting, each part on its own ("2 open", "waiting on 1"); nothing that is zero. */
export const meetingOpen = (meeting: Pick<Meeting, "actions" | "waiting">) => [
  ...(meeting.actions.length ? [`${meeting.actions.length} open`] : []),
  ...(meeting.waiting.length ? [`waiting on ${meeting.waiting.length}`] : []),
];

/** "2 open · waiting on 1"; empty when nothing is open. */
export const meetingSummary = (meeting: Pick<Meeting, "actions" | "waiting">) => meetingOpen(meeting).join(" · ");

/** The menu bar's "Next meeting": the first not yet started one within `within` ms with something open. */
export const nextMeeting = (meetings: Meeting[] | undefined, now = Date.now(), within = 3 * 3600000) =>
  (meetings ?? []).find((m) => hasOpen(m) && !hasStarted(m, now) && new Date(m.start).getTime() - now < within);

export const days = (iso: string, now = Date.now()) => Math.floor((now - new Date(iso).getTime()) / 86400000);

export const overdue = (item: Pick<Item, "due">, today = new Date().toLocaleDateString("sv")) =>
  !!item.due && item.due.slice(0, 10) < today;

export const short = (text: string, max = 70) => (text.length > max ? text.slice(0, max - 1) + "…" : text);

export const isTask = (item: Pick<Item, "kind">) => item.kind === "action" || item.kind === "invite";

/** Something the reader promised in their own sent mail: closed like a task, never snoozed or "replied". */
export const isPromise = (item: Pick<Item, "kind">) => item.kind === "promise";

/** What can be marked done, dismissed and reopened: tasks, invitations and promises. */
export const isClosable = (item: Pick<Item, "kind">) => isTask(item) || isPromise(item);

/** An open task the reader already replied to – still open, but probably done. */
export const isReplied = (item: Pick<Item, "kind" | "status" | "replied_at">) =>
  isTask(item) && item.status === "open" && !!item.replied_at;

/** An open action put aside until a time or until its thread moves; it comes back by itself. */
export const isSnoozed = (item: Pick<Item, "kind" | "status" | "snoozed_until">) =>
  item.kind === "action" && item.status === "open" && !!item.snoozed_until;

/** An open action nothing happened with for longer than the reader's limit: "still relevant?". */
export const isStale = (item: Pick<Item, "kind" | "status" | "stale">) =>
  item.kind === "action" && item.status === "open" && !!item.stale;

/** They wrote back, but it did not answer the question – the reader still waits. */
export const noAnswer = (waiting: Pick<Waiting, "replied_at">) => !!waiting.replied_at;

/** Waiting rows of another view as the main state has them: it alone says which are `late`. */
export const withLate = (waiting: Waiting[], state: Pick<State, "waiting"> | undefined): Waiting[] =>
  waiting.map((w) => state?.waiting.find((x) => x.id === w.id) ?? w);

/** Items of another view with what only the main state's `actions` say about them: which are stale. */
export const withStale = (items: Item[], actions: Item[] | undefined): Item[] =>
  items.map((i) => (actions?.find((a) => a.id === i.id)?.stale ? { ...i, stale: true } : i));

type Able = Pick<Item, "kind" | "status" | "replied_at" | "snoozed_until" | "stale" | "link" | "due" | "tasked">;

/** What can be done with an item; its row offers exactly this, in every view (entries.tsx). */
export function abilities(item: Able) {
  const open = isClosable(item) && item.status === "open";
  const snoozed = isSnoozed(item);
  const mailed = !!item.link;
  return {
    wake: snoozed,
    close: open && !snoozed,
    reopen: isClosable(item) && !open,
    /** Open in Mail, Draft Reply, Catch Me Up. */
    mail: mailed,
    calendar: !!item.due,
    /** "Still Open": the reply did not settle it, or it is old and still relevant. */
    keep: open && !snoozed && (isReplied(item) || isStale(item)),
    /** Snooze and a due date by hand: actions only (also a snoozed one, to move it). */
    schedule: open && item.kind === "action",
    /** A note the model should have made a task – unless its mail has one already (the engine would refuse). */
    task: mailed && (item.kind === "important" || item.kind === "fyi") && item.tasked !== true,
    dismiss: open && !snoozed,
  };
}

export const closeTitle = (item: Pick<Item, "kind">) => (item.kind === "invite" ? "Mark Responded" : "Mark Done");

export const dismissTitle = (item: Pick<Item, "kind">) =>
  item.kind === "invite" ? "Ignore Invitation" : isPromise(item) ? "Not a Promise" : "Not a Task";

/** Open actions split into those still to do and those waiting for "done?" after a reply. */
export function splitReplied(actions: Item[]): { todo: Item[]; replied: Item[] } {
  return { todo: actions.filter((a) => !isReplied(a)), replied: actions.filter(isReplied) };
}

export type Badge = { count: number; urgent: boolean; late: number; heading: string };

/**
 * What the menu bar signals. Count = open actions not yet replied to + open invitations;
 * urgent (red) only for the counted actions; late = waiting rows past the limit.
 * Without data the heading stays neutral – "No open actions" would be a claim.
 */
export function menuBadge(
  state: Pick<State, "actions" | "invites" | "waiting"> | undefined,
  today = new Date().toLocaleDateString("sv"),
): Badge {
  if (!state) return { count: 0, urgent: false, late: 0, heading: "Mailroom" };
  const { todo } = splitReplied(state.actions);
  return {
    count: todo.length + state.invites.length,
    urgent: todo.some((a) => overdue(a, today) || a.priority === "high"),
    late: state.waiting.filter((w) => w.late).length,
    heading: todo.length ? "Action required" : "No open actions",
  };
}

/**
 * Engine command that takes a change of status back (null = nothing to take back). `undo` restores
 * exactly what the item was before its last done / dismiss / reopen – `reopen` would not: it also
 * drops the replied mark and the snooze. `keep` and `wake` change no status.
 */
export function undoOf(command: string): "undo" | "rewait" | null {
  if (command === "done" || command === "dismiss" || command === "reopen") return "undo";
  return command === "unwait" ? "rewait" : null;
}

export type CheckOutcome = { ok: boolean; title: string; message: string | null };

/** How "check mail now" ended, by the state after the agent's run (null = no run ended in time). */
export function checkOutcome(state: { health: Pick<Health, "last_error"> } | null): CheckOutcome {
  if (!state) {
    return {
      ok: false,
      title: "No result after 5 minutes",
      message: "The agent may still be running – see Mailroom Status",
    };
  }
  const error = state.health.last_error;
  return error
    ? { ok: false, title: "Mail check failed", message: error }
    : { ok: true, title: "Mail checked", message: null };
}

/** What went wrong, as text: the message of an Error (or of anything that has one), else the value itself. */
export function errorText(e: unknown): string {
  if (e instanceof Error) return e.message;
  if (typeof e === "object" && e !== null && "message" in e) return String(e.message);
  return String(e);
}

/** Problems to show on top: a failed load (the rest is then stale), otherwise what health reports. */
export function problemsOf(health: Pick<Health, "problems"> | undefined, error?: Error): string[] {
  return error ? [`The state cannot be loaded: ${error.message}`] : (health?.problems ?? []);
}

/**
 * The engine's own message from stderr – all of it, it may span several lines.
 * Only an unexpected crash (a Python traceback) is cut to its last line.
 */
export function engineError(stderr: string | undefined, fallback: string): string {
  const text = (stderr ?? "").trim();
  if (!text) return fallback.trim();
  return text.includes("Traceback (most recent call last)") ? text.split("\n").pop()!.trim() : text;
}

/** Where `review` wrote the note: the path from its "Hotovo: <path>" line; null when it said nothing of the kind. */
export function reviewPath(stdout: string): string | null {
  return /^Hotovo:\s*(\S.*?)\s*$/m.exec(stdout)?.[1] ?? null;
}

/**
 * Text from a mail (subject, error text quoting it) as plain text inside Markdown: one line with
 * every character that starts markup escaped, so it cannot render as an image (which would be
 * fetched from a foreign address), a link or HTML. The engine does the same for its summaries.
 */
export const mdText = (text: string) =>
  noLinks(text.replace(/\s+/g, " ").trim()).replace(/([\\`*_[\]<>|~#&!])/g, "\\$1");

// a link of any scheme (https://, obsidian://, file:// …) or www.; not an address inside a word or an e-mail
const URL = /(?<![a-z0-9@.])(?:[a-z][a-z0-9+.-]{1,20}:\/\/|www\.)([^\s/<>()[\]"']*)[^\s<>()[\]"']*/gi;

/**
 * Links replaced by the bare host name, without "www." (Markdown would turn that into a link again);
 * the real link is in the e-mail. Same as the engine's text.plain.
 */
export function noLinks(text: string): string {
  return text.replace(URL, (_, host: string) => {
    const name = host.replace(/[.,;:]+$/, "").replace(/^(?:www\.)+/i, "");
    return `${name} (link in the e-mail)`.trimStart();
  });
}

/** Markdown written by the engine (see mdText) back as the plain text it stands for. */
export const mdPlain = (markdown: string) => markdown.replace(/\\([\\`*_[\]<>|~#&!])/g, "$1");

/** A multi-line message on one line (list rows, HUD). */
export const oneLine = (text: string) => text.trim().replace(/\s*\n\s*/g, " ");

/** Search keywords for a row: the texts and their words (Raycast matches a keyword from its start). */
export function keywords(...texts: (string | null | undefined)[]): string[] {
  const whole = texts.map((t) => t?.trim() ?? "").filter(Boolean);
  const words = whole.flatMap((t) => t.split(/[\s<>@,;:()"]+/)).filter((w) => w.length > 1);
  return [...new Set([...whole, ...words])];
}

/** Did the agent finish a run since `before`? A new error counts: the run ended, badly. */
export const runFinished = (before: RunStatus, now: RunStatus) =>
  now.last_run !== before.last_run || (!!now.last_error && now.last_error !== before.last_error);

/**
 * Calls `probe` every `every` ms until `done` says yes; null when `cap` ms of waiting pass.
 * A failing probe counts as "not yet" (the engine may be busy).
 */
export async function pollUntil<T>(
  probe: () => Promise<T>,
  done: (value: T) => boolean,
  { every = 5000, cap = 5 * 60000, sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms)) } = {},
): Promise<T | null> {
  for (let waited = 0; waited < cap; waited += every) {
    await sleep(every);
    try {
      const value = await probe();
      if (done(value)) return value;
    } catch {
      // try again
    }
  }
  return null;
}

/** Heading of the By Conversation group for items that have no message (so no thread). */
export const NO_MESSAGE = "Without a message";
export const hasMessage = (item: Pick<Item, "conversation" | "subject" | "link">) =>
  item.conversation != null || item.subject != null || item.link != null;

export type Thread = {
  key: string;
  title: string;
  state: string | null;
  items: Item[];
  open: number;
  high: boolean;
  latest: string;
};

/**
 * Groups items by Mail conversation; threads with open (high-priority) tasks or promises come first.
 * Items without a message share one neutral group instead of posing as a "(no subject)" thread.
 */
export function threads(items: Item[]): Thread[] {
  const map = new Map<string, Thread>();
  for (const item of items) {
    const loose = !hasMessage(item);
    const key = loose ? "no-message" : item.conversation ? String(item.conversation) : item.thread;
    const t = map.get(key) ?? {
      key,
      title: loose ? NO_MESSAGE : item.thread,
      state: loose ? null : item.thread_state,
      items: [],
      open: 0,
      high: false,
      latest: "",
    };
    const isOpen = isClosable(item) && item.status === "open";
    t.items.push(item);
    t.open += isOpen ? 1 : 0;
    t.high ||= item.priority === "high" && (isOpen || item.kind === "important");
    if ((item.received ?? "") > t.latest) t.latest = item.received ?? "";
    map.set(key, t);
  }
  const order = { action: 0, invite: 1, promise: 2, important: 3, date: 4, fyi: 5 };
  for (const t of map.values()) t.items.sort((a, b) => order[a.kind] - order[b.kind]);
  const rank = (t: Thread) => (t.open ? (t.high ? 0 : 1) : t.high ? 2 : 3);
  return [...map.values()].sort((a, b) => rank(a) - rank(b) || b.latest.localeCompare(a.latest));
}

const quote = (s: string) => `"${s.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"`;

/** The Message-ID (without angle brackets) from a message:// link; null when there is none. */
export function messageId(link: string | null): string | null {
  if (!link?.startsWith("message://")) return null;
  try {
    return decodeURIComponent(link.slice("message://".length)).replace(/^<|>$/g, "").trim() || null;
  } catch {
    return null;
  }
}

/** AppleScript that opens a reply window in Mail for the drafted message (nothing is sent). */
export function replyScript(draft: Draft): string {
  if (!draft.account || !draft.mailbox || draft.id == null) {
    throw new Error("The original message is not stored any more");
  }
  // Mail's id changes when it rebuilds its index: the Message-ID makes sure the reply goes to the same mail
  const mid = messageId(draft.link);
  return `tell application "Mail"
  activate
  set found to (messages of mailbox ${quote(draft.mailbox)} of account ${quote(draft.account)} whose id is ${Number(draft.id)})
  if (count of found) is 0 then error "The message is no longer in ${draft.mailbox.replace(/["\\]/g, "")}"
${mid ? `  set mid to message id of (item 1 of found)
  if mid is not ${quote(mid)} and mid is not ${quote(`<${mid}>`)} then error "Mail renumbered its messages; open the e-mail and reply from there"
` : ""}  reply (item 1 of found) opening window yes${draft.sent ? " reply to all yes" : ""}
end tell
delay 1.2`;
}

export type DraftResult = {
  /** How far it got: pasted into the reply · reply open but not pasted · only the mail opened · nothing opened. */
  stage: "pasted" | "reply" | "mail" | "clipboard";
  caution: string | null;
  /** Why it did not get further. */
  problem: string | null;
};

/** One line for the HUD after drafting; from the first stage on the text is on the clipboard. */
export function draftHud(result: DraftResult): string {
  const why = result.problem ? `: ${short(oneLine(result.problem), 140)}` : "";
  const outcome = {
    pasted: "Draft pasted – review before sending",
    reply: "Draft is on the clipboard – paste it into the reply with ⌘V",
    mail: "Draft is on the clipboard – Mail could not open the reply, the message is open instead",
    clipboard: `Draft is on the clipboard – Mail could not open the reply${why}`,
  }[result.stage];
  return result.caution ? `Caution: ${oneLine(result.caution)} · ${outcome}` : outcome;
}

const RULE_TEXT = { "thread:fyi": "muted thread", "sender:fyi": "sender is always FYI", "sender:high": "sender is always important" };
export const ruleText = (rule: Pick<Rule, "kind" | "effect">) =>
  RULE_TEXT[`${rule.kind}:${rule.effect}` as keyof typeof RULE_TEXT] ?? `${rule.kind} ${rule.effect}`;

/** "6 of 9 (67 %) · 2 missed · last 30 days" – the tasks the model got right; null without any feedback. */
export function qualityLine(q: Quality | undefined): string | null {
  if (!q || q.real + q.wrong + q.missed <= 0) return null;
  const judged = q.real + q.wrong;
  const percent = Math.round((q.precision ?? q.real / judged) * 100);
  return [
    judged ? `${q.real} of ${judged} (${percent} %)` : "none judged yet",
    ...(q.missed ? [`${q.missed} missed`] : []),
    `last ${q.days} days`,
  ].join(" · ");
}

export const personName = (person: Pick<Person, "name" | "address">) => person.name?.trim() || person.address;

/** Whose view an item leads to: its sender's address; none for the reader's own sent mail. */
export const personOf = (item: Pick<Item, "address" | "sent">) => (item.address && !item.sent ? item.address : null);

/** Text from a mail kept in lines, each made inert like `mdText`, as a Markdown quote. */
export const mdQuote = (text: string) =>
  text
    .split("\n")
    // a line of the mail must not become a list, a rule or a heading inside the quote
    .map((line) => `> ${mdText(line).replace(/^[-+=]/, "\\$&").replace(/^(\d+)([.)])/, "$1\\$2")}`.trimEnd())
    .join("\n");

/**
 * The detail pane of an item: the whole task, the sentence of the mail it comes from, where the
 * thread stands and a piece of the mail. Every text from a mail or the model goes through mdText.
 */
export function itemMarkdown(item: Pick<Item, "text" | "quote" | "thread_state" | "excerpt">): string {
  return [
    `## ${mdText(item.text)}`,
    item.quote ? `**The mail says**\n\n${mdQuote(item.quote)}` : "",
    item.thread_state ? `**Where the thread stands**\n\n${mdText(item.thread_state)}` : "",
    item.excerpt ? `**From the mail**\n\n${mdQuote(item.excerpt)}` : "",
  ]
    .filter(Boolean)
    .join("\n\n");
}

/** What a tag says by its color: rows.tsx gives each tone its color. */
export type Tone = "snoozed" | "replied" | "stale" | "promised" | "closed" | "urgent" | "dated";
export type Tag = { value: string; tone: Tone; tooltip?: string };

const CLOSED_BY = { reply: "replied", unflag: "unflagged", expired: "past", cancelled: "cancelled" };

/** What is known about an item as labels: beside its row, and in its detail pane. */
export function itemTags(item: Item, now = Date.now()): Tag[] {
  const tags: (Tag | false)[] = [
    isSnoozed(item) && {
      value: snoozedUntil(item.snoozed_until!, new Date(now)),
      tone: "snoozed",
      tooltip: "Snoozed – ↵ wakes it now",
    },
    isReplied(item) && {
      value: "replied",
      tone: "replied",
      tooltip: `You replied ${ago(item.replied_at, now)} – is it done?`,
    },
    isStale(item) && {
      value: "still relevant?",
      tone: "stale",
      tooltip: "Open for a long time without change – ⌘S keeps it, ↵ or ⌘D closes it",
    },
    isPromise(item) && { value: "promised", tone: "promised", tooltip: "You promised it in a mail you sent" },
    !!item.closed_by && item.closed_by !== "user" && { value: CLOSED_BY[item.closed_by], tone: "closed" },
    item.priority === "high" && { value: "high", tone: "urgent" },
    !!item.due && {
      value: item.due,
      tone: overdue(item, new Date(now).toLocaleDateString("sv")) ? "urgent" : "dated",
      tooltip: "Has a date – ⇧⌘C adds it to Calendar",
    },
  ];
  return tags.filter((t) => t !== false);
}

/** A row of a list grouped by thread: `first` = the first row of its thread there. */
export type Clustered = { item: Item; first: boolean };

/**
 * Rows of one thread next to each other, in the order the thread first appears (so the most
 * urgent thread stays on top); the thread is named on its first row only.
 */
export function byThread(items: Item[]): Clustered[] {
  const key = (i: Item) =>
    i.conversation != null ? `c${i.conversation}` : hasMessage(i) ? `t${i.thread}` : `i${i.id}`;
  const groups = new Map<string, Item[]>();
  for (const i of items) groups.set(key(i), [...(groups.get(key(i)) ?? []), i]);
  return [...groups.values()].flatMap((group) => group.map((item, n) => ({ item, first: n === 0 })));
}

/**
 * The other open tasks and promises of the item's thread – what "Mark All in Thread Done" closes
 * with it. Snoozed tasks stay out: the reader put them aside on purpose.
 */
export function threadSiblings(item: Item, state: Pick<State, "actions" | "promises"> | undefined): Item[] {
  if (item.conversation == null || item.status !== "open" || !isClosable(item) || item.kind === "invite") return [];
  return [...(state?.actions ?? []), ...(state?.promises ?? [])].filter(
    (i) => i.id !== item.id && i.conversation === item.conversation && i.status === "open" && !isSnoozed(i),
  );
}

/** One line for the menu bar: what is new today and what waits, nothing that is zero. */
export function digestLine(
  state: Pick<State, "actions" | "promises" | "invites" | "waiting"> | undefined,
  today = new Date().toLocaleDateString("sv"),
): string | null {
  if (!state) return null;
  const { todo, replied } = splitReplied(state.actions);
  const created = (i: Item) => (i.created ? new Date(i.created).toLocaleDateString("sv") : "");
  const late = state.waiting.filter((w) => w.late).length;
  const parts: [number, string][] = [
    [todo.filter((a) => created(a) === today).length, "new today"],
    [todo.length, "to do"],
    [replied.length, "replied"],
    [state.invites.length, state.invites.length === 1 ? "invitation" : "invitations"],
    [state.promises.length, state.promises.length === 1 ? "promise" : "promises"],
    [late, late === 1 ? "late reply" : "late replies"],
  ];
  const line = parts.filter(([n]) => n > 0).map(([n, what]) => `${n} ${what}`);
  return line.length ? line.join(" · ") : "Nothing open";
}
