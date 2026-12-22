"""Evidence for technical-scoring items, reusing the PQ matcher (PMS client, evidence bag with verified quotes, fact
checks, template check, period resolver, turnover / certificate checks, project retrieval, the two judge readings,
project assessment and counting). Nothing in ``backend.app.qualify`` is changed; where a PQ function does not fit a
scoring item it is wrapped here (see the README of this package).

Marks are computed in code (items.py) from what is PROVEN (evidence that passes every condition of the item) and what
is POSSIBLE (a person must confirm something, named in `to_confirm`).
"""
from __future__ import annotations

import json
import re
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

from backend.app.qualify import checks as C
from backend.app.qualify import patterns as P
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.experience import (assess, check_experience, distinct_projects, experience_text,
                                            govt_exclusion, lookback, quoted_amounts, required_years)
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.pms_client import ReadOnlyPMS
from backend.app.qualify.policy import MEETS as PQ_MEETS

from . import items as I

SCHEMA = "qualify_tq/1"
_SLAB_CLAUSE = re.compile(r"(?:^|[\s;.])(?:[a-e]\)|\([a-e]\)|[A-E]\))[^;]*?(?:=|:|-|–)\s*\d+(?:\.\d+)?\s*marks?\b[;.]?|"
                          r"\(?\d+(?:\.\d+)?\s*marks?\s*(?:per|of\s+each|for\s+each|each)[^.;)]*\)?|"
                          r"\b(?:\d+|one|two)\s+(?:or\s+more\s+)?projects?\s*[:=–-]\s*\d+(?:\.\d+)?|"
                          r"\bScoring\s*:?[^.]*|\bSlabs?\s*:[^.]*|\bGovernment\s+Project\s*:\s*\d+", re.I)
_REUSE = re.compile(r"over\s+and\s+above|in\s+addition\s+to\s+the\s+projects?\s+(?:submitted|used)|other\s+than\s+the\s+"
                    r"projects?\s+(?:submitted|used)\s+for|not\s+(?:be\s+)?(?:counted|considered)\s+again", re.I)
_STATES = [s for s in P.STATES]


_STATE_CONDITION = re.compile(r"\s*(?:in|across|from)\s+(?:different|two\s+or\s+more|2\s+or\s+more|multiple|various|"
                              r"several)\s+states?\b", re.I)


def condition_text(item: dict[str, Any], min_value: float | None = None, counts_states: bool = False) -> str:
    """The item's conditions without its marking clauses (the PQ judge never sees marks); a minimum project value is
    written in once so that the PQ retrieval reads value documents and its value guard applies."""
    desc = item.get("description") or item.get("source_quote") or item.get("title") or ""
    text = _SLAB_CLAUSE.sub(" ", desc)
    if counts_states:  # the number of states is counted in code; one project cannot show 'different states'
        text = _STATE_CONDITION.sub("", text)
    text = re.sub(r"\s+", " ", text).strip(" ;,")
    if min_value and not re.search(r"value|cost|worth", text, re.I):
        text += f" Each project of value not less than Rs. {min_value / 1e7:g} crore."
    return text


_AMT = re.compile(r"(?:(?:Rs\.?|INR|₹)\s*([\d,]+(?:\.\d+)?)\s*(?:/-)?\s*(crores?|cr\b|lakhs?|lacs?)?|(?<![\d,.])(\d{1,3}"
                  r"(?:,\d{2})+,\d{3})(?:\.\d+)?|([\d,]+(?:\.\d+)?)\s*(crores?|lakhs?|lacs?)\b)", re.I)
_EXCL_NEAR = re.compile(r"(?:excl\w*|exclusives?\s+of|without)\s*(?:of\s+)?(?:GST|tax(?:es)?)|\bbase\b|before\s+(?:GST|tax)", re.I)
_INCL_NEAR = re.compile(r"grand\s+total|\btotal\b|incl\w*|with\s+(?:GST|tax)|\bGST\b|\btax(?:es)?\b", re.I)


