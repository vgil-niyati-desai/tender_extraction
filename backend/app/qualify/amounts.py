"""One reader for every amount of money, in tender conditions and in papers: value in rupees, currency, unit, direction, lot, and
the thing the amount belongs to (turnover, net worth, order value, estimated cost ...).

What cannot be turned into rupees (a foreign currency, a lost unit, a share of an unknown estimate) has ``inr`` None: the caller
says 'not checked' and never treats it as zero or as a small rupee figure."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any

_ONES = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
                                    "seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)} | {"fourty": 40}
_ONE = "|".join(sorted(_ONES, key=len, reverse=True))
_TEN = "|".join(_TENS)
# a number up to 999 in words: 'five', 'twenty five', 'Fifty-Five', 'one hundred and twenty'
NUMBER_WORDS = rf"(?:(?:{_ONE})\s+hundred(?:\s+(?:and\s+)?(?:(?:{_TEN})(?:[\s-]+(?:{_ONE}))?|{_ONE}))?|(?:{_TEN})(?:[\s-]+(?:{_ONE}))?|{_ONE})"


def number(s: str | None) -> int | None:
    """'25', '03', 'twenty five', 'Twenty-five', 'one hundred and twenty' -> int; None when it is no number."""
    s = (s or "").strip().lower()
    if s.isdigit():
        return int(s)
    if not s or not re.fullmatch(NUMBER_WORDS, s):
        return None
    total = 0
    for w in re.split(r"[\s-]+", s):
        total = total * 100 if w == "hundred" else total + _ONES.get(w, _TENS.get(w, 0))
    return total


UNITS = {"crore": 1e7, "crores": 1e7, "cr": 1e7, "crs": 1e7, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "million": 1e6, "millions": 1e6,
         "mn": 1e6, "mln": 1e6, "mio": 1e6, "billion": 1e9, "billions": 1e9, "bn": 1e9, "thousand": 1e3, "thousands": 1e3, "k": 1e3, "m": 1e6}
_UNIT = r"(?:crores?|crs?|lakhs?|lacs?|millions?|mn|mln|mio|billions?|bn|thousands?)(?![A-Za-z])\.?"
_INR = r"(?:(?<![A-Za-z])(?:Indian\s+Rupees?|Rupees?|INR|Rs|Re)(?![A-Za-z])\.?|₹|`(?=\s*\d))"
_CODES = "USD|EUR|GBP|SGD|AED|NPR|BDT|LKR|PKR|JPY|CHF|AUD|CAD|CNY|RMB|SAR|QAR|OMR|KWD|BHD|MYR|THB|IDR|VND|PHP|KRW|HKD|NZD|ZAR|KES|NGN|BTN|MUR|SEK|NOK|DKK|RUB"
FOREIGN = (rf"(?:(?<![A-Za-z])(?:{_CODES}|NRs?|NC|Tk|Euros?|U\.?\s?S\.?\s*Dollars?|US\s*\$|S\$|Dollars?|Pounds?(?:\s+Sterling)?|Dirhams?|Yen|Taka)(?![A-Za-z])\.?"
           r"|[$€£¥])")
_NUM = r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_DIGITS = re.compile(rf"(?:(?P<cur>{_INR}|{FOREIGN})\s*(?:(?P<pre>\(?\s*in\s+{_UNIT}|{_UNIT})\s*\)?\s*[:\-]?\s*)?|(?<![\w.,/-]))(?P<num>{_NUM})(?![\d]|,\d|\.\d)"
                     rf"\s*(?:/\s*[-~=]|/(?=\s))?\s*(?:\(\s*[A-Za-z -]+\)\s*)?(?P<unit>{_UNIT}|(?-i:[KM])\b)?\s*(?P<post>{FOREIGN}|(?:Indian\s+)?Rupees\b|INR\b)?", re.I)
_WORDS = re.compile(rf"(?P<cur>{_INR}|{FOREIGN})?\s*(?<![A-Za-z-])(?P<num>{NUMBER_WORDS}|half(?:\s+a)?|one\s+and\s+(?:a\s+)?half)\s*(?:\(\s*[\d.,]+\s*\)\s*|\s)(?P<unit>{_UNIT})\s*"
                    rf"(?P<post>{FOREIGN}|(?:Indian\s+)?Rupees\b)?", re.I)
# 'Rs. 2 to 5 Crore', '5to15 Crores', '10 - 20 lakhs', 'two to five crore': the unit of the second number is that of the first
_RANGE = re.compile(rf"(?P<cur>{_INR}|{FOREIGN})?\s*(?<![\w,/-])(?<!\d\.)(?P<a>{_NUM}|{NUMBER_WORDS})\s*(?:to|[-–—]|(?P<and>and))\s*(?:(?:{_INR}|{FOREIGN})\s*)?(?P<b>{_NUM}|{NUMBER_WORDS})\s*(?P<unit>{_UNIT})", re.I)
_INDIAN = re.compile(r"\d{1,3}(?:,\d{2})+,\d{3}(?:\.\d+)?")
# '5 lakh consumers', '2 million transactions': a count of things, not money
_THINGS = re.compile(r"\s*(?:nos?\.?\s*(?:of\s+)?)?(?:\w+\s+){0,2}?(?:users?|citizens?|consumers?|customers?|records?|transactions?|students?|beneficiar\w+|households?|"
                     r"properties|population|people|persons?|connections?|employees|pages?|documents?|accounts?|members?|downloads?|hits|farmers?|meters?|"
                     r"subscribers?|SMS|volumes?|books?|images?|files?|lines?|instructions?|inhabitants|candidates?|applicants?)\b", re.I)

# the thing an amount belongs to
ABOUT = [
    ("net_worth", r"net[\s-]*worth"),
    ("turnover", r"turn[\s-]?over|\bMAAT\b|\bAATO?\b|gross\s+receipts|\brevenues?\b"),
    ("profit", r"\bprofits?\b|\bPAT\b|\bPBT\b|\bEBITDA?\b|\bloss(?:es)?\b"),
    ("solvency", r"\bsolvency\b|\bsolvent\b"),
    ("credit", r"credit\s+(?:facilit\w+|limits?|lines?)|liquid\s+assets?|working\s+capital|current\s+(?:assets?|liabilit\w+)|cash\s+(?:flow|credit)|bank\s+balance"),
    ("capital", r"(?:paid[\s-]*up|authori[sz]ed|share|equity)\s+(?:share\s+)?capital|paid[\s-]*up|reserves?"),
    ("deposit", r"\bEMD\b|earnest\s+money|bid\s+security|security\s+deposit|(?:tender|bid|document|processing)\s+(?:document\s+)?fees?|guarantee|\bP?BG\b|"
                r"penalt\w+|liquidated|insurance|indemnity|liability|retention"),
    ("estimate", r"(?:estimated|approximate|probable)\s+(?:\w+\s+){0,2}?(?:cost|value|amount)|\bECV\b|put[\s-]*to[\s-]*tender|(?:tender|bid|quoted)\s+(?:value|price|cost|amount)|"
                 r"value\s+of\s+(?:the\s+)?(?:bid|tender)|\bbids?\s+(?:up\s*to|above|of|between|below|valued)"),
    ("value", r"\b(?:orders?|contracts?|projects?|works?|assignments?|engagements?|value|valued|valuing|worth|cost|costing|amounting|price|fees?)\b"),
]
_ABOUT_RX = [(k, re.compile(rx, re.I)) for k, rx in ABOUT]
_LOT = re.compile(r"\b(?:lot|package|group|category|zone|part|schedule|cluster|region|slab|class|phase|bid\s+type|type)\s*[-–:.(#]*\s*(?:no\.?\s*)?(?:[A-Z]|\d{1,3}|[IVX]{1,4})\b"
                  r"[\s\-–:.)=]*(?:is\s+|of\s+)?(?:Rs|INR|₹)?[\s.]*$", re.I)
_MAX_BEFORE = re.compile(r"\b(?:not\s+(?:to\s+)?(?:be\s+)?exceed(?:ing)?|(?:not|no)\s+(?:be\s+)?(?:more|greater|higher|larger)\s+than|not\s+(?:be\s+)?(?:above|over)|"
                         r"maximum(?:\s+of)?|max\.?|up\s*to|(?<!not )(?<!no )(?<!not be )(?<!not been )(?<!never )(?:less|lower|lesser)\s+than|(?<!not )(?<!not be )(?<!been )(?<!never )(?<!fall )(?<!fallen )(?<!gone )(?<!go )(?:below|under)|within)\b", re.I)
_MIN_BEFORE = re.compile(r"\b(?:at\s*-?\s*least|minimum(?:\s+of)?|min\.?|(?:not|no|never)\s+(?:have\s+)?(?:be(?:en)?\s+|fall(?:en)?\s+|gone?\s+|drop(?:ped)?\s+)?(?:less(?:er)?|lower|below|under)(?:\s+than)?|(?<!not )(?<!no )(?<!not be )(?:more|greater|higher)"
                         r"\s+than|(?<!not )(?<!not be )(?:above|over)|(?<!not )(?<!not to )exceed(?:ing|s)?|in\s+excess\s+of|(?:equal\s+to\s+)?or\s+more\s+than)\b", re.I)
_MAX_AFTER = re.compile(r"^[\s/().-]*(?:only\s*\)?\s*)?(?:or|and)\s+(?:less|below|under)\b", re.I)


@dataclass(frozen=True)
class Amount:
    start: int
    end: int
    text: str
    inr: float | None          # rupees; None: a foreign currency or no way to tell
    currency: str              # 'INR', a foreign mark as written, or '' (only a lakh / crore unit)
    unit: str | None
    limit: str = "min"         # 'min' (at least) or 'max' (not more than)
    about: str | None = None   # which thing the amount belongs to (ABOUT), None when the text names none
    lot: str | None = None

    @property
    def plain(self) -> bool:
        """A rupee figure with no unit and too small for a company's money condition: its unit was lost."""
        return self.inr is not None and self.unit is None and self.inr < 1e4


