"""GLEIF, the public register of legal entity identifiers (LEI). No documents, only identity."""
from __future__ import annotations

from ..model import check_lei
from ..web import Web

API = "https://api.gleif.org/api/v1"


def _all(web: Web, address: str, limit: int | None, **query) -> list[dict]:
    """The entries of all pages, up to `limit`."""
    found: list[dict] = []
    page = last = 1
    while page <= last and (limit is None or len(found) < limit):
        answer = web.json(API + address, {**query, "page[number]": page, "page[size]": min(limit or 200, 200)})
        found += answer.get("data") or []
        last = ((answer.get("meta") or {}).get("pagination") or {}).get("lastPage") or 1
        page += 1
    return found[:limit]


def search(web: Web, name: str, limit: int = 20) -> list[dict]:
    """Legal entities whose name contains the words. Names are not unique: choose the LEI yourself."""
    found = []
    for record in _all(web, "/lei-records", limit, **{"filter[entity.legalName]": name}):
        attributes = record["attributes"]
        entity = attributes["entity"]
        found.append({"lei": attributes["lei"], "name": entity["legalName"]["name"],
                      "country": (entity.get("legalAddress") or {}).get("country") or "",
                      "status": entity.get("status") or ""})
    return found


def legal_name(web: Web, lei: str) -> str:
    record = web.json(f"{API}/lei-records/{check_lei(lei)}")
    return record["data"]["attributes"]["entity"]["legalName"]["name"]


def isins(web: Web, lei: str, limit: int | None = None) -> list[str]:
    """ISINs that national numbering agencies have reported for this LEI. Not always complete."""
    return [item["attributes"]["isin"] for item in _all(web, f"/lei-records/{check_lei(lei)}/isins", limit)]
