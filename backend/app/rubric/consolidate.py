"""High-precision post-harvest consolidation for active bid-stage eligibility rows.

1. `filter_other_noise`: ultra-conservative gate on harvested category=='other' boilerplate rows.
2. `consolidate_bid_rows`: general Indian procurement duplicate-merge and document-checklist-stub
   consolidation across BOTH table (`[T]`) and harvested (`[H]`) active bid-stage rows using
   `RUBRIC_STRONG_MODEL`. Preserves all merged details in `parts[]`, protects core pass/fail
   categories from accidental retag, and guards against merging ITB clauses into Annex/Form stubs.
"""
from __future__ import annotations

import copy
import re
from typing import Any

from ..settings import RUBRIC_STRONG_MODEL, Settings
from .gateway import Gateway, GatewayError, parse_json_lenient
from .unanswered import note_gap, why_not
from .relations import ask_relations, fold_version, in_eligibility_list, restates, settle, signatory_authority

OTHER_FILTER_SYSTEM = "You filter harvested tender clauses categorized as 'other'. Return STRICT JSON only."

OTHER_FILTER_RULES = """Each row below was harvested from a tender with category='other' and tagged stage='bid'.
Retag ONLY unmistakable non-eligibility boilerplate away from 'bid':
- 'submission': single bid / one bid per bidder (unless part of a JV/conflict table), no conditional or
  alternative bids, no personal conditions, completeness of information, generic 'pre-qualification compliance'
  wrapper, commissions/gratuities disclosure, DSC / digital signature, e-procurement portal registration,
  PoA signing undertaking, covering letter, Integrity Pact signing formality (unless the tender calls signing it a
  qualifying requirement), bank references, bid validity, or a blank
  format/proforma table listing ('Details of ongoing litigation format').
- 'post_award': post-award contract execution obligations, insurance, defect liability, ethics/anti-corruption
  during contract execution, material brand/make lists.
- 'none': employer evaluation/award procedure, tie-breaking, information only, or sample form text.
- 'bid': KEEP as 'bid' if it is a genuine pass/fail bidder requirement or fee/validity/declaration condition
  (e.g., tender fee / bid document cost, EMD / bid security, mandatory affidavits and undertakings about the
  bidder or its product, of
  non-blacklisting / near relations / not an employee / correctness, land-border, conflict of interest,
  disqualification for misrepresentation, no pending/incomplete work, proprietary item certificate, legal
  status, financial/technical threshold, licence, tendering limit).
When in doubt, ALWAYS keep 'bid'.
Return {"rows": [{"id": "PQ-H...", "stage": "bid|submission|post_award|none"}]}.

ROWS:
"""

CONSOL_SYSTEM = (
    "You are a senior Indian public-procurement auditor removing duplicate rows and non-threshold "
    "document-checklist stubs from a tender's bid-stage eligibility list. Return STRICT JSON only."
)

