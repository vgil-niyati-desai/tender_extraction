"""Deterministic fact patterns over PMS page text. Every fact carries the exact page substring it came from.

Covered: Indian-format amounts, financial years, CA turnover tables (row and column layouts), ISO/IEC certificate
standard + version + certificate number + date table, GSTIN / PAN / CIN, GST REG-06 fields, incorporation dates,
Indian state names in addresses. Anything a pattern cannot read is simply not returned (= no evidence).
"""
from __future__ import annotations

import re
from datetime import date
from collections.abc import Iterable
from typing import Any

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
     "december"], 1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9

STATE_CODES = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand",
    "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura", "17": "Meghalaya",
    "18": "Assam", "19": "West Bengal", "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh",
    "23": "Madhya Pradesh", "24": "Gujarat", "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra",
    "29": "Karnataka", "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman and Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh",
}
STATES = sorted(set(STATE_CODES.values()), key=len, reverse=True)

GSTIN_LOOSE = re.compile(r"GSTIN\s*(?:No\.?|Number)?\s*[:\-]?\s*([0-9A-Z]{12,17})\b")
CIN = re.compile(r"([LU])(\d{5})([A-Z]{2})(\d{4})([A-Z]{3})(\d{6})")
CIN_LOOSE = re.compile(r"\b(?:CIN|Corporate Identity Number|LICENSE NO\.?)\s*[:\-]?\s*([0-9A-Z]{15,23})\b", re.I)
CIN_TYPES = {"PLC": "Public Limited Company", "PTC": "Private Limited Company", "OPC": "One Person Company",
             "NPL": "Section 8 (not for profit) Company", "GOI": "Government Company", "SGC": "State Government Company",
             "ULL": "Unlimited Company", "FTC": "Subsidiary of a Foreign Company", "GAT": "Guarantee and Association Company"}
FY = re.compile(r"(?<!\d)(?:FY\s*)?(20\d{2})\s*[-–—/]\s*(?:20)?(\d{2})(?!\d)", re.I)
INR_AMOUNT = r"\d{1,3}(?:,\d{2})*,\d{3}(?:\.\d+)?"


# ---------------------------------------------------------------- basic values


def parse_inr(s: str) -> float | None:
    s = (s or "").strip().rstrip("/-").strip()
    if not re.fullmatch(r"[\d,]+(?:\.\d+)?", s):
        return None
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


def fy_label(start: int) -> str:
    return f"{start}-{(start + 1) % 100:02d}"


def fy_start(a: str, b: str) -> int | None:
    y, end = int(a), int(b)
    return y if end == (y + 1) % 100 else None


