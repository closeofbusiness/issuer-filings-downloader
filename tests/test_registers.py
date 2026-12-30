import hashlib
import io
import json
import unittest
import zipfile
from unittest import mock

from issuer_filings.sources import edgar, esef, esma_prospectus, firds, gleif
from issuer_filings.web import WebError

from .stub_server import LEI_A, LEI_B, SiteTest


class RegisterTest(SiteTest):
    """Points the addresses of one source at the local site."""

    module = None
    addresses: dict[str, str] = {}

    def setUp(self):
        super().setUp()
        for name, path in self.addresses.items():
            patch = mock.patch.object(self.module, name, self.url(path))
            patch.start()
            self.addCleanup(patch.stop)


class Gleif(RegisterTest):
    module, addresses = gleif, {"API": "/api"}

    def test_search_and_name(self):
        record = {"attributes": {"lei": LEI_A, "entity": {
            "legalName": {"name": "Test Issuer A"}, "legalAddress": {"country": "ZZ"},
            "status": "ACTIVE"}}}
        self.site.json("/api/lei-records", {"data": [record]})
        self.site.json(f"/api/lei-records/{LEI_A}", {"data": record})
        self.assertEqual(gleif.search(self.web, "test & issuer"), [
            {"lei": LEI_A, "name": "Test Issuer A", "country": "ZZ", "status": "ACTIVE"}])
        self.assertEqual(self.site.requests[-1][1]["filter[entity.legalName]"], "test & issuer")
        self.assertEqual(gleif.legal_name(self.web, LEI_A), "Test Issuer A")

    def test_isins_reads_all_pages(self):
        def page(query):
            body = ('{"meta":{"pagination":{"lastPage":3}},"data":[{"attributes":{"isin":"XS%010d"}}]}'
                    % int(query["page[number]"]))
            return 200, {}, body.encode()

        self.site.answers[f"/api/lei-records/{LEI_A}/isins"] = page
        self.assertEqual(gleif.isins(self.web, LEI_A), [f"XS{n:010d}" for n in (1, 2, 3)])
        self.assertEqual(len(gleif.isins(self.web, LEI_A, limit=2)), 2)

    def test_an_answer_without_page_numbers_is_one_page(self):
        self.site.json(f"/api/lei-records/{LEI_A}/isins", {
            "meta": None, "data": [{"attributes": {"isin": "XS0000000009"}}]})
        self.assertEqual(gleif.isins(self.web, LEI_A), ["XS0000000009"])


class Prospectuses(RegisterTest):
    module, addresses = esma_prospectus, {"SEARCH": "/select", "DOWNLOAD": "/file"}

    def answer(self, *rows, total=None):
        self.site.json("/select", {"response": {"numFound": total or len(rows), "docs": list(rows)}})

    def row(self, **changes):
        return {"document_type": "BPWO", "document_type_descr": "Base prospectus",
                "document_rfss_id": "11,abc", "approval_filing_date": "2026-01-02T00:00:00Z",
                "party_name": f"Test Issuer A, Inc. - {LEI_A}, Test Issuer B - {LEI_B}", **changes}

    def test_document_fields(self):
        self.answer(self.row(document_type="FTWS",
                             instrument_isins=["XS0000000009, XS0000000017", "XS0000000025"]))
        doc, = esma_prospectus.find(self.web, name="Test")
        self.assertEqual((doc.url, doc.doc_type, doc.date), (
            self.url("/file?fileId=11&checksum=abc"), "final_terms", "2026-01-02"))
        self.assertEqual((doc.issuer, doc.lei), ("Test Issuer A, Inc.", LEI_A))
        self.assertEqual(doc.isins, ("XS0000000009", "XS0000000017", "XS0000000025"))

    def test_the_searched_issuer_names_the_document(self):
        self.answer(self.row())
        doc, = esma_prospectus.find(self.web, lei=LEI_B)
        self.assertEqual((doc.issuer, doc.lei), ("Test Issuer B", LEI_B))

    def test_party_without_lei(self):
        for text in ("Test Issuer C -  ", "Test Issuer C"):
            with self.subTest(text):
                self.answer(self.row(party_name=text))
                doc, = esma_prospectus.find(self.web, name="Test")
                self.assertEqual((doc.issuer, doc.lei), ("Test Issuer C", ""))

    def test_a_list_of_parties_is_read_one_by_one(self):
        self.answer(self.row(party_name=["Test Guarantor", f"Test Issuer A - {LEI_A}"]))
        doc, = esma_prospectus.find(self.web, lei=LEI_A)
        self.assertEqual((doc.issuer, doc.lei), ("Test Issuer A", LEI_A))

    def test_a_securities_note_is_no_supplement(self):
        self.assertEqual(esma_prospectus.TYPE_OF_CODE["SECN"], "prospectus")
        self.assertEqual(esma_prospectus.CODES["supplement"], ("SUPP",))

    def test_rows_without_a_file_or_of_another_type_are_left_out(self):
        self.answer(self.row(document_rfss_id=None), self.row(document_rfss_id="11"),
                    self.row(document_type="OTHER"), self.row())
        self.assertEqual(len(esma_prospectus.find(self.web, lei=LEI_A)), 1)

    def test_query(self):
        self.answer()
        esma_prospectus.find(self.web, name='A "B" \\', doc_types=("supplement",), since="2025-01-01")
        self.assertEqual(self.site.requests[-1][1]["q"],
                         'party_name:"A \\"B\\" \\\\" AND document_type:(SUPP)'
                         " AND approval_filing_date:[2025-01-01T00:00:00Z TO *]")
        esma_prospectus.find(self.web, isin="XS0000000009")
        self.assertIn("document_type:(", self.site.requests[-1][1]["q"])
        for wrong in ({}, {"lei": LEI_A, "name": "x"}, {"isin": "* OR *"}):
            with self.subTest(wrong), self.assertRaises(ValueError):
                esma_prospectus.find(self.web, **wrong)

    def test_pages_until_the_limit(self):
        self.answer(*[self.row() for _ in range(100)], total=250)
        self.assertEqual(len(esma_prospectus.find(self.web, lei=LEI_A, limit=150)), 150)
        self.assertEqual([q["start"] for p, q, _ in self.site.requests if p == "/select"], ["0", "100"])


