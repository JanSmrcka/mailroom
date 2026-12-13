"""Uložení jednoho běhu: z odpovědi modelu a pevných pravidel vzniknou položky v databázi.

Model třídí, ale poslední slovo mají pravidla tady: hromadná pošta a pozvánka nejsou úkol,
vlaječka úkol je vždy, žádná přijatá zpráva z přehledu nevypadne a úkol, který už existuje,
se nepřepisuje ani neduplikuje.
"""

from __future__ import annotations

import datetime as dt
import re
import sqlite3

from . import people, tracking
from .store import CLOSABLE, RUN_DAY, marks
from .text import (QUOTE_WORDS, clean, find_quote, has_passed, plain,
                   poses_as_instructions, stands_whole, thread_title)

DAY = re.compile(r"\d{4}-\d\d-\d\d")
# jen výslovný termín – běžná slova („hosted by“, „od 10 do 12“) z data termín úkolu nedělají
DEADLINE = re.compile(r"(?i)\b(deadline|due date|due by|no later than|uzávěrk\w*|nejpozději"
                      r"|termín (?:pro|na|k|odevzdání|dodání|podání|splnění))")


# Přesné údaje, které si model nemá odkud vzít jinde než z e-mailu: dlouhá čísla (účet, telefon,
# objednávka), e-mailové adresy a servery z odkazů
EXACT = re.compile(r"\d{9,}|[\w.+-]+@[\w-]+(?:\.[\w-]+)+|(?:[a-z][a-z0-9+.-]{1,20}://|www\.)[^\s/<>()\[\]\"']+", re.I)
_GROUPED = re.compile(r"(?<![\d/:-])(?<!\d\.)\d+(?:[ \u00a0]\d+(?![\w/:-]|\.\d))+")


def grounded(text, msg: dict) -> bool:
    """Stojí přesné údaje z textu modelu (viz EXACT) opravdu v e-mailu, o kterém model mluví?
    Mezery uvnitř čísel se neberou v úvahu (IBAN po čtveřicích i vcelku je totéž)."""
    def squeezed(value: str) -> str:
        return _GROUPED.sub(lambda m: m[0].replace(" ", "").replace("\u00a0", ""), value).lower()

    raw = "\n".join([msg.get("subject") or "", msg.get("from") or "", msg.get("to") or "",
                     msg.get("cc") or "", msg.get("body") or ""]
                    + [f"{name}\n{body}" for name, body in msg.get("attachment_texts", [])]).lower()
    source = squeezed(raw)
    return all((found[0].isdigit() and stands_whole(found[0], raw)) or stands_whole(found[0].rstrip(".,;:"), source)
               for found in EXACT.finditer(squeezed(str(text or ""))))


def evidence(quote, msg: dict) -> str | None:
    """Citát, kterým model úkol dokládá – jen když v e-mailu (nebo jeho příloze) opravdu stojí;
    uloží se tak, jak stojí v e-mailu, ne jak ho model přepsal."""
    texts = [msg.get("body") or ""] + [body for _, body in msg.get("attachment_texts", [])]
    where = find_quote(quote, *texts)
    if not where:
        return None
    n, start, end = where
    return plain(texts[n][start:end])[:QUOTE_WORDS * 12] or None


def save_run(db: sqlite3.Connection, cfg: dict, summary: dict, batch: list[dict],
             since: dt.datetime, now: dt.datetime) -> tuple[set[str], list[int]]:
    """Uloží běh. U zpráv shrnutých už dřív (--hours) nahradí poznámky a termíny, ale úkoly
    nechá být: úkol z databáze zmizí jen tím, že ho uživatel odklikne.
    Vrací dny, jejichž poznámku je potřeba přegenerovat, a ID nově vzniklých položek."""
    run = _Run(db, cfg, batch, now)
    with db:
        run.begin(since)
        run.save_threads(summary.get("threads", []))
        run.save_waiting(summary.get("waiting_for", []))
        run.save_promises(summary.get("promises", []))
        run.save_classified(summary)
        for m in sorted(batch, key=lambda m: m["received"]):  # pozvánka dřív než její zrušení
            if not m["sent"]:
                run.save_flag(m)
                run.save_invitation(m)
        run.save_unplaced()
    return run.days | {f"{now:%Y-%m-%d}"}, run.created


