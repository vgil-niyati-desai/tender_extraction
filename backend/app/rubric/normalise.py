"""One consistent form of rubric.json, the completeness check, and evaluation-method consistency.

``normalise`` and ``rubric_problem`` are ported from Bihar iTES ``ites-cli/lib/rubric.py`` (``_normalise``,
``_rubric_problem``) with the helpers ``_num`` / ``method_kind`` / ``weights`` from ``ites-cli/lib/evaluator.py``.
Changes: L1 / RFQ / empanelment tenders get null weights, formula and normalisation (iTES filled 0.0/1.0 and
normalize_technical=true, which reads as invented QCBS settings); every change is recorded in
``normalisation_notes``; technical rows are grouped by ``rfp_sl_no`` for the completeness report.
"""
from __future__ import annotations

import re
from typing import Any


def num(v: Any) -> float | None:
    """A number from 70, 0.7, '70', '70 marks', '70%'; None if there is none."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"-?\d+(?:\.\d+)?", str(v).replace(",", ""))
    return float(m.group()) if m else None


def method_kind(ev_method: dict, has_financials: bool = True) -> str:
    """One canonical selection method: QCBS, L1, EMPANELMENT, or TECHNICAL_ONLY."""
    t = str(ev_method.get("type") or "").upper()
    if "EMPANEL" in t or "RFQ" in t:
        return "EMPANELMENT"
    if "QCBS" in t or "QUALITY" in t:
        return "QCBS"
    if "L1" in t or "LOWEST" in t or "LCS" in t or "LEAST COST" in t:
        return "L1"
    if not t:
        return "QCBS" if has_financials else "TECHNICAL_ONLY"
    return t


def weights(ev_method: dict) -> tuple[float | None, float | None]:
    """QCBS weights as fractions (70/30 or 0.7/0.3). Not a QCBS tender: (None, None)."""
    if method_kind(ev_method) != "QCBS":
        return None, None
    w_t = num(ev_method.get("technical_weight"))
    w_f = num(ev_method.get("commercial_weight"))
    if w_t is not None:
        w_t = w_t / 100.0 if w_t > 1 else w_t
    if w_f is not None:
        w_f = w_f / 100.0 if w_f > 1 else w_f
    if w_t is not None and w_f is not None and w_t + w_f > 0 and abs(w_t + w_f - 1.0) > 1e-6:
        tot = w_t + w_f
        w_t, w_f = round(w_t / tot, 6), round(w_f / tot, 6)
    if w_t is None and w_f is None:
        return None, None  # the tender states no weights: none are invented
    if w_t is None:
        w_t = round(1.0 - w_f, 6)
    if w_f is None:
        w_f = round(1.0 - w_t, 6)
    return w_t, w_f


NON_QCBS = {"L1", "EMPANELMENT"}


def normalise(r: dict) -> dict:
    """One consistent form for every reader of rubric.json (screens, report, validation)."""
    import time

    from .metrics import NORMALISE_SECONDS

    t0 = time.perf_counter()
    try:
        return _normalise(r)
    finally:
        acc = NORMALISE_SECONDS.get()
        if acc is not None:
            acc.append(time.perf_counter() - t0)


def _normalise(r: dict) -> dict:
    notes: list[str] = r.setdefault("normalisation_notes", [])
    if not isinstance(r.get("tender_meta"), dict):
        r["tender_meta"] = {}
    em = r.get("evaluation_method")
    if not isinstance(em, dict):
        em = r["evaluation_method"] = {}
    if not isinstance(r.get("ambiguities"), list):
        r["ambiguities"] = []
    r["ambiguities"] = [a for a in r["ambiguities"] if isinstance(a, dict)]
    for a in r["ambiguities"]:
        a.setdefault("origin", "model")
    if r.get("contract_terms") is not None and not isinstance(r.get("contract_terms"), dict):
        r["contract_terms"] = {}
    if not isinstance(r.get("corrigenda_changes"), list):
        r["corrigenda_changes"] = []
    r["corrigenda_changes"] = [c for c in r["corrigenda_changes"] if isinstance(c, dict)]

    tm_ = r["tender_meta"]
    fs = tm_.get("field_sources")  # models return {field: [entries]} or [entries with a "field" key]
    if fs is not None:
        grouped: dict[str, list] = {}
        if isinstance(fs, dict):
            for k, v in fs.items():
                items = v if isinstance(v, list) else [v]
                grouped[str(k)] = [e for e in items if isinstance(e, dict)]
        elif isinstance(fs, list):
            from .validate import _value_key  # noqa: PLC0415 - validate imports this module

            by_value = {}
            for k, v in tm_.items():
                if k != "field_sources" and v not in (None, "", [], {}) and not isinstance(v, bool):
                    by_value.setdefault(_value_key(v), k)
            for e in fs:
                if not isinstance(e, dict):
                    continue
                name = e.get("field") or e.get("name") or by_value.get(_value_key(e.get("value")))
                if name:  # an entry without a field name is matched to the meta field holding its value
                    grouped.setdefault(str(name), []).append(e)
        if not isinstance(fs, dict):
            notes.append("tender_meta.field_sources given as a list; grouped by field")
        tm_["field_sources"] = grouped
    for a, b in (("processing_fee", "tender_processing_fee"), ("tender_processing_fee", "processing_fee")):
        if tm_.get(a) in (None, "") and tm_.get(b) not in (None, ""):
            tm_[a] = tm_[b]  # one defined field, kept under both names
    for row in r.get("tq_criteria") or []:  # F: exact-duplicate slabs
        if isinstance(row, dict) and isinstance(row.get("slabs"), list):
            seen_s, uniq = set(), []
            for sl in row["slabs"]:
                sig = repr(sorted(sl.items())) if isinstance(sl, dict) else repr(sl)
                if sig not in seen_s:
                    seen_s.add(sig)
                    uniq.append(sl)
            if len(uniq) != len(row["slabs"]):
                notes.append(f"{row.get('id')}: {len(row['slabs']) - len(uniq)} duplicate slab(s) removed")
                row["slabs"] = uniq
    _original_opening(r, notes)
    raw_type = em.get("type")
    em["type"] = method_kind(em) if raw_type else raw_type
    if raw_type and em["type"] != raw_type:
        notes.append(f"evaluation_method.type {raw_type!r} written as {em['type']!r}")
    if em.get("type") in NON_QCBS:
        cleared = {k: em.get(k) for k in ("technical_weight", "commercial_weight", "commercial_formula", "normalize_technical")
                   if em.get(k) not in (None, "")}
        for k in ("technical_weight", "commercial_weight", "commercial_formula", "normalize_technical"):
            em[k] = None
        if cleared:
            em["cleared_by_validation"] = cleared
            notes.append(f"{em['type']} tender: cleared weights/formula/normalisation the tender does not use "
                         f"(model gave {cleared})")
    else:
        em["technical_weight"], em["commercial_weight"] = weights(em)
        if "normalize_technical" not in em or em["normalize_technical"] is None:
            em["normalize_technical"] = True if em.get("type") == "QCBS" else None

    total = num(em.get("total_technical_marks"))
    if not total:
        total = sum((num(c.get("max_marks")) or 0.0) for c in (r.get("tq_criteria") or []) if isinstance(c, dict)) or None
        if total:
            notes.append(f"total_technical_marks not stated by the model; set to the sum of technical rows ({total:g})")
    em["total_technical_marks"] = total
    raw_mt = em.get("min_technical_score")
    mt = num(raw_mt)
    if mt is not None and isinstance(raw_mt, str) and "%" in raw_mt and total and total != 100:
        mt = round(mt * total / 100.0, 2)
        notes.append(f"min_technical_score {raw_mt!r} converted to {mt:g} marks of {total:g}")
    em["min_technical_score"] = mt
    pb = str(em.get("price_basis") or "").lower()
    if any(k in pb for k in ("except gst", "other than gst", "gst extra", "excluding gst", "plus gst", "+ gst",
                             "gst additional", "not incl", "not including", "not inclusive", "gst excluded", "without gst")):
        em["price_basis"] = "excl_gst"
    elif any(k in pb for k in ("excl", "without", "exclusive", "before")):
        em["price_basis"] = "excl_gst"
    elif any(k in pb for k in ("incl", "with gst", "inclusive", "including", "after")):
        em["price_basis"] = "incl_gst"
    else:
        em["price_basis"] = "not_stated"

    for key, prefix in (("pq_criteria", "PQ"), ("tq_criteria", "TQ")):
        rows = [c for c in (r.get(key) or []) if isinstance(c, dict)]
        seen: set[str] = set()
        for i, c in enumerate(rows, 1):
            if not c.get("id") or c["id"] in seen:
                old = c.get("id")
                c["id"] = f"{prefix}-{i}"
                while c["id"] in seen:
                    c["id"] += "b"
                if old:
                    notes.append(f"duplicate row id {old!r} renamed {c['id']!r}")
            seen.add(c["id"])
            if key == "tq_criteria":
                c["max_marks"] = num(c.get("max_marks")) or 0.0
                c["slabs"] = [s for s in (c.get("slabs") or []) if isinstance(s, dict)]
            else:  # schema v2 eligibility fields: one consistent form
                c["stage"] = str(c.get("stage") or "bid").strip().lower().replace("-", "_").replace(" ", "_")
                c["status"] = str(c.get("status") or "active").strip().lower().replace(" ", "_")
                for lf in ("applies_to_bidder_type", "applies_to_lot"):
                    v = c.get(lf)
                    if isinstance(v, str):
                        c[lf] = [x.strip() for x in re.split(r"[/,;]", v) if x.strip()]
                    elif v is not None and not isinstance(v, list):
                        c[lf] = [str(v)]
                nr = c.get("numeric_rule")
                if isinstance(nr, dict):  # 'years' is the list of years named; a count of years is period_years
                    yrs = nr.get("years")
                    if isinstance(yrs, (int, float)) and not isinstance(yrs, bool):
                        if nr.get("period_years") in (None, ""):
                            nr["period_years"] = yrs
                        nr["years"] = []
                    elif isinstance(yrs, str):
                        nr["years"] = [x.strip() for x in re.split(r"[,;]|\band\b", yrs) if x.strip()]
                    elif yrs is not None and not isinstance(yrs, list):
                        nr["years"] = []
                    if isinstance(nr.get("years"), list):
                        nr["years"] = [y for y in nr["years"] if isinstance(y, (str, int, float)) and not isinstance(y, bool)]
                    alts = nr.get("alternatives")
                    if alts is not None:
                        nr["alternatives"] = [a for a in (alts if isinstance(alts, list) else [alts]) if isinstance(a, dict)]
                for lf in ("personnel", "equipment", "certifications"):
                    if c.get(lf) is not None and not isinstance(c.get(lf), list):
                        c[lf] = [c[lf]] if isinstance(c[lf], dict) else []
                    if isinstance(c.get(lf), list):
                        c[lf] = [x for x in c[lf] if isinstance(x, dict)]
                for p_it in c.get("personnel") or []:
                    if isinstance(p_it, dict) and p_it.get("experience_years") is None:
                        q_s = str(p_it.get("qualification") or "")
                        m_exp = re.search(r"(?i)\b(\d{1,2})\s*(?:\+\s*)?(?:years?|yrs?)\b", q_s)
                        if m_exp:
                            p_it["experience_years"] = int(m_exp.group(1))
        r[key] = rows
    _collapse_groups(r, notes)
    return r


def _original_opening(r: dict, notes: list[str]) -> None:
    """original_bid_open_date when the model gave none: the earliest 'before' of an opening-date change, else (no
    amendment changes the opening date) the final opening date. Values come from the model's own answer."""
    tm = r["tender_meta"]
    if tm.get("original_bid_open_date") or not tm.get("final_bid_open_date") and not r["corrigenda_changes"]:
        return
    from .validate import dates_in  # noqa: PLC0415 - validate imports this module

    finals = dates_in(tm.get("final_bid_open_date"))
    if finals:  # follow the chain backwards: the entry whose 'after' is the final date, then its 'before', ...
        current, seen = finals[0], set()
        while current not in seen:
            seen.add(current)
            step = next((c for c in r["corrigenda_changes"] if current in dates_in(c.get("after"))
                         and dates_in(c.get("before"))), None)
            if step is None:
                break
            current = dates_in(step.get("before"))[0]
        if current != finals[0]:
            tm["original_bid_open_date"] = current.strftime("%d.%m.%Y")
            notes.append("original_bid_open_date set from the opening-date change chain (earliest 'before')")
            return
    befores = []
    for c in r["corrigenda_changes"]:
        if re.search(r"open", f"{c.get('clause_ref') or ''} {c.get('before') or ''} {c.get('after') or ''}", re.I):
            for d in dates_in(c.get("before")):
                befores.append((d, str(c.get("before"))))
    if befores:
        tm["original_bid_open_date"] = min(befores)[0].strftime("%d.%m.%Y")
        notes.append("original_bid_open_date set from the earliest 'before' of the opening-date changes")
    elif tm.get("final_bid_open_date"):
        tm["original_bid_open_date"] = tm["final_bid_open_date"]
        notes.append("original_bid_open_date set to final_bid_open_date (no amendment changes the opening date)")