def _clean(s: str | None) -> str:
    return " ".join((s or "").split())


def _amount(m: re.Match, value: float | None, pre: str | None, text: str) -> Amount | None:
    cur, post, unit = _clean(m.group("cur")), _clean(m.group("post")), m.group("unit") or pre
    foreign = next((c for c in (cur, post) if c and re.fullmatch(FOREIGN, c, re.I)), None)
    rupees = bool(cur or post) and not foreign
    word = re.sub(r"[^a-z]", "", re.sub(r"^\W*in\s+", "", (unit or "").lower())) or None
    if value is None or word in ("k", "m") and not (cur or post):
        return None
    indian = word is not None and UNITS[word] in (1e5, 1e7) or bool(_INDIAN.fullmatch(m.group("num")))
    if not (rupees or foreign or indian):
        if word in ("thousand", "thousands"):
            foreign, rupees, cur = None, False, "?"  # only the tail of '... Lakhs Fifty Thousand' (_raw)
        elif word and re.search(r"turn\s*over|worth|value|cost|solven|profit", text[max(0, m.start() - 80):m.start()], re.I) and not _THINGS.match(text, m.end()):
            foreign = ""  # '50 million' with no currency: money, but not known to be rupees
        else:
            return None
    if not (rupees or foreign) and foreign is None and _THINGS.match(text, m.end()):
        return None
    start = m.start("cur") if m.group("cur") else m.start("pre") if "pre" in m.groupdict() and m.group("pre") else m.start("num")
    end = m.end("post") if m.group("post") else m.end("unit") if m.group("unit") else m.end("num")
    inr = None if foreign is not None else round(value * UNITS.get(word or "", 1.0), 2)
    return Amount(start, end, _clean(text[start:end]), inr, foreign if foreign is not None else ("INR" if rupees else "?" if cur == "?" else ""), word)


