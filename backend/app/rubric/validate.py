"""Deterministic validation of an extracted rubric against the page texts. No model checks itself.

a. Evidence: each PQ/TQ row's ``source_quote`` (or requirement / description) must be found word for word in the
   page texts (whitespace, bullets incl. private-use glyphs, PDF line-break hyphens normalised; a row may run over
   a page break - the bake-off scorer's ``verbatim()``). The row's page is set from where the text was found; a
   different model citation is kept as ``page_cited_by_model`` with a warning. Text not found: flagged for review.
b. Numbers: thresholds, numeric_rule values, max_marks and slab marks / bounds must appear in the row's source
   text or the table it sits in (the matched page and the page after it).
c. Completeness: ``normalise.rubric_problem`` (iTES).
d. Method consistency: ``normalise.normalise`` clears weights / formula / normalisation for L1 / RFQ; here the
   stated method is also checked against the tender's own wording.
e. Amendments: every change's "before" must be found in the base text (or an earlier amendment) and its "after"
   in the cited amendment; the submission / opening dates each amendment sets are read from its text and every
   step must appear in ``corrigenda_changes``; the final dates must equal the latest amendment's.
f. Contradictions: number words vs digits ("seventy (75)", "INR 10,000/- (Rupees Ten Thousand only)") are added
   to ``ambiguities``; model text that rewrites such wording ("seventy-five (75)") is a warning.
g. Key dates: the original submission date must sit on a last-date / deadline / due-date line of the base text.
Dates and values are never rewritten by this module except page references; every finding is a warning.
"""
from __future__ import annotations

import re
import time
from collections import Counter
from dataclasses import dataclass, field
from .page_filter import is_template_form_page, is_toc_page
from datetime import date
from typing import Any, Iterable

from .normalise import num, rubric_problem, tq_groups
from .page_reader import UNCONF

# ---------------------------------------------------------------- text normalisation (score.py ``norm``)


_TAG = re.compile(r"<[^>]{1,40}>")


def norm(s: Any) -> str:
    s = str(s or "").replace(UNCONF, "")
    if "<" in s or "&" in s:  # OCR readers write tables as HTML: <td>...</td>, &gt;
        import html as _html

        s = _html.unescape(_TAG.sub(" ", s))
    s = s.lower()
    s = (s.replace("–", "-").replace("—", "-").replace("’", "'").replace("‘", "'")
         .replace("“", '"').replace("”", '"').replace(" ", " "))
    s = re.sub("[●•▪■‣⁃-]", " ", s)  # bullets, incl. private-use glyphs
    s = re.sub(r"\s+", " ", s).strip()
    return re.sub(r"(?<=[a-z])- (?=[a-z])", "-", s)  # PDF line-break hyphen: "e- governance" == "e-governance"


def relax(s: Any) -> str:
    """``norm`` plus: punctuation at a word boundary is ignored (cells joined with '. ' or '; ' by the model).
    Punctuation inside a token (2.5, 2022-23, BE/B.Tech, 15,00,000) is kept, so the words must still match."""
    t = re.sub(r"[.,;:!?]+(?=\s|$)|(?<=\s)[.,;:!?]+", " ", norm(s))
    return re.sub(r"\s+", " ", t).strip()


def nodigsep(s: Any) -> str:
    return re.sub(r"(?<=\d)[,\s](?=\d)", "", norm(s))


# ---------------------------------------------------------------- page store


@dataclass
class Page:
    file: str
    page: int
    text: str
    typed: str
    method: str
    role: str  # "rfp" | "amendment"
    unconfirmed: list[str] = field(default_factory=list)
    sorted: str = ""  # reading-order text layer (PyMuPDF sort=True), typed pages only
    doc_role: str = ""  # C2: the file's role (amendment / prebid_replies / extension / notice / annexure_price_form)
    _n: str = ""
    _r: str = ""

    @property
    def n(self) -> str:
        if not self._n:
            self._n = norm(self.text)
        return self._n

    @property
    def r(self) -> str:
        if not self._r:
            self._r = relax(self.text)
        return self._r


class Sources:
    def __init__(self, base: list[dict], amendments: list[tuple[str, list[dict]]]):
        self.base = [self._page(p, "rfp") for p in base]
        self.amendments = [(name, [self._page(p, "amendment") for p in pages]) for name, pages in amendments]
        self.multi_file = len({p.file for p in self.base}) > 1

    @staticmethod
    def _page(p: dict, role: str) -> Page:
        return Page(p.get("file", ""), int(p.get("page") or 0), p.get("text") or "", p.get("typed") or "",
                    p.get("method") or "digital", role, list(p.get("unconfirmed") or []), p.get("sorted") or "",
                    p.get("doc_role") or "")

    def base_text(self) -> str:
        return "\n".join(p.text for p in self.base)

    def amendment_text(self, name: str) -> str:
        for n, pages in self.amendments:
            if n == name:
                return "\n".join(p.text for p in pages)
        return ""

    def label(self, pages: list[Page]) -> str:
        if not pages:
            return ""
        nums = sorted({p.page for p in pages})
        ref = f"p.{nums[0]}" if len(nums) == 1 else f"p.{nums[0]}-{nums[-1]}"
        return f"{pages[0].file} {ref}" if self.multi_file else ref


def pages_of(ref: Any) -> set[int]:
    """Page numbers in a model citation: 'p.11', 'pp. 10-11', 'Page 12, 13'."""
    s = str(ref or "")
    s = re.sub(r"(?i)\b(?:fy|form)[\s-]*\d+", " ", s)
    nums = [int(n) for n in re.findall(r"\d+", s)]
    m = re.search(r"(\d+)\s*[-–]\s*(\d+)", s)
    if m and int(m.group(1)) <= int(m.group(2)) <= int(m.group(1)) + 20:
        return set(range(int(m.group(1)), int(m.group(2)) + 1))
    return set(nums)


# ---------------------------------------------------------------- (a) word-for-word evidence


def _longest_prefix_in(t: str, hay: str, lo: int = 12) -> int:
    """Longest prefix of t (>= lo chars) contained in hay; prefix containment is monotonic, so binary search."""
    if len(t) < lo or t[:lo] not in hay:
        return 0
    a, b = lo, len(t)
    while a < b:
        mid = (a + b + 1) // 2
        if t[:mid] in hay:
            a = mid
        else:
            b = mid - 1
    return a


def find_text(text: str, pages: list[Page], relaxed: bool = False) -> list[list[Page]]:
    """Every place the text appears word for word: one page, or the end of one page and the start of the next.
    ``relaxed`` also ignores punctuation at word boundaries (see ``relax``)."""
    t = norm(text)
    if len(t) < 12:
        return []
    segments = [s.strip() for s in re.split(r"\s*(?:\.\.\.|…)\s*", t) if s.strip()]
    if len(segments) > 1:  # a quote shortened with "..." counts only if every part (12+ chars) is on the same page(s)
        if any(len(s) < 12 for s in segments):
            return []
        hits = None
        for s in segments:
            locs = {tuple((p.file, p.page) for p in loc) for loc in find_text(s, pages, relaxed)}
            flat = {k for loc in locs for k in loc}
            hits = flat if hits is None else hits & flat
        by_key = {(p.file, p.page): p for p in pages}
        return [[by_key[k]] for k in sorted(hits or [])]
    if relaxed:
        t = relax(t)

    def hay(p: Page) -> str:
        return p.r if relaxed else p.n

    out: list[list[Page]] = []
    for p in pages:
        if t in hay(p):
            out.append([p])
    if out:
        return out
    for a, b in zip(pages, pages[1:]):
        if a.file != b.file or b.page != a.page + 1:
            continue
        i = _longest_prefix_in(t, hay(a))
        if i and i < len(t) and len(t[i:].strip()) >= 3 and t[i:].strip() in hay(b):
            out.append([a, b])
    return out


_MARKS_CTX = re.compile(r"\bmarks?\b")
_MAX_CTX = re.compile(r"\bmax(?:imum)?\.?\s*marks?\b")


def _choose(locs: list[list[Page]], cited: set[int], tq: bool, row_numbers: list[float],
            file_rank: dict[str, int] | None = None) -> list[Page]:
    def has_numbers(loc: list[Page]) -> int:
        ctx = " ".join(p.n for p in loc)
        return sum(1 for v in row_numbers if number_in(v, ctx))

    multi_file_dup = bool(file_rank) and len({loc[0].file for loc in locs}) > 1

    def key(loc: list[Page]):
        pages = {p.page for p in loc}
        ctx = " ".join(p.n for p in loc)
        toc_pen = any(is_toc_page(p.text) for p in loc)
        form_pen = any(is_template_form_page(p.text) for p in loc)
        frank = file_rank.get(loc[0].file, 99) if multi_file_dup else 0
        # a technical row prefers the page with a marks column; an eligibility row the page without one (the same
        # criterion wording is often printed in both tables)
        marks_ctx = bool(_MARKS_CTX.search(ctx)) if tq else not _MAX_CTX.search(ctx)
        dist = min((abs(a - b) for a in pages for b in cited), default=0)
        return (toc_pen, form_pen, frank, not marks_ctx, len(loc) > 1, not (pages & cited), -has_numbers(loc), dist, min(pages))

    return sorted(locs, key=key)[0]


def fmt_num(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:.10g}"


