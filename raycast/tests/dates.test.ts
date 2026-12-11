// Dates: local days, ready-made choices, labels, the calendar event. The zone is Europe/Prague
// (setup.mjs); what depends on the zone is also run in others.
import assert from "node:assert/strict";
import { test } from "node:test";
import { dayLabel, dueChange, duePresets, ics, localDay, localMinute, snoozePresets, snoozedUntil } from "../src/dates.ts";
import { isSnoozed } from "../src/pure.ts";
import { inZone, item } from "./fixtures.ts";

test("calendar event: timed and all-day", () => {
  const stamp = new Date("2026-12-08T08:00:00Z");
  const timed = ics(item({ id: 7, text: "Review; plan, next", due: "2026-12-10 09:30" }), stamp).split("\r\n");
  assert.ok(timed.includes("DTSTART:20261210T093000"));
  assert.ok(timed.includes("DTEND:20261210T103000"));
  assert.ok(timed.includes(String.raw`SUMMARY:Review\; plan\, next`));
  assert.ok(timed.includes("UID:mailroom-7@local"));
  assert.ok(timed.includes("DTSTAMP:20261208T080000Z"));
  assert.ok(timed.includes("DESCRIPTION:Deploy\\nAlice\\nmessage://%3C1%40x%3E"));
  assert.equal(timed[0], "BEGIN:VCALENDAR");
  assert.equal(timed.at(-2), "END:VCALENDAR");
  const allDay = ics(item({ due: "2026-12-31", link: null }), stamp);
  assert.match(allDay, /DTSTART;VALUE=DATE:20261231\r\nDTEND;VALUE=DATE:20270101\r\n/);
  assert.doesNotMatch(allDay, /URL:/);
  assert.throws(() => ics(item({ due: null })));
});

const event = (due: string) => {
  const lines = ics(item({ due })).split("\r\n");
  return [lines.find((l) => l.startsWith("DTSTART")), lines.find((l) => l.startsWith("DTEND"))];
};

test("calendar event: the end is the next day / the next hour by the calendar, also when the clocks change", () => {
  // Prague, 25 Oct 2026: 03:00 becomes 02:00, the day has 25 hours (start + 24 h is still the 25th)
  assert.deepEqual(event("2026-10-25"), ["DTSTART;VALUE=DATE:20261025", "DTEND;VALUE=DATE:20261026"]);
  assert.deepEqual(event("2026-10-24"), ["DTSTART;VALUE=DATE:20261024", "DTEND;VALUE=DATE:20261025"]);
  // 29 Mar 2026: 02:00 becomes 03:00, the day has 23 hours
  assert.deepEqual(event("2026-03-29"), ["DTSTART;VALUE=DATE:20260329", "DTEND;VALUE=DATE:20260330"]);
  assert.deepEqual(event("2026-03-28"), ["DTSTART;VALUE=DATE:20260328", "DTEND;VALUE=DATE:20260329"]);
  // an hour that the clock shows twice: the event still ends an hour later on the clock
  assert.deepEqual(event("2026-10-25 02:30"), ["DTSTART:20261025T023000", "DTEND:20261025T033000"]);
  assert.deepEqual(event("2026-12-31 23:30"), ["DTSTART:20261231T233000", "DTEND:20270101T003000"]);
  inZone("America/New_York", () => {
    assert.deepEqual(event("2026-11-01"), ["DTSTART;VALUE=DATE:20261101", "DTEND;VALUE=DATE:20261102"]);
  });
  inZone("Pacific/Auckland", () => {
    assert.deepEqual(event("2027-04-04"), ["DTSTART;VALUE=DATE:20270404", "DTEND;VALUE=DATE:20270405"]);
  });
});

test("calendar event: a date it cannot read is an error, never DTSTART:NaN", () => {
  for (const due of ["2026-12-10 9:00", "10.12.2026", "2026-13-01", "2026-02-30", "2026-12-10 25:00", "tomorrow", "2026-12-10T09:00:00Z"]) {
    assert.throws(() => ics(item({ due })), { message: `Unrecognised date: ${due}` }, due);
  }
  assert.match(ics(item({ due: "2026-12-10T09:30" })), /DTSTART:20261210T093000/);
  assert.match(ics(item({ due: " 2026-12-10 " })), /DTSTART;VALUE=DATE:20261210/);
  assert.doesNotMatch(ics(item({ due: "2028-02-29" })), /NaN/);
});

