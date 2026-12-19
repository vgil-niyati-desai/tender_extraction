from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import reportlab
import pymupdf
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    HRFlowable,
    LongTable,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus.doctemplate import LayoutError
from reportlab.platypus.tableofcontents import TableOfContents


INK = colors.HexColor("#18324b")
BLUE = colors.HexColor("#245d83")
PALE = colors.HexColor("#edf4f8")
MUTED = colors.HexColor("#536575")
WARNING = colors.HexColor("#8b4b12")
WARNING_PALE = colors.HexColor("#fff4e5")
RED = colors.HexColor("#8d2d27")
RED_PALE = colors.HexColor("#fff0ee")
GREEN = colors.HexColor("#28634d")
GREEN_PALE = colors.HexColor("#edf7f0")
GRID = colors.HexColor("#d5e0e7")
FONT_REGULAR = "Helvetica"
FONT_BOLD = "Helvetica-Bold"


class ReportGenerationError(ValueError):
    pass


def _configure_fonts() -> None:
    global FONT_REGULAR, FONT_BOLD
    windows_fonts = Path(os.environ.get("WINDIR", "C:\\Windows")) / "Fonts"
    reportlab_fonts = Path(reportlab.__file__).parent / "fonts"
    candidates = (
        (windows_fonts / "arial.ttf", windows_fonts / "arialbd.ttf"),
        (
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ),
        (reportlab_fonts / "Vera.ttf", reportlab_fonts / "VeraBd.ttf"),
    )
    for regular_path, bold_path in candidates:
        if not regular_path.is_file():
            continue
        if "TenderSans" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont("TenderSans", str(regular_path)))
        if (
            bold_path.is_file()
            and "TenderSans-Bold" not in pdfmetrics.getRegisteredFontNames()
        ):
            pdfmetrics.registerFont(TTFont("TenderSans-Bold", str(bold_path)))
        FONT_REGULAR = "TenderSans"
        FONT_BOLD = "TenderSans-Bold" if bold_path.is_file() else "TenderSans"
        return


