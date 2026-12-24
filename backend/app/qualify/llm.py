"""LLMThing access for the qualify pipeline (the rubric pipeline's Gateway, reused unchanged).

``QualifyLLM(enabled=False)`` is the ``--no-llm`` diagnostic switch: every method returns its "nothing" value
without a network call, so the pipeline code path is the same in both modes.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any

from ..rubric.gateway import Gateway, GatewayError, parse_json_lenient
from ..settings import settings

FAST_MODEL = "gemma-4-26b-a4b"   # classification, query expansion, project shortlist, fact extraction
JUDGE_MODEL = "qwen3.8-27b"      # similarity / experience judgement


MOST_TOKENS = 16000  # of one answer


class LLMDisabled(RuntimeError):
    pass


class QualifyLLM:
    def __init__(self, enabled: bool = True, gateway: Gateway | None = None, judge_model: str = JUDGE_MODEL,
                 fast_model: str = FAST_MODEL, unguarded: str = ""):
        self.enabled = enabled
        # why this run shows on purpose what the rules alone say (tests, rule measurements): only then may a Meets pass without
        # the last check (stand.py). Never set by the app or the command line: without a model no row reads Meets
        self.unguarded = unguarded
        self._gateway = gateway
        self.judge_model = judge_model
        self.fast_model = fast_model
        self.errors: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    @property
    def gateway(self) -> Gateway:
        if not self.enabled:
            raise LLMDisabled("LLM calls are disabled (--no-llm)")
        if self._gateway is None:
            self._gateway = Gateway(settings)
        return self._gateway

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self._gateway.calls if self._gateway is not None else []

    def close(self) -> None:
        if self._gateway is not None:
            self._gateway.close()

    def json_call(self, purpose: str, system: str, user: str, *, model: str | None = None, max_tokens: int = 2000,
                  section: str | None = None) -> dict[str, Any] | None:
        """One JSON-mode call (one repair retry on unparsable output). None when disabled or failed."""
        if not self.enabled:
            return None
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        for attempt in range(2):
            try:
                result = self.gateway.chat(purpose=f"qualify_{purpose}", model=model or self.fast_model,
                                           messages=messages, max_tokens=max_tokens, json_mode=True, section=section)
            except GatewayError as error:
                with self._lock:
                    self.errors.append({"purpose": purpose, "section": section, "code": error.code,
                                        "message": str(error)[:200], "at": time.time()})
                return None
            try:
                return parse_json_lenient(result.content)
            except (ValueError, json.JSONDecodeError):
                if attempt == 0 and str(getattr(result, "finish_reason", "")) == "length":
                    max_tokens = min(2 * max_tokens, MOST_TOKENS)  # cut off in the middle: the same question with more room, not a repair under the same limit
                    continue
                if attempt == 0:
                    messages = messages + [{"role": "assistant", "content": result.content[:4000]},
                                           {"role": "user", "content": "That was not a single valid JSON object. "
                                                                       "Reply with only the JSON object."}]
                    continue
                with self._lock:
                    self.errors.append({"purpose": purpose, "section": section, "code": "invalid_json"})
        return None

    def metrics(self) -> dict[str, Any]:
        calls = self.calls
        by_purpose: dict[str, int] = {}
        by_model: dict[str, int] = {}
        tokens = {"prompt_tokens": 0, "completion_tokens": 0}
        seconds_by_purpose: dict[str, float] = {}
        for c in calls:
            by_purpose[c["purpose"]] = by_purpose.get(c["purpose"], 0) + 1
            seconds_by_purpose[c["purpose"]] = round(seconds_by_purpose.get(c["purpose"], 0.0)
                                                     + float(c.get("duration_seconds") or 0), 1)
            by_model[c["model"]] = by_model.get(c["model"], 0) + 1
            for k in tokens:
                tokens[k] += int(c.get("usage", {}).get(k) or 0)
        return {"enabled": self.enabled, "calls": len(calls), "by_purpose": by_purpose,
                "seconds_by_purpose": seconds_by_purpose, "by_model": by_model,
                "tokens": tokens, "seconds": round(sum(c.get("duration_seconds") or 0 for c in calls), 2),
                "errors": self.errors}
