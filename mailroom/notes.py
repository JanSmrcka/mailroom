"""Obsidian notes: one per day, generated from the database; task ticks are read back.

Tasks use the Tasks plugin format and carry a block ID ^ms<item ID>, by which
ticks are matched.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sqlite3
import tempfile
from pathlib import Path

from . import feedback
from .store import CLOSABLE
from .text import md_text

NOTE_GLOB = "????-??-?? Mail summary.md"
TASK_LINE = re.compile(r"(?m)^- \[([ xX])\] .*\^ms(\d+)\s*$")
PRIORITY_ORDER = {"high": 0, "normal": 1, None: 1, "low": 2}
PRIORITY_MARK = {"high": " ⏫", "low": " 🔽"}
IMPORT_DAYS = 14  # how old notes are still read for ticks


def md(text) -> str:
    """One-line text safe for Obsidian: no unwanted #tags, links (not even bare URLs
    in the subject or sender name), images or HTML."""
    return md_text(text).replace("%%", r"\%\%")


def write_note(path: Path, text: str) -> None:
    """Writes the note at once (via a temp file). The temp file has a random name and is always created
    new: the notes folder may belong to a sync tool or other people, and a planted symlink
    would otherwise make the agent with Full Disk Access overwrite a file anywhere else."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        umask = os.umask(0)
        os.umask(umask)
        os.fchmod(fd, 0o666 & ~umask)  # permissions like a normally written file (shared vault), not 0600
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text.rstrip("\n") + "\n")
        os.replace(tmp, path)  # rename does not follow a symlink at the target, it replaces it
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def notes_dir(cfg: dict) -> Path:
    return Path(cfg["output_dir"]).expanduser()


def note_path(cfg: dict, day: str) -> Path:
    return notes_dir(cfg) / f"{day} Mail summary.md"


def latest_note(cfg: dict) -> Path | None:
    found = sorted(notes_dir(cfg).glob(NOTE_GLOB))
    return found[-1] if found else None


def import_notes(db: sqlite3.Connection, cfg: dict) -> None:
    """Picks up task ticks made by hand in Obsidian: from notes of the last 14 days
    and from older ones that still hold an open task."""
    first = f"{dt.date.today() - dt.timedelta(days=IMPORT_DAYS)}"
    days = {r[0] for r in db.execute(
        "SELECT DISTINCT substr(r.at, 1, 10) FROM items i JOIN runs r ON r.id = i.run_id "
        f"WHERE i.kind IN {CLOSABLE} AND (i.status = 'open' OR substr(r.at, 1, 10) >= ?)", (first,))}
    for day in sorted(days):
        _import_note(db, cfg, day)


def _import_note(db: sqlite3.Connection, cfg: dict, day: str) -> None:
    """Ticks from one day's note. The user made a change when the line differs from what
    we last wrote into the note (items.noted) – not when it differs from the database. A stale
    note (could not be written, restored from backup) thus does not overwrite what the database knows since."""
    try:
        text = note_path(cfg, day).read_text(encoding="utf-8")
    except OSError:
        return
    now = dt.datetime.now().astimezone().isoformat()
    with db:
        for box, item_id in TASK_LINE.findall(text):
            ticked = "done" if box.lower() == "x" else "open"
            row = db.execute(
                "SELECT i.status, i.noted, i.origin FROM items i JOIN runs r ON r.id = i.run_id WHERE i.id = ? "
                f"AND i.kind IN {CLOSABLE} AND substr(r.at, 1, 10) = ?", (int(item_id), day)).fetchone()
            if not row or row["noted"] in (None, ticked):
                continue
            db.execute("UPDATE items SET noted = ? WHERE id = ?", (ticked, int(item_id)))
            if row["status"] not in (ticked, "dismissed"):
                db.execute("UPDATE items SET status = ?, status_at = ?, closed_by = 'user', replied_at = NULL, "
                           "snoozed_until = NULL, kept_at = CASE ? WHEN 'open' THEN ? ELSE kept_at END WHERE id = ?",
                           (ticked, now, ticked, now, int(item_id)))
                if ticked == "open":
                    feedback.forget(db, int(item_id))
                elif row["origin"] != "user":  # a task you made yourself says nothing about the model
                    feedback.record(db, int(item_id), "action")


def export_day(db: sqlite3.Connection, cfg: dict, day: str) -> Path | None:
    """Regenerates the day's note from the store: one block per run. A day without content has no note.
    First picks up ticks added to the note since last time – otherwise it would overwrite them."""
    _import_note(db, cfg, day)
    path = note_path(cfg, day)
    runs = db.execute("SELECT * FROM runs WHERE substr(at, 1, 10) = ? ORDER BY at", (day,)).fetchall()
    blocks, total = [], 0
    for run in runs:
        received = db.execute("SELECT * FROM messages WHERE run_id = ? AND sent = 0 ORDER BY received DESC",
                              (run["id"],)).fetchall()
        items = db.execute(
            "SELECT i.*, m.sender, m.link FROM items i LEFT JOIN messages m ON m.id = i.message_id "
            "WHERE i.run_id = ? AND i.status != 'dismissed' ORDER BY i.id", (run["id"],)).fetchall()
        if received or items:
            total += len(received)
            blocks.append(_run_block(db, cfg, run, received, items))
    if not blocks:
        path.unlink(missing_ok=True)
        return None
    text = _front_matter(cfg, day, total, runs[-1]["model"]) + "".join(blocks)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_note(path, text)
    with db:  # what is ticked in the note now – a manual change is detected against this
        db.execute("UPDATE items SET noted = CASE status WHEN 'done' THEN 'done' ELSE 'open' END "
                   f"WHERE kind IN {CLOSABLE} AND status != 'dismissed' "
                   "AND run_id IN (SELECT id FROM runs WHERE substr(at, 1, 10) = ?)", (day,))
    return path