def _styles():
    _configure_fonts()
    styles = getSampleStyleSheet()
    styles.add(
        ParagraphStyle(
            "CoverEyebrow",
            parent=styles["Normal"],
            fontName=FONT_BOLD,
            fontSize=9,
            leading=12,
            textColor=BLUE,
            alignment=TA_CENTER,
            spaceAfter=12,
        )
    )
    styles.add(
        ParagraphStyle(
            "ReportTitle",
            parent=styles["Title"],
            fontName=FONT_BOLD,
            fontSize=24,
            leading=30,
            textColor=INK,
            alignment=TA_CENTER,
            spaceAfter=10,
        )
    )
    styles.add(
        ParagraphStyle(
            "CoverSubtitle",
            parent=styles["BodyText"],
            fontName=FONT_REGULAR,
            fontSize=11,
            leading=16,
            textColor=MUTED,
            alignment=TA_CENTER,
            spaceAfter=10,
        )
    )
    styles.add(
        ParagraphStyle(
            "ReportSectionHeading",
            parent=styles["Heading2"],
            fontName=FONT_BOLD,
            fontSize=13,
            leading=17,
            textColor=BLUE,
            spaceBefore=14,
            spaceAfter=7,
            keepWithNext=True,
        )
    )
    styles.add(
        ParagraphStyle(
            "ContentHeading",
            parent=styles["Heading2"],
            fontName=FONT_BOLD,
            fontSize=12,
            leading=15,
            textColor=BLUE,
            spaceBefore=14,
            spaceAfter=6,
            keepWithNext=True,
        )
    )
    styles.add(
        ParagraphStyle(
            "FindingTitle",
            parent=styles["Heading3"],
            fontName=FONT_BOLD,
            fontSize=10.5,
            leading=14,
            textColor=INK,
            spaceBefore=10,
            spaceAfter=4,
            keepWithNext=True,
        )
    )
    styles.add(
        ParagraphStyle(
            "Body",
            parent=styles["BodyText"],
            fontName=FONT_REGULAR,
            fontSize=9,
            leading=13,
            textColor=INK,
            spaceAfter=5,
        )
    )
    styles.add(
        ParagraphStyle(
            "SmallBody",
            parent=styles["BodyText"],
            fontName=FONT_REGULAR,
            fontSize=8.5,
            leading=11,
            textColor=INK,
            spaceAfter=3,
        )
    )
    styles.add(
        ParagraphStyle(
            "Quote",
            parent=styles["BodyText"],
            fontName=FONT_REGULAR,
            fontSize=8,
            leading=10.5,
            textColor=MUTED,
        )
    )
    styles.add(
        ParagraphStyle(
            "Warning",
            parent=styles["BodyText"],
            fontName=FONT_BOLD,
            fontSize=8.5,
            leading=11,
            textColor=WARNING,
            spaceAfter=3,
        )
    )
    styles.add(
        ParagraphStyle(
            "Unresolved",
            parent=styles["BodyText"],
            fontName=FONT_BOLD,
            fontSize=8.5,
            leading=11,
            textColor=RED,
            spaceAfter=3,
        )
    )
    styles.add(
        ParagraphStyle(
            "Meta",
            parent=styles["BodyText"],
            fontName=FONT_REGULAR,
            fontSize=8.5,
            leading=11,
            textColor=MUTED,
            spaceAfter=3,
        )
    )
    styles.add(
        ParagraphStyle(
            "TableLabel",
            parent=styles["BodyText"],
            fontName=FONT_BOLD,
            fontSize=8,
            leading=10,
            textColor=INK,
        )
    )
    styles.add(
        ParagraphStyle(
            "TableText",
            parent=styles["BodyText"],
            fontName=FONT_REGULAR,
            fontSize=8.2,
            leading=11,
            textColor=INK,
        )
    )
    styles.add(
        ParagraphStyle(
            "TableHeader",
            parent=styles["BodyText"],
            fontName=FONT_BOLD,
            fontSize=8,
            leading=10,
            textColor=colors.white,
        )
    )
    styles.add(
        ParagraphStyle(
            "MandatoryStatus",
            parent=styles["TableText"],
            fontName=FONT_BOLD,
            textColor=BLUE,
        )
    )
    styles.add(
        ParagraphStyle(
            "ConditionalStatus",
            parent=styles["TableText"],
            fontName=FONT_BOLD,
            textColor=WARNING,
        )
    )
    styles.add(
        ParagraphStyle(
            "OptionalStatus",
            parent=styles["TableText"],
            fontName=FONT_BOLD,
            textColor=MUTED,
        )
    )
    styles.add(
        ParagraphStyle(
            "UnclearStatus",
            parent=styles["TableText"],
            fontName=FONT_BOLD,
            textColor=RED,
        )
    )
    styles.add(
        ParagraphStyle(
            "TOCTitle",
            parent=styles["Heading1"],
            fontName=FONT_BOLD,
            fontSize=18,
            leading=22,
            textColor=INK,
            spaceAfter=12,
        )
    )
    styles.add(
        ParagraphStyle(
            "TOCEntry",
            parent=styles["BodyText"],
            fontName=FONT_REGULAR,
            fontSize=9,
            leading=13,
            leftIndent=8,
            textColor=INK,
        )
    )
    return styles


def _safe(value: Any) -> str:
    if value is None or value == "":
        return "Not stated"
    return escape(str(value)).replace("\n", "<br/>")


def _paragraph(label: str, value: Any, style) -> Paragraph:
    return Paragraph(f"<b>{escape(label)}:</b> {_safe(value)}", style)


def _source_line(span: dict[str, Any]) -> str:
    if not isinstance(span, dict):
        return "Invalid source reference — verify against the original PDF"
    page_number = span.get("page_number")
    parts = [f"PDF page {page_number if page_number is not None else '?'}"]
    clause = span.get("clause_reference")
    locator = span.get("locator")
    if clause:
        parts.append(f"Clause/section {clause}")
    if locator:
        parts.append(str(locator))
    elif span.get("source_kind") in {"table", "form", "image"}:
        parts.append(str(span["source_kind"]).capitalize() + " reference not specified")
    verification_status = span.get("verification_status")
    if verification_status == "visual_source_verification_required":
        parts.append("visual verification required")
    elif verification_status == "source_mismatch":
        parts.append("quotation could not be verified")
    return " · ".join(parts)


