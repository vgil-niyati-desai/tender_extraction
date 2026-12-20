"""Wave 3-B: Focused same-page / parent-clause fact-completeness enrichment pass.

Audit on VAL8+PROBE6 showed ~80% of non-missing 'facts' failures (multi-category/lot turnover tables
like Cat A/B amounts, financial years 2023-24..2025-26, JV max members & 51% lead share, <5% conflict
exemption, 25% beneficial ownership, escalation factors, validity days, sub-contractor rules, rejection
triggers) sit right on the row's own cited page (or p+1) inside tables or sub-clauses summarized away
during initial extraction.

This module runs a fast batched LLM fact-audit over active bid-stage rows, comparing each row's
`requirement` against its verbatim page excerpt and appending ONLY missing concrete facts verbatim
into `requirement` and `parts` (never altering `rfp_page`, `rfp_sl_no`, or `source_quote`).
"""
from __future__ import annotations

import concurrent.futures as cf
import copy
import re
from typing import Any

from ..settings import RUBRIC_MODEL, Settings
from .gateway import Gateway, GatewayError, parse_json_lenient

FACT_AUDIT_SYSTEM = (
    "You are a senior Indian government procurement auditor checking extracted eligibility rows "
    "against verbatim tender pages so no numeric threshold, year, exemption, or sub-condition is missed. "
    "Return STRICT JSON only."
)

FACT_AUDIT_RULES = """For each extracted eligibility row below, compare its CURRENT REQUIREMENT against its VERBATIM PAGE EXCERPT.
Identify ONLY concrete qualifying details for THAT EXACT CRITERION present in the excerpt that are MISSING from CURRENT REQUIREMENT:
- Multi-category / lot / slab rupee amounts (e.g. Category A Rs 41.05 Cr, Category B Rs 2.80 Cr)
- Exact financial years (e.g. FY 2023-24, 2024-25, 2025-26) or block periods
- Exact percentages, thresholds, counts, capacities, multipliers, or weighting factors (e.g. 0.75, 51%, 25%, 150% of BOQ)
- JV / consortium limits (max members, lead member % share, aggregation rules)
- Exemptions, cutoffs, or relaxations (e.g. <5% shareholding exempt, MSE/startup exemption, sub-contractor allowed)
- Validity periods, notice days, escalation factors (e.g. 1.1 / 1.21 / 1.33), stamp-paper values, required certificate issuer / format name (e.g. Rule 144(xi) GFR, Format T10, Govt/Semi-Govt certificate)
- Explicit rejection / forfeiture triggers (e.g. bid security forfeited, failure leads to rejection, summarily rejected)

STRICT RULES:
1. Copy missing facts VERBATIM from the excerpt as one concise string in "add_facts".
2. NEVER invent anything not printed in the excerpt.
3. NEVER copy details belonging to a DIFFERENT numbered criterion on the same page.
4. If CURRENT REQUIREMENT already contains all concrete facts for that criterion, return "add_facts": "".

Return JSON: {"rows": [{"id": "PQ-...", "add_facts": "..."}]} with one entry per row.

ITEMS:
"""

BATCH_SIZE = 5


def _page_excerpt_for_row(row: dict, pages_by_file: dict[str, dict[int, str]], all_by_page: dict[int, str]) -> str:
    """Build a focused verbatim excerpt from the row's cited page(s) and continuation on p+1."""
    # Determine (file, page) from source_spans first, else rfp_page
    spans = row.get("source_spans") or []
    fname, pno = None, None
    if spans and isinstance(spans[0], dict):
        fname = spans[0].get("file")
        pno = spans[0].get("page")
    if pno is None:
        ref = str(row.get("rfp_page") or "")
        m = re.search(r"p\.(\d+)", ref)
        if m:
            pno = int(m.group(1))
        fname = row.get("source_file") or fname
    if pno is None:
        return str(row.get("clause_text") or "")[:2800]

    def get_txt(f: str | None, pg: int) -> str:
        if f and f in pages_by_file and pg in pages_by_file[f]:
            return pages_by_file[f][pg]
        return all_by_page.get(pg, "")

    p_txt = get_txt(fname, pno)
    prev_txt = get_txt(fname, pno - 1) if pno > 1 else ""
    next_txt = get_txt(fname, pno + 1)
    if not p_txt:
        return str(row.get("clause_text") or "")[:2800]

    # Anchor around source_quote or rfp_sl_no if the page is very long (>3500 chars)
    excerpt = p_txt
    if len(excerpt) > 3600:
        anchor = str(row.get("source_quote") or "")[:50].strip()
        pos = excerpt.lower().find(anchor.lower()) if anchor else -1
        if pos < 0:
            sl = str(row.get("rfp_sl_no") or "").strip()
            pos = excerpt.find(sl) if sl else 0
        lo = max(0, pos - 900)
        hi = min(len(excerpt), pos + 2700)
        excerpt = excerpt[lo:hi]
    if prev_txt and len(excerpt) < 3200:
        excerpt = f"--- [preceding p.{pno - 1}] ---\n" + prev_txt[-700:] + "\n--- [p." + str(pno) + "] ---\n" + excerpt
    if next_txt:
        excerpt = excerpt.rstrip() + f"\n--- [continued p.{pno + 1}] ---\n" + next_txt[:1400]
    return excerpt[:5200]


