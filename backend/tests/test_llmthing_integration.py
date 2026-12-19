from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pymupdf
import pytest
from pydantic import BaseModel

from backend.app import llmthing, pipeline, storage
from backend.app.llmthing import LLMThingClient, LLMThingError, user_message
from backend.app.models import (
    ChunkAnalysis,
    JobStatus,
    PageReading,
    PageStatus,
    PreparedReportChunk,
    QualificationCriterion,
    QualificationCorrection,
    ReportContentReview,
    ReportSection,
    Requirement,
    RequirementCorrection,
)
from backend.app.pdf_input import inspect_pdf, read_page
from backend.app.reports import ReportGenerationError
from backend.app.settings import PRIMARY_MODEL, REVIEWER_MODEL
from backend.app.validation import compare_independent_results, validate_item


def _client_settings(**changes: Any):
    values = {
        "llm_base_url": "https://llmthing.test/v1",
        "llm_api_key": "test-only-not-a-real-key",
        "llm_model": "test-model",
        "llm_timeout_seconds": 2,
        "llm_max_wait_seconds": 5,
        "llm_max_retries": 1,
    }
    values.update(changes)
    return replace(llmthing.settings, **values)


def _completion(value: Any, finish_reason: str = "stop") -> httpx.Response:
    content = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return httpx.Response(
        200,
        json={
            "choices": [
                {"finish_reason": finish_reason, "message": {"content": content}}
            ]
        },
    )


def _make_pdf(page_texts: list[str | None]) -> bytes:
    document = pymupdf.open()
    for text in page_texts:
        page = document.new_page()
        if text is not None:
            page.insert_text((72, 72), text)
        else:
            page.draw_rect(pymupdf.Rect(60, 60, 300, 150), color=(0, 0, 0))
    data = document.tobytes()
    document.close()
    return data


def test_digital_pdf_text_retains_original_page_identity():
    document, page_count = inspect_pdf(_make_pdf(["Digital tender clause."]), 10)
    try:
        page = read_page(document, 1)
        assert page_count == 1
        assert page.page_number == 1
        assert "Digital tender clause." in page.text_layer
        assert page.text_layer_present is True
        assert page.image_data_url.startswith("data:image/jpeg;base64,")
    finally:
        document.close()


def test_region_prompt_maps_original_page_and_does_not_repeat_full_text_layer():
    prompt = pipeline._page_prompt(
        3,
        99,
        "large PDF text layer that should not be repeated",
        "upper page band",
    )

    assert "original PDF page 3 of 99" in prompt
    assert "upper page band" in prompt
    assert "large PDF text layer" not in prompt
    assert "crop intentionally excludes the rest of the page" in prompt


