"""Mail sources: where Mailroom reads messages from.

A source is a module with functions matching MailSource. The rest of the app reaches mail only via
mailroom.mailbox, which picks the source and guards disabled accounts. Today the only source is Apple Mail
(sources.apple_mail); IMAP or Microsoft Graph will come as further modules.

A message is a dict (keys: see apple_mail.fetch_messages). `id` is an integer unique in the database
– for Apple Mail the ROWID from its index; a source without its own numbers will have to assign them.
`conversation` is the thread number (negative = message without a thread), `account` the name of an
account that can be disabled (config "accounts_off").
"""

from __future__ import annotations

import datetime as dt
from typing import Protocol


class MailSource(Protocol):
    NAME: str

    def accounts(self, cfg: dict) -> list[str]:
        """Names of all the source's accounts, disabled ones included."""

    def list_folders(self, cfg: dict) -> None:
        """Prints accounts and folders (--list-folders)."""

    def fetch_messages(self, cfg: dict, since: dt.datetime, sent: bool = False, flagged: bool = False,
                       missing: list[int] | None = None) -> list[dict]:
        """Messages since `since`, newest first, only from enabled accounts (account_on)."""

    def thread_messages(self, cfg: dict, conversation: int, limit: int) -> list[dict]:
        """Thread messages, oldest first, only from enabled accounts."""

    def attachment_texts(self, cfg: dict, message: dict, limit: int) -> list[tuple[str, str]]:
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
