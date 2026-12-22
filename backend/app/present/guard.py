"""Number guard for LLM-written display text.

Every number, amount, date, time, percentage and financial year in a generated field must also appear in the
source data of the row it describes. Both sides are reduced to canonical tokens first, so equivalent forms match:

- ₹ / Rs / INR prefixes are ignored; Indian (1,00,000) and western (100,000) digit grouping both parse;
- lakh / lac / crore / Cr / million scale words: "₹50 lakh" is 5000000 and matches "50,00,000", "5000000" or
  "INR 50 Lakhs" in the source (a source "50 lakh" also offers the bare 50);
- decimals compare numerically (20.0 == 20), percentages compare as numbers;
- financial years: 2023-24 == 2023-2024 == FY 2023-24;
- dates: 12 Aug 2026 == 12.08.2026 == 12/08/26 == 2026-08-12; "12 Aug" matches any source date on 12 Aug;
- times: 3 PM == 3:00 PM == 15:00 (Hrs);
- number words (two .. ninety) are read as numbers.

A token with no equal in the source rejects the field. When in doubt the guard rejects: the UI then shows the
deterministic text built from the rubric, which is always safe.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4, "may": 5,
    "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_MONTH = r"(?P<mon>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
SCALES = {
    "lakh": Decimal(10) ** 5, "lakhs": Decimal(10) ** 5, "lac": Decimal(10) ** 5, "lacs": Decimal(10) ** 5,
    "crore": Decimal(10) ** 7, "crores": Decimal(10) ** 7, "cr": Decimal(10) ** 7, "crs": Decimal(10) ** 7,
    "million": Decimal(10) ** 6, "mn": Decimal(10) ** 6, "billion": Decimal(10) ** 9, "bn": Decimal(10) ** 9,
}
WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
}
# "one" is too often a pronoun ("at least one of") to be checked in generated text; the source still offers it.
_GENERATED_WORDS = {w: v for w, v in WORDS.items() if w not in {"one", "hundred"}}

# Western grouping first (1,000,000), then Indian (1,00,000), then plain digits; optional decimals.
_NUM = r"(?:\d{1,3}(?:,\d{3})+(?![\d,])|\d{1,3}(?:,\d{2})+,\d{3}(?![\d,])|\d+)(?:\.\d+)?"
_LEFT = r"(?<![\d,])(?<!\d\.)"

_DATE_NUMERIC = re.compile(rf"{_LEFT}(?P<d>\d{{1,2}})[./-](?P<m>\d{{1,2}})[./-](?P<y>\d{{4}}|\d{{2}})(?!\d|\.\d)")
_DATE_ISO = re.compile(rf"{_LEFT}(?P<y>\d{{4}})-(?P<m>\d{{1,2}})-(?P<d>\d{{1,2}})(?!\d)")
_DATE_DMY = re.compile(rf"{_LEFT}(?P<d>\d{{1,2}})(?:st|nd|rd|th)?[\s-]*(?:of\s+)?{_MONTH}\.?(?:[\s,-]*(?P<y>\d{{4}}))?(?![a-z])",
                       re.I)
_DATE_MDY = re.compile(rf"(?<![a-z]){_MONTH}\.?\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<y>\d{{4}}))?(?!\d)", re.I)
_MONTH_YEAR = re.compile(rf"(?<![a-z]){_MONTH}\.?,?\s*(?P<y>\d{{4}})(?!\d)", re.I)
_TIME_COLON = re.compile(r"(?<![\d.:])(?P<h>\d{1,2})[:.](?P<mi>\d{2})\s*(?P<ap>[ap]\.?\s?m\.?|hrs?\b|hours\b)?", re.I)
_TIME_AMPM = re.compile(r"(?<![\d.:])(?P<h>\d{1,2})\s*(?P<ap>[ap]\.?\s?m\.?)(?![a-z])", re.I)
_FY = re.compile(r"(?<!\d)(?<!\d[.])(?:fy\s*)?(?P<a>(?:19|20)\d{2})\s*[-–/]\s*(?P<b>(?:19|20)?\d{2})(?!\d|\.\d)", re.I)
_SCALED = re.compile(rf"{_LEFT}(?P<n>{_NUM})\s*(?P<s>lakhs?|lacs?|crores?|crs?|million|mn|billion|bn)\.?(?![a-z])", re.I)
_PLAIN = re.compile(rf"{_LEFT}(?P<n>{_NUM})")
_WORD = re.compile(r"(?<![a-z-])(?P<w>" + "|".join(sorted(WORDS, key=len, reverse=True)) + r")(?![a-z-])", re.I)


@dataclass(frozen=True)
class Token:
    kind: str  # num | date | md | my | time | fy
    value: tuple
    text: str


def _dec(text: str) -> Decimal | None:
    try:
        return Decimal(text.replace(",", "")).normalize()
    except InvalidOperation:
        return None


def _year(y: str) -> int:
    v = int(y)
    return v + 2000 if v < 100 else v


def _valid_date(y: int, m: int, d: int) -> bool:
    return 1 <= m <= 12 and 1 <= d <= 31 and 1900 <= y <= 2100


def _hour(h: int, ap: str | None) -> int:
    ap = (ap or "").lower().replace(".", "").replace(" ", "")
    if ap == "pm" and h < 12:
        return h + 12
    if ap == "am" and h == 12:
        return 0
    return h


def tokens(text: str, generated: bool = False) -> list[Token]:
    """Canonical number tokens in ``text``, most specific patterns first (a matched span is blanked out)."""
    s = str(text or "")
    out: list[Token] = []

    def take(pattern: re.Pattern, make) -> None:
        nonlocal s
        pieces, last = [], 0
        for m in pattern.finditer(s):
            made = make(m)
            if made is None:
                continue
            out.extend(made)
            pieces.append(s[last:m.start()] + " " * (m.end() - m.start()))
            last = m.end()
        pieces.append(s[last:])
        s = "".join(pieces)

    def numeric_date(m):
        d, mo, y = int(m["d"]), int(m["m"]), _year(m["y"])
        return [Token("date", (y, mo, d), m[0])] if _valid_date(y, mo, d) else None

    def text_date(m):
        d, mo = int(m["d"]), MONTHS[m["mon"].lower()]
        if not 1 <= d <= 31:
            return None
        if m["y"]:
            return [Token("date", (int(m["y"]), mo, d), m[0])]
        return [Token("md", (mo, d), m[0])]

    def month_year(m):
        return [Token("my", (int(m["y"]), MONTHS[m["mon"].lower()]), m[0])]

    def time_colon(m):
        h, mi = int(m["h"]), int(m["mi"])
        if m[0][len(m["h"])] == "." and not m["ap"]:
            return None  # 3.00 without am/pm/hrs is a decimal, not a time
        if h > 23 or mi > 59:
            return None
        return [Token("time", (_hour(h, m["ap"]), mi), m[0])]

    def time_ampm(m):
        h = int(m["h"])
        return [Token("time", (_hour(h, m["ap"]), 0), m[0])] if 1 <= h <= 12 else None

    def fy(m):
        a, b = int(m["a"]), m["b"]
        bb = int(b) if len(b) == 4 else (a // 100) * 100 + int(b)
        if bb != a + 1:
            return None  # a range such as 2020-2025: read as two plain numbers
        return [Token("fy", (a, bb), m[0])]

    def scaled(m):
        n = _dec(m["n"])
        if n is None:
            return None
        return [Token("num", ((n * SCALES[m["s"].lower().rstrip(".")]).normalize(),), m[0])] + (
            [] if generated else [Token("num", (n,), m["n"])])

    def plain(m):
        n = _dec(m["n"])
        return [Token("num", (n,), m[0])] if n is not None else None

    def word(m):
        table = _GENERATED_WORDS if generated else WORDS
        w = m["w"].lower()
        return [Token("num", (Decimal(table[w]),), m[0])] if w in table else None

    take(_DATE_ISO, numeric_date)
    take(_DATE_NUMERIC, numeric_date)
    take(_DATE_DMY, text_date)
    take(_DATE_MDY, text_date)
    take(_MONTH_YEAR, month_year)
    take(_TIME_COLON, time_colon)
    take(_TIME_AMPM, time_ampm)
    take(_FY, fy)
    take(_SCALED, scaled)
    take(_PLAIN, plain)
    take(_WORD, word)
    return out


def _flatten(value: Any) -> Iterable[str]:
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, dict):
        for v in value.values():
            yield from _flatten(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _flatten(v)
    else:
        yield str(value)


def _unit_scaled(value: Any) -> Iterable[Decimal]:
    """Numbers in a dict whose ``unit`` names a scale (numeric_rule {"min_value": 5, "unit": "INR_Cr"})."""
    if isinstance(value, dict):
        unit = str(value.get("unit") or "").lower()
        scale = next((SCALES[w] for w in re.split(r"[^a-z]+", unit) if w in SCALES), None)
        for v in value.values():
            if scale is not None and isinstance(v, (int, float)) and not isinstance(v, bool):
                yield (Decimal(str(v)) * scale).normalize()
            yield from _unit_scaled(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _unit_scaled(v)


class Source:
    """The canonical token set of one row's source data."""

    def __init__(self, *values: Any):
        self.keys: set[tuple] = set()
        for text in (t for v in values for t in _flatten(v)):
            for tok in tokens(text):
                self._add(tok)
        for n in (n for v in values for n in _unit_scaled(v)):
            self.keys.add(("num", n))

    def _add(self, tok: Token) -> None:
        self.keys.add((tok.kind, *tok.value))
        if tok.kind == "date":
            y, m, d = tok.value
            self.keys |= {("md", m, d), ("my", y, m), ("num", Decimal(y))}
        elif tok.kind == "my":
            self.keys.add(("num", Decimal(tok.value[0])))
        elif tok.kind == "fy":
            self.keys |= {("num", Decimal(tok.value[0])), ("num", Decimal(tok.value[1]))}

    def has(self, tok: Token) -> bool:
        return (tok.kind, *tok.value) in self.keys


_KIND_WORD = {"num": "number", "date": "date", "md": "date", "my": "date", "time": "time", "fy": "year"}


def unsupported(text: str, source: Source) -> list[Token]:
    """Tokens in generated ``text`` that the source does not contain."""
    return [tok for tok in tokens(text, generated=True) if not source.has(tok)]


def check(text: Any, source: Source, max_chars: int, max_words: int | None = None,
          allow_empty: bool = False) -> tuple[str | None, str | None]:
    """(accepted text, None) or (None, rejection reason)."""
    if not isinstance(text, str):
        return None, "empty"
    value = re.sub(r"\s+", " ", text).strip()
    if not value:
        return ("", None) if allow_empty else (None, "empty")
    if len(value) > max_chars:
        return None, f"too_long: {len(value)} chars"
    if max_words is not None and len(value.split()) > max_words:
        return None, f"too_long: {len(value.split())} words"
    bad = unsupported(value, source)
    if bad:
        return None, f"{_KIND_WORD[bad[0].kind]}_not_in_source: {bad[0].text.strip()}"
    return value, None
