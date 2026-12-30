# issuer-filings-downloader

A command line tool that finds and downloads the documents bond and equity investors need from
an issuer: annual reports, base prospectuses (for example of EMTN programmes), supplements, final
terms and stand-alone bond prospectuses. It asks public registers and the issuer's own website,
keeps the files in plain folders and records where each one came from.

## Install

Python 3.10 or newer.

```
git clone https://github.com/closeofbusiness/issuer-filings-downloader.git
cd issuer-filings-downloader
python3 -m venv .venv && . .venv/bin/activate
pip install .
```

## Say who you are

Every request carries a contact, so that a site can reach the person behind it. There is no
default. Use your own name and e-mail address; the SEC asks for both:

```
export ISSUER_FILINGS_CONTACT="Your Name you@your-domain"
```

## Use

Every search lists what it finds. Add `--download` to keep the files. A list ends at 20 entries, and
the tool says so when it does; raise that with `--limit`. `isins` and `bonds` always give everything.
`issuer-filings <command> --help` shows all options. `--contact` goes before the command.

```
issuer-filings lei "Siemens Aktiengesellschaft"                # name -> LEI
issuer-filings isins W38RGI023J3WT1HWRP32                      # LEI -> ISINs

issuer-filings prospectus --lei W38RGI023J3WT1HWRP32 --type base_prospectus --download
issuer-filings prospectus --name "Volkswagen" --type final_terms --since 2026-01-01
issuer-filings prospectus --isin XS2446843430 --download       # final terms of one bond

issuer-filings annual-eu 529900S21EQ1BO4ESM68 --download       # TotalEnergies, ESEF report
issuer-filings annual-us --ticker AAPL --limit 3 --download    # Form 10-K

issuer-filings website https://www.siemens.com/global/en/company/investor-relations.html \
    --issuer Siemens --type annual_report --download

issuer-filings bonds W38RGI023J3WT1HWRP32 --output bonds.csv   # reference data, large download
issuer-filings export --output filings.csv                     # the index as CSV
```

Large groups often borrow through a financing company with its own LEI. If the parent shows no
bonds or final terms, look up the financing company with `issuer-filings lei`.

`--since YYYY-MM-DD` is compared with the approval date for prospectuses, with the end of the reporting
period for `annual-eu`, with the filing date for `annual-us`, and with the year alone for websites,
where a link without a year stays in the list. `annual-us` leaves out amended reports unless you add
`--amendments`; `website` reads at most 25 pages unless you raise `--pages`.

Files land in `filings/<issuer>/<document type>/<date>-<start of the SHA-256>.pdf` (or `.html`, `.zip`).
`filings/index.sqlite` has one row per address: source URL, SHA-256, file, size, source, document type,
issuer, LEI, ISINs, title, document date and download time (UTC). A second run skips what you already
have. In CSV output a text that a spreadsheet would run as a formula starts with an apostrophe.

Exit code: 0 all fine, 1 some downloads failed, 2 the command itself failed, 130 stopped with Ctrl-C.

## Sources

| Command | Source | What you get | State, checked December 2026 |
|---|---|---|---|
| `lei`, `isins` | [GLEIF](https://www.gleif.org) | names, LEIs, ISINs | works |
| `prospectus` | [ESMA prospectus register](https://registers.esma.europa.eu/publication/) | documents approved in the EU/EEA | search and download work; broad searches can time out. ESMA plans to move this register to a new platform in late Q1 2027; this command will then need a change |
| `annual-eu` | [filings.xbrl.org](https://filings.xbrl.org) | annual reports in ESEF format | search works; one package was compared with its published checksum. The site often does not answer. The folder name comes from GLEIF, or is the LEI if GLEIF does not answer |
| `annual-us` | [SEC EDGAR](https://www.sec.gov/edgar) | forms 10-K, 20-F, 40-F | search and download work; the main document only, without exhibits |
| `bonds` | [ESMA FIRDS](https://registers.esma.europa.eu/publication/) | bond reference data, no documents | works; the register's weekly full file. The coupon is given for fixed-rate bonds only |
| `website` | the issuer's own site | linked PDF files | works on sites with plain HTML links to addresses that end in `.pdf`, also on other hosts |

## What it does not reach

- **Annual reports from every country.** filings.xbrl.org does not hold filings from all EU
  countries. Siemens, for example, had none there. Try the issuer's website instead.
- **Prospectuses approved outside the EU/EEA**, such as those approved only in the United Kingdom
  or Switzerland, and notes sold without an approved prospectus.
- **Websites that build their lists with scripts.** The tool reads the HTML as delivered and runs
  no browser, so it finds nothing there.
- **Websites that refuse automated requests.** A refusal (HTTP 401, 403, 429) or a closed or
  unreadable robots.txt ends the attempt with a message. The tool offers no way around that.
- **The Luxembourg Stock Exchange.** Many bond documents can be looked up by hand at
  [luxse.com](https://www.luxse.com); this tool does not download from there.

On websites the document type comes from the link text and the file name alone, and the date is only
a year. Check a file before you rely on it.

## Manners and rights

The tool waits at least one second between two requests to a host, longer if robots.txt asks for
it (above 60 seconds it stops with a message), and follows robots.txt, also after redirects. It does
not read from addresses of your own machine or network, even if a web page points there. That check
looks at the name just before the request; it cannot help behind a proxy or against a name that
changes its address in that moment.

The documents belong to their issuers, and the licence below covers this code only. Read the terms
of each source before you use, and above all before you pass on, what you download.

## Tests

```
python3 -m unittest discover -s tests -t .
```

Run them after `pip install .`. They use made-up data and a web server on your own machine, and
need no internet access.

## Licence

MIT, see [LICENSE](LICENSE).
