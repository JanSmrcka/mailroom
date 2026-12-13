"""Úložiště (SQLite) – zdroj pravdy: schéma, migrace, úklid a záloha.

Úkol (items.kind = action/invite) z databáze nikdy nemizí sám; jen mění stav.
"""

from __future__ import annotations

import contextlib
import datetime as dt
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
CREATE TABLE IF NOT EXISTS seen (              -- zprávy, které už běh viděl (i ty, co se neukládaly)
    id INTEGER PRIMARY KEY, link TEXT, sent INTEGER);  -- link = message://<Message-ID>
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, since TEXT NOT NULL, model TEXT);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,            -- ROWID zprávy v indexu Mailu
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    sent INTEGER NOT NULL, conversation INTEGER, received TEXT NOT NULL,
    sender TEXT, subject TEXT, link TEXT,
    body TEXT, account TEXT, mailbox TEXT,      -- pro koncept odpovědi (bez přístupu k Mailu)
    source TEXT,                                -- odkud zpráva je (sources: apple_mail …)
    address TEXT);                              -- adresa odesílatele (pravidla, schůzky)
CREATE TABLE IF NOT EXISTS threads (            -- průběžný stav konverzace + shrnutí na vyžádání
    conversation INTEGER PRIMARY KEY, title TEXT, state TEXT, updated_at TEXT, brief TEXT, brief_at TEXT);
CREATE TABLE IF NOT EXISTS rules (              -- pravidla jedním klikem
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,   -- thread | sender
    key TEXT NOT NULL, effect TEXT NOT NULL,                    -- fyi | high
    label TEXT, created_at TEXT, UNIQUE(kind, key));
