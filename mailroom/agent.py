"""Agent na pozadí (launchd): instalace, spuštění, zastavení.

Agent je jediný, kdo má Plný přístup k disku, a tedy jediný, kdo smí číst Mail.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

from . import config

LABEL = "dev.mailroom.agent"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
LOG_FILE = Path.home() / "Library" / "Logs" / "mailroom.log"
LAUNCHCTL = "/bin/launchctl"  # plná cesta: PATH agenta nesmí rozhodovat, co se spustí


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _service() -> str:
    return f"{_domain()}/{LABEL}"


def installed() -> bool:
    return PLIST.exists()


def running() -> bool:
    return subprocess.run([LAUNCHCTL, "print", _service()], capture_output=True).returncode == 0


def install(cfg: dict) -> None:
    """Naplánuje běhy podle `schedule` v konfiguraci."""
    s = cfg["schedule"]
    plist = {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, str(config.ENTRY_POINT)],
        "StandardOutPath": str(LOG_FILE),
        "StandardErrorPath": str(LOG_FILE),
        "Umask": 0o077,  # log i vše, co agent založí, jen pro vlastníka
    }
    if s.get("every_minutes"):
        plist["StartInterval"] = int(s["every_minutes"] * 60)
        plist["RunAtLoad"] = True
        when = f"každých {s['every_minutes']} min"
    else:
        plist["StartCalendarInterval"] = [
            {"Weekday": d % 7, "Hour": s["hour"], "Minute": s["minute"]} for d in s["weekdays"]
        ]
        when = f"{s['hour']:02d}:{s['minute']:02d}, dny {s['weekdays']}"
    uninstall(quiet=True)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_bytes(plistlib.dumps(plist))
    subprocess.run([LAUNCHCTL, "bootstrap", _domain(), str(PLIST)], check=True)
    print(f"Naplánováno: {when}. Log: {LOG_FILE}\n"
          f"Plný přístup k disku musí mít: {os.path.realpath(sys.executable)}\n"
          f"Zkouška hned: launchctl kickstart {_service()}")


def uninstall(quiet: bool = False) -> None:
    stop()
    PLIST.unlink(missing_ok=True)
    if not quiet:
        print("Plánování zrušeno.")


def start() -> None:
    """Obnoví plánování (plist zůstává z instalace)."""
    if not installed():  # instalace musí proběhnout Pythonem, který má přístup k disku
        raise SystemExit("Agent není nainstalovaný – spusťte v terminálu: mailroom.py --install")
    if not running():
        subprocess.run([LAUNCHCTL, "bootstrap", _domain(), str(PLIST)], check=True)


def stop() -> None:
    """Pozastaví plánování; plist zůstává."""
    subprocess.run([LAUNCHCTL, "bootout", _service()], check=False, capture_output=True)


def kickstart() -> None:
    """Spustí běh agenta hned (má přístup k Mailu, který UI nemá)."""
    subprocess.run([LAUNCHCTL, "kickstart", _service()], capture_output=True)