def _mk(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def parse_date(s: str) -> date | None:
    s = (s or "").strip()
    m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})", s)
    if m and m.group(2).lower() in MONTHS:
        return _mk(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
    m = re.search(r"([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})", s)
    if m and m.group(1).lower() in MONTHS:
        return _mk(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return _mk(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})", s)  # Indian documents: DD/MM/YYYY
    if m:
        return _mk(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    return None


_TWO_DIGIT_YEAR = re.compile(r"(?<![\d.,/\-])(\d{1,2})[./\-](\d{1,2})[./\-](\d{2})(?![\d.,/\-]*\d)")


def parse_tender_date(s: str) -> date | None:
    """A tender date: the usual forms, and day-first dates with a two-digit year ('12.11.26 15:00Hrs',
    '12/11/26', '12-11-26'), which in a tender are always 20xx."""
    m = re.search(r"(\d{1,2})-([A-Za-z]{3})-(\d{4})", s or "")
    if m and m.group(2).lower() in MONTHS:
        return _mk(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
    d = parse_date(s or "")
    if d:
        return d
    m = _TWO_DIGIT_YEAR.search(s or "")
    if m:
        return _mk(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1)))
    return None


def parse_bid_date(s: str) -> date | None:
    return parse_tender_date(s)


_DATE_ANY = re.compile(
    r"\d{1,2}(?:st|nd|rd|th)?\s+(?:January|February|March|April|May|June|July|August|September|October|November|"
    r"December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\.?,?\s+\d{4}|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{4}",
    re.I)


# ---------------------------------------------------------------- turnover tables


def turnover_table(text: str) -> list[dict[str, Any]]:
    """[{fy: '2022-23', amount: float, quote}] from a CA certificate page; [] when no table is recognised."""
    flat = re.sub(r"[ \t]*\n[ \t]*", "\n", text)
    fys = [(m, s) for m in FY.finditer(flat) if (s := fy_start(m.group(1), m.group(2)))]
    if not fys:
        return []
    return _turnover_columns(flat, fys) or _turnover_rows(flat, fys)


def _turnover_columns(text: str, fys: list) -> list[dict[str, Any]]:
    """Years as column headers, then a '... Turnover' row with one amount per year."""
    header: list = []
    for m, s in fys:  # the first run of >= 2 FYs separated only by 'Year' / punctuation
        if header and re.fullmatch(r"[\s|:]*(?:Year)?[\s|:]*", text[header[-1][0].end():m.start()], re.I):
            header.append((m, s))
        elif len(header) < 2:
            header = [(m, s)]
    if len(header) < 2:
        return []
    starts = [s for _, s in header]
    if len(set(starts)) != len(starts):
        return []
    tail = text[header[-1][0].end():]
    row = re.search(r"(?:Annual\s+)?(?:Total\s+)?(?:Turnover|Revenue from Operations)[^\n\d]{0,40}\n?((?:[\s|]*"
                    + INR_AMOUNT + r"(?:/-)?){%d})" % len(starts), tail, re.I)
    if not row:
        return []
    amounts = [parse_inr(a) for a in re.findall(INR_AMOUNT, row.group(1))]
    if len(amounts) != len(starts) or None in amounts:
        return []
    head_quote = text[header[0][0].start():header[-1][0].end()]
    return [{"fy": fy_label(s), "amount": a, "quote": row.group(0).strip(), "header_quote": head_quote,
             "layout": "columns"} for s, a in zip(starts, amounts)]


_ROW_GAP = re.compile(r"[\s|:\-–/]*(?:INR|Rs\.?|₹)?[\s|:\-–/]*", re.I)


def _turnover_rows(text: str, fys: list) -> list[dict[str, Any]]:
    """'2022-2023 | INR | - | 58,48,39,949/-' rows: the first Indian-format amount right after the year."""
    out, seen = [], set()
    for m, s in fys:
        rest = text[m.end():m.end() + 80]
        am = re.search(INR_AMOUNT, rest)
        if not am or not _ROW_GAP.fullmatch(rest[:am.start()]):
            continue
        value = parse_inr(am.group(0))
        if value is None or value < 1000 or s in seen:
            continue
        seen.add(s)
        out.append({"fy": fy_label(s), "amount": value, "quote": text[m.start():m.end() + am.end()].strip(),
                    "layout": "rows"})
    return out


# ---------------------------------------------------------------- certificates

ISO_STD = re.compile(r"\bISO\s*(?:/\s*IEC\s*)?(\d{4,5}(?:-\d)?)\s*[:\-]\s*((?:19|20)\d{2})\b", re.I)
CERT_NO = re.compile(r"Certificate\s*(?:No\.?|Number)\s*[:\s]*:*\s*([A-Z0-9][A-Z0-9/\-]{4,})", re.I)
DATE_LABELS = [
    ("initial", r"Date of initial registration"),
    ("issued", r"Date of this Certificate|Date of Issue|Issue Date|Issued on"),
    ("surveillance_or_expiry", r"Surv\.?\s*audit on or before\s*/\s*Certificate expiry"),
    ("recertification_due", r"Recertification Due"),
    ("expiry", r"(?:Certificate\s+)?Expiry\s+Date|Valid\s+(?:until|upto|up to|till)|Date of Expiry"),
]


def certificate_facts(text: str) -> dict[str, Any]:
    """Standards (family, version), certificate number and labelled dates from one certificate page."""
    standards = [{"family": m.group(1), "version": m.group(2), "quote": m.group(0).strip()} for m in ISO_STD.finditer(text)]
    cert = CERT_NO.search(text)
    labels: list[tuple[str, int, int]] = []
    for key, pattern in DATE_LABELS:
        for m in re.finditer(pattern, text, re.I):
            if not any(a <= m.start() < b for _, a, b in labels):
                labels.append((key, m.start(), m.end()))
                break
    labels.sort(key=lambda x: x[1])
    dates = [(m.group(0), m.start(), m.end()) for m in _DATE_ANY.finditer(text)]
    found: dict[str, dict[str, Any]] = {}
    # Table layout: n labels in a row and n dates in a row (either order) -> zip them in order.
    if len(labels) >= 2 and len(dates) >= len(labels):
        best = None
        for i in range(len(dates) - len(labels) + 1):
            window = dates[i:i + len(labels)]
            if window[-1][1] - window[0][1] > 300:
                continue
            distance = min(abs(window[0][1] - labels[-1][2]), abs(labels[0][1] - window[-1][2]))
            if best is None or distance < best[0]:
                best = (distance, window)
        if best and best[0] < 400:
            for (key, la, lb), (dtext, da, db) in zip(labels, best[1]):
                found[key] = {"date": parse_date(dtext), "text": dtext, "label_quote": text[la:lb], "date_quote": dtext}
    for key, la, lb in labels:  # inline layout: 'Valid until: 12 March 2027'
        if key in found:
            continue
        near = [d for d in dates if lb <= d[1] <= lb + 40]
        if near:
            found[key] = {"date": parse_date(near[0][0]), "text": near[0][0], "label_quote": text[la:near[0][2]],
                          "date_quote": near[0][0]}
    return {"standards": standards, "certificate_number": cert.group(1) if cert else None,
            "certificate_number_quote": cert.group(0).strip() if cert else None, "dates": found}


# ---------------------------------------------------------------- statutory IDs

_GSTIN_STRICT = r"\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]"


def gst_certificate(text: str) -> dict[str, Any] | None:
    """Fields of a GST REG-06 registration certificate body (the authority's text, not a letterhead)."""
    reg = re.search(r"Registration Number\s*:?\s*(" + _GSTIN_STRICT + ")", text) or \
        re.search(r"Goods and Services Tax Identification Number\s*:?\s*(" + _GSTIN_STRICT + ")", text)
    if not reg or "REG-06" not in text and "Registration Certificate" not in text:
        return None
    out: dict[str, Any] = {"gstin": reg.group(1), "gstin_quote": reg.group(0).strip()}
    for key, pattern in (("constitution", r"Constitution of Business\s*:?\s*([A-Za-z ()]+?)\s*(?:\n|$)"),
                         ("state", r"\bState\s*:\s*([A-Za-z ]+?)\s*(?:\n|$)"),
                         ("validity", r"Date of Validity\s*From\s*([\d/]+)\s*To\s*([A-Za-z\d/ ]+?)\s*(?:\n|$)"),
                         ("type", r"Type of Registration\s*:?\s*([A-Za-z]+)"),
                         ("legal_name", r"Legal Name\s*:?\s*([A-Z][A-Z .&()-]+?)\s*(?:\n|$)")):
        m = re.search(pattern, text)
        if m:
            out[key] = m.group(1).strip() if key != "validity" else {"from": m.group(1), "to": m.group(2).strip()}
            out[key + "_quote"] = m.group(0).strip()
    return out


def gstin_mentions(text: str) -> list[dict[str, str]]:
    """Every 'GSTIN ...' value on a page (letterheads included), as written, for cross-checking."""
    return [{"value": m.group(1), "quote": m.group(0).strip()} for m in GSTIN_LOOSE.finditer(text)]


def cin_mentions(text: str) -> list[dict[str, str]]:
    return [{"value": m.group(1), "quote": m.group(0).strip()} for m in CIN_LOOSE.finditer(text)]


def pan_from_card(text: str) -> dict[str, str] | None:
    if not re.search(r"Permanent Account Number", text, re.I):
        return None
    m = re.search(r"\n\s*([A-Z]{3}[ABCFGHLJPT][A-Z]\d{4}[A-Z])\s*\n", text)
    return {"pan": m.group(1), "quote": m.group(1)} if m else None


def cin_parts(cin: str) -> dict[str, Any] | None:
    m = CIN.fullmatch(cin or "")
    if not m:
        return None
    return {"listing": "listed" if m.group(1) == "L" else "unlisted", "state": m.group(3), "year": int(m.group(4)),
            "type_code": m.group(5), "type": CIN_TYPES.get(m.group(5))}


def incorporation_dates(text: str) -> list[dict[str, Any]]:
    out = []
    for pattern in (r"Date of Incorporation(?:/Formation)?\s*:?\s*(\d{1,2}/\d{1,2}/\d{4})",
                    r"incorporated on,?\s*(?:the\s*)?([A-Za-z\-]+ day\s+of\s+[A-Za-z]+\s+[A-Za-z ]+?)\s+under",
                    r"incorporated on,?\s*(\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]+,?\s+\d{4})"):
        for m in re.finditer(pattern, text, re.I):
            value = parse_date(m.group(1)) or words_date(m.group(1))
            if value:
                out.append({"date": value, "quote": m.group(0).strip()})
    return out


_ORD = {w: i for i, w in enumerate(
    "zeroth first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth "
    "fifteenth sixteenth seventeenth eighteenth nineteenth twentieth".split())}
_ORD.update({"thirtieth": 30})
_UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                     "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


def words_date(s: str) -> date | None:
    """'TWELFTH day of SEPTEMBER NINETEEN NINETY SEVEN' (MCA certificates)."""
    m = re.match(r"\s*(?:the\s+)?([A-Za-z\- ]+?)\s+day\s+of\s+([A-Za-z]+)\s+(.+)", s, re.I)
    if not m:
        return None
    parts = m.group(1).lower().replace("-", " ").split()
    day = sum(_TENS.get(p, 0) for p in parts[:-1]) + _ORD.get(parts[-1], 0) if parts else 0
    month = MONTHS.get(m.group(2).lower())
    words = m.group(3).lower().split()
    year = None
    if words[:2] == ["two", "thousand"]:
        year = 2000 + _num(words[2:])
    elif words and words[0] == "nineteen":
        year = 1900 + _num(words[1:])
    if not (day and month and year):
        return None
    return _mk(year, month, day)


def _num(words: list[str]) -> int:
    return sum(_TENS.get(w, 0) + _UNITS.get(w, 0) for w in words)


def state_mentions(text: str) -> list[dict[str, str]]:
    out = []
    for line in text.splitlines():
        for st in STATES:
            if re.search(rf"\b{re.escape(st)}\b", line, re.I):
                out.append({"state": st, "quote": line.strip()})
                break
    return out


# ---------------------------------------------------------------- requirement parsing


def required_amount_inr(requirement: str, numeric_rule: dict | None) -> float | None:
    units = {"lac": 1e5, "lacs": 1e5, "lakh": 1e5, "lakhs": 1e5, "crore": 1e7, "crores": 1e7, "cr": 1e7}
    if numeric_rule and isinstance(numeric_rule.get("min_value"), (int, float)):
        unit = str(numeric_rule.get("unit") or "").lower()
        mult = 1e5 if ("lac" in unit or "lakh" in unit) else 1e7 if ("crore" in unit or unit.endswith("_cr")) else \
            1.0 if unit in ("inr", "rs", "rupees") else None
        if mult:
            return float(numeric_rule["min_value"]) * mult
    m = re.search(r"(?:₹|Rs\.?|INR)\s*([\d,.]+)\s*(lacs?|lakhs?|crores?|cr)\b", requirement or "", re.I)
    if m:
        return float(m.group(1).replace(",", "")) * units[m.group(2).lower()]
    m = re.search(r"(?:₹|Rs\.?|INR)\s*(\d{1,3}(?:,\d{2,3}){2,}|\d{7,})(?:\.\d+)?(?![\d,])", requirement or "", re.I)  # 'Rs. 100,00,00,000/-'
    if m:
        return float(m.group(1).replace(",", ""))
    m = re.search(r"(?<![\d.,])(\d[\d,]*(?:\.\d+)?)\s*(?:\(\s*[A-Za-z ]+\)\s*)?(lacs?|lakhs?|crores?|cr)\b", requirement or "", re.I)  # 'of 100 Crores'
    if m:
        return float(m.group(1).replace(",", "")) * units[m.group(2).lower()]
    return None


NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20}
# 'last three years', 'last 5 (five) financial years', 'preceding three fiscal years', 'last 3 FYs', 'past seven
# calendar years', 'immediately preceding three completed financial years'
PERIOD_RX = re.compile(
    r"\b(?:last|past|preceding|previous|immediately\s+preceding)\s+(?:(\d{1,2})|([a-z]+))\s*"
    r"(?:\(\s*(?:\d+|[a-z]+)\s*\)\s*)?(?:consecutive\s+)?(?:(?:audited|completed)\s+)?"
    r"(?:(financial|fiscal|calendar)\s+)?(years?|FYs?|F\.\s?Y\.?s?)(?![a-z])", re.I)
