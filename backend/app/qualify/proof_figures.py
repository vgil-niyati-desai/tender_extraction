"""Figures, dates and periods of a condition and of quoted papers, read by code for proof_check.py. Written apart from patterns.py on
purpose: the second judge must not share the readers of the checks it judges. Every reader says None / [] when it is not sure."""
from __future__ import annotations

import re
from datetime import date

WORDS = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
                                    "seventeen eighteen nineteen twenty".split())}
WORDS.update(thirty=30, forty=40, fifty=50, sixty=60, seventy=70, eighty=80, ninety=90, hundred=100, dozen=12, couple=2, pair=2, decade=10,
             single=1, both=2, twice=2, double=2, half=0.5)
_NW = "|".join(sorted(WORDS, key=len, reverse=True))
NUMBER = rf"(?:\d[\d,]*(?:\.\d+)?|half\s+a\s+dozen|(?:{_NW})(?:[\s-]+(?:{_NW}))*)"
UNITS = {"crore": 1e7, "crores": 1e7, "cr": 1e7, "crs": 1e7, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "million": 1e6, "millions": 1e6,
         "mn": 1e6, "billion": 1e9, "bn": 1e9, "thousand": 1e3}
_UNIT = r"(?:crores?|crs?|lakhs?|lacs?|millions?|mn|billion|bn|thousand)\b"
_CUR = r"(?<![A-Za-z])(?:Rs\b\.?|INR\b|₹|Rupees\b|USD\b|US\s?\$|\$|€|EUR\b|NRs\b\.?|NPR\b|£|GBP\b)"
MONEY = re.compile(rf"(?P<cur>{_CUR})\s*(?P<n>{NUMBER})\s*(?:\(\s*\w+\s*\)\s*)?(?:/-)?\s*(?P<unit>{_UNIT})?|(?<![\w.,-])(?P<n2>{NUMBER})\s*(?:\(\s*\w+\s*\)\s*)?(?P<unit2>{_UNIT})"
                   , re.I)
MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_M = r"(?P<{0}>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
DATES = [re.compile(r"(?<!\d)(?P<y>(?:19|20)\d\d)-(?P<m>\d\d)-(?P<d>\d\d)(?!\d)"),
         re.compile(r"(?<!\d)(?P<d>\d{1,2})\s*[./-]\s*(?P<m>\d{1,2})\s*[./-]\s*(?P<y>(?:19|20)\d\d)(?!\d)"),
         re.compile(r"(?<!\d)(?P<d>\d{1,2})\s*(?:st|nd|rd|th)?\s*(?:day\s+of\s+)?[\s,.\-/]*" + _M.format("mon") + r"['’]?[\s,.\-/]*(?P<y>(?:19|20)\d\d)(?!\d)", re.I),
         re.compile(_M.format("mon") + r"\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?\s*,?\s*(?P<y>(?:19|20)\d\d)(?!\d)", re.I),
         re.compile(r"(?<!\d)(?P<d>\d{1,2})(?:st|nd|rd|th)?[\s.\-/]*" + _M.format("mon") + r"[\s,.\-/]*['’]?(?P<y>\d\d)(?![\d,])", re.I),
         re.compile(r"(?<![\d.,/-])(?P<d>\d{1,2})[./-](?P<m>\d{1,2})[./-](?P<y>\d\d)(?![\d.,/-]*\d)")]
MONTH_YEAR = re.compile(_M.format("mon") + r"['’]?[\s,.\-/]*(?P<y>(?:19|20)\d\d)(?!\d)", re.I)
FY = re.compile(r"(?<![\d/.-])(?:FY\s*:?\s*|F\.\s?Y\.?\s*)?(?P<a>(?:19|20)?\d\d)\s*[-–—/]\s*(?P<b>(?:19|20)?\d\d)(?![\d/-]|\.\d)", re.I)
CIN = re.compile(r"\b[LU]\s?\d{5}\s?[A-Z]{2}\s?((?:19|20)\d\d)\s?[A-Z]{3}\s?\d{6}\b")


