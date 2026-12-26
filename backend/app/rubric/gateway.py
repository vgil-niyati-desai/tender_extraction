"""Synchronous LLMThing chat gateway for the rubric pipeline.

Request quirks follow iTES ``ites-cli/lib/llm.py::_call_llmthing``: ``think`` plus
``chat_template_kwargs.enable_thinking``, ``response_format: json_object`` with a resend without it when the
gateway rejects that field, and bounded waits on 503/429 using Retry-After. Unlike iTES, this gateway never
doubles ``max_tokens`` or switches thinking off by itself: those decisions are made (and counted) by the
extraction policy in ``extract.py`` so the 3-call ceiling holds.

Every logical call is recorded in telemetry (purpose, model, thinking, limits, HTTP attempts, finish_reason,
token usage). Prompts, page images, responses and the credential are never recorded.
"""
from __future__ import annotations

import json
import random
import re
import threading
import time
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any, Callable

import httpx

from ..credentials import CredentialError, resolve_llmthing_auth
from ..settings import USER_AGENT, Settings, settings

RETRYABLE = {429, 502, 503, 504, 520, 521, 522, 523, 524}  # 52x: the proxy in front could not reach the server for a moment
# The gateway refusing a request because the app is at its concurrency limit, whatever the status code. Nothing ran:
# it is waited out (with jitter, honouring Retry-After) within the total wait window, outside the retry count.
_CONCURRENCY = re.compile(r"concurren|limited to \d+ (?:concurrent|simultaneous|parallel)", re.I)
_INFLIGHT: dict[int, threading.BoundedSemaphore] = {}
_INFLIGHT_LOCK = threading.Lock()


def inflight_limit(limit: int) -> threading.BoundedSemaphore:
    """One semaphore per process (shared by every Gateway): caps this process's in-flight LLMThing requests."""
    with _INFLIGHT_LOCK:
        return _INFLIGHT.setdefault(limit, threading.BoundedSemaphore(limit))


def _concurrency_refusal(response: httpx.Response) -> bool:
    if response.status_code < 400:
        return False
    text = response.text[:2000]
    return bool(_CONCURRENCY.search(text))


class GatewayError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int | None = None):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


@dataclass
class CallResult:
    content: str
    reasoning: str
    finish_reason: str | None
    usage: dict[str, int]
    telemetry: dict[str, Any] = field(default_factory=dict)


_MODEL_UNAVAILABLE = re.compile(r"(?i)cannot load|not loaded|unknown model|model .{0,40}not (?:found|available)")


def _invalid_detail(response: httpx.Response) -> str:
    """A short, secret-free description of a 200 response that carries no completion (kept in telemetry)."""
    try:
        body = response.json()
    except ValueError:
        return f"non-JSON body, {len(response.content)} bytes, content-type {response.headers.get('content-type', '?')}"
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        err = body["error"]
        return f"error {str(err.get('code') or err.get('type') or '?')[:60]}: {str(err.get('message') or '')[:160]}"
    keys = sorted(body)[:8] if isinstance(body, dict) else type(body).__name__
    return f"JSON without choices (keys: {keys})"


def _usage(data: dict[str, Any]) -> dict[str, int]:
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    out = {k: usage[k] for k in ("prompt_tokens", "completion_tokens", "total_tokens") if isinstance(usage.get(k), int)}
    details = usage.get("completion_tokens_details")
    reasoning = details.get("reasoning_tokens") if isinstance(details, dict) else usage.get("reasoning_tokens")
    if isinstance(reasoning, int):
        out["reasoning_tokens"] = reasoning
    return out


