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
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Iterable

from .normalise import num, rubric_problem, tq_groups
from .page_reader import UNCONF

# ---------------------------------------------------------------- text normalisation (score.py ``norm``)


def norm(s: Any) -> str:
    s = str(s or "").replace(UNCONF, "").lower()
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
                    p.get("method") or "digital", role, list(p.get("unconfirmed") or []))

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


def _choose(locs: list[list[Page]], cited: set[int], tq: bool, row_numbers: list[float]) -> list[Page]:
    def has_numbers(loc: list[Page]) -> int:
        ctx = " ".join(p.n for p in loc)
        return sum(1 for v in row_numbers if number_in(v, ctx))

    def key(loc: list[Page]):
        pages = {p.page for p in loc}
        ctx = " ".join(p.n for p in loc)
        marks_ctx = bool(_MARKS_CTX.search(ctx)) if tq else True
        dist = min((abs(a - b) for a in pages for b in cited), default=0)
        return (not marks_ctx, not (pages & cited), -has_numbers(loc), dist, min(pages))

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
    on_cited = [k for k in good if k[1] in cited]
    if on_cited:  # the cited page carries the row's phrases: the citation stands
        good = on_cited
    best = sorted(good, key=lambda k: (-counts[k], not (k[1] in cited), min((abs(k[1] - c) for c in cited), default=0), k[1]))[0]
    return [by_key[best]], counts[best]


# ---------------------------------------------------------------- (b) numbers per row


def _row_numbers(row: dict, kind: str) -> list[tuple[str, float]]:
    vals: list[tuple[str, float]] = []
    if kind == "tq":
        if num(row.get("max_marks")) is not None:
            vals.append(("max_marks", num(row.get("max_marks"))))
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
    return any(v in ctx for v in (f"{a}-{b[-2:]}", f"{a}-{a[:2]}{b[-2:]}", f"{a}/{b[-2:]}", f"{a}-{b}"))


# ---------------------------------------------------------------- dates


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_DATE_RE = re.compile(
    r"(?<!\d)(?:(\d{1,2})[./-](\d{1,2})[./-](\d{4})|(\d{4})-(\d{2})-(\d{2})"
    r"|(\d{1,2})(?:st|nd|rd|th)?[\s\-/.]+([A-Za-z]{3,9})\.?[\s\-/.,]+(\d{4})"
    r"|([A-Za-z]{3,9})\.?[\s\-/.]+(\d{1,2})(?:st|nd|rd|th)?,?[\s\-/.]+(\d{4}))(?!\d)"
)


def _mk(y: Any, m: Any, d: Any) -> date | None:
    try:
        return date(int(y), int(m), int(d))
    except (TypeError, ValueError):
        return None


def find_dates(text: str) -> list[tuple[date, int, int]]:
    out = []
    for m in _DATE_RE.finditer(text or ""):
        g = m.groups()
        d = None
        if g[0]:
            d = _mk(g[2], g[1], g[0])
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
    w = text[max(prev_end, start - 90):start].lower()
    if re.search(r"pre-?\s?bid|quer|clarification", w):
        return "prebid"
    if "start" in w:
        return "start"
    if re.search(r"\bopen", w):
        return "financial_opening" if "financ" in w else "opening"
    if re.search(r"last date|deadline|due date|closing date|end date", w):
        return "submission"
    return ""


def schedule(text: str) -> dict[str, list[date]]:
    out: dict[str, list[date]] = {}
    prev = 0
    for d, s, e in find_dates(text):
        k = date_kind(text, s, prev)
        prev = e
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


def validate(rubric: dict, sources: Sources, amendment_order: list[dict] | None = None) -> dict:
    rep = Report()
    rows_out: list[dict] = []
    base = sources.base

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
            if not locs:  # an amended row may be printed only in the amendment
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
            info: dict[str, Any] = {"id": rid, "kind": kind, "warnings": []}
            if match_kind:
                info["match"] = match_kind
            if locs:
                loc = _choose(locs, cited, kind == "tq", numbers)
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
            else:
                info.update(evidence_status="not_found_in_source", verification_status="source_mismatch", pages=[])
                row["needs_review"] = True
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
            ctx = " ".join(p.n for p in ctx_pages)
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

    # (c) completeness
    problem = rubric_problem(rubric)
    if problem:
        rep.add("completeness", f"rubric incomplete: {problem}", severity="blocking")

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

    # F4: a date / amount / number in tender_meta must appear in some uploaded page, else it is nulled (not invented)
    meta = rubric.setdefault("tender_meta", {})
    all_pages = base + [p for _, pgs in sources.amendments for p in pgs]
    all_text = "\n".join(p.text for p in all_pages)
    all_dates = set(dates_in(all_text))
    all_norm = norm(all_text)
    all_digits = re.sub(r"(?<=\d)[,\s](?=\d)", "", all_norm)  # 5,900 / 5 900 -> 5900
    nulled: dict[str, Any] = {}
    for fld in ("original_submission_date", "final_submission_date", "original_bid_open_date", "final_bid_open_date",
                "tender_fee", "tender_processing_fee", "emd_amount", "bid_validity_days"):
        value = meta.get(fld)
        if value in (None, "") or isinstance(value, bool):
            continue
        ds = dates_in(value)
        if ds:
            ok = all(d in all_dates for d in ds)
        else:
            nums = [num(x) for x in re.findall(r"\d[\d,\s]*(?:\.\d+)?", str(value).strip())]
            nums = [x for x in nums if x is not None]
            ok = not nums or all(number_in(x, all_norm) or number_in(x, all_digits) for x in nums)
        if not ok:
            nulled[fld] = value
            meta[fld] = None
            rep.add("value_not_in_documents", f"tender_meta.{fld} {value!r} does not appear in any uploaded page; set to null")

    # F2: entries that restate the tender's own details are not changes
    kept, dropped = [], []
    base_all = sources.base_text()
    for c in rubric.get("corrigenda_changes") or []:
        before, after = c.get("before"), c.get("after")
        restated = (not str(before or "").strip() or norm(before) == norm(after)
                    or (not _value_found(before, base_all) and after and _value_found(after, base_all)
                        and not any(d not in set(dates_in(base_all)) for d in dates_in(after))))
        (dropped if restated else kept).append(c)
    for c in dropped:
        rep.add("restated_not_change", f"restated, not a change: {c.get('source_file')}: "
                                       f"{str(c.get('before'))[:60]!r} -> {str(c.get('after'))[:60]!r}; removed from corrigenda_changes")
    rubric["corrigenda_changes"] = kept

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
    key_dates: dict[str, Any] = {}
    for kind, fld in (("submission", "final_submission_date"), ("opening", "final_bid_open_date")):
        chain = chains.get(kind) or []
        key_dates[kind] = [{"source": s, "date": fmt(d)} for s, d in chain]
        if chain and sources.amendments:
            want = chain[-1]
            got = dates_in(meta.get(fld))
            if want[1] not in got:
                rep.add("final_dates", f"tender_meta.{fld} is {meta.get(fld)!r}, but the latest amendment setting it "
                                       f"({want[0]}) gives {fmt(want[1])}")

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
        "dropped_changes": dropped,
        "warnings": rep.warnings,
        "counts": {
            "warnings": len(rep.warnings),
            "rows": len(rows_out),
            "rows_found_word_for_word": sum(1 for r in rows_out if r["evidence_status"] != "not_found_in_source"),
            "rows_page_corrected": sum(1 for r in rows_out if r["evidence_status"] == "found_on_other_page"),
            "rows_not_found": len(review_rows),
        },
    }
