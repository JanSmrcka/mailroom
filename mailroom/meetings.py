"""Meetings from macOS Calendar: what I have open with attendees, and a heads-up before the meeting."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import sqlite3
from pathlib import Path
from urllib.parse import quote

from . import notifications
from .people import my_addresses, same_person
from .store import SHOWN, get_meta, hidden_accounts, marks, set_meta

CALENDAR_DB = Path.home() / "Library" / "Group Containers" / "group.com.apple.calendar" / "Calendar.sqlitedb"
APPLE_EPOCH = 978307200  # the calendar counts seconds since 2001-01-01
CANCELLED = 3            # CalendarItem.status of a cancelled meeting
REREAD = dt.timedelta(minutes=10)  # the calendar is read again at the latest after this, even unchanged


def current(db: sqlite3.Connection, now: dt.datetime, hours: float) -> list[dict] | None:
    """Upcoming meetings for the agent's every-minute check, kept in the store. Calendar is read only
    when its files changed or REREAD has passed; otherwise the meetings stored at the last read are
    used. None = the calendar can't be read now (what is stored stays)."""
    stamp, last = _calendar_stamp(), json.loads(get_meta(db, "calendar_read") or "{}")
    if stamp is not None and last.get("stamp") == stamp \
            and now - dt.datetime.fromisoformat(last["at"]) < REREAD:
        return _stored_within(db, now, hours)
    found = upcoming_meetings(now, hours)
    if found is not None:
        _remember(db, found)
        if stamp is not None:  # only after the meetings are stored: a failure in between reads again
            with db:
                set_meta(db, "calendar_read", json.dumps({"stamp": stamp, "at": now.isoformat()}))
    return found


def _calendar_stamp() -> float | None:
    """When the calendar database (or its journal) last changed; None = it isn't there."""
    stamps = []
    for suffix in ("", "-wal"):
        try:
            stamps.append(Path(str(CALENDAR_DB) + suffix).stat().st_mtime)
        except OSError:
            pass
    return max(stamps) if stamps else None


def _stored_within(db: sqlite3.Connection, now: dt.datetime, hours: float) -> list[dict]:
    """Meetings stored at the last calendar read, in the same shape as upcoming_meetings."""
    end = now + dt.timedelta(hours=hours)
    return [{"key": m["key"], "title": m["title"], "start": start, "attendees": json.loads(m["attendees"])}
            for m in db.execute("SELECT * FROM meetings WHERE start > ? ORDER BY start", (now.isoformat(),))
            if (start := dt.datetime.fromisoformat(m["start"])) <= end]


def upcoming_meetings(now: dt.datetime, hours: float = 24, limit: int = 30) -> list[dict] | None:
    """Meetings with attendees in the coming hours, without cancelled ones (read only). None = the
    calendar can't be read now (no access, different database shape). Mass events over `limit`
    attendees are skipped."""
    start = now.timestamp() - APPLE_EPOCH
    out = []
    try:
        with contextlib.closing(sqlite3.connect(f"file:{quote(str(CALENDAR_DB))}?mode=ro", uri=True,
                                                timeout=5)) as con:
            events = con.execute(
                "SELECT DISTINCT oc.event_id, oc.occurrence_date, ci.summary FROM OccurrenceCache oc "
                "JOIN CalendarItem ci ON ci.ROWID = oc.event_id WHERE oc.occurrence_date BETWEEN ? AND ? "
                "AND ci.all_day = 0 AND ci.has_attendees = 1 AND COALESCE(ci.status, 0) != ? "
                "ORDER BY oc.occurrence_date",
                (start, start + hours * 3600, CANCELLED)).fetchall()
            for event_id, at, title in events:
                attendees = _attendees(con, event_id)
                if 0 < len(attendees) <= limit:
                    out.append({"key": f"{event_id}:{int(at)}", "title": title or "(no title)",
                                "start": dt.datetime.fromtimestamp(at + APPLE_EPOCH).astimezone(),
                                "attendees": attendees})
    except sqlite3.Error:
        return None
    return out


