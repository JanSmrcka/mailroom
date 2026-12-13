"""State and commands for the UI (Raycast). The UI does not read Mail; all comes from the DB via these."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import sqlite3

from . import config, feedback, jobs, meetings, notes, services
from .store import BY_PRIORITY, CLOSABLE, RUN_DAY, SHOWN, Scope, get_meta, opened
from .sources import account_on
from .text import excerpt, thread_title
from .waiting import waiting_rows

ITEM_SQL = ("SELECT i.id, i.kind, i.text, i.due, COALESCE(i.priority, 'normal') AS priority, i.status, "
            "i.status_at, i.closed_by, i.origin, i.replied_at, i.snoozed_until, i.kept_at, "
            f"COALESCE(i.created_at, r.at) AS created, {RUN_DAY} AS day, m.sender, m.address, m.subject, "
            "m.link, m.received, m.conversation, m.sent, t.state AS thread_state, i.quote, m.body, "
            # tasked = the e-mail already has a task (then no task can be made from the note)
            "EXISTS (SELECT 1 FROM items a WHERE a.kind = 'action' AND a.message_id = i.message_id) AS tasked "
            "FROM items i JOIN runs r ON r.id = i.run_id LEFT JOIN messages m ON m.id = i.message_id "
            "LEFT JOIN threads t ON t.conversation = m.conversation ")
STATUSES = {"done": "done", "reopen": "open", "dismiss": "dismissed"}  # command → item status

# Open lists both the UI and the MCP server show: (WHERE, ORDER BY). Sharing them keeps the two from
# drifting apart; the UI puts its own keys in front of the order (FIRST).
BY_DUE = "i.due IS NULL, i.due"
OPEN_LISTS = {
    "tasks": ("i.kind = 'action' AND i.status = 'open' AND i.snoozed_until IS NULL", f"{BY_DUE}, m.received DESC"),
    # first those with a return date, then "until something happens in the thread"
    "snoozed": ("i.kind = 'action' AND i.status = 'open' AND i.snoozed_until IS NOT NULL",
                "i.snoozed_until = 'thread', i.snoozed_until"),
    "promises": ("i.kind = 'promise' AND i.status = 'open'", f"{BY_DUE}, m.received DESC"),
    "invites": ("i.kind = 'invite' AND i.status = 'open'", "i.due"),
}
# UI only: replied tasks last, then by priority; invitations without a date last
FIRST = {"tasks": f"i.replied_at IS NOT NULL, {BY_PRIORITY}, ", "invites": "i.due IS NULL, "}


def open_list(name: str, ui: bool = False) -> str:
    """`<condition> ORDER BY <order>` of a shared open list (without WHERE, so a filter can go in front)."""
    where, order = OPEN_LISTS[name]
    return f"{where} ORDER BY {FIRST.get(name, '') if ui else ''}{order}"


def state(cfg: dict, now: dt.datetime | None = None) -> dict:
    """Everything the UI shows: tasks, invitations, waiting, meetings, dates, important messages, health."""
    now = now or dt.datetime.now().astimezone()
    today = f"{now:%Y-%m-%d}"
    late = (now - dt.timedelta(days=cfg["waiting_days"])).isoformat()
    stale = (now - dt.timedelta(days=cfg["stale_days"])).isoformat()
    with opened() as db:
        notes.import_notes(db, cfg)
        note = notes.latest_note(cfg)
        names = account_names(cfg, db)
        scope = Scope(db, cfg)

        def shown(where: str, **params) -> list[dict]:
            return item_rows(db, f"WHERE {SHOWN} AND {where}", scope.params(**params))

        actions = shown(open_list("tasks", ui=True))
        for a in actions:  # no movement for long: the UI asks whether it still holds
            a["stale"] = max(a["created"], a["status_at"] or "", a["kept_at"] or "") <= stale
        return {
            "note": str(note) if note else None,
            "health": services.health(cfg, db),
            "suggestions": feedback.suggestions(scope, now),
            "actions": actions,
            "snoozed": shown(open_list("snoozed", ui=True)),
            # what I promised to whom in my sent mail; kept apart so it does not mix with tasks
            "promises": shown(open_list("promises", ui=True)),
            "invites": shown(open_list("invites", ui=True)),
            "waiting": [dict(r, late=r["sent_at"] <= late)
                        for r in waiting_rows(db, f"{SHOWN} ORDER BY w.sent_at", scope.params())],
            "meetings": meetings.stored(scope, now),
            "upcoming": shown("i.kind = 'date' AND substr(i.due, 1, 10) >= :today "
                              "GROUP BY i.due, i.text ORDER BY i.due LIMIT 20", today=today),
            "important": shown(f"i.kind = 'important' AND r.at >= :since ORDER BY {BY_PRIORITY}, "
                               "m.received DESC LIMIT 20", since=f"{now.date() - dt.timedelta(days=2)}"),
            # everything from the last week (and all open tasks) for the per-conversation view
            "recent": shown(f"i.status != 'dismissed' AND (r.at >= :since OR (i.kind IN {CLOSABLE} "
                            "AND i.status = 'open')) ORDER BY m.received DESC, i.id",
                            since=f"{now.date() - dt.timedelta(days=7)}"),
            "done": shown(f"i.kind IN {CLOSABLE} AND i.status != 'open' ORDER BY i.status_at DESC LIMIT 15"),
            "rules": [dict(r) for r in db.execute("SELECT * FROM rules ORDER BY id DESC")],
            "quality": feedback.quality(db, now),
            "accounts": accounts(cfg, names),
        }


def account_names(cfg: dict, db: sqlite3.Connection) -> set[str]:
    """Account names: what the agent saw last (the UI itself must not read mail), what is in the database
    and what is disabled in the config."""
    names = {a for a in json.loads(get_meta(db, "accounts") or "[]") if isinstance(a, str)}
    names |= {r[0] for r in db.execute("SELECT DISTINCT account FROM messages WHERE account != ''")}
    return names | set(cfg["accounts_off"])


def accounts(cfg: dict, names: set[str]) -> list[dict]:
    """Accounts for the UI switch (each once, case-insensitively); `on` = it is read."""
    unique = {n.casefold(): n for n in sorted(names, reverse=True)}
    return [{"name": n, "on": account_on(cfg, n)} for n in sorted(unique.values(), key=str.casefold)]


def set_account(cfg: dict, name: str, on: bool) -> dict:
    """Turns reading of an account on/off. The agent looks again on its next mailbox check."""
    with opened() as db:
        if cfg["account_filter"] and not get_meta(db, "accounts"):
            # without the agent's full list, converting the filter would switch on accounts nobody has seen
            raise SystemExit("Agent ještě neviděl všechny účty. Počkejte na další kontrolu pošty, "
                             "nebo upravte config.json ručně.")
        config.set_account(name, on, account_names(cfg, db))
        with db:
            db.execute("DELETE FROM meta WHERE key = 'mail_state'")
    return {"name": name, "on": on}


def item_rows(db: sqlite3.Connection, where: str, params=()) -> list[dict]:
    """Items with details of the e-mail and thread they come from; `where` = `WHERE … [ORDER BY …]`."""
    rows = [dict(r) for r in db.execute(ITEM_SQL + where, params)]
    for r in rows:
        r["thread"] = thread_title(r["subject"])
        r["excerpt"] = excerpt(r.pop("body"), r["quote"])  # the UI would only carry the whole body needlessly
    return rows


# what a user click changes on an item – and so what "undo" restores
UNDOABLE = ("status", "status_at", "closed_by", "replied_at", "snoozed_until", "kept_at")


def set_status(cfg: dict, item_id: int, status: str) -> None:
    """The user ticked off (done), dismissed (dismissed) or reopened (open) a task, invitation or promise.
    A reopened item does not close itself again on what already happened (kept_at). Ticking off is also
    feedback for the model. The previous state is remembered for `undo`."""
    now = dt.datetime.now().astimezone().isoformat()
    with _task(cfg, item_id) as (db, row):
        with db:
            _set_status(db, row, status, now)


def _set_status(db: sqlite3.Connection, row, status: str, now: str) -> None:
    """set_status on a row from _task. The caller holds the transaction."""
    _remember(db, row)
    db.execute("UPDATE items SET status = ?, status_at = ?, closed_by = 'user', replied_at = NULL, "
               "snoozed_until = NULL, kept_at = ? WHERE id = ?",
               (status, now, now if status == "open" else row["kept_at"], row["id"]))
    if status == "open":
        feedback.forget(db, row["id"])
    elif row["origin"] != "user":  # a task you made yourself says nothing about the model
        feedback.record(db, row["id"], "action" if status == "done" else "other")


def set_many(cfg: dict, item_ids: list[int], command: str) -> None:
    """Status (or "undo") of several items at once – "whole thread done". One transaction: when any of
    them does not exist, nothing changes. Items already in the target status are skipped so their earlier
    "undo" stays. The note of each affected day is regenerated once, at the end."""
    now = dt.datetime.now().astimezone().isoformat()
    days = set()
    with opened() as db:
        notes.import_notes(db, cfg)
        with db:
            for item_id in item_ids:
                with _task(cfg, item_id, db=db) as (_, row):
                    if command == "undo" and row["undo"]:
                        _undo(db, row)
                    elif command != "undo" and row["status"] != STATUSES[command]:
                        _set_status(db, row, STATUSES[command], now)
                    else:
                        continue
                    days.add(row["day"])
        for day in sorted(days):
            notes.export_day(db, cfg, day)


def _remember(db: sqlite3.Connection, row) -> None:
    """Saves the item's state (and its feedback) before a change. The caller holds the transaction."""
    verdict = db.execute("SELECT * FROM feedback WHERE item_id = ?", (row["id"],)).fetchone()
    db.execute("UPDATE items SET undo = ? WHERE id = ?", (json.dumps(
        {**{key: row[key] for key in UNDOABLE}, "feedback": dict(verdict) if verdict else None}), row["id"]))


