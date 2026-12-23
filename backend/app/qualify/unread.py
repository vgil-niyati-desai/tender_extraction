"""What a condition says about time and money that no check of the row reads: each is named as not checked, so the row never reads Meets
past it and is never refused for it alone."""
from __future__ import annotations

import re
from typing import Any

from . import amounts, periods
from .context import not_checked

# checks that place periods themselves (and name what they cannot place)
_READS_TIME = {"turnover", "net_worth", "profit", "solvency", "financial_documents", "similar_experience", "compliance_experience", "years_in_business", "liquid_assets", "other",
               "declaration", "letter_if_applicable", "oem_authorisation"}
_CHECK_OF = {"turnover": "turnover", "net_worth": "net_worth", "profit": "profit", "solvency": "solvency", "credit": "liquid_assets", "capital": None}
_READS_MONEY = {"similar_experience", "compliance_experience", "other", "declaration"}  # the judge sees the whole condition, or nothing is claimed
_FIN_READ = {"financial_documents"}


def unread_parts(crit: dict[str, Any], types: list[str], parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    text = str(crit.get("requirement") or "")
    shown = " ".join(str(p.get("explanation")) for p in parts).lower()  # what a check found, not the words of the row it repeats
    aged = {a["text"] for a in periods.ages(text) if a["about"] != "trade"} if any(p.get("check_type") == "years_in_business" for p in parts) else set()
    kind = next((t for t in types if t != "declaration"), "other")
    out: list[str] = []
    returns = "tax_registration" in types and re.search(r"income\s*-?\s*tax\s+returns?|\bITRs?\b|GST\s+returns?", text, re.I)  # read with their years
    if types and not set(types) & _READS_TIME and not returns:
        out += [w for w in periods.limits(text) if w not in aged and not _said(w, shown)]
    past = {"similar_experience", "compliance_experience"} & set(types)
    if past:  # a company figure asked in a row about past work ('... and an average annual turnover of Rs 100 crore'), when the judge does not list it
        seen = " ".join([shown, *(a.get("text", "") for p in parts for a in p.get("attributes") or [] if isinstance(a, dict))]).lower()
        for a in amounts.read_amounts(text):
            if a.about in ("turnover", "net_worth", "profit", "solvency") and _CHECK_OF[a.about] not in types and a.text.lower() not in seen and \
                    not re.search(r"\b(?:client|customer|organi[sz]ation|bank|society|company|companies)\w*\b[^.;]{0,60}\b(?:having|with|whose)\b[^.;]{0,60}$", text[:a.start], re.I):
                out.append(f"{a.about.replace('_', ' ')} {a.text}")
    if types and not set(types) & _READS_MONEY:
        for a in amounts.read_amounts(text):
            check = _CHECK_OF.get(a.about or "", "none")
            if check == "none" or check in types or check in ("turnover", "net_worth", "profit") and set(types) <= _FIN_READ:
                continue
            out.append(f"{(a.about or '').replace('_', ' ')} {a.text}")
    for thing in ("turnover", "net_worth", "profit"):
        if thing in types:
            out += amounts.open_shares(text, thing)
    held = [str(p.get("unchecked_condition") or "") for p in parts]
    return [not_checked(x, kind) for x in dict.fromkeys(out) if not any(x in h or h and h in x for h in held)]


def _said(words: str, shown: str) -> bool:
    n = re.search(r"\d+", words)
    unit = "year" if "year" in words else "month" if "month" in words else words
    return bool(n) and bool(re.search(rf"\b{n.group(0)}\+?\s+(?:\w+\s+){{0,2}}{unit}", shown))