_N_YEARS = (r"(?:(\d{1,2})|(" + "|".join(NUM_WORDS) + r"))\s*(?:\(\s*(?:\d+|[a-z]+)\s*\)\s*)?(?:consecutive\s+)?(?:(?:audited|completed)\s+)?"
            r"(?:(financial|fiscal|calendar)\s+)?(years?|FYs?|F\.\s?Y\.?s?)(?![a-z])")
# the same period written the other way round: 'within three years preceding the bid date', 'not older than 5 years as on ...'
_PERIOD_REVERSED = (
    re.compile(r"\b" + _N_YEARS + r"['’]?\s+(?:period\s+)?(?:immediately\s+|just\s+)?(?:preceding|prior\s+to|previous\s+to|before|up\s*to)\s+(?:the\s+)?"
               r"(?:\w+\s+){0,4}?(?:bids?|tenders?|submission|due|closing|opening|dates?|NIT|publication|issue)\b", re.I),
    re.compile(r"\bnot\s+(?:be\s+)?(?:older|earlier)\s+than\s+" + _N_YEARS, re.I),
    re.compile(r"\bwithin\s+(?:a\s+period\s+of\s+)?" + _N_YEARS + r"\s+(?:of|from)\s+(?:the\s+)?(?:bid|tender|last\s+date|date\s+of\s+(?:bid|submission))", re.I))
# '3 years before the bid date' of the company itself is its age, not a window for its projects
_AGE_BEFORE = re.compile(r"\b(?:at\s+least|minimum(?:\s+of)?|not\s+less\s+than|existence|incorporat\w*|establish\w*|registered|founded|operational|"
                         r"in\s+(?:the\s+)?business|warranty|defect\w*|since)\b[^.;]{0,60}$", re.I)


def period_match(text: str) -> re.Match | None:
    """The first look-back period a text names, in either word order."""
    return PERIOD_RX.search(text) or reversed_period(text)


def reversed_period(text: str) -> re.Match | None:
    for rx in _PERIOD_REVERSED:
        for m in rx.finditer(text):
            if not _AGE_BEFORE.search(text[max(0, m.start() - 80):m.start()]):
                return m
    return None


_DATE_TEXT = (r"\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})(?![\d])|\d{1,2}(?:st|nd|rd|th)?\s*[A-Za-z]{3,9}\.?,?\s+\d{4}|"
              r"[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}")
AS_ON_RX = re.compile(r"\b(?:as\s+(?:on|at|of)|ending(?:\s+on)?|ended(?:\s+on)?)\s+(?:the\s+)?(?:date\s+)?("
                      + _DATE_TEXT + r")", re.I)


def as_on_date(text: str) -> tuple[date | None, str | None]:
    """The criterion's own reference date ('as on 31.03.2026', 'as at 31st March 2026', 'ending March 31, 2026')."""
    for m in AS_ON_RX.finditer(text or ""):
        d = parse_tender_date(m.group(1))
        if d:
            return d, m.group(0).strip()
    return None, None


# 'last three audited financial years', 'audited balance sheets for the last three years': only years whose audit could
# be done by the bid date count; a financial year is taken as auditable three months after it ends (31 March -> 30 June)
_AUDITED = re.compile(r"\baudited\b", re.I)
_SENTENCE_END = re.compile(r"[.;](?=\s+[A-Z(•\-])|\n|•")


# 'as per the last audited financial report / balance sheet', 'latest audited accounts': one year, the latest audited
LAST_AUDITED_RX = re.compile(r"\b(?:last|latest|most\s+recent|preceding|previous)\s+audited\s+(?:financial\s+|annual\s+)?"
                             r"(?:year|report|statements?|balance[\s-]*sheets?|accounts?|results?)\b", re.I)


def says_audited(text: str, at: int | None = None) -> bool:
    """The sentence of ``text`` holding position ``at`` (else any sentence) says 'audited'."""
    text = text or ""
    if at is None:
        return bool(_AUDITED.search(text))
    start = max((m.end() for m in _SENTENCE_END.finditer(text, 0, at)), default=0)
    nxt = _SENTENCE_END.search(text, at)
    return bool(_AUDITED.search(text[start:nxt.start() if nxt else len(text)]))


def auditable_by(fy_end_year: int, bid_date: date) -> bool:
    """The financial year ending 31 March ``fy_end_year`` could be audited by ``bid_date``: from three months after it
    ends (audits of Indian companies are commonly signed from June; the statutory limit is the AGM by 30 September,
    so a bid in July-September is flagged by ``audit_assumed``). A year ended weeks before the bid is never audited."""
    return date(fy_end_year, 6, 30) <= bid_date


def audit_assumed(fy_end_year: int, bid_date: date) -> bool:
    """The year counts as audited by the bid date only on the common timetable, not on the statutory limit."""
    return date(fy_end_year, 6, 30) <= bid_date < date(fy_end_year, 9, 30)