def project_value(quotes: list[str]) -> tuple[float, float]:
    """(largest amount that is not tax-inclusive, largest amount of any kind), judged per amount from its own words:
    'Rs X exclusive of GST' / 'Base Rs X + GST' is without tax; an amount next to a total or GST / tax words, or in a
    quote about taxes that does not say it excludes them, counts only as possibly tax-inclusive."""
    clean, anyv = 0.0, 0.0
    for q in quotes:
        taxy = bool(re.search(r"\bGST\b|\btax(?:es)?\b|grand\s+total", q, re.I))
        for m in _AMT.finditer(q):
            raw, unit = (m.group(1), m.group(2)) if m.group(1) else ((m.group(3), None) if m.group(3) else
                                                                      (m.group(4), m.group(5)))
            try:
                v = float(raw.replace(",", ""))
            except (TypeError, ValueError):
                continue
            v *= {"crore": 1e7, "crores": 1e7, "cr": 1e7, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5}.get(
                (unit or "").lower(), 1.0)
            if v < 1e5:
                continue
            before, after = q[max(0, m.start() - 50):m.start()], q[m.end():m.end() + 40]
            anyv = max(anyv, v)
            excl = _EXCL_NEAR.search(before[-30:] + " " + after[:30]) or re.match(r"\s*(?:/-)?\s*(?:\+|plus)\s*(?:GST|"
                                                                                   r"tax)", after, re.I)
            incl = _INCL_NEAR.search(before[-35:])
            if excl and not re.search(r"grand\s+total|=\s*$", before[-30:], re.I):
                clean = max(clean, v)
            elif not incl and not taxy:
                clean = max(clean, v)
    return clean, anyv


def _key(a: dict[str, Any]) -> str:
    return a.get("project_id") or re.sub(r"[^a-z0-9]+", " ", a["project"].lower()).strip()


def _states(text: str) -> set[str]:
    return {s for s in _STATES if re.search(rf"\b{re.escape(s)}\b", text or "", re.I)}


# ---------------------------------------------------------------- firm experience


def experience_item(ctx: Ctx, item: dict[str, Any], scheme: dict[str, Any]) -> dict[str, Any]:
    desc = item.get("description") or ""
    per_project_min = None
    m = re.search(r"value\s*(?:≥|>=|of\s+(?:at\s+least|minimum|not\s+less\s+than))\s*(?:Rs\.?|INR|₹)?\s*([\d.,]+)\s*"
                  r"(crores?|cr|lakhs?|lacs?)", _SLAB_CLAUSE.sub(" ", desc), re.I)
    if m:
        per_project_min = float(m.group(1).replace(",", "")) * (1e7 if m.group(2).lower().startswith("cr") else 1e5)
    option_min = min((o["value"] for b in scheme["bands"] for o in b.get("options") or []), default=None)
    floor = max(v for v in (per_project_min, option_min) if v) if (per_project_min or option_min) else None
    crit = {"id": item["id"], "title": item.get("title"),
            "requirement": condition_text(item, floor, str(scheme.get("unit") or "").startswith("state")),
            "evidence_required": item.get("evidence_required"), "search_keywords": item.get("search_keywords") or [],
            "check_types": ["similar_experience"]}
    bag = EvidenceBag(item["id"])
    parts, info = check_experience(ctx, crit, bag, "similar_experience")
    p = parts[0]
    trace = p.get("trace") or {}
    raws = [r for r in (trace.get("judge_raw"), trace.get("judge_raw_second")) if r]
    out = {"conditions_text": crit["requirement"], "pq_part": {k: p.get(k) for k in ("verdict", "explanation",
                                                                                      "needs_review", "project_count")},
           "retrieval": {k: info.get(k) for k in ("queries", "structured_candidates")}, "bag": bag}
    if not raws:
        out.update(proven=[], possible=[], close=[], readings=[], notes=[p.get("explanation") or "no evidence judged"])
        return out
    text = experience_text(crit)
    lb = lookback(text, ctx.bid_date)
    ref, _ = P.reference_date(text, ctx.bid_date)
    readings = [assess(text, r, bag, window=lb["start"] if lb else None, bid_date=ref, years_n=required_years(text),
                       proof=crit["evidence_required"], alts=p.get("alternatives"), pms_dates={},
                       exclusion=govt_exclusion(crit)) for r in raws]
    by_id = {e["id"]: e for e in bag.items}
    match_sets = []
    for r in readings:
        groups = distinct_projects([a for a in r["assessments"] if a["status"] == "match"], by_id)
        match_sets.append({_key(g[0]): g for g in groups})
    all_keys = set().union(*[set(s) for s in match_sets])
    both = [k for k in all_keys if all(k in s for s in match_sets)]
    one = [k for k in all_keys if k not in both]
    close = sorted({a["project"] for r in readings for a in r["assessments"] if a["status"] == "close"})

    def entry(k: str, status: str, why: list[str]) -> dict[str, Any]:
        group = next(s[k] for s in match_sets if k in s)
        ids = sorted({i for a in group for i in a["evidence_ids"] + a["date_evidence_ids"]})
        quotes = [by_id[i]["quote"] for i in ids if i in by_id]
        clean, anyv = project_value(quotes)
        client_text = " ".join(str(by_id[i].get("client") or "") + " " + by_id[i]["quote"] for i in ids if i in by_id)
        return {"project": group[0]["project"], "project_id": group[0].get("project_id"), "status": status,
                "evidence_ids": ids, "value_without_tax": clean, "value_any": anyv, "dates": group[0]["dates"],
                "states": sorted(_states(client_text)), "why": why, "judge_reason": group[0].get("judge_reason")}
    proven = [entry(k, "proven", ["work type, client type, window, completion proof and value guard pass in both "
                                  "judge readings"]) for k in both]
    possible = [entry(k, "possible", ["the two judge readings disagree on this project"]) for k in one]
    if per_project_min:  # 'value >= X each': a project passing only with tax included is possible, not proven
        for e in list(proven):
            if e["value_without_tax"] < per_project_min <= e["value_any"]:
                proven.remove(e)
                e.update(status="possible", why=e["why"] + [f"reaches ₹{per_project_min / 1e7:g} Cr only with tax "
                                                            "included"])
                possible.append(e)
            elif e["value_any"] < per_project_min:
                proven.remove(e)
    notes = apply_reuse_rule(desc, proven, possible)
    out.update(proven=proven, possible=possible, close=close, readings=[r["verdict"] for r in readings], notes=notes)
    return out


