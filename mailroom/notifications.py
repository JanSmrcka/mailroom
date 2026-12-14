"""macOS notifications: new tasks after a run and the morning digest."""

from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import subprocess
from urllib.parse import quote

from . import config, feedback
from .store import BY_PRIORITY, SHOWN, Scope, get_meta, set_meta

# where a click on a notification without its own e-mail leads: the task list in Raycast
def _extension_url() -> str:
    """Link to the task list in Raycast. Reads extension author and name from raycast/package.json
    in the repo – whoever imports the extension under their own name gets a correct link."""
    try:
        manifest = json.loads((config.ENTRY_POINT.parent / "raycast" / "package.json").read_text(encoding="utf-8"))
        return f"raycast://extensions/{manifest['author']}/{manifest['name']}/actions"
    except (OSError, ValueError, KeyError):
        return "raycast://extensions/mailroom/mailroom/actions"


UI_URL = _extension_url()
TERMINAL_NOTIFIER = ("/opt/homebrew/bin/terminal-notifier", "/usr/local/bin/terminal-notifier")
MAX_PER_RUN = 4  # more notifications from one run get merged into one


def notify(cfg: dict, title: str, text: str, url: str | None = None) -> None:
    """macOS notification; with terminal-notifier (brew) a click opens `url`."""
    if cfg.get("notify") in (False, "off"):
        return
    title, text = title[:120], text[:300]
    tn = next((p for p in TERMINAL_NOTIFIER if os.path.exists(p)), None)
    if tn:
        cmd = [tn, "-title", _notifier_text(title), "-message", _notifier_text(text)]
        subprocess.run(cmd + (["-open", url] if url else []), check=False, capture_output=True)
        return
    subprocess.run(["/usr/bin/osascript", "-e", f"display notification {_quoted(text)} with title {_quoted(title)}"],
                   check=False, capture_output=True)


def _notifier_text(text: str) -> str:
    """A value terminal-notifier takes as plain text.

    It reads its arguments through NSUserDefaults, which parses a bare value as a property list: one
    starting with "-" looks like the next option, and one starting with "(", "{", "<" or '"' becomes an
    array, a dictionary, data or nothing, and the notification is dropped. A quoted string is always a
    string, so the text comes through exactly as written.
    """
    return _quoted(text)


def _quoted(text: str) -> str:
    """String literal for AppleScript."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def notify_run(db: sqlite3.Connection, cfg: dict, created: list[int], count: int) -> None:
    """After a run: each new task for the reader and each high-priority message that is still open (`created` =
    IDs of the run's new items); a click opens the e-mail."""
    if cfg.get("notify") in (True, "all"):
        notify(cfg, "Mailroom", f"{count} new messages", UI_URL)
    rows = db.execute(
        "SELECT i.kind, i.text, i.priority, m.sender, m.link FROM items i LEFT JOIN messages m "
        f"ON m.id = i.message_id WHERE i.id IN ({','.join(map(str, map(int, created))) or '0'}) "
        "AND i.status = 'open' AND (i.kind IN ('action', 'invite') OR (i.kind = 'important' AND i.priority = 'high')) "
        f"ORDER BY {BY_PRIORITY}").fetchall()
    for r in rows[:MAX_PER_RUN]:
        label = {"action": "Action", "invite": "Invitation"}.get(r["kind"], "Important")
        notify(cfg, f"{'❗ ' if r['priority'] == 'high' else ''}{label} · {r['sender'] or 'mail'}",
               r["text"], r["link"] or UI_URL)
    if len(rows) > MAX_PER_RUN:
        notify(cfg, "Mailroom", f"{len(rows) - MAX_PER_RUN} more new items", UI_URL)


def ui_url(**context) -> str:
    """Link into the Raycast list; `context` tells it what to show (meeting, row)."""
    return UI_URL + ("?context=" + quote(json.dumps(context)) if context else "")


def notify_waiting(cfg: dict, rows: list, now: dt.datetime) -> None:
    """A reply is overdue past your limit: a click leads to the row where a follow-up can be sent."""
    for r in rows:
        days = (now - dt.datetime.fromisoformat(r["sent_at"])).days
        notify(cfg, f"No reply for {days} d · {r['recipient']}", r["question"], ui_url(select=f"w{r['id']}"))


def notify_stale(cfg: dict, rows: list) -> None:
    """Tasks untouched for a long time: one notification for all."""
    if rows:
        title = "Still relevant?" if len(rows) == 1 else f"{len(rows)} tasks open for a long time – still relevant?"
        notify(cfg, title, rows[0]["text"] + (f" (+{len(rows) - 1} more)" if len(rows) > 1 else ""),
               ui_url(select=str(rows[0]["id"])))


def notify_woken(cfg: dict, rows: list) -> None:
    """Snoozed tasks are back among the open ones."""
    for r in rows[:MAX_PER_RUN]:
        notify(cfg, f"Back from snooze · {r['sender'] or 'mail'}", r["text"], r["link"] or UI_URL)
    if len(rows) > MAX_PER_RUN:
        notify(cfg, "Mailroom", f"{len(rows) - MAX_PER_RUN} more tasks are back from snooze", UI_URL)


def digest(scope: Scope, now: dt.datetime) -> None:
    """Once a day after `digest_hour`: what is open, what is urgent, what you are waiting for."""
    db, cfg = scope.db, scope.cfg
    hour, today = cfg.get("digest_hour"), f"{now:%Y-%m-%d}"
    if hour is None or now.hour < hour or get_meta(db, "last_digest") == today:
        return

    def count(sql: str, **params) -> int:
        return db.execute(sql, scope.params(**params)).fetchone()[0]

    tasks = ("SELECT count(*) FROM items i LEFT JOIN messages m ON m.id = i.message_id WHERE i.kind = 'action' "
             f"AND i.status = 'open' AND i.replied_at IS NULL AND i.snoozed_until IS NULL AND {SHOWN}")
    opened = count(tasks)
    due = count(tasks + " AND i.due <= :today", today=today)
    waiting = count("SELECT count(*) FROM waiting w LEFT JOIN messages m ON m.id = w.message_id "
                    f"WHERE w.status = 'open' AND w.sent_at <= :late AND {SHOWN}",
                    late=(now - dt.timedelta(days=cfg["waiting_days"])).isoformat())
    week = feedback.quality(db, now, days=7) if now.isoweekday() == 1 else None  # on Mondays also how the model sorted
    judged = week and week["real"] + week["wrong"]
    if opened or waiting or judged:
        notify(cfg, f"Mail · {opened} open action{'s' * (opened != 1)}",
               " · ".join(filter(None, [f"{due} due today or overdue" if due else "",
                                        f"{waiting} waiting for reply" if waiting else "",
                                        f"last week {week['real']} of {judged} tasks were real" if judged else ""]))
               or "Nothing urgent", UI_URL)
    with db:
        set_meta(db, "last_digest", today)
