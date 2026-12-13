"""Příkazová řádka.

    mailroom.py                # nové zprávy od posledního běhu
    mailroom.py --hours 48     # znovu shrnout pevné okno
    mailroom.py --dry-run      # jen vypsat, co by šlo modelu
    mailroom.py --list-folders # účty a složky, které Mail zná
    mailroom.py --install      # naplánovat přes launchd (--uninstall ruší)

Příkazy pro UI (výsledek je JSON na výstupu):

    items                          stav: úkoly, pozvánky, čekání, schůzky, zdraví
    done | reopen | dismiss ID     stav úkolu, pozvánky nebo slibu;  undo ID = vzít poslední změnu zpět
    keep ID                        otevřený úkol ještě platí (ruší značku „odpovězeno“)
    unwait ID / rewait ID          už na odpověď nečekám / vzít to zpět
    snooze ID KDY                  odložit úkol: 2026-12-14 | 2026-12-14T15:00 | thread (do další zprávy vlákna)
    wake ID                        vzbudit odložený úkol hned
    due ID DATUM                   termín úkolu ručně (2026-12-14, none = zrušit)
    task ID                        z důležité zprávy nebo FYI udělat úkol
    people / person ID|ADRESA      lidé, se kterými si píšu / vše, co mám s jedním z nich
    meeting KLÍČ                   příprava na schůzku: účastníci, co s kým visí, společná vlákna
    suggest decline KLÍČ           navržené pravidlo už nenabízet
    review                         zapsat týdenní přehled hned
    draft ID / followup ID         koncept odpovědi / připomínky
    catchup ID [force] [waiting]   shrnutí celého vlákna položky (waiting = ID je čekání)
    rule mute|fyi|high ID          pravidlo z položky;  rule remove ID_PRAVIDLA
    accounts                       účty a jestli se čtou
    account on|off NÁZEV           zapnout / vypnout čtení účtu (vypnutý nejde modelu vůbec)
    agent start|stop, ollama start|stop|unload
    restore [YYYY-MM-DD]           vrátit databázi ze zálohy (bez data z nejnovější)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import sqlite3

from . import (agent, config, directory, drafts, feedback, mailbox, notifications, pipeline, review, rules,
               services, store, ui)
from .text import error_line

COMMANDS = ["run", "items", "done", "reopen", "dismiss", "undo", "keep", "unwait", "rewait", "snooze", "wake", "due", "task", "draft",
            "followup", "catchup", "people", "person", "meeting", "suggest", "review", "rule", "agent", "ollama",
            "restore", "accounts", "account"]


def main() -> None:
    os.umask(0o077)  # databáze, zálohy, poznámky i log obsahují text pošty: jen pro vlastníka
    parser = _parser()
    args = parser.parse_args()
    if args.command != "run" and (args.install or args.uninstall or args.list_folders or args.dry_run or args.hours):
        parser.error("přepínače --install, --uninstall, --list-folders, --dry-run a --hours nejdou spojit s příkazem")
    scheduled = args.command == "run" and not (args.install or args.uninstall or args.list_folders or args.dry_run)
    try:
        cfg = config.load_config()
    except SystemExit as e:
        if scheduled:  # agent by jinak mlčky stál
            _failed(config.DEFAULT_CONFIG, e)
        raise
    _link_entry_point()
    try:
        _dispatch(cfg, args)
    except sqlite3.OperationalError as e:
        if "locked" not in str(e):
            raise
        raise SystemExit("Databáze je právě zamčená jiným během – zkuste to za chvíli znovu.")


def _dispatch(cfg: dict, args: argparse.Namespace) -> None:
    if args.uninstall:
        return agent.uninstall()
    if args.install:
        return agent.install(cfg)
    if args.list_folders:
        return mailbox.list_folders(cfg)
    if args.command == "run":
        return _run(cfg, args.hours, args.dry_run)
    result = _command(cfg, args.command, args.args)
    if result is not None:
        print(json.dumps(result, ensure_ascii=False))


def _hours(text: str) -> float:
    hours = float(text)
    if not math.isfinite(hours) or not 0 < hours <= 24 * 365:
        raise argparse.ArgumentTypeError("počet hodin musí být kladné číslo")
    return hours


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Shrnutí pošty z Apple Mail lokálním modelem.", allow_abbrev=False)
    ap.add_argument("command", nargs="?", default="run", choices=COMMANDS,
                    help="run (výchozí) | items = stav jako JSON | done/reopen/dismiss ID | unwait ID | "
                         "draft ID | followup ID_ČEKÁNÍ | catchup ID [force] | rule mute|fyi|high ID | "
                         "rule remove ID_PRAVIDLA | agent start|stop | ollama start|stop|unload")
    ap.add_argument("args", nargs="*", help="ID položky / akce podle příkazu")
    ap.add_argument("--hours", type=_hours,
                    help="znovu shrnout pevné okno (nahradí dřívější shrnutí těch zpráv, úkoly nechá)")
    ap.add_argument("--dry-run", action="store_true", help="načíst e-maily, ale nevolat model")
    ap.add_argument("--list-folders", action="store_true", help="vypsat účty a složky")
    ap.add_argument("--install", action="store_true", help="naplánovat přes launchd podle 'schedule'")
    ap.add_argument("--uninstall", action="store_true", help="zrušit plánování")
    return ap


def _link_entry_point() -> None:
    """Udržuje ~/.config/mailroom/mailroom.py → spouštěč v repozitáři (stálá cesta pro Raycast)."""
    link = config.script_link()
    if not link.is_symlink() or link.resolve() != config.ENTRY_POINT:
        try:
            link.unlink(missing_ok=True)
            link.symlink_to(config.ENTRY_POINT)
        except FileExistsError:
            pass  # jiný běh ho právě vytvořil


def _run(cfg: dict, hours: float | None, dry_run: bool) -> None:
    """Běh; chybu si zapamatuje úložiště (ukáže ji UI) a ohlásí notifikace."""
    try:
        pipeline.run(cfg, hours, dry_run)
    except BaseException as e:
        failed = not (isinstance(e, SystemExit) and e.code in (None, 0)) and not isinstance(e, KeyboardInterrupt)
        if failed:
            _failed(cfg, e)
        raise


def _failed(cfg: dict, error: BaseException) -> None:
    """Zapíše chybu běhu pro UI a upozorní na ni – jednou, ne při každém dalším pokusu."""
    message, previous = error_line(error, 200), None
    try:
        with store.opened() as db, db:
            previous = store.get_meta(db, "last_error")
            store.set_meta(db, "last_error", message)
    except sqlite3.Error:
        pass
    if message != previous:
        notifications.notify(cfg, "Mailroom failed", message)


def _command(cfg: dict, command: str, rest: list[str]):
    """Příkaz z UI; co vrátí, vypíše se jako JSON."""
    if command == "items":
        return ui.state(cfg)
    if command in ("agent", "ollama"):
        return services.control(cfg, command, rest[0] if rest else "")
    if command == "rule":
        if not rest or rest[0] not in (*rules.RULE_KINDS, "remove"):
            raise SystemExit("Použití: rule mute|fyi|high ID_POLOŽKY, rule remove ID_PRAVIDLA")
        name, number = rest[0], _number(command, rest[1:])
        return rules.remove_rule(number) if name == "remove" else rules.add_rule(cfg, name, number)
    if command == "accounts":
        with store.opened() as db:
            names = ui.account_names(cfg, db)
        try:
            names |= set(mailbox.accounts(cfg))  # z Terminálu s přístupem k Mailu i účty, které agent ještě neviděl
        except (SystemExit, sqlite3.Error):
            pass
        return ui.accounts(cfg, names)
    if command == "account":
        if len(rest) != 2 or rest[0] not in ("on", "off") or not _account_name(rest[1]):
            raise SystemExit("Použití: account on|off NÁZEV_ÚČTU")
        return ui.set_account(cfg, rest[1], rest[0] == "on")
    if command == "people":
        return directory.people(cfg)
    if command == "meeting":
        if not rest or not re.fullmatch(r"\d+:\d+", rest[0]):
            raise SystemExit("meeting vyžaduje klíč schůzky (číslo:číslo)")
        return directory.meeting(cfg, rest[0])
    if command == "suggest":
        if len(rest) != 2 or rest[0] != "decline":
            raise SystemExit("Použití: suggest decline KLÍČ")
        with store.opened() as db:
            return feedback.decline(db, rest[1])
    if command == "review":
        with store.opened() as db:
            return print(f"Hotovo: {review.write(db, cfg, dt.datetime.now().astimezone())}")
    if command == "person":
        if not rest or not re.fullmatch(r"\d+|[^\s@-][^\s@]*@[^\s@]+", rest[0]):
            raise SystemExit("person vyžaduje ID nebo adresu")
        return directory.person(cfg, rest[0])
    if command == "restore":
        return print(f"Obnoveno ze zálohy {store.restore(rest[0] if rest else None)}")
    if command in (*ui.STATUSES, "undo") and len(rest) > 1:
        if not all(r.isascii() and r.isdigit() for r in rest):
            raise SystemExit(f"{command} vyžaduje ID")
        return ui.set_many(cfg, [int(r) for r in rest], command)
    number = _number(command, rest)
    if command == "draft":
        return drafts.draft_reply(cfg, number)
    if command == "followup":
        return drafts.draft_followup(cfg, number)
    if command == "catchup":
        return ui.catchup(cfg, number, force="force" in rest, waiting="waiting" in rest)
    if command in ("snooze", "due"):
        if len(rest) < 2:
            raise SystemExit(f"{command} vyžaduje ID a hodnotu")
        return (ui.snooze if command == "snooze" else ui.set_due)(cfg, number, rest[1])
    if command == "undo":
        return ui.undo(cfg, number)
    if command == "keep":
        return ui.keep(cfg, number)
    if command == "wake":
        return ui.snooze(cfg, number, "off")
    if command == "task":
        return ui.make_task(cfg, number)
    if command in ("unwait", "rewait"):
        return ui.unwait(number, back=command == "rewait")
    return ui.set_status(cfg, number, ui.STATUSES[command])


def _account_name(name: str) -> bool:
    """Název účtu, jak ho ukazuje Mail: jeden řádek rozumné délky."""
    return 0 < len(name) <= 200 and name.isprintable() and name.strip() == name


def _number(command: str, rest: list[str]) -> int:
    if not rest or not (rest[0].isascii() and rest[0].isdigit()):
        raise SystemExit(f"{command} vyžaduje ID")
    return int(rest[0])
