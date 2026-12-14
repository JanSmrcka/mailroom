"""E-mail drafts written by the model: a reply to a message, and a follow-up when waiting for a reply.

Returns the text and data the UI uses to open a reply in Mail. Nothing is sent.
"""

from __future__ import annotations

import datetime as dt
import re

from . import llm, prompts
from .sources import account_on
from .store import Scope, opened
from .text import poses_as_instructions, quoted, shorten


EARLIER = 4           # how many earlier thread messages the draft sees
EARLIER_CHARS = 700   # how much of each


def draft_reply(cfg: dict, item_id: int) -> dict:
    """Draft reply to the e-mail the item came from. The model also sees a few earlier thread
    messages so it doesn't repeat what was already said."""
    with opened() as db:
        row = db.execute(
            "SELECT i.text, i.kind, m.id, m.sent, m.sender, m.subject, m.body, m.account, m.mailbox, m.link, "
            "m.conversation, m.received, t.state FROM items i JOIN messages m ON m.id = i.message_id "
            "LEFT JOIN threads t ON t.conversation = m.conversation WHERE i.id = ?", (item_id,)).fetchone()
        if not row or not row["body"]:
            raise SystemExit("K položce už není uložený text e-mailu (starší než body_retention_days).")
        if not account_on(cfg, row["account"] or ""):
            raise SystemExit(f"Účet {row['account']} je vypnutý – z jeho pošty koncept nevznikne.")
        if row["conversation"] in Scope(db, cfg).off_threads():
            row = {**dict(row), "state": None}  # thread state may describe mail of an account that is off
        earlier = [m for m in db.execute(
            "SELECT sent, sender, received, body, account FROM messages WHERE conversation = ? AND id != ? "
            "AND received < ? AND body IS NOT NULL ORDER BY received DESC LIMIT ?",
            (row["conversation"], row["id"], row["received"], EARLIER * 10))
            if account_on(cfg, m["account"] or "")][:EARLIER]  # a disabled account gives the model nothing
    text = llm.chat(cfg, prompts.draft_system(cfg), reply_prompt(cfg, row, earlier))
    return _draft(text, row["id"], bool(row["sent"]), row)


def reply_prompt(cfg: dict, row, earlier: list) -> str:
    """What the model gets for a reply: the task, the thread state, earlier messages and the e-mail itself.
    `row` and each of `earlier` need the columns read in draft_reply."""
    me = prompts.reader_name(cfg) or "the reader"
    history = "".join(
        f"\n{me + ' (the reader)' if m['sent'] else m['sender']} · {m['received'][:16].replace('T', ' ')}\n"
        f"{quoted(shorten(m['body'], EARLIER_CHARS))}\n" for m in reversed(earlier))
    return (
        (f"What the reader needs to do:\n{quoted(row['text'])}\n" if row["kind"] == "action" else "")
        + (f"Where the thread stands:\n{quoted(row['state'])}\n" if row["state"] else "")
        + (f"\nEARLIER IN THE THREAD (oldest first){history}" if history else "")
        + ("\nThe e-mail below was written by the reader; draft a follow-up to it.\n" if row["sent"] else "")
        + f"\nE-MAIL TO REPLY TO\nFrom: {row['sender']}\nSubject: {row['subject']}\n\n{quoted(row['body'])}"
    )


def draft_followup(cfg: dict, waiting_id: int) -> dict:
    """Polite follow-up for an item from „Waiting for reply“ (a reply to one's own sent message)."""
    with opened() as db:
        row = db.execute(
            "SELECT w.*, m.body, m.account, m.mailbox FROM waiting w "
            "LEFT JOIN messages m ON m.id = w.message_id WHERE w.id = ?", (waiting_id,)).fetchone()
    if not row:
        raise SystemExit(f"Čekání {waiting_id} neexistuje.")
    if not account_on(cfg, row["account"] or ""):
        raise SystemExit(f"Účet {row['account']} je vypnutý – z jeho pošty koncept nevznikne.")
    days = (dt.datetime.now().astimezone() - dt.datetime.fromisoformat(row["sent_at"])).days
    person = re.sub(r"^(Ext|External)\s+", "", row["recipient"])
    user = (f"The reader is waiting for: {person}\nWhat is still needed: {row['question']}\n"
            f"The original e-mail was sent {days} day(s) ago, subject: {row['subject']}\n"
            + (f"\nORIGINAL E-MAIL (written by the reader)\n{quoted(row['body'])}" if row["body"] else ""))
    text = llm.chat(cfg, prompts.followup_system(cfg), user)
    return _draft(text, row["message_id"], True, row)


# what in a draft deserves a second look when it wasn't in the original e-mail
RISKY = (("a link", re.compile(r"(?i)https?://|www\.")),
         ("an account number", re.compile(r"\b[A-Z]{2}\d{2}[ ]?(?:\d{4}[ ]?){3,7}\d{0,4}\b|\b\d{2,10}/\d{4}\b")))


def _draft(text: str, message_id: int, sent: bool, row) -> dict:
    """Draft for the UI: text + the Mail message being replied to. `caution` flags a link or account
    number the draft took from somewhere other than the task – the e-mail may have planted it."""
    text = text.strip()
    asked = f"{row['question'] if 'question' in row.keys() else row['text']}"
    risky = [label for label, pattern in RISKY if pattern.search(text) and not pattern.search(asked)]
    caution = f"The draft contains {' and '.join(risky)} – check it." if risky else None
    if not sent and poses_as_instructions(row["body"]):
        caution = "The e-mail contains text aimed at an assistant – read the draft carefully."
    return {"text": text, "id": message_id, "sent": sent, "account": row["account"], "mailbox": row["mailbox"],
            "link": row["link"], "caution": caution}
