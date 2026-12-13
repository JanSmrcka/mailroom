"""Daily database backups and restoring from one."""

from __future__ import annotations

import contextlib
import datetime as dt
import os
import sqlite3
from pathlib import Path
from urllib.parse import quote

from . import config
from .store import opened


def backup(db: sqlite3.Connection, cfg: dict, now: dt.datetime) -> Path | None:
    """One database backup per day into ~/.config/mailroom/backups; the last `backup_keep` are kept."""
    keep = cfg.get("backup_keep") or 0
    if not keep:
        return None
    folder = config.backup_dir()
    config.private_dir(folder)
    path = folder / f"mail-{now:%Y-%m-%d}.db"
    if not path.exists():
        tmp = path.with_suffix(f".{os.getpid()}.tmp")  # own file in case two runs back up at once
        tmp.unlink(missing_ok=True)
        with contextlib.closing(sqlite3.connect(tmp)) as copy:
            db.backup(copy)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    for old in backups()[:-keep]:
        old.unlink()
    return path


def backups() -> list[Path]:
    """Daily backups, oldest first."""
    return sorted(config.backup_dir().glob("mail-????-??-??.db"))


def restore(day: str | None = None) -> Path:
    """Restores the database from a backup (no `day` = the newest). Goes through SQLite, not by
    copying the file: next to the live database lies a journal (-wal), which after a plain overwrite would
    replay into the restored database and corrupt it."""
    found = [f for f in backups() if day is None or f.stem[5:] == day]
    if not found:
        raise SystemExit(f"Záloha {day or ''} není v {config.backup_dir()}.".replace("  ", " "))
    # immutable: the backup is a finished file; only so can it be opened without creating a journal next to it
    with contextlib.closing(sqlite3.connect(f"file:{quote(str(found[-1]))}?immutable=1", uri=True)) as source, \
            opened() as db:
        source.backup(db)
    return found[-1]