def _ranges(text: str) -> list[Amount]:
    """Both ends of every range whose unit stands only behind the second number."""
    out = []
    for m in _RANGE.finditer(text):
        a, b = (float(x.replace(",", "")) if x[0].isdigit() else number(x) for x in (m.group("a"), m.group("b")))
        if a is None or b is None or a >= b or _THINGS.match(text, m.end()) or re.fullmatch(r"(?:19|20)\d\d", m.group("a")) or \
                m.group("and") and not re.search(r"\bbetween\s*$", text[max(0, m.start() - 12):m.start()], re.I):
            continue  # '2024-25 lakh', 'two projects and five crore' are no ranges
        word = re.sub(r"[^a-z]", "", m.group("unit").lower())
        cur = _clean(m.group("cur"))
        foreign = cur if cur and re.fullmatch(FOREIGN, cur, re.I) else None
        if word not in UNITS or not cur and UNITS[word] not in (1e5, 1e7):
            continue
        start = m.start("cur") if cur else m.start("a")
        for lo, hi, v in ((start, m.end("a"), a), (m.start("b"), m.end("unit"), b)):
            out.append(Amount(lo, hi, _clean(text[lo:hi]) + (f" {m.group('unit')}" if v is a else ""), None if foreign else round(v * UNITS[word], 2), foreign or ("INR" if cur else ""), word))
    return out


