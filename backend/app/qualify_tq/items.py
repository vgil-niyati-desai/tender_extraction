"""Technical-scoring items: what kind of item it is, how its marks are given (slabs), and the arithmetic. Pure
functions (no PMS, no LLM): the marks are always computed here, in code, from the extracted slabs and the evidence.

Item types: firm_experience | financial | certification are matched against PMS evidence; not_covered_yet (key
people / CVs / staff counts / product features) and judged_by_buyer (approach, methodology, presentation, demo) are
listed with the reason and never get a verdict or marks.
"""
from __future__ import annotations

import re
from typing import Any

EXPERIENCE, FINANCIAL, CERTIFICATION = "firm_experience", "financial", "certification"
NOT_COVERED, BUYER = "not_covered_yet", "judged_by_buyer"
MEETS, PARTIAL, UTV, DNM = "Meets", "Partially Meets", "Unable to Verify", "Does Not Meet"

_BUYER = re.compile(r"approach|methodolog|presentation|\bdemo|demonstrat|proof\s+of\s+concept|\bPOC\b|understanding\s+of|"
                    r"work\s*plan|exit\s+plan|solution\s+architecture", re.I)
_PEOPLE = re.compile(r"\bCVs?\b|curriculum|resume|key\s+(?:personnel|people|staff|experts?)|proposed\s+team|team\s+"
                     r"composition|technical\s+resources?|\bT\.?\s?R\b|manpower|man-?power|personnel|on\s+(?:its|the)\s+"
                     r"payroll|employees|staff\b|\b(?:project|programme|program)\s+(?:head|manager|director|lead)\b|"
                     r"technical\s+lead|team\s+lead|business\s+analysts?|engineers?\b|architect\b|head\s+of\s+", re.I)
_FINANCIAL = re.compile(r"turnover|revenue|net[\s-]*worth|net\s+profit|profitab", re.I)
_CERT = re.compile(r"\bISO\b|CMMI|certif\w*\s*(?:\(|$|\b(?:ISO|CMMI))|\bcertifications?\b|accredit|empanel|STQC|CERT-?In",
                   re.I)
_EXPERIENCE = re.compile(r"experience|projects?\b|assignments?|work\s+orders?|executed|implemented|similar", re.I)


def item_type(item: dict[str, Any]) -> tuple[str, str]:
    """(type, reason). When the type is unclear, the item is not covered."""
    mode = str(item.get("evaluation_mode") or "")
    text = f"{item.get('title') or ''}. {item.get('description') or ''}"
    title = item.get("title") or ""
    if mode == "cv_rubric":
        return NOT_COVERED, "key people / CVs are scored from the proposed team, not from company evidence"
    if mode == "committee_hitl" or _BUYER.search(title):
        return BUYER, "scored by the evaluation committee (presentation, approach, methodology or demonstration)"
    if _PEOPLE.search(text):
        return NOT_COVERED, "counts or qualifies people (staff, technical resources, key personnel): not covered yet"
    if _FINANCIAL.search(title) or (_FINANCIAL.search(text) and not _EXPERIENCE.search(title)):
        if re.search(r"turnover|revenue", text, re.I):
            return FINANCIAL, "turnover from CA certificates / audited statements"
        return NOT_COVERED, "financial figure other than turnover: not covered yet"
    if _CERT.search(title) or (_CERT.search(text) and not _EXPERIENCE.search(title)):
        return CERTIFICATION, "certificates held by the bidder"
    if _EXPERIENCE.search(text):
        if mode == "document_llm" and not (item.get("slabs") or []):
            return EXPERIENCE, "firm experience (no marking scheme read: marks are not computed)"
        return EXPERIENCE, "past projects of the firm"
    if _BUYER.search(text):
        return BUYER, "scored by the evaluation committee"
    return NOT_COVERED, "type unclear (product feature or other): not covered yet"


# ---------------------------------------------------------------- slabs

_NUM = r"(\d+(?:\.\d+)?)"
_WORD_N = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_UNIT_RX = r"\s*(cr(?:ores?)?|lakhs?|lacs?|L)\b"