def undo(cfg: dict, item_id: int) -> None:
    """Undoes the user's last status change: the item is exactly where it was (including the
    "replied" mark, snooze and feedback)."""
    with _task(cfg, item_id) as (db, row):
        if not row["undo"]:
            raise SystemExit("U této položky není co vracet.")
        with db:
            _undo(db, row)


def _undo(db: sqlite3.Connection, row) -> None:
    """undo on a row from _task that has something to undo. The caller holds the transaction."""
    before = json.loads(row["undo"])
    db.execute(f"UPDATE items SET {', '.join(f'{key} = ?' for key in UNDOABLE)}, undo = NULL WHERE id = ?",
               [before.get(key) for key in UNDOABLE] + [row["id"]])
    db.execute("DELETE FROM feedback WHERE item_id = ?", (row["id"],))
    if before.get("feedback"):
        verdict = before["feedback"]
        db.execute(f"INSERT INTO feedback ({', '.join(verdict)}) VALUES ({', '.join('?' * len(verdict))})",
                   list(verdict.values()))


def keep(cfg: dict, item_id: int) -> None:
    """Marks it "still valid": the open task stays, the "replied" mark goes, and the question whether it
    still holds is counted again from now. Nothing else changes."""
    with _task(cfg, item_id) as (db, row):
        if row["status"] != "open":
            raise SystemExit("Položka není otevřená.")
        with db:
            db.execute("UPDATE items SET kept_at = ?, replied_at = NULL WHERE id = ?",
                       (dt.datetime.now().astimezone().isoformat(), item_id))


