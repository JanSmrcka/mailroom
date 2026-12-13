"""Stav a příkazy pro UI (Raycast). UI Mail nečte; vše bere z databáze přes tyto funkce."""

from __future__ import annotations

import contextlib
import datetime as dt
import functools
import json
import sqlite3

from . import config, feedback, jobs, meetings, notes, services
from .store import BY_PRIORITY, CLOSABLE, RUN_DAY, get_meta, opened
from .sources import account_on
from .text import excerpt, thread_title

ITEM_SQL = ("SELECT i.id, i.kind, i.text, i.due, COALESCE(i.priority, 'normal') AS priority, i.status, "
            f"i.status_at, i.closed_by, i.origin, i.replied_at, i.snoozed_until, i.kept_at, COALESCE(i.created_at, r.at) AS created, {RUN_DAY} AS day, m.sender, m.address, m.subject, "
            "m.link, m.received, m.conversation, m.sent, t.state AS thread_state, i.quote, m.body, "
            # tasked = e-mail už úkol má (z poznámky pak úkol udělat nejde)
            "EXISTS (SELECT 1 FROM items a WHERE a.kind = 'action' AND a.message_id = i.message_id) AS tasked "
            "FROM items i JOIN runs r ON r.id = i.run_id LEFT JOIN messages m ON m.id = i.message_id "
            "LEFT JOIN threads t ON t.conversation = m.conversation ")
STATUSES = {"done": "done", "reopen": "open", "dismiss": "dismissed"}  # příkaz → stav položky


def state(cfg: dict, now: dt.datetime | None = None) -> dict:
    """Vše, co UI zobrazuje: úkoly, pozvánky, čekání, schůzky, termíny, důležité zprávy, zdraví."""
    now = now or dt.datetime.now().astimezone()
    today = f"{now:%Y-%m-%d}"
    late = (now - dt.timedelta(days=cfg["waiting_days"])).isoformat()
    stale = (now - dt.timedelta(days=cfg["stale_days"])).isoformat()
    with opened() as db:
        notes.import_notes(db, cfg)
        note = notes.latest_note(cfg)
        names = account_names(cfg, db)
        off = [n for n in names if not account_on(cfg, n)]
        shown = functools.partial(_visible_items, db, off=off)
        actions = shown("WHERE i.kind = 'action' AND i.status = 'open' AND i.snoozed_until IS NULL "
                        f"ORDER BY i.replied_at IS NOT NULL, {BY_PRIORITY}, i.due IS NULL, i.due, m.received DESC")
        for a in actions:  # dlouho bez pohybu: UI se zeptá, jestli ještě platí
            a["stale"] = max(a["created"], a["status_at"] or "", a["kept_at"] or "") <= stale
        return {
            "note": str(note) if note else None,
            "health": services.health(cfg, db),
            "suggestions": feedback.suggestions(db, now),
            "actions": actions,
            # odložené: nejdřív ty s datem návratu, pak „než se ve vlákně něco stane“
            "snoozed": shown("WHERE i.kind = 'action' AND i.status = 'open' AND i.snoozed_until IS NOT NULL "
                             "ORDER BY i.snoozed_until = 'thread', i.snoozed_until"),
            # co jsem komu slíbil ve své odeslané poště; vede se zvlášť, ať to neplete úkoly
            "promises": shown("WHERE i.kind = 'promise' AND i.status = 'open' "
                              "ORDER BY i.due IS NULL, i.due, m.received DESC"),
            "invites": shown("WHERE i.kind = 'invite' AND i.status = 'open' ORDER BY i.due IS NULL, i.due"),
            "waiting": [dict(r, late=r["sent_at"] <= late) for r in db.execute(
                "SELECT w.* FROM waiting w LEFT JOIN messages m ON m.id = w.message_id "
                f"WHERE w.status = 'open' AND {HIDDEN} ORDER BY w.sent_at", (json.dumps(off),))],
            "meetings": meetings.stored(db, now),
            "upcoming": shown("WHERE i.kind = 'date' AND substr(i.due, 1, 10) >= ? "
                              "GROUP BY i.due, i.text ORDER BY i.due LIMIT 20", today),
            "important": shown(f"WHERE i.kind = 'important' AND r.at >= ? ORDER BY {BY_PRIORITY}, "
                               "m.received DESC LIMIT 20", f"{now.date() - dt.timedelta(days=2)}"),
            # vše za poslední týden (a všechny otevřené úkoly) pro pohled po konverzacích
            "recent": shown(f"WHERE i.status != 'dismissed' AND (r.at >= ? OR (i.kind IN {CLOSABLE} "
                            "AND i.status = 'open')) ORDER BY m.received DESC, i.id",
                            f"{now.date() - dt.timedelta(days=7)}"),
            "done": shown(f"WHERE i.kind IN {CLOSABLE} AND i.status != 'open' "
                          "ORDER BY i.status_at DESC LIMIT 15"),
            "rules": [dict(r) for r in db.execute("SELECT * FROM rules ORDER BY id DESC")],
            "quality": feedback.quality(db, now),
            "accounts": accounts(cfg, names),
        }


