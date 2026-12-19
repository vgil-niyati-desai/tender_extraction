from __future__ import annotations

import asyncio
import hashlib
import json
from .finding_ledger import raw_response_recorder
import logging
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, TypeVar
from uuid import uuid4

import httpx
from pydantic import BaseModel

try:
    import tomllib
except ImportError:  # Python 3.10
    import tomli as tomllib

from .settings import Settings, settings

T = TypeVar("T", bound=BaseModel)
RETRYABLE_STATUSES = {429, 502, 503, 504}
logger = logging.getLogger(__name__)
_METRICS_WRITE_LOCK = threading.Lock()
_ANALYSIS_CONTEXT: ContextVar[dict | None] = ContextVar("primary_analysis_context", default=None)


def _request_limiter(limit: int) -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    loop_limits = getattr(loop, "_llmthing_request_limiters", None)
    if loop_limits is None:
        loop_limits = {}
        setattr(loop, "_llmthing_request_limiters", loop_limits)
    return loop_limits.setdefault(limit, asyncio.Semaphore(limit))


class LLMThingError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int | None = None):
        super().__init__(message)
        self.code = code
        self.status_code = status_code

    @property
    def fatal_for_job(self) -> bool:
        if self.status_code in {401, 403, 404, 429, 502, 503, 504}:
            return True
        return self.code in {
            "LLMTHING_NOT_CONFIGURED",
            "LLMTHING_TRANSPORT_ERROR",
            "LLMTHING_RETRY_EXHAUSTED",
            "LLMTHING_INVALID_BASE_URL",
            "MODEL_NOT_FOUND",
            "MODEL_MISSING_COMPLETION",
            "MODEL_MISSING_VISION",
            "MODEL_CONTEXT_UNAVAILABLE",
            "LLMTHING_INVALID_MODELS",
            "model_required",
            "invalid_json",
            "wrong_endpoint",
            "tools_not_supported",
            "images_not_supported",
            "thinking_not_supported",
        }


def _resolve_profile_auth(config: Settings) -> tuple[str, str, str]:
    if config.llm_api_key:
        return (
            config.llm_base_url or "https://llmthing.vanshraja.me/v1",
            config.llm_api_key,
            "app_key",
        )

    try:
        profile_data = tomllib.loads(
            config.llm_cli_config_path.read_text(encoding="utf-8")
        )
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise LLMThingError(
            "LLMTHING_NOT_CONFIGURED",
            "Configure LLMTHING_API_KEY or a local LLMThing CLI profile.",
        ) from error

    profiles = profile_data.get("profiles")
    default_profile = profile_data.get("default")
    profile_name = config.llm_cli_profile or default_profile
    profile = profiles.get(profile_name) if isinstance(profiles, dict) else None
    if not isinstance(profile, dict):
        raise LLMThingError(
            "LLMTHING_PROFILE_NOT_FOUND",
            "The configured LLMThing CLI profile was not found.",
        )
    token = profile.get("token")
    profile_url = profile.get("url")
    if not isinstance(token, str) or not token.strip() or not isinstance(profile_url, str):
        raise LLMThingError(
            "LLMTHING_PROFILE_INVALID",
            "The configured LLMThing CLI profile is missing required authentication settings.",
        )
    base_url = config.llm_base_url or profile_url.rstrip("/")
    if not base_url.endswith("/v1"):
        base_url += "/v1"
    return base_url, token.strip(), "cli_profile"


