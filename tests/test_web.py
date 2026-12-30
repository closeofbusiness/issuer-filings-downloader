import os
import time
import unittest
from unittest import mock

from issuer_filings import web as webmodule
from issuer_filings.web import CONTACT_SETTING, RobotRules, Web, WebError, user_agent

from .stub_server import CONTACT, SiteTest

OK = (200, {"Content-Type": "application/json"}, b'{"fine": true}')


class Contact(unittest.TestCase):
    def test_there_is_no_default(self):
        with mock.patch.dict(os.environ):
            os.environ.pop(CONTACT_SETTING, None)
            for contact in (None, "", "somebody", "a@b", "reader@example.org\nX: y", "ü@example.org"):
                with self.subTest(contact), self.assertRaisesRegex(WebError, CONTACT_SETTING):
                    Web(contact)

    def test_argument_and_environment(self):
        self.assertIn("(https://example.org/about)", user_agent("https://example.org/about"))
        with mock.patch.dict(os.environ, {CONTACT_SETTING: CONTACT}):
            self.assertIn(f"({CONTACT})", user_agent(None))


class Rules(unittest.TestCase):
    def check(self, text, paths):
        rules = RobotRules.parse(text)
        for path, permitted in paths.items():
            with self.subTest(path):
                self.assertEqual(rules.permits("https://example.org" + path), permitted)
        return rules

    def test_longest_match_wins_and_allow_wins_a_tie(self):
        self.check("User-agent: *\nDisallow: /a/\nAllow: /a/open/\nDisallow: /b\nAllow: /b",
                   {"/a/x": False, "/a/open/x": True, "/b": True, "/c": True})

    def test_wildcards_and_end_mark(self):
        self.check("User-agent: *\nDisallow: /*.pdf$\nDisallow: /*?sort=",
                   {"/x.pdf": False, "/x.pdf?a=1": True, "/l?sort=1": False, "/l": True})

    def test_several_wildcards(self):
        self.check("User-agent: *\nDisallow: /a*b*c$\nDisallow: /x*x$\nDisallow: /e$\nDisallow: /m*n",
                   {"/a1b2c": False, "/abcc": False, "/a1c2b": True, "/abc1": True, "/x": True, "/xx": False,
                    "/e": False, "/e1": True, "/m1n1": False, "/n": True})

    def test_a_malicious_pattern_takes_no_time(self):
        rules = RobotRules.parse("User-agent: *\nDisallow: /" + "*a" * 40 + "*b$")
        began = time.monotonic()
        self.assertTrue(rules.permits("https://example.org/" + "a" * 2000))
        self.assertLess(time.monotonic() - began, 5)

    def test_our_own_group_replaces_the_general_one(self):
        rules = self.check(
            "User-agent: *\nDisallow: /\n\nUser-agent: other\nUser-agent: Issuer-Filings-Downloader\n"
            "Crawl-delay: 4 # seconds\nDisallow: /no", {"/": True, "/no": False})
        self.assertEqual(rules.crawl_delay, 4)

    def test_our_own_group_without_rules_still_replaces_the_general_one(self):
        self.check("User-agent: issuer-filings-downloader\nDisallow:\n\nUser-agent: *\nDisallow: /",
                   {"/": True})

    def test_empty_disallow_and_a_web_page_mean_no_rules(self):
        self.check("User-agent: *\nDisallow:", {"/": True})
        self.check("<html><a href='x: y'>Home</a></html>", {"/": True})


