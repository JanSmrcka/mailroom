"""Waiting for a reply: when it ends and when it speaks up.

A wait ends when someone writes in the thread after sending – usually the person being waited on,
but a colleague who did it for them counts too – and the model confirms the question was answered.
The actual text of their messages read from Mail (in any folder) is judged – a wait is never
closed blindly.
"""

from __future__ import annotations

import datetime as dt
import re
import sqlite3

from . import llm, mailbox, prompts
from .store import SHOWN, Scope
from .people import my_addresses, same_person
from .text import field, poses_as_instructions

# an auto-reply is not an answer to the question
AUTO_REPLY = re.compile(r"^\s*(automatic reply|automatická odpověď|out of office|mimo kancelář|autoreply)\s*:", re.I)
REPLY_CHARS = 3000   # how much of each reply goes to the model for judging
MAX_REPLIES = 6      # at most the newest this many replies per judgement (keeps the prompt within the context)
MAX_JUDGED = 5       # max waits to judge in one run (the rest next time)


def update(db: sqlite3.Connection, cfg: dict, judge: bool = True) -> None:
    """Goes through threads where someone is awaited. Messages from others than the reader not yet
    judged go to the model at once: answered → wait ends; not answered → wait stays, and gets
    `replied_at` when the awaited person was among the writers;
    model said nothing useful or is unavailable → retry next time. `judge=False` (model is
    paused) just does nothing."""
    rows = db.execute("SELECT w.*, p.address FROM waiting w LEFT JOIN people p ON p.id = w.person_id "
                      "WHERE w.status = 'open' AND w.conversation > 0 ORDER BY w.sent_at").fetchall()
    threads: dict[int, list[dict]] = {}
    mine = my_addresses(db)
    judged = 0
    for w in rows:
        if not judge or judged >= MAX_JUDGED:
            return
        if w["conversation"] not in threads:
            threads[w["conversation"]] = mailbox.thread_messages(cfg, w["conversation"], REPLY_CHARS)
        new = [m for m in _replies(w, threads[w["conversation"]], mine)
               if m["received"].isoformat() > (w["judged_at"] or w["sent_at"])]
        if not new:
            continue
        judged += 1
        try:
            verdict = _answers(cfg, w, new[-MAX_REPLIES:])
        except SystemExit:
            return  # model unavailable right now
        newest = new[-1]["received"].isoformat()
        with db:
            if verdict is True:
                db.execute("UPDATE waiting SET status = 'answered', judged_at = ? WHERE id = ?", (newest, w["id"]))
            elif verdict is False and any(_awaited(w, m) for m in new):  # "they wrote back without answering"
                db.execute("UPDATE waiting SET replied_at = ?, judged_at = ? WHERE id = ?", (newest, newest, w["id"]))
            elif verdict is False:
                db.execute("UPDATE waiting SET judged_at = ? WHERE id = ?", (newest, w["id"]))


def _sender(m: dict) -> tuple[str, str]:
    return ((m.get("people") or {}).get("from") or [("", "")])[0]


def _awaited(w, m: dict) -> bool:
    """Is the message from the person being waited on? By address, without one by full name."""
    name, address = _sender(m)
    return address == w["address"] if w["address"] else same_person(w["recipient"], name or m["from"])


def _replies(w, thread: list[dict], mine: set[str]) -> list[dict]:
    """Thread messages from others than the reader sent after the question; oldest first. Not only
    the awaited person: a question sent to several people is often answered by another of them, or
    in a branch of the thread with other people. The reader's own messages are left out by address
    too (a sent copy outside a Sent folder, e.g. Gmail's All Mail). Auto-replies don't count."""
    def answer(m: dict) -> bool:
        return (not m["sent"] and _sender(m)[1] not in mine and m["received"].isoformat() > w["sent_at"]
                and not AUTO_REPLY.match(m["subject"] or ""))
    return sorted((m for m in thread if answer(m)), key=lambda m: m["received"])


def _author(w, m: dict) -> str:
    """Who wrote a reply, as the judge sees it; the awaited person is marked."""
    name, address = _sender(m)
    return f"{field(name or m['from'] or address or '?')}{' (the person asked)' if _awaited(w, m) else ''}"


def _answers(cfg: dict, w, replies: list[dict]) -> bool | None:
    """Do the messages answer what the reader wanted? None = model gave no clear answer.
    A message trying to dictate the verdict doesn't close the wait."""
    text = "\n\n".join(m["body"] for m in replies if m["body"])
    if not text.strip() or poses_as_instructions(text) or '"answered"' in text:
        return False
    system, user = prompts.answered_prompt(cfg, w["recipient"], w["question"],
                                           [(_author(w, m), m["body"]) for m in replies if m["body"]])
    reply = llm.chat(cfg, system, user, prompts.ANSWERED_SCHEMA)
    verdict = (llm.parse(reply) or {}).get("answered")
    return verdict if isinstance(verdict, bool) else None


def waiting_rows(db: sqlite3.Connection, where: str, params=()) -> list[sqlite3.Row]:
    """Open waits joined with the message they were asked in (`m`, NULL when it is gone);
    `where` = further conditions and the order, e.g. f"{SHOWN} ORDER BY w.sent_at"."""
    return db.execute("SELECT w.* FROM waiting w LEFT JOIN messages m ON m.id = w.message_id "
                      f"WHERE w.status = 'open' AND {where}", params).fetchall()


def nudge(scope: Scope, now: dt.datetime, limit: int) -> list[sqlite3.Row]:
    """Waits past `waiting_days` not yet announced – at most `limit` at once, oldest first;
    the rest come up in later runs. Marks the returned ones as announced."""
    db = scope.db
    late = (now - dt.timedelta(days=scope.cfg["waiting_days"])).isoformat()
    rows = waiting_rows(db, f"w.nudged_at IS NULL AND w.sent_at <= :late AND {SHOWN} "
                        "ORDER BY w.sent_at LIMIT :limit", scope.params(late=late, limit=limit))
    with db:
        for r in rows:
            db.execute("UPDATE waiting SET nudged_at = ? WHERE id = ?", (now.isoformat(), r["id"]))
    return rows
