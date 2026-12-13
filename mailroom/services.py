"""Operations: controlling the agent and Ollama from the UI, and an overview of whether everything runs."""

from __future__ import annotations

import datetime as dt
import os
import sqlite3
import subprocess
from urllib.parse import urlparse

from . import agent, config, llm
from .backup import backups

BREW = ("/opt/homebrew/bin/brew", "/usr/local/bin/brew")


def control(cfg: dict, target: str, action: str) -> None:
    """`agent start|stop`, `ollama start|stop|unload` (unload = free the model from memory)."""
    if target == "agent" and action == "stop":
        agent.stop()
    elif target == "agent" and action == "start":
        agent.start()
    elif target == "ollama" and action in ("start", "stop"):
        brew = next((p for p in BREW if os.path.exists(p)), None)
        if not brew:
            raise SystemExit("Homebrew nenalezen – Ollamu spusťte ručně.")
        subprocess.run([brew, "services", action, "ollama"], check=True, capture_output=True)
    elif target == "ollama" and action == "unload":
        llm.unload(cfg)
    else:
        raise SystemExit("Použití: agent start|stop, ollama start|stop|unload")


def health(cfg: dict, db: sqlite3.Connection) -> dict:
    """Operational status for the UI: agent, Ollama, model, last run and error."""
    installed, loaded = llm.models(cfg, "/api/tags"), llm.models(cfg, "/api/ps")
    meta = dict(db.execute("SELECT key, value FROM meta"))
    model = cfg["model"]

    def has_model(names: list[str] | None) -> bool:
        return any(n == model or n == f"{model}:latest" for n in names or [])

    state = {
        "agent_installed": agent.installed(),
        "agent_running": agent.running(),
        "ollama_running": installed is not None,
        "model": model,
        "model_installed": has_model(installed),
        "model_loaded": has_model(loaded),
        "last_run": meta.get("last_run"),
        "last_error": meta.get("last_error"),
        "last_backup": max((f.stem[5:] for f in backups()), default=None),
        "paths": {"config": str(config.config_file()), "context": str(config.context_file()),
                  "log": str(agent.LOG_FILE), "backups": str(config.backup_dir())},
    }
    state["problems"] = [text for bad, text in (
        (not state["agent_running"], "Background agent is stopped"),
        (not llm.is_local(cfg["ollama_url"]), "The model is not on this Mac: mail text is sent to "
                                               + (urlparse(cfg["ollama_url"]).hostname or "another host")),
        (not state["ollama_running"], "Ollama is not running"),
        (state["ollama_running"] and not state["model_installed"], f"Model {model} is not installed"),
        (bool(state["last_error"]), f"Last run failed: {state['last_error']}"),
        (_stale(cfg, state["last_run"]), f"No successful mail check since {(state['last_run'] or '')[:16].replace('T', ' ')}"),
    ) if bad] + list(cfg.get("_problems", []))
    return state


def _stale(cfg: dict, last_run: str | None) -> bool:
    """Should the agent have run long ago per schedule? (Only for minute schedules; UI asks while the Mac is awake.)"""
    every = cfg["schedule"].get("every_minutes")
    if not every or not last_run:
        return False
    age = dt.datetime.now().astimezone() - dt.datetime.fromisoformat(last_run)
    return age > dt.timedelta(minutes=max(15, 3 * every))
