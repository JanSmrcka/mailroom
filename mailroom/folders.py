"""Složky Mailu: která je doručená pošta, která odeslaná a které se přeskakují."""

from __future__ import annotations

import unicodedata
from urllib.parse import unquote, urlsplit

INBOX_NAMES = {"inbox", "doručená pošta"}
SENT_NAMES = {"sent", "sent messages", "sent items", "odeslaná pošta", "odeslané"}
SKIP_NAMES = SENT_NAMES | {
    "trash", "deleted messages", "deleted items", "koš",
    "junk", "junk email", "junk e-mail", "spam", "nevyžádaná pošta",
    "drafts", "koncepty", "outbox", "sendlater", "archive", "archiv",
    "notes", "tasks", "journal", "conversation history", "recovered messages",
}



def split_mailbox_url(url: str) -> tuple[str, str]:
    """'imap://UUID/%5BGmail%5D/Kos%CC%8C' → ('UUID', '[Gmail]/Koš')"""
    u = urlsplit(url)
    return u.netloc, unicodedata.normalize("NFC", unquote(u.path).strip("/"))


def folder_kind(folder: str) -> str:
    """'inbox' | 'skip' | 'other' podle první a poslední části cesty."""
    parts = [p.lower() for p in folder.split("/")]
    if parts[-1] in INBOX_NAMES:
        return "inbox"
    if parts[-1] in SKIP_NAMES or parts[0] in SKIP_NAMES:
        return "skip"
    return "other"


def is_sent_folder(folder: str) -> bool:
    return folder.split("/")[-1].lower() in SENT_NAMES


def wanted(folders: list[str], cfg: dict) -> bool:
    kinds = {folder_kind(f) for f in folders}
    if cfg["folders"] == "inbox":
        return "inbox" in kinds
    return "skip" not in kinds
