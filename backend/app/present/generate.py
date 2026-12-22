"""LLMThing-written display text for a job's rubric (display.json, a sidecar next to rubric.json).

The rubric is read only. Rows are sent to LLMThing in small batches (JSON-schema output, temperature 0, fixed seed,
thinking off); every generated field then passes the number guard (``guard.py``) against that row's own source
data. A rejected field, or every field of a failed batch, is written as null with a ``fallback`` entry, and the UI
shows its deterministic text for it. The contract matches ``frontend/src/lib/display.js``.
"""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from pydantic import BaseModel

from ..llmthing import LLMThingClient
from ..settings import Settings, settings
from . import guard

logger = logging.getLogger(__name__)

DISPLAY_FILE = "display.json"
DEFAULT_MODEL = os.environ.get("TENDER_DISPLAY_MODEL", "qwen3.8-27b")
BATCH_ROWS = 12
SEED = 7
TEXT_LIMIT = 1600  # characters of a row's text field shown to the model

# (max chars, max words) per field; over-long output is rejected, never cut.
LIMITS = {
    "headline": (90, None), "value_short": (32, 6), "summary": (220, 32), "what_changed": (150, 26),
    "one_liner": (170, 26), "title_short": (72, None), "authority_short": (50, None), "fact_value_short": (40, 8),
}
FACT_SKIP = {"title", "authority", "executive_brief", "scope_summary", "brief", "field_sources", "domain_keywords",
             "base_rfp_files", "corrigendum_files", "reference_no"}
FACT_MESSY = ("/-", "INR", "Rs", "Hrs", "hrs", "+", "(", ";")


# ---------------------------------------------------------------- output schemas (one per request kind)

class RowOut(BaseModel):
    key: str
    headline: str
    value_short: str
    summary: str


class RowBatch(BaseModel):
    items: list[RowOut]


class ChangeOut(BaseModel):
    key: str
    what_changed: str


class ChangeBatch(BaseModel):
    items: list[ChangeOut]


class AmbOut(BaseModel):
    key: str
    one_liner: str


class AmbBatch(BaseModel):
    items: list[AmbOut]


class FactOut(BaseModel):
    key: str
    value_short: str


class TenderOut(BaseModel):
    title_short: str
    authority_short: str


class MetaBatch(BaseModel):
    tender: TenderOut
    facts: list[FactOut]


# ---------------------------------------------------------------- prompts

STYLE = """You write short display text for a tender analysis screen used by an Indian bid manager.
Rules:
- Plain, factual English. No marketing words, no advice, no "ensure", no emojis. Sentence case.
- Use ONLY facts and figures present in the item you are given. Never invent, round, convert or add a number, date,
  percentage or year. If the item states a value as "INR 50 lakhs", write "₹50 lakh"; "Rs. 139 Cr" -> "₹139 crore";
  "10,00,000" may be written "₹10 lakh". Keep Indian units (lakh, crore). Write years as in the source (2023-24).
- When an item has "current" text and an "original (superseded)" text, describe the CURRENT text only.
- Return one output entry per input item, with the same "key"."""

ROW_TASK = """For each eligibility / technical row write:
- "headline": at most 80 characters. The criterion name plus its key value, joined with " – ".
  Examples: "Minimum average turnover – ₹50 crore", "ISO 9001 & ISO 27001 certification",
  "Project Manager (1) – 4 marks", "Similar project experience – 1 project of ₹50 lakh".
  For technical rows with marks, end with the maximum marks, e.g. "E-governance projects – 20 marks".
  When the row has no figure or specific value, the headline is the criterion name alone (no " – ...").
- "value_short": the key value only, at most 4 words, e.g. "₹139 crore", "40% of contract value", "8 years",
  "Not allowed", "20 marks". Empty string "" when the row has no single key value. Never use filler such as
  "Required", "Mandatory", "Valid" or "Yes" as a value.
- One-line fields (headline, value_short) never end with a full stop.
- "summary": ONE plain sentence of at most 25 words saying what the bidder must have or show (or how marks are
  given). No list of documents unless that is the whole requirement."""

CHANGE_TASK = """For each amendment change write "what_changed": one line of at most 20 words saying what changed,
naming the thing and the new value (and the old value when short). Examples:
"Bid deadline moved from 6 Aug to 12 Aug 2026", "Project Manager qualification widened to any AICTE/UGC degree",
"Turnover requirement lowered from ₹10 crore to ₹5 crore". Use "before" and "after" exactly as given.
No full stop at the end."""