class Gateway:
    def __init__(
        self,
        config: Settings = settings,
        transport: httpx.BaseTransport | None = None,
        on_call: Callable[[dict[str, Any]], None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.config = config
        try:
            auth = resolve_llmthing_auth(config)
        except CredentialError as error:
            raise GatewayError(error.code, str(error)) from error
        self.auth_mode = auth.mode
        self.base_url = auth.base_url
        self._http = httpx.Client(
            base_url=auth.base_url,
            headers={"Authorization": f"Bearer {auth.api_key}", "User-Agent": USER_AGENT},
            timeout=httpx.Timeout(config.llm_timeout_seconds, connect=15.0),
            transport=transport,
        )
        self._limit = inflight_limit(config.rubric_max_inflight)
        self._clock = clock
        self._lock = threading.Lock()
        self._on_call = on_call
        self._sleep = sleep
        self.calls: list[dict[str, Any]] = []
        self.gaps: list[dict[str, Any]] = []  # questions that stayed without an answer (``unanswered.note_gap``)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "Gateway":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    @staticmethod
    def _retry_after(response: httpx.Response, attempt: int) -> float:
        value = response.headers.get("retry-after")
        if value:
            try:
                return min(max(float(value), 0.0), 30.0)
            except ValueError:
                try:
                    return min(max(parsedate_to_datetime(value).timestamp() - time.time(), 0.0), 30.0)
                except (TypeError, ValueError, OverflowError):
                    pass
        return min(2.0 ** attempt, 30.0)

    @staticmethod
    def _error(response: httpx.Response) -> GatewayError:
        code, message = f"http_{response.status_code}", f"LLMThing returned HTTP {response.status_code}."
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            code = str(body["error"].get("code") or code)
            message = str(body["error"].get("message") or message)[:300]
        return GatewayError(code, message, response.status_code)

    def _record(self, entry: dict[str, Any]) -> None:
        with self._lock:
            self.calls.append(entry)
        if self._on_call:
            self._on_call(entry)

    def chat(
        self,
        *,
        purpose: str,
        model: str,
        messages: list[dict[str, Any]],
        max_tokens: int,
        temperature: float = 0.0,
        seed: int | None = 42,
        think: bool = False,
        json_mode: bool = False,
        top_p: float | None = None,
        section: str | None = None,
        give_up_if_unavailable: bool = False,
    ) -> CallResult:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "think": think,
            "chat_template_kwargs": {"enable_thinking": bool(think)},
        }
        if top_p is not None:
            payload["top_p"] = top_p
        if seed is not None and temperature == 0.0:
            payload["seed"] = seed
        if "qwen" in model.lower() and temperature == 0.0:
            payload["presence_penalty"] = 0.15
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        entry: dict[str, Any] = {
            "purpose": purpose,
            "section": section,
            "model": model,
            "think": think,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "started_at": time.time(),
            "http_attempts": 0,
            "http_status": None,
            "finish_reason": None,
            "usage": {},
            "error_code": None,
        }
        started = self._clock()
        deadline = started + self.config.llm_max_wait_seconds
        retries = 0
        waits, waited = 0, 0.0
        try:
            while True:
                entry["http_attempts"] += 1
                try:
                    with self._limit:
                        response = self._http.post("/chat/completions", json=payload)
                except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as error:
                    if retries >= self.config.llm_max_retries or self._clock() >= deadline:
                        raise GatewayError(
                            "LLMTHING_TRANSPORT_ERROR", "The LLMThing request failed (network or timeout)."
                        ) from error
                    retries += 1
                    self._sleep(min(2.0 ** retries, 30.0))
                    continue
                entry["http_status"] = response.status_code
                if _concurrency_refusal(response):  # refused before running: wait, never a retry or a call
                    retry_after = response.headers.get("retry-after")
                    delay = self._retry_after(response, waits) if retry_after else \
                        min(2.0 ** waits, 30.0) * random.uniform(0.5, 1.5)
                    if self._clock() + delay >= deadline:
                        raise GatewayError("LLMTHING_CONCURRENCY_WAIT_EXCEEDED",
                                           "LLMThing stayed at the app's concurrency limit for the whole wait window.",
                                           response.status_code)
                    waits += 1
                    entry["concurrency_waits"] = waits
                    waited += delay
                    entry["concurrency_wait_seconds"] = round(waited, 3)
                    entry["http_attempts"] -= 1  # a refused request is not an attempt
                    self._sleep(delay)
                    continue
                if response.status_code == 400 and "response_format" in payload and "response_format" in response.text:
                    payload.pop("response_format")  # iTES quirk: some models reject it before running
                    entry["response_format_dropped"] = True
                    continue
                if response.status_code == 400 and "seed" in payload and "seed" in response.text:
                    payload.pop("seed")
                    continue
                if response.status_code == 400 and "presence_penalty" in payload and "presence_penalty" in response.text:
                    payload.pop("presence_penalty")
                    continue
                if give_up_if_unavailable and response.status_code >= 400 and \
                        _MODEL_UNAVAILABLE.search(response.text[:2000]):
                    entry["http_status"] = response.status_code  # no room for this model now: no retry
                    raise GatewayError("LLMTHING_MODEL_UNAVAILABLE",
                                       f"LLMThing cannot run {model} now ({_invalid_detail(response)}).")
                if response.status_code in RETRYABLE or response.status_code >= 500:
                    delay = self._retry_after(response, retries)
                    if response.status_code >= 500 and response.status_code != 503 and not response.headers.get("retry-after"):
                        delay = max(delay, min(5.0 * 4.0 ** retries, 60.0))  # the model's process died: it needs a while to come back
                    if retries < self.config.llm_max_retries and self._clock() + delay < deadline:
                        retries += 1
                        self._sleep(delay)
                        continue
                    raise self._error(response)
                if response.status_code >= 400:
                    raise self._error(response)
                try:
                    data = response.json()
                    choice = data["choices"][0]
                    message = choice.get("message") or {}
                except (ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
                    # A 200 without a completion (an error object, or a body cut off by a timeout upstream). iTES's
                    # _call retries this; so does the gateway, within the same retry and time budget as a 503.
                    detail = _invalid_detail(response)
                    entry.setdefault("invalid_responses", []).append(detail)
                    if give_up_if_unavailable and _MODEL_UNAVAILABLE.search(detail):  # optional step: no retry
                        raise GatewayError("LLMTHING_MODEL_UNAVAILABLE",
                                           f"LLMThing cannot run {model} now ({detail}).") from error
                    if retries < self.config.llm_max_retries and self._clock() < deadline:
                        retries += 1
                        self._sleep(min(2.0 ** retries, 30.0))
                        continue
                    raise GatewayError("LLMTHING_INVALID_RESPONSE",
                                       f"LLMThing returned no completion ({detail}).") from error
                content = message.get("content") or ""
                reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
                entry["finish_reason"] = choice.get("finish_reason")
                entry["usage"] = _usage(data)
                entry["content_chars"] = len(content)
                entry["reasoning_chars"] = len(reasoning)
                if isinstance(data.get("model"), str):
                    entry["response_model"] = data["model"]
                return CallResult(content, reasoning, entry["finish_reason"], entry["usage"], entry)
        except GatewayError as error:
            entry["error_code"] = error.code
            raise
        finally:
            entry["duration_seconds"] = round(self._clock() - started, 3)
            self._record(entry)


def parse_json_lenient(text: str) -> dict[str, Any]:
    """iTES ``_parse_json_lenient``: strip code fences, else take the outermost {...}."""
    import re

    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    try:
        value = json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", t)
        if not m:
            raise ValueError("The model did not return a JSON object.")
        value = json.loads(m.group(0))
    if not isinstance(value, dict):
        raise ValueError("The model did not return a JSON object.")
    return value
