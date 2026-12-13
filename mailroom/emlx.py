"""One message on disk (.emlx): headers, text and meeting invitation. Reading the invitation itself is in
ics.py, attachment text in attachments.py."""

from __future__ import annotations

import email
import email.policy
import html
import re
from email.header import decode_header, make_header
from pathlib import Path

from .ics import ics_uid, parse_ics
from .text import printable, shorten

# Where the quoted history starts in a reply:
# "On <date> … wrote:" / "Dne <date> … napsal(a):" – a line with a digit that ends with it
# (in an ordinary sentence "… nám napsal, že …" the text goes on)
REPLY_MARKER = re.compile(
    r"(?m)^(?:On [^\n]*\d[^\n]{0,200}(?:\n[^\n]{0,80})?\bwrote:"
    r"|Dne [^\n]*\d[^\n]{0,200}(?:\n[^\n]{0,80})?\bnapsal(?:\(a\)|a)?(?: uživatel[^\n:]{0,80})?:)[ \t]*$")
# Outlook header: a From:/Od: line and right below it (within five lines) both the sent date and subject
_SENT, _SUBJECT = r"(?:Sent|Odesláno|Date|Datum):", r"(?:Subject|Předmět):"
QUOTE_HEADER = re.compile(
    rf"(?m)^[ \t]*(?:From|Od):[^\n]*\n(?=(?:[^\n]*\n){{0,4}}?[ \t]*{_SENT})(?=(?:[^\n]*\n){{0,4}}?[ \t]*{_SUBJECT})")
ORIGINAL = re.compile(r"(?m)^[ \t]*-{2,}[ ]*(?:Original Message|Původní zpráva)[ ]*-{2,}")
FORWARD = re.compile(r"^\s*(?:fw|fwd|wg|tr)\s*:", re.I)  # in a forwarded message that history is the content

MAX_PART_CHARS = 500_000    # text of one message part; longer is cut before the patterns run on it
MAX_HEADER_CHARS = 2_000
BLOCK_OPEN = re.compile(r"(?i)<(style|script|head)\b")
BLOCK_CLOSE = {tag: re.compile(rf"(?i)</{tag}\s*>") for tag in ("style", "script", "head")}


def parse_emlx(path: Path):
    """.emlx = length line, RFC 822 message, metadata plist."""
    data = path.read_bytes()
    nl = data.find(b"\n")
    try:
        raw = data[nl + 1: nl + 1 + int(data[:nl].strip())]
    except ValueError:
        raw = data
    return email.message_from_bytes(raw, policy=email.policy.default)


def header(msg, name: str) -> str:
    """Header as a single line of text. A broken header must not crash the run → ""."""
    try:
        raw = str(msg.get(name, ""))
    except Exception:
        return ""
    try:
        raw = str(make_header(decode_header(raw)))
    except Exception:
        pass
    return re.sub(r"\s+", " ", printable(raw)).strip()[:MAX_HEADER_CHARS]  # an encoded newline would break the prompt


def safe(read, default):
    """Result of `read()`; a message the email library cannot parse is taken as lacking that part."""
    try:
        return read()
    except Exception:
        return default


def body_text(msg, limit: int) -> str:
    """Message text (text/plain, else cleaned HTML) without quoted history, shortened."""
    text = _part_text(msg, "plain")[:MAX_PART_CHARS]
    if not text.strip():  # empty text part next to HTML, or HTML only
        text = _without_blocks(_part_text(msg, "html")[:MAX_PART_CHARS])
        text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", text)
        text = html.unescape(re.sub(r"<[^<>]*>", " ", text))
    text = re.sub(r"(?m)^[ \t]*>.*\n?", "", printable(text))  # quoted lines
    text = re.sub(r"[ \t\u00a0\u200b\u200c]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    if not FORWARD.match(header(msg, "Subject")):
        head = text[:limit + 2000]  # history starting past the limit does not matter – so the patterns get a cap
        cuts = [found.start() for found in (REPLY_MARKER.search(head), QUOTE_HEADER.search(head),
                                            ORIGINAL.search(head)) if found]
        if cuts and text[:min(cuts)].strip():  # a reply without text of its own is kept whole
            text = text[:min(cuts)]
    return shorten(text.strip(), limit)


def _without_blocks(text: str) -> str:
    """HTML without <style>, <script> and <head>, content included. No backtracking: a message full
    of unclosed tags would otherwise keep the CPU busy for minutes."""
    out, pos, unclosed = [], 0, set()
    for opening in BLOCK_OPEN.finditer(text):
        tag = opening[1].lower()
        if opening.start() < pos or tag in unclosed:
            continue
        closing = BLOCK_CLOSE[tag].search(text, opening.end())
        if not closing:
            unclosed.add(tag)
            continue
        out.append(text[pos:opening.start()])
        pos = closing.end()
    return " ".join(out + [text[pos:]])


def _part_text(msg, subtype: str) -> str:
    """Content of a message text part; a missing or unknown charset is read as UTF-8,
    or else as cp1250."""
    part = safe(lambda: msg.get_body(preferencelist=(subtype,)), None)
    if part is None:
        return ""
    text = safe(lambda: str(part.get_content()), None)
    if text is None or "\ufffd" in text:
        raw = safe(lambda: part.get_payload(decode=True), None) or b""
        text = raw.decode("utf-8", "replace")
        text = raw.decode("cp1250", "replace") if "\ufffd" in text else text
    return text


def external_files(path: Path) -> list[Path]:
    """Message parts stored outside .partial.emlx: …/Data/x/y/Attachments/<rowid>/<part>/<file>."""
    folder = path.parent.parent / "Attachments" / path.name.split(".")[0]
    return sorted(f for f in folder.glob("*/*") if f.is_file()) if folder.is_dir() else []


# ---- invitations ------------------------------------------------------------

def invite_of(msg, path: Path) -> dict | None:
    """Meeting invitation (text/calendar) in the message, if there is one."""
    for part in safe(lambda: list(msg.walk()), []):
        if part.get_content_type() != "text/calendar":
            continue
        try:
            ics = part.get_content()
            ics = ics.decode("utf-8", "replace") if isinstance(ics, bytes) else ics
        except Exception:
            ics = ""
        if not ics.strip():  # for .partial.emlx the content lies next to it as a file
            ics = next((f.read_text("utf-8", "replace") for f in external_files(path)
                        if f.suffix.lower() == ".ics"), "")
        info = parse_ics(ics) or {"method": "REQUEST", "start": None, "attendees": 0, "recurring": False,
                                  "uid": ics_uid(ics)}  # a cancellation need not have DTSTART, but it has a UID
        info["method"] = str(part.get_param("method") or info["method"]).upper()
        return info
    return None
