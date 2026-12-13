"""Storage (SQLite) – the source of truth: schema, migrations, cleanup and backup.

A task (items.kind = action/invite) never disappears from the database by itself; it only changes state.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import functools
import json
import os
import re
import sqlite3
from pathlib import Path
from urllib.parse import quote

from . import config
from .people import same_person

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS seen (              -- messages a run has already seen (including ones not stored)
    id INTEGER PRIMARY KEY, link TEXT, sent INTEGER);  -- link = message://<Message-ID>
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, since TEXT NOT NULL, model TEXT);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,            -- ROWID of the message in the Mail index
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    sent INTEGER NOT NULL, conversation INTEGER, received TEXT NOT NULL,
    sender TEXT, subject TEXT, link TEXT,
    body TEXT, account TEXT, mailbox TEXT,      -- for a reply draft (without Mail access)
    source TEXT,                                -- where the message comes from (sources: apple_mail …)
    address TEXT);                              -- sender address (rules, meetings)
CREATE TABLE IF NOT EXISTS threads (            -- running conversation state + summary on request
    conversation INTEGER PRIMARY KEY, title TEXT, state TEXT, updated_at TEXT, brief TEXT, brief_at TEXT);
CREATE TABLE IF NOT EXISTS rules (              -- one-click rules
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,   -- thread | sender
    key TEXT NOT NULL, effect TEXT NOT NULL,                    -- fyi | high
    label TEXT, created_at TEXT, UNIQUE(kind, key));
CREATE TABLE IF NOT EXISTS jobs (               -- jobs from the UI for the agent (it has Mail access)
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, arg TEXT,
    status TEXT NOT NULL, result TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS meetings (           -- upcoming meetings from Calendar
    key TEXT PRIMARY KEY, title TEXT, start TEXT, attendees TEXT, notified INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS people (             -- person = e-mail address
    id INTEGER PRIMARY KEY AUTOINCREMENT, address TEXT NOT NULL UNIQUE, name TEXT,
    me INTEGER NOT NULL DEFAULT 0);             -- 1 = the reader's address (sender of sent mail)
CREATE TABLE IF NOT EXISTS message_people (     -- who wrote the message and whom it went to
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES people(id),
    role TEXT NOT NULL,                         -- from | to | cc
    PRIMARY KEY (message_id, person_id, role));
CREATE TABLE IF NOT EXISTS waiting (            -- what the reader wants from whom (from sent mail)
    id INTEGER PRIMARY KEY AUTOINCREMENT, message_id INTEGER, conversation INTEGER, sent_at TEXT,
    recipient TEXT, subject TEXT, question TEXT, link TEXT,
    status TEXT NOT NULL DEFAULT 'open',        -- open | answered | dismissed
    person_id INTEGER REFERENCES people(id),    -- who is awaited; NULL = could not be determined (name only)
    replied_at TEXT,                            -- that person wrote but did not answer the question
    judged_at TEXT,                             -- time of their last message the model judged
    nudged_at TEXT);                            -- when the nudge came that the reply is taking long
CREATE TABLE IF NOT EXISTS feedback (           -- what the user said about the sorting (see feedback.py)
    item_id INTEGER PRIMARY KEY, expect TEXT NOT NULL,   -- action | other: what the e-mail really is
    said TEXT NOT NULL,                                   -- action | important | fyi: what the model claimed
    at TEXT NOT NULL, sender TEXT, recipients TEXT, subject TEXT, body TEXT);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    message_id INTEGER REFERENCES messages(id) ON DELETE SET NULL,
    kind TEXT NOT NULL,                -- action | invite | promise | important | fyi | date
    text TEXT NOT NULL,
    due TEXT,                          -- task deadline / event date
    priority TEXT,                     -- high | normal | low (action, important)
    status TEXT NOT NULL DEFAULT 'open',   -- open | done | dismissed (action, invite)
    status_at TEXT,
    closed_by TEXT,                    -- user | reply | unflag | expired | cancelled
    origin TEXT,                       -- flag = task from a flag in Mail
    replied_at TEXT,                   -- when the reader replied in the thread ("replied – done?")
    noted TEXT,                        -- open | done: how the task is written in the note (see notes)
    snoozed_until TEXT,                -- snoozed until 'YYYY-MM-DDTHH:MM', or 'thread' = until new mail in the thread
    asked_at TEXT,                     -- when the "still valid?" question came (task open for long)
    created_at TEXT,                   -- when the item was created (run_id changes on a new summary)
    kept_at TEXT,                      -- when the user said "still valid" / reopened it / it came back from snooze
    undo TEXT,                         -- state before the user's last change (JSON), for undo
    uid TEXT,                          -- meeting UID of the invite: only a cancellation with the same UID may close it
    quote TEXT);                       -- e-mail sentence the task comes from – verified to really be in the e-mail
"""
# indexes for the per-person view and meeting prep (messages are not deleted, tables grow)
INDEXES = """
CREATE INDEX IF NOT EXISTS items_message ON items(message_id);
CREATE INDEX IF NOT EXISTS messages_address ON messages(address);
CREATE INDEX IF NOT EXISTS messages_conversation ON messages(conversation);
CREATE INDEX IF NOT EXISTS message_people_person ON message_people(person_id);
"""

