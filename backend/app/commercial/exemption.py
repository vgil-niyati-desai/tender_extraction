"""Is VGIL exempt from the EMD or the tender fee? The class check of the eligibility matcher answers it; here is only what that check cannot
know: whom the clause names, and that an NSIC registration, a start-up recognition or a government order is not shown by a Udyam certificate.

An exemption is an option: without it the EMD is paid. No answer here says that VGIL fails the tender.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from ..kind_gate.gate import gate_pq_row
from ..kind_gate.kinds import passed
from ..kind_gate.wording import found, judges
from ..qualify.checks import _enterprise_class_part
from ..qualify.context import Ctx, EvidenceBag
from ..qualify.policy import DNM, UTV

PAY = "Without an exemption the EMD or fee is paid as the tender asks."
_ASK = {"MSE": "Micro and Small Enterprises (MSEs)", "MSME": "Micro, Small and Medium Enterprises (MSME)"}
_NAMED = {"MSE": "Micro and Small", "MSME": "Micro, Small and Medium (MSME)"}
# said for every MSME tender, whatever VGIL's class, so it gives nothing away (review R2)
_MSME_NOTE = " Such exemptions are normally for Micro and Small enterprises only, also where a tender writes MSME: ask the buyer before the last date."
_OPEN = {"NSIC": "an NSIC registration", "startup": "a start-up recognition", "orders": "the government order the tender refers to"}


def _year(day: date) -> str:
    y = day.year - (day.month < 4)
    return f"{y}-{(y + 1) % 100:02d}"


def judge(row: dict[str, Any], ctx: Ctx, ok: set[str] | None = None) -> dict[str, Any]:
    """One exemption clause. ``ok``: the kinds the app may decide (rule 13); the answer of a closed kind is for a person."""
    who = row.get("who") or []
    out = {"id": row["id"], "verdict": None, "explanation": "", "evidence": [], "needs_review": [], "if_not": PAY, "person_decides": False}
    if who == ["none"]:
        return {**out, "explanation": "The tender allows no exemption."}
    if not who or "none" in who:
        return {**out, "verdict": UTV, "person_decides": True, "explanation": "Whom the tender exempts could not be read."}
    if "orders" in who:  # whoever is named, the order decides
        return {**out, "verdict": UTV, "person_decides": True, "explanation": f"It depends on {_OPEN['orders']}, which is not in the tender."}
    size, others = next((c for c in ("MSME", "MSE") if c in who), None), [w for w in who if w in _OPEN]
    if size is None:
        return {**out, "verdict": UTV, "person_decides": True, "explanation": f"It needs {' or '.join(_OPEN[w] for w in others)}; look for the certificate."}
    bag = EvidenceBag(row["id"])
    p = _enterprise_class_part(ctx, {"title": "Exemption", "requirement": _ASK[size]}, bag)
    review = list(p.get("needs_review") or [])
    years = {e["values"].get("year") for e in bag.items if e["values"].get("year")}
    if ctx.bid_date and years and _year(ctx.bid_date) not in years:
        review.append(f"The certificate's last class is for {max(years)}; the bid falls in {_year(ctx.bid_date)}. Print the current certificate.")
        p = {**p, "verdict": UTV}  # the class is set anew every year: last year's is missing evidence, neither proof nor failing (DECISIONS 14.2)
    if any(e["values"].get("class") == "medium" for e in bag.items):  # the procurement policy exempts Micro and Small; Medium is never exempt on its own
        if size == "MSE":
            review.insert(0, f"Not exempt by size: the tender exempts Micro and Small only, and VGIL is Medium for {max(years)}. Plan to pay the EMD or fee.")
        else:
            review.insert(0, f"The tender says 'MSME', and VGIL is Medium for {max(years)}. The exemption is normally for Micro and Small only: ask the buyer before the last date, and plan to pay.")
            p = {**p, "verdict": UTV}
    if p["verdict"] == DNM and others:  # another way is open, and nobody looked down it
        p = {**p, "verdict": UTV, "explanation": f"Not by size: {p['explanation']}. The tender also accepts {' or '.join(_OPEN[w] for w in others)}; look for the certificate."}
    gated = gate_pq_row({"id": row["id"], "verdict": p["verdict"], "explanation": p["explanation"], "parts": [p], "evidence": bag.items, "needs_review": review}, passed("eligibility") if ok is None else ok)
    papers = [{k: e.get(k) for k in ("pms_doc_id", "file_name", "page", "quote", "fact")} for e in bag.items]
    explanation = re.sub(r"\n+", " ", gated["explanation"])
    if gated.get("kinds_not_passed"):  # a closed kind (rules 13 and 27): the class found and the classes named, never whether one fits the other (review D6)
        classes = sorted({str(e["values"].get("class")).capitalize() for e in bag.items if e["values"].get("class")})
        have = f"VGIL's Udyam certificate: {' / '.join(classes)}" + (f" for {max(years)}" if years else "") + "." if classes else "No Udyam certificate with a class was found in PMS."
        also = f" It also names: {' and '.join(_OPEN[w] for w in others)}." if others else ""
        explanation = f"{have} The tender names: {_NAMED[size]}.{also}{_MSME_NOTE if size == 'MSME' else ''} Keep the EMD or fee ready until a person has decided."
        review = [r for r in review if r.startswith("The certificate's last class is for")] + [r for r in review if not judges(r) and not r.startswith("The certificate's last class is for")]
        papers = [{**e, "fact": found(e.get("fact")) or None} for e in papers]
    return {**out, "verdict": gated["verdict"], "person_decides": bool(gated.get("person_decides")), "explanation": explanation, "evidence": papers, "needs_review": review}