CONSOL_RULES = """Inspect all active bid-stage eligibility rows below from ONE Indian government tender.

DO ONLY THESE TWO HIGH-PRECISION CLEAN-UPS:

1. MERGE EXACT DUPLICATES / RESTATEMENTS OF THE SAME CRITERION ("merges"):
   - Merge when TWO rows state the SAME underlying eligibility criterion in two different sections or files of the tender:
     * A "Qualification Information" / bidder-information document-checklist line (listing documents to furnish for turnover, similar works, equipment, personnel, financial statements, etc.) AND the actual Qualification Threshold clause stating the numeric minimum -> ALWAYS merge the checklist stub (`from_id`) INTO the richer threshold clause (`into_id`)!
     * The SAME criterion repeated in a summary NIT / Notice / Hindi NIT AND in the main ITB / SBD / Qualification section -> merge the shorter/summary duplicate (`from_id`) into the richer defining row (`into_id`)!
     * The EXACT SAME statutory document repeated identically for enlisted vs un-enlisted contractors in a single NIT cover-1 checklist (e.g. Enlisted GST + Un-enlisted GST, Enlisted EPF + Un-enlisted EPF) -> merge into ONE row!
     * NEVER merge Manufacturer/OEM/Importer eligibility clauses with Authorised Distributor/Dealer eligibility clauses (they are SEPARATE bidder-class clauses with separate clause numbers and thresholds!).
     * NEVER merge distinct product/quality standard clauses (e.g. ISO 9001 vs EN ISO 13485 vs USFDA/CE vs IEC 80601 vs CDSCO vs BIS), and NEVER merge a special eligibility annexure into a general JV/registration clause!
     * Sub-clauses that are merely fragments or supporting-certificate lines of a single parent criterion (e.g. individual expert roles split out from a single Key Personnel eligibility clause, or a certificate-format/annexure restatement of an ITB clause) -> merge the child/form restatement (`from_id`) into the main parent ITB/Qualification criterion (`into_id`)!
   - NEVER merge genuinely DIFFERENT criteria:
     * Do NOT merge Legal Status/Constitution with Power of Attorney!
     * Do NOT merge PAN with GST, Turnover with Net Worth, Solvency with Bid Capacity, Equipment with Key Personnel, Conflict of Interest with Blacklisting, Electrical/Trade Licence with Contractor Registration Class, JV general eligibility rules with JV quantitative aggregation rules, or two distinct product/quality certifications.

2. RETAG UNMISTAKABLE NON-QUALIFICATION CHECKLIST / PROCEDURAL STUBS ("retag" -> "submission"):
   - ONLY retag rows that impose NO pass/fail bidder qualification threshold and are purely informational, administrative, or bid-submission formalities:
     e.g., Banker Reference / Authority to seek references, Subcontracting proposal/information form, Construction Programme / Work Methodology / QMP submission, Litigation/Arbitration history info form (unless it specifies a disqualification bar), Provision of Supplemental Information, Employer Verification-of-Claims procedure, Generic "compliance with government orders / pre-qualification procedure" wrapper, Possession of standard schedule of rates / reference manual, Bid Validity period restated in a checklist, Character Certificate, General agreement to follow guidelines, or purely procedural portal/DSC/fee-receipt instructions where EMD is already separate.
   - NEVER retag ANY real pass/fail qualification criterion (Legal Status/Constitution, Annual Turnover, Net Worth, Solvency/Credit Line, Similar Work Experience, Bid Capacity, EMD/Bid Security, Contractor Registration/Class, PAN, GST, EPF, ESIC, ITR, Equipment/Machinery, Key Personnel, Non-Blacklisting/Debarment, Conflict of Interest, Land-Border Restriction, Joint Venture eligibility/aggregation, Mandatory Affidavits/Undertakings, Site Visit, OEM Authorization, Product/Quality Certifications, Local Content / Make in India, Service Centre / Presence).

Return JSON:
{"merges": [{"from_id": "PQ-...", "into_id": "PQ-...", "reason": "..."}],
 "retag": [{"id": "PQ-...", "stage": "submission|none", "reason": "..."}]}

ROWS:
"""

_CORE_PROTECT_RETAG = {
    "legal_entity", "turnover", "net_worth", "solvency", "bid_capacity",
    "experience_similar_works", "technical_capacity", "equipment", "personnel",
    "bid_security", "non_blacklisting", "blacklisting_debarment",
    "tax_registration", "epf_esic", "registration_class",
    "conflict_of_interest", "land_border", "land_border_restriction",
    "joint_venture", "jv_consortium", "oem_authorization", "product_certification",
}
_ANNEX_SL_RE = re.compile(r"(?i)^\s*(?:annex|form|schedule|appendix|format|t\d+\b)")
_CLAUSE_SL_RE = re.compile(r"^\s*\d+(?:\.\d+)+")
_MFR_RE = re.compile(r"(?i)\b(?:manufacturer|importer|oem)\b")
_DIST_RE = re.compile(r"(?i)\b(?:distributor|dealer|authorised\s+agent|authorized\s+agent)\b")
_STD_RE = re.compile(r"(?i)\b(?:usfda|fda\s*510|eu[- ]?ce|\bce\b|iec\s*\d{4,}|iso\s*13485|iso\s*9001|cdsco|bis\b|rohs)\b")
_AMOUNT_RE = re.compile(r"(?i)(?:(?:\brs\.?|\binr|₹)\s*\d|\d[\d,.]*\s*(?:lakh|lac|crore|cr\b|%|percent))")


