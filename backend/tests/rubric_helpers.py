"""Shared helpers for the rubric pipeline tests: mocked LLMThing transport, Bihar bake-off fixtures, PDFs.

No test makes a live call: every request goes to an httpx.MockTransport handler.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

import httpx
import pymupdf

from backend.app import settings as settings_module
from backend.app.rubric.doc_extract import read_text_file
from backend.app.rubric.gateway import Gateway

FIXTURES = Path(__file__).parent / "fixtures" / "bihar_bakeoff"
TEST_KEY = "llm_sk_test-only-not-a-real-key-0123456789"
RFP_NAME = "Bihar-ITES-RFP.pdf"
# Real usage figures of the three bake-off calls (response.json), used to replay them faithfully.
RUN_META = {
    "1-gemma-nothink": {"finish_reason": "stop", "usage": {"prompt_tokens": 7004, "completion_tokens": 4769,
                                                           "total_tokens": 11773, "completion_tokens_details": {"reasoning_tokens": 0}}},
    "2-gemma-think": {"finish_reason": "stop", "usage": {"prompt_tokens": 7002, "completion_tokens": 8923,
                                                         "total_tokens": 15925, "completion_tokens_details": {"reasoning_tokens": 3314}}},
    "3-gemma-think-repeat": {"finish_reason": "length", "usage": {"prompt_tokens": 7002, "completion_tokens": 20000,
                                                                  "total_tokens": 27002, "completion_tokens_details": {"reasoning_tokens": 19999}}},
}


def make_settings(tmp_path: Path | None = None, **changes: Any):
    # Tests written for the PR #1 configuration pin it; tests of the newer defaults override these.
    values = {"llm_api_key": TEST_KEY, "llm_base_url": "https://llmthing.test/v1", "llm_max_retries": 1,
              "llm_max_wait_seconds": 30, "llm_timeout_seconds": 5,
              "rubric_mode": "single", "rubric_first_think": True, "rubric_tq_images": False,
              "rubric_harvest": False, "rubric_staff": False, "rubric_file_roles": False, "rubric_second_opinion": False, "rubric_commercial_financial": False}
    if tmp_path is not None:
        values["job_root"] = tmp_path / "jobs"
    values.update(changes)
    return replace(settings_module.settings, **values)


def run_files(run: str) -> tuple[str, str]:
    d = FIXTURES / "runs" / run
    return (d / "content.txt").read_text(), (d / "reasoning.txt").read_text()


def completion(content: str = "", reasoning: str = "", finish: str = "stop", usage: dict | None = None,
               model: str = "gemma-4-26b-a4b") -> httpx.Response:
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if reasoning:
        msg["reasoning_content"] = reasoning
    return httpx.Response(200, json={"model": model, "choices": [{"finish_reason": finish, "message": msg}],
                                     "usage": usage or {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}})


def replay(run: str) -> httpx.Response:
    content, reasoning = run_files(run)
    return completion(content, reasoning, RUN_META[run]["finish_reason"], RUN_META[run]["usage"])


class Recorder:
    """A MockTransport handler that answers from a script and records every request body and header."""

    def __init__(self, script: Callable[[dict, int], httpx.Response] | list[httpx.Response]):
        self.script = script
        self.requests: list[dict] = []
        self.headers: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        self.headers.append(dict(request.headers))
        if callable(self.script):
            return self.script(body, len(self.requests) - 1)
        return self.script[len(self.requests) - 1]

    def gateway(self, config=None, on_call=None) -> Gateway:
        return Gateway(config or make_settings(), transport=httpx.MockTransport(self), on_call=on_call,
                       sleep=lambda _s: None)


def source_pages() -> dict[int, str]:
    return {int(k): v for k, v in json.loads((FIXTURES / "source_pages.json").read_text()).items()}


def base_pages() -> list[dict]:
    return [{"file": RFP_NAME, "page": n, "text": t, "typed": t, "method": "digital"}
            for n, t in sorted(source_pages().items())]


def amendment_paths() -> list[Path]:
    return sorted((FIXTURES / "amendments").glob("*.txt"))


def amendments() -> list[tuple[str, list[dict]]]:
    return [(p.name, read_text_file(p)) for p in amendment_paths()]


def bihar_like_pdf(path: Path) -> Path:
    """A 13-page PDF whose pages 7, 8 and 10-13 carry the real RFP text (other pages: typed filler)."""
    pages = source_pages()
    doc = pymupdf.open()
    for n in range(1, 14):
        page = doc.new_page(width=595, height=1400)
        text = pages.get(n) or (f"Page {n} of the request for proposal. General instructions to bidders, "
                                f"definitions and the background of the project are described on this page.")
        # the base-14 font has no glyph for the private-use bullet the real PDF uses; draw a normal bullet instead
        page.insert_textbox(pymupdf.Rect(20, 20, 575, 1380), text.replace("\uf0b7", "\u2022"), fontsize=7)
    doc.save(path)
    doc.close()
    return path


def scanned_pdf(path: Path, lines: list[str]) -> Path:
    """A one-page PDF with no text layer: the text is drawn into an image."""
    src = pymupdf.open()
    page = src.new_page(width=595, height=842)
    y = 80
    for line in lines:
        page.insert_text((60, y), line, fontsize=14)
        y += 30
    pix = page.get_pixmap(dpi=100)
    src.close()
    out = pymupdf.open()
    p = out.new_page(width=595, height=842)
    p.insert_image(p.rect, stream=pix.tobytes("png"))
    out.save(path)
    out.close()
    return path