def period(text: str, bid_date: date | None, *, financial: bool = False, audited: bool | None = None,
           audited_fys: Iterable[str] = ()) -> dict[str, Any]:
    """One resolver for every period a criterion names (turnover, net worth, profit, financial documents, the
    look-back window of experience).

    Returns {kind: 'explicit'|'relative'|None, n, financial, fys: ['2023-24', ...], start: date|None, how: str,
    assumed: bool, problem: str|None}.
      * an explicit FY list ('2022-23, 2023-24 and 2024-25', '2022–23 to 2024–25') wins;
      * 'last N (financial) years as on / as at / ending <date>' -> the N Indian financial years (April-March) ending
        on or before that date: as on 31.03.2026 -> 2023-24, 2024-25, 2025-26;
      * no such date: the last N financial years completed before the bid date, stated as an assumption;
      * no date and no readable bid date: no window, with the problem stated (never a silent 'today').
    For a non-financial look-back ('in the last 5 years') `start` is the reference date minus N years and `fys` is
    empty. ``financial=True`` reads 'years' as financial years (turnover, profit, net worth, financial documents).

    Audited years ('last three audited financial years', 'audited balance sheets for the last three years', 'the last
    audited financial report' = one year; or ``audited=True``) counted back from the bid date are the latest years that could be audited by then: a year that
    ended less than three months before the bid is left out, unless it is in ``audited_fys`` (an audited statement for
    it dated on or before the bid date is held); the year left out is returned as ``not_yet_audited`` and the window
    that would hold it as ``unaudited_fys``. A stated
    'as on' date or an explicit FY list is used as written.
    """
    text = text or ""
    out: dict[str, Any] = {"kind": None, "n": None, "financial": financial, "fys": [], "start": None,
                           "how": "not stated", "assumed": False, "problem": None, "not_yet_audited": None}
    starts = sorted({s for m in FY.finditer(text) if (s := fy_start(m.group(1), m.group(2)))})
    if starts:
        fys = [fy_label(y) for y in range(starts[0], starts[-1] + 1)] if len(starts) >= 2 else [fy_label(starts[0])]
        out.update(kind="explicit", n=len(fys), financial=True, fys=fys, start=date(starts[0], 4, 1),
                   how="explicit in the requirement")
        return out
    m = period_match(text)
    if m:
        n = int(m.group(1)) if m.group(1) else NUM_WORDS.get(m.group(2).lower())
        word = (m.group(3) or "").lower()
        fin = word in ("financial", "fiscal") or m.group(4).lower().startswith("f") or (financial and word != "calendar")
    else:
        m = LAST_AUDITED_RX.search(text) if financial else None
        if not m:
            return out
        n, fin, audited = 1, True, True  # 'as per the last audited financial report': the latest audited year
    if not n:
        return out
    out.update(kind="relative", n=n, financial=fin)
    ref, ref_quote = as_on_date(text)
    if fin:
        if ref:
            last_end = ref.year if (ref.month, ref.day) >= (3, 31) else ref.year - 1
            how = f"the last {n} financial years ending 31.03.{last_end} ('{ref_quote}' in the requirement)"
        elif bid_date:
            last_end = bid_date.year if (bid_date.month, bid_date.day) > (3, 31) else bid_date.year - 1
            how = (f"assumed: the last {n} financial years completed before the bid date {bid_date:%d.%m.%Y} "
                   "(the requirement gives no 'as on' date)")
            out["assumed"] = True
            if (says_audited(text, m.start()) if audited is None else audited) and not auditable_by(last_end, bid_date):
                latest = fy_label(last_end - 1)
                years = "the latest audited financial year" if n == 1 else f"the last {n} audited financial years"
                if latest in set(audited_fys):
                    how = (f"assumed: {years} before the bid date {bid_date:%d.%m.%Y}; FY {latest} ended "
                           f"31.03.{last_end}, less than three months before the bid, and counts because its audited "
                           "statement dated on or before the bid date is in PMS")
                else:
                    out["not_yet_audited"] = latest
                    out["unaudited_fys"] = [fy_label(y) for y in range(last_end - n, last_end)]
                    last_end -= 1
                    how = (f"assumed: {years} before the bid date {bid_date:%d.%m.%Y}: FY {latest} ended "
                           f"31.03.{last_end + 1}, less than three months before the bid, so it could not yet be audited "
                           "(no audited statement for it dated on or before the bid date in PMS)")
        else:
            out["problem"] = (f"'{m.group(0)}' cannot be placed: the requirement gives no 'as on' date and the bid "
                              "date could not be read")
            out["how"] = "not determined (bid date not read)"
            return out
        out.update(fys=[fy_label(y) for y in range(last_end - n, last_end)], start=date(last_end - n, 4, 1), how=how)
        return out
    anchor = ref or bid_date
    if not anchor:
        out["problem"] = (f"'{m.group(0)}' cannot be placed: the requirement gives no 'as on' date and the bid date "
                          "could not be read")
        out["how"] = "not determined (bid date not read)"
        return out
    try:
        start = anchor.replace(year=anchor.year - n)
    except ValueError:
        start = anchor.replace(year=anchor.year - n, day=28)
    out.update(start=start, how=f"{n} years back from {'the ' + repr(ref_quote) if ref else 'the bid date'} "
                                f"{anchor:%d.%m.%Y}")
    return out


def required_fy_window(requirement: str, bid_date: date | None) -> tuple[list[str], str]:
    """(financial years, how) from the shared resolver (`period`, financial reading)."""
    p = period(requirement, bid_date, financial=True)
    return p["fys"], (p["problem"] or p["how"])


# ---------------------------------------------------------------- dates that can drive a verdict (quote-backed)