# ---- note layout ------------------------------------------------------------

def _front_matter(cfg: dict, day: str, total: int, model: str) -> str:
    daily = str(cfg["daily_note_link"] or "").replace("{date}", day)
    return (
        "---\n"
        "type: note\n"
        f"created: {day}\n"
        "tags:\n  - mailroom\n"
        f"messages: {total}\n"
        f"model: {json.dumps(model)}\n"
        "---\n\n"
        f"# Mail summary {day}\n\n"
        + (f"Daily: [[{daily}|{day}]]\n\n" if daily else "")
        + "> Generated by Mailroom and rewritten on every run. Ticking a task here is picked up; "
          "other edits are lost.\n\n"
    )


def _run_block(db: sqlite3.Connection, cfg: dict, run, received: list, items: list) -> str:
    """One run: a heading with the time and sections by item kind."""
    def of(kind: str) -> list:
        return [i for i in items if i["kind"] == kind]

    def by_priority(rows: list) -> list:
        return sorted(rows, key=lambda i: PRIORITY_ORDER[i["priority"]])

    threads = db.execute("SELECT * FROM threads WHERE conversation IN (SELECT conversation FROM messages "
                         "WHERE run_id = ?) ORDER BY title", (run["id"],))
    at, since = dt.datetime.fromisoformat(run["at"]), dt.datetime.fromisoformat(run["since"])
    return (
        f"## {at:%H:%M} · {len(received)} messages since {since:%d.%m. %H:%M}\n\n"
        + _section("Action required", [_task_line(cfg, i) for i in by_priority(of("action"))])
        + _section("Invitations", [_invite_line(i) for i in of("invite")])
        + _section("Promised", [_task_line(cfg, i) for i in of("promise")])
        + _section("Threads", [f"- **{md(t['title'])}** — {md(t['state'])}" for t in threads])
        + _section("Important", [f"- {'🔴 ' if i['priority'] == 'high' else ''}{md(i['text'])}{_source(i)}"
                                 for i in by_priority(of("important"))])
        + _section("FYI", [f"- {md(i['text'])}{_source(i)}" for i in of("fyi")])
        + _section("Dates and meetings", sorted(f"- **{md(i['due'])}** {md(i['text'])}{_source(i)}"
                                                for i in of("date")))
        + _section("All messages", [_message_line(m) for m in received])
    )


def _section(title: str, lines: list[str]) -> str:
    """Section of a block; an empty one is not written."""
    return f"### {title}\n\n" + "\n".join(lines) + "\n\n" if lines else ""


def _mail_link(row) -> str:
    return f" · [mail]({row['link']})" if row["link"] else ""


def _source(item) -> str:
    """Who the item is from, with a link to the e-mail."""
    return "" if item["sender"] is None else f" — *{md(item['sender'])}*" + _mail_link(item)


def _checkbox(item) -> str:
    return f"- [{'x' if item['status'] == 'done' else ' '}]"


def _done_mark(item) -> str:
    return f" ✅ {item['status_at'][:10]}" if item["status"] == "done" else ""


def _task_line(cfg: dict, item) -> str:
    if not cfg["tasks"]:
        return f"- {md(item['text'])}{_source(item)}"
    replied = " · 💬 replied" if item["status"] == "open" and item["replied_at"] else ""
    if item["status"] == "open" and item["snoozed_until"]:  # ⏳ = "scheduled" in the Tasks plugin
        until = item["snoozed_until"]
        replied += " · 💤 until the thread moves" if until == "thread" else f" ⏳ {until[:10]}"
    return (f"{_checkbox(item)} {md(item['text'])}{_source(item)}{replied}"
            + PRIORITY_MARK.get(item["priority"], "")
            + (f" 📅 {item['due']}" if item["due"] else "")
            + _done_mark(item) + f" ^ms{item['id']}")


def _invite_line(item) -> str:
    return (f"{_checkbox(item)} Respond to invitation: {md(item['text'])}{_source(item)}"
            + (f" 📅 {item['due'][:10]}" if item["due"] else "")
            + _done_mark(item) + f" ^ms{item['id']}")


def _message_line(m) -> str:
    return (f"- {dt.datetime.fromisoformat(m['received']):%d.%m. %H:%M} · **{md(m['subject'])}** — "
            f"{md(m['sender'])}" + _mail_link(m))
