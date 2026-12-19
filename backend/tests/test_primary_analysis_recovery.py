import asyncio
import json
from dataclasses import replace

import httpx

from backend.app import pipeline
from backend.app.llmthing import LLMThingClient, LLMThingError, settings
from backend.app.models import (
    ChunkAnalysis, JobStatus, ModelRunStatus, PageStatus, PrimaryChunkAnalysis, SourceSpan,
)


def test_primary_payload_and_reasoning_metrics_are_scoped():
    captured = []

    def handler(request):
        payload = json.loads(request.content)
        captured.append(payload)
        return httpx.Response(200, json={
            "choices": [{"finish_reason": "stop", "message": {
                "content": '{"pages_covered":[1]}'}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 12,
                      "completion_tokens_details": {"reasoning_tokens": 7}},
        })

    async def run():
        config = replace(settings, llm_base_url="https://llmthing.test/v1",
                         llm_api_key="test", llm_think=True)
        client = LLMThingClient(config, transport=httpx.MockTransport(handler))
        try:
            with client.primary_analysis_context("1.s1", [{"page_number": 1}], 6000):
                await client.chat_json("primary_tender_chunk_analysis", PrimaryChunkAnalysis,
                                       [{"role": "user", "content": "source"}], 6000)
            await client.chat_json("tender_chunk_analysis", ChunkAnalysis,
                                   [{"role": "user", "content": "source"}], 6000)
            return client.request_metrics
        finally:
            await client.close()

    metrics = asyncio.run(run())
    assert captured[0]["think"] is False
    assert captured[0]["reasoning_effort"] == "none"
    assert captured[0]["chat_template_kwargs"] == {"enable_thinking": False}
    assert captured[1]["think"] is True
    assert "reasoning_effort" not in captured[1]
    # A provider can accept the flag and still emit reasoning.
    assert metrics[0]["primary_analysis"]["thinking_observed"] is True
    assert metrics[0]["usage"]["reasoning_tokens"] == 7


def test_repeated_truncation_shrinks_only_failed_segment(monkeypatch):
    calls, events = [], []

    class Client:
        async def chat_json(self, _name, _schema, messages, max_tokens):
            import re
            source = json.loads(messages[1]["content"].split("Source: ", 1)[1])
            page = source[0]
            size = len(page.get("source_excerpt", pipeline._primary_source_material(page)))
            calls.append((page.get("source_start"), size))
            if size > 350:
                raise LLMThingError("LLMTHING_OUTPUT_TRUNCATED", "length")
            return PrimaryChunkAnalysis(pages_covered=[1])

    results, _, failed = asyncio.run(pipeline._analyze_chunk(
        Client(), [{"page_number": 1, "transcription": "a" * 1300}], 6000, 1,
        primary=True, on_primary_event=lambda *args: events.append(args),
    ))
    assert not failed and len(results) > 1
    assert any(e[2] == "truncated" for e in events)
    assert all(len(pages) == 1 for _, pages in results)
    assert calls[-1][1] <= 350
    assert len({start for start, size in calls if size <= 350}) == len(results)


def test_empty_requires_grounded_evidence_and_full_coverage(monkeypatch):
    async def pack(_client, pages, _context):
        return [pages], []

    monkeypatch.setattr(pipeline, "_pack_analysis_chunks", pack)
    monkeypatch.setattr(pipeline, "save_status", lambda *_: None)
    status = JobStatus(job_id="test", status="processing", stage="analysis",
                       original_filename="x", created_at="", updated_at="", page_count=1,
                       pages=[PageStatus(page_number=1, state="readable")],
                       model_runs=[ModelRunStatus(role="primary_reader", model_id="primary")])
    pages = {1: {"page_number": 1, "transcription": "Authority background."}}

    class Client:
        def __init__(self, evidence):
            self.evidence = evidence

        async def chat_json(self, *_args, **_kwargs):
            return PrimaryChunkAnalysis(
                pages_covered=[1], no_findings_reason="Authority background.",
                no_findings_evidence=self.evidence,
            )

    def run(evidence):
        return asyncio.run(pipeline._analyze_document_pages(
            Client(evidence), pages, 8192, 6000, status, "primary_reader", "primary", pages, []
        ))

    run(None)
    assert status.primary_analysis_progress.rejected_segments == 1
    assert not status.pages[0].primary_analyzed
    run(SourceSpan(page_number=1, quote="Authority background.", source_kind="text"))
    assert status.primary_analysis_progress.confirmed_empty_segments == 1
    assert status.primary_analysis_progress.fully_analyzed_pages == 1
    assert status.pages[0].primary_analyzed

def test_primary_source_material_excludes_reading_metadata():
    page = {
        "page_number": 1,
        "state": "partially_readable",
        "text_layer": "Full tender source text.",
        "transcription": "",
        "unreadable_regions": ["The full-page structured response was truncated; regional reads will be attempted."],
    }
    prompt = pipeline._primary_analysis_messages([page], 1, 1)[1]["content"]
    assert "Full tender source text." in prompt
    assert "regional reads will be attempted" not in prompt
    assert "unreadable_regions" not in prompt
    assert "partially_readable" not in prompt
    assert "unreadable_regions" not in pipeline._primary_source_material(page)


def test_overlap_packing_warning_does_not_mark_covered_pages_incomplete(monkeypatch):
    async def pack(_client, pages, _context):
        return [list(pages)], [
            "Page 2 could not include adjacent-page overlap within the primary output budget."
        ]

    monkeypatch.setattr(pipeline, "_pack_analysis_chunks", pack)
    monkeypatch.setattr(pipeline, "_primary_analysis_messages", lambda pages, *_: pages)
    monkeypatch.setattr(pipeline, "save_status", lambda *_: None)
    status = JobStatus(
        job_id="test", status="processing", stage="analysis",
        original_filename="x", created_at="", updated_at="", page_count=2,
        pages=[PageStatus(page_number=1, state="readable"),
               PageStatus(page_number=2, state="readable")],
        model_runs=[ModelRunStatus(role="primary_reader", model_id="primary")],
    )

    class Client:
        async def chat_json(self, *_args, **_kwargs):
            return PrimaryChunkAnalysis(
                pages_covered=[1, 2],
                no_findings_reason="Authority background.",
                no_findings_evidence=SourceSpan(
                    page_number=1, quote="Authority background.", source_kind="text"
                ),
            )

    pages = {
        1: {"page_number": 1, "transcription": "Authority background."},
        2: {"page_number": 2, "transcription": "More authority background."},
    }
    issues = []
    _, _, incomplete, _ = asyncio.run(pipeline._analyze_document_pages(
        Client(), pages, 8192, 6000, status, "primary_reader", "primary", pages, issues
    ))
    assert not incomplete
    assert status.pages[0].primary_analyzed and status.pages[1].primary_analyzed
    assert any("overlap" in issue for issue in issues)