_MONTH_NAMES = (r"January|February|March|April|May|June|July|August|September|October|November|December|"
                r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec")
DATE_TOKEN = re.compile(
    r"(?P<d>\d{1,2})\s*(?:st|nd|rd|th|[°º%*])?\s+(?P<mon>" + _MONTH_NAMES + r")\.?,?\s+(?P<y>(?:19|20)\d{2})\b"
    r"|(?<![\d/.-])(?P<d2>\d{1,2})[./-](?P<m2>\d{1,2})[./-](?P<y2>(?:19|20)\d{2})(?!\d|[/.-]\d)", re.I)
_ROLE_BEFORE = [  # label immediately before the date -> role
    ("start", re.compile(r"(?:Contract|Agreement|Project|Engagement)\s+Period\s*:?\s*From\s*[_\s:]*$", re.I)),
    ("start", re.compile(r"\b(?:commenc\w*|start(?:ed|ing)?|since|w\.e\.f\.?|with\s+effect|effective|(?:com(?:e|es|ing)|came)\s+into\s+(?:effect|force))"
                         r"\s*(?:on|from|date)?\s*[:\-]?\s*(?:the\s+)?$", re.I)),
    ("end", re.compile(r"\bFrom\s*[_\s]*\S+[_\s]*To\s*[_\s:]*$", re.I)),
    ("end", re.compile(r"\b(?:co(?:m|rn)pleted|co(?:m|rn)pletion|till|until|up\s*to|ended)\s*(?:on|date)?\s*[:|\-]?\s*$", re.I)),
    # dates of letters, e-mails, tenders and references are 'reference' dates: shown, never an experience anchor
    ("reference", re.compile(r"(?:\bRef(?:erence)?\.?\s*(?:No\.?)?|\b(?:your|our)\s+(?:letter|e-?mail)|\b(?:letter|e-?mail|"
                             r"tender(?:\s+notice)?|RFP|NIT|bid|proposal|quotation)\b)[^\n]{0,40}?\bdated\s*[:\-]?\s*$",
                             re.I)),
    # the same, its line broken before 'dated' ('Tender Ref. No. AB/12\\n dated 11.11.2025'): not the paper's own date
    ("reference", re.compile(r"\b(?:Ref(?:erence)?|tender|RFP|NIT|proposal|quotation|letter)\b[^\n]{0,60}\n\s*(?-i:dated)\s*[:\-]?\s*$", re.I)),
    ("award", re.compile(r"(?:Order\s*No\.?|Work\s*Order|Purchase\s*Order|LO[Il]|Letter of (?:Intent|Award)|"
                         r"Agreement|Contract)[^\n]{0,40}?\bDated?\s*[-:]?\s*$", re.I)),
    ("document", re.compile(r"(?:^|\n)\s*Dated?\s*[:\-]?\s*$|[.|]\s+(?-i:Dated?|DATED?)\s*[:\-]\s*$", re.I)),
]


_TO = re.compile(r"[\s_|,)]*(?:to|till|until|up\s*to|and\s+ending(?:\s+on)?)\s*[_\s:]*(?:the\s+|date\s+)*$", re.I)
_FROM = re.compile(r"\bfrom\s*[_\s:]*(?:the\s+|date\s+)*$", re.I)
# the validity of a guarantee, an insurance or a price is not the period of the work
_OTHER_PERIOD = re.compile(r"guarantee|\bB\.?\s?G\.?\b|\bPBG\b|\bEMD\b|insurance|policy|claim\s+period|validity|warrant(?:y|ies)|tax\s+period|"
                           r"(?:charges?|rates?|prices?)\s+(?:shall|will|are|is)\b", re.I)
_NEW_NAME = re.compile(r"formerly|previously|erstwhile|known\s+as|\bname\s+(?:has\s+been\s+)?change|change\s+(?:of|in)\s+(?:the\s+)?name|renamed|convert(?:ed|sion)|public\s+limited", re.I)


def _token_date(m: re.Match) -> date | None:
    if m.group("mon"):
        return _mk(int(m.group("y")), MONTHS[m.group("mon").lower()[:4] if m.group("mon").lower()[:4] == "sept"
                                              else m.group("mon").lower()[:3]], int(m.group("d")))
    return _mk(int(m.group("y2")), int(m.group("m2")), int(m.group("d2")))


def date_facts(text: str) -> list[dict[str, Any]]:
    """Dates printed on a page with the label that gives them a role: start / end (contract period, 'commenced on'),
    award (work order / LoI / agreement 'dated'), reference (a letter, e-mail, tender or 'Ref' dated ... — never an
    experience anchor), document (the page's own 'Date:'). Each comes with the exact page substring (label + date)
    to quote. Unlabelled dates are not returned."""
    out = []
    tokens = list(DATE_TOKEN.finditer(text))
    period: dict[int, str] = {}  # 'from <date> to <date>': both ends, whatever stands before the period
    for a, b in zip(tokens, tokens[1:]):
        if b.start() - a.end() <= 40 and _TO.fullmatch(text[a.end():b.start()]) and _FROM.search(text[max(0, a.start() - 30):a.start()]):
            period[a.start()], period[b.start()] = "start", "end"
    for m in tokens:
        value = _token_date(m)
        if not value:
            continue
        before = text[max(0, m.start() - 80):m.start()]
        near = re.split(r"\n\s*\n|;\s|(?<!No)(?<!Rs)\.\s+(?=[A-Z])", text[max(0, m.start() - 160):m.start()])[-1]
        if (m.start() in period or re.search(r"(?:till|until|up\s*to)\s*[:\-]?\s*$", before, re.I)) and _OTHER_PERIOD.search(near):
            continue
        if period.get(m.start()) == "start":
            lm = _FROM.search(before)
            out.append({"date": value, "role": "start", "quote": text[m.start() - (len(before) - lm.start()):m.end()].strip()})
            continue
        for role, rx in _ROLE_BEFORE:
            lm = rx.search(before)
            if lm and role == "start" and _NEW_NAME.search(text[max(0, m.start() - 160):m.start()]):
                break  # the day the company's own name or form changed
            if lm:
                start = m.start() - (len(before) - lm.start())
                quote = text[start:m.end()].strip()
                out.append({"date": value, "role": role, "quote": quote})
                break
    return out


# ---------------------------------------------------------------- round-4 patterns (net worth, ITR, statements, CMMI)

def value_table(text: str, label: str) -> list[dict[str, Any]]:
    """Like turnover_table, for any labelled financial row (e.g. 'Net Worth'): years as columns or as rows."""
    flat = re.sub(r"[ \t]*\n[ \t]*", "\n", text)
    fys = [(m, s) for m in FY.finditer(flat) if (s := fy_start(m.group(1), m.group(2)))]
    out: list[dict[str, Any]] = []
    if len(fys) >= 2:
        header: list = []
        for m, s in fys:
            if header and re.fullmatch(r"[\s|:]*(?:Year)?[\s|:]*", flat[header[-1][0].end():m.start()], re.I):
                header.append((m, s))
            elif len(header) < 2:
                header = [(m, s)]
        if len(header) >= 2:
            starts = [s for _, s in header]
            tail = flat[header[-1][0].end():]
            row = re.search(label + r"(?:\s*\[[^\]\n]{0,20}\])?[^\n\d]{0,40}\n?((?:[\s|]*-?" + INR_AMOUNT +
                            r"(?:/-)?){%d})" % len(starts), tail, re.I)
            if row:
                amounts = [parse_inr(a) for a in re.findall(INR_AMOUNT, row.group(1))]
                if len(amounts) == len(starts) and None not in amounts:
                    return [{"fy": fy_label(s), "amount": a, "quote": row.group(0).strip()} for s, a in
                            zip(starts, amounts)]
    return out


# the amount must follow the date directly ('Net-worth as on 31st March, 2026 \n 2,18,45,47,266') or as '... is Rs. X'
# in the same sentence; a heading such as 'Computation of net-worth ... as on 31 March 2026' followed by other rows
# (Share Capital ...) is not a net-worth figure
_NET_WORTH_AT = re.compile(
    r"Net[\s-]*worth[^\n]{0,120}?(?:as\s+(?:at|on)\s+)?31\s*\S{0,3}\s*March,?\s+(20\d{2})"
    r"(?:[\s:|]*|[^\n]{0,120}?(?:\n[^\n]{0,120}?)?\bis\s+(?:Rs\.?|INR|₹)\s*)"
    r"(-?\s*\(?\d{1,3}(?:,\d{2})*,\d{3}(?:\.\d+)?\)?)", re.I)


def net_worth_facts(text: str) -> list[dict[str, Any]]:
    """[{fy, amount, quote}] from a net-worth certificate ('Net-worth as on 31st March, 2026 2,18,45,47,266') or a
    table row labelled Net Worth with years as columns."""
    out = [{"fy": fy_label(int(m.group(1)) - 1), "amount": -parse_inr(re.sub(r"[()\s-]", "", m.group(2)))
            if re.search(r"[(-]", m.group(2)) else parse_inr(m.group(2)), "quote": " ".join(m.group(0).split())[:300],
            "raw_quote": m.group(0)}
           for m in _NET_WORTH_AT.finditer(text)]
    out = [o for o in out if o["amount"] is not None]
    if not out:
        out = value_table(text, r"Net[\s-]*Worth")
    return out


def itr_facts(text: str) -> list[dict[str, Any]]:
    """Income-tax return acknowledgements: [{fy, ay, quote}] (FY = assessment year - 1)."""
    out = []
    for m in re.finditer(r"Assessment\s*Year\s*[:\-]?\s*(20\d{2})\s*[-–]\s*(\d{2})", text, re.I):
        start = fy_start(m.group(1), m.group(2))
        if start:
            out.append({"fy": fy_label(start - 1), "ay": fy_label(start), "quote": m.group(0)})
    return out


def statement_year(text: str) -> dict[str, Any] | None:
    """The financial year an audited statement covers, from its own text."""
    m = re.search(r"(?:year|period)\s+ended\s+(?:on\s+|as\s+(?:at|on)\s+)?31\s*\S{0,3}\s*March,?\s+(20\d{2})", text, re.I) \
        or re.search(r"(?:FROM\s+)?01\s*\S{0,3}\s*APRIL,?\s+(?:20\d{2})\s+TO\s+31\s*\S{0,3}\s*MARCH,?\s+(20\d{2})", text, re.I) \
        or re.search(r"as\s+(?:at|on)\s+31\s*\S{0,3}\s*March,?\s+(20\d{2})", text, re.I)
    if not m:
        return None
    return {"fy": fy_label(int(m.group(1)) - 1), "quote": " ".join(m.group(0).split())}


UDIN = re.compile(r"UDIN\s*[:\-–—]*\s*([0-9]{8}[A-Z]{6}[0-9]{4})")
CMMI_LEVEL = re.compile(r"CMMI\s*(?:-?\s*(?:DEV|SVC)\s*)?(?:Maturity\s+)?(?:Level|ML)\s*[-:]?\s*(\d)", re.I)


def cmmi_facts(text: str) -> dict[str, Any] | None:
    m = CMMI_LEVEL.search(text)
    if not m:
        return None
    out: dict[str, Any] = {"level": int(m.group(1)), "quote": m.group(0)}
    exp = re.search(r"(?:Certificate\s+Expiry|Expiry\s+Date|Valid\s+(?:until|upto|up\s+to|till))", text, re.I)
    if exp:
        d = _DATE_ANY.search(text, exp.end(), exp.end() + 200)
        if d:
            out["valid_until"] = parse_date(d.group(0))
            out["valid_until_quote"] = d.group(0)
            out["valid_until_label"] = exp.group(0)
    cert = re.search(r"Certificate\s*(?:No\.?|Number)\s*[:\-]?\s*([A-Z0-9][A-Z0-9 \-/]{4,})", text)
    if cert:
        out["certificate_number_quote"] = cert.group(0).strip()
    for key, rx in (("initial", r"Date\s+of\s+initial\s+(?:registration|certification)"),
                    ("issued", r"Date\s+of\s+(?:this\s+Certificate|Certification|issue)\b")):
        lab = re.search(rx, text, re.I)
        if lab:
            d = _DATE_ANY.search(text, lab.end(), lab.end() + 200)
            if d and parse_date(d.group(0)):
                out[key] = parse_date(d.group(0))
                out[key + "_quote"] = d.group(0)
    return out


# ---------------------------------------------------------------- certificate issuer named by the tender

_CMMI_INST = r"(?:CMMI\s*Institute|ISACA)"
_ISSUER_REQ_CMMI = re.compile(r"\b(?:from|by|of|through)\s+(?:an?\s+|the\s+)?" + _CMMI_INST +
                              r"(?:[\s-]+(?:certified|authori[sz]ed|accredited)\s+(?:lead\s+)?appraisers?)?", re.I)
_ACC_BODY = r"(?:BIS|NABCB|NABL)"
_ACC_LIST = _ACC_BODY + r"(?:\s*(?:/|,|or|and)\s*" + _ACC_BODY + r")*"
_ISSUER_REQ_ACC = re.compile(r"\b(" + _ACC_LIST + r")\s*[-]?\s*accredited\b|\baccredited\s+by\s+(?:the\s+)?(" +
                             _ACC_LIST + r")\b")
_ACC_NAMES = {"NABCB": r"\bNABCB\b|National\s+Accreditation\s+Board\s+for\s+Certification\s+Bodies",
              "BIS": r"\bBIS\b|Bureau\s+of\s+Indian\s+Standards", "NABL": r"\bNABL\b|National\s+Accreditation\s+Board"
              r"\s+for\s+Testing"}
_OTHER_ACC = re.compile(r"\b(UKAS|IAS|ANAB|JAS-ANZ|EGAC|DAkkS|COFRAC|ACCREDIA|ENAC|HKAS|EIAC|ASCB|IOAS|UAF|GAC)\b")


def required_issuer(text: str) -> dict[str, Any] | None:
    """The issuer a certificate requirement names: 'from CMMI Institute', 'issued by a CMMI Institute certified lead
    appraiser' (kind 'cmmi_institute'); 'by a BIS / NABCB accredited body' (kind 'accreditation', bodies named).
    Wording that also accepts others ('or any IAF member', 'or equivalent') is not a named issuer."""
    m = _ISSUER_REQ_CMMI.search(text or "")
    if m:
        return {"kind": "cmmi_institute", "quote": m.group(0).strip(), "bodies": ["CMMI Institute"]}
    m = _ISSUER_REQ_ACC.search(text or "")
    if m and not re.search(r"\bIAF\b|equivalent|any\s+(?:other\s+)?accredit", text[m.start():m.end() + 120], re.I):
        bodies = re.findall(_ACC_BODY, m.group(1) or m.group(2))
        return {"kind": "accreditation", "quote": m.group(0).strip(), "bodies": bodies}
    return None


def certificate_issuer(text: str, req: dict[str, Any]) -> dict[str, Any]:
    """Tests the issuer the tender names on a certificate page: {status: named|other|unreadable, quote}. 'other' is a
    different issuer (or accreditation body) printed on the certificate."""
    text = text or ""
    if req["kind"] == "cmmi_institute":
        m = re.search(_CMMI_INST + r"|cmmiinstitute\.com|Lead\s+Appraiser\b", text, re.I)
        if m:
            return {"status": "named", "quote": m.group(0)}
        for rank, rx in enumerate((r"property\s+of\s+([A-Z][^\n]{3,80}?(?:Limited|Ltd\.?|Inc\.?|LLC|GmbH|Private\s+Limited))",
                   r"(?:issued|certified|awarded)\s+by\s*:?\s*([A-Z][^\n]{3,80})",
                   r"\bwww\.[a-z0-9-]+(?:\.[a-z0-9-]+)+")):
            m = re.search(rx, text)
            if m:
                return {"status": "other", "quote": m.group(0).strip(), "rank": rank}
        return {"status": "unreadable", "quote": None}
    for body in req["bodies"]:
        m = re.search(_ACC_NAMES[body], text)
        if m:
            return {"status": "named", "quote": m.group(0)}
    m = _OTHER_ACC.search(text) or re.search(r"accredited\s+by\s*:?\s*(?:the\s+)?[A-Z][^\n]{2,60}", text)
    if m:
        return {"status": "other", "quote": m.group(0).strip()}
    return {"status": "unreadable", "quote": None}


def years_before(day: date, n: int) -> date:
    return date(day.year - n, day.month, min(day.day, 28) if day.month == 2 else day.day)


def reference_date(text: str, bid_date: date | None) -> tuple[date | None, str]:
    """A criterion's own reference date ('as on 31.03.2026', 'as at 31st March 2026', 'as on March 31, 2026'), else
    the bid date (None when that could not be read)."""
    d, quote = as_on_date(text)
    if d:
        return d, f"'{quote}' in the requirement"
    return bid_date, "bid date"


# ---------------------------------------------------------------- net profit (PAT) and profit before tax (PBT)

# a printed amount: Indian or western grouping or a decimal; a bracketed or minus-signed figure is negative
NUM = r"\(?\s*-?\s*(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?\s*\)?"
_NUM_RX = re.compile(r"(?<![\w.])" + NUM + r"(?![\w])")
_PAT_LABEL = re.compile(r"net\s+profit(?!\s+before)|profits?\s+after\s+tax(?:es|ation)?|\bPAT\b|"
                        r"profit\s*/\s*\(?\s*loss\s*\)?\s+for\s+the\s+(?:year|period)|"
                        r"profit\s+for\s+the\s+(?:year|period)", re.I)
_PBT_LABEL = re.compile(r"profits?\s+before\s+tax(?:es|ation)?|net\s+profit\s+before\s+tax|\bPBT\b", re.I)
_OTHER_PROFIT = re.compile(r"operating\s+profit|gross\s+profit|\bEBITDA?\b|profit\s+before\s+(?:exceptional|"
                           r"extraordinary)|discontinu", re.I)
_UNIT_RX = re.compile(r"in\s+(?:₹\s*|Rs\.?\s*|INR\s*)?(crores?|cr\b|lakhs?|lacs?|'?000s?'?|thousands?)|"
                      r"\(\s*(?:₹|Rs\.?|INR)\s+in\s+(crores?|lakhs?|lacs?)\s*\)|amt\.?\s*in\s*'?(000)'?", re.I)
_UNIT_MULT = {"crore": 1e7, "crores": 1e7, "cr": 1e7, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5,
              "000": 1e3, "'000": 1e3, "000s": 1e3, "thousand": 1e3, "thousands": 1e3}
_YEAR_END_RX = re.compile(r"31\s*(?:st)?\s*[-./ ]?\s*(?:March|Mar|03)\s*[-./ ,]*\s*(20\d{2})", re.I)


def signed_amount(raw: str) -> float | None:
    s = raw.strip()
    neg = s.startswith("(") and s.endswith(")") or "-" in s.split(".")[0][:3]
    digits = re.sub(r"[^\d.]", "", s)
    if not digits or digits == ".":
        return None
    try:
        v = float(digits)
    except ValueError:
        return None
    return -v if neg else v


def amount_unit(text: str) -> tuple[float, str]:
    """The unit a table states ('₹ in Crores', 'Fig in ₹ in Lakhs', "Amt.in '000"); rupees when none is stated."""
    m = _UNIT_RX.search(text or "")
    if not m:
        return 1.0, "rupees"
    word = next(g for g in m.groups() if g).lower().strip("'")
    word = "000" if word.startswith("000") else word
    return _UNIT_MULT.get(word, 1.0), word


def unit_near(page: str, start: int, end: int) -> tuple[float, str]:
    """The unit stated beside a table (``page[start:end]``); when none stands there, the one the page states elsewhere ('Fig in
    Lakhs' in the letterhead), if it states only one. A page with two units and none beside the table says nothing: rupees."""
    mult, unit = amount_unit(page[start:end])
    if unit != "rupees":
        return mult, unit
    others = {amount_unit(m.group(0)) for m in _UNIT_RX.finditer(page)}
    return others.pop() if len(others) == 1 else (mult, unit)


def _profit_kind(label: str) -> str | None:
    if _OTHER_PROFIT.search(label):
        return None
    if _PBT_LABEL.search(label):
        return "PBT"
    if _PAT_LABEL.search(label):
        return "PAT"
    return None


def _numbers(s: str) -> list[tuple[str, float]]:
    out = []
    for m in _NUM_RX.finditer(s):
        v = signed_amount(m.group(0))
        if v is not None:
            out.append((m.group(0).strip(), v))
    return out


def profit_facts(text: str) -> list[dict[str, Any]]:
    """[{fy, amount (INR, signed), kind: PAT|PBT, quote, header_quote, unit, layout}] from one page.

    Layouts: (1) a statement of profit and loss whose columns are years ('31st March 2025 | 31st March 2024', in
    either order) with a 'Profit / (Loss) for the period' or 'Profit before tax' row; (2) a CA certificate with
    years as column headers and labelled rows ('Profits After Taxes  3,52,03,161  16,05,14,184 ...'); (3) a CA
    certificate with labelled columns ('Turnover | Operating Profit | Net Profit | Net Worth') and one row per FY.
    The year of each figure comes from its own column or row header; figures whose year cannot be placed are not
    returned. Operating / gross profit and EBITDA are neither PAT nor PBT."""
    flat = re.sub(r"[ \t]+", " ", text or "")
    flat = re.sub(r" ?\n ?", "\n", flat)
    out: list[dict[str, Any]] = []
    # (1) statement of profit and loss: the first line with two or more different year-ends is the column header
    head = re.search(r"profit\s*(?:and|&)\s*loss|statement\s+of\s+profit", flat, re.I)
    if head:
        pos = head.end()
        cols: list[re.Match] = []
        for line_m in re.finditer(r"[^\n]+", flat[pos:pos + 3000]):
            ends = list(_YEAR_END_RX.finditer(line_m.group(0)))
            years_here = [int(m.group(1)) for m in ends]
            if len(set(years_here)) >= 2 and len(set(years_here)) == len(years_here):
                cols, header_line, header_end = ends, line_m.group(0), pos + line_m.end()
                break
        if cols:
            years = [int(m.group(1)) for m in cols]
            header_quote = header_line[cols[0].start():cols[-1].end()]
            mult, unit = unit_near(flat, max(0, head.start() - 200), header_end)
            rows: dict[str, tuple[int, str, list]] = {}
            for line in flat[header_end:].split("\n"):
                if "|" in line:
                    cells = [c.strip() for c in line.strip().strip("|").split("|")]
                    label = " ".join(c for c in cells[:-len(years)] if not re.fullmatch(NUM + r"|", c))
                    vals = cells[-len(years):]
                    nums = [(c, signed_amount(c)) if re.fullmatch(NUM, c) else (c, None) for c in vals]
                else:
                    found = _numbers(line)
                    label = line[:line.find(found[0][0])] if found else line
                    nums = found[-len(years):] if len(found) >= len(years) else []
                kind = _profit_kind(label)
                if not kind or len(nums) != len(years) or all(v is None for _, v in nums):
                    continue
                rank = 0 if re.search(r"for\s+the\s+(?:year|period)\s*(?:\(|$)|after\s+tax", label.strip(), re.I) else 1
                if kind not in rows or rank < rows[kind][0]:
                    rows[kind] = (rank, line.strip(), nums)
            for kind, (_, quote, nums) in rows.items():
                for y, (raw, v) in zip(years, nums):
                    if v is not None:
                        out.append({"fy": fy_label(y - 1), "amount": v * mult, "kind": kind, "quote": quote,
                                    "header_quote": header_quote, "unit": unit, "layout": "statement",
                                    "printed": raw})
            if out:
                return out
    # (2) years as column headers, labelled rows
    fys = [(m, s) for m in FY.finditer(flat) if (s := fy_start(m.group(1), m.group(2)))]
    header: list = []
    for m, s in fys:
        if header and re.fullmatch(r"[\s|:]*(?:Year|FY)?[\s|:]*", flat[header[-1][0].end():m.start()], re.I):
            header.append((m, s))
        elif len(header) < 2:
            header = [(m, s)]
    if len(header) >= 2 and len({s for _, s in header}) == len(header):
        starts = [s for _, s in header]
        tail = flat[header[-1][0].end():]
        mult, unit = amount_unit(flat[:header[0][0].start()] + flat[header[-1][0].end():header[-1][0].end() + 40])
        for lm in re.finditer(r"(?m)^[^\n\d]*?(?:profit|PAT\b|PBT\b)[^\n\d]*$", tail, re.I):
            kind = _profit_kind(lm.group(0))
            if not kind or any(o["kind"] == kind for o in out):
                continue
            after = tail[lm.end():lm.end() + 200]
            nums = []
            for m in re.finditer(r"\s*(" + NUM + r")(?:/-)?", after):
                if m.start() != (nums[-1][2] if nums else 0):
                    break
                nums.append((m.group(1).strip(), signed_amount(m.group(1)), m.end()))
                if len(nums) == len(starts):
                    break
            if len(nums) == len(starts) and None not in [n[1] for n in nums]:
                quote = (lm.group(0) + after[:nums[-1][2]]).strip()
                for s, (raw, v, _) in zip(starts, nums):
                    out.append({"fy": fy_label(s), "amount": v * mult, "kind": kind, "quote": quote,
                                "header_quote": flat[header[0][0].start():header[-1][0].end()], "unit": unit,
                                "layout": "year_columns", "printed": raw})
        if out:
            return out
    # (3) labelled columns, one row per FY ('FY 2022–23  58.48  3.52  3.52  27.52')
    def _seg(i: int) -> str:
        return flat[fys[i][0].end():fys[i + 1][0].start() if i + 1 < len(fys) else len(flat)]
    data_rows = [i for i in range(len(fys)) if len(_numbers(_seg(i))) >= 2]  # a year followed by figures
    first_fy = fys[data_rows[0]][0] if data_rows else None
    if first_fy is not None:
        prev_end = fys[data_rows[0] - 1][0].end() if data_rows[0] > 0 else 0
        head_txt = flat[max(prev_end, first_fy.start() - 400):first_fy.start()]
        labels = list(re.finditer(r"turnover|revenue|operating\s+profit|gross\s+profit|net\s+profit(?:\s+before\s+tax)?|"
                                  r"profits?\s+(?:after|before)\s+tax(?:es)?|\bPAT\b|\bPBT\b|net\s+worth|EBITDA?|"
                                  r"working\s+capital|reserves?", head_txt, re.I))
        kinds = [_profit_kind(m.group(0)) for m in labels]
        if len(labels) >= 2 and any(kinds):
            for i in data_rows:
                m, s = fys[i]
                seg = _seg(i)
                nums = [(raw, v) for raw, v in _numbers(seg)][:len(labels)]
                if len(nums) != len(labels):
                    continue
                stop = seg.find(nums[-1][0]) + len(nums[-1][0])
                quote = (flat[m.start():m.end()] + seg[:stop]).strip()
                for k, (lab, kind) in enumerate(zip(labels, kinds)):
                    if kind:
                        mult, unit = amount_unit(head_txt[lab.end():lab.end() + 30] or head_txt)
                        out.append({"fy": fy_label(s), "amount": nums[k][1] * mult, "kind": kind, "quote": quote,
                                    "header_quote": " ".join(head_txt[labels[0].start():labels[-1].end() + 20].split()),
                                    "unit": unit, "layout": "fy_rows", "printed": nums[k][0]})
    return out


# 'at least 100% of the estimated cost', '80 % of the tender value', '40% (forty percent) of the estimated cost of the
# work', 'not less than 50% of the project cost': a share of the tender's own estimate
_PCT_OF_ESTIMATE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%\s*(?:\([^)]{0,30}\)\s*)?of\s+(?:the\s+)?(?:total\s+)?"
                              r"(?:estimated\s+(?:cost|value|amount)|tender\s+(?:value|cost|amount)|project\s+(?:cost|"
                              r"value)|contract\s+value|put[\s-]*to[\s-]*tender\s+(?:cost|value)|estimate)"
                              r"(?:\s+of\s+the\s+(?:tender|work|project|contract))?", re.I)
