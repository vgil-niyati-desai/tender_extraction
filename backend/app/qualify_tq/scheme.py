"""The marking scheme of a technical-scoring row: how marks are earned, read from the row's own printed words, and the
arithmetic. Pure functions (no PMS, no LLM).

The printed text decides; the extracted slabs are used when the text gives no complete scheme, and only if their marks
are printed in the row. A scheme no rule can read is 'person': the evidence is still checked, a person gives the marks.

The model of a rule: what the number counts (`measure`), and steps with two ends, each included or not. Every number of a label
is typed first (`quantities`): rupees, percent, years, things. What changes from slab to slab is what the slabs count.

Kinds:
  bands           marks per range of a number, put in order once (`order_steps`): no gaps, a range only where two slabs hold one value
  base_increment  a start, the marks at the start (0 for 'over and above N'), then marks for each further unit
  per_unit        N marks for each unit (or for every k units), up to a cap
  compound        count-and-value options ('1 project of 10 Cr or 2 of 5 Cr')
  named           marks per separately named thing (alternatives of one thing: the best one counts, never the sum)
  all_or_nothing  the row's maximum when the stated condition (with its number, if any) is met
  proportional    maximum x shown / target, capped
  person          open: no printed rule that gives a number, or one that cannot be placed; `person_reason` says why

`marks_range` applies a rule to a number: (certain, highest possible, why they differ). `marks_for` is its first figure. A percentage is
never an amount: 'x% of the estimated cost' is worked out when that cost is known (printed, or in `item['bases']`), else the row is open.
"""
from __future__ import annotations

import re
from typing import Any

_UNITS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_WORDS = {"nil": 0, "zero": 0, "no": 0, "single": 1, **{w: n for n, w in enumerate(_UNITS, 1)}, "ten": 10, "eleven": 11, "twelve": 12,
          "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, **_TENS,
          "hundred": 100, "one hundred": 100, "two hundred": 200}
_NW = (rf"(?:{'|'.join(_TENS)})(?:[ -](?:{'|'.join(_UNITS)}))?|(?:one |two )?hundred|"
       + "|".join(w for w in _WORDS if w not in _TENS and "hundred" not in w and w not in ("nil", "zero", "no", "single")))
_N = rf"(?:\d+(?:,\d{{2,3}})*(?:\.\d+)?|\b(?:{_NW})\b)(?:\s*\(\s*\d+\s*\))?"
_MK = r"(?:marks?|points?|pts?\.?)"
_CRORE, _LAKH = r"cr(?:ores?|s)?\b\.?", r"(?:lakhs?|lacs?)\b\.?"


def number(raw: str | None) -> float | None:
    """'5', '1,000', 'two', 'two (02)' -> a number."""
    s = re.sub(r"\(.*?\)", "", str(raw or "")).strip().lower().replace(",", "")
    if s in _WORDS:
        return float(_WORDS[s])
    tens = re.fullmatch(r"(\w+)[ -](\w+)", s)
    if tens and tens.group(1) in _TENS and tens.group(2) in _UNITS:
        return float(_TENS[tens.group(1)] + _WORDS[tens.group(2)])
    try:
        return float(s)
    except ValueError:
        return None


def normalise(text: str) -> str:
    """One spelling for operators, dashes and spaces; line breaks are kept (they separate slabs)."""
    t = (text or "").replace("≥", ">=").replace("≤", "<=").replace("=>", ">=").replace("=<", "<=")
    t = re.sub(r"([<>])\s+=", r"\1=", t)
    t = re.sub(r"[–—‒−]", "-", t).replace("₹", "Rs. ").replace("\r", "\n")
    t = re.sub(r"\babv\b\.?", "above", t, flags=re.I)
    t = re.sub(r"(\d)to(\d)", r"\1 to \2", t)
    t = re.sub(r"\b(?:one\s+and\s+a\s+half|1\s*½)(?=\s*(?:marks?|points?)\b)", "1.5", t, flags=re.I)
    t = re.sub(r"(?:\bhalf\s+(?:a\s+)?|½\s*)(?=(?:marks?|points?)\b)", "0.5 ", t, flags=re.I)
    t = re.sub(r"\s*(?:…|\.{3,})\s*(?=\d)", " - ", t)  # 'two certificates ... 5'
    t = re.sub(r"[ \t]+", " ", t)
    return re.sub(r" ?\n ?", "\n", t).strip()


# ---------------------------------------------------------------- what is counted

# things counted inside one project, or other papers: no check of PMS evidence gives these numbers
_SCALE = (r"users?|branch(?:es)?|records?|modules?|transactions?|beds?|seats?|accounts?|locations?|sites?|terminals?|"
          r"villages?|devices?|features?|kms?\b|kilomet\w+|hours?|hrs?\b|days?|minutes?|mins?\b|"
          r"languages?|audits?|audit\s+reports?|drills?|patents?|awards?|trainings?")
MEASURES = [  # (measure, noun)
    ("percent", r"%|per\s*cent|percent|deviation"),
    ("years", r"years?|yrs?\b"),
    ("states", r"states?|union\s+territor\w+|\bUTs?\b"),
    ("employees", r"employees?|staff|manpower|personnel|professionals?|engineers?|resources?\b|persons?|people|consultants?"),
    ("certificates", r"certificat(?:es?|ions?)|accreditations?|empanelments?"),
    ("centres", r"(?:support|service|development)?\s*(?:cent(?:re|er)s?|offices?)"),
    ("clients", r"banks?|\bUCBs?\b|\bDCCBs?\b|societ(?:y|ies)|unions?|clients?|customers?|institutions?|institutes?|"
                r"universit(?:y|ies)|municipalit(?:y|ies)|corporations?|departments?|organi[sz]ations?|hospitals?"),
    ("projects", r"projects?|assignments?|orders?|contracts?|works?\b|implementations?|installations?|deployments?|"
                 r"engagements?|credentials?|portals?|websites?|apps?\b|applications?|systems?|solutions?|integrations?|"
                 r"migrations?|references?|jobs?"),
]
UNCOUNTED = {"percent", "scale"}
CONTINUOUS = ("years", "rupees", "percent")  # measured, not counted: 'more than 5' begins just above 5, not at 6


def measure_of(text: str) -> str | None:
    """What a number in a label counts, from the noun that follows it (the first noun after the last number)."""
    t = _NOT_COUNTED.sub(" ", normalise(text))
    after = re.split(r"\d[\d,.]*\+?|\b(?:" + _NW + r")\b", t, flags=re.I)[-1]
    money = re.search(rf"(?<![A-Za-z])(?:{_CRORE}|{_LAKH}|(?:Rs|INR)\b)", t, re.I)
    if money and not re.search(rf"(?:{_CRORE}|{_LAKH})\s*(?:\w+\s+)?(?:{_SCALE})\b", t, re.I):
        return "rupees"
    for chunk in (after, t):
        best = None
        for name, rx in [("scale", _SCALE)] + MEASURES:
            m = re.search(rf"(?<![A-Za-z])(?:{rx})(?![A-Za-z])", chunk, re.I)
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), name)
        if best:
            return best[1]
    return None


# ---------------------------------------------------------------- the numbers of a label, and its two ends

# numbers that are never the number a label counts: a look-back or averaging period, a financial year or date, the number of a
# standard, level or clause
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|"
          r"dec(?:ember)?)\b")
_NOT_COUNTED = re.compile(rf"\(?\b(?:(?:avg|average)\.?\s+(?:of|for|over)\s+(?:the\s+)?(?:last\s+)?|last\s+|past\s+|previous\s+|"
                          rf"preceding\s+|within\s+)(?:the\s+)?(?:last\s+)?(?:{_N})\s*(?:completed\s+|consecutive\s+)?(?:financial\s+)?"
                          r"(?:years?|yrs?|months?|FYs?)\b\)?|\bnot\s+older\s+than\s+\d+\s+\w+|\b(?:ISO|IEC|CMMI?|Tier|Level|"
                          r"L|ML)\s*[-:/]?\s*(?:IEC\s*)?(?:(?:level|lev|ML|L)\.?\s*)?(?:\d+|[IV]+\b)(?:[-:]\d+)*|"
                          rf"\b(?:all|each\s+of)\s+(?:the\s+)?(?:last\s+)?(?:{_N})\s+(?:preceding\s+|consecutive\s+)?(?:financial\s+)?years?\b|"
                          r"\b(?:the\s+)?(?:\d|three|two|five)\s+(?:completed\s+|consecutive\s+)?financial\s+years?\b|"
                          r"\b(?:FY\s*)?(?:19|20)\d\d\s*-\s*(?:(?:19|20)\d\d|\d\d)\b(?!\s*(?:-|to)\s*\d+\s*(?:cr|la))|"
                          rf"\b\d{{1,2}}\s*[./-]\s*\d{{1,2}}\s*[./-]\s*(?:19|20)\d\d\b|\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH}\b\.?(?:,?\s+(?:19|20)\d\d\b)?|"
                          rf"\b{_MONTH}\.?,?\s+(?:19|20)\d\d\b|\b(?:in|year|FY|during|since|till|until|by|ending|calendar)\s+(?:19|20)\d\d\b|"
                          r"\b(?:clause|section|annexure|annex|appendix|serial|form|para(?:graph)?|page|schedule|volume)\s*(?:no\.?)?\s*[-:]?\s*"
                          r"\d+(?:\.\d+)*", re.I)
# one spelling for every way to print an end: the longer wording first ('not more than' before 'more than')
_PLAIN = r"(?=\s*(?:Rs\.?|INR)?\s*\d)"
_ENDS = [
    (r"\b(?:(?:more|greater|higher)\s+than\s+or\s+equals?\s+to|equals?\s+to\s+or\s+(?:more|greater|higher|above)(?:\s+than)?|above\s+or\s+equal\s+to|"
     r"(?:not|no)\s+(?:less|lesser|lower|fewer)\s+than|not\s+below|at\s*least|minimum(?:\s+of)?|min\b\.?(?:\s+of)?|starting\s+from)", " >= "),
    (r"\b(?:(?:less|lesser|lower|fewer)\s+than\s+or\s+equals?\s+to|equals?\s+to\s+or\s+(?:less|lower|below|fewer)(?:\s+than)?|"
     r"(?:not|no)\s+(?:more|greater|higher)\s+than|(?:do(?:es)?\s+|shall\s+)?not\s+(?:exceed(?:ing)?|above|over)|at\s+(?:the\s+)?most|up\s*to\s+(?:a\s+)?max(?:imum)?(?:\s+of)?|"
     r"up\s*to|maximum(?:\s+of)?|max\b\.?(?:\s+of)?)", " <= "),
    (rf"(?:\bor|\band|&|/)\s*(?:more|above|over|higher|greater|upwards?|onwards?|up(?!\s*to))\b(?!\s+than)(?!{_PLAIN})|\bonwards?\b|(?<=\d)\s*\+", " ]> "),
    (rf"(?:\bor|\band|&|/)\s*(?:less|below|under|fewer|lower)\b(?!\s+than)(?!{_PLAIN})", " ]< "),
    (r"\b(?:(?:more|greater|higher)\s+than|above|over|exceed(?:ing|s)?|beyond|in\s+excess\s+of)\b", " > "),
    (r"\b(?:(?:less|lesser|lower|fewer)\s+than|below|under)\b", " < "),
]
_LINK = re.compile(r"[\s,()&/.-]*(?:(?:to|and|but|or|between|from|both|inclusive|nos?|Rs|INR|years?|yrs?|<=|>=|<|>)[\s,()&/.-]*)*", re.I)
_BIG = {"cr": 1e7, "la": 1e5, "mi": 1e6, "mn": 1e6, "bi": 1e9}
_COUNTED_KINDS = ("projects", "clients", "states", "certificates", "employees", "centres", "scale")
# a share of an amount: '80% of the estimated cost'
_AMOUNT_NAME = (r"(?:(?:total|annual|average|estimated|approximate|tentative|tender(?:ed)?|project|contract|work|bid|order|advertised|quoted|"
                r"indicative|budgeted|approved|current|present)\s+)*(?:cost|value|amount|price|budget|turnover|estimate)\b(?:\s+(?:of|put\s+to)\s+"
                r"(?:the\s+)?(?:this\s+)?(?:project|work|tender|contract|bid)s?\b)*|\bE\.?C\.?V\b\.?|\bP\.?A\.?C\b\.?|\bN\.?I\.?T\b\.?\s*(?:value|cost|amount)?")