def apply_reuse_rule(desc: str, proven: list[dict], possible: list[dict]) -> list[str]:
    """'Over and above the project submitted for eligibility': that project cannot earn marks here. Which project the
    bidder submits for eligibility is not known, so one proven project (the smallest) moves to possible."""
    if not (_REUSE.search(desc or "") and proven):
        return []
    moved = min(proven, key=lambda e: e["value_without_tax"])
    proven.remove(moved)
    moved["status"] = "possible"
    moved["why"] = list(moved["why"]) + ["the item excludes the project submitted for eligibility; which project is "
                                         "used there is not known"]
    possible.append(moved)
    return ["projects submitted for eligibility cannot be reused here: one counted project is moved to possible until "
            "the eligibility project is known"]


def score_experience(scheme: dict[str, Any], ev: dict[str, Any]) -> tuple[float, float, list[str], str | None]:
    """(proven marks, possible marks, what to confirm, basis)."""
    proven, possible = ev["proven"], ev["possible"]
    confirm = [f"{e['project']}: {'; '.join(e['why'][1:] or e['why'])}" for e in possible]
    if scheme["kind"] == "compound":
        pv = [e["value_without_tax"] for e in proven]
        allv = [max(e["value_any"], e["value_without_tax"]) for e in proven + possible]  # one value per project
        pm, basis = I.compound_marks(scheme, pv)
        am, _ = I.compound_marks(scheme, allv)
        for e in proven:
            if e["value_any"] > e["value_without_tax"]:
                confirm.append(f"{e['project']}: value ₹{e['value_without_tax'] / 1e7:.2f} Cr without tax, "
                               f"₹{e['value_any'] / 1e7:.2f} Cr with tax: confirm the value as the tender defines it")
        return pm, max(0.0, am - pm), confirm, basis
    if str(scheme.get("unit") or "").startswith("state"):
        ps = set().union(*[set(e["states"]) for e in proven]) if proven else set()
        no_state = [e for e in proven if not e["states"]]
        alls = ps | set().union(*[set(e["states"]) for e in possible]) if possible else ps
        pm, basis = I.count_marks(scheme, len(ps))
        am, _ = I.count_marks(scheme, len(alls) + len(no_state))
        confirm += [f"{e['project']}: the client's state is not named in the cited documents" for e in no_state]
        return pm, max(0.0, am - pm), confirm, (f"{len(ps)} state(s): {', '.join(sorted(ps))}" if ps else basis)
    pm, basis = I.count_marks(scheme, len(proven))
    am, _ = I.count_marks(scheme, len(proven) + len(possible))
    return pm, max(0.0, am - pm), confirm, (f"{len(proven)} project(s) counted; {basis}" if basis else None)


