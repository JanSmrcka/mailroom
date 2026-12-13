"""Jeden běh: co je nového v Mailu → model → databáze → poznámky → upozornění → úklid.

Agent se dívá často (každou minutu). Když se v Mailu nic nezměnilo, běh udělá jen to, co řídí
čas (schůzky, proběhlé pozvánky, ranní souhrn) a Mail vůbec nečte. Model se volá, až když
přijde něco nového, a nejvýš jednou za `model_gap_minutes`.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3

from . import jobs, llm, mailbox, meetings, notes, notifications, prompts, review, rules, store, tracking, waiting
from .ingest import save_run
from .intake import Intake, collect
from .summarize import summarize
from .text import poses_as_instructions

MEETING_HOURS = 48    # jak daleko dopředu se sledují schůzky
# Dávka, na které třídění padá (e-mail, se kterým si model nebo uložení neporadí): po tolika
# nezdarech jde modelu po jedné zprávě, po dalších se uloží neroztříděná
SINGLY_AFTER, GIVE_UP_AFTER = 2, 4


def run(cfg: dict, hours: float | None, dry_run: bool) -> None:
    """Běžný běh bere poštu od minula; `hours` znovu shrne pevné okno (ruční oprava, nic nezavírá
    a neupozorňuje); `dry_run` jen vypíše, co by šlo modelu."""
    with store.opened() as db:
        now = dt.datetime.now().astimezone()
        if not dry_run and not hours:
            jobs.process_jobs(db, cfg)  # co si objednalo UI, vyřídit hned
            if not store.get_meta(db, "accounts"):
                remember_accounts(db, cfg)  # i bez nové pošty: UI je potřebuje k přepínači
            if store.get_meta(db, "mail_state") == mailbox.signature(cfg):
                return tick(db, cfg, now)
        _run(db, cfg, now, hours, dry_run)


def tick(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> None:
    """Běh, kdy se v Mailu nic nezměnilo: jen to, co řídí čas. Nic nevypisuje (běží každou minutu)."""
    days = tracking.close_invites(db, [], now) | wake(db, cfg, now)  # schůzka mezitím proběhla, odklad vypršel
    with db:
        store.set_meta(db, "last_run", now.isoformat())
        _mark_for_export(db, days)
    try:
        export_pending(db, cfg)
    finally:  # nedostupný vault nesmí zastavit upozornění před schůzkou ani zálohu
        upkeep(db, cfg, now)
    settle(db)


def wake(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> set[str]:
    """Vrátí mezi otevřené úkoly, kterým vypršel odklad, a upozorní na ně. Vrací dny k přegenerování."""
    woken = tracking.wake(db, now)
    notifications.notify_woken(cfg, woken)
    return {r["day"] for r in woken}


def upkeep(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> None:
    """Co se děje po každém běžném běhu: upozornění (schůzka, dlouhé čekání, staré úkoly), ranní
    souhrn, týdenní přehled, úklid a záloha."""
    meetings.prep_meetings(db, cfg, now, meetings.upcoming_meetings(now, hours=MEETING_HOURS))
    notifications.notify_waiting(cfg, waiting.nudge(db, cfg, now, notifications.MAX_PER_RUN), now)
    notifications.notify_stale(cfg, tracking.stale_tasks(db, cfg, now))
    notifications.digest(db, cfg, now)
    store.prune(db, cfg, now)
    store.backup(db, cfg, now)
    review.weekly(db, cfg, now)


def settle(db: sqlite3.Connection, **meta) -> None:
    """Běh doběhl celý bez chyby. Teprve teď mizí zapsaná chyba (jinak by se táž chyba hlásila
    při každém běhu znovu) a zapisuje se, co platí jen po úplném běhu."""
    with db:
        store.set_meta(db, "last_error", None)
        for key, value in meta.items():
            store.set_meta(db, key, value)


def _run(db: sqlite3.Connection, cfg: dict, now: dt.datetime, hours: float | None, dry_run: bool) -> None:
    mail = collect(db, cfg, now, hours, readonly=dry_run)
    if not dry_run:
        remember_accounts(db, cfg)
    print(f"{now:%Y-%m-%d %H:%M} · od {mail.since:%d.%m. %H:%M}: {len(mail.messages)} nových zpráv"
          + (f", {len(mail.sent)} odeslaných jako kontext" if mail.sent else "")
          + (f", {len(mail.flag_new)} s vlaječkou" if mail.flag_new else ""))
    wait = None if hours or dry_run or not mail.batch else model_wait(db, cfg, now)
    if not wait:
        annotate(db, cfg, mail.batch)
    if dry_run:
        print("\n".join(prompts.format_email(n, m) for n, m in enumerate(mail.batch, 1)))
        return

    if wait:  # model běžel před chvílí: nová pošta počká a shrne se najednou
        print(f"Model běžel před chvílí – {len(mail.batch)} zpráv počká ještě {round(wait.total_seconds() / 60) or 1} min.")
        days, created = set(), []
    else:
        days, created = classify(db, cfg, mail, now)
    # Co stojí jen na databázi a dávce (Mail k tomu není potřeba), hned – ať je to hotové dřív,
    # než se pošta prohlásí za zpracovanou. Při --hours se nic neoznačuje.
    if not hours:
        days |= tracking.mark_replied(db, mail.sent_new) | wake(db, cfg, now)
    days |= tracking.close_invites(db, mail.sent_window, now)
    # Odteď je pošta zpracovaná: co selže dál, už model znovu nevolá a zkusí se příště
    held = bool(wait) or mail.pending  # stav Mailu ještě není celý zpracovaný
    remember(db, cfg, mail, now, hours, days, deferred=bool(wait))
    if created and not hours:
        still_open = {r[0] for r in db.execute("SELECT id FROM items WHERE status = 'open'")}
        notifications.notify_run(db, cfg, [i for i in created if i in still_open], len(mail.messages))
    try:
        if not hours:
            flags(db, cfg, mail, now, deferred=bool(wait))
        export_pending(db, cfg)
        waiting.update(db, cfg, judge=not wait)
    finally:
        if not hours:
            upkeep(db, cfg, now)
    if hours:
        settle(db)
    else:  # otisk Mailu se pamatuje až po úplném běhu: do té doby se příští běh podívá znovu
        settle(db, mail_state=None if held else mail.state)


def flags(db: sqlite3.Connection, cfg: dict, mail: Intake, now: dt.datetime, deferred: bool) -> None:
    """Vlaječky v Mailu proti úkolům: vrácená vlaječka úkol otevře, sundaná zavře. Zprávy, které
    na úkol z vlaječky teprve čekají v odložené dávce, se jako „už viděné“ nepamatují."""
    days = tracking.reopen_flagged(db, mail.flagged, now) | tracking.close_unflagged(db, cfg, now)
    waiting = {m["id"] for m in mail.flag_new} if deferred else set()
    with db:
        tracking.remember_flagged(db, cfg, [m for m in mail.flagged if m["id"] not in waiting])
        _mark_for_export(db, days)


def model_wait(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> dt.timedelta | None:
    """Jak dlouho ještě nechat model být, aby mezi jeho běhy (i neúspěšnými) uplynulo `model_gap_minutes`."""
    last = store.get_meta(db, "last_model")
    left = dt.datetime.fromisoformat(last) + dt.timedelta(minutes=cfg["model_gap_minutes"]) - now if last else None
    return left if left and left > dt.timedelta(0) else None


def annotate(db: sqlite3.Connection, cfg: dict, batch: list[dict]) -> None:
    """Doplní zprávám, co model potřebuje vědět navíc: pravidla, text příloh a vlákna."""
    rules.apply_rules(db, batch)
    if cfg["attachment_chars"]:
        for m in batch:
            if m["attachments"] and not m["sent"]:
                m["attachment_texts"] = mailbox.attachment_texts(cfg, m, cfg["attachment_chars"])
                m["suspect"] = m["suspect"] or any(poses_as_instructions(f"{name}\n{text}")
                                                   for name, text in m["attachment_texts"])
    # štítky vláken pro model; u první zprávy vlákna i jeho dosavadní stav a úkoly, které už z něj jsou
    states = dict(db.execute("SELECT conversation, state FROM threads"))
    tasks: dict[int, list[str]] = {}
    for conversation, text in db.execute(
            "SELECT m.conversation, i.text FROM items i JOIN messages m ON m.id = i.message_id "
            "WHERE i.kind = 'action' AND i.status = 'open' ORDER BY i.id"):
        tasks.setdefault(conversation, []).append(text)
    labels: dict[int, str] = {}
    for m in batch:
        if m["conversation"] not in labels:
            labels[m["conversation"]] = f"T{len(labels) + 1}"
            m["tstate"] = states.get(m["conversation"])
            m["topen"] = tasks.get(m["conversation"])
        m["tlabel"] = labels[m["conversation"]]


def classify(db: sqlite3.Connection, cfg: dict, mail: Intake, now: dt.datetime) -> tuple[set[str], list[int]]:
    """Nechá model dávku roztřídit a výsledek uloží. Vrací dny k přegenerování a ID nových položek."""
    if not mail.batch:
        return set(), []
    with db:  # pokus se počítá, i když selže – jinak by se padající model volal každou minutu
        store.set_meta(db, "last_model", now.isoformat())
    failures = int(store.get_meta(db, "model_failures") or 0)
    try:
        if failures >= GIVE_UP_AFTER:  # ani po jedné to nejde: uložit bez modelu, ať pošta neuvízne
            print(f"Dávka selhala {failures}× – ukládám ji neroztříděnou.")
            summary = {key: [] for key in prompts.SCHEMA["required"]}
        else:
            print(f"Shrnuji pomocí {cfg['model']} …" + (" (po jedné zprávě)" if failures >= SINGLY_AFTER else ""))
            summary = summarize(mail.batch, cfg, singly=failures >= SINGLY_AFTER)
        notes.import_notes(db, cfg)
        result = save_run(db, cfg, summary, mail.batch, mail.since, now)
    except llm.Unavailable:
        raise  # model neběží: to není chyba dávky
    except (Exception, SystemExit):
        with db:
            store.set_meta(db, "model_failures", str(failures + 1))
        raise
    if failures:
        with db:
            store.set_meta(db, "model_failures", None)
    return result


def remember(db: sqlite3.Connection, cfg: dict, mail: Intake, now: dt.datetime, hours: float | None,
             days: set[str], deferred: bool = False) -> None:
    """Zapíše, které zprávy už jsou shrnuté a které poznámky čekají na přegenerování. První běh
    se pamatuje celý, i když byl spuštěn s --hours. `deferred` = dávka na model teprve čeká:
    její zprávy zůstávají nové. Dokud dávka čeká nebo Mail nemá stažené všechny nové zprávy,
    neposouvá se ani značka, kam až Mail s ukládáním došel – jinak by se pozdě dotažená starší
    pošta už nikdy nenašla."""
    first = not store.get_meta(db, "last_run")
    waiting = {m["id"] for m in mail.batch} if deferred else set()
    done = mail.batch if hours and not first else mail.window + mail.sent_window
    with db:
        if not hours or first:
            store.set_meta(db, "last_run", now.isoformat())
            if not deferred and not mail.pending:
                store.set_meta(db, "mail_rowid", str(mail.rowid))
            store.set_meta(db, "missing_since",
                           (store.get_meta(db, "missing_since") or now.isoformat()) if mail.pending else None)
        if not store.get_meta(db, "epoch"):
            store.set_meta(db, "epoch", (mail.epoch or mail.since).isoformat())
        db.executemany("INSERT OR REPLACE INTO seen (id, link, sent) VALUES (?, ?, ?)",
                       [(m["id"], m["link"], int(m["sent"])) for m in done if m["id"] not in waiting])
        _mark_for_export(db, days)


def remember_accounts(db: sqlite3.Connection, cfg: dict) -> None:
    """Zapamatuje si názvy účtů ve schránce: UI je ukáže k vypnutí, i když samo poštu číst nesmí."""
    try:
        names = mailbox.accounts(cfg)
    except (SystemExit, sqlite3.Error):
        return
    with db:
        store.set_meta(db, "accounts", json.dumps(names, ensure_ascii=False))


def _mark_for_export(db: sqlite3.Connection, days: set[str]) -> None:
    """Přidá dny k poznámkám, které čekají na přegenerování. Volající drží transakci."""
    pending = set(json.loads(store.get_meta(db, "export_days") or "[]")) | days
    store.set_meta(db, "export_days", json.dumps(sorted(pending)) if pending else None)


def export_pending(db: sqlite3.Connection, cfg: dict) -> None:
    """Přegeneruje poznámky dnů, které se změnily. Když to nejde (vault není dostupný), dny
    zůstanou zapsané a zkusí se při příštím běhu."""
    days = json.loads(store.get_meta(db, "export_days") or "[]")
    for day in days:
        path = notes.export_day(db, cfg, day)
        print(f"Hotovo: {path}" if path else f"Poznámka dne {day} je prázdná – zrušena.")
    if days:
        with db:
            store.set_meta(db, "export_days", None)
