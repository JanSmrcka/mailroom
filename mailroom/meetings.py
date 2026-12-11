"""Schůzky z Kalendáře macOS: co mám otevřeného s účastníky a upozornění před schůzkou."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import sqlite3
from pathlib import Path
from urllib.parse import quote

from . import notifications
from .people import my_addresses, same_person
from .store import marks

CALENDAR_DB = Path.home() / "Library" / "Group Containers" / "group.com.apple.calendar" / "Calendar.sqlitedb"
APPLE_EPOCH = 978307200  # kalendář počítá vteřiny od 1. 1. 2001
CANCELLED = 3            # CalendarItem.status zrušené schůzky


def upcoming_meetings(now: dt.datetime, hours: float = 24, limit: int = 30) -> list[dict] | None:
    """Schůzky s účastníky v příštích hodinách, bez zrušených (jen čtení). None = kalendář teď
    nejde přečíst (chybí přístup, jiná podoba databáze). Hromadné akce nad `limit` účastníků
    se vynechávají."""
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
    """Účastníci schůzky kromě mě, každý jednou. (U schůzek z Exchange kalendář příznak is_self
    nenastavuje; kdo jsem já, říká CalendarItem.self_attendee_id.)"""
    people = {}
    for name, address in con.execute(
            "SELECT COALESCE(i.display_name, ''), COALESCE(p.email, i.address, '') FROM Participant p "
            "JOIN CalendarItem ci ON ci.ROWID = p.owner_id LEFT JOIN Identity i ON i.ROWID = p.identity_id "
            "WHERE p.owner_id = ? AND p.is_self = 0 AND p.ROWID != COALESCE(ci.self_attendee_id, -1)",
            (event_id,)):
        address = address.lower().replace("mailto:", "")
        people[address or name] = {"name": name, "email": address}
    return list(people.values())


def related_items(db: sqlite3.Connection, attendees: list[dict]) -> dict[str, list[int]]:
    """Otevřené úkoly ze zpráv účastníků schůzky a čekání na jejich odpověď. Účastník se pozná
    podle adresy, jinak podle celého jména; čtenář sám se mezi účastníky nepočítá."""
    mine = my_addresses(db)
    others = [p for p in attendees if p["email"] not in mine]

    def is_attendee(name: str, address: str) -> bool:
        return any((address and address == p["email"]) or (p["name"] and same_person(p["name"], name))
                   for p in others)

    return {
        "actions": [r["id"] for r in db.execute(
            "SELECT i.id, m.sender, m.address FROM items i JOIN messages m ON m.id = i.message_id "
            "WHERE i.kind = 'action' AND i.status = 'open' AND i.snoozed_until IS NULL AND m.sent = 0")
            if is_attendee(r["sender"] or "", r["address"] or "")],
        "waiting": [r["id"] for r in db.execute(
            "SELECT w.id, w.recipient, p.address FROM waiting w LEFT JOIN people p ON p.id = w.person_id "
            "WHERE w.status = 'open'") if is_attendee(r["recipient"], r["address"] or "")],
    }


def prep_meetings(db: sqlite3.Connection, cfg: dict, now: dt.datetime, meetings: list[dict] | None) -> None:
    """Uloží nadcházející schůzky pro UI a krátce před schůzkou upozorní, co s účastníky visí.
    Upozorní jednou; dokud není o čem, zkouší to při každém běhu až do začátku schůzky."""
    if meetings is None:
        return  # kalendář nejde přečíst: co víme z minula, necháme být
    _remember(db, meetings)
    minutes = cfg.get("meeting_prep_minutes")
    for m in meetings:
        left = (m["start"] - now).total_seconds() / 60
        if minutes is None or not 0 < left <= minutes:
            continue
        if db.execute("SELECT notified FROM meetings WHERE key = ?", (m["key"],)).fetchone()[0]:
            continue
        related = related_items(db, m["attendees"])
        if not (related["actions"] or related["waiting"]):
            continue
        notifications.notify(cfg, f"In {round(left)} min · {m['title']}", " · ".join(filter(None, [
            f"{len(related['actions'])} open with attendees" if related["actions"] else "",
            f"waiting on {len(related['waiting'])}" if related["waiting"] else ""])),
            notifications.ui_url(meeting=m["key"]))
        with db:
            db.execute("UPDATE meetings SET notified = 1 WHERE key = ?", (m["key"],))


def _remember(db: sqlite3.Connection, meetings: list[dict]) -> None:
    """Tabulka meetings = právě nadcházející schůzky; příznak `notified` přežívá."""
    keys = [m["key"] for m in meetings]
    with db:
        db.execute(f"DELETE FROM meetings WHERE key NOT IN ({marks(keys)})", keys)
        for m in meetings:
            db.execute("INSERT INTO meetings (key, title, start, attendees) VALUES (?, ?, ?, ?) "
                       "ON CONFLICT(key) DO UPDATE SET title = excluded.title, start = excluded.start, "
                       "attendees = excluded.attendees",
                       (m["key"], m["title"], m["start"].isoformat(), json.dumps(m["attendees"], ensure_ascii=False)))


def stored(db: sqlite3.Connection, now: dt.datetime) -> list[dict]:
    """Uložené schůzky od teď dál, s tím, co s účastníky visí (pro UI)."""
    out = []
    for m in db.execute("SELECT * FROM meetings WHERE start > ? ORDER BY start", (now.isoformat(),)):
        attendees = json.loads(m["attendees"])
        out.append({"key": m["key"], "title": m["title"], "start": m["start"],
                    "attendees": [p["name"] or p["email"] for p in attendees],
                    **related_items(db, attendees)})
    return out