def states_a_rule(row: dict) -> bool:
    from .harvest import states_a_rule as rule  # noqa: PLC0415

    return rule(row)


def filter_other_noise(
    rows: list[dict],
    gw: Gateway,
    cfg: Settings,
) -> tuple[list[dict], dict[str, Any]]:
    """Conservatively retag unmistakable boilerplate among harvested category=='other' bid rows."""
    out = [copy.deepcopy(r) for r in rows]
    cands = []
    for r in out:
        if not isinstance(r, dict):
            continue
        rid = str(r.get("id") or "")
        if not (r.get("harvested") or rid.startswith("PQ-H")):
            continue
        if str(r.get("stage") or "bid").lower() != "bid":
            continue
        cat = r.get("category")
        cat_s = str(cat[0] if isinstance(cat, list) and cat else cat or "other").lower()
        if cat_s == "other" and not states_a_rule(r):
            cands.append(r)

    if not cands:
        return out, {"checked": 0, "retagged": 0}

    lines = [
        f"- {r['id']} | sl={r.get('rfp_sl_no') or '?'} | {r.get('rfp_page') or '?'} | "
        f"{str(r.get('title') or '')[:80]} :: {re.sub(r'\s+', ' ', str(r.get('requirement') or ''))[:300]}"
        for r in cands
    ]
    try:
        res = gw.chat(
            purpose="rubric_other_gate",
            section="harvest",
            model=RUBRIC_STRONG_MODEL,
            max_tokens=1500,
            temperature=0.0,
            think=False,
            json_mode=True,
            messages=[
                {"role": "system", "content": OTHER_FILTER_SYSTEM},
                {"role": "user", "content": OTHER_FILTER_RULES + "\n".join(lines)},
            ],
        )
    except GatewayError as error:
        note_gap(gw, "rubric_other_gate", len(cands), why=why_not(error))
        return out, {"checked": len(cands), "retagged": 0, "error": "gateway"}

    if res.finish_reason == "length" or not (res.content or "").strip():
        note_gap(gw, "rubric_other_gate", len(cands), why=why_not(finish_reason=res.finish_reason))
        return out, {"checked": len(cands), "retagged": 0, "error": "empty_or_length"}

    try:
        ans = parse_json_lenient(res.content)
    except ValueError:
        note_gap(gw, "rubric_other_gate", len(cands), why=why_not())
        return out, {"checked": len(cands), "retagged": 0, "error": "not_json"}

    by_id = {str(r["id"]): r for r in cands}
    changed: list[dict] = []
    for item in ans.get("rows") or []:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("id") or "").strip()
        st = str(item.get("stage") or "").strip().lower()
        if rid in by_id and st in ("submission", "post_award", "none"):
            changed.append({"id": rid, "title": str(by_id[rid].get("title") or "")[:50], "to": st})
            by_id[rid]["stage"] = "submission" if st == "none" else st  # never deleted: a condition misjudged here stays visible

    final = out
    if not any(str(r.get("stage") or "bid").lower() in ("", "bid") for r in final):
        return rows, {"checked": len(cands), "retagged": 0, "aborted": "would_empty_bid"}
    return final, {"checked": len(cands), "retagged": len(changed), "changed": changed}


