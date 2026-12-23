"""Is one paper filed twice (another scan, a photo, a cut-out of a larger file)?

Agreements with different clients share up to 98% of their words, so likeness of the words alone proves nothing. Two files
are the same paper when EVERY page of the shorter one (at most three are compared) has a page with nearly the same words
in the other, and the numbers on those pages (dates, references, telephone numbers) are the same: on the first page and
over all of them, at least three. Then the two texts are laid side by side: where a number stands in the same place of both
and clearly differs (an order number, date or amount, not one misread digit), they are two papers from one template, for
example the orders of two sister companies. A scan that is misread too badly is not recognised.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

_TOKEN = re.compile(r"\d[\d,./-]*\d|\d|[a-z]+")
MAX_PAGES = 3
MIN_WORDS = 25
WORDS_ALIKE = 0.85
NUMBERS_ALIKE = 0.85
MIN_NUMBERS = 3

Page = tuple[frozenset[str], frozenset[str], tuple[str, ...]]


def fingerprint(pages: dict[int, str]) -> list[Page]:
    out = []
    for _, text in sorted(pages.items()):
        words = frozenset(re.findall(r"[a-z]{4,}", (text or "").lower()))
        digits = (re.sub(r"\D", "", x) for x in re.findall(r"\d[\d,./-]*\d", text or ""))
        if len(words) >= MIN_WORDS:
            out.append((words, frozenset(d for d in digits if len(d) >= 4), tuple(_TOKEN.findall((text or "").lower()))))
    return out


def _distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for n, x in enumerate(a, 1):
        last, row[0] = row[0], n
        for m, y in enumerate(b, 1):
            last, row[m] = row[m], min(row[m] + 1, row[m - 1] + 1, last + (x != y))
    return row[-1]


def clear_differences(a: Page, b: Page) -> list[tuple[str, str]]:
    """Numbers that stand in the same place of two alike pages and are different ones: at least two digits apart, and neither
    is anywhere on the other page. Shorter numbers are left out: a bid stamps its own page numbers on the papers in it."""
    ta, tb, out = a[2], b[2], []
    da, db = ({re.sub(r"\D", "", t) for t in x if t[0].isdigit()} for x in (ta, tb))
    for op, i1, i2, j1, j2 in SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
        if op != "replace":
            continue
        facing = list(zip(ta[i1:i2], tb[j1:j2]))
        if i2 - i1 != j2 - j1:  # words lost or added by a scan: only a single long number on each side can be faced
            long = [[t for t in part if t[0].isdigit() and len(re.sub(r"\D", "", t)) >= 5] for part in (ta[i1:i2], tb[j1:j2])]
            facing = [(long[0][0], long[1][0])] if len(long[0]) == len(long[1]) == 1 else []
        for x, y in facing:
            x, y = re.sub(r"\D", "", x), re.sub(r"\D", "", y)
            if min(len(x), len(y)) >= 4 and x not in db and y not in da and _distance(x, y) >= 2 and \
                    x not in y and y not in x and sorted(x) != sorted(y):  # a cut or swapped reading is the same number
                out.append((x, y))
    return out


def _match(page: Page, other: list[Page]) -> tuple[int, int, Page] | None:
    """(numbers shared, numbers that could be shared, page) of the likest page of the other paper; None when none is alike."""
    got = [(len(page[1] & q[1]), -min(len(page[1]), len(q[1])), n) for n, q in enumerate(other)
           if 2 * len(page[0] & q[0]) >= WORDS_ALIKE * (len(page[0]) + len(q[0]))]
    return (max(got)[0], -max(got)[1], other[max(got)[2]]) if got else None


def same(a: list[Page], b: list[Page]) -> bool:
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    got = [_match(p, long) for p in short[:MAX_PAGES]]
    if not got or any(g is None for g in got):
        return False
    shared, possible = sum(g[0] for g in got), sum(g[1] for g in got)
    if shared < MIN_NUMBERS or shared < NUMBERS_ALIKE * possible or got[0][0] < NUMBERS_ALIKE * got[0][1]:
        return False
    other = {d for p, g in zip(short, got) for d in clear_differences(p, g[2])}
    return not (len(other) >= 2 or any(min(len(x), len(y)) >= 5 for x, y in other))  # one short number may be misread


def records_differ(a: tuple[str, str] | None, b: tuple[str, str] | None) -> bool:
    """The PMS records give both papers a reference and a date of their own, and both differ clearly. One of them alone may be
    a slip of the person who typed it."""
    if not a or not b or not (a[0] and a[1] and b[0] and b[1]) or a[1][:10] == b[1][:10]:
        return False
    x, y = (re.sub(r"[^a-z0-9]", "", v.lower()) for v in (a[0], b[0]))
    return x not in y and y not in x and _distance(x, y) >= 3


def groups(prints: dict[str, list[Page]], records: dict[str, tuple[str, str]] | None = None) -> dict[str, str]:
    """{document id: the first id of the same paper}, only for papers that are filed more than once. ``records``: the
    (reference, date) of each paper in PMS."""
    records = records or {}
    first: dict[str, str] = {}
    ids = sorted(prints)
    for n, i in enumerate(ids):
        for j in ids[:n]:
            if same(prints[i], prints[j]) and not records_differ(records.get(i), records.get(j)):
                first[i] = first.get(j, j)
                first.setdefault(first[i], first[i])
                break
    return first