def number(s: str) -> float | None:
    s = re.sub(r"\bhalf\s+a\s+dozen\b", "six", s.strip().lower())
    if re.match(r"\d", s):
        try:
            return float(s.replace(",", ""))
        except ValueError:
            return None
    total, last = 0.0, 0.0
    for w in re.split(r"[\s-]+", s):
        if w not in WORDS:
            return None
        n = WORDS[w]
        if w == "hundred" or (w == "dozen" and last):
            last = (last or 1) * n
        else:
            last += n
    return total + last


def dates(text: str) -> list[tuple[int, int, date]]:
    """(start, end, day) of every full date."""
    out: list[tuple[int, int, date]] = []
    for rx in DATES:
        for m in rx.finditer(text):
            if any(a < m.end() and m.start() < b for a, b, _ in out):
                continue
            g = m.groupdict()
            month = MONTHS[g["mon"].lower()[:3]] if g.get("mon") else int(g["m"])
            year = int(g["y"]) if len(g["y"]) == 4 else 2000 + int(g["y"])
            try:
                out.append((m.start(), m.end(), date(year, month, int(g["d"]))))
            except ValueError:
                continue
    for m in _IN_WORDS.finditer(text):  # 'TWELFTH day of SEPTEMBER NINETEEN NINETY SEVEN'
        y = [WORDS[w] for w in re.findall(r"[a-z]+", m["y"].lower()) if w in WORDS and w != "hundred"]
        year = (2000 + sum(y[1:]) if "thousand" in m["y"].lower() else y[0] * 100 + sum(y[1:])) if y else 0
        if 1900 < year < 2100:
            out.append((m.start(), m.end(), month_end(year, MONTHS[m["mon"].lower()[:3]])))
    return sorted(out)


_IN_WORDS = re.compile(r"\bday\s+of\s+" + _M.format("mon") + rf"[\s,]+(?P<y>(?:(?:{_NW}|thousand|and)[\s-]*){{2,6}})", re.I)


def month_end(year: int, month: int) -> date:
    return date(year + (month == 12), month % 12 + 1, 1).fromordinal(date(year + (month == 12), month % 12 + 1, 1).toordinal() - 1)


def month_years(text: str) -> list[tuple[int, int, date]]:
    """'March 2025' without a day, as the last day of that month."""
    full = dates(text)
    return [(m.start(), m.end(), month_end(int(m["y"]), MONTHS[m["mon"].lower()[:3]])) for m in MONTH_YEAR.finditer(text)
            if not any(a < m.end() and m.start() < b for a, b, _ in full)]


def years(text: str) -> list[tuple[int, int, int]]:
    """(start, end, first year) of every financial-year label ('2023-24', '22-23', 'year ended 31.03.2024')."""
    taken = [(a, b) for a, b, _ in dates(text)]
    out = []
    for m in FY.finditer(text):
        if any(a < m.end() and m.start() < b for a, b in taken):
            continue
        a, b = m["a"], m["b"]
        first = int(a) if len(a) == 4 else 2000 + int(a)
        if (first + 1) % 100 == int(b) % 100 and 1990 <= first <= 2045 and (len(a) == 4 or re.search(r"(?:19|20)\d\d\s*[-–—/]\s*\d\d|F\.?\s?Y|financial", text, re.I)):
            out.append((m.start(), m.end(), first))
    for m in re.finditer(r"\b(?:FY|F\.\s?Y\.?)\s*['’]?\s*(?:20)?(\d\d)(?!\s*[-–—/]?\s*\d)", text, re.I):  # 'FY24' ends in March 2024
        if not any(a < m.end() and m.start() < b for a, b, _ in out):
            out.append((m.start(), m.end(), 1999 + int(m[1])))
    for a, b, d in dates(text) + month_years(text):
        if (d.month, d.day) == (3, 31):
            out.append((a, b, d.year - 1))
    return sorted(out)


