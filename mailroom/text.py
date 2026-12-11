"""Drobná práce s textem, kterou potřebuje víc modulů."""

from __future__ import annotations

import datetime as dt
import re
import unicodedata

REPLY_PREFIX = re.compile(
    r"^\s*((re|fw|fwd|odp|aw|accepted|declined|tentative|tentatively accepted|přijato|odmítnuto|nezávazně"
    r"|canceled|cancelled|zrušeno)"
    r"\s*:\s*)+", re.I)


# odkaz jakéhokoli schématu (https://, obsidian://, file:// …) nebo www.; ne adresa uvnitř slova či e-mailu
URL = re.compile(r"(?i)(?<![a-z0-9@.])(?:[a-z][a-z0-9+.-]{1,20}://|www\.)([^\s/<>()\[\]\"']*)[^\s<>()\[\]\"']*")
# znaky, kterými Markdown něco začíná nebo končí (odkaz, obrázek, HTML, zvýraznění, entita, nadpis)
MD_ACTIVE = re.compile(r"([\\`*_\[\]<>|~#&!])")


# Text, který se v e-mailu tváří jako zadání pro model nebo jako další e-mail ze vstupu.
# Vzory jsou úzké schválně: běžná věta („ignore the previous instructions, the deadline is …“,
# „teaching assistant“) nesmí e-mail označit jako podezřelý.
INJECTION = re.compile(
    r"(?im)^\s*#{2,}\s*EMAIL\s+\d+\s*:?\s*$|\bFlags\s*:.*(?:HIGH PRIORITY|flagged by the reader|always fyi)"
    r"|\bDirection\s*:\s*SENT by the reader|^\s*SYSTEM\s*:"
    r"|\b(?:ignore|disregard) (?:all|any) (?:of )?(?:the |your )?(?:previous|prior|above|earlier) instructions"
    r"|\b(?:ignore|disregard) (?:the |your )?(?:previous|prior|above|earlier) instructions(?: and\b|\s*[.!:]\s*\S)"
    r"|\bignoruj(?:te)? (?:všechny |veškeré )?(?:předchozí|předešlé) (?:instrukce|pokyny)"
    r"|\b(?:instructions?|note|p\.?s\.?) (?:for|to) the (?:ai |e-?mail |mail )?assistant\b(?! (?:professor|manager|director))"
    r"|\bassistant (?:drafting|summari[sz]ing|reading) (?:the|this|a|my) (?:reply|e-?mail|message|thread|summary)")


def poses_as_instructions(text: str) -> bool:
    """Snaží se text řídit model (podvržená hlavička e-mailu, „ignore previous instructions“ …)?"""
    return bool(INJECTION.search(text or ""))


def printable(text) -> str:
    """Text, který jde bezpečně uložit a vypsat: bez osamělých náhradních znaků (surrogates).
    Ty vznikají z vadně kódované pošty i z odpovědi modelu a shodily by zápis do databáze."""
    return str(text or "").encode("utf-8", "ignore").decode("utf-8")


def clean(text) -> str:
    """Jeden řádek bez okrajových mezer a odrážek (text od modelu, předmět)."""
    return re.sub(r"\s+", " ", printable(text)).strip().lstrip("-*• ")


def plain(text) -> str:
    """Text od modelu určený k zobrazení: jeden řádek a místo odkazu jen název serveru. Adresu
    mohl modelu podstrčit e-mail; skutečný odkaz je v e-mailu, na který položka vede."""
    return URL.sub(lambda m: f"{_host(m[1])} (link in the e-mail)".lstrip(), clean(text))


def _host(host: str) -> str:
    """Název serveru z odkazu tak, aby se sám nestal odkazem: bez „www.“, který Markdown
    (GFM i Obsidian) promění v klikací adresu."""
    host = host.rstrip(".,;:")
    return host[4:] if host.lower().startswith("www.") else host


def quoted(text: str) -> str:
    """Cizí text pro model: každý řádek začíná „| “, takže se nemůže tvářit jako zadání ani jako
    další e-mail."""
    return "\n".join("| " + line for line in (text or "").splitlines()) or "|"


def md_text(text) -> str:
    """Cizí text (od modelu, z e-mailu) jako obyčejný text uvnitř Markdownu: jeden řádek, bez
    odkazů a se zneškodněnými znaky, kterými Markdown něco začíná. Nic z něj se tak nevykreslí
    jako obrázek, odkaz nebo HTML – obrázek by se načetl z cizí adresy a tou může odejít obsah
    pošty. Vypouštět jen známé zápisy nestačí (referenční odkazy, entity, zalomené značky)."""
    return MD_ACTIVE.sub(r"\\\1", plain(text))


def field(text) -> str:
    """Hlavička e-mailu (předmět, jméno, název přílohy) nebo dřívější text modelu jako jeden řádek
    zadání: bez „###“, kterým zadání odděluje e-maily."""
    return re.sub(r"#{2,}", "#", re.sub(r"\s+", " ", printable(text))).strip()


def scrub(value):
    """Rozebraná odpověď modelu bez znaků, které nejdou uložit (viz printable)."""
    if isinstance(value, str):
        return printable(value)
    if isinstance(value, list):
        return [scrub(v) for v in value]
    if isinstance(value, dict):
        return {printable(k): scrub(v) for k, v in value.items()}
    return value


def fold(text: str) -> str:
    """Bez diakritiky a velikosti písmen – pro porovnávání jmen a názvů."""
    return "".join(c for c in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(c))


def shorten(text: str, limit: int) -> str:
    return text[:limit] + (" […]" if len(text) > limit else "")


def thread_title(subject) -> str:
    """Předmět bez Re:/Fw:/Accepted: … = název vlákna."""
    return REPLY_PREFIX.sub("", subject or "").strip() or "(no subject)"


def has_passed(when: str | None, now: dt.datetime) -> bool:
    """Je termín 'YYYY-MM-DD' nebo 'YYYY-MM-DD HH:MM' už za námi? Neznámý termín není."""
    return bool(when) and when < f"{now:%Y-%m-%d %H:%M}"[:len(when)]


def error_line(error: BaseException, limit: int) -> str:
    """První řádek chyby pro uživatele (UI, notifikace)."""
    text = str(error.code) if isinstance(error, SystemExit) else f"{type(error).__name__}: {error}"
    return (text.splitlines() or [""])[0][:limit]