def test_page_reads_use_bounded_concurrency_and_preserve_page_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    settings = replace(
        pipeline.settings,
        job_root=tmp_path,
        llm_max_concurrent_requests=2,
    )
    monkeypatch.setattr(storage, "settings", settings)
    monkeypatch.setattr(pipeline, "settings", settings)
    status, _ = storage.create_job(
        "mock-tender.pdf", 4, PRIMARY_MODEL, REVIEWER_MODEL
    )
    active = 0
    peak_active = 0

    async def fake_read_page(
        client: Any,
        document: Any,
        page_number: int,
        page_count: int,
        max_tokens: int,
    ) -> dict[str, Any]:
        nonlocal active, peak_active
        active += 1
        peak_active = max(peak_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        return {
            "page_number": page_number,
            "state": "readable",
            "notes": [],
            "unreadable_regions": [],
            "tile_failures": [],
        }

    monkeypatch.setattr(pipeline, "_read_page", fake_read_page)

    records = asyncio.run(
        pipeline._read_document_pages(
            None,
            None,
            status.job_id,
            4,
            1024,
            status,
            "primary_reader",
            [],
        )
    )

    assert peak_active == 2
    assert sorted(records) == [1, 2, 3, 4]
    assert [records[number]["page_number"] for number in range(1, 5)] == [
        1,
        2,
        3,
        4,
    ]


def test_image_page_is_sent_as_vision_input_and_typed_reading_is_preserved():
    captured: dict[str, Any] = {}
    reading = {
        "page_number": 1,
        "state": "readable",
        "transcription": "The bidder must submit the signed form.",
        "tables": [],
        "forms_and_annexures": [],
        "clauses": [],
        "unreadable_regions": [],
        "notes": [],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured["request"] = payload
        return _completion(reading)

    async def run():
        client = LLMThingClient(
            _client_settings(),
            transport=httpx.MockTransport(handler),
        )
        document, _ = inspect_pdf(_make_pdf([None]), 10)
        try:
            record = await pipeline._read_page(client, document, 1, 1, 512)
            return record
        finally:
            document.close()
            await client.close()

    record = asyncio.run(run())
    message = captured["request"]["messages"][1]
    assert message["content"][1]["type"] == "image_url"
    assert message["content"][1]["image_url"]["url"].startswith(
        "data:image/jpeg;base64,"
    )
    assert record["page_number"] == 1
    assert record["text_layer"] == ""
    assert record["text_layer_present"] is False
    assert record["transcription"] == reading["transcription"]


@pytest.mark.parametrize(
    ("fail_deep_region", "expected_state"),
    [(False, "readable"), (True, "partially_readable")],
)
def test_truncated_regions_are_recursively_split_without_losing_page_identity(
    fail_deep_region: bool,
    expected_state: str,
    monkeypatch: pytest.MonkeyPatch,
):
    regions: list[str | None] = []

    async def read_image(
        client: Any,
        page: Any,
        page_number: int,
        page_count: int,
        text_layer: str,
        max_tokens: int,
        region: str | None = None,
        image_override: str | None = None,
        initial_image: str | None = None,
    ) -> PageReading:
        regions.append(region)
        if region is None or region == "upper page band" or (
            fail_deep_region
            and region
            in {
                "upper page band/upper band",
                "upper page band/upper band/upper band",
            }
        ):
            raise LLMThingError(
                "LLMTHING_OUTPUT_TRUNCATED", "Mock response reached max_tokens."
            )
        if (
            fail_deep_region
            and region
            == "upper page band/upper band/upper band/upper band"
        ):
            raise LLMThingError(
                "LLMTHING_OUTPUT_TRUNCATED", "Mock leaf response reached max_tokens."
            )
        return PageReading(
            page_number=page_number,
            state="readable",
            transcription=f"Regional result for {region}.",
        )

    async def run():
        document, _ = inspect_pdf(_make_pdf([None]), 10)
        try:
            return await pipeline._read_page(None, document, 1, 1, 6000)
        finally:
            document.close()

    monkeypatch.setattr(pipeline, "_read_image", read_image)
    record = asyncio.run(run())
    assert record["state"] == expected_state
    assert any("/upper band" in region for region in regions if region)
    assert len(record["tile_readings"]) == (4 if fail_deep_region else 3)
    assert {
        tile["page_number"] for tile in record["tile_readings"]
    } == {1}
    if not fail_deep_region:
        assert not record["unreadable_regions"]
        assert not record["tile_failures"]
    else:
        assert record["unreadable_regions"]
        assert len(record["tile_failures"]) == 1
        assert record["state"] == "partially_readable"


def test_single_page_analysis_truncation_recursively_splits_with_original_page_mapping():
    class TruncatingClient:
        def __init__(self):
            self.calls = 0

        async def chat_json(self, *args, **kwargs):
            self.calls += 1
            if self.calls <= 2:
                raise LLMThingError(
                    "LLMTHING_OUTPUT_TRUNCATED", "Mock response reached max_tokens."
                )
            return ChunkAnalysis(pages_covered=[7])

    async def run():
        client = TruncatingClient()
        analyses, issues, failed_pages = await pipeline._analyze_chunk(
            client,
            [
                {
                    "page_number": 7,
                    "state": "readable",
                    "transcription": "tender text " * 1200,
                    "text_layer": "",
                    "supplemental_transcription": "",
                    "tables": [],
                    "forms_and_annexures": [],
                    "clauses": [],
                    "unreadable_regions": [],
                }
            ],
            6000,
            1,
        )
        return client.calls, analyses, issues, failed_pages

    calls, analyses, issues, failed_pages = asyncio.run(run())
    assert calls > 3
    assert analyses
    assert all(pages == {7} for _, pages in analyses)
    assert failed_pages == set()
    assert any("overlapping content segments" in issue for issue in issues)


def test_empty_page_reading_is_not_silently_marked_readable():
    async def run():
        client = LLMThingClient(
            _client_settings(),
            transport=httpx.MockTransport(
                lambda _: _completion(
                    PageReading(
                        page_number=1,
                        state="readable",
                        transcription="",
                    ).model_dump(mode="json")
                )
            ),
        )
        document, _ = inspect_pdf(_make_pdf([None]), 10)
        try:
            result = await pipeline._read_image(
                client,
                document.load_page(0),
                1,
                1,
                "",
                512,
                initial_image=read_page(document, 1).image_data_url,
            )
            return result
        finally:
            document.close()
            await client.close()

    result = asyncio.run(run())
    assert result.state == "partially_readable"
    assert result.notes


def test_image_size_error_retries_with_smaller_render():
    captured_images: list[str] = []
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        payload = json.loads(request.content)
        image = payload["messages"][1]["content"][1]["image_url"]["url"]
        captured_images.append(image)
        if calls == 1:
            return httpx.Response(
                400,
                json={
                    "error": {
                        "code": "image_too_large",
                        "message": "Test image exceeds the service limit.",
                    }
                },
            )
        return _completion(
            {
                "page_number": 1,
                "state": "readable",
                "transcription": "Page content.",
            }
        )

    async def run():
        client = LLMThingClient(
            _client_settings(),
            transport=httpx.MockTransport(handler),
        )
        document, _ = inspect_pdf(_make_pdf([None]), 10)
        try:
            return await pipeline._read_page(client, document, 1, 1, 512)
        finally:
            document.close()
            await client.close()

    record = asyncio.run(run())
    assert calls == 2
    assert len(captured_images[1]) < len(captured_images[0])
    assert record["state"] == "readable"


@pytest.mark.parametrize(
    ("finish_reason", "content", "expected_code"),
    [
        ("length", '{"value":"partial"}', "LLMTHING_OUTPUT_TRUNCATED"),
        ("stop", "not-json", "LLMTHING_SCHEMA_VALIDATION_FAILED"),
        ("stop", '{"unexpected":"field"}', "LLMTHING_SCHEMA_VALIDATION_FAILED"),
    ],
)
def test_structured_output_parser_rejects_truncated_and_invalid_responses(
    finish_reason: str, content: str, expected_code: str
):
    class ExampleResponse(BaseModel):
        value: str

    metrics: dict[str, Any] = {}

    async def run():
        client = LLMThingClient(
            _client_settings(),
            transport=httpx.MockTransport(
                lambda _: _completion(content, finish_reason)
            ),
        )
        try:
            with pytest.raises(LLMThingError) as failure:
                await client.chat_json(
                    "example",
                    ExampleResponse,
                    [{"role": "user", "content": "Extract a value."}],
                    max_tokens=50,
                )
            assert failure.value.code == expected_code
            metrics.update(client.request_metrics[-1])
        finally:
            await client.close()

    asyncio.run(run())
    assert metrics["finish_reason"] == finish_reason
    if finish_reason == "length":
        assert metrics["error_code"] == "LLMTHING_OUTPUT_TRUNCATED"


def test_schema_response_parses_into_typed_model():
    class ExampleResponse(BaseModel):
        value: str

    async def run():
        client = LLMThingClient(
            _client_settings(),
            transport=httpx.MockTransport(
                lambda _: _completion({"value": "validated"})
            ),
        )
        try:
            parsed = await client.chat_json(
                "example",
                ExampleResponse,
                [{"role": "user", "content": "Extract a value."}],
                max_tokens=50,
            )
            assert isinstance(parsed, ExampleResponse)
            assert parsed.value == "validated"
        finally:
            await client.close()

    asyncio.run(run())


def test_cli_profile_token_is_never_read_and_app_key_file_is_used(tmp_path: Path):
    """The LLMThing CLI profile holds an admin token on these servers; only the dedicated app key is used."""
    profile_file = tmp_path / "config.toml"
    profile_file.write_text(
        '[profiles.prod]\nurl = "https://llmthing.test"\ntoken = "admin-token-must-not-be-used"\ndefault = "prod"\n',
        encoding="utf-8",
    )
    key_file = tmp_path / "llmthing.json"
    key_file.write_text(json.dumps({"base_url": "https://llmthing.test/v1", "api_key": "app-key-from-file", "app_id": "a"}))
    key_file.chmod(0o600)
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["authorization"] = request.headers.get("authorization", "")
        captured["user_agent"] = request.headers.get("user-agent", "")
        captured["url"] = str(request.url)
        return httpx.Response(200, json={"data": []})

    async def run():
        config = _client_settings(llm_api_key="", llm_base_url="", llm_config_file=key_file)
        client = LLMThingClient(config, transport=httpx.MockTransport(handler), model_name="test-model")
        try:
            assert client.auth_mode == "app_key_file"
            assert await client.models() == []
        finally:
            await client.close()

    asyncio.run(run())
    assert captured["authorization"] == "Bearer app-key-from-file"
    assert "admin-token-must-not-be-used" not in json.dumps(captured)
    assert captured["user_agent"].startswith("tender-extraction/")
    assert captured["url"] == "https://llmthing.test/v1/models"


def test_missing_app_key_fails_without_falling_back_to_cli_profile(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    (home / ".config" / "llmthing").mkdir(parents=True)
    (home / ".config" / "llmthing" / "config.toml").write_text(
        '[profiles.prod]\nurl = "https://llmthing.test"\ntoken = "admin-token-must-not-be-used"\n', encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    config = _client_settings(llm_api_key="", llm_base_url="", llm_config_file=tmp_path / "missing.json")
    with pytest.raises(LLMThingError) as failure:
        LLMThingClient(config, model_name="test-model")
    assert failure.value.code == "LLMTHING_NOT_CONFIGURED"
    assert "admin-token-must-not-be-used" not in str(failure.value)


@pytest.mark.parametrize(
    ("retry_status", "retry_code"),
    [(429, "app_concurrency_exceeded"), (503, "model_loading")],
)
def test_retryable_errors_retry_and_permanent_auth_errors_do_not(
    retry_status: int, retry_code: str
):
    attempts = {"retry": 0, "auth": 0}

    def retry_handler(_: httpx.Request) -> httpx.Response:
        attempts["retry"] += 1
        if attempts["retry"] == 1:
            return httpx.Response(
                retry_status,
                headers={"Retry-After": "0"},
                json={"error": {"code": retry_code, "message": "Temporarily unavailable."}},
            )
        return httpx.Response(200, json={"ready": True})

    def auth_handler(_: httpx.Request) -> httpx.Response:
        attempts["auth"] += 1
        return httpx.Response(
            401,
            json={"error": {"code": "invalid_api_key", "message": "Invalid key."}},
        )

    async def run():
        retry_client = LLMThingClient(
            _client_settings(),
            transport=httpx.MockTransport(retry_handler),
        )
        auth_client = LLMThingClient(
            _client_settings(),
            transport=httpx.MockTransport(auth_handler),
        )
        try:
            assert await retry_client._json_request("GET", "/test") == {"ready": True}
            with pytest.raises(LLMThingError) as failure:
                await auth_client._json_request("GET", "/test")
            assert failure.value.code == "invalid_api_key"
            assert failure.value.fatal_for_job is True
        finally:
            await retry_client.close()
            await auth_client.close()

    asyncio.run(run())
    assert attempts == {"retry": 2, "auth": 1}


def test_network_timeout_is_bounded_and_reported():
    calls = 0

    def timeout_handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("test timeout")

    async def run():
        client = LLMThingClient(
            _client_settings(llm_max_retries=0),
            transport=httpx.MockTransport(timeout_handler),
        )
        try:
            with pytest.raises(LLMThingError) as failure:
                await client._json_request("GET", "/test")
            assert failure.value.code == "LLMTHING_TRANSPORT_ERROR"
            assert failure.value.fatal_for_job is True
        finally:
            await client.close()

    asyncio.run(run())
    assert calls == 1


def test_successful_responses_are_cached_without_cross_job_reuse(tmp_path: Path):
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"count": 12, "max_model_len": 32000})

    async def run():
        payload = {"model": "test-model", "messages": [{"content": "private text"}]}
        first_client = LLMThingClient(
            _client_settings(llm_max_retries=0),
            transport=httpx.MockTransport(handler),
            cache_directory=tmp_path / "job-a" / "cache",
            metrics_path=tmp_path / "job-a" / "metrics.json",
        )
        second_client = LLMThingClient(
            _client_settings(llm_max_retries=0),
            transport=httpx.MockTransport(handler),
            cache_directory=tmp_path / "job-b" / "cache",
            metrics_path=tmp_path / "job-b" / "metrics.json",
        )
        try:
            first, isolated = await asyncio.gather(
                first_client._json_request("POST", "/tokenize", payload),
                second_client._json_request("POST", "/tokenize", payload),
            )
            assert isolated == first
            cached = await first_client._json_request(
                "POST", "/tokenize", payload
            )
            assert cached == first
            assert first_client.request_metrics[-1]["cache_hit"] is True
        finally:
            await first_client.close()
            await second_client.close()

    asyncio.run(run())
    assert calls == 2
    metrics_text = (tmp_path / "job-a" / "metrics.json").read_text(
        encoding="utf-8"
    )
    assert "private text" not in metrics_text


def test_concurrent_metrics_writes_retry_transient_access_denied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    metrics_path = tmp_path / "metrics.json"
    client = LLMThingClient(
        _client_settings(),
        metrics_path=metrics_path,
    )
    client.request_metrics.extend({"request": index} for index in range(12))
    original_replace = Path.replace
    active_replacements = 0
    peak_replacements = 0
    failures_remaining = 1
    state_lock = threading.Lock()

    def replace_with_transient_failure(path: Path, target: Path) -> Path:
        nonlocal active_replacements, peak_replacements, failures_remaining
        if target == metrics_path:
            with state_lock:
                active_replacements += 1
                peak_replacements = max(peak_replacements, active_replacements)
                if failures_remaining:
                    failures_remaining -= 1
                    active_replacements -= 1
                    raise PermissionError("Temporary file access conflict.")
            time.sleep(0.005)
            try:
                return original_replace(path, target)
            finally:
                with state_lock:
                    active_replacements -= 1
        return original_replace(path, target)

    monkeypatch.setattr(Path, "replace", replace_with_transient_failure)
    try:
        with ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(lambda _: client._persist_metrics(), range(24)))
    finally:
        asyncio.run(client.close())

    assert peak_replacements == 1
    assert failures_remaining == 0
    assert json.loads(metrics_path.read_text(encoding="utf-8")) == client.request_metrics
    assert list(tmp_path.glob("metrics.json.*.tmp")) == []


def test_total_request_time_budget_bounds_a_slow_transport():
    calls = 0

    class SlowTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.1)
            return httpx.Response(200, json={"ready": True})

    async def run():
        client = LLMThingClient(
            _client_settings(
                llm_timeout_seconds=1,
                llm_max_wait_seconds=0.01,
                llm_max_retries=3,
            ),
            transport=SlowTransport(),
        )
        try:
            with pytest.raises(LLMThingError) as failure:
                await client._json_request("GET", "/test")
            assert failure.value.code == "LLMTHING_TRANSPORT_ERROR"
        finally:
            await client.close()

    asyncio.run(run())
    assert calls == 1


