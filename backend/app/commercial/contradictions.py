"""Where the tender states one term in two ways: the same comparison as for the price rules (``financial.checks._two_ways``), over the terms that have
one value. DECISIONS 11: both versions are shown, and the row says that they contradict each other.

``conflict``  two values for the same thing, and nothing in the words tells them apart
``unclear``   two values, and the words do not settle whether both apply (only one of them names a part)
``pitfall``   a later corrigendum changed it, and governs

Nothing is said only where both clauses name their own, different thing right before the figure ('Backup services 98 %', 'Database services 99.5 %'),
where the figure is of another kind (a deadline, a notice, a guarantee's length), on another base, or where two rates stand in one sentence. A word
anywhere else in a clause may turn a contradiction into 'check whether both apply', never into silence. Milestones and steps of service penalties are
lists, never compared.
"""
# ruff: noqa: F401 (PITFALL is passed on with the other kinds)
from __future__ import annotations

import re
from typing import Any, Callable

from ..financial.checks import CONFLICT, PITFALL, UNCLEAR, _finding, _length, _months, _two_ways
from ..rubric.term_words import _flat, amount, numbers

_PER_WEEK = {"day": 7, "week": 1, "fortnight": 0.5, "month": 7 / 30}
_PARTS = {  # words that say of what the figure speaks; two clauses that name different ones speak of different things
    "hardware": r"hardware|equipment|servers?\b|devices?\b", "software": r"software|application|licen[cs]es?\b", "build": r"execution|implement(?:ation|ing|ed)?\b(?!\s+cost)|develop(?:ment|ing|ed)?\b(?!\s+cost)|build|deliver\w*|commission(?:ing|ed)?\b|deploy\w*",
    "support": r"support|mainten\w*|O\s*&\s*M\b|operation\w*|\bAMC\b|\bATS\b", "extension": r"exten(?:d|ded|sion)\b|renew\w*", "processing": r"processing|portal|e-?service|transaction\s+fee",
    "document": r"document|tender\s+(?:fee|cost)|cost\s+of\s+(?:tender|bid|rfp)", "claim": r"claim\s+period", "critical": r"critical|severity\s*-?\s*1|\bP1\b|\bS1\b", "minor": r"minor|medium|low\b|severity\s*-?\s*[34]",
    "network": r"network|link|bandwidth|connectivity", "datacentre": r"data\s*-?\s*cent(?:re|er)|\bDC\b|\bDR\b", "helpdesk": r"help\s*-?\s*desk", "lot": r"\b(?:lot|package|schedule)\s*[-:]?\s*(?:\d+|[A-Z])\b", "stabilisation": r"stabili[sz]\w*", "onsite": r"on\s*-?\s*site", "past_warranty": r"\b(?:after|expiry|addition|following|beyond|post)\b[^.;]{0,40}\bwarranty",
    "database": r"data\s*-?\s*base", "backup": r"back\s*-?\s*up", "security": r"\bsecurity\s+(?:services?|solution|operations?|incident)|\bWAF\b|firewall", "storage": r"storage", "amc": r"\bAMC\b|\bATS\b|O\s*&\s*M\b|mainten\w*", "whole": r"contract|agreement|tender\b|project\b(?!\s+(?:execution|implementation|development))",
    "final": r"\b(?:final|last|balance)\b", "first": r"\b(?:first|initial)\b", "after": r"thereafter|subsequent|beyond|\b\d+(?:st|nd|rd|th)\s+year", "srs": r"\bSRS\b|requirement\s+(?:spec|study)\w*", "golive": r"go\s*-?\s*live", "uat": r"\bUAT\b|acceptance\s+test\w*|defects?\b", "levies": r"statutory|\btax(?:es)?\b|\blevies\b|\bGST\b",
}
_PART_RX = {k: re.compile(v, re.I) for k, v in _PARTS.items()}
_THINGS, _STEPS = ("lot", "hardware", "software", "support", "build"), ("first", "final", "after")
_TELLS = {  # which of these words mean another thing for a subject; 'as per tender document' or 'without GST' says nothing about a guarantee
    "tender_fee": ("processing", "document", "levies", "lot"), "performance_security": ("lot", "hardware", "software", "support"), "security_validity": ("lot", "support", "claim"), "retention": (*_THINGS, *_STEPS), "advance_payment": _THINGS,
    "payment_period": (*_THINGS, *_STEPS), "delay_damages": (*_THINGS, *_STEPS, "srs", "golive", "uat"), "sla_uptime": (*_THINGS, "network", "datacentre", "helpdesk", "critical", "minor", "database", "backup", "security", "storage"), "sla_penalty": (*_THINGS, "network", "datacentre", "helpdesk", "critical", "minor"),
    "warranty": ("lot", "hardware", "software", "network", "datacentre"), "support_period": ("lot", "hardware", "software", "helpdesk", "extension", "stabilisation", "onsite", "past_warranty", "amc"), "contract_period": (*_THINGS, "extension", "whole"), "extension": ("lot",), "firm_price": ("lot", "extension", "support", "after"),
}  # every other subject: only the lot
_PHASE = re.compile(r"^\W*phase\s*[-:]?\s*(\d+|[IVX]+)\b", re.I)


