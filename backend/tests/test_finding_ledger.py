import asyncio
from pathlib import Path

import pymupdf
import pytest

from backend.app import pipeline
from backend.app.finding_ledger import FindingLedger, active_ledger, create_source_inventory
from backend.app.llmthing import LLMThingError
from backend.app.models import PageReading, PrimaryChunkAnalysis, Requirement, SourceSpan
from backend.app.validation import validate_item


@pytest.fixture
def source(tmp_path: Path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "The bidder must submit a declaration.")
    page.insert_text((72, 100), "Turnover must be at least 5,000,000 by 15 January 2027.")
    data = doc.tobytes()
    inventory = create_source_inventory(doc, data, tmp_path)
    ledger = FindingLedger(tmp_path, inventory)
    token = active_ledger.set(ledger)
    try:
        yield doc, ledger, inventory
    finally:
        active_ledger.reset(token)
        doc.close()


def finding(quote="The bidder must submit a declaration.", **fields):
    return Requirement(local_id="local", category="document", title="Declaration",
        obligation="Submit the declaration.", mandatory_status="mandatory",
        source_spans=[SourceSpan(page_number=1, quote=quote, source_kind="text")], **fields)


def pages():
    return {1: {"page_number": 1, "text_layer_present": True,
        "text_layer": "The bidder must submit a declaration. Turnover must be at least 5,000,000 by 15 January 2027."}}


def test_mixed_findings_are_captured_before_individual_validation(source):
    _, ledger, _ = source
    good = finding()
    bad = finding("The bidder must submit a certificate.")
    result = PrimaryChunkAnalysis(pages_covered=[1], requirements=[good, bad])
    ledger.capture(result, "primary", [{"page_number": 1}], "unit")
    records, issues, _ = pipeline._record_candidates(result, "primary", 0, pages())
    assert len(records) == 2 and issues
    assert ledger.get(records[0]["id"])["evidence_status"] == "verified"
    assert ledger.get(records[1]["id"])["evidence_status"] == "rejected"
    assert ledger.get(records[1]["id"])["original_observation"]["source_spans"][0]["quote"] == bad.source_spans[0].quote


def test_wrong_model_page_preserves_application_identity(source):
    doc, _, inventory = source
    class Client:
        async def chat_json(self, *args, **kwargs):
            return PageReading(page_number=7, printed_page_label="7", state="readable",
                               transcription="The bidder must submit a declaration.")
    result = asyncio.run(pipeline._read_image(Client(), doc[0], 1, 1, "", 100))
    assert result.page_number == 1 and result.printed_page_label == "7"
    assert result.state == "partially_readable"
    assert inventory["pages"][0]["pdf_page_number"] == 1


def test_mismatched_transcription_is_not_used_as_page_evidence(source):
    doc, _, _ = source
    class Client:
        calls = 0
        async def chat_json(self, *args, **kwargs):
            self.calls += 1
            return PageReading(page_number=7 if self.calls == 1 else 1, state="readable",
                transcription="Wrong page text" if self.calls == 1 else "Correct page text")
    record = asyncio.run(pipeline._read_page(Client(), doc, 1, 1, 1000))
    assert record["unattributed_model_reading"]["transcription"] == "Wrong page text"
    assert "Wrong page text" not in record["transcription"]
    assert "Wrong page text" not in record["supplemental_transcription"]
    assert "declaration" in record["text_layer"]