CREATE TABLE IF NOT EXISTS jobs (               -- úlohy z UI pro agenta (má přístup k Mailu)
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, arg TEXT,
    status TEXT NOT NULL, result TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS meetings (           -- nadcházející schůzky z Kalendáře
    key TEXT PRIMARY KEY, title TEXT, start TEXT, attendees TEXT, notified INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS people (             -- člověk = e-mailová adresa
    id INTEGER PRIMARY KEY AUTOINCREMENT, address TEXT NOT NULL UNIQUE, name TEXT,
    me INTEGER NOT NULL DEFAULT 0);             -- 1 = adresa čtenáře (odesílatel odeslané pošty)
CREATE TABLE IF NOT EXISTS message_people (     -- kdo zprávu psal a komu šla
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES people(id),
    role TEXT NOT NULL,                         -- from | to | cc
    PRIMARY KEY (message_id, person_id, role));
CREATE TABLE IF NOT EXISTS waiting (            -- co čtenář po kom chce (z odeslané pošty)
    id INTEGER PRIMARY KEY AUTOINCREMENT, message_id INTEGER, conversation INTEGER, sent_at TEXT,
    recipient TEXT, subject TEXT, question TEXT, link TEXT,
    status TEXT NOT NULL DEFAULT 'open',        -- open | answered | dismissed
    person_id INTEGER REFERENCES people(id),    -- na koho se čeká; NULL = nešlo určit (jen jméno)
    replied_at TEXT,                            -- ten člověk napsal, ale na otázku neodpověděl
    judged_at TEXT,                             -- čas jeho poslední zprávy, kterou model posoudil
    nudged_at TEXT);                            -- kdy přišlo upozornění, že odpověď dlouho nejde
CREATE TABLE IF NOT EXISTS feedback (           -- co uživatel řekl o třídění (viz feedback.py)
    item_id INTEGER PRIMARY KEY, expect TEXT NOT NULL,   -- action | other: co ten e-mail opravdu je
    said TEXT NOT NULL,                                   -- action | important | fyi: co tvrdil model
    at TEXT NOT NULL, sender TEXT, recipients TEXT, subject TEXT, body TEXT);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    message_id INTEGER REFERENCES messages(id) ON DELETE SET NULL,
    kind TEXT NOT NULL,                -- action | invite | promise | important | fyi | date
    text TEXT NOT NULL,
    due TEXT,                          -- termín úkolu / datum události
    priority TEXT,                     -- high | normal | low (action, important)
    status TEXT NOT NULL DEFAULT 'open',   -- open | done | dismissed (action, invite)
    status_at TEXT,
    closed_by TEXT,                    -- user | reply | unflag | expired | cancelled
    origin TEXT,                       -- flag = úkol z vlaječky v Mailu
    replied_at TEXT,                   -- kdy čtenář ve vlákně odpověděl („odpovězeno – hotovo?“)
    noted TEXT,                        -- open | done: jak je úkol zapsaný v poznámce (viz notes)
    snoozed_until TEXT,                -- odloženo do 'YYYY-MM-DDTHH:MM', nebo 'thread' = než ve vlákně něco přijde
    asked_at TEXT,                     -- kdy přišla otázka „ještě to platí?“ (úkol dlouho otevřený)
    created_at TEXT,                   -- kdy položka vznikla (run_id se při novém shrnutí zprávy mění)
    kept_at TEXT,                      -- kdy uživatel řekl „ještě to platí“ / vrátil ji / vrátila se z odkladu
    undo TEXT,                         -- stav před poslední změnou uživatelem (JSON), pro vzetí zpět
    uid TEXT,                          -- UID schůzky z pozvánky (invite): zrušit ji smí jen zrušení s týmž UID
    quote TEXT);                       -- věta e-mailu, ze které úkol je – ověřená, že v e-mailu opravdu stojí
"""
# indexy pro pohled po lidech a přípravu schůzky (zprávy se nemažou, tabulky rostou)
INDEXES = """
CREATE INDEX IF NOT EXISTS items_message ON items(message_id);
CREATE INDEX IF NOT EXISTS messages_address ON messages(address);
CREATE INDEX IF NOT EXISTS messages_conversation ON messages(conversation);
CREATE INDEX IF NOT EXISTS message_people_person ON message_people(person_id);
"""

# Sloupce přidané po první verzi; starší databáze je dostane při otevření
ADDED_COLUMNS = (("items", "priority"), ("items", "closed_by"), ("items", "origin"), ("items", "replied_at"),
                 ("items", "noted"), ("items", "snoozed_until"), ("messages", "body"), ("messages", "account"), ("messages", "mailbox"),
                 ("messages", "address"), ("threads", "brief"), ("threads", "brief_at"),
                 ("waiting", "person_id"), ("seen", "link"), ("seen", "sent"), ("items", "asked_at"), ("items", "created_at"),
                 ("waiting", "replied_at"), ("waiting", "judged_at"), ("waiting", "nudged_at"),
                 ("items", "kept_at"), ("items", "undo"), ("items", "uid"), ("items", "quote"),
                 ("messages", "source"))
COLUMN_TYPES = {"person_id": "INTEGER REFERENCES people(id)", "sent": "INTEGER"}  # ostatní jsou TEXT

# podoba uložených shrnutí vláken; změna čísla je při otevření databáze zahodí
BRIEFS = "2"
# druhy položek, které má čtenář odškrtnout (mají stav a zaškrtávátko v poznámce)
CLOSABLE = "('action', 'invite', 'promise')"
# řazení položek: vysoká priorita první (ORDER BY)
BY_PRIORITY = "CASE i.priority WHEN 'high' THEN 0 WHEN 'low' THEN 2 ELSE 1 END"
# den běhu, do jehož poznámky položka patří (v dotazech s `runs r`)
RUN_DAY = "substr(r.at, 1, 10)"


def open_store() -> sqlite3.Connection:
    config.private_dir(config.CONFIG_DIR)
    db = sqlite3.connect(config.db_file(), timeout=30)
    for suffix in ("", "-wal", "-shm"):  # databáze založená dřív s volnějšími právy
        config.private_file(Path(str(config.db_file()) + suffix))
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("PRAGMA foreign_keys = ON")
    _migrate(db)
    return db


def opened():
    """`with opened() as db:` – databáze na dobu bloku, na konci se zavře (nepotvrzené změny zahodí)."""
    return contextlib.closing(open_store())


def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}


def _migrate(db: sqlite3.Connection) -> None:
    """Založí tabulky a dotáhne starší podoby databáze na dnešní."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'waiting'").fetchone() \
            and "message_id" not in _columns(db, "waiting"):
        db.execute("DROP TABLE waiting")  # starší podoba tabulky (jeden řádek na zprávu)
    db.executescript(SCHEMA)
    for table, column in ADDED_COLUMNS:
        if column not in _columns(db, table):
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {COLUMN_TYPES.get(column, 'TEXT')}")
            if column == "kept_at":  # co uživatel dřív ručně vrátil mezi otevřené, platí dál
                with db:
                    db.execute("UPDATE items SET kept_at = status_at WHERE status = 'open' AND closed_by = 'user'")
            if column == "created_at":  # u starších položek aspoň čas běhu, ve kterém teď jsou
                with db:
                    db.execute("UPDATE items SET created_at = (SELECT at FROM runs WHERE runs.id = items.run_id)")
            if column == "noted":  # dosavadní poznámky odpovídají databázi
                with db:
                    db.execute("UPDATE items SET noted = CASE status WHEN 'done' THEN 'done' ELSE 'open' END "
                               f"WHERE kind IN {CLOSABLE} AND status != 'dismissed'")
    db.executescript(INDEXES)
    if not db.execute("SELECT 1 FROM people LIMIT 1").fetchone():
        _people_from_messages(db)
    if not get_meta(db, "orphans_adopted"):
        _adopt_orphans(db)
    if get_meta(db, "briefs") != BRIEFS:  # shrnutí vláken ve starší podobě se vyrobí znovu, až si o ně UI řekne
        with db:
            db.execute("UPDATE threads SET brief = NULL, brief_at = NULL")
            set_meta(db, "briefs", BRIEFS)
    legacy = config.CONFIG_DIR / "state.json"  # stav z verze před databází
    if legacy.exists():
        state = json.loads(legacy.read_text())
        with db:
            db.executemany("INSERT OR IGNORE INTO seen VALUES (?)", [(i,) for i in state["seen"]])
            db.execute("INSERT OR IGNORE INTO meta VALUES ('last_run', ?)", (state["last_run"],))
        legacy.unlink()