def _n(s: str) -> float | None:
    s = (s or "").strip().lower()
    if s in _WORD_N:
        return float(_WORD_N[s])
    try:
        return float(s)
    except ValueError:
        return None


def _bounds(label: str, smin: Any, smax: Any) -> tuple[float | None, bool, float | None, bool, bool]:
    """(lo, lo_inclusive, hi, hi_inclusive, from_label). Operators are read from the label when it has them."""
    lab = label.replace("≥", ">=").replace("≤", "<=").replace("=>", ">=").replace("=<", "<=")
    lab = re.sub(r"<\s+=", "<=", lab)
    lo = hi = None
    lo_inc = hi_inc = True
    from_label = False
    m = re.search(r"(>=|>)\s*" + _NUM, lab)
    if m:
        lo, lo_inc, from_label = float(m.group(2)), m.group(1) == ">=", True
    m = re.search(r"(<=|<)\s*" + _NUM, lab)
    if m:
        hi, hi_inc, from_label = float(m.group(2)), m.group(1) == "<=", True
    m = re.search(_NUM + r"\s*(<=|<)\s*[A-Za-z. ]+?\s*(<=|<)\s*" + _NUM, lab)  # '20 <= T.R <= 35', '35 < T.R <= 50'
    if m:
        lo, lo_inc, hi, hi_inc, from_label = float(m.group(1)), m.group(2) == "<=", float(m.group(4)), m.group(3) == "<=", True
    m = re.search(r"=\s*" + _NUM + r"\s*$", lab) if not from_label else None
    if m:
        lo = hi = float(m.group(1))
        from_label = True
    m = re.search(r"(\d+|one|two|three|four|five)\s+(?:or|and)\s+(?:more|above)", lab, re.I) if not from_label else None
    if m:
        lo, hi, from_label = _n(m.group(1)), None, True
    if not from_label:
        lo = float(smin) if isinstance(smin, (int, float)) else None
        hi = float(smax) if isinstance(smax, (int, float)) else None
    return lo, lo_inc, hi, hi_inc, from_label


def _in(v: float, b: dict[str, Any]) -> bool:
    if b["lo"] is not None and (v < b["lo"] or (v == b["lo"] and not b["lo_inc"])):
        return False
    if b["hi"] is not None and (v > b["hi"] or (v == b["hi"] and not b["hi_inc"])):
        return False
    return True


_OPTION = re.compile(r"(\d+|one|two|three|four|five)\s*Projects?\s*(?:value\s+)?(?:of\s+)?(?:>=|≥|minimum(?:\s+of)?|"
                     r"value\s+of\s+minimum|at\s+least|not\s+less\s+than)?\s*(?:Rs\.?|INR|₹)?\s*(?<![\d.])" + _NUM +
                     _UNIT_RX, re.I)
_PER_UNIT = re.compile(r"(\d+(?:\.\d+)?)\s*marks?\s*(?:per|of\s+each|for\s+each|each)\s+(project|state|certificate|"
                       r"assignment|work)s?(?:[^.;]{0,40}?maximum\s+(?:of\s+)?(\d+|one|two|three|four|five)\s+"
                       r"(?:projects?|states?|certificates?|assignments?))?", re.I)


def _to_rupees(v: float, unit: str) -> float:
    u = unit.lower()
    return v * (1e7 if u.startswith("cr") else 1e5)