# položka (čekání) z vypnutého účtu se neukazuje; parametr = JSON seznam názvů vypnutých účtů
HIDDEN = "COALESCE(m.account, '') NOT IN (SELECT value FROM json_each(?))"


def account_names(cfg: dict, db: sqlite3.Connection) -> set[str]:
    """Názvy účtů: co naposledy viděl agent (UI samo poštu číst nesmí), co je v databázi
    a co je vypnuté v konfiguraci."""
    names = {a for a in json.loads(get_meta(db, "accounts") or "[]") if isinstance(a, str)}
    names |= {r[0] for r in db.execute("SELECT DISTINCT account FROM messages WHERE account != ''")}
    return names | set(cfg["accounts_off"])


def accounts(cfg: dict, names: set[str]) -> list[dict]:
    """Účty pro přepínač v UI (bez rozdílu velikosti písmen jednou); `on` = čte se."""
    unique = {n.casefold(): n for n in sorted(names, reverse=True)}
    return [{"name": n, "on": account_on(cfg, n)} for n in sorted(unique.values(), key=str.casefold)]


def set_account(cfg: dict, name: str, on: bool) -> dict:
    """Zapne/vypne čtení účtu. Agent se při příštím ťuknutí do schránky podívá znovu."""
    with opened() as db:
        config.set_account(name, on, account_names(cfg, db))
        with db:
            db.execute("DELETE FROM meta WHERE key = 'mail_state'")
    return {"name": name, "on": on}


def _visible_items(db: sqlite3.Connection, where: str, *args, off: list[str]) -> list[dict]:
    """Jako _items, ale bez položek z vypnutých účtů (`off`)."""
    return _items(db, where.replace("WHERE ", f"WHERE {HIDDEN} AND ", 1), json.dumps(off), *args)


def _items(db: sqlite3.Connection, where: str, *args) -> list[dict]:
    """Položky s údaji o e-mailu a vláknu, ze kterého jsou."""
    rows = [dict(r) for r in db.execute(ITEM_SQL + where, args)]
    for r in rows:
        r["thread"] = thread_title(r["subject"])
        r["excerpt"] = excerpt(r.pop("body"), r["quote"])  # celé tělo by UI jen zbytečně neslo
    return rows


# co se u položky mění kliknutím uživatele – a co tedy vrací „undo“
UNDOABLE = ("status", "status_at", "closed_by", "replied_at", "snoozed_until", "kept_at")


def set_status(cfg: dict, item_id: int, status: str) -> None:
    """Uživatel úkol, pozvánku nebo slib odklikl (done), odmítl (dismissed) nebo vrátil (open).
    Vrácená položka se sama znovu nezavře tím, co už bylo (kept_at). Odkliknutí je zároveň
    zpětná vazba modelu. Předchozí stav se pamatuje pro `undo`."""
    now = dt.datetime.now().astimezone().isoformat()
    with _task(cfg, item_id) as (db, row):
        with db:
            _remember(db, row)
            db.execute("UPDATE items SET status = ?, status_at = ?, closed_by = 'user', replied_at = NULL, "
                       "snoozed_until = NULL, kept_at = ? WHERE id = ?",
                       (status, now, now if status == "open" else row["kept_at"], item_id))
            if status == "open":
                feedback.forget(db, item_id)
            elif row["origin"] != "user":  # úkol, který jste si udělali sami, o modelu nic neříká
                feedback.record(db, item_id, "action" if status == "done" else "other")