def _source_issues(item: dict[str, Any], page_count: int) -> list[str]:
    spans = item.get("source_spans") or []
    if not spans:
        return ["No source quotation was supplied; verify against the original tender."]
    issues: list[str] = []
    for span in spans:
        if not isinstance(span, dict):
            issues.append("A source reference is malformed and requires verification.")
            continue
        page_number = span.get("page_number")
        if (
            not isinstance(page_number, int)
            or isinstance(page_number, bool)
            or page_number < 1
            or page_number > page_count
        ):
            issues.append(
                f"Source page {page_number!r} is outside the original tender page inventory."
            )
        if not str(span.get("quote") or "").strip():
            issues.append("A source reference has no quotation to verify.")
        if span.get("verification_status") == "source_mismatch":
            issues.append("A source quotation could not be matched to extracted text.")
        if span.get("verification_status") == "visual_source_verification_required":
            issues.append("A source quotation requires visual verification against the PDF.")
    return issues


def _finding_label(index: int, item: dict[str, Any], page_count: int) -> str:
    if item.get("reviewer_verdict") in {
        "unsupported",
        "ambiguous",
        "partially_supported",
    } or item.get("reconciliation_status") == "unresolved_correction_conflict":
        return f"Unresolved finding {index}"
    if (
        item.get("validation_issues")
        or item.get("independent_review_status") == "not_matched"
        or _source_issues(item, page_count)
    ):
        return f"Unverified finding {index}"
    return f"Finding {index}"


