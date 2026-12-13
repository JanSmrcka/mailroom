"""Bringing an older database up to the current layout: new tables and columns, data moved from older
versions. Runs on every open (store.open_store); each step does nothing when there is nothing to do.
A new column goes into ADDED_COLUMNS."""

from __future__ import annotations

import json
import re
import sqlite3

from . import config
from .people import same_person
from .store import CLOSABLE, INDEXES, SCHEMA, get_meta, set_meta

# Columns added after the first version; an older database gets them on open
ADDED_COLUMNS = (("items", "priority"), ("items", "closed_by"), ("items", "origin"), ("items", "replied_at"),
                 ("items", "noted"), ("items", "snoozed_until"), ("messages", "body"), ("messages", "account"),
                 ("messages", "mailbox"), ("messages", "address"), ("threads", "brief"), ("threads", "brief_at"),
                 ("waiting", "person_id"), ("seen", "link"), ("seen", "sent"), ("items", "asked_at"),
                 ("items", "created_at"), ("waiting", "replied_at"), ("waiting", "judged_at"), ("waiting", "nudged_at"),
                 ("items", "kept_at"), ("items", "undo"), ("items", "uid"), ("items", "quote"),
                 ("messages", "source"))
COLUMN_TYPES = {"person_id": "INTEGER REFERENCES people(id)", "sent": "INTEGER"}  # the rest are TEXT

# format of stored thread summaries; changing the number discards them when the database opens
BRIEFS = "2"


def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}


def migrate(db: sqlite3.Connection) -> None:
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
    if get_meta(db, "briefs") != BRIEFS:  # summaries in an older format are made again when the UI asks for them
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