_SHARE = re.compile(rf"(\d+(?:\.\d+)?)\s*(?:%|per\s*cent\b|percent\b)\s*(?:\(.{{0,30}}?\)\s*)?(?:or\s+(?:more|above)\s+)?of\s+(?:the\s+|its\s+|this\s+)*({_AMOUNT_NAME})", re.I)


def _blank(rx: re.Pattern, t: str) -> str:
    return rx.sub(lambda m: " " * len(m.group(0)), t)


def quantities(text: str, hint: str | None = None) -> list[dict[str, Any]]:
    """The numbers of a text with what each one counts: {value, what, op, start, end, bare}. `what` is rupees, percent, years, a
    thing counted or None; `op` is the end it prints ('>=', '>', '<=', '<', None). A number takes the unit of its neighbour
    only across a range ('10 to 25 Crore'): in '3 projects of 5 Crore' the three stays a number of projects."""
    t = re.sub(r"\b(?:Rs|INR)\.?\s*(?=\d)", "Rs. ", normalise(text), flags=re.I)
    t = _blank(_NOT_COUNTED, re.sub(r"\(\s*\d+\s*\)", lambda m: " " * len(m.group(0)), t))
    t = re.sub(rf"\ball\s+(?=(?:{_NW}|\d)\b)", "at least ", t, flags=re.I)
    for rx, sign in _ENDS:
        t = re.sub(rx, sign, t, flags=re.I)
    t = re.sub(r"(?<![<>\]])([<>]=?)", r" \1 ", t)
    found = list(re.finditer(rf"(?<![\w.])(?:\d+(?:,\d{{2,3}})*(?:\.\d+)?)(?=\D|$)|\b(?:{_NW}|single)\b", t, re.I))
    out: list[dict[str, Any]] = []
    for i, m in enumerate(found):
        end = found[i + 1].start() if i + 1 < len(found) else len(t)
        after, before = t[m.end():end], t[found[i - 1].end() if i else 0:m.start()]
        value, what, mult = number(m.group(0)), None, None
        big = re.match(r"\s*(cr(?:ores?|s)?\b|la(?:khs?|cs?)\b|millions?\b|mn\b|billions?\b)\.?", after, re.I)
        if big:
            what, mult = "rupees", _BIG[big.group(1)[:2].lower()]
        elif re.match(r"\s*(?:%|per\s*cent\b|percent\b)", after, re.I):
            what = "percent"
        elif re.search(r"(?:Rs|INR)\b\.?\s*$", before, re.I):
            what = "rupees"
        elif re.match(r"\s*months?\b", after, re.I):
            what, mult = "years", 1 / 12
        else:
            noun = _first_noun(re.split(r"[;:,\]]|<|>", after)[0])
            what = noun if noun != "percent" else None
        lead = re.search(r"(<=|>=|(?<!\])<|(?<!\])>)\s*((?:[A-Za-z./']+\s+){0,5})\s*(?:Rs\.?|INR)?\s*$", before, re.I)
        tail = re.match(r"[^;:<>\]\d]{0,60}\](<|>)", after)
        op = lead.group(1) if lead else {">": ">=", "<": "<="}[tail.group(1)] if tail else None
        out.append({"value": value, "what": what, "mult": mult, "op": op, "start": m.start(), "end": m.end(), "after": after})
    for i in range(len(out) - 2, -1, -1):  # '10 to 25 Crore', '5 to 10 projects'
        x, y = out[i], out[i + 1]
        if _LINK.fullmatch(re.sub(r"\][<>]", " ", x["after"])) and (x["what"] is None or x["what"] == y["what"] and x["mult"] is None) and y["what"]:
            x["what"] = y["what"]
            x["mult"] = x["mult"] or (y["mult"] if x["value"] < 1e5 else None)
    for x, y in zip(out, out[1:]):  # 'more than 5 projects and up to 10'
        gap = re.sub(r"^\s*(?:cr\w*|la\w*|%)\.?", " ", x["after"], flags=re.I)
        first_noun = re.sub(rf"(?<![A-Za-z])(?:{'|'.join(r for _, r in [('scale', _SCALE)] + MEASURES)})(?![A-Za-z])", " ", gap, flags=re.I)
        if y["what"] is None and x["what"] and (y["op"] or re.search(r"(?:-|\bto\b)\s*$", gap)) and _LINK.fullmatch(first_noun):
            y["what"], y["mult"] = x["what"], y["mult"] or (x["mult"] if y["value"] < 1e5 else None)
    big = _BIG.get(str(hint or "")[:2])
    for x in out:
        x["bare"] = x["mult"] is None and x["value"] < 1e4  # an amount that prints no unit
        if x["mult"] is None and x["what"] in (None, "rupees") and x["value"] < 1e5 and big:
            x["mult"], x["bare"] = big, False
            x["what"] = "rupees"
        x["value"] = round(x["value"] * (x["mult"] or 1.0), 6)
    return out


def _first_noun(chunk: str) -> str | None:
    best = None
    for name, rx in [("scale", _SCALE)] + MEASURES:
        m = re.search(rf"(?<![A-Za-z])(?:{rx})(?![A-Za-z])", " ".join(chunk.split()[:7]), re.I)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), name)
    return best[1] if best else None