# Columns added after the first version; an older database gets them on open
ADDED_COLUMNS = (("items", "priority"), ("items", "closed_by"), ("items", "origin"), ("items", "replied_at"),
                 ("items", "noted"), ("items", "snoozed_until"), ("messages", "body"), ("messages", "account"), ("messages", "mailbox"),
                 ("messages", "address"), ("threads", "brief"), ("threads", "brief_at"),
                 ("waiting", "person_id"), ("seen", "link"), ("seen", "sent"), ("items", "asked_at"), ("items", "created_at"),
                 ("waiting", "replied_at"), ("waiting", "judged_at"), ("waiting", "nudged_at"),
                 ("items", "kept_at"), ("items", "undo"), ("items", "uid"), ("items", "quote"),
                 ("messages", "source"))
COLUMN_TYPES = {"person_id": "INTEGER REFERENCES people(id)", "sent": "INTEGER"}  # the rest are TEXT

# format of stored thread summaries; changing the number discards them when the database opens
BRIEFS = "2"
# item kinds the reader is to tick off (they have a status and a checkbox in the note)
CLOSABLE = "('action', 'invite', 'promise')"
# item order: high priority first (ORDER BY)
BY_PRIORITY = "CASE i.priority WHEN 'high' THEN 0 WHEN 'low' THEN 2 ELSE 1 END"


def shown(alias: str = "m") -> str:
    """SQL condition leaving out rows of an account that is off (needs `messages <alias>`). It takes the
    named parameter :off – pass Scope.params()."""
    return f"COALESCE({alias}.account, '') NOT IN (SELECT value FROM json_each(:off))"


SHOWN = shown()
# conversations with a stored message from an account that is off (a subquery; takes :off)
OFF_THREADS = f"SELECT DISTINCT x.conversation FROM messages x WHERE x.conversation IS NOT NULL AND NOT {shown('x')}"


def hidden_accounts(db: sqlite3.Connection, cfg: dict) -> str:
    """JSON list of the stored account names that are off – the :off parameter of SHOWN."""
    from .sources import account_on
    return json.dumps([a for (a,) in db.execute("SELECT DISTINCT account FROM messages WHERE account != ''")
                       if not account_on(cfg, a)], ensure_ascii=False)


class Scope:
    """The database as the reader sees it with the config's account switches. The accounts that are off
    are looked up once, on first use, and then shared by every query of the run or command."""

    def __init__(self, db: sqlite3.Connection, cfg: dict):
        self.db, self.cfg = db, cfg

    @functools.cached_property
    def off(self) -> str:
        return hidden_accounts(self.db, self.cfg)

    def params(self, **values) -> dict:
        """Named query parameters: :off for SHOWN plus `values`."""
        return {"off": self.off, **values}

    def off_threads(self) -> set[int]:
        """Conversations with a stored message from an account that is off."""
        return {c for (c,) in self.db.execute(OFF_THREADS, self.params())}


# day of the run whose note the item belongs to (in queries with `runs r`)
RUN_DAY = "substr(r.at, 1, 10)"


def open_store() -> sqlite3.Connection:
    config.private_dir(config.CONFIG_DIR)
    db = sqlite3.connect(config.db_file(), timeout=30)
    for suffix in ("", "-wal", "-shm"):  # database created earlier with looser permissions
        config.private_file(Path(str(config.db_file()) + suffix))
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("PRAGMA foreign_keys = ON")
    _migrate(db)
    return db


def opened():
    """`with opened() as db:` – database for the block, closed at its end (uncommitted changes are discarded)."""
    return contextlib.closing(open_store())


def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}


