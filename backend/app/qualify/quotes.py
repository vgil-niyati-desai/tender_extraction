"""Quote verification against PMS page text (the rubric pipeline's snap-to-source, reused unchanged).

A quote is verified when its normalised text is a substring of a page's normalised text, or when the rubric
pipeline's ``snap_quote`` aligns >= 90% of its tokens to one page (or a page pair). The verified quote is the exact
page text (``snap`` spans), and the page number is the page where it was found, whatever page the model claimed.
"""
from __future__ import annotations

import re
from typing import Any

from ..rubric.evidence import snap_quote
from ..rubric.validate import Page, norm
from . import garbled


def _pages(file_name: str, pages: dict[int, str]) -> list[Page]:
    return [Page(file=file_name, page=n, text=t, typed="", method="pms", role="rfp") for n, t in sorted(pages.items())]


def _loose(s: str) -> str:
    return re.sub(r"[^\w₹%./,-]+", " ", norm(s)).strip()


def verify_quote(quote: str, pages: dict[int, str], file_name: str = "", claimed_page: int | None = None,
                 allow_garbled: bool = False) -> dict[str, Any]:
    """{verified, page, text, coverage, method}. ``text`` is the exact page substring when verified. ``allow_garbled``: a
    quote the exact checks miss is tried against the page it names with garbled.match (method ``scan_garbled``); when a
    figure, name or negation of it is garbled there, ``unreadable`` names it and the quote stays unverified."""
    quote = (quote or "").strip()
    if not quote or not pages:
        return {"verified": False, "page": claimed_page, "text": quote, "coverage": 0.0, "method": "none"}
    order = sorted(pages, key=lambda n: (n != claimed_page, n))
    q = _loose(quote)
    if len(q) >= 6:
        for n in order:
            if q in _loose(pages[n]):
                exact = _exact_span(quote, pages[n])
                if allow_garbled and exact and garbled.cut_negation(exact, pages[n], quote):
                    continue  # the model's quote starts or stops right at a 'not' it leaves out
                return {"verified": True, "page": n, "text": exact or quote, "coverage": 1.0, "method": "substring"}
        # scanned pages: OCR often drops the space between words ('select oneMEITYempaneled'); the quote's own words,
        # in order, with nothing but missing / extra whitespace between them, are the same text
        if len(q) >= 25:
            for n in order:
                exact = _exact_span(quote, pages[n], whole_words=True)
                if exact and not (allow_garbled and garbled.cut_negation(exact, pages[n], quote)):
                    return {"verified": True, "page": n, "text": exact, "coverage": 1.0, "method": "substring_ocr"}
    snapped = snap_quote(quote, _pages(file_name, {n: pages[n] for n in order}))
    # an aligned quote may differ from the page in ordinary words only: a figure, name or negation that is not the page's
    # own makes it another statement
    joined = " … ".join(s["text"] for s in snapped["spans"]) if snapped else ""
    same = snapped and garbled.kept_exactly(quote, joined) and garbled.in_order(quote, joined)
    if same and garbled.word_by_word(quote, joined) and \
            not any(garbled.cut_negation(s["text"], pages[s["page"]], quote) for s in snapped["spans"]):
        spans = snapped["spans"]
        return {"verified": True, "page": spans[0]["page"], "text": joined,
                "coverage": snapped["coverage"], "method": "snap", "pages": sorted({s["page"] for s in spans})}
    if allow_garbled and claimed_page in pages:
        got = garbled.match(quote, pages[claimed_page])
        if got and got["ok"] and garbled.cut_negation(got["text"], pages[claimed_page], quote):
            got = None
        if got and got["ok"]:
            return {"verified": True, "page": claimed_page, "text": got["text"], "coverage": got["coverage"],
                    "method": "scan_garbled"}
        if got:
            return {"verified": False, "page": claimed_page, "text": quote, "coverage": 0.0, "method": "not_found",
                    "unreadable": got["unreadable"]}
    return {"verified": False, "page": claimed_page, "text": quote, "coverage": 0.0, "method": "not_found"}


def _exact_span(quote: str, text: str, whole_words: bool = False) -> str | None:
    """The page's own characters for a quote that matched after normalisation (whitespace-tolerant). With
    ``whole_words`` the span may not start or end inside a longer word ('one' is not the end of 'someone')."""
    words = [re.escape(w) for w in quote.split()]
    if not words:
        return None
    rx = r"\s*".join(words)
    if whole_words:
        rx = r"(?<![A-Za-z0-9])" + rx + r"(?![A-Za-z0-9])"
    m = re.search(rx, text, re.I)
    return text[m.start():m.end()] if m else None


def fragments_on_page(quote: str, page_text: str) -> bool:
    """A composite quote (fragments joined with ' … '): every fragment must be on the page (normalised)."""
    page = _loose(page_text)
    frags = [f for f in (_loose(x) for x in quote.split("…")) if f]
    return bool(frags) and all(f in page for f in frags)