def _people_from_messages(db: sqlite3.Connection) -> None:
    """Databáze z doby před tabulkou people: lidi založí z odesílatelů uložených zpráv.
    (Adresáty starších zpráv neznáme; přibývají od prvního běhu dál.)"""
    with db:
        db.execute("INSERT OR IGNORE INTO people (address, name, me) "
                   "SELECT lower(address), max(CASE sent WHEN 0 THEN sender END), max(sent) FROM messages "
                   "WHERE address LIKE '%@%' GROUP BY lower(address)")
        db.execute("INSERT OR IGNORE INTO message_people SELECT m.id, p.id, 'from' FROM messages m "
                   "JOIN people p ON p.address = lower(m.address)")
        known = db.execute("SELECT id, name FROM people WHERE me = 0 AND name IS NOT NULL").fetchall()
        for w in db.execute("SELECT id, recipient FROM waiting WHERE person_id IS NULL").fetchall():
            hits = [p["id"] for p in known if same_person(w["recipient"], p["name"])]
            if len(hits) == 1:  # dosavadní čekání: člověk se pozná podle celého jména
                db.execute("UPDATE waiting SET person_id = ? WHERE id = ?", (hits[0], w["id"]))


def _adopt_orphans(db: sqlite3.Connection) -> None:
    """Starší verze ukládala i položky, u kterých model neřekl, ke kterému e-mailu patří – nešly
    pak otevřít v Mailu. Každá vznikla v nějakém běhu: patří jeho přijaté zprávě, která se
    s ní slovy shoduje nejvíc (při shodě té nejnovější). Dnes takové položky nevznikají."""
    with db:
        for item in db.execute("SELECT id, run_id, text FROM items WHERE message_id IS NULL").fetchall():
            words = {w for w in re.findall(r"[^\W\d_]{4,}", item["text"].casefold())}
            messages = db.execute("SELECT id, subject, body, conversation FROM messages WHERE run_id = ? AND sent = 0 "
                                  "ORDER BY received DESC", (item["run_id"],)).fetchall()
            scored = [(sum(w in f"{m['subject']} {m['body'] or ''}".casefold() for w in words), m) for m in messages]
            best = max((score for score, _ in scored), default=0)
            # bez shody slov jen tehdy, když jde celý běh o jedno vlákno – jinak by to byl tip
            if best or len({m["conversation"] for m in messages}) == 1:
                target = next(m for score, m in scored if score == best)
                db.execute("UPDATE items SET message_id = ? WHERE id = ?", (target["id"], item["id"]))
        set_meta(db, "orphans_adopted", "1")


def marks(values) -> str:
    """'?,?,?' pro SQL `IN (…)`."""
    return ",".join("?" * len(values))


def get_meta(db: sqlite3.Connection, key: str) -> str | None:
    row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(db: sqlite3.Connection, key: str, value: str | None) -> None:
    """Uloží hodnotu; None ji smaže. Volající drží transakci."""
    if value is None:
        db.execute("DELETE FROM meta WHERE key = ?", (key,))
    else:
        db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))


def instant(iso: str | None) -> float | None:
    """Uložený čas jako okamžik (sekundy), ať se dá porovnat bez ohledu na časové pásmo zápisu."""
    try:
        return dt.datetime.fromisoformat(iso).timestamp()
    except (TypeError, ValueError):
        return None