def test_failed_read_preserves_local_text_and_inventory(source, tmp_path, monkeypatch):
    doc, ledger, inventory = source
    from backend.app.models import JobStatus, PageStatus, ModelRunStatus
    status = JobStatus(job_id="test", status="processing", stage="read", original_filename="x",
                       created_at="", updated_at="", page_count=1, pages=[PageStatus(page_number=1, state="pending")],
                       model_runs=[ModelRunStatus(role="primary_reader", model_id="primary")])
    async def fail(*args, **kwargs):
        raise LLMThingError("PAGE_NUMBER_MISMATCH", "wrong page")
    saved = {}
    monkeypatch.setattr(pipeline, "_read_page", fail)
    monkeypatch.setattr(pipeline, "save_status", lambda *_: None)
    monkeypatch.setattr(pipeline, "persist_record", lambda _job, name, value: saved.update({name: value}))
    records = asyncio.run(pipeline._read_document_pages(None, doc, "test", 1, 100, status, "primary_reader", []))
    assert "declaration" in records[1]["text_layer"]
    assert inventory["pages"][0]["segments"][0]["original_text"].strip()
    assert saved["pages/primary_reader/0001.json"] == records[1]
    assert (tmp_path / "source-inventory.json").is_file()


def test_quote_mismatch_is_never_approximately_verified(source):
    item = finding("The bidder must submit a declarations.").model_dump(mode="json")
    assert validate_item(item, pages())
    assert item["source_spans"][0]["verification_status"] == "source_mismatch"


def test_explicit_date_and_number_formatting_preserves_quote(source):
    item = finding("Turnover must be at least 5,000,000 by 15 January 2027.",
                   threshold="5000000", deadline="2027-01-15").model_dump(mode="json")
    assert not validate_item(item, pages())
    assert "5,000,000" in item["source_spans"][0]["quote"]
    item["threshold"] = "500000"
    assert validate_item(item, pages())


def test_duplicate_alias_is_retained(source):
    _, ledger, _ = source
    first = finding()
    second = first.model_copy(update={"local_id": "another"})
    result = PrimaryChunkAnalysis(pages_covered=[1], requirements=[first, second])
    ledger.capture(result, "primary", [{"page_number": 1}], "a")
    records, _, _ = pipeline._record_candidates(result, "primary", 0, pages())
    assert records[0]["id"] == records[1]["id"]
    distinct = finding().model_copy(update={"title": "Declaration copy"})
    # Different observations remain individually addressable even on repeated capture.
    ledger.capture(PrimaryChunkAnalysis(pages_covered=[1], requirements=[distinct]),
                   "primary", [{"page_number": 1}], "b")
    assert len(list((ledger.directory / "findings").glob("*.json"))) == 2
    other, _, _ = pipeline._record_candidates(
        PrimaryChunkAnalysis(pages_covered=[1], requirements=[distinct]), "primary", 0, pages())
    retained, seen = [], set()
    pipeline._append_unique_candidates([records[0], other[0]], retained, seen)
    assert len(retained) == 1
    assert ledger.get(ledger.observation_id("requirement", "primary", distinct.model_dump(mode="json")))["related_finding_ids"] == [records[0]["id"]]


def test_report_failure_keeps_captured_findings(source, monkeypatch):
    _, ledger, _ = source
    from backend.app.models import JobStatus, PageStatus
    result = PrimaryChunkAnalysis(pages_covered=[1], requirements=[finding()])
    ledger.capture(result, "primary", [{"page_number": 1}], "a")
    fid = ledger.observation_id("requirement", "primary", result.requirements[0].model_dump(mode="json"))
    records, _, _ = pipeline._record_candidates(result, "primary", 0, pages())
    status = JobStatus(job_id="test", status="processing", stage="report", original_filename="x",
                       created_at="", updated_at="", page_count=1,
                       pages=[PageStatus(page_number=1, state="readable", primary_read_state="readable",
                                         primary_analyzed=True)])
    async def pack(_client, source_pages, _context):
        return [source_pages], []
    class Client:
        async def tokenize(self, *args):
            return 100, 8192
        async def chat_json(self, *args, **kwargs):
            raise LLMThingError("LLMTHING_OUTPUT_TRUNCATED", "truncated")
    monkeypatch.setattr(pipeline, "_pack_analysis_chunks", pack)
    monkeypatch.setattr(pipeline, "save_status", lambda *_: None)
    prepared = asyncio.run(pipeline._prepare_model_reports(Client(), pages(), records, [], 8192, 8192, status, []))
    assert prepared["requirements"][0]["record_ids_accounted_for"] == [fid]
    assert not status.requirements_report_prepared
    assert ledger.get(fid)["original_observation"] and list((ledger.directory / "checkpoints").glob("*.json"))


