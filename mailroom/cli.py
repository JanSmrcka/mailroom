"""Command line.

    mailroom.py                # new messages since the last run
    mailroom.py --hours 48     # re-summarise a fixed window
    mailroom.py --dry-run      # only print what would go to the model
    mailroom.py --list-folders # accounts and folders Mail knows
    mailroom.py --install      # schedule via launchd (--uninstall removes it)

Commands for the UI (the result is JSON on stdout; the list is generated from COMMANDS):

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
from typing import Callable, NamedTuple

from . import (agent, backup, config, directory, drafts, feedback, mailbox, mcp, notifications, pipeline, review,
               rules, services, store, ui)
from .text import error_line

def main() -> None:
    os.umask(0o077)  # database, backups, notes and log hold mail text: owner only
    parser = _parser()
    args = parser.parse_args()
    if args.command != "run" and (args.install or args.uninstall or args.list_folders or args.dry_run or args.hours):
        parser.error("přepínače --install, --uninstall, --list-folders, --dry-run a --hours "
                     "nejdou spojit s příkazem")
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
    ap.add_argument("command", nargs="?", default="run", choices=list(COMMANDS),
                    help=" | ".join(["run (výchozí)"] + [c.usage for c in COMMANDS.values() if c.usage]))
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
    return COMMANDS[command].run(cfg, rest)


def _status(command: str) -> Callable:
    """done | reopen | dismiss | undo: one item, or several at once (all or none)."""
    def run(cfg: dict, rest: list[str]):
        if len(rest) > 1:
            if not all(r.isascii() and r.isdigit() for r in rest):
                raise SystemExit(f"{command} vyžaduje ID")
            return ui.set_many(cfg, [int(r) for r in rest], command)
        number = _number(command, rest)
        return ui.undo(cfg, number) if command == "undo" else ui.set_status(cfg, number, ui.STATUSES[command])
    return run


def _by_id(command: str, action: Callable) -> Callable:
    """A command that takes an item (or waiting) ID: `action(cfg, id, rest)`."""
    return lambda cfg, rest: action(cfg, _number(command, rest), rest)


def _with_value(command: str, action: Callable) -> Callable:
    """snooze | due ID VALUE."""
    def run(cfg: dict, rest: list[str]):
        number = _number(command, rest)
        if len(rest) < 2:
            raise SystemExit(f"{command} vyžaduje ID a hodnotu")
        return action(cfg, number, rest[1])
    return run


def _rule(cfg: dict, rest: list[str]):
    if not rest or rest[0] not in (*rules.RULE_KINDS, "remove"):
        raise SystemExit("Použití: rule mute|fyi|high ID_POLOŽKY, rule remove ID_PRAVIDLA")
    name, number = rest[0], _number("rule", rest[1:])
    return rules.remove_rule(number) if name == "remove" else rules.add_rule(cfg, name, number)


def _accounts(cfg: dict, rest: list[str]):
    with store.opened() as db:
        names = ui.account_names(cfg, db)
    try:
        names |= set(mailbox.accounts(cfg))  # from Terminal with Mail access: also accounts the agent hasn't seen
    except (SystemExit, sqlite3.Error):
        pass
    return ui.accounts(cfg, names)


def _account(cfg: dict, rest: list[str]):
    if len(rest) != 2 or rest[0] not in ("on", "off") or not _account_name(rest[1]):
        raise SystemExit("Použití: account on|off NÁZEV_ÚČTU")
    return ui.set_account(cfg, rest[1], rest[0] == "on")


def _meeting(cfg: dict, rest: list[str]):
    if not rest or not re.fullmatch(r"\d+:\d+", rest[0]):
        raise SystemExit("meeting vyžaduje klíč schůzky (číslo:číslo)")
    return directory.meeting(cfg, rest[0])


def _person(cfg: dict, rest: list[str]):
    if not rest or not re.fullmatch(r"\d+|[^\s@-][^\s@]*@[^\s@]+", rest[0]):
        raise SystemExit("person vyžaduje ID nebo adresu")
    return directory.person(cfg, rest[0])


def _suggest(cfg: dict, rest: list[str]):
    if len(rest) != 2 or rest[0] != "decline":
        raise SystemExit("Použití: suggest decline KLÍČ")
    with store.opened() as db:
        return feedback.decline(db, rest[1])


def _review(cfg: dict, rest: list[str]):
    with store.opened() as db:
        return print(f"Hotovo: {review.write(store.Scope(db, cfg), dt.datetime.now().astimezone())}")


def _run_status(cfg: dict, rest: list[str]):
    with store.opened() as db:
        return {key: store.get_meta(db, key) for key in ("last_run", "last_error")}


class Command(NamedTuple):
    usage: str        # how it is called (generates the docstring and --help)
    about: str        # what it does
    run: Callable     # (cfg, args) → result printed as JSON (None = nothing); "run" is handled in _dispatch


COMMANDS = {
    "run": Command("", "new messages since the last run (the default)", None),
    "items": Command("items", "state: tasks, invitations, waiting, meetings, health",
                     lambda cfg, rest: ui.state(cfg)),
    "done": Command("done ID…", "a task, invitation or promise is done (several IDs: all of them or none)",
                    _status("done")),
    "reopen": Command("reopen ID…", "open it again", _status("reopen")),
    "dismiss": Command("dismiss ID…", "not a task", _status("dismiss")),
    "undo": Command("undo ID…", "revert the last change", _status("undo")),
    "keep": Command("keep ID", "the open task still stands (clears the \"replied\" mark)",
                    _by_id("keep", lambda cfg, n, rest: ui.keep(cfg, n))),
    "unwait": Command("unwait ID", "no longer waiting for a reply",
                      _by_id("unwait", lambda cfg, n, rest: ui.unwait(n))),
    "rewait": Command("rewait ID", "revert unwait", _by_id("rewait", lambda cfg, n, rest: ui.unwait(n, back=True))),
    "snooze": Command("snooze ID WHEN",
                      "snooze a task: 2026-12-14 | 2026-12-14T15:00 | thread (until the next message)",
                      _with_value("snooze", lambda cfg, n, value: ui.snooze(cfg, n, value))),
    "wake": Command("wake ID", "wake a snoozed task now",
                    _by_id("wake", lambda cfg, n, rest: ui.snooze(cfg, n, "off"))),
    "due": Command("due ID DATE", "set a task's due date by hand (2026-12-14, none = clear)",
                   _with_value("due", lambda cfg, n, value: ui.set_due(cfg, n, value))),
    "task": Command("task ID", "turn an important message or FYI into a task",
                    _by_id("task", lambda cfg, n, rest: ui.make_task(cfg, n))),
    "draft": Command("draft ID", "reply draft", _by_id("draft", lambda cfg, n, rest: drafts.draft_reply(cfg, n))),
    "followup": Command("followup ID", "follow-up draft for a waiting entry",
                        _by_id("followup", lambda cfg, n, rest: drafts.draft_followup(cfg, n))),
    "catchup": Command("catchup ID [force] [waiting]",
                       "summary of the item's whole thread (waiting = ID is a waiting entry)",
                       _by_id("catchup", lambda cfg, n, rest: ui.catchup(cfg, n, force="force" in rest,
                                                                         waiting="waiting" in rest))),
    "people": Command("people", "people I correspond with", lambda cfg, rest: directory.people(cfg)),
    "person": Command("person ID|ADDRESS", "everything I have with one person", _person),
    "meeting": Command("meeting KEY", "meeting prep: attendees, what is pending with whom, shared threads", _meeting),
    "suggest": Command("suggest decline KEY", "stop offering a suggested rule", _suggest),
    "review": Command("review", "write the weekly review now", _review),
    "rule": Command("rule mute|fyi|high|remove ID", "rule from an item; remove takes a rule ID", _rule),
    "agent": Command("agent start|stop", "the launchd agent",
                     lambda cfg, rest: services.control(cfg, "agent", rest[0] if rest else "")),
    "ollama": Command("ollama start|stop|unload", "Ollama, and the model in its memory",
                      lambda cfg, rest: services.control(cfg, "ollama", rest[0] if rest else "")),
    "restore": Command("restore [YYYY-MM-DD]", "restore the database from a backup (no date = the newest)",
                       lambda cfg, rest: print(f"Obnoveno ze zálohy {backup.restore(rest[0] if rest else None)}")),
    "accounts": Command("accounts", "accounts and whether they are read", _accounts),
    "account": Command("account on|off NAME",
                       "turn reading an account on / off (an off account never reaches the model)", _account),
    "mcp": Command("mcp", "MCP server on stdin/stdout (items of the accounts in mcp_accounts)",
                   lambda cfg, rest: mcp.serve()),
    "run-status": Command("run-status", "only the last run and its error (cheap; for waiting on a run)", _run_status),
}
if __doc__:  # the command list in the docstring comes from the table, so the two cannot drift apart
    __doc__ += "".join(f"    {c.usage:<30} {c.about}\n" for c in COMMANDS.values() if c.usage)


def _account_name(name: str) -> bool:
    """Account name as Mail shows it: one line of sane length."""
    return 0 < len(name) <= 200 and name.isprintable() and name.strip() == name


def _number(command: str, rest: list[str]) -> int:
    if not rest or not (rest[0].isascii() and rest[0].isdigit()):
        raise SystemExit(f"{command} vyžaduje ID")
    return int(rest[0])
