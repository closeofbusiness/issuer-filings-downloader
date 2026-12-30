"""filings.xbrl.org: annual reports in the European electronic format (ESEF)."""
from __future__ import annotations

from urllib.parse import urljoin

from ..model import ANNUAL_REPORT, Document, check_lei
from ..web import Web, WebError

SITE = "https://filings.xbrl.org"
MAX_PAGES = 50          # of 200 filings each


def find(web: Web, lei: str, *, issuer: str = "", as_package: bool = False,
         since: str = "", limit: int = 20) -> list[Document]:
    """Newest first. A report filed in two countries is listed twice."""
    lei = check_lei(lei)
    filings: list[dict] = []
    page, more = 1, True
    while more:
        if page > MAX_PAGES:
            raise WebError(f"The list of filings does not end after {MAX_PAGES} pages")
        try:
            answer = web.json(f"{SITE}/api/entities/{lei}/filings", {"page[size]": 200, "page[number]": page})
        except WebError as problem:
            if problem.status == 404 and page == 1:      # the site does not know this issuer
                return []
            raise
        filings += answer.get("data") or []
        more = bool(answer.get("data") and (answer.get("links") or {}).get("next"))
        page += 1
    found = []
    for item in filings:
        filing = item["attributes"]
        address = filing.get("package_url" if as_package else "report_url")
        ended = filing.get("period_end") or ""
        if not address or ended < since:
            continue
        found.append(Document(
            url=urljoin(SITE, address), source="esef", doc_type=ANNUAL_REPORT, html_expected=not as_package,
            issuer=issuer or lei, date=ended, lei=lei,
            title=f"Annual report for the period to {ended}, filed in {filing.get('country') or '?'}",
            # The published checksum is that of the ZIP package, not of the single report.
            expected_sha256=(filing.get("sha256") or "") if as_package else ""))
    return sorted(found, key=lambda doc: doc.date, reverse=True)[:limit]