# ---------------------------------------------------------------- certificates


def _cert_requirement(label: str) -> str:
    lab = label.replace("Only ", "").strip()
    m = re.search(r"CMMI\s*(?:Level|L|ML)\s*(\d)", lab, re.I)
    if m:
        return f"The bidder should have a valid CMMI Level {m.group(1)} or above appraisal."
    return f"The bidder should have a valid {lab} certificate."


def certification_item(ctx: Ctx, item: dict[str, Any], scheme: dict[str, Any]) -> dict[str, Any]:
    bag = EvidenceBag(item["id"])
    units = []
    unchecked = C.unchecked_parts({"requirement": item.get("description") or ""}, ["certification"])
    for b in scheme["bands"]:
        crit = {"id": item["id"], "requirement": _cert_requirement(b["label"]), "evidence_required": ""}
        parts = C.check_certification(ctx, crit, bag)
        found = any(p.get("evidence_ids") for p in parts)
        ok = parts and all(p["verdict"] == PQ_MEETS for p in parts) and not unchecked
        status = "proven" if ok else ("possible" if found else "not shown")
        units.append({"label": b["label"], "marks": b["marks"], "status": status,
                      "evidence_ids": sorted({i for p in parts for i in p.get("evidence_ids") or []}),
                      "explanation": "; ".join(f"{p['part']}: {p['verdict']} ({p['explanation'][:240]})" for p in parts),
                      "needs_review": [r for p in parts for r in p.get("needs_review") or []]})
    for u in unchecked:
        for x in units:
            if x["status"] == "possible" or x["status"] == "proven":
                x["status"] = "possible"
                x["needs_review"].append(u["unchecked_condition"])
    return {"units": units, "bag": bag, "unchecked": [u["unchecked_condition"] for u in unchecked]}


# ---------------------------------------------------------------- turnover


def turnover_item(ctx: Ctx, item: dict[str, Any], scheme: dict[str, Any]) -> dict[str, Any]:
    desc = item.get("description") or ""
    per = C.fy_period(ctx, desc)
    fys = per["fys"]
    lowest = min(b["lo"] for b in scheme["bands"] if b["lo"] is not None)
    seg = re.search(r"\bfrom\s+[A-Za-z/&\- ]{2,60}?(?:business|services|sector|operations)\b", desc, re.I)
    average = bool(re.search(r"\baverage\b", desc, re.I))
    req = (f"{'Average annual' if average else 'Annual'} turnover of not less than Rs. {lowest / 1e7:g} Cr during "
           f"FY {', '.join(fys)}" + (f" {seg.group(0)}" if seg else "") + ".")
    crit = {"id": item["id"], "requirement": req, "evidence_required": item.get("evidence_required")}
    bag = EvidenceBag(item["id"])
    parts = C.check_turnover(ctx, crit, bag) if fys else []
    by_id = {e["id"]: e for e in bag.items}
    values: dict[str, tuple[float, str]] = {}
    for p in parts[:1]:
        for i in p.get("evidence_ids") or []:
            v = (by_id.get(i) or {}).get("values") or {}
            if v.get("fy") in fys and v.get("amount_inr") is not None and v["fy"] not in values:
                values[v["fy"]] = (float(v["amount_inr"]), i)
    missing = [fy for fy in fys if fy not in values]
    measure = None
    if fys and not missing:
        nums = [values[fy][0] for fy in fys]
        measure = sum(nums) / len(nums) if average else min(nums)
    # the segment ('from IT/ITES business') is proven only when the turnover document itself states it; the PQ
    # check also accepts the MoA's main object, which shows what the company may do, not where its turnover came from
    segment_ok, segment_note = True, None
    if seg:
        words = [w for w in re.findall(r"[A-Za-z]{2,}", seg.group(0)) if w.lower() not in
                 ("from", "business", "services", "sector", "operations", "and", "the")]
        stated = False
        for i in [values[fy][1] for fy in fys if fy in values]:
            e = by_id.get(i) or {}
            _, pages = ctx.doc(e.get("pms_doc_id"), max_chars=60000) if e.get("pms_doc_id") else ({}, {})
            page = pages.get(e.get("page")) or ""
            if re.search(r"turnover[^.]{0,120}\b(?:" + "|".join(map(re.escape, words)) + r")\b", page, re.I):
                stated = True
        segment_ok = stated
        if not stated:
            segment_note = ("the turnover certificate states total turnover (not split by segment)"
                            + (f"; PQ segment check: {parts[1]['explanation']}" if len(parts) > 1 else ""))
    return {"fys": fys, "period_how": per["problem"] or per["how"], "values": {fy: v for fy, (v, _) in values.items()},
            "evidence_ids": [values[fy][1] for fy in fys if fy in values], "missing": missing, "measure": measure,
            "average": average, "segment": seg.group(0) if seg else None, "segment_ok": segment_ok,
            "segment_note": segment_note, "bag": bag, "pq_parts": [{k: p.get(k) for k in ("part", "verdict",
                                                                                          "explanation")} for p in parts]}


