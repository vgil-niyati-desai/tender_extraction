"""Readable PDF of a validated rubric, built with the POC's ReportLab styles and page template (reports.py)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from reportlab.lib.units import mm
from reportlab.platypus import HRFlowable, LongTable, PageBreak, Paragraph, Spacer, Table, TableStyle

from .normalise import MARKS_NOT_FOUND, marks_not_found
from ..reports import BLUE, GRID, INK, PALE, RED_PALE, WARNING_PALE, _safe, _styles, _TenderReportTemplate

WIDTH = 174 * mm


def _p(value: Any, style) -> Paragraph:
    return Paragraph(_safe(value), style)


def _both_values(item: dict) -> str:
    """C5: a disagreement shows both readings (the extraction and the second model's)."""
    vals = item.get("values") or {}
    return "".join(f"; {k}: {str(v)[:120]}" for k, v in vals.items()) if vals else ""


MAX_CELL_LINES = 40  # a table cell cannot split across pages: a longer text is shortened (rubric.json keeps it)


def _cell(c: Any, styles, width: float) -> Paragraph:
    """The cell, shortened to about MAX_CELL_LINES lines of its column (a cell taller than a page fails the PDF)."""
    style = c.style if isinstance(c, Paragraph) else styles["TableText"]
    per_line = max(8, int((width - 8) / (style.fontSize * 0.5)))
    text = c.getPlainText() if isinstance(c, Paragraph) else str("" if c is None else c)
    kept, used = [], 0
    for line in text.split("\n"):  # line breaks count: a list of short lines is as tall as a long text
        need = max(1, -(-len(line) // per_line))
        if used + need > MAX_CELL_LINES:
            room = (MAX_CELL_LINES - used) * per_line
            if room > 0:
                kept.append(line[:room])
            return _p("\n".join(kept).rstrip() + " … (shortened; full text in rubric.json)", style)
        kept.append(line)
        used += need
    return c if isinstance(c, Paragraph) else _p(c, styles["TableText"])


def _table(header: list[str], rows: list[list[Any]], widths: list[float], styles, shade_rows: dict[int, Any] | None = None):
    data = [[Paragraph(_safe(h), styles["TableHeader"]) for h in header]]
    for r in rows:
        data.append([_cell(c, styles, w) for c, w in zip(r, widths)])
    t = LongTable(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), INK),
        ("GRID", (0, 0), (-1, -1), 0.4, GRID),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    for i, colour in (shade_rows or {}).items():
        style.append(("BACKGROUND", (0, i + 1), (-1, i + 1), colour))
    t.setStyle(TableStyle(style))
    return t


def _kv(rows: list[tuple[str, Any]], styles):
    data = [[Paragraph(_safe(k), styles["TableLabel"]), _p(v, styles["TableText"])] for k, v in rows]
    t = Table(data, colWidths=[48 * mm, WIDTH - 48 * mm], hAlign="LEFT")
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), PALE), ("GRID", (0, 0), (-1, -1), 0.4, GRID),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return t


def _versions(row: dict) -> str:
    """The requirement, followed by the other versions of it the tender prints (``variants``)."""
    others = [v for v in row.get("variants") or [] if isinstance(v, dict) and not v.get("governs")]
    return "\n".join([str(row.get("requirement") or "")] + [
        f"OTHER VERSION ({v.get('file') or ''} {v.get('page') or ''}): {v.get('quote') or v.get('text') or ''}" for v in others])


def _evidence(row: dict) -> str:
    status = {
        "found_on_cited_page": "Found word for word",
        "found": "Found word for word",
        "found_on_other_page": "Found word for word; page corrected",
        "not_found_in_source": "NOT FOUND in source - review",
    }.get(row.get("evidence_status"), row.get("evidence_status") or "")
    if row.get("status") == "deleted":
        by = row.get("deleted_by") or {}
        status = f"DELETED by {by.get('file') or 'an amendment'} {by.get('page') or ''}: {by.get('quote') or ''}".strip() + f"\n{status}"
    if row.get("verification_status") == "visual_source_verification_required":
        status += " (image page: check visually)"
    if row.get("page_cited_by_model"):
        status += f" (model cited {row['page_cited_by_model']})"
    return status