def test_independent_review_does_not_confirm_changed_conditions_or_evidence():
    source_span = {
        "page_number": 1,
        "source_kind": "text",
        "clause_reference": "4.1",
        "quote": "The bidder must submit three certificates.",
    }
    primary = [
        {
            "id": "RP0001",
            "category": "document",
            "obligation": "Submit three certificates",
            "mandatory_status": "mandatory",
            "evidence_requested": ["Three certificates"],
            "condition_or_exception": "At bid submission",
            "source_spans": [source_span.copy()],
        }
    ]
    independent = [
        {
            "id": "RA0001",
            "category": "document",
            "obligation": "Submit three certificates",
            "mandatory_status": "mandatory",
            "evidence_requested": ["Three certificates"],
            "condition_or_exception": "After award",
            "source_spans": [source_span.copy()],
        }
    ]

    additions, issues = compare_independent_results(primary, independent, "requirement")

    assert additions == independent
    assert issues
    assert primary[0]["independent_review_status"] == "not_matched"


def test_retry_after_200_error_body_is_not_treated_as_success():
    async def run():
        client = LLMThingClient(
            _client_settings(),
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={
                        "error": {
                            "code": "model_load_failed",
                            "message": "The model did not load.",
                        }
                    },
                )
            ),
        )
        try:
            with pytest.raises(LLMThingError) as failure:
                await client._json_request("POST", "/test", {})
            assert failure.value.code == "model_load_failed"
        finally:
            await client.close()

    asyncio.run(run())