def number_in(v: float, normalised_text: str) -> bool:
    s = fmt_num(v)
    t = re.sub(r"(?<=\d),(?=\d)", "", normalised_text)
    # not inside a longer number, a decimal, a date (28.10.2026) or a year range (2024-25)
    # "Rs.5900" / "p.11" are fine: only a preceding digit or decimal point after a digit blocks the match
    pattern = rf"(?<!\d)(?<!\d\.)(?<!\d\d\d\d[-/–]){re.escape(s)}(?:\.0+)?(?![\d]|\.\d|[-/]\d)"
    return bool(re.search(pattern, t))


def _fragments(row: dict, kind: str) -> list[str]:
    """Phrases of a paraphrased row (description parts, evidence, slab labels) that may be printed as is."""
    texts = [row.get("description") if kind == "tq" else row.get("requirement"), row.get("evidence_required")]
    texts += [s.get("label") for s in row.get("slabs") or [] if isinstance(s, dict)]
    out: list[str] = []
    for t in texts:
        for part in re.split(r"[;\n]|:\s|\.\s|\(|\)", str(t or "")):
            part = part.strip(" ,.")
            if len(norm(part)) >= 12 and len(norm(part).split()) >= 2 and part not in out:
                out.append(part)
    return out


def locate_by_fragments(row: dict, kind: str, pages: list[Page], cited: set[int]) -> tuple[list[Page], int]:
    """The page where most of the row's phrases are printed word for word (two phrases, or one of 20+ chars)."""
    counts: dict[tuple[str, int], int] = {}
    longest: dict[tuple[str, int], int] = {}
    by_key = {(p.file, p.page): p for p in pages}
    for frag in _fragments(row, kind):
        for loc in find_text(frag, pages):
            for p in loc:
                k = (p.file, p.page)
                counts[k] = counts.get(k, 0) + 1
                longest[k] = max(longest.get(k, 0), len(norm(frag)))
    good = [k for k in counts if counts[k] >= 2 or longest[k] >= 20]
    if not good:
        return [], 0
    non_toc = [k for k in good if not is_toc_page(by_key[k].text)]
    if non_toc:
        good = non_toc
    on_cited = [k for k in good if k[1] in cited]
    if on_cited:  # the cited page carries the row's phrases: the citation stands
        good = on_cited
    best = sorted(good, key=lambda k: (is_template_form_page(by_key[k].text), -counts[k], not (k[1] in cited), min((abs(k[1] - c) for c in cited), default=0), k[1]))[0]
    return [by_key[best]], counts[best]


# ---------------------------------------------------------------- (b) numbers per row


def _row_numbers(row: dict, kind: str) -> list[tuple[str, float]]:
    vals: list[tuple[str, float]] = []
    if kind == "tq":
        printed_max = num(row.get("raw_max_marks") if row.get("marks_scale") else row.get("max_marks"))
        if printed_max is not None:
            vals.append(("max_marks", printed_max))
        for i, s in enumerate(row.get("slabs") or [], 1):
            for f in ("marks", "min", "max"):
                v = num(s.get(f)) if s.get(f) is not None else None
                if v is not None:
                    vals.append((f"slab {i} {f}", v))
    nr = row.get("numeric_rule")
    if isinstance(nr, dict):
        for f in ("min_value", "max_value", "value", "threshold"):
            v = num(nr.get(f)) if nr.get(f) is not None else None
            if v is not None:
                vals.append((f"numeric_rule.{f}", v))
    if row.get("threshold") is not None and num(row.get("threshold")) is not None:
        vals.append(("threshold", num(row.get("threshold"))))
    if isinstance(nr, dict):  # schema v2: "3 x 20% / 2 x 30% / 1 x 50%"-type alternatives
        for i, a in enumerate(nr.get("alternatives") or [], 1):
            if isinstance(a, dict):
                for f in ("pct_of_estimate", "value_abs"):
                    v = num(a.get(f)) if a.get(f) is not None else None
                    if v is not None:
                        vals.append((f"alternative {i} {f}", v))
    return vals


def _year_tokens(row: dict) -> list[str]:
    nr = row.get("numeric_rule")
    years = nr.get("years") if isinstance(nr, dict) else None
    return [str(y) for y in years or [] if str(y).strip()]


def _year_in(y: str, ctx: str) -> bool:
    m = re.search(r"(\d{4})\s*[-/–]\s*(\d{2,4})", y)
    if not m:
        return norm(y) in ctx
    a, b = m.group(1), m.group(2)
    if any(v in ctx for v in (f"{a}-{b[-2:]}", f"{a}-{a[:2]}{b[-2:]}", f"{a}/{b[-2:]}", f"{a}-{b}")):
        return True
    return bool(re.search(rf"(?<![\d.]){a[2:]}\s*[-/]\s*{b[-2:]}(?!\d)", ctx))  # FY 22-23


# ---------------------------------------------------------------- dates


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
# The one date parser used everywhere (nulling, opening-vs-deadline, original-from-chain, before/after, source
# resolution): dd.mm.yyyy / dd-mm-yyyy / dd/mm/yyyy, dd.mm.yy (two-digit year = 20yy), yyyy-mm-dd, 04-Dec-2026,
# 4th December 2026, December 4, 2026. Times are ignored.
_DATE_RE = re.compile(
    r"(?<![\d.])(?:(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})(?![\d])|(\d{4})-(\d{2})-(\d{2})"
    r"|(\d{1,2})(?:st|nd|rd|th)?[\s\-/.]+([A-Za-z]{3,9})\.?[\s\-/.,]+(\d{4})"
    r"|([A-Za-z]{3,9})\.?[\s\-/.]+(\d{1,2})(?:st|nd|rd|th)?,?[\s\-/.]+(\d{4}))(?!\d)"
)


def _mk(y: Any, m: Any, d: Any) -> date | None:
    try:
        return date(int(y), int(m), int(d))
    except (TypeError, ValueError):
        return None


_UNIT = {"crore": 1e7, "crores": 1e7, "cr": 1e7, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "lakh.": 1e5,
         "million": 1e6, "mn": 1e6}
_AMOUNT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(crores?|cr\b\.?|lakhs?|lacs?|million|mn\b)?", re.I)


def amounts_in(text: Any) -> set[float]:
    """Every amount in a text, in plain units (3.5 crore = 35000000; 15,00,000 = 1500000)."""
    out: set[float] = set()
    for m in _AMOUNT.finditer(str(text or "")):
        try:
            v = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        unit = (m.group(2) or "").lower().rstrip(".")
        out.add(round(v * _UNIT.get(unit, 1), 2))
    return out


def find_dates(text: str) -> list[tuple[date, int, int]]:
    out = []
    for m in _DATE_RE.finditer(text or ""):
        g = m.groups()
        d = None
        if g[0]:
            year = g[2] if len(g[2]) == 4 else f"20{g[2]}"
            d = _mk(year, g[1], g[0])
        elif g[3]:
            d = _mk(g[3], g[4], g[5])
        elif g[6] and g[7][:3].lower() in _MONTHS:
            d = _mk(g[8], _MONTHS[g[7][:3].lower()], g[6])
        elif g[9] and g[9][:3].lower() in _MONTHS:
            d = _mk(g[11], _MONTHS[g[9][:3].lower()], g[10])
        if d:
            out.append((d, m.start(), m.end()))
    return out


def date_kind(text: str, start: int, prev_end: int) -> str:
    """What a date in a schedule is, from the label just before it (cut at the previous date)."""
    w = text[max(prev_end, start - 160):start].lower()
    near = w[-90:]
    if re.search(r"pre-?\s?bid|quer|clarification", near):
        return "prebid"
    if "start" in near:
        return "start"
    # the label nearest the date wins: an opening label may sit up to 160 chars before it ("will be opened ... at the
    # date and time indicated below. Date: ..."), a submission label within 90 ("no later than: Date: ...")
    opens = [m.end() for m in re.finditer(r"\bopen", w)]
    subs = [m.end() + len(w) - len(near) for m in re.finditer(
        r"last date|deadline|due date|closing date|end date|no later than|not later than|on or before|"
        r"(?:submitted|uploaded|received)\b[^.]{0,60}(?:by|before|than)", near)]
    if not opens and not subs:
        return ""
    if subs and (not opens or subs[-1] > opens[-1]):
        return "submission"
    around = w[max(0, opens[-1] - 40):]
    return "financial_opening" if re.search(r"financ\w*\s+(?:bid|proposal|offer|envelope|cover)|price\s+bid|"
                                            r"commercial\s+(?:bid|proposal)", around) else "opening"


_CARRY = re.compile(r"(?i)(?:extended|revised|postponed|shifted|changed|rescheduled|from)?[^.\n]{0,40}?\b(?:to|till|"
                    r"upto|up\s+to|until)\s*[:\-]?\s*$")


def schedule(text: str) -> dict[str, list[date]]:
    out: dict[str, list[date]] = {}
    prev, prev_kind = 0, ""
    for d, s, e in find_dates(text):
        k = date_kind(text, s, prev)
        if not k and prev_kind and _CARRY.search(text[prev:s]):  # "extended from <date> to <date>": same kind
            k = prev_kind
        prev, prev_kind = e, k
        if k:
            out.setdefault(k, [])
            if d not in out[k]:
                out[k].append(d)
    return out


