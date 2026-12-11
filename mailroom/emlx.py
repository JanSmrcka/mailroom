"""Jedna zpráva na disku (.emlx): hlavičky, text, pozvánka na schůzku a text příloh."""

from __future__ import annotations

import datetime as dt
import email
import email.policy
import html
import re
import subprocess
import tempfile
import unicodedata
import zipfile
import zoneinfo
from email.header import decode_header, make_header
from pathlib import Path

from .text import printable, shorten

# Kde v odpovědi začíná citovaná historie:
# „On <datum> … wrote:“ / „Dne <datum> … napsal(a):“ – řádek s číslicí, který tím končí
# (v běžné větě „… nám napsal, že …“ text pokračuje)
REPLY_MARKER = re.compile(
    r"(?m)^(?:On [^\n]*\d[^\n]{0,200}(?:\n[^\n]{0,80})?\bwrote:"
    r"|Dne [^\n]*\d[^\n]{0,200}(?:\n[^\n]{0,80})?\bnapsal(?:\(a\)|a)?(?: uživatel[^\n:]{0,80})?:)[ \t]*$")
# hlavička Outlooku: řádek From:/Od: a hned pod ním (do pěti řádků) datum odeslání i předmět
_SENT, _SUBJECT = r"(?:Sent|Odesláno|Date|Datum):", r"(?:Subject|Předmět):"
QUOTE_HEADER = re.compile(
    rf"(?m)^[ \t]*(?:From|Od):[^\n]*\n(?=(?:[^\n]*\n){{0,4}}?[ \t]*{_SENT})(?=(?:[^\n]*\n){{0,4}}?[ \t]*{_SUBJECT})")
ORIGINAL = re.compile(r"(?m)^[ \t]*-{2,}[ ]*(?:Original Message|Původní zpráva)[ ]*-{2,}")
FORWARD = re.compile(r"^\s*(?:fw|fwd|wg|tr)\s*:", re.I)  # u přeposlané zprávy je obsahem právě ta historie

MAX_PART_CHARS = 500_000    # text jedné části zprávy; delší se ořízne dřív, než na něj jdou vzory
MAX_HEADER_CHARS = 2_000
MAX_ICS_CHARS = 1_000_000
BLOCK_OPEN = re.compile(r"(?i)<(style|script|head)\b")
BLOCK_CLOSE = {tag: re.compile(rf"(?i)</{tag}\s*>") for tag in ("style", "script", "head")}

MAX_ATTACHMENTS = 3
MAX_ATTACHMENT_BYTES = 20_000_000
MAX_ATTACHMENT_NAME = 200
MAX_UNZIPPED_BYTES = 30_000_000  # rozbalená část .docx/.xlsx; víc je chyba nebo zip bomba


def parse_emlx(path: Path):
    """.emlx = řádek s délkou, RFC 822 zpráva, plist s metadaty."""
    data = path.read_bytes()
    nl = data.find(b"\n")
    try:
        raw = data[nl + 1: nl + 1 + int(data[:nl].strip())]
    except ValueError:
        raw = data
    return email.message_from_bytes(raw, policy=email.policy.default)


def header(msg, name: str) -> str:
    """Hlavička jako jeden řádek textu. Vadná hlavička nesmí shodit běh → ""."""
    try:
        raw = str(msg.get(name, ""))
    except Exception:
        return ""
    try:
        raw = str(make_header(decode_header(raw)))
    except Exception:
        pass
    return re.sub(r"\s+", " ", printable(raw)).strip()[:MAX_HEADER_CHARS]  # zakódovaný konec řádku by rozbil zadání


def safe(read, default):
    """Výsledek `read()`; zprávu, kterou knihovna email neumí rozebrat, bereme jako bez té části."""
    try:
        return read()
    except Exception:
        return default


