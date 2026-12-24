"""Do the copied words really say what the model read out of them? One check per value; a value the words do not carry is dropped by the caller.

No meaning is guessed here: a check only finds the unit beside its number, the 'maximum' before a cap, the group a clause names."""
from __future__ import annotations

import re

_AFTER = r"\s*(?:\([^()]{0,40}\)\s*|\)\s*)?"  # '5 (five) %', '(30) days'
_LARGE = {"lakh": 1e5, "lac": 1e5, "crore": 1e7, "cr": 1e7}
_PCT = re.compile(_AFTER + r"(?:%|per\s*cent\b|percent\b|per\s*centum\b)", re.I)
_PCT_BEFORE = re.compile(r"(?:%\s*(?:age)?|\bper\s*cent\w*|\bpercentage)\W{0,4}(?:of\s+(?:\w+\s+){1,3})?[:\-|)\s]*$", re.I)
_PCT_HEAD = re.compile(r"%\s*age\b|\(\s*(?:in\s+)?%\s*\)|\bpercentage\b", re.I)
_MONEY_BEFORE = re.compile(r"(?:₹|\bRs\.?|\bINR|\brupees|\b(?:EMD|fee)\s+amount)\W{0,3}$", re.I)
_LARGE_AFTER = re.compile(r"\s*(lakh|lac|crore|cr)s?\b", re.I)
_MONEY_AFTER = re.compile(r"\s*(?:/\s*-|\(?\s*INR\b|(?:lakhs?|lacs?|crores?)?\s*rupees\b)", re.I)
_TIME = {"hours": r"(?:hours?|hrs?)", "days": r"days?", "weeks": r"weeks?", "months": r"months?", "years": r"(?:years?|yrs?)"}
_TIME_RX = {u: re.compile(_AFTER + rf"[\s\-]*(?:calendar|working|business|consecutive|full|clear)?\s*{rx}\b", re.I) for u, rx in _TIME.items()}
_LABEL = {u: re.compile(rf"\(\s*(?:in\s+)?(?:no\.?\s+of\s+)?{rx}\s*\)\W{{0,3}}$", re.I) for u, rx in _TIME.items()}  # a form's label: 'Bid Validity (in Days) 180'
_ANY_UNIT = re.compile(_AFTER + r"[\s\-]*(?:%|per\s*cent|lakhs?|lacs?|crores?|hours?|hrs?|(?:calendar|working|business)?\s*(?:days?|weeks?|months?|years?|yrs?))(?![a-z])", re.I)
_PERIODS = {"hour": "hour", "day": "day", "week": "week", "fortnight": "fortnight", "month": "month", "quarter": "quarter", "year": "year|annum", "incident": "incident|instance|breach|occurrence|default|failure|violation"}
_PERIODIC = {"hourly": "hour", "daily": "day", "weekly": "week", "fortnightly": "fortnight", "monthly": "month", "quarterly": "quarter", "yearly": "year", "annually": "year"}
_PER = re.compile(r"(?:\b(?:per|each|every|a)\b|/)\s*(?:(?:completed|complete|full|calendar|such|additional|subsequent|day|month|quarter)\s+)?(" + "|".join(f"(?:{v})" for v in _PERIODS.values()) + r")s?\b|\b(" + "|".join(_PERIODIC) + r")\b", re.I)
_CAP = re.compile(r"\b(?:max(?:imum)?|cap(?:ped)?|ceiling|upper\s+limit|limit(?:ed)?|not\b[^%;]{0,30}?\b(?:exceed\w*|more\s+than)|up\s*to|restricted|subject\s+to|overall\s+(?:LDs?|penalt\w+|liquidated\s+damages|deductions?))\b[^%;]{0,90}$", re.I)
_CAP_AFTER = re.compile(_AFTER + r"(?:%|per\s*cent)\W{0,4}(?:max(?:imum)?|cap|ceiling)\b", re.I)


def _flat(text: str) -> str:
    return re.sub(r"(?<=\d),(?=\d)", "", re.sub(r"\s+", " ", text))


def numbers(text: str) -> list[tuple[float, int, int]]:
    """Every number of the words with its place: (value, start, end), in ``_flat`` text."""
    return [(float(m.group()), m.start(), m.end()) for m in re.finditer(r"(?<!\d)(?<!\d\.)\d+(?:\.\d+)?(?!\d|\.\d)", _flat(text))]


def _is_cap(flat: str, a: int, b: int) -> bool:
    return bool(_CAP.search(flat[max(0, a - 110):a]) or _CAP_AFTER.match(flat, b))