def fmt(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def dates_in(value: Any) -> list[date]:
    return [d for d, _, _ in find_dates(str(value or ""))]


# ---------------------------------------------------------------- (f) number words


_UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                       "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if w != "_"}
_SCALES = {"hundred": 100, "thousand": 1000, "lakh": 100000, "lakhs": 100000, "lac": 100000, "lacs": 100000,
           "crore": 10_000_000, "crores": 10_000_000}
_NUMWORD = r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|lakhs?|lacs?|crores?)"
_WORDS_THEN_DIGITS = re.compile(rf"\b({_NUMWORD}(?:[\s-]+(?:and[\s-]+)?{_NUMWORD})*)\s*\(\s*(\d[\d,]*(?:\.\d+)?)\s*\)", re.I)
_DIGITS_THEN_WORDS = re.compile(
    rf"(?:inr|rs\.?|₹)\s*(\d[\d,]*(?:\.\d+)?)\s*/?-?\s*\(\s*(?:rupees|inr|rs\.?)\s+({_NUMWORD}(?:[\s-]+(?:and[\s-]+)?{_NUMWORD})*)\s+only\s*\)",
    re.I)


def words_to_number(words: str) -> int | None:
    total, current, seen = 0, 0, False
    for w in re.split(r"[\s-]+", words.lower()):
        if not w or w == "and":
            continue
        if w in _UNITS:
            current += _UNITS[w]
        elif w in _TENS:
            current += _TENS[w]
        elif w == "hundred":
            current = (current or 1) * 100
        elif w in _SCALES:
            total += (current or 1) * _SCALES[w]
            current = 0
        else:
            return None
        seen = True
    return total + current if seen else None


def _sentence(text: str, start: int, end: int) -> str:
    a = max(text.rfind(".", 0, start), text.rfind("\n\n", 0, start), start - 220)
    b_candidates = [i for i in (text.find(".", end), text.find("\n\n", end)) if i != -1]
    b = min(b_candidates + [end + 220])
    return re.sub(r"\s+", " ", text[a + 1:b + 1]).strip()


def number_word_conflicts(text: str) -> list[tuple[str, str, str]]:
    """(phrase, sentence, issue) for every number in words that disagrees with its digits."""
    out = []
    for m in _WORDS_THEN_DIGITS.finditer(text):
        w, d = words_to_number(m.group(1)), num(m.group(2))
        if w is not None and d is not None and abs(w - d) > 1e-9:
            out.append((re.sub(r"\s+", " ", m.group(0)), _sentence(text, m.start(), m.end()),
                        f"number in words ({m.group(1).strip()} = {fmt_num(w)}) disagrees with the digits ({fmt_num(d)})"))
    for m in _DIGITS_THEN_WORDS.finditer(text):
        d, w = num(m.group(1)), words_to_number(m.group(2))
        if w is not None and d is not None and abs(w - d) > 1e-9:
            out.append((re.sub(r"\s+", " ", m.group(0)), _sentence(text, m.start(), m.end()),
                        f"amount in figures ({fmt_num(d)}) disagrees with the amount in words ({m.group(2).strip()} = {fmt_num(w)})"))
    return out