def _is_child(parent: str, sl: str) -> bool:
    """'6.1', '6(a)', '6a', '6 (ii)' are children of '6'."""
    return bool(parent) and sl != parent and bool(re.fullmatch(rf"{re.escape(parent)}\s*(?:[.)]\s*\w+|\(\s*\w+\s*\)|[a-z])"
                                                               rf"(?:[.(]\s*\w+\)?)*", sl, re.I))


def _collapse_groups(r: dict, notes: list[str]) -> None:
    """S3: a parent technical row whose children's marks add up to its own becomes a header (max_marks 0,
    is_group, group_max) so the total is not counted twice; a parent and children that do not add up are flagged."""
    rows = r.get("tq_criteria") or []
    for parent in rows:
        if parent.get("is_group"):
            continue
        sl = str(parent.get("rfp_sl_no") or "").strip()
        children = [c for c in rows if c is not parent and _is_child(sl, str(c.get("rfp_sl_no") or "").strip())]
        group = [c for c in rows if str(c.get("rfp_sl_no") or "").strip() == sl and sl]
        same_sl = [c for c in group if c is not parent]
        if len(same_sl) >= 2 and not children and group[0] is parent:  # a header (first row) repeating its parts' serial
            children = same_sl
        if not children:
            continue
        total = sum(num(c.get("max_marks")) or 0.0 for c in children)
        pm = num(parent.get("max_marks")) or 0.0
        if pm and abs(total - pm) < 0.01:
            parent.update(is_group=True, group_max=pm, max_marks=0.0)
            notes.append(f"{parent.get('id')}: header of {len(children)} scored sub-rows ({fmt(pm)} marks), not counted twice")
        elif pm and children is not same_sl:
            parent["group_mismatch"] = f"sub-rows add up to {fmt(total)}, the row says {fmt(pm)}"
            notes.append(f"{parent.get('id')}: sub-rows add up to {fmt(total)} but the row says {fmt(pm)}; both kept")


