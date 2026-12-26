"""The rubric pipeline on a set of files, shared by the web job (jobs.py) and the command line (rubric_cli.py).

classify -> read pages (text first; only image pages go to the two OCR readers) -> drop duplicate amendments
(iTES text hash) -> order amendments -> rubric extraction (single: max 3 calls; sectioned: max 6) -> normalise ->
validate -> optional gap repair (within the same ceiling) -> validate again.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..settings import OCR_CHECK_MODEL, OCR_MAIN_MODEL, RUBRIC_MODEL, SECOND_MODEL, Settings
from . import doc_extract
from .classify import TenderFile, _shingles, classify, order_amendments, rfp_overlap
from .extract import (Context, RubricError, amendment_contexts, build_context, build_section_contexts,
                      extract_rubric)
from .metrics import Metrics
from .harvest import file_roles, harvest
from .relations import fix_polarity_titles, mark_not_applicable, mark_who_applies, nothing_lost, only_who_signs, place_harvested
from .confidence import apply_opinions
from .bds_join import enrich_rubric_rows
from .consolidate import consolidate_bid_rows, filter_other_noise
from .documents import use_listed_documents
from .marks import marks_from_steps, minimum_in_each, say_if_reliable, settle_marks, whole_scored_text
from .fact_enrich import enrich_missing_facts
from .derive import derive_thresholds
from .amend import apply_changes
from .second import second_opinion
from .normalise import FATAL_PROBLEMS, REFUSED, normalise, rubric_problem
from . import staff_rows
from .list_reader import add_blocks
from .repair import find_gaps, marks_conflict, recheck_marks, scale_groups, validation_gaps
from .gateway import Gateway, GatewayError
from .unanswered import note_gap, say_gaps, why_not
from .html_clean import clean_rubric_text
from . import commercial_financial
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
    metrics: Metrics | None = None
    block_gaps: list[str] = field(default_factory=list)  # what the extra blocks miss: the rubric may be complete, the job is not

    def metrics_summary(self, telemetry_calls: list[dict] | None = None) -> dict:
        pages = self.base_pages + [p for _, pgs in self.amendment_pages for p in pgs]
        calls = (telemetry_calls if telemetry_calls is not None else self.calls)
        return (self.metrics or Metrics()).summary(pages=pages, calls=calls, rubric=self.rubric)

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



_CORE_BID_CATS = frozenset({
    "turnover", "net_worth", "profitability", "bid_capacity", "experience_similar_works",
    "technical_capacity", "oem_authorization", "product_certification",
    "certification", "registration_class", "tax_registration", "blacklisting_debarment",
    "conflict_of_interest", "land_border_restriction", "jv_consortium", "equipment",
    "manpower_strength", "legal_entity",
})
_PURE_SUBMISSION_RE = re.compile(
    r"(?i)\b(?:digital\s+signature|\bdsc\b|e-?procurement\s+portal\s+registration|"
    r"portal\s+registration|page\s+number(?:ing|ed)|covering\s+letter|sealing\s+of\s+bid|"
    r"uploading\s+(?:of\s+)?(?:bid|document)|file\s+(?:type|format|size)|"
    r"physical\s+submission\s+of\s+original|hard\s+copy\s+submission|electronic\s+submission|"
    r"power\s+of\s+attorney\s+for\s+signing|apostille|signed\s+and\s+stamped\s+on\s+each\s+page)\b"
)


def _fix_core_bid_stages(rubric: dict) -> int:
    """W2b: core pass/fail qualification categories (turnover, GST, OEM auth, experience, registration)
    mistakenly tagged 'submission' because a table says 'documents to be submitted' belong at stage 'bid'. The EMD / bid
    security is a formality of handing in the bid: a row of its own at stage 'submission', never a judged condition."""
    fixed = 0
    for row in rubric.get("pq_criteria") or []:
        if not isinstance(row, dict):
            continue
        if row.get("harvested") or str(row.get("stage") or "").lower() != "submission":
            continue
        cat = row.get("category")
        cat_s = str(cat[0] if isinstance(cat, list) and cat else cat or "").lower()
        if cat_s not in _CORE_BID_CATS:
            continue
        blob = f"{row.get('title') or ''} {str(row.get('requirement') or '')[:220]}"
        if _PURE_SUBMISSION_RE.search(blob) or only_who_signs(row):
            continue  # who signs: decided by its place in ``place_harvested``
        row["stage"] = "bid"
        fixed += 1
    for row in rubric.get("pq_criteria") or []:
        if not isinstance(row, dict) or str(row.get("stage") or "bid").lower() != "bid":
            continue
        cat = row.get("category")
        if str(cat[0] if isinstance(cat, list) and cat else cat or "").lower() == "bid_security":
            row["stage"] = "submission"
            fixed += 1
    return fixed


def finalise_rubric(rubric: dict, base_pages: list[dict], amendments: list[tuple[str, list[dict]]],
                    amendment_order: list[dict], issues: list[str], base_names: list[str],
                    metrics: Metrics | None = None) -> dict:
    """Validation and the code-owned fields of a normalised rubric (also used by ``rubric_cli --revalidate``)."""
    rubric["tender_meta"]["base_rfp_files"] = base_names
    rubric["tender_meta"]["corrigendum_files"] = [name for name, _ in amendments]
    n_applied = apply_changes(rubric, amendments)  # C4: code applies criteria changes to the rows they name (replayed by revalidate)
    _fix_core_bid_stages(rubric)
    n_bds = enrich_rubric_rows(rubric, base_pages + [pg for _, pgs in amendments for pg in pgs])
    n_derived = derive_thresholds(rubric)  # R-C2a: '20% of the estimated cost' -> the rupee figure, computed in code
    marks_from_steps(rubric, Sources(base_pages, amendments))
    n_scaled = scale_groups(rubric, Sources(base_pages, amendments))
    (rubric.get("evaluation_method") or {}).pop("marks_check", None)
    minimum_in_each(rubric, base_pages)
    settle_marks(rubric, base_pages)  # a wrong total, a missed row or the tender's own contradiction
    say_if_reliable(rubric, base_pages)
    fix_polarity_titles(rubric)
    mark_who_applies(rubric)
    mark_not_applicable(rubric)
    timings: dict[str, float] = {}
    validation = validate(rubric, Sources(base_pages, amendments), amendment_order, timings)
    validation["changes_applied_to_rows"] = n_applied
    validation["rows_with_derived_thresholds"] = n_derived
    validation["rows_enriched_from_bds"] = n_bds
    validation["rows_with_scaled_marks"] = n_scaled
    if metrics is not None:
        metrics.validation_passes.append(timings)
    for issue in issues:
        validation["warnings"].append({"check": "reading", "row": None, "severity": "warning", "message": issue})
    unread_amend = [i for i in issues if i.startswith("amendment pages could not be read")]
    if unread_amend:  # iTES: unread amendment pages go into extraction_warning
        prev = rubric["tender_meta"].get("extraction_warning")
        w = "; ".join(unread_amend)
        rubric["tender_meta"]["extraction_warning"] = f"{prev}; {w}" if prev else w
    rubric["validation"] = validation
    # C6: gaps the source shows are flagged for review only - no prompt asks the model to fill a gap
    src = Sources(base_pages, amendments)
    gaps = validation_gaps(rubric, src)
    for section, items in find_gaps(rubric, src).items():
        gaps.setdefault(section, []).extend(i for i in items if i not in gaps.get(section, []))
    for section, items in gaps.items():
        for item in items:
            validation["warnings"].append({"check": "gap", "row": None, "severity": "warning", "message": f"{section}: {item}"})
    validation["gaps"] = gaps
    validation["counts"]["warnings"] = len(validation["warnings"])
    rubric["tender_meta"]["brief"] = brief(rubric, validation["key_dates"])
    if rubric.get("second_opinion"):  # C5: stored verdicts are replayed on every (re)validation
        validation["second_opinion"] = apply_opinions(rubric)
    return rubric


def run_pipeline(
    files: list[TenderFile],
    cfg: Settings,
    gateway: Callable[[], Gateway],
    cache_dir: Path | None = None,
    on_stage: Callable[[str], None] | None = None,
    on_page: Callable[[dict], None] | None = None,
    metrics: Metrics | None = None,
    on_raw: Callable[[dict], None] | None = None,
) -> PipelineResult:
    stage = on_stage or (lambda _s: None)
    m = metrics or Metrics()
    with m.stage("file_classification"):
        base, amend = classify(files)
    if not base:
        raise RubricError("No base RFP document was given.")

    document_errors: list[dict] = []
    issues: list[str] = []
    make_gateway, asked = gateway, []

    def gateway() -> Gateway:
        gw = make_gateway()
        if not any(gw is g for g, _ in asked):
            asked.append((gw, len(getattr(gw, "gaps", []))))
        return gw

    def read(f: TenderFile) -> list[dict]:
        with m.stage("text_extraction", file=f.name) as entry:
            try:
                pages = doc_extract.read_document(f.path, cache, gateway, workers, on_page)
            except doc_extract.DocumentConversionError as error:  # C7: never dropped silently, never read as text
                pages = []
                entry["error"] = str(error)
                document_errors.append({"file": f.name, "role": f.role, "error": str(error)})
            entry.update(pages=len(pages), ocr_pages=sum(1 for p in pages if p.get("method") != "digital"))
        m.files.append({k: entry[k] for k in ("file", "pages", "ocr_pages", "error") if k in entry})
        if entry.get("error"):
            if f.role == "rfp":
                raise RubricError(f"The base document could not be read: {entry['error']}.")
            issues.append(f"document could not be read: {entry['error']}; it was not used")
        return pages

    stage("reading_pages")
    cache = doc_extract.PageCache(cache_dir) if cache_dir else None
    workers = max(1, cfg.llm_max_concurrent_requests // 2)
    base_pages: list[dict] = []
    for f in base:
        base_pages.extend(read(f))
    amend_docs: list[tuple[TenderFile, list[dict]]] = []
    base_shingles = _shingles("\n".join(p.get("text") or "" for p in base_pages))
    seen: dict[str, str] = {}
    duplicates: dict[str, str] = {}
    reissued: list[tuple[str, list[dict]]] = []  # set aside as copies of the RFP; the pass for contract terms still compares them
    for f in amend:
        pages = read(f)
        unread = [p["page"] for p in pages if p.get("method") == "read_failed" or not (p.get("text") or "").strip()]
        if unread:  # tell the reviewer which amendment pages could not be read (they are read again on resume)
            issues.append(f"amendment pages could not be read: {f.name} page(s) {', '.join(map(str, unread[:8]))}")
        half = [p["page"] for p in pages if p.get("pictures_failed") or p.get("pictures_skipped")]
        if half:
            issues.append(f"amendment pages could not be read completely, a picture is missing: {f.name} page(s) {', '.join(map(str, half[:8]))}")
        sig = doc_extract.text_signature(pages)
        overlap = rfp_overlap("\n".join(p.get("text") or "" for p in pages), base_shingles)
        if overlap >= 0.8:  # S2a: a copy of the RFP (e.g. a notice that repeats the whole RFQ) is ignored entirely
            duplicates[f.name] = f"base RFP ({overlap:.0%} of its text)"
            reissued.append((f.name, pages))
            issues.append(f"{f.name} repeats the base RFP ({overlap:.0%} of its text); it was not used")
            continue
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
    half_base = [f"{p['file']} p.{p['page']}" for p in base_pages if p.get("pictures_failed") or p.get("pictures_skipped")]
    if half_base:
        issues.append(f"RFP pages could not be read completely, a picture on them is missing: {', '.join(half_base[:12])}"
                      + (f" and {len(half_base) - 12} more" if len(half_base) > 12 else ""))
    ordered = order_amendments([f for f, _ in amend_docs],
                               {f.name: "\n".join(p["text"] for p in pg) for f, pg in amend_docs})
    pages_by = {f.name: pg for f, pg in amend_docs}
    amendments = [(f.name, pages_by[f.name]) for f in ordered]
    amendment_order = [{"file": f.name, "published": f.published.isoformat() if f.published else None,
                        "basis": f.published_basis} for f in ordered]

    stage("extracting_rubric")
    # C2: the role of every non-base file (one focused question); notices / forms / duplicates feed no changes
    roles: dict[str, str] = {}
    if amendments and cfg.rubric_file_roles:
        with m.stage("file_roles"):
            roles = file_roles(amendments, [f.name for f in base], gateway(), cfg)
        dropped_dup = [n for n, r_ in roles.items() if r_ == "duplicate"]
        for n in dropped_dup:
            duplicates[n] = "duplicate (file role)"
            issues.append(f"{n} is another copy of a tender file; it was not used")
        reissued += [(n, pg) for n, pg in amendments if roles.get(n) == "duplicate"]
        amendments = [(n, pg) for n, pg in amendments if roles.get(n) != "duplicate"]
        amendment_order = [o for o in amendment_order if roles.get(o["file"]) != "duplicate"]
        for n, pg in amendments:
            for p in pg:
                p["doc_role"] = roles.get(n, "")
    with m.stage("key_page_selection"):
        ctx = build_context(base_pages, amendments, cfg)
        ctxs = build_section_contexts(base_pages, amendments, cfg)
        amend_ctxs = amendment_contexts(amendments, cfg) if cfg.rubric_mode == "sectioned" else []
    m.sections = {s: {"seconds": c.build_seconds, "context_mode": c.mode, "rfp_pages_sent": c.rfp_pages_sent,
                      "images": len(c.images)} for s, c in ctxs.items()}
    m.sections.update({f"amendments:{c.mode}": {"seconds": 0.0, "context_mode": "file_text", "pages": c.rfp_pages_sent}
                       for _, c in amend_ctxs})
    import concurrent.futures as _cf

    with _cf.ThreadPoolExecutor(1) as hx:  # C3: harvesting runs while the section calls run
        # R-C2c: notice / NIT files state eligibility too; their clauses come after the base document's (dedup below)
        notice_pages = [pg for _, pgs in amendments for pg in pgs if pg.get("doc_role") == "notice"]
        h_future = hx.submit(harvest, base_pages + notice_pages, gateway(), cfg) \
            if cfg.rubric_harvest and cfg.rubric_mode == "sectioned" else None
        with m.stage("model_extraction"):
            ex = extract_rubric(gateway(), ctx, cfg, ctxs, amend_ctxs=amend_ctxs, allow_empty_pq=bool(h_future))
        with m.stage("harvest_wait"):
            h_res = h_future.result() if h_future else None
    if h_res is not None:
        with m.stage("harvest_place"):  # verify the stage of every harvested bid row, then place it among the rows
            merged_rows, placing = place_harvested(ex.rubric.get("pq_criteria") or [], h_res.rows, gateway(), cfg,
                                                   ex.rubric.get("tq_criteria") or [], base_pages + notice_pages)
        with m.stage("other_noise_gate"):
            merged_rows, other_stats = filter_other_noise(merged_rows, gateway(), cfg)
        with m.stage("consolidate_bid_rows"):
            merged_rows, consol_stats = consolidate_bid_rows(merged_rows, gateway(), cfg)
        placing["other_gate"], placing["consolidated"] = other_stats, consol_stats
        merged_rows, placing["restored"] = nothing_lost(merged_rows)  # folded away step by step, and judged nowhere any more
        merged_rows, placing["documents"] = use_listed_documents(merged_rows, base_pages + notice_pages)
        ex.rubric["pq_criteria"] = merged_rows
        if ex.raw_first is not None:  # the raw answer carries the same rows (and stages) as the merged rubric
            ex.raw_first["pq_criteria"] = copy.deepcopy(merged_rows)
        ex.rubric = normalise(ex.rubric)
        post_prob = rubric_problem(ex.rubric)
        if post_prob and any(f in post_prob for f in REFUSED):
            raise RubricError(f"The tender's evaluation tables could not be read ({post_prob}) after harvest.")
        if ex.rubric.get("tender_meta", {}).get("extraction_warning") == "no eligibility criteria found" and not post_prob:
            ex.rubric["tender_meta"]["extraction_warning"] = None
        m.sections["harvest"] = {"clauses": h_res.clauses, "candidates": h_res.candidates, "by_stage": h_res.by_stage,
                                 "rows": len(h_res.rows), "calls": h_res.calls,
                                 "skipped_for_budget": h_res.skipped_for_budget, "asked_again": h_res.asked_again,
                                 "second_look": h_res.second_look, "unanswered": h_res.unanswered, "from_text": h_res.from_text, "certificates": h_res.certificates, **placing}

    if ex.session is not None and ex.session.qa:
        m.sections["qa_tables"] = ex.session.qa

    stage("validating")
    base_names = [f.name for f in base]
    raw_used = copy.deepcopy(ex.raw_first or {})
    if on_raw:  # saved before validation, so a later failure never loses the model's answers
        on_raw(copy.deepcopy(raw_used))
    with m.stage("validation"):
        rubric = finalise_rubric(ex.rubric, base_pages, amendments, amendment_order, issues, base_names, m)
    if h_res is not None:
        with m.stage("fact_enrich"):
            enriched_pq, enrich_stats = enrich_missing_facts(
                rubric.get("pq_criteria") or [], base_pages + notice_pages, gateway(), cfg
            )
        m.sections["fact_enrich"] = enrich_stats
        if enrich_stats.get("enriched"):
            # Sync enriched fields back into raw_used and ex.rubric, then re-run fast validation + derive_thresholds
            enr_by_id = {str(r.get("id")): r for r in enriched_pq if isinstance(r, dict) and r.get("id")}
            for target_r in (ex.rubric, raw_used):
                for rr in target_r.get("pq_criteria") or []:
                    if isinstance(rr, dict) and str(rr.get("id") or "") in enr_by_id:
                        src_e = enr_by_id[str(rr["id"])]
                        rr["requirement"] = src_e.get("requirement")
                        if src_e.get("evidence_required"):
                            rr["evidence_required"] = src_e["evidence_required"]
                        if src_e.get("parts"):
                            rr["parts"] = copy.deepcopy(src_e["parts"])
                        if src_e.get("personnel"):
                            rr["personnel"] = copy.deepcopy(src_e["personnel"])
                        if src_e.get("equipment"):
                            rr["equipment"] = copy.deepcopy(src_e["equipment"])
            if on_raw:
                on_raw(copy.deepcopy(raw_used))
            ex.rubric = normalise(ex.rubric)
            with m.stage("validation_after_enrich"):
                rubric = finalise_rubric(ex.rubric, base_pages, amendments, amendment_order, issues, base_names, m)
    repairs: list[dict] = []
    m.sections["changes_applied_to_rows"] = rubric["validation"].get("changes_applied_to_rows", 0)
    problem = marks_conflict(rubric)
    if problem and cfg.rubric_mode == "sectioned" and ex.session is not None and "tq" in ctxs:
        stage("rechecking marks")  # a conflict, not a gap: one re-read, kept only if code finds it consistent
        with m.stage("marks_recheck"):
            try:
                fixed, entry = recheck_marks(ex.session, raw_used, ctxs["tq"], problem, (rubric.get("evaluation_method") or {}).get("marks_check"))
            except GatewayError as error:  # the first answer stays, flagged: a finished rubric is not thrown away for a second look
                fixed, entry = None, {"section": "tq", "purpose": "rubric_marks_recheck", "conflict": problem, "outcome": f"no answer: {error}"}
                note_gap(ex.session.gw, "rubric_marks_recheck", why=why_not(error))
        repairs.append(entry)
        if fixed is not None:
            raw_used = fixed
            candidate = normalise(copy.deepcopy(fixed))
            new_problem = rubric_problem(candidate)
            if not (new_problem and any(f in new_problem for f in FATAL_PROBLEMS)):
                if new_problem:
                    candidate["tender_meta"]["extraction_warning"] = new_problem
                with m.stage("validation_after_recheck"):
                    rubric = finalise_rubric(candidate, base_pages, amendments, amendment_order, issues, base_names, m)
            if on_raw:
                on_raw(copy.deepcopy(raw_used))
    if cfg.rubric_second_opinion and cfg.rubric_mode == "sectioned":
        stage("second opinion")
        with m.stage("second_opinion"):
            op = second_opinion(rubric, Sources(base_pages, amendments), gateway(), cfg)
        rubric["second_opinion"] = raw_used["second_opinion"] = op.opinions
        rubric["validation"]["second_opinion"] = apply_opinions(rubric)
        m.sections["second_opinion"] = {"model": SECOND_MODEL, "items": op.items, "calls": op.calls,
                                        "seconds": op.seconds, "skipped_no_evidence": op.skipped_no_evidence, "error": op.error,
                                        "verdicts": rubric["validation"]["second_opinion"]}
        if on_raw:
            on_raw(copy.deepcopy(raw_used))
    rubric["extraction"] = {
        "model": RUBRIC_MODEL, "ocr_models": [OCR_MAIN_MODEL, OCR_CHECK_MODEL],
        "second_model": SECOND_MODEL if cfg.rubric_second_opinion and cfg.rubric_mode == "sectioned" else None,
        "context_mode": ctx.mode, "estimated_input_tokens": ctx.estimated_input_tokens,
        "input_budget_tokens": ctx.budget_tokens, "rfp_pages": ctx.rfp_pages, "rfp_pages_sent": ctx.rfp_pages_sent,
        "mode": cfg.rubric_mode, "first_think": cfg.rubric_first_think, "repair": cfg.rubric_repair,
        "call_ceiling": ex.session.ceiling if ex.session else None,
        "sections": {s: {"context_mode": c.mode, "estimated_input_tokens": c.estimated_input_tokens,
                         "rfp_pages_sent": c.rfp_pages_sent} for s, c in ctxs.items()},
        "calls": ex.session.calls if ex.session else ex.calls,
        "gaps_found": rubric["validation"].get("gaps", {}), "repairs": repairs,
        "file_roles": roles, "harvest": m.sections.get("harvest"), "fact_enrich": m.sections.get("fact_enrich"), "qa_tables": m.sections.get("qa_tables"),
        "changes_applied_to_rows": m.sections.get("changes_applied_to_rows"),
        "second_opinion": m.sections.get("second_opinion"),
        "files": [{"name": f.name, "role": f.role, "classified_by": f.classified_by} for f in files],
        "document_errors": document_errors,
        "duplicates_removed": duplicates,
        "pages_read_from_image": [
            {"file": p["file"], "page": p["page"], "method": p.get("method"), "unconfirmed": p.get("unconfirmed", []),
             "notes": p.get("notes", [])}
            for p in base_pages + [pg for _, pgs in amendments for pg in pgs] if p.get("method") != "digital"],
    }
    # Last step, after validation / confidence / second opinion: OCR table markup out of the quotes reviewers read
    gaps = [g for gw, n in asked for g in getattr(gw, "gaps", [])[n:]]
    rubric["extraction"]["unanswered"] = say_gaps(rubric, gaps, issues)
    whole_scored_text(rubric, base_pages + [pg for _, pgs in amendments for pg in pgs])
    clean_rubric_text(rubric)
    add_blocks(rubric, base_pages, amendments, gateway, cfg)  # extra blocks of the new categories; no field above is touched
    block_gaps: list[str] = []
    if cfg.rubric_staff:  # what the tender asks about the bidder's people, in calls of its own
        stage("reading staff requirements")
        with m.stage("staff_requirements"):
            block_gaps += staff_rows.add(rubric, base_pages, amendments, gateway, cfg)
    if cfg.rubric_commercial_financial:  # three more blocks, read in a pass of their own; no field above is touched
        stage("reading contract and price terms")
        with m.stage("commercial_financial"):
            read_now = {p["file"] for p in base_pages} | {name for name, _ in amendments}
            terms_gaps = commercial_financial.add(rubric, base_pages, amendments, gateway, cfg, [f.name for f in files if f.name not in read_now and f.name not in duplicates], reissued)
        block_gaps += terms_gaps
        issues.extend(terms_gaps)  # as on feature/categories-cd: the terms' gaps are also job issues; staff gaps stay in block_gaps only
    validation = rubric["validation"]
    return PipelineResult(rubric, raw_used, base, ordered, base_pages, amendments, issues,
                          duplicates, ctx, validation["status"] == "complete",
                          ex.session.calls if ex.session else ex.calls, m, block_gaps)