def test_model_without_vision_capability_is_rejected():
    async def run():
        client = LLMThingClient(
            _client_settings(),
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "id": "test-model",
                                "llmthing": {
                                    "capabilities": ["completion"],
                                    "context_length": 8192,
                                },
                            }
                        ]
                    },
                )
            ),
        )
        try:
            with pytest.raises(LLMThingError) as failure:
                await client.verify_model()
            assert failure.value.code == "MODEL_MISSING_VISION"
            assert failure.value.fatal_for_job is True
        finally:
            await client.close()

    asyncio.run(run())


def test_image_only_quote_is_marked_for_visual_verification():
    pages = {
        1: {
            "text_layer": "",
            "text_layer_present": False,
            "transcription": "The bidder must submit the signed form.",
        }
    }
    item = {
        "source_spans": [
            {
                "page_number": 1,
                "clause_reference": None,
                "quote": "The bidder must submit the signed form.",
                "source_kind": "image",
            }
        ],
        "threshold": None,
        "threshold_unit": None,
        "deadline": None,
    }
    assert validate_item(item, pages) == []
    assert (
        item["source_spans"][0]["verification_status"]
        == "visual_source_verification_required"
    )


def test_chunking_preserves_configured_adjacent_page_overlap(monkeypatch):
    monkeypatch.setattr(
        pipeline,
        "settings",
        replace(
            pipeline.settings,
            analysis_input_fraction=0.5,
            analysis_min_input_tokens=1,
            analysis_overlap_pages=1,
        ),
    )

    class TokenCounter:
        async def tokenize(self, messages):
            payload = messages[1]["content"].split("Page-addressed content:\n", 1)[1]
            pages = json.loads(payload)
            return len(pages) * 20 + 10, 120

    pages = [{"page_number": number} for number in range(1, 5)]
    groups, issues = asyncio.run(
        pipeline._pack_analysis_chunks(TokenCounter(), pages, context_length=120)
    )
    assert [[page["page_number"] for page in group] for group in groups] == [
        [1, 2],
        [2, 3],
        [3, 4],
    ]
    assert issues == []


def test_oversized_single_page_is_not_sent_as_an_oversized_analysis_request(
    monkeypatch,
):
    monkeypatch.setattr(
        pipeline,
        "settings",
        replace(
            pipeline.settings,
            analysis_input_fraction=0.5,
            analysis_min_input_tokens=1,
            analysis_overlap_pages=1,
        ),
    )

    class TokenCounter:
        async def tokenize(self, _messages):
            return 100, 120

    groups, issues = asyncio.run(
        pipeline._pack_analysis_chunks(
            TokenCounter(),
            [{"page_number": 1, "transcription": "oversized"}],
            context_length=120,
        )
    )
    assert groups == []
    assert any("was not sent to analysis" in issue for issue in issues)