def _pct_at(flat: str, a: int, b: int, page: str) -> bool:
    if _PCT.match(flat, b) or _PCT_BEFORE.search(flat[max(0, a - 40):a]):
        return True
    # a table row: the sign stands in the heading of its column, and nothing else claims the number
    return bool(page and _PCT_HEAD.search(page) and not _ANY_UNIT.match(flat, b) and not _MONEY_BEFORE.search(flat[:a]))


def amount(value: float, unit: str | None, text: str, page: str = "", cap: bool | None = None) -> float | None:
    """The value when a number of the words carries it with this unit beside it. Rupees printed in lakh or crore come back in rupees. ``cap``: True, only
    a number the words call a maximum; False, only one they do not."""
    flat = _flat(text)
    for n, a, b in numbers(text):
        if cap is not None and _is_cap(flat, a, b) is not cap:
            continue
        if unit == "INR":
            large = _LARGE_AFTER.match(flat, b)
            whole = n * _LARGE[large.group(1).lower()] if large else n
            if (_MONEY_BEFORE.search(flat[:a]) or _MONEY_AFTER.match(flat, b) or large) and (abs(value - n) < 1e-9 or abs(value - whole) < 1e-6 * max(1, whole)):
                return whole
        elif abs(value - n) < 1e-9:
            if unit is None or unit == "%" and _pct_at(flat, a, b, page) or unit in _TIME_RX and (_TIME_RX[unit].match(flat, b) or _LABEL[unit].search(flat[:a]) or re.match(rf"\s*\(\s*{_TIME[unit]}\s*\)", flat[b:], re.I)):
                return n
    return None


def only(units: tuple[str, ...], text: str) -> tuple[float, str] | None:
    """The one figure of this kind the words show, with its unit; None when there is none or more than one ('5 % ... or 10 %')."""
    found = {(v, u) for n, _, _ in numbers(text) for u in units if (v := amount(n, u, text)) is not None}
    return found.pop() if len(found) == 1 else None


_LABELS = {  # what the label of a form line may name, for each subject
    "emd": r"EMD|earnest\s+money(?:\s+deposit)?|bid\s+security", "tender_fee": r"(?:tender|bid|rfp|process(?:ing)?|document)(?:\s+(?:document|submission|processing))?\s+fees?|cost\s+of\s+(?:tender|bid|rfp)(?:\s+document)?",
    "performance_security": r"e?PBG|performance\s+(?:bank\s+)?(?:guarantee|security)|security\s+deposit", "retention": r"retention(?:\s+money)?", "sla_uptime": r"uptime|availability", "payment_period": r"payment",
    "security_validity": r"(?:duration|validity)\s+of\s+(?:e?PBG|performance\s+(?:bank\s+)?(?:guarantee|security))|(?:e?PBG|performance\s+(?:bank\s+)?(?:guarantee|security))\s+(?:duration|validity)", "warranty": r"warranty",
    "support_period": r"AMC|ATS|annual\s+maintenance(?:\s+contract)?|support", "contract_period": r"contract|(?:period|duration)\s+of\s+(?:completion|contract|work)(?:\W+delivery)?", "bid_validity": r"(?:bid|offer|tender|proposal)(?:\s+offer)?\s+validity|validity\s+of\s+(?:bid|offer|tender|proposal)s?",
}
_FILLER = r"(?:\W|\b(?:period|amount|duration|required|percentage|payable|to|in|rs|inr|rupees|total|the)\b)*"
_LABEL_END = re.compile(r"(?:[\s.)]|/\s*-|%|only\b|\(?\s*(?:INR|days?|weeks?|months?|years?)\b)*$", re.I)


def form_line(text: str, topic: str) -> bool:
    """A label that names the subject itself, and its value: 'Bid Validity (in Days) 180', 'EMD: Rs. 10000/-'. Under any other label ('Defect
    rectification time: 7 days'), or in a sentence, the only figure may measure something else."""
    flat, last = _flat(text), numbers(text)[-1:]
    if not last or topic not in _LABELS or not _LABEL_END.match(flat, last[0][2]):
        return False
    label = re.sub(r"\([^()]*\)", " ", flat[:last[0][1]])
    return bool(re.fullmatch(rf"[^A-Za-z]*(?:the\s+|total\s+)?(?:{_LABELS[topic]}){_FILLER}", label, re.I))


def per_ok(per: str, value: float | None, text: str) -> bool:
    """The stretch of time the rate is counted in: the first one named after the number, else the last one before it."""
    flat = _flat(text)
    named = [(m.start(), next((k for k, v in _PERIODS.items() if m.group(1) and re.fullmatch(v, m.group(1), re.I)), None) or _PERIODIC.get((m.group(2) or "").lower())) for m in _PER.finditer(flat)]
    at = next((b for n, _, b in numbers(text) if value is not None and abs(n - value) < 1e-9), 0)
    if any(m.group(1) for m in _PER.finditer(flat)):  # '0.01% of the yearly contract value per month': 'yearly' names the base
        named = [(m.start(), k) for m, (_, k) in zip(_PER.finditer(flat), named) if m.group(1)]
    after = [k for p, k in named if p >= at - 1]
    before = [k for p, k in named if p < at - 1]
    return (after[0] if after else before[-1] if before else None) == per


