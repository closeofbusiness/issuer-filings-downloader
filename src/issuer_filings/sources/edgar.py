"""SEC EDGAR: annual reports on forms 10-K, 20-F and 40-F."""
from __future__ import annotations

from ..model import ANNUAL_REPORT, Document
from ..web import Web

LISTS = "https://data.sec.gov/submissions"
ARCHIVE = "https://www.sec.gov/Archives/edgar/data"
TICKERS = "https://www.sec.gov/files/company_tickers.json"
FORMS = ("10-K", "20-F", "40-F")


def cik_of(web: Web, ticker: str) -> int:
    wanted = ticker.strip().upper()
    for company in web.json(TICKERS).values():
        if wanted and (company.get("ticker") or "").upper() == wanted:
            return int(company["cik_str"])
    raise ValueError(f"the SEC lists no company with the ticker {ticker!r}")


def find(web: Web, cik: int, *, amendments: bool = False, since: str = "",
         limit: int = 20) -> list[Document]:
    """Newest first; `since` is compared with the filing date. Large issuers have their older filings
    in further lists; these are read as needed."""
    company = web.json(f"{LISTS}/CIK{int(cik):010d}.json")
    wanted = FORMS + tuple(form + "/A" for form in FORMS) if amendments else FORMS
    found: list[Document] = []

    def take(filings: dict) -> None:
        for form, number, filed, period, main_file in zip(
                filings["form"], filings["accessionNumber"], filings["filingDate"],
                filings["reportDate"], filings["primaryDocument"]):
            if form in wanted and main_file and filed >= since:
                found.append(Document(
                    url=f"{ARCHIVE}/{int(cik)}/{number.replace('-', '')}/{main_file}",
                    source="edgar", doc_type=ANNUAL_REPORT, issuer=company["name"], html_expected=True,
                    date=period or filed, title=f"Form {form}, filed {filed}"))

    take(company["filings"]["recent"])
    def newest(files: dict) -> str:
        return files.get("filingTo") or "9999"

    for older in sorted(company["filings"].get("files") or [], key=newest, reverse=True):
        if len(found) >= limit or newest(older) < since:
            break
        take(web.json(f"{LISTS}/{older['name']}"))
    return found[:limit]
