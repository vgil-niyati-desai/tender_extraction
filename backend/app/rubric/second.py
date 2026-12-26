"""Stage C5: a second model's opinion on the items that decide a bid.

Qwen3.8-27b (a different model family from the extractor) reads each item next to its source evidence (the located
clause, the span pages, the labelled schedule windows) and states the value the evidence gives. Code compares:
agreement keeps the item's evidence-based status, disagreement sends it to review with both values. Items checked:
eligibility rows of stage 'bid' that are active, technical rows, amendment changes, and the key tender details and
evaluation-method fields. The verdicts are stored in the rubric (``second_opinion``) so ``--revalidate`` replays them
without a model call.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

from ..settings import SECOND_MODEL, Settings
from .gateway import Gateway, GatewayError, parse_json_lenient
from .unanswered import note_gap, why_not
from .validate import Sources, find_text, norm, same_value

BATCH = 8
MAX_CALLS = 24
EVIDENCE_CHARS = 2600
META_FIELDS = {
    "original_submission_date": r"last\s+date|due\s+date|deadline|closing|submission",
    "final_submission_date": r"last\s+date|due\s+date|deadline|closing|submission|extend",
    "original_bid_open_date": r"open", "final_bid_open_date": r"open|extend",
    "tender_fee": r"fee|cost\s+of\s+(?:the\s+)?(?:tender|bid|rfp)|document\s+(?:fee|cost|price)",
    "tender_processing_fee": r"processing|portal|e-?proc|service\s+charge",
    "emd_amount": r"\bemd\b|earnest|bid\s+security",
    "bid_validity_days": r"valid",
    "performance_security": r"performance\s+(?:security|guarantee|bank)|security\s+deposit",
}
METHOD_FIELDS = {
    "type": r"\bl-?1\b|lowest|qcbs|quality|weight|least\s+cost|evaluat",
    "technical_weight": r"weight|ratio|\d+\s*:\s*\d+|technical\s+score", "commercial_weight": r"weight|ratio|\d+\s*:\s*\d+",
    "min_technical_score": r"minimum|qualif|cut-?\s?off|threshold|at\s+least",
    "total_technical_marks": r"total|max(?:imum)?\s+marks|out\s+of",
}


@dataclass
class Item:
    key: str
    label: str
    claim: str
    evidence: str


@dataclass
class Opinion:
    opinions: dict[str, dict] = field(default_factory=dict)
    items: int = 0
    calls: int = 0
    seconds: float = 0.0
    skipped_no_evidence: int = 0
    error: str | None = None


def change_key(c: dict) -> str:
    return f"chg:{c.get('source_file')}|{str(c.get('clause_ref') or '')[:40]}|{norm(str(c.get('after') or ''))[:60]}"


def _windows(pages: list, pattern: str, limit: int = EVIDENCE_CHARS, around: int = 260) -> str:
    """Text around every label match, page by page, until the limit."""
    out, used = [], 0
    for p in pages:
        for m in re.finditer(pattern, p.text, re.I):
            w = p.text[max(0, m.start() - around): m.end() + around]
            w = f"[{p.file} p.{p.page}] " + re.sub(r"\s+", " ", w)
            out.append(w)
            used += len(w)
            if used >= limit:
                return "\n".join(out)[:limit]
    return "\n".join(out)[:limit]


def _value(v: Any) -> str:
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def items_for(rubric: dict, sources: Sources) -> tuple[list[Item], int]:
    all_pages = sources.base + [p for _, pgs in sources.amendments for p in pgs]
    by_key = {(p.file, p.page): p for p in all_pages}
    items: list[Item] = []
    skipped = 0

    def row_evidence(row: dict) -> str:
        if row.get("clause_text"):
            return str(row["clause_text"])[:EVIDENCE_CHARS]
        texts = []
        for sp in row.get("source_spans") or []:
            for pg in (sp["page"], sp["page"] + 1):
                p = by_key.get((sp["file"], pg))
                if p:
                    texts.append(f"[{p.file} p.{p.page}] {p.text}")
        if not texts and row.get("source_quote"):
            for loc in find_text(str(row["source_quote"]), all_pages, True)[:1]:
                texts.extend(f"[{p.file} p.{p.page}] {p.text}" for p in loc)
        return "\n".join(texts)[:EVIDENCE_CHARS]

    for row in rubric.get("pq_criteria") or []:
        if row.get("stage", "bid") != "bid" or row.get("status", "active") != "active":
            continue
        nr = row.get("numeric_rule") if isinstance(row.get("numeric_rule"), dict) else {}
        claim = f"clause {row.get('rfp_sl_no') or '?'}: {row.get('requirement') or ''}"
        if nr.get("min_value") is not None or nr.get("max_value") is not None:
            claim += f" (numbers: min {nr.get('min_value')} max {nr.get('max_value')} {nr.get('unit') or ''})"
        items.append(Item(f"pq:{row.get('id')}", "eligibility requirement", claim, row_evidence(row)))
    for row in rubric.get("tq_criteria") or []:
        slabs = "; ".join(f"{s.get('label') or s.get('condition') or ''} = {s.get('marks')}" for s in row.get("slabs") or [])
        claim = (f"clause {row.get('rfp_sl_no') or '?'}: {row.get('criterion') or row.get('title') or ''}; max marks "
                 f"{row.get('group_max') if row.get('is_group') else row.get('max_marks')}" + (f"; slabs: {slabs}" if slabs else ""))
        items.append(Item(f"tq:{row.get('id')}", "technical scoring criterion", claim, row_evidence(row)))
    amend = {n: pgs for n, pgs in sources.amendments}
    for c in rubric.get("corrigenda_changes") or []:
        pgs = amend.get(c.get("source_file")) or []
        after = str(c.get("after") or "")
        ev = ""
        for loc in (find_text(after[:120], pgs, True) if after else [])[:1]:
            ev = "\n".join(f"[{p.file} p.{p.page}] {p.text}" for p in loc)
        if not ev and pgs:
            ref = re.escape(str(c.get("clause_ref") or "")[:30])
            ev = _windows(pgs, ref, around=700) if ref else ""
        claim = f"{c.get('clause_ref') or '?'}: changed from {c.get('before') or '?'} to {after}"
        items.append(Item(change_key(c), f"amendment in {c.get('source_file')}", claim, ev[:EVIDENCE_CHARS]))
    meta = rubric.get("tender_meta") or {}
    newest_first = [p for _, pgs in reversed(sources.amendments) for p in pgs] + sources.base
    for fld, pat in META_FIELDS.items():
        if meta.get(fld) not in (None, "", [], {}):
            # an original value is the base RFP's; a final value is the newest document's that states it
            pages = sources.base if fld.startswith("original") else newest_first if fld.startswith("final") else all_pages
            v = _value(meta[fld])
            if fld.endswith("_days") and re.fullmatch(r"\s*\d+\s*", v):
                v = f"{v.strip()} days"  # a bare number in a *_days field is a number of days
            items.append(Item(f"meta:{fld}", fld.replace("_", " "), v, _windows(pages, pat)))
    em = rubric.get("evaluation_method") or {}
    for fld, pat in METHOD_FIELDS.items():
        if em.get(fld) not in (None, "", [], {}):
            items.append(Item(f"method:{fld}", f"evaluation {fld.replace('_', ' ')}", _value(em[fld]),
                              _windows(sources.base, pat)))
    kept = []
    for it in items:
        if it.evidence.strip():
            kept.append(it)
        else:
            skipped += 1
    return kept, skipped


def reconcile(verdict: str, claim: str, value: str) -> str:
    """Code has the last word on a disagreement: the same value by the shared rules (dates by meaning, lakh / crore,
    '180 days' = '6 months') is agreement; a second reading that only restates part of the extracted text is unclear."""
    if verdict != "disagree":
        return verdict
    stated = re.sub(r"^clause [^:]*:\s*", "", claim)
    if same_value(stated, value):
        return "agree"
    v = norm(value).strip(" .")
    if len(v) >= 15 and v in norm(stated):
        return "unclear"
    return verdict


SYSTEM = "You check facts extracted from Indian government tender documents against the document text. Return strict JSON only."
RULES = (
    "Each item gives a field, the value another reader extracted, and EVIDENCE text from the tender. For each item:\n"
    "1. evidence_value: the value the evidence itself states for that field, in its own words (numbers, amounts, "
    "dates, periods, counts, conditions). Write it before comparing.\n"
    "2. verdict: 'agree' when the extracted value means the same as the evidence (wording, number format, lakh/crore "
    "or units may differ), 'disagree' when the evidence states a different number, amount, date, period, count or "
    "condition (or the extracted value adds or drops one), 'unclear' when the evidence does not state this field.\n"
    "A weight may be written 0.7, 70% or 70:30. Judge only what the evidence shows.\n"
    'Return {"items": [{"n": <item number>, "evidence_value": "...", "verdict": "agree|disagree|unclear"}]}.\n\n'
)


def second_opinion(rubric: dict, sources: Sources, gw: Gateway, cfg: Settings | None) -> Opinion:
    t0 = time.perf_counter()
    items, skipped = items_for(rubric, sources)
    res = Opinion(items=len(items), skipped_no_evidence=skipped)
    batches = [items[i:i + BATCH] for i in range(0, len(items), BATCH)][:MAX_CALLS]

    def run(batch: list[Item]) -> list[tuple[Item, dict]]:
        listing = "\n\n".join(f"ITEM {k + 1} - {it.label}\nEXTRACTED: {it.claim[:900]}\nEVIDENCE:\n{it.evidence}"
                              for k, it in enumerate(batch))
        try:
            ans = gw.chat(purpose="rubric_second_opinion", section="second_opinion", model=SECOND_MODEL,
                          max_tokens=4000, temperature=0.0, think=False, json_mode=True, give_up_if_unavailable=True,
                          messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": RULES + listing}])
            data = parse_json_lenient(ans.content) if ans.finish_reason != "length" else {}
            if ans.finish_reason == "length":
                note_gap(gw, "rubric_second_opinion", len(batch), why=why_not(finish_reason="length"))
        except GatewayError as e:
            res.error = res.error or e.code
            note_gap(gw, "rubric_second_opinion", len(batch), why=why_not(e))
            data = {}
        except ValueError as e:
            note_gap(gw, "rubric_second_opinion", len(batch), why=why_not(e))
            data = {}
        out = []
        for x in data.get("items") or [] if isinstance(data, dict) else []:
            if isinstance(x, dict) and str(x.get("n") or "").isdigit() and 1 <= int(x["n"]) <= len(batch):
                out.append((batch[int(x["n"]) - 1], x))
        return out

    answered = [run(batches[0])] if batches else []  # one call first: when the model cannot run, stop there
    res.calls = 1 if batches else 0
    if batches and res.error is None:
        res.calls = len(batches)
        with cf.ThreadPoolExecutor(4) as ex:
            answered += list(ex.map(run, batches[1:]))
    for answers in answered:
        for it, x in answers:
            verdict = str(x.get("verdict") or "").lower()
            if verdict not in ("agree", "disagree", "unclear"):
                continue
            value = str(x.get("evidence_value") or "")
            res.opinions[it.key] = {"model": SECOND_MODEL, "verdict": reconcile(verdict, it.claim, value),
                                    "model_verdict": verdict, "value": value[:400], "extracted": it.claim[:400]}
    res.seconds = round(time.perf_counter() - t0, 3)
    return res