def _raw(text: str) -> list[Amount]:
    found: list[Amount] = _ranges(text)
    taken = [(x.start, y.end) for x, y in zip(found[::2], found[1::2])]
    for m in _DIGITS.finditer(text):
        a = _amount(m, float(m.group("num").replace(",", "")), m.group("pre"), text)
        if a and not any(lo < a.end and a.start < hi for lo, hi in taken):
            found.append(a)
    for m in _WORDS.finditer(text):
        w = _clean(m.group("num")).lower()
        a = _amount(m, 0.5 if w.startswith("half") else 1.5 if "half" in w else number(w), None, text)
        if a and not any(a.start < b.end and b.start < a.end for b in found):
            found.append(a)
    found.sort(key=lambda a: a.start)
    out: list[Amount] = []
    for a in found:  # '1 crore 50 lakh', 'Two Crore Fifty Lakh': one amount
        p = out[-1] if out else None
        if p and p.unit and a.unit and UNITS[a.unit] < UNITS[p.unit] and p.inr is not None and a.inr is not None and a.currency in ("", "?") and \
                re.fullmatch(r"\s*(?:and\s+)?", text[p.end:a.start], re.I):
            out[-1] = replace(p, end=a.end, text=_clean(text[p.start:a.end]), inr=p.inr + a.inr, unit=p.unit)
        elif a.currency != "?":
            out.append(a)
    return out


def _belongs(text: str, a: Amount, others: list[Amount]) -> str | None:
    """The money word an amount belongs to: the nearest one of its own sentence, a word on the other side of 'and' or of another
    amount only when nothing nearer is there."""
    lo = max([m.end() for m in re.finditer(r";|\n\s*\n|(?<!Rs)(?<!No)(?<!INR)(?<!Cr)\.\s+(?=[A-Z(])", text[:a.start])] or [0])
    m = re.search(r";|\n\s*\n|\.\s+(?=[A-Z(])|\.$", text[a.end:])
    hi = a.end + (m.start() if m else len(text) - a.end)
    if text[a.end - 1:a.end] == "." and re.match(r"\s+[A-Z(]", text[a.end:]):  # '... Rs. 50 crore. The estimated cost ...': the stop belongs to both
        hi = a.end
    best: tuple[float, str] | None = None
    for rank, (kind, rx) in enumerate(_ABOUT_RX):
        for w in rx.finditer(text, lo, hi):
            if w.start() < a.end and a.start < w.end():
                continue
            before = w.end() <= a.start
            if kind == "value" and re.search(r"\b(?:for|in\s+case\s+of|per)\s+(?:the\s+)?(?:[\w-]+\s+){0,3}$", text[max(lo, w.start() - 45):w.start()], re.I):
                continue  # 'Rs 50 crore for Group A works': says when the amount applies, not what it is
            gap = text[w.end():a.start] if before else text[a.end:w.start()]
            crossed = sum(1 for o in others if o is not a and (w.end() <= o.start < a.start if before else a.end <= o.start < w.start()))
            cost = len(gap) + 150 * crossed + 70 * len(re.findall(r"\b(?:and|with|having|&)\b", gap, re.I)) + 12 * gap.count(",") + (0 if before else 25)
            if kind == "value":  # a general word ('project', 'worth') gives way to a named thing
                cost += 60
            if best is None or cost < best[0]:
                best = (cost, kind)
    return best[1] if best else None


def read_amounts(text: str | None, twice: bool = False) -> list[Amount]:
    """Every amount of money of a text, in order. The same amount repeated in words '(Rupees Five Crore only)' is given once,
    unless ``twice``."""
    text = text or ""
    raw = _raw(text)
    out: list[Amount] = []
    for a in raw:
        p = out[-1] if out else None
        if not twice and p and a.inr is not None and p.inr is not None and abs(a.inr - p.inr) <= 0.005 * max(a.inr, 1) and \
                re.fullmatch(r"[\s/=\-~(]*(?:i\.?e\.?,?\s*)?(?:in\s+words\s*:?\s*)?[\s(]*", text[p.end:a.start], re.I):
            continue
        out.append(a)
    done = []
    for a in out:
        prev = max([b.end for b in out if b.end <= a.start] or [0])
        before = text[max(prev, a.start - 90):a.start]
        lows, highs = [m.end() for m in _MIN_BEFORE.finditer(before)], [m.end() for m in _MAX_BEFORE.finditer(before)]
        limit = "max" if (max(highs or [-1]) > max(lows or [-1])) or _MAX_AFTER.match(text[a.end:a.end + 30]) else "min"
        lot = _LOT.search(text[max(0, a.start - 45):a.start])
        done.append(replace(a, limit=limit, about=_belongs(text, a, out), lot=_clean(lot.group(0)).strip(" :-–.(") if lot else None))
    return done