def _record_table(
    item: dict[str, Any],
    styles,
    relationships: list[dict[str, Any]],
    page_count: int,
) -> list[Any]:
    rows = [
        [
            Paragraph("Finding detail", styles["TableHeader"]),
            Paragraph("Tender analysis", styles["TableHeader"]),
        ]
    ]
    body_story: list[Any] = []

    def add_row(label: str, value: Any, style=None) -> None:
        if value is None or value == "" or value == []:
            return
        if isinstance(value, list):
            value = "; ".join(str(entry) for entry in value)
        value_paragraph = (
            value
            if isinstance(value, Paragraph)
            else Paragraph(_safe(value), style or styles["TableText"])
        )
        rows.append(
            [
                Paragraph(_safe(label), styles["TableLabel"]),
                value_paragraph,
            ]
        )

    kind_detail = item.get("obligation") or item.get("criterion")
    title = item.get("title") or item.get("criterion") or kind_detail or "Untitled finding"
    add_row("Finding", title)
    add_row("Classification", item.get("category", "Unclassified"))
    add_row("Independent review", item.get("report_review_label"))

    status = item.get("mandatory_status", "unclear")
    status_styles = {
        "mandatory": ("MandatoryStatus", PALE),
        "conditional": ("ConditionalStatus", WARNING_PALE),
        "optional": ("OptionalStatus", PALE),
        "unclear": ("UnclearStatus", RED_PALE),
    }
    status_style_name, status_background = status_styles.get(
        status, ("UnclearStatus", RED_PALE)
    )
    status_row = len(rows)
    add_row("Tender status", status, styles[status_style_name])
    for label, field in (
        ("Threshold", "threshold"),
        ("Unit", "threshold_unit"),
        ("Deadline / date", "deadline"),
    ):
        add_row(label, item.get(field))

    spans = item.get("source_spans") or []
    if spans:
        for span in spans:
            source = _source_line(span)
            quote = span.get("quote") if isinstance(span, dict) else None
            add_row("Original tender source", source)
            if quote:
                body_story.extend(
                    [
                        Paragraph(f"Source quotation · {_safe(source)}", styles["Meta"]),
                        Paragraph(f"“{_safe(quote)}”", styles["Quote"]),
                    ]
                )
            else:
                body_story.append(
                    Paragraph(
                        f"Source quotation unavailable · {_safe(source)}",
                        styles["Unresolved"],
                    )
                )
    else:
        add_row(
            "Source reference",
            "No source quotation was supplied. Verify this finding against the original tender.",
            styles["Unresolved"],
        )

    review_flags: list[str] = []
    reviewer_verdict = item.get("reviewer_verdict")
    if reviewer_verdict in {"unsupported", "ambiguous", "partially_supported"}:
        review_flags.append(
            f"Review status: {reviewer_verdict.replace('_', ' ')}."
        )
        if item.get("reviewer_explanation"):
            review_flags.append(str(item["reviewer_explanation"]))
    if item.get("independent_review_status") == "not_matched":
        review_flags.append("This finding has not been corroborated by the source review.")
    if item.get("reconciliation_status") == "unresolved_correction_conflict":
        review_flags.append("Conflicting proposed corrections remain unresolved.")
    review_flags.extend(str(value) for value in item.get("ambiguity_warnings") or [])
    review_flags.extend(str(value) for value in item.get("validation_issues") or [])
    review_flags.extend(
        str(value) for value in item.get("source_verification_warnings") or []
    )
    review_flags.extend(_source_issues(item, page_count))
    if review_flags:
        body_story.extend(
            Paragraph(f"Review / verification flag: {_safe(flag)}", styles["Unresolved"])
            for flag in review_flags
        )
    elif reviewer_verdict == "supported" or item.get("independently_confirmed"):
        add_row("Source review", "Supported.")

    if item.get("reconciliation_status") == "corrected_by_reviewer":
        body_story.append(
            _paragraph("Reconciliation", "Corrected during reconciliation.", styles["Meta"])
        )
        if item.get("reviewer_correction_rationale"):
            body_story.append(
                _paragraph(
                    "Correction rationale",
                    item["reviewer_correction_rationale"],
                    styles["Body"],
                )
            )
    for span in item.get("reviewer_source_spans") or []:
        reviewer_quote = span.get("quote") if isinstance(span, dict) else None
        body_story.append(
            Paragraph(f"Additional source evidence · {_safe(_source_line(span))}", styles["Meta"])
        )
        if reviewer_quote:
            body_story.append(
                Paragraph(f"“{_safe(reviewer_quote)}”", styles["Quote"])
            )

    item_id = item.get("id")
    for relation in relationships:
        if relation.get("source_id") != item_id and relation.get("target_id") != item_id:
            continue
        other = (
            relation.get("target_id")
            if relation.get("source_id") == item_id
            else relation.get("source_id")
        )
        body_story.append(
            _paragraph(
                "Related finding",
                f"{relation.get('kind')} with {other}: {relation.get('explanation')}",
                styles["Body"],
            )
        )

    table = LongTable(
        rows,
        colWidths=[39 * mm, 117 * mm],
        repeatRows=1,
        splitByRow=1,
        hAlign="LEFT",
    )
    table_commands = [
        ("BACKGROUND", (0, 0), (-1, 0), BLUE),
        ("BACKGROUND", (0, 1), (-1, -1), colors.white),
        ("BACKGROUND", (0, 1), (0, -1), PALE),
        ("BACKGROUND", (0, status_row), (-1, status_row), status_background),
        ("GRID", (0, 0), (-1, -1), 0.35, GRID),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]
    table.setStyle(TableStyle(table_commands))
    story: list[Any] = [table, Spacer(1, 2 * mm)]
    if kind_detail and kind_detail != title:
        story.append(_paragraph("Obligation / criterion", kind_detail, styles["Body"]))
    for label, field in (
        ("Conditions / exceptions", "condition_or_exception"),
        ("Conditions / exceptions", "conditions_or_exceptions"),
        ("Supporting evidence requested", "evidence_requested"),
    ):
        value = item.get(field)
        if value:
            if isinstance(value, list):
                value = "; ".join(str(entry) for entry in value)
            story.append(_paragraph(label, value, styles["Body"]))
    story.extend(body_story)
    story.extend([HRFlowable(width="100%", thickness=0.5, color=GRID), Spacer(1, 3)])
    return story


class _TenderReportTemplate(BaseDocTemplate):
    def __init__(self, path: Path, title: str, tender_reference: str | None):
        super().__init__(
            str(path),
            pagesize=A4,
            leftMargin=18 * mm,
            rightMargin=18 * mm,
            topMargin=25 * mm,
            bottomMargin=21 * mm,
            title=title,
            author="Standalone Tender Analysis POC",
        )
        self.report_title = title
        self.tender_reference = tender_reference or "Tender reference not stated"
        frame = Frame(
            self.leftMargin,
            self.bottomMargin,
            self.width,
            self.height,
            id="report",
            leftPadding=0,
            rightPadding=0,
            topPadding=0,
            bottomPadding=0,
        )
        self.addPageTemplates(
            PageTemplate(
                id="report",
                frames=[frame],
                onPage=self._draw_page_chrome,
            )
        )

    def _draw_page_chrome(self, canvas, document) -> None:
        canvas.saveState()
        width, height = A4
        if document.page > 1:
            canvas.setStrokeColor(GRID)
            canvas.setLineWidth(0.6)
            canvas.line(18 * mm, height - 19 * mm, width - 18 * mm, height - 19 * mm)
            canvas.setFont(FONT_BOLD, 7.5)
            canvas.setFillColor(INK)
            canvas.drawString(18 * mm, height - 15 * mm, self.report_title)
            canvas.setFont(FONT_REGULAR, 7.5)
            canvas.setFillColor(MUTED)
            canvas.drawRightString(
                width - 18 * mm,
                height - 15 * mm,
                self.tender_reference[:90],
            )
        canvas.line(18 * mm, 15 * mm, width - 18 * mm, 15 * mm)
        canvas.drawString(18 * mm, 10 * mm, "Tender-only analysis | verify against original PDF")
        canvas.drawRightString(width - 18 * mm, 10 * mm, f"Report page {document.page}")
        canvas.restoreState()

    def afterFlowable(self, flowable) -> None:
        if (
            isinstance(flowable, Paragraph)
            and flowable.style.name == "ReportSectionHeading"
        ):
            self.notify(
                "TOCEntry",
                (0, flowable.getPlainText(), self.page),
            )


