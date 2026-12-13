"""Talking to the local model via Ollama.

The only place mail text leaves over the network. The connection always goes straight to `ollama_url`:
neither the system nor an environment HTTP proxy is used (otherwise e-mail text would pass through it),
and redirects elsewhere are not followed.
"""

from __future__ import annotations

import ipaddress
import json
import urllib.error
import urllib.request
from urllib.parse import urlparse

from .text import printable, scrub

# Models (MLX variants) that can't do forced JSON – the schema goes into their prompt
_schema_in_prompt: set[str] = set()


class Unavailable(SystemExit):
    """Model is unavailable right now (Ollama not running, model missing). Not a mail error."""


class Failed(SystemExit):
    """Model runs but couldn't handle this batch (truncated or nonsensical reply). Counts as a
    batch failure – otherwise one e-mail the model loops on would stop everything. Timeout and
    server error are Unavailable instead: that is usually Ollama (out of memory, crashed runner),
    not the mail, and a batch must not end up unsorted just because the model is briefly down."""


# Reply length cap in tokens: a looping model ends with a truncated reply (= batch failure), not a timeout
MIN_REPLY_TOKENS = 4096
MAX_REPLY_BYTES = 10_000_000


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def chat(cfg: dict, system: str, user: str, schema: dict | None = None) -> str:
    """One model reply; with `schema` forces JSON (or asks for it in the prompt)."""
    payload = {
        "model": cfg["model"],
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "stream": False,
        "think": False,  # reasoning models would otherwise "think" for minutes over each batch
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


def chat_json(cfg: dict, system: str, user: str, schema: dict, error: str) -> dict:
    """The model's reply as a JSON object (see parse). A reply that is not one is asked for once more;
    when that fails too, Failed(error)."""
    for _ in range(2):
        data = parse(chat(cfg, system, user, schema))
        if data is not None:
            return data
    raise Failed(error)


def reply_tokens(cfg: dict) -> int:
    """Reply length cap: grows with context, because batches grow with it too."""
    return max(MIN_REPLY_TOKENS, cfg["num_ctx"] // 4)


def parse(reply: str):
    """JSON object from the model reply (even with text around it); None when there is none.
    Strings are stripped of characters that can't be stored – the model may copy them from an e-mail."""
    try:
        data = json.loads(reply[reply.find("{"): reply.rfind("}") + 1])
    except (ValueError, RecursionError):
        return None
    return scrub(data) if isinstance(data, dict) else None


def models(cfg: dict, path: str) -> list[str] | None:
    """Model names from /api/tags (downloaded) or /api/ps (in memory); None = Ollama not running."""
    try:
        with _direct.open(f"{cfg['ollama_url']}{path}", timeout=1.5) as r:
            return [m["name"] for m in json.load(r)["models"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def unload(cfg: dict) -> None:
    """Unloads the model from memory (Ollama keeps running)."""
    req = urllib.request.Request(f"{cfg['ollama_url']}/api/generate",
                                 data=json.dumps({"model": cfg["model"], "keep_alive": 0}).encode())
    _direct.open(req, timeout=20).read()


def is_local(url: str) -> bool:
    """Does the model URL point to this computer?"""
    host = (urlparse(url).hostname or "").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback   # "127.evil.example" is a name, not an address
    except ValueError:
        return False