class Esef(RegisterTest):
    module, addresses = esef, {"SITE": ""}

    def test_newest_first_and_checksum_only_for_the_package(self):
        filings = [{"attributes": {"period_end": f"{year}-12-31", "country": "ZZ", "sha256": "ab" * 32,
                                   "report_url": f"/{year}.xhtml", "package_url": f"/{year}.zip"}}
                   for year in (2023, 2025, 2024)]
        filings.append({"attributes": {"period_end": "2026-12-31", "report_url": None}})
        self.site.json(f"/api/entities/{LEI_A}/filings", {"data": filings})
        found = esef.find(self.web, LEI_A, issuer="Test Issuer A", since="2024-01-01")
        self.assertEqual([d.url for d in found], [self.url("/2025.xhtml"), self.url("/2024.xhtml")])
        self.assertEqual({d.expected_sha256 for d in found}, {""})
        package = esef.find(self.web, LEI_A, as_package=True, limit=1)[0]
        self.assertEqual((package.url, package.expected_sha256), (self.url("/2025.zip"), "ab" * 32))

    def test_all_pages_are_read(self):
        def page(query):
            number = int(query["page[number]"])
            return 200, {}, json.dumps({"links": {"next": "more"} if number < 3 else {}, "data": [
                {"attributes": {"period_end": f"202{number}-12-31", "report_url": "/r.xhtml"}}]}).encode()

        self.site.answers[f"/api/entities/{LEI_A}/filings"] = page
        self.assertEqual([d.date[:4] for d in esef.find(self.web, LEI_A)], ["2023", "2022", "2021"])

    def test_a_list_without_end(self):
        self.site.json(f"/api/entities/{LEI_A}/filings", {"links": {"next": "more"}, "data": [
            {"attributes": {"period_end": "2025-12-31", "report_url": "/r.xhtml"}}]})
        with mock.patch.object(esef, "MAX_PAGES", 3), self.assertRaisesRegex(WebError, "after 3 pages"):
            esef.find(self.web, LEI_A)

    def test_unknown_issuer_is_empty_but_a_refusal_is_an_error(self):
        self.assertEqual(esef.find(self.web, LEI_A), [])
        self.site.answers[f"/api/entities/{LEI_A}/filings"] = (403, {}, b"")
        with self.assertRaises(WebError):
            esef.find(self.web, LEI_A)


class Edgar(RegisterTest):
    module = edgar
    addresses = {"LISTS": "/lists", "ARCHIVE": "/archive", "TICKERS": "/tickers.json"}

    @staticmethod
    def filings(*rows):
        names = ("form", "accessionNumber", "filingDate", "reportDate", "primaryDocument")
        return {name: [row[i] for row in rows] for i, name in enumerate(names)}

    def test_forms_addresses_and_older_lists(self):
        self.site.json("/lists/CIK0000000077.json", {"name": "Test Issuer A", "filings": {
            "recent": self.filings(("8-K", "1-26-3", "2026-03-01", "", "x.htm"),
                                   ("10-K/A", "1-26-2", "2026-02-02", "2025-12-31", "a.htm"),
                                   ("10-K", "1-26-1", "2026-02-01", "2025-12-31", "k.htm")),
            "files": [{"name": "oldest.json", "filingTo": "2009-12-31"},
                      {"name": "older.json", "filingTo": "2020-12-31"}]}})
        self.site.json("/lists/older.json", self.filings(("20-F", "1-19-1", "2019-02-01", "", "f.htm")))
        self.site.json("/lists/oldest.json", self.filings())
        found = edgar.find(self.web, 77)
        self.assertEqual([(d.url, d.date) for d in found], [
            (self.url("/archive/77/1261/k.htm"), "2025-12-31"),
            (self.url("/archive/77/1191/f.htm"), "2019-02-01")])
        self.assertEqual(len(edgar.find(self.web, 77, amendments=True)), 3)
        self.site.requests.clear()
        self.assertEqual(len(edgar.find(self.web, 77, since="2025-01-01")), 1)
        self.assertEqual(self.site.paths(), ["/lists/CIK0000000077.json"])
        self.site.requests.clear()
        edgar.find(self.web, 77, since="2015-01-01")          # the lists need not come in order
        self.assertEqual(self.site.paths(), ["/lists/CIK0000000077.json", "/lists/older.json"])

    def test_ticker(self):
        self.site.json("/tickers.json", {"0": {"ticker": None}, "1": {"ticker": "TSTA", "cik_str": 77}})
        self.assertEqual(edgar.cik_of(self.web, "tsta"), 77)
        for ticker in ("none", "", " "):
            with self.subTest(ticker), self.assertRaises(ValueError):
                edgar.cik_of(self.web, ticker)


