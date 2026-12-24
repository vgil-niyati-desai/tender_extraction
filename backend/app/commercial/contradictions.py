"""Where the tender states one term in two ways: the same comparison as for the price rules (``financial.checks._two_ways``), over the terms that have
one value. DECISIONS 11: both versions are shown, and the row says that they contradict each other.

``conflict``  two values for the same thing, and nothing in the words tells them apart
``unclear``   two values, and the words do not settle whether both apply (only one of them names a part)
``pitfall``   a later corrigendum changed it, and governs

Nothing is said where the words themselves tell the two apart: warranty of hardware and of software, building and supporting, a guarantee on another
base, two rates in one sentence. Milestones and steps of service penalties are lists, never compared.
"""
# ruff: noqa: F401 (PITFALL is passed on with the other kinds)
from __future__ import annotations

import re
from typing import Any, Callable

from ..financial.checks import CONFLICT, PITFALL, UNCLEAR, _finding, _length, _months, _two_ways

_PER_WEEK = {"day": 7, "week": 1, "fortnight": 0.5, "month": 7 / 30}
_PARTS = {  # words that say of what the figure speaks; two clauses that name different ones speak of different things
    "hardware": r"hardware|equipment|servers?\b|devices?\b", "software": r"software|application|licen[cs]es?\b", "build": r"implement(?:ation|ing|ed)?\b(?!\s+cost)|develop(?:ment|ing|ed)?\b(?!\s+cost)|build|deliver\w*|commission\w*|deploy\w*",
    "support": r"support|mainten\w*|O\s*&\s*M\b|operation\w*|\bAMC\b|\bATS\b", "extension": r"exten(?:d|ded|sion)\b|renew\w*", "processing": r"processing|portal|e-?service|transaction\s+fee",
    "document": r"document|tender\s+(?:fee|cost)|cost\s+of\s+(?:tender|bid|rfp)", "claim": r"claim\s+period", "critical": r"critical|severity\s*-?\s*1|\bP1\b|\bS1\b", "minor": r"minor|medium|low\b|severity\s*-?\s*[34]",
    "network": r"network|link|bandwidth|connectivity", "datacentre": r"data\s*-?\s*cent(?:re|er)|\bDC\b|\bDR\b", "helpdesk": r"help\s*-?\s*desk", "lot": r"\b(?:lot|package|schedule)\s*[-:]?\s*(?:\d+|[A-Z])\b",
    "final": r"\b(?:final|last|balance)\b", "first": r"\b(?:first|initial)\b", "after": r"thereafter|subsequent|beyond|\b\d+(?:st|nd|rd|th)\s+year", "srs": r"\bSRS\b|requirement\s+(?:spec|study)\w*", "golive": r"go\s*-?\s*live", "uat": r"\bUAT\b|acceptance\s+test\w*|defects?\b", "levies": r"statutory|\btax(?:es)?\b|\blevies\b|\bGST\b",
}
_PART_RX = {k: re.compile(v, re.I) for k, v in _PARTS.items()}
_THINGS, _STEPS = ("lot", "hardware", "software", "support", "build"), ("first", "final", "after")
_TELLS = {  # which of these words mean another thing for a subject; 'as per tender document' or 'without GST' says nothing about a guarantee
    "tender_fee": ("processing", "document", "levies", "lot"), "performance_security": ("lot", "hardware", "software", "support"), "security_validity": ("lot", "support", "claim"), "retention": (*_THINGS, *_STEPS), "advance_payment": _THINGS,
    "payment_period": (*_THINGS, *_STEPS), "delay_damages": (*_THINGS, *_STEPS, "srs", "golive", "uat"), "sla_uptime": (*_THINGS, "network", "datacentre", "helpdesk", "critical", "minor"), "sla_penalty": (*_THINGS, "network", "datacentre", "helpdesk", "critical", "minor"),
    "warranty": ("lot", "hardware", "software", "network", "datacentre"), "support_period": ("lot", "hardware", "software", "helpdesk", "extension"), "contract_period": (*_THINGS, "extension"), "extension": ("lot",), "firm_price": ("lot", "extension", "support", "after"),
}  # every other subject: only the lot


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


def _uptime(r):
    v = _pct(r)
    return v if v is not None and v >= 50 and not re.search(r"\bdown\s*-?\s*time\b", r.get("text") or "", re.I) else None  # 0.2 % downtime is no other uptime


_DEADLINE = re.compile(r"\bwithin\b|\bdeploy\w*|\bprovisioning\b|\bdeliver\w*|\bcomplet\w*|\bmade\s+operational\b", re.I)


def _whole_contract(r):
    return None if _DEADLINE.search(r.get("text") or "") and (_months(r) or 99) < 24 else _months(r)  # 'live within four months' is a deadline


def _fault_notice(r):
    return None if re.search(r"force\s+majeure|\bFM\b", r.get("text") or "", re.I) else _months(r)


def _group(r):
    who = [w for w in r.get("who") or [] if w != "orders"]
    return tuple(sorted(who)) or None