class _Run:
    """Rozpracovaný běh: dávka zpráv, co o nich databáze už ví, a co v běhu vzniklo."""

    def __init__(self, db: sqlite3.Connection, cfg: dict, batch: list[dict], now: dt.datetime):
        self.db, self.cfg, self.batch, self.now = db, cfg, batch, now
        self.ids = [m["id"] for m in batch]
        self.created: list[int] = []   # ID nových položek
        self.acted: set[int] = set()   # zprávy, které v tomto běhu dostaly úkol

    def _ids_where(self, sql: str) -> set:
        """První sloupec dotazu omezeného na zprávy dávky ({ids} = jejich ID)."""
        return {r[0] for r in self.db.execute(sql.format(ids=marks(self.ids)), self.ids)}

    def _message(self, number) -> dict | None:
        """Zpráva, na kterou model odkazuje číslem EMAIL."""
        valid = isinstance(number, int) and 1 <= number <= len(self.batch)
        return self.batch[number - 1] if valid else None

    def _insert(self, kind: str, message_id, text: str, due=None, priority=None, quote=None) -> None:
        if kind == "action":
            self.acted.add(message_id)
        self.created.append(self.db.execute(
            "INSERT INTO items (run_id, message_id, kind, text, due, priority, created_at, quote) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (self.run_id, message_id, kind, text, due, priority, self.now.isoformat(), quote)).lastrowid)

    # ---- kroky běhu, v pořadí volání ze save_run

    def begin(self, since: dt.datetime) -> None:
        """Založí běh a převezme do něj zprávy dávky; jejich dřívější poznámky a termíny zahodí."""
        self.has_action = self._ids_where(
            "SELECT DISTINCT message_id FROM items WHERE kind = 'action' AND message_id IN ({ids})")
        self.has_invite = self._ids_where(
            "SELECT DISTINCT message_id FROM items WHERE kind = 'invite' AND message_id IN ({ids})")
        self.days = self._ids_where(
            f"SELECT DISTINCT {RUN_DAY} FROM messages m JOIN runs r ON r.id = m.run_id WHERE m.id IN ({{ids}})")
        db = self.db
        stored = self._ids_where("SELECT id FROM messages WHERE id IN ({ids})")
        tracking.wake_threads(db, {m["conversation"] for m in self.batch if not m["sent"] and m["id"] not in stored})
        # Odeslaná zpráva, která je v dávce jen jako kontext k nové poště, zůstává ve svém běhu
        # (její slib by jinak s každou odpovědí ve vlákně přeskakoval do dnešní poznámky)
        moved = [m for m in self.batch if not (m["sent"] and not m.get("new") and m["id"] in stored)]
        ids = [m["id"] for m in moved]
        self.run_id = db.execute("INSERT INTO runs (at, since, model) VALUES (?, ?, ?)",
                                 (self.now.isoformat(), since.isoformat(), self.cfg["model"])).lastrowid
        db.execute(f"DELETE FROM items WHERE kind NOT IN {CLOSABLE} AND message_id IN ({marks(ids)})", ids)
        db.execute(f"UPDATE items SET run_id = ? WHERE message_id IN ({marks(ids)})", [self.run_id] + ids)
        db.executemany(
            "INSERT INTO messages (id, run_id, sent, conversation, received, sender, subject, link, "
            "body, account, mailbox, address, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET "
            "run_id = excluded.run_id, sender = excluded.sender, subject = excluded.subject, "
            "conversation = excluded.conversation, body = excluded.body, account = excluded.account, "
            "mailbox = excluded.mailbox, address = excluded.address, source = excluded.source",
            [(m["id"], self.run_id, m["sent"], m["conversation"], m["received"].isoformat(), m["sender"],
              m["subject"], m["link"], m["body"], m["account"], m["mailbox"], m.get("address"), m.get("source"))
             for m in moved])
        db.execute("DELETE FROM runs WHERE id NOT IN (SELECT run_id FROM messages) "
                   "AND id NOT IN (SELECT run_id FROM items)")  # běhy, kterým nic nezbylo
        for m in self.batch:
            people.link_message(db, m)

    def save_threads(self, states: list[dict]) -> None:
        """Stav vláken; první zmínka o vlákně vyhrává (dávky jdou od nejnovějších zpráv). Vlákno
        samé hromadné pošty stav nepotřebuje."""
        noise = {m["conversation"] for m in self.batch} - {m["conversation"] for m in self.batch if not m["bulk"]}
        done = set(noise)
        for t in states:
            m = self._message(t.get("email"))
            if m and m.get("suspect"):
                continue  # stav by do dalších promptů přenesl, co si takový e-mail přeje
            if m and clean(t.get("state")) and m["conversation"] not in done and not poses_as_instructions(t["state"]):
                done.add(m["conversation"])
                self.db.execute(
                    "INSERT INTO threads (conversation, title, state, updated_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(conversation) DO UPDATE SET title = excluded.title, state = excluded.state, "
                    "updated_at = excluded.updated_at",
                    (m["conversation"], thread_title(m["subject"]), plain(t["state"]), self.now.isoformat()))

    def save_waiting(self, entries: list[dict]) -> None:
        """Na koho čtenář čeká: jen z jeho odeslaných zpráv, jednou na zprávu a člověka."""
        asked = {(r[0], r[1]) for r in self.db.execute(
            f"SELECT message_id, recipient FROM waiting WHERE message_id IN ({marks(self.ids)})", self.ids)}
        for w in entries:
            m = self._message(w.get("email"))
            who, what = clean(w.get("who")), plain(w.get("what"))
            if not (m and m["sent"] and who and what):
                continue
            person = people.resolve(who, self._addressees(m))
            if not person or (m["id"], person[0] or person[1]) in asked:
                continue  # čekat lze jen na člověka z vlákna, ne na tým nebo systém
            name = person[0] or person[1]
            asked.add((m["id"], name))
            self.db.execute("INSERT INTO waiting (message_id, conversation, sent_at, recipient, subject, "
                            "question, link, person_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (m["id"], m["conversation"], m["received"].isoformat(), name, m["subject"],
                             what, m["link"], people.remember(self.db, person)))

    def save_promises(self, entries: list[dict]) -> None:
        """Co čtenář komu slíbil ve své právě odeslané zprávě („pošlu zítra“). Vede se zvlášť od
        úkolů. Starší odeslaná zpráva, která je v dávce jen jako kontext, sliby nedává (ten slib
        už je buď vedený, nebo splněný) a znovu shrnutá zpráva je nezdvojí."""
        promised = self._ids_where("SELECT DISTINCT message_id FROM items WHERE kind = 'promise' "
                                   "AND message_id IN ({ids})")
        seen = set()
        for entry in entries:
            m = self._message(entry.get("email"))
            what, due = plain(entry.get("what")), str(entry.get("due") or "")[:10]
            if m and m["sent"] and m.get("new") and what and m["id"] not in promised and (m["id"], what) not in seen:
                seen.add((m["id"], what))
                self._insert("promise", m["id"], what, due if DAY.fullmatch(due) else None)

    def _addressees(self, m: dict) -> list[list[tuple]]:
        """Koho může odeslaná zpráva oslovovat, podle přednosti: Komu, Kopie, kdo ve vlákně psal."""
        wrote = [x["people"]["from"][0] for x in self.batch
                 if x["conversation"] == m["conversation"] and not x["sent"] and x["people"]["from"]]
        return [m["people"]["to"], m["people"]["cc"], wrote]

    def save_classified(self, summary: dict) -> None:
        """Úkoly, důležité zprávy, FYI a termíny tak, jak je roztřídil model."""
        deadlines = self._deadlines(summary["dates"], f"{self.now:%Y-%m-%d}")
        for a in summary["action_items"]:
            due = str(a.get("due") or "")[:10]
            self._add("action", a, a.get("task"), due if DAY.fullmatch(due) else deadlines.get(a.get("email")))
        for kind in ("important", "fyi"):
            for x in summary[kind]:
                self._add(kind, x, x.get("note"))
        for d in summary["dates"]:
            if DAY.match(clean(d.get("date"))):
                self._add("date", d, d.get("what") or "?", clean(d["date"])[:16])

    @staticmethod
    def _deadlines(dates: list[dict], today: str = "") -> dict:
        """E-mail → termín, který model uvedl jen mezi daty („Deadline for …“), ne u úkolu.
        Úkol z téhož e-mailu bez termínu ho dostane. Datum, které už minulo, termín není."""
        found = {}
        for d in dates:
            day = clean(d.get("date"))[:10]
            if DAY.fullmatch(day) and day >= today and DEADLINE.search(clean(d.get("what"))):
                found.setdefault(d.get("email"), day)
        return found

    def _add(self, kind: str, item: dict, text, due=None) -> None:
        """Položka od modelu, po zásahu pevných pravidel."""
        msg = self._message(item.get("email"))
        if not msg or msg["sent"]:
            return  # položka musí patřit přijatému e-mailu: z vlastní odeslané pošty úkoly ani poznámky nejsou
        if kind == "date" and has_passed(due, self.now):
            return  # termín, který už minul, do přehledu nepatří
        if not grounded(text, msg):
            # číslo účtu, adresa nebo odkaz, které v e-mailu nejsou: model je přenesl odjinud (z jiného
            # e-mailu dávky, který se za tenhle vydává) – místo textu modelu jen výzva přečíst si originál
            if kind == "date":
                return
            kind, item, due = "important" if kind == "action" else kind, {}, None
            text = f"Read this e-mail yourself, its summary named details that are not in it: {thread_title(clean(msg['subject']))}"
        invited = (msg.get("invite") or {}).get("method") == "REQUEST"
        if msg["bulk"] or invited:
            if kind == "date":
                return  # termín hromadné akce do přehledu nepatří; pozvánka má vlastní položku
            kind = "fyi"  # hromadná/ztlumená pošta ani pozvánka není úkol, ať model řekne cokoli
        elif msg.get("suspect") and kind in ("action", "date"):
            # e-mail, který se snaží řídit model, úkol ani termín nedá – jen upozornění, že přišel
            kind, text, item, due = "important", f"Suspicious e-mail, do not act on it: {clean(text)}", {}, None
        elif msg.get("vip") and kind == "fyi":
            kind = "important"  # odesílatel „vždy důležitý“ nikdy nespadne do FYI
        text = plain(text)
        if kind == "action" and (msg["id"] in self.has_action or self._tracked(msg, text)):
            return  # zpráva už úkol má (otevřený, hotový nebo odmítnutý), nebo ho vlákno už vede
        priority = None
        if kind in ("action", "important"):
            priority = item.get("priority") if item.get("priority") in ("high", "low") else "normal"
            if msg.get("vip"):
                priority = "high"
            if msg.get("suspect"):
                priority = "normal"  # naléhavost si takový e-mail přisuzuje sám
        if text:  # citát jen od úkolu, který model napsal sám (ne od náhradního textu výše)
            self._insert(kind, msg["id"], text, due, priority, evidence(item.get("quote"), msg) if item else None)

    def _tracked(self, msg: dict, text: str) -> bool:
        """Je ve vlákně už otevřený úkol téhož znění?"""
        return bool(self.db.execute(
            "SELECT 1 FROM items i JOIN messages m ON m.id = i.message_id WHERE i.kind = 'action' "
            "AND i.status = 'open' AND m.conversation = ? AND i.text = ?", (msg["conversation"], text)).fetchone())

    def save_flag(self, m: dict) -> None:
        """Vlaječka v Mailu = chci s tím něco udělat, i když model úkol nevidí."""
        if not m["flagged"] or m["id"] in self.has_action:
            return
        if m["id"] not in self.acted:
            self._insert("action", m["id"], f"Follow up: {thread_title(clean(m['subject']))}", None, "normal")
        self.db.execute("UPDATE items SET origin = 'flag' WHERE kind = 'action' AND message_id = ? "
                        "AND run_id = ?", (m["id"], self.run_id))

    def save_invitation(self, m: dict) -> None:
        """Pozvánka čeká na odpověď (hromadné a proběhlé ne); zrušení schůzky ji zavírá."""
        invite = m.get("invite") or {}
        if invite.get("method") == "CANCEL":
            if not m.get("suspect"):  # zrušení si může poslat kdokoli; to, které se snaží řídit model, nic nezavře
                self.days |= tracking.cancel_invites(self.db, m, self.now)
            return
        start = invite.get("start")
        if invite.get("recurring") and has_passed(start, self.now):
            start = None  # série: první termín je pryč, další neznáme → pozvánka bez data
        if (invite.get("method") == "REQUEST" and not m["bulk"] and m["id"] not in self.has_invite
                and invite["attendees"] <= self.cfg["invite_max_attendees"] and not has_passed(start, self.now)):
            self._insert("invite", m["id"], thread_title(m["subject"]), start)
            if invite.get("uid"):
                self.db.execute("UPDATE items SET uid = ? WHERE id = ?", (invite["uid"], self.created[-1]))

    def save_unplaced(self) -> None:
        """Zpráva, kterou model ani napodruhé nezařadil, nesmí z přehledu vypadnout: FYI
        s předmětem; psaná přímo čtenáři jde mezi důležité, protože ji nikdo neposoudil."""
        placed = self._ids_where("SELECT message_id FROM items WHERE kind != 'date' AND message_id IN ({ids})")
        mine = people.my_addresses(self.db)
        for n, m in enumerate(self.batch, 1):
            if m["sent"] or m["id"] in placed:
                continue
            direct = any(address in mine for _, address in m["people"]["to"])
            if direct and not m["bulk"]:
                self._add("important", {"email": n}, f"Not sorted by the model, please read: {thread_title(m['subject'])}")
            else:
                self._add("fyi", {"email": n}, m["subject"])
