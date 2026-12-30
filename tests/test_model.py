import unittest

from issuer_filings.model import check_isin, check_lei, classify, year_in

from .stub_server import LEI_A


class Identifiers(unittest.TestCase):
    def test_lei_is_cleaned_and_its_checksum_verified(self):
        self.assertEqual(check_lei(f" {LEI_A.lower()} "), LEI_A)
        wrong = LEI_A[:-1] + str((int(LEI_A[-1]) + 1) % 10)
        for bad in (wrong, LEI_A[:-1], "", 'X" OR "Y'):
            with self.subTest(bad), self.assertRaises(ValueError):
                check_lei(bad)

    def test_isin_shape(self):
        self.assertEqual(check_isin("xs0000000009"), "XS0000000009")
        for bad in ("XS000000000", "XS0000000009 OR 1", "1S0000000009", "XS0000000008"):
            with self.subTest(bad), self.assertRaises(ValueError):
                check_isin(bad)


class Classification(unittest.TestCase):
    def check(self, expected, *links):
        for url, text in links:
            with self.subTest(url=url, text=text):
                self.assertEqual(classify("https://example.org/" + url, text), expected)

    def test_annual_reports(self):
        self.check("annual_report", ("a.pdf", "Annual Report 2025"), ("AnnualReport2025.pdf", ""),
                   ("annual_report-2025.pdf", "Download"), ("x.pdf", "Geschäftsbericht 2025"),
                   ("urd.pdf", "Universal Registration Document 2025"), ("form-20-f.pdf", ""),
                   ("AR.pdf", "Rapport annuel 2025"), ("2025AnnualReport.pdf", ""))

    def test_other_reports_are_left_out(self):
        self.check(None, ("a.pdf", "Half-year report 2025"), ("a.pdf", "Annual report press release"),
                   ("a.pdf", "Remuneration report, extract of the annual report"),
                   ("a.pdf", "Annual report Q3 presentation"), ("AnnualReportQ3.pdf", ""),
                   ("menu.pdf", "Canteen menu"))

    def test_bond_documents(self):
        self.check("base_prospectus", ("a.pdf", "Base Prospectus 2026"), ("EMTN-Programme.pdf", ""),
                   ("EMTNProgramme2026.pdf", ""), ("a.pdf", "Prospectus de base 2026"),
                   ("a.pdf", "Debt Issuance Programme"))
        self.check("supplement", ("a.pdf", "First Supplement to the Base Prospectus"))
        self.check("final_terms", ("a.pdf", "Final Terms, Series 12, under the Base Prospectus"),
                   ("a.pdf", "Pricing Supplement"))
        self.check("prospectus", ("a.pdf", "Prospectus 3.5% notes due 2031"),
                   ("offering_circular.pdf", ""))

    def test_a_supplement_to_something_else_is_no_bond_document(self):
        self.check(None, ("a.pdf", "Financial supplement"))


class Years(unittest.TestCase):
    def test_text_wins_over_the_address_and_long_numbers_are_no_years(self):
        self.assertEqual(year_in("https://example.org/2026/r.pdf", "Report 2024/2025"), "2025")
        self.assertEqual(year_in("https://example.org/2026/report-fy2025.pdf"), "2025")
        self.assertEqual(year_in("https://example.org/2024/r.pdf"), "2024")
        self.assertEqual(year_in("https://example.org/id120259/r.pdf"), "")

    def test_a_maturity_is_not_the_year_of_the_document(self):
        self.assertEqual(year_in("https://example.org/2024/p.pdf", "Prospectus, notes due 2031"), "2024")
        self.assertEqual(year_in("https://example.org/2024/p.pdf", "Prospectus, 2041 notes"), "2024")
        for text in ("Notes due 2025", "Notes due 15 January 2025", "Maturity 2025",
                     "Notes maturing on 1.3.2025"):
            self.assertEqual(year_in("https://example.org/2024/p.pdf", text), "2024", text)
        self.assertEqual(year_in("https://example.org/2024/notes_due_2025.pdf"), "2024")
        self.assertEqual(year_in("https://example.org/p.pdf", "Notes due 2024, prospectus 2023"), "2023")


if __name__ == "__main__":
    unittest.main()
