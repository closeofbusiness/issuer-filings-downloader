import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from issuer_filings import cli
from issuer_filings.web import CONTACT_SETTING

from .stub_server import CONTACT, LEI_A, SiteTest


class CommandLine(SiteTest):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        patch = mock.patch.object(cli, "Web", lambda contact: self.web)
        patch.start()
        self.addCleanup(patch.stop)

    def call(self, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(["--contact", CONTACT, *map(str, arguments)])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def test_list_download_export(self):
        self.site.html("/", '<a href="/a.pdf">Annual Report 2025</a>'
                            '<a href="/b.pdf">Annual Report 2024</a>')
        self.site.pdf("/a.pdf")
        code, out, _ = self.call("website", self.url("/"))
        self.assertEqual((code, len(out.splitlines())), (0, 3))
        self.assertEqual(self.site.paths(), ["/"])                 # listing keeps nothing

        data = self.folder / "data"
        code, out, err = self.call("website", self.url("/"), "--download", "--folder", data)
        self.assertEqual((code, out.count("new ")), (1, 1))        # b.pdf is missing on the site
        self.assertIn("2 documents found, 1 failed", err)
        self.assertNotIn("--limit", err)
        self.assertIn("raise --limit", self.call("website", self.url("/"), "--limit", "1")[2])
        code, out, _ = self.call("export", "--folder", data, "--output", self.folder / "x.csv")
        self.assertEqual(code, 0)
        self.assertEqual(len((self.folder / "x.csv").read_text("utf-8").splitlines()), 2)

    def test_errors_are_one_line(self):
        code, _, err = self.call("isins", "NOT-AN-LEI")
        self.assertEqual((code, err.count("\n")), (2, 1))
        code, _, err = self.call("export", "--folder", self.folder / "typo")
        self.assertEqual((code, err.count("\n")), (2, 1))
        self.assertFalse((self.folder / "typo").exists())

    def test_a_damaged_index(self):
        (self.folder / "index.sqlite").write_bytes(b"this is no database" * 100)
        code, _, err = self.call("export", "--folder", self.folder, "--output", self.folder / "x.csv")
        self.assertEqual((code, err.count("\n")), (2, 1))

    def test_a_file_that_cannot_be_written(self):
        with mock.patch.object(cli.firds, "find", return_value=[]):
            self.assertEqual(self.call("bonds", LEI_A, "--output", self.folder / "no" / "b.csv")[0], 2)
            self.assertIn("isin,name,cfi,currency", self.call("bonds", LEI_A)[1])

    def test_annual_reports_without_a_name_from_the_lei_register(self):
        with mock.patch.object(cli.gleif, "API", self.url("/gone")), mock.patch.object(cli.esef, "SITE", self.url("")):
            self.site.json(f"/api/entities/{LEI_A}/filings", {"data": [
                {"attributes": {"period_end": "2025-12-31", "report_url": "/r.xhtml"}}]})
            code, out, err = self.call("annual-eu", LEI_A)
        self.assertEqual((code, len(out.splitlines())), (0, 2))
        self.assertIn(LEI_A, out)
        self.assertIn("no name for this LEI", err)

    def test_dates_and_numbers_are_checked(self):
        for wrong in (("--since", "2025"), ("--since", "2026-02-30"), ("--limit", "0"), ("--type", "novel")):
            with self.subTest(wrong):
                self.assertEqual(self.call("website", self.url("/"), *wrong)[0], 2)


class MissingContact(SiteTest):
    def test_no_request_without_a_contact(self):
        err = io.StringIO()
        with mock.patch.dict(os.environ), contextlib.redirect_stderr(err):
            os.environ.pop(CONTACT_SETTING, None)
            self.assertEqual(cli.main(["website", self.url("/")]), 2)
        self.assertIn(CONTACT_SETTING, err.getvalue())
        self.assertEqual(self.site.requests, [])


if __name__ == "__main__":
    unittest.main()
