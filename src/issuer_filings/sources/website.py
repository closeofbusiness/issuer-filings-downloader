"""An issuer's own website: follow promising links from a start page and collect documents.

Only links in the plain HTML are seen. Pages that build their lists with scripts show nothing here.
"""
from __future__ import annotations

import heapq
import re
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlsplit

from ..model import DOC_TYPES, Document, classify, link_words, year_in
from ..web import Web, WebError

_PROMISING = re.compile(
    r"\b(investors?|investor relations|reports?|results|publications?|annual|financials?|debt|"
    r"bonds?|prospectus(es)?|e?mtn|creditors?|fixed income|funding|programmes?|downloads?|"
    r"archive|berichte?|anleihen|investoren|rapports?)\b")


class _AnchorCollector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[list[str]] = []      # [href, text]
        self.base = ""
        self._open = False

    def handle_starttag(self, tag, attrs):
        given = dict(attrs)
        if tag == "base" and given.get("href") and not self.base:
            self.base = given["href"]
        elif tag == "a":
            self._open = bool(given.get("href"))
            if self._open:
                self.links.append([given["href"].strip(),
                                   given.get("title") or given.get("aria-label") or ""])

    def handle_endtag(self, tag):
        if tag == "a":
            self._open = False

    def handle_data(self, data):
        if self._open:
            self.links[-1][1] += " " + data


def links_in(html: str, address: str) -> list[tuple[str, str]]:
    parser = _AnchorCollector()
    parser.feed(html)
    base = urljoin(address, parser.base)
    found = []
    for href, text in parser.links:
        try:
            url = urldefrag(urljoin(base, href)).url
            if urlsplit(url).scheme in ("http", "https") and urlsplit(url).hostname:
                found.append((url, " ".join(text.split())))
        except ValueError:            # a malformed address on the page
            continue
    return found


def _site(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _same_site(url: str, site: str) -> bool:
    host = _site(url)
    return host == site or host.endswith("." + site)


def find(web: Web, start: str, *, issuer: str = "", doc_types: tuple[str, ...] = (),
         since: str = "", pages: int = 25, depth: int = 3, limit: int = 100,
         report=lambda text: None) -> list[Document]:
    """The start page must answer; a later page that does not is reported and left out.

    Once the site refuses a request (401, 403, 429) the search ends there.
    """
    wanted = doc_types or DOC_TYPES
    site = _site(start)
    queue = [(0, 0, start)]           # (depth, order of discovery, address)
    known, order, visited = {start}, 0, 0
    found: dict[str, Document] = {}
    while queue and visited < pages:          # the newest documents may be on the last page
        level, _, page = heapq.heappop(queue)
        visited += 1
        try:
            address, _, html = web.text(page)
        except WebError as problem:
            if visited == 1:
                raise
            report(str(problem))
            if problem.status in (401, 403, 429):
                break
            continue
        if visited == 1:
            site = _site(address)     # the start page may redirect to the real site
        known.add(urldefrag(address).url)
        for url, text in links_in(html, address):
            if url in known:
                continue                  # taken already; a link passed over may come again with a better text
            if urlsplit(url).path.lower().endswith(".pdf"):
                doc_type, year = classify(url, text), year_in(url, text)
                if doc_type in wanted and not (since and year and year < since[:4]):
                    known.add(url)
                    found[url] = Document(url=url, source="website", doc_type=doc_type,
                                          issuer=issuer or site, title=text, date=year)
            elif level < depth and _same_site(url, site):
                if _PROMISING.search(link_words(url, text)):
                    known.add(url)
                    order += 1
                    heapq.heappush(queue, (level + 1, order, url))
    return sorted(found.values(), key=lambda doc: doc.date, reverse=True)[:limit]