# ---------------------------------------------------------------- run


def _evidence(bag: EvidenceBag, ids: list[str]) -> list[dict[str, Any]]:
    keep = set(ids)
    return [{k: e.get(k) for k in ("id", "pms_doc_id", "file_name", "document_type", "page", "quote", "fact",
                                   "supports_part", "extracted_by", "values", "fact_check", "template")}
            for e in bag.items if e["id"] in keep]


def evaluate_item(ctx: Ctx, item: dict[str, Any]) -> dict[str, Any]:
    t0 = time.monotonic()
    kind, why = I.item_type(item)
    maxm = float(item.get("max_marks") or 0)
    row: dict[str, Any] = {"id": item["id"], "title": item.get("title"), "requirement": item.get("description"),
                           "source_quote": item.get("source_quote"), "rfp_page": item.get("rfp_page"),
                           "max_marks": maxm, "type": kind, "type_reason": why, "covered": kind in
                           (I.EXPERIENCE, I.FINANCIAL, I.CERTIFICATION), "verdict": None, "proven_marks": None,
                           "possible_marks": None, "to_confirm": [], "needs_review": [], "conditions": [],
                           "evidence": [], "units": [], "notes": [], "scheme": None}
    if not row["covered"]:
        row["notes"].append(why)
        row["seconds"] = round(time.monotonic() - t0, 2)
        return row
    scheme = I.parse_scheme(item, kind)
    row["scheme"] = {k: scheme[k] for k in ("kind", "bands", "flags", "readable", "unit", "wording")}
    if scheme["flags"]:
        row["needs_review"] += [f"slab: {f}" for f in scheme["flags"]]
    proven = possible = 0.0
    below_lowest = False
    if kind == I.EXPERIENCE:
        ev = experience_item(ctx, item, scheme)
        bag = ev.pop("bag")
        if scheme["readable"]:
            proven, possible, confirm, basis = score_experience(scheme, ev)
            row["to_confirm"] += confirm
            if basis:
                row["notes"].append(f"basis: {basis}")
        else:
            confirm = [f"{e['project']}" for e in ev["proven"] + ev["possible"]]
            if ev["proven"] or ev["possible"]:
                row["to_confirm"].append("marking scheme not read; projects found: " + "; ".join(confirm))
        row["units"] = [{k: e[k] for k in ("project", "project_id", "status", "value_without_tax", "value_any",
                                           "states", "why", "judge_reason", "evidence_ids", "dates")}
                        for e in ev["proven"] + ev["possible"]]
        row["close_not_counted"] = ev.get("close", [])
        row["readings"] = ev.get("readings")
        row["conditions"] = [f"conditions given to the judge: {ev['conditions_text']}",
                             "kind of work and client type: judged twice by the PQ judge (evidence in both orders); a "
                             "project counts as proven only when both readings match it",
                             "look-back window, completion proof, template rule and minimum value: checked in code "
                             "(PQ rules)", "each project counted once (documents, phases and records of one project "
                             "are grouped)"]
        row["needs_review"] += (ev["pq_part"].get("needs_review") or [])
        if proven:
            row["needs_review"].append("proven experience marks: confirm the cited documents before relying on them")
        row["notes"] += ev.get("notes") or []
        row["retrieval"] = ev.get("retrieval")
        ids = sorted({i for u in row["units"] for i in u["evidence_ids"]})
        row["evidence"] = _evidence(bag, ids)
    elif kind == I.CERTIFICATION:
        ev = certification_item(ctx, item, scheme)
        bag = ev.pop("bag")
        for u in ev["units"]:
            if u["status"] == "proven":
                proven += u["marks"]
            elif u["status"] == "possible":
                possible += u["marks"]
                row["to_confirm"].append(f"{u['label']}: {u['explanation'][:200]}")
            row["needs_review"] += u["needs_review"]
        cap = scheme["max_marks"]
        proven = min(proven, cap)
        possible = min(possible, cap - proven)
        row["units"] = ev["units"]
        row["conditions"] = ["certificate type and version, validity on the bid date, holder, and scope where the "
                             "item states one: PQ certificate check per certificate",
                             "an unchecked condition (e.g. an official listing) means not proven"]
        row["evidence"] = _evidence(bag, sorted({i for u in ev["units"] for i in u["evidence_ids"]}))
    else:
        ev = turnover_item(ctx, item, scheme)
        bag = ev.pop("bag")
        m = ev["measure"]
        if m is not None and scheme["readable"]:
            marks, band = I.band_marks(scheme, m)
            if ev["segment_ok"]:
                proven = marks
            else:
                possible = marks
                row["to_confirm"].append(f"turnover must come {ev['segment']}: {ev['segment_note']}")
            lowest = min(b["lo"] for b in scheme["bands"] if b["lo"] is not None)
            below_lowest = m < lowest and ev["segment_ok"]
            row["notes"].append(f"{'average' if ev['average'] else 'lowest'} turnover ₹{m / 1e7:.2f} Cr over FY "
                                f"{', '.join(ev['fys'])} -> {band or 'no slab'}")
        elif ev["missing"]:
            row["to_confirm"].append(f"turnover for FY {', '.join(ev['missing'])} not shown")
        row["units"] = [{"fy": fy, "turnover_inr": v} for fy, v in ev["values"].items()]
        row["conditions"] = [f"financial years: {ev['period_how']}", "turnover per year from the CA certificate / "
                             "audited statements (PQ turnover check)", "segment: " + (ev["segment"] or "none stated")]
        row["pq_parts"] = ev["pq_parts"]
        row["evidence"] = _evidence(bag, ev["evidence_ids"])
    proven = min(proven, maxm)
    possible = min(possible, maxm - proven)
    if not scheme["readable"]:
        proven = possible = 0.0
        row["notes"].append(f"marks not computed: the marking scheme could not be read with certainty; tender "
                            f"wording: {scheme['wording']}")
    row.update(proven_marks=round(proven, 2), possible_marks=round(possible, 2),
               verdict=I.verdict(maxm, proven, possible, below_lowest))
    row["needs_review"] = list(dict.fromkeys(row["needs_review"]))
    row["seconds"] = round(time.monotonic() - t0, 2)
    return row