// 2026-12-10 is a Thursday
const on = (day: string, time = "09:00") => new Date(`${day}T${time}`);

const ZONES = ["Europe/Prague", "America/Los_Angeles", "Pacific/Auckland", "UTC"];

test("presets and stamps use the local day, however close to midnight and in any zone", () => {
  for (const zone of ZONES) {
    inZone(zone, () => {
      for (const time of ["00:30", "12:00", "23:30"]) {
        const now = on("2026-12-10", time);
        const where = `${zone} ${time}`;
        assert.equal(localDay(now), "2026-12-10", where);
        assert.equal(localMinute(now), `2026-12-10T${time}`, where);
        assert.equal(snoozePresets(now, false)[0].value, "2026-12-11", where);
        assert.deepEqual(duePresets(now).slice(0, 2).map((p) => p.value), ["2026-12-10", "2026-12-11"], where);
      }
    });
  }
  // the cases above are not all trivially true: here the UTC day is another one than the local day
  const utcDay = (zone: string, time: string) => inZone(zone, () => on("2026-12-10", time).toISOString().slice(0, 10));
  assert.equal(utcDay("Europe/Prague", "00:30"), "2026-12-09");
  assert.equal(utcDay("Pacific/Auckland", "00:30"), "2026-12-09");
  assert.equal(utcDay("America/Los_Angeles", "23:30"), "2026-12-11");
  // the night the clocks change
  assert.equal(snoozePresets(on("2027-03-27", "23:30"), false)[0].value, "2027-03-28");
  assert.equal(snoozePresets(on("2027-03-28", "00:30"), false)[0].value, "2027-03-29");
  assert.equal(snoozePresets(on("2026-10-25", "00:30"), false)[0].value, "2026-10-26");
});

test("snooze presets: the day in the title, Monday is never today, the thread only for a mail", () => {
  const values = (day: string, mailed = true) => snoozePresets(on(day), mailed).map((p) => p.value);
  const titles = (day: string, mailed = true) => snoozePresets(on(day), mailed).map((p) => p.title);
  assert.deepEqual(titles("2026-12-10"),
    ["Tomorrow Morning · Fri 11 Dec", "Monday Morning · Mon 14 Dec", "In a Week · Thu 17 Dec", "Until the Thread Moves"]);
  assert.deepEqual(values("2026-12-10"), ["2026-12-11", "2026-12-14", "2026-12-17", "thread"]);
  assert.deepEqual(values("2026-12-10", false), ["2026-12-11", "2026-12-14", "2026-12-17"]);
  // two names for one day: one row, under the first name
  assert.deepEqual(titles("2026-12-14"), // on a Monday: the next Monday is in a week
    ["Tomorrow Morning · Tue 15 Dec", "Monday Morning · Mon 21 Dec", "Until the Thread Moves"]);
  assert.deepEqual(titles("2026-12-13"), // on a Sunday: tomorrow is Monday
    ["Tomorrow Morning · Mon 14 Dec", "In a Week · Sun 20 Dec", "Until the Thread Moves"]);
  assert.deepEqual(titles("2026-12-28", false), ["Tomorrow Morning · Tue 29 Dec", "Monday Morning · Mon 4 Jan 2027"]);
});