def _pct(r):
    return r["number"] if r.get("unit") == "%" and r.get("number") is not None else None


def _rupees(r):
    return r["number"] if r.get("unit") == "INR" and r.get("number") is not None else None


def _rate(r):
    k = _PER_WEEK.get(r.get("per") or "")
    return round(r["number"] * k, 4) if _pct(r) is not None and k else None


def _rate_rupees(r):
    k = _PER_WEEK.get(r.get("per") or "")
    return round(r["number"] * k, 2) if _rupees(r) is not None and k else None


_STOP = re.compile(r"(?<!\bi\.e)(?<!\be\.g)(?<!\bRs)(?<!\bNo)[.;](?:\s+|$)", re.I)


def _around(r: dict[str, Any]) -> tuple[str, str]:
    """The words of the figure's own sentence before it, and those right after it; both empty when it does not stand in the words."""
    flat, value = _flat(r.get("text") or ""), r.get("number")
    for n, a, b in numbers(flat):
        if value is not None and any(abs(n * k - value) < 1e-6 * max(1, value) for k in (1, 1e5, 1e7)):
            return _STOP.split(flat[:a])[-1], _STOP.split(flat[b:])[0]
    return "", ""


def _unless(before: str = "", after: str = "", value: Callable = _months) -> Callable:
    """The value, unless the words right before or right after the figure say that it is of another kind."""
    x, y = (re.compile(p, re.I) if p else None for p in (before, after))

    def read(r):
        left, right = _around(r)
        return None if x and x.search(left) or y and y.match(right) else value(r)

    return read


def _full(r):
    v = _pct(r)
    return v if v is not None and v >= 50 else None  # 0.2 % downtime is no other uptime


_uptime = _unless(after=r"\s*%\s*(?:of\s+)?(?:the\s+|all\s+)?(?:calls|tickets|incidents)\b", value=_full)
_NOTICE = r"\s*(?:\([^)]*\)\s*)?\)?\s*(?:calendar\s+|working\s+)?(?:days|weeks|months)\W{0,2}\s*(?:(?:prior|advance|written)\s+){0,2}notice\b"
_WITHIN = re.compile(r"\bwithin\s+(?:an?\s+|the\s+)?(?:maximum\s+)?(?:period\s+of\s+)?(?:\w+\s*\(\s*)?$", re.I)
_unmistaken = _unless(before=r"\bguarantee\b|\bP?BG\b|\bsecurity\s+deposit\b|\bstart(?:ing|s)?\b|\bcommenc\w*")


def _whole_contract(r):
    """'live within four months' is a deadline, 'seven days after signing' a start, and a guarantee has its own length."""
    long = _unmistaken(r)
    return None if long is not None and long < 24 and _WITHIN.search(_around(r)[0]) else long


_BIDDERS = r"(?:the\s+)?(?:selected\s+|successful\s+)?(?:bidder|agency|vendor|supplier|contractor|(?:system\s+)?integrator|service\s+provider|company|firm)\b"
_KEEPS = re.compile(rf"\b(?:remains?|vests?|vested|belongs?|retained|property)\b[^.;]{{0,40}}?\b(?:with|in|to|of)\s+{_BIDDERS}|{_BIDDERS}\s+(?:shall\s+|will\s+)?(?:retains?|keeps?|owns?)\b|\bonly\b[^.;]{{0,40}}\b(?:custom|develop)", re.I)
_OLD_WORK = re.compile(r"\bbackground\b|pre\s*-?\s*existing|third\s*-?\s*party\s+(?:software|tools|products)", re.I)
_NO_SOFTWARE = re.compile(r"\binfring\w*|\bconfidential\b", re.I)
_SOFTWARE = re.compile(r"\b(?:software|source\s+code|applications?|system|solution)\b", re.I)
_DENIES = re.compile(r"\b(?:no|not|nothing|none|neither|never|nor)\b", re.I)
_MADE_FOR_IT = re.compile(r"\b(?:developed|develop(?:ing)|custom\w*|bespoke|created|prepared|produced|written)\b", re.I)


