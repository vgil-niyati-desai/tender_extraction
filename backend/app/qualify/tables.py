"""One reader for the yearly figures of a company paper (turnover, net worth, net profit): which year, which figure, in which unit and
currency, and what the figure is called there. A figure whose own label names something else (total assets, orders in hand, a group's
consolidated turnover) or a foreign currency is not returned as the thing asked."""
from __future__ import annotations

import re
from typing import Any

from .amounts import FOREIGN
from .periods import fy_label, fy_mentions

# what a column or a sentence can call a yearly figure; the longest / most special first
LABELS = [
    ("net_worth", r"net[\s-]*worth"),
    ("pbt", r"(?:net\s+)?profits?(?:\s*/?\s*\(?loss(?:es)?\)?)?\s+before\s+tax\w*|\bPBT\b"),
    ("profit", r"net\s+profits?(?:\s*/?\s*\(?loss(?:es)?\)?)?(?:\s+after\s+tax\w*)?|profits?(?:\s*/?\s*\(?loss(?:es)?\)?)?\s+after\s+tax\w*|\bPAT\b"),
    ("other", r"(?:gross|operating)\s+profits?|\bEBITDA?\b|total\s+assets?|(?:fixed|current)\s+assets?|(?:total|current)\s+liabilit\w+|order\s*book|orders?\s+(?:in\s+hand|booked|received)|"
              r"(?:unexecuted|bids?|tenders?)\s+\w+|paid[\s-]*up\s+capital|share\s+capital|reserves?|borrowings?|expen(?:ses|diture)|EMD|tax\s+paid|working\s+capital|solvency|exports?\s+turnover"),
    ("turnover", r"turn[\s-]?over|revenues?\s+from\s+operations?|gross\s+receipts|annual\s+revenues?"),
]
_LABEL = re.compile("|".join(f"(?P<{k}>{rx})" for k, rx in LABELS), re.I)
_INDIAN = r"\d{1,3}(?:,\d{2})*,\d{3}(?:\.\d+)?"
_NUMBER = r"(?:\(\s*)?-?(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?(?:\s*\))?"
_CELL = re.compile(rf"(?<![\w.,])(?:(?:INR|Rs|Re)\b\.?|₹)?\s*(?P<v>{_NUMBER})\s*(?:/\s*[-~=])?\s*(?P<u>crores?|crs?\b\.?|lakhs?|lacs?|millions?|mn\b)?(?![\w%])", re.I)
_YEAR_END = re.compile(r"(?:(?:FY|(?:financial\s+)?(?:year|period))\s*(?:ended|ending)\s*(?:on|as\s+(?:on|at))?\s*)?(?<![\d/.])31\s*(?:st|[°º%*])?\s*[-./ ]?\s*(?:March|Mar|0?3)\s*[-./ ,'’]*\s*(20\d{2})(?!\d)", re.I)
_UNIT = re.compile(r"(?:in|figures?|amounts?)\s+(?:₹\s*|Rs\.?\s*|INR\s*)?(?:in\s+)?(?P<a>crores?|cr\b|lakhs?|lacs?|millions?|mn\b|'?000s?'?|thousands?)|"
                   r"(?:₹|Rs\.?|INR)\s*\.?\s*(?P<b>crores?|cr\b|lakhs?|lacs?|millions?|mn\b)", re.I)
_MULT = {"cr": 1e7, "la": 1e5, "mi": 1e6, "mn": 1e6, "th": 1e3, "00": 1e3}
_DOUBT = re.compile(r"provisional|un-?\s?audited|projected|estimated|tentative", re.I)
_GROUP = re.compile(r"\bconsolidated\b|\bgroup(?:'s)?\s+(?:turnover|revenue|net\s*worth|profit)|\b(?:and|with|including)\s+its\s+(?:\w+\s+)?subsidiar", re.I)


def _mult(word: str) -> float:
    return _MULT[word.lower().strip("'")[:2]]


def _unit(text: str) -> tuple[float, str] | None:
    m = _UNIT.search(text)
    if not m:
        return None
    w = (m.group("a") or m.group("b"))
    return _mult(w), w.lower().strip("'")


def _kinds(text: str) -> list[tuple[str, int, int]]:
    return [(m.lastgroup, m.start(), m.end()) for m in _LABEL.finditer(text)]


def _years(flat: str) -> list[tuple[int, int, int]]:
    """[(first calendar year of the financial year, start, end)] of every year named: '2023-24', 'FY 23-24', 'Year ended 31.03.2024'."""
    out = [(s, a, b) for s, a, b, ay in fy_mentions(flat) if not ay]
    for m in _YEAR_END.finditer(flat):
        if not any(a < m.end() and m.start() < b for _, a, b in out):
            out.append((int(m.group(1)) - 1, m.start(), m.end()))
    return sorted(out, key=lambda x: x[1])


def _value(m: re.Match) -> float | None:
    raw = m.group("v").strip()
    digits = re.sub(r"[^\d.]", "", raw)
    try:
        v = float(digits)
    except ValueError:
        return None
    return -v if raw.startswith("(") and raw.endswith(")") or raw.lstrip("( ").startswith("-") else v


