"""Web access with manners.

Every request names you, hosts get a pause between two requests, and robots.txt is read
before the first page of a host and checked again after each redirect.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from urllib.parse import urlencode, urljoin, urlsplit

import requests

from . import __version__

CONTACT_SETTING = "ISSUER_FILINGS_CONTACT"
AGENT = "issuer-filings-downloader"
PAUSE_SECONDS = 1.0
RETRY_WAITS = (5, 15)
MAX_REDIRECTS = 6
LONGEST_PAUSE = 60.0
ROBOTS_LIMIT = 512_000          # RFC 9309 asks for at least 500 KiB
JSON_LIMIT = 100_000_000


class WebError(Exception):
    """A request that did not work or was not permitted. `status` is the HTTP code, if any."""

    def __init__(self, reason: str, status: int | None = None):
        super().__init__(reason)
        self.status = status


@dataclass
class RobotRules:
    """The part of a robots.txt that applies to us (RFC 9309)."""

    patterns: list[tuple[str, bool]] = field(default_factory=list)   # (path pattern, permitted)
    crawl_delay: float = 0.0
    everything_closed: bool = False

    @classmethod
    def parse(cls, text: str) -> RobotRules:
        by_agent: dict[str, RobotRules] = {}
        current: list[str] = []
        in_header = False
        for raw in text.splitlines():
            name, colon, value = raw.partition("#")[0].partition(":")
            name, value = name.strip().lower(), value.strip()
            if not colon:
                continue
            if name == "user-agent":
                current = current if in_header else []
                current.append(value.lower())
                by_agent.setdefault(value.lower(), cls())
                in_header = True
                continue
            in_header = in_header and name not in ("allow", "disallow", "crawl-delay")
            for agent in current:
                rules = by_agent[agent]
                if name in ("allow", "disallow") and value:
                    rules.patterns.append((value, name == "allow"))
                elif name == "crawl-delay" and re.fullmatch(r"\d+(\.\d+)?", value):
                    rules.crawl_delay = max(rules.crawl_delay, float(value))
        return by_agent.get(AGENT) or by_agent.get("*") or cls()

    def permits(self, url: str) -> bool:
        if self.everything_closed:
            return False
        parts = urlsplit(url)
        target = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        best = (-1, True)
        for pattern, permitted in self.patterns:
            if _matches(pattern, target):
                best = max(best, (len(pattern), permitted))
        return best[1]


def _matches(pattern: str, target: str) -> bool:
    """robots.txt pattern: "*" is any text, "$" at the end is the end. No regular expression, because
    a site could send one that takes for ever."""
    to_the_end = pattern.endswith("$")
    first, *rest = pattern.removesuffix("$").split("*")
    if not target.startswith(first):
        return False
    if not rest:
        return not to_the_end or target == first
    at = len(first)
    last = rest.pop() if to_the_end else ""
    for piece in rest:
        at = target.find(piece, at)
        if at < 0:
            return False
        at += len(piece)
    return len(target) - at >= len(last) and target.endswith(last)


def _parts(url: str) -> tuple[str, str, int]:
    """(scheme, host, port) of a web address."""
    try:
        parts = urlsplit(url)
        usual = {"http": 80, "https": 443}[parts.scheme]
        if parts.hostname:
            return parts.scheme, parts.hostname, parts.port or usual
    except (KeyError, ValueError):
        pass
    raise WebError(f"This is not a web address: {url}")


def _target(url: str, answer: requests.Response) -> str:
    try:
        return urljoin(url, answer.headers["Location"])
    except ValueError:
        raise WebError(f"A redirect to something that is not a web address, from {url}") from None


def _read(answer: requests.Response, limit: int) -> bytes:
    """The first `limit` bytes of the body, and at most one block more."""
    data = bytearray()
    for block in answer.iter_content(65_536):
        data += block
        if len(data) > limit:
            break
    return bytes(data)


def user_agent(contact: str | None) -> str:
    """Build the User-Agent. There is no default contact on purpose."""
    contact = (contact or os.environ.get(CONTACT_SETTING) or "").strip()
    has_address = re.search(r"\S@\S+\.\w|https?://\S+\.\w", contact)
    if not has_address or not (contact.isascii() and contact.isprintable()):
        raise WebError(
            "Your contact is missing. Pass --contact or set " + CONTACT_SETTING + " to your own "
            "e-mail address or web page, in plain ASCII. Every site you query will see it; "
            "SEC EDGAR asks for one in its access rules.")
    return f"{AGENT}/{__version__} ({contact})"


class Web:
    """`local=True` permits addresses of your own machine or network. It is meant for tests."""

    def __init__(self, contact: str | None = None, *, pause: float = PAUSE_SECONDS,
                 now=time.monotonic, sleep=time.sleep, local: bool = False):
        self.agent_header = user_agent(contact)
        self.pause, self.now, self.sleep = pause, now, sleep
        self.local = local
        self._http = requests.Session()
        self._http.auth = lambda request: request        # never send passwords from a .netrc file
        self._ready_at: dict[str, float] = {}            # by host
        self._robots: dict[tuple[str, str, int], RobotRules] = {}

    def __enter__(self) -> Web:
        return self

    def __exit__(self, *_) -> None:
        self._http.close()

    # -- public -----------------------------------------------------------------

    def json(self, url: str, query=None):
        if query:
            url += ("&" if "?" in url else "?") + urlencode(query)
        with self.open(url) as answer:
            data = _read(answer, JSON_LIMIT)
            if len(data) > JSON_LIMIT:
                raise WebError(f"The answer is bigger than {JSON_LIMIT // 1_000_000} MB: {url}")
            try:
                return json.loads(data)
            except ValueError:
                raise WebError(f"Expected JSON from {url}") from None

    def text(self, url: str, limit: int = 10_000_000) -> tuple[str, str, str]:
        """(final address, media type, text) of a page. Reads at most `limit` bytes."""
        with self.open(url) as answer:
            media = answer.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if media not in ("text/html", "application/xhtml+xml"):
                return answer.url, media, ""
            data = _read(answer, limit)
            charset = answer.encoding if "charset" in answer.headers["Content-Type"].lower() else None
            try:
                return answer.url, media, data[:limit].decode(charset or "utf-8", "replace")
            except LookupError:
                return answer.url, media, data[:limit].decode("utf-8", "replace")

    @contextmanager
    def open(self, url: str):
        """Yield the 200 answer for `url` with its body still unread."""
        answer = self._follow(url)
        try:
            yield answer
        except requests.RequestException as problem:
            raise WebError(f"The transfer stopped early ({type(problem).__name__}): {url}") from problem
        finally:
            answer.close()

    # -- internal ---------------------------------------------------------------

    def _follow(self, url: str) -> requests.Response:
        waits = list(RETRY_WAITS)
        hops = 0
        while True:
            rules = self._rules(url)
            if not rules.permits(url):
                raise WebError(
                    f"The site's robots.txt could not be read, so nothing is fetched: {url}"
                    if rules.everything_closed else f"Closed by the site's robots.txt: {url}")
            if rules.crawl_delay > LONGEST_PAUSE:
                raise WebError(f"The site's robots.txt asks for {rules.crawl_delay:.0f} seconds between two "
                               f"requests. That is too slow for this tool, so nothing is fetched: {url}")
            answer = self._request(url, rules.crawl_delay)
            code = answer.status_code
            if code == 200:
                return answer
            answer.close()
            if answer.is_redirect:
                hops += 1
                if hops > MAX_REDIRECTS:
                    raise WebError(f"Too many redirects, last one to {url}")
                url = _target(url, answer)
            elif code in (502, 503, 504) and waits:
                self.sleep(waits.pop(0))
            elif code in (401, 403, 429):
                raise WebError(f"The site refuses this request (HTTP {code}): {url}", code)
            else:
                raise WebError(f"HTTP {code}: {url}", code)

    def _request(self, url: str, crawl_delay: float = 0.0) -> requests.Response:
        _, host, _ = _parts(url)
        self._refuse_private(host)
        for last_try in (False, True):
            remaining = self._ready_at.get(host, 0.0) - self.now()
            if remaining > 0:
                self.sleep(remaining)
            try:
                return self._http.get(url, headers={"User-Agent": self.agent_header}, stream=True,
                                      allow_redirects=False, timeout=(15, 90))
            except requests.RequestException as problem:
                if last_try:
                    raise WebError(
                        f"No connection to {host} ({type(problem).__name__})") from problem
                self.sleep(RETRY_WAITS[0])
            except ValueError as problem:             # requests reads the next address by itself
                raise WebError(f"This page points to something that is not a web address: {url}") from problem
            finally:
                self._ready_at[host] = self.now() + max(self.pause, crawl_delay)

    def _refuse_private(self, host: str) -> None:
        """A page on the web must not make this tool read from your own machine or network."""
        if self.local:
            return
        try:
            found = {entry[4][0] for entry in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
        except (OSError, UnicodeError):
            return                                    # the request itself will say what is wrong
        if any(not ipaddress.ip_address(address.split("%")[0]).is_global for address in found):
            raise WebError(f"Not a public address, so nothing is fetched: {host}")

    def _rules(self, url: str) -> RobotRules:
        site = _parts(url)
        if site not in self._robots:
            address = urljoin(url, "/robots.txt")
            answer = self._request(address)
            for _ in range(MAX_REDIRECTS):
                if not answer.is_redirect:
                    break
                answer.close()
                address = _target(address, answer)
                answer = self._request(address)
            try:
                if answer.status_code == 200:
                    raw = _read(answer, ROBOTS_LIMIT)
                    if len(raw) > ROBOTS_LIMIT:            # and without the line cut in two
                        raw = raw[:ROBOTS_LIMIT].rpartition(b"\n")[0]
                    rules = RobotRules.parse(raw.decode("utf-8-sig", "replace"))
                elif answer.status_code in (400, 404, 410):
                    rules = RobotRules()                               # the site states no rules
                else:
                    rules = RobotRules(everything_closed=True)         # refused or broken
            except requests.RequestException:
                rules = RobotRules(everything_closed=True)
            finally:
                answer.close()
            self._robots[site] = rules
            host = site[1]
            self._ready_at[host] = max(self._ready_at[host], self.now() + rules.crawl_delay)
        return self._robots[site]