class LLMThingClient:
    @contextmanager
    def primary_analysis_context(self, segment_id, pages, max_tokens, retry_count=0):
        token = _ANALYSIS_CONTEXT.set({
            "segment_id": str(segment_id),
            "pages": sorted({page["page_number"] for page in pages}),
            "source_chars": sum(len(json.dumps(page, ensure_ascii=False)) for page in pages),
            "max_output_tokens": max_tokens,
            "thinking_requested": False,
            "split_depth": str(segment_id).count(".s"),
            "truncation_retry_count": retry_count,
            "source_ranges": [
                {key: page[key] for key in ("page_number", "source_start", "source_end", "source_length")
                 if key in page} for page in pages
            ],
        })
        try:
            yield
        finally:
            _ANALYSIS_CONTEXT.reset(token)

    def __init__(
        self,
        config: Settings = settings,
        transport: httpx.AsyncBaseTransport | None = None,
        model_name: str | None = None,
        cache_directory: Path | None = None,
        metrics_path: Path | None = None,
    ):
        self.config = config
        self.model = config.llm_model if model_name is None else model_name
        self.stage = "initializing"
        self.cache_directory = cache_directory
        self.metrics_path = metrics_path
        self._cache_locks: dict[Path, asyncio.Lock] = {}
        self.request_metrics: list[dict[str, Any]] = []
        if metrics_path is not None and metrics_path.is_file():
            try:
                stored_metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as error:
                raise LLMThingError(
                    "LLMTHING_METRICS_INVALID",
                    "The saved LLMThing request metrics could not be read.",
                ) from error
            if not isinstance(stored_metrics, list) or not all(
                isinstance(item, dict) for item in stored_metrics
            ):
                raise LLMThingError(
                    "LLMTHING_METRICS_INVALID",
                    "The saved LLMThing request metrics have an invalid format.",
                )
            self.request_metrics = stored_metrics
        if not self.model:
            raise LLMThingError(
                "LLMTHING_MODEL_NOT_CONFIGURED",
                "Configure a model for this LLMThing role.",
            )
        resolved_base_url, credential, self.auth_mode = _resolve_profile_auth(config)
        try:
            base_url = httpx.URL(resolved_base_url)
        except (httpx.InvalidURL, ValueError) as error:
            raise LLMThingError(
                "LLMTHING_INVALID_BASE_URL",
                "Configure a valid LLMTHING_BASE_URL.",
            ) from error
        if (
            base_url.scheme not in {"http", "https"}
            or not base_url.host
            or base_url.username
            or base_url.password
            or base_url.query
            or base_url.fragment
        ):
            raise LLMThingError(
                "LLMTHING_INVALID_BASE_URL",
                "Configure an HTTP(S) LLMTHING_BASE_URL without embedded credentials or query values.",
            )
        timeout = httpx.Timeout(config.llm_timeout_seconds, connect=15.0)
        self.http = httpx.AsyncClient(
            base_url=resolved_base_url,
            headers={"Authorization": f"Bearer {credential}"},
            timeout=timeout,
            transport=transport,
        )

    async def close(self) -> None:
        await self.http.aclose()

    def set_stage(self, stage: str) -> None:
        self.stage = stage

    def _cache_path(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None,
    ) -> tuple[Path, str] | None:
        if (
            self.cache_directory is None
            or method.upper() != "POST"
            or path not in {"/tokenize", "/chat/completions"}
            or payload is None
        ):
            return None
        encoded = json.dumps(
            {
                "model": self.model,
                "base_url": str(self.http.base_url),
                "method": method.upper(),
                "path": path,
                "payload": payload,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        digest = hashlib.sha256(encoded).hexdigest()
        return self.cache_directory / f"{digest}.json", digest

    def _persist_metrics(self) -> None:
        if self.metrics_path is None:
            return
        with _METRICS_WRITE_LOCK:
            self.metrics_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.metrics_path.with_name(
                f".{uuid4().hex[:8]}.tmp"
            )
            temporary.write_text(
                json.dumps(self.request_metrics, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            try:
                for attempt in range(3):
                    try:
                        temporary.replace(self.metrics_path)
                        break
                    except PermissionError:
                        if attempt == 2:
                            raise
                        time.sleep(0.05 * (attempt + 1))
            finally:
                temporary.unlink(missing_ok=True)

    def _discard_cache(
        self,
        method: str,
        path: str,
        payload: dict[str, Any],
    ) -> None:
        cache = self._cache_path(method, path, payload)
        if cache is None:
            return
        cache_path, _ = cache
        if cache_path.exists():
            cache_path.unlink()

    @staticmethod
    def _retry_delay(response: httpx.Response, attempt: int) -> float:
        value = response.headers.get("retry-after")
        if value:
            try:
                return max(0.0, float(value))
            except ValueError:
                try:
                    date = parsedate_to_datetime(value)
                    return max(0.0, date.timestamp() - time.time())
                except (TypeError, ValueError, OverflowError):
                    pass
        return min(2**attempt, 30.0)

    @staticmethod
    def _response_error(response: httpx.Response) -> LLMThingError:
        code = f"http_{response.status_code}"
        message = f"LLMThing returned HTTP {response.status_code}."
        try:
            payload = response.json()
        except (json.JSONDecodeError, ValueError):
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
            error = payload["error"]
            code = str(error.get("code") or code)
            message = str(error.get("message") or message)[:500]
        return LLMThingError(code, message, response.status_code)

    async def _json_request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cache = self._cache_path(method, path, payload)
        if cache is None:
            return await self._json_request_impl(method, path, payload)
        lock = self._cache_locks.setdefault(cache[0], asyncio.Lock())
        async with lock:
            return await self._json_request_impl(method, path, payload)

    async def _json_request_impl(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cache = self._cache_path(method, path, payload)
        if cache is not None:
            cache_path, request_hash = cache
            if cache_path.is_file():
                try:
                    cached = json.loads(cache_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as error:
                    raise LLMThingError(
                        "LLMTHING_CACHE_INVALID",
                        "A saved LLMThing response cache entry could not be read.",
                    ) from error
                response_data = cached.get("response") if isinstance(cached, dict) else None
                if (
                    not isinstance(cached, dict)
                    or cached.get("version") != 1
                    or cached.get("request_hash") != request_hash
                    or not isinstance(response_data, dict)
                ):
                    raise LLMThingError(
                        "LLMTHING_CACHE_INVALID",
                        "A saved LLMThing response cache entry failed integrity checks.",
                    )
                self.request_metrics.append(
                    {
                        "request_id": uuid4().hex,
                        "role_model": self.model,
                        "stage": self.stage,
                        "method": method.upper(),
                        "endpoint": path,
                        "cache_hit": True,
                        "http_attempts": 0,
                        "started_at": time.time(),
                        "duration_seconds": 0.0,
                    }
                )
                if _ANALYSIS_CONTEXT.get() is not None:
                    self.request_metrics[-1]["primary_analysis"] = dict(_ANALYSIS_CONTEXT.get())
                    self.request_metrics[-1]["usage"] = response_data.get("usage")
                self._persist_metrics()
                return response_data

        deadline = time.monotonic() + self.config.llm_max_wait_seconds
        last_error: Exception | None = None
        request_id = uuid4().hex
        retry_delay_seconds = 0.0
        attempts: list[dict[str, Any]] = []
        for attempt in range(self.config.llm_max_retries + 1):
            request_budget = min(
                self.config.llm_timeout_seconds,
                deadline - time.monotonic(),
            )
            if request_budget <= 0:
                raise LLMThingError(
                    "LLMTHING_TRANSPORT_ERROR",
                    "The LLMThing request exceeded its retry time budget.",
                ) from last_error
            metric: dict[str, Any] = {
                "request_id": request_id,
                "role_model": self.model,
                "stage": self.stage,
                "method": method.upper(),
                "endpoint": path,
                "cache_hit": False,
                "attempt": attempt + 1,
                "started_at": time.time(),
                "http_status": None,
                "duration_seconds": None,
                "retry_delay_seconds": 0.0,
                "error_code": None,
                "usage": None,
            }
            if _ANALYSIS_CONTEXT.get() is not None:
                metric["primary_analysis"] = dict(_ANALYSIS_CONTEXT.get())
            self.request_metrics.append(metric)
            self._persist_metrics()
            request_started = time.monotonic()
            try:
                async with _request_limiter(
                    self.config.llm_max_concurrent_requests
                ):
                    response = await asyncio.wait_for(
                        self.http.request(method, path, json=payload),
                        timeout=request_budget,
                    )
            except (
                TimeoutError,
                httpx.TimeoutException,
                httpx.NetworkError,
                httpx.RemoteProtocolError,
            ) as error:
                metric["duration_seconds"] = round(
                    time.monotonic() - request_started, 3
                )
                metric["error_code"] = "LLMTHING_TRANSPORT_ERROR"
                self._persist_metrics()
                last_error = error
                if attempt >= self.config.llm_max_retries or time.monotonic() >= deadline:
                    raise LLMThingError(
                        "LLMTHING_TRANSPORT_ERROR",
                        "The LLMThing request failed due to a network or timeout error.",
                    ) from error
                delay = min(2**attempt, 30.0, max(0.0, deadline - time.monotonic()))
                if delay <= 0 or time.monotonic() + delay >= deadline:
                    raise LLMThingError(
                        "LLMTHING_TRANSPORT_ERROR",
                        "The LLMThing request exceeded its retry time budget.",
                    ) from error
                metric["retry_delay_seconds"] = delay
                retry_delay_seconds += delay
                self._persist_metrics()
                await asyncio.sleep(delay)
                continue

            metric["http_status"] = response.status_code
            metric["duration_seconds"] = round(
                time.monotonic() - request_started, 3
            )
            if response.status_code in RETRYABLE_STATUSES:
                if attempt < self.config.llm_max_retries and time.monotonic() < deadline:
                    delay = self._retry_delay(response, attempt)
                    if time.monotonic() + delay < deadline:
                        metric["error_code"] = self._response_error(response).code
                        metric["retry_delay_seconds"] = delay
                        retry_delay_seconds += delay
                        self._persist_metrics()
                        await asyncio.sleep(delay)
                        continue
                metric["error_code"] = self._response_error(response).code
                self._persist_metrics()
                raise self._response_error(response)
            if response.status_code >= 400:
                metric["error_code"] = self._response_error(response).code
                self._persist_metrics()
                raise self._response_error(response)
            try:
                data = response.json()
            except (json.JSONDecodeError, ValueError) as error:
                metric["error_code"] = "LLMTHING_INVALID_RESPONSE"
                self._persist_metrics()
                raise LLMThingError(
                    "LLMTHING_INVALID_RESPONSE", "LLMThing returned invalid JSON."
                ) from error
            if not isinstance(data, dict):
                metric["error_code"] = "LLMTHING_INVALID_RESPONSE"
                self._persist_metrics()
                raise LLMThingError(
                    "LLMTHING_INVALID_RESPONSE", "LLMThing returned an unexpected response."
                )
            choices = data.get("choices")
            if (
                path == "/chat/completions"
                and isinstance(choices, list)
                and choices
                and isinstance(choices[0], dict)
            ):
                finish_reason = choices[0].get("finish_reason")
                if _ANALYSIS_CONTEXT.get() is not None:
                    message = choices[0].get("message")
                    message = message if isinstance(message, dict) else {}
                    metric["primary_analysis"]["reasoning_content_present"] = bool(
                        message.get("reasoning_content") or message.get("reasoning")
                    )
                if isinstance(finish_reason, str):
                    metric["finish_reason"] = finish_reason
                    if finish_reason == "length":
                        metric["error_code"] = "LLMTHING_OUTPUT_TRUNCATED"
            if "error" in data and "choices" not in data and "data" not in data:
                error = data["error"]
                if isinstance(error, dict):
                    metric["error_code"] = str(
                        error.get("code") or "llmthing_error"
                    )
                    self._persist_metrics()
                    raise LLMThingError(
                        metric["error_code"],
                        str(error.get("message") or "LLMThing reported an error.")[:500],
                        response.status_code,
                    )
                metric["error_code"] = "llmthing_error"
                self._persist_metrics()
                raise LLMThingError("llmthing_error", "LLMThing reported an error.")
            response_model = data.get("model")
            if isinstance(response_model, str):
                metric["response_model"] = response_model
            usage = data.get("usage")
            if isinstance(usage, dict):
                metric["usage"] = {
                    key: usage[key]
                    for key in ("prompt_tokens", "completion_tokens", "total_tokens")
                    if isinstance(usage.get(key), int)
                }
                details = usage.get("completion_tokens_details")
                reasoning = details.get("reasoning_tokens") if isinstance(details, dict) else None
                if not isinstance(reasoning, int):
                    reasoning = usage.get("reasoning_tokens")
                if isinstance(reasoning, int):
                    metric["usage"]["reasoning_tokens"] = reasoning
                    if _ANALYSIS_CONTEXT.get() is not None:
                        metric["primary_analysis"]["thinking_observed"] = reasoning > 0
            if cache is not None:
                cache_path, request_hash = cache
                try:
                    cache_path.parent.mkdir(parents=True, exist_ok=True)
                    temporary = cache_path.with_name(
                        f".{request_hash[:12]}-{uuid4().hex[:8]}.tmp"
                    )
                    temporary.write_text(
                        json.dumps(
                            {
                                "version": 1,
                                "request_hash": request_hash,
                                "response": data,
                            },
                            ensure_ascii=False,
                        ),
                        encoding="utf-8",
                    )
                    temporary.replace(cache_path)
                except OSError as error:
                    metric["cache_write_error"] = type(error).__name__
                    logger.warning(
                        "Could not persist an LLMThing response cache entry (errno=%s).",
                        error.errno,
                    )
            metric["retry_delay_total_seconds"] = round(retry_delay_seconds, 3)
            self._persist_metrics()
            return data
        raise LLMThingError(
            "LLMTHING_RETRY_EXHAUSTED",
            "LLMThing remained unavailable after bounded retries.",
        ) from last_error

    async def models(self) -> list[dict[str, Any]]:
        data = await self._json_request("GET", "/models")
        models = data.get("data")
        if not isinstance(models, list):
            raise LLMThingError(
                "LLMTHING_INVALID_MODELS", "LLMThing returned no usable model catalogue."
            )
        return [model for model in models if isinstance(model, dict)]

    async def verify_model(self) -> dict[str, Any]:
        models = await self.models()
        for model in models:
            model_id = model.get("id")
            metadata = model.get("llmthing")
            aliases = metadata.get("aliases", []) if isinstance(metadata, dict) else []
            if not isinstance(aliases, list):
                aliases = []
            if model_id != self.model and self.model not in aliases:
                continue
            if not isinstance(model_id, str) or not isinstance(metadata, dict):
                raise LLMThingError(
                    "LLMTHING_INVALID_MODELS",
                    "LLMThing returned malformed metadata for the configured model.",
                )
            capabilities = metadata.get("capabilities")
            if not isinstance(capabilities, list) or not all(
                isinstance(capability, str) for capability in capabilities
            ):
                raise LLMThingError(
                    "LLMTHING_INVALID_MODELS",
                    "LLMThing returned malformed model capabilities.",
                )
            if "completion" not in capabilities:
                raise LLMThingError(
                    "MODEL_MISSING_COMPLETION",
                    f"Configured model {self.model} does not advertise completion capability.",
                )
            if "vision" not in capabilities:
                raise LLMThingError(
                    "MODEL_MISSING_VISION",
                    f"Configured model {self.model} does not advertise vision capability.",
                )
            context_length = metadata.get("context_length") or model.get("context_length")
            return {
                "id": model_id,
                "capabilities": capabilities,
                "context_length": context_length,
            }
        raise LLMThingError(
            "MODEL_NOT_FOUND",
            f"Configured model {self.model} is not available to this credential.",
            404,
        )

    async def tokenize(
        self, messages: list[dict[str, Any]], model_name: str | None = None
    ) -> tuple[int, int | None]:
        data = await self._json_request(
            "POST",
            "/tokenize",
            {"model": model_name or self.model, "messages": messages},
        )
        count = data.get("count")
        if not isinstance(count, int):
            self._discard_cache(
                "POST",
                "/tokenize",
                {"model": model_name or self.model, "messages": messages},
            )
            raise LLMThingError(
                "LLMTHING_INVALID_TOKEN_COUNT", "LLMThing did not return a token count."
            )
        maximum = data.get("max_model_len")
        return count, maximum if isinstance(maximum, int) else None

    def _completion_payload(self, schema_name, schema_model, messages, max_tokens, model_name=None):
        schema = schema_model.model_json_schema()
        payload = {
            "model": model_name or self.model, "messages": messages, "temperature": 0,
            "max_tokens": max_tokens, "think": self.config.llm_think,
            "response_format": {"type": "json_schema",
                "json_schema": {"name": schema_name, "schema": schema}},
        }
        if schema_name in {"primary_tender_chunk_analysis", "tender_independent_page_audit",
                            "tender_global_synthesis", "tender_report_preparation"}:
            payload.update(think=False, reasoning_effort="none",
                           chat_template_kwargs={"enable_thinking": False})
        return payload

    def discard_completion(self, name, schema, messages, max_tokens):
        self._discard_cache("POST", "/chat/completions",
                            self._completion_payload(name, schema, messages, max_tokens))

    async def chat_json(
        self,
        schema_name: str,
        schema_model: type[T],
        messages: list[dict[str, Any]],
        max_tokens: int,
        model_name: str | None = None,
    ) -> T:
        payload = self._completion_payload(schema_name, schema_model, messages, max_tokens, model_name)
        try:
            data = await self._json_request("POST", "/chat/completions", payload)
            choices = data.get("choices")
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                raise LLMThingError(
                    "LLMTHING_INVALID_COMPLETION",
                    "LLMThing returned no completion choices.",
                )
            choice = choices[0]
            if choice.get("finish_reason") == "length":
                raise LLMThingError(
                    "LLMTHING_OUTPUT_TRUNCATED",
                    "LLMThing truncated the structured output; the affected chunk needs to be split.",
                )
            message = choice.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, str) or not content.strip():
                raise LLMThingError(
                    "LLMTHING_EMPTY_COMPLETION",
                    "LLMThing returned an empty structured response.",
                )
            recorder = raw_response_recorder.get()
            if recorder:
                try:
                    raw = json.loads(content)
                except json.JSONDecodeError:
                    raw = None
                if isinstance(raw, dict):
                    recorder(raw)
            return schema_model.model_validate_json(content)
        except LLMThingError as error:
            if error.code in {
                "LLMTHING_INVALID_COMPLETION",
                "LLMTHING_OUTPUT_TRUNCATED",
                "LLMTHING_EMPTY_COMPLETION",
                "LLMTHING_SCHEMA_VALIDATION_FAILED",
            }:
                self._discard_cache("POST", "/chat/completions", payload)
            if error.code == "LLMTHING_SCHEMA_VALIDATION_FAILED":
                raise
            raise
        except ValueError as error:
            self._discard_cache("POST", "/chat/completions", payload)
            raise LLMThingError(
                "LLMTHING_SCHEMA_VALIDATION_FAILED",
                "LLMThing output did not match the required typed response schema.",
            ) from error


def user_message(text: str, image_data_url: str | None = None) -> dict[str, Any]:
    if image_data_url is None:
        return {"role": "user", "content": text}
    return {
        "role": "user",
        "content": [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": image_data_url}},
        ],
    }