def _cover_story(
    title: str,
    metadata: dict[str, Any],
    status: dict[str, Any],
    styles,
) -> list[Any]:
    page_count = status.get("page_count", 0)
    status_value = str(status.get("status", "unknown")).upper()
    complete = status.get("status") == "complete"
    details = [
        ("Tender title", metadata.get("title")),
        ("Issuing authority", metadata.get("issuing_authority")),
        ("Tender reference", metadata.get("reference_number")),
        ("Submission deadline", metadata.get("submission_deadline")),
        ("Original PDF", status.get("original_filename")),
        ("Original PDF pages", page_count),
        ("Analysis status", status_value),
    ]
    rows = [
        [
            Paragraph(_safe(label), styles["TableLabel"]),
            Paragraph(_safe(value), styles["TableText"]),
        ]
        for label, value in details
    ]
    identity_table = Table(rows, colWidths=[42 * mm, 114 * mm], hAlign="LEFT")
    identity_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), PALE),
                ("GRID", (0, 0), (-1, -1), 0.4, GRID),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    story: list[Any] = [
        Spacer(1, 25 * mm),
        Paragraph(
            "COMPLETE · STANDALONE TENDER ANALYSIS" if complete else "PARTIAL · STANDALONE TENDER ANALYSIS",
            styles["CoverEyebrow"],
        ),
        Paragraph(_safe(title), styles["ReportTitle"]),
        Paragraph(
            "Source-linked analysis prepared from the original tender",
            styles["CoverSubtitle"],
        ),
        Spacer(1, 7 * mm),
        HRFlowable(width="45%", thickness=1.5, color=BLUE, hAlign="CENTER"),
        Spacer(1, 9 * mm),
        identity_table,
        Spacer(1, 9 * mm),
        Paragraph(
            "This report analyses tender conditions only. It does not assess whether any bidder or company qualifies.",
            styles["Meta"],
        ),
    ]
    if not complete:
        story.extend(
            [
                Spacer(1, 6 * mm),
                Paragraph(
                    "PARTIAL — this report must not be relied on as a complete tender review.",
                    styles["Unresolved"],
                ),
            ]
        )
    story.append(PageBreak())
    return story