def test_analysis_truncation_splits_and_preserves_partial_results(monkeypatch):
    monkeypatch.setattr(
        pipeline,
        "settings",
        replace(pipeline.settings, analysis_overlap_pages=1),
    )

    class ChunkModel:
        def __init__(self):
            self.calls = 0

        async def chat_json(self, *_args, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                raise LLMThingError(
                    "LLMTHING_OUTPUT_TRUNCATED", "Test response was truncated."
                )
            return ChunkAnalysis(
                pages_covered=[1, 2] if self.calls == 2 else [2, 3, 4]
            )

    pages = [{"page_number": number} for number in range(1, 5)]
    results, issues, failed_pages = asyncio.run(
        pipeline._analyze_chunk(ChunkModel(), pages, 512, chunk_number=1)
    )
    assert [page_numbers for _, page_numbers in results] == [{1, 2}, {2, 3, 4}]
    assert failed_pages == set()
    assert any("output was truncated" in issue for issue in issues)


def test_analysis_prompt_keeps_multi_page_clause_continuity():
    pages = [
        {
            "page_number": 7,
            "clauses": [
                {
                    "clause_reference": "5.4",
                    "text": "The bidder shall provide at least",
                    "continues_to_next_page": True,
                }
            ],
        },
        {
            "page_number": 8,
            "clauses": [
                {
                    "clause_reference": "5.4",
                    "text": "three similar contracts.",
                    "continues_from_previous_page": True,
                }
            ],
        },
    ]
    prompt = pipeline._analysis_prompt(pages, 1, 1)
    assert '"page_number": 7' in prompt
    assert '"page_number": 8' in prompt
    assert '"continues_to_next_page": true' in prompt
    assert '"continues_from_previous_page": true' in prompt
    item = {
        "source_spans": [
            {
                "page_number": 7,
                "clause_reference": "5.4",
                "quote": "The bidder shall provide at least",
                "source_kind": "text",
            },
            {
                "page_number": 8,
                "clause_reference": None,
                "quote": "three similar contracts.",
                "source_kind": "text",
            },
        ],
        "threshold": "three similar contracts",
        "threshold_unit": "contracts",
        "deadline": None,
    }
    source_pages = {
        7: {"text_layer": "5.4 The bidder shall provide at least", "text_layer_present": True},
        8: {"text_layer": "three similar contracts.", "text_layer_present": True},
    }
    assert validate_item(item, source_pages) == []
    assert [span["page_number"] for span in item["source_spans"]] == [7, 8]


def _mock_pipeline_handler(
    incomplete_analysis: bool = False,
    reviewer_addition: bool = False,
    primary_unreadable_page: int | None = None,
):
    page_texts = {
        1: "4.1 The bidder must submit a signed declaration.",
        2: "3.2 Average annual turnover shall be not less than INR 50 lakh.",
    }
    requirement = {
        "local_id": "req-1",
        "category": "document",
        "title": "Signed declaration",
        "obligation": "Submit a signed declaration.",
        "mandatory_status": "mandatory",
        "condition_or_exception": None,
        "threshold": None,
        "threshold_unit": None,
        "deadline": None,
        "evidence_requested": ["Signed declaration"],
        "source_spans": [
            {
                "page_number": 1,
                "clause_reference": "4.1",
                "quote": "The bidder must submit a signed declaration.",
                "source_kind": "text",
                "locator": None,
            }
        ],
        "ambiguity_warnings": [],
    }
    qualification = {
        "local_id": "qual-1",
        "category": "financial",
        "criterion": "Meet the minimum average annual turnover.",
        "mandatory_status": "mandatory",
        "threshold": "INR 50 lakh",
        "threshold_unit": None,
        "conditions_or_exceptions": [],
        "evidence_requested": ["Audited financial statements"],
        "source_spans": [
            {
                "page_number": 2,
                "clause_reference": "3.2",
                "quote": "Average annual turnover shall be not less than INR 50 lakh.",
                "source_kind": "text",
                "locator": None,
            }
        ],
        "ambiguity_warnings": [],
    }
    reviewer_only_requirement = {
        **requirement,
        "local_id": "req-reviewer-only",
        "title": "Signed undertaking",
        "obligation": "Submit a signed undertaking.",
        "source_spans": [
            {
                "page_number": 1,
                "clause_reference": "4.2",
                "quote": "The bidder must submit a signed undertaking.",
                "source_kind": "text",
                "locator": None,
            }
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": PRIMARY_MODEL,
                            "llmthing": {
                                "capabilities": ["completion", "vision"],
                                "context_length": 131072,
                            },
                        },
                        {
                            "id": REVIEWER_MODEL,
                            "llmthing": {
                                "capabilities": ["completion", "vision"],
                                "context_length": 16384,
                            },
                        }
                    ]
                },
            )
        payload = json.loads(request.content)
        if request.url.path.endswith("/tokenize"):
            return httpx.Response(200, json={"count": 100, "max_model_len": 8192})
        if not request.url.path.endswith("/chat/completions"):
            raise AssertionError(f"Unexpected mocked endpoint: {request.url.path}")

        schema_name = payload["response_format"]["json_schema"]["name"]
        prompt_content = payload["messages"][1]["content"]
        prompt = (
            prompt_content[0]["text"]
            if isinstance(prompt_content, list)
            else prompt_content
        )
        if schema_name == "tender_page_reading":
            page_number = int(
                re.search(r"original PDF page (\d+)", prompt).group(1)
            )
            unreadable = (
                payload["model"] == PRIMARY_MODEL
                and page_number == primary_unreadable_page
            )
            response = {
                "page_number": page_number,
                "state": "unreadable" if unreadable else "readable",
                "transcription": "" if unreadable else page_texts[page_number],
                "tables": [],
                "forms_and_annexures": [],
                "clauses": [],
                "unreadable_regions": ["Source text was not legible."]
                if unreadable
                else [],
                "notes": [],
            }
        elif schema_name in {"tender_chunk_analysis", "primary_tender_chunk_analysis"}:
            requirements = [requirement]
            if reviewer_addition and payload["model"] == REVIEWER_MODEL:
                requirements.append(reviewer_only_requirement)
            response = {
                "pages_covered": [1] if incomplete_analysis else [1, 2],
                "requirements": requirements,
                "qualification_criteria": [qualification],
                "informational_content_excluded": [],
                "unresolved_questions": [],
            }
        elif schema_name == "tender_report_preparation":
            match = re.search(
                r"Prepare the (requirements|qualification) report content for source chunk ([\w-]+)\.",
                prompt,
            )
            assert match is not None
            report_type, chunk_id = match.groups()
            source_json, findings_json = prompt.split(
                "Original page material:\n", 1
            )[1].split("\n\nYour analyzed findings:\n", 1)
            source_pages = json.loads(source_json)
            findings = json.loads(findings_json)
            page_numbers = [page["page_number"] for page in source_pages]
            finding_ids = [record["id"] for record in findings]
            response = {
                "report_type": report_type,
                "chunk_id": chunk_id,
                "pages_covered": page_numbers,
                "executive_summary": (
                    f"Model-prepared {report_type} analysis for pages "
                    f"{', '.join(map(str, page_numbers))}."
                ),
                "sections": [
                    {
                        "section_id": f"{chunk_id}-section",
                        "heading": "Tender findings",
                        "narrative": (
                            f"The tender source material identifies {len(finding_ids)} "
                            f"{report_type} finding(s) in this section."
                        ),
                        "pages_covered": page_numbers,
                        "finding_ids": finding_ids,
                    }
                ],
                "record_ids_accounted_for": finding_ids,
                "unresolved_questions": [],
            }
        elif schema_name == "tender_independent_page_audit":
            page_number = int(
                re.search(r"source page (\d+) of", prompt).group(1)
            )
            primary_records = json.loads(
                prompt.split("Primary records to review:\n", 1)[1].split(
                    "\n\nCompleted Requirements and Qualification Report content:\n",
                    1,
                )[0]
            )
            report_content = json.loads(
                prompt.split(
                    "Completed Requirements and Qualification Report content:\n",
                    1,
                )[1]
            )
            # Discovery is a separate source-only operation.
            independent_requirements = []
            response = {
                "pages_reviewed": [page_number],
                "independently_found_requirements": independent_requirements,
                "independently_found_qualification_criteria": [],
                "reviewed_primary_records": [
                    {
                        "primary_record_id": record["id"],
                        "verdict": "supported",
                        "explanation": "The original page supports this record.",
                        "source_spans": [
                            {
                                key: span[key]
                                for key in (
                                    "page_number",
                                    "clause_reference",
                                    "quote",
                                    "source_kind",
                                    "locator",
                                )
                                if key in span
                            }
                            for span in record["source_spans"]
                            if span["page_number"] == page_number
                        ],
                    }
                    for record in primary_records
                ],
                "reviewed_report_content": [
                    {
                        "report_type": report["report_type"],
                        "chunk_id": report["chunk_id"],
                        "page_number": page_number,
                        "reviewed_section_ids": [
                            section["section_id"]
                            for section in report["sections"]
                        ],
                        "verdict": "supported",
                        "explanation": "The original source supports this report content.",
                        "source_spans": [],
                        "corrected_executive_summary": None,
                        "corrected_sections": [],
                    }
                    for report in report_content
                ],
                "requirement_corrections": [],
                "qualification_corrections": [],
                "findings": [],
                "unreadable_regions": [],
            }
            if prompt.startswith("Review this report section"):
                response = {k: response[k] for k in ("pages_reviewed", "reviewed_report_content")}
            elif prompt.startswith("Independently verify"):
                response = {k: response[k] for k in ("pages_reviewed", "reviewed_primary_records")}
            elif prompt.startswith("Review only the supplied primary findings"):
                response = {k: response[k] for k in ("pages_reviewed", "reviewed_primary_records",
                    "requirement_corrections", "qualification_corrections")}
            else:
                response = {k: response[k] for k in ("pages_reviewed", "reviewed_primary_records",
                    "requirement_corrections", "qualification_corrections", "findings", "unreadable_regions")}
        elif schema_name == "tender_global_synthesis":
            import ast
            pairs = ast.literal_eval(prompt.split("Candidate pairs: ", 1)[1].split("\n", 1)[0])
            candidates = json.loads(prompt.split("Candidate records:\n", 1)[1])
            response = {
                "decisions": [{"source_id": pair[0], "target_id": pair[1],
                               "verdict": "unrelated", "explanation": "No relationship established."}
                              for pair in pairs if len(pair) == 2],
                "requirement_ids_accounted_for": [
                    record["id"]
                    for record in candidates
                    if record["record_type"] == "requirement"
                ],
                "qualification_ids_accounted_for": [
                    record["id"]
                    for record in candidates
                    if record["record_type"] == "qualification"
                ],
                "relationships": [],
                "tender_metadata": {
                    "title": None,
                    "issuing_authority": None,
                    "reference_number": None,
                    "issue_date": None,
                    "submission_deadline": None,
                    "source_page": None,
                },
                "ambiguities": [],
            }
        else:
            raise AssertionError(f"Unexpected structured schema: {schema_name}")
        return _completion(response)

    return handler