def _slabs(row: dict) -> str:
    parts = []
    for s in row.get("slabs") or []:
        rng = ""
        if s.get("min") is not None or s.get("max") is not None:
            rng = f" [{s.get('min', '')}-{s.get('max', '')}]"
        parts.append(f"{s.get('label') or ''}{rng}: {s.get('marks')}")
    return "\n".join(parts)


def write_rubric_report(path: Path, rubric: dict, job: dict, complete: bool) -> None:
    styles = _styles()
    tm, em = rubric.get("tender_meta") or {}, rubric.get("evaluation_method") or {}
    val = rubric.get("validation") or {}
    doc = _TenderReportTemplate(path, "Tender Evaluation Rubric", tm.get("reference_no"))
    status_text = "COMPLETE" if complete else "INCOMPLETE"
    story: list[Any] = [
        Spacer(1, 22 * mm),
        Paragraph(f"{status_text} · TENDER EVALUATION RUBRIC", styles["CoverEyebrow"]),
        Paragraph(_safe(tm.get("title") or "Tender"), styles["ReportTitle"]),
        Paragraph("Eligibility and technical criteria extracted from the tender and checked against its pages",
                  styles["CoverSubtitle"]),
        Spacer(1, 6 * mm), HRFlowable(width="45%", thickness=1.5, color=BLUE, hAlign="CENTER"), Spacer(1, 8 * mm),
        _kv([
            ("Authority", tm.get("authority")), ("Reference", tm.get("reference_no")), ("Location", tm.get("location")),
            ("Base RFP file(s)", ", ".join(tm.get("base_rfp_files") or [])),
            ("Amendment file(s)", ", ".join(tm.get("corrigendum_files") or []) or "None"),
            ("Status", status_text),
            ("Rows needing review", ", ".join(val.get("rows_needing_review") or []) or "None"),
            ("Confidence", f"{(rubric.get('confidence_summary') or {}).get('total', {}).get('verified', 0)} verified, "
                           f"{(rubric.get('confidence_summary') or {}).get('total', {}).get('review', 0)} need review"),
            ("Validation warnings", (val.get("counts") or {}).get("warnings", 0)),
        ], styles),
        Spacer(1, 6 * mm),
        Paragraph("Every eligibility and technical row was searched for word for word in the tender pages. Page "
                  "references come from where the text was found, not from the model. Values that could not be "
                  "found are listed as warnings. Verify against the original tender before relying on this rubric.",
                  styles["Meta"]),
    ]
    if not complete:
        story += [Spacer(1, 4 * mm), Paragraph(
            f"INCOMPLETE - {_safe(val.get('completeness_problem'))}. This rubric must not be relied on.", styles["Unresolved"])]
    if tm.get("extraction_warning"):
        story.append(Paragraph(f"Extraction warning: {_safe(tm['extraction_warning'])}", styles["Warning"]))
    story.append(PageBreak())

    story.append(Paragraph("Tender details", styles["ReportSectionHeading"]))
    fees = "; ".join(f"{f.get('name')}: {f.get('amount')}" for f in tm.get("other_fees") or [] if isinstance(f, dict))
    story.append(_kv([
        ("Original submission date", tm.get("original_submission_date")),
        ("Final submission date", tm.get("final_submission_date")),
        ("Final bid opening date", tm.get("final_bid_open_date")),
        ("Tender fee", tm.get("tender_fee")), ("Tender processing fee", tm.get("tender_processing_fee")),
        ("Other fees", fees or None), ("EMD", tm.get("emd_amount")),
        ("Bid validity (days)", tm.get("bid_validity_days")), ("Consortium allowed", tm.get("consortium_allowed")),
        ("Summary", tm.get("executive_brief")),
    ], styles))
    story.append(Paragraph("Evaluation method", styles["ReportSectionHeading"]))
    story.append(_kv([
        ("Method", em.get("type")), ("Minimum technical score", em.get("min_technical_score")),
        ("Total technical marks", em.get("total_technical_marks")),
        ("Technical / commercial weight", f"{em.get('technical_weight')} / {em.get('commercial_weight')}"
         if em.get("technical_weight") is not None else "Not applicable"),
        ("Commercial formula", em.get("commercial_formula") or "Not applicable"),
        ("Price basis", em.get("price_basis")), ("Rule (as extracted)", em.get("summary_rule")),
        ("Cleared by validation", json.dumps(em["cleared_by_validation"]) if em.get("cleared_by_validation") else None),
    ], styles))

    story.append(PageBreak())
    story.append(Paragraph("Eligibility (pre-qualification) criteria", styles["ReportSectionHeading"]))
    pq = rubric.get("pq_criteria") or []
    shade = {i: RED_PALE for i, r in enumerate(pq) if r.get("evidence_status") == "not_found_in_source"}
    story.append(_table(
        ["ID", "Sl / stage", "Requirement", "Evidence required", "Page", "Source check"],
        [[r.get("id"), f"{r.get('rfp_sl_no') or ''}\n{r.get('stage') or ''}{' / ' + r['category'] if r.get('category') else ''}"
          f"{chr(10) + ', '.join(r['applies_to_bidder_type']) if r.get('applies_to_bidder_type') and r['applies_to_bidder_type'] != ['all'] else ''}",
          _versions(r), r.get("evidence_required"), r.get("rfp_page"), _evidence(r)]
         for r in pq],
        [14 * mm, 20 * mm, 58 * mm, 35 * mm, 15 * mm, 32 * mm], styles, shade))

    story.append(Paragraph("Technical score sheet", styles["ReportSectionHeading"]))
    tq = rubric.get("tq_criteria") or []
    shade = {i: RED_PALE for i, r in enumerate(tq) if r.get("evidence_status") == "not_found_in_source"}
    story.append(_table(
        ["ID", "Sl", "Criterion and marking (incl. CV sub-marks)", "Max", "Slabs", "Mode", "Page", "Source check"],
        [[r.get("id"), r.get("rfp_sl_no"), f"{r.get('title') or ''}\n{r.get('description') or ''}", r.get("max_marks"),
          _slabs(r), r.get("evaluation_mode"), r.get("rfp_page"), _evidence(r)] for r in tq],
        [13 * mm, 8 * mm, 56 * mm, 10 * mm, 30 * mm, 18 * mm, 13 * mm, 26 * mm], styles, shade))
    if marks_not_found(rubric):
        story.append(Paragraph(MARKS_NOT_FOUND, styles["Warning"]))
    total = sum(float(r.get("max_marks") or 0) for r in tq)
    story.append(Paragraph(f"Sum of technical rows: {total:g} (tender total: {em.get('total_technical_marks')})",
                           styles["Meta"]))

    v2 = [("Lots", tm.get("lots")), ("Envelopes", em.get("envelopes")), ("L1 basis", em.get("l1_basis")),
          ("Evaluated price formula", em.get("evaluated_price_formula")), ("Price preferences", em.get("price_preferences")),
          ("JV rules", em.get("jv_rules")), ("Stages", em.get("stages")), ("Qualitative criteria", em.get("qualitative_criteria")),
          ("Bid security", tm.get("bid_security")), ("Site visit", tm.get("site_visit")),
          ("Contract rate type", tm.get("contract_rate_type")), ("Construction period", tm.get("construction_period")),
          ("Defects liability period", tm.get("defects_liability_period"))]
    v2 = [(k, v) for k, v in v2 if v not in (None, "", [], {})]
    terms = [(k, v) for k, v in (rubric.get("contract_terms") or {}).items() if v not in (None, "", [], {})]
    if v2 or terms:
        story.append(Paragraph("Lots, envelopes, preferences and contract terms", styles["ReportSectionHeading"]))
        story.append(_kv([(k, v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)) for k, v in v2 + terms], styles))

    story.append(Paragraph("Amendments: before and after", styles["ReportSectionHeading"]))
    changes = rubric.get("corrigenda_changes") or []
    if changes:
        story.append(_table(["Amendment", "Clause", "Before", "After", "Impact"],
                            [[c.get("source_file"), c.get("clause_ref"), c.get("before"), c.get("after"), c.get("impact")]
                             for c in changes],
                            [40 * mm, 26 * mm, 44 * mm, 44 * mm, 20 * mm], styles))
    else:
        story.append(Paragraph("No amendment changes were recorded.", styles["Body"]))
    kd = val.get("key_dates") or {}
    for kind, label in (("submission", "Submission deadline as read from each document"),
                        ("opening", "Bid opening as read from each document")):
        chain = kd.get(kind) or []
        if chain:
            story.append(Paragraph(f"{label}: " + " -> ".join(f"{c['date']} ({_safe(c['source'])})" for c in chain),
                                   styles["Meta"]))
    order = val.get("amendment_order") or []
    if order:
        story.append(Paragraph("Amendment order: " + "; ".join(
            f"{o['file']} ({o.get('published') or 'no date'}; {o.get('basis')})" for o in order), styles["Meta"]))

    story.append(Paragraph("Ambiguities", styles["ReportSectionHeading"]))
    amb = rubric.get("ambiguities") or []
    if amb:
        story.append(_table(["Page", "Exact quote", "Issue", "Found by"],
                            [[a.get("page"), a.get("quote"), a.get("issue"),
                              "validation" if a.get("origin") == "validation" else
                              ("model, confirmed by validation" if a.get("confirmed_by_validation") else "model")]
                             for a in amb],
                            [16 * mm, 70 * mm, 60 * mm, 28 * mm], styles, {i: WARNING_PALE for i in range(len(amb))}))
    else:
        story.append(Paragraph("None recorded.", styles["Body"]))

    conf = rubric.get("confidence_summary") or {}
    story.append(Paragraph("Needs review", styles["ReportSectionHeading"]))
    tot = conf.get("total") or {}
    story.append(Paragraph(
        f"{tot.get('verified', 0)} items verified from the documents, {tot.get('review', 0)} need review. "
        "Verified means the value was found in the tender's own text (exact span, numbers in the clause, no "
        "unconfirmed scan values, no conflicting document); it is decided by code, not by the model.", styles["Meta"]))
    items = conf.get("review_items") or []
    if items:
        story.append(_table(["Section", "Item", "Why", "Page"],
                            [[i.get("section"), i.get("item"), ", ".join(i.get("reasons") or []) + _both_values(i),
                              i.get("page") or ""] for i in items],
                            [30 * mm, 48 * mm, 70 * mm, 26 * mm], styles, {k: WARNING_PALE for k in range(len(items))}))
    else:
        story.append(Paragraph("Nothing needs review.", styles["Body"]))

    story.append(Paragraph("Validation warnings", styles["ReportSectionHeading"]))
    warnings = val.get("warnings") or []
    if warnings:
        story.append(_table(["Check", "Row", "Warning"],
                            [[w.get("check"), w.get("row") or "", w.get("message")] for w in warnings],
                            [32 * mm, 16 * mm, 126 * mm], styles,
                            {i: RED_PALE for i, w in enumerate(warnings) if w.get("severity") == "blocking"}))
    else:
        story.append(Paragraph("No warnings.", styles["Body"]))

    ext = rubric.get("extraction") or {}
    story.append(Paragraph("How this rubric was produced", styles["ReportSectionHeading"]))
    calls = ext.get("calls") or []
    story.append(_kv([
        ("Extraction model", ext.get("model")), ("Image readers", ", ".join(ext.get("ocr_models") or [])),
        ("RFP text sent", f"{ext.get('context_mode')} ({ext.get('rfp_pages_sent')} of {ext.get('rfp_pages')} pages)"),
        ("Extraction calls", "; ".join(
            f"{c.get('purpose')} think={c.get('think')} finish={c.get('finish_reason')} outcome={c.get('outcome')} "
            f"tokens={json.dumps(c.get('usage') or {})}" for c in calls)),
        ("Pages read from the image", ", ".join(f"{p['file']} p.{p['page']} ({p['method']})" for p in ext.get("pages") or [])
         or "None (all pages had typed text)"),
    ], styles))
    doc.build(story)
