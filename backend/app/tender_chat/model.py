"""The chat model call: LLMThing only (chat-completions tool calling), ``qwen3.8-27b`` by default."""
from __future__ import annotations

import os
import time
from typing import Any

import httpx

from ..credentials import CredentialError, resolve_llmthing_auth
from ..settings import USER_AGENT, settings

DEFAULT_MODEL = "qwen3.8-27b"
RETRYABLE = {429, 502, 503, 504}


class ModelError(RuntimeError):
    pass


def model_name() -> str:
    return os.environ.get("TENDER_CHAT_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL


def call_model(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None) -> dict[str, Any]:
    """One chat completion; returns the assistant message ({content, tool_calls?})."""
    try:
        auth = resolve_llmthing_auth(settings)
    except CredentialError as error:
        raise ModelError(str(error)) from error
    payload: dict[str, Any] = {"model": model_name(), "messages": messages, "max_tokens": 1200, "temperature": 0.3,
                               "think": False, "chat_template_kwargs": {"enable_thinking": False}}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    deadline = time.monotonic() + 180
    with httpx.Client(base_url=auth.base_url, timeout=httpx.Timeout(120, connect=15),
                      headers={"Authorization": f"Bearer {auth.api_key}", "User-Agent": USER_AGENT}) as http:
        attempt = 0
        while True:
            attempt += 1
            try:
                r = http.post("/chat/completions", json=payload)
            except httpx.HTTPError as error:
                if attempt >= 3 or time.monotonic() > deadline:
                    raise ModelError(f"The model could not be reached ({type(error).__name__}).") from error
                time.sleep(2 * attempt)
                continue
            if r.status_code in RETRYABLE and attempt < 4 and time.monotonic() < deadline:
                try:
                    wait = float(r.headers.get("Retry-After", 3 * attempt))
                except ValueError:
                    wait = 3 * attempt
                time.sleep(min(max(wait, 1), 20))
                continue
            if r.status_code != 200:
                raise ModelError(f"The model answered HTTP {r.status_code}.")
            try:
                return r.json()["choices"][0]["message"]
            except (ValueError, KeyError, IndexError, TypeError) as error:
                raise ModelError("The model's answer could not be read.") from error
