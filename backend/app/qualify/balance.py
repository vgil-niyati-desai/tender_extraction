"""Balance-sheet sections read with an arithmetic cross-check.

A scanned balance sheet often has one damaged figure. A section (current assets, current liabilities ...) can be read
twice: its printed sub-total, and the sum of its own lines. When the two agree, the figure is used as printed. When
they do not, or one of them cannot be read, neither is trusted alone: the reading is used only when the whole sheet
balances with it (shareholders' funds + liabilities = assets, every section taken from the same page) and no other
reading of that section balances as well. A figure that cannot be confirmed this way is not used.
"""
from __future__ import annotations

import re
from itertools import product
from typing import Any

# headings in the order of the sheet: equity and liabilities first, then assets
_HEADINGS = [
    ("equity", "L", re.compile(r"^\W*(?:\(?\d+\)?\W*)?share\s*holders?\W{0,3}s?\s*funds?\b", re.I)),
    ("non_current_liabilities", "L", re.compile(r"^\W*(?:\(?\d+\)?\W*)?non\W{0,3}current\s+liabilities\b", re.I)),
    ("current_liabilities", "L", re.compile(r"^\W*(?:\(?\d+\)?\W*)?current\s+liabilities\b", re.I)),
    ("non_current_assets", "A", re.compile(r"^\W*(?:\(?\d+\)?\W*)?non\W{0,3}current\s+assets\b", re.I)),
    ("current_assets", "A", re.compile(r"^\W*(?:\(?\d+\)?\W*)?current\s+assets\b", re.I)),
]
_SUBTOTAL = re.compile(r"^\W*sub\W{0,3}\s*total\b|^\W*total\s+(?:non\W{0,3})?(?:current\s+)?(?:assets|liabilities)\b", re.I)
_GRAND = re.compile(r"^\W*total\W+(?:equit|assets|liabilit)", re.I)
_MONEY = re.compile(r"\(?-?\d[\d,;]*(?:\.\d+)?\)?")
_WORD = re.compile(r"[A-Za-z]{3,}")
_NIL = re.compile(r"^[\s:.\-–—|~]*$")


def _amount(tok: str) -> float | None:
    neg = tok.startswith("(") and tok.endswith(")") or tok.startswith("-")
    digits = re.sub(r"[^\d.]", "", tok)
    try:
        return -float(digits) if neg else float(digits)
    except ValueError:
        return None


def _cells(line: str) -> list[float | None]:
    """The figures of a line; None for a cell that has digits but is no clean number ('B10.6')."""
    out: list[float | None] = []
    for cell in re.split(r"[|\[\]\s]+", line):
        cell = cell.strip(" ,;_:—–'‘’")
        if not re.search(r"\d", cell):
            continue
        m = _MONEY.fullmatch(cell)
        out.append(_amount(cell) if m else None)
    return out


def _sections(text: str) -> list[dict[str, Any]]:
    """Blocks between a heading / the previous sub-total and the next sub-total, each with its lines' figures."""
    blocks: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    pos = 0
    in_total = False
    for raw in text.splitlines(keepends=True):
        start, pos = pos, pos + len(raw)
        line = raw.strip()
        if not line:
            continue
        head = next(((k, side) for k, side, rx in _HEADINGS if rx.search(line)), None) if not _SUBTOTAL.search(line) else None
        if head:
            cur = {"key": head[0], "side": head[1], "start": start, "end": pos, "entries": [], "subtotal": [],
                   "closed": False}
            blocks.append(cur)
            in_total = False
            continue
        if cur is None:
            continue
        if _GRAND.search(line) and not re.search(r"current", line, re.I):
            cur, in_total = None, False
            continue
        if _SUBTOTAL.search(line):
            cur["end"], cur["closed"], in_total = pos, True, True
            cur["subtotal"] += _cells(re.sub(r"^\W*[A-Za-z\- ]+", " ", line))
            continue
        words = _WORD.search(re.sub(r"[|\[\]]", " ", line))
        if in_total and not words:
            cur["subtotal"] += _cells(line)
            cur["end"] = pos
            continue
        if in_total:  # lines after a sub-total and before the next heading: another block of the same side
            cur = {"key": cur["key"], "side": cur["side"], "start": start, "end": pos, "entries": [], "subtotal": [],
                   "closed": False, "more": True}
            blocks.append(cur)
            in_total = False
        cur["end"] = pos
        if words:
            label = re.split(r"\s{2,}|\||\[|\s(?=[\d(-][\d,;.]*(?:\s|$))", line, maxsplit=1)
            cur["entries"].append({"label": label[0].strip(), "cells": _cells(line[len(label[0]):])})
        elif cur["entries"] and not _NIL.match(line):
            cur["entries"][-1]["cells"] += _cells(line)
    return blocks