def _money(v: float, m: re.Match, unit: tuple[float, str] | None) -> float | None:
    """The cell in rupees; None when it is a bare small number with no unit stated anywhere (a serial number, a rate, a misread)."""
    if m.group("u"):
        return v * _mult(m.group("u"))
    if unit:
        return v * unit[0] if abs(v) < 1e7 or unit[0] == 1.0 else v  # a full rupee figure under a heading 'in lakhs' of another table
    return v if re.search(_INDIAN, m.group("v")) and abs(v) >= 1000 else None


def yearly(text: str, thing: str) -> list[dict[str, Any]]:
    """[{fy, amount (rupees, signed), quote, header_quote, unit, layout, doubt, group}] for ``thing`` ('turnover', 'net_worth', 'profit')."""
    flat = re.sub(r"[ \t]*\n[ \t]*", "\n", re.sub(r"[ \t]+", " ", text or ""))
    years = _years(flat)
    if not years:
        return []
    return _columns(flat, years, thing) or _rows(flat, years, thing) or (_own_funds(flat, years) if thing == "net_worth" else [])


_FUNDS = [("capital", re.compile(r"\b(?:equity\s+)?share\s+capital\b", re.I)), ("reserves", re.compile(r"\breserves?\s*(?:and|&)\s*surplus\b|\bother\s+equity\b", re.I))]


def _own_funds(flat: str, years: list) -> list[dict[str, Any]]:
    """Net worth from an audited balance sheet that does not print the word: share capital plus reserves and surplus of the same year.
    Each figure keeps its own row as quote; revaluation reserves are not taken out, so ``computed`` says that it is a sum."""
    if not re.search(r"balance\s+sheet", flat, re.I) or not re.search(r"shareholders?\W{0,3}\s*funds|equity\s+and\s+liabilit", flat, re.I):
        return []
    rows = [{r["fy"]: r for r in _columns(flat, years, "net_worth", rx)} for _, rx in _FUNDS]
    if not all(rows):
        return []
    return [{**c, "amount": c["amount"] + rows[1][fy]["amount"], "quote": c["quote"], "more_quotes": [rows[1][fy]["quote"]], "layout": "balance_sheet", "computed": "share capital plus reserves and surplus of the audited balance sheet"}
            for fy, c in rows[0].items() if fy in rows[1]]


def _flags(flat: str, fy: int, line: str, near: str) -> dict[str, Any]:
    doubt = None
    for m in _DOUBT.finditer(flat):
        s = flat.rfind("\n", 0, m.start()) + 1
        e = flat.find("\n", m.end())
        said = flat[s:e if e >= 0 else len(flat)]
        if re.search(r"\b(?:not|no|nor)\b[^\n]{0,12}$", flat[s:m.start()], re.I):
            continue
        named = {y for y, _, _ in _years(said)}
        if fy in named or m.group(0) in line or not named and (said.strip().startswith(("*", "Note", "#")) or m.start() < flat.find(line) and flat.find(line) - m.start() < 250):
            doubt = " ".join(said.split())[:160]
            break
    return {"doubt": doubt, "group": bool(_GROUP.search(near))}


def _head(flat: str, start: int) -> str:
    """The words that introduce a table: at most 600 characters before it."""
    return flat[max(0, start - 600):start]


def _columns(flat: str, years: list, thing: str, label: re.Pattern | None = None) -> list[dict[str, Any]]:
    """Years as column headers, then a labelled row with one figure per year."""
    header: list = []
    for y in years:  # the first run of two or more years with nothing but punctuation between them
        if header and re.fullmatch(r"[\s|:,]*(?:(?:Year|FY|and|&|\([^()\n]{0,25}\))[\s|:]*)?", flat[header[-1][2]:y[1]], re.I):
            header.append(y)
        elif len(header) < 2:
            header = [y]
    starts = [h[0] for h in header]
    if len(header) < 2 or len(set(starts)) != len(starts):
        return []
    top, tail = flat[max(0, header[0][1] - 300):header[0][1]], flat[header[-1][2]:]
    for lm in (label or _LABEL).finditer(tail):
        if not label and lm.lastgroup != thing:
            continue
        line_start = tail.rfind("\n", 0, lm.start()) + 1
        if re.search(r"\d{3}|average", tail[line_start:lm.start()], re.I) or re.match(r"\s*(?:\(?average|as\s+(?:on|at))", tail[lm.end():], re.I):
            continue
        bracket = re.match(r"\s*[\[(][^\])\n]{0,25}[\])]", tail[lm.end():])  # 'Net Worth [= 1 - 3]'
        at = lm.end() + (bracket.end() if bracket and not re.search(r"\d,\d", bracket.group(0)) else 0)
        after, cells, pos = tail[at:at + 60 + 40 * len(starts)], [], None
        for c in _CELL.finditer(after):
            gap = after[pos if pos is not None else 0:c.start()]
            if pos is None and (len(gap) > 45 or gap.count("\n") > 1 or _LABEL.search(gap)) or pos is not None and not re.fullmatch(r"[\s|/\-~=]*", gap):
                break
            cells.append(c)
            pos = c.end()
            if len(cells) > len(starts):
                break
        note = bool(cells) and re.fullmatch(r"\d{1,2}(?:\.\d{1,2})?", cells[0].group("v").strip()) and any("," in c.group("v") for c in cells[1:3])
        cells = cells[1:] if note else cells[:len(starts)]  # the number of the note stands before the figures of a statement
        if len(cells) != len(starts):
            continue
        near = top + flat[header[0][1]:header[-1][2]] + tail[line_start:at + cells[0].start()]
        unit = _unit(tail[line_start:at + cells[0].start()]) or _unit(top + tail[:line_start][:60]) or _one_unit(flat)
        if _foreign(near):
            continue
        amounts = [_money(v, c, unit) if (v := _value(c)) is not None else None for c in cells]
        if None in amounts or thing == "turnover" and min(amounts) < 1000:
            continue
        quote = tail[lm.start():at + cells[-1].end()].strip()
        return [{"fy": fy_label(s), "amount": a, "quote": quote, "header_quote": flat[header[0][1]:header[-1][2]], "unit": unit[1] if unit else "rupees", "layout": "columns",
                 "printed": c.group("v").strip(), **_flags(flat, s, quote, near)} for s, a, c in zip(starts, amounts, cells)]
    return []