def fmt(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


def tq_groups(r: dict) -> dict[str, float]:
    """Technical marks per RFP row number, so a criterion split into parts counts once."""
    groups: dict[str, float] = {}
    for c in r.get("tq_criteria") or []:
        key = str(c.get("rfp_sl_no") or c.get("id") or "").strip()
        groups[key] = groups.get(key, 0.0) + (num(c.get("max_marks")) or 0.0)
    return groups


def marks_not_found(r: dict) -> bool:
    """The method gives technical marks a part in the evaluation, and no row of the marks table was read: the table is to be looked for, not denied."""
    em = r.get("evaluation_method") or {}
    given = any((num(em.get(k)) or 0) > 0 for k in ("technical_weight", "total_technical_marks", "min_technical_score"))
    return not r.get("tq_criteria") and (given or bool(re.search(r"Q\s*C\s*B\s*S|CQCC|\bQBS\b|quality|combined", str(em.get("type") or ""), re.I)))


MARKS_NOT_FOUND = "The marks table was not found. Look for it in the tender."


def rubric_problem(r: dict) -> str:
    """Return a short reason when the extracted rubric looks incomplete, else '' (iTES ``_rubric_problem``)."""
    if not isinstance(r, dict) or not r.get("tender_meta"):
        return "no tender details"
    em = r.get("evaluation_method") or {}
    tq = r.get("tq_criteria") or []
    if not r.get("pq_criteria"):
        return "no eligibility criteria found"
    try:
        total = float(em.get("total_technical_marks") or 0)
        tq_sum = sum(tq_groups(r).values())
        contradiction = (em.get("marks_check") or {}).get("verdict") == "tender_inconsistent"  # the tender's own, not a lost row
        if tq and total and abs(tq_sum - total) > 0.5 and not contradiction:
            return f"technical rows add up to {tq_sum:g} but the tender's total is {total:g}"
    except (TypeError, ValueError):
        pass
    if (em.get("type") or "").upper() == "QCBS" and not tq:
        return "QCBS tender but no technical scoring rows"
    return ""


FATAL_PROBLEMS = ("no eligibility", "no technical scoring", "no tender details", "not valid JSON", "cut off")
# A tender without a marks table is still read: it comes out 'incomplete' and says so, and eligibility, terms and prices are there to work with
REFUSED = tuple(f for f in FATAL_PROBLEMS if f != "no technical scoring")