def parse_unit(word: str | None) -> float | None:
    """The factor of a unit as extraction or a table writes it ('INR_Cr', 'Lakhs', 'USD_Mn' -> None for a foreign currency)."""
    w = (word or "").strip().lower()
    if not w or re.search(FOREIGN, (word or "").replace("_", " "), re.I):
        return None
    if w in ("inr", "rs", "rs.", "rupees", "₹"):
        return 1.0
    m = re.search(r"(?:^|[\s_./(])(crores?|crs?|lakhs?|lacs?|millions?|mn|billions?|bn|thousands?)\b", w)
    return UNITS[m.group(1)] if m else None


# ---------------------------------------------------------------- shares of the tender's own estimate

_BASE = (r"(?:estimated\s+(?:project\s+|tender\s+|contract\s+|annual\s+)?(?:cost|value|amount)|(?:tender|project|contract|work|bid|quoted)\s+(?:cost|value|amount|price)|\bECV\b|\bestimate\b|"
         r"(?:cost|value|amount)\s+(?:of\s+(?:the\s+)?(?:work|project|tender|contract|bid)s?|put\s+to\s+tender)|put[\s-]*to[\s-]*tender\s+(?:cost|value))")
_SHARE = re.compile(rf"(?P<n>\d{{1,3}}(?:\.\d+)?)\s*(?P<how>%|per\s*cent(?:age)?|times)\s*(?:\([^)]{{0,30}}\)\s*)?(?:of\s+)?(?:the\s+)?(?:total\s+|annual\s+|approximate\s+)?(?P<base>{_BASE})"
                    r"(?:\s+(?:of\s+the\s+(?:tender|works?|project|contract)|put\s+to\s+tender))?", re.I)
_EQUAL = re.compile(rf"\b(?:equal\s+to|equivalent\s+to|(?:not\s+)?less\s+than|at\s+least)\s+(?:the\s+)?(?:total\s+)?(?P<base>{_BASE})(?!\s*(?:of\s+)?(?:Rs|INR|₹|\d))", re.I)


def shares(text: str | None) -> list[dict[str, Any]]:
    """'80% of the estimated cost', '60 percent of the tender value', '1.5 times the estimated cost', 'equal to the estimated
    cost': [{share, base, text, start, end, known}]. ``known``: the rupee figure stands beside it ('(= Rs 24 lakh)', 'i.e. Rs. 55,50,000')."""
    text = text or ""
    out = []
    for rx in (_SHARE, _EQUAL):
        for m in rx.finditer(text):
            if any(s["start"] < m.end() and m.start() < s["end"] for s in out):
                continue
            n = float(m.group("n")) / (1 if m.group("how").lower() == "times" else 100) if rx is _SHARE else 1.0
            known = re.match(r"[\s,.;(]*(?:=|i\.?\s?e\.?|that\s+is|amounting\s+to|which\s+is)[\s,]*(?:Rs|INR|₹)", text[m.end():], re.I)
            out.append({"share": n, "base": _clean(m.group("base")).lower(), "text": _clean(m.group(0)), "start": m.start(), "end": m.end(), "known": bool(known)})
    return sorted(out, key=lambda s: s["start"])


def with_estimate(requirement: str, estimate: float | None) -> str:
    """'100% of the estimated cost' -> '100% of the estimated cost (= Rs 24 lakh)', so every check compares rupees. Unchanged when the
    tender's estimate is not known."""
    text = requirement or ""
    if not estimate:
        return requirement
    for s in reversed(shares(text)):
        if not s["known"]:
            lakh = f"{s['share'] * estimate / 1e5:,.2f}".replace(".00", "")
            text = f"{text[:s['end']]} (= Rs {lakh} lakh){text[s['end']:]}"
    return text


# ---------------------------------------------------------------- what a condition asks of one figure

