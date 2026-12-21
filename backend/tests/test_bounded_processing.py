import asyncio
import json
import re
from dataclasses import replace

import httpx
import pymupdf
import pytest
from pydantic import BaseModel

from backend.app import pipeline
from backend.app.bounded_work import WorkStore, run_partitioned
from backend.app.finding_ledger import FindingLedger, active_ledger, create_source_inventory
from backend.app.llmthing import LLMThingClient, LLMThingError, settings
from backend.app.models import (ChunkAnalysis, FindingVerdictBatch, IndependentAudit, JobStatus,
    PageStatus, PreparedReportChunk, Requirement, SourceSpan, Synthesis)


@pytest.fixture
def ledger(tmp_path):
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "The bidder must submit a declaration.")
    inventory = create_source_inventory(doc, doc.tobytes(), tmp_path)
    ledger = FindingLedger(tmp_path, inventory)
    token = active_ledger.set(ledger)
    try:
        yield ledger, doc
    finally:
        active_ledger.reset(token)
        doc.close()


def records(count):
    return [{"id": f"R{i:02d}", "category": "document", "obligation": f"Submit item {i}.",
             "mandatory_status": "mandatory", "source_spans": [
                 {"page_number": 1, "quote": "The bidder must submit a declaration.",
                  "source_kind": "text"}]} for i in range(count)]


def status():
    return JobStatus(job_id="test", status="processing", stage="test", original_filename="x",
        created_at="", updated_at="", page_count=1,
        pages=[PageStatus(page_number=1, state="readable", primary_read_state="readable",
                          primary_analyzed=True)])


PAGES = {1: {"page_number": 1, "state": "readable",
             "text_layer": "The bidder must submit a declaration.", "text_layer_present": True}}


class ReportClient:
    model = "gemma-4-26b-a4b"
    def __init__(self):
        self.calls = []
        self.fail = None

    async def tokenize(self, messages):
        return 100, 16384

    async def chat_json(self, name, schema, messages, max_tokens):
        prompt = messages[1]["content"]
        findings = json.loads(prompt.split("Your analyzed findings:\n", 1)[1])
        ids = [r["id"] for r in findings]
        self.calls.append(ids)
        if self.fail in ids:
            raise LLMThingError("TEMPORARY_FAILURE", "try again")
        match = re.search(r"Prepare the (requirements|qualification) report content for source chunk ([\w-]+)", prompt)
        return schema(report_type=match[1], chunk_id=match[2], pages_covered=[1],
            executive_summary="Summary", sections=[{"section_id": "model-section",
                "heading": "Findings", "narrative": "Source findings.", "pages_covered": [1],
                "finding_ids": []}], record_ids_accounted_for=[])


def test_report_with_unresolved_questions_cannot_complete(ledger):
    class UnresolvedClient(ReportClient):
        async def chat_json(self, *args, **kwargs):
            result = await super().chat_json(*args, **kwargs)
            return result.model_copy(update={"unresolved_questions": ["Check the deadline."]})

    current = status()
    findings = records(1)
    prepared = asyncio.run(pipeline._prepare_model_reports(
        UnresolvedClient(), PAGES, findings, [], 16384, 16384, current, []))
    assert not current.requirements_report_prepared
    assert prepared["requirements"][0]["record_ids_accounted_for"] == ["R00"]
    assert prepared["requirements"][0]["unresolved_questions"]


def test_invalid_finding_does_not_block_valid_report_preparation(ledger):
    findings = records(2)
    findings[1] = {**findings[1], "validation_issues": ["Unsupported quotation."]}
    current, issues = status(), []
    prepared = asyncio.run(pipeline._prepare_model_reports(
        ReportClient(), PAGES, findings, [], 16384, 16384, current, issues))
    assert current.requirements_report_prepared
    assert not issues
    assert {i for c in prepared["requirements"] for i in c["record_ids_accounted_for"]} == {"R00"}


