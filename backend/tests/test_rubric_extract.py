"""Extraction call policy: thinking-on first call, one thinking-off fallback, one targeted retry, ceiling of 3."""
from __future__ import annotations

import json

import httpx
import pytest

from backend.app.rubric.extract import (MAX_EXTRACTION_CALLS, RubricError, build_context, extract_rubric,
                                        input_budget_tokens, reasoning_loop)
from rubric_helpers import Recorder, amendments, base_pages, completion, run_files, make_settings

GOOD = {"tender_meta": {"title": "T"}, "evaluation_method": {"type": "L1", "total_technical_marks": 10},
        "pq_criteria": [{"id": "PQ-1", "requirement": "x"}], "tq_criteria": [{"id": "TQ-1", "max_marks": 10}]}
SHORT = dict(GOOD, tq_criteria=[{"id": "TQ-1", "max_marks": 6}])  # adds up to 6 of 10
NO_PQ = dict(GOOD, pq_criteria=[])


def _ctx(cfg=None):
    return build_context(base_pages(), amendments(), cfg or make_settings())


def _run(responses: list[httpx.Response]):
    rec = Recorder(responses)
    cfg = make_settings()
    with rec.gateway(cfg) as gw:
        try:
            ex = extract_rubric(gw, _ctx(cfg), cfg)
        except RubricError as error:
            return rec, None, error
    return rec, ex, None


def test_first_call_payload_matches_the_bakeoff_configuration():
    rec, ex, err = _run([completion(json.dumps(GOOD))])
    assert err is None and len(rec.requests) == 1
    body, headers = rec.requests[0], rec.headers[0]
    assert body["model"] == "gemma-4-26b-a4b" and body["think"] is True
    assert body["chat_template_kwargs"] == {"enable_thinking": True}
    assert body["temperature"] == 0 and body["max_tokens"] == 14000
    assert body["response_format"] == {"type": "json_object"}
    assert headers["user-agent"].startswith("tender-extraction/")
    assert headers["authorization"].startswith("Bearer ")
    assert ex.calls[0]["outcome"] == "ok" and ex.calls[0]["usage"]["total_tokens"] == 15


@pytest.mark.parametrize("first", [
    completion("", "", "length"),                       # cut off while thinking
    completion("", ""),                                 # empty answer
    completion('{"tender_meta": {"title": "T"', "", "length"),  # truncated JSON
    completion("Sorry, here is the rubric: not json"),  # not parseable
])
def test_bad_first_answer_gets_exactly_one_thinking_off_retry(first):
    rec, ex, err = _run([first, completion(json.dumps(GOOD))])
    assert err is None and len(rec.requests) == 2
    second = rec.requests[1]
    assert second["think"] is False and second["chat_template_kwargs"] == {"enable_thinking": False}
    assert second["max_tokens"] == 12000 and second["temperature"] == 0
    assert [c["purpose"] for c in ex.calls] == ["rubric_extract", "rubric_retry_thinking_off"]


def test_looping_reasoning_is_detected():
    _, run3 = run_files("3-gemma-think-repeat")
    _, run2 = run_files("2-gemma-think")
    assert reasoning_loop(run3) and not reasoning_loop(run2)


def test_incomplete_rubric_is_flagged_not_reasked():
    """C6: no prompt asks the model to fill a gap; the gap is flagged."""
    rec, ex, err = _run([completion(json.dumps(SHORT)), completion(json.dumps(GOOD))])
    assert err is None and len(rec.requests) == 1
    assert ex.rubric["tender_meta"]["extraction_warning"] == "technical rows add up to 6 but the tender's total is 10"


def test_fatal_gap_raises_rubric_error_without_a_retry():
    rec, ex, err = _run([completion(json.dumps(NO_PQ)), completion(json.dumps(GOOD))])
    assert isinstance(err, RubricError) and "no eligibility criteria found" in str(err) and len(rec.requests) == 1


def test_two_unusable_answers_end_the_extraction():
    bad = completion("", "", "length")
    rec, ex, err = _run([bad, bad, completion(json.dumps(GOOD))])
    assert MAX_EXTRACTION_CALLS == 3 and len(rec.requests) == 2
    assert isinstance(err, RubricError) and "after 2 extraction call(s)" in str(err)
    assert [r["think"] for r in rec.requests] == [True, False]


def test_fallback_answer_that_is_incomplete_is_kept_with_a_warning():
    rec, ex, err = _run([completion("", "", "length"), completion(json.dumps(SHORT))])
    assert len(rec.requests) == 2 and err is None
    assert [c["purpose"] for c in ex.calls] == ["rubric_extract", "rubric_retry_thinking_off"]
    assert ex.rubric["tender_meta"]["extraction_warning"]