class Requests(SiteTest):
    def test_identity_pause_and_robots_read_once(self):
        self.site.answers["/a"] = OK
        for _ in range(3):
            self.assertEqual(self.web.json(self.url("/a")), {"fine": True})
        self.assertEqual([r[0] for r in self.site.requests], ["/robots.txt", "/a", "/a", "/a"])
        self.assertTrue(all(CONTACT in agent for _, _, agent in self.site.requests))
        self.assertEqual(self.waits, [1.0, 1.0, 1.0])

    def test_crawl_delay_is_kept(self):
        self.site.answers["/robots.txt"] = (200, {}, b"User-agent: *\nCrawl-delay: 7")
        self.site.answers["/a"] = OK
        self.web.json(self.url("/a"))
        self.web.json(self.url("/a"))
        self.assertEqual(self.waits, [7, 7])         # also between robots.txt and the first page

    def test_a_pause_that_is_too_long(self):
        self.site.answers["/robots.txt"] = (200, {}, b"User-agent: *\nCrawl-delay: 86400")
        self.site.answers["/a"] = OK
        for _ in range(2):
            with self.assertRaisesRegex(WebError, "86400 seconds"):
                self.web.json(self.url("/a"))
        self.assertEqual((self.site.paths(), self.waits), ([], []))

    def test_closed_by_robots(self):
        self.site.answers["/robots.txt"] = (200, {}, b"User-agent: *\nDisallow: /a")
        self.site.answers["/a"] = OK
        with self.assertRaisesRegex(WebError, "Closed by the site's robots.txt"):
            self.web.json(self.url("/a"))
        self.assertEqual(self.site.paths(), [])

    def test_unreadable_robots_closes_the_site(self):
        for status in (401, 403, 429, 500):
            with self.subTest(status):
                self.web._robots.clear()
                self.site.requests.clear()
                self.site.answers["/robots.txt"] = (status, {}, b"")
                self.site.answers["/a"] = OK
                with self.assertRaisesRegex(WebError, "could not be read"):
                    self.web.json(self.url("/a"))
                self.assertEqual(self.site.paths(), [])

    def test_robots_applies_to_the_target_of_a_redirect(self):
        self.site.answers["/robots.txt"] = (200, {}, b"User-agent: *\nDisallow: /closed")
        self.site.answers["/a"] = (302, {"Location": "/closed/b"}, b"")
        self.site.answers["/closed/b"] = OK
        with self.assertRaisesRegex(WebError, "Closed by the site's robots.txt"):
            self.web.json(self.url("/a"))
        self.assertEqual(self.site.paths(), ["/a"])

    def test_refusals_end_at_once(self):
        for status in (401, 403, 429):
            with self.subTest(status):
                self.site.requests.clear()
                self.site.answers["/a"] = (status, {}, b"")
                with self.assertRaisesRegex(WebError, f"refuses.*{status}") as caught:
                    self.web.json(self.url("/a"))
                self.assertEqual(caught.exception.status, status)
                self.assertEqual(self.site.paths(), ["/a"])

    def test_busy_server_is_asked_twice_more(self):
        busy = (504, {}, b"")
        self.site.answers["/a"] = [busy, busy, OK]
        self.assertEqual(self.web.json(self.url("/a")), {"fine": True})
        self.site.answers["/a"] = busy
        self.site.requests.clear()
        with self.assertRaisesRegex(WebError, "HTTP 504"):
            self.web.json(self.url("/a"))
        self.assertEqual(len(self.site.paths()), 3)

    def test_your_own_machine_and_network_are_closed(self):
        self.site.answers["/a"] = OK
        with Web(CONTACT) as web:
            for host in ("127.0.0.1", "localhost", "[::1]", "10.0.0.1", "169.254.169.254", "0.0.0.0"):
                with self.subTest(host), self.assertRaisesRegex(WebError, "Not a public address"):
                    web.json(f"http://{host}:{self.site.server.server_port}/a")
        self.assertEqual(self.site.requests, [])

    def test_a_redirect_to_a_private_address_is_not_followed(self):
        self.site.answers["/a"] = (302, {"Location": "http://10.0.0.1/b"}, b"")
        self.web._refuse_private = lambda host: Web._refuse_private(mock.Mock(local=host == "127.0.0.1"), host)
        with self.assertRaisesRegex(WebError, "Not a public address.*10.0.0.1"):
            self.web.json(self.url("/a"))

    def test_robots_is_read_per_scheme_and_port_and_the_pause_is_per_host(self):
        for url in ("http://Example.org/1", "http://example.org:80/2", "https://example.org/3"):
            with mock.patch.object(self.web, "_request", return_value=mock.Mock(
                    is_redirect=False, status_code=404)) as request:
                self.web._ready_at["example.org"] = 0.0
                self.web._rules(url)
                self.assertEqual(request.call_count, 0 if url.endswith("2") else 1, url)
        self.assertEqual(set(self.web._robots), {("http", "example.org", 80), ("https", "example.org", 443)})
        with mock.patch.object(self.web._http, "get"):
            self.web._request("https://Example.org/a")
            self.waits.clear()
            self.web._request("http://example.org:8080/b")
        self.assertEqual(self.waits, [1.0])

    def test_long_answers_are_cut_or_refused(self):
        self.site.answers["/robots.txt"] = (200, {}, b"User-agent: *\nDisallow: /a\n" + b"#" * 300 + b"\nDisallow: /b\n#")
        self.site.answers["/b"] = OK
        with mock.patch.object(webmodule, "ROBOTS_LIMIT", 100):
            self.assertEqual(self.web.json(self.url("/b")), {"fine": True})
        with mock.patch.object(webmodule, "JSON_LIMIT", 5), self.assertRaisesRegex(WebError, "bigger than"):
            self.web.json(self.url("/b"))

    def test_a_rule_cut_in_two_is_no_rule(self):
        self.site.answers["/robots.txt"] = (200, {}, b"User-agent: *\nDisallow: /secret\n")
        self.site.answers["/a"] = OK
        with mock.patch.object(webmodule, "ROBOTS_LIMIT", len(b"User-agent: *\nDisallow: /")):
            self.assertEqual(self.web.json(self.url("/a")), {"fine": True})

    def test_passwords_of_a_netrc_file_are_not_sent(self):
        self.site.answers["/a"] = OK
        with mock.patch("requests.sessions.get_netrc_auth", return_value=("user", "word")) as netrc:
            self.web.json(self.url("/a"))
        netrc.assert_not_called()

    def test_query_is_added_to_a_query(self):
        self.site.answers["/a"] = OK
        self.web.json(self.url("/a?x=1"), {"y": 2})
        self.assertEqual(self.site.requests[-1][1], {"x": "1", "y": "2"})

    def test_endless_redirect(self):
        self.site.answers["/a"] = (301, {"Location": "/a"}, b"")
        with self.assertRaisesRegex(WebError, "Too many redirects"):
            self.web.json(self.url("/a"))

    def test_no_connection_no_json_no_web_address(self):
        self.site.answers["/a"] = (200, {}, b"<html>")
        with self.assertRaisesRegex(WebError, "Expected JSON"):
            self.web.json(self.url("/a"))
        for address in ("file:///etc/hosts", "file://localhost:80/etc/hosts", "ftp://127.0.0.1:21/a"):
            with self.subTest(address), self.assertRaisesRegex(WebError, "not a web address"):
                self.web.json(address)
        self.site.answers["/bad"] = (302, {"Location": "http://[bad"}, b"")
        with self.assertRaisesRegex(WebError, "not a web address"):
            self.web.json(self.url("/bad"))
        with self.assertRaisesRegex(WebError, "No connection"):
            self.web.json("http://127.0.0.1:1/a")
        self.assertEqual(self.waits.count(5), 1)      # one more try before giving up

    def test_a_redirect_that_requests_itself_cannot_read(self):
        """Newer versions of requests parse the next address even when they are told not to follow it."""
        self.site.answers["/a"] = OK
        self.web.json(self.url("/a"))
        with mock.patch.object(self.web._http, "get", side_effect=ValueError("Invalid IPv6 URL")) as get:
            with self.assertRaisesRegex(WebError, "not a web address"):
                self.web.json(self.url("/a"))
        self.assertEqual(get.call_count, 1)           # asking again would not help


if __name__ == "__main__":
    unittest.main()
