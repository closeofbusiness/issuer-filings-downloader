"""What a found document looks like, and how a link is recognised as one."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from urllib.parse import unquote, urlparse

ANNUAL_REPORT = "annual_report"
BASE_PROSPECTUS = "base_prospectus"
SUPPLEMENT = "supplement"
FINAL_TERMS = "final_terms"
PROSPECTUS = "prospectus"
DOC_TYPES = (ANNUAL_REPORT, BASE_PROSPECTUS, SUPPLEMENT, FINAL_TERMS, PROSPECTUS)


@dataclass(frozen=True)
class Document:
    url: str
    source: str
    doc_type: str
    issuer: str
    title: str = ""
    date: str = ""                 # YYYY-MM-DD, or YYYY when only the year is known
    lei: str = ""
    isins: tuple[str, ...] = ()
    expected_sha256: str = ""      # only when the source publishes one
    html_expected: bool = False    # else a web page instead of the file is an error page


def check_lei(value: str) -> str:
    """Return the LEI in upper case. The last two digits are a checksum (ISO 17442)."""
    lei = value.strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{18}[0-9]{2}", lei):
        raise ValueError(f"not an LEI (20 letters and digits): {value!r}")
    if int("".join(str(int(c, 36)) for c in lei)) % 97 != 1:
        raise ValueError(f"the checksum of this LEI is wrong, probably a typing error: {value!r}")
    return lei


def check_isin(value: str) -> str:
    isin = value.strip().upper()
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin):
        raise ValueError(f"not an ISIN: {value!r}")
    digits = [int(d) for c in isin for d in str(int(c, 36))]
    if sum(sum(divmod(d * (1 + n % 2), 10)) for n, d in enumerate(reversed(digits))) % 10:
        raise ValueError(f"the check digit of this ISIN is wrong, probably a typing error: {value!r}")
    return isin


_FINAL_TERMS = re.compile(
    r"\b(final terms|pricing supplement|endgültige bedingungen|conditions définitives|"
    r"condizioni definitive|condiciones finales)\b")
_SUPPLEMENT = re.compile(r"\b(supplement|supplemental|nachtrag|supplément|supplemento|suplemento)\b")
_PROGRAMME = re.compile(
    r"\b(base prospectus|basisprospekt|prospectus de base|prospetto di base|folleto (de )?base|"
    r"e?mtn|medium term notes?|"
    r"debt issuance program(me)?|note program(me)?)\b")
_PROSPECTUS = re.compile(
    r"\b(prospectus|prospekt|prospetto|folleto|offering (memorandum|circular)|listing particulars)\b")
_ANNUAL = re.compile(
    r"\b(annual (financial )?report|annual report and accounts|integrated annual report|"
    r"universal registration document|form (10 k|20 f|40 f)|geschäftsbericht|"
    r"rapport annuel|informe anual|relazione finanziaria annuale)\b")
_NOT_ANNUAL = re.compile(
    r"\b(half year|semi annual|interim|quarterly|q[1-4]|press release|presentation|transcript|"
    r"remuneration|sustainability|governance|pillar 3|general meeting|agm)\b")


def link_words(url: str, text: str = "") -> str:
    """The link text and the file name as plain lower-case words."""
    name = unquote(urlparse(url).path).rsplit("/", 1)[-1]
    # AnnualReport2025 -> Annual Report 2025, EMTNProgramme -> EMTN Programme
    name = re.sub(r"(?<=[a-zß-ÿ])(?=[A-ZÀ-Þ])|(?<=[A-Z])(?=[A-Z][a-z])|"
                  r"(?<=[^\W\d_])(?=(?:19|20)\d\d(?!\d))|(?<=\d{4})(?=[^\W\d_])", " ", name)
    return re.sub(r"[\W_]+", " ", f"{text} {name}".lower()).strip()


def classify(url: str, text: str = "") -> str | None:
    """Name the document type from the link alone; None when the link does not say."""
    words = link_words(url, text)
    if _FINAL_TERMS.search(words):
        return FINAL_TERMS
    bond = _PROGRAMME.search(words) or _PROSPECTUS.search(words)
    if bond and _SUPPLEMENT.search(words):
        return SUPPLEMENT
    if _PROGRAMME.search(words):
        return BASE_PROSPECTUS
    if _PROSPECTUS.search(words):
        return PROSPECTUS
    if _ANNUAL.search(words) and not _NOT_ANNUAL.search(words):
        return ANNUAL_REPORT
    return None


def year_in(url: str, text: str = "") -> str:
    """The newest year named by the link text or, failing that, by the address. No maturity years."""
    latest = date.today().year + 1
    for part in (text, link_words(url), url):
        part = re.sub(r"(?<![a-z])(due|maturing|maturity)(?![a-z]).{0,20}?(?<!\d)(19|20)\d\d(?!\d)", " ",
                      part, flags=re.I)
        years = re.findall(r"(?<!\d)(?:19[89]\d|20[0-4]\d)(?!\d)", part)
        years = [year for year in years if int(year) <= latest]
        if years:
            return max(years)
    return ""