def _migrate(db: sqlite3.Connection) -> None:
    """Creates the tables and brings older database layouts up to the current one."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'waiting'").fetchone() \
            and "message_id" not in _columns(db, "waiting"):
        db.execute("DROP TABLE waiting")  # older table layout (one row per message)
    db.executescript(SCHEMA)
    for table, column in ADDED_COLUMNS:
        if column not in _columns(db, table):
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {COLUMN_TYPES.get(column, 'TEXT')}")
            if column == "kept_at":  # what the user manually reopened before stays valid
                with db:
                    db.execute("UPDATE items SET kept_at = status_at WHERE status = 'open' AND closed_by = 'user'")
            if column == "created_at":  # older items get at least the time of the run they are in now
                with db:
                    db.execute("UPDATE items SET created_at = (SELECT at FROM runs WHERE runs.id = items.run_id)")
            if column == "noted":  # existing notes match the database
                with db:
                    db.execute("UPDATE items SET noted = CASE status WHEN 'done' THEN 'done' ELSE 'open' END "
                               f"WHERE kind IN {CLOSABLE} AND status != 'dismissed'")
    db.executescript(INDEXES)
    if not db.execute("SELECT 1 FROM people LIMIT 1").fetchone():
        _people_from_messages(db)
    if not get_meta(db, "orphans_adopted"):
        _adopt_orphans(db)
    if get_meta(db, "briefs") != BRIEFS:  # thread summaries in an older format are made again when the UI asks for them
        with db:
            db.execute("UPDATE threads SET brief = NULL, brief_at = NULL")
            set_meta(db, "briefs", BRIEFS)
    legacy = config.CONFIG_DIR / "state.json"  # state from the version before the database
    if legacy.exists():
        state = json.loads(legacy.read_text())
        with db:
            db.executemany("INSERT OR IGNORE INTO seen VALUES (?)", [(i,) for i in state["seen"]])
            db.execute("INSERT OR IGNORE INTO meta VALUES ('last_run', ?)", (state["last_run"],))
        legacy.unlink()


def _people_from_messages(db: sqlite3.Connection) -> None:
    """Database from before the people table: creates people from senders of stored messages.
    (Recipients of older messages are unknown; they are added from the first run on.)"""
    with db:
        db.execute("INSERT OR IGNORE INTO people (address, name, me) "
                   "SELECT lower(address), max(CASE sent WHEN 0 THEN sender END), max(sent) FROM messages "
                   "WHERE address LIKE '%@%' GROUP BY lower(address)")
        db.execute("INSERT OR IGNORE INTO message_people SELECT m.id, p.id, 'from' FROM messages m "
                   "JOIN people p ON p.address = lower(m.address)")
        known = db.execute("SELECT id, name FROM people WHERE me = 0 AND name IS NOT NULL").fetchall()
        for w in db.execute("SELECT id, recipient FROM waiting WHERE person_id IS NULL").fetchall():
            hits = [p["id"] for p in known if same_person(w["recipient"], p["name"])]
            if len(hits) == 1:  # existing waiting entries: a person is recognised by full name
                db.execute("UPDATE waiting SET person_id = ? WHERE id = ?", (hits[0], w["id"]))


def _adopt_orphans(db: sqlite3.Connection) -> None:
    """An older version also stored items for which the model did not say which e-mail they belong to – they
    could not be opened in Mail then. Each was created in some run: it belongs to the run's received message
    that matches it most in words (on a tie the newest one). Such items are no longer created."""
    with db:
        for item in db.execute("SELECT id, run_id, text FROM items WHERE message_id IS NULL").fetchall():
            words = {w for w in re.findall(r"[^\W\d_]{4,}", item["text"].casefold())}
            messages = db.execute("SELECT id, subject, body, conversation FROM messages WHERE run_id = ? AND sent = 0 "
                                  "ORDER BY received DESC", (item["run_id"],)).fetchall()
            scored = [(sum(w in f"{m['subject']} {m['body'] or ''}".casefold() for w in words), m) for m in messages]
            best = max((score for score, _ in scored), default=0)
            # without a word match only if the whole run is one thread – otherwise it would be a guess
            if best or len({m["conversation"] for m in messages}) == 1:
                target = next(m for score, m in scored if score == best)
                db.execute("UPDATE items SET message_id = ? WHERE id = ?", (target["id"], item["id"]))
        set_meta(db, "orphans_adopted", "1")


def marks(values) -> str:
    """'?,?,?' for SQL `IN (…)`."""
    return ",".join("?" * len(values))


def get_meta(db: sqlite3.Connection, key: str) -> str | None:
    row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(db: sqlite3.Connection, key: str, value: str | None) -> None:
    """Stores a value; None deletes it. The caller holds the transaction."""
    if value is None:
        db.execute("DELETE FROM meta WHERE key = ?", (key,))
    else:
        db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))


def instant(iso: str | None) -> float | None:
    """Stored time as an instant (seconds), so it compares regardless of the time zone it was written in."""
    try:
        return dt.datetime.fromisoformat(iso).timestamp()
    except (TypeError, ValueError):
        return None


def rekey(db: sqlite3.Connection, messages: list[dict]) -> int:
    """Mail gave a known message a different number (index rebuild, move between folders): renumbers it
    on our side too, so items keep leading to the right message. Only a message with the same Message-ID,
    direction, received time and sender, whose old number Mail no longer shows, counts as the same one –
    so another e-mail with a copied Message-ID does not take over its task. Returns how many messages changed."""
    stored: dict[tuple, list] = {}
    for row in db.execute("SELECT link, sent, id, received, address FROM messages WHERE link != ''"):
        stored.setdefault((row["link"], row["sent"]), []).append(row)
    present = {m["id"] for m in messages}
    moves = {}
    for m in messages:
        rows = stored.get((m["link"], int(m["sent"])), [])
        if len(rows) == 1 and rows[0]["id"] != m["id"] and rows[0]["id"] not in present \
                and instant(rows[0]["received"]) == m["received"].timestamp() and (rows[0]["address"] or "") == (m.get("address") or ""):
            moves[rows[0]["id"]] = m["id"]
    if not moves:
        return 0
    with db:
        db.execute("BEGIN")  # deferring foreign key checks works only inside a transaction
        db.execute("PRAGMA defer_foreign_keys = ON")
        park = min(0, db.execute("SELECT COALESCE(min(id), 0) FROM messages").fetchone()[0])
        flagged = get_meta(db, "flagged")
        if flagged:  # the list of flagged messages uses Mail numbers too
            set_meta(db, "flagged", json.dumps(sorted(moves.get(i, i) for i in json.loads(flagged))))
        for old in moves:  # first move all aside, target numbers may cross
            park -= 1
            _renumber(db, old, park)
            moves[old] = (park, moves[old])
        for temp, new in moves.values():
            if db.execute("SELECT 1 FROM messages WHERE id = ?", (new,)).fetchone():
                park -= 1  # number held by another of our messages that Mail no longer has: negative = unknown to Mail
                _renumber(db, new, park)
            _renumber(db, temp, new)
        db.execute("DELETE FROM seen WHERE link IS NULL")  # old numbers without a Message-ID no longer mean anything
    return len(moves)


def _renumber(db: sqlite3.Connection, old: int, new: int) -> None:
    db.execute("UPDATE messages SET id = ? WHERE id = ?", (new, old))
    for table in ("items", "message_people", "waiting"):
        db.execute(f"UPDATE {table} SET message_id = ? WHERE message_id = ?", (new, old))
    db.execute("UPDATE OR REPLACE seen SET id = ? WHERE id = ?", (new, old))


def close_item(db: sqlite3.Connection, item_id: int, closed_by: str, now: dt.datetime) -> None:
    """The task or invitation is settled; `closed_by` says by what (see the schema)."""
    db.execute("UPDATE items SET status = 'done', status_at = ?, closed_by = ?, snoozed_until = NULL WHERE id = ?",
               (now.isoformat(), closed_by, item_id))


# ---- cleanup and backup -----------------------------------------------------

def prune(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> None:
    """Old e-mail texts are removed from the database (summaries, tasks and thread states stay)."""
    days = cfg.get("body_retention_days")
    with db:
        if days is not None:
            # an open task keeps its text while it is open – the reply draft needs it
            db.execute("UPDATE messages SET body = NULL WHERE body IS NOT NULL AND received < ? AND id NOT IN "
                       f"(SELECT message_id FROM items WHERE kind IN {CLOSABLE} AND status = 'open' "
                       "AND message_id IS NOT NULL)", ((now - dt.timedelta(days=days)).isoformat(),))
        db.execute("DELETE FROM jobs WHERE created_at < ?", ((now - dt.timedelta(days=2)).isoformat(),))


def backup(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> Path | None:
    """One database backup per day into ~/.config/mailroom/backups; the last `backup_keep` are kept."""
    keep = cfg.get("backup_keep") or 0
    if not keep:
        return None
    folder = config.backup_dir()
    config.private_dir(folder)
    path = folder / f"mail-{now:%Y-%m-%d}.db"
    if not path.exists():
        tmp = path.with_suffix(f".{os.getpid()}.tmp")  # own file in case two runs back up at once
        tmp.unlink(missing_ok=True)
        with contextlib.closing(sqlite3.connect(tmp)) as copy:
            db.backup(copy)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    for old in backups()[:-keep]:
        old.unlink()
    return path


def backups() -> list[Path]:
    """Daily backups, oldest first."""
    return sorted(config.backup_dir().glob("mail-????-??-??.db"))


def restore(day: str | None = None) -> Path:
    """Restores the database from a backup (no `day` = the newest). Goes through SQLite, not by
    copying the file: next to the live database lies a journal (-wal), which after a plain overwrite would
    replay into the restored database and corrupt it."""
    found = [f for f in backups() if day is None or f.stem[5:] == day]
    if not found:
        raise SystemExit(f"Záloha {day or ''} není v {config.backup_dir()}.".replace("  ", " "))
    # immutable: the backup is a finished file; only so can it be opened without creating a journal next to it
    with contextlib.closing(sqlite3.connect(f"file:{quote(str(found[-1]))}?immutable=1", uri=True)) as source, \
            opened() as db:
        source.backup(db)
    return found[-1]
