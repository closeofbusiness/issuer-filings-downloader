import csv
import hashlib
import tempfile
import unittest
from dataclasses import replace

from issuer_filings.library import Library, detect_format, folder_name, plain_cell
from issuer_filings.model import Document
from issuer_filings.web import WebError

from .stub_server import PDF, SiteTest


class Names(unittest.TestCase):
    def test_folder_names_stay_inside_the_folder(self):
        self.assertEqual(folder_name("Société Générale & Co. S.A."), "societe-generale-co-s-a")
        self.assertEqual(folder_name("../../etc"), "etc")
        self.assertEqual(folder_name("株式会社"), "unnamed")

    def test_format_comes_from_the_content(self):
        self.assertEqual(detect_format(b"\n%PDF-1.4"), "pdf")
        self.assertEqual(detect_format(b"PK\x03\x04rest"), "zip")
        self.assertEqual(detect_format(b"\xef\xbb\xbf  <!DOCTYPE HTML>"), "html")
        self.assertEqual(detect_format(b"<html>Expected %PDF-1.4"), "html")
        self.assertEqual(detect_format(b"<HEAD><TITLE>10-K"), "html")
        self.assertIsNone(detect_format(b"<pages>"))
        self.assertIsNone(detect_format(b'{"error": 1}'))
        self.assertIsNone(detect_format(b""))


    def test_no_cell_is_a_formula(self):
        self.assertEqual([plain_cell(v) for v in ("=1+1", "@x", "+a", "-a", "-0.5", "+3", 7, None, "a=b")],
                         ["'=1+1", "'@x", "'+a", "'-a", "-0.5", "+3", "7", "", "a=b"])


class Adding(SiteTest):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.library = Library(folder.name)
        self.addCleanup(self.library.index.close)
        self.doc = Document(url=self.url("/r.pdf"), source="website", doc_type="annual_report",
                            issuer="Test Issuer A", title="Report, 2025", date="2025",
                            isins=("XS0000000009", "XS0000000017"))

    def files(self):
        return [p for p in self.library.folder.rglob("*") if p.is_file() and p.name != "index.sqlite"]

    def test_new_then_present_then_lost(self):
        self.site.pdf("/r.pdf")
        digest = hashlib.sha256(PDF).hexdigest()
        path, new = self.library.add(self.web, self.doc)
        self.assertTrue(new)
        self.assertEqual(path.relative_to(self.library.folder).as_posix(),
                         f"test-issuer-a/annual-report/2025-{digest[:12]}.pdf")
        self.assertEqual(path.read_bytes(), PDF)
        self.assertEqual(self.library.add(self.web, self.doc), (path, False))
        self.assertEqual(self.site.paths(), ["/r.pdf"])
        path.unlink()
        self.assertEqual(self.library.add(self.web, self.doc), (path, True))
        self.assertTrue(path.is_file())

    def test_same_file_at_two_addresses_is_kept_once(self):
        self.site.pdf("/r.pdf")
        self.site.pdf("/copy.pdf")
        first, _ = self.library.add(self.web, self.doc)
        second, _ = self.library.add(self.web, replace(self.doc, url=self.url("/copy.pdf")))
        self.assertEqual(first, second)
        self.assertEqual(self.files(), [first])
        target = self.library.folder / "out.csv"
        self.assertEqual(self.library.write_csv(target), 2)
        with target.open(newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual({r["url"] for r in rows}, {self.url("/r.pdf"), self.url("/copy.pdf")})
        self.assertEqual(rows[0]["isins"], "XS0000000009 XS0000000017")
        self.assertRegex(rows[0]["downloaded_utc"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def refuse(self, pattern, doc=None):
        with self.assertRaisesRegex(WebError, pattern):
            self.library.add(self.web, doc or self.doc)
        self.assertEqual(self.files(), [])
        rows = self.library.index.execute("SELECT count(*) FROM documents").fetchone()
        self.assertEqual(rows, (0,))

    def test_nothing_is_kept_of_a_bad_answer(self):
        self.site.html("/r.pdf", "<html>Please log in</html>")
        self.refuse("web page where a file")
        self.site.html("/file", "<html>Maintenance</html>")          # no .pdf in the address
        self.refuse("web page where a file", replace(self.doc, url=self.url("/file")))
        self.site.pdf("/r.pdf", b"something else")
        self.refuse("Neither PDF")
        self.site.pdf("/r.pdf")
        self.refuse("checksum", replace(self.doc, expected_sha256="0" * 64))
        self.site.answers["/r.pdf"] = (403, {}, b"")
        self.refuse("refuses")

    def test_a_report_that_is_a_web_page(self):
        self.site.html("/r.htm", "<html>Report</html>")
        path, _ = self.library.add(self.web, replace(self.doc, url=self.url("/r.htm"), html_expected=True))
        self.assertEqual(path.suffix, ".html")

    def test_titles_are_exported_as_text(self):
        self.site.pdf("/r.pdf")
        self.library.add(self.web, replace(self.doc, title='=HYPERLINK("x")'))
        self.library.write_csv(self.library.folder / "out.csv")
        self.assertIn("'=HYPERLINK", (self.library.folder / "out.csv").read_text("utf-8"))

    def test_matching_checksum_is_accepted(self):
        self.site.pdf("/r.pdf")
        digest = hashlib.sha256(PDF).hexdigest().upper()
        self.assertTrue(self.library.add(self.web, replace(self.doc, expected_sha256=digest))[1])


if __name__ == "__main__":
    unittest.main()
