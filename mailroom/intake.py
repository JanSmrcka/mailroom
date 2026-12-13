"""What a run finds in Mail: which messages are new and should go to the model."""

from __future__ import annotations

import datetime as dt
import sqlite3
from dataclasses import dataclass

from . import mailbox, notifications, store, tracking
from .sources import Message

SENT_DAYS = 14        # how far back sent mail is read (context, waiting for a reply)
FLAG_DAYS = 60        # how old flagged messages still count as tasks
FIRST_RUN_HOURS = 24  # first run: older mail counts as handled
CATCHUP_DAYS = 30     # after a long pause, catch up at most this many days; older mail is skipped
OVERLAP = dt.timedelta(hours=1)  # how much the window after a pause overlaps the previous run
PATIENCE = dt.timedelta(minutes=30)  # how long to wait for the file of a message the index already knows


@dataclass
class Intake:
    """What the run found in Mail."""
    since: dt.datetime        # since when mail counts as new
    window: list[Message]        # all received messages in the searched window
    messages: list[Message]      # the new ones among them (not summarised yet)
    sent_window: list[Message]   # sent within SENT_DAYS
    sent_new: list[Message]      # the ones among them new since the last run (promises, replies)
    sent: list[Message]          # sent ones that go to the model: new + context for new messages
    flagged: list[Message]       # flagged messages within FLAG_DAYS
    flag_new: list[Message]      # the ones among them that still need a task
    flag_since: dt.datetime
    batch: list[Message]         # what goes to the model, newest first
    rowid: int                # how far Mail had got with saving messages when the run looked
    state: str = ""           # fingerprint of Mail's state at that moment (see mailbox.signature)
    epoch: dt.datetime | None = None   # since when mail belongs in the overview (first run); older mail is handled
    pending: bool = False     # the index knows a new message whose file Mail has not downloaded yet


def collect(db: sqlite3.Connection, cfg: dict, now: dt.datetime, hours: float | None,
            readonly: bool = False) -> Intake:
    """Picks from Mail what needs processing.

    A message is new when the database does not know it yet. It is recognised by Message-ID (and direction:
    received / sent), so a move to another folder or a rebuild of Mail's index duplicates nothing; the index ID
    decides only for messages without a Message-ID. The search window reaches `lookback_hours` back
    and, after a longer pause, up to the previous run; mail from before the first run is never taken.
    --hours and the first run go by time. `readonly` = write nothing (--dry-run)."""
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

    # A known message has the same Message-ID, direction and receipt time. A different time = a different message that
    # only copied the Message-ID (it must not silence itself with it, nor take over another message's place).
    stored: dict[tuple, set] = {}
    for link, sent, received in db.execute("SELECT link, sent, received FROM messages WHERE link != ''"):
        stored.setdefault((link, sent), set()).add(store.instant(received))  # instant, not text: zone may change
    seen_links = {(r[0], r[1]) for r in db.execute("SELECT link, sent FROM seen WHERE link != ''")} - set(stored)
    by_id = {r[0] for r in db.execute("SELECT id FROM messages UNION SELECT id FROM seen")}
    legacy = {r[0] for r in db.execute("SELECT id FROM seen WHERE link IS NULL")}  # from before Message-ID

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
    # Sent: new ones (what I wait for, what I replied to) + anything in threads of new messages (context)
    threads = {m["conversation"] for m in messages}
    sent_new = [m for m in sent_window if fresh(m)]
    for m in sent_new:
        m["new"] = True  # just sent, not only context for new mail (promises are taken only from such)
    sent = [m for m in sent_window if m in sent_new or m["conversation"] in threads]
    # Flag in Mail: an older message without a task goes back to processing (not with --hours)
    flag_new = tracking.pick_flagged(db, flagged, {m["id"] for m in messages})
    batch = sorted(messages + sent + flag_new, key=lambda m: m["received"], reverse=True)
    return Intake(since, window, messages, sent_window, sent_new, sent, flagged, flag_new, flag_since, batch,
                  rowid, state, epoch, _waiting_for_files(db, missing, now))


def _epoch(db: sqlite3.Connection) -> dt.datetime | None:
    """Since when mail belongs in the overview: the start of the first run. Older mail was taken as handled
    at install and must not be summarised later either, when the search window stretches into the past."""
    value = store.get_meta(db, "epoch") or db.execute("SELECT min(since) FROM runs").fetchone()[0]
    return dt.datetime.fromisoformat(value) if value else None


def _backlog_start(db: sqlite3.Connection, cfg: dict, now: dt.datetime, last: dt.datetime | None,
                   epoch: dt.datetime | None) -> dt.datetime:
    """Where to catch up from: the previous run (the Mac was off, runs failed) and the oldest message
    Mail has saved late since then (it was closed or offline). At most CATCHUP_DAYS."""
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
    """The index knows a new message but Mail has not downloaded its file yet: Mail's state then does not count
    as processed and the next run looks again. Waits at most PATIENCE – whatever is not downloaded by
    then is picked up by a run once the file appears and something moves in Mail."""
    accepted = int(store.get_meta(db, "mail_rowid") or 0)
    since = store.get_meta(db, "missing_since")
    return any(r > accepted for r in missing) and not (since and now - dt.datetime.fromisoformat(since) > PATIENCE)