def _coverage_story(status: dict[str, Any], styles) -> list[Any]:
    page_states: dict[str, int] = {}
    analyzed_pages = 0
    reviewed_pages = 0
    for page in status.get("pages", []):
        state = page.get("state", "pending")
        page_states[state] = page_states.get(state, 0) + 1
        analyzed_pages += bool(page.get("analyzed"))
        reviewed_pages += bool(page.get("independently_reviewed"))
    state_summary = ", ".join(
        f"{count} {state.replace('_', ' ')}"
        for state, count in sorted(page_states.items())
    ) or "No page status recorded"
    rows = [
        [
            Paragraph("Coverage measure", styles["TableHeader"]),
            Paragraph("Result", styles["TableHeader"]),
        ],
        [
            Paragraph("Tender pages", styles["TableLabel"]),
            Paragraph(str(status.get("page_count", 0)), styles["TableText"]),
        ],
        [
            Paragraph("Page readability", styles["TableLabel"]),
            Paragraph(_safe(state_summary), styles["TableText"]),
        ],
        [
            Paragraph("Pages analyzed", styles["TableLabel"]),
            Paragraph(str(analyzed_pages), styles["TableText"]),
        ],
        [
            Paragraph("Pages independently reviewed", styles["TableLabel"]),
            Paragraph(str(reviewed_pages), styles["TableText"]),
        ],
    ]
    table = Table(rows, colWidths=[65 * mm, 91 * mm], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), BLUE),
                ("BACKGROUND", (0, 1), (0, -1), PALE),
                ("GRID", (0, 0), (-1, -1), 0.35, GRID),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story = [
        Paragraph("Analysis coverage", styles["ContentHeading"]),
        table,
        Spacer(1, 4 * mm),
    ]
    for label, numbers in (
        ("Pages without validated report content or with omitted findings", status.get("missing_report_pages", [])),
        ("Pages awaiting or lacking independent report review", status.get("unreviewed_report_pages", [])),
        ("Findings omitted pending validation or report preparation", status.get("omitted_finding_ids", [])),
    ):
        if numbers:
            story.append(Paragraph(f"{label}: {_safe(', '.join(map(str, numbers)))}", styles["Unresolved"]))
    for page in status.get("pages", []):
        if status.get("status") != "complete" and (
            page.get("state") != "readable" or page.get("issue_messages")
        ):
            details = "; ".join(page.get("issue_messages") or [])
            story.append(Paragraph(
                f"Page {_safe(page.get('page_number'))} · {_safe(page.get('state'))} · {_safe(details)}",
                styles["Unresolved"],
            ))
    return story


def _review_issues_story(issues: list[str], styles) -> list[Any]:
    if not issues:
        return []
    story: list[Any] = [
        Paragraph("Unresolved issues and verification notes", styles["ContentHeading"])
    ]
    story.extend(
        Paragraph(f"• {_safe(issue)}", styles["Unresolved"])
        for issue in issues
    )
    story.append(Spacer(1, 3 * mm))
    return story