def money(text: str) -> list[tuple[int, int, float, str]]:
    """(start, end, amount, currency) of every amount with a currency or a unit; the amount in words after one is not a second one."""
    out = []
    in_words = [(m.start(), m.end()) for m in re.finditer(r"\(\s*(?:Rs\.?|INR)?\s*Rupees\b[^)]*\)?", text, re.I)]
    for m in MONEY.finditer(text):
        n = number(m["n"] or m["n2"])
        if n is None:
            continue
        unit = (m["unit"] or m["unit2"] or "").lower()
        cur = re.sub(r"[\s.]", "", m["cur"] or "").upper()
        cur = "INR" if cur in ("", "RS", "INR", "₹", "RUPEES") else "USD" if cur in ("USD", "US$", "$") else cur
        before = text[:m.start()].rstrip(" (")
        if out and any(a <= m.start() < b for a, b in in_words):  # the amount said again in words
            out[-1] = (out[-1][0], max(b for a, b in in_words if a <= m.start() < b), *out[-1][2:])
            continue
        if out and (m["cur"] or "").lower() == "rupees" and out[-1][1] >= len(before.rstrip("/-. ")) - 3:
            out[-1] = (out[-1][0], m.end(), *out[-1][2:])
            continue
        out.append((m.start(), m.end(), n * UNITS.get(unit, 1.0), cur))
    return out


def plain_amounts(text: str) -> list[tuple[int, int, float]]:
    """Numbers of a table cell that are amounts by their form: 58,00,00,000 or 5,800.00 or (1,23,456). Bracketed or minus = negative."""
    skip = [(a, b) for a, b, _ in dates(text)] + [(a, b) for a, b, _ in years(text)]
    out = []
    for m in re.finditer(r"(?<![\w.,/-])(?P<s>[(\-])?(?P<n>\d{1,3}(?:,\s?\d{2,3})+(?:\.\d+)?|\d+\.\d{1,2}|\d{5,})(?!\w|/(?!\s*-)|-|[.,]\d)\s*\)?", text):
        if any(a < m.end("n") and m.start("n") < b for a, b in skip):
            continue
        out.append((m.start("n"), m.end("n"), float(re.sub(r"[,\s]", "", m["n"])) * (-1 if m["s"] else 1)))
    return out


def years_between(a: date, b: date) -> float:
    return b.year - a.year - ((b.month, b.day) < (a.month, a.day)) + 0.0


def back(day: date, n: int, months: bool = False) -> date:
    total = day.year * 12 + day.month - 1 - (n if months else 12 * n)
    y, m = divmod(total, 12)
    return date(y, m + 1, min(day.day, month_end(y, m + 1).day))


def last_years(end: date, n: int) -> list[int]:
    """First years of the last n financial years completed on or before a day."""
    done = end.year - 1 if (end.month, end.day) >= (3, 31) else end.year - 2
    return [done - i for i in range(n)][::-1]


def table_year(page: str, at: int) -> int | None:
    """The financial year of an amount from the page itself: the year label of its own row, else its column under a row of year labels."""
    cells = plain_amounts(page)
    i = next((k for k, c in enumerate(cells) if c[0] <= at < c[1]), None)
    marks = [m for m in years(page) if m[1] <= at]
    if i is None or not marks:
        return None
    if marks[-1][1] > (cells[i - 1][1] if i else 0) and at - marks[-1][1] < 80:  # nothing but this amount since the label: '2023-24 | 58,00,00,000'
        if len(marks) < 2 or re.search(r"[A-Za-z]{4,}|\n.*\n", page[marks[-2][1]:marks[-1][0]]) or cells and any(marks[-2][1] <= c[0] < marks[-1][0] for c in cells):
            return marks[-1][2]
    lo = i
    while lo and not re.search(r"[A-Za-z]{2,}", page[cells[lo - 1][1]:cells[lo][0]]):
        lo -= 1
    hi = i
    while hi + 1 < len(cells) and not re.search(r"[A-Za-z]{2,}", page[cells[hi][1]:cells[hi + 1][0]]):
        hi += 1
    row = [c for c in cells[lo:hi + 1]]
    heads: list[list[tuple[int, int, int]]] = []
    for m in marks:
        if heads and not re.search(r"[A-Za-z]{4,}", re.sub(r"(?i)year|ended|march|as at|as on|audited|rs|inr", "", page[heads[-1][-1][1]:m[0]])) and m[0] - heads[-1][-1][1] < 60:
            heads[-1].append(m)
        else:
            heads.append([m])
    head = next((h for h in reversed(heads) if len(h) == len(row) and len(h) > 1), None)
    return head[i - lo][2] if head else None
