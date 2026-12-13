"""Saving one run: the model's answer and fixed rules produce items in the database.

The model sorts, but the rules here have the last word: bulk mail and invitations are not tasks,
a flag is always a task, no received message drops out of the digest, and a task that already exists
is neither overwritten nor duplicated.
"""

from __future__ import annotations

import datetime as dt
import re
import sqlite3

from . import people, tracking
from .sources import Message
from .store import CLOSABLE, RUN_DAY, marks
from .text import (QUOTE_WORDS, clean, find_quote, has_passed, plain,
                   poses_as_instructions, stands_whole, thread_title)

DAY = re.compile(r"\d{4}-\d\d-\d\d")
# explicit deadline only – ordinary words ("hosted by", "od 10 do 12") do not make a date a task deadline
DEADLINE = re.compile(r"(?i)\b(deadline|due date|due by|no later than|uzávěrk\w*|nejpozději"
                      r"|termín (?:pro|na|k|odevzdání|dodání|podání|splnění))")


# Exact details the model can take from nowhere but the e-mail: long numbers (account, phone,
# order), e-mail addresses and servers from links
EXACT = re.compile(r"\d{9,}|[\w.+-]+@[\w-]+(?:\.[\w-]+)+|(?:[a-z][a-z0-9+.-]{1,20}://|www\.)[^\s/<>()\[\]\"']+", re.I)
_GROUPED = re.compile(r"(?<![\d/:-])(?<!\d\.)\d+(?:[ \u00a0]\d+(?![\w/:-]|\.\d))+")


def grounded(text, msg: dict) -> bool:
    """Do the exact details in the model's text (see EXACT) really appear in the e-mail the model talks about?
    Spaces inside numbers are ignored (an IBAN in groups of four or in one piece is the same)."""
    def squeezed(value: str) -> str:
        return _GROUPED.sub(lambda m: m[0].replace(" ", "").replace("\u00a0", ""), value).lower()

    raw = "\n".join([msg.get("subject") or "", msg.get("from") or "", msg.get("to") or "",
                     msg.get("cc") or "", msg.get("body") or ""]
                    + [f"{name}\n{body}" for name, body in msg.get("attachment_texts", [])]).lower()
    source = squeezed(raw)
    return all((found[0].isdigit() and stands_whole(found[0], raw)) or stands_whole(found[0].rstrip(".,;:"), source)
               for found in EXACT.finditer(squeezed(str(text or ""))))


def evidence(quote, msg: dict) -> str | None:
    """Quote the model backs a task with – only if it really appears in the e-mail (or its attachment);
    stored as it stands in the e-mail, not as the model rewrote it."""
    texts = [msg.get("body") or ""] + [body for _, body in msg.get("attachment_texts", [])]
    where = find_quote(quote, *texts)
    if not where:
        return None
    n, start, end = where
    return plain(texts[n][start:end])[:QUOTE_WORDS * 12] or None


def save_run(db: sqlite3.Connection, cfg: dict, summary: dict, batch: list[Message],
             since: dt.datetime, now: dt.datetime) -> tuple[set[str], list[int]]:
    """Saves the run. For messages summarized before (--hours) it replaces notes and dates but leaves
    tasks alone: a task leaves the database only when the user ticks it off.
    Returns the days whose note must be regenerated, and the IDs of newly created items."""
    run = _Run(db, cfg, batch, now)
    with db:
        run.begin(since)
        run.save_threads(summary.get("threads", []))
        run.save_waiting(summary.get("waiting_for", []))
        run.save_promises(summary.get("promises", []))
        run.save_classified(summary)
        for m in sorted(batch, key=lambda m: m["received"]):  # invitation before its cancellation
            if not m["sent"]:
                run.save_flag(m)
                run.save_invitation(m)
        run.save_unplaced()
    return run.days | {f"{now:%Y-%m-%d}"}, run.created


