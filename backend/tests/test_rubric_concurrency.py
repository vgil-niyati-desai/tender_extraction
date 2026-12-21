"""App-concurrency refusals are waited out (never an attempt or a call), and in-flight requests are capped."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import httpx
import pytest

from backend.app.rubric import page_reader
from backend.app.rubric.extract import build_context, extract_rubric
from backend.app.rubric.gateway import Gateway, GatewayError
from rubric_helpers import Recorder, amendments, base_pages, completion, make_settings, run_files, scanned_pdf

REFUSAL_MSG = "Application 'tender-extraction' is limited to 2 concurrent requests"


def refusal(status: int = 429, retry_after: str | None = None) -> httpx.Response:
    headers = {"Retry-After": retry_after} if retry_after else {}
    return httpx.Response(status, headers=headers, json={"error": {"code": "app_concurrency_exceeded",
                                                                     "message": REFUSAL_MSG}})


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def __call__(self) -> float:
        return self.now


def _gateway(rec: Recorder, clock: FakeClock, **cfg) -> Gateway:
    return Gateway(make_settings(**cfg), transport=httpx.MockTransport(rec), sleep=clock.sleep, clock=clock)


@pytest.mark.parametrize("status", [429, 503, 400, 403])
def test_refusal_is_waited_out_with_jitter_whatever_the_status(status):
    clock = FakeClock()
    rec = Recorder([refusal(status), refusal(status), refusal(status), completion("{}")])
    gw = _gateway(rec, clock, llm_max_retries=1)  # more refusals than retries: refusals are not retries
    res = gw.chat(purpose="rubric_extract", model="gemma-4-26b-a4b", messages=[{"role": "user", "content": "x"}],
                  max_tokens=10)
    entry = gw.calls[0]
    assert res.finish_reason == "stop" and len(gw.calls) == 1 and len(rec.requests) == 4
    assert entry["concurrency_waits"] == 3 and entry["http_attempts"] == 1 and entry["error_code"] is None
    assert entry["concurrency_wait_seconds"] == pytest.approx(sum(clock.sleeps), abs=1e-3)
    for i, s in enumerate(clock.sleeps):  # exponential back-off with jitter 0.5-1.5x
        assert 0.5 * 2 ** i <= s <= 1.5 * 2 ** i


def test_refusal_honours_retry_after():
    clock = FakeClock()
    rec = Recorder([refusal(429, "7"), completion("{}")])
    gw = _gateway(rec, clock)
    gw.chat(purpose="ocr_main", model="lightonocr-3-4b", messages=[{"role": "user", "content": "x"}], max_tokens=10)
    assert clock.sleeps == [7.0] and gw.calls[0]["concurrency_waits"] == 1


def test_refusal_stops_at_the_total_wait_window():
    clock = FakeClock()
    rec = Recorder(lambda body, i: refusal(429, "30"))
    gw = _gateway(rec, clock, llm_max_wait_seconds=100)
    with pytest.raises(GatewayError) as err:
        gw.chat(purpose="rubric_extract", model="gemma-4-26b-a4b", messages=[{"role": "user", "content": "x"}],
                max_tokens=10)
    assert err.value.code == "LLMTHING_CONCURRENCY_WAIT_EXCEEDED"
    assert sum(clock.sleeps) < 100 and gw.calls[0]["concurrency_waits"] == 3


def test_refusals_do_not_count_toward_the_extraction_ceiling():
    clock = FakeClock()
    content = run_files("1-gemma-nothink")[0]
    rec = Recorder([refusal(), refusal(503), completion(content)])
    cfg = make_settings()
    gw = Gateway(cfg, transport=httpx.MockTransport(rec), sleep=clock.sleep, clock=clock)
    ex = extract_rubric(gw, build_context(base_pages(), amendments(), cfg), cfg)
    assert len(ex.calls) == 1 and ex.session.remaining == 2 and ex.calls[0]["outcome"] == "ok"


def test_ocr_readers_wait_out_refusals(tmp_path: Path):
    pdf = scanned_pdf(tmp_path / "scan.pdf", ["Last date 28.10.2026"])
    seen: dict[str, int] = {}

    def script(body, _i):
        seen[body["model"]] = seen.get(body["model"], 0) + 1
        if seen[body["model"]] == 1:
            return refusal()
        return completion("Last date 28.10.2026", model=body["model"])

    clock = FakeClock()
    rec = Recorder(script)
    gw = _gateway(rec, clock)
    res = page_reader.read_page(str(pdf), 0, "", gw, tesseract=lambda *_a: "")
    assert res["method"] == "read2" and res["unconfirmed"] == []
    assert sorted(c["concurrency_waits"] for c in gw.calls) == [1, 1] and len(gw.calls) == 2


def test_in_flight_requests_are_capped_per_process_across_gateways():
    state = {"now": 0, "max": 0}
    lock = threading.Lock()

    def handler(request):
        with lock:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(0.05)
        with lock:
            state["now"] -= 1
        return completion("{}")

    cfg = make_settings(rubric_max_inflight=2)
    gateways = [Gateway(cfg, transport=httpx.MockTransport(handler)) for _ in range(3)]

    def one(gw):
        gw.chat(purpose="ocr_main", model="lightonocr-3-4b", messages=[{"role": "user", "content": "x"}], max_tokens=5)

    threads = [threading.Thread(target=one, args=(gateways[i % 3],)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert state["max"] == 2


def test_max_inflight_setting(monkeypatch):
    from backend.app import settings as settings_module

    assert settings_module.Settings.from_env().rubric_max_inflight == 6
    monkeypatch.setenv("RUBRIC_MAX_INFLIGHT", "0")
    with pytest.raises(ValueError, match="RUBRIC_MAX_INFLIGHT"):
        settings_module.Settings.from_env()
    assert json.dumps({"ok": True})
