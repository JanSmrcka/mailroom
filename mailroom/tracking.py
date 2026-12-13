"""What happens on its own: a reply in the thread marks a task "replied", a removed flag closes a task
from a flag, an invitation is closed by a reply to it or by the meeting passing, a snoozed task comes back,
and a task without movement for long asks whether it still stands. (Waiting for a reply: see waiting.)

A task does not vanish from the overview by itself: a reply only marks it (the user closes it). What the user
reopened by hand or confirmed still stands (kept_at) is not closed or marked by anything that happened
before that – only by a new event.
Functions return the days whose note needs regenerating.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3

from . import mailbox
from .sources import Message
from .store import RUN_DAY, SHOWN, Scope, close_item, get_meta, set_meta
from .text import fold, has_passed, thread_title

# subject of a reply to an invitation, as Mail/Outlook sends it
RESPONSE = re.compile(r"^\s*(accepted|declined|tentative|tentatively accepted|přijato|odmítnuto|nezávazně)\s*:", re.I)
# when something last happened to the item: created, status changed, user confirmed it stands, or back from snooze
TOUCHED = ("max(COALESCE(i.created_at, r.at), COALESCE(i.status_at, COALESCE(i.created_at, r.at)), "
           "COALESCE(i.kept_at, COALESCE(i.created_at, r.at)))")


# ---- tasks ------------------------------------------------------------------

def mark_replied(db: sqlite3.Connection, sent: list[Message]) -> set[str]:
    """You replied in the thread → open tasks from older received messages of the thread get
    the "replied" mark. Whether that makes the task done is up to the user. A reply older than their
    "still stands" (kept_at) does not count – they already decided on that."""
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
    """Messages that had a flag at the previous run; None = not tracked yet."""
    before = get_meta(db, "flagged")
    return set(json.loads(before)) if before else None


def pick_flagged(db: sqlite3.Connection, flagged: list[dict], skip: set[int]) -> list[dict]:
    """Flagged messages that need a new task and must therefore go through the model. `skip` = messages
    that get processed anyway.

    What matters is which messages gained a flag since the previous run: such a message without a task gets one,
    one per thread and only when the thread has no open flag task. On the first run all flagged messages
    are taken – the newest of each thread that had no flag task yet."""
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
    """A flag came back on a message → its closed task is open again (and what the user said about it
    before no longer applies). A new flag in the thread also wakes its snoozed flag task,
    otherwise it would not make itself known at all."""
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
    """Remembers which messages are flagged now – including those the run did not read (other folder,
    file not downloaded) but which Mail's index still lists as flagged. The caller holds the transaction."""
    current = {m["id"] for m in flagged}
    elsewhere = sorted((_flagged_before(db) or set()) - current)
    current |= {rowid for rowid, flag in mailbox.flag_states(cfg, elsewhere).items() if flag}
    set_meta(db, "flagged", json.dumps(sorted(current)))


def close_unflagged(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> set[str]:
    """A task created from a flag closes when you remove the flag in Mail – i.e. when the message had it at
    the previous run and Mail's index now says it does not. A message moved elsewhere still has its flag,
    a message the index does not currently know closes nothing, and a task you reopened yourself after
    removing the flag is not closed again."""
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


# ---- snoozed tasks ----------------------------------------------------------

WAKE_NOW = "1970-01-01T00:00"  # a snooze that already expired: wake() clears and announces it on the next run


def wake(db: sqlite3.Connection, now: dt.datetime) -> list[sqlite3.Row]:
    """Tasks snoozed until a moment that has come return to the open ones. Returns them
    (id, text, sender, link, day) so they can be announced and their note regenerated."""
    rows = db.execute(
        f"SELECT i.id, i.text, m.sender, m.link, m.account, {RUN_DAY} AS day "
        "FROM items i JOIN runs r ON r.id = i.run_id "
        "LEFT JOIN messages m ON m.id = i.message_id WHERE i.status = 'open' AND i.snoozed_until IS NOT NULL "
        "AND i.snoozed_until != 'thread' AND i.snoozed_until <= ?", (f"{now:%Y-%m-%dT%H:%M}",)).fetchall()
    with db:  # coming back from a snooze is movement: the "still stands?" question counts from it
        for r in rows:
            db.execute("UPDATE items SET snoozed_until = NULL, kept_at = ? WHERE id = ?", (now.isoformat(), r["id"]))
    return rows


def wake_threads(db: sqlite3.Connection, conversations: set[int]) -> None:
    """A new message arrived in the thread → tasks snoozed "until something happens in the thread" are due:
    the next wake() wakes them (and announces them). The caller holds the transaction."""
    if conversations:
        db.execute(
            "UPDATE items SET snoozed_until = ? WHERE snoozed_until = 'thread' AND message_id IN "
            f"(SELECT id FROM messages WHERE conversation IN ({','.join('?' * len(conversations))}))",
            [WAKE_NOW, *sorted(conversations)])


# ---- invitations ------------------------------------------------------------

def close_invites(db: sqlite3.Connection, sent: list[Message], now: dt.datetime) -> set[str]:
    """An invitation stops waiting when a reply to it was sent (Accepted:/Declined:/Tentative:), or
    when the meeting has passed. One reply belongs to one invitation: the one from the same thread, otherwise
    the newest older invitation with the same title from the person the reply goes to. An invitation
    you reopened yourself (kept_at) is closed only by a reply sent after that."""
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
    """The organiser cancelled the meeting → their older open invitation with the same title closes (not
    a new invitation after the cancellation, nor one you reopened yourself after it). The sender can be
    spoofed, so an invitation with a known UID is closed only by a cancellation with the same UID; by thread
    and address only older invitations with no stored UID. The caller holds the transaction."""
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


# ---- stale tasks --------------------------------------------------------------

def stale_tasks(scope: Scope, now: dt.datetime) -> list[sqlite3.Row]:
    """Open tasks nothing happened to for `stale_days` and nobody has asked about yet.
    Marks them as asked and returns them. ("Still open" on a task refreshes its last-change date.)"""
    db, limit = scope.db, (now - dt.timedelta(days=scope.cfg["stale_days"])).isoformat()
    rows = db.execute(
        "SELECT i.id, i.text, m.sender FROM items i JOIN runs r ON r.id = i.run_id "
        "LEFT JOIN messages m ON m.id = i.message_id WHERE i.kind = 'action' AND i.status = 'open' "
        f"AND i.snoozed_until IS NULL AND {TOUCHED} <= :limit AND (i.asked_at IS NULL OR i.asked_at < {TOUCHED}) "
        f"AND {SHOWN}", scope.params(limit=limit)).fetchall()
    with db:
        for r in rows:
            db.execute("UPDATE items SET asked_at = ? WHERE id = ?", (now.isoformat(), r["id"]))
    return rows
