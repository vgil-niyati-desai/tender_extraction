"""Deterministic evidence: snap a model quote to exact page text (A) and expand a row to its whole clause (C).

snap_quote: the quote's normalised tokens are aligned to a page's tokens (a page and the next one, for rows that run
over a page break) by repeatedly taking the longest common token run (order-free, so a quote stitched across table
columns still aligns). Runs separated on the page by at most a few tokens are merged (a typo inside the quote does
not split the span). The result is at most 4 EXACT page substrings with file + page, accepted only when they cover
>= 90% of the quote's tokens.

clause_text: from the line that starts with the row's clause number to the line that starts with the next clause
number of the same level (across page breaks; tables inside the clause included), verbatim.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from .page_filter import is_template_form_page, is_toc_page
from .validate import Page, norm

THRESHOLD = 0.9
MAX_PIECES = 4
MERGE_GAP = 3  # page tokens between two runs that still makes one span
_TOK = re.compile(r"\S+-[ \t]*\n[ \t]*\S+|\S+")  # a word broken over a line with a hyphen is one token
_STOP = {"the", "of", "and", "to", "a", "in", "for", "or", "be", "by", "is", "on", "as", "with", "an", "at", "shall"}


def _ntok(t: str) -> str:
    t = norm(t)
    t = re.sub(r"^[^\w₹]+|[^\w%)]+$", "", t)
    return t


@dataclass
class _Tok:
    norm: str
    page: Page
    start: int
    end: int


_HTML = re.compile(r"<[^>]{1,40}>|&(?:gt|lt|amp|nbsp|quot|#\d+);")
_ENT = {"&gt;": ">", "&lt;": "<", "&amp;": "&", "&nbsp;": " ", "&quot;": '"'}


def _mask_html(text: str) -> str:
    """Tags -> spaces and entities -> their character padded to the same length, so offsets stay on the page text."""
    return _HTML.sub(lambda m: (_ENT.get(m.group(), " ") if m.group().startswith("&") else " ").ljust(len(m.group())), text)


def _page_tokens(p: Page, text: str) -> list[_Tok]:
    out = []
    text = _mask_html(text) if ("<" in text or "&" in text) else text
    for m in _TOK.finditer(text):
        n = _ntok(m.group())
        if n:
            out.append(_Tok(n, p, m.start(), m.end()))
    return out


def _quote_tokens(quote: str) -> list[str]:
    return [t for t in (_ntok(x) for x in _TOK.findall(norm(quote).replace("…", " ").replace("...", " "))) if t]


def _align(q: list[str], toks: list[_Tok]) -> tuple[float, list[tuple[int, int]]]:
    """Greedy order-free alignment: up to 8 longest common runs; returns coverage and page-token ranges."""
    page = [t.norm for t in toks]
    sm = SequenceMatcher(None, page, q, autojunk=False)
    intervals = [(0, len(q))]
    used_page: list[tuple[int, int]] = []
    covered = 0
    for _ in range(8):
        best = None
        for qa, qb in intervals:
            m = sm.find_longest_match(0, len(page), qa, qb)
            if m.size and (best is None or m.size > best[0].size):
                best = (m, qa, qb)
        if not best or best[0].size < min(3, len(q)):
            break
        m, qa, qb = best
        covered += m.size
        used_page.append((m.a, m.a + m.size))
        intervals.remove((qa, qb))
        intervals += [iv for iv in ((qa, m.b), (m.b + m.size, qb)) if iv[1] > iv[0]]
    return covered / max(1, len(q)), used_page


def snap_quote(quote: str, pages: list[Page]) -> dict[str, Any] | None:
    """{coverage, spans: [{file, page, text}]} for the best page (or page pair), or None below the threshold."""
    q = _quote_tokens(quote)
    if len(q) < 4:
        return None
    content = {t for t in q if t not in _STOP}
    real_pages = [p for p in pages if not is_toc_page(p.text) and not is_template_form_page(p.text)] or pages
    singles = [[p] for p in real_pages]
    pairs = [[p, pages[i + 1]] for i, p in enumerate(pages[:-1])
             if pages[i + 1].file == p.file and pages[i + 1].page == p.page + 1
             and not is_toc_page(p.text)]
    best = None
    for groups in (singles, pairs):  # one page when one page suffices; a page pair only for a page-break row
        for group in groups:
            for text_of in (lambda pg: pg.text, lambda pg: pg.sorted or ""):
                toks = [t for pg in group for t in _page_tokens(pg, text_of(pg))]
                if not toks:
                    continue
                words = {t.norm for t in toks}
                if len(content & words) < 0.6 * max(1, len(content)):  # cheap filter before alignment
                    continue
                cov, ranges = _align(q, toks)
                if cov >= THRESHOLD and (best is None or cov > best[0]):
                    best = (cov, toks, ranges, text_of)
        if best:
            break
    if not best:
        return None
    cov, toks, ranges, text_of = best
    ranges.sort()
    merged: list[list[int]] = []
    for a, b in ranges:
        if merged and a - merged[-1][1] <= MERGE_GAP and toks[a].page is toks[merged[-1][1] - 1].page:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    # a run that crosses the page break becomes two spans
    pieces: list[tuple[int, int]] = []
    for a, b in merged:
        start = a
        for k in range(a + 1, b):
            if toks[k].page is not toks[k - 1].page:
                pieces.append((start, k))
                start = k
        pieces.append((start, b))
    if len(pieces) > MAX_PIECES:
        pieces = sorted(sorted(pieces, key=lambda r: r[0] - r[1])[:MAX_PIECES])
        kept = sum(b - a for a, b in pieces)
        cov = min(cov, kept / len(q))
        if cov < THRESHOLD:
            return None
    spans = []
    for a, b in pieces:
        pg = toks[a].page
        spans.append({"file": pg.file, "page": pg.page, "text": text_of(pg)[toks[a].start:toks[b - 1].end]})
    return {"coverage": round(cov, 3), "spans": spans}


# ---------------------------------------------------------------- clause expansion (C)


def _label_re(label: str) -> re.Pattern:
    """A clause number at a line start. A plain number must stand alone (or end in '.' / ')'), so that a line
    such as '5 to 7 years = 7 marks' is not taken for clause 5; dotted and bracketed numbers may run into text."""
    core = label.strip("()")
    if re.fullmatch(r"\d{1,2}", label):
        return re.compile(rf"(?m)^[ \t]*{core}(?:[.)][ \t]|[.)]?[ \t]*$)")
    return re.compile(rf"(?m)^[ \t]*\(?{re.escape(core)}\)?[.)]?(?=\s|$)")


def next_label(label: str) -> str | None:
    s = re.sub(r"^(?:ITB|BDS|NIT|Clause|Cl\.?|Section)\s+", "", str(label or "").strip(), flags=re.I).rstrip(".")
    m = re.fullmatch(r"\((\d{1,2})\)", s)
    if m:
        return f"({int(m.group(1)) + 1})"
    m = re.fullmatch(r"((?:\d{1,2}\.){0,2})(\d{1,2})", s)
    if m:
        return f"{m.group(1)}{int(m.group(2)) + 1}"
    m = re.fullmatch(r"([A-Z]\.)(\d{1,2})", s)
    if m:
        return f"{m.group(1)}{int(m.group(2)) + 1}"
    m = re.fullmatch(r"(.*?)\(([a-y])\)", s)
    if m:
        return f"{m.group(1)}({chr(ord(m.group(2)) + 1)})"
    return None


def clause_text(label: str, spans: list[dict], pages: list[Page], max_chars: int = 8000) -> str | None:
    """Verbatim text from the clause's own number to the next number of the same level, around the located span."""
    nxt = next_label(label)
    if not spans or not nxt:
        return None
    first = spans[0]
    same = [p for p in pages if p.file == first["file"]]
    idx = next((i for i, p in enumerate(same) if p.page == first["page"]), None)
    if idx is None:
        return None
    window = same[max(0, idx - 1): idx + 4]
    text, offsets = "", {}
    for p in window:
        offsets[p.page] = len(text)
        text += p.text + "\n"
    span_pos = text.find(first["text"], offsets[first["page"]])
    if span_pos < 0:
        return None
    starts = [m.start() for m in _label_re(str(label).strip().rstrip(".")).finditer(text, max(0, span_pos - 3000),
                                                                                    span_pos + 1)]
    if not starts:
        return None
    start = starts[-1]
    after = span_pos + len(first["text"])
    end_m = _label_re(nxt).search(text, after)
    if not end_m:  # the table's last clause: it ends at the next section heading ("4.2 Technical ...")
        end_m = re.compile(r"(?m)^[ \t]*\d{1,2}(?:\.\d{1,2})+\.?[ \t]+[A-Z]").search(text, after)
    if not end_m or end_m.start() - start > max_chars:
        return None
    return text[start:end_m.start()].rstrip()