_EST_AMOUNT = re.compile(r"(?:₹|Rs\.?|INR)?\s*([\d,]+(?:\.\d+)?)\s*(?:/-)?\s*(lakhs?|lacs?|crores?|cr\b)?", re.I)


def estimate_inr(text: str | None) -> float | None:
    """The tender's estimated value from tender_meta ('Rs. 24,00,000/-', 'INR 3.5 crore', '24 lakh')."""
    m = _EST_AMOUNT.search(str(text or ""))
    if not m or not re.search(r"\d", m.group(1)):
        return None
    try:
        value = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    unit = (m.group(2) or "").lower()
    value *= 1e7 if unit.startswith("cr") else 1e5 if unit.startswith(("lakh", "lac")) else 1.0
    return value if value >= 1e4 else None  # a bare small number is not a rupee estimate


def with_estimate(requirement: str, estimate: float | None) -> str:
    """'100% of the estimated cost' -> '100% of the estimated cost (= Rs 24 lakh)', so the turnover rule and the
    experience judge compare rupees. Unchanged when the tender's estimate is not known."""
    if not estimate:
        return requirement

    def add(m: re.Match) -> str:
        lakh = float(m.group(1)) * estimate / 100 / 1e5
        return f"{m.group(0)} (= Rs {lakh:,.2f} lakh)".replace(".00 lakh", " lakh")
    return _PCT_OF_ESTIMATE.sub(add, requirement or "")