def _sentences(text: str) -> list[str]:
    return [x for x in _STOP.split(text) if x.strip()]


def _kept(r: dict[str, Any]) -> list[str]:
    """The sentences that leave software with the bidder."""
    return [x for x in _sentences(r.get("text") or "") if (m := _KEEPS.search(x)) and not _DENIES.search(x[:m.end()]) and not _OLD_WORK.search(x)]


def owner(r: dict[str, Any]) -> str | None:
    """'part': the bidder keeps the software or a part of it; 'all': the buyer owns the whole; 'made': the buyer owns what is made for it. The bidder's
    older tools under a licence stand beside either; a sentence about confidential papers or infringement says nothing about the software."""
    who, text = r.get("who") or [], r.get("text") or ""
    text = ". ".join(x for x in _sentences(text) if not _NO_SOFTWARE.search(x) or _SOFTWARE.search(x) and not re.search(r"\binfring", x, re.I))
    if not who or not text:
        return None
    if _kept({"text": text}) or "bidder" in who and not _OLD_WORK.search(text) and not (_KEEPS.search(text) and _DENIES.search(text)):
        return "part"
    if "client_all" in who and not _MADE_FOR_IT.search(text):
        return "all"
    return "made" if {"client_all", "client_custom"} & set(who) else None


def _same_software(part: dict, made: dict) -> bool:
    """The bidder keeps the very work the buyer is given: what is developed or customised, not its own product."""
    return any(_MADE_FOR_IT.search(x) and not re.search(r"\bonly\b|\b(?:own|base|core|standard)\b", x, re.I) for x in _kept(part))


def _group(r):
    who = [w for w in r.get("who") or [] if w != "orders"]
    return tuple(sorted(who)) or None


def _one(*allowed: str) -> Callable[[dict], str | None]:
    return lambda r: next(iter(w)) if len(w := set(r.get("who") or []) & set(allowed)) == 1 and len(r["who"]) == 1 else None


_NO_RISE = re.compile(r"\b(?:no|not|without|nor)\b[^.;]{0,60}\b(?:escalat\w*|increase\w*|revis\w*|variation|enhance\w*|change\w*)|\b(?:escalat\w*|increase\w*|revision|variation)\b[^.;]{0,40}\bnot\b", re.I)
_FIRM = re.compile(r"\b(?:firm|fixed|locked|remain\s+(?:unchanged|constant))\b", re.I)
_RISE = re.compile(r"\b(?:escalat\w*|increment\w*|increase\w*|enhance\w*|price\s+variation)\b", re.I)
_LEVY = re.compile(r"\b(?:increase|decrease|variation|change)\w*\s+(?:in|of)\s+(?:the\s+)?(?:any\s+)?(?:rates?\s+of\s+)?(?:statutory|(?:indirect\s+)?tax\w*|GST|lev\w+|dut(?:y|ies)|custom\w*|excise)", re.I)
_LATER = re.compile(r"\b(\d+)(?:st|nd|rd|th)\s+year", re.I)
_YEARS = re.compile(r"\b(\d+)\s*\)?\s*(?:\([^)]*\)\s*)?-?\s*years?\b", re.I)


def firm_side(r: dict[str, Any]) -> str | None:
    """Prices firm, or allowed to rise. Both in one clause ('firm for five years, then 5 %') is one rule, not two. A tax that changes, and a bid that is
    rejected for its variation clause, allow no rise."""
    firm = rise = False
    for x in _sentences(r.get("text") or ""):
        if _RISE.search(x) and re.search(r"\breject\w*", x, re.I):
            continue
        levy, bare = _LEVY.search(x), _LEVY.sub(" ", x)
        up = _RISE.search(_NO_RISE.sub(" ", bare))
        firm |= bool(_FIRM.search(bare) or _NO_RISE.search(bare))
        rise |= bool(up) and not (levy and levy.start() < x.find(up.group()) and "%" not in x)  # 'if a levy changes, the price is increased'
    return None if firm == rise else "firm" if firm else "rise"


def _firm_until(a: dict, b: dict) -> bool | None:
    """Firm for five years against a rise from the 6th year on: one plan (True); from the 2nd: a contradiction (False). None: not said."""
    firm, rise = (a, b) if firm_side(a) == "firm" else (b, a)
    years, later = _YEARS.search(firm.get("text") or ""), _LATER.search(rise.get("text") or "")
    return int(later.group(1)) > int(years.group(1)) if years and later else None


