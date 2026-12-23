"""Which pages of a long past-work document are read for a requirement.

The first pages name the parties and the work; the sentence that decides is often far behind them (a scope of work on
page 8, hosting duties on page 36). So the whole text is searched for the requirement's own words and the pages that hold
most of them, rarer words counting more, are read next to the first ones. For a row with a minimum value the pages that
state the contract's price are added. This only chooses what is read: every quote is still checked on its page.
"""
from __future__ import annotations

import math
import re
from typing import Any

FIRST, BEST, PRICE = 3, 5, 2
FULL_CHARS, MAX_REQUESTS = 60000, 4
_GENERIC = set("""the a an of and or in on for to with by from as at be is are any other its their this that these those such shall should
must will may have has had having been being which who minimum least during last years year month months one two three four five
bidder bidders agency firm company successfully successful india indian all each per more than not less client clients
government govt state central psu documents document support supporting relevant provide provided following applicable date bid
submission similar work works nature cost value order orders copy copies project projects contract contracts executed
completed completion certificate certificates proof purchase letter award experience under also only""".split())
_PROOF = re.compile(r"(?:work\s+orders?|purchase\s+orders?|completion|go-?\s*live)[^.]*?certificates?[^.]*", re.I)
_PRICE = re.compile(r"(?:contract|order|project|total|agreement)\s+(?:price|value|amount|cost)|grand\s+total|price\s+is|"
                    r"\bact\s+price", re.I)
_AMOUNT = re.compile(r"(?:Rs\.?|INR|₹)\s*[\d,]{6,}|\b\d{1,3}(?:,\d{2})+,\d{3}\b", re.I)


def terms(crit: dict[str, Any], text: str) -> list[tuple[str, float]]:
    """The requirement's own words (weight 1) and its longer search phrases (weight 2)."""
    words = [w for w in re.findall(r"[a-z][a-z&/\-]{2,}", _PROOF.sub(" ", text.lower())) if w not in _GENERIC]
    phrases = [str(k).lower() for k in crit.get("search_keywords") or [] if " " in str(k) and not re.search(r"\d", str(k))]
    return [(w, 1.0) for w in dict.fromkeys(words)] + [(p, 2.0) for p in dict.fromkeys(phrases)]


def _holds(term: str, page: str, page_joined: str) -> bool:
    stem = term[:-1] if len(term) > 5 and term.endswith("s") else term
    if re.search(rf"\b{re.escape(stem)}", page):
        return True
    joined = term.replace("-", "")
    # 'C-SOC' / 'CSOC', and words the scan ran together
    return (len(joined) >= 6 or "-" in term) and re.search(re.escape(joined) if len(joined) >= 6 else
                                                          rf"\b{re.escape(joined)}\b", page_joined) is not None


def held(names: list[str], text: str) -> set[str]:
    """Those of the words and phrases that a text states."""
    low = re.sub(r"\s+", " ", text.lower())
    joined = low.replace("-", "")
    return {n for n in names if _holds(n.lower(), low, joined)}


def choose(crit: dict[str, Any], text: str, pages: dict[int, str], value: bool = False) -> list[int]:
    """Page numbers to read, in order: the first ones, the best matches and, with ``value``, the price pages."""
    if len(pages) <= FIRST + BEST:
        return sorted(pages)
    low = {n: re.sub(r"\s+", " ", t.lower()) for n, t in pages.items()}
    joined = {n: t.replace("-", "") for n, t in low.items()}
    score = dict.fromkeys(pages, 0.0)
    for term, weight in terms(crit, text):
        hits = [n for n in pages if _holds(term, low[n], joined[n])]
        for n in hits:
            score[n] += weight * math.log(1 + len(pages) / len(hits))
    chosen = {n for n in pages if n <= FIRST}
    chosen |= set(sorted((n for n in pages if n not in chosen and score[n]), key=lambda n: (-score[n], n))[:BEST])
    if value:
        priced = [n for n in sorted(pages) if n not in chosen and _PRICE.search(pages[n]) and _AMOUNT.search(pages[n])]
        chosen |= set(priced[:PRICE])
    return sorted(chosen)


def whole_text(ctx: Any, doc_id: str) -> tuple[dict[str, Any], dict[int, str]]:
    """Every page of a document. The first request is the one the template check makes for every quoted document; a
    document longer than one answer is asked on from the first page left out."""
    about, got = ctx.doc(doc_id, pages=None, max_chars=FULL_CHARS)
    pages, available = dict(got), [int(n) for n in about.get("_pages_available") or []]
    for _ in range(MAX_REQUESTS - 1):
        left = [n for n in available if n not in pages]
        if not left:
            break
        more = ctx.doc(doc_id, pages=f"{left[0]}-{available[-1]}", max_chars=FULL_CHARS)[1]
        if not set(more) - set(pages):
            break
        pages.update(more)
    return about, pages