def run(rubric_path: Path, out_dir: Path, *, use_llm: bool = True, only: list[str] | None = None,
        replay_dirs: list[Path] | None = None, offline: bool = False) -> dict[str, Any]:
    t0 = time.monotonic()
    out_dir.mkdir(parents=True, exist_ok=True)
    rubric = json.loads(Path(rubric_path).read_text(encoding="utf-8"))
    meta = rubric.get("tender_meta") or {}
    bid_text = meta.get("final_submission_date") or meta.get("original_submission_date") or ""
    bid_date = P.parse_bid_date(bid_text)
    pms = ReadOnlyPMS(out_dir / "pms_cache", offline=offline, replay_dirs=replay_dirs)
    llm = QualifyLLM(enabled=use_llm)
    ctx = Ctx(pms, llm, bid_date, meta)
    try:
        C.id_crosscheck(ctx)
    except Exception as error:  # noqa: BLE001
        ctx.id_flags = [f"ID cross-check failed: {error}"]
    rows = []
    for item in rubric.get("tq_criteria") or []:
        if only and item["id"] not in only:
            continue
        try:
            rows.append(evaluate_item(ctx, item))
        except Exception as error:  # noqa: BLE001 - one item failing is reported, never turned into marks
            rows.append({"id": item["id"], "title": item.get("title"), "max_marks": item.get("max_marks"),
                         "type": "error", "covered": False, "verdict": None, "proven_marks": None,
                         "possible_marks": None, "error": f"{type(error).__name__}: {error}"})
    covered = [r for r in rows if r.get("covered") and r.get("verdict")]
    totals = {"covered_items": len(covered), "uncovered_items": len(rows) - len(covered),
              "max_marks_covered": round(sum(float(r["max_marks"] or 0) for r in covered), 2),
              "proven_marks": round(sum(r["proven_marks"] for r in covered), 2),
              "possible_marks": round(sum(r["possible_marks"] for r in covered), 2),
              "note": "totals are over covered items only; uncovered items (key people, product features, committee "
                      "scoring) get no marks here"}
    out = {"schema_version": SCHEMA, "mode": "hybrid" if llm.enabled else "rules_only",
           "generated_at": datetime.now().isoformat(timespec="seconds"),
           "tender": {"title": meta.get("title"), "rubric": str(rubric_path), "bid_date": bid_date.isoformat() if
                      bid_date else None, "bid_date_source": bid_text},
           "totals": totals, "items": rows,
           "metrics": {"seconds": round(time.monotonic() - t0, 1), "llm": llm.metrics(), "pms": dict(pms.stats)}}
    pms.close()
    llm.close()
    (out_dir / "tq_verdicts.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str),
                                              encoding="utf-8")
    (out_dir / "tq_report.md").write_text(report(out), encoding="utf-8")
    return out