def test_answer_inside_the_reasoning_field_is_used_when_content_is_empty():
    rec, ex, err = _run([completion("", "thinking...\n" + json.dumps(GOOD), "stop")])
    assert err is None and len(rec.requests) == 1 and ex.calls[0]["outcome"] == "ok_from_reasoning"


def test_response_format_rejection_is_resent_without_it_in_the_same_call():
    responses = [httpx.Response(400, json={"error": {"code": "bad", "message": "response_format not supported"}}),
                 completion(json.dumps(GOOD))]
    rec, ex, err = _run(responses)
    assert err is None and len(rec.requests) == 2 and "response_format" not in rec.requests[1]
    assert len(ex.calls) == 1 and ex.calls[0]["http_attempts"] == 2


def test_busy_gateway_is_retried_with_retry_after():
    responses = [httpx.Response(503, headers={"Retry-After": "1"}, json={"error": {"code": "model_loading"}}),
                 completion(json.dumps(GOOD))]
    rec, ex, err = _run(responses)
    assert err is None and len(ex.calls) == 1 and ex.calls[0]["http_attempts"] == 2


def test_context_uses_full_text_when_it_fits_else_key_pages():
    cfg = make_settings()
    ctx = _ctx(cfg)
    assert ctx.mode == "full_text" and ctx.rfp_pages_sent == ctx.rfp_pages == 6
    assert input_budget_tokens(cfg) == min(int(131072 * cfg.analysis_input_fraction), 131072 - 14000 - 256)
    long_rfp = [{"file": "big.pdf", "page": n, "text": ("General conditions of contract and scope of work. " * 80
                                                       if n not in (40, 41) else "4.1 Eligibility criteria " + "x " * 500),
                 "typed": "", "method": "digital"} for n in range(1, 206)]
    ctx = build_context(long_rfp, amendments(), cfg)
    assert ctx.mode == "key_pages" and ctx.rfp_pages == 205 and ctx.rfp_pages_sent < 205
    assert "[big.pdf p.40]" in ctx.user and "[big.pdf p.41]" in ctx.user  # anchor page + continuation
    assert ctx.estimated_input_tokens <= input_budget_tokens(cfg)


def test_200_without_a_completion_is_retried_and_described_in_telemetry():
    bad = httpx.Response(200, json={"error": {"code": "upstream_timeout", "message": "model load timed out"}})
    rec, ex, err = _run([bad, completion(json.dumps(GOOD))])
    assert err is None and len(ex.calls) == 1 and ex.calls[0]["http_attempts"] == 2
    rec = Recorder([bad, bad, httpx.Response(200, content=b"<html>gateway</html>", headers={"content-type": "text/html"})])
    cfg = make_settings()
    with rec.gateway(cfg) as gw:
        try:
            gw.chat(purpose="ocr_main", model="lightonocr-3-4b", messages=[{"role": "user", "content": "x"}], max_tokens=10)
        except Exception as error:  # noqa: BLE001
            message = str(error)
        entry = gw.calls[0]
    assert entry["error_code"] == "LLMTHING_INVALID_RESPONSE" and entry["http_attempts"] == 2  # llm_max_retries=1
    assert entry["invalid_responses"][0] == "error upstream_timeout: model load timed out"
    assert "upstream_timeout" in message


def test_a_model_the_server_cannot_load_fails_at_once_only_for_an_optional_step():
    for status in (200, 503):
        full = httpx.Response(status, json={"error": {"type": "error",
                                                      "message": "'m' cannot load: Needs 44 GB but only 25 GB free."}})
        rec = Recorder([full, completion("{}")])
        with rec.gateway(make_settings()) as gw:
            try:
                gw.chat(purpose="rubric_second_opinion", model="qwen3.8-27b",
                        messages=[{"role": "user", "content": "x"}], max_tokens=10, give_up_if_unavailable=True)
            except Exception:  # noqa: BLE001
                pass
            entry = gw.calls[0]
        assert entry["error_code"] == "LLMTHING_MODEL_UNAVAILABLE" and entry["http_attempts"] == 1, status
    # a core call (OCR, extraction) keeps waiting for the model within the retry budget
    full = httpx.Response(503, json={"error": {"message": "'m' cannot load: Needs 12 GB but only 4 GB free."}})
    rec = Recorder([full, completion("{}")])
    with rec.gateway(make_settings()) as gw:
        gw.chat(purpose="ocr_main", model="lightonocr-3-4b", messages=[{"role": "user", "content": "x"}], max_tokens=10)
        assert gw.calls[0]["error_code"] is None and gw.calls[0]["http_attempts"] == 2