def test_empty_independent_discovery_requires_source_evidence(ledger):
    class EmptyDiscoveryClient:
        model = "lightonocr-3-4b"

        async def tokenize(self, messages):
            return 100, 16384

        async def chat_json(self, name, schema, messages, max_tokens):
            return schema(pages_covered=[1], no_findings_reason="Background only.",
                          no_findings_evidence=self.evidence)

    client = EmptyDiscoveryClient()
    client.evidence = None
    with pytest.raises(LLMThingError):
        asyncio.run(pipeline._bounded_discover(client, list(PAGES.values()), 16384, 2048, 1, 1))
    client.evidence = {"page_number": 1, "quote": "The bidder must submit a declaration.",
                       "source_kind": "text"}
    result = asyncio.run(pipeline._bounded_discover(client, list(PAGES.values()), 16384, 2048, 1, 1))
    assert result.no_findings_evidence.quote == client.evidence["quote"]


def test_report_batches_failure_retry_and_revision(ledger):
    client = ReportClient()
    findings = records(18)
    client.fail = "R07"
    first_status = status()
    first = asyncio.run(pipeline._prepare_model_reports(client, PAGES, findings, [], 16384, 16384, first_status, []))
    assert not first_status.requirements_report_prepared
    assert {i for c in first["requirements"] for i in c["record_ids_accounted_for"]} == {r["id"] for r in findings}
    assert len(client.calls) >= 4
    client.calls.clear()
    client.fail = None
    second_status = status()
    asyncio.run(pipeline._prepare_model_reports(client, PAGES, findings, [], 16384, 16384, second_status, []))
    assert second_status.requirements_report_prepared
    assert client.calls == [[f"R{i:02d}" for i in range(6, 12)]]
    client.calls.clear()
    findings[7] = {**findings[7], "obligation": "Corrected obligation."}
    asyncio.run(pipeline._prepare_model_reports(client, PAGES, findings, [], 16384, 16384, status(), []))
    assert client.calls == [[f"R{i:02d}" for i in range(6, 12)]]


class RelationshipClient:
    model = "lightonocr-3-4b"
    def __init__(self):
        self.calls = []
        self.fail = True

    async def tokenize(self, messages):
        return 100, 16384

    async def chat_json(self, name, schema, messages, max_tokens):
        import ast
        prompt = messages[1]["content"]
        pairs = ast.literal_eval(prompt.split("Candidate pairs: ", 1)[1].split("\n", 1)[0])
        findings = json.loads(prompt.split("Candidate records:\n", 1)[1])
        self.calls.append(pairs)
        if self.fail and any("R07" in pair for pair in pairs):
            raise LLMThingError("TEMPORARY_FAILURE", "failed group")
        return schema(requirement_ids_accounted_for=[r["id"] for r in findings],
            qualification_ids_accounted_for=[], tender_metadata={},
            decisions=[{"source_id": a, "target_id": b, "verdict": "unrelated",
                        "explanation": "Reviewed."} for a, b in pairs if len([a, b]) == 2])


def test_large_relationship_set_failure_and_recovery(ledger):
    client, findings = RelationshipClient(), records(120)
    result, issues = asyncio.run(pipeline._synthesize(client, findings, [], PAGES, 16384))
    assert issues and len(result["relationship_decisions"]) > 100
    assert max(len(pairs) for pairs in client.calls) <= 4
    failed_calls = [p for p in client.calls if any("R07" in pair for pair in p)]
    client.calls.clear()
    client.fail = False
    result, issues = asyncio.run(pipeline._synthesize(client, findings, [], PAGES, 16384))
    assert not issues and client.calls == failed_calls
    assert len(findings) == 120


class ReviewClient:
    model = "lightonocr-3-4b"
    def __init__(self):
        self.calls = []
        self.fail = True

    async def tokenize(self, messages):
        return 100, 16384

    async def chat_json(self, name, schema, messages, max_tokens):
        prompt = messages[1]["content"][0]["text"]
        batch = json.loads(prompt.split("Primary records to review:\n", 1)[1].split(
            "\n\nCompleted Requirements and Qualification Report content:", 1)[0])
        ids = [r["id"] for r in batch]
        self.calls.append(ids)
        if self.fail and "R07" in ids:
            raise LLMThingError("LLMTHING_OUTPUT_TRUNCATED", "length")
        return schema(pages_reviewed=[1], reviewed_primary_records=[
            {"primary_record_id": i, "verdict": "supported", "explanation": "Supported.",
             "source_spans": PAGES[1].get("source_spans") or [
                 {"page_number": 1, "quote": "The bidder must submit a declaration.", "source_kind": "text"}]}
            for i in ids])


