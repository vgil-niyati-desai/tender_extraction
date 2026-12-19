from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import nullcontext
from typing import Any

import pymupdf

from .llmthing import LLMThingClient, LLMThingError, user_message
from .finding_ledger import (FindingLedger, active_ledger, create_source_inventory,
                             digest, raw_response_recorder)
from .models import (
    ChunkAnalysis,
    PrimaryChunkAnalysis,
    PrimaryAnalysisProgress,
    IndependentAudit,
    JobStatus,
    ModelRunStatus,
    PageReading,
    PageStatus,
    PreparedReportChunk,
    Synthesis,
)
from .pdf_input import (
    PDFInputError,
    inspect_pdf,
    page_image_data_url,
    page_image_tiles,
    read_page,
    split_page_region,
)
from .reports import write_both_reports, write_report
from .settings import settings
from .storage import (
    job_directory,
    load_status,
    persist_record,
    save_status,
    utc_now,
)
from .validation import (
    compare_independent_results,
    normalize_source_text,
    normalize_evidence_value,
    page_source_text,
    validate_item,
    validate_relationships,
)

logger = logging.getLogger(__name__)

READ_SYSTEM = """You are reading one page of a tender for a complete tender-analysis workflow.
Transcribe visible wording faithfully, preserve tables as rows and columns, identify headings,
forms and clause references, and mark unreadable regions. The page image is authoritative.
Assess only visible source content. Mark content unreadable only when visible text, table data,
form content or a meaningful diagram is illegible. Do not mark blank margins or content outside
the current image crop as unreadable. Supplemental PDF text is only a comparison aid. Do not
infer missing wording or page references."""

ANALYSIS_SYSTEM = """You are the primary tender requirements analyst. Analyze every supplied page,
including tables, annexures, forms, notes and clauses that continue across page boundaries.
Return only actual bidder obligations or assessable tender conditions. Exclude authority
background, general scope descriptions without a bidder obligation, definitions without an
obligation, and post-award duties incorrectly presented as pre-bid eligibility. Keep every
independently assessable obligation separate. Identify eligibility and qualification criteria,
thresholds, units, dates, conditions, exceptions and requested evidence. Mark mandatory,
conditional, optional or unclear. Preserve repeated occurrences and conflicting values; do not
deduplicate or choose a preferred value. Every item needs exact source quotations with supplied
page numbers and clause references only when visible. Use null/empty fields where the tender
does not state something. Do not assess any bidder or invent missing content."""

REPORT_PREPARATION_SYSTEM = """You are preparing substantive tender-report content from the
original page-addressed source material and the findings you produced. Prepare the requested
report as a coherent, useful document section, not as a restatement of raw fields. Preserve every
provided finding ID exactly once across the section finding lists and account for every supplied
ID. Do not invent, remove, merge or reclassify findings. Explain conditions and exceptions only
when supported by the supplied source. If this chunk contains no findings for this report, state
that explicitly without implying the whole tender has none. Cite original page numbers through
pages_covered and section pages; do not assess any bidder."""

SYNTHESIS_SYSTEM = """You are reconciling structured findings from a complete tender. Do not
rewrite, merge or delete individual requirements. Link parent/child requirements, repeated
occurrences and conflicting conditions by their supplied IDs. Identify ambiguities and read
tender-identification details only when supported by a quotation in the supplied page material.
Do not assess a bidder, invent references, or choose between conflicting values."""

AUDIT_SYSTEM = """You are the independent reviewer. Inspect the original tender page image and
source text independently. Identify missed bidder obligations and qualification criteria, then
review the supplied primary findings and the actual prepared content for BOTH reports. Check
interpretations, exceptions, figures, units, quotations and page/clause references. You may add
valid source-supported findings and propose complete corrected records or corrected report
sections; do not merely approve or reject. Cite exact source text for every correction or addition.
Preserve disagreements that the source does not resolve as ambiguous. Do not infer text or assess a
bidder."""


def _messages(system: str, prompt: str, image_url: str | None = None) -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": system},
        user_message(prompt, image_url),
    ]


async def _ledger_chat_json(client, name, model, messages, max_tokens, *, origin, pages, unit):
    ledger = active_ledger.get()
    token = raw_response_recorder.set(
        (lambda raw: ledger.capture_raw(raw, origin, pages, unit)) if ledger else None
    )
    try:
        return await client.chat_json(name, model, messages, max_tokens=max_tokens)
    finally:
        raw_response_recorder.reset(token)


def _page_prompt(page_number: int, page_count: int, text_layer: str, tile: str | None = None) -> str:
    if tile:
        return (
            f"Transcribe only the visible {tile} crop from original PDF page "
            f"{page_number} of {page_count}. Preserve wording, table cells, clause "
            "labels, form fields and headings. The crop intentionally excludes the rest "
            "of the page; assess readability only for content visible inside this crop. "
            "Return the original page number and identify any visible but illegible content."
        )
    supplement = (
        f"\n\nSupplemental PDF text layer for comparison:\n{text_layer}"
        if text_layer
        else "\n\nNo usable PDF text layer was detected."
    )
    return (
        f"Read original PDF page {page_number} of {page_count}. Faithfully transcribe "
        "visible wording, table cells, clause labels, form fields and headings. State "
        "readability and describe unreadable regions. Do not classify requirements. "
        f"Return the original PDF page number. If visible, separately record the printed page label.{supplement}"
    )


def _analysis_prompt(
    pages: list[dict[str, Any]], chunk_number: int | str, chunk_count: int
) -> str:
    serialized = json.dumps(pages, ensure_ascii=False)
    return (
        f"Analyze chunk {chunk_number} of {chunk_count}. Page numbers are original PDF page numbers. "
        "Adjacent context pages may overlap with another chunk; do not treat overlap alone as a "
        "second occurrence. If the same requirement appears at two distinct source locations, keep "
        "both quotations as distinct occurrences. Include all page numbers actually considered in "
        "pages_covered. Return the schema's separate requirement and qualification lists.\n\n"
        f"Page-addressed content:\n{serialized}"
    )


def _audit_prompt(
    page: dict[str, Any],
    page_number: int,
    page_count: int,
    primary_records: list[dict[str, Any]],
    report_content: list[dict[str, Any]],
) -> str:
    return (
        f"Review original source page {page_number} of {page_count}. Independently identify any "
        "missed bidder obligations and qualification criteria. Review every primary record and "
        "every supplied report-content chunk for both report types. Return a review for every "
        "supplied primary record ID and every supplied report chunk, and no unknown IDs. For each "
        "record, explain support and cite the source. For each report chunk, list the IDs of all "
        "sections you reviewed. If correcting a record, return the complete corrected record with "
        "exact evidence. If correcting a report section or summary, return the corrected content "
        "and source evidence. Preserve unsupported or ambiguous differences as unresolved; do not "
        "silently select a value.\n\n"
        f"Independent page reading:\n{json.dumps(page, ensure_ascii=False)}\n\n"
        f"Primary records to review:\n{json.dumps(primary_records, ensure_ascii=False)}\n\n"
        f"Completed Requirements and Qualification Report content:\n"
        f"{json.dumps(report_content, ensure_ascii=False)}"
    )


def _report_preparation_prompt(
    report_type: str,
    chunk_id: str,
    pages: list[dict[str, Any]],
    records: list[dict[str, Any]],
) -> str:
    return (
        f"Prepare the {report_type} report content for source chunk {chunk_id}. "
        "The pages and findings below are original-page-addressed. Organize the substantive "
        "analysis into a concise executive summary and useful sections. Explain the findings "
        "without adding claims. The application assigns finding IDs and page coverage. "
        "For an empty finding list, "
        "state only that this chunk yielded no findings for this report, not that the whole tender "
        "contains none. Return report_type exactly as requested and pages_covered exactly as "
        "supplied.\n\n"
        f"Original page material:\n{json.dumps(pages, ensure_ascii=False)}\n\n"
        f"Your analyzed findings:\n{json.dumps(records, ensure_ascii=False)}"
    )


def _page_analysis_record(page: dict[str, Any]) -> dict[str, Any]:
    return {
        "page_number": page["page_number"],
        "text_layer": page.get("text_layer", ""),
        "transcription": page.get("transcription", ""),
        "supplemental_transcription": page.get("supplemental_transcription", ""),
        "tables": page.get("tables", []),
        "forms_and_annexures": page.get("forms_and_annexures", []),
        "clauses": page.get("clauses", []),
        "state": page.get("state", "unreadable"),
        "unreadable_regions": page.get("unreadable_regions", []),
    }


def _page_status(
    status: JobStatus,
    page_number: int,
    state: str | None = None,
    issues: list[str] | None = None,
    analyzed: bool | None = None,
    independently_reviewed: bool | None = None,
    role: str | None = None,
) -> None:
    page = status.pages[page_number - 1]
    if state is not None:
        if role == "primary_reader":
            page.primary_read_state = state
        elif role == "independent_reviewer":
            page.reviewer_read_state = state
        else:
            page.state = state
        if role in {"primary_reader", "independent_reviewer"}:
            rank = {"pending": -1, "readable": 0, "partially_readable": 1, "unreadable": 2}
            page.state = max(
                (page.primary_read_state, page.reviewer_read_state),
                key=lambda value: rank[value],
            )
    if issues:
        page.issue_messages = list(dict.fromkeys(page.issue_messages + issues))
    if analyzed is not None:
        if role == "primary_reader":
            page.primary_analyzed = analyzed
            page.analyzed = analyzed
        elif role == "independent_reviewer":
            page.reviewer_analyzed = analyzed
        else:
            page.analyzed = analyzed
    if independently_reviewed is not None:
        page.independently_reviewed = independently_reviewed
        page.reviewer_reviewed = independently_reviewed
    page.issue_count = len(page.issue_messages)
    save_status(status)


def _update_model_run(
    status: JobStatus,
    role: str,
    *,
    state: str | None = None,
    stage: str | None = None,
    pages_completed: int | None = None,
    error_code: str | None = None,
) -> None:
    model_run = next(model for model in status.model_runs if model.role == role)
    if state is not None:
        model_run.state = state
    if stage is not None:
        model_run.stage = stage
    if pages_completed is not None:
        model_run.pages_completed = pages_completed
    if error_code is not None:
        model_run.error_code = error_code
    save_status(status)


