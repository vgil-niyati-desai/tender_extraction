"""Post-validation full-page fact-completeness and structured-table enrichment pass.

Runs after validation (so `source_spans` and `rfp_page` point to verified pages) on `RUBRIC_STRONG_MODEL`,
reading FULL `p0` + `p+1` (plus `p+2` for multi-page clauses and Appendix/Annexure tables for equipment
and personnel rows) and writing missing concrete facts verbatim into `requirement` + `parts` and
structured `personnel`/`equipment` lists.
"""
from __future__ import annotations

import concurrent.futures as cf
import copy
import re
from typing import Any

from ..settings import RUBRIC_STRONG_MODEL, Settings
from .gateway import Gateway, GatewayError, parse_json_lenient

FACT_AUDIT_SYSTEM = (
    "You are a senior Indian public-procurement auditor checking each extracted eligibility row "
    "against verbatim tender pages so NO numeric threshold, duration, validity, percentage, exemption, "
    "certificate issuer, rejection trigger, or personnel/equipment table item is missing. "
    "Return STRICT JSON only. Output ONLY concise verbatim factual text — NO commentary or meta-notes."
)

FACT_AUDIT_RULES = """Compare each extracted eligibility row's CURRENT REQUIREMENT against its VERBATIM EXCERPT from the tender.

1. "add_facts": Copy EVERY concrete qualifying detail for THAT EXACT CRITERION present in the excerpt that is MISSING from CURRENT REQUIREMENT:
   - Multi-category / lot / slab rupee amounts, percentages, multipliers, equity shares, or weighting factors (e.g. minimum equity %, % of estimated cost, ownership thresholds, exemption cutoffs, EMD %)
   - Validity periods (e.g. bid/EMD validity in days, bank guarantee validity), minimum counts/years/fees, escalation/updating factors, and conditional thresholds (e.g. span/length triggers or relaxation thresholds)
   - Stamp-paper denomination, required certificate issuer/authority/format/manual reference, payment mode, and receipt requirements
   - Special rules, exemptions, liabilities, and rejection/forfeiture triggers (e.g. sub-contractor allowance, jointly and severally liable, insolvency/debarment bars, third-party restrictions, bid security forfeiture, scope exclusions/inclusions)
   - Output ONLY concise verbatim facts (NEVER meta-commentary like "the prompt asks..." or "text is cut off").
   - NEVER invent anything not printed verbatim in the excerpt. NEVER copy facts from a DIFFERENT numbered criterion.
   - If nothing is missing, return "".

2. "personnel": ONLY if the row is a Key Personnel / Technical Staff criterion AND the excerpt prints a table or list of required roles/staff:
   return [{"role": "...", "count": 1, "qualification": "...", "experience_years": 5, "max_age": 65}] (omit null fields; [] if not a personnel row or none printed).

3. "equipment": ONLY if the row is an Equipment / Machinery / Lab Equipment criterion AND the excerpt prints a table or list of required equipment/lab items:
   return [{"name": "...", "count": 1}] (include BOTH construction plant AND lab/field-testing equipment if listed; [] if not an equipment row or none printed).

Return JSON: {"rows": [{"id": "PQ-...", "add_facts": "...", "personnel": [...], "equipment": [...]}]}

ITEMS:
"""

BATCH_SIZE = 3


def _parse_file_page(row: dict) -> tuple[str | None, int | None]:
    spans = row.get("source_spans") or []
    if spans and isinstance(spans[0], dict) and spans[0].get("page"):
        return spans[0].get("file"), int(spans[0]["page"])
    ref = str(row.get("rfp_page") or "")
    m = re.search(r"(.+?)\s+p\.(\d+)", ref)
    if m:
        return m.group(1).strip(), int(m.group(2))
    m2 = re.search(r"p\.(\d+)", ref)
    if m2:
        return row.get("source_file"), int(m2.group(1))
    return None, None


def _find_appendix_table_pages(pages_by_file: dict[str, dict[int, str]], kind: str) -> str:
    pat = (
        re.compile(r"(?i)(?:list\s+of\s+(?:key\s+)?(?:plant|equipment|machinery)|field\s+testing\s+lab|sieve\s+set|concrete\s+mixer|hot\s+mix|vibratory\s+roller)")
        if kind == "equipment"
        else re.compile(r"(?i)(?:key\s+person(?:nel|al)|technical\s+personnel|project\s+manager|site\s+engineer|degree\s+holder|diploma\s+holder|team\s+leader)")
    )
    hits = []
    for fname, pmap in pages_by_file.items():
        for pg, txt in sorted(pmap.items()):
            ms = pat.findall(txt)
            if len(ms) >= 2 and re.search(r"\d", txt):
                hits.append((len(ms), fname, pg, txt))
    hits.sort(reverse=True)
    return "\n".join(f"--- [Table/Appendix {fn} p.{pg}] ---\n{tx[:3200]}" for _, fn, pg, tx in hits[:2])


def own_facts(add: str, row: dict, rows: list[dict], excerpt: str) -> str:
    """The sentences of a fact-audit answer that belong to this row: printed in the excerpt, not in the row already, and
    not the text of another row (a neighbouring clause or a note that is a condition of its own)."""
    flat = lambda t: re.sub(r"[^a-z0-9%]+", " ", str(t or "").lower()).strip()  # noqa: E731
    page, have = flat(excerpt), flat(row.get("requirement"))
    others = [flat(" ".join(str(o.get(k) or "") for k in ("requirement", "source_quote"))) for o in rows
              if o is not row and o.get("id") != row.get("id")]
    kept = []
    for part in re.split(r"(?<=[.;])\s+(?=[A-Z(\u20b9\d])", add):
        f = flat(part)
        if len(f) < 4 or f in have or f not in page:
            continue
        if len(f) >= 25 and any(f in o for o in others):
            continue
        kept.append(part.strip())
    return " ".join(kept)


