"""People view for the UI: what I have with whom – their open tasks, what I'm waiting on from them,
shared threads and upcoming meetings."""

from __future__ import annotations

import datetime as dt
import json

from . import meetings
from .people import same_person
from .store import SHOWN, Scope, opened, shown
from .text import thread_title
from .ui import item_rows
from .waiting import waiting_rows

X_SHOWN = shown("x")  # the same filter on a subquery's `messages x`

RECENT_DAYS = 30  # how far back „shared threads“ and „recent messages“ reach


def people(cfg: dict) -> list[dict]:
    """People I correspond with: first those with something pending, then by latest message."""
    with opened() as db:
        return [dict(r) for r in db.execute(
            "SELECT p.id, p.name, p.address, "
            " (SELECT count(*) FROM items i JOIN messages m ON m.id = i.message_id WHERE m.address = p.address "
            "  AND m.sent = 0 AND i.kind IN ('action', 'invite') AND i.status = 'open' "
            f"  AND i.snoozed_until IS NULL AND {SHOWN}) AS actions, "
            " (SELECT count(*) FROM waiting w LEFT JOIN messages m ON m.id = w.message_id "
            f"  WHERE w.person_id = p.id AND w.status = 'open' AND {SHOWN}) AS waiting, "
            " (SELECT max(m.received) FROM message_people mp JOIN messages m ON m.id = mp.message_id "
            "  WHERE mp.person_id = p.id) AS last "
            "FROM people p WHERE p.me = 0 ORDER BY actions + waiting DESC, last DESC LIMIT 300",
            Scope(db, cfg).params())]


def person(cfg: dict, key: str, now: dt.datetime | None = None) -> dict:
    """Everything I have with one person; `key` = their ID or address."""
    now = now or dt.datetime.now().astimezone()
    since = (now - dt.timedelta(days=RECENT_DAYS)).isoformat()
    late = (now - dt.timedelta(days=cfg["waiting_days"])).isoformat()
    with opened() as db:
        who = db.execute("SELECT id, name, address FROM people WHERE id = ? OR address = ?",
                         (key if key.isdigit() else -1, key.lower())).fetchone()
        if not who:
            raise SystemExit(f"Člověk {key} v databázi není.")
        scope = Scope(db, cfg)
        return {
            "person": dict(who),
            "actions": item_rows(db, f"WHERE {SHOWN} AND m.address = :address AND m.sent = 0 "
                                     "AND i.kind IN ('action', 'invite') AND i.status = 'open' "
                                     "AND i.snoozed_until IS NULL ORDER BY m.received DESC",
                                 scope.params(address=who["address"])),
            "waiting": [dict(r, late=r["sent_at"] <= late) for r in waiting_rows(
                db, f"w.person_id = :person AND {SHOWN} ORDER BY w.sent_at", scope.params(person=who["id"]))],
            "meetings": _meetings(db, who, now),
            "threads": _threads(scope, who["id"], since),
            "recent": item_rows(db, f"WHERE {SHOWN} AND m.address = :address AND m.sent = 0 "
                                    "AND i.status != 'dismissed' AND m.received >= :since "
                                    "AND NOT (i.kind IN ('action', 'invite') AND i.status = 'open') "
                                    "ORDER BY m.received DESC LIMIT 30",
                                scope.params(address=who["address"], since=since)),
        }


def meeting(cfg: dict, key: str, now: dt.datetime | None = None) -> dict:
    """Prep for an upcoming meeting: who will be there, what is pending with whom, where shared threads stand."""
    now = now or dt.datetime.now().astimezone()
    since = (now - dt.timedelta(days=RECENT_DAYS)).isoformat()
    late = (now - dt.timedelta(days=cfg["waiting_days"])).isoformat()
    with opened() as db:
        row = db.execute("SELECT * FROM meetings WHERE key = ?", (key,)).fetchone()
        if not row or row["start"] <= now.isoformat():
            raise SystemExit("Schůzka už mezi nadcházejícími není.")
        attendees = json.loads(row["attendees"])
        known = {r["address"]: r["id"] for r in db.execute("SELECT id, address FROM people WHERE me = 0")}
        scope = Scope(db, cfg)
        related = meetings.related_items(scope, attendees)
        ids = [known[p["email"]] for p in attendees if p["email"] in known]
        return {
            "key": row["key"], "title": row["title"], "start": row["start"],
            "attendees": [{"name": p["name"] or p["email"], "email": p["email"], "person": known.get(p["email"])}
                          for p in attendees],
            "actions": item_rows(db, f"WHERE i.id IN ({','.join(map(str, related['actions'])) or '0'}) "
                                     "ORDER BY m.received DESC"),
            "waiting": [dict(r, late=r["sent_at"] <= late) for r in db.execute(
                f"SELECT * FROM waiting WHERE id IN ({','.join(map(str, related['waiting'])) or '0'}) "
                "ORDER BY sent_at")],
            "threads": _threads(scope, ids, since),
        }


def _meetings(db, who, now: dt.datetime) -> list[dict]:
    """Upcoming meetings where they are among the attendees."""
    out = []
    for m in db.execute("SELECT * FROM meetings WHERE start > ? ORDER BY start", (now.isoformat(),)):
        attendees = json.loads(m["attendees"])
        if any(p["email"] == who["address"] or (p["name"] and same_person(p["name"], who["name"] or ""))
               for p in attendees):
            out.append({"key": m["key"], "title": m["title"], "start": m["start"],
                        "attendees": [p["name"] or p["email"] for p in attendees]})
    return out


def _threads(scope: Scope, person_ids, since: str) -> list[dict]:
    """Recent threads where any of these people wrote or was a recipient, newest first.
    `item` = an item from the thread through which the thread can be opened and summarized."""
    person_ids = [person_ids] if isinstance(person_ids, int) else list(person_ids)
    if not person_ids:
        return []
    rows = scope.db.execute(
        "SELECT m.conversation, max(m.received) AS last, count(DISTINCT m.id) AS messages, t.state, "
        f" (SELECT x.subject FROM messages x WHERE x.conversation = m.conversation AND {X_SHOWN} "
        "  ORDER BY x.received DESC LIMIT 1) AS subject, "
        f" (SELECT x.link FROM messages x WHERE x.conversation = m.conversation AND {X_SHOWN} "
        "  ORDER BY x.received DESC LIMIT 1) AS link, "
        " (SELECT i.id FROM items i JOIN messages x ON x.id = i.message_id WHERE x.conversation = m.conversation "
        f"  AND {X_SHOWN} ORDER BY i.id DESC LIMIT 1) AS item "
        "FROM message_people mp JOIN messages m ON m.id = mp.message_id "
        "LEFT JOIN threads t ON t.conversation = m.conversation "
        f"WHERE mp.person_id IN (SELECT value FROM json_each(:people)) AND m.received >= :since AND {SHOWN} "
        "GROUP BY m.conversation ORDER BY last DESC LIMIT 30",
        scope.params(people=json.dumps(person_ids), since=since)).fetchall()
    return [{"conversation": r["conversation"], "title": thread_title(r["subject"]), "state": r["state"],
             "last": r["last"], "messages": r["messages"], "link": r["link"], "item": r["item"]} for r in rows]
