"""Upozornění macOS: nové úkoly po běhu a ranní souhrn."""

from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import subprocess
from urllib.parse import quote

from . import config, feedback
from .store import BY_PRIORITY, get_meta, set_meta

# kam vede klik na upozornění bez vlastního e-mailu: seznam úkolů v Raycastu
def _extension_url() -> str:
    """Odkaz na seznam úkolů v Raycastu. Autora a název rozšíření čte z raycast/package.json
    v repozitáři – kdo si rozšíření naimportuje pod svým jménem, má odkaz správně."""
    try:
        manifest = json.loads((config.ENTRY_POINT.parent / "raycast" / "package.json").read_text(encoding="utf-8"))
        return f"raycast://extensions/{manifest['author']}/{manifest['name']}/actions"
    except (OSError, ValueError, KeyError):
        return "raycast://extensions/mailroom/mailroom/actions"


UI_URL = _extension_url()
TERMINAL_NOTIFIER = ("/opt/homebrew/bin/terminal-notifier", "/usr/local/bin/terminal-notifier")
MAX_PER_RUN = 4  # víc upozornění z jednoho běhu se shrne do jednoho


def notify(cfg: dict, title: str, text: str, url: str | None = None) -> None:
    """macOS notifikace; s terminal-notifier (brew) klik otevře `url`."""
    if cfg.get("notify") in (False, "off"):
        return
    title, text = title[:120], text[:300]
    tn = next((p for p in TERMINAL_NOTIFIER if os.path.exists(p)), None)
    if tn:
        cmd = [tn, "-title", title, "-message", text.replace("[", "(").replace("]", ")")]
        subprocess.run(cmd + (["-open", url] if url else []), check=False, capture_output=True)
        return
    subprocess.run(["/usr/bin/osascript", "-e", f"display notification {_quoted(text)} with title {_quoted(title)}"],
                   check=False, capture_output=True)


def _quoted(text: str) -> str:
    """Řetězec pro AppleScript."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def notify_run(db: sqlite3.Connection, cfg: dict, created: list[int], count: int) -> None:
    """Po běhu: každý nový úkol pro čtenáře a každá zpráva s vysokou prioritou; klik otevře e-mail."""
    if cfg.get("notify") in (True, "all"):
        notify(cfg, "Mailroom", f"{count} new messages", UI_URL)
    rows = db.execute(
        "SELECT i.kind, i.text, i.priority, m.sender, m.link FROM items i LEFT JOIN messages m "
        f"ON m.id = i.message_id WHERE i.id IN ({','.join(map(str, created)) or '0'}) AND i.status = 'open' "
        "AND (i.kind IN ('action', 'invite') OR (i.kind = 'important' AND i.priority = 'high')) "
        f"ORDER BY {BY_PRIORITY}").fetchall()
    for r in rows[:MAX_PER_RUN]:
        label = {"action": "Action", "invite": "Invitation"}.get(r["kind"], "Important")
        notify(cfg, f"{'❗ ' if r['priority'] == 'high' else ''}{label} · {r['sender'] or 'mail'}",
               r["text"], r["link"] or UI_URL)
    if len(rows) > MAX_PER_RUN:
        notify(cfg, "Mailroom", f"{len(rows) - MAX_PER_RUN} more new items", UI_URL)


def ui_url(**context) -> str:
    """Odkaz do seznamu v Raycastu; `context` mu řekne, co má ukázat (schůzku, řádek)."""
    return UI_URL + ("?context=" + quote(json.dumps(context)) if context else "")


def notify_waiting(cfg: dict, rows: list, now: dt.datetime) -> None:
    """Na odpověď se čeká déle, než je vaše lhůta: klik vede na řádek, odkud jde poslat připomínka."""
    for r in rows:
        days = (now - dt.datetime.fromisoformat(r["sent_at"])).days
        notify(cfg, f"No reply for {days} d · {r['recipient']}", r["question"], ui_url(select=f"w{r['id']}"))


def notify_stale(cfg: dict, rows: list) -> None:
    """Úkoly, se kterými se dlouho nic nestalo: jedno upozornění na všechny."""
    if rows:
        title = "Still relevant?" if len(rows) == 1 else f"{len(rows)} tasks open for a long time – still relevant?"
        notify(cfg, title, rows[0]["text"] + (f" (+{len(rows) - 1} more)" if len(rows) > 1 else ""),
               ui_url(select=str(rows[0]["id"])))


def notify_woken(cfg: dict, rows: list) -> None:
    """Odložené úkoly jsou zpět mezi otevřenými."""
    for r in rows[:MAX_PER_RUN]:
        notify(cfg, f"Back from snooze · {r['sender'] or 'mail'}", r["text"], r["link"] or UI_URL)
    if len(rows) > MAX_PER_RUN:
        notify(cfg, "Mailroom", f"{len(rows) - MAX_PER_RUN} more tasks are back from snooze", UI_URL)


def digest(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> None:
    """Jednou denně po `digest_hour`: co je otevřené, co hoří, na co čekáte."""
    hour, today = cfg.get("digest_hour"), f"{now:%Y-%m-%d}"
    if hour is None or now.hour < hour or get_meta(db, "last_digest") == today:
        return

    def count(sql: str, *args) -> int:
        return db.execute(sql, args).fetchone()[0]

    opened = count("SELECT count(*) FROM items WHERE kind = 'action' AND status = 'open' AND replied_at IS NULL "
                   "AND snoozed_until IS NULL")
    due = count("SELECT count(*) FROM items WHERE kind = 'action' AND status = 'open' AND replied_at IS NULL "
                "AND snoozed_until IS NULL AND due <= ?", today)
    waiting = count("SELECT count(*) FROM waiting WHERE status = 'open' AND sent_at <= ?",
                    (now - dt.timedelta(days=cfg["waiting_days"])).isoformat())
    week = feedback.quality(db, now, days=7) if now.isoweekday() == 1 else None  # v pondělí i jak třídil model
    judged = week and week["real"] + week["wrong"]
    if opened or waiting or judged:
        notify(cfg, f"Mail · {opened} open action{'s' * (opened != 1)}",
               " · ".join(filter(None, [f"{due} due today or overdue" if due else "",
                                        f"{waiting} waiting for reply" if waiting else "",
                                        f"last week {week['real']} of {judged} tasks were real" if judged else ""]))
               or "Nothing urgent", UI_URL)
    with db:
        set_meta(db, "last_digest", today)
