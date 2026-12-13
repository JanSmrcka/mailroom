"""Text of a message's attachments for the model: PDF (PDFKit via JXA), Word/Excel (the XML inside),
RTF/ODT/DOC (textutil) and plain text. Only what macOS ships with and the standard library."""

from __future__ import annotations

import html
import re
import subprocess
import tempfile
import unicodedata
import zipfile
from pathlib import Path

from .emlx import external_files, parse_emlx, safe
from .text import shorten

MAX_ATTACHMENTS = 3
MAX_ATTACHMENT_BYTES = 20_000_000
MAX_ATTACHMENT_NAME = 200
MAX_UNZIPPED_BYTES = 30_000_000  # unzipped part of .docx/.xlsx; more is an error or a zip bomb

PDF_JXA = ('ObjC.import("PDFKit"); function run(argv) { const d = $.PDFDocument.alloc.initWithURL('
           '$.NSURL.fileURLWithPath(argv[0])); return d.isNil() ? "" : (ObjC.unwrap(d.string) || "") }')


def _pdf(path: Path) -> str:
    return subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", PDF_JXA, str(path)],
                          capture_output=True, text=True, timeout=30).stdout


def _unzip(path: Path, member: str) -> str:
    """One part of an office document; "" if it is missing or suspiciously large once unzipped."""
    with zipfile.ZipFile(path) as book:
        if member not in book.namelist() or book.getinfo(member).file_size > MAX_UNZIPPED_BYTES:
            return ""
        with book.open(member) as part:  # the zip header may lie, hence a limit on reading too
            return part.read(MAX_UNZIPPED_BYTES).decode("utf-8", "replace")


def _docx(path: Path) -> str:
    xml = _unzip(path, "word/document.xml")
    return html.unescape(re.sub(r"<[^<>]*>", "", re.sub(r"</w:p>|<w:br[^<>]*>|<w:tab/>", "\n", xml)))


def _xlsx(path: Path) -> str:
    xml = _unzip(path, "xl/sharedStrings.xml")
    return " | ".join(html.unescape(t) for t in re.findall(r"<t[^<>]*>([^<]*)</t>", xml))


def _textutil(path: Path) -> str:
    """Word/RTF/ODT via textutil. The extension decides the format, not the content (HTML renamed to .doc
    would go through WebKit), and nothing is loaded from the network."""
    return subprocess.run(["/usr/bin/textutil", "-convert", "txt", "-stdout", "-noload", "-format",
                           path.suffix.lower().lstrip("."), str(path)],
                          capture_output=True, text=True, timeout=30).stdout


def _plain(path: Path) -> str:
    return path.read_text("utf-8", "replace")


# extension → reader: only what macOS ships with (PDFKit, textutil) and the standard library
READERS = {".pdf": _pdf, ".docx": _docx, ".xlsx": _xlsx, ".doc": _textutil, ".rtf": _textutil,
           ".odt": _textutil, ".txt": _plain, ".md": _plain, ".csv": _plain}


def file_text(path: Path) -> str:
    """Text of a file; returns "" for what cannot be read."""
    try:
        return READERS.get(path.suffix.lower(), _plain)(path)
    except Exception:  # corrupt, encrypted or forged file
        return ""


def attachment_texts(path: Path, limit: int) -> list[tuple[str, str]]:
    """(name, start of text) of at most three readable attachments of a message. Attempts count, not
    successes: a message with thousands of empty PDFs would otherwise launch thousands of readers."""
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
                continue  # the size shows already in the encoded text: nothing is decoded or written
            data = safe(lambda: part.get_payload(decode=True), None)
            if data:
                if len(data) > MAX_ATTACHMENT_BYTES:
                    continue
                file = Path(tmp) / f"{tried}{ext}"
                file.write_bytes(data)
            else:  # attachment lies next to the message; names may differ in normalization, hence by extension too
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