AMB_TASK = """For each unclear or conflicting clause write "one_liner": at most 20 words saying what is unclear,
so a bid manager knows what to ask in a pre-bid query. Example: "Two different bid deadlines: 6 Aug and 12 Aug 2026"."""

META_TASK = """Write:
- tender.title_short: at most 60 characters, the work itself without "Request for Proposal for", e.g.
  "Project Management Unit for DIPRL Haryana", "MIS operation and maintenance for PHED Bihar".
- tender.authority_short: at most 40 characters, the issuing body with its common abbreviation, e.g. "DIPRL, Haryana",
  "PHED, Bihar". No street address.
- facts: for each fact, "value_short": the value in at most 6 words, e.g. "INR 1,00,000/-" -> "₹1 lakh",
  "INR 10,000 + GST 18%" -> "₹10,000 + 18% GST", "13.10.26 17:00Hrs" -> "13 Oct 2026, 5:00 PM",
  "2% of Contract Value" -> "2% of contract value". Same key as given."""


def _messages(task: str, payload: Any) -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": f"{STYLE}\n\n{task}\n\nAnswer with JSON only."},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, indent=1)},
    ]


# ---------------------------------------------------------------- source data per item

def _cut(text: Any, limit: int = TEXT_LIMIT) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _compact(value: Any) -> Any:
    """Drop empty values (null / [] / {} / "") from a nested structure."""
    if isinstance(value, dict):
        out = {k: _compact(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v not in (None, "", [], {})}
    if isinstance(value, list):
        return [v for v in (_compact(x) for x in value) if v not in (None, "", [], {})]
    return value


def row_key(row: dict, index: int) -> str:
    return str(row["id"]) if row.get("id") else f"#{index}"


def _amended(row: dict) -> bool:
    return bool(row.get("amendment_text") or row.get("amended_by"))


def pq_item(row: dict, key: str) -> tuple[dict, guard.Source]:
    item = {"key": key, "title": row.get("title"), "current": _cut(row.get("requirement"))}
    if row.get("amendment_text") and _cut(row["amendment_text"]) != item["current"]:
        item["amended_text"] = _cut(row["amendment_text"], 800)
    if row.get("requirement_before"):
        item["original (superseded)"] = _cut(row["requirement_before"], 600)
    for k in ("numeric_rule", "personnel", "equipment", "certifications"):
        if row.get(k):
            item[k] = row[k]
    if row.get("evidence_required"):
        item["evidence"] = _cut(row["evidence_required"], 300)
    source_fields = [row.get(k) for k in ("id", "title", "requirement", "amendment_text", "numeric_rule", "formula",
                                          "derived_values", "personnel", "equipment", "certifications", "parts",
                                          "evidence_required", "counting_rules", "updation_rule", "applies_if")]
    if not _amended(row):  # an amended row's original text must not supply figures for its display text
        source_fields += [row.get("requirement_before"), row.get("source_quote")]
    return _compact(item), guard.Source(*source_fields)


def tq_item(row: dict, key: str) -> tuple[dict, guard.Source]:
    item = {"key": key, "title": row.get("title"), "description": _cut(row.get("description")),
            "max_marks": row.get("max_marks"), "slabs": row.get("slabs")}
    if row.get("evidence_required"):
        item["evidence"] = _cut(row["evidence_required"], 300)
    return _compact(item), guard.Source(*(row.get(k) for k in ("id", "title", "description", "max_marks", "slabs",
                                                                "evidence_required", "source_quote")))


def change_item(change: dict, key: str) -> tuple[dict, guard.Source]:
    item = {"key": key, "clause": change.get("clause_ref"), "before": _cut(change.get("before"), 600),
            "after": _cut(change.get("after"), 600), "kind": change.get("impact")}
    return _compact(item), guard.Source(*(change.get(k) for k in ("clause_ref", "before", "after")))


def amb_item(amb: dict, key: str) -> tuple[dict, guard.Source]:
    item = {"key": key, "issue": _cut(amb.get("issue"), 600), "quote": _cut(amb.get("quote"), 400)}
    return _compact(item), guard.Source(amb.get("issue"), amb.get("quote"))


def fact_keys(meta: dict) -> list[str]:
    """tender_meta string values worth a short form: long (> 24 chars) or messy ("INR 1,00,000/-", "17:00Hrs")."""
    keys = []
    for k, v in meta.items():
        if k in FACT_SKIP or not isinstance(v, str) or not v.strip():
            continue
        if len(v) > 24 or any(m in v for m in FACT_MESSY):
            keys.append(k)
    return keys


# ---------------------------------------------------------------- the client

class PresentClient(LLMThingClient):
    """The app's LLMThing client with thinking off and a fixed seed for these short-text requests."""

    def _completion_payload(self, schema_name, schema_model, messages, max_tokens, model_name=None):
        payload = super()._completion_payload(schema_name, schema_model, messages, max_tokens, model_name)
        payload.update(think=False, reasoning_effort="none", chat_template_kwargs={"enable_thinking": False},
                       seed=SEED)
        return payload


ChatFn = Callable[[str, type[BaseModel], list[dict[str, Any]], int], Awaitable[BaseModel]]


def rubric_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------- generation

_FILLER_VALUES = {"required", "mandatory", "valid", "yes", "applicable", "as specified", "as per rfp"}


def tidy(field: str, value: Any) -> Any:
    """Mechanical clean-up only: a dangling " –" after a headline, a full stop after a one-line field, filler values."""
    if not isinstance(value, str):
        return value
    s = " ".join(value.split())
    if field in {"headline", "value_short", "what_changed", "one_liner", "title_short", "authority_short"}:
        s = s.rstrip(" .")
    if field == "headline":
        s = s.rstrip(" –-:")
        for filler in _FILLER_VALUES:
            if s.lower().endswith(f" – {filler}"):
                s = s[: -len(filler) - 3].rstrip()
    if field == "value_short" and s.lower() in _FILLER_VALUES:
        s = ""
    return s


class _Builder:
    def __init__(self) -> None:
        self.out: dict[str, Any] = {"tender": {}, "pq": {}, "tq": {}, "changes": {}, "ambiguities": {}, "facts": {}}
        self.fallback: list[dict[str, str]] = []
        self.fields = 0
        self.generated = 0

    def put(self, section: str, key: str | None, field: str, value: Any, source: guard.Source,
            limit: str | None = None, allow_empty: bool = False, error: str | None = None) -> None:
        self.fields += 1
        target = self.out[section] if key is None else self.out[section].setdefault(key, {})
        if error:
            text, reason = None, error
        else:
            max_chars, max_words = LIMITS[limit or field]
            text, reason = guard.check(tidy(field, value), source, max_chars, max_words, allow_empty=allow_empty)
        target[field] = text
        if reason:
            entry = {"section": section, "key": key or "", "field": field, "reason": reason}
            if isinstance(value, str) and value.strip():
                entry["text"] = value.strip()[:240]  # the rejected text, for auditing only (never shown)
            self.fallback.append(entry)
        else:
            self.generated += 1


async def generate_display(rubric: dict, chat: ChatFn, *, job_id: str, model: str, source_hash: str,
                           batch_rows: int = BATCH_ROWS) -> dict:
    """Build the display.json document for one rubric. ``chat(name, schema, messages, max_tokens)`` calls the LLM."""
    b = _Builder()
    meta = rubric.get("tender_meta") if isinstance(rubric.get("tender_meta"), dict) else {}

    def rows(name: str) -> list[tuple[str, dict]]:
        return [(row_key(r, i), r) for i, r in enumerate(rubric.get(name) or []) if isinstance(r, dict)]

    def indexed(name: str) -> list[tuple[str, dict]]:
        return [(str(i), r) for i, r in enumerate(rubric.get(name) or []) if isinstance(r, dict)]

    async def run(name: str, schema: type[BaseModel], task: str, payload: Any, max_tokens: int):
        try:
            return await chat(name, schema, _messages(task, payload), max_tokens), None
        except Exception as error:  # noqa: BLE001 - a failed batch falls back, never fails the job
            logger.warning("display batch %s failed: %s", name, getattr(error, "code", type(error).__name__))
            return None, "llm_error"

    tasks: list[Awaitable] = []

    async def row_batch(section: str, chunk: list[tuple[str, dict]], maker) -> None:
        items = [maker(r, k) for k, r in chunk]
        result, error = await run(f"display_{section}", RowBatch, ROW_TASK, {"rows": [i for i, _ in items]},
                                  300 + 160 * len(items))
        got = {o.key: o for o in result.items} if result else {}
        for (key, _), (_, src) in zip(chunk, items):
            o = got.get(key)
            err = error or (None if o else "missing_in_output")
            b.put(section, key, "headline", o.headline if o else None, src, error=err)
            b.put(section, key, "value_short", o.value_short if o else None, src, allow_empty=True, error=err)
            b.put(section, key, "summary", o.summary if o else None, src, error=err)

    async def line_batch(section: str, chunk: list[tuple[str, dict]], maker, schema, task, field) -> None:
        items = [maker(r, k) for k, r in chunk]
        result, error = await run(f"display_{section}", schema, task, {"items": [i for i, _ in items]},
                                  200 + 90 * len(items))
        got = {o.key: o for o in result.items} if result else {}
        for (key, _), (_, src) in zip(chunk, items):
            o = got.get(key)
            b.put(section, key, field, getattr(o, field) if o else None, src,
                  error=error or (None if o else "missing_in_output"))

    async def meta_batch() -> None:
        keys = fact_keys(meta)
        tender_src = guard.Source(meta.get("title"), meta.get("authority"), meta.get("location"))
        payload = {"tender": {"title": meta.get("title"), "authority": meta.get("authority"),
                              "location": meta.get("location")},
                   "facts": [{"key": k, "value": meta[k]} for k in keys]}
        result, error = await run("display_meta", MetaBatch, META_TASK, payload, 400 + 60 * len(keys))
        b.put("tender", None, "title_short", result.tender.title_short if result else None, tender_src, error=error)
        b.put("tender", None, "authority_short", result.tender.authority_short if result else None, tender_src,
              error=error)
        got = {f.key: f for f in result.facts} if result else {}
        for k in keys:
            o = got.get(k)
            b.put("facts", k, "value_short", o.value_short if o else None, guard.Source(meta[k]),
                  limit="fact_value_short", error=error or (None if o else "missing_in_output"))

    def chunks(seq: list, n: int) -> list[list]:
        return [seq[i:i + n] for i in range(0, len(seq), n)]

    if meta.get("title") or meta.get("authority") or fact_keys(meta):
        tasks.append(meta_batch())
    for chunk in chunks(rows("pq_criteria"), batch_rows):
        tasks.append(row_batch("pq", chunk, pq_item))
    for chunk in chunks(rows("tq_criteria"), batch_rows):
        tasks.append(row_batch("tq", chunk, tq_item))
    for chunk in chunks(indexed("corrigenda_changes"), batch_rows):
        tasks.append(line_batch("changes", chunk, change_item, ChangeBatch, CHANGE_TASK, "what_changed"))
    for chunk in chunks(indexed("ambiguities"), batch_rows):
        tasks.append(line_batch("ambiguities", chunk, amb_item, AmbBatch, AMB_TASK, "one_liner"))
    await asyncio.gather(*tasks)

    return {
        "version": 1, "job_id": job_id, "model": model,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_hash": source_hash, **b.out, "fallback": b.fallback,
        "stats": {"fields": b.fields, "generated": b.generated, "fallback": len(b.fallback)},
    }


async def generate_for_rubric_file(rubric_path: Path, job_id: str, *, model: str | None = None,
                                   config: Settings | None = None, chat: ChatFn | None = None) -> dict:
    """Generate display text for ``rubric_path`` (read only). Uses LLMThing unless ``chat`` is given (tests)."""
    raw = rubric_path.read_bytes()
    rubric = json.loads(raw)
    model = model or DEFAULT_MODEL
    source_hash = hashlib.sha256(raw).hexdigest()
    if chat is not None:
        return await generate_display(rubric, chat, job_id=job_id, model=model, source_hash=source_hash)
    cfg = dataclasses.replace(config or settings, llm_think=False)
    client = PresentClient(cfg, model_name=model)
    try:
        async def call(name, schema, messages, max_tokens):
            return await client.chat_json(name, schema, messages, max_tokens=max_tokens)
        return await generate_display(rubric, call, job_id=job_id, model=model, source_hash=source_hash)
    finally:
        await client.close()


def write_display(path: Path, display: dict) -> None:
    from ..storage import write_json_atomic

    write_json_atomic(path, display)
