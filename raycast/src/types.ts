// What the engine returns as JSON. Types only, re-exported by pure.ts.

export type Item = {
  id: number;
  /** "promise" = something the reader promised in their own sent mail; closed like a task. */
  kind: "action" | "invite" | "promise" | "important" | "fyi" | "date";
  text: string;
  due: string | null;
  priority: "high" | "normal" | "low";
  status: "open" | "done" | "dismissed";
  status_at: string | null;
  closed_by: "user" | "reply" | "unflag" | "expired" | "cancelled" | null;
  /** "user" = a note the reader turned into a task. */
  origin: "flag" | "user" | null;
  /** Set on an open action when the reader replied in its thread: "is it done?". The task stays open. */
  replied_at: string | null;
  /** Set on an open action put aside: "YYYY-MM-DDTHH:MM" (local), or "thread" = until its thread moves. */
  snoozed_until: string | null;
  /** Only among `actions` of the main state: open and untouched for longer than the reader's limit. */
  stale?: boolean;
  /** Its mail already has a task, so "Make It a Task" would be refused. */
  tasked?: boolean;
  day: string;
  sender: string | null;
  address: string | null;
  subject: string | null;
  link: string | null;
  received: string | null;
  conversation: number | null;
  sent: number | null;
  /** Subject without Re:/Fw:; "(no subject)" for an item that has no message. */
  thread: string;
  thread_state: string | null;
  /** When the item was made (ISO). */
  created?: string;
  /** The sentence of the mail the task comes from – checked by the engine to stand in the mail. */
  quote?: string | null;
  /** A piece of the mail's text (around `quote` when there is one); null once the body is pruned. */
  excerpt?: string | null;
};

export type Waiting = {
  id: number;
  sent_at: string;
  recipient: string;
  subject: string | null;
  question: string;
  link: string | null;
  person_id: number | null;
  /** They wrote back in the thread, but it did not answer the question; the row stays open. */
  replied_at?: string | null;
  /** Past the reader's limit; only the main state says so, a person's view leaves it out. */
  late?: boolean;
};

export type Meeting = {
  key: string;
  title: string;
  start: string;
  attendees: string[];
  actions: number[];
  waiting: number[];
};

export type Rule = { id: number; kind: "thread" | "sender"; key: string; effect: "fyi" | "high"; label: string };

export type Health = {
  agent_installed: boolean;
  agent_running: boolean;
  ollama_running: boolean;
  model: string;
  model_installed: boolean;
  model_loaded: boolean;
  last_run: string | null;
  last_error: string | null;
  last_backup: string | null;
  paths: { config: string; context: string; log: string; backups: string };
  problems: string[];
};

/** What `run-status` returns: when the agent last ran and how it ended. */
export type RunStatus = Pick<Health, "last_run" | "last_error">;

/**
 * How the model's tasks turned out by the reader's clicks in the last `days` days: real = marked
 * done, wrong = "Not a Task", missed = notes the reader made into tasks; precision = 0…1.
 */
export type Quality = { days: number; real: number; wrong: number; missed: number; precision: number | null };

/**
 * A rule the engine proposes after repeated "Not a Task": `fyi` = the sender `label` / `address` is
 * always FYI, `mute` = the thread `label`. `item` is what the rule is made from.
 */
export type Suggestion = {
  key: string;
  rule: "fyi" | "mute";
  item: number;
  count: number;
  label: string;
  address: string | null;
};

export type State = {
  note: string | null;
  health: Health;
  suggestions: Suggestion[];
  /** Open actions; each says whether it is `stale`. */
  actions: Item[];
  /** Open actions put aside; they are not among `actions`. */
  snoozed: Item[];
  /** Open promises from the reader's own sent mail; not snoozable, no due date by hand. */
  promises: Item[];
  invites: Item[];
  waiting: Waiting[];
  meetings: Meeting[];
  upcoming: Item[];
  important: Item[];
  recent: Item[];
  done: Item[];
  rules: Rule[];
  quality: Quality;
  /** Mail accounts; `on` = read. Items of an account that is off are left out of everything above. */
  accounts: Account[];
};

export type Account = { name: string; on: boolean };

export type Person = { id: number; name: string | null; address: string };

/** A row of `people`: how much is open with the person and when they last wrote or were written to. */
export type PersonSummary = Person & { actions: number; waiting: number; last: string | null };

export type PersonThread = {
  conversation: number | null;
  title: string;
  state: string | null;
  last: string;
  messages: number;
  /** Opens the newest message of the thread in Mail. */
  link: string | null;
  /** Some item of the thread – what `catchup` takes. */
  item: number | null;
};

/** Everything the reader has with one person (`person KEY`). */
export type PersonState = {
  person: Person;
  actions: Item[];
  waiting: Waiting[];
  meetings: Pick<Meeting, "key" | "title" | "start" | "attendees">[];
  threads: PersonThread[];
  recent: Item[];
};

export type Attendee = { name: string; email: string; person: number | null };

/** Preparation for one meeting (`meeting KEY`): who comes, what is open with them, the shared threads. */
export type MeetingPrep = {
  key: string;
  title: string;
  start: string;
  attendees: Attendee[];
  actions: Item[];
  waiting: Waiting[];
  threads: PersonThread[];
};

/** What a notification passes to the list command: a meeting to prepare for, or a row to select. */
export type Launch = { meeting?: string; select?: string };

/** A summary of a whole thread (`catchup`); `cached` = written earlier, not just now. */
export type Brief = { title: string; brief: string; at: string; cached: boolean };

export type Draft = {
  text: string;
  /** Mail's id of the message to reply to; null when the engine no longer knows it. */
  id: number | null;
  sent: boolean;
  account: string | null;
  mailbox: string | null;
  /** message:// URL of that mail. */
  link: string | null;
  /** Something in the draft deserves a second look (a link, an account number…). */
  caution: string | null;
};
