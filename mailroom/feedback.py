"""Zpětná vazba z kliknutí: co uživatel řekl o tom, jak model e-mail zařadil.

Každé „hotovo“ u úkolu říká, že úkol byl skutečný, každé „není úkol“, že se model spletl,
a „udělat z toho úkol“, že ho přehlédl. Z toho se počítá přesnost (kolik úkolů bylo skutečných)
a ukládají se vzorky – e-mail i s očekávaným zařazením – na kterých jde změřit změna zadání
nebo modelu (tests/eval_model.py --mine). Vzorky jsou vaše pošta: zůstávají v databázi.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3

from .store import get_meta, set_meta
from .text import thread_title

SUGGEST_AFTER = 3   # po kolika „není úkol“ od jednoho odesílatele navrhnout pravidlo
SUGGEST_DAYS = 60


def record(db: sqlite3.Connection, item_id: int, expect: str, said: str | None = None) -> None:
    """Zapíše verdikt k položce: `expect` = action | other (co to opravdu je), `said` = jak ji
    zařadil model (výchozí: její druh). Jen u položek od modelu s uloženým textem e-mailu;
    úkol z vlaječky nebo pozvánka o modelu nic neříká. Volající drží transakci."""
    row = db.execute(
        "SELECT i.kind, i.origin, m.id AS message_id, m.sent, m.sender, m.address, m.subject, m.body "
        "FROM items i JOIN messages m ON m.id = i.message_id WHERE i.id = ?", (item_id,)).fetchone()
    if not row or row["origin"] == "flag" or row["kind"] in ("invite", "promise") or not row["body"]:
        return
    to = ", ".join(f"{name} <{address}>" if name else address for name, address in db.execute(
        "SELECT p.name, p.address FROM message_people mp JOIN people p ON p.id = mp.person_id "
        "WHERE mp.message_id = ? AND mp.role = 'to' ORDER BY p.id", (row["message_id"],)))
    before = db.execute("SELECT said FROM feedback WHERE item_id = ?", (item_id,)).fetchone()
    db.execute(  # co tvrdil model, se nemění: úkol, který jste si udělali sami, zůstává „přehlédnutý“
        "INSERT OR REPLACE INTO feedback (item_id, expect, said, at, sender, recipients, subject, body) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (item_id, expect, before[0] if before else said or row["kind"], dt.datetime.now().astimezone().isoformat(),
         f"{row['sender']} <{row['address']}>" if row["address"] else row["sender"], to, row["subject"], row["body"]))


def forget(db: sqlite3.Connection, item_id: int) -> None:
    """Uživatel si to rozmyslel (vrátil úkol mezi otevřené): verdikt o úkolu od modelu padá.
    Že úkol model přehlédl (udělali jste si ho sami), platí dál. Volající drží transakci."""
    db.execute("DELETE FROM feedback WHERE item_id = ? AND said = 'action'", (item_id,))


def quality(db: sqlite3.Connection, now: dt.datetime, days: int = 30) -> dict:
    """Jak model třídil za poslední dny podle toho, co uživatel odklikl: `real` = úkoly, které
    úkolem byly, `wrong` = úkoly, které jím nebyly, `missed` = úkoly, které model nenabídl."""
    since = (now - dt.timedelta(days=days)).isoformat()
    counts = dict(db.execute(
        "SELECT CASE WHEN said != 'action' THEN 'missed' WHEN expect = 'action' THEN 'real' ELSE 'wrong' END, "
        "count(*) FROM feedback WHERE at >= ? GROUP BY 1", (since,)))
    real, wrong, missed = (counts.get(k, 0) for k in ("real", "wrong", "missed"))
    return {"days": days, "real": real, "wrong": wrong, "missed": missed,
            "precision": round(real / (real + wrong), 2) if real + wrong else None}


def cases(db: sqlite3.Connection) -> list[dict]:
    """Vzorky pro měření třídění: e-mail a co s ním mělo být."""
    return [dict(r) for r in db.execute("SELECT * FROM feedback ORDER BY at")]


def suggestions(db: sqlite3.Connection, now: dt.datetime) -> list[dict]:
    """Pravidla, která se nabízejí sama: odesílatel, jehož „úkoly“ jste opakovaně odmítli a žádný
    neuznali → „vždy FYI“; vlákno, kde se to stalo aspoň dvakrát → ztlumit. `item` je položka,
    ze které se pravidlo založí (rule fyi|mute ITEM). Co jste odmítli, už se nenabízí."""
    since = (now - dt.timedelta(days=SUGGEST_DAYS)).isoformat()
    declined = set(json.loads(get_meta(db, "declined_suggestions") or "[]"))
    ruled = {(r["kind"], r["key"]) for r in db.execute("SELECT kind, key FROM rules")}
    wrong = db.execute(
        "SELECT m.address, m.sender, m.conversation, m.subject, f.item_id FROM feedback f "
        "JOIN items i ON i.id = f.item_id JOIN messages m ON m.id = i.message_id "
        "WHERE f.said = 'action' AND f.expect = 'other' AND f.at >= ? AND m.sent = 0 ORDER BY f.at", (since,)).fetchall()
    accepted = db.execute(
        "SELECT m.address, m.conversation FROM feedback f JOIN items i ON i.id = f.item_id "
        "JOIN messages m ON m.id = i.message_id WHERE f.expect = 'action' AND f.at >= ?", (since,)).fetchall()
    # komu (a kterému vláknu) jste nějaký úkol uznali, tomu se pravidlo nenabízí; ani vám samotným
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
    """Tenhle návrh už nenabízet."""
    with db:
        declined = set(json.loads(get_meta(db, "declined_suggestions") or "[]")) | {key}
        set_meta(db, "declined_suggestions", json.dumps(sorted(declined)))
