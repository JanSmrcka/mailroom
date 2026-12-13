"""Koncepty e-mailů psané modelem: odpověď na zprávu a připomínka, když se čeká na odpověď.

Vrací text a údaje, podle kterých UI otevře odpověď v Mailu. Nic se neodesílá.
"""

from __future__ import annotations

import datetime as dt
import re

from . import llm, prompts
from .sources import account_on
from .store import opened
from .text import poses_as_instructions, quoted, shorten


EARLIER = 4           # kolik předchozích zpráv vlákna koncept uvidí
EARLIER_CHARS = 700   # kolik z každé


def draft_reply(cfg: dict, item_id: int) -> dict:
    """Koncept odpovědi na e-mail, ze kterého položka vznikla. Model vidí i pár předchozích
    zpráv vlákna, aby neopakoval, co už zaznělo."""
    with opened() as db:
        row = db.execute(
            "SELECT i.text, i.kind, m.id, m.sent, m.sender, m.subject, m.body, m.account, m.mailbox, m.link, "
            "m.conversation, m.received, t.state FROM items i JOIN messages m ON m.id = i.message_id "
            "LEFT JOIN threads t ON t.conversation = m.conversation WHERE i.id = ?", (item_id,)).fetchone()
        if not row or not row["body"]:
            raise SystemExit("K položce už není uložený text e-mailu (starší než body_retention_days).")
        earlier = [m for m in db.execute(
            "SELECT sent, sender, received, body, account FROM messages WHERE conversation = ? AND id != ? "
            "AND received < ? AND body IS NOT NULL ORDER BY received DESC LIMIT ?",
            (row["conversation"], row["id"], row["received"], EARLIER * 10))
            if account_on(cfg, m["account"] or "")][:EARLIER]  # vypnutý účet modelu nic nedá
    me = prompts.reader_name(cfg) or "the reader"
    history = "".join(
        f"\n{me + ' (the reader)' if m['sent'] else m['sender']} · {m['received'][:16].replace('T', ' ')}\n"
        f"{quoted(shorten(m['body'], EARLIER_CHARS))}\n" for m in reversed(earlier))
    user = (
        (f"What the reader needs to do:\n{quoted(row['text'])}\n" if row["kind"] == "action" else "")
        + (f"Where the thread stands:\n{quoted(row['state'])}\n" if row["state"] else "")
        + (f"\nEARLIER IN THE THREAD (oldest first){history}" if history else "")
        + ("\nThe e-mail below was written by the reader; draft a follow-up to it.\n" if row["sent"] else "")
        + f"\nE-MAIL TO REPLY TO\nFrom: {row['sender']}\nSubject: {row['subject']}\n\n{quoted(row['body'])}"
    )
    text = llm.chat(cfg, prompts.draft_system(cfg), user)
    return _draft(text, row["id"], bool(row["sent"]), row)


def draft_followup(cfg: dict, waiting_id: int) -> dict:
    """Zdvořilá připomínka k položce z „Waiting for reply“ (odpověď na vlastní odeslanou zprávu)."""
    with opened() as db:
        row = db.execute(
            "SELECT w.*, m.body, m.account, m.mailbox FROM waiting w "
            "LEFT JOIN messages m ON m.id = w.message_id WHERE w.id = ?", (waiting_id,)).fetchone()
    if not row:
        raise SystemExit(f"Čekání {waiting_id} neexistuje.")
    days = (dt.datetime.now().astimezone() - dt.datetime.fromisoformat(row["sent_at"])).days
    person = re.sub(r"^(Ext|External)\s+", "", row["recipient"])
    user = (f"The reader is waiting for: {person}\nWhat is still needed: {row['question']}\n"
            f"The original e-mail was sent {days} day(s) ago, subject: {row['subject']}\n"
            + (f"\nORIGINAL E-MAIL (written by the reader)\n{quoted(row['body'])}" if row["body"] else ""))
    text = llm.chat(cfg, prompts.followup_system(cfg), user)
    return _draft(text, row["message_id"], True, row)


# co v konceptu stojí za druhý pohled, když to nestálo v původním e-mailu
RISKY = (("a link", re.compile(r"(?i)https?://|www\.")),
         ("an account number", re.compile(r"\b[A-Z]{2}\d{2}[ ]?(?:\d{4}[ ]?){3,7}\d{0,4}\b|\b\d{2,10}/\d{4}\b")))


def _draft(text: str, message_id: int, sent: bool, row) -> dict:
    """Koncept pro UI: text + zpráva v Mailu, na kterou se odpovídá. `caution` upozorní na odkaz
    nebo číslo účtu, které si koncept vzal odjinud než z úkolu – mohl je podstrčit e-mail."""
    text = text.strip()
    asked = f"{row['question'] if 'question' in row.keys() else row['text']}"
    risky = [label for label, pattern in RISKY if pattern.search(text) and not pattern.search(asked)]
    caution = f"The draft contains {' and '.join(risky)} – check it." if risky else None
    if not sent and poses_as_instructions(row["body"]):
        caution = "The e-mail contains text aimed at an assistant – read the draft carefully."
    return {"text": text, "id": message_id, "sent": sent, "account": row["account"], "mailbox": row["mailbox"],
            "link": row["link"], "caution": caution}