def report(out: dict[str, Any]) -> str:
    lines = [f"# Technical scoring: {out['tender']['title']}", "",
             f"Bid date {out['tender']['bid_date']} ('{out['tender']['bid_date_source']}'). Suggested marks only.", "",
             f"**Covered items: {out['totals']['covered_items']}, proven {out['totals']['proven_marks']:g} + possible "
             f"{out['totals']['possible_marks']:g} of {out['totals']['max_marks_covered']:g}.** {out['totals']['note']}.",
             "", "| Item | Type | Max | Verdict | Proven | Possible |", "|---|---|---|---|---|---|"]
    for r in out["items"]:
        lines.append(f"| {r['id']} {str(r.get('title') or '')[:60]} | {r.get('type')} | {r.get('max_marks')} | "
                     f"{r.get('verdict') or '—'} | {r.get('proven_marks') if r.get('proven_marks') is not None else '—'} | "
                     f"{r.get('possible_marks') if r.get('possible_marks') is not None else '—'} |")
    for r in out["items"]:
        lines += ["", f"## {r['id']} {r.get('title')}", "", f"*Type:* {r.get('type')} ({r.get('type_reason')})"]
        if not r.get("covered"):
            continue
        lines.append(f"*Verdict:* {r['verdict']}; proven {r['proven_marks']:g}, possible {r['possible_marks']:g} of "
                     f"{r['max_marks']:g}")
        for n in r.get("notes") or []:
            lines.append(f"- {n}")
        for c in r.get("to_confirm") or []:
            lines.append(f"- to confirm: {c}")
        for c in r.get("needs_review") or []:
            lines.append(f"- needs review: {c}")
        for e in r.get("evidence") or []:
            lines.append(f"- evidence {e['id']}: {e.get('file_name')} p.{e.get('page')} “{' '.join(str(e['quote']).split())[:220]}”")
    return "\n".join(lines) + "\n"
