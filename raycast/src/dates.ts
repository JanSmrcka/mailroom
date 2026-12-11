// Dates without Raycast imports: local stamps, ready-made choices, labels, the calendar event.

import type { Item } from "./types";

const pad = (n: number) => String(n).padStart(2, "0");

/** The day of `d` in local time as YYYY-MM-DD (toISOString would give the UTC day). */
export const localDay = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

/** `d` in local time as YYYY-MM-DDTHH:MM. */
export const localMinute = (d: Date) => `${localDay(d)}T${pad(d.getHours())}:${pad(d.getMinutes())}`;

const dayAfter = (now: Date, n: number) => localDay(new Date(now.getFullYear(), now.getMonth(), now.getDate() + n));

/** Days to the nearest `weekday` (0 = Sunday); today itself counts only with `orToday`. */
const daysTo = (now: Date, weekday: number, orToday: boolean) =>
  (weekday - now.getDay() + 7) % 7 || (orToday ? 0 : 7);

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "Mon 14 Dec" for "2026-12-14…", with the year when it is not this one. What it cannot read stays as it is. */
export function dayLabel(day: string, now = new Date()): string {
  const [y, m, d] = day.slice(0, 10).split("-").map(Number);
  const date = new Date(y, m - 1, d);
  if (isNaN(date.getTime()) || localDay(date) !== day.slice(0, 10)) return day;
  return `${WEEKDAYS[date.getDay()]} ${d} ${MONTHS[m - 1]}${y === now.getFullYear() ? "" : ` ${y}`}`;
}

/** A ready-made choice of a date; `value` is what the engine takes, `title` says which day it is. */
export type Preset = { title: string; value: string };

/**
 * Presets as they are offered: each with its day in the title ("Tomorrow Morning · Fri 11 Dec" – a
 * submenu shows nothing but the title), one per day (the first name wins: on a Thursday "Tomorrow"
 * stands for "Friday" too), in the order of the calendar.
 */
function offered(named: [title: string, day: string][], now: Date): Preset[] {
  const days = new Map<string, string>();
  for (const [title, day] of named) if (!days.has(day)) days.set(day, title);
  return [...days]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([day, title]) => ({ title: `${title} · ${dayLabel(day, now)}`, value: day }));
}

/** When a task can come back; a day means that morning (08:00). "thread" only for a task from a mail. */
export function snoozePresets(now: Date, mailed: boolean): Preset[] {
  const named: [string, string][] = [
    ["Tomorrow Morning", dayAfter(now, 1)],
    ["Monday Morning", dayAfter(now, daysTo(now, 1, false))],
    ["In a Week", dayAfter(now, 7)],
  ];
  return [...offered(named, now), ...(mailed ? [{ title: "Until the Thread Moves", value: "thread" }] : [])];
}

/** Due dates by hand: Friday is this week's (today on a Friday), Next Week is the coming Monday. */
export function duePresets(now: Date): Preset[] {
  const named: [string, string][] = [
    ["Today", dayAfter(now, 0)],
    ["Tomorrow", dayAfter(now, 1)],
    ["Friday", dayAfter(now, daysTo(now, 5, true))],
    ["Next Week", dayAfter(now, daysTo(now, 1, false))],
  ];
  return offered(named, now);
}

/**
 * What setting the due date to `date` ("YYYY-MM-DD" or "none") says and how it is taken back. A date
 * by hand is a day: a time of day the old date had is gone, and the toast says so. Undo sets
 * `value` again ("none" when there was no date); it is null when the old date cannot be put back –
 * the engine takes a plain day only.
 */
export function dueChange(
  before: string | null,
  date: string,
  now = new Date(),
): { title: string; undo: { title: string; value: string } | null } {
  const old = before?.trim() ?? "";
  const timed = date !== "none" && /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}/.test(old);
  const title = date === "none" ? "Due date removed" : `Due ${dayLabel(date, now)}${timed ? " · time removed" : ""}`;
  if (!old) return { title, undo: { title: "Due date removed", value: "none" } };
  const plain = /^\d{4}-\d{2}-\d{2}$/.test(old);
  return { title, undo: plain ? { title: `Due ${dayLabel(old, now)} again`, value: old } : null };
}

/** When a snoozed task comes back: "until Mon 14 Dec" (the morning), "… 15:00", "until the thread moves". */
export function snoozedUntil(until: string, now = new Date()): string {
  if (until === "thread") return "until the thread moves";
  const time = until.slice(11, 16);
  return `until ${dayLabel(until, now)}${time && time !== "08:00" ? ` ${time}` : ""}`;
}

/** iCalendar text for an item with a date ("YYYY-MM-DD" = all day, "YYYY-MM-DD HH:MM" = one hour). */
export function ics(item: Pick<Item, "id" | "text" | "due" | "thread" | "sender" | "link">, now = new Date()): string {
  if (!item.due) throw new Error("Item has no date");
  const stamp = (d: Date, time: boolean) =>
    `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}` +
    (time ? `T${pad(d.getHours())}${pad(d.getMinutes())}00` : "");
  const due = item.due.trim();
  const timed = due.length > 10;
  const start = new Date(due.replace(" ", "T") + (timed ? "" : "T00:00"));
  // the shape must be exact and the day must exist (Date would turn 02-30 into March)
  const valid = /^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2})?$/.test(due) && !isNaN(start.getTime());
  if (!valid || stamp(start, false) !== due.slice(0, 10).replace(/-/g, "")) {
    throw new Error(`Unrecognised date: ${item.due}`);
  }
  // by the calendar, not by adding hours: the day the clocks go back is 25 hours long
  const end = new Date(
    start.getFullYear(),
    start.getMonth(),
    start.getDate() + (timed ? 0 : 1),
    start.getHours() + (timed ? 1 : 0),
    start.getMinutes(),
  );
  const esc = (s: string) => s.replace(/\\/g, "\\\\").replace(/([,;])/g, "\\$1").replace(/\n/g, "\\n");
  return [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//mailroom//EN",
    "BEGIN:VEVENT",
    `UID:mailroom-${item.id}@local`,
    `DTSTAMP:${now.toISOString().replace(/[-:]/g, "").slice(0, 15)}Z`,
    timed ? `DTSTART:${stamp(start, true)}` : `DTSTART;VALUE=DATE:${stamp(start, false)}`,
    timed ? `DTEND:${stamp(end, true)}` : `DTEND;VALUE=DATE:${stamp(end, false)}`,
    `SUMMARY:${esc(item.text)}`,
    `DESCRIPTION:${esc([item.thread, item.sender, item.link].filter(Boolean).join("\n"))}`,
    ...(item.link ? [`URL:${item.link}`] : []),
    "END:VEVENT",
    "END:VCALENDAR",
    "",
  ].join("\r\n");
}
