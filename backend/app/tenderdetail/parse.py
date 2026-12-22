"""Parsers for TenderDetail pages (pure functions over HTML; tested with saved fixtures, no network).

Search results: one card per tender (``a.view-tender[data-rownumber]``) with authority, live/closed badge,
location, TDR, title, tender ID, value, closing date and days left. The notice (``IndianTenderNotice``):
``notice-info-table`` label/value rows plus the documents table (file name, description, tenderfiles.com URL).
"""
from __future__ import annotations

import re
import urllib.parse
from pathlib import PurePosixPath
from typing import Any

from bs4 import BeautifulSoup, Tag

NOT_STATED = {"", "ref. document", "refer document", "na", "n/a", "-", "0", "nil"}
FILES_HOST = "tenderfiles.com"


def sq(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def stated(value: str | None) -> str | None:
    """None for TenderDetail's "Ref. Document" placeholders (the value is only in the tender document)."""
    value = sq(value)
    return None if value.casefold() in NOT_STATED else value


def _title_of(el: Tag | None) -> str:
    return sq(el.get_text(" ", strip=True)) if el is not None else ""


def parse_total(html: str) -> int:
    soup = BeautifulSoup(html, "html.parser")
    el = soup.find("input", id="totalCount")
    value = (el.get("value") or "").strip() if el else ""
    return int(value) if value.isdigit() else 0


def parse_search(html: str) -> dict[str, Any]:
    """{total, rows: [card...], controller, token} from a search results page."""
    soup = BeautifulSoup(html, "html.parser")
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for a in soup.select("a.view-tender[data-rownumber]"):
        rn = (a.get("data-rownumber") or "").strip()
        if not rn.isdigit() or rn in seen:
            continue
        box = a.find_parent("div", class_="d-md-flex") or a.find_parent(class_=re.compile(r"\bcard-body\b"))
        if box is None:
            continue
        seen.add(rn)
        rows.append(_card(box, int(rn)))
    total_el = soup.find("input", id="totalCount")
    total_raw = (total_el.get("value") or "").strip() if total_el else ""
    total = int(total_raw) if total_raw.isdigit() else len(rows)
    ctrl = soup.find("input", id="hdnControllerName")
    token = soup.find("input", {"name": "__RequestVerificationToken"})
    return {"total": total, "rows": rows,
            "controller": (ctrl.get("value") or "RegisterUser") if ctrl else "RegisterUser",
            "token": token.get("value", "") if token else ""}


def _card(box: Tag, row: int) -> dict[str, Any]:
    text = sq(box.get_text(" ", strip=True))
    tdr, title = "", ""
    for strong in box.find_all("strong"):
        m = re.search(r"TDR\s*:\s*(\d{5,})", strong.get_text(" ", strip=True))
        if m:
            tdr = m.group(1)
            title = _title_of(strong.find_next_sibling("span"))
            break
    if not tdr:
        m = re.search(r"(?:TDR\s*:\s*|#)(\d{6,})", text)
        tdr = m.group(1) if m else ""
    badge = box.find("span", class_="badge")
    status = _title_of(badge).casefold() if badge else ""
    tid = box.select_one(".tender-id-info span")
    days = _title_of(box.find("span", attrs={"title": "Days Left"}))
    location = _title_of(box.find("span", attrs={"title": "Tender Location"}))
    city, _, state = location.rpartition(",")
    return {
        "row": row,
        "tdr": tdr,
        "title": title,
        "authority": _title_of(box.find("span", class_="text-capitalize")),
        "status": status if status in {"live", "closed", "fresh"} else ("closed" if "closed" in text.casefold() else "live"),
        "location": location,
        "city": sq(city) if state else "",
        "state": sq(state) if state else location,
        "tender_id": _title_of(tid),
        "value": stated(_title_of(box.find("span", attrs={"title": "Tender Value"}))),
        "deadline": _title_of(box.find("span", attrs={"title": "Closing Date"})),
        "days_left": days,
    }


_NOTICE_FIELDS = {
    "tdr": "tdr", "tendering authority": "authority", "tender no": "tender_no", "tender id": "tender_id",
    "tender brief": "title", "city": "city", "state": "state", "document fees": "doc_fee", "emd": "emd",
    "tender value": "value", "tender type": "tender_type", "bidding type": "bidding_type",
    "tender category": "category", "competition type": "competition", "publish date": "publish_date",
    "last date of bid submission": "deadline", "tender opening date": "opening_date", "address": "address",
    "information source": "source_url",
}
_MONEY_FIELDS = ("doc_fee", "emd", "value")


def file_url(href: str) -> str | None:
    """The tenderfiles.com URL inside a DownloadDocument link (or the URL itself)."""
    href = (href or "").replace("&amp;", "&")
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
    candidate = (qs.get("filepath") or [href])[0]
    candidate = candidate.replace("\\", "/")
    parts = urllib.parse.urlparse(candidate)
    if parts.scheme != "https" or not (parts.hostname or "").endswith(FILES_HOST):
        return None
    return candidate


def safe_filename(name: str) -> str:
    base = PurePosixPath(name.replace("\\", "/")).name
    base = re.sub(r"[^A-Za-z0-9._()\- ]+", "_", base).strip(" .") or "file"
    return base[:150]


def parse_notice(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    out: dict[str, Any] = {v: "" for v in _NOTICE_FIELDS.values()}
    for table in soup.select("table.notice-info-table"):
        for tr in table.find_all("tr"):
            cells = tr.find_all("td", recursive=False)
            if len(cells) < 2:
                continue
            key = _NOTICE_FIELDS.get(sq(cells[0].get_text(" ")).casefold())
            if key and not out[key]:
                link = cells[1].find("a", href=True)
                out[key] = sq(link["href"]) if key == "source_url" and link else sq(cells[1].get_text(" "))
    for key in _MONEY_FIELDS:
        out[key] = stated(out[key])
    documents: list[dict[str, str]] = []
    seen: set[str] = set()
    for table in soup.find_all("table"):
        head = [sq(th.get_text(" ")).casefold() for th in table.find_all("th")]
        if "filename" not in head:
            continue
        for tr in table.select("tbody tr") or table.find_all("tr"):
            cells = tr.find_all("td")
            link = tr.find("a", href=True)
            url = file_url(link["href"]) if link else None
            if not url or url in seen or len(cells) < 2:
                continue
            seen.add(url)
            name = sq(cells[1].get_text(" ")) or urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get(
                "FileName", [PurePosixPath(urllib.parse.urlparse(url).path).name])[0]
            documents.append({"filename": safe_filename(name),
                              "description": sq(cells[2].get_text(" ")) if len(cells) > 2 else "", "url": url})
    if not documents:  # fallback: bare tenderfiles URLs anywhere in the page
        for raw in re.findall(r"https?://[^\s\"'<>]*tenderfiles\.com[^\s\"'<>]*", html, re.I):
            url = file_url(raw)
            if not url or url in seen:
                continue
            seen.add(url)
            fn = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get(
                "FileName", [PurePosixPath(urllib.parse.urlparse(url).path).name])[0]
            documents.append({"filename": safe_filename(fn), "description": "", "url": url})
    out["documents"] = documents
    return out
