import unittest

from issuer_filings.sources import website
from issuer_filings.web import WebError

from .stub_server import SiteTest


class Links(unittest.TestCase):
    def test_relative_links_base_and_odd_ones(self):
        html = """<base href="/docs/"><a href="a.pdf#page=2"><b>Annual</b>
                  report</a><a href="mailto:x@example.org">m</a><a>none</a><a href="http://[bad">b</a>
                  <a href="https://cdn.example.net/b.pdf" title="Base prospectus"></a>"""
        self.assertEqual(website.links_in(html, "https://example.org/x/"), [
            ("https://example.org/docs/a.pdf", "Annual report"),
            ("https://cdn.example.net/b.pdf", "Base prospectus")])

    def test_same_site(self):
        self.assertTrue(website._same_site("https://ir.example.org/x", "example.org"))
        self.assertFalse(website._same_site("https://badexample.org/x", "example.org"))


class Crawl(SiteTest):
    def test_follows_promising_links_only(self):
        self.site.html("/", '<a href="/investors">Investors</a><a href="/careers">Careers</a>'
                            '<a href="http://127.0.0.2:9/investors">Investors elsewhere</a>')
        self.site.html("/investors", '<a href="/reports">Reports</a><a href="/">Home</a>'
                                     '<a href="/ar25.pdf">Annual Report 2025</a><a href="/m.pdf">Menu</a>')
        self.site.html("/reports", '<a href="/ar24.pdf">Annual Report 2024</a><a href="/ar25.pdf">Again</a>'
                                   '<a href="/bp.pdf">Base Prospectus 2026</a>')
        said = []
        found = website.find(self.web, self.url("/"), issuer="Test Issuer A", report=said.append)
        self.assertEqual(said, [])        # following the link to another site would be reported here
        self.assertEqual([(d.date, d.doc_type) for d in found], [
            ("2026", "base_prospectus"), ("2025", "annual_report"), ("2024", "annual_report")])
        self.assertEqual({d.issuer for d in found}, {"Test Issuer A"})
        self.assertEqual(self.site.paths(), ["/", "/investors", "/reports"])
        only = website.find(self.web, self.url("/"), doc_types=("annual_report",), since="2025-06-01")
        self.assertEqual([d.date for d in only], ["2025"])

    def test_depth_limit(self):
        self.site.html("/", '<a href="/reports/1">Reports</a>')
        self.site.html("/reports/1", '<a href="/ar.pdf">Annual Report 2025</a><a href="/reports/2">Reports</a>')
        self.site.html("/reports/2", '<a href="/reports/3">Reports</a>')
        self.assertEqual(len(website.find(self.web, self.url("/"), depth=1)), 1)
        self.assertEqual(self.site.paths(), ["/", "/reports/1"])

    def test_a_second_link_with_a_better_text_counts(self):
        self.site.html("/", '<a href="/f/1.pdf"></a><a href="/f/1.pdf">Annual Report 2025</a>'
                            '<a href="/x"></a><a href="/x">Reports</a><a href="/x">Reports</a>')
        self.site.html("/x", '<a href="/f/2.pdf">Annual Report 2024</a>')
        self.assertEqual([d.date for d in website.find(self.web, self.url("/"))], ["2025", "2024"])
        self.assertEqual(self.site.paths(), ["/", "/x"])

    def test_page_limit(self):
        self.site.html("/", "".join(f'<a href="/reports/{n}">Reports</a>' for n in range(9)))
        website.find(self.web, self.url("/"), pages=3)
        self.assertEqual(len(self.site.paths()), 3)

    def test_the_newest_report_wins_even_if_found_last(self):
        self.site.html("/", '<a href="/a24.pdf">Annual Report 2024</a><a href="/reports">Reports</a>')
        self.site.html("/reports", '<a href="/a25.pdf">Annual Report 2025</a>')
        self.assertEqual([d.date for d in website.find(self.web, self.url("/"), limit=1)], ["2025"])

    def test_a_redirected_start_page_is_read_once(self):
        self.site.answers["/"] = (302, {"Location": "/investors/"}, b"")
        self.site.html("/investors/", '<a href="/investors/">Investors</a>')
        website.find(self.web, self.url("/"))
        self.assertEqual(self.site.paths(), ["/", "/investors/"])

    def test_refused_start_page(self):
        self.site.answers["/"] = (403, {}, b"")
        with self.assertRaisesRegex(WebError, "refuses.*403"):
            website.find(self.web, self.url("/"))
        self.assertEqual(self.site.paths(), ["/"])

    def test_start_page_closed_by_robots(self):
        self.site.answers["/robots.txt"] = (200, {}, b"User-agent: *\nDisallow: /")
        self.site.html("/", '<a href="/ar.pdf">Annual Report 2025</a>')
        with self.assertRaisesRegex(WebError, "Closed by the site's robots.txt"):
            website.find(self.web, self.url("/"))
        self.assertEqual(self.site.paths(), [])

    def test_a_later_refusal_ends_the_search_and_keeps_what_was_found(self):
        self.site.html("/", '<a href="/ar.pdf">Annual Report 2025</a><a href="/reports/1">Reports</a>'
                            '<a href="/reports/2">Reports</a>')
        self.site.answers["/reports/1"] = (429, {}, b"")
        said = []
        self.assertEqual(len(website.find(self.web, self.url("/"), report=said.append)), 1)
        self.assertEqual(self.site.paths(), ["/", "/reports/1"])
        self.assertIn("429", said[0])

    def test_a_missing_page_does_not_end_it(self):
        self.site.html("/", '<a href="/reports/1">Reports</a><a href="/reports/2">Reports</a>')
        self.site.html("/reports/2", '<a href="/ar.pdf">Annual Report 2025</a>')
        self.assertEqual(len(website.find(self.web, self.url("/"))), 1)


if __name__ == "__main__":
    unittest.main()
