"""Zdroje pošty: odkud Mailroom zprávy čte.

Zdroj je modul s funkcemi podle MailSource. Zbytek aplikace do pošty chodí jen přes
mailroom.mailbox, který vybere zdroj a hlídá vypnuté účty. Dnes je jediným zdrojem Apple Mail
(sources.apple_mail); IMAP nebo Microsoft Graph přibudou jako další moduly.

Zpráva je slovník (klíče viz apple_mail.fetch_messages). `id` je celé číslo jedinečné v databázi
– u Apple Mailu ROWID z jeho indexu; zdroj bez vlastních čísel si je bude muset přidělit sám.
`conversation` je číslo vlákna (záporné = zpráva bez vlákna), `account` název účtu, který se
dá vypnout (config „accounts_off“).
"""

from __future__ import annotations

import datetime as dt
from typing import Protocol


class MailSource(Protocol):
    NAME: str

    def accounts(self, cfg: dict) -> list[str]:
        """Názvy všech účtů zdroje, i vypnutých."""

    def list_folders(self, cfg: dict) -> None:
        """Vypíše účty a složky (--list-folders)."""

    def fetch_messages(self, cfg: dict, since: dt.datetime, sent: bool = False, flagged: bool = False,
                       missing: list[int] | None = None) -> list[dict]:
        """Zprávy od `since`, nejnovější první, jen ze zapnutých účtů (account_on)."""

    def thread_messages(self, cfg: dict, conversation: int, limit: int) -> list[dict]:
        """Zprávy vlákna, nejstarší první, jen ze zapnutých účtů."""

    def attachment_texts(self, cfg: dict, message: dict, limit: int) -> list[tuple[str, str]]:
        """(název, text) čitelných příloh zprávy z fetch_messages."""

    def flag_states(self, cfg: dict, ids) -> dict[int, bool]:
        """Má zpráva vlaječku? (viz apple_mail.flag_states)"""

    def signature(self, cfg: dict) -> str:
        """Otisk stavu schránky: dokud se nezmění, není co číst."""

    def newest_rowid(self, cfg: dict) -> int:
        """Kam až zdroj došel s ukládáním zpráv (rostoucí číslo)."""

    def oldest_indexed_after(self, cfg: dict, rowid: int, floor: dt.datetime) -> dt.datetime | None:
        """Nejstarší zpráva uložená až po `rowid` (dotažená se zpožděním)."""


def account_on(cfg: dict, account: str) -> bool:
    """Čte se tento účet? Vypnutý je ten, jehož název stojí v „accounts_off“ (bez ohledu na
    velikost písmen), nebo který neobsahuje „account_filter“."""
    name = (account or "").casefold()
    if name in {a.casefold() for a in cfg.get("accounts_off", [])}:
        return False
    return (cfg.get("account_filter") or "").casefold() in name


def get(cfg: dict) -> MailSource:
    """Zdroj podle konfigurace („source“)."""
    from . import apple_mail
    known = {apple_mail.NAME: apple_mail}
    try:
        return known[cfg.get("source", apple_mail.NAME)]
    except KeyError:
        raise SystemExit(f"Neznámý zdroj pošty „{cfg.get('source')}“ (umím: {', '.join(known)}).")