def test_truncation_after_success_preserves_prior_capture(source):
    _, ledger, _ = source
    import json
    class Client:
        async def chat_json(self, *args, **kwargs):
            source_pages = json.loads(args[2][1]["content"].split("Source: ", 1)[1])
            if len(source_pages) > 1:
                raise LLMThingError("LLMTHING_OUTPUT_TRUNCATED", "length")
            if source_pages[0]["page_number"] == 2:
                raise LLMThingError("LLMTHING_INVALID_COMPLETION", "failed")
            return PrimaryChunkAnalysis(pages_covered=[1], requirements=[finding()])
    async def run():
        return await pipeline._analyze_primary_chunk(
            Client(), [{"page_number": 1}, {"page_number": 2}], 6000, "first", 2, 0, None, None)
    results, _, failed = asyncio.run(run())
    assert results and 2 in failed
    assert len(list((ledger.directory / "findings").glob("*.json"))) == 1


def test_retry_and_repartition_do_not_duplicate_identical_observation(source):
    _, ledger, _ = source
    result = PrimaryChunkAnalysis(pages_covered=[1], requirements=[finding()])
    for unit in ("first", "retry", "repartitioned"):
        ledger.capture(result, "primary", [{"page_number": 1}], unit)
    assert len(list((ledger.directory / "findings").glob("*.json"))) == 1
    fid = ledger.observation_id("requirement", "primary", result.requirements[0].model_dump(mode="json"))
    assert sum(e["stage"] == "captured" for e in ledger.get(fid)["history"]) == 3


def test_independent_audit_failure_does_not_remove_primary(source):
    doc, ledger, _ = source
    result = PrimaryChunkAnalysis(pages_covered=[1], requirements=[finding()])
    ledger.capture(result, "primary", [{"page_number": 1}], "primary")
    class Client:
        async def tokenize(self, *args):
            return 100, 8192
        async def chat_json(self, *args, **kwargs):
            raise LLMThingError("LLMTHING_OUTPUT_TRUNCATED", "length")
    fid = ledger.observation_id("requirement", "primary", result.requirements[0].model_dump(mode="json"))
    audit = asyncio.run(pipeline._audit_page(Client(), doc, {"page_number": 1}, 1, 2000, 8192,
                                             [{"id": fid}], []))
    assert audit.incomplete_units and not audit.reviewed_primary_records
    assert ledger.get(fid)["evidence_status"] == "unverified"


def test_malformed_response_preserves_each_candidate(source):
    import json
    from dataclasses import replace
    import httpx
    from backend.app.llmthing import LLMThingClient, settings

    _, ledger, _ = source
    valid = finding().model_dump(mode="json")
    payload = {"pages_covered": [1], "requirements": [valid, {"title": "Incomplete"}]}
    def handler(_request):
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
            "message": {"content": json.dumps(payload)}}]})
    async def run():
        config = replace(settings, llm_base_url="https://llmthing.test/v1", llm_api_key="test")
        client = LLMThingClient(config, transport=httpx.MockTransport(handler))
        try:
            with pytest.raises(LLMThingError):
                await pipeline._ledger_chat_json(client, "primary_tender_chunk_analysis",
                    PrimaryChunkAnalysis, [], 1000, origin="primary",
                    pages=[{"page_number": 1}], unit="malformed")
        finally:
            await client.close()
    asyncio.run(run())
    records = [json.loads(p.read_text(encoding="utf-8"))
               for p in (ledger.directory / "findings").glob("*.json")]
    assert len(records) == 2
    assert any(r["original_observation"] == valid for r in records)
    assert any(r["reconciliation_status"] == "unresolved" and r["validation_issues"] for r in records)
