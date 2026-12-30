"""A local web server with made-up answers. The tests never leave this machine."""
from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from issuer_filings.web import Web

CONTACT = "Test Reader reader@example.org"


def made_up_lei(stem: str) -> str:
    """An LEI with a correct checksum that belongs to nobody."""
    body = stem.upper().ljust(18, "0")
    number = int("".join(str(int(c, 36)) for c in body + "00"))
    return f"{body}{98 - number % 97:02d}"


LEI_A, LEI_B = made_up_lei("TESTISSUERA"), made_up_lei("TESTISSUERB")
PDF = b"%PDF-1.7\nmade up for a test\n%%EOF\n"


class Site:
    """answers[path] is (status, headers, body), a function of the query that returns this,
    or a list of answers that is used up in order; the last one stays."""

    def __init__(self):
        self.answers: dict[str, object] = {}
        self.requests: list[tuple[str, dict, str]] = []     # (path, query, User-Agent)
        site = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                parts = urlsplit(self.path)
                query = {k: v[0] for k, v in parse_qs(parts.query).items()}
                site.requests.append((parts.path, query, self.headers.get("User-Agent", "")))
                answer = site.answers.get(parts.path, (404, {}, b"not here"))
                if isinstance(answer, list):
                    answer = answer.pop(0) if len(answer) > 1 else answer[0]
                status, headers, body = answer(query) if callable(answer) else answer
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def json(self, path: str, value) -> None:
        self.answers[path] = (200, {"Content-Type": "application/json"}, json.dumps(value).encode())

    def html(self, path: str, body: str) -> None:
        self.answers[path] = (200, {"Content-Type": "text/html; charset=utf-8"}, body.encode())

    def pdf(self, path: str, body: bytes = PDF) -> None:
        self.answers[path] = (200, {"Content-Type": "application/pdf"}, body)

    def paths(self) -> list[str]:
        return [path for path, _, _ in self.requests if path != "/robots.txt"]


class SiteTest(unittest.TestCase):
    """Starts a site and a client whose waiting is recorded instead of done."""

    def setUp(self):
        self.site = Site()
        self.addCleanup(self.site.close)
        self.waits: list[float] = []
        self.clock = 0.0

        def sleep(seconds):
            self.waits.append(seconds)
            self.clock += seconds

        self.web = Web(CONTACT, now=lambda: self.clock, sleep=sleep, local=True)
        self.addCleanup(self.web._http.close)

    def url(self, path: str) -> str:
        return self.site.address + path
