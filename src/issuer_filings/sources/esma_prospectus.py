"""ESMA prospectus register: prospectuses approved in the EU/EEA, with supplements and final terms."""
from __future__ import annotations

import re
from urllib.parse import urlencode

from ..model import (BASE_PROSPECTUS, FINAL_TERMS, PROSPECTUS, SUPPLEMENT, Document, check_isin,
                     check_lei)
from ..web import Web

SEARCH = "https://registers.esma.europa.eu/solr/esma_registers_priii_documents/select"
DOWNLOAD = "https://registers.esma.europa.eu/publication/downloadFile"
# SECN is the securities note of a prospectus that comes in several parts.
CODES = {
    BASE_PROSPECTUS: ("BPWO", "BPFT"),
    SUPPLEMENT: ("SUPP",),
    FINAL_TERMS: ("FTWS",),
    PROSPECTUS: ("STDA", "SECN"),
}
TYPE_OF_CODE = {code: doc_type for doc_type, codes in CODES.items() for code in codes}
PAGE = 100


def _values(field) -> list[str]:
    """The register sends one value, a list, or several values joined by commas."""
    items = field if isinstance(field, list) else [field] if field else []
    return [part.strip() for item in items for part in str(item).split(",") if part.strip()]


def _quoted(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _parties(text: str) -> list[tuple[str, str]]:
    """Split "Issuer One N.V. - <LEI>, Guarantor AG - <LEI>" into (name, LEI) pairs."""
    pairs = re.findall(r"(.+?) - +([A-Z0-9]{18}[0-9]{2})?(?:, *|$)", text)
    return [(name.strip(), lei) for name, lei in pairs] or [(text.strip(" -"), "")]


def _document(row: dict, wanted_lei: str) -> Document | None:
    file_id, _, checksum = str(row.get("document_rfss_id") or "").partition(",")
    doc_type = TYPE_OF_CODE.get(row.get("document_type"))
    if not (doc_type and file_id.strip() and checksum.strip()):
        return None
    parties = row.get("party_name") or ""
    parties = [parties] if isinstance(parties, str) else parties
    known = [party for text in parties for party in _parties(text)] or [("", "")]
    # A programme often has several issuers: name the one that was searched for, else the first.
    name, lei = next((party for party in known if wanted_lei and party[1] == wanted_lei), known[0])
    return Document(
        url=DOWNLOAD + "?" + urlencode({"fileId": file_id.strip(), "checksum": checksum.strip()}),
        source="esma-prospectus", doc_type=doc_type, issuer=name or "unnamed",
        title=f"{row.get('document_type_descr') or doc_type}; {', '.join(parties)}".strip("; "),
        date=str(row.get("approval_filing_date") or "")[:10], lei=lei,
        isins=tuple(_values(row.get("instrument_isins"))))


def find(web: Web, *, lei: str = "", name: str = "", isin: str = "",
         doc_types: tuple[str, ...] = (), since: str = "", limit: int = 20) -> list[Document]:
    """Newest first. Give exactly one of LEI, name or ISIN."""
    if sum(map(bool, (lei, name, isin))) != 1:
        raise ValueError("give exactly one of LEI, name or ISIN")
    if lei:
        lei = check_lei(lei)
        condition = "party_name:" + _quoted(lei)
    elif name:
        condition = "party_name:" + _quoted(name)
    else:
        condition = "instrument_isins:" + check_isin(isin)
    # A search without document types is so broad that the register often gives up on it.
    codes = [code for doc_type in (doc_types or tuple(CODES)) for code in CODES[doc_type]]
    condition += f" AND document_type:({' OR '.join(codes)})"
    if since:
        condition += f" AND approval_filing_date:[{since}T00:00:00Z TO *]"
    found: list[Document] = []
    start, total = 0, 1
    while start < total and len(found) < limit:
        answer = web.json(SEARCH, {"q": condition, "fq": "type_s:parent", "wt": "json",
                                   "sort": "approval_filing_date desc", "rows": PAGE,
                                   "start": start})["response"]
        total = answer["numFound"]
        if not answer["docs"]:
            break
        found += [doc for row in answer["docs"] if (doc := _document(row, lei))]
        start += PAGE
    return found[:limit]
