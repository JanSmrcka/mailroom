"""Co běh najde v Mailu: které zprávy jsou nové a mají jít modelu."""

from __future__ import annotations

import datetime as dt
import sqlite3
from dataclasses import dataclass

from . import mailbox, notifications, store, tracking

SENT_DAYS = 14        # jak daleko zpět se čte odeslaná pošta (kontext, čekání na odpověď)
FLAG_DAYS = 60        # jak staré zprávy s vlaječkou se ještě berou jako úkol
FIRST_RUN_HOURS = 24  # první běh: starší pošta se bere jako vyřízená
CATCHUP_DAYS = 30     # po dlouhé pauze se dohání nejvýš tolik dní; starší pošta se přeskočí
OVERLAP = dt.timedelta(hours=1)  # o kolik se okno po pauze překrývá s minulým během
PATIENCE = dt.timedelta(minutes=30)  # jak dlouho čekat na soubor zprávy, kterou index už zná


@dataclass
class Intake:
    """Co běh našel v Mailu."""
    since: dt.datetime        # od kdy se bere pošta jako nová
    window: list[dict]        # všechny přijaté zprávy v prohledaném okně
    messages: list[dict]      # z nich nové (ještě neshrnuté)
    sent_window: list[dict]   # odeslané za SENT_DAYS
    sent_new: list[dict]      # z nich nové od posledního běhu (sliby, odpovědi)
    sent: list[dict]          # odeslané, které jdou modelu: nové + kontext k novým zprávám
    flagged: list[dict]       # zprávy s vlaječkou za FLAG_DAYS
    flag_new: list[dict]      # z nich ty, které ještě potřebují úkol
    flag_since: dt.datetime
    batch: list[dict]         # co jde modelu, nejnovější první
    rowid: int                # kam až Mail došel s ukládáním zpráv, když se běh díval
    state: str = ""           # otisk stavu Mailu v tu chvíli (viz mailbox.signature)
    epoch: dt.datetime | None = None   # od kdy pošta do přehledu patří (první běh); starší je vyřízená
    pending: bool = False     # index zná novou zprávu, jejíž soubor Mail ještě nestáhl


def collect(db: sqlite3.Connection, cfg: dict, now: dt.datetime, hours: float | None,
            readonly: bool = False) -> Intake:
    """Vybere z Mailu, co je potřeba zpracovat.

    Nová je zpráva, kterou databáze ještě nezná. Pozná se podle Message-ID (a směru: přijatá /
    odeslaná), takže přesun do jiné složky ani přestavba indexu Mailu nic nezdvojí; ID z indexu
    rozhoduje jen u zpráv bez Message-ID. Okno, ve kterém se hledá, sahá `lookback_hours` zpět
    a po delší pauze až k minulému běhu; pošta z doby před prvním během se nebere nikdy.
    --hours a první běh jdou podle času. `readonly` = nic nezapisovat (--dry-run)."""
    lookback = now - dt.timedelta(hours=cfg["lookback_hours"])
    state, rowid = mailbox.signature(cfg), mailbox.newest_rowid(cfg)
    last_run = store.get_meta(db, "last_run")
    last = dt.datetime.fromisoformat(last_run) if last_run else None
    epoch = _epoch(db)
    by_time = bool(hours) or not last
    if hours:
        since = now - dt.timedelta(hours=hours)
    else:
        since = last or now - dt.timedelta(hours=FIRST_RUN_HOURS)
    start = since if hours and last else min(since, lookback, _backlog_start(db, cfg, now, last, epoch))

    missing: list[int] = []
    window = mailbox.fetch_messages(cfg, start, missing=missing)
    sent_window = (mailbox.fetch_messages(cfg, min(start, now - dt.timedelta(days=SENT_DAYS)), sent=True,
                                          missing=missing) if cfg["include_sent"] else [])
    flag_since = now - dt.timedelta(days=FLAG_DAYS)
    flagged = [] if hours else mailbox.fetch_messages(cfg, flag_since, flagged=True, missing=missing)
    if not readonly:
        store.rekey(db, window + sent_window + flagged)

    # Známá je zpráva se stejným Message-ID, směrem i časem přijetí. Jiný čas = jiná zpráva, která si
    # Message-ID jen okopírovala (nesmí tím umlčet sebe ani převzít cizí místo).
    stored: dict[tuple, set] = {}
    for link, sent, received in db.execute("SELECT link, sent, received FROM messages WHERE link != ''"):
        stored.setdefault((link, sent), set()).add(store.instant(received))  # okamžik, ne zápis: pásmo se může změnit
    seen_links = {(r[0], r[1]) for r in db.execute("SELECT link, sent FROM seen WHERE link != ''")} - set(stored)
    by_id = {r[0] for r in db.execute("SELECT id FROM messages UNION SELECT id FROM seen")}
    legacy = {r[0] for r in db.execute("SELECT id FROM seen WHERE link IS NULL")}  # z doby před Message-ID

    def fresh(m: dict) -> bool:
        if by_time:
            return m["received"] >= since
        if (epoch and m["received"] < epoch) or m["id"] in legacy:
            return False
        if not m["link"]:
            return m["id"] not in by_id
        key = (m["link"], int(m["sent"]))
        return m["received"].timestamp() not in stored.get(key, ()) and key not in seen_links

    messages = [m for m in window if fresh(m)]
    # Odeslané: nové (na co čekám, na co jsem odpověděl) + cokoli ve vláknech nových zpráv (kontext)
    threads = {m["conversation"] for m in messages}
    sent_new = [m for m in sent_window if fresh(m)]
    for m in sent_new:
        m["new"] = True  # právě odeslaná, ne jen kontext k nové poště (sliby se berou jen z takové)
    sent = [m for m in sent_window if m in sent_new or m["conversation"] in threads]
    # Vlaječka v Mailu: starší zpráva bez úkolu se vrací do zpracování (při --hours ne)
    flag_new = tracking.pick_flagged(db, flagged, {m["id"] for m in messages})
    batch = sorted(messages + sent + flag_new, key=lambda m: m["received"], reverse=True)
    return Intake(since, window, messages, sent_window, sent_new, sent, flagged, flag_new, flag_since, batch,
                  rowid, state, epoch, _waiting_for_files(db, missing, now))


