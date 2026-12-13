"""Společné pomůcky testů: ukázkové zprávy, odpovědi modelu, soubory jako v Apple Mailu
a test s prázdnou databází. Testy běží bez Mailu, bez modelu a bez agenta."""
import contextlib
import datetime as dt
import io
import json
import re
import sys
import tempfile
import types
import unittest
import zipfile
from email.message import EmailMessage
from email.utils import getaddresses
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mailroom import config, llm, mailbox, meetings, notes, notifications, pipeline, rules, sources, store  # noqa: E402
from mailroom.ingest import save_run  # noqa: E402

NOW = dt.datetime(2026, 12, 8, 9, 0).astimezone()
TODAY = f"{NOW:%Y-%m-%d}"

ICS = """BEGIN:VCALENDAR
METHOD:REQUEST
BEGIN:VTIMEZONE
BEGIN:STANDARD
DTSTART:16010101T030000
END:STANDARD
END:VTIMEZONE
BEGIN:VEVENT
UID:040000008200E00074C5B7101A82E008@corp
ATTENDEE;CN=Bob:mailto:bob@x
ATTENDEE;CN="Carol
 White":mailto:carol@x
DTSTART;TZID=W. Europe Standard Time:20261210T093000
DTEND;TZID=W. Europe Standard Time:20261210T103000
SUMMARY:Planning
END:VEVENT
END:VCALENDAR
"""


# ---- zprávy a odpovědi modelu ------------------------------------------------

def mail(id, conversation=1, sent=False, minutes=0, **extra):
    """Zpráva tak, jak ji vrací mailbox.fetch_messages."""
    m = {"id": id, "conversation": conversation, "sent": sent, "bulk": False, "flagged": False,
         "received": NOW + dt.timedelta(minutes=minutes), "sender": "Alice", "address": "alice@x",
         "subject": "Re: Deploy", "link": f"message://%3C{id}%40x%3E", "body": "Can you deploy?",
         "account": "Work", "mailbox": "Inbox", "to": "Bob Brown <bob@x>, Carol White <carol@x>", "cc": "",
         "from": "Alice <alice@x>", "folder": "Work / Inbox", "important": False, "unread": True,
         "attachments": False, "invite": None, "suspect": False, "tlabel": f"T{conversation}", **extra}
    if "from" not in extra:
        m["from"] = "Me <me@x>" if sent else f"{m['sender']} <{m['address']}>"
    m.setdefault("people", {role: [(name, address.lower()) for name, address in getaddresses([m[role]]) if address]
                            for role in ("from", "to", "cc")})
    return m


def invitation(id, start="2026-12-10 09:30", attendees=3, method="REQUEST", uid=None, **extra):
    """Zpráva s pozvánkou na schůzku."""
    extra.setdefault("subject", "Planning")
    return mail(id, conversation=id, invite={"method": method, "start": start, "attendees": attendees, "uid": uid},
                **extra)


def summary(**lists):
    """Odpověď modelu při třídění."""
    return {"action_items": [], "important": [], "fyi": [], "dates": [], "threads": [], "waiting_for": [], "promises": [], **lists}


def action(email=1, task="Deploy", **extra):
    return {"email": email, "task": task, "due": "", "priority": "normal", **extra}


# ---- soubory -----------------------------------------------------------------

def pdf(text: str) -> bytes:
    """Nejmenší platné PDF s jedním řádkem textu."""
    stream = f"BT /F1 18 Tf 40 100 Td ({text}) Tj ET".encode()
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R "
               b"/Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for n, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)


def office(member: str, xml: str) -> bytes:
    """Dokument Wordu/Excelu = zip s jedním XML."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr(member, xml)
    return buffer.getvalue()


def write_emlx(folder: Path, rowid: int, msg: EmailMessage, partial: bool = False) -> Path:
    """Zpráva na disku tak, jak ji ukládá Apple Mail."""
    path = folder / "Data" / "0" / "3" / "Messages" / f"{rowid}{'.partial' if partial else ''}.emlx"
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = msg.as_bytes()
    path.write_bytes(b"%d\n%s<plist/>" % (len(raw), raw))
    return path


# ---- test s databází ---------------------------------------------------------

class StoreCase(unittest.TestCase):
    """Prázdná databáze v dočasné složce; notifikace a volání modelu se jen zaznamenávají."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.patch(config, "CONFIG_DIR", self.root)
        # skutečnou schránku testy nečtou nikdy: co z mailbox nepodstrčí, spadne tady
        self.patch(sources, "get", lambda cfg: self.fail("test reached the real mail source"))
        self.cfg = {**config.DEFAULT_CONFIG, "output_dir": str(self.root / "notes"), "model": "test",
                    "notify": "actions"}
        self.db = store.open_store()
        self.addCleanup(self.db.close)
        self.notified, self.prompts = [], []
        self.patch(notifications, "notify", lambda cfg, title, text, url=None: self.notified.append((title, text)))
        self.patch(llm, "chat",
                   lambda cfg, system, user, schema=None: self.prompts.append((system, user)) or " model text ")

    def patch(self, target, name, value):
        """Nahradí atribut modulu do konce testu."""
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def save(self, batch, now=NOW, **lists):
        """Uloží běh s danou odpovědí modelu a přegeneruje poznámky; vrací ID nových položek."""
        rules.apply_rules(self.db, batch)
        days, created = save_run(self.db, self.cfg, summary(**lists), batch, now, now)
        for day in days:
            notes.export_day(self.db, self.cfg, day)
        return created

    def items(self, columns="kind, text, status", where="1"):
        return [tuple(r) for r in self.db.execute(f"SELECT {columns} FROM items WHERE {where} ORDER BY id")]

    def note(self):
        return notes.note_path(self.cfg, TODAY).read_text()