def bond(isin, issuer, maturity):
    return f"""<RefData><FinInstrmGnlAttrbts><Id>{isin}</Id><FullNm>Test bond</FullNm>
      <ClssfctnTp>DBFTFB</ClssfctnTp><NtnlCcy>USD</NtnlCcy></FinInstrmGnlAttrbts><Issr>{issuer}</Issr>
      <DebtInstrmAttrbts><TtlIssdNmnlAmt Ccy="EUR">500000000</TtlIssdNmnlAmt><MtrtyDt>{maturity}</MtrtyDt>
      <IntrstRate><Fxd>3.5</Fxd></IntrstRate></DebtInstrmAttrbts></RefData>"""


def archive(*bonds):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as bundle:
        bundle.writestr("part.xml", f'<Document xmlns="urn:test"><Rpt>{"".join(bonds)}</Rpt></Document>')
    return data.getvalue()


class Firds(RegisterTest):
    module, addresses = firds, {"SEARCH": "/select"}

    def publish(self, *parts, checksum=None):
        rows = [{"file_name": "FULINS_D_old.zip", "publication_date": "2026-01-03T00:00:00Z",
                 "download_link": self.url("/old.zip"), "checksum": ""}]
        for number, data in enumerate(parts, 1):
            self.site.answers[f"/{number}.zip"] = (200, {}, data)
            rows.insert(0, {"file_name": f"FULINS_D_{number}.zip",
                            "download_link": self.url(f"/{number}.zip"),
                            "publication_date": "2026-01-10T00:00:00Z",
                            "checksum": checksum or hashlib.md5(data).hexdigest()})
        self.site.json("/select", {"response": {"docs": rows}})

    def test_one_issuer_from_the_newest_parts(self):
        self.publish(
            archive(bond("XS0000000017", LEI_A, "2031-01-01"), bond("XS0000000033", LEI_B, "2030-01-01")),
            archive(bond("XS0000000009", LEI_A, "2029-01-01"), bond("XS0000000017", LEI_A, "2031-01-01")))
        rows = firds.find(self.web, LEI_A)
        self.assertEqual([r["isin"] for r in rows], ["XS0000000009", "XS0000000017"])
        self.assertEqual(rows[0], {"isin": "XS0000000009", "name": "Test bond", "cfi": "DBFTFB",
                                   "currency": "EUR", "issued_amount": "500000000",
                                   "maturity": "2029-01-01", "fixed_rate": "3.5"})
        self.assertNotIn("/old.zip", self.site.paths())

    def test_damaged_part(self):
        self.publish(archive(bond("XS0000000009", LEI_A, "2029-01-01")), checksum="0" * 32)
        with self.assertRaisesRegex(WebError, "checksum"):
            firds.find(self.web, LEI_A)
        for data in (b"<html>busy</html>", archive("<RefData>")):
            with self.subTest(data[:9]), self.assertRaisesRegex(WebError, "cannot be read"):
                self.publish(data)
                firds.find(self.web, LEI_A)

    def test_missing_parts(self):
        row = {"publication_date": "2026-01-10T00:00:00Z", "download_link": self.url("/1.zip")}
        for rows in ([], [{**row, "file_name": "FULINS_D_20260110_01of02.zip"}]):
            with self.subTest(len(rows)), self.assertRaisesRegex(WebError, f"only {len(rows)} parts"):
                self.site.json("/select", {"response": {"docs": rows}})
                firds.find(self.web, LEI_A)
        self.assertEqual(self.site.paths(), ["/select", "/select"])

    def test_a_part_that_is_too_big(self):
        self.publish(archive(bond("XS0000000009", LEI_A, "2029-01-01")))
        with mock.patch.object(firds, "SIZE_LIMIT", 10), self.assertRaisesRegex(WebError, "Bigger than expected"):
            firds.find(self.web, LEI_A)


if __name__ == "__main__":
    unittest.main()