test("due presets: this week's Friday (today on a Friday), next week is the coming Monday", () => {
  const titles = (day: string, time?: string) => duePresets(on(day, time)).map((p) => p.title);
  const values = (day: string, time?: string) => duePresets(on(day, time)).map((p) => p.value);
  // Monday: four different days
  assert.deepEqual(titles("2026-12-14"),
    ["Today · Mon 14 Dec", "Tomorrow · Tue 15 Dec", "Friday · Fri 18 Dec", "Next Week · Mon 21 Dec"]);
  assert.deepEqual(values("2026-12-14"), ["2026-12-14", "2026-12-15", "2026-12-18", "2026-12-21"]);
  // two names for one day: one row, under the first name
  assert.deepEqual(titles("2026-12-10"), ["Today · Thu 10 Dec", "Tomorrow · Fri 11 Dec", "Next Week · Mon 14 Dec"]);
  assert.deepEqual(titles("2026-12-11"), ["Today · Fri 11 Dec", "Tomorrow · Sat 12 Dec", "Next Week · Mon 14 Dec"]);
  assert.deepEqual(titles("2026-12-13"), ["Today · Sun 13 Dec", "Tomorrow · Mon 14 Dec", "Friday · Fri 18 Dec"]);
  // by the calendar: on a Saturday the Monday comes before the Friday
  assert.deepEqual(titles("2026-12-12"),
    ["Today · Sat 12 Dec", "Tomorrow · Sun 13 Dec", "Next Week · Mon 14 Dec", "Friday · Fri 18 Dec"]);
  assert.deepEqual(titles("2026-12-31", "23:59"),
    ["Today · Thu 31 Dec", "Tomorrow · Fri 1 Jan 2027", "Next Week · Mon 4 Jan 2027"]);
  for (const day of ["2026-12-10", "2026-12-11", "2026-12-12", "2026-12-13", "2026-12-14", "2026-12-31"]) {
    for (const list of [values(day), snoozePresets(on(day), false).map((p) => p.value)]) {
      assert.deepEqual(list, [...new Set(list)].sort(), day); // no day twice, in the order of the calendar
    }
  }
});

test("due date by hand: the toast says when a time went, Undo says what it puts back", () => {
  const change = (before: string | null, date: string) => dueChange(before, date, on("2026-12-10"));
  assert.deepEqual(change(null, "2026-12-14"),
    { title: "Due Mon 14 Dec", undo: { title: "Due date removed", value: "none" } }); // there was none to put back
  assert.deepEqual(change("2026-12-11", "2026-12-14"),
    { title: "Due Mon 14 Dec", undo: { title: "Due Fri 11 Dec again", value: "2026-12-11" } });
  assert.deepEqual(change("2026-12-11", "none"),
    { title: "Due date removed", undo: { title: "Due Fri 11 Dec again", value: "2026-12-11" } });
  // a date by hand is a day: the time is gone and cannot be put back
  assert.deepEqual(change("2026-12-11 14:00", "2026-12-14"), { title: "Due Mon 14 Dec · time removed", undo: null });
  assert.deepEqual(change("2026-12-11 14:00", "2026-12-11"), { title: "Due Fri 11 Dec · time removed", undo: null });
  assert.deepEqual(change("2026-12-11T14:00", "none"), { title: "Due date removed", undo: null });
  assert.deepEqual(change("soon", "2026-12-14"), { title: "Due Mon 14 Dec", undo: null });
});

test("local stamps and day labels", () => {
  assert.equal(localDay(new Date(2026, 0, 1, 0, 10)), "2026-01-01");
  assert.equal(localDay(new Date(2026, 11, 31, 23, 50)), "2026-12-31");
  assert.equal(localMinute(new Date(2026, 11, 14, 7, 5)), "2026-12-14T07:05");
  const now = on("2026-12-10");
  assert.equal(dayLabel("2026-12-14", now), "Mon 14 Dec");
  assert.equal(dayLabel("2026-12-14T15:00", now), "Mon 14 Dec");
  assert.equal(dayLabel("2027-01-04", now), "Mon 4 Jan 2027");
  assert.equal(dayLabel("soon", now), "soon");
  assert.equal(dayLabel("2026-02-30", now), "2026-02-30");
});

test("snoozed: only an open action, and when it comes back", () => {
  assert.equal(isSnoozed(item({ snoozed_until: "thread" })), true);
  assert.equal(isSnoozed(item({ snoozed_until: null })), false);
  assert.equal(isSnoozed(item({ snoozed_until: "2026-12-14T08:00", status: "done" })), false);
  const now = on("2026-12-10");
  assert.equal(snoozedUntil("2026-12-14T08:00", now), "until Mon 14 Dec"); // the morning needs no time
  assert.equal(snoozedUntil("2026-12-14", now), "until Mon 14 Dec");
  assert.equal(snoozedUntil("2026-12-14T15:00", now), "until Mon 14 Dec 15:00");
  assert.equal(snoozedUntil("2027-01-04T08:00", now), "until Mon 4 Jan 2027");
  assert.equal(snoozedUntil("thread", now), "until the thread moves");
});