def _image_fallback_sides(max_side: int) -> list[int]:
    return list(
        dict.fromkeys(
            (max_side, max(300, int(max_side * 2 / 3)), max(300, max_side // 2))
        )
    )


async def _read_image(
    client: LLMThingClient,
    page: pymupdf.Page,
    page_number: int,
    page_count: int,
    text_layer: str,
    max_tokens: int,
    region: str | None = None,
    image_override: str | None = None,
    initial_image: str | None = None,
) -> PageReading:
    last_size_error: LLMThingError | None = None
    max_sides = (
        [settings.page_tile_max_side]
        if image_override
        else _image_fallback_sides(settings.page_image_max_side)
    )
    for max_side in max_sides:
        if image_override:
            image = image_override
        elif initial_image and max_side == max_sides[0]:
            image = initial_image
        else:
            image = page_image_data_url(page, max_side=max_side)
        try:
            result = await client.chat_json(
                "tender_page_reading",
                PageReading,
                _messages(
                    READ_SYSTEM,
                    _page_prompt(page_number, page_count, text_layer, region),
                    image,
                ),
                max_tokens=max_tokens,
            )
        except LLMThingError as error:
            if error.code == "image_too_large" and max_side != max_sides[-1]:
                last_size_error = error
                continue
            raise
        if result.page_number != page_number:
            # The request owns the PDF identity. Keep the response for inspection
            # and require visual recovery without discarding the local text layer.
            reported = result.page_number
            result = result.model_copy(update={
                "page_number": page_number, "state": "partially_readable",
                "notes": [*result.notes, f"PAGE_NUMBER_MISMATCH: model reported {reported}; requested PDF page {page_number}."],
                "unreadable_regions": [*result.unreadable_regions, "Page identity requires visual confirmation."],
            })
        if (
            result.state == "readable"
            and not result.transcription.strip()
            and not result.tables
            and not result.forms_and_annexures
            and not result.clauses
        ):
            result.state = "partially_readable"
            result.notes.append(
                "No text or structured content was extracted; confirm whether the page is blank or content was missed."
            )
        return result
    if last_size_error is not None:
        raise last_size_error
    raise LLMThingError("PAGE_IMAGE_FAILED", f"Could not process source page {page_number}.")


async def _read_region_tree(
    client: LLMThingClient,
    page: pymupdf.Page,
    page_number: int,
    page_count: int,
    region: str,
    clip: pymupdf.Rect,
    image: str,
    max_tokens: int,
    depth: int = 0,
) -> tuple[list[dict[str, Any]], list[str]]:
    try:
        reading = await _read_image(
            client,
            page,
            page_number,
            page_count,
            "",
            max_tokens,
            region=region,
            image_override=image,
        )
    except LLMThingError as error:
        if error.fatal_for_job:
            raise
        if error.code == "image_too_large":
            try:
                smaller_image = page_image_data_url(
                    page,
                    max_side=settings.page_tile_fallback_max_side,
                    clip=clip,
                )
                reading = await _read_image(
                    client,
                    page,
                    page_number,
                    page_count,
                    "",
                    max_tokens,
                    region=region,
                    image_override=smaller_image,
                )
            except LLMThingError as smaller_error:
                if smaller_error.fatal_for_job:
                    raise
                error = smaller_error
            else:
                return [
                    {
                        "region": region,
                        **reading.model_dump(mode="json"),
                    }
                ], []

        if error.code not in {"LLMTHING_OUTPUT_TRUNCATED", "image_too_large"} or depth >= 3:
            return [], [f"{region} failed ({error.code})."]

        subregions = split_page_region(clip)
        subimages = page_image_tiles(
            page,
            max_side=settings.page_tile_max_side,
            clip=clip,
        )
        readings: list[dict[str, Any]] = []
        failures: list[str] = []
        names = ("upper band", "lower band")
        for name, subregion, subimage in zip(names, subregions, subimages):
            child_readings, child_failures = await _read_region_tree(
                client,
                page,
                page_number,
                page_count,
                f"{region}/{name}",
                subregion,
                subimage,
                max_tokens,
                depth + 1,
            )
            readings.extend(child_readings)
            failures.extend(child_failures)
        return readings, failures

    return [
        {
            "region": region,
            **reading.model_dump(mode="json"),
        }
    ], []


async def _read_page(
    client: LLMThingClient,
    document: pymupdf.Document,
    page_number: int,
    page_count: int,
    max_tokens: int,
) -> dict[str, Any]:
    page_input = read_page(
        document, page_number, image_max_side=settings.page_image_max_side
    )
    page = document.load_page(page_number - 1)
    try:
        first = await _read_image(
            client,
            page,
            page_number,
            page_count,
            page_input.text_layer,
            max_tokens,
            initial_image=page_input.image_data_url,
        )
    except LLMThingError as error:
        if error.code not in {"image_too_large", "LLMTHING_OUTPUT_TRUNCATED"}:
            raise
        issue = (
            "The full-page image exceeded the service image limit; regional reads will be attempted."
            if error.code == "image_too_large"
            else "The full-page structured response was truncated; regional reads will be attempted."
        )
        first = PageReading(
            page_number=page_number,
            state="partially_readable",
            transcription="",
            unreadable_regions=[issue],
        )
    page_record = first.model_dump(mode="json")
    if any(note.startswith("PAGE_NUMBER_MISMATCH:") for note in first.notes):
        # Keep the response as an untrusted observation. Its text must not
        # become evidence for the requested page until a correctly attributed read.
        page_record["unattributed_model_reading"] = first.model_dump(mode="json")
        page_record.update(printed_page_label=None, transcription="", tables=[],
                           forms_and_annexures=[], clauses=[])
    page_record["text_layer"] = page_input.text_layer
    page_record["text_layer_present"] = page_input.text_layer_present
    page_record["supplemental_transcription"] = ""
    tile_readings: list[dict[str, Any]] = []

    if first.state in ("partially_readable", "unreadable") or first.unreadable_regions:
        if first.state == "readable":
            page_record["state"] = "partially_readable"
        regions = split_page_region(page.rect)
        tile_images = page_image_tiles(page, max_side=settings.page_tile_max_side)
        tile_names = ("upper page band", "lower page band")
        tile_failures: list[str] = []
        for tile_name, region, tile_image in zip(tile_names, regions, tile_images):
            region_readings, region_failures = await _read_region_tree(
                client,
                page,
                page_number,
                page_count,
                tile_name,
                region,
                tile_image,
                max_tokens,
            )
            tile_readings.extend(region_readings)
            tile_failures.extend(region_failures)
        page_record["tile_readings"] = tile_readings
        page_record["tile_failures"] = tile_failures
        page_record["supplemental_transcription"] = "\n".join(
            f"[{result['region']}]\n{result.get('transcription', '')}"
            for result in tile_readings
            if result.get("transcription") and not any(
                note.startswith("PAGE_NUMBER_MISMATCH:") for note in result.get("notes", []))
        )
        if page_record["state"] == "unreadable" and any(
            result.get("state") == "readable"
            and (
                result.get("transcription")
                or result.get("tables")
                or result.get("forms_and_annexures")
                or result.get("clauses")
            )
            for result in tile_readings
        ):
            page_record["state"] = "partially_readable"
        def tile_has_content(result):
            return bool(
                str(result.get("transcription") or "").strip()
                or result.get("tables")
                or result.get("forms_and_annexures")
                or result.get("clauses")
            )

        def crop_boundary_only(result):
            regions = result.get("unreadable_regions") or []
            phrases = ("cut off", "cropped", "crop boundary", "outside the crop",
                       "outside this crop", "edge of the crop")
            return bool(regions) and all(
                any(phrase in normalize_source_text(str(region)) for phrase in phrases)
                for region in regions
            )

        resolved_tiles = set()
        if page_record.get("text_layer_present") and not tile_failures:
            readable_tiles = {
                index for index, result in enumerate(tile_readings)
                if result.get("state") == "readable"
                and not result.get("unreadable_regions")
                and not any(note.startswith("PAGE_NUMBER_MISMATCH:")
                            for note in result.get("notes", []))
                and tile_has_content(result)
            }
            for index, result in enumerate(tile_readings):
                if (
                    index not in readable_tiles
                    and crop_boundary_only(result)
                    and tile_has_content(result)
                    and not any(note.startswith("PAGE_NUMBER_MISMATCH:")
                                for note in result.get("notes", []))
                    and any(other != index for other in readable_tiles)
                ):
                    resolved_tiles.add(index)
        for index, result in enumerate(tile_readings):
            region = result["region"]
            if any(note.startswith("PAGE_NUMBER_MISMATCH:") for note in result.get("notes", [])):
                continue
            if index not in resolved_tiles:
                page_record["unreadable_regions"].extend(
                    f"{region}: {unreadable}"
                    for unreadable in result.get("unreadable_regions", [])
                )
            page_record["tables"].extend(
                {**table, "source_region": region}
                for table in result.get("tables", [])
            )
            page_record["forms_and_annexures"].extend(
                f"[{region}] {form}"
                for form in result.get("forms_and_annexures", [])
            )
            page_record["clauses"].extend(
                {**clause, "source_region": region}
                for clause in result.get("clauses", [])
            )
        def tile_complete(index, result):
            if index in resolved_tiles:
                return True
            if result.get("unreadable_regions"):
                return False
            if result.get("state") == "readable":
                return True
            return (
                result.get("state") == "unreadable"
                and bool(page_record.get("text_layer_present"))
                and tile_has_content(result)
            )

        if (
            tile_readings
            and not tile_failures
            and all(tile_complete(index, result)
                    for index, result in enumerate(tile_readings))
        ):
            page_record["state"] = "readable"
            page_record["unreadable_regions"] = []
            page_record["notes"] = list(page_record.get("notes") or []) + [
                "Overlapping visual bands resolved the full-page readability warning."
            ]
    return page_record


def _analysis_messages(
    pages: list[dict[str, Any]], chunk_number: int | str, chunk_count: int
):
    prompt = _analysis_prompt(pages, chunk_number, chunk_count)
    return _messages(ANALYSIS_SYSTEM, prompt)


def _max_output_tokens(context_length: int) -> int:
    return min(settings.analysis_max_output_tokens, max(512, context_length // 4))


def _analysis_input_budget(context_length: int) -> int:
    output_reserve = _max_output_tokens(context_length)
    safe_input_limit = max(512, context_length - output_reserve - 256)
    configured_budget = max(
        settings.analysis_min_input_tokens,
        int(context_length * settings.analysis_input_fraction),
    )
    return min(configured_budget, safe_input_limit)


def _primary_page_output_weight(page: dict[str, Any]) -> int:
    """Estimate structured findings from source density, including quoted evidence."""
    text_size = max(
        len(str(page.get(field) or ""))
        for field in ("text_layer", "transcription", "supplemental_transcription", "source_excerpt")
    )
    structured_size = len(json.dumps(
        [page.get(field) or [] for field in ("tables", "forms_and_annexures", "clauses")],
        ensure_ascii=False,
    ))
    # Structured content can contain obligations absent from the transcription.
    source_size = max(text_size, structured_size if structured_size > 12 else 0)
    return 120 + (source_size * 4 + 4) // 5


def _primary_output_chunks(
    groups: list[list[dict[str, Any]]], max_tokens: int
) -> tuple[list[list[dict[str, Any]]], list[str]]:
    # Leave space for JSON structure and variability in the model's findings.
    budget = max(1, int(max_tokens * 0.75) - 160)
    result: list[list[dict[str, Any]]] = []
    issues: list[str] = []
    for group in groups:
        start = 0
        while start < len(group):
            end = start
            weight = 0
            while end < len(group):
                next_weight = _primary_page_output_weight(group[end])
                if end > start and (
                    next_weight > max_tokens * 0.45
                    or _primary_page_output_weight(group[start]) > max_tokens * 0.45
                ):
                    break
                if end > start and weight + next_weight > budget:
                    break
                weight += next_weight
                end += 1
            result.append(group[start:end])
            if end == len(group):
                break
            overlap = min(settings.analysis_overlap_pages, end - start - 1)
            next_start = end - overlap
            # Keep forward progress and leave room for the next new page.
            while next_start < end and (
                sum(_primary_page_output_weight(p) for p in group[next_start:end + 1]) > budget
            ):
                next_start += 1
            if settings.analysis_overlap_pages and next_start == end:
                issues.append(
                    f"Page {group[end]['page_number']} could not include adjacent-page overlap "
                    "within the primary output budget."
                )
            start = next_start
    return result, issues


async def _pack_analysis_chunks(
    client: LLMThingClient,
    pages: list[dict[str, Any]],
    context_length: int,
) -> tuple[list[list[dict[str, Any]]], list[str]]:
    input_budget = _analysis_input_budget(context_length)
    groups: list[list[dict[str, Any]]] = []
    issues: list[str] = []
    current: list[dict[str, Any]] = []

    for page in pages:
        trial = current + [page]
        messages = _analysis_messages(trial, len(groups) + 1, 1)
        token_count, maximum = await client.tokenize(messages)
        if isinstance(maximum, int) and maximum >= 4096:
            input_budget = _analysis_input_budget(min(context_length, maximum))
        if token_count <= input_budget:
            current = trial
            continue
        if current:
            groups.append(current)
            overlap_count = min(settings.analysis_overlap_pages, len(current))
            overlap = current[-overlap_count:] + [page] if overlap_count else [page]
            if not overlap_count:
                issues.append(
                    "Adjacent-page overlap is disabled; clauses crossing analysis chunk boundaries may be missed."
                )
            overlap_tokens, overlap_maximum = await client.tokenize(
                _analysis_messages(overlap, len(groups) + 1, 1)
            )
            if isinstance(overlap_maximum, int) and overlap_maximum >= 4096:
                input_budget = _analysis_input_budget(
                    min(context_length, overlap_maximum)
                )
            if overlap_tokens <= input_budget:
                current = overlap
            else:
                single_tokens, single_maximum = await client.tokenize(
                    _analysis_messages([page], len(groups) + 1, 1)
                )
                if isinstance(single_maximum, int) and single_maximum >= 4096:
                    input_budget = _analysis_input_budget(
                        min(context_length, single_maximum)
                    )
                current = [page] if single_tokens <= input_budget else []
                issues.append(
                    f"Page {page['page_number']} could not include configured adjacent-page overlap within the model context budget."
                )
                if not current:
                    issues.append(
                        f"Page {page['page_number']} exceeds the analysis input budget by itself and was not sent to analysis."
                    )
            continue
        current = []
        issues.append(
            f"Page {page['page_number']} exceeds the analysis input budget by itself and was not sent to analysis."
        )

    if current:
        groups.append(current)
    return groups, issues


def _primary_source_material(page):
    fields = ("text_layer", "transcription", "supplemental_transcription",
              "tables", "forms_and_annexures", "clauses")
    parts, seen = [], set()
    for field in fields:
        value = page.get(field)
        if not value:
            continue
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        normalized = normalize_source_text(text)
        if normalized in seen:
            continue
        seen.add(normalized)
        parts.append(f"{field}:\n{text}")
    return "\n\n".join(parts)


def _primary_segments(page, limit):
    if "source_excerpt" in page:
        source = page["source_excerpt"]
        offset = page["source_start"]
        total = page["source_length"]
    else:
        source = _primary_source_material(page)
        offset, total = 0, len(source)
    if len(source) < 160 or limit >= len(source):
        return []
    overlap = min(100, limit // 8)
    spans = []
    start = 0
    while start < len(source):
        end = min(start + limit, len(source))
        if end < len(source):
            boundary = source.rfind("\n", start + limit // 2, end)
            if boundary > start:
                end = boundary
        spans.append((start, end))
        if end == len(source):
            break
        start = end - overlap
    return [
        {"page_number": page["page_number"], "state": page.get("state", "readable"),
         "segment_number": index, "segment_count": len(spans),
         "source_start": offset + start, "source_end": offset + end,
         "source_length": total, "source_excerpt": source[start:end]}
        for index, (start, end) in enumerate(spans, 1)
    ]


def _primary_analysis_messages(pages, chunk_number, chunk_count):
    system = (
        "Extract every independently assessable bidder obligation and qualification criterion "
        "from the supplied tender source, including tables, forms and continuing clauses. "
        "Exclude background, definitions without obligations and post-award duties presented as "
        "eligibility. Preserve thresholds, units, deadlines, evidence, conditions, exceptions, "
        "repeated occurrences and conflicts. Use concise fields and exact quotations with original "
        "page numbers and visible clause references. Mark obligations mandatory, conditional, "
        "optional or unclear. Leave informational_content_excluded empty unless needed to explain "
        "an ambiguity. Never invent content. "
        "For a source segment with no findings, explain what it contains in no_findings_reason "
        "and supply an exact supporting source span in no_findings_evidence."
    )
    source = [
        {key: value for key, value in page.items()
         if key not in {"state", "unreadable_regions"}}
        for page in pages
    ]
    prompt = (
        f"Analyze source chunk {chunk_number} of {chunk_count}. Return pages_covered and separate "
        "requirements and qualification_criteria. Analyze only the supplied content. "
        "Overlapping excerpts may repeat the same occurrence.\n"
        f"Source: {json.dumps(source, ensure_ascii=False)}"
    )
    return _messages(system, prompt)


async def _analyze_primary_chunk(client, pages, max_tokens, chunk_number, chunk_count,
                                 depth, on_result, on_event, retry_count=0):
    def event(kind, reason):
        ledger = active_ledger.get()
        if ledger:
            ledger.checkpoint(f"primary:{chunk_number}", kind,
                              {"reason": reason, "pages": [p["page_number"] for p in pages]})
        if on_event:
            on_event(str(chunk_number), pages, kind, reason)

    oversize = (len(pages) == 1 and "source_excerpt" not in pages[0]
                and _primary_page_output_weight(pages[0]) > max_tokens * 0.45)
    if not oversize:
        try:
            context = getattr(client, "primary_analysis_context", None)
            with context(chunk_number, pages, max_tokens, retry_count) if context else nullcontext():
                analysis = await _ledger_chat_json(client,
                    "primary_tender_chunk_analysis", PrimaryChunkAnalysis,
                    _primary_analysis_messages(pages, chunk_number, chunk_count),
                    max_tokens=max_tokens,
                    origin="primary", pages=pages, unit=f"primary:{chunk_number}",
                )
            ledger = active_ledger.get()
            if ledger:
                ledger.capture(analysis, "primary", pages, f"primary:{chunk_number}")
            decision = on_result(analysis, pages, chunk_number) if on_result else True
            if decision is False:
                return [(analysis, {page["page_number"] for page in pages})], [], {
                    page["page_number"] for page in pages
                }
            return [(analysis, {page["page_number"] for page in pages})], [], (
                decision if isinstance(decision, set) else set()
            )
        except LLMThingError as error:
            if error.code != "LLMTHING_OUTPUT_TRUNCATED":
                event("rejected", f"{error.code}: {error}")
                raise
            event("truncated", str(error))
            if depth >= 8:
                raise
    if len(pages) > 1:
        middle = len(pages) // 2
        if settings.analysis_overlap_pages and len(pages) > 2:
            overlap = min(settings.analysis_overlap_pages, middle - 1, len(pages) - middle - 1)
        else:
            overlap = 0
        children = [[*pages[:middle]], [*pages[middle - overlap:]]]
    else:
        page = pages[0]
        # Each failed excerpt is split from its original coordinates, without
        # reserializing its labels or repeating the full page.
        limit = (max(80, len(page["source_excerpt"]) // 2)
                 if "source_excerpt" in page else
                 min(1400, max(256, max_tokens // 4),
                     max(80, len(_primary_source_material(page)) // 2)))
        segments = _primary_segments(page, limit)
        if len(segments) < 2:
            raise LLMThingError("LLMTHING_OUTPUT_TRUNCATED",
                                "Source segment cannot be split further.")
        children = [[segment] for segment in segments]
    results, issues, failed = [], [], set()
    if not oversize:
        issues.append(f"Analysis chunk {chunk_number} output was truncated and was split for retry.")
    if len(pages) > 1 and settings.analysis_overlap_pages and not overlap:
        issues.append(f"Analysis chunk {chunk_number} retry could not preserve the configured page overlap.")
    for index, child in enumerate(children, 1):
        try:
            subresults, subissues, subfailed = await _analyze_primary_chunk(
                client, child, max_tokens, f"{chunk_number}.s{index}", chunk_count,
                depth + 1, on_result, on_event, retry_count + int(not oversize),
            )
        except LLMThingError as error:
            if error.fatal_for_job:
                raise
            failed.update(page["page_number"] for page in child)
            issues.append(f"Analysis segment {chunk_number}.s{index} failed ({error.code}): {error}.")
            if on_event:
                on_event(f"{chunk_number}.s{index}", child, "rejected", str(error))
            continue
        results.extend(subresults)
        issues.extend(subissues)
        failed.update(subfailed)
    return results, issues, failed


async def _analyze_chunk(
    client: LLMThingClient,
    pages: list[dict[str, Any]],
    max_tokens: int,
    chunk_number: int | str,
    chunk_count: int = 1,
    depth: int = 0,
    primary: bool = False,
    on_primary_result=None,
    on_primary_event=None,
    context_length=None,
    parent_unit=None,
) -> tuple[list[tuple[ChunkAnalysis, set[int]]], list[str], set[int]]:
    if primary:
        return await _analyze_primary_chunk(
            client, pages, max_tokens, chunk_number, chunk_count, depth,
            on_primary_result, on_primary_event,
        )
    def split_primary_page(page):
        unique = dict(page)
        seen_text = set()
        for field in ("text_layer", "transcription", "supplemental_transcription", "source_excerpt"):
            value = unique.get(field)
            if isinstance(value, str) and value.strip():
                normalized = normalize_source_text(value)
                if normalized in seen_text:
                    unique[field] = ""
                else:
                    seen_text.add(normalized)
        return _split_analysis_page(
            unique, max_chars=max(256, min(1400, max_tokens // 4)), overlap_chars=150
        )

    estimated_oversize = (
        primary and len(pages) == 1 and "segment_number" not in pages[0]
        and _primary_page_output_weight(pages[0]) > max_tokens * 0.45
    )
    estimated_segments = split_primary_page(pages[0]) if estimated_oversize else []
    estimated_oversize = estimated_oversize and len(estimated_segments) >= 2
    try:
        if estimated_oversize:
            raise LLMThingError("LLMTHING_OUTPUT_TRUNCATED", "Estimated output exceeds page budget.")
        if context_length is not None:
            analysis = await _bounded_discover(client, pages, context_length, max_tokens,
                                               chunk_number, chunk_count, parent_unit)
        else:
            analysis = await _ledger_chat_json(client,
                "tender_chunk_analysis", ChunkAnalysis,
                _analysis_messages(pages, chunk_number, chunk_count),
                max_tokens=max_tokens, origin="independent_review", pages=pages,
                unit=f"independent:{chunk_number}",
            )
        ledger = active_ledger.get()
        if ledger:
            ledger.capture(analysis, "independent_review", pages, f"independent:{chunk_number}")
        if primary and on_primary_result is not None:
            on_primary_result(analysis, pages, chunk_number)
        return [(analysis, {page["page_number"] for page in pages})], [], set()
    except LLMThingError as error:
        if error.code != "LLMTHING_OUTPUT_TRUNCATED" or depth >= 8:
            raise
        split_parent = getattr(error, "work_unit_id", parent_unit)
        if len(pages) == 1:
            page_number = pages[0]["page_number"]
            segments = (
                (estimated_segments if estimated_oversize else split_primary_page(pages[0]))
                if primary else _split_analysis_page(pages[0])
            )
            if len(segments) < 2:
                raise
            results: list[tuple[ChunkAnalysis, set[int]]] = []
            reason = "was split by the output budget" if estimated_oversize else "was truncated and split"
            issues = [f"Analysis for source page {page_number} {reason} into overlapping content segments."]
            failed_pages: set[int] = set()
            for segment_number, segment in enumerate(segments, start=1):
                try:
                    segment_results, segment_issues, segment_failures = (
                        await _analyze_chunk(
                            client,
                            [segment],
                            max_tokens,
                            f"{chunk_number}.s{segment_number}",
                            chunk_count,
                            depth + 1,
                            primary,
                            on_primary_result,
                            context_length=context_length,
                            parent_unit=split_parent,
                        )
                    )
                except LLMThingError as segment_error:
                    if segment_error.fatal_for_job:
                        raise
                    failed_pages.add(page_number)
                    issues.append(
                        f"Analysis content segment {segment_number}/{len(segments)} for page {page_number} failed ({segment_error.code}): {segment_error}."
                    )
                    continue
                results.extend(segment_results)
                issues.extend(segment_issues)
                failed_pages.update(segment_failures)
            return results, issues, failed_pages
        if len(pages) < 2:
            raise

    middle = (len(pages) + 1) // 2
    if primary:
        weights = [_primary_page_output_weight(page) for page in pages]
        total = sum(weights)
        middle = min(
            range(1, len(pages)),
            key=lambda index: abs(2 * sum(weights[:index]) - total),
        )
    overlap = min(settings.analysis_overlap_pages, middle - 1)
    left = pages[:middle]
    right = pages[middle - overlap :]
    if not right or len(right) >= len(pages):
        right = pages[middle:]
        overlap = 0

    results: list[tuple[ChunkAnalysis, set[int]]] = []
    failed_pages: set[int] = set()
    issues = [
        f"Analysis chunk {chunk_number} output was truncated and was split for retry."
    ]
    if overlap < settings.analysis_overlap_pages:
        issues.append(
            f"Analysis chunk {chunk_number} retry could not preserve the configured page overlap."
        )
    for subchunk_number, subchunk in enumerate((left, right), start=1):
        try:
            subresults, subissues, subchunk_failures = await _analyze_chunk(
                client,
                subchunk,
                max_tokens,
                f"{chunk_number}.{subchunk_number}",
                chunk_count,
                depth + 1,
                primary,
                on_primary_result,
                context_length=context_length,
                parent_unit=split_parent,
            )
        except LLMThingError as error:
            if error.fatal_for_job:
                raise
            failed_pages.update(page["page_number"] for page in subchunk)
            issues.append(
                f"Analysis subchunk {chunk_number}.{subchunk_number} failed ({error.code}): {error}."
            )
            continue
        results.extend(subresults)
        issues.extend(subissues)
        failed_pages.update(subchunk_failures)
    return results, issues, failed_pages


def _split_analysis_page(
    page: dict[str, Any],
    max_chars: int = 6000,
    overlap_chars: int = 400,
) -> list[dict[str, Any]]:
    source_fields = (
        "text_layer",
        "transcription",
        "supplemental_transcription",
        "tables",
        "forms_and_annexures",
        "clauses",
        "source_excerpt",
    )
    source_material = "\n\n".join(
        f"{field}:\n"
        + (
            value
            if isinstance(value, str)
            else json.dumps(value, ensure_ascii=False)
        )
        for field in source_fields
        if (value := page.get(field))
    )
    if len(source_material) < 400:
        return []

    max_chars = min(max_chars, max(200, len(source_material) // 2))
    overlap_chars = min(overlap_chars, max_chars // 8)
    segments: list[str] = []
    start = 0
    while start < len(source_material):
        end = min(start + max_chars, len(source_material))
        if end < len(source_material):
            boundary = source_material.rfind("\n", start + max_chars // 2, end)
            if boundary > start:
                end = boundary
        segments.append(source_material[start:end])
        if end == len(source_material):
            break
        start = max(start + 1, end - overlap_chars)

    return [
        {
            "page_number": page["page_number"],
            "state": page.get("state", "readable"),
            "segment_number": index,
            "segment_count": len(segments),
            "source_excerpt": excerpt,
        }
        for index, excerpt in enumerate(segments, start=1)
    ]


def _record_candidates(
    result: ChunkAnalysis | IndependentAudit,
    origin: str,
    start_index: int,
    page_records: dict[int, dict[str, Any]],
    status: JobStatus | None = None,
) -> tuple[list[dict[str, Any]], list[str], int]:
    requirements: list[dict[str, Any]] = []
    qualifications: list[dict[str, Any]] = []
    issues: list[str] = []
    next_index = start_index

    for kind, source_items, prefix in (
        ("requirement", result.requirements if isinstance(result, ChunkAnalysis) else result.independently_found_requirements, "R"),
        (
            "qualification",
            result.qualification_criteria if isinstance(result, ChunkAnalysis) else result.independently_found_qualification_criteria,
            "Q",
        ),
    ):
        for item in source_items:
            next_index += 1
            record = item.model_dump(mode="json")
            ledger = active_ledger.get()
            origin_marker = "A" if origin == "independent_review" else "P"
            record["id"] = (ledger.observation_id(kind, origin, record) if ledger
                            else f"{prefix}{origin_marker}{next_index:04d}")
            record["origin"] = origin
            record["validation_issues"] = validate_item(record, page_records)
            if ledger:
                saved = ledger.get(record["id"])
                if saved is None:
                    raise ValueError("Finding was not captured before validation.")
                record["validation_issues"].extend(saved.get("scope_issues", []))
                statuses = {s.get("verification_status") for s in record["source_spans"]}
                evidence_status = (
                    "rejected" if record["validation_issues"] else
                    "verified" if statuses == {"mechanically_verified"} else "unverified"
                )
                ledger.update(record["id"], "evidence_validation", {
                    "evidence_status": evidence_status,
                    "validation_issues": record["validation_issues"],
                    "normalized_fields": {k: normalize_evidence_value(str(record[k])) for k in
                        ("threshold", "threshold_unit", "deadline") if record.get(k) is not None},
                })
            if record["validation_issues"]:
                issues.extend(f"{record['id']}: {issue}" for issue in record["validation_issues"])
                if status is not None:
                    span_pages = {
                        span.get("page_number")
                        for span in record.get("source_spans", [])
                        if isinstance(span.get("page_number"), int)
                        and 1 <= span["page_number"] <= status.page_count
                    }
                    for issue in record["validation_issues"]:
                        affected_pages = {
                            page_number
                            for page_number in span_pages
                            if f"Page {page_number}:" in issue
                        } or span_pages
                        for page_number in affected_pages:
                            _page_status(
                                status,
                                page_number,
                                issues=[f"{record['id']}: {issue}"],
                            )
            record["source_verification_warnings"] = [
                f"Page {span['page_number']}: visual/source verification is required; the quotation did not match a digital PDF text layer."
                for span in record.get("source_spans", [])
                if span.get("verification_status")
                == "visual_source_verification_required"
            ]
            for warning in record["source_verification_warnings"]:
                issues.append(f"{record['id']}: {warning}")
                if status is not None:
                    for span in record.get("source_spans", []):
                        if (
                            span.get("verification_status")
                            == "visual_source_verification_required"
                            and span.get("page_number") in range(1, status.page_count + 1)
                        ):
                            _page_status(
                                status,
                                span["page_number"],
                                issues=[warning],
                            )
            (requirements if kind == "requirement" else qualifications).append(record)
    return requirements + qualifications, issues, next_index


def _candidate_signature(item: dict[str, Any]) -> tuple[Any, ...]:
    spans = tuple(
        sorted(
            (
                span.get("page_number"),
                span.get("source_kind"),
                normalize_source_text(str(span.get("clause_reference") or "")),
                normalize_source_text(str(span.get("locator") or "")),
                normalize_source_text(str(span.get("quote") or "")),
            )
            for span in item.get("source_spans", [])
        )
    )
    description = item.get("obligation") or item.get("criterion") or item.get("title") or ""
    return (
        item.get("category"),
        normalize_source_text(str(description)),
        item.get("mandatory_status"),
        normalize_source_text(str(item.get("threshold") or "")),
        normalize_source_text(str(item.get("threshold_unit") or "")),
        normalize_source_text(str(item.get("deadline") or "")),
        normalize_source_text(
            str(item.get("condition_or_exception") or item.get("conditions_or_exceptions") or "")
        ),
        tuple(
            sorted(
                normalize_source_text(str(value))
                for value in item.get("evidence_requested", [])
            )
        ),
        tuple(
            sorted(
                normalize_source_text(str(value))
                for value in item.get("ambiguity_warnings", [])
            )
        ),
        spans,
    )


def _append_unique_candidates(
    candidates: list[dict[str, Any]],
    destination: list[dict[str, Any]],
    seen: set[tuple[Any, ...]],
) -> None:
    for candidate in candidates:
        signature = _candidate_signature(candidate)
        if signature not in seen:
            seen.add(signature)
            destination.append(candidate)
        else:
            ledger = active_ledger.get()
            if ledger:
                retained = next((r for r in destination if _candidate_signature(r) == signature), None)
                if retained and retained["id"] != candidate["id"]:
                    ledger.update(candidate["id"], "duplicate", {
                        "reconciliation_status": "duplicate",
                        "related_finding_ids": [retained["id"]],
                    })
                    ledger.update(retained["id"], "duplicate_link", {},
                                  {"duplicate_id": candidate["id"]})


def _relationship_payload(
    requirements: list[dict[str, Any]], qualifications: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for kind, items in (("requirement", requirements), ("qualification", qualifications)):
        for item in items:
            records.append(
                {
                    "id": item["id"],
                    "record_type": kind,
                    "category": item.get("category"),
                    "description": item.get("obligation") or item.get("criterion") or item.get("title"),
                    "mandatory_status": item.get("mandatory_status"),
                    "threshold": item.get("threshold"),
                    "threshold_unit": item.get("threshold_unit"),
                    "conditions": item.get("condition_or_exception")
                    or item.get("conditions_or_exceptions"),
                    "source_spans": item.get("source_spans", []),
                }
            )
    return records


from .bounded_pipeline import (synthesize as _synthesize, audit_findings as _audit_page,
    prepare_reports as _prepare_model_reports, review_reports as _review_reports,
    discover as _bounded_discover)


async def _read_document_pages(
    client: LLMThingClient,
    document: pymupdf.Document,
    job_id: str,
    page_count: int,
    max_tokens: int,
    status: JobStatus,
    role: str,
    issues: list[str],
) -> dict[int, dict[str, Any]]:
    records: dict[int, dict[str, Any]] = {}
    completed_pages: set[int] = set()
    fatal_errors: list[LLMThingError] = []
    unexpected_errors: list[Exception] = []
    next_page = 1
    stop_workers = asyncio.Event()
    semaphore = asyncio.Semaphore(settings.llm_max_concurrent_requests)
    _update_model_run(status, role, state="running", stage="reading_pages")

    async def process_page(page_number: int) -> None:
        read_failed = False
        async with semaphore:
            if stop_workers.is_set():
                return
            try:
                record = await _read_page(
                    client, document, page_number, page_count, max_tokens
                )
            except (
                LLMThingError,
                PDFInputError,
                OSError,
                ValueError,
                RuntimeError,
            ) as error:
                if isinstance(error, LLMThingError) and error.fatal_for_job:
                    fatal_errors.append(error)
                    stop_workers.set()
                    return
                logger.warning(
                    "Page %s reading failed for job %s (%s).",
                    page_number,
                    job_id,
                    getattr(error, "code", "PAGE_PROCESSING_ERROR"),
                    exc_info=True,
                )
                read_failed = True
                code = getattr(error, "code", "PAGE_PROCESSING_ERROR")
                issues.append(
                    f"{role.replace('_', ' ').title()} page {page_number} reading failed ({code}): {error}."
                )
                _page_status(
                    status,
                    page_number,
                    state="unreadable",
                    issues=[
                        f"{role.replace('_', ' ').title()} reading failed ({code})."
                    ],
                    role=role,
                )
                record = {
                    "page_number": page_number,
                    "state": "unreadable",
                    "text_layer": document.load_page(page_number - 1).get_text("text", sort=True).strip(),
                    "text_layer_present": bool(document.load_page(page_number - 1).get_text("text", sort=True).strip()),
                    "transcription": "",
                    "supplemental_transcription": "",
                    "tables": [],
                    "forms_and_annexures": [],
                    "clauses": [],
                    "unreadable_regions": ["Page reading request failed."],
                }
            records[page_number] = record
            persist_record(job_id, f"pages/{role}/{page_number:04d}.json", record)
            ledger = active_ledger.get()
            if ledger:
                ledger.store_reading(role, record)
            if not read_failed:
                page_issues = list(record.get("notes") or [])
                page_issues.extend(record.get("unreadable_regions") or [])
                page_issues.extend(record.get("tile_failures") or [])
                if record["state"] != "readable":
                    page_issues.append(
                        f"{role.replace('_', ' ').title()} marked page {page_number} "
                        f"{record['state'].replace('_', ' ')}."
                    )
                _page_status(
                    status,
                    page_number,
                    state=record["state"],
                    issues=page_issues,
                    role=role,
                )
            completed_pages.add(page_number)
            _update_model_run(
                status,
                role,
                pages_completed=len(completed_pages),
                stage="reading_pages",
            )

    async def worker() -> None:
        nonlocal next_page
        while not stop_workers.is_set():
            page_number = next_page
            next_page += 1
            if page_number > page_count:
                return
            try:
                await process_page(page_number)
            except Exception as error:
                unexpected_errors.append(error)
                stop_workers.set()

    await asyncio.gather(
        *(
            asyncio.create_task(worker())
            for _ in range(min(settings.llm_max_concurrent_requests, page_count))
        )
    )
    if fatal_errors:
        raise fatal_errors[0]
    if unexpected_errors:
        raise unexpected_errors[0]
    return records


async def _analyze_document_pages(
    client: LLMThingClient,
    pages: dict[int, dict[str, Any]],
    context_length: int,
    max_output_tokens: int,
    status: JobStatus,
    role: str,
    origin: str,
    validation_pages: dict[int, dict[str, Any]],
    issues: list[str],
    start_index: int = 0,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool, int]:
    _update_model_run(status, role, state="running", stage="analyzing_chunks")
    ordered_pages = [_page_analysis_record(pages[n]) for n in sorted(pages)]
    chunks, chunking_issues = await _pack_analysis_chunks(
        client, ordered_pages, context_length
    )
    if role == "primary_reader":
        chunks, output_issues = _primary_output_chunks(chunks, max_output_tokens)
        chunking_issues.extend(output_issues)
    issues.extend(f"{role.replace('_', ' ').title()}: {issue}" for issue in chunking_issues)
    analysis_incomplete = False
    requirement_records: list[dict[str, Any]] = []
    qualification_records: list[dict[str, Any]] = []
    requirement_signatures: set[tuple[Any, ...]] = set()
    qualification_signatures: set[tuple[Any, ...]] = set()
    analyzed_pages: set[int] = set()
    next_index = start_index
    completed_primary_chunks: set[str] = set()
    primary_ranges = {}
    blocked_primary_pages = set()
    progress = PrimaryAnalysisProgress()
    if role == "primary_reader" and status is not None:
        status.primary_analysis_chunks_completed = 0
        status.primary_analysis_progress = progress
        save_status(status)

    def primary_event(chunk_id, source_pages, kind, reason):
        progress.segments.append({
            "segment_id": str(chunk_id),
            "pages": sorted({p["page_number"] for p in source_pages}),
            "state": kind, "reason": reason,
        })
        if kind == "truncated":
            progress.truncated_segments += 1
        elif kind == "rejected":
            progress.rejected_segments += 1
        if status is not None:
            save_status(status)

    def primary_result_completed(analysis, source_pages, chunk_id):
        expected = {page["page_number"] for page in source_pages}
        covered = set(analysis.pages_covered)
        if covered != expected and covered and covered < expected:
            # Retain only independently validated coverage for the returned pages.
            def covered_item(item):
                return all(span.page_number in covered for span in item.source_spans)
            partial = analysis.model_copy(update={
                "requirements": [item for item in analysis.requirements if covered_item(item)],
                "qualification_criteria": [item for item in analysis.qualification_criteria if covered_item(item)],
            })
            accepted = primary_result_completed(
                partial, [page for page in source_pages if page["page_number"] in covered],
                f"{chunk_id}.coverage",
            )
            missing = expected - covered
            primary_event(chunk_id, [p for p in source_pages if p["page_number"] in missing],
                          "rejected", "Returned page coverage does not match the source.")
            return missing if accepted is True else expected
        reason = None
        if set(analysis.pages_covered) != expected:
            reason = "Returned page coverage does not match the source."
        source_by_page = {
            page["page_number"]: normalize_source_text(
                page.get("source_excerpt") if "source_excerpt" in page
                else _primary_source_material(page)
            ) for page in source_pages
        }
        # Finding evidence is validated individually after capture. Segment
        # coverage is independent of any one finding's evidence verdict.
        has_findings = bool(analysis.requirements or analysis.qualification_criteria)
        if not has_findings:
            evidence = getattr(analysis, "no_findings_evidence", None)
            explanation = getattr(analysis, "no_findings_reason", None)
            if not evidence or not explanation or not explanation.strip():
                reason = "Empty response lacks an explanation and source evidence."
            elif (evidence.page_number not in expected or
                  normalize_source_text(evidence.quote) not in source_by_page[evidence.page_number] or
                  validate_item({"source_spans": [evidence.model_dump(mode="json")]}, validation_pages)):
                reason = "Empty-response evidence does not match the supplied segment."
        if analysis.unresolved_questions:
            reason = "Segment contains unresolved analysis questions."
        if reason:
            primary_event(chunk_id, source_pages, "rejected", reason)
            return False
        if str(chunk_id) in completed_primary_chunks:
            return True
        completed_primary_chunks.add(str(chunk_id))
        progress.processed_segments += 1
        if has_findings:
            progress.segments_with_findings += 1
        else:
            progress.confirmed_empty_segments += 1
        progress.segments.append({
            "segment_id": str(chunk_id), "pages": sorted(expected),
            "state": "findings" if has_findings else "confirmed_empty",
            "finding_count": len(analysis.requirements) + len(analysis.qualification_criteria),
            "empty_reason": None if has_findings else analysis.no_findings_reason,
        })
        for page in source_pages:
            number = page["page_number"]
            length = page.get("source_length", len(_primary_source_material(page)))
            start, end = page.get("source_start", 0), page.get("source_end", length)
            ranges = primary_ranges.setdefault(number, [])
            ranges.append((start, end))
            covered = 0
            for left, right in sorted(ranges):
                if left > covered:
                    break
                covered = max(covered, right)
            if covered >= length and number not in blocked_primary_pages:
                analyzed_pages.add(number)
                if status is not None:
                    _page_status(status, number, analyzed=True, role="primary_reader")
        progress.fully_analyzed_pages = len(analyzed_pages)
        if status is not None:
            status.primary_analysis_chunks_completed = len(completed_primary_chunks)
            _update_model_run(status, "primary_reader", pages_completed=len(analyzed_pages))
        return True

    for chunk_number, chunk in enumerate(chunks, start=1):
        expected_pages = {page["page_number"] for page in chunk}
        try:
            analyses, split_issues, failed_pages = await _analyze_chunk(
                client,
                chunk,
                max_output_tokens,
                chunk_number,
                len(chunks),
                primary=role == "primary_reader",
                on_primary_result=primary_result_completed if role == "primary_reader" else None,
                on_primary_event=primary_event if role == "primary_reader" else None,
                context_length=context_length,
            )
        except LLMThingError as error:
            if error.fatal_for_job:
                raise
            analysis_incomplete = True
            if role == "primary_reader":
                blocked_primary_pages.update(expected_pages)
                analyzed_pages.difference_update(expected_pages)
                progress.fully_analyzed_pages = len(analyzed_pages)
            issues.append(
                f"{role.replace('_', ' ').title()} chunk {chunk_number} failed ({error.code}): {error}."
            )
            for page_number in expected_pages:
                _page_status(
                    status,
                    page_number,
                    issues=[f"{role.replace('_', ' ').title()} chunk {chunk_number} failed ({error.code})."],
                )
            continue
        issues.extend(
            f"{role.replace('_', ' ').title()}: {issue}" for issue in split_issues
        )
        if failed_pages:
            analysis_incomplete = True
            for page_number in failed_pages:
                if role == "primary_reader":
                    blocked_primary_pages.add(page_number)
                    analyzed_pages.discard(page_number)
                    progress.fully_analyzed_pages = len(analyzed_pages)
                _page_status(
                    status,
                    page_number,
                    analyzed=False,
                    issues=["Analysis segment failed or was rejected." if role == "primary_reader"
                            else "Analysis subchunk failed after truncation recovery."],
                    role=role,
                )
        for analysis, analysis_pages in analyses:
            covered = set(analysis.pages_covered)
            if covered != analysis_pages:
                analysis_incomplete = True
                issues.append(
                    f"{role.replace('_', ' ').title()} chunk {chunk_number} page coverage mismatch: "
                    f"expected {sorted(analysis_pages)}, returned {sorted(covered)}."
                )
            confirmed_pages = covered & analysis_pages
            if role == "primary_reader":
                # Segment coverage is established by the validated range tracker.
                confirmed_pages &= analyzed_pages - failed_pages
            for page_number in confirmed_pages:
                if role != "primary_reader":
                    _page_status(status, page_number, analyzed=True, role=role)
                    analyzed_pages.add(page_number)
            for page_number in analysis_pages - covered:
                _page_status(
                    status,
                    page_number,
                    analyzed=False,
                    issues=[f"{role.replace('_', ' ').title()} did not confirm analysis coverage."],
                    role=role,
                )
            for page_number in covered - analysis_pages:
                issues.append(
                    f"{role.replace('_', ' ').title()} returned unexpected source page {page_number}."
                )

            if role == "primary_reader":
                def within_chunk(item):
                    return all(span.page_number in covered & analysis_pages for span in item.source_spans)

                requirements = [item for item in analysis.requirements if within_chunk(item)]
                qualifications = [item for item in analysis.qualification_criteria if within_chunk(item)]
                if (len(requirements) != len(analysis.requirements)
                    or len(qualifications) != len(analysis.qualification_criteria)):
                    analysis_incomplete = True
                    issues.append(
                        f"Primary analysis chunk {chunk_number} returned findings citing pages "
                        "outside its confirmed source coverage; those findings were rejected."
                    )
                    analysis = analysis.model_copy(update={
                        "requirements": requirements, "qualification_criteria": qualifications,
                    })
            records, validation_issues, next_index = _record_candidates(
                analysis, origin, next_index, validation_pages, status
            )
            issues.extend(validation_issues)
            _append_unique_candidates(
                [record for record in records if record["id"].startswith("R")],
                requirement_records,
                requirement_signatures,
            )
            _append_unique_candidates(
                [record for record in records if record["id"].startswith("Q")],
                qualification_records,
                qualification_signatures,
            )
            for question in analysis.unresolved_questions:
                analysis_incomplete = True
                issue = f"{role.replace('_', ' ').title()} chunk {chunk_number}: {question}"
                issues.append(issue)
                for page_number in analysis_pages:
                    _page_status(status, page_number, issues=[issue])

    if analyzed_pages != set(range(1, len(pages) + 1)):
        analysis_incomplete = True
    _update_model_run(
        status,
        role,
        pages_completed=len(analyzed_pages),
        stage="analyzing_chunks",
    )
    return (
        requirement_records,
        qualification_records,
        analysis_incomplete,
        next_index,
    )


def _merge_page_sources(
    primary_pages: dict[int, dict[str, Any]],
    reviewer_pages: dict[int, dict[str, Any]],
) -> dict[int, dict[str, Any]]:
    merged: dict[int, dict[str, Any]] = {}
    state_rank = {"readable": 0, "partially_readable": 1, "unreadable": 2, "pending": 3}
    for page_number in sorted(set(primary_pages) | set(reviewer_pages)):
        primary = primary_pages.get(page_number, {})
        reviewer = reviewer_pages.get(page_number, {})
        record = dict(primary)
        for field in ("transcription", "supplemental_transcription"):
            values = list(
                dict.fromkeys(
                    value
                    for value in (primary.get(field, ""), reviewer.get(field, ""))
                    if value
                )
            )
            record[field] = "\n".join(values)
        for field in ("tables", "forms_and_annexures", "clauses"):
            record[field] = list(primary.get(field) or []) + list(reviewer.get(field) or [])
        record["unreadable_regions"] = list(
            dict.fromkeys(
                list(primary.get("unreadable_regions") or [])
                + list(reviewer.get("unreadable_regions") or [])
            )
        )
        record["state"] = max(
            (primary.get("state", "pending"), reviewer.get("state", "pending")),
            key=lambda value: state_rank[value],
        )
        merged[page_number] = record
    return merged


def _records_for_page(
    records: list[dict[str, Any]], page_number: int
) -> list[dict[str, Any]]:
    return [
        record
        for record in records
        if any(
            span.get("page_number") == page_number
            for span in record.get("source_spans", [])
        )
    ]


def _unique_issues(issues: list[str]) -> list[str]:
    return list(dict.fromkeys(issue for issue in issues if issue))


def _apply_record_corrections(
    requirements: list[dict[str, Any]],
    qualifications: list[dict[str, Any]],
    requirement_corrections: list[Any],
    qualification_corrections: list[Any],
    page_records: dict[int, dict[str, Any]],
    status: JobStatus,
    issues: list[str],
) -> set[str]:
    records_by_id = {
        record["id"]: record for record in requirements + qualifications
    }
    proposals: dict[str, list[tuple[dict[str, Any], str]]] = {}
    for report_type, corrections in (
        ("requirements", requirement_corrections),
        ("qualification", qualification_corrections),
    ):
        for correction in corrections:
            corrected = correction.corrected_record.model_dump(mode="json")
            corrected["local_id"] = records_by_id.get(
                correction.record_id, {}
            ).get("local_id", corrected["local_id"])
            validation_issues = validate_item(corrected, page_records)
            expected_kind = (
                correction.record_id.startswith("R")
                if report_type == "requirements"
                else correction.record_id.startswith("Q")
            )
            target = records_by_id.get(correction.record_id)
            if target is None or not expected_kind:
                validation_issues.append(
                    f"Correction references an unknown or mismatched {report_type} record."
                )
            if validation_issues:
                issue = (
                    f"Reviewer correction for {correction.record_id} could not be applied: "
                    + "; ".join(validation_issues)
                )
                issues.append(issue)
                for span in corrected.get("source_spans", []):
                    page_number = span.get("page_number")
                    if isinstance(page_number, int) and page_number in range(1, status.page_count + 1):
                        _page_status(status, page_number, issues=[issue])
                continue
            corrected["validation_issues"] = []
            corrected["reviewer_correction_rationale"] = correction.rationale
            serialized = json.dumps(corrected, ensure_ascii=False, sort_keys=True)
            proposals.setdefault(correction.record_id, []).append(
                (corrected, serialized)
            )

    applied_ids: set[str] = set()
    for record_id, versions in proposals.items():
        distinct = {serialized for _, serialized in versions}
        target = records_by_id[record_id]
        if len(distinct) != 1:
            issue = (
                f"Conflicting reviewer corrections for {record_id} remain unresolved."
            )
            issues.append(issue)
            target["reconciliation_status"] = "unresolved_correction_conflict"
            for span in target.get("source_spans", []):
                page_number = span.get("page_number")
                if isinstance(page_number, int) and page_number in range(1, status.page_count + 1):
                    _page_status(status, page_number, issues=[issue])
            continue
        corrected = versions[0][0]
        previous = dict(target)
        corrected.update(
            {
                "id": record_id,
                "origin": target.get("origin", "primary"),
                "primary_version": previous,
                "reconciliation_status": "corrected_by_reviewer",
            }
        )
        corrected["source_verification_warnings"] = [
            f"Page {span['page_number']}: visual/source verification is required; the quotation did not match a digital PDF text layer."
            for span in corrected.get("source_spans", [])
            if span.get("verification_status")
            == "visual_source_verification_required"
        ]
        target.clear()
        target.update(corrected)
        applied_ids.add(record_id)
    return applied_ids


def _apply_report_content_reviews(
    prepared_reports: dict[str, list[dict[str, Any]]],
    reviews: list[Any],
    page_records: dict[int, dict[str, Any]],
    status: JobStatus,
    issues: list[str],
) -> set[tuple[str, str]]:
    chunks = {
        (report_type, chunk["chunk_id"]): chunk
        for report_type, report_chunks in prepared_reports.items()
        for chunk in report_chunks
    }
    section_proposals: dict[
        tuple[str, str, str], list[tuple[dict[str, Any], str]]
    ] = {}
    summary_proposals: dict[tuple[str, str], list[tuple[str, str]]] = {}
    unresolved: set[tuple[str, str]] = set()

    for review in reviews:
        key = (review.report_type, review.chunk_id)
        chunk = chunks.get(key)
        review_issues: list[str] = []
        if chunk is None:
            review_issues.append("Reviewer referenced a report chunk that does not exist.")
        if review.verdict in {"unsupported", "ambiguous"}:
            review_issues.append(
                f"Reviewer marked {review.report_type} report content {review.verdict}."
            )
        if review.verdict == "corrected":
            source_issues = validate_item(
                {"source_spans": [span.model_dump(mode="json") for span in review.source_spans]},
                page_records,
            )
            if source_issues:
                review_issues.extend(source_issues)
            if not review.corrected_executive_summary and not review.corrected_sections:
                review_issues.append(
                    "Reviewer marked report content corrected without supplying corrected text."
                )
            if chunk is not None:
                existing_sections = {
                    section["section_id"]: section
                    for section in chunk.get("sections", [])
                }
                for section in review.corrected_sections:
                    original = existing_sections.get(section.section_id)
                    if original is None:
                        review_issues.append(
                            f"Corrected report section {section.section_id} does not exist."
                        )
                        continue
                    if set(section.finding_ids) != set(original["finding_ids"]):
                        review_issues.append(
                            f"Corrected report section {section.section_id} changed its finding references."
                        )
                        continue
                    if set(section.pages_covered) != set(original["pages_covered"]):
                        review_issues.append(
                            f"Corrected report section {section.section_id} changed its source-page coverage."
                        )
                        continue
                    serialized = section.model_dump_json()
                    if not source_issues:
                        section_proposals.setdefault(
                            (review.report_type, review.chunk_id, section.section_id), []
                        ).append((section.model_dump(mode="json"), serialized))
                if review.corrected_executive_summary and not source_issues:
                    summary_proposals.setdefault(key, []).append(
                        (
                            review.corrected_executive_summary,
                            review.corrected_executive_summary,
                        )
                    )

        if review_issues:
            unresolved.add(key)
            message = (
                f"Report review {review.report_type}/{review.chunk_id} on page "
                f"{review.page_number}: " + "; ".join(review_issues)
            )
            issues.append(message)
            if review.page_number in range(1, status.page_count + 1):
                _page_status(status, review.page_number, issues=[message])

    for (report_type, chunk_id, section_id), versions in section_proposals.items():
        chunk = chunks[(report_type, chunk_id)]
        if len({serialized for _, serialized in versions}) != 1:
            issue = f"Conflicting corrections to report section {section_id} remain unresolved."
            issues.append(issue)
            unresolved.add((report_type, chunk_id))
            continue
        replacement = versions[0][0]
        for index, section in enumerate(chunk["sections"]):
            if section["section_id"] == section_id:
                chunk["sections"][index] = replacement
                break

    for key, versions in summary_proposals.items():
        if len({serialized for _, serialized in versions}) != 1:
            issue = f"Conflicting executive-summary corrections for {key[0]}/{key[1]} remain unresolved."
            issues.append(issue)
            unresolved.add(key)
            continue
        chunks[key]["executive_summary"] = versions[0][0]

    return unresolved


def _supported_record_ids(records, reviews, corrected=()):
    confirmed = set(corrected)
    supported = {
        (r["primary_record_id"], r["page_number"]) for r in reviews
        if r["verdict"] == "supported" and not r.get("validation_issues")
    }
    disputed = {
        (r["primary_record_id"], r["page_number"]) for r in reviews
        if r["verdict"] != "supported" or r.get("validation_issues")
    }
    for record in records:
        pages = {s["page_number"] for s in record.get("source_spans", [])}
        if pages and all((record["id"], n) in supported - disputed for n in pages):
            confirmed.add(record["id"])
    return confirmed


def _publish_partial_reports(
    directory,
    status: JobStatus,
    prepared: dict[str, list[dict[str, Any]]],
    requirements: list[dict[str, Any]],
    qualifications: list[dict[str, Any]],
    issues: list[str],
    reviews=(),
    record_reviews=(),
    unresolved=(),
    metadata=None,
    relationships=None,
) -> None:
    """Publish validated model-prepared chunks without claiming full coverage."""
    reviewed_pages = {
        (r.report_type, r.chunk_id, r.page_number)
        for r in reviews if r.verdict in {"supported", "corrected"}
    }
    confirmed_ids = _supported_record_ids(requirements + qualifications, record_reviews)
    blocked = set(unresolved)
    all_pages = set(range(1, status.page_count + 1))
    for kind, records in (("requirements", requirements), ("qualification", qualifications)):
        by_id = {r["id"]: r for r in records}
        chunks = []
        selected = {}
        covered = set()
        unreviewed = set()
        for chunk in prepared.get(kind, []):
            pages = set(chunk["pages_covered"])
            ids = chunk["record_ids_accounted_for"]
            if (
                not pages.issubset(all_pages)
                or any(not status.pages[n - 1].primary_analyzed
                       or status.pages[n - 1].primary_read_state in {"pending", "unreadable"}
                       for n in pages)
                or any(i not in by_id or by_id[i].get("validation_issues")
                       or not by_id[i].get("source_spans") for i in ids)
            ):
                continue
            reviewed = (
                (kind, chunk["chunk_id"]) not in blocked
                and all((kind, chunk["chunk_id"], n) in reviewed_pages for n in pages)
            )
            chunks.append({
                **chunk,
                "report_review_label": (
                    "Independent report review completed" if reviewed
                    else "Independent report review pending or unresolved"
                ),
            })
            covered.update(pages)
            if not reviewed:
                unreviewed.update(pages)
            for i in ids:
                record = by_id[i]
                confirmed = i in confirmed_ids or record.get("independent_review_status") == "corrected_by_reviewer"
                selected[i] = {
                    **record,
                    "report_review_label": (
                        "Independently supported" if confirmed
                        else "Primary analysis — independent review pending or unresolved"
                    ),
                }
        if not chunks:
            continue
        invalid_pages = {
            span["page_number"]
            for record in records if record.get("validation_issues")
            for span in record.get("source_spans", [])
            if span.get("page_number") in all_pages
        }
        snapshot = status.model_dump(mode="json")
        omitted = [record for record in records if record["id"] not in selected]
        snapshot.update(
            status="incomplete",
            missing_report_pages=sorted(
                (all_pages - covered) | invalid_pages | {
                    span["page_number"] for record in omitted
                    for span in record.get("source_spans", [])
                    if span.get("page_number") in all_pages
                }
            ),
            omitted_finding_ids=[record["id"] for record in omitted],
            unreviewed_report_pages=sorted(unreviewed | (all_pages - covered)),
        )
        folder = directory / "partial"
        folder.mkdir(exist_ok=True)
        target = folder / f"{kind}-report.pdf"
        temporary = folder / f"{kind}.tmp.pdf"
        try:
            write_report(temporary, kind, metadata or {}, snapshot, list(selected.values()),
                         relationships or [], issues, chunks)
            temporary.replace(target)
        except (ValueError, OSError) as error:
            logger.warning("Could not publish partial %s report: %s", kind, error)
            continue
        if kind not in status.partial_reports:
            status.partial_reports.append(kind)
    status.reports_available = bool(status.partial_reports)
    save_status(status)


async def process_job(job_id: str) -> None:
    # Context propagates to the page and audit tasks without sharing jobs.
    token = active_ledger.set(None)
    try:
        await _process_job(job_id)
    finally:
        active_ledger.reset(token)


async def _process_job(job_id: str) -> None:
    status = load_status(job_id)
    directory = job_directory(job_id)
    primary_client: LLMThingClient | None = None
    reviewer_client: LLMThingClient | None = None
    document: pymupdf.Document | None = None
    primary_page_records: dict[int, dict[str, Any]] = {}
    reviewer_page_records: dict[int, dict[str, Any]] = {}
    page_records: dict[int, dict[str, Any]] = {}
    primary_requirements: list[dict[str, Any]] = []
    primary_qualifications: list[dict[str, Any]] = []
    reviewer_requirements: list[dict[str, Any]] = []
    reviewer_qualifications: list[dict[str, Any]] = []
    review_results: list[dict[str, Any]] = []
    report_content_reviews: list[Any] = []
    requirement_corrections: list[Any] = []
    qualification_corrections: list[Any] = []
    unresolved_audit_findings: list[str] = []
    prepared_reports: dict[str, list[dict[str, Any]]] = {
        "requirements": [],
        "qualification": [],
    }
    issues = list(status.issues)
    metrics_path = directory / "processing-metrics.json"
    metrics_data: dict[str, Any] = {"version": 1, "attempts": []}
    metrics_attempt: dict[str, Any] | None = None
    stage_timings: list[dict[str, Any]] = []
    active_stage = status.stage
    active_stage_started = time.perf_counter()
    active_stage_started_at = utc_now()
    request_metric_offsets: dict[str, int] = {}

    def persist_processing_metrics() -> None:
        if metrics_attempt is None:
            return
        timing_snapshot = list(stage_timings)
        if active_stage:
            timing_snapshot.append(
                {
                    "stage": active_stage,
                    "started_at": active_stage_started_at,
                    "elapsed_seconds": round(
                        time.perf_counter() - active_stage_started, 3
                    ),
                    "complete": False,
                }
            )
        metrics_attempt["stage_timings"] = timing_snapshot
        metrics_attempt["status"] = status.status
        metrics_attempt["error_code"] = status.error_code
        metrics_attempt["elapsed_seconds"] = round(
            time.perf_counter() - attempt_started, 3
        )
        model_requests: dict[str, dict[str, Any]] = {}
        for role, client in (
            ("primary_reader", primary_client),
            ("independent_reviewer", reviewer_client),
        ):
            if client is None:
                continue
            entries = client.request_metrics[request_metric_offsets.get(role, 0) :]
            attempts_by_request: dict[str, int] = {}
            cache_hits = 0
            failures = 0
            request_seconds = 0.0
            usage = {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
            }
            for entry in entries:
                if entry.get("cache_hit"):
                    cache_hits += 1
                    continue
                request_id = str(entry.get("request_id", ""))
                attempt_number = entry.get("attempt", 1)
                if isinstance(attempt_number, int):
                    attempts_by_request[request_id] = max(
                        attempts_by_request.get(request_id, 0), attempt_number
                    )
                if entry.get("error_code"):
                    failures += 1
                duration = entry.get("duration_seconds")
                if isinstance(duration, (int, float)):
                    request_seconds += duration
                reported_usage = entry.get("usage")
                if isinstance(reported_usage, dict):
                    for token_name in usage:
                        token_count = reported_usage.get(token_name)
                        if isinstance(token_count, int):
                            usage[token_name] += token_count
            model_requests[role] = {
                "model": client.model,
                "metrics_file": f"metrics/{role}.json",
                "request_count": len(attempts_by_request) + cache_hits,
                "http_attempts": sum(attempts_by_request.values()),
                "retries": sum(
                    max(0, attempt_count - 1)
                    for attempt_count in attempts_by_request.values()
                ),
                "cache_hits": cache_hits,
                "failed_attempts": failures,
                "total_http_seconds": round(request_seconds, 3),
                "token_usage": usage,
            }
        metrics_attempt["model_requests"] = model_requests
        persist_record(job_id, "processing-metrics.json", metrics_data)

    def transition_stage(stage: str) -> None:
        nonlocal active_stage, active_stage_started, active_stage_started_at
        if active_stage:
            stage_timings.append(
                {
                    "stage": active_stage,
                    "started_at": active_stage_started_at,
                    "finished_at": utc_now(),
                    "duration_seconds": round(
                        time.perf_counter() - active_stage_started, 3
                    ),
                    "complete": True,
                }
            )
        active_stage = stage
        active_stage_started = time.perf_counter()
        active_stage_started_at = utc_now()
        status.stage = stage
        for client in (primary_client, reviewer_client):
            if client is not None:
                client.set_stage(stage)
        save_status(status)
        persist_processing_metrics()

    attempt_started = time.perf_counter()

    status.status = "processing"
    status.stage = "checking_llmthing_configuration"
    status.reports_available = False
    status.partial_reports = []
    status.error_code = None
    for field in ("analysis_completed", "independent_review_completed", "relationship_analysis_completed",
                  "reconciliation_completed", "report_preparation_completed", "pdf_rendering_completed",
                  "publication_completed", "requirements_report_prepared", "qualification_report_prepared",
                  "requirements_report_reviewed", "qualification_report_reviewed"):
        setattr(status, field, False)
    for page in status.pages:
        page.analyzed = page.primary_analyzed = page.reviewer_analyzed = False
        page.independently_reviewed = page.reviewer_reviewed = False
        page.issue_messages = []
        page.issue_count = 0
    status.issues = []
    save_status(status)
    try:
        if metrics_path.is_file():
            saved_metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
            if (
                not isinstance(saved_metrics, dict)
                or saved_metrics.get("version") != 1
                or not isinstance(saved_metrics.get("attempts"), list)
            ):
                raise ValueError("Saved processing metrics have an invalid format.")
            metrics_data = saved_metrics
        metrics_attempt = {
            "attempt": len(metrics_data["attempts"]) + 1,
            "started_at": utc_now(),
        }
        metrics_data["attempts"].append(metrics_attempt)
        persist_processing_metrics()
        model_runs = {run.role: run for run in status.model_runs}
        if (
            set(model_runs) != {"primary_reader", "independent_reviewer"}
            or not model_runs["primary_reader"].model_id
            or not model_runs["independent_reviewer"].model_id
        ):
            raise LLMThingError(
                "LLMTHING_MODEL_NOT_CONFIGURED",
                "Select two configured LLMThing models before processing.",
            )
        primary_model_name = model_runs["primary_reader"].model_id
        reviewer_model_name = model_runs["independent_reviewer"].model_id
        if (
            primary_model_name != settings.llm_model
            or reviewer_model_name != settings.llm_reviewer_model
        ):
            raise LLMThingError(
                "LLMTHING_MODEL_PAIR_MISMATCH",
                "This workflow is fixed to Gemma as primary and LightOnOCR as reviewer.",
            )
        if primary_model_name.casefold() == reviewer_model_name.casefold():
            raise LLMThingError(
                "LLMTHING_MODELS_MUST_DIFFER",
                "The primary reader and independent reviewer must use different models.",
            )

        primary_client = LLMThingClient(
            model_name=primary_model_name,
            cache_directory=directory / "llm-cache" / "primary_reader",
            metrics_path=directory / "metrics" / "primary_reader.json",
        )
        reviewer_client = LLMThingClient(
            model_name=reviewer_model_name,
            cache_directory=directory / "llm-cache" / "independent_reviewer",
            metrics_path=directory / "metrics" / "independent_reviewer.json",
        )
        request_metric_offsets["primary_reader"] = len(
            primary_client.request_metrics
        )
        request_metric_offsets["independent_reviewer"] = len(
            reviewer_client.request_metrics
        )
        primary_client.set_stage(status.stage)
        reviewer_client.set_stage(status.stage)
        _update_model_run(
            status, "primary_reader", state="running", stage="checking_capabilities"
        )
        _update_model_run(
            status,
            "independent_reviewer",
            state="running",
            stage="checking_capabilities",
        )
        primary_model = await primary_client.verify_model()
        reviewer_model = await reviewer_client.verify_model()
        if (
            primary_model["id"] != settings.llm_model
            or reviewer_model["id"] != settings.llm_reviewer_model
        ):
            raise LLMThingError(
                "LLMTHING_MODEL_PAIR_MISMATCH",
                "LLMThing resolved a model name outside the fixed primary/reviewer pair.",
            )
        if primary_model["id"] == reviewer_model["id"]:
            raise LLMThingError(
                "LLMTHING_MODELS_MUST_DIFFER",
                "The selected model names resolve to the same underlying model.",
            )
        model_runs["primary_reader"].model_id = primary_model["id"]
        model_runs["independent_reviewer"].model_id = reviewer_model["id"]
        save_status(status)
        primary_context = primary_model.get("context_length")
        reviewer_context = reviewer_model.get("context_length")
        for role, context_length in (
            ("primary reader", primary_context),
            ("independent reviewer", reviewer_context),
        ):
            if (
                not isinstance(context_length, int)
                or isinstance(context_length, bool)
                or context_length < 4096
            ):
                raise LLMThingError(
                    "MODEL_CONTEXT_UNAVAILABLE",
                    f"The {role} model did not report a usable context length.",
                )
        primary_output_tokens = _max_output_tokens(primary_context)
        reviewer_output_tokens = _max_output_tokens(reviewer_context)

        source = directory / "source.pdf"
        data = source.read_bytes()
        document, page_count = inspect_pdf(data, settings.max_pages)
        if page_count != status.page_count:
            raise PDFInputError(
                "PAGE_COUNT_CHANGED",
                "The saved PDF page count differs from the upload inventory.",
            )
        inventory = create_source_inventory(document, data, directory)
        active_ledger.set(FindingLedger(directory, inventory))

        transition_stage("primary_reader_reading_pages")
        primary_page_records = await _read_document_pages(
            primary_client,
            document,
            job_id,
            page_count,
            primary_output_tokens,
            status,
            "primary_reader",
            issues,
        )

        transition_stage("primary_reader_analyzing")
        transition_stage("independent_reviewer_reading_pages")
        reviewer_page_records = await _read_document_pages(
            reviewer_client,
            document,
            job_id,
            page_count,
            reviewer_output_tokens,
            status,
            "independent_reviewer",
            issues,
        )
        page_records = _merge_page_sources(primary_page_records, reviewer_page_records)
        persist_record(job_id, "pages/merged-source.json", page_records)

        transition_stage("primary_reader_analyzing")
        (
            primary_requirements,
            primary_qualifications,
            primary_analysis_incomplete,
            _,
        ) = await _analyze_document_pages(
            primary_client,
            primary_page_records,
            primary_context,
            primary_output_tokens,
            status,
            "primary_reader",
            "primary",
            page_records,
            issues,
        )
        _update_model_run(
            status,
            "primary_reader",
            state="incomplete" if primary_analysis_incomplete else "running",
            stage="complete",
        )

        # Reports are prepared after reconciliation so corrections cannot leave
        # previously generated narrative attached to an obsolete finding.
        _update_model_run(
            status,
            "primary_reader",
            state=(
                "complete"
                if not primary_analysis_incomplete
                else "incomplete"
            ),
            stage="analysis_completed",
        )

        transition_stage("independent_reviewer_analyzing")
        (
            reviewer_requirements,
            reviewer_qualifications,
            reviewer_analysis_incomplete,
            reviewer_index,
        ) = await _analyze_document_pages(
            reviewer_client,
            reviewer_page_records,
            reviewer_context,
            reviewer_output_tokens,
            status,
            "independent_reviewer",
            "independent_review",
            page_records,
            issues,
        )

        transition_stage("independent_reviewer_reviewing_primary_findings")
        analysis_incomplete = (
            primary_analysis_incomplete or reviewer_analysis_incomplete
        )
        audit_index = reviewer_index
        audited_pages: set[int] = set()
        primary_records = primary_requirements + primary_qualifications
        reviewer_requirement_signatures = {
            _candidate_signature(record) for record in reviewer_requirements
        }
        reviewer_qualification_signatures = {
            _candidate_signature(record) for record in reviewer_qualifications
        }

        audit_semaphore = asyncio.Semaphore(settings.llm_max_concurrent_requests)
        stop_audits = asyncio.Event()
        report_chunks = []

        async def review_page(
            page_number: int,
        ) -> tuple[int, IndependentAudit | None, LLMThingError | None]:
            page_record = reviewer_page_records[page_number]
            page_primary_records = _records_for_page(primary_records, page_number)
            async with audit_semaphore:
                if stop_audits.is_set():
                    return page_number, None, None
                try:
                    audit = await _audit_page(
                        reviewer_client,
                        document,
                        page_record,
                        page_count,
                        reviewer_output_tokens,
                        reviewer_context,
                        page_primary_records,
                        report_chunks,
                    )
                    return page_number, audit, None
                except LLMThingError as error:
                    if error.fatal_for_job:
                        stop_audits.set()
                    ledger = active_ledger.get()
                    if ledger:
                        ledger.checkpoint(f"audit:{page_number}", "failed",
                                          {"code": error.code, "reason": str(error)})
                    return page_number, None, error

        audit_outcomes = await asyncio.gather(
            *(review_page(number) for number in range(1, page_count + 1)),
            return_exceptions=True,
        )
        unexpected_audit_errors = [
            outcome for outcome in audit_outcomes if isinstance(outcome, BaseException)
        ]
        if unexpected_audit_errors:
            raise unexpected_audit_errors[0]
        fatal_audit_errors = [
            outcome[2]
            for outcome in audit_outcomes
            if isinstance(outcome, tuple)
            and outcome[2] is not None
            and outcome[2].fatal_for_job
        ]
        if fatal_audit_errors:
            raise fatal_audit_errors[0]

        for page_number, audit, error in sorted(
            (
                outcome
                for outcome in audit_outcomes
                if isinstance(outcome, tuple)
            ),
            key=lambda outcome: outcome[0],
        ):
            page_record = reviewer_page_records[page_number]
            page_primary_records = _records_for_page(primary_records, page_number)
            try:
                if error is not None:
                    raise error
                if audit is None:
                    continue
                if not audit.incomplete_units and status.pages[page_number-1].reviewer_analyzed:
                    audited_pages.add(page_number)
                elif audit.incomplete_units:
                    issues.append(f"Independent finding review on page {page_number} has unresolved units: {audit.incomplete_units}")
                _page_status(
                    status,
                    page_number,
                    independently_reviewed=page_number in audited_pages,
                    role="independent_reviewer",
                )
                records, validation_issues, audit_index = _record_candidates(
                    audit, "independent_review", audit_index, page_records, status
                )
                issues.extend(validation_issues)
                report_content_reviews.extend(audit.reviewed_report_content)
                requirement_corrections.extend(audit.requirement_corrections)
                qualification_corrections.extend(audit.qualification_corrections)
                for record in records:
                    if record["id"].startswith("R"):
                        _append_unique_candidates(
                            [record],
                            reviewer_requirements,
                            reviewer_requirement_signatures,
                        )
                    else:
                        _append_unique_candidates(
                            [record],
                            reviewer_qualifications,
                            reviewer_qualification_signatures,
                        )
                primary_by_id = {record["id"]: record for record in page_primary_records}
                for review in audit.reviewed_primary_records:
                    primary = primary_by_id[review.primary_record_id]
                    review_record = {
                        "source_spans": [
                            span.model_dump(mode="json") for span in review.source_spans
                        ]
                    }
                    review_issues = validate_item(review_record, page_records)
                    if any(
                        span.page_number != page_number
                        for span in review.source_spans
                    ):
                        review_issues.append(
                            f"Page {page_number}: the reviewer cited a source page outside the page under review."
                        )
                    primary["reviewer_verdict"] = review.verdict
                    primary["reviewer_explanation"] = review.explanation
                    primary["reviewer_source_spans"] = review_record["source_spans"]
                    review_results.append(
                        {
                            "primary_record_id": review.primary_record_id,
                            "page_number": page_number,
                            "verdict": review.verdict,
                            "explanation": review.explanation,
                            "source_spans": review_record["source_spans"],
                            "validation_issues": review_issues,
                        }
                    )
                    ledger = active_ledger.get()
                    if ledger:
                        ledger.update(review.primary_record_id, "independent_review", {
                            "independent_review_status": review.verdict if not review_issues else "unverified",
                        }, {"page_number": page_number, "explanation": review.explanation,
                            "source_spans": review_record["source_spans"],
                            "validation_issues": review_issues})
                    if review.verdict != "supported" or review_issues:
                        issue = (
                            f"Independent reviewer {review.verdict.replace('_', ' ')} "
                            f"primary record {review.primary_record_id} on page {page_number}."
                        )
                        issues.append(issue)
                        issues.extend(review_issues)
                        _page_status(status, page_number, issues=[issue, *review_issues])
                for finding in audit.findings:
                    issue = (
                        f"Independent reviewer page {page_number} ({finding.issue_type}): {finding.description}"
                    )
                    unknown_ids = set(finding.related_ids) - set(primary_by_id)
                    if unknown_ids:
                        issue += f" Unknown primary record IDs: {sorted(unknown_ids)}."
                    issues.append(issue)
                    unresolved_audit_findings.append(issue)
                    _page_status(status, page_number, issues=[issue])
                for span in audit.unreadable_regions:
                    issue = (
                        f"Independent reviewer marked page {page_number} region unreadable: {span.quote}"
                    )
                    issues.append(issue)
                    unresolved_audit_findings.append(issue)
                    _page_status(status, page_number, issues=[issue])
                _update_model_run(
                    status,
                    "independent_reviewer",
                    stage="reviewing_primary_findings",
                    pages_completed=len(audited_pages),
                )
            except LLMThingError as error:
                if error.fatal_for_job:
                    raise
                issues.append(
                    f"Independent reviewer page {page_number} review failed ({error.code}): {error}."
                )
                _page_status(
                    status,
                    page_number,
                    independently_reviewed=False,
                    issues=[
                        f"Independent reviewer review failed ({error.code})."
                    ],
                    role="independent_reviewer",
                )
        if audited_pages != set(range(1, page_count + 1)):
            issues.append("The independent reviewer did not review every original page.")
        transition_stage("reconciling_model_findings")
        corrections_before = len(issues)
        applied_corrections = _apply_record_corrections(
            primary_requirements,
            primary_qualifications,
            requirement_corrections,
            qualification_corrections,
            page_records,
            status,
            issues,
        )
        correction_issues = issues[corrections_before:]
        all_requirements = list(primary_requirements)
        all_qualifications = list(primary_qualifications)
        additions, comparison_issues = compare_independent_results(
            all_requirements, reviewer_requirements, "requirement"
        )
        unresolved_additions = [r["id"] for r in additions]
        all_requirements.extend(additions)
        issues.extend(comparison_issues)
        additions, comparison_issues = compare_independent_results(
            all_qualifications, reviewer_qualifications, "qualification criterion"
        )
        unresolved_additions.extend(r["id"] for r in additions)
        all_qualifications.extend(additions)
        issues.extend(comparison_issues)
        supported_ids = _supported_record_ids(
            primary_requirements + primary_qualifications, review_results, applied_corrections
        )
        ledger = active_ledger.get()
        if ledger:
            for primary in primary_requirements + primary_qualifications:
                matches = primary.get("independent_ids", [])
                if not matches:
                    continue
                primary_entry = ledger.get(primary["id"])
                ledger.update(primary["id"], "independent_match", {
                    "related_finding_ids": sorted(set(primary_entry["related_finding_ids"]) | set(matches))})
                for independent_id in matches:
                    entry = ledger.get(independent_id)
                    ledger.update(independent_id, "independent_match", {
                        "reconciliation_status": "matched_primary",
                        "independent_review_status": "matched_primary",
                        "related_finding_ids": sorted(set(entry["related_finding_ids"]) | {primary["id"]})})
        for item in all_requirements + all_qualifications:
            if item.get("id") in applied_corrections:
                item["independent_review_status"] = "corrected_by_reviewer"
            elif item.get("id") in supported_ids:
                item["independent_review_status"] = "supported_by_source_review"
            elif item.get("origin") == "primary":
                item["independent_review_status"] = "unresolved"
            ledger = active_ledger.get()
            if ledger and ledger.get(item["id"]):
                ledger.update(item["id"], "reconciliation", {
                    "reconciliation_status": item.get("reconciliation_status",
                        "supported" if item.get("independent_review_status") in
                        {"supported_by_source_review", "corrected_by_reviewer"} else "unresolved"),
                    "independent_review_status": item.get("independent_review_status", "pending"),
                    "current_record": item,
                })
        ledger = active_ledger.get()
        if ledger:
            all_requirements = [ledger.reconciled_record(r["id"]) for r in all_requirements]
            all_qualifications = [ledger.reconciled_record(r["id"]) for r in all_qualifications]

        transition_stage("preparing_reconciled_reports")
        prepared_reports = await _prepare_model_reports(
            primary_client, primary_page_records, all_requirements, all_qualifications,
            primary_context, reviewer_context, status, issues)
        _update_model_run(status, "primary_reader", stage="reports_prepared"
            if status.requirements_report_prepared and status.qualification_report_prepared else "reports_incomplete",
            state="complete" if not primary_analysis_incomplete and status.requirements_report_prepared
            and status.qualification_report_prepared else "incomplete")
        transition_stage("independent_report_review")
        report_content_reviews, report_review_failures = await _review_reports(
            reviewer_client, document, reviewer_page_records, page_count,
            reviewer_output_tokens, reviewer_context,
            [chunk for chunks in prepared_reports.values() for chunk in chunks],
            all_requirements + all_qualifications)
        if report_review_failures:
            issues.append(f"Report review remains incomplete: {report_review_failures}.")
        report_issues_start = len(issues)
        unresolved_report_reviews = _apply_report_content_reviews(
            prepared_reports, report_content_reviews, page_records, status, issues)
        correction_issues.extend(issues[report_issues_start:])
        report_review_coverage = {
            (review.report_type, review.chunk_id, review.page_number)
            for review in report_content_reviews
        }
        expected_report_coverage = {
            (report_type, chunk["chunk_id"], page_number)
            for report_type, chunks in prepared_reports.items()
            for chunk in chunks
            for page_number in chunk["pages_covered"]
        }
        requirements_report_coverage = {
            value for value in expected_report_coverage if value[0] == "requirements"
        }
        qualification_report_coverage = {
            value for value in expected_report_coverage if value[0] == "qualification"
        }
        status.requirements_report_reviewed = (
            bool(requirements_report_coverage)
            and requirements_report_coverage.issubset(report_review_coverage)
            and not any(
                report_type == "requirements" and chunk_id in {
                    chunk["chunk_id"] for chunk in prepared_reports["requirements"]
                }
                for report_type, chunk_id in unresolved_report_reviews
            )
        )
        status.qualification_report_reviewed = (
            bool(qualification_report_coverage)
            and qualification_report_coverage.issubset(report_review_coverage)
            and not any(
                report_type == "qualification" and chunk_id in {
                    chunk["chunk_id"] for chunk in prepared_reports["qualification"]
                }
                for report_type, chunk_id in unresolved_report_reviews
            )
        )

        transition_stage("reconciling_cross_tender_relationships")
        synthesis_incomplete = False
        try:
            synthesis, synthesis_issues = await _synthesize(
                reviewer_client,
                all_requirements,
                all_qualifications,
                page_records,
                reviewer_context,
            )
            issues.extend(synthesis_issues)
            synthesis_incomplete = bool(synthesis_issues)
        except LLMThingError as error:
            if error.fatal_for_job:
                raise
            synthesis = {
                "relationships": [],
                "tender_metadata": {},
                "ambiguities": [],
            }
            issues.append(f"Global synthesis failed ({error.code}): {error}.")
            synthesis_incomplete = True

        for ambiguity in synthesis.get("ambiguities", []):
            issues.append(f"Ambiguity: {ambiguity}")
        if synthesis.get("ambiguities"):
            synthesis_incomplete = True
        source_page = synthesis.get("tender_metadata", {}).get("source_page")
        if source_page and source_page not in page_records:
            issues.append(f"Tender metadata cites nonexistent page {source_page}.")
            synthesis_incomplete = True
        for page in status.pages:
            issues.extend(
                f"Page {page.page_number}: {message}" for message in page.issue_messages
            )

        unresolved_record_reviews = [
            review
            for review in review_results
            if (
                review["verdict"] != "supported"
                and review["primary_record_id"] not in applied_corrections
            )
            or review["validation_issues"]
        ]
        reviewer_incomplete = (
            reviewer_analysis_incomplete
            or audited_pages != set(range(1, page_count + 1))
            or bool(unresolved_record_reviews)
            or bool(unresolved_report_reviews)
            or bool(unresolved_audit_findings)
            or bool(correction_issues)
            or not status.requirements_report_reviewed
            or not status.qualification_report_reviewed
            or synthesis_incomplete
        )
        _update_model_run(
            status,
            "independent_reviewer",
            state="incomplete" if reviewer_incomplete else "complete",
            stage="complete",
            pages_completed=len(audited_pages),
        )
        transition_stage("generating_reports")
        status.issues = _unique_issues(issues)
        page_incomplete = any(
            page.primary_read_state != "readable"
            or page.reviewer_read_state != "readable"
            or not page.primary_analyzed
            or not page.reviewer_analyzed
            or not page.reviewer_reviewed
            for page in status.pages
        )
        report_incomplete = not (
            status.requirements_report_prepared
            and status.qualification_report_prepared
            and status.requirements_report_reviewed
            and status.qualification_report_reviewed
        )
        for kind, records in (("requirements", all_requirements), ("qualification", all_qualifications)):
            prepared_ids = {
                finding_id for chunk in prepared_reports[kind]
                for finding_id in chunk["record_ids_accounted_for"]
            }
            eligible_ids = {
                record["id"] for record in records
                if not record.get("validation_issues") and record.get("source_spans")
            }
            if prepared_ids != eligible_ids:
                report_incomplete = True
                issues.append(f"The {kind} report has eligible findings awaiting model preparation and review.")
        status.issues = _unique_issues(issues)
        record_incomplete = any(
            item.get("validation_issues")
            for item in all_requirements + all_qualifications
        )
        verification_incomplete = bool(
            unresolved_record_reviews
            or unresolved_additions
            or unresolved_report_reviews
            or unresolved_audit_findings
            or correction_issues
            or audited_pages != set(range(1, page_count + 1))
            or any(r["id"] not in supported_ids
                   for r in primary_requirements + primary_qualifications)
        )
        status.unresolved_disagreements = (
            len(unresolved_record_reviews)
            + len(unresolved_report_reviews)
            + len(unresolved_audit_findings)
            + len(correction_issues)
            + len(synthesis.get("ambiguities", []))
        )
        status.analysis_completed = not (page_incomplete or analysis_incomplete or record_incomplete)
        status.independent_review_completed = (not verification_incomplete and not report_review_failures
            and status.requirements_report_reviewed and status.qualification_report_reviewed)
        status.relationship_analysis_completed = not synthesis_incomplete
        status.reconciliation_completed = not (record_incomplete or correction_issues or
            unresolved_record_reviews or unresolved_additions or
            any(r["id"] not in supported_ids for r in primary_requirements + primary_qualifications))
        status.report_preparation_completed = status.requirements_report_prepared and status.qualification_report_prepared
        ready_for_publication = not (
            page_incomplete
            or analysis_incomplete
            or record_incomplete
            or verification_incomplete
            or report_incomplete
            or synthesis_incomplete
        )
        status.status = "processing" if ready_for_publication else "incomplete"
        status.reports_available = False
        save_status(status)

        analysis_record = {
            "metadata": synthesis.get("tender_metadata", {}),
            "requirements": all_requirements,
            "qualification_criteria": all_qualifications,
            "relationships": synthesis.get("relationships", []),
            "relationship_decisions": synthesis.get("relationship_decisions", []),
            "prepared_reports": prepared_reports,
            "model_runs": [run.model_dump(mode="json") for run in status.model_runs],
            "review_results": review_results,
            "report_content_reviews": [
                review.model_dump(mode="json")
                for review in report_content_reviews
            ],
            "issues": status.issues,
            "page_count": page_count,
        }
        persist_record(job_id, "analysis.json", analysis_record)
        persist_record(
            job_id,
            "reconciliation.json",
            {
                "primary_model": primary_model_name,
                "reviewer_model": reviewer_model_name,
                "primary_requirements": primary_requirements,
                "primary_qualification_criteria": primary_qualifications,
                "reviewer_requirements": reviewer_requirements,
                "reviewer_qualification_criteria": reviewer_qualifications,
                "review_results": review_results,
                "report_content_reviews": [
                    review.model_dump(mode="json")
                    for review in report_content_reviews
                ],
                "requirement_corrections": [
                    correction.model_dump(mode="json")
                    for correction in requirement_corrections
                ],
                "qualification_corrections": [
                    correction.model_dump(mode="json")
                    for correction in qualification_corrections
                ],
                "prepared_reports": prepared_reports,
            },
        )
        if ready_for_publication:
            try:
                write_both_reports(
                    directory,
                    analysis_record["metadata"],
                    {**status.model_dump(mode="json"), "status": "complete"},
                    all_requirements,
                    all_qualifications,
                    analysis_record["relationships"],
                    status.issues,
                    prepared_reports,
                )
            except (ValueError, OSError):
                status.status = "failed"
                _publish_partial_reports(directory, status, prepared_reports, all_requirements,
                    all_qualifications, status.issues, report_content_reviews, review_results,
                    unresolved_report_reviews, analysis_record["metadata"], analysis_record["relationships"])
                raise
            status.pdf_rendering_completed = True
            status.partial_reports = []
        else:
            _publish_partial_reports(
                directory, status, prepared_reports, all_requirements,
                all_qualifications, status.issues, report_content_reviews,
                review_results, unresolved_report_reviews, analysis_record["metadata"],
                analysis_record["relationships"],
            )
        persist_record(
            job_id,
            "reports.json",
            {
                **(
                    {"requirements": "requirements-report.pdf",
                     "qualification": "qualification-report.pdf"}
                    if ready_for_publication else
                    {kind: f"partial/{kind}-report.pdf" for kind in status.partial_reports}
                ),
                "generated_at": utc_now(),
            },
        )
        if ready_for_publication:
            status.publication_completed = True
            status.reports_available = True
            status.status = "complete"
        save_status(status)
        transition_stage(
            "complete" if status.status == "complete" else "incomplete"
        )
    except (LLMThingError, PDFInputError, OSError, ValueError) as error:
        code = getattr(error, "code", "PROCESSING_ERROR")
        status.status = "failed"
        status.reports_available = bool(status.partial_reports)
        transition_stage("failed")
        status.error_code = code
        status.issues = _unique_issues(status.issues + issues + [str(error)])
        for run in status.model_runs:
            if run.state != "complete":
                run.state = "failed"
                run.stage = "failed"
                run.error_code = code
        save_status(status)
        logger.error("Tender job %s failed at %s (%s).", job_id, status.stage, code)
    finally:
        if document is not None:
            document.close()
        if primary_client is not None:
            await primary_client.close()
        if reviewer_client is not None:
            await reviewer_client.close()
        if active_stage:
            stage_timings.append(
                {
                    "stage": active_stage,
                    "started_at": active_stage_started_at,
                    "finished_at": utc_now(),
                    "duration_seconds": round(
                        time.perf_counter() - active_stage_started, 3
                    ),
                    "complete": True,
                }
            )
            active_stage = None
        persist_processing_metrics()
