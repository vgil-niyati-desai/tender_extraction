"""R-C2a: thresholds stated as a share of the estimated cost are computed in code, never guessed by a model.

When an eligibility row says '20% of the estimated cost' (PAC / put-to-tender value / contract value / project cost),
or 'two times the estimated cost', and the tender's estimate is known (tender_meta.estimated_value, or a lot's
estimated_value), the rupee figure is added to the row as derived_values - each entry marked derived and showing its
formula. The row's own text is not changed. Runs inside finalise, so --revalidate replays it.
"""
from __future__ import annotations

import re
from typing import Any

from .validate import amounts_in

_BASE = (r"(?:the\s+)?(?:estimated\s+(?:cost|value|amount|contract\s+value|project\s+cost)|e\.?\s?c\.?\b|"
         r"p\.?a\.?c\.?\b|probable\s+amount\s+of\s+contract|put\s+to\s+tender|tender(?:ed)?\s+(?:value|cost|amount)|"
         r"contract\s+(?:value|price|amount)|project\s+cost|estimate\b)")
_PCT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*(?:%|per\s*-?\s*cent\b|percent\b)\s*(?:\([^)]{0,30}\)\s*)?(?:of\s+)?"
                  r"(?:[^.;%]{0,40}?\b)?" + _BASE, re.I)
_TIMES_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "one and a half": 1.5, "twice": 2, "thrice": 3}
_TIMES = re.compile(r"(?:(\d+(?:\.\d+)?|one\s+and\s+a\s+half|two|three|four|five)\s*(?:times|x)\b|(twice|thrice))\s+"
                    r"(?:of\s+)?" + _BASE, re.I)


def _estimate(value: Any) -> float | None:
    vals = [v for v in amounts_in(value if isinstance(value, str) else str(value or "")) if v >= 1e5]
    return max(vals) if vals else None


def _entry(kind: str, factor: float, phrase: str, base: float, lot: str | None) -> dict:
    v = round(base * factor, 2)
    pretty = f"{factor * 100:g}% of" if kind == "pct" else f"{factor:g} x"
    return {"rule": phrase.strip()[:120], "formula": f"{pretty} Rs {base:,.0f}" + (f" (lot {lot})" if lot else ""),
            "value_inr": int(v) if float(v).is_integer() else v, "value_lakh": round(v / 1e5, 4),
            "value_crore": round(v / 1e7, 4), "value_lakh_2dp": round(v / 1e5, 2),
            "value_crore_2dp": round(v / 1e7, 2), "lot": lot, "derived": True}


def derive_thresholds(rubric: dict) -> int:
    meta = rubric.get("tender_meta") or {}
    est = _estimate(meta.get("estimated_value"))
    lots = [(str(lt.get("id") or lt.get("name") or ""), _estimate(lt.get("estimated_value")))
            for lt in meta.get("lots") or [] if isinstance(lt, dict)]
    lots = [(lid, v) for lid, v in lots if v]
    n = 0
    for row in rubric.get("pq_criteria") or []:
        if row.get("status", "active") != "active":
            continue
        nr = row.get("numeric_rule") if isinstance(row.get("numeric_rule"), dict) else {}
        text = " ".join([str(row.get("requirement") or ""), str(row.get("clause_text") or "")] + [str(p.get("requirement") or "") for p in row.get("parts") or []
                                                              if isinstance(p, dict)])
        found: list[tuple[str, float, str]] = []
        for m in _PCT.finditer(text):
            found.append(("pct", float(m.group(1)) / 100, m.group(0)))
        for m in _TIMES.finditer(text):
            w = (m.group(1) or m.group(2)).lower()
            f = float(w) if re.fullmatch(r"\d+(?:\.\d+)?", w) else _TIMES_WORDS.get(re.sub(r"\s+", " ", w))
            if f and f <= 10:
                found.append(("times", f, m.group(0)))
        if re.search(r"(?i)(?:(?:equal\s+to\s+or\s+)?(?:more|greater)\s+than|exceed(?:s|ing)?|at\s+least\s+(?:equal\s+to)?|not\s+less\s+than)\s+" + _BASE, text):
            found.append(("pct", 1.0, "100% of estimated cost"))
        for a in nr.get("alternatives") or []:
            if isinstance(a, dict) and a.get("pct_of_estimate") not in (None, ""):
                try:
                    found.append(("pct", float(a["pct_of_estimate"]) / 100, f"{a['pct_of_estimate']}% of the estimate"))
                except (TypeError, ValueError):
                    pass
        if not found:
            continue
        lot_ids = {str(x) for x in row.get("applies_to_lot") or []}
        bases = [(lid, v) for lid, v in lots if not lot_ids or lid in lot_ids] or ([(None, est)] if est else [])
        out, seen = [], set()
        for kind, factor, phrase in found:
            if not 0 < factor <= 10:
                continue
            for lid, base in bases:
                if (factor, lid) in seen:
                    continue
                seen.add((factor, lid))
                out.append(_entry(kind, factor, phrase, base, lid))
        if out:
            row["derived_values"] = out
            n += 1
    return n