def enrich_missing_facts(
    rows: list[dict],
    pages: list[dict],
    gw: Gateway,
    cfg: Settings,
    *,
    think: bool = False,
) -> tuple[list[dict], dict[str, Any]]:
    """Run a batched same-page fact-completeness pass over active bid-stage rows."""
    out = [copy.deepcopy(r) for r in rows]
    pages_by_file: dict[str, dict[int, str]] = {}
    all_by_page: dict[int, str] = {}
    for p in pages:
        if not isinstance(p, dict):
            continue
        f, pg, txt = str(p.get("file") or ""), p.get("page"), str(p.get("text") or "")
        if isinstance(pg, int) and txt:
            pages_by_file.setdefault(f, {})[pg] = txt
            all_by_page.setdefault(pg, txt)

    targets = [
        r for r in out
        if isinstance(r, dict)
        and str(r.get("stage") or "bid").lower() in ("", "bid")
        and str(r.get("status") or "active").lower() == "active"
        and r.get("id")
    ]
    if not targets:
        return out, {"checked": 0, "enriched": 0}

    batches = [targets[i:i + BATCH_SIZE] for i in range(0, len(targets), BATCH_SIZE)]
    enriched_log: list[dict] = []

    def run_batch(batch: list[dict]) -> list[tuple[dict, str]]:
        blocks = []
        for r in batch:
            req = re.sub(r"\s+", " ", str(r.get("requirement") or "")).strip()[:700]
            # Include existing parts text so we don't repeat what BDS/Appendix already added
            pts = " ".join(str(pt.get("requirement") or "") for pt in r.get("parts") or [] if isinstance(pt, dict))[:400]
            exc = _page_excerpt_for_row(r, pages_by_file, all_by_page)
            blocks.append(
                f"### {r['id']} | sl={r.get('rfp_sl_no') or '?'} | {r.get('rfp_page') or '?'} | {r.get('title') or ''}\n"
                f"CURRENT REQUIREMENT: {req}" + (f" [Existing parts: {pts}]" if pts else "") + "\n"
                f"VERBATIM PAGE EXCERPT:\n{exc}"
            )
        user = FACT_AUDIT_RULES + "\n\n".join(blocks)
        try:
            res = gw.chat(
                purpose="rubric_fact_enrich",
                section="harvest",
                model=RUBRIC_MODEL,
                max_tokens=3000 if think else 1800,
                temperature=0.0,
                think=think,
                json_mode=True,
                messages=[{"role": "system", "content": FACT_AUDIT_SYSTEM}, {"role": "user", "content": user}],
            )
            if not (res.content or "").strip() or res.finish_reason == "length":
                return []
            ans = parse_json_lenient(res.content)
        except (GatewayError, ValueError):
            return []
        by_id = {str(r["id"]): r for r in batch}
        hits = []
        for item in ans.get("rows") or []:
            if not isinstance(item, dict):
                continue
            rid = str(item.get("id") or "").strip()
            add = re.sub(r"\s+", " ", str(item.get("add_facts") or "")).strip()
            if rid in by_id and len(add) >= 4:
                hits.append((by_id[rid], add[:900]))
        return hits

    with cf.ThreadPoolExecutor(3) as ex:
        for batch_hits in ex.map(run_batch, batches):
            for r, add in batch_hits:
                cur_req = str(r.get("requirement") or "")
                if add.lower() in cur_req.lower():
                    continue
                r["requirement"] = (cur_req.rstrip(". ") + ". " + add).strip() if cur_req else add
                r.setdefault("parts", []).append({
                    "title": "Fact-audit detail (same page)",
                    "rfp_sl_no": r.get("rfp_sl_no"),
                    "rfp_page": r.get("rfp_page"),
                    "requirement": add,
                })
                enriched_log.append({"id": r["id"], "title": str(r.get("title") or "")[:40], "added": add[:120]})

    return out, {"checked": len(targets), "enriched": len(enriched_log), "calls": len(batches), "log": enriched_log}