@pytest.mark.parametrize(
    (
        "incomplete_analysis",
        "reviewer_addition",
        "primary_unreadable_page",
        "report_generation_failure",
        "expected_status",
        "expected_second_page_analysis",
    ),
    [
        (False, False, None, False, "complete", True),
        (True, False, None, False, "incomplete", False),
        (False, True, None, False, "incomplete", True),
        (False, False, 2, False, "incomplete", True),
        (False, False, None, True, "failed", True),
    ],
)
def test_two_model_pipeline_extracts_reports_and_tracks_both_models(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    incomplete_analysis: bool,
    reviewer_addition: bool,
    primary_unreadable_page: int | None,
    report_generation_failure: bool,
    expected_status: str,
    expected_second_page_analysis: bool,
):
    settings = replace(
        pipeline.settings,
        job_root=tmp_path,
        llm_base_url="https://llmthing.test/v1",
        llm_api_key="test-only-not-a-real-key",
        llm_model=PRIMARY_MODEL,
        llm_reviewer_model=REVIEWER_MODEL,
        llm_timeout_seconds=2,
        llm_max_wait_seconds=5,
        llm_max_retries=0,
    )
    monkeypatch.setattr(storage, "settings", settings)
    monkeypatch.setattr(pipeline, "settings", settings)
    requests = []
    mock_handler = _mock_pipeline_handler(
        incomplete_analysis, reviewer_addition, primary_unreadable_page
    )

    def recording_handler(request):
        requests.append(request.url.path)
        return mock_handler(request)

    monkeypatch.setattr(
        pipeline,
        "LLMThingClient",
        lambda model_name=None, cache_directory=None, metrics_path=None: LLMThingClient(
            settings,
            transport=httpx.MockTransport(recording_handler),
            model_name=model_name,
            cache_directory=cache_directory,
            metrics_path=metrics_path,
        ),
    )
    original_write_both_reports = pipeline.write_both_reports
    if report_generation_failure:
        def fail_report_generation(*args, **kwargs):
            persisted = storage.load_status(status.job_id)
            assert persisted.status == "processing"
            assert not persisted.reports_available
            assert not persisted.pdf_rendering_completed
            assert not persisted.publication_completed
            raise ReportGenerationError("Mock PDF layout failure.")

        monkeypatch.setattr(
            pipeline,
            "write_both_reports",
            fail_report_generation,
        )

    status, _ = storage.create_job(
        "mock-tender.pdf", 2, PRIMARY_MODEL, REVIEWER_MODEL
    )
    storage.persist_upload(
        status.job_id,
        _make_pdf(
            [
                "4.1 The bidder must submit a signed declaration. "
                "4.2 The bidder must submit a signed undertaking.",
                "3.2 Average annual turnover shall be not less than INR 50 lakh.",
            ]
        ),
    )
    asyncio.run(pipeline.process_job(status.job_id))
    result = storage.load_status(status.job_id)

    if expected_status == "complete":
        first_analysis = storage.read_json(tmp_path / status.job_id / "analysis.json")
        completion_count = requests.count("/v1/chat/completions")
        assert completion_count > 0
        asyncio.run(pipeline.process_job(status.job_id))
        assert requests.count("/v1/chat/completions") == completion_count
        replay = storage.read_json(tmp_path / status.job_id / "analysis.json")
        for key in ("requirements", "qualification_criteria"):
            assert [r["id"] for r in replay[key]] == [r["id"] for r in first_analysis[key]]
        assert storage.load_status(status.job_id).status == "complete"

    assert result.status == expected_status
    # Incomplete and failed jobs may publish explicitly partial reports.
    assert result.reports_available
    if expected_status != "complete":
        assert result.partial_reports
    assert result.pages[0].independently_reviewed
    assert result.pages[0].reviewer_reviewed
    assert result.pages[1].independently_reviewed is (not incomplete_analysis)
    assert result.pages[1].reviewer_reviewed is (not incomplete_analysis)
    assert result.pages[0].analyzed is True
    assert result.pages[1].analyzed is expected_second_page_analysis
    assert result.pages[0].primary_analyzed is True
    assert result.pages[0].reviewer_analyzed is True
    if expected_status == "complete":
        assert result.requirements_report_prepared is True
        assert result.qualification_report_prepared is True
    assert result.requirements_report_reviewed is True
    assert result.qualification_report_reviewed is True
    if report_generation_failure:
        assert result.error_code == "PROCESSING_ERROR"
    if primary_unreadable_page:
        assert result.pages[1].primary_read_state == "unreadable"
        assert result.pages[1].state == "unreadable"
    assert {run.model_id for run in result.model_runs} == {
        PRIMARY_MODEL,
        REVIEWER_MODEL,
    }
    analysis_record = storage.read_json(tmp_path / status.job_id / "analysis.json")
    assert analysis_record["requirements"][0]["obligation"] == (
        "Submit a signed declaration."
    )
    assert analysis_record["qualification_criteria"][0]["threshold"] == "INR 50 lakh"
    assert analysis_record["prepared_reports"]["requirements"]
    assert analysis_record["prepared_reports"]["qualification"]
    metrics = storage.read_json(tmp_path / status.job_id / "processing-metrics.json")
    attempt = metrics["attempts"][0]
    assert attempt["elapsed_seconds"] > 0
    assert any(
        timing["stage"] == "primary_reader_reading_pages"
        and timing["complete"]
        for timing in attempt["stage_timings"]
    )
    assert set(attempt["model_requests"]) == {
        "primary_reader",
        "independent_reviewer",
    }
    assert all(
        request_summary["request_count"] > 0
        for request_summary in attempt["model_requests"].values()
    )
    assert analysis_record["report_content_reviews"]
    if reviewer_addition:
        assert any(
            item["title"] == "Signed undertaking"
            for item in analysis_record["requirements"]
        )
    assert analysis_record["requirements"][0]["source_spans"][0][
        "verification_status"
    ] == "mechanically_verified"
    for kind in ("requirements", "qualification"):
        full = tmp_path / status.job_id / f"{kind}-report.pdf"
        partial = tmp_path / status.job_id / "partial" / f"{kind}-report.pdf"
        assert full.is_file() is (expected_status == "complete")
        if kind in result.partial_reports:
            assert partial.is_file()
    if report_generation_failure:
        completion_count = requests.count("/v1/chat/completions")
        monkeypatch.setattr(pipeline, "write_both_reports", original_write_both_reports)
        asyncio.run(pipeline.process_job(status.job_id))
        assert storage.load_status(status.job_id).status == "complete"
        assert requests.count("/v1/chat/completions") == completion_count
    if expected_status != "complete":
        return
    assert any(r.get("independent_ids") for r in analysis_record["requirements"])
    for record in analysis_record["requirements"] + analysis_record["qualification_criteria"]:
        for independent_id in record.get("independent_ids", []):
            entry = storage.read_json(tmp_path / status.job_id / "finding-ledger" / "findings" /
                                      f"{independent_id}.json")
            assert entry["reconciliation_status"] == "matched_primary"
            assert record["id"] in entry["related_finding_ids"]
    for kind, key in (("requirements", "requirements"), ("qualification", "qualification_criteria")):
        ids = [fid for chunk in analysis_record["prepared_reports"][kind]
               for section in chunk["sections"] for fid in section["finding_ids"]]
        assert len(ids) == len(set(ids))
        assert set(ids) == {record["id"] for record in analysis_record[key]}
    assert result.pdf_rendering_completed and result.publication_completed
    for report_name, expected_text in (
        ("requirements-report.pdf", "Model-prepared requirements analysis"),
        ("qualification-report.pdf", "Model-prepared qualification analysis"),
    ):
        rendered = pymupdf.open(tmp_path / status.job_id / report_name)
        try:
            report_text = "\n".join(page.get_text() for page in rendered)
        finally:
            rendered.close()
        assert expected_text in report_text
        if reviewer_addition and report_name == "requirements-report.pdf":
            assert "Signed undertaking" in report_text


