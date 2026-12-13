"""Command line.

    mailroom.py                # new messages since the last run
    mailroom.py --hours 48     # re-summarise a fixed window
    mailroom.py --dry-run      # only print what would go to the model
    mailroom.py --list-folders # accounts and folders Mail knows
    mailroom.py --install      # schedule via launchd (--uninstall removes it)

Commands for the UI (the result is JSON on stdout):

    items                          state: tasks, invitations, waiting, meetings, health
    run-status                     only the last run and its error (cheap; for waiting on a run)
    done | reopen | dismiss ID     status of a task, invitation or promise;  undo ID = revert the last change
    keep ID                        the open task still stands (clears the "replied" mark)
    unwait ID / rewait ID          no longer waiting for a reply / revert that
    snooze ID WHEN                 snooze a task: 2026-12-14 | 2026-12-14T15:00 | thread (until the next message)
    wake ID                        wake a snoozed task now
    due ID DATE                    set a task's due date by hand (2026-12-14, none = clear)
    task ID                        turn an important message or FYI into a task
    people / person ID|ADDRESS     people I correspond with / everything I have with one of them
    meeting KEY                    meeting prep: attendees, what is pending with whom, shared threads
    suggest decline KEY            stop offering a suggested rule
    review                         write the weekly review now
    draft ID / followup ID         reply draft / follow-up draft
    catchup ID [force] [waiting]   summary of the item's whole thread (waiting = ID is a waiting entry)
    rule mute|fyi|high ID          rule from an item;  rule remove RULE_ID
    accounts                       accounts and whether they are read
    account on|off NAME            turn reading an account on / off (an off account never reaches the model)
    mcp                            MCP server on stdin/stdout (items of the accounts in mcp_accounts)
    agent start|stop, ollama start|stop|unload
    restore [YYYY-MM-DD]           restore the database from a backup (no date = the newest)
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import math
import os
import re
import sqlite3
import sys

from . import (agent, backup, config, directory, drafts, feedback, mailbox, mcp, notifications, pipeline, review,
               rules, services, store, ui)
from .text import error_line

COMMANDS = ["run", "items", "done", "reopen", "dismiss", "undo", "keep", "unwait", "rewait", "snooze", "wake", "due", "task", "draft",
            "followup", "catchup", "people", "person", "meeting", "suggest", "review", "rule", "agent", "ollama",
            "restore", "accounts", "account", "mcp", "run-status"]


def main() -> None:
    os.umask(0o077)  # database, backups, notes and log hold mail text: owner only
    parser = _parser()
    args = parser.parse_args()
    if args.command != "run" and (args.install or args.uninstall or args.list_folders or args.dry_run or args.hours):
        parser.error("přepínače --install, --uninstall, --list-folders, --dry-run a --hours nejdou spojit s příkazem")
    scheduled = args.command == "run" and not (args.install or args.uninstall or args.list_folders or args.dry_run)
    try:
        # MCP speaks its protocol on stdout: a notice from loading the config must go elsewhere
        with contextlib.redirect_stdout(sys.stderr) if args.command == "mcp" else contextlib.nullcontext():
            cfg = config.load_config()
    except SystemExit as e:
        if scheduled:  # otherwise the agent would silently stall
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
    if args.command == "mcp":
        return mcp.serve()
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
                    help="run (výchozí) | items = stav jako JSON | run-status | done/reopen/dismiss ID | unwait ID | "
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
    """Keeps ~/.config/mailroom/mailroom.py → the launcher in the repo (stable path for Raycast)."""
    link = config.script_link()
    if not link.is_symlink() or link.resolve() != config.ENTRY_POINT:
        try:
            link.unlink(missing_ok=True)
            link.symlink_to(config.ENTRY_POINT)
        except FileExistsError:
            pass  # another run just created it


def _run(cfg: dict, hours: float | None, dry_run: bool) -> None:
    """Run; the store remembers an error (the UI shows it) and a notification reports it."""
    try:
        pipeline.run(cfg, hours, dry_run)
    except BaseException as e:
        failed = not (isinstance(e, SystemExit) and e.code in (None, 0)) and not isinstance(e, KeyboardInterrupt)
        if failed:
            _failed(cfg, e)
        raise


def _failed(cfg: dict, error: BaseException) -> None:
    """Records the run error for the UI and notifies about it – once, not on every further attempt."""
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
    """Command from the UI; whatever it returns is printed as JSON."""
    if command == "items":
        return ui.state(cfg)
    if command == "run-status":
        with store.opened() as db:
            return {key: store.get_meta(db, key) for key in ("last_run", "last_error")}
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
            names |= set(mailbox.accounts(cfg))  # from Terminal with Mail access: also accounts the agent hasn't seen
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
            return print(f"Hotovo: {review.write(store.Scope(db, cfg), dt.datetime.now().astimezone())}")
    if command == "person":
        if not rest or not re.fullmatch(r"\d+|[^\s@-][^\s@]*@[^\s@]+", rest[0]):
            raise SystemExit("person vyžaduje ID nebo adresu")
        return directory.person(cfg, rest[0])
    if command == "restore":
        return print(f"Obnoveno ze zálohy {backup.restore(rest[0] if rest else None)}")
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
    """Account name as Mail shows it: one line of sane length."""
    return 0 < len(name) <= 200 and name.isprintable() and name.strip() == name


def _number(command: str, rest: list[str]) -> int:
    if not rest or not (rest[0].isascii() and rest[0].isdigit()):
        raise SystemExit(f"{command} vyžaduje ID")
    return int(rest[0])
