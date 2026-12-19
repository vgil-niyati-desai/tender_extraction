"""The rubric pipeline on a set of files, shared by the web job (jobs.py) and the command line (rubric_cli.py).

classify -> read pages (text first; only image pages go to the two OCR readers) -> drop duplicate amendments
(iTES text hash) -> order amendments -> rubric extraction (single: max 3 calls; sectioned: max 6) -> normalise ->
validate -> optional gap repair (within the same ceiling) -> validate again.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..settings import OCR_CHECK_MODEL, OCR_MAIN_MODEL, RUBRIC_MODEL, Settings
from . import doc_extract
from .classify import TenderFile, classify, order_amendments
from .extract import Context, RubricError, build_context, build_section_contexts, extract_rubric
from .normalise import FATAL_PROBLEMS, normalise, rubric_problem
from .repair import find_gaps, repair, validation_gaps
from .gateway import Gateway
from .validate import Sources, validate


@dataclass
class PipelineResult:
    rubric: dict
    raw: dict
    base: list[TenderFile]
    amendments_used: list[TenderFile]
    base_pages: list[dict]
    amendment_pages: list[tuple[str, list[dict]]]
    issues: list[str]
    duplicates: dict[str, str]
    context: Context
    complete: bool
    calls: list[dict[str, Any]] = field(default_factory=list)

    def pages_dump(self) -> list[dict]:
        out = []
        for role, pages in [("rfp", self.base_pages)] + [("amendment", p) for _, p in self.amendment_pages]:
            for p in pages:
                out.append({"file": p["file"], "page": p["page"], "role": role, "method": p.get("method"),
                            "unconfirmed": p.get("unconfirmed", []), "clarity": p.get("clarity"),
                            "tesseract_used": p.get("tesseract_used", False), "notes": p.get("notes", []),
                            "text": p.get("text", ""), "typed": p.get("typed", "")})
        return out


def brief(r: dict, key_dates: dict) -> dict:
    """Plain key details for the screen (deterministic; the iTES brief used an extra model call)."""
    tm, em = r.get("tender_meta") or {}, r.get("evaluation_method") or {}
    method = em.get("type") or "Not stated"
    if method == "L1":
        label = "Lowest price (L1)"
    elif method == "QCBS" and em.get("technical_weight") is not None:
        label = f"QCBS {round(em['technical_weight'] * 100):g}:{round(em['commercial_weight'] * 100):g}"
    elif method == "EMPANELMENT":
        label = "Empanelment / RFQ"
    else:
        label = str(method)
    chain = key_dates.get("submission") or []
    return {
        "summary": tm.get("executive_brief") or "",
        "submission_deadline": tm.get("final_submission_date") or "Not stated",
        "deadline_history": " -> ".join(f"{c['date']} ({c['source']})" for c in chain) if len(chain) > 1 else "",
        "bid_opening": tm.get("final_bid_open_date") or "Not stated",
        "tender_fee": tm.get("tender_fee") or "Not stated",
        "processing_fee": tm.get("tender_processing_fee") or "Not stated",
        "emd": tm.get("emd_amount") or "Not stated",
        "method": label,
        "pass_mark": em.get("min_technical_score"),
        "bid_validity_days": tm.get("bid_validity_days"),
    }


def finalise_rubric(rubric: dict, base_pages: list[dict], amendments: list[tuple[str, list[dict]]],
                    amendment_order: list[dict], issues: list[str], base_names: list[str]) -> dict:
    """Validation and the code-owned fields of a normalised rubric (also used by ``rubric_cli --revalidate``)."""
    rubric["tender_meta"]["base_rfp_files"] = base_names
    rubric["tender_meta"]["corrigendum_files"] = [name for name, _ in amendments]
    validation = validate(rubric, Sources(base_pages, amendments), amendment_order)
    for issue in issues:
        validation["warnings"].append({"check": "reading", "row": None, "severity": "warning", "message": issue})
    unread_amend = [i for i in issues if i.startswith("amendment pages could not be read")]
    if unread_amend:  # iTES: unread amendment pages go into extraction_warning
        prev = rubric["tender_meta"].get("extraction_warning")
        w = "; ".join(unread_amend)
        rubric["tender_meta"]["extraction_warning"] = f"{prev}; {w}" if prev else w
    validation["counts"]["warnings"] = len(validation["warnings"])
    rubric["validation"] = validation
    rubric["tender_meta"]["brief"] = brief(rubric, validation["key_dates"])
    return rubric


def run_pipeline(
    files: list[TenderFile],
    cfg: Settings,
    gateway: Callable[[], Gateway],
    cache_dir: Path | None = None,
    on_stage: Callable[[str], None] | None = None,
    on_page: Callable[[dict], None] | None = None,
) -> PipelineResult:
    stage = on_stage or (lambda _s: None)
    base, amend = classify(files)
    if not base:
        raise RubricError("No base RFP document was given.")
    stage("reading_pages")
    cache = doc_extract.PageCache(cache_dir) if cache_dir else None
    workers = max(1, cfg.llm_max_concurrent_requests // 2)
    issues: list[str] = []
    base_pages: list[dict] = []
    for f in base:
        base_pages.extend(doc_extract.read_document(f.path, cache, gateway, workers, on_page))
    amend_docs: list[tuple[TenderFile, list[dict]]] = []
    seen: dict[str, str] = {}
    duplicates: dict[str, str] = {}
    for f in amend:
        pages = doc_extract.read_document(f.path, cache, gateway, workers, on_page)
        unread = [p["page"] for p in pages if p.get("method") == "read_failed" or not (p.get("text") or "").strip()]
        if unread:  # tell the reviewer which amendment pages could not be read (they are read again on resume)
            issues.append(f"amendment pages could not be read: {f.name} page(s) {', '.join(map(str, unread[:8]))}")
        sig = doc_extract.text_signature(pages)
        if sig in seen:
            duplicates[f.name] = seen[sig]
            issues.append(f"{f.name} has the same text as {seen[sig]}; the duplicate was not used")
            continue
        if len("".join(p.get("text") or "" for p in pages).strip()) < 40:
            issues.append(f"{f.name} has no readable text; it was not used")
            continue
        seen[sig] = f.name
        amend_docs.append((f, pages))
    failed_base = [f"{p['file']} p.{p['page']}" for p in base_pages if p.get("method") == "read_failed"]
    if failed_base:
        issues.append(f"RFP pages could not be read from the image: {', '.join(failed_base[:12])}"
                      + (f" and {len(failed_base) - 12} more" if len(failed_base) > 12 else ""))
    ordered = order_amendments([f for f, _ in amend_docs],
                               {f.name: "\n".join(p["text"] for p in pg) for f, pg in amend_docs})
    pages_by = {f.name: pg for f, pg in amend_docs}
    amendments = [(f.name, pages_by[f.name]) for f in ordered]
    amendment_order = [{"file": f.name, "published": f.published.isoformat() if f.published else None,
                        "basis": f.published_basis} for f in ordered]

    stage("extracting_rubric")
    ctx = build_context(base_pages, amendments, cfg)
    ctxs = build_section_contexts(base_pages, amendments, cfg)
    ex = extract_rubric(gateway(), ctx, cfg, ctxs)

    stage("validating")
    base_names = [f.name for f in base]
    raw_used = copy.deepcopy(ex.raw_first or {})
    rubric = finalise_rubric(ex.rubric, base_pages, amendments, amendment_order, issues, base_names)
    repairs: list[dict] = []
    sources = Sources(base_pages, amendments)
    gaps = validation_gaps(rubric, sources)  # always: targeted retries for source-shown gaps
    repair_sections: set[str] = set()
    if cfg.rubric_repair:
        for section, items in find_gaps(rubric, sources).items():
            gaps.setdefault(section, []).extend(i for i in items if i not in gaps.get(section, []))
            repair_sections.add(section)
    if gaps:
        if True:
            stage("repairing_gaps")
            repaired_raw, repairs = repair(ex.session, raw_used, gaps, ctxs, repair_sections)
            if any(r.get("outcome") == "accepted" for r in repairs):
                raw_used = repaired_raw
                repaired = normalise(copy.deepcopy(repaired_raw))
                problem = rubric_problem(repaired)
                if not (problem and any(f in problem for f in FATAL_PROBLEMS)):
                    if problem:
                        repaired["tender_meta"]["extraction_warning"] = problem
                    stage("validating")
                    rubric = finalise_rubric(repaired, base_pages, amendments, amendment_order, issues, base_names)
    rubric["extraction"] = {
        "model": RUBRIC_MODEL, "ocr_models": [OCR_MAIN_MODEL, OCR_CHECK_MODEL],
        "context_mode": ctx.mode, "estimated_input_tokens": ctx.estimated_input_tokens,
        "input_budget_tokens": ctx.budget_tokens, "rfp_pages": ctx.rfp_pages, "rfp_pages_sent": ctx.rfp_pages_sent,
        "mode": cfg.rubric_mode, "first_think": cfg.rubric_first_think, "repair": cfg.rubric_repair,
        "call_ceiling": ex.session.ceiling if ex.session else None,
        "sections": {s: {"context_mode": c.mode, "estimated_input_tokens": c.estimated_input_tokens,
                         "rfp_pages_sent": c.rfp_pages_sent} for s, c in ctxs.items()},
        "calls": ex.session.calls if ex.session else ex.calls,
        "gaps_found": gaps, "repairs": repairs,
        "files": [{"name": f.name, "role": f.role, "classified_by": f.classified_by} for f in files],
        "duplicates_removed": duplicates,
        "pages_read_from_image": [
            {"file": p["file"], "page": p["page"], "method": p.get("method"), "unconfirmed": p.get("unconfirmed", []),
             "notes": p.get("notes", [])}
            for p in base_pages + [pg for _, pgs in amendments for pg in pgs] if p.get("method") != "digital"],
    }
    validation = rubric["validation"]
    return PipelineResult(rubric, raw_used, base, ordered, base_pages, amendments, issues,
                          duplicates, ctx, validation["status"] == "complete",
                          ex.session.calls if ex.session else ex.calls)
