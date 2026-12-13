"""Konfigurace a umístění souborů aplikace."""

from __future__ import annotations

import json
import os
from pathlib import Path

# Vše, co si aplikace pamatuje, leží tady. Cesty se odvozují při každém volání, takže stačí
# přesměrovat CONFIG_DIR (testy).
def _config_home() -> Path:
    """$XDG_CONFIG_HOME (jen absolutní cesta), jinak ~/.config."""
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    return Path(xdg) if os.path.isabs(xdg) else Path.home() / ".config"


CONFIG_DIR = _config_home() / "mailroom"
# Spouštěč, na který míří launchd agent i odkaz pro Raycast
ENTRY_POINT = Path(__file__).resolve().parent.parent / "mailroom.py"

DEFAULT_CONFIG = {
    # Odkud se pošta čte (viz mailroom/sources); zatím jen "apple_mail"
    "source": "apple_mail",
    "mail_dir": "~/Library/Mail",
    # Účty, které se nečtou vůbec (názvy z --list-folders); přepíná se i v Raycastu (Status)
    "accounts_off": [],
    # Část názvu účtu (viz --list-folders); "" = všechny účty
    "account_filter": "",
    # "inbox" = jen doručená pošta, "all" = vše kromě odeslaných/koše/spamu/konceptů
    "folders": "inbox",
    "ollama_url": "http://localhost:11434",
    "model": "gemma4",
    # Kdo přehled čte (jméno, příp. adresa) – model podle toho pozná, co je úkol pro vás
    "reader": "",
    # Brát v úvahu i odeslanou poštu: na co už jste odpověděl a co jste komu slíbil
    "include_sent": True,
    # Hromadné adresy (část adresy/jména v Komu nebo Kopii): takové zprávy jdou vždy jen do FYI
    "bulk_recipients": [],
    # Zprávy, které se modelu vůbec nepošlou: části odesílatele nebo předmětu
    "ignore": [],
    # Kontext modelu v tokenech; dávky e-mailů se mu přizpůsobí
    "num_ctx": 16384,
    "max_body_chars": 2000,
    # Jazyk textu shrnutí (nadpisy sekcí jsou vždy anglicky)
    "language": "English",
    # Složka pro poznámky – typicky uvnitř Obsidian vaultu
    "output_dir": "~/Documents/Mail summaries",
    # Odkaz na denní poznámku, {date} = YYYY-MM-DD; "" = žádný odkaz
    "daily_note_link": "",
    # Akční položky jako úkoly "- [ ]" (uvidí je plugin Tasks)
    "tasks": True,
    # Notifikace: "actions" = nový úkol pro vás + vysoká priorita, "all" = každý běh, "off"
    "notify": "actions",
    # Ranní souhrn (první běh po této hodině); None = vypnuto
    "digest_hour": 8,
    # Po kolika dnech bez odpovědi se čekání zvýrazní a počítá do ranního souhrnu
    "waiting_days": 2,
    # Kolik znaků textu z každé přílohy (PDF, Word, Excel…) jde modelu; 0 = přílohy nečíst
    "attachment_chars": 1500,
    # Pozvánky s více účastníky se berou jako hromadné a mezi "Invitations" nejdou
    "invite_max_attendees": 40,
    # Kolik minut před schůzkou upozornit na otevřené věci s účastníky; None = vypnuto
    "meeting_prep_minutes": 45,
    # Po kolika dnech se z databáze smažou texty e-mailů (shrnutí zůstávají); None = nikdy
    "body_retention_days": 30,
    # Kolik denních záloh databáze držet v ~/.config/mailroom/backups; 0 = nezálohovat
    "backup_keep": 7,
    # Jak daleko zpět hledat dosud neshrnuté zprávy (pokrývá víkend)
    "lookback_hours": 96,
    # Jak často se agent dívá do Mailu ({"every_minutes": 1}; běží, jen když Mac nespí), nebo pevný
    # čas: {"hour": 7, "minute": 30, "weekdays": [1, 2, 3, 4, 5]} (1 = pondělí … 7 = neděle).
    # Kontrola je levná a model nevolá; ten se pouští, až když přijde něco nového.
    "schedule": {"every_minutes": 1},
    # Nejkratší rozestup mezi běhy modelu v minutách: pošta, která přijde dřív, počká a shrne se
    # najednou (model se nenačítá pořád dokola a maily jedné konverzace jdou spolu)
    "model_gap_minutes": 5,
    # Po kolika dnech bez pohybu se otevřený úkol zeptá, jestli ještě platí
    "stale_days": 14,
    # Týdenní přehled do poznámek: první běh po této hodině v tento den (1 = pondělí); None = vypnuto
    "review": {"weekday": 5, "hour": 14},
}

# klíče, které musí být číslo / seznam – jinak běh spadne nesrozumitelně až někde uvnitř
NUMBERS = ("num_ctx", "max_body_chars", "waiting_days", "attachment_chars", "invite_max_attendees",
           "lookback_hours", "model_gap_minutes", "stale_days")
OPTIONAL_NUMBERS = ("body_retention_days", "backup_keep", "digest_hour", "meeting_prep_minutes")  # null = vypnuto
LISTS = ("bulk_recipients", "ignore", "accounts_off")


def private_dir(path: Path) -> None:
    """Založí složku jen pro vlastníka (0700) a totéž vynutí u existující: je v ní text pošty."""
    path.mkdir(parents=True, exist_ok=True)
    try:
        if path.stat().st_mode & 0o077:
            path.chmod(0o700)
    except OSError:
        pass