def _reconciliation_status() -> JobStatus:
    return JobStatus(
        job_id="7ea1d48a-f2c8-4fc6-96b8-3d990f7d8f20",
        status="processing",
        stage="reconciling",
        original_filename="tender.pdf",
        created_at="2026-12-18T00:00:00+00:00",
        updated_at="2026-12-18T00:00:00+00:00",
        page_count=1,
        pages=[PageStatus(page_number=1, state="readable")],
    )


def _correction_record(obligation: str) -> Requirement:
    return Requirement(
        local_id="req-1",
        category="document",
        title="Submit the declaration",
        obligation=obligation,
        mandatory_status="mandatory",
        source_spans=[
            {
                "page_number": 1,
                "clause_reference": "4.1",
                "quote": "The bidder must submit a signed declaration.",
                "source_kind": "text",
            }
        ],
    )


def test_reconciliation_applies_source_valid_reviewer_record_correction():
    original = {
        **_correction_record("Submit an unsigned declaration.").model_dump(
            mode="json"
        ),
        "id": "RP0001",
        "origin": "primary",
    }
    correction = RequirementCorrection(
        record_id="RP0001",
        rationale="The source explicitly requires a signed declaration.",
        corrected_record=_correction_record("Submit a signed declaration."),
    )
    page_records = {
        1: {
            "text_layer": "4.1 The bidder must submit a signed declaration.",
            "text_layer_present": True,
            "transcription": "",
        }
    }
    status = _reconciliation_status()
    issues: list[str] = []

    applied = pipeline._apply_record_corrections(
        [original], [], [correction], [], page_records, status, issues
    )

    assert applied == {"RP0001"}
    assert original["obligation"] == "Submit a signed declaration."
    assert original["reconciliation_status"] == "corrected_by_reviewer"
    assert original["primary_version"]["obligation"] == "Submit an unsigned declaration."
    assert issues == []


def test_reconciliation_flags_conflicting_reviewer_record_corrections():
    original = {
        **_correction_record("Submit the declaration.").model_dump(mode="json"),
        "id": "RP0001",
        "origin": "primary",
    }
    corrections = [
        RequirementCorrection(
            record_id="RP0001",
            rationale="Correction A.",
            corrected_record=_correction_record("Submit a signed declaration."),
        ),
        RequirementCorrection(
            record_id="RP0001",
            rationale="Correction B.",
            corrected_record=_correction_record("Submit a notarized declaration."),
        ),
    ]
    page_records = {
        1: {
            "text_layer": "4.1 The bidder must submit a signed declaration.",
            "text_layer_present": True,
            "transcription": "",
        }
    }
    status = _reconciliation_status()
    issues: list[str] = []

    applied = pipeline._apply_record_corrections(
        [original], [], corrections, [], page_records, status, issues
    )

    assert applied == set()
    assert original["obligation"] == "Submit the declaration."
    assert original["reconciliation_status"] == "unresolved_correction_conflict"
    assert any("Conflicting reviewer corrections" in issue for issue in issues)


def test_report_reviewer_corrections_update_model_prepared_content():
    prepared = PreparedReportChunk(
        report_type="requirements",
        chunk_id="requirements-0001",
        pages_covered=[1],
        executive_summary="Original summary.",
        sections=[
            ReportSection(
                section_id="section-1",
                heading="Submission",
                narrative="Submit the required declaration.",
                pages_covered=[1],
                finding_ids=["RP0001"],
            )
        ],
        record_ids_accounted_for=["RP0001"],
    ).model_dump(mode="json")
    review = ReportContentReview(
        report_type="requirements",
        chunk_id="requirements-0001",
        page_number=1,
        reviewed_section_ids=["section-1"],
        verdict="corrected",
        explanation="The clause requires the declaration to be signed.",
        source_spans=[
            {
                "page_number": 1,
                "clause_reference": "4.1",
                "quote": "The bidder must submit a signed declaration.",
                "source_kind": "text",
            }
        ],
        corrected_executive_summary="Submit a signed declaration.",
        corrected_sections=[
            ReportSection(
                section_id="section-1",
                heading="Submission",
                narrative="Submit a signed declaration as required by clause 4.1.",
                pages_covered=[1],
                finding_ids=["RP0001"],
            )
        ],
    )
    page_records = {
        1: {
            "text_layer": "4.1 The bidder must submit a signed declaration.",
            "text_layer_present": True,
            "transcription": "",
        }
    }
    status = _reconciliation_status()
    issues: list[str] = []

    unresolved = pipeline._apply_report_content_reviews(
        {"requirements": [prepared], "qualification": []},
        [review],
        page_records,
        status,
        issues,
    )

    assert unresolved == set()
    assert prepared["executive_summary"] == "Submit a signed declaration."
    assert prepared["sections"][0]["narrative"] == (
        "Submit a signed declaration as required by clause 4.1."
    )
    assert issues == []