def _ends(qs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """{lo, lo_inc, hi, hi_inc} of the numbers of one kind, in the order printed. The first number of each end counts."""
    if not qs:
        return None
    b: dict[str, Any] = {"lo": None, "lo_inc": True, "hi": None, "hi_inc": True}
    if len(qs) > 1 and qs[0]["op"] is None and qs[1]["op"] in ("<", "<=") and re.match(
            r"\s*(?:(?:cr\w*|la\w+)\.?\s*)?<(=?)\s*[A-Za-z][A-Za-z. ]*<=?\s*(?:Rs\.?|INR)?\s*$", qs[0]["after"], re.I):  # '20 <= X <= 35'
        return {"lo": qs[0]["value"], "lo_inc": "<=" in qs[0]["after"].split("<", 1)[1].join(["<", ""])[:2], "hi": qs[1]["value"], "hi_inc": qs[1]["op"] == "<="}
    for i, x in enumerate(qs):
        nxt = qs[i + 1] if i + 1 < len(qs) else None
        prev = qs[i - 1] if i else None
        if x["op"] in (">", ">="):
            if b["lo"] is None and b["hi"] is None or b["lo"] is None and x["value"] <= b["hi"]:
                b.update(lo=x["value"], lo_inc=x["op"] == ">=")
        elif x["op"] in ("<", "<="):
            if b["hi"] is None and (b["lo"] is None or x["value"] >= b["lo"]):
                b.update(hi=x["value"], hi_inc=x["op"] == "<=")
        elif nxt and b["lo"] is None and b["hi"] is None and nxt["value"] >= x["value"] and (
                nxt["op"] in ("<", "<=") or nxt["op"] is None and re.search(r"(?:-|\bto|\band)\s*(?:Rs\.?|INR)?\s*$", x["after"], re.I)):
            b.update(lo=x["value"], lo_inc=True)
        elif prev and b["lo"] is not None and b["hi"] is None and x["value"] >= b["lo"] and \
                re.search(r"(?:-|\bto|\band)\s*(?:Rs\.?|INR)?\s*$", prev["after"], re.I):
            b.update(hi=x["value"], hi_inc=True)
        elif b["lo"] is None and b["hi"] is None:
            return {"lo": x["value"], "lo_inc": True, "hi": x["value"], "hi_inc": True, "exact": True}
    return b if b["lo"] is not None or b["hi"] is not None else None


def bounds(label: str, unit_hint: str | None = None) -> dict[str, Any] | None:
    """{lo, lo_inc, hi, hi_inc} of a slab label, for the thing its first number counts; None when it holds no number."""
    qs = quantities(label, unit_hint)
    return _ends([x for x in qs if x["what"] == qs[0]["what"]]) if qs else None


def inside(v: float, b: dict[str, Any]) -> bool:
    if b.get("lo") is not None and (v < b["lo"] or (v == b["lo"] and not b.get("lo_inc", True))):
        return False
    return not (b.get("hi") is not None and (v > b["hi"] or (v == b["hi"] and not b.get("hi_inc", True))))


# ---------------------------------------------------------------- the row's printed (label, marks) pairs

_CAP = re.compile(r"\b(?:max(?:imum)?|overall|total|subject\s+to|up\s*to\s+a)\b[\s.:]*(?:of\s+)?(?:marks?|points?|score)?[\s.:=-]*"
                  r"(?:of\s+)?(?:" + _N + r")\s*(?:" + _MK + r")?|\bmax(?:imum)?\.?\s*(?:marks?|points?)\s*[:=-]?\s*\d+", re.I)
_END = r"(?=\s*(?:[;,\n/)\]]|\.(?!\d)|$|\(?(?:[a-z]|[ivx]{1,4}|\d{1,2})\)|\band\b))"
_PAIR = re.compile(
    rf"(?:(?:[:=]|-|\(|\[|\bcarr(?:y|ies)|\b(?:will|shall)\s+(?:get|earn|fetch|be\s+(?:given|awarded))|\b(?:fetch(?:es)?|gets|earns)|\bi\.e\.?)\s*"
    rf"(?P<a>{_N}|nil|zero)\s*{_MK}(?:\s*[)\]])?"
    rf"|(?:[:=]|\[|\bor\s+less\s*-|\belse|\botherwise)\s*(?P<b>\d+(?:\.\d+)?|nil|zero)(?:\s*\])?{_END})", re.I)
_LABEL_START = re.compile(r"\n|;|(?:basis\s+of\s+)?\b(?:marking|marks|slabs?|scoring|points)\b[^:;\n]{0,40}:|"
                          r"(?<!\bRs)(?<!\bCr)(?<!\bNo)(?<!\bNos)(?<!\bavg)(?<!\bviz)(?<!\bLev)(?<!\bGovt)(?<!\bLtd)(?<!\bDept)(?<!\bmin)(?<!\bmax)(?<!\bapprox)\.\s+"
                          r"(?=(?-i:[\d(<>A-Z]))|"
                          r"(?<=[\s(;])\(?(?:[a-hj-z]|[ivx]{1,4})\)\s*", re.I)


_SUB_NUMBER = re.compile(rf"((?:^|[\n;:.]|\bmarks,)\s*)\d{{1,2}}(?:\.\d{{1,2}})+\s+(?=(?-i:[A-Z]))(?!(?:{_CRORE}|{_LAKH}|%|years?|yrs?))", re.I)  # '5.1 Cloud services'
_WHEN = r"(?:for|if|where|when|in\s+case)"
_SUBJECT = re.compile(rf"(^|[\n;.]\s*)(?:the\s+)?(?:bidders?|firms?|agency|agencies|compan(?:y|ies)|applicants?|tenderers?)\s+(?:(?:will|shall|would)\s+)?"
                      rf"(?:get|earn|be\s+(?:given|awarded|allotted))\s+(?={_N}\s*{_MK}\s*{_WHEN}\b)", re.I)
# 'minus 2 marks', '(-) 2 marks', ': -2 marks' (a dash that touches the figure after a colon; ':- 2' and ' - 2' only separate)
_MINUS = re.compile(rf"\bminus\s+(?={_N})|\(\s*-\s*\)\s*(?={_N})|(?<=[:=]) -(?=\d+(?:\.\d+)?\s*{_MK})", re.I)


def _clean_label(s: str) -> str:
    s = re.sub(r"^[\s;,.:)\]/&|-]+", "", s)
    s = re.sub(r"^(?:and|or|else)\b[\s,:]*", "", s, flags=re.I)
    s = re.sub(r"^\(?(?:[a-h]|[ivx]{1,4})\)\s*", "", s, flags=re.I)
    return re.sub(r"[\s:=(\[-]+$", "", " ".join(s.split()))


def pairs(text: str, one: bool = False) -> list[tuple[str, float]]:
    """The printed (label, marks) pairs of a row, in order: label first ('A: 5 marks; B - 8 marks'), else marks first
    ('3 marks: A'). `one`: a single slab without any sign between label and marks is believed too ('for 3 banks 5 marks')."""
    t = normalise(text)
    if re.search(r"(?:^|[\s:;])1\.\s", t) and re.search(r"[\s;]2\.\s", t):  # '1. A - 5 marks; 2. B - 3 marks': list numbers
        t = re.sub(r"(^|[\s:;])\d{1,2}\.\s+(?=\S)", r"\1", t)
    t = re.sub(rf"(\bbelow|\bunder|\bfollows|:)\s*:?\s*\(\s*{_N}\s*{_MK}\s*\)", r"\1:", t, flags=re.I)  # the row's own maximum
    heads = list(re.finditer(rf"\(\s*{_N}\s*{_MK}\s*\)\s*(?=:)", t, re.I))
    if len(heads) == 1 and not re.search(rf"{_N}\s*{_MK}", t[:heads[0].start()], re.I) and len(re.findall(rf"{_N}\s*{_MK}", t[heads[0].end():], re.I)) >= 2:
        t = t[:heads[0].start()] + t[heads[0].end():]  # 'Experience in years (5 marks): 3 to 5 years - 3 marks; ...': the row's own maximum
    t = _CAP.sub(" ", t).replace("|", ";")
    t = re.sub(r"\s*[;,\n]\s*or\b", " or", t, flags=re.I)  # 'one of 2 Cr; OR two of 1.5 Cr = 20 marks': one slab
    t = _SUB_NUMBER.sub(r"\1", t)
    t = _SUBJECT.sub(r"\1", t)  # 'Bidder shall get 10 marks for ...': the condition stands after the marks
    negative = [x.start() for x in _MINUS.finditer(t)]
    out, last = [], 0
    for m in _PAIR.finditer(t):
        raw = m.group("a") or m.group("b")
        seg = t[last:m.start()]
        cut = [x.end() for x in _LABEL_START.finditer(seg) if _clean_label(seg[x.end():])]
        label = _clean_label(seg[cut[-1]:] if cut else seg)
        last = m.end()
        v = number(raw)
        if not label or v is None:
            continue
        if any(m.start() <= x < m.end() for x in negative) or re.search(r"\b(?:minus|negative|less)$", label, re.I):
            label, v = re.sub(r"[\s:=(-]*\b(?:minus|negative|less)$", "", label, flags=re.I), -v
        out.append((label, v))
    label_first = bool(out) and any(m.group("a") for m in _PAIR.finditer(t)) or len(out) >= 2
    if label_first and any(quantities(lab) for lab, _ in out):
        return out
    first = []  # marks first
    rx = re.compile(rf"(?:^|[\n;.:,]|\s-(?=\s)|\band\b)\s*(?:\(?[a-z]\)\s*)?({_N}|nil|zero)\s*(?:{_MK})?\s*\(?\s*(?::|-|\b{_WHEN}\b)\s*(.+?)(?=\n|;|"
                    rf"(?<!Rs)(?<!No)(?<!Cr)(?<!Nos)\.\s|\.?$|(?:,|\band\b)\s*(?:{_N}|nil|zero)\s*{_MK}\s*{_WHEN}\b)", re.I)
    for m in rx.finditer(t):
        v = number(m.group(1))
        if v and not re.match(rf"(?:^|[\n;.:,]|\s-(?=\s)|\band\b)\s*(?:\(?[a-z]\)\s*)?{_N}\s*{_MK}", m.group(0), re.I):
            continue  # a number without the word marks is no mark
        if v is not None and _clean_label(m.group(2)):
            first.append((_clean_label(m.group(2)), v))
    if label_first and not (first and all(quantities(lab) for lab, _ in first) and re.search(rf"{_MK}\s*\(?\s*{_WHEN}\b", t, re.I)):
        return out
    if first or out:
        return first or out
    bare = [re.fullmatch(rf"\s*(.+?)[\s:,-]+({_N}|nil|zero)\s*{_MK}\W*", c, re.I | re.S) for c in re.split(r"[;\n]|(?<=marks),|(?<=points),", t)]
    bare = [(_clean_label(re.split(r":\s", m.group(1))[-1]), number(m.group(2))) for m in bare if m]  # 'single instance 2 marks; 2 to 4 instances 4 marks'
    return [(lab, v) for lab, v in bare if lab and v is not None] if len(bare) >= (1 if one else 2) else []


# ---------------------------------------------------------------- the scheme

_OTHERS = r"(?:highest|maximum|best|top)\s+(?:\w+[\s-]+){0,5}?(?:turnover|number|no\.?|experience|marks|score|value|bid(?:der)?|net\s*worth|projects?|years?)\b"
_RELATIVE = re.compile(rf"\b(?:bidders?|firms?|agency|agencies|compan(?:y|ies)|one)\s+(?:with|having|who\s+has|quoting|securing|scoring)\s+(?:the\s+)?{_OTHERS}|"
                       r"\bhighest\b(?!\s+(?:slab|applicable|band|category|bracket|range))[^.;]{0,60}\b(?:given|awarded|get|marks|score)|proportion\w*\s+to\s+the\s+highest|"
                       rf"\b(?:relative|proportion\w*|pro[\s-]?rata)\b[^.;]{{0,60}}\b(?:{_OTHERS}|other\s+bidders)|/\s*(?:the\s+)?{_OTHERS}|\bT\s?max\b|"
                       r"\b(?:relative\s+(?:to|scor|mark|basis))|(?:compared?|comparison)\s+(?:to|with)\s+(?:the\s+)?other\s+bidders|percentile|\bH-?1\b.*\bH-?2\b|"
                       r"(?:highest|maximum)\s+(?:\w+\s+){0,5}(?:among|amongst|of)\s+(?:all\s+)?(?:the\s+)?(?:bidders|participating)|"
                       r"rank(?:ed|ing)?\s+(?:among|of\s+(?:the\s+)?bidders)", re.I | re.S)
_FORMULA = re.compile(r"\b(?:marks?|scores?|points?)\s*(?:\([^)]*\)\s*)?=\s*[^;\n]*(?:[A-Za-z)\d]\s*[/×*÷]\s*[A-Za-z(\d]|\d\s*[xX]\s*\(?[A-Za-z]|\)\s*[xX]\s*\d)", re.I)
_DEDUCTED = re.compile(rf"\b(?:minus|less)\s+{_N}\s*{_MK}\s*(?:for\s+(?:each|every)|per)\b|"
                       rf"{_N}\s*{_MK}\s*(?:(?:will|shall|would)\s+be\s+)?(?:deducted|reduced|subtracted)|"
                       rf"\b(?:deduct(?:ion|ed)?|reduction|penalty)\b[^.;\n]{{0,30}}\b{_N}\s*{_MK}\s*(?:for\s+(?:each|every)|per)\b", re.I)
_SHARE_OF_MARKS = re.compile(rf"(\d+(?:\.\d+)?)\s*(?:%|per\s*cent|percent)\s*(?:of\s+)?(?:the\s+)?(?:total\s+|maximum\s+|allotted\s+)?{_MK}(?![A-Za-z])", re.I)
_DISCRETION = re.compile(r"\bdiscretion\b|(?:evaluated|assessed|scored|judged)\s+(?:by|based|on|as\s+per)|\bmarks?\s+(?:will|"
                         r"shall)?\s*(?:be\s+)?(?:given|awarded)?\s*(?:based|on\s+the\s+basis)\s+(?:of|on)\b|"
                         r"\bbased\s+on\s+(?:the\s+)?(?:quality|clarity|extent|merit|performance|relevance|strength|"
                         r"compliance|usability|actual)|\bas\s+per\b[^.;]{0,60}\b(?:certificates?|availability)|"
                         r"scored\s+as\s+per|\b(?:awarded|given|assessed|evaluated|scored|decided)\s+by\s+(?:the\s+|an?\s+)?"
                         r"(?:\w+\s+){0,2}(?:committee|panel|experts?|authority)", re.I)
_GRADES = re.compile(r"\b(?:excellent|very\s+good|good|average|satisfactory|poor)\b", re.I)
_PRORATA = re.compile(r"\bpro[\s-]?rata\b|\bproportion(?:ate|ately|al|ally)\b", re.I)
_PARTIAL = re.compile(r"\bpartial(?:ly)?\b(?:\s+marks?)?", re.I)
_FULL = re.compile(rf"\bfull\s+{_MK}\s*(?:will\s+be\s+(?:given|awarded)\s+)?(?:if|for|when|where|to|on)\b\s*(.+?)(?=;|\n|\.\s|"
                   rf"\.?$|,?\s*\b(?:otherwise|else|no\s+marks)\b)", re.I)
_FULL_AFTER = re.compile(rf"(?:^|[\n;.]\s*)([^\n;]+?)\s+(?:shall|will)\s+(?:get|be\s+(?:given|awarded))\s+(?:the\s+)?full\s+{_MK}",
                         re.I)
_YES = re.compile(r"^(?:.*\W)?(?:yes|complian(?:t|ce)|complied|available|if\s+complied|submitted)$", re.I)
_NO = re.compile(r"^(?:no|non[\s-]?complian\w+|not\s+\w+|nil|none|otherwise|else)\b", re.I)
_PER = re.compile(
    rf"(?P<m>{_N})\s*{_MK}\s*(?:/|per|each\s+for|for\s+(?:each|every)|for\s+(?:an|a)\s+(?=\w+\s+project)|each\b(?!\s+for))\s*"
    rf"(?:completed\s+|valid\s+|additional\s+|such\s+|qualifying\s+)*(?P<k>\d+\s+)?(?P<u>[A-Za-z][A-Za-z/ -]*)?", re.I)
_PER_AFTER = re.compile(rf"\b(?:each|every|per)\s+(?P<u>[A-Za-z][A-Za-z /-]{{2,50}}?)\s*(?:carr(?:y|ies)|(?:will|shall)\s+"
                        rf"(?:carry|get|earn|be\s+(?:given|awarded))|gets?|earns?|=|:|-)\s*(?P<m>{_N})\s*{_MK}", re.I)
_CAP_UNITS = re.compile(rf"\bmax(?:imum)?\.?\s*(?:of\s+)?(?P<n>{_N})\s+(?:projects?|states?|certificates?|assignments?|orders?|"
                        r"works?|clients?|banks?|units?)", re.I)


def _options(label: str) -> list[dict[str, float]]:
    """'1 project of 10 Cr or 2 of 5 Cr' -> [{n: 1, value: 1e8}, {n: 2, value: 5e7}]"""
    out = []
    for seg in re.split(r"\bor\b(?!\s+(?:more|above|over|higher|less|equal|greater))", normalise(label), flags=re.I):
        qs = quantities(seg)
        if len(qs) < 2 or qs[0]["what"] not in ("projects", "clients", None) or qs[0]["op"] in ("<", "<=") or qs[0]["value"] % 1:
            continue
        worth = _ends([x for x in qs[1:] if x["what"] == "rupees" and not x["bare"]])
        if worth and worth["lo"] and not re.search(r"(?:-|\bto)\s*$", qs[0]["after"]):
            out.append({"n": int(qs[0]["value"]) + (qs[0]["op"] == ">"), "value": worth["lo"] + (0.0 if worth["lo_inc"] else 1.0)})
    return out


def _unit_hint(*texts: str) -> str | None:
    for t in texts:
        m = re.search(rf"(?<![A-Za-z])({_CRORE}|{_LAKH})", normalise(t), re.I)
        if m:
            return m.group(1).lower()
    return None


def base_of(text: str, bases: dict[str, float] | None = None) -> tuple[str, float | None, str] | None:
    """(name, rupees or None, the words) of the amount a printed percentage is a share of ('80% of the estimated cost'); None when the
    text prints no such share. The amount comes from the row's own words or from `bases` (name -> rupees)."""
    t = normalise(text)
    m = _SHARE.search(t)
    if not m:
        return None
    name = " ".join(m.group(2).split())
    known = [*(bases or {}).items(), *_printed_bases(t).items()]
    return name, next((float(v) for k, v in known if v and _same_base(k, name)), None), m.group(0).strip()


def share_of_base(text: str, bases: dict[str, float] | None = None) -> tuple[str, str | None]:
    """(the text with each share of a known amount written out as that amount, what is missing). A percentage is never an amount of its own."""
    t = normalise(text)
    found = base_of(t, bases)
    if not found:
        return t, None
    name, base, words = found
    if base is None:
        return t, f"the marks depend on a share of the {name} ('{words}'), and the row does not print the {name}"

    def amount(m: re.Match) -> str:
        return f"Rs. {round(float(m.group(1)) / 100 * base, 2):.2f} "
    t = _SHARE.sub(amount, t)
    return re.sub(rf"(?<![\d.])(\d+(?:\.\d+)?)\s*%(?!\s*(?:of\b|{_MK}))", amount, t), None


def _bases(item: dict[str, Any]) -> dict[str, float]:
    return {**_printed_bases(f"{item.get('title') or ''}. {item.get('clause_text') or ''}"), **(item.get("bases") or {})}


def _same_base(a: str, b: str) -> bool:
    """'Estimated cost of the work' and 'the estimated project cost' name one amount; the 'order value' is another."""
    def key(x: str) -> set[str]:
        got = set(re.findall(r"[a-z]+", x.lower())) - {"of", "the", "this", "put", "to", "work", "project", "tender", "total", "approximate"}
        return {"estimated", "cost"} if got & {"ecv", "estimate"} else {("cost" if w in ("value", "amount", "price") else w) for w in got}
    ka, kb = key(a), key(b)
    return bool(ka and kb) and (ka == kb or bool(ka & kb - {"cost"}))


_ADD = r"(?:additional|extra|further|subsequent|next|more|successive)"
_GIVEN = r"(?:(?:will|shall|would)\s+(?:be\s+)?)?(?:allocated|allotted|given|awarded|credited|accrue)?"
_RATE = re.compile(rf"(?P<m>{_N})\s*(?P<a>{_ADD}\s+)?{_MK}\s*(?:\(\s*[\d.]+\s*\)\s*)?{_GIVEN}\s*(?:/|@|\bper\b|\beach\s+for\b|\b(?:for|against)\s+(?:each|every|per)\b|"
                   rf"\bfor\s+(?:an|a)\s+(?=\w+\s+project))\s*(?P<rest>[^;\n]*)", re.I)
_RATE_AFTER = re.compile(rf"\b(?:each|every|per)\s+(?=[A-Za-z\d])(?P<rest>(?:(?!(?<!\bRs)\.\s|{_MK}\b)[^;:\n)]){{2,90}}?)\s*(?:(?:[,:=-]|\bcarr(?:y|ies)|\b(?:will|shall|"
                         rf"would)\s+(?:carry|get|earn|fetch|add|be\s+(?:given|awarded|allotted|credited\s+with))|\bgets?|\bearns?|\badds?|\bfetch(?:es)?)\s*)?"
                         rf"(?:(?P<m>(?<![\d.]){_N})\s*(?P<a>{_ADD}\s+)?{_MK}|\bmarks?\s*[:=-]\s*(?P<m2>\d+(?:\.\d+)?))", re.I)
_RATE_EACH = re.compile(rf"(?P<m>{_N})\s*{_MK}\s*each\b(?!\s+(?:for|of)\b)", re.I)
_OVER = re.compile(rf"(?<!not )(?:\bover\s+and\s+above|\bin\s+excess\s+of|\bin\s+addition\s+to|\bbeyond|\babove|\bafter|\bexceeding|\bmore\s+than|\bover|>)\s+"
                   r"(?P<fill>(?!and\b)(?:[A-Za-z/'()-]+\s+){0,8}?(?:(?:Rs\.?|INR)\s*)?)(?P<n>(?=\d|\b(?:" + _NW + r")\b))", re.I)
_OVER_MINIMUM = re.compile(r"\b(?:over\s+and\s+above|beyond|in\s+excess\s+of|above|in\s+addition\s+to|more\s+than)\s+(?:the\s+|that\s+|what\s+is\s+)*(?:\w+\s+){0,3}?"
                           r"(?:minimum|eligib\w+|required|requirement|mandatory|qualif\w+|prescribed)", re.I)
_PART = re.compile(r"\bor\s+(?:any\s+|a\s+)?(?:part|fraction)\b(?:\s+(?:thereof|of))?", re.I)
_CLAUSE = re.compile(r"[;\n]|(?<!\bRs)(?<!\bCr)(?<!\bNo)(?<!\bNos)\.(?!\d)(?=\s|$)", re.I)


def printed_cap(text: str) -> float | None:
    """The most marks the row's own words allow ('maximum 10 marks', 'subject to a maximum of ten marks', 'Maximum Marks: 15')."""
    t = normalise(text)
    got = [number(m.group("a") or m.group("b")) for m in re.finditer(
        rf"\b(?:max(?:imum)?|subject\s+to|not\s+(?:to\s+)?exceed(?:ing)?|ceiling|limited\s+to|capped\s+at|restricted\s+to|up\s*to)\b\.?"
        rf"(?:(?:\s*(?:marks?|points?|score)\b)\s*(?:as|of|is|:|=|-)*\s*(?P<a>{_N})(?!\s*(?:projects?|years?|%))|[^;\n\d.]{{0,30}}?(?P<b>(?<![\d.]){_N})\s*{_MK})", t, re.I)]
    return min((x for x in got if x), default=None)


def read_rate(body: str, title: str, hint: str | None) -> dict[str, Any] | None:
    """'N marks for each k units', with its start ('over and above 5 years', 'additional'), 'part thereof' and where it stands."""
    m = _RATE_AFTER.search(body)
    direct = _RATE.search(body)
    if direct and (not m or direct.start() < m.start()):
        m = direct
    m = m or _RATE_EACH.search(body)
    if not m:
        return None
    g = m.groupdict()
    per = number(g.get("m") or g.get("m2"))
    rest = g.get("rest") or ""
    if g.get("rest") and m.re is _RATE_AFTER and re.search(r"\b(?:max(?:imum)?|limited|subject|exceed\w*|ceiling|restricted|capped|up\s*to)\b", rest, re.I):
        return None  # 'for every year ..., limited to 5 marks' prints the limit, not the rate
    if not per or re.match(r"\s*(?:of\s+)?(?:the\s+)?(?:following|above|below|these|parameters?|criteri\w+)\b", rest, re.I):
        return None
    if re.match(r"\s*(?:financial\s+)?years?\s+(?:in|during|of|for|over|out\s+of)\s+(?:the\s+)?(?:last|past|previous|preceding|above|three|\d)", rest, re.I):
        return None  # 'more than 10 crore each year in the last three years': a condition on every year, no rate
    stops = [x.end() for x in _CLAUSE.finditer(body[:m.start()])]
    begin = stops[-1] if stops else 0
    tail = _CLAUSE.search(body, m.end()) if m.re is not _RATE else _CLAUSE.search(body, m.start("rest"))
    end = tail.start() if tail else len(body)
    clause = body[begin:end]
    before = body[begin:m.start()]
    after = body[m.start("rest"):end] if rest else body[m.end():end]
    lead = re.match(rf"\s*(?:(?:completed|valid|such|qualifying|eligible|full|{_ADD})\s+)*(?:(?:annual\s+)?(?:turnover|value|revenue|net\s*worth|experience)\s+(?:of\s+)?)?"
                    rf"(?:Rs\.?\s*|INR\s*)?(?=\d|(?:{_NW})\b)", rest, re.I)
    step, unit, bare = 1.0, None, False
    if lead:
        q = quantities(rest[lead.end() - len(re.search(r"(?:(?:Rs\.?|INR)\s*)?$", rest[:lead.end()], re.I).group(0)):], hint)
        if q:
            step, unit, bare = q[0]["value"], q[0]["what"], q[0]["bare"]
    if not unit and rest and not re.match(r"\s*(?:max|subject|up\s*to)", rest, re.I):
        unit = _first_noun(rest) or measure_of(re.split(r"[,(]", rest)[0])
        if unit == "rupees" and not lead:  # 'for each project under a work order valued at 20 lakh': projects are counted
            unit = None
    whole_unit = re.match(rf"\s*(?:{_ADD}\s+)?({_CRORE}|{_LAKH})", rest, re.I)
    if whole_unit:  # '1 mark for each crore of turnover'
        step, bare = _BIG[whole_unit.group(1)[:2].lower()], False
        unit = "scale" if re.search(r"\bpopulation|\bpeople|\busers?\b", rest, re.I) else "rupees"
    if re.match(r"\s*(?:completed\s+)?months?\b", rest, re.I):
        step, unit = step / 12, "years"
    own = unit
    named = [x for x in (_first_noun(re.split(r"[;:.]", before)[-1]), measure_of(before), measure_of(title)) if x and x != "percent"]
    unit = unit or next((x for x in named if x != "rupees"), None) or next(iter(named), None)
    add = bool(g.get("a")) or bool(re.search(r"\bthereafter\b", clause, re.I)) or bool(re.match(rf"\s*(?:completed\s+)?{_ADD}\b", rest, re.I))
    start, unprinted = None, False
    for where in (before, after):
        for o in _OVER.finditer(where):
            q = quantities(where[o.start("n") - len(re.search(r"(?:(?:Rs\.?|INR)\s*)?$", where[:o.start("n")], re.I).group(0)):], hint)
            if q and (q[0]["what"] == unit or q[0]["what"] is None and unit != "rupees" or unit is None) and \
                    not re.search(rf"^\s*{_MK}\b", q[0]["after"], re.I):
                start = q[0]["value"]
                break
        if start is not None:
            break
    if start is None and _OVER_MINIMUM.search(clause):
        unprinted = True
    return {"per": per, "step": step, "unit": unit, "own": own, "bare": bare and unit == "rupees", "add": add, "start": start, "from_minimum": unprinted,
            "part": bool(_PART.search(clause)), "rest_text": f"{before.rstrip(' ,')}\n{body[:begin]}\n{body[end:]}",
            "rates": sorted({v for rx in (_RATE, _RATE_EACH) for x in rx.finditer(body)
                             if (v := number(x.group("m"))) and not re.search(r"\b(?:max\w*|to|exceed\w*)\b[^;\n\d]{0,20}$", body[:x.start()], re.I)} | {per}),
            "up_to": bool(re.search(r"\b(?:up\s*to|max(?:imum)?\.?(?:\s+of)?)\s*$", before, re.I))}


def rate_scheme(out: dict[str, Any], rate: dict[str, Any], body: str, title: str, slabs: list[dict], hint: str | None, maxm: float) -> dict[str, Any]:
    """The scheme of a rate: from the first unit, from a start, or on top of printed slabs."""
    per, step, unit = rate["per"], rate["step"], rate["unit"]
    if rate["up_to"]:
        return _person(out, f"up to {per:g} marks for each one: who gets how many is not printed")
    if len(rate["rates"]) > 1:
        return _person(out, f"the row prints several marks for each one ({', '.join(f'{x:g}' for x in rate['rates'])}); which count earns which is not one rule")
    if rate["bare"]:
        return _person(out, f"{per:g} mark(s) for every {_say(step, True)} of an amount, and the row does not say in which unit (lakh, crore)")
    slab_rows = [(lab, v) for lab, v in pairs(rate["rest_text"], one=True) if v >= 0]
    base = _bands(slab_rows, hint, unit == "rupees") if slab_rows else None
    base = [b for b in base or [] if b["marks"] > 0]
    if (rate["add"] or rate["from_minimum"]) and rate["start"] is None and not base:
        q = re.search(r"\b(?:minimum|at\s*least|not\s+less\s+than)\s+((?:[A-Za-z']+\s+){0,5}?(?:Rs\.?\s*)?)(?=\d|\b(?:" + _NW + r")\b)", f"{rate['rest_text']}. {title}", re.I)
        got = quantities(f"{rate['rest_text']}. {title}"[q.start():], hint) if q else []
        if got and got[0]["what"] in (unit, None):
            rate = {**rate, "start": got[0]["value"]}
        else:
            return _person(out, f"{per:g} mark(s) for each one above a minimum, and the row does not print that minimum")
    cap = printed_cap(body)
    top = min(maxm, cap) if cap else maxm
    if cap and cap > maxm + 1e-9:
        out["flags"].append(f"the text allows {cap:g} marks, the row carries {maxm:g}; the lower one is used")
    elif cap and cap < maxm - 1e-9:
        out["unprinted"] = round(maxm - cap, 2)
        out["flags"].append(f"marks per unit stop at {cap:g} of the row's {maxm:g}; how the other {maxm - cap:g} are earned is not a matter of this count")
    units = _CAP_UNITS.search(body)
    cap_n = number(units.group("n")) if units else None
    if cap_n is not None and cap_n * per > top - 1e-9:
        cap_n = None
    if cap_n is None and top < maxm - 1e-9:
        cap_n = top / per
    if base and (rate["add"] or rate["start"] is not None):
        last = max(base, key=lambda b: b["lo"] if b["lo"] is not None else 0.0)
        lo = last["lo"] + (1 if not last["lo_inc"] and unit not in ("years", "rupees", "percent", None) else 0) if last["lo"] is not None else None
        ranged = last["hi"] is not None and last["hi"] != lo
        start = last["hi"] if ranged else rate["start"] if rate["start"] is not None and (lo is None or rate["start"] >= lo) else lo
        if len(base) == 1 and not ranged and start == lo and not rate["part"]:
            out.update(kind="base_increment", measure=unit, base_n=lo, base_marks=last["marks"], inc=per, step=step)
            return out
        below = [{**b, "hi": start if b is last else b["hi"], "hi_inc": True if b is last else b["hi_inc"]} for b in base]
        return _steps(out, below, start, last["marks"], per, step, rate["part"], unit, top, maxm)
    if rate["start"] is not None:
        if rate["part"]:
            return _steps(out, [], rate["start"], 0.0, per, step, True, unit, top, maxm)
        out.update(kind="base_increment", measure=unit, base_n=rate["start"], base_marks=0.0, inc=per, step=step)
        if top < maxm - 1e-9:
            return _steps(out, [], rate["start"], 0.0, per, step, False, unit, top, maxm)
        return out
    if rate["part"]:
        return _steps(out, [], 0.0, 0.0, per, step, True, unit, top, maxm)
    out.update(kind="per_unit", measure=unit, per=per, step=step, cap=cap_n)
    wrong = [b for b in base if b["lo"] is not None and b.get("what") in (unit, None) and abs(marks_for(out, b["lo"]) - b["marks"]) > 1e-9]
    if wrong:
        return _person(out, f"the row prints {per:g} marks for each one and also '{wrong[0]['label']}' = {wrong[0]['marks']:g}, which do not agree")
    for x in slabs:  # slabs that list counts must agree with the arithmetic
        lab = _ends([q for q in quantities(str(x.get("label") or "")) if q["what"] in (unit, None)])
        if isinstance(x.get("marks"), (int, float)) and lab and lab.get("exact") and abs(marks_for(out, lab["lo"]) - float(x["marks"])) > 1e-9:
            other = {"kind": "bands", "readable": True, "max_marks": maxm, "rising": False, "flags": [], "bands": [
                {"label": str(y.get("label")), "marks": float(y["marks"]), **e} for y in slabs if isinstance(y.get("marks"), (int, float))
                and (e := _ends(quantities(str(y.get("label") or ""))))]}
            finish_bands(other, other["bands"], unit, maxm)
            out["also"] = {k: other[k] for k in ("kind", "bands", "max_marks", "readable", "rising")}
            out["flags"].append(f"the marks column gives {float(x['marks']):g} for '{x.get('label')}', the text {per:g} for each: both are shown as a range")
            break
    return out


def _steps(out: dict[str, Any], below: list[dict], start: float, marks: float, per: float, step: float, part: bool, unit: str | None,
           top: float, maxm: float) -> dict[str, Any]:
    """Slabs and a rate written out as one list of steps. 'Or part thereof': a step begins as soon as the one before is passed."""
    bands, n = list(below), 0
    if below:
        bands[-1] = {**bands[-1], "hi_inc": part}
    while marks < top - 1e-9 and n < 2000:
        n += 1
        marks = min(top, marks + per)
        lo = start + (n - 1 if part else n) * step
        bands.append({"label": f"{'above' if part else 'from'} {_say(lo, unit == 'rupees')}", "marks": round(marks, 4), "lo": lo, "lo_inc": not part, "hi": lo + step, "hi_inc": part})
    bands[-1]["hi"] = None
    finish_bands(out, bands, unit, maxm)
    out["inc"] = per
    return out


# ---------------------------------------------------------------- slabs


_ORDINAL = re.compile(r"^(?:for\s+)?(?:the\s+)?(first|second|third|fourth|fifth|sixth|1st|2nd|3rd|4th|5th|6th)\b(?!\s+(?:\d|" + _NW + r"))", re.I)
_CONDITIONAL = re.compile(r"\b(?:including|out\s+of\s+(?:which|them|these|those)|of\s+which|among\s+(?:them|which)|with\s+at\s*least)\b.*$", re.I | re.S)


def _bands(rows: list[tuple[str, float]], hint: str | None, money: bool = False) -> list[dict[str, Any]] | None:
    """The slabs of labels. What changes from slab to slab is what is counted: in '1 project of 5 Cr, 2 projects of 5 Cr' the projects.
    A further condition that only some slabs carry is noted in 'if' (its slab is not certain from the count alone)."""
    seen = []
    for label, marks in rows:
        cut = _CONDITIONAL.search(label)
        own = label[:cut.start()] if cut and quantities(label[:cut.start()]) else label
        if ":" in own and quantities(own.rsplit(":", 1)[1]):  # the row's opening words before the first slab
            own = own.rsplit(":", 1)[1]
        qs = quantities(own, hint if money else None)
        if not qs:
            if marks == 0 and _NO.match(label):
                continue
            return None
        seen.append((label, marks, qs, cut.group(0) if cut and own != label else None))
    if not seen:
        return None
    kinds = list(dict.fromkeys(x["what"] for _, _, qs, _ in seen for x in qs if x["what"]))

    def ends_of(qs: list[dict], kind: str) -> dict | None:
        if kind == "count":  # the first number that counts things, whatever they are called
            first = next((x["what"] for x in qs if x["what"] in (None, *_COUNTED_KINDS)), "-")
            return _ends([x for x in qs if x["what"] == first])
        return _ends([x for x in qs if x["what"] == kind]) or (_ends([x for x in qs if x["what"] is None]) if all(x["what"] is None for x in qs) else None)
    best = None
    for kind in [*kinds, "count"]:
        got = [ends_of(qs, kind) for _, _, qs, _ in seen]
        if all(got):
            differ = len({(b["lo"], b["lo_inc"], b["hi"], b["hi_inc"]) for b in got})
            if best is None or differ > best[0]:
                best = (differ, kind, got)
    if best is None:
        return None
    _, kind, got = best
    out = []
    for (label, marks, qs, also), b in zip(seen, got):
        what = next((x["what"] for x in qs if x["what"] in _COUNTED_KINDS), None) if kind == "count" else kind if kind in {x["what"] for x in qs} else None
        out.append({"label": label, "marks": marks, **b, "what": what} | ({"if": also} if also else {}) |
                   ({"bare": True} if kind == "rupees" and any(x["bare"] for x in qs if x["what"] == "rupees") else {}))
    return sorted(out, key=lambda b: (b["lo"] if b["lo"] is not None else -1.0, b["marks"]))


def _compound(out: dict[str, Any], opts: list[tuple[str, float, list[dict[str, float]]]]) -> dict[str, Any]:
    """Count-and-value options. One option printed in two slabs earns the smaller marks; the higher slab begins just above it."""
    bands = sorted(({"label": lab, "marks": v, "options": o} for lab, v, o in opts if o), key=lambda b: b["marks"])
    for i, b in enumerate(bands):
        for o in b["options"]:
            if any(o == x for a in bands[:i] if a["marks"] < b["marks"] for x in a["options"]):
                o["value"] += 1.0
                out["flags"].append(f"'{b['label']}' begins where a slab with fewer marks also stands; exactly there the fewer marks are used")
    out.update(kind="compound", measure="projects", bands=bands)
    return out


def _two_things(rows: list[tuple[str, float]]) -> list[dict[str, Any]] | None:
    """'1 project of 2 Cr: 5; 2 projects of 5 Cr: 10', '2 clients above 300 Cr: 15; 2 clients above 500 Cr: 20': the value changes and more
    than one is asked: count-and-value options. (One project of each value is a scale of values.)"""
    out = []
    for label, marks in rows:
        qs = quantities(label)
        n = next((x for x in qs if x["what"] in ("projects", "clients")), None)
        v = next((x for x in qs if x["what"] == "rupees"), None)
        if marks and (not n or not v or n["op"] in ("<", "<=") or v["op"] in ("<", "<=") or len(qs) > 2):
            return None
        if marks:
            out.append({"label": label, "marks": marks, "options": [{"n": int(n["value"]) + (n["op"] == ">"), "value": v["value"] + (v["op"] == ">")}]})
    counts, values = {b["options"][0]["n"] for b in out}, {b["options"][0]["value"] for b in out}
    return out if len(values) > 1 and counts != {1} else None


def _adds_up(rows: list[tuple[str, float]], bands: list[dict[str, Any]], maxm: float) -> bool:
    """'Project manager (>= 10 yrs): 4; Mobile lead (>= 5 yrs): 3 ...', together the row's maximum: different things that each earn their own
    marks. In a scale the highest slab alone gives the maximum, and the slabs differ by their number only."""
    if len(rows) < 2 or abs(sum(v for _, v in rows) - maxm) > 1e-9:
        return False
    nouns = "|".join(rx for _, rx in [("scale", _SCALE)] + MEASURES)
    things = [frozenset(w for w in re.findall(r"[a-z]{3,}", re.sub(rf"(?<![A-Za-z])(?:{nouns}|and|more|above|than|less|below|between|upto|crores?|lakhs?|lacs?|INR|nos)(?![A-Za-z])", " ", lab, flags=re.I).lower())) for lab, _ in rows]
    if all(things) and len(set(things)) == len(things):
        return True
    return len({v for _, v in rows}) == 1 and not any(b["what"] for b in bands)


def _say(v: float, money: bool) -> str:
    return f"Rs. {v / 1e7:g} crore" if money and v >= 1e5 else f"{v:g}"


def _direction(bands: list[dict]) -> int:
    """1: more earns more; -1: more earns less (deviation, response time); 0: neither."""
    marks = [b["marks"] for b in bands]
    if all(a <= b for a, b in zip(marks, marks[1:])):
        return 1
    return -1 if all(a >= b for a, b in zip(marks, marks[1:])) else 0


def order_steps(bands: list[dict[str, Any]], out: dict[str, Any], whole: bool) -> list[dict[str, Any]]:
    """The printed slabs as one row of steps, once, so that whoever applies them needs no rule of its own:
      * a slab with one end only ('>= 20', 'up to 10') ends where its neighbour begins;
      * a value between two slabs has left the one and not reached the other: it earns the smaller marks of the two;
      * more never earns less (less, on a falling scale): the outermost slab is open;
      * where two slabs really hold the same value both stay, and the marks are a range."""
    tops = [b for b in bands if b["lo"] is None and b["hi"] is not None]
    if len(tops) > 1:  # 'up to 10: 1, up to 25: 3, up to 50: 5'
        tops.sort(key=lambda b: b["hi"])
        for a, b in zip(tops, tops[1:]):
            if a["hi"] < b["hi"]:
                b.update(lo=a["hi"], lo_inc=not a["hi_inc"])
    bands = sorted(bands, key=lambda b: (b["lo"] if b["lo"] is not None else float("-inf"), not b["lo_inc"],
                                         b["hi"] if b["hi"] is not None else float("inf")))
    way = _direction(bands)
    for i, a in enumerate(bands):
        later = next((b for b in bands[i + 1:] if b["lo"] is not None and (a["lo"] is None or b["lo"] > a["lo"] or b["lo"] == a["lo"] and a["lo_inc"] and not b["lo_inc"])), None)
        if later is None:
            continue
        if a["hi"] is None:
            a.update(hi=later["lo"], hi_inc=not later["lo_inc"])
    if way >= 0:  # nothing shown earns nothing, unless the row says 'nil' or '0 to 50'
        for b in bands:
            if b["lo"] is None and b["marks"] > 0:
                b.update(lo=0.0, lo_inc=False)
    if way:
        for a, b in zip(bands, bands[1:]):
            if a["hi"] is None or b["lo"] is None or not (a["hi"] < b["lo"] or a["hi"] == b["lo"] and not (a["hi_inc"] or b["lo_inc"])):
                continue
            if not whole or b["lo"] - a["hi"] > 1 or a["hi"] == b["lo"]:
                out["flags"].append(f"no slab holds a value between '{a['label']}' and '{b['label']}'; it earns the smaller marks of the two")
            if way > 0:
                a.update(hi=b["lo"], hi_inc=not b["lo_inc"])
            else:
                b.update(lo=a["hi"], lo_inc=not a["hi_inc"])
        end = max(bands, key=lambda b: (b["hi"] if b["hi"] is not None else float("inf"), b["marks"]))
        if way > 0 and end["hi"] is not None and end["marks"] > 0:
            out["flags"].append(f"the tender prints nothing above '{end['label']}'; more than that is read as the same marks")
            end["hi"] = None
        if way < 0 and bands[0]["lo"] is not None and len(bands) > 1:
            bands[0]["lo"] = None
    for a, b in zip(bands, bands[1:]):
        if a["marks"] != b["marks"] and a["hi"] is not None and b["lo"] is not None and (b["lo"] < a["hi"] or b["lo"] == a["hi"] and a["hi_inc"] and b["lo_inc"]):
            shared = _say(a["hi"], not whole) if b["lo"] == a["hi"] else "the same values"
            out["flags"].append(f"'{a['label']}' and '{b['label']}' both hold {shared}; the lower marks are certain there, the higher ones possible")
    return bands


def _printed(marks: float, text: str) -> bool:
    num = re.escape(f"{marks:g}")
    words = "|".join(w for w, v in _WORDS.items() if v == marks)
    return bool(re.search(rf"(?<![\d.])0?{num}(?![\d.])" + (rf"|\b(?:{words})\b" if words else ""), text, re.I))


def _person(out: dict[str, Any], why: str) -> dict[str, Any]:
    out.update(kind="person", readable=False, person_reason=why)
    return out


def read(item: dict[str, Any]) -> dict[str, Any]:
    """The marking scheme of a row, from its printed text (title, description / quote) and its extracted slabs.
    `item['bases']` (optional): amounts known from elsewhere in the tender, by name ('estimated cost' -> rupees)."""
    first = _whole_scale(_read(item, str(item.get("description") or item.get("source_quote") or "")), item)
    quote = str(item.get("source_quote") or "")
    second = None
    if item.get("description") and quote and normalise(quote) != normalise(str(item["description"])):
        second = _whole_scale(_read(item, quote), item)
        if first.get("vague") and second["readable"] and not second.get("vague"):
            second["flags"].append("the scale is printed in the tender's own words only, not in the row's summary")
            first, second = second, None
    return _settle(first, second, item) if first["kind"] == "bands" and first["source"] == "text" and not first.get("also") else first


def _settle(s: dict[str, Any], quoted: dict[str, Any] | None, item: dict[str, Any]) -> dict[str, Any]:
    """The same slabs printed in several places (the row's summary, the tender's own words, the marks column) with other marks: the
    figure most places support, the other one noted; evenly split, both as a range. A place counts when it prints the same limits."""
    def by_start(bands: list[dict[str, Any]]) -> dict[tuple, float] | None:
        got = {(b["lo"], b["lo_inc"]): float(b["marks"]) for b in bands}
        return got if len(got) == len(bands) else None
    column = [(str(x.get("label") or ""), float(x["marks"])) for x in item.get("slabs") or [] if isinstance(x, dict) and isinstance(x.get("marks"), (int, float))]
    hint = _unit_hint(str(item.get("description") or quoted and item.get("source_quote") or ""), str(item.get("title") or ""))
    rows = _bands(column, hint, s["measure"] == "rupees") if column else None
    mine = by_start(s["bands"])
    places = [mine] + [by_start(q["bands"]) for q in (quoted,) if q and q["kind"] == "bands" and not q.get("also")] + \
        ([by_start(finish_bands({"flags": []}, rows, s["measure"], s["max_marks"])["bands"])] if rows else [])
    places = [x for x in places if x and mine and set(x) == set(mine)]
    if len(places) < 2 or all(x == mine for x in places):
        return s
    low, high, said = dict(mine), dict(mine), []
    for k in mine:
        votes = [x[k] for x in places]
        if len(set(votes)) == 1:
            continue
        most = max(votes.count(v) for v in votes)
        best = sorted({v for v in votes if votes.count(v) == most})
        low[k], high[k] = best[0], best[-1]
        label = next(str(b["label"]) for b in s["bands"] if (b["lo"], b["lo_inc"]) == k)
        said.append(f"'{label}': {' or '.join(f'{v:g}' for v in dict.fromkeys(votes))}" + (f", most places print {best[0]:g}" if len(best) == 1 else ", evenly split, shown as a range"))

    def with_marks(marks: dict[tuple, float]) -> list[dict[str, Any]]:
        return [{**b, "marks": min(marks[(b["lo"], b["lo_inc"])], float(s["max_marks"]))} for b in s["bands"]]
    s["flags"].append("the row prints different marks in different places (" + "; ".join(said) + "); ask the authority")
    if high != low:
        s["also"] = {"kind": "bands", "bands": with_marks(high), "max_marks": s["max_marks"], "readable": True, "rising": False}
    s["bands"] = with_marks(low)
    return s


def unused_marks(s: dict[str, Any], text: str) -> set[float]:
    """The 'N marks' a text prints that a reading does not use, the row's maximum and a printed limit apart."""
    t = normalise(text)
    printed = {v for m in re.finditer(rf"(?<![\d.])({_N})\s*{_MK}(?![a-z])", t, re.I) if (v := number(m.group(1))) is not None}
    used = {abs(float(b["marks"])) for x in (s, s.get("also") or {}) for b in x.get("bands") or []} | {float(s[k]) for k in ("per", "base_marks", "inc", "full") if s.get(k)}
    limits = {float(s["max_marks"]), 0.0}
    if s.get("per") or s.get("inc"):  # a rate has a limit of its own ('subject to a maximum of 10 marks')
        limits |= {printed_cap(t) or 0.0} | {v for m in _CAP.finditer(t) for x in re.findall(_N, m.group(0), re.I) if (v := number(x)) is not None}
    return {v for v in printed if not any(abs(v - u) < 1e-9 for u in used | limits)}


def _whole_scale(s: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """'Full marks when met' for a row that also prints '3 marks' overlooks something: such a row stays open."""
    if s["kind"] != "all_or_nothing" or s["source"] != "text" or s.get("flags") is None:
        return s
    left = unused_marks(s, str(item.get("description") or item.get("source_quote") or ""))
    return _person(s, f"the row also prints {', '.join(f'{x:g}' for x in sorted(left))} marks, and how they are earned could not be read") if left else s


def _read(item: dict[str, Any], printed: str) -> dict[str, Any]:
    title = normalise(str(item.get("title") or ""))
    maxm = float(item.get("max_marks") or 0)
    body, missing_base = share_of_base(printed, _bases(item))
    whole = f"{body}\n{normalise(str(item.get('source_quote') or ''))}\n{normalise(str(item.get('clause_text') or ''))}"
    slabs = [s for s in item.get("slabs") or [] if isinstance(s, dict)]
    out: dict[str, Any] = {"kind": None, "measure": None, "bands": [], "flags": [], "readable": True, "source": "text",
                           "max_marks": maxm, "person_reason": None,
                           "wording": " ".join((body or title).split())[:400]}
    hint = _unit_hint(body, title)
    text = f"{title}. {body}"
    if not maxm:
        return _person(out, "the row carries no marks of its own")
    if _RELATIVE.search(body):
        return _person(out, "marks depend on the other bidders")
    if _FORMULA.search(body):
        return _person(out, "the marks follow a printed formula, which is not worked out here")
    if missing_base:
        return _person(out, missing_base)
    if _SHARE_OF_MARKS.search(body):  # '50% of the marks for 5 to 10 years', beside 'full marks for ...'
        body = _SHARE_OF_MARKS.sub(lambda m: f"{round(float(m.group(1)) / 100 * maxm, 2):g} marks", body)
        body = re.sub(rf"\bfull\s+{_MK}", f"{maxm:g} marks", body, flags=re.I)
    rate = read_rate(body, title, hint)
    if _DEDUCTED.search(body) and not (rate is None and [v for _, v in pairs(body) if v > 0]):
        return _person(out, "marks are taken away for each fault, and no paper of the bidder shows how many the committee will find")
    if rate:
        return rate_scheme(out, rate, body, title, slabs, hint, maxm)
    got = pairs(body)
    if len({g for lab, _ in got for g in [x.group(0).lower() for x in _GRADES.finditer(lab)]}) >= 2 or \
            len({g for s in slabs for g in [x.group(0).lower() for x in _GRADES.finditer(str(s.get("label") or ""))]}) >= 2:
        return _person(out, "grades given by the committee")
    prorata = bool(_PRORATA.search(body))
    full = _FULL.search(body) or _FULL_AFTER.search(body)
    if full:
        cond = _clean_label(full.group(1))
        others = [(lab, v) for lab, v in got if v and not re.search(rf"full\s+{_MK}", lab, re.I) and lab not in cond]
        if others:  # 'Full marks if Leader; Challenger = 3 marks; Niche = 1 mark'
            out.update(kind="named", alternatives=True, bands=[{"label": cond, "marks": maxm}] +
                       [{"label": lab, "marks": v} for lab, v in others])
            return out
        need = _need(cond, hint, text)
        if need is None and body[:full.start()].strip():
            need = _need(re.split(r"[;\n]", body[:full.start()])[-1], hint, text)
        return _single(out, cond, need, prorata, body, text)
    opts = [(lab, v, _options(lab)) for lab, v in got]
    if opts and any(len(o) >= 2 for _, _, o in opts):
        if all(o for _, v, o in opts if v):
            return _compound(out, opts)
        return _person(out, "count-and-value options could not all be read")
    two = _two_things(got)
    if two:
        out.update(kind="compound", measure="projects", bands=two)
        return out
    counted = _ordinals(got, maxm)
    if counted:
        return finish_bands(out, counted, measure_of(got[0][0]) or measure_of(title), maxm)
    scoring = [(lab, v) for lab, v in got if v > 0 or bounds(lab, hint)]
    if scoring and all(v <= maxm + 1e-9 or _printed(v, body) for _, v in scoring):
        yes = [(lab, v) for lab, v in got if v > 0]
        if yes and len(yes) == 1:
            lab = yes[0][0]
            if abs(yes[0][1] - maxm) > 1e-9:
                out["flags"].append(f"the printed scale gives {yes[0][1]:g} of the row's {maxm:g} marks")
            cond = f"{title}. {re.split(r'[:;]', body)[0]}" if _YES.match(lab) and len(lab.split()) <= 3 else lab
            need = _need(cond, hint, text, alone=True) or (None if quantities(cond) else _need(title, hint, text))  # 'Eligible firms: 8 marks'
            res = _single(out, cond, need, prorata, body, text, full=min(yes[0][1], maxm))
            res["full"] = min(yes[0][1], maxm)
            return res
        about_money = bool(hint) and bool(_MONEY_ROW.search(text)) or any(x["what"] == "rupees" for lab, _ in scoring for x in quantities(lab)[:1])
        bands = _bands(scoring, hint, about_money)
        certs = [lab for lab, _ in yes if re.search(r"\b(?:ISO|CMMI?|STQC|CERT-?In|SOC|PCI|Tier)\b", lab, re.I)]
        if certs and not all(re.match(r"\s*(?:any|all|only|at\s+least|\d+\s|" + _NW + r")\b", lab, re.I) for lab, _ in yes):
            levels = {re.search(r"\b(ISO\W*(?:IEC\W*)?\d{4,5}|CMM|STQC|CERT-?In|SOC|PCI|Tier)", lab, re.I).group(1).lower()
                      if re.search(r"\b(ISO\W*(?:IEC\W*)?\d{4,5}|CMM|STQC|CERT-?In|SOC|PCI|Tier)", lab, re.I) else lab
                      for lab, _ in yes}
            alt = len(levels) == 1 and len(yes) > 1  # levels of one certificate are alternatives, never added
            out.update(kind="named", measure="certificates", alternatives=alt,
                       bands=[{"label": lab, "marks": v} for lab, v in yes])
            return _cap_named(out, maxm)
        if bands:
            meas = next((b["what"] for b in bands if b["what"]), None) or measure_of(title) or measure_of(re.split(r"[:\n]", body)[0])
            if meas in (None, "projects", "clients") and _MONEY_ROW.search(text) and not any(b["what"] for b in bands):
                meas = "rupees"
            if meas == "rupees" and (any(b.get("bare") for b in bands) or not any(b["what"] for b in bands)) and \
                    max(x or 0 for b in bands for x in (b["lo"], b["hi"])) < 1e5:
                return _person(out, "the slabs are amounts and the row does not say in which unit (lakh, crore)")
            if _adds_up(yes, bands, maxm):
                bands = None
        if bands:
            distinct = len({(b["lo"], b["lo_inc"], b["hi"], b["hi_inc"]) for b in bands})
            if distinct < len(bands) and len({b["marks"] for b in bands}) > 1 and distinct == 1:
                bands = None  # the numbers do not tell the slabs apart: things with marks of their own
        if bands:
            return finish_bands(out, bands, meas, maxm)
        alt = sum(v for _, v in yes) > maxm + 1e-9
        if alt and any(x["what"] in CONTINUOUS for lab, _ in yes for x in quantities(lab, hint)):
            return _person(out, "the row prints slabs whose limits could not be read")
        out.update(kind="named", alternatives=alt, bands=[{"label": lab, "marks": v} for lab, v in yes])
        return _cap_named(out, maxm)
    from_slabs = _from_slabs(out, slabs, whole, title, body, hint, maxm)
    if from_slabs:
        return from_slabs
    out["vague"] = True  # nothing so far that gives a number
    if prorata:
        need = _need(re.sub(rf"\b(?:max(?:imum)?\.?\s*)?{_N}\s*{_MK}", " ", body, flags=re.I), hint, text)
        if need:
            return _single(out, body, need, True, body, text)
        return _person(out, "marks are proportional but the tender prints no target number")
    if _DISCRETION.search(body) or _GRADES.search(body):
        return _person(out, "no printed rule that gives a number; the committee decides")
    # a stated condition with no scale: full marks when it is met (said in the flags)
    printed = re.sub(rf"(?:{_N})\s*{_MK}(?:\s+if\s+complied)?|submission\s+of", " ", body, flags=re.I)
    printed = re.sub(r"(?:^|\s)[.;:-]+(?=\s|$)|\s+", " ", printed).strip(" .;:-")
    cond = f"{title}. {printed}" if len(printed.split()) < 4 else printed
    if not re.search(r"\b(?:should|must|shall|have|has|having|is|valid|at\s+least|not\s+less\s+than|minimum|carr(?:y|ies)|"
                     r"experience|certificate|certified|empanelled|live)\b", cond, re.I):
        return _person(out, "no marking scheme and no condition is printed")
    out["flags"].append("the tender prints no scale: read as full marks when the stated condition is met")
    return _single(out, cond, _need(cond, hint, text), False, body, text)


def _cap_named(out: dict[str, Any], maxm: float) -> dict[str, Any]:
    total = sum(b["marks"] for b in out["bands"])
    if not out.get("alternatives") and total > maxm + 1e-9:
        out["flags"].append(f"the named marks add to {total:g}, above the row's maximum {maxm:g}; the total is capped")
    return out


def finish_bands(out: dict[str, Any], bands: list[dict], meas: str | None, maxm: float) -> dict[str, Any]:
    whole = meas not in CONTINUOUS
    loose = [b for b in bands if b.get("if")]
    steps = order_steps([dict(b) for b in bands], out, whole)
    for b in steps:
        if b["lo"] is not None and not b["lo_inc"] and (above := just_above(b["lo"], meas)):
            for a in steps:  # the slab below ends where this one begins
                if a["hi"] == b["lo"] and a["hi_inc"]:
                    a.update(hi=above, hi_inc=False)
            b.update(lo=above, lo_inc=True)
    if any(b["marks"] < 0 for b in steps):
        out["flags"].append("the tender takes marks away here ("
                            + "; ".join(f"'{b['label']}': {b['marks']:g}" for b in steps if b["marks"] < 0) + "); the row is shown with 0 there, the deduction needs a person")
        steps = [{**b, "marks": max(0.0, b["marks"])} for b in steps]
    out.update(kind="bands", measure=meas, bands=steps, rising=False)
    top = max(b["marks"] for b in steps)
    if top > maxm + 1e-9:
        out["flags"].append(f"a band gives more than the row's maximum {maxm:g}; marks are capped")
    elif top < maxm - 1e-9:
        out["unprinted"] = round(maxm - top, 2)
        out["flags"].append(f"the printed bands stop at {top:g} of {maxm:g} marks: how the other {maxm - top:g} are earned is "
                            "not printed, a person must read it")
    if loose and len(loose) < len(bands):  # '5 or more projects, including one of 20 Cr': the count alone proves only the slabs without it
        sure = finish_bands({"flags": []}, [b for b in bands if not b.get("if")], meas, maxm)["bands"]
        out["also"] = {"kind": "bands", "bands": sure, "max_marks": maxm, "readable": True, "rising": False}
        reach = max(b["marks"] for b in sure)
        out["unprinted"] = max(out.get("unprinted") or 0.0, round(maxm - reach, 2))
        out["flags"].append("; ".join(f"'{b['label']}' also asks: {b['if'].strip()}" for b in loose) + ". The number alone does not prove that slab")
    return out


def just_above(v: float, what: str | None) -> float | None:
    """Where 'more than v' begins, as a value that itself belongs to the slab, so that a check which asks for the start of a slab asks for
    the slab: the next thing counted, one rupee more. Years and percent have no next value: their slabs keep an end that is not included."""
    return None if what in ("years", "percent") or v <= 0 else v + 1.0 if what == "rupees" else float(int(v)) + 1.0


def one_step(out: dict[str, Any], need: dict[str, Any] | None, full: float) -> dict[str, Any]:
    """All the marks or none; more than N years or percent is a slab with one open end."""
    if need and need["lo"] is not None and not need["lo_inc"] and (above := just_above(need["lo"], out["measure"])):
        need = {**need, "lo": above, "lo_inc": True}
    if need and (out["measure"] == "percent" or not need["lo_inc"] or need["lo"] is None):
        out.update(kind="bands", rising=False, bands=[{"label": str(out.get("condition") or "")[:120], "marks": full, **{k: need[k] for k in ("lo", "lo_inc", "hi", "hi_inc")}}])
    else:
        out.update(kind="all_or_nothing", target=need["lo"] if need else None)
    return out


def excluded_limit(text: str, value: float, hint: str | None = None) -> bool:
    """The row prints this number only as an end that is not included ('more than 5'), wherever it prints it."""
    ops = {x["op"] for x in quantities(text, hint) if abs(x["value"] - value) < 1e-6 * max(1.0, abs(value))}
    return ops == {">"}


def _single(out: dict[str, Any], cond: str, need: dict[str, Any] | None, prorata: bool, body: str, text: str, full: float | None = None) -> dict[str, Any]:
    """One condition: proportional when the tender says so and prints a target, else all or nothing. 'More than 5' things
    begin at 6; more than 5 years or crore just above 5, which is a slab with one open end."""
    out["condition"] = " ".join(cond.split())
    full = float(out["max_marks"]) if full is None else full
    if need:
        out["measure"] = need["what"] or measure_of(cond) or measure_of(text)
    if prorata and need is None:  # 'with 5 projects get 10 marks, otherwise proportionate': a bare number is the target
        b = bounds(cond)
        need = {**b, "what": None} if b and b.get("exact") else None
    if need and need.get("bare"):
        return _person(out, "the condition is an amount and the row does not say in which unit (lakh, crore)")
    n = need["lo"] if need else None
    if prorata and n:
        out.update(kind="proportional", target=n)
        return out
    one_step(out, need, full)
    if prorata or _PARTIAL.search(body):
        out["partial"] = True
        out["flags"].append("partial marks are promised without a number: below the full condition a person decides")
    return out


_MONEY_ROW = re.compile(r"turnover|net[\s-]*worth|revenue|solvency|(?:order|contract|project|work)\s+value|value\s+of\s+(?:the\s+)?(?:order|contract|project|work)|financial\s+capa", re.I)


def _need(cond: str, hint: str | None, text: str, alone: bool = False) -> dict[str, Any] | None:
    """What one condition asks for: {lo, lo_inc, hi, hi_inc, what}. A number counts when the row prints an end with it ('at least 2
    projects') or, in a slab that stands alone ('5 projects: 10 marks'), when the label opens with it."""
    cut = _CONDITIONAL.search(cond)
    cond = cond[:cut.start()] if cut and quantities(cond[:cut.start()]) else cond
    money = bool(_MONEY_ROW.search(text))
    qs = quantities(cond, hint if money and hint else None)
    if not qs:
        return None
    named = [x for x in qs if x["op"] in (">", ">=")]
    if not named and (alone or re.match(r"\W*(?:any|for|with|having|completed|executed|minimum)?\s*(?:\d|" + _NW + r")", cond, re.I)):
        opens = [x for x in qs[:1] if x["what"] not in (None, "scale") and (len(re.findall(r"[A-Za-z]{2,}", cond[:_place(cond)])) <= 3 or _DONE.search(cond[:_place(cond)]))]
        named = opens[:1]
        if named and named[0]["what"] == "rupees" and named[0]["bare"]:
            named = []
    if not named:
        tops = [x for x in qs if x["op"] in ("<", "<=") and x["what"] in ("years", "rupees", "percent")]
        if not tops or not alone:
            return None
        named = tops[:1]
    # 'one project of value 2 Cr': one is enough, so the value decides
    one = [x for x in qs if x["what"] in ("projects", "clients") and x["value"] == 1 and x["op"] != ">"]
    worth = [x for x in qs if x["what"] == "rupees" and not x["bare"]]
    if one and worth and named[0]["what"] != "rupees" and not [x for x in named if x["what"] in ("projects", "clients") and x["value"] > 1]:
        named = worth[:1]
    pick = named[0]
    ends = _ends([{**x, "op": x["op"] or ">="} if x is pick and x["op"] is None and not _is_range(qs, x) else x
                  for x in qs if x["what"] == pick["what"] and x["start"] >= pick["start"]])
    if not ends:
        return None
    if ends["lo"] is None:
        ends.update(lo=0.0, lo_inc=pick["what"] == "percent") if ends["hi"] else None
    bare = pick["what"] == "rupees" and pick["bare"]
    if pick["what"] is None and money and pick["value"] < 1e4 and not hint and measure_of(text) == "rupees":
        bare = True
    if ends["lo_inc"] and ends["lo"] and pick["what"] != "percent":  # at least N: more is as good
        ends.update(hi=None)
    return {**{k: ends[k] for k in ("lo", "lo_inc", "hi", "hi_inc")}, "what": pick["what"], "bare": bare}


def _is_range(qs: list[dict], x: dict) -> bool:
    return bool(re.search(r"(?:-|\bto)\s*(?:Rs\.?|INR)?\s*$", x["after"], re.I)) and x is not qs[-1]


_DONE = re.compile(r"\b(?:complet|execut|implement|deliver|handl|undertak|possess|hold|employ|serv|ha(?:ve|s|ving))\w*\W+(?:\w+\W+)?$", re.I)  # 'must have completed three'


def _place(cond: str) -> int:
    """Where the first number of a label stands, in the label as printed."""
    m = re.search(rf"\d|\b(?:{_NW})\b", _blank(_NOT_COUNTED, cond), re.I)
    return m.start() if m else 0


def _ordinals(got: list[tuple[str, float]], maxm: float) -> list[dict[str, Any]] | None:
    """'First project 5 marks, second project 3 marks', '5 projects 10 marks, next 5 projects 5 marks': each adds to the ones before,
    when the sum stays within the row's maximum."""
    rows = [(lab, v) for lab, v in got if v > 0]
    if len(rows) < 2:
        return None
    bands, at, total = [], 0.0, 0.0
    if all(_ORDINAL.match(lab) for lab, _ in rows):
        if sum(v for _, v in rows) > maxm + 1e-9:
            return None
        for lab, v in rows:
            at, total = at + 1, total + v
            bands.append({"label": lab, "marks": total, "lo": at, "lo_inc": True, "hi": at, "hi_inc": True})
        return bands
    if not all(re.match(rf"(?:for\s+)?(?:the\s+)?{_ADD}\s+(?:\d|(?:{_NW})\b)", lab, re.I) for lab, _ in rows[1:]):
        return None
    for lab, v in rows:
        q = quantities(lab)
        if not q:
            return None
        at, total = at + q[0]["value"], total + v
        bands.append({"label": lab, "marks": min(total, maxm), "lo": at, "lo_inc": True, "hi": at, "hi_inc": True})
    return bands


def _printed_bases(text: str) -> dict[str, float]:
    out = {}
    for m in re.finditer(rf"({_AMOUNT_NAME})[^.;%\d]{{0,25}}?(?:\bis\b|\bof\b|=|:|-|\()\s*(?:about\s+)?(?:Rs\.?|INR)?\s*(\d[\d,]*(?:\.\d+)?)\s*({_CRORE}|{_LAKH})?",
                         normalise(text), re.I):
        v = (number(m.group(2)) or 0) * (_BIG[m.group(3)[:2].lower()] if m.group(3) else 1.0)
        if v >= 1e5:
            out.setdefault(m.group(1), v)
    return out


def _from_slabs(out: dict[str, Any], slabs: list[dict], whole: str, title: str, body: str, hint: str | None,
                maxm: float) -> dict[str, Any] | None:
    """The extracted slabs, when the printed text could not be read: only marks printed in the row are believed."""
    good = [s for s in slabs if isinstance(s.get("marks"), (int, float)) and
            (s["marks"] == 0 or _printed(float(s["marks"]), whole))]
    invented = [s for s in slabs if s not in good]
    for s in invented:
        out["flags"].append(f"extracted slab '{s.get('label')}' is not used: its marks ({s.get('marks')}) are not a number "
                            "printed in the row")
    rows = [(str(s.get("label") or ""), float(s["marks"])) for s in good]
    if not [r for r in rows if r[1] > 0] or invented:
        return None
    opts = [(lab, v, _options(lab)) for lab, v in rows]
    if any(len(o) >= 2 for _, _, o in opts) and all(o for _, v, o in opts if v):
        return _compound({**out, "source": "slabs"}, opts)
    bands = _bands(rows, hint, bool(hint) and bool(_MONEY_ROW.search(f"{title}. {body}")))
    if not bands:
        return None
    meas = next((b["what"] for b in bands if b["what"]), None) or measure_of(title) or measure_of(body)
    if meas == "rupees" and max(x or 0 for b in bands for x in (b["lo"], b["hi"])) < 1e5:
        return None
    out["source"] = "slabs"
    return finish_bands(out, bands, meas, maxm)


# ---------------------------------------------------------------- arithmetic


def marks_range(s: dict[str, Any], value: float | None) -> tuple[float, float, str | None]:
    """(certain marks, highest possible marks, why they differ) for one number: a count, years, rupees or percent. This is the one
    place where a rule becomes marks. A rule that could not be placed gives the whole row as open, with the reason."""
    maxm = float(s["max_marks"])
    if not s.get("readable") or s["kind"] in ("person", None):
        return 0.0, maxm, s.get("person_reason") or "the marking rule could not be read"
    if value is None:
        return 0.0, maxm, "the number the marks depend on is not known"
    if s["kind"] in ("named", "compound"):
        return 0.0, maxm, "the marks belong to separate things, not to one number"
    low, high, why = _one_scheme({**s, "also": None}, float(value), maxm)
    if s.get("also"):  # a second reading, or the same scale without the slabs that ask for more than the number
        l2, h2, _ = marks_range({"max_marks": maxm, "readable": True, "person_reason": None, **s["also"]}, value)
        if (l2, h2) != (low, high):
            why = why or (s.get("flags") or ["two readings of the row differ here"])[-1]
        low, high = min(low, l2), max(high, h2)
    return low, high, why


def _one_scheme(s: dict[str, Any], v: float, maxm: float) -> tuple[float, float, str | None]:
    full = min(float(s.get("full", maxm)), maxm)
    k = s["kind"]
    if k == "bands":
        hits = [b for b in s["bands"] if inside(v, b)]
        if not hits:
            return 0.0, 0.0, None
        low, high = min(b["marks"] for b in hits), max(b["marks"] for b in hits)
        if s.get("rising"):  # runs stored before the steps were ordered: lower ends only, the highest one reached counts
            low = high
        why = None if low == high else "the tender prints two slabs that hold this value: " + " / ".join(str(b.get("label")) for b in hits)
        return min(low, maxm), min(high, maxm), why
    if k == "per_unit":
        steps = float(int(v / s["step"] + 1e-9))
        got = max(0.0, min(steps, s["cap"]) if s.get("cap") else steps) * s["per"]
    elif k == "base_increment":
        got = 0.0 if v < s["base_n"] else s["base_marks"] + int((v - s["base_n"]) / s["step"] + 1e-9) * s["inc"]
    elif k == "proportional":
        got = round(min(full, full * max(v, 0.0) / s["target"]), 2)
    else:  # all_or_nothing
        got = full if v >= (s.get("target") or 1) else 0.0
    got = min(got, maxm)
    return got, got, None


def marks_for(s: dict[str, Any], value: float | None) -> float:
    """The certain marks for a number (0 while the rule is open: marks_range and person_reason say why)."""
    return marks_range(s, value)[0] if value is not None and s.get("readable") else 0.0


def top_need(s: dict[str, Any]) -> float | None:
    """The number that earns the most marks: how many units are worth looking for."""
    k = s.get("kind")
    if k == "bands":
        los = [b["lo"] + (0 if b.get("lo_inc", True) else 1) for b in s["bands"] if b.get("lo") is not None]
        return max(los) if los else None
    if k == "per_unit":
        return s.get("cap") or (s["step"] * -(-s["max_marks"] // s["per"]))
    if k == "base_increment":
        return s["base_n"] + s["step"] * -(-(s["max_marks"] - s["base_marks"]) // s["inc"])
    if k in ("proportional", "all_or_nothing"):
        return s.get("target")
    if k == "compound":
        return max(o["n"] for b in s["bands"] for o in b["options"])
    return None


def compound_marks(s: dict[str, Any], values: list[float]) -> tuple[float, str | None]:
    """Distinct projects (one value each) against 'k projects >= V' options: the best band any option of which is met."""
    best: tuple[float, str | None] = (0.0, None)
    for b in s["bands"]:
        for o in b["options"]:
            if sum(1 for v in values if v >= o["value"]) >= o["n"] and b["marks"] > best[0]:
                best = (min(b["marks"], s["max_marks"]),
                        f"{b['label']} (met by {o['n']} project(s) >= ₹{o['value'] / 1e7:g} Cr)")
    return best