def _one(*allowed: str) -> Callable[[dict], str | None]:
    return lambda r: next(iter(w)) if len(w := set(r.get("who") or []) & set(allowed)) == 1 and len(r["who"]) == 1 else None


_NO_RISE = re.compile(r"\b(?:no|not|without|nor)\b[^.;]{0,60}\b(?:escalat\w*|increase\w*|revis\w*|variation|enhance\w*)|\b(?:escalat\w*|increase\w*|revision|variation)\b[^.;]{0,40}\bnot\b", re.I)
_FIRM = re.compile(r"\b(?:firm|fixed|locked|remain\s+(?:unchanged|constant))\b", re.I)
_RISE = re.compile(r"\b(?:escalat\w*|increment\w*|increase\w*|enhance\w*|price\s+variation)\b", re.I)
_LEVY = re.compile(r"\b(?:increase|decrease|variation|change)\w*\s+(?:in|of)\s+(?:the\s+)?(?:any\s+)?(?:statutory|tax\w*|GST|lev\w+|duties)", re.I)


def firm_side(r: dict[str, Any]) -> str | None:
    """Prices firm, or allowed to rise. Both in one clause ('firm for five years, then 5 %') is one rule, not two."""
    text = _LEVY.sub(" ", r.get("text") or "")
    firm, rest = bool(_FIRM.search(text) or _NO_RISE.search(text)), _NO_RISE.sub(" ", text)
    rise = bool(_RISE.search(rest))
    return None if firm == rise else "firm" if firm else "rise"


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
    ("performance_security", "rate", _pct, _p, 0.001, "base"), ("performance_security", "amount", _rupees, _rs, 0.001, None), ("security_timing", "period", _months, _length, 0.02, None), ("security_validity", "period", _months, _length, 0.02, None),
    ("retention", "rate", _pct, _p, 0.001, "base"), ("payment_period", "period", _months, _length, 0.02, None), ("advance_payment", "who", _one("allowed", "not_allowed"), _named({"allowed": "an advance is paid", "not_allowed": "no advance"}), 0, None),
    ("advance_payment", "rate", _pct, _p, 0.001, None), ("delay_damages", "rate", _rate, lambda v: f"{v:g} % a week", 0.02, "base"), ("delay_damages", "amount", _rate_rupees, lambda v: f"{_rs(v)} a week", 0.02, None),
    ("delay_damages", "cap", lambda r: r.get("cap"), lambda v: f"at most {v:g} %", 0.001, "cap_base"), ("sla_uptime", "rate", _uptime, _p, 0, None), ("sla_penalty", "cap", lambda r: r.get("cap"), lambda v: f"at most {v:g} %", 0.001, "cap_base"),
    ("warranty", "period", _months, _length, 0.02, None), ("support_period", "period", _months, _length, 0.02, None), ("contract_period", "period", _whole_contract, _length, 0.02, None), ("extension", "period", _months, _length, 0.02, None), ("extension", "who", _extended, _named({"yes": "it may be extended", "no": "it is not extended"}), 0, None),
    ("liability", "rate", _pct, _p, 0.001, "base"), ("liability", "who", _one("unlimited", "capped"), _named({"unlimited": "no limit", "capped": "a limit"}), 0, None),
    ("termination_convenience", "period", _months, _length, 0.02, None), ("termination_default", "period", _fault_notice, _length, 0.02, None), ("ip_ownership", "who", lambda r: "all" if "client_all" in (r.get("who") or []) else "part" if r.get("who") else None, _named({"all": "the buyer owns everything", "part": "the bidder keeps its own software"}), 0, None),
    ("arbitration", "who", _one("client", "mutual"), _named({"client": "the buyer names the arbitrator", "mutual": "both sides name the arbitrator"}), 0, None))
RULES = (("firm_price", "who", firm_side, _named({"firm": "prices are firm", "rise": "prices may rise"}), 0, None), ("blank_price", "who", _blank, _named({"zero": "an empty price means free", "rejected": "an empty price means rejection"}), 0, None),
         ("evaluated_part", "who", _one("all", "part"), _named({"all": "all prices count", "part": "only a part of the prices counts"}), 0, None))


def parts(r: dict[str, Any]) -> frozenset[str]:
    return frozenset(k for k in _TELLS.get(r.get("topic"), ("lot",)) if _PART_RX[k].search(r.get("text") or ""))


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
    x, y = parts(a), parts(b)
    if x and y and not x & y:
        return None
    return CONFLICT if x == y else UNCLEAR


def compare(rows: list[dict[str, Any]], plan=TERMS) -> list[dict[str, Any]]:
    out = []
    for topic, side, value, say, share, base in plan:
        have = [r for r in rows if r.get("topic") == topic and value(r) is not None]
        kinds = {CONFLICT: [], UNCLEAR: []}
        for n, a in enumerate(have):
            for b in have[n + 1:]:
                if _close(value(a), value(b), share) or not (k := _pair(a, b, base)):
                    continue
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