def parse_scheme(item: dict[str, Any], kind: str) -> dict[str, Any]:
    """The marking scheme of an item, checked against its own description and source text.

    kinds: count (projects or states), per_unit, compound (count-or-value options per band), value (a figure in
    rupees), certificates (marks per named certificate). `readable` is False (no marks given, tender wording shown,
    flagged) when the slabs cannot be read with certainty or disagree with the item's text."""
    slabs = [s for s in item.get("slabs") or [] if isinstance(s, dict)]
    text = " ".join(str(item.get(k) or "") for k in ("description", "source_quote", "clause_text"))
    maxm = float(item.get("max_marks") or 0)
    out: dict[str, Any] = {"kind": None, "bands": [], "flags": [], "readable": False, "unit": None,
                           "max_marks": maxm, "wording": " ".join((item.get("source_quote") or
                                                                   item.get("description") or "").split())[:400]}
    if not slabs:
        out["flags"].append("no marking scheme read for this item")
        return out
    for s in slabs:  # every slab's marks must be printed in the item's own text
        mk = s.get("marks")
        if not isinstance(mk, (int, float)):
            out["flags"].append(f"slab '{s.get('label')}' has no marks")
            return out
        num = re.escape(f"{mk:g}")
        if not re.search(r"(?:[:=–-]\s*" + num + r"(?![\d.])|(?<![\d.])" + num + r"\s*marks?\b)", text, re.I):
            out["flags"].append(f"slab '{s.get('label')}' gives {mk:g} marks, which is not in the item's text")
            return out
    per = _PER_UNIT.search(text)
    if kind == CERTIFICATION:
        out.update(kind="certificates", bands=[{"label": s["label"], "marks": float(s["marks"])} for s in slabs])
        if sum(b["marks"] for b in out["bands"]) > maxm + 1e-9:
            out["flags"].append(f"certificate marks add to {sum(b['marks'] for b in out['bands']):g}, above the item "
                                f"maximum {maxm:g}; the total is capped")
        out["readable"] = True
        return out
    if kind == EXPERIENCE and any(_OPTION.search(str(s.get("label") or "")) for s in slabs):
        bands = []
        for s in slabs:
            opts = [{"n": int(_n(m.group(1))), "value": _to_rupees(float(m.group(2)), m.group(3))}
                    for m in _OPTION.finditer(str(s["label"]))]
            if not opts:
                out["flags"].append(f"slab '{s['label']}' has no readable count/value option")
                return out
            bands.append({"label": s["label"], "marks": float(s["marks"]), "options": opts})
        # each band's options must also be in the item's text ('1 Project value of minimum 10 Cr')
        for b in bands:
            for o in b["options"]:
                v = o["value"] / 1e7
                if not re.search(rf"\b{o['n']}\s*Projects?[^.;=]*?(?<![\d.])0?{re.escape(f'{v:g}')}\s*Cr", text, re.I):
                    out["flags"].append(f"option '{o['n']} project(s) >= {v:g} Cr' of slab '{b['label']}' is not in the "
                                        "item's text")
                    return out
        out.update(kind="compound", bands=bands, readable=True)
        return out
    if per and kind == EXPERIENCE:
        mpu = float(per.group(1))
        cap = _n(per.group(3)) if per.group(3) else None
        caps = [s.get("max") for s in slabs if isinstance(s.get("max"), (int, float))]
        cap = cap or (max(caps) if caps else None) or (maxm / mpu if mpu else None)
        out.update(kind="per_unit", unit=per.group(2).lower(), readable=True,
                   bands=[{"label": f"{mpu:g} marks per {per.group(2).lower()}, up to {cap:g}", "per_unit": mpu,
                           "cap": cap}])
        # the slabs, if they list counts, must agree with per-unit arithmetic
        for s in slabs:
            if isinstance(s.get("min"), (int, float)) and s.get("min") == s.get("max") and \
                    abs(float(s["marks"]) - mpu * float(s["min"])) > 1e-9:
                out["flags"].append(f"slab '{s['label']}' ({s['marks']:g}) disagrees with {mpu:g} marks per "
                                    f"{per.group(2)}")
                out["readable"] = False
        return out
    unit = "states" if re.search(r"\bstates?\b", text, re.I) and kind == EXPERIENCE else \
        ("projects" if kind == EXPERIENCE else "rupees")
    bands = []
    for s in slabs:
        lo, lo_inc, hi, hi_inc, from_label = _bounds(str(s.get("label") or ""), s.get("min"), s.get("max"))
        if lo is None and hi is None:
            out["flags"].append(f"slab '{s.get('label')}' has no readable bounds")
            return out
        scale = 1.0
        if kind == FINANCIAL:  # the slab's own unit first, then the item's
            um = re.search(r"\b(cr(?:ores?)?|lakhs?|lacs?)\b", str(s.get("label") or ""), re.I) or \
                re.search(r"\b(cr(?:ores?)?|lakhs?|lacs?)\b", text, re.I)
            scale = (1e7 if um.group(1).lower().startswith("cr") else 1e5) if um else 1.0
        bands.append({"label": s["label"], "marks": float(s["marks"]), "lo": lo * scale if lo is not None else None,
                      "lo_inc": lo_inc, "hi": hi * scale if hi is not None else None, "hi_inc": hi_inc,
                      "from_label": from_label})
    bands.sort(key=lambda b: (b["lo"] if b["lo"] is not None else -1))
    for a, b in zip(bands, bands[1:]):  # gaps and overlaps between consecutive slabs
        if a["hi"] is not None and b["lo"] is not None:
            if b["lo"] > a["hi"] and not (kind == EXPERIENCE and b["lo"] - a["hi"] <= 1 and b["lo_inc"] and
                                          a["hi_inc"]):  # whole counts: 1 then 2 is no gap
                out["flags"].append(f"gap between '{a['label']}' and '{b['label']}': a value there scores 0")
            elif b["lo"] == a["hi"] and a["hi_inc"] and b["lo_inc"]:
                out["flags"].append(f"'{a['label']}' and '{b['label']}' both include {a['hi']:g}; the lower marks "
                                    "are used at that value")
            elif b["lo"] < a["hi"]:
                out["flags"].append(f"'{a['label']}' and '{b['label']}' overlap; the lower marks are used there")
    if max(b["marks"] for b in bands) > maxm + 1e-9:
        out["flags"].append(f"a slab gives more than the item maximum {maxm:g}; marks are capped")
    out.update(kind="value" if kind == FINANCIAL else "count", bands=bands, unit=unit, readable=True)
    return out