def _one_unit(flat: str) -> tuple[float, str] | None:
    """The unit a page states elsewhere, when it states only one."""
    units = {_unit(m.group(0)) for m in _UNIT.finditer(flat)}
    return units.pop() if len(units) == 1 else None


def _foreign(near: str) -> bool:
    return bool(re.search(FOREIGN, near, re.I)) and not re.search(r"\bINR\b|\bRs\b|₹|rupees", near, re.I)


_GAP = re.compile(r"(?:[\s|:\-–/.,]|INR\b|Rs\b|₹|is\b|was\b|of\b|amount\w*\b|=)*", re.I)


def _rows(flat: str, years: list, thing: str) -> list[dict[str, Any]]:
    """One row per year: '2022-2023 | INR | - | 58,48,39,949/-', 'Year ended 31.03.2024 | 58,00,00,000', 'F.Y. 2023-24 : Rs. 58 Cr'."""
    rows = []
    for i, (s, a, b) in enumerate(years):
        stop = years[i + 1][1] if i + 1 < len(years) else len(flat)
        rest = flat[b:min(stop, b + 200)]
        cells, pos = [], 0
        for c in _CELL.finditer(rest):
            if not _GAP.fullmatch(rest[pos:c.start()]):
                break
            cells.append(c)
            pos = c.end()
        if cells:
            rows.append((s, a, b, cells, rest))
    if not rows:
        return []
    head = _head(flat, rows[0][1])
    named = _kinds(head)
    if not named:
        return []
    # the column headings: the labels after the last sentence end or, when the heading names no thing, the sentence that introduces the table
    cut = max([m.end() for m in re.finditer(r"[.:–](?=\s*\n)|\bunder\b|\bfollow\w*\b", head)] or [0])
    columns = [k for k in named if k[1] >= cut]
    width = max(len(r[3]) for r in rows)
    columns = columns[-width:] if len(columns) > width > 1 else columns  # the title names the figure once more before the headings
    if len(columns) >= 2 and len({c[0] for c in columns}) >= 2 and width >= len(columns):
        place = next((i for i, c in enumerate(columns) if c[0] == thing), None)
        if place is None:
            return []
        label = columns[place]
        col_text = head[label[1]:columns[place + 1][1] if place + 1 < len(columns) else len(head)]
    else:
        label = (columns or named)[-1]
        place, col_text = 0, head[label[1]:]
        if label[0] != thing:
            return []
    if _foreign(head[label[1]:]) and _foreign(head[max(0, label[1] - 120):]):
        return []
    unit = _unit(col_text) or _unit(head[max(0, label[1] - 60):]) or _one_unit(flat)
    out, seen = [], set()
    for s, a, b, cells, rest in rows:
        if s in seen or place >= len(cells):
            continue
        v = _value(cells[place])
        if place == 0 and unit is None and len(cells) > 1:  # a serial number or a stray digit before the figure
            place_cell = next((c for c in cells if re.search(_INDIAN, c.group("v"))), cells[0])
        else:
            place_cell = cells[place]
        v = _value(place_cell)
        amount = _money(v, place_cell, unit) if v is not None else None
        if amount is None:
            continue
        seen.add(s)
        quote = flat[a:b + place_cell.end()].strip()
        out.append({"fy": fy_label(s), "amount": amount, "quote": quote, "header_quote": " ".join(head[label[1]:].split())[:200] and head[label[1]:label[2]], "unit": unit[1] if unit else "rupees",
                    "layout": "rows", "printed": place_cell.group("v").strip(), **_flags(flat, s, quote, head)})
    return out