def consolidate_bid_rows(
    rows: list[dict],
    gw: Gateway,
    cfg: Settings,
) -> tuple[list[dict], dict[str, Any]]:
    """Merge duplicate/checklist rows and retag unmistakable non-threshold stubs across all bid rows."""
    out = [copy.deepcopy(r) for r in rows]
    bid_rows = [
        r for r in out
        if isinstance(r, dict)
        and str(r.get("stage") or "bid").lower() in ("", "bid")
        and str(r.get("status") or "active").lower() == "active"
        and r.get("id")
    ]
    if len(bid_rows) < 6:
        return out, {"checked": len(bid_rows), "merged": 0, "retagged": 0}

    lines = []
    for r in bid_rows:
        tag = "[H]" if r.get("harvested") else "[T]"
        cat = r.get("category")
        cat_s = str(cat[0] if isinstance(cat, list) and cat else cat or "other")
        req = re.sub(r"\s+", " ", str(r.get("requirement") or ""))[:280]
        lines.append(f"- {r['id']} {tag} | sl={r.get('rfp_sl_no') or '?'} | {r.get('rfp_page') or '?'} | cat={cat_s} | {r.get('title') or ''} :: {req}")

    try:
        res = gw.chat(
            purpose="rubric_consolidate",
            section="harvest",
            model=RUBRIC_STRONG_MODEL,
            max_tokens=3000,
            temperature=0.0,
            think=False,
            json_mode=True,
            messages=[
                {"role": "system", "content": CONSOL_SYSTEM},
                {"role": "user", "content": CONSOL_RULES + "\n".join(lines)},
            ],
        )
    except GatewayError as error:
        note_gap(gw, "rubric_consolidate", len(bid_rows), why=why_not(error))
        return out, {"checked": len(bid_rows), "merged": 0, "retagged": 0, "error": "gateway"}

    if res.finish_reason == "length" or not (res.content or "").strip():
        note_gap(gw, "rubric_consolidate", len(bid_rows), why=why_not(finish_reason=res.finish_reason))
        return out, {"checked": len(bid_rows), "merged": 0, "retagged": 0, "error": "empty_or_length"}

    try:
        ans = parse_json_lenient(res.content)
    except ValueError:
        note_gap(gw, "rubric_consolidate", len(bid_rows), why=why_not())
        return out, {"checked": len(bid_rows), "merged": 0, "retagged": 0, "error": "not_json"}

    by_id = {str(r.get("id")): r for r in out if isinstance(r, dict) and r.get("id")}
    dropped: set[str] = set()
    redir: dict[str, str] = {}
    merges_done: list[dict] = []
    retags_done: list[dict] = []

    def resolve(x: str) -> str:
        seen: set[str] = set()
        while x in redir and x not in seen:
            seen.add(x)
            x = redir[x]
        return x

    for m in ans.get("merges") or []:
        if not isinstance(m, dict):
            continue
        fid = str(m.get("from_id") or "").strip()
        tid_ = resolve(str(m.get("into_id") or "").strip())
        if not fid or not tid_ or fid == tid_ or fid in dropped or fid not in by_id or tid_ not in by_id:
            continue
        s, into = by_id[fid], by_id[tid_]
        f_sl, t_sl = str(s.get("rfp_sl_no") or ""), str(into.get("rfp_sl_no") or "")
        st_l, it_l = str(s.get("title") or "").lower(), str(into.get("title") or "").lower()
        s_blob = f"{st_l} {str(s.get('applies_to_bidder_type') or '').lower()}"
        i_blob = f"{it_l} {str(into.get('applies_to_bidder_type') or '').lower()}"
        # Guard A: NEVER merge Manufacturer/Importer rows with Authorised Distributor/Dealer rows
        s_mfr, s_dist = bool(_MFR_RE.search(s_blob)), bool(_DIST_RE.search(s_blob))
        i_mfr, i_dist = bool(_MFR_RE.search(i_blob)), bool(_DIST_RE.search(i_blob))
        if (s_mfr and not s_dist and i_dist and not i_mfr) or (s_dist and not s_mfr and i_mfr and not i_dist):
            continue
        # Guard C: NEVER merge rows with distinct technical/product standards or SPEC-* labels
        if f_sl.upper().startswith("SPEC-") or t_sl.upper().startswith("SPEC-"):
            continue
        s_stds = {x.lower().replace(" ", "") for x in _STD_RE.findall(f"{s.get('title') or ''} {str(s.get('requirement') or '')[:260]}")}
        i_stds = {x.lower().replace(" ", "") for x in _STD_RE.findall(f"{into.get('title') or ''} {str(into.get('requirement') or '')[:260]}")}
        if s_stds and i_stds and s_stds.isdisjoint(i_stds):
            continue
        # Guard B: Prefer primary table [T] row over harvested [H] row ONLY when [T] is at least as rich
        # (or carries a currency/% threshold), so a [T] checklist stub never swaps ahead of a richer [H] threshold.
        s_is_h = bool(s.get("harvested") or fid.startswith("PQ-H"))
        i_is_h = bool(into.get("harvested") or tid_.startswith("PQ-H"))
        req_s_txt = str(s.get("requirement") or "")
        req_i_txt = str(into.get("requirement") or "")
        if (_ANNEX_SL_RE.search(t_sl) and _CLAUSE_SL_RE.search(f_sl)) or (
            (not s_is_h and i_is_h)
            and len(req_s_txt) >= 90
            and (len(req_s_txt) >= len(req_i_txt) or bool(_AMOUNT_RE.search(req_s_txt)))
        ):
            fid, tid_ = tid_, fid
            s, into = into, s
            st_l, it_l = it_l, st_l
        # Never swallow Legal Status / Constitution into Power of Attorney
        if ("legal status" in st_l or "constitution" in st_l) and "power of attorney" in it_l and "legal status" not in it_l:
            continue
        # only a restatement may be folded (the matcher reads `requirement`, never `parts`): another version of the same
        # condition is kept as a version, a different condition stays a row
        if not restates(str(s.get("requirement") or ""), into):
            rel = ask_relations([into, s], [1], gw).get(1) or {"relation": "different"}
            rel["relation"], s_stricter, diff = settle(s, into, rel["relation"], rel.get("stricter") == 1, rel.get("difference") or "")
            if rel["relation"] == "version":
                fold_version(into, s, s_stricter, diff)
                dropped.add(fid)
                redir[fid] = tid_
                merges_done.append({"from": fid, "into": tid_, "as": "version"})
            if rel["relation"] != "same":
                continue
        req_s = str(s.get("requirement") or "").strip()
        if req_s:
            into.setdefault("parts", []).append({
                "title": s.get("title"),
                "rfp_sl_no": s.get("rfp_sl_no"),
                "rfp_page": s.get("rfp_page"),
                "requirement": req_s,
            })
        for pt in s.get("parts") or []:
            if isinstance(pt, dict):
                into.setdefault("parts", []).append(copy.deepcopy(pt))
        for lf in ("personnel", "equipment", "certifications", "derived_values"):
            if isinstance(s.get(lf), list) and s[lf]:
                into[lf] = (into.get(lf) or []) + copy.deepcopy(s[lf])
        dropped.add(fid)
        redir[fid] = tid_
        merges_done.append({"from": fid, "into": tid_})

    for rt in ans.get("retag") or []:
        if not isinstance(rt, dict):
            continue
        rid = str(rt.get("id") or "").strip()
        st = str(rt.get("stage") or "").strip().lower()
        if rid not in by_id or rid in dropped or st not in ("submission", "none"):
            continue
        r = by_id[rid]
        cat = r.get("category")
        cat_s = str(cat[0] if isinstance(cat, list) and cat else cat or "other").lower()
        blob = f"{r.get('title') or ''} {str(r.get('requirement') or '')[:140]}".lower()
        if cat_s in _CORE_PROTECT_RETAG and not re.search(r"bid\s+validity|statement\s+of\s+legal\s+capacity|verification\s+of", blob):
            continue
        if states_a_rule(r) or signatory_authority(r) and in_eligibility_list(r, out):
            continue  # who signs, asked as an item of the eligibility list: a condition like its neighbours
        retags_done.append({"id": rid, "title": str(r.get("title") or "")[:60], "to": st})
        r["stage"] = "submission"  # 'none' too: never deleted, a condition misjudged here stays visible

    final = [r for r in out if str(r.get("id") or "") not in dropped]
    if not any(str(r.get("stage") or "bid").lower() in ("", "bid") for r in final):
        return rows, {"checked": len(bid_rows), "merged": 0, "retagged": 0, "aborted": "would_empty_bid"}
    return final, {"checked": len(bid_rows), "merged": len(merges_done), "retagged": len(retags_done), "merges": merges_done, "retags": retags_done}