def set_many(cfg: dict, item_ids: list[int], command: str) -> None:
    """Stav (nebo „undo“) několika položek naráz – „hotové celé vlákno“. Nejdřív se ověří, že
    všechny existují, ať se nezmění jen část; položky už v cílovém stavu se přeskočí, aby jejich
    dřívější „undo“ zůstalo."""
    with opened() as db:
        rows = {r["id"]: r for r in db.execute(
            f"SELECT id, status, undo FROM items WHERE kind IN {CLOSABLE} AND id IN ({','.join('?' * len(item_ids))})",
            item_ids)}
    missing = [i for i in item_ids if i not in rows]
    if missing:
        raise SystemExit(f"Úkol {missing[0]} neexistuje.")
    for item_id in item_ids:
        if command == "undo":
            if rows[item_id]["undo"]:
                undo(cfg, item_id)
        elif rows[item_id]["status"] != STATUSES[command]:
            set_status(cfg, item_id, STATUSES[command])


def _remember(db: sqlite3.Connection, row) -> None:
    """Uloží stav položky (a její zpětnou vazbu) před změnou. Volající drží transakci."""
    verdict = db.execute("SELECT * FROM feedback WHERE item_id = ?", (row["id"],)).fetchone()
    db.execute("UPDATE items SET undo = ? WHERE id = ?", (json.dumps(
        {**{key: row[key] for key in UNDOABLE}, "feedback": dict(verdict) if verdict else None}), row["id"]))


def undo(cfg: dict, item_id: int) -> None:
    """Vezme zpět poslední změnu stavu od uživatele: položka je přesně tam, kde byla (i se značkou
    „odpovězeno“, odkladem a zpětnou vazbou)."""
    with _task(cfg, item_id) as (db, row):
        if not row["undo"]:
            raise SystemExit("U této položky není co vracet.")
        before = json.loads(row["undo"])
        with db:
            db.execute(f"UPDATE items SET {', '.join(f'{key} = ?' for key in UNDOABLE)}, undo = NULL WHERE id = ?",
                       [before.get(key) for key in UNDOABLE] + [item_id])
            db.execute("DELETE FROM feedback WHERE item_id = ?", (item_id,))
            if before.get("feedback"):
                verdict = before["feedback"]
                db.execute(f"INSERT INTO feedback ({', '.join(verdict)}) VALUES ({', '.join('?' * len(verdict))})",
                           list(verdict.values()))


def keep(cfg: dict, item_id: int) -> None:
    """„Ještě to platí“: otevřený úkol zůstává, značka „odpovězeno“ mizí a otázka, jestli ještě
    platí, se počítá znovu od teď. Nic dalšího se nemění."""
    with _task(cfg, item_id) as (db, row):
        if row["status"] != "open":
            raise SystemExit("Položka není otevřená.")
        with db:
            db.execute("UPDATE items SET kept_at = ?, replied_at = NULL WHERE id = ?",
                       (dt.datetime.now().astimezone().isoformat(), item_id))


@contextlib.contextmanager
def _task(cfg: dict, item_id: int, kinds: tuple = ("action", "invite", "promise")):
    """Úkol (nebo pozvánka) k úpravě: převezme zaškrtnutí z poznámek, vydá (databázi, řádek)
    a po úpravě přegeneruje poznámku jeho dne."""
    with opened() as db:
        notes.import_notes(db, cfg)
        row = db.execute(f"SELECT i.*, {RUN_DAY} AS day FROM items i JOIN runs r ON r.id = i.run_id WHERE i.id = ? "
                         f"AND i.kind IN ({','.join('?' * len(kinds))})", (item_id, *kinds)).fetchone()
        if not row:
            raise SystemExit(f"Úkol {item_id} neexistuje.")
        yield db, row
        notes.export_day(db, cfg, row["day"])