def _validate_prepared_content(
    kind: str,
    prepared_content: list[dict[str, Any]] | None,
    records: list[dict[str, Any]],
    page_count: int,
) -> list[dict[str, Any]]:
    if kind not in {"requirements", "qualification"}:
        raise ReportGenerationError(f"Unknown report type: {kind}.")
    if not isinstance(prepared_content, list) or not prepared_content:
        raise ReportGenerationError(
            f"The {kind} report content is missing."
        )
    if not isinstance(records, list):
        raise ReportGenerationError(f"The reconciled {kind} findings are invalid.")
    if any(
        not isinstance(record, dict)
        or not isinstance(record.get("id"), str)
        or not record["id"].strip()
        for record in records
    ):
        raise ReportGenerationError(f"The reconciled {kind} findings contain invalid records.")
    if not isinstance(page_count, int) or isinstance(page_count, bool) or page_count < 1:
        raise ReportGenerationError("The original tender page count is invalid.")

    record_by_id = {
        record.get("id"): record
        for record in records
        if isinstance(record, dict) and isinstance(record.get("id"), str)
    }
    seen_chunk_ids: set[str] = set()
    for chunk in prepared_content:
        if not isinstance(chunk, dict) or chunk.get("report_type") != kind:
            raise ReportGenerationError(
                f"The {kind} report contains a missing or mismatched report chunk."
            )
        if not isinstance(chunk.get("chunk_id"), str) or not chunk["chunk_id"].strip():
            raise ReportGenerationError(f"The {kind} report has a chunk without an ID.")
        if chunk["chunk_id"] in seen_chunk_ids:
            raise ReportGenerationError(
                f"The {kind} report contains duplicate chunk ID {chunk['chunk_id']}."
            )
        seen_chunk_ids.add(chunk["chunk_id"])
        if not isinstance(chunk.get("executive_summary"), str) or not chunk[
            "executive_summary"
        ].strip():
            raise ReportGenerationError(
                f"The {kind} report chunk {chunk['chunk_id']} has no substantive summary."
            )
        chunk_pages = chunk.get("pages_covered")
        if (
            not isinstance(chunk_pages, list)
            or not chunk_pages
            or any(
                not isinstance(page, int)
                or isinstance(page, bool)
                or page < 1
                or page > page_count
                for page in chunk_pages
            )
            or len(set(chunk_pages)) != len(chunk_pages)
        ):
            raise ReportGenerationError(
                f"The {kind} report chunk {chunk['chunk_id']} has invalid source-page coverage."
            )
        sections = chunk.get("sections")
        if not isinstance(sections, list) or not sections:
            raise ReportGenerationError(
                f"The {kind} report chunk {chunk['chunk_id']} has no sections."
            )
        section_finding_ids: list[str] = []
        seen_section_ids: set[str] = set()
        for section in sections:
            if (
                not isinstance(section, dict)
                or not isinstance(section.get("heading"), str)
                or not section["heading"].strip()
                or not isinstance(section.get("narrative"), str)
                or not section["narrative"].strip()
            ):
                raise ReportGenerationError(
                    f"The {kind} report chunk {chunk['chunk_id']} has an incomplete section."
                )
            section_id = section.get("section_id")
            if not isinstance(section_id, str) or not section_id.strip():
                raise ReportGenerationError(
                    f"The {kind} report chunk {chunk['chunk_id']} has a section without an ID."
                )
            if section_id in seen_section_ids:
                raise ReportGenerationError(
                    f"The {kind} report chunk {chunk['chunk_id']} has duplicate section IDs."
                )
            seen_section_ids.add(section_id)
            section_pages = section.get("pages_covered")
            if (
                not isinstance(section_pages, list)
                or not section_pages
                or any(
                    not isinstance(page, int)
                    or isinstance(page, bool)
                    or page < 1
                    or page > page_count
                    for page in section_pages
                )
                or len(set(section_pages)) != len(section_pages)
                or not set(section_pages).issubset(set(chunk_pages))
            ):
                raise ReportGenerationError(
                    f"The {kind} report section {section['heading']} has invalid page references."
                )
            finding_ids = section.get("finding_ids", [])
            if not isinstance(finding_ids, list) or any(
                not isinstance(finding_id, str) for finding_id in finding_ids
            ) or len(set(finding_ids)) != len(finding_ids):
                raise ReportGenerationError(
                    f"The {kind} report section {section['heading']} has invalid finding references."
                )
            section_finding_ids.extend(finding_ids)
        accounted = chunk.get("record_ids_accounted_for", [])
        if (
            not isinstance(accounted, list)
            or any(not isinstance(finding_id, str) for finding_id in accounted)
            or len(set(accounted)) != len(accounted)
            or set(accounted) != set(section_finding_ids)
            or len(accounted) != len(section_finding_ids)
        ):
            raise ReportGenerationError(
                f"The {kind} report chunk {chunk['chunk_id']} has inconsistent finding accounting."
            )
        unknown = set(section_finding_ids) - set(record_by_id)
        if unknown:
            raise ReportGenerationError(
                f"The {kind} report references missing reconciled findings: {', '.join(sorted(unknown))}."
            )
    return prepared_content