def _blank(r: dict[str, Any]) -> str | None:
    text = r.get("text") or ""
    zero, out = bool(re.search(r"\b(?:zero|nil|no|free)\s+(?:of\s+)?cost|\bfree\b|\bzero\b", text, re.I)), bool(re.search(r"\breject\w*|disqualif\w*|non-?\s?responsive|not\s+be\s+(?:considered|accepted)", text, re.I))
    return None if zero == out else "zero" if zero else "rejected"


def _extended(r: dict[str, Any]) -> str:
    return "no" if re.search(r"\bnot\s+(?:be\s+)?(?:extend\w*|renew\w*)|\bno\s+(?:\w+\s+)?(?:extension|renewal)\b(?!\s+beyond)", r.get("text") or "", re.I) else "yes"


def _p(v):
    return f"{v:g} %"


def _rs(v):
    return f"Rs {v:,.0f}"


def _named(words: dict[str, str]) -> Callable[[Any], str]:
    return lambda v: words.get(v, str(v))


# topic, side of it, value, how it is said, share by which two values may differ and still be one, field of the base it is counted on
TERMS: tuple[tuple[str, str, Callable, Callable, float, str | None], ...] = (
    ("emd", "amount", _rupees, _rs, 0.001, None), ("tender_fee", "amount", _rupees, _rs, 0.001, None), ("tender_fee", "gst", _one("included", "extra"), _named({"included": "GST is inside the fee", "extra": "GST is extra"}), 0, None),
    ("emd_exemption", "who", _group, lambda v: "no exemption" if v == ("none",) else "exempt: " + ", ".join(v), 0, None),
    ("performance_security", "rate", _pct, _p, 0.001, "base"), ("performance_security", "amount", _rupees, _rs, 0.001, None), ("security_timing", "period", _unless(r"\bin\s+(?:the\s+)?(?:event|case)\s+of\b[^.;]*\bamendment"), _length, 0.02, None), ("security_validity", "period", _months, _length, 0.02, None),
    ("retention", "rate", _pct, _p, 0.001, "base"), ("payment_period", "period", _months, _length, 0.02, None), ("advance_payment", "who", _one("allowed", "not_allowed"), _named({"allowed": "an advance is paid", "not_allowed": "no advance"}), 0, None),
    ("advance_payment", "rate", _pct, _p, 0.001, None), ("delay_damages", "rate", _rate, lambda v: f"{v:g} % a week", 0.02, "base"), ("delay_damages", "amount", _rate_rupees, lambda v: f"{_rs(v)} a week", 0.02, None),
    ("delay_damages", "cap", lambda r: r.get("cap"), lambda v: f"at most {v:g} %", 0.001, "cap_base"), ("sla_uptime", "rate", _uptime, _p, 0, None), ("sla_penalty", "cap", lambda r: r.get("cap"), lambda v: f"at most {v:g} %", 0.001, "cap_base"),
    ("warranty", "period", _months, _length, 0.02, None), ("support_period", "period", _months, _length, 0.02, None), ("contract_period", "period", _whole_contract, _length, 0.02, None), ("extension", "period", _unless(r"\bnotice\s+of\s*$", _NOTICE), _length, 0.02, None), ("extension", "who", _extended, _named({"yes": "it may be extended", "no": "it is not extended"}), 0, None),
    ("liability", "rate", _pct, _p, 0.001, "base"), ("liability", "who", _one("unlimited", "capped"), _named({"unlimited": "no limit", "capped": "a limit"}), 0, None),
    ("termination_convenience", "period", _months, _length, 0.02, None), ("termination_default", "period", _unless(r"(?:force\s+majeure|\bFM\b|\bsuspen\w+).*\b(?:exceed\w*|more\s+than|beyond|longer\s+than)\b"), _length, 0.02, None), ("ip_ownership", "who", owner, _named({"all": "the buyer owns everything", "made": "the buyer owns what is made for it", "part": "the bidder keeps software"}), 0, None),
    ("arbitration", "who", _one("client", "mutual"), _named({"client": "the buyer names the arbitrator", "mutual": "both sides name the arbitrator"}), 0, None))
RULES = (("firm_price", "who", firm_side, _named({"firm": "prices are firm", "rise": "prices may rise"}), 0, None), ("blank_price", "who", _blank, _named({"zero": "an empty price means free", "rejected": "an empty price means rejection"}), 0, None),
         ("evaluated_part", "who", _one("all", "part"), _named({"all": "all prices count", "part": "only a part of the prices counts"}), 0, None))


def _things(topic: str, text: str) -> frozenset[str]:
    return frozenset(k for k in _TELLS.get(topic, ("lot",)) if _PART_RX[k].search(text))


