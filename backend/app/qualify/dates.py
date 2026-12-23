"""One reader for dates, whatever form a paper or a tender prints them in: 31.03.2026, 11-Jan-2028, January 11, 2028, 31st March'2025,
12.11.26 (tenders only), 'March 2025' (its last day, as an end)."""
from __future__ import annotations

import calendar
import re
from datetime import date

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
     "december"], 1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9
MONTH = (r"(?:January|February|March|April|May|June|July|August|September|October|November|December|"
         r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)")
_SEP = r"[\s.,/'’\-–]*"
DAY_MONTH_YEAR = rf"\d{{1,2}}\s*(?:st|nd|rd|th)?(?:\s+(?:day\s+)?of)?{_SEP}{MONTH}(?![a-z]){_SEP}(?:19|20)\d{{2}}"
MONTH_DAY_YEAR = rf"{MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?[\s,'’]+(?:19|20)\d{{2}}"
NUMERIC = r"\d{1,2}[/.\-]\d{1,2}[/.\-](?:19|20)\d{2}"
ISO_DAY = r"(?:19|20)\d{2}-\d{2}-\d{2}"
DATE_ANY = re.compile(rf"(?<![\w/.\-])(?:{DAY_MONTH_YEAR}|{MONTH_DAY_YEAR}|{NUMERIC}|{ISO_DAY})(?!\d)", re.I)
MONTH_YEAR = re.compile(rf"(?<![\w.\-/'’])(?P<mon>{MONTH})(?![a-z]){_SEP}(?P<y>(?:19|20)\d{{2}}|(?<=['’\-])\d{{2}})(?!\d)", re.I)


def mk(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def parse_date(s: str) -> date | None:
    """The first full date of a text (day-first where it is numeric, as Indian papers are)."""
    s = (s or "").strip()
    m = re.search(rf"(\d{{1,2}})\s*(?:st|nd|rd|th)?(?:\s+(?:day\s+)?of)?{_SEP}([A-Za-z]{{3,9}})(?![a-z]){_SEP}(\d{{4}})(?!\d)", s, re.I)
    if m and m.group(2).lower() in MONTHS:
        return mk(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
    m = re.search(r"([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?[\s,'’]+(\d{4})", s)
    if m and m.group(1).lower() in MONTHS:
        return mk(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return mk(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})", s)  # Indian documents: DD/MM/YYYY
    if m:
        return mk(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    return None


_TWO_DIGIT_YEAR = re.compile(r"(?<![\d.,/\-])(\d{1,2})[./\-](\d{1,2})[./\-](\d{2})(?![\d.,/\-]*\d)")
_SHORT_YEAR = re.compile(rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?{_SEP}({MONTH})(?![a-z])[\s.,\-]*['’\-]\s*(\d{{2}})(?!\d)", re.I)


def parse_tender_date(s: str) -> date | None:
    """A tender date: the usual forms, and day-first dates with a two-digit year ('12.11.26 15:00Hrs', "31st March'25"), which in a
    tender are always 20xx."""
    d = parse_date(s or "")
    if d:
        return d
    m = _SHORT_YEAR.search(s or "")
    if m:
        return mk(2000 + int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
    m = _TWO_DIGIT_YEAR.search(s or "")
    if m:
        return mk(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1)))
    return None


def month_end(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


def parse_end(s: str) -> date | None:
    """A date that ends something: a full date, or 'March 2025' read as its last day."""
    d = parse_tender_date(s)
    if d:
        return d
    m = MONTH_YEAR.search(s or "")
    if not m:
        return None
    y = int(m.group("y"))
    return month_end(y if y > 99 else 2000 + y, MONTHS[m.group("mon").lower()])


def months_before(day: date, n: int) -> date:
    y, m = divmod(day.year * 12 + day.month - 1 - n, 12)
    return date(y, m + 1, min(day.day, calendar.monthrange(y, m + 1)[1]))
