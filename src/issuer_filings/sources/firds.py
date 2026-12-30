"""ESMA FIRDS: reference data of the bonds of an issuer. Data only, no documents."""
from __future__ import annotations

import hashlib
import re
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from ..model import check_lei
from ..web import Web, WebError

SEARCH = "https://registers.esma.europa.eu/solr/esma_registers_firds_files/select"
SIZE_LIMIT = 2_000_000_000
FIELDS = ("isin", "name", "cfi", "currency", "issued_amount", "maturity", "fixed_rate")


def newest_files(web: Web) -> list[dict]:
    """The parts of the latest weekly full file for debt instruments (CFI group D)."""
    answer = web.json(SEARCH, {"q": "file_type:FULINS AND file_name:FULINS_D_*", "wt": "json",
                               "sort": "publication_date desc", "rows": 50})
    rows = answer["response"]["docs"]
    parts = sorted((r for r in rows if r["publication_date"] == rows[0]["publication_date"]),
                   key=lambda r: r["file_name"])
    promised = re.search(r"_\d+of(\d+)\.zip$", parts[0]["file_name"]) if parts else None
    if not parts or promised and int(promised[1]) != len(parts):
        raise WebError(f"The register names only {len(parts)} parts of its latest file; try again later")
    return parts


def _plain(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _find(element, *path: str):
    for name in path:
        element = next((child for child in element if _plain(child.tag) == name), None)
        if element is None:
            return None
    return element


def _text(element, *path: str) -> str:
    found = _find(element, *path)
    return "" if found is None else (found.text or "").strip()


def _currency(element) -> str:
    """The currency of the issued amount; the notional currency can differ and is second best."""
    amount = _find(element, "DebtInstrmAttrbts", "TtlIssdNmnlAmt")
    own = "" if amount is None else amount.get("Ccy") or ""
    return own or _text(element, "FinInstrmGnlAttrbts", "NtnlCcy")


def read_bonds(archive: str | Path, lei: str) -> dict[str, dict]:
    """Bonds of one issuer by ISIN. An instrument appears once per trading venue; one row is kept."""
    bonds: dict[str, dict] = {}
    with zipfile.ZipFile(archive) as bundle:
        for member in (n for n in bundle.namelist() if n.lower().endswith(".xml")):
            with bundle.open(member) as stream:
                parents = []
                for event, element in ElementTree.iterparse(stream, events=("start", "end")):
                    if event == "start":
                        parents.append(element)
                        continue
                    parents.pop()
                    if _plain(element.tag) != "RefData":
                        continue
                    if _text(element, "Issr") == lei:
                        row = {
                            "isin": _text(element, "FinInstrmGnlAttrbts", "Id"),
                            "name": _text(element, "FinInstrmGnlAttrbts", "FullNm"),
                            "cfi": _text(element, "FinInstrmGnlAttrbts", "ClssfctnTp"),
                            "currency": _currency(element),
                            "issued_amount": _text(element, "DebtInstrmAttrbts", "TtlIssdNmnlAmt"),
                            "maturity": _text(element, "DebtInstrmAttrbts", "MtrtyDt"),
                            "fixed_rate": _text(element, "DebtInstrmAttrbts", "IntrstRate", "Fxd"),
                        }
                        bonds.setdefault(row["isin"], row)
                    if parents:
                        parents[-1].remove(element)      # the files are large: free what was read
    return bonds


def find(web: Web, lei: str, report=lambda text: None) -> list[dict]:
    """Downloads the full files (a few hundred MB unpacked) to a temporary folder and filters them."""
    lei = check_lei(lei)
    bonds: dict[str, dict] = {}
    with tempfile.TemporaryDirectory() as folder:
        for part in newest_files(web):
            report(f"reading {part['file_name']}")
            target = Path(folder) / "part.zip"
            checksum, size = hashlib.md5(usedforsecurity=False), 0      # the register publishes MD5
            with web.open(part["download_link"]) as answer, target.open("wb") as out:
                for block in answer.iter_content(1 << 20):
                    size += len(block)
                    if size > SIZE_LIMIT:
                        raise WebError(f"Bigger than expected, not read: {part['file_name']}")
                    checksum.update(block)
                    out.write(block)
            if part.get("checksum") and checksum.hexdigest() != part["checksum"].lower():
                raise WebError(f"The checksum does not match the published one: {part['file_name']}")
            try:
                more = read_bonds(target, lei)
            except (zipfile.BadZipFile, ElementTree.ParseError) as problem:
                raise WebError(f"The file cannot be read: {part['file_name']} ({problem})") from problem
            for isin, row in more.items():
                bonds.setdefault(isin, row)
    return sorted(bonds.values(), key=lambda row: (row["maturity"], row["isin"]))