@dataclass(frozen=True)
class Asked:
    values: tuple[Amount, ...]   # the amounts of this thing, each in rupees
    open: tuple[str, ...]        # what could not be read: the row is then never met on it

    @property
    def lowest(self) -> float | None:
        v = [a.inr for a in self.values if a.limit == "min"]
        return min(v) if v else None

    @property
    def highest(self) -> float | None:
        v = [a.inr for a in self.values if a.limit == "min"]
        return max(v) if v else None

    @property
    def ceiling(self) -> float | None:
        v = [a.inr for a in self.values if a.limit == "max"]
        return min(v) if v else None


def asked(text: str | None, thing: str, rule: dict | None = None, *, small: float = 1e4) -> Asked:
    """The amounts a condition asks of ``thing`` ('turnover', 'net_worth', 'profit', 'solvency', 'value', 'credit'). An amount the
    text ties to something else is left out; the extracted figure (``rule``) counts only when the text itself states no amount."""
    text = text or ""
    found = read_amounts(text)
    known_shares = shares(text)
    named = {k for k, rx in _ABOUT_RX if rx.search(text)}
    own = [a for a in found if a.about in (thing, None) or thing not in named and a.about in ("value", "estimate" if known_shares else "value")]
    own += [a for a in found if a not in own and any(s["known"] and 0 <= a.start - s["end"] <= 25 for s in known_shares) and _belongs_share(text, a, thing)]
    values, unread = [], []
    for a in own:
        if a.inr is None:
            unread.append(f"{a.text} (no rupee figure)")
        elif a.unit is None and a.inr < small:
            unread.append(f"{a.text} (its unit is not stated)")
        else:
            values.append(a)
    for s in known_shares:
        if not s["known"] and _belongs_share(text, s, thing):
            unread.append(f"{s['text']} (the {s['base']} is not known)")
    if not found and not unread and _rule_is_about(rule, thing) and isinstance((rule or {}).get("min_value"), (int, float)):
        mult = parse_unit(str(rule.get("unit") or ""))
        v = float(rule["min_value"]) * mult if mult else None
        if v is not None and v >= small:
            values.append(Amount(0, 0, f"Rs {v / 1e5:,.2f} lakh (extracted figure)", v, "INR", "lakh", "min", thing))
    if not values and not unread and thing != "solvency":  # some may be asked without an amount ('positive'); an amount nobody could read is not that
        unread += unread_bound(text, thing)
    uniq: list[Amount] = []
    for a in values:
        if not any(u.inr == a.inr and u.limit == a.limit for u in uniq) or re.search(r"\baverage\b", text, re.I) and re.search(r"\beach\b", text, re.I):
            uniq.append(a)  # 'average Rs 60 crore, with a minimum of Rs 60 crore in each year' asks twice
    return Asked(tuple(uniq), tuple(dict.fromkeys(unread)))


_BLANK = re.compile(r"(?:Rs\.?|INR|\u20b9)\s*(?:[_.\u2026*-]{2,}|\[[^\]\d]*\]|X{1,4}\b)(?:\s*(?:crores?|lakhs?|lacs?))?|_{2,}\s*(?:crores?|lakhs?|lacs?)", re.I)
# a least amount, and behind it no number of years, no zero: 'not less than the amount stated in Annexure 4', 'equal to its paid-up capital'
_BOUND = re.compile(rf"\b(?:at\s*least|(?:not|never)\s+(?:be\s+|have\s+been\s+)?(?:(?:less|lower|below)\s+than|below)|equal\s+to|equivalent\s+to|(?:more|higher|greater)\s+than|in\s+excess\s+of|exceed(?:s|ing)?)\s+"
                    rf"(?!(?:(?:in|for|during|of|any|each|the|last|preceding|previous)\s+)*(?:\d|(?:{NUMBER_WORDS})\b|zero\b|nil\b|(?:financial\s+)?years?\b))(?:[A-Za-z][\w'/-]*\s*){{1,8}}", re.I)
_MINIMUM_ELSEWHERE = re.compile(r"\bminimum\s+(?:\w+[\s-]+){0,4}?(?:as\s+)?(?:specified|stated|mentioned|prescribed|indicated|given|required)\s+(?:in|at|under|by)\s+(?:the\s+)?\w+(?:\s+\d+)?", re.I)