def _attendees(con: sqlite3.Connection, event_id: int) -> list[dict]:
    """Meeting attendees except me, each once. (For Exchange meetings the calendar doesn't set
    is_self; CalendarItem.self_attendee_id says who I am.)"""
    people = {}
    for name, address in con.execute(
            "SELECT COALESCE(i.display_name, ''), COALESCE(p.email, i.address, '') FROM Participant p "
            "JOIN CalendarItem ci ON ci.ROWID = p.owner_id LEFT JOIN Identity i ON i.ROWID = p.identity_id "
            "WHERE p.owner_id = ? AND p.is_self = 0 AND p.ROWID != COALESCE(ci.self_attendee_id, -1)",
            (event_id,)):
        address = address.lower().replace("mailto:", "")
        people[address or name] = {"name": name, "email": address}
    return list(people.values())


def related_items(db: sqlite3.Connection, attendees: list[dict], off: str = "[]") -> dict[str, list[int]]:
    """Open tasks from attendees' messages and waits for their reply. An attendee is matched
    by address, else by full name; the reader is not counted among attendees."""
    mine = my_addresses(db)
    others = [p for p in attendees if p["email"] not in mine]

    def is_attendee(name: str, address: str) -> bool:
        return any((address and address == p["email"]) or (p["name"] and same_person(p["name"], name))
                   for p in others)

    return {
        "actions": [r["id"] for r in db.execute(
            "SELECT i.id, m.sender, m.address FROM items i JOIN messages m ON m.id = i.message_id "
            f"WHERE i.kind = 'action' AND i.status = 'open' AND i.snoozed_until IS NULL AND m.sent = 0 AND {SHOWN}",
            (off,))
            if is_attendee(r["sender"] or "", r["address"] or "")],
        "waiting": [r["id"] for r in db.execute(
            "SELECT w.id, w.recipient, p.address FROM waiting w LEFT JOIN people p ON p.id = w.person_id "
            f"LEFT JOIN messages m ON m.id = w.message_id WHERE w.status = 'open' AND {SHOWN}", (off,))
            if is_attendee(r["recipient"], r["address"] or "")],
    }


def prep_meetings(db: sqlite3.Connection, cfg: dict, now: dt.datetime, meetings: list[dict] | None,
                  remember: bool = True) -> None:
    """Stores upcoming meetings for the UI and shortly before a meeting notifies what is pending with
    attendees. Notifies once; while there is nothing to say, retries each run until the meeting starts."""
    if meetings is None:
        return  # calendar can't be read: leave what we know from before
    if remember:  # meetings from current() are stored already
        _remember(db, meetings)
    minutes = cfg.get("meeting_prep_minutes")
    for m in meetings:
        left = (m["start"] - now).total_seconds() / 60
        if minutes is None or not 0 < left <= minutes:
            continue
        if db.execute("SELECT notified FROM meetings WHERE key = ?", (m["key"],)).fetchone()[0]:
            continue
        related = related_items(db, m["attendees"], hidden_accounts(db, cfg))
        if not (related["actions"] or related["waiting"]):
            continue
        notifications.notify(cfg, f"In {round(left)} min · {m['title']}", " · ".join(filter(None, [
            f"{len(related['actions'])} open with attendees" if related["actions"] else "",
            f"waiting on {len(related['waiting'])}" if related["waiting"] else ""])),
            notifications.ui_url(meeting=m["key"]))
        with db:
            db.execute("UPDATE meetings SET notified = 1 WHERE key = ?", (m["key"],))


def _remember(db: sqlite3.Connection, meetings: list[dict]) -> None:
    """Table meetings = currently upcoming meetings; the `notified` flag survives."""
    keys = [m["key"] for m in meetings]
    with db:
        db.execute(f"DELETE FROM meetings WHERE key NOT IN ({marks(keys)})", keys)
        for m in meetings:
            db.execute("INSERT INTO meetings (key, title, start, attendees) VALUES (?, ?, ?, ?) "
                       "ON CONFLICT(key) DO UPDATE SET title = excluded.title, start = excluded.start, "
                       "attendees = excluded.attendees",
                       (m["key"], m["title"], m["start"].isoformat(), json.dumps(m["attendees"], ensure_ascii=False)))


def stored(db: sqlite3.Connection, now: dt.datetime, off: str = "[]") -> list[dict]:
    """Stored meetings from now on, with what is pending with attendees (for the UI)."""
    out = []
    for m in db.execute("SELECT * FROM meetings WHERE start > ? ORDER BY start", (now.isoformat(),)):
        attendees = json.loads(m["attendees"])
        out.append({"key": m["key"], "title": m["title"], "start": m["start"],
                    "attendees": [p["name"] or p["email"] for p in attendees],
                    **related_items(db, attendees, off)})
    return out
