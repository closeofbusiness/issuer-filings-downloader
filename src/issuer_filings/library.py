"""Your local collection.

    <folder>/<issuer>/<document type>/<date>-<start of the SHA-256>.pdf
    <folder>/index.sqlite     one row per address: what, from where, when, SHA-256
"""
from __future__ import annotations

import csv
import os
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from .model import Document
from .web import Web, WebError

COLUMNS = ("url", "sha256", "file", "size", "source", "doc_type", "issuer", "lei", "isins",
           "title", "document_date", "downloaded_utc")
SIZE_LIMIT = 500_000_000


def detect_format(start: bytes) -> str | None:
    """Look at the content itself; the declared media type is not reliable."""
    if start[:4] == b"PK\x03\x04":
        return "zip"
    if re.match(rb"(?:\xef\xbb\xbf)?\s*<(?:\?xml|!--|!doctype|(?:html|head|title|body|document|div|"
                rb"table|font|p)\b)", start, re.I):
        return "html"
    if b"%PDF-" in start:
        return "pdf"
    return None


def plain_cell(value) -> str:
    """A CSV cell that a spreadsheet does not run as a formula. Numbers stay as they are."""
    text = "" if value is None else str(value)
    if text[:1] in tuple("=+-@\t\r") and not re.fullmatch(r"[+-]?\d+(\.\d+)?", text):
        return "'" + text
    return text


def folder_name(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    words = re.findall(r"[a-z0-9]+", ascii_text.lower())
    return "-".join(words)[:60].rstrip("-") or "unnamed"


class Library:
    def __init__(self, folder: str | Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.index = sqlite3.connect(self.folder / "index.sqlite")
        self.index.execute(
            f"CREATE TABLE IF NOT EXISTS documents ({', '.join(COLUMNS)}, PRIMARY KEY (url))")

    def __enter__(self) -> Library:
        return self

    def __exit__(self, *_) -> None:
        self.index.close()

    def _file_where(self, column: str, value: str) -> Path | None:
        found = self.index.execute(f"SELECT file FROM documents WHERE {column} = ?", (value,))
        for (name,) in found.fetchall():
            if (self.folder / name).is_file():
                return self.folder / name
        return None

    def add(self, web: Web, doc: Document) -> tuple[Path, bool]:
        """Return (file, True) for a new download and (file, False) if it was here before."""
        present = self._file_where("url", doc.url)
        if present:
            return present, False
        incoming = self.folder / f"incoming-{os.getpid()}.tmp"      # two runs may share a folder
        try:
            digest, size, ending = self._receive(web, doc, incoming)
            target = self._file_where("sha256", digest)
            if target is None:
                target = (self.folder / folder_name(doc.issuer) / folder_name(doc.doc_type)
                          / f"{folder_name(doc.date or 'undated')}-{digest[:12]}.{ending}")
                target.parent.mkdir(parents=True, exist_ok=True)
                incoming.replace(target)
        finally:
            incoming.unlink(missing_ok=True)
        row = (doc.url, digest, target.relative_to(self.folder).as_posix(), size, doc.source,
               doc.doc_type, doc.issuer, doc.lei, " ".join(doc.isins), doc.title, doc.date,
               datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        with self.index:
            self.index.execute(
                f"REPLACE INTO documents VALUES ({', '.join('?' * len(COLUMNS))})", row)
        return target, True

    def _receive(self, web: Web, doc: Document, incoming: Path) -> tuple[str, int, str]:
        checksum, size, start = sha256(), 0, b""
        with web.open(doc.url) as answer, incoming.open("wb") as out:
            for block in answer.iter_content(65_536):
                start = start if len(start) >= 1024 else start + block
                size += len(block)
                if size > SIZE_LIMIT:
                    raise WebError(f"Bigger than {SIZE_LIMIT // 1_000_000} MB, not kept: {doc.url}")
                checksum.update(block)
                out.write(block)
        ending = detect_format(start[:1024])
        if ending is None:
            raise WebError(f"Neither PDF, ZIP nor HTML, not kept: {doc.url}")
        if ending == "html" and not doc.html_expected:
            raise WebError(f"The site sent a web page where a file was expected: {doc.url}")
        if doc.expected_sha256 and doc.expected_sha256.lower() != checksum.hexdigest():
            raise WebError(f"The checksum does not match the published one, not kept: {doc.url}")
        return checksum.hexdigest(), size, ending

    def write_csv(self, target: str | Path) -> int:
        rows = self.index.execute(
            "SELECT * FROM documents ORDER BY issuer, doc_type, document_date, url").fetchall()
        with open(target, "w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows([COLUMNS, *(map(plain_cell, row) for row in rows)])
        return len(rows)