def unread_bound(text: str, thing: str) -> list[str]:
    """Words that ask at least some amount of ``thing`` although no figure stands there."""
    for rx in (_BLANK, _BOUND, _MINIMUM_ELSEWHERE):
        for m in rx.finditer(text):
            sentence = re.split(r"(?<!Rs)\.\s+(?=[A-Z])|;", text[:m.start()])[-1] + text[m.start():m.end()]
            if re.search(dict(ABOUT)[thing], sentence, re.I) and _belongs_share(text, {"start": m.start()}, thing):
                return [f"{_clean(m.group(0))} (no figure stands there)"]
    return []


def _rule_is_about(rule: dict | None, thing: str) -> bool:
    """The extracted figure's metric names this thing, or none we know ('capital' is not turnover, 'years' no money)."""
    metric = re.sub(r"_+", " ", str((rule or {}).get("metric") or ""))
    kinds = {k for k, rx in _ABOUT_RX if rx.search(metric)}
    return not kinds or thing in kinds


def _belongs_share(text: str, where: Any, thing: str) -> bool:
    """A share of the estimate belongs to ``thing`` when that is the last money word before it (the estimate itself aside)."""
    at = where["start"] if isinstance(where, dict) else where.start
    last: tuple[int, str] | None = None
    for kind, rx in _ABOUT_RX:
        if kind in ("estimate", "deposit"):
            continue
        for w in rx.finditer(text, 0, at):
            if kind == "value" and any(r.search(text[max(0, w.start() - 25):w.end()]) for k, r in _ABOUT_RX if k not in ("value",)):
                continue
            if last is None or w.start() >= last[0]:
                last = (w.start(), kind)
    return last is None or last[1] == thing


def clause(text: str | None, thing: str) -> str:
    """The part of a sentence that speaks of ``thing`` when it names several ('turnover of X in the last three years and a net worth of Y as on
    31.03.2026'); the whole text when it names only one."""
    text = text or ""
    main = [(m.start(), k) for k, rx in _ABOUT_RX if k in ("turnover", "net_worth", "profit", "solvency", "credit", "capital") for m in rx.finditer(text)]
    main.sort()
    if len({k for _, k in main}) < 2 or thing not in {k for _, k in main}:
        return text
    cuts = [0]
    for (a, k1), (b, k2) in zip(main, main[1:]):
        if k1 != k2:
            seps = [a + m.start() for m in re.finditer(r"[;,]|\.\s|\b(?:and|with|having)\b", text[a:b], re.I)]
            cuts.append(seps[-1] if seps else b)
    cuts.append(len(text))
    return " ".join(text[x:y] for x, y in zip(cuts, cuts[1:]) if any(x <= p < y and k == thing for p, k in main))


_PERCENT = re.compile(r"\d{1,3}(?:\.\d+)?\s*(?:%|per\s*cent(?:age)?\b)(?:\s*\([^)]{0,30}\))?(?:\s+(?:of|on)\s+(?:the\s+|its\s+|their\s+)?(?:\w+[\s-]+){0,3}?\w+)?", re.I)
# a figure measured against another figure of the company: 'net worth not less than its average annual turnover'
_AGAINST = re.compile(r"\b(?:less|more|lower|higher|greater)\s+than\s+(?:its|their|the\s+bidder'?s?|the\s+company'?s?)\s+(?:\w+[\s-]+){0,3}?(?:turnover|net[\s-]*worth|capital|profits?|liabilit\w+)", re.I)


def open_shares(text: str | None, thing: str) -> list[str]:
    """Percentages and comparisons a condition puts on ``thing`` that no check computes ('growth of at least 20%', '50% of its paid-up capital').
    A fall of net worth ('not eroded by more than 30%') is computed; the shares of consortium members do not apply to a single bidder."""
    text = text or ""
    out = []
    for rx in (_PERCENT, _AGAINST):
        for m in rx.finditer(text):
            sentence = re.split(r"(?<!Rs)\.\s+(?=[A-Z])|;", text[:m.start()])[-1] + text[m.start():m.end() + 60].split(". ")[0]
            if any(s["start"] <= m.start() < s["end"] for s in shares(text)) or re.search(r"consortium|joint\s+venture|\bJV\b|\bmembers?\b|erod|erosion|\bGST\b|\btax", sentence, re.I) or \
                    not re.search(dict(ABOUT)[thing], sentence, re.I):
                continue
            out.append(" ".join(m.group(0).split()))
    return out