def count_ok(value: float, thing: str, text: str) -> bool:
    """'26 branches', '23 (twenty three) rural branches', 'Number of branches: 26'."""
    flat, word = _flat(text), re.escape(re.sub(r"(?<=ch)es$|s$", "", thing.strip().lower()))
    return any(abs(n - value) < 1e-9 and (re.match(_AFTER + rf"(?:[a-z\-]+\s+){{0,3}}?{word}", flat[b:], re.I) or re.search(rf"{word}\w*\W+(?:\w+\W+){{0,2}}$", flat[max(0, a - 40):a], re.I))
               for n, a, b in numbers(text))


BASES = {"contract_value": r"contract|order|project|award|assignment|\bTCP\b|total\s+(?:cost|value)", "implementation_cost": r"implement\w*|development|one[\s-]*time|procurement", "delayed_part": r"delay\w*|unexecuted|undelivered|respective|pending|milestone",
         "monthly_payment": r"month\w*|\bMRC\b", "quarterly_payment": r"quarter\w*", "yearly_payment": r"year\w*|annual\w*|annum|\bA(?:MC|TS)\b", "estimated_value": r"estimat\w*|tender\s+value|\bECV\b", "bid_price": r"bid|quot\w*|tender\w*|offer\w*"}


def base_ok(base: str, text: str) -> bool:
    return base == "other" or bool(re.search(rf"\b(?:{BASES[base]})", text, re.I))


# ---------------------------------------------------------------- whom, or which of two, the words name

_MINISTRY = re.compile(r"\b(?:ministry|department|deptt?\.?|M/o|D/o)\s*(?:of|for)?\s*(?:micro\s*,?\s*small\s*(?:,|and|&)*\s*(?:and\s+)?medium\s+enterprises?|MSMEs?)\s*(?:\(\s*MSMEs?\s*\))?", re.I)
_MSME = re.compile(r"\bMSMEs?\b|\bmicro\s*,?\s*(?:and\s+|&\s*)?small\s*(?:,|and|&|/|or)+\s*(?:and\s+|&\s*)?medium\b|\budyam\b", re.I)
_MSE = re.compile(r"\bMSEs?\b|\bmicro\s*(?:,|and|&|/|or)\s*small\b(?!\s*(?:,|and|&|/|or)+\s*(?:and\s+)?medium)", re.I)
_NSIC = re.compile(r"\bNSIC\b|national\s+small\s+industries", re.I)
_NSIC_NEEDED = re.compile(r"\b(?:MSMEs?|MSEs?|small\s+scale|enterprises?|units?)\b[^.;]{0,40}\bregistered\s+(?:with|under)\s+(?:the\s+)?(?:NSIC|national\s+small\s+industries)\b(?!\s*(?:corporation\s*)?(?:\(\s*NSIC\s*\)\s*)?(?:/|\bor\b))", re.I)
_STARTUP = re.compile(r"\bstart[\s-]?ups?\b", re.I)
_ORDERS = re.compile(r"\b(?:as\s+per|under|permitted|accordance\s+with|extent)\b[^.;]{0,60}\b(?:orders?|G\.?O\.?s?|notifications?)\b", re.I)
_NONE = re.compile(r"exemption\s+allowed\s*:?\s*no\b|\bno\s+(?:\w+\s+){0,4}exempt\w*|\bnot\s+(?:be\s+)?(?:\w+\s+)?exempt\w*|\bexempt\w*[^.;]{0,60}\bnot\s+(?:be\s+)?(?:allowed|applicable|available|permitted|granted|given|considered|entertained)\b", re.I)


def exempted(text: str) -> set[str]:
    """The groups an exemption clause names."""
    if _NONE.search(text):  # 'No exemption is given to Medium enterprises' takes nothing from the sentence before it
        rest = " ".join(x for x in re.split(r"(?<=[.;])\s+", text) if not _NONE.search(x))
        return (exempted(rest) if re.search(r"\bexempt\w*|\bwaive\w*", rest, re.I) else set()) or {"none"}
    plain = _MINISTRY.sub(" ", text)
    out = {k for k, rx in (("MSE", _MSE), ("MSME", _MSME), ("NSIC", _NSIC), ("startup", _STARTUP), ("orders", _ORDERS)) if rx.search(plain)}
    if "NSIC" in out and _NSIC_NEEDED.search(plain):  # 'MSE registered with NSIC': the registration is needed, the size alone is not enough
        out -= {"MSE", "MSME"}
    return out