def test_review_partial_truncation_and_split_lineage(ledger):
    _, doc = ledger
    client = ReviewClient()
    first = asyncio.run(pipeline._audit_page(client, doc, PAGES[1], 1, 6000, 16384, records(12), []))
    assert first.incomplete_units
    assert {r.primary_record_id for r in first.reviewed_primary_records} == {r["id"] for r in records(12)} - {"R07"}
    units = WorkStore(ledger[0].directory / "work-units").units()
    assert any(u["status"] == "split" for u in units)
    assert any(u["status"] == "complete" and u["parent_ids"] for u in units)


def test_discovery_survives_finding_review_failure(ledger):
    book, doc = ledger
    req = Requirement(local_id="a", category="document", title="Declaration",
        obligation="Submit declaration.", mandatory_status="mandatory",
        source_spans=[SourceSpan(page_number=1, quote=PAGES[1]["text_layer"], source_kind="text")])
    class Client(ReviewClient):
        async def chat_json(self, name, schema, messages, max_tokens):
            if name == "tender_chunk_analysis":
                return ChunkAnalysis(pages_covered=[1], requirements=[req])
            raise LLMThingError("TEMPORARY_FAILURE", "review failed")
    client = Client()
    analyses, _, _ = asyncio.run(pipeline._analyze_chunk(client, [PAGES[1]], 6000, 1,
                                                         context_length=16384))
    assert analyses[0][0].requirements
    audit = asyncio.run(pipeline._audit_page(client, doc, PAGES[1], 1, 6000, 16384, records(1), []))
    assert audit.incomplete_units
    fid = book.observation_id("requirement", "independent_review", req.model_dump(mode="json"))
    assert book.get(fid)


def test_large_page_discovery_is_bounded_instead_of_over_budget(ledger):
    quote = "The bidder must submit a declaration."
    page = {"page_number": 1, "state": "readable",
            "text_layer": quote + " Background material." * 500,
            "text_layer_present": True}
    class Client:
        model = "lightonocr-3-4b"
        async def tokenize(self, messages):
            return 500, 16384
        async def chat_json(self, name, schema, messages, max_tokens):
            assert max_tokens == 4096
            return schema(
                pages_covered=[1], no_findings_reason="Background material only.",
                no_findings_evidence={"page_number": 1, "quote": quote, "source_kind": "text"},
            )
    result = asyncio.run(pipeline._bounded_discover(
        Client(), [page], 16384, 4096, 1, 1))
    assert result.no_findings_evidence.quote == quote


def test_finding_review_uses_compact_verdict_schema(ledger):
    _, doc = ledger
    class Client(ReviewClient):
        def __init__(self):
            super().__init__()
            self.fail = False
            self.schemas = []
        async def chat_json(self, name, schema, messages, max_tokens):
            self.schemas.append(schema)
            return await super().chat_json(name, schema, messages, max_tokens)
    client = Client()
    audit = asyncio.run(pipeline._audit_page(
        client, doc, PAGES[1], 1, 6000, 16384, records(1), []))
    assert len(audit.reviewed_primary_records) == 1
    assert client.schemas and all(s.__name__ == "FindingVerdictBatch" for s in client.schemas)
    properties = client.schemas[0].model_json_schema()["properties"]
    assert "reviewed_primary_records" in properties
    assert "requirement_corrections" in properties
    assert "findings" not in properties
    assert "unreadable_regions" not in properties


