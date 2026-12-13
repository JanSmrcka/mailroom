"""Mail sources: where Mailroom reads messages from.

A source is a module with functions matching MailSource. The rest of the app reaches mail only via
mailroom.mailbox, which picks the source and guards disabled accounts. Today the only source is Apple Mail
(sources.apple_mail); IMAP or Microsoft Graph will come as further modules.

A message is a dict; its keys are listed in Message. `id` is an integer unique in the database
– for Apple Mail the ROWID from its index; a source without its own numbers will have to assign them.
`conversation` is the thread number (negative = message without a thread), `account` the name of an
account that can be disabled (config "accounts_off").
"""

from __future__ import annotations

import datetime as dt
from typing import Optional, Protocol, TypedDict

# A message as modules pass it around – for type hints only, at run time it is a plain dict. (The functional
# form, because "from" is a keyword.) The first groups of keys come from the source: fetch_messages fills in
# all of them, thread_messages a subset. The last group are annotations the pipeline adds on the way.
Message = TypedDict("Message", {
    # from the source – where it is
    "id": int,                  # unique in the database (Apple Mail: ROWID of its index)
    "source": str,              # source NAME, e.g. "apple_mail"
    "account": str,             # account name; can be switched off (accounts_off)
    "mailbox": str,             # folder path within the account
    "folder": str,              # "account / folder" for the model
    "conversation": int,        # thread number; negative = a message without a thread
    "link": str,                # message://<Message-ID>, "" without one
    "_path": str,               # private to the source: where the content lives (for attachment_texts)
    # from the source – index flags
    "received": dt.datetime,    # aware, local time
    "unread": bool,
    "flagged": bool,
    "sent": bool,               # written by the reader
    # from the source – content
    "subject": str,
    "sender": str,              # display name ("me" for sent mail)
    "address": str,             # sender address, lower case; "" when unknown
    "from": str,                # raw headers
    "to": str,
    "cc": str,
    "people": dict[str, list[tuple[str, str]]],   # "from" / "to" / "cc" → [(name, address)]
    "body": str,                # text without quoted history, shortened
    "bulk": bool,               # went to a bulk address (bulk_recipients); rules may set it too
    "important": bool,          # marked high priority by the sender
    "attachments": bool,        # has attachments (their text: attachment_texts)
    "invite": Optional[dict],   # meeting invitation (emlx.invite_of)
    "suspect": bool,            # text aimed at an assistant (text.poses_as_instructions)
    # added by the pipeline
    "new": bool,                # sent mail new since the last run (intake)
    "vip": bool,                # "always important" sender (rules)
    "attachment_texts": list[tuple[str, str]],    # (name, text) of readable attachments (pipeline.annotate)
    "tlabel": str,              # thread label for the model: T1, T2 … (pipeline.annotate)
    "tstate": Optional[str],    # stored state of the thread (pipeline.annotate)
    "topen": Optional[list[str]],   # open tasks already from the thread (pipeline.annotate)
}, total=False)


class MailSource(Protocol):
    NAME: str

    def accounts(self, cfg: dict) -> list[str]:
        """Names of all the source's accounts, disabled ones included."""

    def list_folders(self, cfg: dict) -> None:
        """Prints accounts and folders (--list-folders)."""

    def fetch_messages(self, cfg: dict, since: dt.datetime, sent: bool = False, flagged: bool = False,
                       missing: list[int] | None = None) -> list[Message]:
        """Messages since `since`, newest first, only from enabled accounts (account_on)."""

    def thread_messages(self, cfg: dict, conversation: int, limit: int) -> list[Message]:
        """Thread messages, oldest first, only from enabled accounts."""

    def attachment_texts(self, cfg: dict, message: Message, limit: int) -> list[tuple[str, str]]:
        """(name, text) of readable attachments of a message from fetch_messages."""

    def flag_states(self, cfg: dict, ids) -> dict[int, bool]:
        """Is the message flagged? (see apple_mail.flag_states)"""

    def signature(self, cfg: dict) -> str:
        """Fingerprint of the mailbox state: while it does not change, there is nothing to read."""

    def newest_rowid(self, cfg: dict) -> int:
        """How far the source has got with storing messages (increasing number)."""

    def oldest_indexed_after(self, cfg: dict, rowid: int, floor: dt.datetime) -> dt.datetime | None:
        """Oldest message stored only after `rowid` (fetched late)."""


def account_on(cfg: dict, account: str) -> bool:
    """Is this account read? Disabled is one whose name is in "accounts_off" (case-insensitive),
    or which does not contain "account_filter"."""
    name = (account or "").casefold()
    if name in {a.casefold() for a in cfg.get("accounts_off", [])}:
        return False
    return (cfg.get("account_filter") or "").casefold() in name


def get(cfg: dict) -> MailSource:
    """Source chosen by the config ("source")."""
    from . import apple_mail
    known = {apple_mail.NAME: apple_mail}
    try:
        return known[cfg.get("source", apple_mail.NAME)]
    except KeyError:
        raise SystemExit(f"Neznámý zdroj pošty „{cfg.get('source')}“ (umím: {', '.join(known)}).")
