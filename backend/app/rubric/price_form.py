"""Is a line one the bidder has to quote? Its words stand on the page (``list_reader``); here its table is looked at. Rules only, no model.

A line is set aside only on positive proof that its table is something else: a heading with the columns of a parts list, a marks table, a payment plan,
a penalty table or a list of past orders, without a money column and without the title of a price form; or an amount the buyer has printed itself.
Whatever is not that plain stays a line to quote, and says ``no_price_column`` when no price column or title was seen for it."""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

_MONEY = re.compile(r"\b(?:amount|price|rates?|cost|charges?|fees?|INR|Rs|rupees|quot(?:e|ed|ation)|value|total|basic|GST|tax(?:es)?|discount|percentage|premium|rent(?:al)?|consideration|subscription|remuneration|billing|payable|tariff|year\s*-?\s*\d|(?:1st|2nd|3rd|\dth)\s+year)\b|₹|दर|राशि|मूल्य|लागत|कीमत", re.I)
_NO_MONEY = re.compile(r"\bremarks?\b|\b(?:order|contract|work|project|purchase)\s+(?:amount|value|cost)\b|%\s*(?:of|payable)\b|\bpayable\s*(?:in\s*)?\(?%|\b(?:refund|penalt\w*|treatment|forfeit\w*|deduction)\b|\btotal\s+(?:marks|score|quantity|qty|nos)\b", re.I)  # cells with a money word that are no column to quote
_OTHER = re.compile(r"\b(?:component|specifications?|v?CPU|RAM|make\b|model\b|criteria|criterion|marks|score|milestones?|deliverables?|event|breach|violation|penalt\w*|refund|(?:order|contract|work|purchase)\s+(?:amount|value|no|date)|name\s+of\s+(?:the\s+)?client|clients?)\b", re.I)
_TITLE = re.compile(r"\b(?:price|financial|commercial)\s+(?:bid|schedule|proposal|quot\w*|offer|format|bill|part|cover)\b|\bschedule\s+of\s+(?:prices?|rates?)\b|\brate\s+(?:card|schedule|contract)\b|\bcost\s+(?:break\s*-?\s*up|sheet|table)\b|\bquotation\b|वित्तीय|निविदा\s+मूल्य|मूल्य\s+बोली", re.I)
_SHORT_TITLE = re.compile(r"\bcost\b|\bquote\b", re.I)  # 'Part A: hosting cost'; in a longer line the word proves nothing
_PROSE = re.compile(r"\b(?:shall|will|should|may|must|is|are|was|has|have|opened)\b|[a-z]{4,}[.;]\s+\w", re.I)
_PRINTED = re.compile(r"\W*(?:\w{1,3}\s*:\s*)?(?:Rs\.?|INR|₹)\s*\d[\d,]*(?:\.\d+)?\s*(?:/-)?\s*(?:only)?\W*", re.I)  # a cell that holds an amount and nothing else
_KNOWN = re.compile(r"\b(?:qty|quantity|units?|uom|nos?|remarks?|specifications?|descriptions?|details?|items?|component|make|model|marks|score|criteri\w+|documents?|page|reference|complian\w*|version|type|dates?|days|weeks|months|timelines?|status|capacity|storage|name|yes)\b", re.I)
_TO_FILL = re.compile(r"\b(?:quoted?|offer(?:ed)?|bidder'?s?|percentage)\b", re.I)
_SERIAL = re.compile(r"\W*(?:s(?:r|l)?\.?\s*(?:no|n|#)\b|serial\b|sl\W*$|sr\W*$|क्र)|#$", re.I)
_ITEM = re.compile(r"\W*(\d{1,3}(?:\.\d+)*|[A-Za-z]|[ivx]{1,4})[.)]*(?:\s|$)")
PRICE, OTHER, UNSURE = "price", "other", "unsure"


def _flat(text: Any) -> str:
    return re.sub(r"[\W_]+", "", str(text or "")).lower()


def _all_cells(text: str) -> list[str]:
    """The page as the cells and lines of its tables."""
    return [c for x in re.split(r"\n|\|", re.sub(r"<[^>]+>", "\n", text)) if (c := re.sub(r"\s+", " ", x).strip())]


def _headers(pages: list[list[str]]) -> set[str]:
    """Lines printed on many pages of a file, the document's header: 'technical and financial proposal' on every page says nothing about a table. Where
    nearly every page with the line also has a table heading, it is the title or the heading of a long price form, and counts."""
    on: dict[str, list[bool]] = {}
    for cells in pages:
        table = any(_SERIAL.match(c) for c in cells)
        for x in {_flat(c) for c in cells} - {""}:
            on.setdefault(x, []).append(table)
    return {x for x, tables in on.items() if len(tables) >= max(4, 0.4 * len(pages)) and sum(tables) < 0.8 * len(tables)}


def _find(cells: list[str], text: str, start: int = 0) -> int | None:
    """The cell where the item starts, at or after ``start``, else anywhere."""
    want, joined, at = _flat(text), "", []
    for c in cells:
        at.append(len(joined))
        joined += _flat(c)
    i = joined.find(want, at[start] if start < len(at) else 0) if want else -1
    i = joined.find(want) if i < 0 and want else i
    return None if i < 0 else max(n for n, a in enumerate(at) if a <= i)


def _head(cells: list[str], item: int) -> int | None:
    return next((n for n in range(item, -1, -1) if _SERIAL.match(cells[n]) and len(cells[n].split()) <= 20), None)


def _title(cells: list[str]) -> bool:
    return any((_TITLE.search(c) and len(c.split()) <= 25 or _SHORT_TITLE.search(c) and len(c.split()) <= 8) and not _PROSE.search(c) for c in cells)