def _epoch(db: sqlite3.Connection) -> dt.datetime | None:
    """Od kdy pošta do přehledu patří: začátek prvního běhu. Starší se při instalaci vzala jako
    vyřízená a nesmí se shrnout ani později, když se okno hledání protáhne do minulosti."""
    value = store.get_meta(db, "epoch") or db.execute("SELECT min(since) FROM runs").fetchone()[0]
    return dt.datetime.fromisoformat(value) if value else None


def _backlog_start(db: sqlite3.Connection, cfg: dict, now: dt.datetime, last: dt.datetime | None,
                   epoch: dt.datetime | None) -> dt.datetime:
    """Odkud dohánět: od minulého běhu (Mac byl vypnutý, běhy padaly) a od nejstarší zprávy,
    kterou Mail od té doby uložil se zpožděním (byl zavřený nebo offline). Nejvýš CATCHUP_DAYS."""
    if not last:
        return now
    limit = now - dt.timedelta(days=CATCHUP_DAYS)
    start = last - OVERLAP
    rowid = store.get_meta(db, "mail_rowid")
    if rowid:
        start = min(start, mailbox.oldest_indexed_after(cfg, int(rowid), max(limit, epoch or limit)) or start)
    if start < limit:
        print(f"Pozor: poslední běh byl {last:%d.%m.%Y}; pošta starší než {CATCHUP_DAYS} dní se nedohání.")
        notifications.notify(cfg, "Mailroom skipped old mail",
                             f"Last run was {last:%d %b}; mail older than {CATCHUP_DAYS} days was not summarised.")
    return max(start, limit)


def _waiting_for_files(db: sqlite3.Connection, missing: list[int], now: dt.datetime) -> bool:
    """Index zná novou zprávu, ale Mail ještě nestáhl její soubor: stav Mailu se pak nepovažuje
    za zpracovaný a příští běh se podívá znovu. Čeká se nejvýš PATIENCE – co se nestáhne do té
    doby, vezme běh, až se soubor objeví a v Mailu se něco pohne."""
    accepted = int(store.get_meta(db, "mail_rowid") or 0)
    since = store.get_meta(db, "missing_since")
    return any(r > accepted for r in missing) and not (since and now - dt.datetime.fromisoformat(since) > PATIENCE)