def private_file(path: Path) -> None:
    """Existující soubor s textem pošty zpřístupní jen vlastníkovi (0600)."""
    try:
        if path.stat().st_mode & 0o077:
            path.chmod(0o600)
    except OSError:
        pass


def config_file() -> Path:
    return CONFIG_DIR / "config.json"


def db_file() -> Path:
    return CONFIG_DIR / "mail.db"


def context_file() -> Path:
    """Volný text pro model: kdo jste, co má prioritu, co je šum. Čte se při každém běhu."""
    return CONFIG_DIR / "context.md"


def backup_dir() -> Path:
    return CONFIG_DIR / "backups"


def script_link() -> Path:
    """Stálá cesta ke spouštěči pro UI (Raycast), ať repozitář leží kdekoli."""
    return CONFIG_DIR / "mailroom.py"


def load_config() -> dict:
    """Konfigurace doplněná o výchozí hodnoty. Co nejde načíst nebo nedává smysl, skončí
    srozumitelnou chybou (SystemExit), ne výjimkou odněkud zevnitř."""
    private_dir(CONFIG_DIR)
    path = config_file()
    for file in (path, context_file()):
        private_file(file)
    if not path.exists():
        path.write_text(json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False) + "\n")
        print(f"Vytvořen konfigurační soubor {path} (výchozí hodnoty).")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SystemExit(f"Konfigurace {path} nejde načíst: {e}")
    if not isinstance(data, dict):
        raise SystemExit(f"Konfigurace {path} musí být objekt JSON ({{ … }}).")
    cfg = {**DEFAULT_CONFIG, **data}
    for key in LISTS:
        cfg[key] = [cfg[key]] if isinstance(cfg[key], str) else cfg[key]
        if not isinstance(cfg[key], list) or not all(isinstance(x, str) for x in cfg[key]):
            raise SystemExit(f"Konfigurace {path}: „{key}“ musí být seznam textů.")
    for key in NUMBERS:
        if isinstance(cfg[key], bool) or not isinstance(cfg[key], (int, float)) or cfg[key] < 0:
            raise SystemExit(f"Konfigurace {path}: „{key}“ musí být nezáporné číslo.")
    for key in OPTIONAL_NUMBERS:
        if cfg[key] is not None and (isinstance(cfg[key], bool) or not isinstance(cfg[key], (int, float)) or cfg[key] < 0):
            raise SystemExit(f"Konfigurace {path}: „{key}“ musí být nezáporné číslo nebo null.")
    review = cfg["review"]

    def within(value, low: int, high: int) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high

    if review is not None and not (isinstance(review, dict) and within(review.get("weekday"), 1, 7)
                                   and within(review.get("hour"), 0, 23)):
        raise SystemExit(f"Konfigurace {path}: „review“ je null nebo {{\"weekday\": 5, \"hour\": 14}} "
                         "(den 1–7, hodina 0–23).")
    if not isinstance(cfg["source"], str):
        raise SystemExit(f"Konfigurace {path}: „source“ musí být text (\"apple_mail\").")
    if not (isinstance(cfg["ollama_url"], str) and cfg["ollama_url"].startswith(("http://", "https://"))):
        raise SystemExit(f"Konfigurace {path}: „ollama_url“ musí začínat http:// nebo https://.")
    plan = cfg["schedule"]
    timed = isinstance(plan, dict) and within(plan.get("hour"), 0, 23) and within(plan.get("minute"), 0, 59) \
        and isinstance(plan.get("weekdays"), list) and plan["weekdays"] and all(within(d, 1, 7) for d in plan["weekdays"])
    every = isinstance(plan, dict) and isinstance(plan.get("every_minutes"), (int, float)) \
        and not isinstance(plan.get("every_minutes"), bool) and plan["every_minutes"] > 0
    if not (every or timed):
        raise SystemExit(f"Konfigurace {path}: „schedule“ je {{\"every_minutes\": 1}} nebo "
                         "{\"hour\": 7, \"minute\": 30, \"weekdays\": [1, 2, 3, 4, 5]}.")
    return cfg


def set_account(name: str, on: bool, known=()) -> list[str]:
    """Zapne nebo vypne čtení účtu: upraví „accounts_off“ v config.json a nic jiného v něm.
    Starší „account_filter“ se přitom převede na seznam vypnutých účtů (z `known`, názvů, které
    jsou známé) a vyprázdní – jinak by účet, který filtr nepouští, nešlo zapnout. Vrací nový
    seznam vypnutých účtů."""
    from .sources import account_on
    cfg = load_config()  # ověří, že je soubor v pořádku, a založí ho, když chybí
    path = config_file()
    data = json.loads(path.read_text(encoding="utf-8"))
    off = list(cfg["accounts_off"])
    if cfg["account_filter"]:
        if not any(not account_on(cfg, n) for n in known):
            # bez seznamu účtů by převod filtru zapnul všechno, co filtr dosud nepouštěl
            raise SystemExit("Účty, které „account_filter“ nepouští, ještě nejsou známé. Počkejte na "
                             "další kontrolu pošty, nebo upravte config.json ručně.")
        for n in known:
            if not account_on(cfg, n) and n.casefold() not in {a.casefold() for a in off}:
                off.append(n)
        data["account_filter"] = ""
    off = [a for a in off if a.casefold() != name.casefold()]
    if not on:
        off.append(name)
    data["accounts_off"] = off
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return off
