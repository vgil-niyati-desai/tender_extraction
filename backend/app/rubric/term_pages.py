"""Pages that print a subject's own words with a figure or a choice beside them and gave no row of it: 'p. 37 speaks of a warranty: read it'.

A hint for a person, worked out without a model. It never fills in a value and never makes a tender incomplete."""
from __future__ import annotations

import re
from typing import Any

_N = r"(?:\d+(?:\.\d+)?|one|two|three|four|five|six|seven|ten|twelve|twenty|thirty)\s*\)?\s*(?:\([^)]{1,20}\)\s*)?"
_PCT, _DAYS, _LONG, _RS = _N + r"(?:%|per\s*cent)", _N + r"(?:calendar\s+|working\s+)?(?:days|weeks|months)\b", _N + r"-?\s*(?:months?|years?)\b", r"(?:Rs\.?|INR|₹)\s*\d"
_PBG = r"(?:performance\s+(?:bank\s+)?(?:guarantee|security)|\bPBG\b|security\s+deposit)"
_GAP = r"[^.;]{0,%d}?"


def _g(n: int) -> str:
    return _GAP % n


SUBJECTS: tuple[tuple[str, str, tuple[str, ...], str], ...] = (  # block, subject, rows that answer it, words that ask for one
    ("commercial_terms", "emd", ("emd", "emd_exemption", "tender_fee"), rf"(?:\bEMD\b|earnest\s+money){_g(60)}{_RS}"),
    ("commercial_terms", "performance_security", ("performance_security", "security_timing", "security_validity"), rf"{_PBG}{_g(80)}{_PCT}|{_PCT}{_g(60)}{_PBG}"),
    ("commercial_terms", "delay_damages", ("delay_damages", "sla_penalty"), rf"(?:liquidated\s+damages|\bLDs?\b|penalty\s+for\s+delay){_g(120)}{_PCT}"),
    ("commercial_terms", "sla_uptime", ("sla_uptime", "sla_penalty"), rf"\b(?:up\s*-?\s*time|availability){_g(50)}\b9\d(?:\.\d+)?\s*%|\b9\d(?:\.\d+)?\s*%\s*(?:up\s*-?\s*time|availability)"),
    ("commercial_terms", "payment_period", ("payment_period", "payment_milestone"), rf"\b(?:payments?|invoices?|bills?)\b{_g(80)}\b(?:paid|released|made|payable)\b{_g(30)}\bwithin\s+{_DAYS}"),
    ("commercial_terms", "warranty", ("warranty", "support_period"), rf"\bwarranty\b{_g(50)}{_LONG}|{_LONG}{_g(30)}\bwarranty\b"),
    ("commercial_terms", "support_period", ("support_period", "warranty", "contract_period"), rf"(?:\bAMC\b|\bATS\b|O\s*&\s*M\b|annual\s+maintenance){_g(40)}{_LONG}"),
    ("commercial_terms", "contract_period", ("contract_period", "extension", "support_period"), rf"\b(?:contract|agreement|project)\s+(?:period|duration|term)\b{_g(40)}{_LONG}"),
    ("commercial_terms", "liability", ("liability",), r"\bliability\b(?!\s+of\s+(?:the\s+)?bank\s+under\s+this)[^.;]{0,80}\b(?:(?<!\bnot\s)limited\s+to|not\s+exceed|unlimited|capped)\b"),
    ("commercial_terms", "termination", ("termination_convenience", "termination_default"), rf"\bterminat(?:e|ion)\b{_g(100)}(?:notice{_g(20)}{_DAYS}|{_DAYS}{_g(20)}notice)"),
    ("commercial_terms", "ip_ownership", ("ip_ownership", "source_code"), r"\b(?:IPRs?|intellectual\s+property(?:\s+rights?)?|source\s+code|copyright)\b[^.;]{0,100}\b(?:vests?\s+(?:with|in)|remains?\s+(?:with|the\s+property)|belongs?\s+to|property\s+of|owned\s+by)\b"),
    ("price_rules", "bid_validity", ("bid_validity",), rf"\b(?:bids?|proposals?|offers?|quotations?)\b{_g(40)}\bvalid(?:ity)?\b{_g(40)}{_DAYS}"),
    ("price_rules", "firm_price", ("firm_price", "bid_validity"), r"\b(?:prices?|rates?)\b[^.;]{0,50}\b(?:remain|be|are)\s+(?:firm|fixed)\b"),
)
_RX = [(block, subject, rows, re.compile(rx, re.I)) for block, subject, rows, rx in SUBJECTS]


def missed(pages: list[dict[str, Any]], blocks: dict[str, list[dict[str, Any]]], not_read: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """{block: [{topic, file, page, words}]}, once per subject and page. A page nobody read is named elsewhere."""
    have = {(r.get("topic"), r["file"], r["page"]) for rows in blocks.values() for r in rows}
    unread = {(p["file"], p["page"]) for p in not_read}
    out: dict[str, list[dict[str, Any]]] = {}
    for p in pages:
        where = p["file"], p["page"]
        flat = re.sub(r"\s+", " ", str(p.get("text") or ""))
        for block, subject, rows, rx in _RX:
            if where not in unread and not any((t, *where) in have for t in rows) and (m := rx.search(flat)):
                out.setdefault(block, []).append({"topic": subject, "file": where[0], "page": where[1], "words": m.group()})
    return out