def _line_sum(block: dict[str, Any], col: int) -> float | None:
    """The sum of the block's lines in one column (0 = the current year); None when a cell is unreadable. The last
    two figures of a line are this year and last year; what stands before them is the note number."""
    total, used = 0.0, 0
    for e in block["entries"]:
        cells = e["cells"]
        if len(cells) < 2:
            continue  # a caption, a nil line, or a line with only its note number
        v = cells[-2:][col]
        if v is None:
            return None
        total += v
        used += 1
    return round(total, 2) if used else None


def _close(a: float, b: float, rel: float) -> bool:
    return abs(a - b) <= max(1.0, rel * max(abs(a), abs(b)))


def balance_sheet(text: str) -> dict[str, Any] | None:
    """{'current_assets': {...}, 'current_liabilities': {...}} for the current year of the balance sheet on this page:
    value, how ('printed' | 'lines' | 'printed, confirmed by the balance'), printed, lines, quote. None when either
    section cannot be read and confirmed."""
    blocks = [b for b in _sections(text) if b["entries"]]
    first = {k: next((b for b in blocks if b["key"] == k and not b.get("more")), None)
             for k in ("current_assets", "current_liabilities")}
    if not all(first.values()):
        return None
    for b in blocks:
        b["lines"] = _line_sum(b, 0)
        b["printed"] = b["subtotal"][0] if b["subtotal"] else None
        b["agrees"] = b["lines"] is not None and b["printed"] is not None and _close(b["lines"], b["printed"], 0.01)
        b["options"] = [b["printed"]] if b["agrees"] else [v for v in (b["lines"], b["printed"]) if v is not None]
    out: dict[str, Any] = {}
    if all(b["agrees"] for b in first.values()):
        out = {k: {"value": b["printed"], "how": "printed"} for k, b in first.items()}
    else:
        used = [b for b in blocks if b["options"]]
        if len(used) != len([b for b in blocks if any(len(e["cells"]) >= 2 for e in b["entries"]) or b["subtotal"]]):
            return None
        if not {"equity", "current_liabilities", "current_assets", "non_current_assets"} <= {b["key"] for b in used} or \
                len(used) > 9:
            return None
        found = set()
        for combo in product(*[b["options"] for b in used]):
            left = sum(v for v, b in zip(combo, used) if b["side"] == "L")
            right = sum(v for v, b in zip(combo, used) if b["side"] == "A")
            if left > 0 and _close(left, right, 0.0002):
                found.add(tuple(v for v, b in zip(combo, used) if b in first.values()))
        pairs = {(b["key"]) for b in used if b in first.values()}
        if not found or pairs != set(first):
            return None
        order = [b["key"] for b in used if b in first.values()]
        spread = [{f[i] for f in found} for i in range(2)]
        if any(max(s) - min(s) > max(1.0, 0.001 * max(map(abs, s))) for s in spread):
            return None  # two different readings both balance: not decided
        for i, key in enumerate(order):
            b, v = first[key], next(iter(found))[i]
            out[key] = {"value": v, "how": "printed" if b["agrees"] else "lines" if v == b["lines"] else
                        "printed, confirmed by the balance"}
    for key, b in first.items():
        out[key].update(printed=b["printed"], lines=b["lines"], quote=" ".join(text[b["start"]:b["end"]].split()))
    return out


def sheet_gap(text: str) -> float | None:
    """How far the sheet is from balancing with its sections as read (0 when it balances within rounding); None when
    a section cannot be read or the sheet has no equity / assets side to compare. A figure misread in a line AND in its
    sub-total alike still leaves this gap."""
    blocks = [b for b in _sections(text) if b["entries"] and (b["subtotal"] or _line_sum(b, 0) is not None)]
    if not {"equity", "current_liabilities", "non_current_assets", "current_assets"} <= {b["key"] for b in blocks}:
        return None
    side = {"L": 0.0, "A": 0.0}
    for b in blocks:
        printed, lines = (b["subtotal"][0] if b["subtotal"] else None), _line_sum(b, 0)
        v = printed if printed is not None else lines
        if v is None:
            return None
        side[b["side"]] += v
    gap = abs(side["L"] - side["A"])
    return 0.0 if _close(side["L"], side["A"], 0.0002) else round(gap, 2)
