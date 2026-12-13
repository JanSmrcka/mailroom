"""One run: what is new in Mail → model → database → notes → notifications → cleanup.

The agent looks often (every minute). When nothing changed in Mail, the run only does the time-driven
work (meetings, past invitations, morning digest) and does not read Mail at all. The model is called only
when something new arrives, and at most once per `model_gap_minutes`.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3

from . import jobs, llm, mailbox, meetings, notes, notifications, prompts, review, rules, store, tracking, waiting
from .ingest import save_run
from .intake import Intake, collect
from .sources import account_on
from .summarize import summarize
from .text import poses_as_instructions

MEETING_HOURS = 48    # how far ahead meetings are tracked
# A batch that classification keeps failing on (an e-mail the model or saving cannot handle): after this
# many failures messages go to the model one at a time, after more they are saved unclassified
SINGLY_AFTER, GIVE_UP_AFTER = 2, 4


def run(cfg: dict, hours: float | None, dry_run: bool) -> None:
    """A regular run takes mail since last time; `hours` re-summarises a fixed window (manual fix, closes
    nothing and notifies nothing); `dry_run` only prints what would go to the model."""
    with store.opened() as db:
        now = dt.datetime.now().astimezone()
        if not dry_run and not hours:
            jobs.process_jobs(db, cfg)  # what the UI ordered, handle right away
            if not store.get_meta(db, "accounts"):
                remember_accounts(db, cfg)  # even without new mail: the UI needs them for the switch
            if store.get_meta(db, "mail_state") == mailbox.signature(cfg):
                return tick(db, cfg, now)
        _run(db, cfg, now, hours, dry_run)


def tick(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> None:
    """Run when nothing changed in Mail: only the time-driven work. Prints nothing (runs every minute)."""
    days = tracking.close_invites(db, [], now) | wake(db, cfg, now)  # a meeting has passed meanwhile, a snooze expired
    with db:
        store.set_meta(db, "last_run", now.isoformat())
        _mark_for_export(db, days)
    try:
        export_pending(db, cfg)
    finally:  # an unavailable vault must not stop meeting alerts or the backup
        upkeep(db, cfg, now)
    settle(db)


def wake(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> set[str]:
    """Returns tasks whose snooze expired to the open ones and notifies about them. Returns days to regenerate."""
    woken = tracking.wake(db, now)
    notifications.notify_woken(cfg, [r for r in woken if not r["account"] or account_on(cfg, r["account"])])
    return {r["day"] for r in woken}


def upkeep(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> None:
    """What happens after every regular run: notifications (meeting, long wait, stale tasks), morning
    digest, weekly review, cleanup and backup."""
    meetings.prep_meetings(db, cfg, now, meetings.current(db, now, MEETING_HOURS), remember=False)
    notifications.notify_waiting(cfg, waiting.nudge(db, cfg, now, notifications.MAX_PER_RUN), now)
    notifications.notify_stale(cfg, tracking.stale_tasks(db, cfg, now))
    notifications.digest(db, cfg, now)
    if store.get_meta(db, "last_prune") != f"{now:%Y-%m-%d}":  # once a day is enough
        store.prune(db, cfg, now)
        with db:
            store.set_meta(db, "last_prune", f"{now:%Y-%m-%d}")
    store.backup(db, cfg, now)
    review.weekly(db, cfg, now)


def settle(db: sqlite3.Connection, **meta) -> None:
    """The run finished completely without an error. Only now is the recorded error cleared (otherwise the same
    error would be reported on every run) and what holds only after a full run written."""
    with db:
        if store.get_meta(db, "last_error") is not None:  # no write every minute when there was none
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

    if wait:  # the model ran a moment ago: new mail waits and is summarised all at once
        print(f"Model běžel před chvílí – {len(mail.batch)} zpráv počká ještě {round(wait.total_seconds() / 60) or 1} min.")
        days, created = set(), []
    else:
        days, created = classify(db, cfg, mail, now)
    # What depends only on the database and the batch (Mail is not needed), right away – so it is done before
    # the mail is declared processed. With --hours nothing is marked.
    if not hours:
        days |= tracking.mark_replied(db, mail.sent_new) | wake(db, cfg, now)
    days |= tracking.close_invites(db, mail.sent_window, now)
    # From now on the mail is processed: whatever fails next does not call the model again and is retried next time
    held = bool(wait) or mail.pending  # Mail's state is not fully processed yet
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
    else:  # the Mail fingerprint is remembered only after a full run: until then the next run looks again
        settle(db, mail_state=None if held else mail.state)


def flags(db: sqlite3.Connection, cfg: dict, mail: Intake, now: dt.datetime, deferred: bool) -> None:
    """Mail flags vs. tasks: a restored flag reopens the task, a removed one closes it. Messages that
    are still waiting for their flag task in a deferred batch are not remembered as "already seen"."""
    days = tracking.reopen_flagged(db, mail.flagged, now) | tracking.close_unflagged(db, cfg, now)
    waiting = {m["id"] for m in mail.flag_new} if deferred else set()
    with db:
        tracking.remember_flagged(db, cfg, [m for m in mail.flagged if m["id"] not in waiting])
        _mark_for_export(db, days)


def model_wait(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> dt.timedelta | None:
    """How long to leave the model alone so `model_gap_minutes` passes between its runs (failed ones too)."""
    last = store.get_meta(db, "last_model")
    left = dt.datetime.fromisoformat(last) + dt.timedelta(minutes=cfg["model_gap_minutes"]) - now if last else None
    return left if left and left > dt.timedelta(0) else None


def annotate(db: sqlite3.Connection, cfg: dict, batch: list[dict]) -> None:
    """Adds what the model needs to know on top: rules, attachment text and threads."""
    rules.apply_rules(db, batch)
    if cfg["attachment_chars"]:
        for m in batch:
            if m["attachments"] and not m["sent"]:
                m["attachment_texts"] = mailbox.attachment_texts(cfg, m, cfg["attachment_chars"])
                m["suspect"] = m["suspect"] or any(poses_as_instructions(f"{name}\n{text}")
                                                   for name, text in m["attachment_texts"])
    # thread labels for the model; for a thread's first message also its current state and tasks already from it
    # a thread that touches an account that is off gives the model nothing it wrote about that account
    hidden = off_threads(db, cfg)
    states = {c: s for c, s in db.execute("SELECT conversation, state FROM threads") if c not in hidden}
    tasks: dict[int, list[str]] = {}
    for conversation, text in db.execute(
            "SELECT m.conversation, i.text FROM items i JOIN messages m ON m.id = i.message_id "
            "WHERE i.kind = 'action' AND i.status = 'open' ORDER BY i.id"):
        if conversation not in hidden:
            tasks.setdefault(conversation, []).append(text)
    labels: dict[int, str] = {}
    for m in batch:
        if m["conversation"] not in labels:
            labels[m["conversation"]] = f"T{len(labels) + 1}"
            m["tstate"] = states.get(m["conversation"])
            m["topen"] = tasks.get(m["conversation"])
        m["tlabel"] = labels[m["conversation"]]


def off_threads(db: sqlite3.Connection, cfg: dict) -> set[int]:
    """Conversations with a stored message from an account that is off."""
    return {c for c, account in db.execute("SELECT DISTINCT conversation, account FROM messages")
            if not account_on(cfg, account or "")}


def classify(db: sqlite3.Connection, cfg: dict, mail: Intake, now: dt.datetime) -> tuple[set[str], list[int]]:
    """Has the model sort the batch and saves the result. Returns days to regenerate and IDs of new items."""
    if not mail.batch:
        return set(), []
    with db:  # the attempt counts even if it fails – otherwise a failing model would be called every minute
        store.set_meta(db, "last_model", now.isoformat())
    failures = int(store.get_meta(db, "model_failures") or 0)
    try:
        if failures >= GIVE_UP_AFTER:  # not even one at a time works: save without the model so mail does not get stuck
            print(f"Dávka selhala {failures}× – ukládám ji neroztříděnou.")
            summary = {key: [] for key in prompts.SCHEMA["required"]}
        else:
            print(f"Shrnuji pomocí {cfg['model']} …" + (" (po jedné zprávě)" if failures >= SINGLY_AFTER else ""))
            summary = summarize(mail.batch, cfg, singly=failures >= SINGLY_AFTER)
        notes.import_notes(db, cfg)
        result = save_run(db, cfg, summary, mail.batch, mail.since, now)
    except llm.Unavailable:
        raise  # the model is not running: not the batch's fault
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
    """Records which messages are summarised and which notes await regeneration. The first run
    is remembered in full, even if started with --hours. `deferred` = the batch still waits for the model:
    its messages stay new. While the batch waits or Mail has not downloaded all new messages,
    the mark of how far Mail got with saving does not move either – otherwise older mail fetched late
    would never be found."""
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
    """Remembers the account names in the mailbox: the UI shows them for switching off, even when it may
    not read mail itself."""
    try:
        names = mailbox.accounts(cfg)
    except (SystemExit, sqlite3.Error):
        return
    with db:
        store.set_meta(db, "accounts", json.dumps(names, ensure_ascii=False))


def _mark_for_export(db: sqlite3.Connection, days: set[str]) -> None:
    """Adds days to the notes awaiting regeneration. The caller holds the transaction."""
    pending = set(json.loads(store.get_meta(db, "export_days") or "[]")) | days
    store.set_meta(db, "export_days", json.dumps(sorted(pending)) if pending else None)


def export_pending(db: sqlite3.Connection, cfg: dict) -> None:
    """Regenerates the notes of days that changed. When that fails (vault unavailable), the days
    stay recorded and are retried on the next run."""
    days = json.loads(store.get_meta(db, "export_days") or "[]")
    for day in days:
        path = notes.export_day(db, cfg, day)
        print(f"Hotovo: {path}" if path else f"Poznámka dne {day} je prázdná – zrušena.")
    if days:
        with db:
            store.set_meta(db, "export_days", None)