def body_text(msg, limit: int) -> str:
    """Text zprávy (text/plain, jinak očištěné HTML) bez citované historie, zkrácený."""
    text = _part_text(msg, "plain")[:MAX_PART_CHARS]
    if not text.strip():  # prázdná textová část vedle HTML, nebo jen HTML
        text = _without_blocks(_part_text(msg, "html")[:MAX_PART_CHARS])
        text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", text)
        text = html.unescape(re.sub(r"<[^<>]*>", " ", text))
    text = re.sub(r"(?m)^[ \t]*>.*\n?", "", printable(text))  # citované řádky
    text = re.sub(r"[ \t\u00a0\u200b\u200c]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    if not FORWARD.match(header(msg, "Subject")):
        head = text[:limit + 2000]  # kde historie začíná až za limitem, je to jedno – a vzory tak mají strop
        cuts = [found.start() for found in (REPLY_MARKER.search(head), QUOTE_HEADER.search(head),
                                            ORIGINAL.search(head)) if found]
        if cuts and text[:min(cuts)].strip():  # odpověď bez vlastního textu necháváme celou
            text = text[:min(cuts)]
    return shorten(text.strip(), limit)


def _without_blocks(text: str) -> str:
    """HTML bez <style>, <script> a <head> i s obsahem. Bez zpětného hledání: zpráva plná
    neukončených značek by jinak zaměstnala procesor na minuty."""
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
    """Obsah textové části zprávy; chybějící nebo neznámou znakovou sadu čteme jako UTF-8,
    případně cp1250."""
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
    """Části zprávy uložené mimo .partial.emlx: …/Data/x/y/Attachments/<rowid>/<část>/<soubor>."""
    folder = path.parent.parent / "Attachments" / path.name.split(".")[0]
    return sorted(f for f in folder.glob("*/*") if f.is_file()) if folder.is_dir() else []


# ---- pozvánky ---------------------------------------------------------------

# Pásma, jak je do pozvánek píše Outlook/Exchange (názvy z Windows) → IANA
WINDOWS_ZONES = {
    "UTC": "UTC", "GMT Standard Time": "Europe/London", "Greenwich Standard Time": "Atlantic/Reykjavik",
    "W. Europe Standard Time": "Europe/Berlin", "Central Europe Standard Time": "Europe/Prague",
    "Central European Standard Time": "Europe/Warsaw", "Romance Standard Time": "Europe/Paris",
    "E. Europe Standard Time": "Europe/Chisinau", "FLE Standard Time": "Europe/Helsinki",
    "GTB Standard Time": "Europe/Bucharest", "Turkey Standard Time": "Europe/Istanbul",
    "Russian Standard Time": "Europe/Moscow", "Israel Standard Time": "Asia/Jerusalem",
    "Arabian Standard Time": "Asia/Dubai", "India Standard Time": "Asia/Kolkata",
    "China Standard Time": "Asia/Shanghai", "Singapore Standard Time": "Asia/Singapore",
    "Tokyo Standard Time": "Asia/Tokyo", "Korea Standard Time": "Asia/Seoul",
    "AUS Eastern Standard Time": "Australia/Sydney", "New Zealand Standard Time": "Pacific/Auckland",
    "Eastern Standard Time": "America/New_York", "Central Standard Time": "America/Chicago",
    "Mountain Standard Time": "America/Denver", "Pacific Standard Time": "America/Los_Angeles",
    "E. South America Standard Time": "America/Sao_Paulo",
}


def _zone(name: str | None):
    """Pásmo z TZID pozvánky; None, když ho neznáme (čas se pak bere jako místní)."""
    name = (name or "").strip().strip('"')
    try:
        return zoneinfo.ZoneInfo(WINDOWS_ZONES.get(name, name)) if name else None
    except Exception:
        return None


def ics_uid(ics: str) -> str | None:
    """UID události: pozvánka a její zrušení ho mají stejný (RFC 5546)."""
    ics = re.sub(r"\r?\n[ \t]", "", ics[:MAX_ICS_CHARS])
    begin = ics.find("BEGIN:VEVENT")
    uid = re.search(r"(?m)^UID[^:\r\n]*:([^\r\n]{1,500})", ics[begin:]) if begin >= 0 else None
    return uid[1].strip() if uid else None


def parse_ics(ics: str) -> dict | None:
    """Z pozvánky (iCalendar) vytáhne metodu, začátek v místním čase, počet účastníků a jestli
    jde o opakovanou schůzku. Pozvánka s nesmyslným datem se nebere."""
    ics = re.sub(r"\r?\n[ \t]", "", ics[:MAX_ICS_CHARS])  # rozbalit zalomené řádky
    begin = ics.find("BEGIN:VEVENT")
    end = ics.find("END:VEVENT", begin) if begin >= 0 else -1
    event = ics[begin:end] if end >= 0 else ""
    # parametry (;TZID="(UTC+01:00) Prague";VALUE=…) mohou v uvozovkách obsahovat dvojtečku
    start = re.search(
        r'(?m)^DTSTART((?:;(?:"[^"\r\n]*"|[^:;"\r\n])*)*):(\d{4})(\d\d)(\d\d)(?:T(\d\d)(\d\d)\d\d(Z)?)?',
        event)
    if not start:
        return None
    params, year, month, day, hour, minute, utc = start.groups()
    tzid = re.search(r'TZID=("[^"]*"|[^;]+)', params)
    tzid = tzid and tzid[1]
    try:
        if hour is None:
            when = f"{dt.date(int(year), int(month), int(day)):%Y-%m-%d}"
        else:
            t = dt.datetime(int(year), int(month), int(day), int(hour), int(minute))
            zone = dt.timezone.utc if utc else _zone(tzid)
            if zone:  # neznámé pásmo: čas bereme jako místní
                t = t.replace(tzinfo=zone).astimezone().replace(tzinfo=None)
            when = f"{t:%Y-%m-%d %H:%M}"
    except (ValueError, OverflowError):
        return None
    method = re.search(r"(?m)^METHOD:(\w+)", ics)
    return {"method": method[1].upper() if method else "REQUEST", "start": when, "uid": ics_uid(ics),
            "attendees": len(re.findall(r"(?m)^ATTENDEE", event)),
            "recurring": bool(re.search(r"(?m)^RRULE", event))}


def invite_of(msg, path: Path) -> dict | None:
    """Pozvánka na schůzku (text/calendar) ve zprávě, pokud tam je."""
    for part in safe(lambda: list(msg.walk()), []):
        if part.get_content_type() != "text/calendar":
            continue
        try:
            ics = part.get_content()
            ics = ics.decode("utf-8", "replace") if isinstance(ics, bytes) else ics
        except Exception:
            ics = ""
        if not ics.strip():  # u .partial.emlx leží obsah vedle jako soubor
            ics = next((f.read_text("utf-8", "replace") for f in external_files(path)
                        if f.suffix.lower() == ".ics"), "")
        info = parse_ics(ics) or {"method": "REQUEST", "start": None, "attendees": 0, "recurring": False,
                                  "uid": ics_uid(ics)}  # zrušení nemusí mít DTSTART, UID ale ano
        info["method"] = str(part.get_param("method") or info["method"]).upper()
        return info
    return None


# ---- přílohy ----------------------------------------------------------------

PDF_JXA = ('ObjC.import("PDFKit"); function run(argv) { const d = $.PDFDocument.alloc.initWithURL('
           '$.NSURL.fileURLWithPath(argv[0])); return d.isNil() ? "" : (ObjC.unwrap(d.string) || "") }')


def _pdf(path: Path) -> str:
    return subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", PDF_JXA, str(path)],
                          capture_output=True, text=True, timeout=30).stdout