def band_marks(scheme: dict[str, Any], value: float | None) -> tuple[float, str | None]:
    """Marks for a count or a value: the matching slab; several matching -> the lower marks; none -> 0."""
    if value is None:
        return 0.0, None
    hits = [b for b in scheme["bands"] if _in(value, b)]
    if not hits:
        return 0.0, None
    b = min(hits, key=lambda x: x["marks"])
    return min(b["marks"], scheme["max_marks"]), b["label"]


def count_marks(scheme: dict[str, Any], n: int) -> tuple[float, str | None]:
    if scheme["kind"] == "per_unit":
        b = scheme["bands"][0]
        units = min(n, b["cap"]) if b["cap"] else n
        return min(units * b["per_unit"], scheme["max_marks"]), (f"{units:g} x {b['per_unit']:g}" if units else None)
    return band_marks(scheme, float(n)) if n else (0.0, None)


def compound_marks(scheme: dict[str, Any], values: list[float]) -> tuple[float, str | None]:
    """Projects (one value each, distinct projects) against 'k projects >= V' options: the best band any option of
    which is met."""
    best = (0.0, None)
    for b in scheme["bands"]:
        for o in b["options"]:
            if sum(1 for v in values if v >= o["value"]) >= o["n"] and b["marks"] > best[0]:
                best = (min(b["marks"], scheme["max_marks"]), f"{b['label']} (met by {o['n']} project(s) >= "
                                                              f"₹{o['value'] / 1e7:g} Cr)")
    return best


def verdict(max_marks: float, proven: float, possible: float, below_lowest: bool = False) -> str:
    """Suggested verdict: Meets = proof reaches full marks; Partially Meets = proves some; Does Not Meet only when a
    quoted figure falls below the lowest slab; otherwise Unable to Verify."""
    if max_marks and proven >= max_marks - 1e-9:
        return MEETS
    if proven > 0:
        return PARTIAL
    if below_lowest and not possible:
        return DNM
    return UTV