def snooze(cfg: dict, item_id: int, until: str) -> None:
    """Odloží otevřený úkol: do data ('2026-12-14', ráno), do chvíle ('2026-12-14T15:00'), nebo
    'thread' = než do jeho vlákna přijde další zpráva; 'off' = vzbudit hned. Do té doby není
    mezi otevřenými; vrátí se sám a upozorní na sebe. Nic se nezavírá."""
    if until not in ("thread", "off"):
        try:
            until = f"{dt.datetime.fromisoformat(until if 'T' in until else until + 'T08:00'):%Y-%m-%dT%H:%M}"
        except ValueError:
            raise SystemExit("Odložit lze do data (2026-12-14), do chvíle (2026-12-14T15:00) nebo 'thread'.")
    with _task(cfg, item_id, ("action",)) as (db, row):
        if row["status"] != "open" or (until == "thread" and row["message_id"] is None):
            raise SystemExit("Odložit lze jen otevřený úkol; do odpovědi jen úkol z e-mailu.")
        with db:  # 'off' = vzbudit hned; na rozdíl od vrácení (reopen) nechává značku „odpovězeno“ být
            db.execute("UPDATE items SET snoozed_until = ? WHERE id = ?", (None if until == "off" else until, item_id))


def set_due(cfg: dict, item_id: int, due: str) -> None:
    """Termín úkolu zadaný ručně ('2026-12-14'), 'none' ho ruší."""
    try:
        due = None if due == "none" else f"{dt.date.fromisoformat(due)}"
    except ValueError:
        raise SystemExit("Termín je datum (2026-12-14) nebo 'none'.")
    with _task(cfg, item_id, ("action",)) as (db, _):
        with db:
            db.execute("UPDATE items SET due = ? WHERE id = ?", (due, item_id))


def make_task(cfg: dict, item_id: int) -> None:
    """Z důležité zprávy nebo FYI udělá úkol – model ho přehlédl (i to je zpětná vazba)."""
    with _task(cfg, item_id, ("important", "fyi")) as (db, row):
        if row["message_id"] is None or db.execute(
                "SELECT 1 FROM items WHERE kind = 'action' AND message_id = ?", (row["message_id"],)).fetchone():
            raise SystemExit("Z této položky úkol udělat nejde (nemá e-mail, nebo e-mail už úkol má).")
        with db:
            feedback.record(db, item_id, "action", said=row["kind"])
            db.execute("UPDATE items SET kind = 'action', status = 'open', origin = 'user', status_at = ?, "
                       "priority = COALESCE(priority, 'normal') WHERE id = ?",
                       (dt.datetime.now().astimezone().isoformat(), item_id))


def unwait(waiting_id: int, back: bool = False) -> None:
    """Na tuhle odpověď už nečekám; `back` = vzít to zpět."""
    old, new = ("dismissed", "open") if back else ("open", "dismissed")
    with opened() as db, db:
        changed = db.execute("UPDATE waiting SET status = ? WHERE id = ? AND status = ?",
                             (new, waiting_id, old)).rowcount
    if not changed:
        raise SystemExit(f"Čekání {waiting_id} neexistuje nebo už je ve stavu „{new}“.")


def catchup(cfg: dict, item_id: int, force: bool = False, waiting: bool = False) -> dict:
    """Shrnutí celého vlákna položky (nebo čekání, je-li `waiting`). Čerstvé shrnutí se bere
    z databáze, jinak ho na požádání vyrobí agent (ten jediný smí číst Mail)."""
    with opened() as db:
        if waiting:
            row = db.execute("SELECT conversation, subject FROM waiting WHERE id = ?", (item_id,)).fetchone()
        else:
            row = db.execute("SELECT m.conversation, m.subject FROM items i JOIN messages m "
                             "ON m.id = i.message_id WHERE i.id = ?", (item_id,)).fetchone()
        if not row or row["conversation"] is None:
            raise SystemExit("Položka není navázaná na e-mail.")
        conversation = row["conversation"]

        def brief():
            return db.execute("SELECT brief, brief_at FROM threads WHERE conversation = ?",
                              (conversation,)).fetchone()

        newest = db.execute("SELECT max(received) FROM messages WHERE conversation = ?",
                            (conversation,)).fetchone()[0]
        thread = brief()
        cached = bool(thread and thread["brief"] and not force and thread["brief_at"] >= (newest or ""))
        if not cached:
            jobs.request_job("catchup", str(conversation))
            thread = brief()
        return {"title": thread_title(row["subject"]), "brief": thread["brief"], "at": thread["brief_at"],
                "cached": cached}
