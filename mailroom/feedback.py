"""Feedback from clicks: what the user said about how the model sorted an e-mail.

Each „done“ on a task says the task was real, each „not a task“ that the model was wrong,
and „make it a task“ that it missed one. From this we compute precision (how many tasks were real)
and store samples – the e-mail with its expected placement – for measuring a prompt or model
change (tests/eval_model.py --mine). Samples are your mail: they stay in the database.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3

from .store import SHOWN, Scope, get_meta, set_meta
from .text import thread_title

SUGGEST_AFTER = 3   # after how many „not a task“ from one sender to suggest a rule
SUGGEST_DAYS = 60


def record(db: sqlite3.Connection, item_id: int, expect: str, said: str | None = None) -> None:
    """Records a verdict on an item: `expect` = action | other (what it really is), `said` = how the
    model sorted it (default: its kind). Only for model items with stored e-mail text; a task from
    a flag or an invitation says nothing about the model. Caller holds the transaction."""
    row = db.execute(
        "SELECT i.kind, i.origin, m.id AS message_id, m.sent, m.sender, m.address, m.subject, m.body "
        "FROM items i JOIN messages m ON m.id = i.message_id WHERE i.id = ?", (item_id,)).fetchone()
    if not row or row["origin"] == "flag" or row["kind"] in ("invite", "promise") or not row["body"]:
        return
    to = ", ".join(f"{name} <{address}>" if name else address for name, address in db.execute(
        "SELECT p.name, p.address FROM message_people mp JOIN people p ON p.id = mp.person_id "
        "WHERE mp.message_id = ? AND mp.role = 'to' ORDER BY p.id", (row["message_id"],)))
    before = db.execute("SELECT said FROM feedback WHERE item_id = ?", (item_id,)).fetchone()
    db.execute(  # what the model said doesn't change: a task you made yourself stays „missed“
        "INSERT OR REPLACE INTO feedback (item_id, expect, said, at, sender, recipients, subject, body) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (item_id, expect, before[0] if before else said or row["kind"], dt.datetime.now().astimezone().isoformat(),
         f"{row['sender']} <{row['address']}>" if row["address"] else row["sender"], to, row["subject"], row["body"]))


def forget(db: sqlite3.Connection, item_id: int) -> None:
    """User changed their mind (reopened the task): the verdict on the model's task is dropped.
    That the model missed a task (you made it yourself) still stands. Caller holds the transaction."""
    db.execute("DELETE FROM feedback WHERE item_id = ? AND said = 'action'", (item_id,))


def quality(db: sqlite3.Connection, now: dt.datetime, days: int = 30) -> dict:
    """How the model sorted over recent days, per the user's clicks: `real` = tasks that were
    tasks, `wrong` = tasks that weren't, `missed` = tasks the model didn't propose."""
    since = (now - dt.timedelta(days=days)).isoformat()
    counts = dict(db.execute(
        "SELECT CASE WHEN said != 'action' THEN 'missed' WHEN expect = 'action' THEN 'real' ELSE 'wrong' END, "
        "count(*) FROM feedback WHERE at >= ? GROUP BY 1", (since,)))
    real, wrong, missed = (counts.get(k, 0) for k in ("real", "wrong", "missed"))
    return {"days": days, "real": real, "wrong": wrong, "missed": missed,
            "precision": round(real / (real + wrong), 2) if real + wrong else None}


def cases(db: sqlite3.Connection) -> list[dict]:
    """Samples for measuring sorting: the e-mail and what should have happened to it."""
    return [dict(r) for r in db.execute("SELECT * FROM feedback ORDER BY at")]


def suggestions(scope: Scope, now: dt.datetime) -> list[dict]:
    """Rules that suggest themselves: a sender whose „tasks“ you repeatedly dismissed and never
    accepted → „always FYI“; a thread where it happened at least twice → mute. `item` is the item
    the rule is created from (rule fyi|mute ITEM). Suggestions you declined are not offered again."""
    db, since = scope.db, (now - dt.timedelta(days=SUGGEST_DAYS)).isoformat()
    declined = set(json.loads(get_meta(db, "declined_suggestions") or "[]"))
    ruled = {(r["kind"], r["key"]) for r in db.execute("SELECT kind, key FROM rules")}
    wrong = db.execute(
        "SELECT m.address, m.sender, m.conversation, m.subject, f.item_id FROM feedback f "
        "JOIN items i ON i.id = f.item_id JOIN messages m ON m.id = i.message_id "
        f"WHERE f.said = 'action' AND f.expect = 'other' AND f.at >= :since AND m.sent = 0 AND {SHOWN} "
        "ORDER BY f.at", scope.params(since=since)).fetchall()
    accepted = db.execute(
        "SELECT m.address, m.conversation FROM feedback f JOIN items i ON i.id = f.item_id "
        "JOIN messages m ON m.id = i.message_id WHERE f.expect = 'action' AND f.at >= ?", (since,)).fetchall()
    # no rule suggested for a sender (or thread) where you accepted any task; nor for yourself
    trusted = {r[0] for r in accepted} | {r[0] for r in db.execute("SELECT address FROM people WHERE me = 1")}
    live = {r[1] for r in accepted}
    senders: dict[str, list] = {}
    threads: dict[int, list] = {}
    for r in wrong:
        if r["address"]:
            senders.setdefault(r["address"], []).append(r)
        threads.setdefault(r["conversation"], []).append(r)
    found = [{"key": f"sender:{address}", "rule": "fyi", "item": rows[-1]["item_id"], "count": len(rows),
              "label": rows[-1]["sender"] or address, "address": address}
             for address, rows in senders.items()
             if len(rows) >= SUGGEST_AFTER and address not in trusted and ("sender", address) not in ruled]
    found += [{"key": f"thread:{conversation}", "rule": "mute", "item": rows[-1]["item_id"], "count": len(rows),
               "label": thread_title(rows[-1]["subject"]), "address": None}
              for conversation, rows in threads.items()
              if len(rows) >= 2 and conversation not in live and ("thread", str(conversation)) not in ruled]
    return [f for f in found if f["key"] not in declined]


def decline(db: sqlite3.Connection, key: str) -> None:
    """Don't offer this suggestion again."""
    with db:
        declined = set(json.loads(get_meta(db, "declined_suggestions") or "[]")) | {key}
        set_meta(db, "declined_suggestions", json.dumps(sorted(declined)))