def test_review_payload_disables_thinking_for_structured_verdicts():
    captured = []
    def handler(request):
        payload = json.loads(request.content)
        captured.append(payload)
        name = payload["response_format"]["json_schema"]["name"]
        content = (
            '{"pages_reviewed":[1],"reviewed_primary_records":[]}'
            if name == "tender_independent_page_audit" else
            '{"report_type":"requirements","chunk_id":"c1","pages_covered":[1],'
            '"executive_summary":"Summary.","sections":[{"section_id":"s1",'
            '"heading":"Findings","narrative":"Finding.","pages_covered":[1],'
            '"finding_ids":[]}],"record_ids_accounted_for":[],"unresolved_questions":[]}'
        )
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
            "message": {"content": content}}]})
    async def run():
        config = replace(settings, llm_base_url="https://llmthing.test/v1",
                         llm_api_key="test", llm_think=True)
        client = LLMThingClient(config, transport=httpx.MockTransport(handler))
        try:
            await client.chat_json("tender_independent_page_audit", FindingVerdictBatch,
                                   [{"role": "user", "content": "review"}], 4096)
            await client.chat_json("tender_report_preparation", PreparedReportChunk,
                                   [{"role": "user", "content": "prepare"}], 4096)
        finally:
            await client.close()
    asyncio.run(run())
    assert len(captured) == 2
    for payload in captured:
        assert payload["think"] is False
        assert payload["reasoning_effort"] == "none"
        assert payload["chat_template_kwargs"] == {"enable_thinking": False}


class Tiny(BaseModel):
    values: list[str]


def tiny_build(part):
    return "tiny", Tiny, [{"role": "user", "content": json.dumps(part)}], {}, part


def tiny_validate(result, part):
    if result.values != part:
        raise LLMThingError("WORK_RESPONSE_MISMATCH", "missing values")


def test_interruption_reuses_completed_and_running_unit_retries(tmp_path):
    store = WorkStore(tmp_path)
    class Client:
        calls = []
        interrupt = True
        async def tokenize(self, messages):
            return 10, 8192
        async def chat_json(self, name, schema, messages, max_tokens):
            part = json.loads(messages[0]["content"])
            self.calls.append(part)
            if self.interrupt and part == ["b"]:
                raise RuntimeError("interrupted")
            return Tiny(values=part)
    client = Client()
    with pytest.raises(RuntimeError):
        asyncio.run(run_partitioned(client, "tiny", ["a", "b"], 8192, 2000,
            tiny_build, tiny_validate, batch_size=1, store=store))
    client.interrupt = False
    result = asyncio.run(run_partitioned(client, "tiny", ["a", "b"], 8192, 2000,
        tiny_build, tiny_validate, batch_size=1, store=store))
    assert len(result.successes) == 2 and client.calls == [["a"], ["b"], ["b"]]
    assert sorted(u["attempt_count"] for u in store.units()) == [1, 2]


@pytest.mark.parametrize("code", ["LLMTHING_EMPTY_COMPLETION", "LLMTHING_SCHEMA_VALIDATION_FAILED"])
def test_invalid_responses_split_without_losing_successes(tmp_path, code):
    class Client:
        async def tokenize(self, messages):
            return 10, 8192
        async def chat_json(self, name, schema, messages, max_tokens):
            part = json.loads(messages[0]["content"])
            if len(part) > 1:
                raise LLMThingError(code, "invalid")
            return Tiny(values=part)
    store = WorkStore(tmp_path)
    result = asyncio.run(run_partitioned(Client(), "tiny", ["a", "b"], 8192, 2000,
        tiny_build, tiny_validate, store=store))
    assert len(result.successes) == 2 and not result.failures
    assert any(u["status"] == "split" for u in store.units())


def test_http_200_length_is_truncation():
    async def run():
        config = replace(settings, llm_base_url="https://llmthing.test/v1", llm_api_key="test")
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json={
            "choices": [{"finish_reason": "length", "message": {"content": '{"values":'}}]}))
        client = LLMThingClient(config, transport=transport)
        try:
            with pytest.raises(LLMThingError) as error:
                await client.chat_json("tiny", Tiny, [], 1000)
            assert error.value.code == "LLMTHING_OUTPUT_TRUNCATED"
        finally:
            await client.close()
    asyncio.run(run())


