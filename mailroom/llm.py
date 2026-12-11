"""Rozhovor s lokálním modelem přes Ollamu.

Jediné místo, odkud jde text pošty po síti. Spojení jde vždy přímo na `ollama_url`: systémová
ani v prostředí nastavená HTTP proxy se nepoužívá (jinak by text e-mailů prošel přes ni)
a přesměrování jinam se nenásleduje.
"""

from __future__ import annotations

import ipaddress
import json
import urllib.error
import urllib.request
from urllib.parse import urlparse

from .text import printable, scrub

# Modely (MLX varianty), které vynucený JSON neumějí – schéma jim jde do promptu
_schema_in_prompt: set[str] = set()


class Unavailable(SystemExit):
    """Model teď není k dispozici (Ollama neběží, model chybí). Není to chyba pošty."""


class Failed(SystemExit):
    """Model běží, ale s touhle dávkou si neporadil (useknutá nebo nesmyslná odpověď). Počítá se
    jako selhání dávky – jinak by jeden e-mail, na kterém se model zacyklí, zastavil vše. Timeout
    a chyba serveru jsou naopak Unavailable: bývá to Ollama (nedostatek paměti, spadlý runner),
    ne pošta, a dávka nesmí skončit neroztříděná jen proto, že model chvíli neběží."""


# Strop délky odpovědi v tokenech: zacyklený model skončí useknutou odpovědí (= chyba dávky), ne timeoutem
MIN_REPLY_TOKENS = 4096
MAX_REPLY_BYTES = 10_000_000


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def chat(cfg: dict, system: str, user: str, schema: dict | None = None) -> str:
    """Jedna odpověď modelu; se `schema` vynutí JSON (nebo o něj požádá v promptu)."""
    payload = {
        "model": cfg["model"],
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "stream": False,
        "think": False,  # uvažující modely jinak "přemýšlí" minuty nad každou dávkou
        "options": {"temperature": 0.1, "num_ctx": cfg["num_ctx"], "num_predict": reply_tokens(cfg)},
    }
    if schema and cfg["model"] in _schema_in_prompt:
        payload["messages"][0]["content"] += (
            "\n\nAnswer with a single JSON object and nothing else. JSON schema:\n" + json.dumps(schema))
    elif schema:
        payload["format"] = schema
    req = urllib.request.Request(
        f"{cfg['ollama_url']}/api/chat", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with _direct.open(req, timeout=1800) as r:
            reply = json.loads(r.read(MAX_REPLY_BYTES))
    except urllib.error.HTTPError as e:
        if e.code == 501 and schema and cfg["model"] not in _schema_in_prompt:
            _schema_in_prompt.add(cfg["model"])
            return chat(cfg, system, user, schema)
        detail = e.read(2000).decode(errors="replace")[:300]
        raise Unavailable(f"Ollama vrátila chybu {e.code}: {detail}\n"
                          f"Je model stažený? → ollama pull {cfg['model']}")
    except (urllib.error.URLError, OSError) as e:
        raise Unavailable(f"Ollama na {cfg['ollama_url']} neodpovídá ({e}). "
                          "Spusťte ji: brew services start ollama")
    except ValueError as e:
        raise Failed(f"Ollama vrátila odpověď, která není JSON ({e}).")
    if not isinstance(reply, dict) or not isinstance((reply.get("message") or {}).get("content"), str):
        raise Failed("Ollama vrátila odpověď v nečekaném tvaru.")
    if reply.get("done_reason") == "length":
        raise Failed(f"Odpověď modelu přesáhla {reply_tokens(cfg)} tokenů a byla useknutá.")
    if reply.get("prompt_eval_count", 0) >= cfg["num_ctx"] - 64:
        print("Pozor: dávka zaplnila celý kontext modelu, část e-mailů mohla být oříznuta "
              "(zvyšte num_ctx nebo snižte max_body_chars).")
    return printable(reply["message"]["content"])


def reply_tokens(cfg: dict) -> int:
    """Strop délky odpovědi: roste s kontextem, protože s ním rostou i dávky."""
    return max(MIN_REPLY_TOKENS, cfg["num_ctx"] // 4)


def parse(reply: str):
    """JSON objekt z odpovědi modelu (i když je kolem něj text); None, když tam žádný není.
    Řetězce jsou zbavené znaků, které nejdou uložit – model je umí opsat z e-mailu."""
    try:
        data = json.loads(reply[reply.find("{"): reply.rfind("}") + 1])
    except (ValueError, RecursionError):
        return None
    return scrub(data) if isinstance(data, dict) else None


def models(cfg: dict, path: str) -> list[str] | None:
    """Názvy modelů z /api/tags (stažené) nebo /api/ps (v paměti); None = Ollama neběží."""
    try:
        with _direct.open(f"{cfg['ollama_url']}{path}", timeout=1.5) as r:
            return [m["name"] for m in json.load(r)["models"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def unload(cfg: dict) -> None:
    """Uvolní model z paměti (Ollama běží dál)."""
    req = urllib.request.Request(f"{cfg['ollama_url']}/api/generate",
                                 data=json.dumps({"model": cfg["model"], "keep_alive": 0}).encode())
    _direct.open(req, timeout=20).read()


def is_local(url: str) -> bool:
    """Míří adresa modelu na tento počítač?"""
    host = (urlparse(url).hostname or "").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback   # "127.evil.example" je jméno, ne adresa
    except ValueError:
        return False
