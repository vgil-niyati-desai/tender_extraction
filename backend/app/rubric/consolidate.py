"""Wave 3-A4: Ultra-conservative noise filter for harvested bid rows categorized as 'other'.

Mini bake-off W3-A1..A4 showed:
- Aggressive cross-row merging or retagging typed qualification categories hurts recall (-3 to -5 checks per
  wrong merge/retag vs -1 for an extra row).
- Restricting a single fast call strictly to harvested [H] rows with category=='other' (and preserving
  real criteria like tender fee, bid validity, affidavits, disqualification) cuts extra-row noise with
  near-100% precision in ~1s/tender.
"""
from __future__ import annotations

import copy
import re
from typing import Any

from ..settings import RUBRIC_MODEL, Settings
from .gateway import Gateway, GatewayError, parse_json_lenient

OTHER_FILTER_SYSTEM = "You filter harvested tender clauses categorized as 'other'. Return STRICT JSON only."

OTHER_FILTER_RULES = """Each row below was harvested from a tender with category='other' and tagged stage='bid'.
Retag ONLY unmistakable non-eligibility boilerplate away from 'bid':
- 'submission': single bid / one bid per bidder (unless part of a JV/conflict table), no conditional or
  alternative bids, no personal conditions, completeness of information, generic 'pre-qualification compliance'
  wrapper, commissions/gratuities disclosure, DSC / digital signature, e-procurement portal registration,
  PoA signing undertaking, covering letter, Integrity Pact signing formality, bank references, or a blank
  format/proforma table listing ('Details of ongoing litigation format').
- 'post_award': post-award contract execution obligations, insurance, defect liability, ethics/anti-corruption
  during contract execution, material brand/make lists.
- 'none': employer evaluation/award procedure, tie-breaking, information only, or sample form text.
- 'bid': KEEP as 'bid' if it is a genuine pass/fail bidder requirement or fee/validity/declaration condition
  (e.g., tender fee / bid document cost, EMD / bid security, bid validity, mandatory affidavits of
  non-blacklisting / near relations / not an employee / correctness, land-border, conflict of interest,
  disqualification for misrepresentation, no pending/incomplete work, proprietary item certificate, legal
  status, financial/technical threshold, licence, tendering limit).
When in doubt, ALWAYS keep 'bid'.
Return {"rows": [{"id": "PQ-H...", "stage": "bid|submission|post_award|none"}]}.

ROWS:
"""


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
        if cat_s == "other":
            cands.append(r)

    if not cands:
        return out, {"checked": 0, "retagged": 0}

    lines = [
        f"- {r['id']} | sl={r.get('rfp_sl_no') or '?'} | {r.get('rfp_page') or '?'} | "
        f"{str(r.get('title') or '')[:80]} :: {re.sub(r'\\s+', ' ', str(r.get('requirement') or ''))[:300]}"
        for r in cands
    ]
    try:
        res = gw.chat(
            purpose="rubric_other_gate",
            section="harvest",
            model=RUBRIC_MODEL,
            max_tokens=1500,
            temperature=0.0,
            think=False,
            json_mode=True,
            messages=[
                {"role": "system", "content": OTHER_FILTER_SYSTEM},
                {"role": "user", "content": OTHER_FILTER_RULES + "\n".join(lines)},
            ],
        )
    except GatewayError:
        return out, {"checked": len(cands), "retagged": 0, "error": "gateway"}

    if res.finish_reason == "length" or not (res.content or "").strip():
        return out, {"checked": len(cands), "retagged": 0, "error": "empty_or_length"}

    try:
        ans = parse_json_lenient(res.content)
    except ValueError:
        return out, {"checked": len(cands), "retagged": 0, "error": "not_json"}

    by_id = {str(r["id"]): r for r in cands}
    drop: set[str] = set()
    changed: list[dict] = []
    for item in ans.get("rows") or []:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("id") or "").strip()
        st = str(item.get("stage") or "").strip().lower()
        if rid in by_id and st in ("submission", "post_award", "none"):
            changed.append({"id": rid, "title": str(by_id[rid].get("title") or "")[:50], "to": st})
            if st == "none":
                drop.add(rid)
            else:
                by_id[rid]["stage"] = st

    final = [r for r in out if str(r.get("id") or "") not in drop]
    if not any(str(r.get("stage") or "bid").lower() in ("", "bid") for r in final):
        return rows, {"checked": len(cands), "retagged": 0, "aborted": "would_empty_bid"}
    return final, {"checked": len(cands), "retagged": len(changed), "changed": changed}