def test_report_reviewer_flags_unsupported_report_content():
    prepared = PreparedReportChunk(
        report_type="qualification",
        chunk_id="qualification-0001",
        pages_covered=[1],
        executive_summary="The tender requires an experience threshold.",
        sections=[
            ReportSection(
                section_id="section-1",
                heading="Experience",
                narrative="Meet the required experience threshold.",
                pages_covered=[1],
                finding_ids=[],
            )
        ],
    ).model_dump(mode="json")
    review = ReportContentReview(
        report_type="qualification",
        chunk_id="qualification-0001",
        page_number=1,
        reviewed_section_ids=["section-1"],
        verdict="unsupported",
        explanation="No such threshold is stated on the source page.",
    )
    status = _reconciliation_status()
    issues: list[str] = []

    unresolved = pipeline._apply_report_content_reviews(
        {"requirements": [], "qualification": [prepared]},
        [review],
        {1: {"text_layer": "General tender information.", "text_layer_present": True}},
        status,
        issues,
    )

    assert unresolved == {("qualification", "qualification-0001")}
    assert any("marked qualification report content unsupported" in issue for issue in issues)


def test_model_report_preparation_chunks_to_the_smallest_context_window(
    monkeypatch: pytest.MonkeyPatch,
):
    class ContextLimitedClient:
        def __init__(self):
            self.prepared_chunks: list[dict[str, Any]] = []

        async def tokenize(self, messages):
            prompt = messages[1]["content"]
            page_count = prompt.count('"page_number"')
            return page_count * 900, 4096

        async def chat_json(
            self, schema_name, response_model, messages, max_tokens=None
        ):
            prompt = messages[1]["content"]
            header = re.search(
                r"Prepare the (requirements|qualification) report content for source chunk ([\w-]+)\.",
                prompt,
            )
            assert header is not None
            page_source = prompt.split("Original page material:\n", 1)[1].split(
                "\n\nYour analyzed findings:\n", 1
            )[0]
            pages = json.loads(page_source)
            self.prepared_chunks.append(
                {
                    "report_type": header.group(1),
                    "chunk_id": header.group(2),
                    "pages": [page["page_number"] for page in pages],
                    "max_tokens": max_tokens,
                }
            )
            return response_model.model_validate(
                {
                    "report_type": header.group(1),
                    "chunk_id": header.group(2),
                    "pages_covered": [page["page_number"] for page in pages],
                    "executive_summary": "No findings for this source chunk.",
                    "sections": [
                        {
                            "section_id": f"{header.group(2)}-section",
                            "heading": "Tender review",
                            "narrative": "No report findings were identified in this chunk.",
                            "pages_covered": [page["page_number"] for page in pages],
                            "finding_ids": [],
                        }
                    ],
                    "record_ids_accounted_for": [],
                    "unresolved_questions": [],
                }
            )

    monkeypatch.setattr(
        pipeline,
        "settings",
        replace(
            pipeline.settings,
            report_context_fraction=0.45,
            analysis_overlap_pages=1,
        ),
    )
    pages = {
        number: {
            "page_number": number,
            "state": "readable",
            "text_layer": f"Source page {number}.",
            "transcription": "",
            "tables": [],
            "forms_and_annexures": [],
            "clauses": [],
            "unreadable_regions": [],
        }
        for number in (1, 2, 3)
    }
    status = _reconciliation_status()
    status.page_count = 3
    status.pages = [
        PageStatus(page_number=number, state="readable", primary_read_state="readable", primary_analyzed=True)
        for number in (1, 2, 3)
    ]
    client = ContextLimitedClient()
    issues: list[str] = []

    prepared = asyncio.run(
        pipeline._prepare_model_reports(
            client,
            pages,
            [],
            [],
            primary_context=131072,
            reviewer_context=16384,
            status=status,
            issues=issues,
        )
    )

    assert status.requirements_report_prepared is True
    assert status.qualification_report_prepared is True
    assert {chunk["report_type"] for chunk in client.prepared_chunks} == {
        "requirements",
        "qualification",
    }
    assert all(len(chunk["pages"]) <= 2 for chunk in client.prepared_chunks)
    assert {
        page for chunk in prepared["requirements"] for page in chunk["pages_covered"]
    } == {1, 2, 3}
    assert {
        page for chunk in prepared["qualification"] for page in chunk["pages_covered"]
    } == {1, 2, 3}


def test_unreadable_tile_labels_with_content_and_text_layer_resolve_readable(monkeypatch):
    async def read_image(client, page, page_number, page_count, text_layer, max_tokens,
                         region=None, image_override=None, initial_image=None):
        if region is None:
            raise LLMThingError(
                "LLMTHING_OUTPUT_TRUNCATED", "Mock full-page response was truncated."
            )
        return PageReading(
            page_number=page_number,
            state="unreadable",
            transcription=f"Visible source text in {region}.",
            unreadable_regions=[],
        )

    monkeypatch.setattr(pipeline, "_read_image", read_image)

    async def run():
        document, _ = inspect_pdf(
            _make_pdf(["Visible source text with enough characters for a text layer."]), 10
        )
        try:
            return await pipeline._read_page(None, document, 1, 1, 6000)
        finally:
            document.close()

    record = asyncio.run(run())
    assert record["text_layer_present"] is True
    assert record["state"] == "readable"
    assert record["unreadable_regions"] == []

def test_crop_boundary_warning_is_resolved_by_overlapping_readable_band(monkeypatch):
    async def read_image(client, page, page_number, page_count, text_layer, max_tokens,
                         region=None, image_override=None, initial_image=None):
        if region is None:
            raise LLMThingError(
                "LLMTHING_OUTPUT_TRUNCATED", "Mock full-page response was truncated."
            )
        if region == "upper page band":
            return PageReading(
                page_number=page_number,
                state="partially_readable",
                transcription="Table header. [unreadable]",
                unreadable_regions=[
                    "The bottom row of the final table is cut off and illegible."
                ],
            )
        return PageReading(
            page_number=page_number,
            state="readable",
            transcription="Table header | Core switch | Wireless access point.",
            unreadable_regions=[],
        )

    monkeypatch.setattr(pipeline, "_read_image", read_image)

    async def run():
        document, _ = inspect_pdf(
            _make_pdf(["Table header. Core switch. Wireless access point."]), 10
        )
        try:
            return await pipeline._read_page(None, document, 1, 1, 6000)
        finally:
            document.close()

    record = asyncio.run(run())
    assert record["text_layer_present"] is True
    assert record["state"] == "readable"
    assert record["unreadable_regions"] == []
