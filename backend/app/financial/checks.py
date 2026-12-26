"""Traps in the price rules, found by plain rules on the rows the extraction read. Every finding names the rows it rests on, and none is a decision.

``conflict``  the tender says two things; where a corrigendum is among them the latest one governs, otherwise the authority has to say (DECISIONS 11)
``unclear``   two figures, and the words do not settle whether both apply
``pitfall``   clear, but easy to get wrong
``missing``   something the price needs is not in the files
"""
from __future__ import annotations

import re
from typing import Any

CONFLICT, UNCLEAR, PITFALL, MISSING = "conflict", "unclear", "pitfall", "missing"
_MONTHS = {"days": 1 / 30, "weeks": 7 / 30, "months": 1, "years": 12}


def _finding(kind: str, topic: str, text: str, rows: list[dict[str, Any]], **more: Any) -> dict[str, Any]:
    return {"kind": kind, "topic": topic, "text": text, "rows": [r["id"] for r in rows], **more}


def _versions(rows: list[dict[str, Any]], value) -> list[tuple[Any, list[dict[str, Any]]]]:
    out: dict[Any, list[dict[str, Any]]] = {}
    for r in rows:
        v = value(r)
        if v is not None:
            out.setdefault(v, []).append(r)
    return list(out.items())


_OLDER = ("", "notice", "annexure_price_form")  # the tender itself, its notice and forms: a corrigendum changes them


def _two_ways(rows: list[dict[str, Any]], topic: str, value, say, close: float = 0.0) -> list[dict[str, Any]]:
    """More than one value for one rule. The latest corrigendum that states it governs; two values in that same file stay a conflict, and so does a
    reply to queries, a reprint or a file of unknown kind that says otherwise. ``close``: values that differ by this share are one ('1 year', '365 days')."""
    versions: list[tuple[Any, list[dict[str, Any]]]] = []
    for v, rs in _versions([r for r in rows if r.get("topic") == topic], value):
        twin = next((x for x in versions if close and abs(x[0] - v) <= close * max(abs(x[0]), abs(v))), None)
        if twin:
            twin[1].extend(rs)
        else:
            versions.append((v, list(rs)))
    if len(versions) < 2:
        return []
    used = [r for _, rs in versions for r in rs]
    last = max(int(r.get("amendment") or 0) for r in used)
    newest = [v for v, rs in versions if any(int(r.get("amendment") or 0) == last for r in rs)]
    said = "; ".join(say(v) for v, _ in versions)
    if last and len(newest) == 1 and all(r.get("amendment") or r.get("file_role", "") in _OLDER for v, rs in versions if v != newest[0] for r in rs):
        return [_finding(PITFALL, topic, f"Changed by a corrigendum: {said}. The latest one says {say(newest[0])}.", used, governs=[r["id"] for v, rs in versions if v == newest[0] for r in rs if r.get("amendment") == last])]
    hint = " One of them stands in the replies to bidders' queries: check that it is the authority's answer." if any(r.get("file_role") == "prebid_replies" for r in used) else ""
    return [_finding(CONFLICT, topic, f"The tender says {'two' if len(versions) == 2 else len(versions)} things: {said}. Ask the authority.{hint}", used)]


def _tax(r):
    who = r.get("who") or []
    return who[0] if len(who) == 1 else None


def _months(r):
    k = _MONTHS.get(r.get("unit") or "")
    return round(r["number"] * k, 2) if k and r.get("number") is not None else None


def _length(m: float) -> str:
    return f"{m * 30:g} days" if m < 12 else f"{m:g} months"


_LOWEST = re.compile(r"\blowest\b|\bleast\b|\bminimum\b|\b[FCLP]\s*[-_]?\s*(?:min|low|lowest|m|l)\b|\bL\s*[-_]?\s*1\b|\bL[FCEPB]B\b", re.I)
_PRICE = re.compile(r"\b[FCP]\s*[-_]?\s*[a-z]{0,2}\b|price|bid|quot|cost|offer|\b[FCEP]B\b", re.I)
_PENALISES = re.compile(r"\b(?:minus|subtract|less)\b|1\s*-\s*\(", re.I)


def _reversed(text: str) -> bool:
    """'Fn = 30 x Fb/Fmin': the bidder's own price above the line, the lowest below it: a dearer bid scores more. Reads what stands right before and
    right after each line of division."""
    if not re.search(r"[=x×*]|\b100\b", text) or _PENALISES.search(text):
        return False
    for m in re.finditer(r"/|÷|\bdivided\s+by\b", text, re.I):
        above = re.split(r"[=({\[+*×]|\bx\b", text[:m.start()], flags=re.I)[-1] if text[:m.start()].strip()[-1:] not in tuple(")}]") else re.split(r"[({\[]", text[:m.start()].strip()[:-1])[-1]
        below = re.split(r"[)}\]+*×,;.]|\bx\b", text[m.end():].lstrip(" ({["), flags=re.I)[0]
        if _LOWEST.search(below) and _PRICE.search(above) and not _LOWEST.search(above) and not re.search(r"technical|marks|\bT\w?\b", above, re.I):
            return True
    return False


def _formula(rules):
    return [_finding(CONFLICT, "price_formula", "As printed, the formula gives a dearer bid more marks: the bidder's own price stands above the line and the lowest below it. Ask the authority.", [r])
            for r in rules if r.get("topic") == "price_formula" and _reversed(r["text"])]


