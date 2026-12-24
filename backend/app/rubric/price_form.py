"""Is a line one the bidder has to quote? Its words stand on the page (``list_reader``); here its table must also ask for money.

A technical bill of material ('Component | Specification | vCPU | Qty | Remarks') or a scope list is printed too, and is no price form. A line of such
a table is set aside, named with its page, and not shown as a line to quote. Rules only, no model."""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

_MONEY = re.compile(r"\b(?:amount|price|rates?|cost|charges?|INR|Rs|rupees|quote[ds]?)\b|₹", re.I)
_TITLE = re.compile(r"\b(?:price|financial|commercial)\s+(?:bid|schedule|proposal|quot\w*|offer|format|bill)\b|\brate\s+card\b|\bcost\s+(?:break\s*-?\s*up|sheet|table)\b|\bcost\b|\bquote\b", re.I)
_PRINTED = re.compile(r"(?:\bRs\.?|\bINR|₹)\s*\d[\d,]+", re.I)
_SERIAL = re.compile(r"\W*(?:s(?:r|l)?\.?\s*(?:no|n|#)\b|serial\b|s\.?\s*no\b|sl\W*$|sr\W*$)", re.I)
_ITEM = re.compile(r"\W*(\d{1,3}(?:\.\d+)*|[A-Za-z]|[ivx]{1,4})[.)]*(?:\s|$)")


def _cells(text: str, running: set[str]) -> list[str]:
    """The page as the cells and lines of its tables, without the lines printed on every page."""
    plain = re.sub(r"<[^>]+>", "\n", text)
    return [c for x in re.split(r"\n|\|", plain) if (c := re.sub(r"\s+", " ", x).strip()) and _flat(c) not in running]


def _flat(text: Any) -> str:
    return re.sub(r"\W+", "", str(text or "")).lower()


def _label(cell: str) -> bool:
    """A column's or a table's name that speaks of money, not a sentence and not an amount that is printed already."""
    return len(cell.split()) <= 9 and bool(_MONEY.search(cell)) and not re.search(r"\d{3}|[.;:]\s+\w|[.;]$(?<!Rs\.)", cell)


def _running(pages: list[dict]) -> dict[str, set[str]]:
    """Per file the lines that stand on many of its pages: a header that names the 'financial proposal' says nothing about a table."""
    out = {}
    for f in {p["file"] for p in pages}:
        texts = [{_flat(x) for x in str(p.get("text") or "").split("\n")} for p in pages if p["file"] == f]
        out[f] = {x for x, n in Counter(x for t in texts for x in t if x).items() if n >= max(4, 0.4 * len(texts))}
    return out


def _find(cells: list[str], text: str, start: int) -> int | None:
    """The cell where the item starts, at or after ``start``, else anywhere."""
    want = _flat(text)
    flat = [_flat(c) for c in cells]
    joined, at = "", []
    for n, c in enumerate(flat):
        at.append(len(joined))
        joined += c
    begin = at[start] if start < len(at) else 0
    i = joined.find(want, begin) if want else -1
    i = joined.find(want) if i < 0 and want else i
    return None if i < 0 else max(n for n, a in enumerate(at) if a <= i)


def _head(cells: list[str], item: int) -> int | None:
    return next((n for n in range(item, -1, -1) if _SERIAL.match(cells[n]) and len(cells[n].split()) <= 20), None)


def _asks_money(cells: list[str], head: int, item: int) -> bool:
    """A money column among the headings, or a title just above them that says so."""
    end = next((n for n in range(head + 1, item + 1) if (m := _ITEM.match(cells[n])) and m.group(1) in ("1", "01", "A", "a", "i")), item)
    return bool(_MONEY.search(cells[head])) or any(map(_label, cells[head:max(end, head + 1)])) or any(_TITLE.search(c) and len(c.split()) <= 12 for c in cells[max(0, head - 6):head])


def _opened_before(cells: list[str]) -> bool:
    """The page before ends with the heading of a price form whose first line stands on this page."""
    head = _head(cells, len(cells) - 1) if cells else None
    return head is not None and _asks_money(cells, head, len(cells) - 1) or any(_TITLE.search(c) and len(c.split()) <= 12 for c in cells[-8:])


def _set_already(cells: list[str], item: int) -> bool:
    """The buyer printed the amount itself ('Rs. 4,000' a day for a citizen's booking), on a page that names no bid or quotation."""
    row = []
    for c in cells[item + 1:item + 17]:
        if _ITEM.match(c) and not _PRINTED.search(c) and len(c.split()) > 1 and row and re.match(r"\W*\d", c) and not re.match(r"\W*\d+\s*(?:or|days?|months?|years?)\b", c, re.I):
            break
        row.append(c)
    return any(map(_PRINTED.search, row)) and not any(_TITLE.search(c) and len(c.split()) <= 12 for c in cells)


def _number(row: dict) -> int | None:
    m = re.match(r"\s*(\d{1,3})\b", str(row.get("item_no") or ""))
    return int(m.group(1)) if m else None


def split(rows: list[dict[str, Any]], pages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(lines to quote, lines of other tables). A table that runs on from the page before is what it was there."""
    running, cells_of = _running(pages), {}
    for p in pages:
        cells_of[p["file"], p["page"]] = _cells(str(p.get("text") or ""), running[p["file"]])
    kept, aside = [], []
    before: tuple[tuple[str, int], int | None, bool] | None = None  # place, item number and verdict of the line before
    where, start = None, 0
    for r in rows:
        place = r["file"], r["page"]
        cells = cells_of.get(place, [])
        start = start if place == where else 0
        item = _find(cells, r["text"], start)
        where, start = place, (item or 0)
        head = _head(cells, item) if item is not None else None
        n = _number(r)
        if item is None:
            ok = False
        elif head is not None:
            ok = _asks_money(cells, head, item)
        elif before and before[0][0] == place[0] and place[1] - before[0][1] in (0, 1) and (n is None or before[1] is None or n >= before[1]):
            ok = before[2]
        else:
            ok = any(map(_label, cells[:item + 1])) or any(_TITLE.search(c) and len(c.split()) <= 12 for c in cells[:item]) \
                or _opened_before(cells_of.get((place[0], place[1] - 1), []))
        ok = ok and not _set_already(cells, item)
        before = place, n, ok
        (kept if ok else aside).append(r)
    return kept, aside