def exact_span(quote: str, pages: list[Page]) -> dict[str, Any] | None:
    """The exact page substring of a quote already found word for word (any whitespace / line breaks between words)."""
    words = [w for w in re.split(r"\s+", (quote or "").strip()) if w]
    if not words:
        return None
    pat = re.compile(r"\s+".join(re.escape(w) for w in words), re.I)
    for pg in pages:
        m = pat.search(pg.text)
        if m:
            return {"coverage": 1.0, "spans": [{"file": pg.file, "page": pg.page, "text": m.group(0)}]}
    return None


_NEXT_CLAUSE_BOUNDARY = re.compile(
    r"(?m)^[ \t]*(?:(?:ITB|GCC|SCC|BDS|NIT|Clause|Section|Annexure|Appendix|Form)\s*)?"
    r"(?:\d{1,2}(?:\.\d{1,2}){1,3}|\d{1,2}\.[ \t]+[A-Z]|[A-Z]\.\d{1,2})\b"
)


def local_clause_window(spans: list[dict], pages: list[Page], max_before: int = 180, max_after: int = 650) -> str | None:
    """Bounded local clause/paragraph around a located span when next_label() cannot bound the clause."""
    if not spans:
        return None
    first = spans[0]
    pg = next((p for p in pages if p.file == first["file"] and p.page == first["page"]), None)
    if pg is None or not pg.text:
        return None
    pos = pg.text.find(first["text"])
    if pos < 0:
        return None
    # Walk backward to nearest double-newline or clause start within max_before
    lo_bound = max(0, pos - max_before)
    prefix = pg.text[lo_bound:pos]
    bn = prefix.rfind("\n\n")
    start = lo_bound + bn + 2 if bn >= 0 else lo_bound
    # Walk forward to next numbered clause boundary within max_after
    after = pos + len(first["text"])
    hi_bound = min(len(pg.text), after + max_after)
    tail = pg.text[after:hi_bound]
    m_end = _NEXT_CLAUSE_BOUNDARY.search(tail, 15) if len(tail) > 15 else None
    bn_end = tail.find("\n\n", 15) if len(tail) > 15 else -1
    stops = [x for x in (m_end.start() if m_end else None, bn_end if bn_end >= 0 else None) if x is not None]
    end = after + min(stops) if stops else hi_bound
    out = pg.text[start:end].strip()
    return out if len(out) > len(first["text"]) + 20 else None