def _strings(value: Any, path: str = "") -> Iterable[tuple[str, str]]:
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(v, f"{path}.{k}" if path else str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _strings(v, f"{path}[{i}]")


def same_value(a: Any, b: Any) -> bool:
    """Two statements of one value: same dates; same amount (incl. 'Rs. 1000 + 18% GST' = 'Rs. 1180'); same
    duration ('6 months' = '180 days'); or the same normalised words."""
    if _value_key(a) == _value_key(b):
        return True
    sa, sb = str(a or ""), str(b or "")
    da, db = set(dates_in(sa)), set(dates_in(sb))
    if da or db:
        return da == db

    def amounts(x: str) -> set[float]:
        vals = {v for v in amounts_in(x) if v >= 1}
        m = re.search(r"(\d[\d,]*(?:\.\d+)?)\D{0,15}\+\s*(\d{1,2}(?:\.\d+)?)\s*%\s*(?:gst|tax)", x, re.I)
        if m:
            vals.add(round(float(m.group(1).replace(",", "")) * (1 + float(m.group(2)) / 100), 2))
        return vals

    def days(x: str) -> set[float]:
        out = set()
        for n_, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(day|month|year)", x.lower()):
            out.add(round(float(n_) * {"day": 1, "month": 30, "year": 365}[unit]))
        return out

    if days(sa) and days(sb):
        return bool(days(sa) & days(sb)) or any(abs(x - y) <= 5 for x in days(sa) for y in days(sb))
    aa, ab = amounts(sa), amounts(sb)
    # a fee and the same fee with 18% GST (Rs. 1,000 vs Rs. 1,180) state one value
    return bool(aa & ab) or any(abs(round(x * 1.18) - y) < 1 or abs(round(y * 1.18) - x) < 1 for x in aa for y in ab)


def _value_key(v: Any) -> str:
    """One comparable form of a value: its dates, else its digits, else its normalised words."""
    if isinstance(v, (dict, list)):
        import json as _json

        v = _json.dumps(v, sort_keys=True, ensure_ascii=False)
    ds = dates_in(v)
    if ds:
        return "d:" + ",".join(d.isoformat() for d in ds)
    digits = re.sub(r"(?<=\d)[,\s](?=\d)", "", str(v or ""))
    nums = re.findall(r"\d+(?:\.\d+)?", digits)
    return "n:" + ",".join(nums) if nums else "t:" + norm(v)


# ---------------------------------------------------------------- the validator


@dataclass
class Report:
    warnings: list[dict] = field(default_factory=list)

    def add(self, check: str, message: str, row: str | None = None, severity: str = "warning") -> None:
        self.warnings.append({"check": check, "row": row, "severity": severity, "message": message})


def _match_amendment(name: Any, sources: Sources, before_index: int | None = None) -> int | None:
    names = [n for n, _ in sources.amendments]
    s = str(name or "").strip().lower()
    if s:
        for i, n in enumerate(names):
            if s == n.lower():
                return i
        for i, n in enumerate(names):
            stem = n.lower().rsplit(".", 1)[0]
            if stem and (stem in s or s.rsplit(".", 1)[0] in n.lower()):
                return i
    if len(names) == 1:
        return 0
    return None


_NON_CHANGE = re.compile(
    r"(?i)^\W*(?:it\s+is\s+)?(?:as\s+per\s+(?:the\s+)?(?:rfp|tender|bid|nit|rfq|eoi|document)s?(?:\s*(?:document|terms|conditions))?"
    r"(?:\s*(?:/|and|&|or)\s*(?:corrigendum|addendum|amendment)[\s-]*[\w.]*)?"
    r"|no\s+change|unchanged|remains?\s+(?:the\s+)?(?:same|unchanged)|not\s+accepted|not\s+agreed|not\s+acceptable"
    r"|(?:is\s+)?clarified|clarification\s+only|noted|(?:please\s+)?refer(?:\s+to)?\s+(?:the\s+)?"
    r"(?:corrigendum|addendum|amendment|rfp|clause)[\s-]*[\w.()-]*)\W*")
_AMEND_FILE = re.compile(r"(?i)corrigend|addend|amend|pre-?\s?bid|repl(?:y|ies)|clarif|minutes|modif|errata|extension|revis")


# an 'after' that is the reader's comment instead of a value ('[not specified in text, but implies extension]')
_NO_VALUE = re.compile(r"(?i)\bnot\s+(?:specified|stated|mentioned|given|provided|available)\b|\bimplie[sd]\b|"
                       r"\bnot\s+explicitly\b")


def non_change_reply(after: Any) -> bool:
    """R4: a reply such as 'As per RFP', 'No change', 'Refer Corrigendum-2' with no new text is not a change."""
    t = str(after or "").strip()
    if not t:
        return False
    m = _NON_CHANGE.match(t)
    return bool(m) and len(re.sub(r"\W+", "", t[m.end():])) < 12


def file_kind(name: Any, sources: "Sources") -> str:
    """S2: 'amendment' (amendment wording in its name or text), 'notice' (an uploaded file without it), or 'unknown'
    (the name matches no uploaded file - such an entry is flagged, never dropped)."""
    from .classify import AMENDMENT_WORDING, is_notice  # noqa: PLC0415

    s = str(name or "")
    for n, pages in sources.amendments:
        low = n.lower()
        if s and (low == s.lower() or low.rsplit(".", 1)[0] in s.lower() or s.lower().rsplit(".", 1)[0] in low):
            role = pages[0].doc_role if pages else ""
            if role in ("notice", "annexure_price_form"):
                return "notice"
            if role in ("amendment", "prebid_replies", "extension"):
                return "amendment"
            return "notice" if is_notice(n, "\n".join(p.text for p in pages)) else "amendment"
    return "amendment" if AMENDMENT_WORDING.search(s) else "unknown"


def amendment_type(name: Any, sources: "Sources") -> bool:
    return file_kind(name, sources) == "amendment"


def same_meaning(before: Any, after: Any) -> bool:
    """S1: equal dates (time / format ignored), equal amounts (separators / currency / GST wording ignored), equal
    normalised text, or an 'after' that only adds qualifiers without a new number or date."""
    b, a = str(before or "").strip(), str(after or "").strip()
    if not b or not a:
        return False
    if norm(b) == norm(a):
        return True
    db, da = set(dates_in(b)), set(dates_in(a))
    if db or da:
        return db == da
    mb = {x for x in amounts_in(b) if x > 100}
    ma = {x for x in amounts_in(a) if x > 100}
    if mb or ma:
        return mb == ma
    tb, ta = set(re.findall(r"[a-z0-9]+", norm(b))), set(re.findall(r"[a-z0-9]+", norm(a)))
    added = ta - tb
    # qualifiers only: at most two added words, no number, and no added acronym / name (new eligible parties, bodies,
    # documents widen or narrow a requirement - 'Utilities' -> 'Utilities / MOP / CEA' is a change)
    named = {w.lower() for w in re.findall(r"\b[A-Z][A-Za-z]*[A-Z]\b|\b[A-Z]{2,}\b", a)} & added
    return bool(tb) and tb <= ta and not re.search(r"\d", " ".join(added)) and len(added) <= 2 and not named


_NOT_STATED = re.compile(r"(?i)^\W*(?:not\s+(?:stated|specified|mentioned|given|available|provided)|none|nil|n\.?\s?a\.?|"
                         r"blank|-+)\W*$")
_META_FOR_CHANGE = [("emd_amount", r"\bemd\b|earnest|bid\s+security"), ("processing_fee", r"processing|portal|e-?proc"),
                    ("tender_fee", r"tender\s+fee|document\s+fee|cost\s+of\s+(?:the\s+)?(?:tender|bid)"),
                    ("bid_validity_days", r"validity"), ("final_bid_open_date", r"open"),
                    ("final_submission_date", r"submission|due\s+date|last\s+date|deadline|closing")]


def _value_found(value: Any, text: str) -> bool:
    """A change value is found when it is in the text word for word, or when every date and number in it is."""
    v = norm(value)
    if not v:
        return True
    tn = norm(text)
    if len(v) >= 6 and v in tn:
        return True
    ds = dates_in(value)
    text_dates = set(dates_in(text))
    if ds and all(d in text_dates for d in ds):
        return True
    if not ds:
        nums = [num(x) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", str(value))]
        nums = [x for x in nums if x is not None]
        return bool(nums) and all(number_in(x, tn) for x in nums)
    return False


_MAX_MARKS = re.compile(r"(?i)\bmax(?:imum)?\.?\s*marks?\s*[:\-–=]?\s*(\d+(?:\.\d+)?)")
_PER_UNIT = re.compile(
    r"(?is)(\d+(?:\.\d+)?)\s*marks?\s*(?:shall\s+be\s+(?:awarded|given)\s*)?(?:for\s+each|per|each)\s+"
    r"((?:additional\s+)?[a-z][a-z -]{2,40}?)(?=\s*[(,;.\n]|\s+(?:over|meeting|subject|up|upto|max|beyond|above)\b)"
    r".{0,160}?(?:maximum\s+of|max(?:imum)?\.?|up\s*to|capped\s+at)\s*(?:of\s*)?(\d+(?:\.\d+)?)")
_FAKE_SLAB = re.compile(r"(?i)additional|each|per\b|every")


def _marks_structure(row: dict, rubric: dict, rep: "Report", corrections: Counter) -> None:
    """F: the printed 'Max Marks: N' of the row's own clause wins; slabs above it become an ambiguity; a per-unit rule
    ('2 marks for each additional project, maximum 10') is recorded as marks_per_unit / unit / cap, not as a slab."""
    rid, text = row.get("id"), row.get("clause_text") or ""
    sl = str(row.get("rfp_sl_no") or "").strip()
    group = [r for r in rubric.get("tq_criteria") or [] if str(r.get("rfp_sl_no") or "").strip() == sl] if sl else [row]
    printed = {float(v) for v in _MAX_MARKS.findall(text)}
    if row.get("is_group"):  # S3 header: its printed maximum is the group's, carried by its sub-rows
        if len(printed) == 1 and abs(printed.pop() - (num(row.get("group_max")) or 0)) > 0.01:
            rep.add("max_marks", f"{rid}: group header's printed maximum differs from its sub-rows' total", rid)
        return
    if len(printed) == 1 and len(group) == 1:
        v = printed.pop()
        old = num(row.get("max_marks"))
        if old != v:
            row["max_marks_by_model"], row["max_marks"] = row.get("max_marks"), v
            corrections["max_marks_corrected"] += 1
            rep.add("max_marks", f"{rid}: max_marks {old} set to the clause's printed 'Max Marks: {fmt_num(v)}'", rid)
    mx = num(row.get("max_marks"))
    slab_marks = [num(x.get("marks")) for x in row.get("slabs") or [] if num(x.get("marks")) is not None]
    if not row.get("marks_per_unit"):
        m = _PER_UNIT.search(text) or _PER_UNIT.search(str(row.get("description") or ""))
        if m:
            per, cap = float(m.group(1)), float(m.group(3))
            row.update(marks_per_unit=per, unit=re.sub(r"\s+", " ", m.group(2)).strip(), cap=cap)
            corrections["per_unit_rules"] += 1
            kept = [x for x in row.get("slabs") or []
                    if not (num(x.get("marks")) == per and _FAKE_SLAB.search(str(x.get("label") or "")))]
            if len(kept) != len(row.get("slabs") or []):
                corrections["fake_slabs_removed"] += len(row["slabs"]) - len(kept)
                row["slabs"] = kept
            slab_marks = [num(x.get("marks")) for x in kept if num(x.get("marks")) is not None]
    if mx and slab_marks and max(slab_marks) > mx + 1e-9:
        mm = _MAX_MARKS.search(text)
        rubric.setdefault("ambiguities", []).append({
            "page": row.get("rfp_page"), "quote": mm.group(0) if mm else f"max marks {fmt_num(mx)}",
            "issue": f"{rid}: a slab gives {fmt_num(max(slab_marks))} marks, above the row's maximum of {fmt_num(mx)}",
            "origin": "validation"})
        rep.add("max_marks", f"{rid}: a slab gives {fmt_num(max(slab_marks))} marks, above the maximum {fmt_num(mx)}; "
                             "the printed maximum is kept", rid)


def _check_variants(rubric: dict, sources: Sources, rep: "Report") -> None:
    """Every version of a requirement must quote text that is on its page; one that does not is removed (and one version
    alone is no conflict). The page and file are those the quote was found on."""
    from .evidence import snap_quote  # noqa: PLC0415 - evidence imports this module

    everywhere = sources.base + [p for _, pgs in sources.amendments for p in pgs]
    for row in rubric.get("pq_criteria") or []:
        if not isinstance(row.get("variants"), list):
            row.pop("variants", None)
            continue
        kept = []
        for v in row["variants"]:
            if not isinstance(v, dict):
                continue
            quote = str(row.get("source_quote") if v.get("governs") and row.get("source_quote") else v.get("quote") or v.get("text") or "")
            named = [p for p in everywhere if v.get("file") and p.file == v["file"]] or everywhere
            locs = find_text(quote, named, True) or find_text(quote, everywhere, True)
            if locs:
                cited = pages_of(v.get("page"))
                loc = next((lc for lc in locs if {p.page for p in lc} & cited), locs[0])
                v["quote"] = quote
            else:
                snap = snap_quote(quote or str(v.get("text") or ""), named) or snap_quote(quote or str(v.get("text") or ""), everywhere)
                if not snap:
                    rep.add("variant_removed", f"{row.get('id')}: a version of this requirement could not be found in the "
                                               f"documents and was removed: {quote[:100]!r}", row.get("id"))
                    continue
                loc = [p for p in everywhere if any((p.file, p.page) == (sp["file"], sp["page"]) for sp in snap["spans"])]
                v["quote"] = " ".join(re.sub(r"\s+", " ", sp["text"]).strip() for sp in snap["spans"])
            v["file"] = loc[0].file
            v["page"] = f"p.{loc[0].page}" + (f"-{loc[-1].page}" if len(loc) > 1 else "")
            kept.append(v)
        if len(kept) >= 2 and sum(1 for v in kept if v.get("governs")) == 1:
            row["variants"] = kept
            row["needs_review"] = True
        else:
            row.pop("variants", None)


def validate(rubric: dict, sources: Sources, amendment_order: list[dict] | None = None,
             timings: dict[str, float] | None = None) -> dict:
    from .evidence import clause_text, exact_span, local_clause_window, snap_quote  # noqa: PLC0415

    rep = Report()
    rows_out: list[dict] = []
    base = sources.base
    base_file_rank = {f: i for i, f in enumerate(dict.fromkeys(p.file for p in base))}
    timings = {} if timings is None else timings
    corrections: Counter = Counter()
    amend_all = [p for _, pgs in sources.amendments for p in pgs]
    by_key = {(p.file, p.page): p for p in base + amend_all}

    def _with_next(loc: list[Page]) -> list[Page]:
        return loc + [p for p in base if p.file == loc[-1].file and p.page == loc[-1].page + 1]

    def tick(name: str, started: float) -> None:
        timings[name] = round(timings.get(name, 0.0) + time.perf_counter() - started, 4)

    t_rows = time.perf_counter()
    # C1: sub-rows of a group header keep a sub-number (6.1) only when the tender prints it as a clause label;
    # otherwise they carry the criterion's own number (6), with the model's label kept as sub_no
    from .evidence import _label_re  # noqa: PLC0415
    from .normalise import _is_child  # noqa: PLC0415

    base_text_all = sources.base_text()
    tq_rows = rubric.get("tq_criteria") or []
    for parent in [r for r in tq_rows if r.get("is_group")]:
        psl = str(parent.get("rfp_sl_no") or "").strip()
        for child in tq_rows:
            csl = str(child.get("rfp_sl_no") or "").strip()
            if child is not parent and _is_child(psl, csl) and not _label_re(csl).search(base_text_all):
                child["sub_no"], child["rfp_sl_no"] = csl, psl
                corrections["sub_rows_renumbered"] += 1
    # M2/TQ: also collapse orphan synthetic sub-rows like '3(a).A' / '3(a).B' when the composite label is not
    # printed in the RFP, 2+ rows share the stem, and the stem itself IS printed in the RFP
    def _printed_stem(csl: str) -> str | None:
        if _label_re(csl).search(base_text_all):
            return None
        cur = csl
        for _ in range(2):  # strip up to 2 synthetic suffix levels: 3(a).B.i -> 3(a).B -> 3(a)
            m_s = re.fullmatch(r"(.+?)(?:(?:[.\-]|(?<=\)))([A-Za-z]|[ivxIVX]{1,4})|\(([A-Za-z]|[ivxIVX]{1,4})\))", cur)
            if not m_s:
                break
            cur = m_s.group(1)
            if _label_re(cur).search(base_text_all):
                return cur
            m_al = re.fullmatch(r"(\d{1,2})([a-z])", cur)
            if m_al:
                cand_stem = f"{m_al.group(1)}({m_al.group(2)})"
                if _label_re(cand_stem).search(base_text_all) or re.search(rf"(?i)\b{re.escape(cand_stem)}", base_text_all):
                    return cand_stem
        return None

    stem_groups: dict[str, list[dict]] = {}
    for child in tq_rows:
        if child.get("is_group") or child.get("sub_no"):
            continue
        csl = str(child.get("rfp_sl_no") or "").strip()
        st = _printed_stem(csl)
        if st:
            stem_groups.setdefault(st, []).append(child)
    for target, children in stem_groups.items():
        if len(children) >= 2:
            for child in children:
                child["sub_no"], child["rfp_sl_no"] = str(child.get("rfp_sl_no") or "").strip(), target
                corrections["sub_rows_renumbered"] += 1

    # (a) + (b) rows
    for kind, key in (("pq", "pq_criteria"), ("tq", "tq_criteria")):
        for row in rubric.get(key) or []:
            rid = row.get("id")
            cited = pages_of(row.get("rfp_page"))
            numbers = [v for _, v in _row_numbers(row, kind)]
            found_field, locs, match_kind = None, [], None
            # source_quote first, then the requirement / description; each exact (normalised) before ignoring
            # punctuation at word boundaries
            for fld in ("source_quote", "requirement" if kind == "pq" else "description"):
                for relaxed in (False, True):
                    if row.get(fld):
                        locs = find_text(row[fld], base, relaxed)
                        if locs:
                            found_field, match_kind = fld, "words_ignoring_punctuation" if relaxed else "exact"
                            break
                if locs:
                    break
            amend_hit = None
            ai_named = _match_amendment(row.get("amended_by"), sources) if row.get("amended_by") else None
            if ai_named is not None:  # R6: a row amended by an amendment that prints its text cites the amendment
                named_pages = sources.amendments[ai_named][1]
                for fld in ("source_quote", "requirement" if kind == "pq" else "description"):
                    hit = None
                    for relaxed in (False, True):
                        if row.get(fld):
                            al = find_text(row[fld], named_pages, relaxed)
                            if al:
                                hit = (fld, al[0], "words_ignoring_punctuation" if relaxed else "exact")
                                break
                    if hit:
                        if not locs:  # C7: text also in the RFP = existing clause reprinted; the RFP stays the citation
                            amend_hit, match_kind = hit[:2], hit[2]
                        break
            if not locs and not amend_hit:  # an amended row may be printed only in the amendment
                amend_pages = [p for _, pgs in sources.amendments for p in pgs]
                for fld in ("source_quote", "requirement" if kind == "pq" else "description"):
                    for relaxed in (False, True):
                        if row.get(fld) and amend_pages:
                            al = find_text(row[fld], amend_pages, relaxed)
                            if al:
                                amend_hit = (fld, al[0])
                                match_kind = "words_ignoring_punctuation" if relaxed else "exact"
                                break
                    if amend_hit:
                        break
            quote_text = row.get("source_quote") or row.get("requirement" if kind == "pq" else "description") or ""
            snapped = None
            t0 = time.perf_counter()
            if not locs and not amend_hit and quote_text:  # A: align a non-verbatim quote to the page text
                snapped = snap_quote(quote_text, base) or (snap_quote(quote_text, amend_all) if amend_all else None)
            tick("snap", t0)
            info: dict[str, Any] = {"id": rid, "kind": kind, "warnings": []}
            if match_kind:
                info["match"] = match_kind
            if locs:
                loc = _choose(locs, cited, kind == "tq", numbers, file_rank=base_file_rank)
                label = sources.label(loc)
                info["pages"] = [p.page for p in loc]
                if len(locs) > 1:
                    info["also_found_on"] = sorted({sources.label(lc) for lc in locs if lc is not loc} - {label})
                typed_ok = all(p.method == "digital" or relax(row.get(found_field)) in relax(p.typed) for p in loc)
                info["verification_status"] = "mechanically_verified" if typed_ok else "visual_source_verification_required"
                loc_pages = {p.page for p in loc}
                if not cited or not (loc_pages <= cited or cited <= loc_pages):
                    if row.get("rfp_page"):
                        row["page_cited_by_model"] = row.get("rfp_page")
                        msg = f"{rid}: model cited {row.get('rfp_page')}, but the text is on {label}; page corrected"
                    else:
                        msg = f"{rid}: no page cited by the model; text found on {label}"
                    info["warnings"].append(msg)
                    rep.add("evidence_page", msg, rid)
                    info["evidence_status"] = "found_on_other_page" if row.get("rfp_page") else "found"
                else:
                    info["evidence_status"] = "found_on_cited_page"
                row["rfp_page"] = label
                if found_field != "source_quote":
                    msg = (f"{rid}: source_quote not found word for word" if row.get("source_quote")
                           else f"{rid}: no source_quote given") + f"; its {found_field} text was found on {label}"
                    info["warnings"].append(msg)
                    rep.add("evidence_quote", msg, rid)
                ctx_pages = loc + [p for p in base if p.file == loc[-1].file and p.page == loc[-1].page + 1]
                for p in loc:
                    if p.unconfirmed:
                        hit = [u for u in p.unconfirmed if norm(u) in norm(row.get(found_field))]
                        if hit:
                            msg = f"{rid}: value(s) {', '.join(hit)} on {sources.label([p])} were seen by only one reader"
                            info["warnings"].append(msg)
                            rep.add("unconfirmed_value", msg, rid)
            elif amend_hit:
                fld, loc = amend_hit
                label = f"{loc[0].file} p.{loc[0].page}" + (f"-{loc[-1].page}" if len(loc) > 1 else "")
                typed_ok = all(p.method == "digital" or relax(row.get(fld)) in relax(p.typed) for p in loc)
                info.update(evidence_status="found_in_amendment", pages=[], amendment_pages=label,
                            verification_status="mechanically_verified" if typed_ok else "visual_source_verification_required")
                if row.get("rfp_page") and row.get("rfp_page") != label:
                    row["page_cited_by_model"] = row.get("rfp_page")
                row["rfp_page"] = label
                msg = f"{rid}: text found in the amendment ({label}), not in the base RFP; page reference set to it"
                info["warnings"].append(msg)
                rep.add("evidence_amendment", msg, rid, severity="info")
                ctx_pages = loc
            elif snapped:
                span_pages = [by_key[(sp["file"], sp["page"])] for sp in snapped["spans"]]
                in_amend = span_pages[0].role == "amendment"
                label = (f"{span_pages[0].file} p.{span_pages[0].page}" if in_amend else sources.label(span_pages))
                info.update(evidence_status="found_in_amendment" if in_amend else "snapped_to_source",
                            pages=[] if in_amend else sorted({p.page for p in span_pages}),
                            snap_coverage=snapped["coverage"], match="snapped",
                            verification_status="mechanically_verified" if all(p.method == "digital" for p in span_pages)
                            else "visual_source_verification_required")
                pages_now = {p.page for p in span_pages}
                if row.get("rfp_page") and not (cited and (pages_now <= cited or cited <= pages_now)):
                    row["page_cited_by_model"] = row.get("rfp_page")
                    msg = f"{rid}: model cited {row.get('rfp_page')}, but the text is on {label}; page corrected"
                    info["warnings"].append(msg)
                    rep.add("evidence_page", msg, rid)
                row["rfp_page"] = label
                rep.add("evidence_snapped", f"{rid}: quote not word for word; aligned to the page text on {label} "
                                            f"({snapped['coverage']:.0%} of its words)", rid, severity="info")
                ctx_pages = span_pages if in_amend else _with_next(span_pages)
            else:
                info.update(evidence_status="not_found_in_source", verification_status="source_mismatch", pages=[])
                row["needs_review"] = True
                if ai_named is not None and re.fullmatch(r"(?i)\s*(?:p\.?|page)?\s*\d+(?:\s*-\s*\d+)?\s*",
                                                         str(row.get("rfp_page") or "")):
                    row["rfp_page"] = f"{sources.amendments[ai_named][0]} {str(row['rfp_page']).strip()}"
                msg = f"{rid}: requirement text not found word for word in the RFP pages; check it against the tender"
                info["warnings"].append(msg)
                rep.add("evidence_missing", msg, rid)
                ctx_pages = [p for p in base if p.page in cited or p.page - 1 in cited] or base
                loc, hits = locate_by_fragments(row, kind, base, cited)
                if loc:
                    label = sources.label(loc)
                    info["pages"] = [p.page for p in loc]
                    info["page_located_by"] = f"{hits} phrase(s) of the row found word for word"
                    if not cited or not ({p.page for p in loc} <= cited):
                        if row.get("rfp_page"):
                            row["page_cited_by_model"] = row.get("rfp_page")
                        msg = (f"{rid}: model cited {row.get('rfp_page') or 'no page'}, but {hits} phrase(s) of the row "
                               f"are printed on {label}; page corrected")
                        info["warnings"].append(msg)
                        rep.add("evidence_page", msg, rid)
                    row["rfp_page"] = label
                    ctx_pages = loc + [p for p in base if p.file == loc[-1].file and p.page == loc[-1].page + 1]
            # A: exact page substrings for the row; C: the whole clause
            t0 = time.perf_counter()
            spans_res = snapped
            if quote_text and not snapped:
                if locs:
                    spans_res = snap_quote(quote_text, _with_next(loc)) or exact_span(quote_text, _with_next(loc))
                elif amend_hit:
                    spans_res = snap_quote(quote_text, amend_hit[1]) or exact_span(quote_text, amend_hit[1])
            if spans_res:
                # Opus A: if a quote match straddles 2 pages but >=65% sits on one page (with >=25 chars),
                # anchor rfp_page + source_spans to that dominant single page so op <= kp never fails on a spillover.
                sps = spans_res["spans"]
                if kind == "pq" and len(sps) == 2 and sps[0].get("file") == sps[1].get("file"):
                    t0_s = re.sub(r"\s+", " ", str(sps[0].get("text") or "")).strip()
                    t1_s = re.sub(r"\s+", " ", str(sps[1].get("text") or "")).strip()
                    tot_l = len(t0_s) + len(t1_s)
                    dom = None
                    if tot_l > 0 and len(t0_s) >= 25 and len(t0_s) / tot_l >= 0.65:
                        dom = sps[0]
                    elif tot_l > 0 and len(t1_s) >= 25 and len(t1_s) / tot_l >= 0.65:
                        dom = sps[1]
                    if dom is not None:
                        sps = [dom]
                        spans_res = {**spans_res, "spans": sps}
                        dom_p = by_key.get((dom["file"], dom["page"]))
                        if dom_p is not None:
                            row["rfp_page"] = (
                                f"{dom_p.file} p.{dom_p.page}" if dom_p.role == "amendment"
                                else sources.label([dom_p])
                            )
                            info["pages"] = [] if dom_p.role == "amendment" else [dom_p.page]
                row["source_spans"] = sps
                joined = " ".join(re.sub(r"\s+", " ", sp["text"]).strip() for sp in sps)
                if row.get("source_quote") and norm(joined) != norm(row["source_quote"]):
                    row["quote_by_model"] = row["source_quote"]
                    row["source_quote"] = joined
                    corrections["quotes_snapped"] += 1
                elif not row.get("source_quote"):
                    row["source_quote"] = joined
                    corrections["quotes_filled_from_page"] += 1
            tick("snap", t0)
            t0 = time.perf_counter()
            if row.get("source_spans"):
                span_role_pages = amend_all if by_key[(row["source_spans"][0]["file"], row["source_spans"][0]["page"])].role == "amendment" else base
                ct = clause_text(str(row["rfp_sl_no"]), row["source_spans"], span_role_pages) if row.get("rfp_sl_no") else None
                if ct and len(ct) >= len(str(row.get("clause_text") or "")):
                    row["clause_text"] = ct
                    corrections["clauses_expanded"] += 1
                # context_window dropped: facts belong in requirement/parts
            tick("clause_expansion", t0)
            if kind == "pq" and row.get("clause_text") and info["evidence_status"] != "found_in_amendment":
                vpgs = [p for p in base if p.page in (set(info.get("pages") or []) or cited)]
                if vpgs and (not row.get("source_quote") or not find_text(row["source_quote"], vpgs, True)):
                    for seg in re.split(r"(?<=[.;])\s+|\n+", str(row["clause_text"])):
                        seg = seg.strip()
                        if 25 <= len(seg) <= 220 and find_text(seg, vpgs, True):
                            row["quote_by_model"] = row.get("source_quote")
                            row["source_quote"] = seg
                            corrections["quotes_snapped"] += 1
                            break
            if kind == "tq":
                _marks_structure(row, rubric, rep, corrections)
            ctx = " ".join(p.n for p in ctx_pages)
            if row.get("clause_text"):
                ctx += " " + norm(row["clause_text"])
            for label_, v in _row_numbers(row, kind):
                if not number_in(v, ctx):
                    msg = f"{rid}: {label_} = {fmt_num(v)} not found in the row's source text"
                    info["warnings"].append(msg)
                    rep.add("value_not_in_source", msg, rid)
            for y in _year_tokens(row):
                if not _year_in(y, ctx):
                    msg = f"{rid}: year {y} not found in the row's source text"
                    info["warnings"].append(msg)
                    rep.add("value_not_in_source", msg, rid)
            if row.get("amended_by"):
                ai = _match_amendment(row.get("amended_by"), sources)
                txt = sources.amendments[ai][1] if ai is not None else []
                if ai is None or not any(find_text(row.get(f) or "", txt) for f in ("source_quote", "requirement", "description")):
                    msg = f"{rid}: marked amended by {row.get('amended_by')!r}, but that amendment does not contain this row's text"
                    info["warnings"].append(msg)
                    rep.add("amendment_row", msg, rid)
            info["needs_review"] = bool(row.get("needs_review"))
            row["evidence_status"] = info["evidence_status"]
            row["verification_status"] = info["verification_status"]
            rows_out.append(info)

    _check_variants(rubric, sources, rep)

    # R5: a row with no clause number whose text is found nowhere (RFP, amendments, snap) is not a criterion
    dropped_rows = []
    status_of = {r["id"]: r for r in rows_out}
    for key in ("pq_criteria", "tq_criteria"):
        keep = []
        for row in rubric.get(key) or []:
            sl = str(row.get("rfp_sl_no") or "").strip()
            numbered = bool(re.search(r"\d|^\(?[a-z]\)?$|^\(?[ivxl]+\)?$", sl, re.I))
            info_ = status_of.get(row.get("id"), {})
            cited_file = str(row.get("rfp_page") or "").split(" p.")[0]
            # a bid condition read clause by clause from the notice itself (harvested, its stage checked) stands: portals
            # state conditions the tender document lacks. A row the table call filled from a notice still does not.
            # So does one the stage check answered 'none' to: it is only shown as a formality, and it never vanishes.
            own_clause = (row.get("harvested") and (str(row.get("stage") or "") == "bid" or row.get("stage_check") == "none")) or row.get("variants")
            if info_.get("evidence_status") == "found_in_amendment" and file_kind(cited_file, sources) == "notice" and not own_clause:
                dropped_rows.append({"id": row.get("id"), "rfp_sl_no": row.get("rfp_sl_no"), "title": row.get("title"),
                                     "reason": "its only evidence is a notice; notices never create criteria"})
                rep.add("row_dropped", f"{row.get('id')}: found only in the notice {cited_file}; notices never create "
                                       "criteria; removed", row.get("id"))
                info_["dropped"] = True
                continue
            if not numbered and info_.get("evidence_status") == "not_found_in_source":
                dropped_rows.append({"id": row.get("id"), "rfp_sl_no": row.get("rfp_sl_no"), "title": row.get("title"),
                                     "reason": "no clause number and its text is in no uploaded document"})
                rep.add("row_dropped", f"{row.get('id')}: no clause number and its text is in no uploaded document; "
                                       "removed", row.get("id"))
                status_of[row.get("id")]["dropped"] = True
            else:
                keep.append(row)
        rubric[key] = keep
    rows_out = [r for r in rows_out if not r.get("dropped")]
    corrections["rows_dropped"] += len(dropped_rows)
    tick("rows_evidence_and_numbers", t_rows)
    corrections["pages_corrected"] = sum(1 for r in rows_out if r.get("evidence_status") == "found_on_other_page") + \
        sum(1 for r in rubric.get("pq_criteria", []) + rubric.get("tq_criteria", [])
            if r.get("page_cited_by_model") and r.get("evidence_status") != "found_on_other_page")

    # (c) completeness
    t0 = time.perf_counter()
    problem = rubric_problem(rubric)
    tick("completeness", t0)
    if problem:
        rep.add("completeness", f"rubric incomplete: {problem}", severity="blocking")

    t0 = time.perf_counter()
    # (d) method vs the tender's own wording
    em = rubric.get("evaluation_method") or {}
    bt = norm(sources.base_text())
    mtype = em.get("type")
    if mtype == "L1" and not re.search(r"\bl1\b|least cost|lowest (?:evaluated )?(?:total )?(?:price|bid|cost)", bt):
        rep.add("method", "method L1 is not stated in the RFP text (no 'L1' / 'least cost' / 'lowest price' wording)")
    if mtype == "QCBS" and not re.search(r"qcbs|quality (?:and|cum|&) cost", bt):
        rep.add("method", "method QCBS is not stated in the RFP text (no 'QCBS' / 'quality and cost' wording)")
    if mtype == "QCBS" and re.search(r"least cost selection|\bl1\b", bt) and not re.search(r"qcbs|quality (?:and|cum|&) cost", bt):
        rep.add("method", "the RFP describes an L1 / least-cost selection, not QCBS")
    for note in rubric.get("normalisation_notes") or []:
        if "cleared weights" in note:
            rep.add("method", note)

    tick("method", t0)
    t0 = time.perf_counter()
    # D: field_sources resolved in code - the base RFP's value, else the latest amendment's, else a notice's;
    # documents that disagree become an ambiguity
    meta = rubric.setdefault("tender_meta", {})
    corrections["slabs_deduped"] += sum(1 for n in rubric.get("normalisation_notes") or [] if "duplicate slab" in n)
    base_files = {p.file.lower() for p in base}
    amend_names = [n for n, _ in sources.amendments]
    field_sources = meta.get("field_sources") if isinstance(meta.get("field_sources"), dict) else {}
    for fld, entries in field_sources.items():
        entries = [e for e in (entries if isinstance(entries, list) else []) if isinstance(e, dict)
                   and e.get("value") not in (None, "", [], {})]
        if not entries or fld == "field_sources":
            continue

        def rank(e: dict) -> int:
            """base RFP > later amendment > earlier amendment > anything else (a notice / unknown file)."""
            name = str(e.get("file") or "").lower()
            stem = name.rsplit(".", 1)[0]
            if name in base_files or (stem and any(stem in b or b.rsplit(".", 1)[0] in name for b in base_files)):
                return 10_000
            for i, n in enumerate(amend_names):
                low = n.lower()
                if name == low or (stem and (stem in low or low.rsplit(".", 1)[0] in name)):
                    return 1_000 + i
            return 0

        chosen = max(entries, key=rank)
        others = []
        for e in entries:  # documents that state a different value BY MEANING (format differences are not conflicts)
            if not same_value(e["value"], chosen["value"]) and not any(same_value(e["value"], o["value"]) for o in others):
                others.append(e)
        if others:
            rubric.setdefault("ambiguities", []).append({
                "page": f"{chosen.get('file')} {chosen.get('page') or ''}".strip(),
                "quote": str(chosen.get("quote") or chosen["value"]),
                "issue": f"{fld}: {chosen.get('file')} says {chosen['value']!r}; " + "; ".join(
                    f"{e.get('file')} says {e['value']!r}" for e in others) + f" - {chosen.get('file')} is used",
                "origin": "validation"})
            corrections["source_conflicts"] += 1
            rep.add("source_conflict", f"{fld}: documents disagree; the value from {chosen.get('file')} is used")
        current = meta.get(fld)
        lower = [e["value"] for e in entries if rank(e) < rank(chosen)]
        # switch only on an explicit conflict: a scalar value that is a lower-ranked document's value
        if (not isinstance(current, (dict, list)) and not same_value(current, chosen["value"])
                and any(same_value(current, v) for v in lower)):
            meta[f"{fld}_by_model"] = current
            meta[fld] = chosen["value"]
            corrections["source_preference_applied"] += 1

    # F4: a date / amount / number in tender_meta must appear in some uploaded page, else it is nulled (not invented)
    meta = rubric.setdefault("tender_meta", {})
    all_pages = base + [p for _, pgs in sources.amendments for p in pgs]
    all_text = "\n".join(p.text for p in all_pages)
    all_dates = set(dates_in(all_text))
    all_norm = norm(all_text)
    all_digits = re.sub(r"(?<=\d)[,\s](?=\d)", "", all_norm)  # 5,900 / 5 900 -> 5900
    nulled: dict[str, Any] = {}
    all_amounts = amounts_in(all_text)
    meta_evidence: dict[str, str] = {}
    # R2: only dates and money amounts are ever nulled, and only when no form of them is on any uploaded page
    for fld in ("original_submission_date", "final_submission_date", "original_bid_open_date", "final_bid_open_date",
                "tender_fee", "tender_processing_fee", "processing_fee", "emd_amount", "bid_validity_days",
                "estimated_value"):
        value = meta.get(fld)
        if value in (None, "") or isinstance(value, (bool, dict, list)):
            continue
        ds = dates_in(value)
        if ds:
            ok = all(d in all_dates for d in ds)
        else:
            nums = [num(x) for x in re.findall(r"\d[\d,\s]*(?:\.\d+)?", str(value).strip())]
            nums = [x for x in nums if x is not None]
            ok = (not nums or all(number_in(x, all_norm) or number_in(x, all_digits) for x in nums)
                  or bool(amounts_in(value) & all_amounts - {0.0}))
        meta_evidence[fld] = "found" if ok else "not_in_documents"
        if not ok:
            nulled[fld] = value
            meta[fld] = None
            rep.add("value_not_in_documents", f"tender_meta.{fld} {value!r} does not appear in any uploaded page; set to null")

    tick("nulling", t0)
    t0 = time.perf_counter()
    # R2: text / structured fields are never nulled for lack of a quote: kept, with an evidence status and a warning
    for fld in ("work_location", "submission_mode", "consortium_jv_allowed", "mse_startup_relaxations",
                "contract_duration", "performance_security", "pre_bid_meeting", "scope_summary", "domain_keywords"):
        if meta.get(fld) in (None, "", {}, []):
            continue
        if fld in ("scope_summary", "domain_keywords"):
            meta_evidence[fld] = "summary"
            continue
        quotes = [e.get("quote") for e in field_sources.get(fld) or [] if isinstance(e, dict) and isinstance(e.get("quote"), str)]
        found = any(q and (find_text(q, all_pages, True) or snap_quote(q, all_pages)) for q in quotes)
        meta_evidence[fld] = "quote_found" if found else ("quote_not_found" if quotes else "no_evidence_quote")
        if not found:
            rep.add("meta_evidence", f"tender_meta.{fld}: {meta_evidence[fld].replace('_', ' ')}; kept - check it "
                                     "against the tender")

    # G: an opening date before the submission deadline is impossible (an extension that did not restate it)
    fo, fs = dates_in(meta.get("final_bid_open_date")), dates_in(meta.get("final_submission_date"))
    if fo and fs and fo[0] < fs[0]:
        nulled["final_bid_open_date"] = meta["final_bid_open_date"]
        rep.add("dates", f"tender_meta.final_bid_open_date {meta['final_bid_open_date']!r} is before the final submission "
                         f"deadline {meta['final_submission_date']!r}; set to null")
        meta["final_bid_open_date"] = None
        corrections["impossible_dates_nulled"] += 1
    corrections["values_nulled"] += len(nulled)

    tick("dates", t0)
    t0 = time.perf_counter()
    # F2 / R3 / R4: what is not a change. An amendment-type file (corrigendum, addendum, pre-bid reply ...) usually
    # states only the NEW text, so its entries are dropped only when before == after or the reply carries no new text.
    # A notice / portal page's entry is also dropped when its 'after' is what the base RFP already says.
    kept, dropped = [], []
    base_all = sources.base_text()
    amend_names = [n for n, _ in sources.amendments]
    for c in rubric.get("corrigenda_changes") or []:
        before, after = c.get("before"), c.get("after")
        reason = ""
        kind_ = file_kind(c.get("source_file"), sources)
        if c.get("not_a_change"):
            reason = str(c["not_a_change"])
        elif same_meaning(before, after):
            reason = "restated: before and after mean the same"
        elif non_change_reply(after):
            reason = "reply without new text (as per RFP / no change / refer corrigendum)"
        elif _NO_VALUE.search(str(after or "")) and not dates_in(after) and not amounts_in(str(after or "")):
            reason = "no new value: the entry says the document does not state one"
        elif kind_ == "notice":
            reason = "notice without amendment wording: a source of tender details, not an amendment"
        elif (not str(before or "").strip() or _NOT_STATED.match(str(before or ""))) and after and any(
                same_meaning(after, v) for v in meta.values() if isinstance(v, (str, int, float)) and not isinstance(v, bool)
                and str(v).strip()) and (_value_found(after, base_all) or any(
                _value_found(after, sources.amendment_text(n)) for n in amend_names if file_kind(n, sources) == "notice")):
            reason = "fill: equals the tender detail already taken from the RFP / a notice"
        elif _NOT_STATED.match(str(before or "")) and after and (
                _value_found(after, base_all) or any(_value_found(after, sources.amendment_text(n))
                                                     for n in amend_names if file_kind(n, sources) == "notice")):
            reason = "fill, not an amendment: the value is already stated in the RFP / a notice"
            label = f"{c.get('clause_ref') or ''} {after}".lower()
            for fld, pat in _META_FOR_CHANGE:
                if re.search(pat, label) and meta.get(fld) in (None, ""):
                    meta[fld] = after  # the value goes into tender_meta instead
                    corrections["meta_filled_from_change"] += 1
                    break
        if reason:
            dropped.append(dict(c, drop_reason=reason))
        else:
            kept.append(c)
    for c in dropped:
        rep.add("restated_not_change", f"not a change ({c['drop_reason']}): {c.get('source_file')}: "
                                       f"{str(c.get('before'))[:60]!r} -> {str(c.get('after'))[:60]!r}; removed from corrigenda_changes")
    rubric["corrigenda_changes"] = kept
    corrections["changes_dropped"] += len(dropped)

    # (e) amendments
    sched_base = schedule(sources.base_text())
    chains: dict[str, list[tuple[str, date]]] = {}
    for kind in ("submission", "opening"):
        vals = sched_base.get(kind) or []
        chains[kind] = [("base RFP", vals[0])] if len(vals) == 1 else []
        if len(vals) > 1:
            rep.add("dates", f"the base RFP gives {len(vals)} different {kind} dates ({', '.join(map(fmt, vals))})")
    changes = kept
    amend_names = [n for n, _ in sources.amendments]
    for i, (name, pages) in enumerate(sources.amendments):
        sched = schedule("\n".join(p.text for p in pages))
        for kind, label in (("submission", "bid submission deadline"), ("opening", "bid opening date")):
            vals = sched.get(kind) or []
            if len(vals) != 1:
                continue
            new = vals[0]
            prev = chains[kind][-1][1] if chains[kind] else None
            chains[kind].append((name, new))
            if prev is not None and new == prev:
                continue
            entries = [c for c in changes
                       if new in dates_in(c.get("after")) and _match_amendment(c.get("source_file"), sources) == i]
            step = f"{fmt(prev)} -> {fmt(new)}" if prev else f"-> {fmt(new)}"
            if not entries:
                rep.add("amendment_missing_change", f"missing change entry: {label} {step} set by {name}")
            elif prev is not None and not any(prev in dates_in(c.get("before")) for c in entries):
                rep.add("amendment_change", f"{label} change by {name}: 'before' should be {fmt(prev)} (the value it "
                                            f"replaces), the entry says {entries[0].get('before')!r}")
    for c in changes:
        ai = _match_amendment(c.get("source_file"), sources)
        tag = f"change ({c.get('source_file')}: {str(c.get('before'))[:40]!r} -> {str(c.get('after'))[:40]!r})"
        if ai is None:
            rep.add("amendment_change", f"{tag} cites a file that is not an uploaded amendment")
            continue
        if not _value_found(c.get("after"), sources.amendment_text(amend_names[ai])):
            rep.add("amendment_change", f"{tag}: the 'after' value is not in {amend_names[ai]}")
        earlier = sources.base_text() + "\n" + "\n".join(sources.amendment_text(n) for n in amend_names[:ai])
        if c.get("before") and not _value_found(c.get("before"), earlier):
            rep.add("amendment_change", f"{tag}: the 'before' value is not in the base RFP or an earlier amendment")
        impact = norm(c.get("impact"))
        if impact and impact != "date" and not find_text(c.get("after") or "", sources.amendments[ai][1]):
            rep.add("amendment_change", f"{tag}: {impact} change that {amend_names[ai]} does not actually contain")
    meta = rubric.get("tender_meta") or {}
    if sources.amendments:
        from .amend import apply_dates  # noqa: PLC0415

        quoted: dict[str, list] = {}
        for _, pgs in sources.amendments:
            for kind_, ds in schedule("\n".join(p.text for p in pgs)).items():
                quoted.setdefault(kind_, []).extend(ds)
        for note in apply_dates(rubric, amend_names, sched_base, quoted):
            corrections["dates_from_accepted_changes"] += 1
            rep.add("final_dates", note, severity="info")
    key_dates: dict[str, Any] = {}
    for kind, fld in (("submission", "final_submission_date"), ("opening", "final_bid_open_date")):
        chain = chains.get(kind) or []
        key_dates[kind] = [{"source": s, "date": fmt(d)} for s, d in chain]
        if chain and sources.amendments:
            want = chain[-1]
            got = dates_in(meta.get(fld))
            if want[1] not in got:
                # exact evidence: the newest amendment's labelled schedule sets the date AND a recorded change from that
                # file carries it; the model's value is missing or earlier (extensions only move dates later)
                ai = amend_names.index(want[0]) if want[0] in amend_names else None
                carrier = next((c for c in changes if ai is not None and want[1] in dates_in(c.get("after"))
                                and _match_amendment(c.get("source_file"), sources) == ai), None)
                if carrier is not None and (not got or got[0] < want[1]):
                    meta[f"{fld}_by_model"] = meta.get(fld)
                    meta[fld] = carrier.get("after")
                    corrections["final_date_from_amendment"] += 1
                    rep.add("final_dates", f"tender_meta.{fld} set to {carrier.get('after')!r}: the latest amendment "
                                           f"setting it ({want[0]}) gives {fmt(want[1])} (the model gave "
                                           f"{meta.get(f'{fld}_by_model')!r})", severity="info")
                else:
                    rep.add("final_dates", f"tender_meta.{fld} is {meta.get(fld)!r}, but the latest amendment setting it "
                                           f"({want[0]}) gives {fmt(want[1])}")

    tick("amendments", t0)
    t0 = time.perf_counter()
    # E: no amendment text and no recorded change extends the deadline -> the original deadline is the final one
    sub_chain = {d for _, d in chains.get("submission") or []}
    finals = dates_in(meta.get("final_submission_date"))
    # an entry that gives the final date records an extension, with or without the date it replaces; and an original date the
    # RFP prints as its deadline is right
    recorded = finals and any(finals[0] in dates_in(c.get("after")) for c in changes) or \
        bool(sources.amendments) and dates_in(meta.get("original_submission_date"))[:1] and dates_in(meta.get("original_submission_date"))[0] in (sched_base.get("submission") or [])
    if finals and len(sub_chain) <= 1 and not recorded and dates_in(meta.get("original_submission_date"))[:1] != finals[:1]:
        meta["original_submission_date_by_model"] = meta.get("original_submission_date")
        meta["original_submission_date"] = meta["final_submission_date"]
        corrections["original_deadline_set_to_final"] += 1
        rep.add("key_dates", "no amendment changes the submission deadline: original_submission_date set to the final "
                             f"deadline {meta['final_submission_date']!r}", severity="info")

    # (g) original submission date on a deadline line of the base text
    orig = dates_in(meta.get("original_submission_date"))
    base_sub = sched_base.get("submission") or []
    if meta.get("original_submission_date") and not (orig and orig[0] in base_sub):
        found_as = ""
        if orig:
            for d, s, e in find_dates(sources.base_text()):
                if d == orig[0]:
                    found_as = date_kind(sources.base_text(), s, 0) or "a line that is not a deadline"
                    break
        rep.add("key_dates", f"tender_meta.original_submission_date {meta.get('original_submission_date')!r} is not on a "
                             f"last-date / deadline line of the RFP" + (f" (it appears as: {found_as})" if found_as else "")
                             + (f"; the RFP's deadline line gives {', '.join(map(fmt, base_sub))}" if base_sub else ""))
    elif not meta.get("original_submission_date"):
        rep.add("key_dates", "tender_meta.original_submission_date is missing"
                + (f"; the RFP's deadline line gives {', '.join(map(fmt, base_sub))}" if base_sub else ""))

    base_open = sched_base.get("opening") or []
    orig_open = dates_in(meta.get("original_bid_open_date"))
    if meta.get("original_bid_open_date") and len(base_open) == 1 and orig_open and orig_open[0] != base_open[0]:
        rep.add("key_dates", f"tender_meta.original_bid_open_date {meta.get('original_bid_open_date')!r} differs from the "
                             f"RFP's opening line ({fmt(base_open[0])})")

    tick("key_dates", t0)
    t0 = time.perf_counter()
    # (f) number words vs digits
    ambig = rubric.setdefault("ambiguities", [])
    for p in base + [pg for _, pgs in sources.amendments for pg in pgs]:
        for phrase, sentence, issue in number_word_conflicts(p.text):
            existing = [a for a in ambig if norm(phrase) in norm(a.get("quote")) or norm(phrase) in norm(a.get("issue"))]
            if existing:
                for a in existing:
                    a["confirmed_by_validation"] = True
                continue
            ambig.append({"page": sources.label([p]) if p.role == "rfp" else f"{p.file} p.{p.page}",
                          "quote": sentence, "issue": issue, "origin": "validation"})
            rep.add("ambiguity", f"{sources.label([p]) if p.role == 'rfp' else p.file}: {issue}: \"{phrase}\"")
    all_source = norm("\n".join([sources.base_text()] + [sources.amendment_text(n) for n in amend_names]))
    for path, s in _strings({k: v for k, v in rubric.items() if k not in ("ambiguities", "validation")}):
        for m in list(_WORDS_THEN_DIGITS.finditer(s)):
            if norm(m.group(0)) not in all_source:
                rep.add("rewritten_wording", f"{path}: model text {m.group(0)!r} does not appear in the tender; "
                                             f"the tender's own wording must be quoted as printed")

    tick("contradictions", t0)
    t0 = time.perf_counter()
    from .confidence import assess  # noqa: PLC0415 - confidence imports this module

    key_dates_now = {k: [{"source": s_, "date": fmt(d)} for s_, d in v] for k, v in chains.items()}
    assess(rubric, sources, rows_out, rep.warnings, problem, key_dates_now)
    tick("confidence", t0)
    status = "incomplete" if problem else "complete"
    review_rows = [r["id"] for r in rows_out if r.get("needs_review")]
    return {
        "status": status,
        "completeness_problem": problem or None,
        "technical_marks_by_rfp_row": tq_groups(rubric),
        "rows": rows_out,
        "rows_needing_review": review_rows,
        "key_dates": key_dates,
        "amendment_order": amendment_order or [],
        "nulled_fields": nulled,
        "corrections": dict(corrections),
        "timings": dict(timings),
        "dropped_changes": dropped,
        "meta_evidence": meta_evidence,
        "dropped_rows": dropped_rows,
        "warnings": rep.warnings,
        "counts": {
            "warnings": len(rep.warnings),
            "rows": len(rows_out),
            "rows_found_word_for_word": sum(1 for r in rows_out if r["evidence_status"] != "not_found_in_source"),
            "rows_page_corrected": sum(1 for r in rows_out if r["evidence_status"] == "found_on_other_page"),
            "rows_not_found": len(review_rows),
        },
    }
