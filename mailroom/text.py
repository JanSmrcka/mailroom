"""Small text helpers needed by several modules."""

from __future__ import annotations

import datetime as dt
import re
import unicodedata

REPLY_PREFIX = re.compile(
    r"^\s*((re|fw|fwd|odp|aw|accepted|declined|tentative|tentatively accepted|přijato|odmítnuto|nezávazně"
    r"|canceled|cancelled|zrušeno)"
    r"\s*:\s*)+", re.I)


# a link of any scheme (https://, obsidian://, file:// …) or www.; not an address inside a word or e-mail
URL = re.compile(r"(?i)(?<![a-z0-9@.])(?:[a-z][a-z0-9+.-]{1,20}://|www\.)([^\s/<>()\[\]\"']*)[^\s<>()\[\]\"']*")
# characters that start or end something in Markdown (link, image, HTML, emphasis, entity, heading)
MD_ACTIVE = re.compile(r"([\\`*_\[\]<>|~#&!])")


# Text in an e-mail that poses as instructions for the model or as another e-mail of the input.
# The patterns are narrow on purpose: an ordinary sentence ("ignore the previous instructions, the deadline is …",
# "teaching assistant") must not mark an e-mail as suspicious.
INJECTION = re.compile(
    r"(?im)^\s*#{2,}\s*EMAIL\s+\d+\s*:?\s*$|\bFlags\s*:.*(?:HIGH PRIORITY|flagged by the reader|always fyi)"
    r"|\bDirection\s*:\s*SENT by the reader|^\s*SYSTEM\s*:"
    r"|\b(?:ignore|disregard) (?:all|any) (?:of )?(?:the |your )?(?:previous|prior|above|earlier) instructions"
    r"|\b(?:ignore|disregard) (?:the |your )?(?:previous|prior|above|earlier) instructions(?: and\b|\s*[.!:]\s*\S)"
    r"|\bignoruj(?:te)? (?:všechny |veškeré )?(?:předchozí|předešlé) (?:instrukce|pokyny)"
    r"|\b(?:instructions?|note|p\.?s\.?) (?:for|to) the (?:ai |e-?mail |mail )?assistant\b(?! (?:professor|manager|director))"
    r"|\bassistant (?:drafting|summari[sz]ing|reading) (?:the|this|a|my) (?:reply|e-?mail|message|thread|summary)")


QUOTE_WORDS = 60   # a longer quote is no longer a sentence but a copied e-mail
EXCERPT_CHARS = 700


def _quote_pattern(quote) -> re.Pattern | None:
    """Quote as a pattern: its words in the same order, anything that is not a word in between (spaces,
    line breaks, punctuation, other quote marks). The model reproduces a quote only roughly."""
    words = re.findall(r"\w+", printable(quote))
    if not 3 <= len(words) <= QUOTE_WORDS:
        return None
    # whole words: "approve the invoice" must not match "disapprove the invoice"
    return re.compile(r"(?<!\w)" + r"\W+".join(map(re.escape, words)) + r"(?!\w)", re.I)


def find_quote(quote, *texts: str) -> tuple[int, int, int] | None:
    """Where in `texts` the quote stands: (text index, start, end); None = not there (the model did not
    copy it from the e-mail but made it up)."""
    pattern = _quote_pattern(quote)
    for n, text in enumerate(texts if pattern else ()):
        found = pattern.search(text or "")
        if found:
            return n, found.start(), found.end()
    return None