def test_budget_blocks_oversized_singleton_without_repeating(tmp_path):
    class Client:
        calls = 0
        async def tokenize(self, messages):
            return 8000, 8192
        async def chat_json(self, *args, **kwargs):
            self.calls += 1
            return Tiny(values=["a"])
    client, store = Client(), WorkStore(tmp_path)
    for _ in range(2):
        result = asyncio.run(run_partitioned(client, "tiny", ["a"], 8192, 2000,
            tiny_build, tiny_validate, store=store))
        assert result.failures
    assert client.calls == 0


def test_report_review_partial_failure_reuses_successful_sections(ledger):
    _, doc = ledger
    findings = records(12)
    prepared = asyncio.run(pipeline._prepare_model_reports(
        ReportClient(), PAGES, findings, [], 16384, 16384, status(), []))["requirements"]
    class Client:
        model = "lightonocr-3-4b"
        fail = True
        def __init__(self):
            self.calls = []
        async def tokenize(self, messages):
            return 100, 16384
        async def chat_json(self, name, schema, messages, max_tokens):
            prompt = messages[1]["content"][0]["text"]
            report = json.loads(prompt.split(
                "Completed Requirements and Qualification Report content:\n", 1)[1])[0]
            ids = report["sections"][0]["finding_ids"]
            self.calls.append(ids)
            if self.fail and "R07" in ids:
                raise LLMThingError("LLMTHING_OUTPUT_TRUNCATED" if len(ids) > 1 else "TEMPORARY_FAILURE",
                                    "review failed")
            return schema(pages_reviewed=[1], reviewed_report_content=[{
                "report_type": report["report_type"], "chunk_id": report["chunk_id"], "page_number": 1,
                "reviewed_section_ids": [report["sections"][0]["section_id"]],
                "verdict": "supported", "explanation": "Supported."}])
    client = Client()
    reviews, failures = asyncio.run(pipeline._review_reports(
        client, doc, PAGES, 1, 6000, 16384, prepared, findings))
    assert failures and len(reviews) == 1
    client.calls.clear()
    client.fail = False
    reviews, failures = asyncio.run(pipeline._review_reports(
        client, doc, PAGES, 1, 6000, 16384, prepared, findings))
    assert not failures and len(reviews) >= 2
    assert client.calls == [["R07"]]


def test_correction_requires_separate_source_review(ledger):
    _, doc = ledger
    req = Requirement(local_id="a", category="document", title="Declaration",
        obligation="Submit declaration.", mandatory_status="mandatory",
        source_spans=[SourceSpan(page_number=1, quote=PAGES[1]["text_layer"], source_kind="text")])
    primary = [{**req.model_dump(mode="json"), "id": "RP1"}]
    class Client:
        def __init__(self):
            self.operations = []
        async def tokenize(self, messages):
            return 100, 16384
        async def chat_json(self, name, schema, messages, max_tokens):
            prompt = messages[1]["content"][0]["text"]
            correction = prompt.startswith("Independently verify")
            self.operations.append(correction)
            fields = {"pages_reviewed": [1], "reviewed_primary_records": [{
                "primary_record_id": "RP1", "verdict": "supported", "explanation": "Source supports it.",
                "source_spans": [req.source_spans[0]]}]}
            if not correction:
                fields["requirement_corrections"] = [{
                    "record_id": "RP1", "rationale": "Clarify wording.", "corrected_record": req}]
            return schema(**fields)
    client = Client()
    result = asyncio.run(pipeline._audit_page(client, doc, PAGES[1], 1, 6000, 16384, primary, []))
    assert client.operations == [False, True]
    assert len(result.requirement_corrections) == 1 and not result.incomplete_units


def test_both_pdfs_must_verify_before_publication(tmp_path, monkeypatch):
    from backend.app import reports
    def write_report(path, kind, *args):
        if kind == "requirements":
            doc = pymupdf.open()
            doc.new_page()
            doc.save(path)
            doc.close()
        else:
            path.write_bytes(b"not a PDF")
    monkeypatch.setattr(reports, "write_report", write_report)
    with pytest.raises(reports.ReportGenerationError):
        reports.write_both_reports(tmp_path, {}, {"status": "complete"}, [], [], [], [],
                                  {"requirements": [], "qualification": []})