class _Run:
    """Run in progress: the message batch, what the database already knows about it, and what the run created."""

    def __init__(self, db: sqlite3.Connection, cfg: dict, batch: list[Message], now: dt.datetime):
        self.db, self.cfg, self.batch, self.now = db, cfg, batch, now
        self.ids = [m["id"] for m in batch]
        self.created: list[int] = []   # IDs of new items
        self.acted: set[int] = set()   # messages that got a task in this run

    def _ids_where(self, sql: str) -> set:
        """First column of a query limited to the batch messages ({ids} = their IDs)."""
        return {r[0] for r in self.db.execute(sql.format(ids=marks(self.ids)), self.ids)}

    def _message(self, number) -> dict | None:
        """Message the model refers to by its EMAIL number."""
        valid = isinstance(number, int) and 1 <= number <= len(self.batch)
        return self.batch[number - 1] if valid else None

    def _insert(self, kind: str, message_id, text: str, due=None, priority=None, quote=None) -> None:
        if kind == "action":
            self.acted.add(message_id)
        self.created.append(self.db.execute(
            "INSERT INTO items (run_id, message_id, kind, text, due, priority, created_at, quote) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (self.run_id, message_id, kind, text, due, priority, self.now.isoformat(), quote)).lastrowid)

    # ---- run steps, in the order save_run calls them

    def begin(self, since: dt.datetime) -> None:
        """Creates the run and moves the batch messages into it; drops their earlier notes and dates."""
        self.has_action = self._ids_where(
            "SELECT DISTINCT message_id FROM items WHERE kind = 'action' AND message_id IN ({ids})")
        self.has_invite = self._ids_where(
            "SELECT DISTINCT message_id FROM items WHERE kind = 'invite' AND message_id IN ({ids})")
        self.days = self._ids_where(
            f"SELECT DISTINCT {RUN_DAY} FROM messages m JOIN runs r ON r.id = m.run_id WHERE m.id IN ({{ids}})")
        db = self.db
        stored = self._ids_where("SELECT id FROM messages WHERE id IN ({ids})")
        tracking.wake_threads(db, {m["conversation"] for m in self.batch if not m["sent"] and m["id"] not in stored})
        # A sent message that is in the batch only as context for new mail stays in its own run
        # (otherwise its promise would jump into today's note with every reply in the thread)
        moved = [m for m in self.batch if not (m["sent"] and not m.get("new") and m["id"] in stored)]
        ids = [m["id"] for m in moved]
        self.run_id = db.execute("INSERT INTO runs (at, since, model) VALUES (?, ?, ?)",
                                 (self.now.isoformat(), since.isoformat(), self.cfg["model"])).lastrowid
        db.execute(f"DELETE FROM items WHERE kind NOT IN {CLOSABLE} AND message_id IN ({marks(ids)})", ids)
        db.execute(f"UPDATE items SET run_id = ? WHERE message_id IN ({marks(ids)})", [self.run_id] + ids)
        db.executemany(
            "INSERT INTO messages (id, run_id, sent, conversation, received, sender, subject, link, "
            "body, account, mailbox, address, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET "
            "run_id = excluded.run_id, sender = excluded.sender, subject = excluded.subject, "
            "conversation = excluded.conversation, body = excluded.body, account = excluded.account, "
            "mailbox = excluded.mailbox, address = excluded.address, source = excluded.source",
            [(m["id"], self.run_id, m["sent"], m["conversation"], m["received"].isoformat(), m["sender"],
              m["subject"], m["link"], m["body"], m["account"], m["mailbox"], m.get("address"), m.get("source"))
             for m in moved])
        db.execute("DELETE FROM runs WHERE id NOT IN (SELECT run_id FROM messages) "
                   "AND id NOT IN (SELECT run_id FROM items)")  # runs with nothing left
        for m in self.batch:
            people.link_message(db, m)

    def save_threads(self, states: list[dict]) -> None:
        """Thread states; the first mention of a thread wins (batches go from the newest messages). A thread
        of bulk mail only needs no state."""
        noise = {m["conversation"] for m in self.batch} - {m["conversation"] for m in self.batch if not m["bulk"]}
        done = set(noise)
        for t in states:
            m = self._message(t.get("email"))
            if m and m.get("suspect"):
                continue  # the state would carry what such an e-mail wants into later prompts
            if m and clean(t.get("state")) and m["conversation"] not in done and not poses_as_instructions(t["state"]):
                done.add(m["conversation"])
                self.db.execute(
                    "INSERT INTO threads (conversation, title, state, updated_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(conversation) DO UPDATE SET title = excluded.title, state = excluded.state, "
                    "updated_at = excluded.updated_at",
                    (m["conversation"], thread_title(m["subject"]), plain(t["state"]), self.now.isoformat()))

    def save_waiting(self, entries: list[dict]) -> None:
        """Who the reader is waiting for: only from their sent messages, once per message and person."""
        asked = {(r[0], r[1]) for r in self.db.execute(
            f"SELECT message_id, recipient FROM waiting WHERE message_id IN ({marks(self.ids)})", self.ids)}
        for w in entries:
            m = self._message(w.get("email"))
            who, what = clean(w.get("who")), plain(w.get("what"))
            if not (m and m["sent"] and who and what):
                continue
            person = people.resolve(who, self._addressees(m))
            if not person or (m["id"], person[0] or person[1]) in asked:
                continue  # one can wait only for a person from the thread, not a team or a system
            name = person[0] or person[1]
            asked.add((m["id"], name))
            self.db.execute("INSERT INTO waiting (message_id, conversation, sent_at, recipient, subject, "
                            "question, link, person_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (m["id"], m["conversation"], m["received"].isoformat(), name, m["subject"],
                             what, m["link"], people.remember(self.db, person)))

    def save_promises(self, entries: list[dict]) -> None:
        """What the reader promised to whom in their just-sent message ("I'll send it tomorrow"). Kept apart
        from tasks. An older sent message that is in the batch only as context gives no promises (that
        promise is already tracked or kept), and a message summarized again does not duplicate them."""
        promised = self._ids_where("SELECT DISTINCT message_id FROM items WHERE kind = 'promise' "
                                   "AND message_id IN ({ids})")
        seen = set()
        for entry in entries:
            m = self._message(entry.get("email"))
            what, due = plain(entry.get("what")), str(entry.get("due") or "")[:10]
            if m and m["sent"] and m.get("new") and what and m["id"] not in promised and (m["id"], what) not in seen:
                seen.add((m["id"], what))
                self._insert("promise", m["id"], what, due if DAY.fullmatch(due) else None)

    def _addressees(self, m: dict) -> list[list[tuple]]:
        """Who a sent message may be addressing, by precedence: To, Cc, who wrote in the thread."""
        wrote = [x["people"]["from"][0] for x in self.batch
                 if x["conversation"] == m["conversation"] and not x["sent"] and x["people"]["from"]]
        return [m["people"]["to"], m["people"]["cc"], wrote]

    def save_classified(self, summary: dict) -> None:
        """Tasks, important messages, FYI and dates as the model sorted them."""
        deadlines = self._deadlines(summary["dates"], f"{self.now:%Y-%m-%d}")
        for a in summary["action_items"]:
            due = str(a.get("due") or "")[:10]
            self._add("action", a, a.get("task"), due if DAY.fullmatch(due) else deadlines.get(a.get("email")))
        for kind in ("important", "fyi"):
            for x in summary[kind]:
                self._add(kind, x, x.get("note"))
        for d in summary["dates"]:
            if DAY.match(clean(d.get("date"))):
                self._add("date", d, d.get("what") or "?", clean(d["date"])[:16])

    @staticmethod
    def _deadlines(dates: list[dict], today: str = "") -> dict:
        """E-mail → deadline the model gave only among the dates ("Deadline for …"), not on the task.
        A task from the same e-mail without a deadline gets it. A date that has passed is no deadline."""
        found = {}
        for d in dates:
            day = clean(d.get("date"))[:10]
            if DAY.fullmatch(day) and day >= today and DEADLINE.search(clean(d.get("what"))):
                found.setdefault(d.get("email"), day)
        return found

    def _add(self, kind: str, item: dict, text, due=None) -> None:
        """Item from the model, after the fixed rules have stepped in."""
        msg = self._message(item.get("email"))
        if not msg or msg["sent"]:
            return  # the item must belong to a received e-mail: own sent mail gives no tasks or notes
        if kind == "date" and has_passed(due, self.now):
            return  # a date that has passed does not belong in the digest
        if not grounded(text, msg):
            # account number, address or link that is not in the e-mail: the model carried it from elsewhere
            # (from another batch e-mail posing as this one) – so instead of its text, just a call to read the original
            if kind == "date":
                return
            kind, item, due = "important" if kind == "action" else kind, {}, None
            text = f"Read this e-mail yourself, its summary named details that are not in it: {thread_title(clean(msg['subject']))}"
        invited = (msg.get("invite") or {}).get("method") == "REQUEST"
        if msg["bulk"] or invited:
            if kind == "date":
                return  # a date of a bulk event does not belong in the digest; an invitation has its own item
            kind = "fyi"  # bulk/muted mail and invitations are not tasks, whatever the model says
        elif msg.get("suspect") and kind in ("action", "date"):
            # an e-mail that tries to steer the model gives no task or date – only a notice that it came
            kind, text, item, due = "important", f"Suspicious e-mail, do not act on it: {clean(text)}", {}, None
        elif msg.get("vip") and kind == "fyi":
            kind = "important"  # an "always important" sender never drops into FYI
        text = plain(text)
        if kind == "action" and (msg["id"] in self.has_action or self._tracked(msg, text)):
            return  # the message already has a task (open, done or dismissed), or the thread already tracks it
        priority = None
        if kind in ("action", "important"):
            priority = item.get("priority") if item.get("priority") in ("high", "low") else "normal"
            if msg.get("vip"):
                priority = "high"
            if msg.get("suspect"):
                priority = "normal"  # such an e-mail claims urgency for itself
        if text:  # quote only for a task the model wrote itself (not for the stand-in text above)
            self._insert(kind, msg["id"], text, due, priority, evidence(item.get("quote"), msg) if item else None)

    def _tracked(self, msg: dict, text: str) -> bool:
        """Is there already an open task with the same wording in the thread?"""
        return bool(self.db.execute(
            "SELECT 1 FROM items i JOIN messages m ON m.id = i.message_id WHERE i.kind = 'action' "
            "AND i.status = 'open' AND m.conversation = ? AND i.text = ?", (msg["conversation"], text)).fetchone())

    def save_flag(self, m: dict) -> None:
        """A flag in Mail = I want to do something about it, even if the model sees no task."""
        if not m["flagged"] or m["id"] in self.has_action:
            return
        if m["id"] not in self.acted:
            self._insert("action", m["id"], f"Follow up: {thread_title(clean(m['subject']))}", None, "normal")
        self.db.execute("UPDATE items SET origin = 'flag' WHERE kind = 'action' AND message_id = ? "
                        "AND run_id = ?", (m["id"], self.run_id))

    def save_invitation(self, m: dict) -> None:
        """An invitation awaits a reply (not bulk or past ones); a meeting cancellation closes it."""
        invite = m.get("invite") or {}
        if invite.get("method") == "CANCEL":
            if not m.get("suspect"):  # anyone can send a cancellation; one that tries to steer the model closes nothing
                self.days |= tracking.cancel_invites(self.db, m, self.now)
            return
        start = invite.get("start")
        if invite.get("recurring") and has_passed(start, self.now):
            start = None  # series: the first occurrence is gone, the next is unknown → invitation without a date
        if (invite.get("method") == "REQUEST" and not m["bulk"] and m["id"] not in self.has_invite
                and invite["attendees"] <= self.cfg["invite_max_attendees"] and not has_passed(start, self.now)):
            self._insert("invite", m["id"], thread_title(m["subject"]), start)
            if invite.get("uid"):
                self.db.execute("UPDATE items SET uid = ? WHERE id = ?", (invite["uid"], self.created[-1]))

    def save_unplaced(self) -> None:
        """A message the model did not place even on the second try must not drop out of the digest: FYI
        with its subject; one written directly to the reader goes to important, since nobody judged it."""
        placed = self._ids_where("SELECT message_id FROM items WHERE kind != 'date' AND message_id IN ({ids})")
        mine = people.my_addresses(self.db)
        for n, m in enumerate(self.batch, 1):
            if m["sent"] or m["id"] in placed:
                continue
            direct = any(address in mine for _, address in m["people"]["to"])
            if direct and not m["bulk"]:
                self._add("important", {"email": n}, f"Not sorted by the model, please read: {thread_title(m['subject'])}")
            else:
                self._add("fyi", {"email": n}, m["subject"])
