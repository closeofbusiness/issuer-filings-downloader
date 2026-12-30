"""Command line: search first, and add --download to keep the files."""
from __future__ import annotations

import argparse
import csv
import re
import sqlite3
import sys
from datetime import date
from pathlib import Path

from . import __version__
from .library import Library, plain_cell
from .model import DOC_TYPES
from .sources import edgar, esef, esma_prospectus, firds, gleif, website
from .web import Web, WebError


def _day(text: str) -> str:
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            raise ValueError
        date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError("use a real date as YYYY-MM-DD") from None
    return text


def _positive(text: str) -> int:
    if not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError("use a whole number from 1")
    return int(text)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="issuer-filings", description="Find and download annual reports and bond documents.")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--contact", help="your e-mail address or web page, sent to every site")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    def command(name: str, text: str, documents: bool = True):
        sub = commands.add_parser(name, help=text, description=text)
        if documents:
            sub.add_argument("--since", type=_day, help="YYYY-MM-DD")
            sub.add_argument("--limit", type=_positive, default=20)
            sub.add_argument("--download", action="store_true", help="keep the files, not only list them")
            sub.add_argument("--folder", default="filings", help="where files and index go")
        return sub

    sub = command("lei", "find the LEI of an issuer by name (GLEIF)", documents=False)
    sub.add_argument("name")
    sub.add_argument("--limit", type=_positive, default=20)
    sub = command("isins", "list the ISINs reported for an LEI (GLEIF)", documents=False)
    sub.add_argument("lei")
    sub = command("bonds", "write the bonds of an issuer to CSV (ESMA FIRDS, large download)",
                  documents=False)
    sub.add_argument("lei")
    sub.add_argument("--output", help="CSV file; without it the table is printed")

    sub = command("prospectus", "prospectuses, supplements and final terms (ESMA register)")
    who = sub.add_mutually_exclusive_group(required=True)
    who.add_argument("--lei", default="")
    who.add_argument("--name", default="")
    who.add_argument("--isin", default="")
    sub.add_argument("--type", action="append", choices=sorted(esma_prospectus.CODES), default=[])

    sub = command("annual-eu", "annual reports in ESEF format (filings.xbrl.org)")
    sub.add_argument("lei")
    sub.add_argument("--package", action="store_true", help="the full ZIP package, not the report alone")

    sub = command("annual-us", "forms 10-K, 20-F and 40-F (SEC EDGAR)")
    who = sub.add_mutually_exclusive_group(required=True)
    who.add_argument("--cik", type=_positive)
    who.add_argument("--ticker")
    sub.add_argument("--amendments", action="store_true")

    sub = command("website", "documents linked on the issuer's own website")
    sub.add_argument("url")
    sub.add_argument("--issuer", default="", help="name for the folder")
    sub.add_argument("--type", action="append", choices=DOC_TYPES, default=[])
    sub.add_argument("--pages", type=_positive, default=25, help="visit at most this many pages")

    sub = command("export", "write the index of a folder to CSV", documents=False)
    sub.add_argument("--folder", default="filings")
    sub.add_argument("--output", default="filings.csv")
    return parser


def _note(text: str) -> None:
    print(text, file=sys.stderr)


def _table(rows: list[dict], columns, output: str | None = None) -> None:
    fh = open(output, "w", newline="", encoding="utf-8") if output else sys.stdout
    try:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows([plain_cell(row[column]) for column in columns] for row in rows)
    finally:
        if output:
            fh.close()


def _cut(found: list, limit: int) -> None:
    if len(found) >= limit:
        _note(f"the list ends at {limit}, there may be more: raise --limit")


def _folder_name(web: Web, lei: str) -> str:
    """The name is a convenience; without it the folder is called after the LEI."""
    try:
        return gleif.legal_name(web, lei)
    except WebError as problem:
        _note(f"no name for this LEI: {problem}")
        return ""


def _search(args, web: Web) -> list:
    if args.command == "prospectus":
        return esma_prospectus.find(web, lei=args.lei, name=args.name, isin=args.isin,
                                    doc_types=tuple(args.type), since=args.since, limit=args.limit)
    if args.command == "annual-eu":
        return esef.find(web, args.lei, issuer=_folder_name(web, args.lei),
                         as_package=args.package, since=args.since, limit=args.limit)
    if args.command == "annual-us":
        return edgar.find(web, args.cik or edgar.cik_of(web, args.ticker),
                          amendments=args.amendments, since=args.since, limit=args.limit)
    return website.find(web, args.url, issuer=args.issuer, doc_types=tuple(args.type),
                        since=args.since, pages=args.pages, limit=args.limit, report=_note)


def run(args) -> int:
    if args.command == "export":
        if not (Path(args.folder) / "index.sqlite").is_file():
            raise ValueError(f"no index.sqlite in the folder {args.folder!r}")
        with Library(args.folder) as library:
            print(f"{library.write_csv(args.output)} documents written to {args.output}")
        return 0
    with Web(args.contact) as web:
        return _ask(args, web)


def _ask(args, web: Web) -> int:
    if args.command == "lei":
        rows = gleif.search(web, args.name, args.limit)
        _table(rows, ("lei", "name", "country", "status"))
        _cut(rows, args.limit)
        return 0
    if args.command == "isins":
        print(*gleif.isins(web, args.lei), sep="\n")
        return 0
    if args.command == "bonds":
        rows = firds.find(web, args.lei, report=_note)
        _table(rows, firds.FIELDS, args.output)
        _note(f"{len(rows)} bonds")
        return 0

    args.since = args.since or ""
    documents = _search(args, web)
    _cut(documents, args.limit)
    if not args.download:
        _table([{"date": d.date, "type": d.doc_type, "issuer": d.issuer, "title": d.title,
                 "url": d.url} for d in documents], ("date", "type", "issuer", "title", "url"))
        _note(f"{len(documents)} documents found")
        return 0
    failed = 0
    with Library(args.folder) as library:
        for document in documents:
            try:
                file, new = library.add(web, document)
                print("new " if new else "have", file)
            except WebError as problem:
                failed += 1
                _note(f"failed: {problem}")
    _note(f"{len(documents)} documents found, {failed} failed")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except (WebError, ValueError, OSError, sqlite3.Error) as problem:
        _note(f"error: {problem}")
        return 2
    except KeyboardInterrupt:
        _note("stopped")
        return 130
