"""Durable, bounded model work. Successful units are reused only for identical inputs."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Callable

from .finding_ledger import active_ledger, digest
from .llmthing import LLMThingError
from .storage import read_json, utc_now, write_json_atomic


@dataclass
class WorkResult:
    successes: list[tuple[list, Any]]
    failures: list[dict]


class WorkStore:
    def __init__(self, root: Path | None):
        self.root = root

    def read(self, unit: str) -> dict:
        path = self.root / f"{unit}.json" if self.root else None
        return read_json(path) if path and path.is_file() else {}

    def write(self, unit: str, value: dict) -> None:
        if self.root:
            write_json_atomic(self.root / f"{unit}.json", value)

    def units(self) -> list[dict]:
        return [read_json(p) for p in self.root.glob("*.json")] if self.root and self.root.exists() else []


def job_work_store() -> WorkStore:
    ledger = active_ledger.get()
    return WorkStore(ledger.directory / "work-units" if ledger else None)


RETRY_SPLIT = {
    "LLMTHING_OUTPUT_TRUNCATED", "LLMTHING_EMPTY_COMPLETION",
    "LLMTHING_SCHEMA_VALIDATION_FAILED", "LLMTHING_INVALID_COMPLETION",
    "WORK_BUDGET_EXCEEDED", "WORK_RESPONSE_MISMATCH", "image_too_large",
}


async def run_partitioned(client, kind: str, items: list, context: int, max_output: int,
                          build: Callable, validate: Callable, *, batch_size: int = 8,
                          output_per_item: int = 400, store: WorkStore | None = None,
                          invoke: Callable | None = None, parent_id: str | None = None) -> WorkResult:
    """Split failed units only. Each successful leaf is committed before the next starts."""
    store = store or job_work_store()
    successes, failures = [], []

    async def visit(part: list, parent: str | None = None):
        name, schema, messages, kwargs, finding_ids = build(part)
        schema_json = schema.model_json_schema()
        model = getattr(client, "model", type(client).__name__)
        fingerprint = digest([kind, model, name, schema_json, messages, kwargs, context, max_output])
        unit = digest([kind, fingerprint])
        if parent:
            parent_state = store.read(parent)
            if parent_state and unit not in parent_state.get("child_ids", []):
                parent_state.setdefault("child_ids", []).append(unit)
                store.write(parent, parent_state)
        state = store.read(unit)
        parents = sorted(set(state.get("parent_ids", [])) | ({parent} if parent else set()))
        if state.get("status") == "split" and len(part) > 1:
            middle = len(part) // 2
            await visit(part[:middle], unit)
            await visit(part[middle:], unit)
            return
        if (state.get("status") == "failed" and state.get("failure_code") in
                {"WORK_BUDGET_EXCEEDED", "LLMTHING_OUTPUT_TRUNCATED"} and len(part) == 1):
            failures.append(state)
            return
        if state.get("status") == "complete":
            try:
                result = schema.model_validate(state["response"])
                validate(result, part)
            except (ValueError, KeyError, LLMThingError):
                pass
            else:
                if parents != state.get("parent_ids", []):
                    store.write(unit, {**state, "parent_ids": parents})
                successes.append((part, result))
                return
        record = {"unit_id": unit, "type": kind, "input_fingerprint": fingerprint,
                  "finding_ids": finding_ids, "model": model, "schema": name,
                  "schema_version": digest(schema_json), "parent_ids": parents,
                  "child_ids": state.get("child_ids", []),
                  "attempt_count": state.get("attempt_count", 0), "status": "pending",
                  "history": state.get("history", [])}
        received = False
        try:
            # Include instructions and schema in provider tokenization. Image accounting
            # is provider-dependent, so reserve additional space for each image.
            schema_message = {"role": "user", "content": "Response JSON schema: " +
                              json.dumps(schema_json, ensure_ascii=False, separators=(",", ":"))}
            count, reported = await client.tokenize([*messages, schema_message])
            limit = min(context, reported) if isinstance(reported, int) and reported >= 4096 else context
            images = sum(1 for message in messages if isinstance(message.get("content"), list)
                         for item in message["content"] if item.get("type") == "image_url")
            expected = 200 + output_per_item * len(part)
            allowance = min(max_output, max(512, limit // 4))
            record["budget"] = {"prompt_and_schema_tokens": count, "image_reserve": images * 1024,
                                "expected_output_tokens": expected, "output_allowance": allowance,
                                "context_limit": limit, "safety_reserve": 256}
            if expected > allowance or count + images * 1024 + allowance + 256 > limit:
                raise LLMThingError("WORK_BUDGET_EXCEEDED", "Unit exceeds the measured request budget.")
            record["attempt_count"] += 1
            record["status"] = "running"
            store.write(unit, record)
            if invoke:
                result = await invoke(name, schema, messages, allowance, part)
            else:
                result = await client.chat_json(name, schema, messages, max_tokens=allowance, **kwargs)
            received = True
            validate(result, part)
            record.update(status="complete", response=result.model_dump(mode="json"),
                          validation="passed", completed_at=utc_now())
            record["history"].append({"status": "complete", "at": utc_now()})
            store.write(unit, record)
            successes.append((part, result))
        except LLMThingError as error:
            if received and hasattr(client, "discard_completion"):
                client.discard_completion(name, schema, messages, allowance)
            record.update(status="failed", validation="failed", failure_code=error.code, failure_reason=str(error))
            record["history"].append({"status": "failed", "code": error.code, "at": utc_now()})
            if error.code in RETRY_SPLIT and len(part) > 1:
                record["status"] = "split"
                store.write(unit, record)
                middle = len(part) // 2
                await visit(part[:middle], unit)
                await visit(part[middle:], unit)
            else:
                store.write(unit, record)
                failures.append(record)

    for start in range(0, len(items), batch_size):
        await visit(items[start:start + batch_size], parent_id)
    return WorkResult(successes, failures)
