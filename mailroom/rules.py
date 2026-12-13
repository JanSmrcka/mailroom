"""One-click rules: muted thread, sender „always FYI“ and „always important“."""

from __future__ import annotations

import datetime as dt
import sqlite3

from . import notes
from .sources import Message
from .store import RUN_DAY, opened
from .text import thread_title

# name in UI → (what the rule applies to, effect)
RULE_KINDS = {"mute": ("thread", "fyi"), "fyi": ("sender", "fyi"), "high": ("sender", "high")}


def apply_rules(db: sqlite3.Connection, batch: list[Message]) -> None:
    """Marks messages a rule applies to: a muted thread and an „always FYI“ sender behave
    like bulk mail, an „always important“ sender gets the vip mark."""
    rules = {(r["kind"], r["key"]): r["effect"] for r in db.execute("SELECT * FROM rules")}
    for m in batch:
        if m["sent"]:
            continue
        effects = {rules.get(("thread", str(m["conversation"]))), rules.get(("sender", m.get("address") or ""))}
        if "fyi" in effects:
            m["bulk"] = True
        elif "high" in effects:
            m["vip"] = True


def add_rule(cfg: dict, name: str, item_id: int) -> None:
    """`mute` = mute the item's thread; `fyi` / `high` = its sender is always FYI / always important."""
    kind, effect = RULE_KINDS[name]
    with opened() as db:
        m = db.execute("SELECT m.* FROM items i JOIN messages m ON m.id = i.message_id WHERE i.id = ?",
                       (item_id,)).fetchone()
        if not m:
            raise SystemExit("Položka není navázaná na e-mail.")
        if kind == "thread":
            key, label = str(m["conversation"]), thread_title(m["subject"])
            where, arg = "conversation = ?", m["conversation"]
        elif m["sent"] or not m["address"]:
            raise SystemExit("Pravidlo pro odesílatele jde založit jen z přijaté zprávy s uloženou adresou.")
        else:
            key, label = m["address"], f"{m['sender']} <{m['address']}>"
            where, arg = "address = ?", m["address"]
        with db:
            db.execute("INSERT OR REPLACE INTO rules (kind, key, effect, label, created_at) VALUES (?, ?, ?, ?, ?)",
                       (kind, key, effect, label, dt.datetime.now().astimezone().isoformat()))
            days = _reclassify(db, effect, where, arg)
        for day in sorted(days):
            notes.export_day(db, cfg, day)


def remove_rule(rule_id: int) -> None:
    with opened() as db, db:
        if not db.execute("DELETE FROM rules WHERE id = ?", (rule_id,)).rowcount:
            raise SystemExit(f"Pravidlo {rule_id} neexistuje.")


def _reclassify(db: sqlite3.Connection, effect: str, where: str, arg) -> set[str]:
    """Applies the rule to already stored items. Leaves tasks alone – only the user closes those.
    Returns days whose note needs regenerating."""
    scope = f"message_id IN (SELECT id FROM messages WHERE sent = 0 AND {where})"
    days = {r[0] for r in db.execute(
        f"SELECT DISTINCT {RUN_DAY} FROM items i JOIN runs r ON r.id = i.run_id WHERE i.{scope}", (arg,))}
    if effect == "fyi":
        db.execute(f"UPDATE items SET kind = 'fyi', priority = NULL WHERE kind = 'important' AND {scope}", (arg,))
        db.execute(f"DELETE FROM items WHERE kind = 'date' AND {scope}", (arg,))
    else:
        db.execute(f"UPDATE items SET kind = 'important', priority = 'high' "
                   f"WHERE kind IN ('fyi', 'important') AND {scope}", (arg,))
        db.execute(f"UPDATE items SET priority = 'high' WHERE kind = 'action' AND status = 'open' AND {scope}", (arg,))
    return days
