"""Úlohy pro agenta: co potřebuje přístup k Mailu, ale chce to UI (které ho nemá).

UI úlohu zařadí do tabulky jobs a vzbudí agenta (request_job); agent ji vyřídí na začátku
běhu (process_jobs). Zatím jediná úloha: shrnutí celého vlákna.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import time

from . import agent, llm, mailbox, prompts
from .people import my_addresses, resolve
from .store import opened
from .text import clean, error_line, md_text, thread_title

THREAD_BODY_CHARS = 6000  # kolik z každé zprávy vlákna jde do shrnutí
POLL_SECONDS = 1.5
POLLS_PER_KICK = 8        # agenta budíme znovu, kdyby běh mezitím skončil bez naší úlohy


def catch_up(db: sqlite3.Connection, cfg: dict, arg: str) -> str:
    """Shrnutí celého vlákna na vyžádání; výsledek si pamatuje tabulka threads.

    Model řekne, o co jde, kde to stojí a ve které zprávě zazněla jaká otázka (a jestli už je
    zodpovězená). Kdo se ptá a kdo dluží odpověď, se nebere od modelu, ale z odesílatele
    a adresátů té zprávy – model si to u delších vláken plete, hlavně mezi jmenovci."""
    conversation = int(arg)
    messages = mailbox.thread_messages(cfg, conversation, THREAD_BODY_CHARS)
    if not messages:
        raise SystemExit("Vlákno už v Mailu není.")
    mine = frozenset(my_addresses(db))
    user = prompts.thread_prompt(messages, prompts.char_budget(cfg, 0.7), prompts.reader_name(cfg), mine)
    data = _json(cfg, prompts.catchup_system(cfg), user, prompts.CATCHUP_SCHEMA)
    tasks = [r[0] for r in db.execute(
        "SELECT i.text FROM items i JOIN messages m ON m.id = i.message_id WHERE m.conversation = ? "
        "AND i.kind = 'action' AND i.status = 'open' AND i.snoozed_until IS NULL AND m.sent = 0", (conversation,))]
    brief = _render(data, messages, mine, tasks)
    with db:
        db.execute(
            "INSERT INTO threads (conversation, title, brief, brief_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(conversation) DO UPDATE SET brief = excluded.brief, brief_at = excluded.brief_at",
            (conversation, thread_title(messages[-1]["subject"]), brief, dt.datetime.now().astimezone().isoformat()))
    return brief


def _json(cfg: dict, system: str, user: str, schema: dict) -> dict:
    """Odpověď modelu jako slovník; neplatný JSON se zkusí ještě jednou."""
    for attempt in (1, 2):
        data = llm.parse(llm.chat(cfg, system, user, schema))
        if data is not None:
            return data
    raise SystemExit("Model nevrátil shrnutí ve správném tvaru – zkuste to znovu.")


def _render(data: dict, messages: list[dict], mine: frozenset, tasks: list[str]) -> str:
    """Shrnutí jako Markdown. Otevřené body: kdo na koho čeká podle odesílatele a adresátů zprávy,
    ve které otázka zazněla; čtenář je „you“. Markdown je jen kostra, kterou skládáme tady –
    každý text od modelu i z e-mailu (jména) jde přes md_text, takže se vykreslí jako text."""
    def name(person) -> str:
        return "you" if person[1] in mine else md_text(person[0] or person[1])

    def texts(value) -> list[str]:
        return [md_text(line) for line in value if isinstance(line, str) and clean(line)] if isinstance(value, list) else []

    owed, waiting, others = [], [], []
    for r in data.get("requests") if isinstance(data.get("requests"), list) else []:
        if not isinstance(r, dict):
            continue
        number, what = r.get("message"), md_text(r.get("what"))
        if not what or r.get("answered") is True or isinstance(number, bool) or not isinstance(number, int) \
                or not 1 <= number <= len(messages):
            continue
        m = messages[number - 1]
        people = m.get("people") or {"from": [], "to": [], "cc": []}
        named = resolve(clean(r.get("of")), [people["to"], people["cc"]]) if clean(r.get("of")) else None
        asked = [named] if named and named[1] else people["to"]
        asked_names = ", ".join(dict.fromkeys(name(p) for p in asked)) or "the others"
        asker = "you" if m["sent"] else (name(people["from"][0]) if people["from"] else md_text(m["from"]))
        if m["sent"]:
            waiting.append(f"- You are waiting for {asked_names}: {what}")
        elif any(p[1] in mine for p in asked):
            owed.append(f"- You owe {asker}: {what}")
        else:
            others.append(f"- {asker} is waiting for {asked_names}: {what}")
    standing = [f"- {line}" for line in texts(data.get("standing"))]
    step = [f"- {md_text(task)}" for task in tasks] + [line.replace("- You owe ", "- Answer ", 1) for line in owed]
    return (f"**What it is about**\n{md_text(data.get('about')) or '—'}\n\n"
            f"**Where it stands**\n" + ("\n".join(standing) or "—") + "\n\n"
            "**Open points**\n" + ("\n".join(owed + waiting + others) or "Nothing is open.") + "\n\n"
            "**Your next step**\n" + ("\n".join(step) or ("Nothing – you are waiting for a reply." if waiting else "Nothing.")))


# druh úlohy → funkce (db, cfg, argument) → výsledek jako text
JOBS = {"catchup": catch_up}


def process_jobs(db: sqlite3.Connection, cfg: dict) -> None:
    """Agent vyřídí, co si UI objednalo."""
    for job in db.execute("SELECT * FROM jobs WHERE status = 'pending' ORDER BY id").fetchall():
        try:
            status, result = "done", JOBS[job["kind"]](db, cfg, job["arg"])
        except KeyboardInterrupt:
            raise
        except BaseException as e:  # i SystemExit z volání modelu: chyba patří úloze, ne celému běhu
            status, result = "error", error_line(e, 300)
        with db:
            db.execute("UPDATE jobs SET status = ?, result = ? WHERE id = ?", (status, result, job["id"]))
        print(f"Úloha {job['kind']} {job['arg']}: {status}")


def request_job(kind: str, arg: str, timeout: float = 240) -> str:
    """Z UI: zařadí úlohu, vzbudí agenta a počká na výsledek."""
    if not agent.running():
        raise SystemExit("Agent na pozadí neběží – spusťte ho v Mailroom Status.")
    with opened() as db:
        with db:  # táž úloha už čeká (dvojí otevření v UI) → počkáme na ni, model poběží jednou
            waiting = db.execute("SELECT id FROM jobs WHERE kind = ? AND arg = ? AND status = 'pending'",
                                 (kind, arg)).fetchone()
            job = waiting[0] if waiting else db.execute(
                "INSERT INTO jobs (kind, arg, status, created_at) VALUES (?, ?, 'pending', ?)",
                (kind, arg, dt.datetime.now().astimezone().isoformat())).lastrowid
        deadline = time.time() + timeout
        while time.time() < deadline:
            agent.kickstart()
            for _ in range(POLLS_PER_KICK):
                time.sleep(POLL_SECONDS)
                status, result = db.execute("SELECT status, result FROM jobs WHERE id = ?", (job,)).fetchone()
                if status == "done":
                    return result
                if status == "error":
                    raise SystemExit(result)
        with db:
            db.execute("UPDATE jobs SET status = 'error', result = 'timeout' WHERE id = ? AND status = 'pending'",
                       (job,))
    raise SystemExit("Agent na pozadí úlohu včas nedokončil – zkuste to znovu.")
