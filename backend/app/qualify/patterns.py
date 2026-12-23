"""Deterministic fact patterns over PMS page text. Every fact carries the exact page substring it came from.

Covered: Indian-format amounts, financial years, CA turnover tables (row and column layouts), ISO/IEC certificate
standard + version + certificate number + date table, GSTIN / PAN / CIN, GST REG-06 fields, incorporation dates,
Indian state names in addresses. Anything a pattern cannot read is simply not returned (= no evidence).
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from . import amounts, periods, tables
from .amounts import with_estimate  # noqa: F401 - one reader for amounts, dates and periods; the names stay here for the checks
from .dates import DATE_ANY as _DATE_ANY
from .dates import DAY_MONTH_YEAR, MONTH_DAY_YEAR, MONTHS, parse_date, parse_tender_date  # noqa: F401
from .dates import mk as _mk
from .periods import FY, LAST_AUDITED_RX, as_on_date, audit_assumed, auditable_by, fy_label, fy_start, says_audited  # noqa: F401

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


# ---------------------------------------------------------------- basic values


def parse_inr(s: str) -> float | None:
    s = (s or "").strip().rstrip("/-").strip()
    if not re.fullmatch(r"[\d,]+(?:\.\d+)?", s):
        return None
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


def parse_bid_date(s: str) -> date | None:
    return parse_tender_date(s)


# ---------------------------------------------------------------- turnover tables


def turnover_table(text: str) -> list[dict[str, Any]]:
    """[{fy: '2022-23', amount: float, quote, ...}] from a CA certificate page; [] when no table labelled turnover is recognised."""
    return tables.yearly(text, "turnover")


# ---------------------------------------------------------------- certificates

ISO_STD = re.compile(r"\bISO\s*(?:/\s*IEC\s*)?(\d{4,5}(?:-\d)?)\s*[:\-]\s*((?:19|20)\d{2})\b", re.I)
CERT_NO = re.compile(r"Certificate\s*(?:No\.?|Number)\s*[:\s]*:*\s*([A-Z0-9][A-Z0-9/\-]{4,})", re.I)
DATE_LABELS = [  # what a certificate calls its dates; a surveillance date is neither the issue nor the expiry
    ("surveillance_or_expiry", r"Surv(?:eillance|\.)?\s*audit on or before\s*/\s*Certificate expiry"),
    ("initial", r"(?:Date\s+of\s+)?(?:initial|first|original)\s+(?:registration|certification|issue|approval)(?:\s+date\b(?!\s+of))?|Date\s+of\s+registration|Registration\s+Date|Originally\s+(?:registered|certified|issued)(?:\s+on)?|"
                r"(?:Registered|Certified)\s+since"),
    ("surveillance", r"(?:(?:1st|2nd|3rd|first|second|third|next)\s+)?Surv(?:eillance|\.)\s*(?:audit\s*)?(?:(?:due|[o0]ue|date(?!\s+of)|by|on\s+or\s+before)\b\s*)+"),
    ("recertification_due", r"Re-?\s?certification\s*(?:audit\s*)?(?:due|date)\b(?:\s+(?:date\b(?!\s+of)|by\b|on\b))?|Renewal\s+(?:due|date)\b(?:\s+(?:date\b(?!\s+of)|on\b))?"),
    ("issued", r"Date\s+of\s+(?:this\s+Certificate|(?:re-?\s?)?issue\b|Certification)|(?:Re-?\s?)?Issued?\s+(?:Date|on)\b|Certification\s+Date|Valid\s+from"),
    ("expiry", r"(?:Certificate\s+)?Expiry(?:\s+Date\b(?!\s+of))?|Date\s+of\s+Expiry|Expir(?:es|ing)(?:\s+on)?|Valid\s+(?:until|upto|up\s+to|till|through|thru)"),
]
_DATE_LABEL = re.compile("|".join(f"(?P<{k}>{rx})" for k, rx in DATE_LABELS), re.I)
_LABEL_REACH = 200  # how far from its label a date may stand ('Certificate Expiry (subject to the company maintaining its ... ')


def _together(text: str, days: list[tuple[int, int, str | None]]) -> list[tuple[int, int, str | None]]:
    """The dates that follow the first one of ``days`` with nothing but spaces and marks between them."""
    out = days[:1]
    for d in days[1:]:
        a, b = sorted((out[-1], d))
        if re.search(r"[A-Za-z0-9]", text[a[1]:b[0]]):
            break
        out.append(d)
    return out


def labelled_dates(text: str) -> dict[str, dict[str, Any]]:
    """The dates of a certificate, each by its own label: {initial, issued, surveillance, surveillance_or_expiry, recertification_due, expiry}.
    'Label: date' pairs and rows of labels with a row of as many dates (after or before them) are read. A label whose own date cannot be
    read stays without one: it never takes the date of the next label. Dates that cannot be right (a certificate that ends before it is
    issued: a misread scan) are left out. Of several surveillance dates the first after the issue is given."""
    text = text or ""
    marks = [(m.start(), m.end(), m.lastgroup) for m in _DATE_LABEL.finditer(text)] + [(m.start(), m.end(), None) for m in _DATE_ANY.finditer(text)]
    runs: list[list[tuple[int, int, str | None]]] = []
    for x in sorted(marks):  # labels and dates in runs: L D L D ..., L L L D D D or D D D L L L
        spoiled = runs and x[2] and runs[-1][-1][2] and re.search(r"\d", text[runs[-1][-1][1]:x[0]])  # a date the scan spoiled stands between two labels
        if runs and (runs[-1][-1][2] is None) == (x[2] is None) and not spoiled:
            runs[-1].append(x)
        else:
            runs.append([x])
    got: list[tuple[str, date, dict[str, Any]]] = []
    used: set[int] = set()

    def take(label: tuple, day: tuple, beside: bool) -> None:
        d = parse_date(text[day[0]:day[1]])
        if d:
            said = text[day[0]:day[1]]
            got.append((label[2], d, {"date": d, "text": said, "label_quote": text[label[0]:day[1]] if beside else text[label[0]:label[1]], "date_quote": said}))
            used.add(day[0])
    for k, run in enumerate(runs):
        if run[0][2] is None:
            continue
        after, before = runs[k + 1] if k + 1 < len(runs) and runs[k + 1][0][2] is None else [], [x for x in runs[k - 1] if x[2] is None and x[0] not in used] if k else []
        after = after if after and after[0][0] - run[-1][1] <= _LABEL_REACH else []
        before = before if before and run[0][0] - before[-1][1] <= _LABEL_REACH else []
        if len(run) == 1:
            if after:
                take(run[0], after[0], after[0][0] - run[0][1] <= 40)
                if len(after) > 1 and re.match(r"valid\s+from", text[run[0][0]:run[0][1]], re.I) and re.fullmatch(r"\s*(?:to|till|until|up\s*to|[-–])\s*", text[after[0][1]:after[1][0]], re.I):
                    take((run[0][0], run[0][1], "expiry"), after[1], False)
        else:  # as many dates as labels, standing together; with one more or less (a misread one) nobody can say which is whose
            row = next((c for c in (_together(text, after), _together(text, before[::-1])[::-1]) if len(c) == len(run)), [])
            for label, day in zip(run, row):
                take(label, day, False)
    out: dict[str, dict[str, Any]] = {}
    for key, _, v in got:
        if key != "surveillance":
            out.setdefault(key, v)
    ends = [v["date"] for k, v in out.items() if k in ("expiry", "surveillance_or_expiry", "recertification_due")]
    fits = next((v for key, d, v in got if key == "issued" and ends and d <= min(ends)), None)
    if fits:  # the label stands twice on the page: the date that fits the certificate's own end is its issue
        out["issued"] = fits
    begun = (out.get("issued") or out.get("initial") or {}).get("date")
    if begun:
        out = {k: v for k, v in out.items() if k in ("initial", "issued") or v["date"] >= begun}
        if out.get("initial") and out["initial"]["date"] > begun:
            del out["initial"]
    audits = sorted((d, i) for i, (key, d, _) in enumerate(got) if key == "surveillance" and (not begun or d >= begun))
    if audits:
        out["surveillance"] = got[audits[0][1]][2]
        if not {"expiry", "surveillance_or_expiry"} & set(out):  # no end is readable: it runs at least to its first audit
            out["surveillance_or_expiry"] = out["surveillance"]
    return out


def certificate_facts(text: str) -> dict[str, Any]:
    """Standards (family, version), certificate number and labelled dates from one certificate page."""
    standards = [{"family": m.group(1), "version": m.group(2), "quote": m.group(0).strip()} for m in ISO_STD.finditer(text)]
    cert = CERT_NO.search(text)
    found = labelled_dates(text)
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


def required_amount_inr(requirement: str, numeric_rule: dict | None, thing: str | None = None) -> float | None:
    """The first rupee amount a condition asks of ``thing`` (any company figure when none is given); None when none can be read
    (amounts.asked has the whole reading)."""
    for kind in [thing] if thing else ["turnover", "net_worth", "profit", "solvency", "credit"]:
        got = amounts.asked(requirement, kind, numeric_rule)
        if got.values and not got.open:
            return got.values[0].inr
    return None


NUM_WORDS = {w: n for w, n in amounts._ONES.items() if n} | amounts._TENS
_DATE_TEXT = (r"\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})(?![\d])|" + DAY_MONTH_YEAR + "|" + MONTH_DAY_YEAR)
period = periods.read


def required_fy_window(requirement: str, bid_date: date | None) -> tuple[list[str], str]:
    """(financial years, how) from the shared resolver (`period`, financial reading)."""
    p = period(requirement, bid_date, financial=True)
    return p["fys"], (p["problem"] or p["how"])


# ---------------------------------------------------------------- dates that can drive a verdict (quote-backed)

_MONTH_NAMES = (r"January|February|March|April|May|June|July|August|September|October|November|December|"
                r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec")
DATE_TOKEN = re.compile(
    r"(?<![\w/.-])(?P<d>\d{1,2})\s*(?:st|nd|rd|th|[°º%*])?[\s.,/'’–-]+(?P<mon>" + _MONTH_NAMES + r")(?![a-z])[\s.,/'’–-]*(?P<y>(?:19|20)\d{2})\b"
    r"|(?<![\d/.-])(?P<d2>\d{1,2})[./-](?P<m2>\d{1,2})[./-](?P<y2>(?:19|20)\d{2})(?!\d|[/.-]\d)"
    r"|\b(?P<mon3>" + _MONTH_NAMES + r")\.?\s+(?P<d3>\d{1,2})(?:st|nd|rd|th)?[\s,'’]+(?P<y3>(?:19|20)\d{2})\b", re.I)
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
    for mon, y, d in (("mon", "y", "d"), ("mon3", "y3", "d3")):
        if m.group(mon):
            return _mk(int(m.group(y)), MONTHS[m.group(mon).lower()], int(m.group(d)))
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
    return out or tables.yearly(text, "net_worth")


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
CMMI_LEVEL = re.compile(r"CMMI[®™\s]*(?:(?:[-(]?\s*(?:DEV|SVC|Development|Services)\b\)?|V\s*\d(?:\.\d)?)[\s,:;–-]*){0,4}(?:Maturity\s+)?(?:Level|ML)\s*[-:]?\s*(\d)", re.I)


def cmmi_facts(text: str) -> dict[str, Any] | None:
    m = CMMI_LEVEL.search(text)
    if not m:
        return None
    out: dict[str, Any] = {"level": int(m.group(1)), "quote": m.group(0)}
    days = labelled_dates(text)
    if end := days.get("expiry"):
        out["valid_until"], out["valid_until_quote"], out["valid_until_label"] = end["date"], end["date_quote"], "Certificate Expiry" if "expiry" in end["label_quote"].lower() else " ".join(end["label_quote"].split())[:40]
    cert = re.search(r"Certificate\s*(?:No\.?|Number)\s*[:\-]?\s*([A-Z0-9][A-Z0-9 \-/]{4,})", text)
    if cert:
        out["certificate_number_quote"] = cert.group(0).strip()
    for key in ("initial", "issued"):
        if key in days:
            out[key], out[key + "_quote"] = days[key]["date"], days[key]["date_quote"]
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
    if not out:  # one labelled column or one line of figures: the shared table reader
        out = [{**r, "kind": "PAT"} for r in tables.yearly(text or "", "profit")]
    return out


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
