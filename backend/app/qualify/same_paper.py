"""Is one paper filed twice (another scan, a photo, a cut-out of a larger file)?

Agreements with different clients share up to 98% of their words, so likeness of the words alone proves nothing. Two files
are the same paper when EVERY page of the shorter one (at most three are compared) has a page with nearly the same words
in the other, and the numbers on those pages (dates, references, telephone numbers) are the same: on the first page and
over all of them, at least three. A scan that is misread too badly is not recognised. Twin orders to two sister companies can
look the same: the count is then one too low, never one too high, and the row says so.
"""
from __future__ import annotations

import re

MAX_PAGES = 3
MIN_WORDS = 25
WORDS_ALIKE = 0.85
NUMBERS_ALIKE = 0.85
MIN_NUMBERS = 3

Page = tuple[frozenset[str], frozenset[str]]


def fingerprint(pages: dict[int, str]) -> list[Page]:
    out = []
    for _, text in sorted(pages.items()):
        words = frozenset(re.findall(r"[a-z]{4,}", (text or "").lower()))
        digits = (re.sub(r"\D", "", x) for x in re.findall(r"\d[\d,./-]*\d", text or ""))
        if len(words) >= MIN_WORDS:
            out.append((words, frozenset(d for d in digits if len(d) >= 4)))
    return out


def _numbers(page: Page, other: list[Page]) -> tuple[int, int] | None:
    """(numbers shared, numbers that could be shared) with the likest page of the other paper; None when none is alike."""
    got = [(len(page[1] & q[1]), -min(len(page[1]), len(q[1]))) for q in other
           if 2 * len(page[0] & q[0]) >= WORDS_ALIKE * (len(page[0]) + len(q[0]))]
    return (max(got)[0], -max(got)[1]) if got else None


def same(a: list[Page], b: list[Page]) -> bool:
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    got = [_numbers(p, long) for p in short[:MAX_PAGES]]
    if not got or any(g is None for g in got):
        return False
    shared, possible = sum(g[0] for g in got), sum(g[1] for g in got)
    return shared >= MIN_NUMBERS and shared >= NUMBERS_ALIKE * possible and got[0][0] >= NUMBERS_ALIKE * got[0][1]


def groups(prints: dict[str, list[Page]]) -> dict[str, str]:
    """{document id: the first id of the same paper}, only for papers that are filed more than once."""
    first: dict[str, str] = {}
    ids = sorted(prints)
    for n, i in enumerate(ids):
        for j in ids[:n]:
            if same(prints[i], prints[j]):
                first[i] = first.get(j, j)
                first.setdefault(first[i], first[i])
                break
    return first
