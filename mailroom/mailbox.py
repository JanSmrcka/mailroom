"""Mail: the only place through which the rest of the app reaches the mailbox.

Passes calls to the source from the config (see sources) and guards disabled accounts: anything from
an account in "accounts_off" does not get through here, whatever the source forgets.
"""

from __future__ import annotations

import datetime as dt

from . import sources
from .sources import Message, account_on


def _source(cfg: dict) -> sources.MailSource:
    return sources.get(cfg)


def accounts(cfg: dict) -> list[str]:
    return _source(cfg).accounts(cfg)


def list_folders(cfg: dict) -> None:
    _source(cfg).list_folders(cfg)


def fetch_messages(cfg: dict, since: dt.datetime, sent: bool = False, flagged: bool = False,
                   missing: list[int] | None = None) -> list[Message]:
    return [m for m in _source(cfg).fetch_messages(cfg, since, sent=sent, flagged=flagged, missing=missing)
            if account_on(cfg, m["account"])]


def thread_messages(cfg: dict, conversation: int, limit: int) -> list[Message]:
    return [m for m in _source(cfg).thread_messages(cfg, conversation, limit)
            if account_on(cfg, m.get("account", ""))]


def attachment_texts(cfg: dict, message: Message, limit: int) -> list[tuple[str, str]]:
    return _source(cfg).attachment_texts(cfg, message, limit)


def flag_states(cfg: dict, ids) -> dict[int, bool]:
    return _source(cfg).flag_states(cfg, ids)


def signature(cfg: dict) -> str:
    return _source(cfg).signature(cfg)


def newest_rowid(cfg: dict) -> int:
    return _source(cfg).newest_rowid(cfg)


def oldest_indexed_after(cfg: dict, rowid: int, floor: dt.datetime) -> dt.datetime | None:
    return _source(cfg).oldest_indexed_after(cfg, rowid, floor)