def _award(rules, method):
    rows = [r for r in rules if r.get("topic") == "award_rule"]
    named = _versions(rows, _tax)
    if len({v for v, _ in named}) > 1:
        return _two_ways(rows, "award_rule", _tax, lambda v: "the lowest price wins (L1)" if v == "L1" else "quality and cost together (QCBS)")
    weights = _versions([r for r in rows if r.get("number") is not None], lambda r: r["number"])
    if len(weights) > 1:
        return _two_ways(rows, "award_rule", lambda r: r.get("number"), lambda v: f"{v:g} % for the technical score")
    kind = str((method or {}).get("type") or "").upper()
    if named and kind in ("L1", "QCBS") and named[0][0] != kind:
        return [_finding(CONFLICT, "award_rule", f"This passage says {named[0][0]}; the evaluation method was read as {kind}. Look at both pages.", named[0][1])]
    return []


def _thing(text: Any) -> str | None:
    """The counted thing in a word: 'Branches+HO' -> branch, 'user licences' -> user."""
    m = re.search(r"branch|student|\bVMs?\b|virtual\s+machine|\bATMs?\b(?!\s+(?:cards?|transactions?))", str(text or ""), re.I)  # totals of the client; users and licences differ by module
    return {"b": "branch", "s": "student", "v": "VM", "a": "ATM"}[m.group(0)[0].lower()] if m else None


def _quantity(v: Any) -> float | None:
    m = re.fullmatch(r"\s*(\d[\d,]*(?:\.\d+)?)\s*", str(v if v is not None else ""))
    return float(m.group(1).replace(",", "")) if m else None


def _counts(rules, lines):
    """The same thing counted in two ways: in the scope, or in the scope and in the price form."""
    seen: dict[str, dict[float, list[dict[str, Any]]]] = {}
    for r in rules:
        if r.get("topic") == "stated_count" and r.get("number") is not None and (t := _thing(r.get("unit"))):
            seen.setdefault(t, {}).setdefault(r["number"], []).append(r)
    for x in lines:
        t, q = _thing(x.get("quantity_unit")), _quantity(x.get("quantity"))
        if t in seen and q and q > 1:  # '1 per user' is a rate, not a count
            seen[t].setdefault(q, []).append(x)
    return [_finding(PITFALL, "stated_count", f"Different numbers of {t}{'es' if t == 'branch' else 's'} are named: {', '.join(f'{n:g}' for n in sorted(v))}. Settle which one is priced.", [r for rs in v.values() for r in rs]) for t, v in seen.items() if len(v) > 1]


def _totals(lines):
    """A total whose own line number stands in its formula."""
    out = []
    for x in lines:
        parts = re.findall(r"[A-Za-z]|\d+(?:\.\d+)?", str(x.get("total_of") or ""))
        if x.get("item_no") and len(parts) > 1 and str(x["item_no"]).strip(". ()") in parts:
            out.append(_finding(CONFLICT, "total", f"The total in line {x['item_no']} adds itself ({x['total_of']}). Check which lines are meant.", [x]))
    return out


def _same_item(lines):
    """One item with two quantities in the same table."""
    seen: dict[tuple, dict[float, dict]] = {}
    for x in lines:
        q = _quantity(x.get("quantity"))
        key = (re.sub(r"\W+", " ", x["text"]).strip().lower(), str(x.get("section") or "").lower(), str(x.get("quantity_unit") or "").lower())
        if q is not None and len(key[0]) > 8:
            seen.setdefault(key, {}).setdefault(q, x)
    return [_finding(CONFLICT, "quantity", f"The same item is asked with {' and '.join(f'{q:g}' for q in sorted(v))}.", list(v.values())) for v in seen.values() if len(v) > 1]


_SAID = {"evaluated_part": "Not every price counts in the evaluation.", "blank_price": "An empty or zero cell has a meaning of its own.", "price_limit": "There is a limit on the price or on a line.",
         "price_envelope": "Prices may stand in one place only.", "reverse_auction": "A reverse auction follows the price bid."}


def findings(rubric: dict[str, Any]) -> list[dict[str, Any]]:
    rules = [r for r in rubric.get("price_rules") or [] if isinstance(r, dict) and r.get("id")]
    lines = [r for r in rubric.get("price_schedule") or [] if isinstance(r, dict) and r.get("id")]
    out = [*_two_ways(rules, "tax_basis", _tax, lambda v: "taxes included" if v == "included" else "taxes extra"), *_two_ways(rules, "bid_validity", _months, _length, close=0.02),
           *_award(rules, rubric.get("evaluation_method")), *_formula(rules), *_counts(rules, lines), *_same_item(lines), *_totals(lines)]
    from ..commercial import contradictions  # it stands on the comparison above

    out += contradictions.compare(rules, contradictions.RULES)
    for topic, said in _SAID.items():
        if rows := [r for r in rules if r.get("topic") == topic and r.get("who") != ["all"]]:
            out.append(_finding(PITFALL, topic, said, rows))
    state = ((rubric.get("block_status") or {}).get("price_schedule") or {}).get("state")
    if not lines and state:
        named = [r for r in rules if r.get("topic") == "separate_price_file"]
        text = {"separate_file": "The price form is in a separate file. The app does not receive it: open it on the portal.", "failed": "The price form could not be read. Check again or open the tender.",
                "none": "No price form was found in the tender text. It may be a separate file on the portal."}.get(state)
        if text:
            out.append(_finding(MISSING, "price_form", text, named))
    return sorted(out, key=lambda f: (CONFLICT, UNCLEAR, MISSING, PITFALL).index(f["kind"]))