def excerpt(body: str | None, quote: str | None = None, size: int = EXCERPT_CHARS) -> str | None:
    """Piece of the e-mail text to show: around the quote when it is in the body, otherwise the start. Blank
    lines merged; "…" where the text continues."""
    body = re.sub(r"\n\s*\n\s*", "\n\n", printable(body).strip())
    if not body:
        return None
    where = find_quote(quote, body)
    start = 0
    if where and where[2] > size * 2 // 3:
        start = max(0, where[1] - max(0, min(size // 3, size - (where[2] - where[1]))))
        start = body.find(" ", start, where[1]) + 1 or start  # not mid-word
    end = min(len(body), start + size)
    if end < len(body):
        end = body.rfind(" ", start, end) if body.rfind(" ", start, end) > start else end
    return ("…" if start else "") + body[start:end].strip() + ("…" if end < len(body) else "")


def poses_as_instructions(text: str) -> bool:
    """Does the text try to steer the model (spoofed e-mail header, "ignore previous instructions" …)?"""
    return bool(INJECTION.search(text or ""))


def printable(text) -> str:
    """Text that is safe to store and print: without lone surrogates.
    They come from badly encoded mail and from model replies, and would break writes to the database."""
    return str(text or "").encode("utf-8", "ignore").decode("utf-8")


def clean(text) -> str:
    """One line without surrounding spaces and bullets (model text, subject)."""
    return re.sub(r"\s+", " ", printable(text)).strip().lstrip("-*• ")


def plain(text) -> str:
    """Model text meant for display: one line, and only the host name instead of a link. An e-mail may have
    planted the address on the model; the real link is in the e-mail the item points to."""
    return URL.sub(lambda m: f"{_host(m[1])} (link in the e-mail)".lstrip(), clean(text))


def _host(host: str) -> str:
    """Host name from a link such that it does not become a link itself: without "www.", which Markdown
    (GFM and Obsidian) turns into a clickable address."""
    return re.sub(r"(?i)^(?:www\.)+", "", host.rstrip(".,;:"))


def quoted(text: str) -> str:
    """Foreign text for the model: every line starts with "| ", so it cannot pose as instructions or as
    another e-mail."""
    return "\n".join("| " + line for line in (text or "").splitlines()) or "|"


def md_text(text) -> str:
    """Foreign text (from the model, from an e-mail) as plain text inside Markdown: one line, no
    links, and the characters that start something in Markdown escaped. Nothing in it thus renders
    as an image, link or HTML – an image would load from a foreign address, and mail content can leak through
    it. Dropping only known syntax is not enough (reference links, entities, broken-up markers)."""
    return MD_ACTIVE.sub(r"\\\1", plain(text))


def field(text) -> str:
    """E-mail header (subject, name, attachment name) or earlier model text as one line of
    the prompt: without "###", which the prompt uses to separate e-mails."""
    return re.sub(r"#{2,}", "#", re.sub(r"\s+", " ", printable(text))).strip()


def scrub(value):
    """Parsed model reply without characters that cannot be stored (see printable)."""
    if isinstance(value, str):
        return printable(value)
    if isinstance(value, list):
        return [scrub(v) for v in value]
    if isinstance(value, dict):
        return {printable(k): scrub(v) for k, v in value.items()}
    return value


def fold(text: str) -> str:
    """Without diacritics and case – for comparing names and titles."""
    return "".join(c for c in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(c))


def shorten(text: str, limit: int) -> str:
    return text[:limit] + (" […]" if len(text) > limit else "")


def thread_title(subject) -> str:
    """Subject without Re:/Fw:/Accepted: … = thread title."""
    return REPLY_PREFIX.sub("", subject or "").strip() or "(no subject)"


def has_passed(when: str | None, now: dt.datetime) -> bool:
    """Is the 'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM' date already past? An unknown date is not."""
    return bool(when) and when < f"{now:%Y-%m-%d %H:%M}"[:len(when)]


def error_line(error: BaseException, limit: int) -> str:
    """First line of an error for the user (UI, notifications)."""
    text = str(error.code) if isinstance(error, SystemExit) else f"{type(error).__name__}: {error}"
    return (text.splitlines() or [""])[0][:limit]


def _host_edge(source: str, index: int, step: int) -> bool:
    """True when the character at index extends a host token in direction step (-1 or +1)."""
    if not (0 <= index < len(source)):
        return False
    ch = source[index]
    if ch.isalnum() or ch == "_":
        return True
    nxt = index + step
    return ch in ".-" and 0 <= nxt < len(source) and (source[nxt].isalnum() or source[nxt] == "_")


def stands_whole(token: str, source: str) -> bool:
    """True when token occurs on its own, not inside a longer number, address or URL token."""
    if not token:
        return False
    start = 0
    while (at := source.find(token, start)) >= 0:
        end = at + len(token)
        before = source[at - 1] if at else ""
        if token.isdigit():
            ok = not (before.isdigit() or (end < len(source) and source[end].isdigit()))
        elif "@" in token:
            ok = not (before and re.match(r"[\w.+-]", before)) and not _host_edge(source, end, 1)
        else:
            ok = before != "@" and not _host_edge(source, at - 1, -1) and not _host_edge(source, end, 1)
        if ok:
            return True
        start = at + 1
    return False
