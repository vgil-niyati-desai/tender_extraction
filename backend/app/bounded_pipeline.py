"""Bounded report, relationship and independent-review operations."""
from __future__ import annotations

from collections import defaultdict

from .bounded_work import RETRY_SPLIT, run_partitioned
from .finding_ledger import active_ledger, digest
from .llmthing import LLMThingError
from .models import (IndependentAudit, PreparedReportChunk, Synthesis, FindingVerdictBatch,
                     CorrectionReviewBatch, ReportReviewBatch)
from .validation import normalize_source_text, page_source_text, validate_item, validate_relationships
from .pdf_input import page_image_data_url


def mismatch(message):
    raise LLMThingError("WORK_RESPONSE_MISMATCH", message)


def checkpoint(unit, state, details):
    ledger = active_ledger.get()
    if ledger:
        ledger.checkpoint(unit, state, details)


async def discover(client, pages, context, output, chunk_number, chunk_count, parent_id=None):
    from . import pipeline as p
    from .models import PrimaryChunkAnalysis
    def build(part):
        messages = p._analysis_messages(pages, digest(pages)[:20], 1)
        messages[1]["content"] += ("\nFor an empty discovery, provide no_findings_reason and "
                                   "no_findings_evidence quoting the supplied source exactly.")
        return ("tender_chunk_analysis", PrimaryChunkAnalysis, messages, {}, [])
    def validate(result, part):
        if set(result.pages_covered) != {r["page_number"] for r in pages}:
            mismatch("Independent discovery did not confirm every supplied page.")
        if not result.requirements and not result.qualification_criteria:
            evidence = result.no_findings_evidence
            sources = {r["page_number"]: r.get("source_excerpt", p._primary_source_material(r))
                       for r in pages}
            if (not result.no_findings_reason or not result.no_findings_reason.strip()
                    or not evidence or evidence.page_number not in sources
                    or not evidence.quote.strip()
                    or validate_item({"source_spans": [evidence.model_dump(mode="json")]},
                                     {n: {"text_layer": text} for n, text in sources.items()})
                    or normalize_source_text(evidence.quote) not in normalize_source_text(sources[evidence.page_number])):
                mismatch("Empty independent discovery lacks matching source evidence and explanation.")
    async def invoke(name, schema, messages, allowance, part):
        return await p._ledger_chat_json(client, name, schema, messages, allowance,
            origin="independent_review", pages=pages, unit=f"discovery:{chunk_number}")
    allowance = min(output, max(512, context // 4))
    estimate = max(400, sum(p._primary_page_output_weight(page) for page in pages))
    estimate = min(estimate, max(400, allowance - 200))
    work = await run_partitioned(client, "independent_discovery", [pages], context, output,
        build, validate, batch_size=1, output_per_item=estimate, invoke=invoke, parent_id=parent_id)
    if work.failures:
        failure = work.failures[0]
        code = failure.get("failure_code")
        if code in RETRY_SPLIT:
            error = LLMThingError("LLMTHING_OUTPUT_TRUNCATED", f"Discovery unit requires splitting ({code}).")
            error.work_unit_id = failure["unit_id"]
            raise error
        raise LLMThingError(code or "DISCOVERY_FAILED", failure.get("failure_reason", "Discovery failed."))
    return work.successes[0][1]


def report_inputs(records, pages, status):
    eligible = [r for r in records if not r.get("validation_issues") and r.get("source_spans")]
    covered = {n for n in pages if status.pages[n-1].primary_analyzed
               and status.pages[n-1].primary_read_state not in {"pending", "unreadable"}}
    def first_page(record):
        return min(s["page_number"] for s in record["source_spans"])
    eligible.sort(key=lambda r: (first_page(r), r["id"]))
    represented = {s["page_number"] for r in eligible for s in r["source_spans"]}
    return [*eligible, *({"empty_page": n} for n in sorted(covered - represented))], covered


async def prepare_reports(client, pages, requirements, qualifications, primary_context,
                          reviewer_context, status, issues):
    from . import pipeline as p
    context = min(primary_context, reviewer_context)
    output = p._max_output_tokens(context)
    prepared = {"requirements": [], "qualification": []}
    for kind, records in (("requirements", requirements), ("qualification", qualifications)):
        items, covered = report_inputs(records, pages, status)
        def build(part):
            findings = [r for r in part if "id" in r]
            nums = sorted({s["page_number"] for r in findings for s in r["source_spans"]}
                          | {r["empty_page"] for r in part if "empty_page" in r})
            chunk = f"{kind}-{digest([kind, part])[:20]}"
            # The finding already carries its quotations. Include only relevant
            # source excerpts, without repeating full page transcriptions.
            source = [{"page_number": n, "source_excerpt": "\n".join(
                s["quote"] for r in findings for s in r["source_spans"] if s["page_number"] == n)}
                      for n in nums]
            fields = ("id", "category", "title", "obligation", "criterion", "mandatory_status",
                      "threshold", "threshold_unit", "deadline", "condition_or_exception",
                      "conditions_or_exceptions", "evidence_requested", "source_spans")
            compact = [{k: r[k] for k in fields if k in r} for r in findings]
            messages = p._messages("Prepare concise report narrative from the supplied evidence. "
                "Do not invent claims. The application owns finding references and coverage.",
                "Write a concise narrative. The application assigns all finding IDs and pages.\n" +
                p._report_preparation_prompt(kind, chunk, source, compact))
            return "tender_report_preparation", PreparedReportChunk, messages, {}, [r["id"] for r in findings]
        def validate(result, part):
            if result.report_type != kind or not result.executive_summary.strip():
                mismatch("Report narrative has the wrong type or is empty.")
            if result.unresolved_questions:
                mismatch("Report narrative contains unresolved questions.")
        work = await run_partitioned(client, f"report:{kind}", items, context, output,
                                     build, validate, batch_size=6, output_per_item=300)
        for part, result in work.successes:
            findings = [r for r in part if "id" in r]
            nums = sorted({s["page_number"] for r in findings for s in r["source_spans"]}
                          | {r["empty_page"] for r in part if "empty_page" in r})
            cid = f"{kind}-{digest([kind, part])[:20]}"
            ids = [r["id"] for r in findings]
            prepared[kind].append({"report_type": kind, "chunk_id": cid, "pages_covered": nums,
                "executive_summary": result.executive_summary,
                "sections": [{"section_id": cid + "-section",
                    "heading": result.sections[0].heading if result.sections else "Tender findings",
                    "narrative": "\n".join(s.narrative for s in result.sections) or result.executive_summary,
                    "pages_covered": nums, "finding_ids": ids}],
                "record_ids_accounted_for": ids, "unresolved_questions": []})
        # Retain structured content even when narrative generation fails. These
        # drafts cannot satisfy the preparation/review completion gates.
        included = {i for chunk in prepared[kind] for i in chunk["record_ids_accounted_for"]}
        for r in records:
            if r["id"] in included or r.get("validation_issues") or not r.get("source_spans"):
                continue
            nums = sorted({s["page_number"] for s in r["source_spans"]})
            cid = f"{kind}-draft-{digest([r['id'], r])[:16]}"
            prepared[kind].append({"report_type": kind, "chunk_id": cid, "pages_covered": nums,
                "executive_summary": "Structured finding awaiting narrative preparation.",
                "sections": [{"section_id": cid + "-section", "heading": "Tender finding",
                    "narrative": r.get("obligation") or r.get("criterion") or r.get("title") or "Finding",
                    "pages_covered": nums, "finding_ids": [r["id"]]}],
                "record_ids_accounted_for": [r["id"]], "unresolved_questions": ["Narrative pending"]})
        if work.failures:
            issues.extend(f"Report {kind} unit {u['unit_id']} failed ({u.get('failure_code')})."
                          for u in work.failures)
        actual = {n for chunk in prepared[kind] for n in chunk["pages_covered"]}
        included = {i for chunk in prepared[kind] for i in chunk["record_ids_accounted_for"]}
        eligible = {r["id"] for r in records
                    if not r.get("validation_issues") and r.get("source_spans")}
        complete = not work.failures and actual == set(pages) and included == eligible
        if kind == "requirements":
            status.requirements_report_prepared = complete
        else:
            status.qualification_report_prepared = complete
        if not complete:
            issues.append(f"The {kind} report preparation remains incomplete.")
    return prepared


def relationship_candidates(records, pages):
    """Propose bounded candidates; only the reviewer decides their meaning."""
    by_category, by_clause, by_page = defaultdict(list), defaultdict(list), defaultdict(list)
    pairs = set()
    for r in sorted(records, key=lambda x: (min(s["page_number"] for s in x["source_spans"]), x["id"])):
        fid = r["id"]
        page_numbers = sorted({s["page_number"] for s in r["source_spans"]})
        clauses = {normalize_source_text(s.get("clause_reference") or "") for s in r["source_spans"]} - {""}
        candidates = list(by_category[(r.get("category"), bool(r.get("threshold")))][-2:])
        for clause in sorted(clauses):
            candidates.extend(by_clause[clause][-4:])
        for n in page_numbers:
            candidates.extend(by_page[n][-2:])
            candidates.extend(by_page[n-1][-1:])
        for other in candidates:
            pairs.add(tuple(sorted((other, fid))))
        by_category[(r.get("category"), bool(r.get("threshold")))].append(fid)
        for clause in clauses:
            by_clause[clause].append(fid)
        for n in page_numbers:
            by_page[n].append(fid)
    return sorted(pairs)


async def synthesize(client, requirements, qualifications, pages, context):
    from . import pipeline as p
    records = [r for r in requirements + qualifications
               if r.get("source_spans") and not r.get("validation_issues")]
    by_id = {r["id"]: r for r in records}
    payload = {r["id"]: r for r in p._relationship_payload(requirements, qualifications)}
    pairs = relationship_candidates(records, pages)
    linked = {fid for pair in pairs for fid in pair}
    # Singleton units also account for findings with no proposed neighbor.
    items = [list(pair) for pair in pairs] + [[fid] for fid in sorted(set(by_id) - linked)]
    if not items:
        items = [[]]
    def build(part):
        ids = sorted({fid for pair in part for fid in pair})
        page_ids = sorted({s["page_number"] for fid in ids for s in by_id[fid]["source_spans"]})
        if not page_ids and pages:
            page_ids = [min(pages)]
        index = [{"page_number": n, "state": pages[n].get("state"),
                  "first_text": (pages[n].get("transcription") or pages[n].get("text_layer") or "")[:700]}
                 for n in page_ids if n in pages]
        prompt = ("Evaluate only the supplied candidate pairs using source evidence. "
                  "Decide relationships and conflicts substantively. Account for each supplied ID. "
                  "Return one decision per candidate pair, including unrelated or unresolved pairs. "
                  "Extract metadata only with a source page.\n"
                  f"Candidate pairs: {part}\nPage index:\n{p.json.dumps(index, ensure_ascii=False)}\n\n"
                  f"Candidate records:\n{p.json.dumps([payload[i] for i in ids], ensure_ascii=False)}")
        return "tender_global_synthesis", Synthesis, p._messages(p.SYNTHESIS_SYSTEM, prompt), {}, ids
    def validate(result, part):
        ids = {fid for pair in part for fid in pair}
        req = ids & {r["id"] for r in requirements}
        if set(result.requirement_ids_accounted_for) != req or set(result.qualification_ids_accounted_for) != ids - req:
            mismatch("Relationship response did not account for its candidate IDs.")
        links = [r.model_dump(mode="json") for r in result.relationships]
        if validate_relationships(links, ids):
            mismatch("Relationship response contains unknown IDs.")
        allowed = {tuple(sorted(pair)) for pair in part if len(pair) == 2}
        decisions = [tuple(sorted((d.source_id, d.target_id))) for d in result.decisions]
        if set(decisions) != allowed or len(decisions) != len(allowed):
            mismatch("Relationship response omitted or duplicated candidate decisions.")
        if any(tuple(sorted((r["source_id"], r["target_id"]))) not in allowed for r in links):
            mismatch("Relationship response references an unrequested pair.")
        linked = {tuple(sorted((r["source_id"], r["target_id"]))) for r in links}
        if any((d.verdict == "related") != (tuple(sorted((d.source_id, d.target_id))) in linked)
               for d in result.decisions):
            mismatch("Relationship decisions disagree with the returned links.")
        for link in links:
            if validate_item({"source_spans": link["source_spans"]}, pages):
                mismatch("Relationship evidence did not match the source.")
    work = await run_partitioned(client, "relationships", items, context, p._max_output_tokens(context),
                                 build, validate, batch_size=4, output_per_item=650)
    links, decisions, metadata, ambiguities, issues = [], [], {}, [], []
    for part, result in work.successes:
        links.extend(r.model_dump(mode="json") for r in result.relationships)
        decisions.extend(d.model_dump(mode="json") for d in result.decisions)
        issues.extend(f"Relationship {d.source_id}/{d.target_id} remains unresolved."
                      for d in result.decisions if d.verdict == "unresolved")
        ambiguities.extend(result.ambiguities)
        candidate = result.tender_metadata.model_dump(mode="json")
        n = candidate.get("source_page")
        if n in pages:
            text = normalize_source_text(page_source_text(pages[n]))
            for key, value in candidate.items():
                if key == "source_page" or not value:
                    continue
                if normalize_source_text(str(value)) not in text:
                    issues.append(f"Metadata {key} did not match page {n}.")
                elif key in metadata and metadata[key] != value:
                    issues.append(f"Conflicting metadata {key}.")
                else:
                    metadata[key] = value
                    metadata["source_page"] = n
        elif any(v for k, v in candidate.items() if k != "source_page"):
            issues.append("Relationship metadata lacks a valid source page.")
    for failure in work.failures:
        issues.append(f"Relationship unit {failure['unit_id']} remains unresolved ({failure.get('failure_code')}).")
    issues.extend(f"Relationship ambiguity: {a}" for a in ambiguities)
    checkpoint("relationships", "coverage", {"candidate_pairs": pairs,
        "decisions": decisions, "failed_units": [f["unit_id"] for f in work.failures], "complete": not issues})
    return {"relationships": links, "tender_metadata": metadata, "ambiguities": ambiguities,
            "relationship_decisions": decisions,
            "requirement_ids_accounted_for": [r["id"] for r in requirements if r in records],
            "qualification_ids_accounted_for": [r["id"] for r in qualifications if r in records]}, issues


def combine_audit(target, result):
    for field in ("independently_found_requirements", "independently_found_qualification_criteria",
                  "reviewed_primary_records", "reviewed_report_content", "requirement_corrections",
                  "qualification_corrections", "findings", "unreadable_regions"):
        getattr(target, field).extend(getattr(result, field, []))


def review_source(page):
    # The original image accompanies this bounded transcription. Full source
    # discovery runs separately on the reviewer’s own page readings.
    return {"page_number": page["page_number"], "state": page.get("state"),
            "transcription": (page.get("transcription") or page.get("text_layer") or "")[:2000],
            "source_excerpt_only": True}


async def audit_findings(client, document, page_record, page_count, max_tokens, context,
                         primary_records, report_content):
    from . import pipeline as p
    n = page_record["page_number"]
    combined = IndependentAudit(pages_reviewed=[n])
    if not primary_records:
        return combined
    image = page_image_data_url(document.load_page(n-1), max_side=p.settings.page_image_max_side)
    def build(part):
        prompt = ("Review only the supplied primary findings against the original page. "
                  "Do not perform discovery or report review. Return reviewed_primary_records "
                  "with a verdict and source evidence for every supplied ID; include a correction "
                  "only when needed. Do not return new findings or unreadable regions.\n" +
                  p._audit_prompt(review_source(page_record), n, page_count, part, []))
        return ("tender_independent_page_audit", FindingVerdictBatch,
                p._messages("Independently assess each supplied finding against the original page. "
                    "Return evidence-backed verdicts for the supplied record IDs.", prompt, image),
                {}, [r["id"] for r in part])
    async def invoke(name, schema, messages, allowance, part):
        result = await p._ledger_chat_json(client, name, schema, messages, allowance,
            origin="independent_review", pages=[page_record],
            unit=f"finding-review:{n}:{digest([r['id'] for r in part])}")
        ledger = active_ledger.get()
        if ledger:
            ledger.capture(result, "independent_review", [page_record], f"finding-review:{n}")
            ledger.checkpoint(f"finding-review:{n}", "response", result.model_dump(mode="json"))
        return result
    def validate(result, part):
        expected = {r["id"] for r in part}
        actual = [r.primary_record_id for r in result.reviewed_primary_records]
        if set(result.pages_reviewed) != {n} or set(actual) != expected or len(actual) != len(expected):
            mismatch("Finding review omitted or duplicated IDs.")
        if any(s.page_number != n for r in result.reviewed_primary_records for s in r.source_spans):
            mismatch("Finding review cited another page.")
    work = await run_partitioned(client, "finding_review", primary_records, context, max_tokens,
                                 build, validate, batch_size=6, output_per_item=600, invoke=invoke)
    for _, result in work.successes:
        combine_audit(combined, result)
    combined.incomplete_units.extend(f["unit_id"] for f in work.failures)
    # Corrections are proposals until independently checked against the source.
    for field in ("requirement_corrections", "qualification_corrections"):
        proposals = list(getattr(combined, field))
        getattr(combined, field).clear()
        for proposal in proposals:
            target = next((r for r in primary_records if r["id"] == proposal.record_id), None)
            if not target:
                combined.incomplete_units.append("unknown-correction:" + proposal.record_id)
                continue
            corrected = proposal.corrected_record.model_dump(mode="json")
            corrected["id"] = proposal.record_id
            def correction_build(part):
                prompt = ("Independently verify this proposed correction against the original source. "
                          "Return a supported verdict only if the corrected record is fully supported.\n" +
                          p._audit_prompt(review_source(page_record), n, page_count, part, []))
                return ("tender_independent_page_audit", CorrectionReviewBatch,
                    p._messages("Verify only the proposed correction against the original page.",
                                prompt, image), {}, [r["id"] for r in part])
            correction_work = await run_partitioned(client, "correction_review", [corrected],
                context, max_tokens, correction_build, validate, batch_size=1,
                output_per_item=600, invoke=invoke)
            accepted = False
            for _, result in correction_work.successes:
                review = result.reviewed_primary_records[0]
                if review.verdict == "supported" and not validate_item(corrected, {n: page_record}) and not validate_item(
                    {"source_spans": [s.model_dump(mode="json") for s in review.source_spans]}, {n: page_record}):
                    getattr(combined, field).append(proposal)
                    accepted = True
            if not accepted:
                combined.incomplete_units.append("unresolved-correction:" + proposal.record_id)
    if report_content:
        reviews, failures = await review_reports(client, document, {n: page_record}, page_count,
                                                  max_tokens, context, report_content, primary_records)
        combined.reviewed_report_content.extend(reviews)
        combined.incomplete_units.extend(failures)
    return combined


async def review_reports(client, document, pages, page_count, max_tokens, context, reports, records):
    from . import pipeline as p
    by_id = {r["id"]: r for r in records}
    units = []
    for report in reports:
        for section in report["sections"]:
            for n in section["pages_covered"]:
                if n in pages:
                    units.append({"page": n, "report": report, "section": section})
    reviews, failures = [], []
    # The original page image is mandatory for each report section review.
    for unit in units:
        n, report, section = unit["page"], unit["report"], unit["section"]
        page = pages[n]
        if any(i not in by_id for i in section["finding_ids"]):
            failures.append("missing-finding:" + section["section_id"])
            continue
        image = page_image_data_url(document.load_page(n-1), max_side=p.settings.page_image_max_side)
        section_ids = section["finding_ids"] or [None]
        def build(part):
            ids = [i for i in part if i is not None]
            refs = [by_id[i] for i in ids if i in by_id]
            compact_report = {**report, "sections": [{**section, "finding_ids": ids}], "pages_covered": [n]}
            prompt = ("Review this report section for unsupported claims and completeness against "
                      "the supplied original page and the supplied subset of reconciled findings. "
                      "Do not discover new findings.\n"
                      f"Reconciled findings: {p.json.dumps(refs, ensure_ascii=False)}\n" +
                      p._audit_prompt(review_source(page), n, page_count, [], [compact_report]))
            return ("tender_independent_page_audit", ReportReviewBatch,
                p._messages("Review only the supplied report section against the original page "
                    "and reconciled findings. Identify unsupported claims or omissions.", prompt, image), {}, ids)
        def validate(result, part):
            actual = {(r.report_type, r.chunk_id, r.page_number, sid)
                      for r in result.reviewed_report_content for sid in r.reviewed_section_ids}
            expected = {(report["report_type"], report["chunk_id"], n, section["section_id"])}
            if set(result.pages_reviewed) != {n} or actual != expected:
                mismatch("Report review omitted or misidentified a section.")
        async def invoke(name, schema, messages, allowance, part):
            result = await p._ledger_chat_json(client, name, schema, messages, allowance,
                origin="independent_review", pages=[page],
                unit=f"report-review:{n}:{section['section_id']}")
            ledger = active_ledger.get()
            if ledger:
                ledger.capture(result, "independent_review", [page], f"report-review:{n}:{section['section_id']}")
            return result
        work = await run_partitioned(client, "report_review", section_ids, context, max_tokens,
            build, validate, batch_size=6, output_per_item=350, invoke=invoke)
        if not work.failures:
            for _, result in work.successes:
                reviews.extend(result.reviewed_report_content)
        failures.extend(f["unit_id"] for f in work.failures)
    return reviews, failures