def write_report(
    output_path: Path,
    kind: str,
    metadata: dict[str, Any],
    status: dict[str, Any],
    records: list[dict[str, Any]],
    relationships: list[dict[str, Any]],
    issues: list[str],
    prepared_content: list[dict[str, Any]] | None = None,
) -> None:
    title = "Requirements Report" if kind == "requirements" else "Qualification Report"
    if status.get("status") != "complete":
        title = f"PARTIAL {title}"
    if not isinstance(metadata, dict) or not isinstance(status, dict):
        raise ReportGenerationError("Tender metadata or job status is invalid.")
    if not isinstance(relationships, list) or any(
        not isinstance(relation, dict) for relation in relationships
    ):
        raise ReportGenerationError("Reconciled report relationships are invalid.")
    if not isinstance(issues, list) or any(
        not isinstance(issue, str) for issue in issues
    ):
        raise ReportGenerationError("Report verification notes are invalid.")
    chunks = _validate_prepared_content(
        kind,
        prepared_content,
        records,
        status.get("page_count", 0),
    )
    styles = _styles()
    reference = metadata.get("reference_number")
    doc = _TenderReportTemplate(output_path, title, str(reference) if reference else None)
    sections = [
        section
        for chunk in chunks
        for section in chunk["sections"]
    ]
    finding_count = len(records)

    story: list[Any] = _cover_story(title, metadata, status, styles)
    if len(sections) >= 3 or finding_count >= 15:
        toc = TableOfContents()
        toc.levelStyles = [styles["TOCEntry"]]
        toc.dotsMinLevel = 0
        story.extend(
            [
                Paragraph("Contents", styles["TOCTitle"]),
                toc,
                PageBreak(),
            ]
        )

    story.extend(_coverage_story(status, styles))
    story.extend(_review_issues_story(issues, styles))
    record_by_id = {
        record["id"]: record
        for record in records
        if isinstance(record, dict) and isinstance(record.get("id"), str)
    }
    rendered_ids: set[str] = set()
    for chunk in chunks:
        story.append(
            Paragraph(
                "Report analysis",
                styles["ContentHeading"],
            )
        )
        story.append(Paragraph(_safe(chunk["executive_summary"]), styles["Body"]))
        if chunk.get("report_review_label"):
            story.append(Paragraph(_safe(chunk["report_review_label"]), styles["Meta"]))
        story.append(
            _paragraph(
                "Original PDF pages considered",
                ", ".join(str(page) for page in chunk["pages_covered"]),
                styles["Meta"],
            )
        )
        for section in chunk["sections"]:
            story.append(
                Paragraph(_safe(section["heading"]), styles["ReportSectionHeading"])
            )
            story.append(Paragraph(_safe(section["narrative"]), styles["Body"]))
            story.append(
                _paragraph(
                    "Original PDF pages",
                    ", ".join(str(page) for page in section["pages_covered"]),
                    styles["Meta"],
                )
            )
            for finding_id in section.get("finding_ids", []):
                record = record_by_id[finding_id]
                if finding_id in rendered_ids:
                    raise ReportGenerationError(
                        f"Reconciled finding {finding_id} appears in multiple report sections."
                    )
                rendered_ids.add(finding_id)
                story.append(
                    Paragraph(
                        _finding_label(
                            len(rendered_ids), record, status["page_count"]
                        ),
                        styles["FindingTitle"],
                    )
                )
                story.extend(
                    _record_table(
                        record, styles, relationships, status["page_count"]
                    )
                )
                story.append(Spacer(1, 4 * mm))

    remaining_records = [
        record
        for record in records
        if record.get("id") not in rendered_ids
    ]
    if remaining_records:
        story.append(
            Paragraph("Additional reconciled findings", styles["ReportSectionHeading"])
        )
        story.append(
            Paragraph(
                "These reconciled findings were not linked to a report section; they are retained here rather than omitted.",
                styles["Meta"],
            )
        )
        for record in remaining_records:
            story.append(
                Paragraph(
                    _finding_label(
                        len(rendered_ids) + 1, record, status["page_count"]
                    ),
                    styles["FindingTitle"],
                )
            )
            story.extend(
                _record_table(
                    record, styles, relationships, status["page_count"]
                )
            )
            story.append(Spacer(1, 4 * mm))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        doc.multiBuild(story)
    except (LayoutError, OSError, ValueError, RuntimeError) as error:
        raise ReportGenerationError(
            f"Could not render the {kind} PDF report: {error}"
        ) from error


def write_both_reports(
    job_directory: Path,
    metadata: dict[str, Any],
    status: dict[str, Any],
    requirements: list[dict[str, Any]],
    qualifications: list[dict[str, Any]],
    relationships: list[dict[str, Any]],
    issues: list[str],
    prepared_content: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, str]:
    if not isinstance(prepared_content, dict):
        raise ReportGenerationError("Content for both reports is missing.")
    requirements_path = job_directory / "requirements-report.pdf"
    qualifications_path = job_directory / "qualification-report.pdf"
    write_report(
        requirements_path,
        "requirements",
        metadata,
        status,
        requirements,
        relationships,
        issues,
        prepared_content.get("requirements"),
    )
    write_report(
        qualifications_path,
        "qualification",
        metadata,
        status,
        qualifications,
        relationships,
        issues,
        prepared_content.get("qualification"),
    )
    for path in (requirements_path, qualifications_path):
        if not path.is_file() or path.stat().st_size < 5:
            raise ReportGenerationError(
                f"The generated report file is missing or empty: {path.name}."
            )
        try:
            verification = pymupdf.open(path)
        except (pymupdf.FileDataError, OSError, RuntimeError) as error:
            raise ReportGenerationError(
                f"The generated PDF could not be opened for verification: {path.name}."
            ) from error
        try:
            if not verification.is_pdf or verification.page_count < 1:
                raise ReportGenerationError(
                    f"The generated report is not a readable PDF: {path.name}."
                )
        finally:
            verification.close()
    return {
        "requirements": requirements_path.name,
        "qualification": qualifications_path.name,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