# a corrigendum change of the bid submission deadline ('NIB End date of Bid submission', 'Last date of submission',
# 'Bid due date'), not of the bid opening, pre-bid meeting or document sale
_SUBMISSION_CLAUSE = re.compile(r"(?:end|last|closing|due)\s+date[^|]{0,30}?(?:bid\s+)?submission|submission\s+"
                                r"(?:end|last|closing|due)?\s*date|bid\s+due\s+date|last\s+date\s+(?:and\s+time\s+)?"
                                r"(?:for|of)\s+(?:receipt|submission)", re.I)


def amended_bid_date(meta_date: date | None, changes: list | None) -> date | None:
    """The latest bid submission date: tender_meta's final date, or a later one that a corrigendum change sets for
    the submission deadline (each corrigendum's 'after' date). Never moves the date earlier."""
    best = meta_date
    for ch in changes or []:
        if not isinstance(ch, dict) or not _SUBMISSION_CLAUSE.search(f"{ch.get('clause_ref') or ''} "
                                                                      f"{ch.get('before') or ''}"):
            continue
        if re.search(r"open|pre-?bid|meeting|sale|download", str(ch.get("clause_ref") or ""), re.I):
            continue
        m = _DATE_ANY.search(str(ch.get("after") or ""))
        d = parse_tender_date(m.group(0)) if m else None
        if d and (best is None or d > best):
            best = d
    return best