@contextlib.contextmanager
def _task(cfg: dict, item_id: int, kinds: tuple = ("action", "invite", "promise"),
          db: sqlite3.Connection | None = None):
    """Task (or invitation) to edit: yields (database, row). On its own it opens the database, takes over
    ticks from the notes first and regenerates the note of the item's day after the edit. Given an open `db`
    (several items in one transaction), the notes are left to the caller."""
    if db is None:
        with opened() as db:
            notes.import_notes(db, cfg)
            with _task(cfg, item_id, kinds, db) as (_, row):
                yield db, row
            notes.export_day(db, cfg, row["day"])
        return
    row = db.execute(f"SELECT i.*, {RUN_DAY} AS day FROM items i JOIN runs r ON r.id = i.run_id WHERE i.id = ? "
                     f"AND i.kind IN ({','.join('?' * len(kinds))})", (item_id, *kinds)).fetchone()
    if not row:
        raise SystemExit(f"Úkol {item_id} neexistuje.")
    yield db, row


def snooze(cfg: dict, item_id: int, until: str) -> None:
    """Snoozes an open task: until a date ('2026-12-14', morning), until a moment ('2026-12-14T15:00'), or
    'thread' = until another message arrives in its thread; 'off' = wake it now. Until then it is not
    among the open ones; it comes back by itself and draws attention to itself. Nothing is closed."""
    if until not in ("thread", "off"):
        try:
            until = f"{dt.datetime.fromisoformat(until if 'T' in until else until + 'T08:00'):%Y-%m-%dT%H:%M}"
        except ValueError:
            raise SystemExit("Odložit lze do data (2026-12-14), do chvíle (2026-12-14T15:00) nebo 'thread'.")
    with _task(cfg, item_id, ("action",)) as (db, row):
        if row["status"] != "open" or (until == "thread" and row["message_id"] is None):
            raise SystemExit("Odložit lze jen otevřený úkol; do odpovědi jen úkol z e-mailu.")
        with db:  # 'off' = wake now; unlike reopen it leaves the "replied" mark alone
            db.execute("UPDATE items SET snoozed_until = ? WHERE id = ?", (None if until == "off" else until, item_id))


def set_due(cfg: dict, item_id: int, due: str) -> None:
    """Task deadline set by hand ('2026-12-14'); 'none' clears it."""
    try:
        due = None if due == "none" else f"{dt.date.fromisoformat(due)}"
    except ValueError:
        raise SystemExit("Termín je datum (2026-12-14) nebo 'none'.")
    with _task(cfg, item_id, ("action",)) as (db, _):
        with db:
            db.execute("UPDATE items SET due = ? WHERE id = ?", (due, item_id))


def make_task(cfg: dict, item_id: int) -> None:
    """Turns an important message or FYI into a task – the model missed it (that is feedback too)."""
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
    """I am no longer waiting for this reply; `back` = take that back."""
    old, new = ("dismissed", "open") if back else ("open", "dismissed")
    with opened() as db, db:
        changed = db.execute("UPDATE waiting SET status = ? WHERE id = ? AND status = ?",
                             (new, waiting_id, old)).rowcount
    if not changed:
        raise SystemExit(f"Čekání {waiting_id} neexistuje nebo už je ve stavu „{new}“.")


def catchup(cfg: dict, item_id: int, force: bool = False, waiting: bool = False) -> dict:
    """Summary of the item's whole thread (or of a waiting entry if `waiting`). A fresh summary is taken
    from the database, otherwise the agent makes it on request (only it may read Mail)."""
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