def rekey(db: sqlite3.Connection, messages: list[dict]) -> int:
    """Mail dal známé zprávě jiné číslo (přestavba indexu, přesun mezi složkami): přepíše ho
    i u nás, aby položky dál vedly na správnou zprávu. Za tutéž zprávu se bere jen ta se stejným
    Message-ID, směrem, časem přijetí i odesílatelem, jejíž staré číslo už v Mailu není vidět –
    cizí e-mail s okopírovaným Message-ID tak cizí úkol nepřevezme. Vrací, kolika zpráv se to týkalo."""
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
        db.execute("BEGIN")  # odklad kontroly cizích klíčů platí jen uvnitř transakce
        db.execute("PRAGMA defer_foreign_keys = ON")
        park = min(0, db.execute("SELECT COALESCE(min(id), 0) FROM messages").fetchone()[0])
        flagged = get_meta(db, "flagged")
        if flagged:  # i seznam zpráv s vlaječkou je v číslech Mailu
            set_meta(db, "flagged", json.dumps(sorted(moves.get(i, i) for i in json.loads(flagged))))
        for old in moves:  # napřed všechny stranou, cílová čísla se mohou křížit
            park -= 1
            _renumber(db, old, park)
            moves[old] = (park, moves[old])
        for temp, new in moves.values():
            if db.execute("SELECT 1 FROM messages WHERE id = ?", (new,)).fetchone():
                park -= 1  # číslo drží jiná naše zpráva, která ho už v Mailu nemá: záporné = neznámé Mailu
                _renumber(db, new, park)
            _renumber(db, temp, new)
        db.execute("DELETE FROM seen WHERE link IS NULL")  # stará čísla bez Message-ID už nic neznamenají
    return len(moves)


def _renumber(db: sqlite3.Connection, old: int, new: int) -> None:
    db.execute("UPDATE messages SET id = ? WHERE id = ?", (new, old))
    for table in ("items", "message_people", "waiting"):
        db.execute(f"UPDATE {table} SET message_id = ? WHERE message_id = ?", (new, old))
    db.execute("UPDATE OR REPLACE seen SET id = ? WHERE id = ?", (new, old))


def close_item(db: sqlite3.Connection, item_id: int, closed_by: str, now: dt.datetime) -> None:
    """Úkol nebo pozvánka je vyřízená; `closed_by` říká čím (viz schéma)."""
    db.execute("UPDATE items SET status = 'done', status_at = ?, closed_by = ?, snoozed_until = NULL WHERE id = ?",
               (now.isoformat(), closed_by, item_id))


# ---- úklid a záloha ---------------------------------------------------------

def prune(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> None:
    """Staré texty e-mailů z databáze mizí (shrnutí, úkoly a stavy vláken zůstávají)."""
    days = cfg.get("body_retention_days")
    with db:
        if days is not None:
            # k otevřenému úkolu text zůstává, dokud je otevřený – potřebuje ho koncept odpovědi
            db.execute("UPDATE messages SET body = NULL WHERE body IS NOT NULL AND received < ? AND id NOT IN "
                       f"(SELECT message_id FROM items WHERE kind IN {CLOSABLE} AND status = 'open' "
                       "AND message_id IS NOT NULL)", ((now - dt.timedelta(days=days)).isoformat(),))
        db.execute("DELETE FROM jobs WHERE created_at < ?", ((now - dt.timedelta(days=2)).isoformat(),))


def backup(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> Path | None:
    """Jedna záloha databáze denně do ~/.config/mailroom/backups, drží se posledních `backup_keep`."""
    keep = cfg.get("backup_keep") or 0
    if not keep:
        return None
    folder = config.backup_dir()
    config.private_dir(folder)
    path = folder / f"mail-{now:%Y-%m-%d}.db"
    if not path.exists():
        tmp = path.with_suffix(f".{os.getpid()}.tmp")  # vlastní soubor, kdyby zálohovaly dva běhy naráz
        tmp.unlink(missing_ok=True)
        with contextlib.closing(sqlite3.connect(tmp)) as copy:
            db.backup(copy)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    for old in backups()[:-keep]:
        old.unlink()
    return path


def backups() -> list[Path]:
    """Denní zálohy, nejstarší první."""
    return sorted(config.backup_dir().glob("mail-????-??-??.db"))


def restore(day: str | None = None) -> Path:
    """Vrátí databázi do stavu ze zálohy (bez `day` z nejnovější). Jde přes SQLite, ne kopírováním
    souboru: vedle živé databáze leží žurnál (-wal), který by se po prostém přepsání přehrál
    do obnovené databáze a poškodil ji."""
    found = [f for f in backups() if day is None or f.stem[5:] == day]
    if not found:
        raise SystemExit(f"Záloha {day or ''} není v {config.backup_dir()}.".replace("  ", " "))
    # immutable: záloha je hotový soubor; jen tak jde otevřít bez zakládání žurnálu vedle ní
    with contextlib.closing(sqlite3.connect(f"file:{quote(str(found[-1]))}?immutable=1", uri=True)) as source, \
            opened() as db:
        source.backup(db)
    return found[-1]
