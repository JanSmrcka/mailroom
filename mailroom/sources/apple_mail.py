"""Zdroj Apple Mail: index zpráv (SQLite „Envelope Index“), účty, složky a výběr zpráv ke zpracování.

Index říká, které zprávy existují a kde leží; obsah se čte z .emlx souborů (viz emlx).
ROWID zprávy v indexu je zároveň její `id` v AppleScriptu a klíč v naší databázi.
Čtení vyžaduje Plný přístup k disku. Rozhraní zdroje popisuje sources.MailSource.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import os
import sqlite3
import sys
from email.message import Message
from email.utils import getaddresses, parseaddr
from pathlib import Path
from urllib.parse import quote

from .. import emlx
from ..emlx import body_text, header, invite_of, parse_emlx, safe
from ..folders import folder_kind, is_sent_folder, split_mailbox_url, wanted
from ..text import poses_as_instructions
from . import account_on

NAME = "apple_mail"

# ---- index a účty -----------------------------------------------------------

def mail_version_dir(cfg: dict) -> Path:
    mail_dir = Path(cfg["mail_dir"]).expanduser()
    try:
        versions = [p for p in mail_dir.glob("V*") if p.name[1:].isdigit()]
    except PermissionError:
        versions = None
    if versions is None or (mail_dir.exists() and not os.access(mail_dir, os.R_OK)):
        raise SystemExit(
            f"Nemám oprávnění číst {mail_dir}. Přidejte v Nastavení systému → Soukromí a "
            f"zabezpečení → Plný přístup k disku tento Python:\n  {os.path.realpath(sys.executable)}"
        )
    if not versions:
        raise SystemExit(f"V {mail_dir} nejsou žádná data Apple Mailu.")
    return max(versions, key=lambda p: int(p.name[1:]))


def open_index(vdir: Path) -> sqlite3.Connection:
    db = vdir / "MailData" / "Envelope Index"
    try:
        con = sqlite3.connect(f"file:{quote(str(db))}?mode=ro", uri=True, timeout=30)
        con.execute("SELECT 1 FROM messages LIMIT 1")
        return con
    except sqlite3.Error as e:
        raise SystemExit(f"Nelze otevřít index Mailu ({db}): {e}\n"
                         f"Chybí Plný přístup k disku pro {os.path.realpath(sys.executable)}?")


def query_index(vdir: Path, sql: str, args=()) -> list[tuple]:
    """Jeden dotaz do indexu Mailu; spojení se hned zavírá."""
    with contextlib.closing(open_index(vdir)) as index:
        return index.execute(sql, args).fetchall()


def account_names() -> dict[str, str]:
    """UUID účtu → název z Nastavení systému (Internetové účty). Bez přístupu vrátí {}."""
    db = Path.home() / "Library" / "Accounts" / "Accounts4.sqlite"
    try:
        with contextlib.closing(sqlite3.connect(f"file:{quote(str(db))}?mode=ro", uri=True)) as con:
            rows = con.execute(
                "SELECT a.ZIDENTIFIER, COALESCE(NULLIF(a.ZACCOUNTDESCRIPTION, ''), p.ZACCOUNTDESCRIPTION) "
                "FROM ZACCOUNT a LEFT JOIN ZACCOUNT p ON p.Z_PK = a.ZPARENTACCOUNT"
            ).fetchall()
        return {uuid: name for uuid, name in rows if uuid and name}
    except sqlite3.Error:
        return {}


def _readable(cfg: dict, names: dict[str, str], account: str) -> str | None:
    """Název účtu, když se smí číst; None, když je vypnutý. Účet, jehož název nejde zjistit
    (Internetové účty nejdou přečíst, účet je přejmenovaný), se při jakémkoli omezení nečte:
    vypnutý účet se pozná jen podle názvu a nesmí se omylem dostat k modelu."""
    name = names.get(account)
    if name is None:
        return None if cfg.get("accounts_off") or cfg.get("account_filter") else account[:8]
    return name if account_on(cfg, name) else None


def accounts(cfg: dict) -> list[str]:
    """Názvy účtů, které Mail zná (i vypnutých), seřazené."""
    names = account_names()
    return sorted({names.get(account, account[:8])
                   for account, folder in map(split_mailbox_url, (r[0] for r in query_index(
                       mail_version_dir(cfg), "SELECT url FROM mailboxes")))
                   if account and folder})


# ---- složky na disku ---------------------------------------------------------

def emlx_path(vdir: Path, account: str, folder: str, rowid: int) -> Path | None:
    """<účet>/<Složka>.mbox/<uuid>/Data/<číslice rowid//1000 pozpátku>/Messages/<rowid>.emlx"""
    mbox = vdir / account / "/".join(f"{p}.mbox" for p in folder.split("/"))
    shard = "/".join(reversed(str(rowid // 1000))) if rowid >= 1000 else ""
    for suffix in (".emlx", ".partial.emlx"):
        hits = list(mbox.glob(f"*/Data/{shard + '/' if shard else ''}Messages/{rowid}{suffix}"))
        if hits:
            return hits[0]
    return None


def list_folders(cfg: dict) -> None:
    names = account_names()
    current = None
    for url, total in query_index(mail_version_dir(cfg), "SELECT url, total_count FROM mailboxes ORDER BY url"):
        account, folder = split_mailbox_url(url)
        if not folder:
            continue
        if account != current:
            current = account
            name = names.get(account, account[:8])
            print(f"\nÚčet: {name}" + ("" if account_on(cfg, name) else "   (vypnutý – nečte se)"))
        mark = {"inbox": "✓ inbox + all", "other": "✓ all", "skip": "– přeskakuje se"}[folder_kind(folder)]
        print(f"   {folder:<40} {total:>6}   {mark}")


# ---- zprávy -----------------------------------------------------------------

def _read(vdir: Path, account: str, folder: str, rowid: int):
    """(zpráva, cesta k .emlx), nebo None, když ji Mail nemá staženou. Soubor, který nejde
    rozebrat (i tisíce vnořených částí), dá prázdnou zprávu: v přehledu zůstane jako nečitelná."""
    path = emlx_path(vdir, account, folder, rowid)
    if path is None:
        return None
    try:
        return parse_emlx(path), path
    except OSError:
        return None
    except (Exception, RecursionError):
        return Message(), path


def people_of(msg, name: str) -> list[tuple[str, str]]:
    """(jméno, adresa malými písmeny) lidí z hlavičky From/To/Cc; bez adresy se člověk nepočítá."""
    pairs = safe(lambda: getaddresses([header(msg, name).replace(";", ",")]), [])
    return [(who.strip(), address.lower()) for who, address in pairs if "@" in address]


def _sender_label(msg, sent: bool) -> str:
    """Kdo psal; u odeslané zprávy „me → první adresát“ (+N dalších)."""
    if not sent:
        name, address = parseaddr(header(msg, "From"))
        return name or address or "?"
    to = people_of(msg, "To")
    first = (to[0][0] or to[0][1]) + (f" +{len(to) - 1}" if len(to) > 1 else "") if to else ""
    return " → ".join(filter(None, ["me", first]))


MESSAGES_SQL = (
    "SELECT m.ROWID, m.date_received, m.read, m.flagged, m.conversation_id, mb.url, "
    " (SELECT group_concat(lb.url, char(10)) FROM labels l "
    "  JOIN mailboxes lb ON lb.ROWID = l.mailbox_id WHERE l.message_id = m.ROWID) "
    "FROM messages m JOIN mailboxes mb ON mb.ROWID = m.mailbox "
    "WHERE m.date_received >= ? AND m.deleted = 0 {only_flagged}ORDER BY m.date_received DESC")


def fetch_messages(cfg: dict, since: dt.datetime, sent: bool = False, flagged: bool = False,
                   missing: list[int] | None = None) -> list[dict]:
    """Zprávy od `since`, nejnovější první: přijaté ve vybraných složkách, nebo (sent) odeslané;
    `flagged` = jen ty s vlaječkou. Do `missing` přidá ID zpráv, které index zná, ale Mail je
    (ještě) nemá stažené.

    Zpráva je slovník: co říká index (id, account, mailbox, folder, conversation, received, unread,
    flagged, sent) a co je v souboru (viz _content). Pipeline později přidává vip, tlabel, tstate
    a attachment_texts."""
    vdir = mail_version_dir(cfg)
    names = account_names()
    rows = query_index(vdir, MESSAGES_SQL.format(only_flagged="AND m.flagged = 1 " if flagged else ""),
                       (int(since.timestamp()),))
    ignore = [x.lower() for x in cfg["ignore"]]
    messages, seen_ids, absent, ignored, broken = [], set(), 0, 0, 0
    for rowid, received, read, has_flag, conversation, url, label_urls in rows:
        account, folder = split_mailbox_url(url)
        # Gmail: zpráva leží ve "Všechny zprávy" a složky jsou jen štítky
        labels = [split_mailbox_url(u)[1] for u in (label_urls or "").split("\n") if u]
        acc_name = _readable(cfg, names, account)
        if not _in_scope([folder] + labels, cfg, sent) or acc_name is None:
            continue  # vypnutý účet se nečte vůbec: ani soubor zprávy, ani model
        found = _read(vdir, account, folder, rowid)
        if found is None:
            absent += 1
            if missing is not None:
                missing.append(rowid)
            continue
        msg, path = found
        if any(x in f"{header(msg, 'From')} {header(msg, 'Subject')}".lower() for x in ignore):
            ignored += 1
            continue
        mid = header(msg, "Message-ID")
        if mid and (mid, received) in seen_ids:  # tatáž zpráva ve více složkách (okopírované ID s jiným časem ne)
            continue
        seen_ids.add((mid, received))
        messages.append({
            "id": rowid,
            "source": NAME,
            "account": acc_name,
            "mailbox": folder,
            "folder": f"{acc_name} / {next((l for l in labels if folder_kind(l) == 'inbox'), folder)}",
            "conversation": conversation or -rowid,  # zpráva bez vlákna = vlastní vlákno
            "received": dt.datetime.fromtimestamp(received).astimezone(),
            "unread": not read,
            "flagged": bool(has_flag),
            "sent": sent,
            "link": "message://" + quote(mid, safe="") if mid else "",
        })
        try:
            messages[-1].update(_content(msg, path, cfg, sent))
        except Exception as e:  # jedna vadná zpráva nesmí zastavit zpracování ostatních
            broken += 1
            print(f"Pozor: zprávu {rowid} nejde rozebrat ({type(e).__name__}: {e}) – v přehledu bude bez obsahu.")
            messages[-1].update(_unreadable(msg, path, sent))
    if ignored:
        print(f"Ignorováno podle 'ignore': {ignored}")
    if absent:
        print(f"Pozor: {absent} zpráv je v indexu, ale Mail je nemá stažené – přeskočeny.")
    return messages


def _in_scope(folders: list[str], cfg: dict, sent: bool) -> bool:
    """Leží zpráva tam, odkud ji chceme? (`folders` = její složka a štítky)"""
    return any(is_sent_folder(f) for f in folders) if sent else wanted(folders, cfg)


def _content(msg, path: Path, cfg: dict, sent: bool) -> dict:
    """Co o zprávě říká její soubor."""
    recipients = f"{header(msg, 'To')} {header(msg, 'Cc')}".lower()
    body = body_text(msg, cfg["max_body_chars"])
    address = parseaddr(header(msg, "From"))[1].lower()
    headers = "\n".join(header(msg, name) for name in ("Subject", "From", "To", "Cc"))
    return {
        "_path": str(path),
        "subject": header(msg, "Subject") or "(no subject)",
        "from": header(msg, "From"),
        "to": header(msg, "To"),
        "cc": header(msg, "Cc"),
        "people": {role: people_of(msg, role.capitalize()) for role in ("from", "to", "cc")},
        "sender": _sender_label(msg, sent),
        "address": address if "@" in address else "",
        "bulk": any(x.lower() in recipients for x in cfg["bulk_recipients"]),
        "important": header(msg, "X-Priority").startswith("1") or header(msg, "Importance").lower() == "high",
        "attachments": safe(lambda: any(part.get_filename() for part in msg.walk()), False),
        "body": body,
        "suspect": poses_as_instructions(f"{headers}\n{body}"),  # text míří na model, ne na čtenáře
        "invite": safe(lambda: invite_of(msg, path), None),
    }


def _unreadable(msg, path: Path, sent: bool) -> dict:
    """Náhradní obsah zprávy, kterou nejde rozebrat: v přehledu zůstane, ať o ní uživatel ví."""
    return {"_path": str(path), "subject": header(msg, "Subject") or "(unreadable message)",
            "from": header(msg, "From"), "to": "", "cc": "", "people": {"from": [], "to": [], "cc": []},
            "sender": "me" if sent else header(msg, "From") or "?", "address": "", "bulk": False,
            "important": False, "attachments": False, "invite": None, "suspect": False,
            "body": "(This message could not be read by Mailroom. Open it in Mail.)"}


def thread_messages(cfg: dict, conversation: int, limit: int) -> list[dict]:
    """Všechny zprávy vlákna z Mailu, nejstarší první (i odeslané; bez koše, spamu, konceptů
    a vypnutých účtů)."""
    vdir = mail_version_dir(cfg)
    names = account_names()
    where, arg = ("m.conversation_id = ?", conversation) if conversation > 0 else ("m.ROWID = ?", -conversation)
    out, seen = [], set()
    for rowid, received, url in query_index(
            vdir,
            "SELECT m.ROWID, m.date_received, mb.url FROM messages m JOIN mailboxes mb ON mb.ROWID = m.mailbox "
            f"WHERE {where} AND m.deleted = 0 ORDER BY m.date_received", (arg,)):
        account, folder = split_mailbox_url(url)
        is_sent = is_sent_folder(folder)
        acc_name = _readable(cfg, names, account)
        if (folder_kind(folder) == "skip" and not is_sent) or acc_name is None:
            continue
        found = _read(vdir, account, folder, rowid)
        if found is None:
            continue
        msg = found[0]
        mid = header(msg, "Message-ID") or str(rowid)
        if mid in seen:
            continue
        seen.add(mid)
        out.append({"from": header(msg, "From"), "sent": is_sent, "subject": header(msg, "Subject"),
                    "account": acc_name,
                    "people": {role: people_of(msg, role.capitalize()) for role in ("from", "to", "cc")},
                    "received": dt.datetime.fromtimestamp(received).astimezone(),
                    "body": body_text(msg, limit)})
    return out


def flag_states(cfg: dict, ids) -> dict[int, bool]:
    """Má zpráva v Mailu vlaječku? Jen zprávy, které index stále zná (přesunutá do jiné složky
    zůstává; smazaná nebo dočasně nedostupná ve výsledku chybí). `ids` může být slovník
    {ID: čas přijetí v sekundách}: pak se počítá jen řádek, který je opravdu ta zpráva – po
    přestavbě indexu může totéž číslo patřit jiné."""
    if not ids:
        return {}
    stamps = ids if isinstance(ids, dict) else {}
    rows = query_index(
        mail_version_dir(cfg), "SELECT ROWID, flagged, date_received FROM messages WHERE deleted = 0 "
        f"AND ROWID IN ({','.join('?' * len(ids))})", list(ids))
    return {rowid: bool(flag) for rowid, flag, received in rows if stamps.get(rowid) in (None, received)}


def signature(cfg: dict) -> str:
    """Otisk stavu Mailu: poslední uložená zpráva a zprávy s vlaječkou. Dokud se nezmění, nic
    nepřišlo ani neodešlo a žádná vlaječka se nepohnula – není co číst."""
    return "/".join(map(str, query_index(
        mail_version_dir(cfg),
        "SELECT (SELECT COALESCE(max(ROWID), 0) FROM messages), count(*), COALESCE(sum(ROWID), 0) "
        "FROM messages WHERE flagged = 1 AND deleted = 0")[0]))


def newest_rowid(cfg: dict) -> int:
    """Nejvyšší ROWID v indexu = kam až Mail došel s ukládáním zpráv."""
    return query_index(mail_version_dir(cfg), "SELECT COALESCE(max(ROWID), 0) FROM messages")[0][0]


def oldest_indexed_after(cfg: dict, rowid: int, floor: dt.datetime) -> dt.datetime | None:
    """Datum nejstarší zprávy, kterou Mail uložil až po `rowid` (dotáhl ji se zpožděním) – jen
    v doručené a odeslané poště účtů, které čteme; starší než `floor` se neberou."""
    names = account_names()
    rows = query_index(mail_version_dir(cfg), MESSAGES_SQL.format(only_flagged="AND m.ROWID > ? "),
                       (int(floor.timestamp()), rowid))
    for _, received, _, _, _, url, label_urls in reversed(rows):  # od nejstarší
        account, folder = split_mailbox_url(url)
        folders = [folder] + [split_mailbox_url(u)[1] for u in (label_urls or "").split("\n") if u]
        if _readable(cfg, names, account) is None:
            continue
        if wanted(folders, cfg) or any(is_sent_folder(f) for f in folders):
            return dt.datetime.fromtimestamp(received).astimezone()
    return None


def attachment_texts(cfg: dict, message: dict, limit: int) -> list[tuple[str, str]]:
    """Text příloh zprávy z fetch_messages (soubor .emlx a jeho přílohy na disku)."""
    return emlx.attachment_texts(Path(message["_path"]), limit)