def _unzip(path: Path, member: str) -> str:
    """Jedna část kancelářského dokumentu; "" když chybí nebo je po rozbalení podezřele velká."""
    with zipfile.ZipFile(path) as book:
        if member not in book.namelist() or book.getinfo(member).file_size > MAX_UNZIPPED_BYTES:
            return ""
        with book.open(member) as part:  # hlavička zipu může lhát, proto i limit při čtení
            return part.read(MAX_UNZIPPED_BYTES).decode("utf-8", "replace")


def _docx(path: Path) -> str:
    xml = _unzip(path, "word/document.xml")
    return html.unescape(re.sub(r"<[^<>]*>", "", re.sub(r"</w:p>|<w:br[^<>]*>|<w:tab/>", "\n", xml)))


def _xlsx(path: Path) -> str:
    xml = _unzip(path, "xl/sharedStrings.xml")
    return " | ".join(html.unescape(t) for t in re.findall(r"<t[^<>]*>([^<]*)</t>", xml))


def _textutil(path: Path) -> str:
    """Word/RTF/ODT přes textutil. Formát určuje přípona, ne obsah (HTML přejmenované na .doc by
    šlo přes WebKit), a nic se nenačítá ze sítě."""
    return subprocess.run(["/usr/bin/textutil", "-convert", "txt", "-stdout", "-noload", "-format",
                           path.suffix.lower().lstrip("."), str(path)],
                          capture_output=True, text=True, timeout=30).stdout