class PipelineCase(StoreCase):
    """Celý běh nad smyšlenou schránkou. `self.inbox` = zprávy v Mailu (viz mail()); model
    odpovídá podle předmětu: `self.tasks[předmět] = úkol`, `self.asks[předmět] = (koho, co)`."""

    def setUp(self):
        super().setUp()
        self.inbox, self.tasks, self.asks, self.undownloaded = [], {}, {}, set()
        self.answered = True   # co model řekne na „odpověděl ten člověk na otázku?“
        self.cfg.update(model_gap_minutes=0, digest_hour=None)
        # smyšlená schránka jako zdroj pošty: běh jde celou cestou přes mailbox (i vypnuté účty)
        self.source = types.SimpleNamespace(
            NAME="test",
            fetch_messages=self._fetch,
            newest_rowid=lambda cfg: max((m["id"] for m in self.inbox), default=0),
            signature=lambda cfg: repr(sorted((m["id"], m["flagged"]) for m in self.inbox)),
            oldest_indexed_after=lambda cfg, rowid, floor: min(
                (m["received"] for m in self.inbox if m["id"] > rowid and m["received"] >= floor), default=None),
            flag_states=lambda cfg, ids: {m["id"]: m["flagged"] for m in self.inbox if m["id"] in ids},
            thread_messages=lambda cfg, conversation, limit: sorted(
                (dict(m) for m in self.inbox if m["conversation"] == conversation), key=lambda m: m["received"]),
            accounts=lambda cfg: sorted({m["account"] for m in self.inbox}),
            attachment_texts=lambda cfg, m, limit: [])
        self.patch(sources, "get", lambda cfg: self.source)
        self.patch(meetings, "upcoming_meetings", lambda now, hours=24: [])
        self.patch(llm, "chat", self._chat)

    def _fetch(self, cfg, since, sent=False, flagged=False, missing=None):
        found = [dict(m) for m in self.inbox
                 if m["sent"] == sent and m["received"] >= since and (m["flagged"] or not flagged)]
        if missing is not None:  # index je zná, soubor ještě není stažený
            missing += [m["id"] for m in found if m["id"] in self.undownloaded]
        return sorted((m for m in found if m["id"] not in self.undownloaded), key=lambda m: m["received"],
                      reverse=True)

    def _chat(self, cfg, system, user, schema=None):
        self.prompts.append((system, user))
        if "check whether a reply answers" in system:
            return json.dumps({"answered": self.answered})
        answer = summary()
        for block in re.split(r"(?m)^### EMAIL ", user)[1:]:
            number, subject = int(block.split("\n")[0]), re.search(r"(?m)^Subject: (.*)$", block)[1]
            if subject in self.asks:
                who, what = self.asks[subject]
                answer["waiting_for"].append({"email": number, "who": who, "what": what})
            if subject in self.tasks:
                answer["action_items"].append(action(number, self.tasks[subject]))
            elif "Direction: SENT" not in block:
                answer["fyi"].append({"email": number, "note": "noted"})
        return json.dumps(answer)

    def run_at(self, now=NOW, hours=None):
        """Běh agenta v daný čas, stejnou cestou jako pipeline.run."""
        with contextlib.redirect_stdout(io.StringIO()) as self.out:
            if not hours and store.get_meta(self.db, "mail_state") == mailbox.signature(self.cfg):
                pipeline.tick(self.db, self.cfg, now)
            else:
                pipeline._run(self.db, self.cfg, now, hours, False)

    def summarised(self) -> list[str]:
        """Předměty e-mailů, které model dostal při posledním volání."""
        return re.findall(r"(?m)^Subject: (.*)$", self.prompts[-1][1])

    def waiting(self, columns="recipient, status"):
        return [tuple(r) for r in self.db.execute(f"SELECT {columns} FROM waiting ORDER BY id")]
