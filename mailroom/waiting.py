"""Čekání na odpověď: kdy končí a kdy o sobě dá vědět.

Čekání končí, když ve vlákně po odeslání napíše právě ten člověk, na kterého se čeká, a model
potvrdí, že na otázku odpověděl. Posuzuje se skutečný text jeho zpráv přečtený z Mailu (ať leží
v kterékoli složce) – nikdy se nezavírá naslepo.
"""

from __future__ import annotations

import datetime as dt
import re
import sqlite3

from . import llm, mailbox, prompts
from .people import same_person
from .text import poses_as_instructions

# automatická odpověď není odpověď na otázku
AUTO_REPLY = re.compile(r"^\s*(automatic reply|automatická odpověď|out of office|mimo kancelář|autoreply)\s*:", re.I)
REPLY_CHARS = 3000   # kolik z každé odpovědi jde modelu k posouzení
MAX_JUDGED = 5       # kolik čekání nejvýš posoudit v jednom běhu (zbytek příště)


def update(db: sqlite3.Connection, cfg: dict, judge: bool = True) -> None:
    """Projde vlákna, kde se na někoho čeká. Zprávy od toho člověka, které ještě nikdo neposoudil,
    dá modelu najednou: odpověděl → čekání končí; neodpověděl → trvá a nese značku `replied_at`;
    model nic kloudného neřekl nebo není k dispozici → zkusí se to příště. `judge=False` (model
    má zrovna pauzu) jen nic nedělá."""
    rows = db.execute("SELECT w.*, p.address FROM waiting w LEFT JOIN people p ON p.id = w.person_id "
                      "WHERE w.status = 'open' AND w.conversation > 0 ORDER BY w.sent_at").fetchall()
    threads: dict[int, list[dict]] = {}
    judged = 0
    for w in rows:
        if not judge or judged >= MAX_JUDGED:
            return
        if w["conversation"] not in threads:
            threads[w["conversation"]] = mailbox.thread_messages(cfg, w["conversation"], REPLY_CHARS)
        new = [m for m in _replies(w, threads[w["conversation"]])
               if m["received"].isoformat() > (w["judged_at"] or w["sent_at"])]
        if not new:
            continue
        judged += 1
        try:
            verdict = _answers(cfg, w, new)
        except SystemExit:
            return  # model teď není k dispozici
        newest = new[-1]["received"].isoformat()
        with db:
            if verdict is True:
                db.execute("UPDATE waiting SET status = 'answered', judged_at = ? WHERE id = ?", (newest, w["id"]))
            elif verdict is False:
                db.execute("UPDATE waiting SET replied_at = ?, judged_at = ? WHERE id = ?", (newest, newest, w["id"]))


def _replies(w, thread: list[dict]) -> list[dict]:
    """Zprávy vlákna od člověka, na kterého se čeká, poslané po otázce; nejstarší první. Pozná se
    podle adresy, bez ní podle celého jména. Automatické odpovědi se nepočítají."""
    def theirs(m: dict) -> bool:
        sender = ((m.get("people") or {}).get("from") or [("", "")])[0]
        if m["sent"] or m["received"].isoformat() <= w["sent_at"] or AUTO_REPLY.match(m["subject"] or ""):
            return False
        return sender[1] == w["address"] if w["address"] else same_person(w["recipient"], sender[0] or m["from"])
    return sorted((m for m in thread if theirs(m)), key=lambda m: m["received"])


def _answers(cfg: dict, w, replies: list[dict]) -> bool | None:
    """Odpovídají zprávy na to, co čtenář chtěl? None = model neodpověděl srozumitelně.
    Zpráva, která se snaží verdikt nadiktovat, čekání nezavře."""
    text = "\n\n".join(m["body"] for m in replies if m["body"])
    if not text.strip() or poses_as_instructions(text) or '"answered"' in text:
        return False
    system, user = prompts.answered_prompt(cfg, w["recipient"], w["question"], text)
    reply = llm.chat(cfg, system, user, prompts.ANSWERED_SCHEMA)
    verdict = (llm.parse(reply) or {}).get("answered")
    return verdict if isinstance(verdict, bool) else None


def nudge(db: sqlite3.Connection, cfg: dict, now: dt.datetime, limit: int) -> list[sqlite3.Row]:
    """Čekání, která přetáhla `waiting_days` a ještě o sobě nedala vědět – nejvýš `limit` najednou,
    nejstarší první; ostatní přijdou na řadu v dalších bězích. Vrácená označí jako ohlášená."""
    late = (now - dt.timedelta(days=cfg["waiting_days"])).isoformat()
    rows = db.execute("SELECT * FROM waiting WHERE status = 'open' AND nudged_at IS NULL AND sent_at <= ? "
                      "ORDER BY sent_at LIMIT ?", (late, limit)).fetchall()
    with db:
        for r in rows:
            db.execute("UPDATE waiting SET nudged_at = ? WHERE id = ?", (now.isoformat(), r["id"]))
    return rows
