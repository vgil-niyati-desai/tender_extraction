import asyncio

from backend.app import pipeline
from backend.app.llmthing import LLMThingError
from backend.app.models import ChunkAnalysis, JobStatus, ModelRunStatus, PageStatus, Requirement, SourceSpan


def test_primary_chunks_respect_output_budget_and_cover_pages():
    pages = [{"page_number": n, "transcription": "x" * size}
             for n, size in enumerate([900, 900, 900, 900, 900], 1)]
    chunks, issues = pipeline._primary_output_chunks([pages], 3000)
    assert len(chunks) > 1
    assert {p["page_number"] for chunk in chunks for p in chunk} == set(range(1, 6))
    assert all(sum(pipeline._primary_page_output_weight(p) for p in chunk) <= 2090
               for chunk in chunks)
    assert all(len(chunk) < len(pages) for chunk in chunks)


def test_truncated_chunk_retries_only_its_subchunks(monkeypatch):
    calls = []
    monkeypatch.setattr(pipeline, "_primary_analysis_messages", lambda pages, *_: pages)

    class Client:
        async def chat_json(self, _name, _schema, pages, max_tokens):
            numbers = [p["page_number"] for p in pages]
            calls.append(numbers)
            if len(numbers) > 2:
                raise LLMThingError("LLMTHING_OUTPUT_TRUNCATED", "truncated")
            return ChunkAnalysis(pages_covered=numbers)

    pages = [{"page_number": n, "transcription": "x" * 500} for n in range(1, 5)]
    results, issues, failed = asyncio.run(
        pipeline._analyze_chunk(Client(), pages, 3000, 1, primary=True)
    )
    assert calls[0] == [1, 2, 3, 4]
    assert all(len(call) < 4 for call in calls[1:])
    assert any(len(call) == 2 for call in calls[1:])
    assert set().union(*(covered for _, covered in results)) == {1, 2, 3, 4}
    assert not failed
    assert any("truncated" in issue for issue in issues)


def test_primary_rejects_findings_outside_confirmed_chunk(monkeypatch):
    async def pack(*_args):
        return [[{"page_number": 1}]], []

    def requirement(page):
        return Requirement(local_id=str(page), category="document", title="Accounts",
                           obligation="Submit accounts", mandatory_status="mandatory",
                           source_spans=[SourceSpan(page_number=page, quote="Submit accounts",
                                                    source_kind="text")])

    async def analyze(*_args, **_kwargs):
        return [(ChunkAnalysis(pages_covered=[1], requirements=[requirement(1), requirement(2)]),
                 {1})], [], set()

    monkeypatch.setattr(pipeline, "_pack_analysis_chunks", pack)
    monkeypatch.setattr(pipeline, "_analyze_chunk", analyze)
    monkeypatch.setattr(pipeline, "_update_model_run", lambda *_a, **_k: None)
    monkeypatch.setattr(pipeline, "_page_status", lambda *_a, **_k: None)
    pages = {1: {"page_number": 1, "transcription": "Submit accounts"}}
    issues = []
    records, _, incomplete, _ = asyncio.run(pipeline._analyze_document_pages(
        None, pages, 4096, 3000, None, "primary_reader", "primary", pages, issues
    ))
    assert incomplete
    assert len(records) == 1
    assert records[0]["source_spans"][0]["page_number"] == 1
    assert not records[0]["validation_issues"]
    assert any("outside its confirmed source coverage" in issue for issue in issues)


def test_large_page_reports_validated_segments_before_page_completion(monkeypatch):
    async def pack(_client, pages, _context):
        return [pages], []

    status = JobStatus(
        job_id="test", status="processing", stage="primary_reader_analyzing",
        original_filename="test.pdf", created_at="", updated_at="", page_count=1,
        pages=[PageStatus(page_number=1, state="readable")],
        model_runs=[ModelRunStatus(role="primary_reader", model_id="primary")],
    )
    monkeypatch.setattr(pipeline, "save_status", lambda _status: None)
    monkeypatch.setattr(pipeline, "_pack_analysis_chunks", pack)
    monkeypatch.setattr(pipeline, "_primary_analysis_messages", lambda pages, *_: pages)
    seen = []

    class Client:
        async def chat_json(self, _name, _schema, pages, max_tokens):
            seen.append((status.primary_analysis_chunks_completed, status.pages[0].primary_analyzed))
            assert "segment_number" in pages[0]
            item = Requirement(
                local_id="1", category="document", title="Accounts",
                obligation="Submit accounts", mandatory_status="mandatory",
                source_spans=[SourceSpan(page_number=1, quote="Submit accounts", source_kind="text")],
            )
            return ChunkAnalysis(pages_covered=[1], requirements=[item])

    pages = {1: {"page_number": 1, "transcription": "Submit accounts. " * 400}}
    records, _, incomplete, _ = asyncio.run(pipeline._analyze_document_pages(
        Client(), pages, 8192, 6000, status, "primary_reader", "primary", pages, []
    ))
    assert len(seen) > 1
    assert seen[0] == (0, False)
    assert seen[-1][0] > 0
    assert not any(page_done for _, page_done in seen)
    assert status.pages[0].primary_analyzed
    assert status.primary_analysis_chunks_completed == len(seen)
    assert len(records) == 1
    assert not incomplete