def enrich_missing_facts(
    rows: list[dict],
    pages: list[dict],
    gw: Gateway,
    cfg: Settings,
    *,
    think: bool = False,
) -> tuple[list[dict], dict[str, Any]]:
    """Run a batched full-page fact-completeness pass over active bid-stage rows."""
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

    def get_txt(f: str | None, pg: int) -> str:
        if f and f in pages_by_file and pg in pages_by_file[f]:
            return pages_by_file[f][pg]
        if f:
            for k, v in pages_by_file.items():
                if (f in k or k in f) and pg in v:
                    return v[pg]
        return all_by_page.get(pg, "")

    equip_extra = _find_appendix_table_pages(pages_by_file, "equipment")
    pers_extra = _find_appendix_table_pages(pages_by_file, "personnel")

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

    def run_batch(batch: list[dict]) -> list[tuple[dict, dict]]:
        blocks = []
        for r in batch:
            fname, pno = _parse_file_page(r)
            cat = r.get("category")
            cat_s = str(cat[0] if isinstance(cat, list) and cat else cat or "other").lower()
            req = re.sub(r"\s+", " ", str(r.get("requirement") or "")).strip()[:800]
            pts = " ".join(str(pt.get("requirement") or "") for pt in r.get("parts") or [] if isinstance(pt, dict))[:500]
            exc = ""
            if pno is not None:
                p0 = get_txt(fname, pno)
                p_prev = get_txt(fname, pno - 1) if pno > 1 else ""
                p_next = get_txt(fname, pno + 1)
                p_next2 = get_txt(fname, pno + 2)
                if p0:
                    exc = f"--- [{fname or ''} p.{pno}] ---\n{p0[:6000]}"
                    if p_prev and len(exc) < 5500:
                        exc = f"--- [prev p.{pno - 1}] ---\n{p_prev[-800:]}\n" + exc
                    if p_next:
                        exc += f"\n--- [next p.{pno + 1}] ---\n{p_next[:5000]}"
                    if p_next2 and cat_s in ("land_border", "experience_similar_works", "bid_security", "conflict_of_interest", "joint_venture", "equipment", "personnel"):
                        exc += f"\n--- [next+2 p.{pno + 2}] ---\n{p_next2[:2500]}"
            if not exc:
                exc = str(r.get("clause_text") or "")[:3600]
            if cat_s == "equipment" and equip_extra:
                exc += "\n" + equip_extra[:4500]
            elif cat_s == "personnel" and pers_extra:
                exc += "\n" + pers_extra[:4500]
            blocks.append(
                f"### {r['id']} | sl={r.get('rfp_sl_no') or '?'} | {r.get('rfp_page') or '?'} | cat={cat_s} | {r.get('title') or ''}\n"
                f"CURRENT REQUIREMENT: {req}" + (f" [Existing parts: {pts}]" if pts else "") + "\n"
                f"EXISTING personnel={len(r.get('personnel') or [])} equipment={len(r.get('equipment') or [])}\n"
                f"VERBATIM EXCERPT:\n{exc[:12000]}"
            )
        user = FACT_AUDIT_RULES + "\n\n".join(blocks)
        try:
            res = gw.chat(
                purpose="rubric_fact_enrich",
                section="harvest",
                model=RUBRIC_STRONG_MODEL,
                max_tokens=3200 if think else 2800,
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
        text_of = {str(r["id"]): b for r, b in zip(batch, blocks)}
        hits = []
        for item in ans.get("rows") or []:
            if not isinstance(item, dict):
                continue
            rid = str(item.get("id") or "").strip()
            if rid in by_id:
                excerpt = text_of[rid].split("VERBATIM EXCERPT:", 1)[-1]
                hits.append((by_id[rid], dict(item, add_facts=own_facts(str(item.get("add_facts") or ""), by_id[rid], out, excerpt))))
        return hits

    with cf.ThreadPoolExecutor(3) as ex:
        for batch_hits in ex.map(run_batch, batches):
            for r, item in batch_hits:
                add = re.sub(r"\s+", " ", str(item.get("add_facts") or "")).strip()
                # Guard against meta-commentary
                if add and not re.search(r"(?i)the prompt asks|cut off at", add):
                    cur_req = str(r.get("requirement") or "")
                    if len(add) >= 4 and add.lower() not in cur_req.lower():
                        add_c = add[:900]
                        r["requirement"] = (cur_req.rstrip(". ") + ". " + add_c).strip() if cur_req else add_c
                        r.setdefault("parts", []).append({
                            "title": "Fact-audit detail",
                            "rfp_sl_no": r.get("rfp_sl_no"),
                            "rfp_page": r.get("rfp_page"),
                            "requirement": add_c,
                        })
                        enriched_log.append({"id": r["id"], "title": str(r.get("title") or "")[:40], "added": add_c[:120]})
                pers = item.get("personnel")
                if isinstance(pers, list) and pers and len(pers) > len(r.get("personnel") or []):
                    r["personnel"] = [p for p in pers if isinstance(p, dict) and (p.get("role") or p.get("name"))]
                    enriched_log.append({"id": r["id"], "personnel_added": len(r["personnel"])})
                eq = item.get("equipment")
                if isinstance(eq, list) and eq and len(eq) > len(r.get("equipment") or []):
                    r["equipment"] = [e for e in eq if isinstance(e, dict) and (e.get("name") or e.get("item"))]
                    enriched_log.append({"id": r["id"], "equipment_added": len(r["equipment"])})

    return out, {"checked": len(targets), "enriched": len(enriched_log), "calls": len(batches), "log": enriched_log}
