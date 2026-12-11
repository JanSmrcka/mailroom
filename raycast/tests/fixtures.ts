import type { Item, Meeting, Waiting } from "../src/types.ts";

// The zone of the tests is set in setup.mjs (Europe/Prague), whatever the machine's.

export const NOW = new Date("2026-12-08T09:00:00").getTime();
export const at = (minutes: number) => new Date(NOW + minutes * 60000).toISOString();

export function item(over: Partial<Item>): Item {
  return {
    id: 1, kind: "action", text: "Deploy", due: null, priority: "normal", status: "open", status_at: null,
    closed_by: null, origin: null, replied_at: null, snoozed_until: null, day: "2026-12-08", sender: "Alice", address: "alice@x", subject: "Re: Deploy",
    link: "message://%3C1%40x%3E", received: at(0), conversation: 1, sent: 0, thread: "Deploy", thread_state: null,
    ...over,
  };
}

/** What the reader promised Petr in a sent mail. */
export const promise = (over: Partial<Item> = {}): Item =>
  item({ id: 9, kind: "promise", text: "Send the offer", sender: "me → Petr Král", address: "me@x", sent: 1, ...over });

export function waiting(over: Partial<Waiting> = {}): Waiting {
  return {
    id: 12, sent_at: at(-5000), recipient: "Bob", subject: "Offer", question: "Price?", link: null, person_id: 3,
    replied_at: null, late: false, ...over,
  };
}

export const meeting = (over: Partial<Meeting> = {}): Meeting =>
  ({ key: "7:1", title: "Sync", start: at(60), attendees: ["Alice", "Bob"], actions: [1], waiting: [], ...over });

/** Runs `job` with the process in another time zone. */
export function inZone<T>(zone: string, job: () => T): T {
  const before = process.env.TZ;
  process.env.TZ = zone;
  try {
    return job();
  } finally {
    process.env.TZ = before;
  }
}
