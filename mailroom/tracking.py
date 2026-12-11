"""Co se děje samo: odpověď ve vlákně označí úkol jako „odpovězeno“, sundaná vlaječka zavře úkol
z vlaječky, pozvánku zavře odpověď na ni nebo proběhlá schůzka, odložený úkol se vrací
a úkol dlouho bez pohybu se zeptá, jestli ještě platí. (Čekání na odpověď viz waiting.)

Úkol z přehledu sám nemizí: odpověď ho jen označí (zavře ho až uživatel). Co uživatel ručně
vrátil mezi otevřené nebo potvrdil, že platí (kept_at), nezavře ani neoznačí nic, co se
stalo před tím – jen nová událost.
Funkce vracejí dny, jejichž poznámku je potřeba přegenerovat.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3

from . import mailbox
from .store import RUN_DAY, close_item, get_meta, set_meta
from .text import fold, has_passed, thread_title

# předmět odpovědi na pozvánku, jak ji posílá Mail/Outlook
RESPONSE = re.compile(r"^\s*(accepted|declined|tentative|tentatively accepted|přijato|odmítnuto|nezávazně)\s*:", re.I)
# kdy se s položkou naposledy něco stalo: vznikla, změnila stav, uživatel potvrdil, že platí, nebo se vrátila z odkladu
TOUCHED = ("max(COALESCE(i.created_at, r.at), COALESCE(i.status_at, COALESCE(i.created_at, r.at)), "
           "COALESCE(i.kept_at, COALESCE(i.created_at, r.at)))")


# ---- úkoly ------------------------------------------------------------------

def mark_replied(db: sqlite3.Connection, sent: list[dict]) -> set[str]:
    """Odpověděl jste ve vlákně → otevřené úkoly ze starších přijatých zpráv vlákna dostanou
    značku „odpovězeno“. Jestli je tím úkol hotový, rozhoduje uživatel. Odpověď starší než jeho
    „ještě to platí“ (kept_at) se nepočítá – o té už rozhodl."""
    days = set()
    with db:
        for m in sent:
            at = m["received"].isoformat()
            rows = db.execute(
                f"SELECT i.id, {RUN_DAY} FROM items i JOIN runs r ON r.id = i.run_id "
                "JOIN messages s ON s.id = i.message_id WHERE i.kind = 'action' AND i.status = 'open' "
                "AND s.conversation = ? AND s.sent = 0 AND s.received < ? "
                "AND (i.kept_at IS NULL OR i.kept_at < ?) AND (i.replied_at IS NULL OR i.replied_at < ?)",
                (m["conversation"], at, at, at)).fetchall()
            for item_id, day in rows:
                days.add(day)
                db.execute("UPDATE items SET replied_at = ? WHERE id = ?", (at, item_id))
    return days


def _flagged_before(db: sqlite3.Connection) -> set[int] | None:
    """Zprávy, které měly vlaječku při minulém běhu; None = ještě se to nesledovalo."""
    before = get_meta(db, "flagged")
    return set(json.loads(before)) if before else None


def pick_flagged(db: sqlite3.Connection, flagged: list[dict], skip: set[int]) -> list[dict]:
    """Zprávy s vlaječkou, které potřebují nový úkol a musí proto projít modelem. `skip` = zprávy,
    které se zpracují tak jako tak.

    Rozhoduje, komu vlaječka od minulého běhu přibyla: taková zpráva bez úkolu dostane úkol,
    jeden na vlákno a jen když vlákno otevřený úkol z vlaječky nemá. Při prvním běhu se berou
    všechny zprávy s vlaječkou – nejnovější z vlákna, které úkol z vlaječky ještě nemělo."""
    known = _flagged_before(db)
    have = {r[0] for r in db.execute("SELECT message_id FROM items WHERE kind = 'action'")}
    busy = {r[0] for r in db.execute(
        "SELECT m.conversation FROM items i JOIN messages m ON m.id = i.message_id WHERE i.origin = 'flag' "
        + ("AND i.status = 'open'" if known is not None else ""))}
    picked = []
    for m in sorted(flagged, key=lambda m: m["received"], reverse=True):
        if m["id"] in skip or m["id"] in have or m["id"] in (known or ()) or m["conversation"] in busy:
            continue
        busy.add(m["conversation"])
        picked.append(m)
    return picked


def reopen_flagged(db: sqlite3.Connection, flagged: list[dict], now: dt.datetime) -> set[str]:
    """Vlaječka se na zprávu vrátila → její zavřený úkol je zase otevřený (a co o něm uživatel
    řekl dřív, už neplatí). Nová vlaječka ve vlákně zároveň budí jeho odložený úkol z vlaječky,
    jinak by o sobě nedala vědět vůbec."""
    known = _flagged_before(db)
    if known is None:
        return set()
    new = [m for m in flagged if m["id"] not in known]
    ids, threads = [m["id"] for m in new], [m["conversation"] for m in new]
    back = db.execute(
        f"SELECT i.id, {RUN_DAY} AS day FROM items i JOIN runs r ON r.id = i.run_id WHERE i.kind = 'action' "
        f"AND i.status != 'open' AND i.message_id IN ({','.join('?' * len(ids))})", ids).fetchall()
    asleep = db.execute(
        f"SELECT i.id, {RUN_DAY} AS day FROM items i JOIN runs r ON r.id = i.run_id "
        "JOIN messages m ON m.id = i.message_id WHERE i.origin = 'flag' AND i.status = 'open' "
        f"AND i.snoozed_until IS NOT NULL AND m.conversation IN ({','.join('?' * len(threads))})", threads).fetchall()
    with db:
        for r in back:
            db.execute("UPDATE items SET status = 'open', status_at = ?, closed_by = NULL, replied_at = NULL, "
                       "snoozed_until = NULL, kept_at = NULL, origin = 'flag' WHERE id = ?", (now.isoformat(), r["id"]))
            db.execute("DELETE FROM feedback WHERE item_id = ?", (r["id"],))
        for r in asleep:
            db.execute("UPDATE items SET snoozed_until = ? WHERE id = ?", (WAKE_NOW, r["id"]))
    return {r["day"] for r in back + asleep}


def remember_flagged(db: sqlite3.Connection, cfg: dict, flagged: list[dict]) -> None:
    """Zapamatuje, které zprávy mají vlaječku teď – i ty, které běh zrovna nepřečetl (jiná složka,
    nestažený soubor), ale index Mailu u nich vlaječku pořád vede. Volající drží transakci."""
    current = {m["id"] for m in flagged}
    elsewhere = sorted((_flagged_before(db) or set()) - current)
    current |= {rowid for rowid, flag in mailbox.flag_states(cfg, elsewhere).items() if flag}
    set_meta(db, "flagged", json.dumps(sorted(current)))


def close_unflagged(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> set[str]:
    """Úkol vzniklý z vlaječky se zavře, když vlaječku v Mailu sundáte – tedy když ji zpráva při
    minulém běhu měla a index Mailu teď říká, že ji nemá. Zpráva přesunutá jinam vlaječku pořád
    má, zpráva, kterou index zrovna nezná, nic nezavírá, a úkol, který jste si po sundání
    vlaječky sami vrátili, se nezavře znovu."""
    known = _flagged_before(db) or set()
    rows = [r for r in db.execute(
        f"SELECT i.id, i.message_id, m.received, {RUN_DAY} AS day FROM items i JOIN runs r ON r.id = i.run_id "
        "JOIN messages m ON m.id = i.message_id "
        "WHERE i.kind = 'action' AND i.status = 'open' AND i.origin = 'flag'").fetchall() if r["message_id"] in known]
    flags = mailbox.flag_states(cfg, {r["message_id"]: int(dt.datetime.fromisoformat(r["received"]).timestamp())
                                      for r in rows})
    days = set()
    with db:
        for r in rows:
            if flags.get(r["message_id"]) is False:
                days.add(r["day"])
                close_item(db, r["id"], "unflag", now)
    return days


# ---- odložené úkoly ---------------------------------------------------------

WAKE_NOW = "1970-01-01T00:00"  # odklad, který už vypršel: wake() ho při nejbližším běhu zruší a ohlásí


def wake(db: sqlite3.Connection, now: dt.datetime) -> list[sqlite3.Row]:
    """Úkoly odložené do určité chvíle, která už nastala, se vracejí mezi otevřené. Vrací je
    (id, text, sender, link, day), aby na ně šlo upozornit a přegenerovat poznámku."""
    rows = db.execute(
        f"SELECT i.id, i.text, m.sender, m.link, {RUN_DAY} AS day FROM items i JOIN runs r ON r.id = i.run_id "
        "LEFT JOIN messages m ON m.id = i.message_id WHERE i.status = 'open' AND i.snoozed_until IS NOT NULL "
        "AND i.snoozed_until != 'thread' AND i.snoozed_until <= ?", (f"{now:%Y-%m-%dT%H:%M}",)).fetchall()
    with db:  # návrat z odkladu je pohyb: otázka „ještě to platí?“ se počítá až od něj
        for r in rows:
            db.execute("UPDATE items SET snoozed_until = NULL, kept_at = ? WHERE id = ?", (now.isoformat(), r["id"]))
    return rows


def wake_threads(db: sqlite3.Connection, conversations: set[int]) -> None:
    """Do vlákna přišla nová zpráva → úkoly odložené „než se ve vlákně něco stane“ jsou na řadě:
    probudí je (a upozorní na ně) nejbližší wake(). Volající drží transakci."""
    if conversations:
        db.execute(
            "UPDATE items SET snoozed_until = ? WHERE snoozed_until = 'thread' AND message_id IN "
            f"(SELECT id FROM messages WHERE conversation IN ({','.join('?' * len(conversations))}))",
            [WAKE_NOW, *sorted(conversations)])


# ---- pozvánky ---------------------------------------------------------------

def close_invites(db: sqlite3.Connection, sent: list[dict], now: dt.datetime) -> set[str]:
    """Pozvánka přestává čekat, když na ni odešla odpověď (Accepted:/Declined:/Tentative:), nebo
    když schůzka proběhla. Jedna odpověď patří jedné pozvánce: té ze stejného vlákna, jinak
    nejnovější starší pozvánce téhož názvu od člověka, kterému odpověď jde. Pozvánku, kterou
    jste si sami vrátili (kept_at), zavře jen odpověď odeslaná až potom."""
    invites = db.execute(
        f"SELECT i.id, i.due, i.kept_at, {RUN_DAY} AS day, m.subject, m.received, m.conversation, m.address "
        "FROM items i JOIN runs r ON r.id = i.run_id JOIN messages m ON m.id = i.message_id "
        "WHERE i.kind = 'invite' AND i.status = 'open'").fetchall()
    closing = {r["id"]: "expired" for r in invites if has_passed(r["due"], now) and not r["kept_at"]}
    for m in sorted((m for m in sent if RESPONSE.match(m["subject"])), key=lambda m: m["received"]):
        at, title = m["received"].isoformat(), fold(thread_title(m["subject"]))
        to = {address for _, address in m.get("people", {}).get("to", [])}
        answered = [r for r in invites if r["id"] not in closing and max(r["received"], r["kept_at"] or "") < at
                    and fold(thread_title(r["subject"])) == title]
        same_thread = [r for r in answered if r["conversation"] == m["conversation"]]
        organiser = sorted((r for r in answered if r["address"] in to), key=lambda r: r["received"])
        for r in same_thread or organiser[-1:]:
            closing[r["id"]] = "reply"
    with db:
        for item_id, reason in closing.items():
            close_item(db, item_id, reason, now)
    return {r["day"] for r in invites if r["id"] in closing}


def cancel_invites(db: sqlite3.Connection, m: dict, now: dt.datetime) -> set[str]:
    """Organizátor schůzku zrušil → jeho starší otevřená pozvánka téhož názvu se zavírá (novou
    pozvánku po zrušení ne, a ne tu, kterou jste si po zrušení sami vrátili). Odesílatele lze
    podvrhnout, proto pozvánku se známým UID zavře jen zrušení s týmž UID; podle vlákna a adresy
    jen starší pozvánky, u kterých UID uložené není. Volající drží transakci."""
    at = m["received"].isoformat()
    uid = (m.get("invite") or {}).get("uid")
    rows = db.execute(
        f"SELECT i.id, {RUN_DAY} AS day FROM items i JOIN runs r ON r.id = i.run_id "
        "JOIN messages s ON s.id = i.message_id WHERE i.kind = 'invite' AND i.status = 'open' "
        "AND (i.kept_at IS NULL OR i.kept_at < ?) AND i.text = ? AND s.received < ? "
        "AND (i.uid = ? OR (i.uid IS NULL AND (s.conversation = ? OR s.address = ?)))",
        (at, thread_title(m["subject"]), at, uid, m["conversation"], m.get("address") or "")).fetchall()
    for r in rows:
        close_item(db, r["id"], "cancelled", now)
    return {r["day"] for r in rows}


# ---- úkoly dlouho bez pohybu --------------------------------------------------

def stale_tasks(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> list[sqlite3.Row]:
    """Otevřené úkoly, se kterými se `stale_days` nic nestalo a ještě se na ně nikdo nezeptal.
    Označí je jako dotázané a vrátí je. („Still open“ úkolu obnoví datum poslední změny.)"""
    limit = (now - dt.timedelta(days=cfg["stale_days"])).isoformat()
    rows = db.execute(
        "SELECT i.id, i.text, m.sender FROM items i JOIN runs r ON r.id = i.run_id "
        "LEFT JOIN messages m ON m.id = i.message_id WHERE i.kind = 'action' AND i.status = 'open' "
        f"AND i.snoozed_until IS NULL AND {TOUCHED} <= ? AND (i.asked_at IS NULL OR i.asked_at < {TOUCHED})",
        (limit,)).fetchall()
    with db:
        for r in rows:
            db.execute("UPDATE items SET asked_at = ? WHERE id = ?", (now.isoformat(), r["id"]))
    return rows