def _columns(cells: list[str], head: int, item: int) -> tuple[bool, bool]:
    """(a money column, a column of another kind) in the heading: the cells from the serial number to the first item."""
    names = [c for c in _names(cells, head, item) if len(c.split()) <= 20]
    return any(_MONEY.search(c) and not _NO_MONEY.search(c) for c in names), any(map(_OTHER.search, names))


def _names(cells: list[str], head: int, item: int) -> list[str]:
    """The heading of a table: the cells from its serial number to the first item."""
    end = next((n for n in range(head + 1, item + 1) if (m := _ITEM.match(cells[n])) and m.group(1) in ("1", "01", "A", "a", "i")), item)
    return cells[head:min(max(end, head + 1), head + 16)]


def _row(cells: list[str], item: int) -> list[str]:
    """The cells of the item's own row: up to the next item, a note or a sentence."""
    out = [cells[item]]
    for c in cells[item + 1:item + 17]:
        number = re.match(r"\W*\d", c) and not re.match(r"\W*\d+\s*(?:,|or\b|to\b|days?|months?|years?)", c, re.I)
        if re.match(r"\W*(?:notes?|total|example|e\.g)\b", c, re.I) or _PROSE.search(c) or number and len(out) > 1 and (len(c.split()) > 1 or _ITEM.fullmatch(c)):
            break
        out.append(c)
    return out


def _set_already(cells: list[str], head: int | None, item: int) -> bool:
    """The buyer printed every amount of the row itself ('Rs. 4,000' a day for a citizen's booking): no money column is left to fill, and nothing on
    the page asks for a quotation. An amount in a note, a penalty or an example beside the table proves nothing."""
    above = _names(cells, head, item) if head is not None else cells[max(0, item - 12):item]
    columns = sum(bool(_MONEY.search(c) and not _NO_MONEY.search(c) and not _PROSE.search(c) and len(c.split()) <= 12) for c in above)
    amounts = sum(bool(_PRINTED.fullmatch(c)) for c in _row(cells, item))
    return amounts >= max(1, columns) and not any(_TO_FILL.search(c) and not _PROSE.search(c) for c in cells)


def _empty_column(cells: list[str], head: int, item: int) -> bool:
    """The last column has a name nobody here knows, and the row has fewer cells than the heading: it may be the one to fill."""
    names = _names(cells, head, item)
    return len(names) > 2 and not _KNOWN.search(names[-1]) and not _NO_MONEY.search(names[-1]) and not _OTHER.search(names[-1]) and len(_row(cells, item)) < len(names) - 1


def _number(row: dict) -> int | None:
    m = re.match(r"\s*(\d{1,3})\b", str(row.get("item_no") or ""))
    return int(m.group(1)) if m else None


def split(rows: list[dict[str, Any]], pages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(lines to quote, lines of other tables). A table that runs on from the page before is what it was there."""
    files: dict[str, dict[int, list[str]]] = {}
    for p in pages:
        files.setdefault(p["file"], {})[p["page"]] = _all_cells(str(p.get("text") or ""))
    for of in files.values():
        gone = _headers(list(of.values()))
        for n, cells in of.items():
            of[n] = [c for c in cells if _flat(c) not in gone]
    kept, aside = [], []
    before: tuple[str, int, int | None, str] | None = None  # file, page, item number and verdict of the line before
    where, start = None, 0
    tables: dict[tuple, str] = {}  # one heading, one verdict: the first item decides
    for r in rows:
        place, n = (r["file"], r["page"]), _number(r)
        of = files.get(r["file"], {})
        cells, last = of.get(r["page"], []), of.get(r["page"] - 1, [])
        item = _find(cells, r["text"], start if place == where else 0)
        if item is None:  # its words run over the page break
            item = _find(cells + of.get(r["page"] + 1, []), r["text"])
            cells = cells + of.get(r["page"] + 1, [])
        where, start = place, item or 0
        head = _head(cells, item) if item is not None else None
        goes_on = before and before[0] == r["file"] and r["page"] - before[1] in (0, 1) and (n is None or before[2] is None or n > before[2] or n == before[2] and place[1] == before[1])
        if not _flat(r["text"]):
            verdict = OTHER  # a dash is no item
        elif item is None:
            verdict = UNSURE
        elif (*place, head) in tables and head is not None:
            verdict = tables[*place, head]
        elif head is not None:
            money, other = _columns(cells, head, item)
            titled = _title(cells[:head]) or _title(last)
            verdict = PRICE if money else OTHER if other and not titled else PRICE if titled and not other else UNSURE
            if verdict == OTHER:  # a last column of an unknown name that no row fills may be the one to quote
                spots = [i for x in rows if (x["file"], x["page"]) == place and (i := _find(cells, x["text"])) is not None and _head(cells, i) == head]
                verdict = UNSURE if spots and all(_empty_column(cells, head, i) for i in spots) else OTHER
        elif goes_on:
            verdict = before[3]
        elif _title(cells[:item]) or _title(last[-12:]):
            verdict = PRICE
        else:
            verdict = UNSURE
        if head is not None:
            tables.setdefault((*place, head), verdict)
        ran_on = head is None and goes_on and before[3] == PRICE
        before = (*place, n, verdict)  # what the table is; an amount printed in one row speaks for that row alone
        if item is not None and not ran_on and not _title(cells[:item]) and not _title(last) and _set_already(cells, head, item):
            verdict = OTHER
        if verdict == OTHER:
            aside.append(r)
        else:
            kept.append({**r, "no_price_column": True} if verdict == UNSURE else r)
    return kept, aside