_TAXES = r"(?:GST|tax(?:es)?|duties|levies)\b"
_OUT = re.compile(rf"\+\s*(?:\d+(?:\.\d+)?\s*%\s*)?(?:applicable\s+)?{_TAXES}|\b(?:exclu\w*|except(?:ing)?|other\s+than|without|net\s+of|not\s+(?:be\s+)?inclu\w*|plus)\s+(?:(?!inclu)\w+\s+){{0,4}}?{_TAXES}|\b{_TAXES}[^\w.;]+(?:(?!inclu|no\b|not\b|nothing\b|without\b)\w+[^\w.;]+){{0,6}}?(?:extra|exclu\w*|additional\w*|separate\w*|reimburs\w*|at\s+actuals?)\b", re.I)
_IN = re.compile(rf"\binclu\w*\s+(?:\w+[\s,]+){{0,6}}?{_TAXES}|\b{_TAXES}[^\w.;]+(?:(?!no\b|not\b)\w+[^\w.;]+){{0,3}}?inclu\w*", re.I)


def tax_side(text: str) -> str | None:
    """'included' or 'excluded'; GST outside wins over 'all other taxes' inside; None when the words do not say."""
    out = [m.group() for m in _OUT.finditer(text)]
    inside = bool(_IN.search(_OUT.sub(" ", text)))
    if any("gst" in x.lower() for x in out) or out and not inside:
        return "excluded"
    return "included" if inside and not out else None


_CHOICE = {
    ("ip_ownership", "client_all"): r"software|source\s+code|system\b|application|solution|customi[sz]\w*|develop\w*|\bIPRs?\b|deliverables?\s+(?:under|of|produced|created)",  # the buyer's own data and papers are not the software
    ("ip_ownership", "client_custom"): r"custom\w*|develop\w*|bespoke|specific\w*|foreground|created",
    ("ip_ownership", "bidder"): r"\b(?:bidder|vendor|supplier|contractor|agency|provider|integrator|firm|company)\b",
    ("evaluated_part", "part"): r"\bonly\b|\bnot\b|exclud\w*|except|without",
    ("award_rule", "L1"): r"\bL\s*-?\s*1\b|lowest|least\s+cost",
    ("award_rule", "QCBS"): r"\bQCBS\b|quality|weight\w*|technical\s+score|combined|composite",
}
_EXCEPTIONS = re.compile(r"\bshall\s+not\s+apply\b|\bnot\s+limited\b|\buncapped\b|\bunlimited\b|\bwithout\s+(?:any\s+)?(?:cap|limit)\b|\bexcept\b|\bexcluding\b|\bsave\s+(?:in|for|as)\b|\bnotwithstanding\b|\bother\s+than\b", re.I)


def choices(topic: str, who: list[str], text: str) -> tuple[list[str], bool]:
    """(what the words carry of the model's choice, whether they disagree). Where they disagree nothing is left: a person reads the clause."""
    if topic == "emd_exemption":
        return (who, False) if who and set(who) == exempted(text) else ([], True)
    if topic == "tax_basis":
        return (who, False) if who == [tax_side(text)] else ([], True)
    if topic == "tender_fee":
        return (who, False) if who == [{"excluded": "extra"}.get(tax_side(text), tax_side(text))] else ([], True)
    if topic == "liability" and "unlimited" not in who and _EXCEPTIONS.search(text):
        return ["capped_with_exceptions"], False  # the careful side: a person reads which losses are meant
    kept = [w for w in who if (topic, w) not in _CHOICE or re.search(_CHOICE[topic, w], text, re.I)]
    return kept, kept != who


_HANGS = re.compile(r"\b(?:of|to|a|an|the|and|or|than|within|by|at|for|with|exceed|exceeding|maximum|minimum|per)$|[,(\-]$", re.I)


def cut_short(text: str, page: str) -> bool:
    """The page's sentence goes on after the copied words."""
    words = text.split()
    m = re.search(r"\s+".join(map(re.escape, words)), page, re.I) if words else None
    if m is None or words[-1][-1] in ".;:|":
        return False
    rest = page[m.end():]
    if _HANGS.search(" ".join(words)):
        return bool(rest.strip())
    line = rest.split("\n", 1)[0].strip()
    if line:  # on the same line anything but a full stop or a table's bar goes on
        return bool(re.match(r"[\w(,%₹/\-\u201c\"']", line))
    return bool(re.match(r"\s*(?:,|\(|%|/-|[a-z])", rest))
