"""Deterministic fact patterns over PMS page text. Every fact carries the exact page substring it came from.

Covered: Indian-format amounts, financial years, CA turnover tables (row and column layouts), ISO/IEC certificate
standard + version + certificate number + date table, GSTIN / PAN / CIN, GST REG-06 fields, incorporation dates,
Indian state names in addresses. Anything a pattern cannot read is simply not returned (= no evidence).
"""
from __future__ import annotations

import re
from datetime import date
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


def parse_bid_date(s: str) -> date | None:
    m = re.search(r"(\d{1,2})-([A-Za-z]{3})-(\d{4})", s or "")
    if m and m.group(2).lower() in MONTHS:
        return _mk(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
    return parse_date(s or "")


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
    return None


def required_fy_window(requirement: str, bid_date: date | None) -> tuple[list[str], str]:
    """Explicit years ('2022–23 to 2024–25') win; else 'last N financial years' before the bid date."""
    starts = sorted({s for m in FY.finditer(requirement or "") if (s := fy_start(m.group(1), m.group(2)))})
    if len(starts) >= 2:
        return [fy_label(y) for y in range(starts[0], starts[-1] + 1)], "explicit in the requirement"
    if len(starts) == 1:
        return [fy_label(starts[0])], "explicit in the requirement"
    words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "seven": 7, "ten": 10}
    m = re.search(r"(?:last|past|preceding|previous)\s+(\w+)\s+(?:\(\s*\w+\s*\)\s+)?(?:audited\s+|completed\s+)?"
                  r"(?:financial|fiscal)\s+years", requirement or "", re.I)
    if m and bid_date:
        n = int(m.group(1)) if m.group(1).isdigit() else words.get(m.group(1).lower())
        if n:
            last_closed = bid_date.year - 1 if bid_date.month <= 3 else bid_date.year  # last FY ended by the bid date
            return [fy_label(y) for y in range(last_closed - n, last_closed)], \
                f"last {n} completed FYs before the bid date"
    return [], "not stated"


# ---------------------------------------------------------------- dates that can drive a verdict (quote-backed)

_MONTH_NAMES = (r"January|February|March|April|May|June|July|August|September|October|November|December|"
                r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec")
DATE_TOKEN = re.compile(
    r"(?P<d>\d{1,2})\s*(?:st|nd|rd|th|[°º%*])?\s+(?P<mon>" + _MONTH_NAMES + r")\.?,?\s+(?P<y>(?:19|20)\d{2})\b"
    r"|(?<![\d/.-])(?P<d2>\d{1,2})[./-](?P<m2>\d{1,2})[./-](?P<y2>(?:19|20)\d{2})(?![\d/.-])", re.I)
_ROLE_BEFORE = [  # label immediately before the date -> role
    ("start", re.compile(r"(?:Contract|Agreement|Project|Engagement)\s+Period\s*:?\s*From\s*[_\s:]*$", re.I)),
    ("start", re.compile(r"\b(?:commenc\w*|start(?:ed|ing)?|since|w\.e\.f\.?)\s*(?:on|from|date)?\s*[:\-]?\s*$", re.I)),
    ("end", re.compile(r"\bFrom\s*[_\s]*\S+[_\s]*To\s*[_\s:]*$", re.I)),
    ("end", re.compile(r"\b(?:completed|completion|till|until|up\s*to|ended)\s*(?:on|date)?\s*[:\-]?\s*$", re.I)),
    # dates of letters, e-mails, tenders and references are 'reference' dates: shown, never an experience anchor
    ("reference", re.compile(r"(?:\bRef(?:erence)?\.?\s*(?:No\.?)?|\b(?:your|our)\s+(?:letter|e-?mail)|\b(?:letter|e-?mail|"
                             r"tender(?:\s+notice)?|RFP|NIT|bid|proposal|quotation)\b)[^\n]{0,40}?\bdated\s*[:\-]?\s*$",
                             re.I)),
    ("award", re.compile(r"(?:Order\s*No\.?|Work\s*Order|Purchase\s*Order|LO[Il]|Letter of (?:Intent|Award)|"
                         r"Agreement|Contract)[^\n]{0,40}?\bDated?\s*[-:]?\s*$", re.I)),
    ("document", re.compile(r"(?:^|\n)\s*Dated?\s*[:\-]?\s*$", re.I)),
]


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
    for m in DATE_TOKEN.finditer(text):
        value = _token_date(m)
        if not value:
            continue
        before = text[max(0, m.start() - 80):m.start()]
        for role, rx in _ROLE_BEFORE:
            lm = rx.search(before)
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
    return out


def reference_date(text: str, bid_date: date | None) -> tuple[date | None, str]:
    """A criterion's own reference date ('as on 31.03.2026'), else the bid date."""
    m = re.search(r"as\s+on\s+(\d{1,2}[./-]\d{1,2}[./-]\d{4}|\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]+,?\s+\d{4})", text or "", re.I)
    if m:
        d = parse_date(m.group(1))
        if d:
            return d, f"'as on {m.group(1)}' in the requirement"
    return bid_date, "bid date"