def _plain(path: Path) -> str:
    return path.read_text("utf-8", "replace")


# přípona → čím se čte: jen to, co má macOS v základu (PDFKit, textutil), a standardní knihovna
READERS = {".pdf": _pdf, ".docx": _docx, ".xlsx": _xlsx, ".doc": _textutil, ".rtf": _textutil,
           ".odt": _textutil, ".txt": _plain, ".md": _plain, ".csv": _plain}


def file_text(path: Path) -> str:
    """Text souboru; co přečíst nejde, vrací ""."""
    try:
        return READERS.get(path.suffix.lower(), _plain)(path)
    except Exception:  # poškozený, šifrovaný nebo podvržený soubor
        return ""


def attachment_texts(path: Path, limit: int) -> list[tuple[str, str]]:
    """(název, začátek textu) nejvýše tří čitelných příloh zprávy. Počítají se pokusy, ne úspěchy:
    zpráva s tisíci prázdných PDF jinak spustí tisíce čteček."""
    msg, external, out, tried = parse_emlx(path), external_files(path), [], 0
    with tempfile.TemporaryDirectory() as tmp:
        for part in safe(lambda: list(msg.walk()), []):
            name = re.sub(r"\s+", " ", safe(part.get_filename, None) or "")
            ext = Path(name).suffix.lower() if name else ""
            if ext not in READERS:
                continue
            if tried >= MAX_ATTACHMENTS:
                break
            tried += 1
            file = None
            raw = safe(lambda: part.get_payload(), None)
            if isinstance(raw, str) and len(raw) * 3 // 4 > MAX_ATTACHMENT_BYTES:
                continue  # velikost se pozná už ze zakódovaného textu: nic se nedekóduje ani nezapisuje
            data = safe(lambda: part.get_payload(decode=True), None)
            if data:
                if len(data) > MAX_ATTACHMENT_BYTES:
                    continue
                file = Path(tmp) / f"{tried}{ext}"
                file.write_bytes(data)
            else:  # příloha leží vedle zprávy; názvy se mohou lišit normalizací, proto i podle přípony
                file = next((f for f in external if unicodedata.normalize("NFC", f.name) == name),
                            next((f for f in external if f.suffix.lower() == ext), None))
                if file:
                    external.remove(file)
            if not file or file.stat().st_size > MAX_ATTACHMENT_BYTES:
                continue
            text = re.sub(r"\s+", " ", file_text(file)).strip()
            if text:
                out.append((shorten(name, MAX_ATTACHMENT_NAME), shorten(text, limit)))
    return out