def parts(r: dict[str, Any]) -> frozenset[str]:
    return _things(r.get("topic"), r.get("text") or "")


_INCLUDING = re.compile(r"\b(?:includ\w*|incl\.?|along\s+with|as\s+well\s+as)\b.*?(?=\b(?:shall|will|must|is|are|of|for)\b|$)", re.I)


def _own(r: dict[str, Any]) -> frozenset[str]:
    """What the figure measures: the things named before it in its own sentence ('Backup services 98 %')."""
    found = _things(r.get("topic"), _INCLUDING.sub(" ", _around(r)[0]))
    if "golive" in found:
        found |= {"build"}  # going live ends the building: not another thing
    return found | {f"phase {m.group(1).upper()}" for m in _PHASE.finditer(r.get("text") or "") if r.get("topic") == "contract_period"}


def _shows(text: str, months: float | None) -> bool:
    """The words show this length too, in any unit: '36 months' for three years."""
    return any(amount(n, unit, text) is not None and _close(_months({"number": n, "unit": unit}), months, 0.02) for n, _, _ in numbers(text) for unit in ("days", "weeks", "months", "years"))


def _apart(a: dict, b: dict) -> bool:
    """Both name their own, different thing as what the figure measures; or both print both lengths ('24 weeks to build and 36 months to run')."""
    x, y = _own(a), _own(b)
    phases = [{k for k in o if k.startswith("phase")} for o in (x, y)]
    if all(phases):
        return phases[0] != phases[1]
    return bool(x and y and not x & y) or a["topic"] == "contract_period" and all(_shows(p["text"], _months(q)) for p, q in ((a, b), (b, a)))


def _place(r):
    return r.get("file"), r.get("page")


def _close(a, b, share) -> bool:
    return a == b or bool(share) and abs(a - b) <= share * max(abs(a), abs(b))


def _pair(a: dict, b: dict, base: str | None) -> str | None:
    """How two rows with different values stand to each other: conflict, unclear, or None when the words tell them apart."""
    if a.get("text") == b.get("text") and _place(a) == _place(b):
        return None  # one sentence, two steps: 0.5 % for three weeks, then 1 %
    if base and a.get(base) and b.get(base) and a[base] != b[base]:
        return None
    if a.get("topic") == "firm_price" and (one_plan := _firm_until(a, b)) is not None:
        return None if one_plan else CONFLICT
    if _apart(a, b):
        return None
    return CONFLICT if parts(a) == parts(b) and not (a.get("by_code") or b.get("by_code")) else UNCLEAR


def compare(rows: list[dict[str, Any]], plan=TERMS) -> list[dict[str, Any]]:
    out = []
    for topic, side, value, say, share, base in plan:
        have = [r for r in rows if r.get("topic") == topic and value(r) is not None]
        kinds = {CONFLICT: [], UNCLEAR: []}
        for n, a in enumerate(have):
            for b in have[n + 1:]:
                if _close(value(a), value(b), share) or not (k := _pair(a, b, base)):
                    continue
                if topic == "ip_ownership" and "made" in (value(a), value(b)):
                    if "part" not in (value(a), value(b)):
                        continue
                    k = CONFLICT if _same_software(*((a, b) if value(a) == "part" else (b, a))) else UNCLEAR  # it may keep its product and hand over what it adds
                if side == "who" and isinstance(value(a), tuple) and "none" not in value(a) + value(b) and (set(value(a)) <= set(value(b)) or set(value(b)) <= set(value(a))):
                    k = UNCLEAR  # one passage names a group more: it may only be the fuller list
                kinds[k] += [r for r in (a, b) if r not in kinds[k]]
        clash = [r for r in have if r in kinds[CONFLICT]]
        if clash:
            out += [{**f, "side": side} for f in _two_ways(clash, topic, value, say, close=share)]
        rest = [r for r in have if r in kinds[UNCLEAR]]
        if rest and not all(r in clash for r in rest):
            said = "; ".join(dict.fromkeys(say(value(r)) for r in rest))
            out.append(_finding(UNCLEAR, topic, f"Two figures: {said}. Check whether both apply.", rest, side=side))
    return out


def on_rows(found: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """{row id: {kind, rows it stands against}} for contradictions and open questions; a contradiction outweighs."""
    out: dict[str, dict[str, Any]] = {}
    for f in sorted((f for f in found if f["kind"] in (CONFLICT, UNCLEAR)), key=lambda f: f["kind"] != CONFLICT):
        for i in f["rows"]:
            if len(f["rows"]) > 1:
                out.setdefault(i, {"kind": f["kind"], "rows": [x for x in f["rows"] if x != i]})
    return out

