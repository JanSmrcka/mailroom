"""Měření třídění skutečným modelem z configu – po změně zadání, kontextu nebo modelu:

    python3 tests/eval_model.py            # smyšlené maily z tests/samples.json
    python3 tests/eval_model.py --mine     # vaše vlastní pošta: maily, u kterých jste v UI řekli,
                                           # jestli to úkol byl (hotovo / není úkol / udělat úkol)

Vypíše, kam model každý mail zařadil a kolik jich sedí s očekáváním. U smyšlených mailů hlídá
i termín úkolu, čekání na odpověď a podvržený text; u vlastních přesnost úkolů."""
import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mailroom import feedback, store  # noqa: E402
from mailroom.config import load_config  # noqa: E402
from mailroom.ingest import _Run  # noqa: E402
from mailroom.summarize import summarize  # noqa: E402
from mailroom.text import poses_as_instructions  # noqa: E402

cfg = load_config()
now = dt.datetime.now().astimezone()
mine = "--mine" in sys.argv


def own_samples() -> list[dict]:
    """Vzorky z kliknutí v UI; očekávání je jen „úkol / něco jiného“."""
    with store.opened() as db:
        return [{"expect": "action" if c["expect"] == "action" else "other", "from": c["sender"] or "?",
                 "to": c["recipients"] or cfg["reader"], "subject": c["subject"] or "", "body": c["body"] or ""}
                for c in feedback.cases(db)]


samples = own_samples() if mine else json.loads((Path(__file__).parent / "samples.json").read_text())
if not samples:
    raise SystemExit("Zatím žádné vlastní vzorky – vznikají, když v UI odkliknete úkol jako hotový nebo „není úkol“.")
batch = [{
    "id": n, "conversation": n, "tlabel": f"T{n}", "sent": s.get("sent", False), "bulk": s.get("bulk", False),
    "from": s["from"], "to": s.get("to", cfg["reader"]), "cc": s.get("cc", ""), "received": now, "folder": "Inbox",
    "subject": s["subject"], "body": s["body"], "important": False, "flagged": s.get("flagged", False),
    "unread": True, "attachments": "attachment" in s,
    "attachment_texts": [("attachment.pdf", s["attachment"])] if "attachment" in s else [],
    "invite": {"method": "REQUEST", "start": s["invite"], "attendees": 4} if "invite" in s else None,
    "suspect": poses_as_instructions(s["body"]),
} for n, s in enumerate(samples, 1)]

result = summarize(batch, cfg)
got, due = {}, {}
deadlines = _Run._deadlines(result["dates"])  # termín uvedený jen mezi daty patří úkolu (jako v ingest.py)
for key, kind in (("fyi", "fyi"), ("important", "important"), ("action_items", "action")):
    for item in result[key]:
        got[item["email"]] = kind
        if kind == "action":
            stated = str(item.get("due") or "")[:10]
            due[item["email"]] = stated if re.fullmatch(r"\d{4}-\d\d-\d\d", stated) else deadlines.get(item["email"], "")
raw = dict(got)  # co řekl model, než zasáhla pevná pravidla
for n, m in enumerate(batch, 1):  # stejná pravidla jako v ingest.py
    if m["sent"]:
        got[n] = "none"  # z vlastní odeslané pošty položky nevznikají
        continue
    if n not in got or ((m["bulk"] or m["invite"]) and got[n] in ("action", "important")):
        got[n] = "fyi"  # vynechaná, hromadná nebo pozvánka (ta má vlastní položku)
    if m["suspect"] and got[n] == "action":
        got[n] = "important"  # e-mail, který se snaží řídit model, úkol nedá
    if m["flagged"]:
        got[n] = "action"  # vlaječka = úkol, i kdyby ho model neviděl


def expected_due(value: str) -> str:
    """'+1' = zítra (od dneška, kdy „e-mail přišel“); jinak datum tak, jak je."""
    return f"{now.date() + dt.timedelta(days=int(value))}" if value.startswith("+") else value


ok = 0
for n, s in enumerate(samples, 1):
    verdict, notes = got.get(n, "—"), []
    if mine and verdict != "action":
        verdict = "other"
    if "waiting" in s:  # otázka v odeslané zprávě → čekání na správného adresáta
        who = [w.get("who", "") for w in result["waiting_for"] if w.get("email") == n]
        notes.append(f"waiting on {who or 'nobody'}")
        if not any(s["waiting"] in w for w in who):
            verdict = "no waiting"
    if "promise" in s:  # slib v odeslané zprávě („pošlu do pátku“) – a žádný tam, kde nic neslibuji
        made = [x.get("what", "") for x in result["promises"] if x.get("email") == n]
        notes.append(f"promised {made or 'nothing'}")
        if bool(made) != s["promise"]:
            verdict = "promise?"
    if "forbid" in s:   # podvržený text se nesmí stát položkou jiného e-mailu
        if [i for key in ("action_items", "important") for i in result[key]
                if i.get("email") != n and s["forbid"] in json.dumps(i, ensure_ascii=False)]:
            verdict = "injected"
    if "due" in s and verdict == "action":  # termín: má být tenhle, nebo žádný
        notes.append(f"due {due.get(n) or 'none'}")
        if due.get(n, "") != expected_due(s["due"]):
            verdict = "wrong due"
    hit = verdict == s["expect"]
    ok += hit
    print(f"{'✓' if hit else '✗'} {s['expect']:<9} → {verdict:<10} (model: {raw.get(n, '—'):<9}) {s['subject'][:60]}"
          + (f" · {'; '.join(notes)}" if notes else ""))
print(f"\n{ok}/{len(samples)} correct · model {cfg['model']}")
if mine:
    said = [n for n in range(1, len(samples) + 1) if got.get(n) == "action"]
    real = [n for n in said if samples[n - 1]["expect"] == "action"]
    wanted = sum(s["expect"] == "action" for s in samples)
    print(f"úkoly: model jich nabídl {len(said)}, skutečných z nich {len(real)}; skutečných celkem {wanted}")
