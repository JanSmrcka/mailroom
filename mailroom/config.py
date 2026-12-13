"""Configuration and locations of the app's files."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# Everything the app remembers lives here. Paths are derived on every call, so redirecting
# CONFIG_DIR is enough (tests).
def _config_home() -> Path:
    """$XDG_CONFIG_HOME (absolute path only), otherwise ~/.config."""
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    return Path(xdg) if os.path.isabs(xdg) else Path.home() / ".config"


CONFIG_DIR = _config_home() / "mailroom"
# Launcher that both the launchd agent and the Raycast link point at
ENTRY_POINT = Path(__file__).resolve().parent.parent / "mailroom.py"

DEFAULT_CONFIG = {
    # Where mail is read from (see mailroom/sources); only "apple_mail" so far
    "source": "apple_mail",
    "mail_dir": "~/Library/Mail",
    # Accounts never read (names from --list-folders); also toggled in Raycast (Status)
    "accounts_off": [],
    # Part of the account name (see --list-folders); "" = all accounts
    "account_filter": "",
    # Accounts whose items an MCP client may see (`mailroom.py mcp`); none by default. The client
    # usually sends them to a cloud model – see SECURITY.md
    "mcp_accounts": [],
    # "inbox" = inbox only, "all" = everything except sent/trash/spam/drafts
    "folders": "inbox",
    "ollama_url": "http://localhost:11434",
    "model": "gemma4",
    # Who reads the overview (name, optionally address) – lets the model tell what is a task for you
    "reader": "",
    # Consider sent mail too: what you already replied to and what you promised to whom
    "include_sent": True,
    # Bulk addresses (part of an address/name in To or Cc): such messages always go to FYI only
    "bulk_recipients": [],
    # Messages never sent to the model: parts of the sender or subject
    "ignore": [],
    # Model context in tokens; e-mail batches adapt to it
    "num_ctx": 16384,
    "max_body_chars": 2000,
    # Language of the summary text (section headings are always English)
    "language": "English",
    # Folder for notes – typically inside an Obsidian vault
    "output_dir": "~/Documents/Mail summaries",
    # Link to the daily note, {date} = YYYY-MM-DD; "" = no link
    "daily_note_link": "",
    # Action items as "- [ ]" tasks (the Tasks plugin picks them up)
    "tasks": True,
    # Notifications: "actions" = new task for you + high priority, "all" = every run, "off"
    "notify": "actions",
    # Morning digest (first run after this hour); None = off
    "digest_hour": 8,
    # After how many days without a reply a waiting entry is highlighted and counted in the morning digest
    "waiting_days": 2,
    # How many characters of text from each attachment (PDF, Word, Excel…) go to the model; 0 = skip attachments
    "attachment_chars": 1500,
    # Invitations with more attendees count as bulk and do not go into "Invitations"
    "invite_max_attendees": 40,
    # How many minutes before a meeting to alert about open things with attendees; None = off
    "meeting_prep_minutes": 45,
    # After how many days e-mail bodies are deleted from the database (summaries stay); None = never
    "body_retention_days": 30,
    # How many daily database backups to keep in ~/.config/mailroom/backups; 0 = no backups
    "backup_keep": 7,
    # How far back to look for messages not summarised yet (covers a weekend)
    "lookback_hours": 96,
    # How often the agent looks into Mail ({"every_minutes": 1}; runs only while the Mac is awake), or a fixed
    # time: {"hour": 7, "minute": 30, "weekdays": [1, 2, 3, 4, 5]} (1 = Monday … 7 = Sunday).
    # The check is cheap and does not call the model; the model runs only when something new arrives.
    "schedule": {"every_minutes": 1},
    # Minimum gap between model runs in minutes: mail arriving sooner waits and is summarised
    # at once (the model is not reloaded over and over, and mails of one conversation go together)
    "model_gap_minutes": 5,
    # After how many days without movement an open task asks whether it still stands
    "stale_days": 14,
    # Weekly review into notes: first run after this hour on this day (1 = Monday); None = off
    "review": {"weekday": 5, "hour": 14},
}

# keys that must be a number / list – otherwise the run crashes obscurely somewhere deep inside
NUMBERS = ("num_ctx", "max_body_chars", "waiting_days", "attachment_chars", "invite_max_attendees",
           "lookback_hours", "model_gap_minutes", "stale_days")
OPTIONAL_NUMBERS = ("body_retention_days", "backup_keep", "digest_hour", "meeting_prep_minutes")  # null = off
LISTS = ("bulk_recipients", "ignore", "accounts_off", "mcp_accounts")
# keys with a fixed set of values; notify also takes the booleans of older versions (true = all, false = off)
CHOICES = {"folders": ("inbox", "all"), "notify": ("actions", "all", "off")}


def private_dir(path: Path) -> None:
    """Creates a folder for the owner only (0700) and enforces the same on an existing one: it holds mail text."""
    path.mkdir(parents=True, exist_ok=True)
    try:
        if path.stat().st_mode & 0o077:
            path.chmod(0o700)
    except OSError:
        pass


def private_file(path: Path) -> None:
    """Makes an existing file with mail text accessible to the owner only (0600)."""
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
    """Free text for the model: who you are, what has priority, what is noise. Read on every run."""
    return CONFIG_DIR / "context.md"


def backup_dir() -> Path:
    return CONFIG_DIR / "backups"


def script_link() -> Path:
    """Stable path to the launcher for the UI (Raycast), wherever the repo lives."""
    return CONFIG_DIR / "mailroom.py"


def load_config() -> dict:
    """Configuration filled in with defaults. Whatever cannot be loaded or makes no sense ends
    with a clear error (SystemExit), not an exception from somewhere inside."""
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
    # Mistakes that need not stop the agent: shown in Status (services.health), printed only in a terminal
    # (not every minute into the agent's log, nor before every error in Raycast)
    problems = []
    unknown = sorted(set(data) - set(DEFAULT_CONFIG))
    if unknown:  # a typo would otherwise silently leave the default in place
        problems.append(f"Unknown config keys, not used: {', '.join(unknown)}")
    for key in CHOICES:
        value = cfg[key]
        if not ((key == "notify" and isinstance(value, bool)) or value in CHOICES[key]):
            problems.append(f"Config \"{key}\" has an invalid value; using \"{DEFAULT_CONFIG[key]}\"")
            cfg[key] = DEFAULT_CONFIG[key]
    cfg["_problems"] = problems
    if problems and sys.stderr.isatty():
        print("\n".join(problems), file=sys.stderr)
    for key in LISTS:
        cfg[key] = [cfg[key]] if isinstance(cfg[key], str) else cfg[key]
        if not isinstance(cfg[key], list) or not all(isinstance(x, str) for x in cfg[key]):
            raise SystemExit(f"Konfigurace {path}: „{key}“ musí být seznam textů.")
    for key in NUMBERS:
        if isinstance(cfg[key], bool) or not isinstance(cfg[key], (int, float)) or cfg[key] < 0:
            raise SystemExit(f"Konfigurace {path}: „{key}“ musí být nezáporné číslo.")
    for key in OPTIONAL_NUMBERS:
        if cfg[key] is not None and (isinstance(cfg[key], bool) or not isinstance(cfg[key], (int, float))
                                     or cfg[key] < 0):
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
        and isinstance(plan.get("weekdays"), list) and plan["weekdays"] \
        and all(within(d, 1, 7) for d in plan["weekdays"])
    every = isinstance(plan, dict) and isinstance(plan.get("every_minutes"), (int, float)) \
        and not isinstance(plan.get("every_minutes"), bool) and plan["every_minutes"] > 0
    if not (every or timed):
        raise SystemExit(f"Konfigurace {path}: „schedule“ je {{\"every_minutes\": 1}} nebo "
                         "{\"hour\": 7, \"minute\": 30, \"weekdays\": [1, 2, 3, 4, 5]}.")
    return cfg


def set_account(name: str, on: bool, known=()) -> list[str]:
    """Turns reading an account on or off: edits "accounts_off" in config.json and nothing else in it.
    A legacy "account_filter" is converted to a list of off accounts (from `known`, the names that
    are known) and emptied – otherwise an account the filter blocks could not be turned on. Returns the new
    list of off accounts."""
    from .sources import account_on
    cfg = load_config()  # checks the file is fine, and creates it when missing
    path = config_file()
    data = json.loads(path.read_text(encoding="utf-8"))
    off = list(cfg["accounts_off"])
    if cfg["account_filter"]:
        if not any(not account_on(cfg, n) for n in known):
            # without the account list, converting the filter would turn on everything the filter blocked so far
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
