"""Rubric extraction on LLMThing gemma-4-26b-a4b, with a hard ceiling of three calls per tender.

Configuration from the bake-off (see README): thinking ON, temperature 0, max_tokens 14000, JSON output.
1. If that answer is cut off (finish_reason "length"), empty, not parseable, or its reasoning is a repetition
   loop (run 3 of the bake-off looped on "Final check on TQ-6..." until it used every token), ONE controlled
   retry with thinking OFF (max_tokens 12000).
2. The completeness check (iTES ``_rubric_problem``); if it fails, ONE targeted retry naming the gap (iTES),
   thinking off.
3. At most 3 calls. Then either ``RubricError`` (no tender details / no eligibility rows / no technical rows for a
   QCBS tender / no usable answer) or the result kept with ``extraction_warning``, exactly as iTES does.

Context: the whole RFP text when it fits the model's context, budgeted with the POC's
``_analysis_input_budget`` formula (input = min(context x LLMTHING_ANALYSIS_INPUT_FRACTION,
context - output - 256)) and a conservative 3 characters per token (no tokenizer call, so the only calls are
generation calls); otherwise iTES's key-page selection (``select_rfp_key_pages``).
"""
from __future__ import annotations

import collections
import copy
import re
from dataclasses import dataclass, field
from typing import Any

from ..settings import RUBRIC_MODEL, Settings
from .gateway import Gateway, parse_json_lenient
from .normalise import FATAL_PROBLEMS, normalise, rubric_problem
from .page_reader import bad_reading
from .prompt import SYSTEM, build_user, targeted_retry_suffix

MAX_EXTRACTION_CALLS = 3
CHARS_PER_TOKEN = 3.0


class RubricError(RuntimeError):
    """The tender's evaluation tables could not be read; a rubric built from this would be wrong."""


def reasoning_loop(text: str) -> bool:
    """Thinking that has turned into a repetition loop (bad_reading-style, tuned for reasoning text)."""
    if bad_reading(text) == "loop":
        return True
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if len(lines) >= 60:
        tail = lines[-120:]
        if len(set(tail)) < 0.3 * len(tail):
            return True
        letters = collections.Counter(re.sub(r"[^a-z]+", " ", ln.lower()).strip() for ln in lines)
        top, count = letters.most_common(1)[0]
        if top and count >= 30 and count >= 0.15 * len(lines):
            return True
    return False


def input_budget_tokens(cfg: Settings) -> int:
    """The POC's ``_analysis_input_budget`` with the rubric call's output reserve."""
    ctx = cfg.rubric_context_tokens
    safe = max(512, ctx - cfg.rubric_max_tokens - 256)
    configured = max(cfg.analysis_min_input_tokens, int(ctx * cfg.analysis_input_fraction))
    return min(configured, safe)


def estimate_tokens(*texts: str) -> int:
    return int(sum(len(t) for t in texts) / CHARS_PER_TOKEN) + 1


def page_block(p: dict) -> str:
    return f"\n=== [{p['file']} p.{p['page']}] ===\n{p['text']}\n"


def select_rfp_key_pages(pages: list[dict], max_chars: int = 58000) -> str:
    """iTES ``_select_rfp_key_pages``: the highest-signal pages AND contiguous table continuation pages."""
    anchor_keywords = [
        ("important details", 12), ("eligibility criteria", 18), ("pre-qualification", 18), ("pre qualification", 18),
        ("minimum eligibility", 18), ("technical evaluation criteria", 18), ("bid evaluation process", 18),
        ("qcbs", 12), ("quality cum cost", 12), ("quality and cost", 12), ("normalized technical", 12),
        ("normalized commercial", 12), ("earnest money", 10), ("marks allotted", 14), ("mandatory criteria", 18),
        ("evaluation criteria", 16), ("qualification criteria", 18), ("marking scheme", 16),
        ("minimum technical score", 16), ("technical score", 12), ("key expert", 12), ("points", 4), ("marks", 6),
    ]
    by_key = {(p.get("file"), p["page"]): p for p in pages}
    scores: dict[tuple, int] = {}
    for p in pages:
        key = (p.get("file"), p["page"])
        pno, low = p["page"], p["text"].lower()
        sc = 12 if pno <= 5 else 0
        is_table_anchor = False
        for kw, w in anchor_keywords:
            if kw in low:
                sc += w
                is_table_anchor = is_table_anchor or w >= 14
        if sc > 0:
            scores[key] = max(scores.get(key, 0), sc)
        if is_table_anchor and pno > 3:
            for offset in (1, 2, 3, 4):
                nk = (p.get("file"), pno + offset)
                if nk in by_key:
                    scores[nk] = max(scores.get(nk, 0), 15 - offset)
    ranked = sorted(scores.items(), key=lambda x: (-x[1], str(x[0][0]), x[0][1]))
    chosen, used = [], 0
    for key, _ in ranked:
        p = by_key[key]
        block = f"\n=== [{p['file']} p.{p['page']}] ===\n{p['text'][:4000]}\n"
        if used + len(block) > max_chars:
            continue
        chosen.append(((str(key[0]), key[1]), block))
        used += len(block)
    chosen.sort(key=lambda x: x[0])
    return "".join(b for _, b in chosen)


def amendment_block(name: str, pages: list[dict]) -> str:
    full_t = "\n".join(f"[{name} p.{p['page']}]\n{p['text']}" for p in pages).strip()
    return f"\n### CORRIGENDUM / NOTICE FILE: {name} ###\n{full_t}\n"


@dataclass
class Context:
    user: str
    full_user: str
    mode: str  # "full_text" | "key_pages"
    estimated_input_tokens: int
    budget_tokens: int
    rfp_pages: int
    rfp_pages_sent: int


def build_context(base_pages: list[dict], amendments: list[tuple[str, list[dict]]], cfg: Settings) -> Context:
    budget = input_budget_tokens(cfg)
    budget_chars = int(budget * CHARS_PER_TOKEN)
    corr_blocks = [amendment_block(n, pgs) for n, pgs in amendments]
    corr = "\n".join(corr_blocks)
    corr_cap = max(20_000, budget_chars // 3)
    if len(corr) > corr_cap:  # very long amendment packs: keep every file, trim each evenly (iTES)
        per = max(4_000, corr_cap // max(1, len(corr_blocks)))
        corr = "\n".join(b[:per] for b in corr_blocks)
    full_rfp = "".join(page_block(p) for p in base_pages)
    fixed = len(SYSTEM) + len(build_user("", corr))
    full_user = build_user(full_rfp, corr)
    if fixed + len(full_rfp) <= budget_chars:
        return Context(full_user, full_user, "full_text", estimate_tokens(SYSTEM, full_user), budget,
                       len(base_pages), len(base_pages))
    key = select_rfp_key_pages(base_pages, max_chars=max(10_000, budget_chars - fixed))
    user = build_user(key, corr)
    capped_full = build_user(full_rfp[: max(10_000, budget_chars - fixed)], corr)
    return Context(user, capped_full, "key_pages", estimate_tokens(SYSTEM, user), budget, len(base_pages),
                   key.count("\n=== ["))


@dataclass
class Extraction:
    rubric: dict
    problem: str
    calls: list[dict[str, Any]] = field(default_factory=list)
    raw_first: dict | None = None  # the answer that was used, exactly as the model gave it (raw-vs-validated scoring)


def _judge(content: str, reasoning: str, finish: str | None) -> tuple[dict | None, str]:
    if not (content or "").strip():
        if reasoning_loop(reasoning):
            return None, "reasoning_loop"
        if finish == "length":
            return None, "cut_off"
        if reasoning.strip() and finish == "stop":  # iTES: some thinking replies put the answer in the reasoning
            tail = re.findall(r"\{[\s\S]*\}", reasoning)
            if tail:
                try:
                    return parse_json_lenient(tail[-1]), "ok_from_reasoning"
                except ValueError:
                    pass
        return None, "empty"
    if finish == "length":
        return None, "cut_off"
    try:
        return parse_json_lenient(content), "ok"
    except ValueError:
        return None, "reasoning_loop_not_json" if reasoning_loop(reasoning) else "not_json"


def extract_rubric(gw: Gateway, ctx: Context, cfg: Settings) -> Extraction:
    calls: list[dict[str, Any]] = []

    def call(purpose: str, think: bool, max_tokens: int, user: str) -> dict | None:
        if len(calls) >= MAX_EXTRACTION_CALLS:  # the ceiling is enforced here, not by the callers' logic alone
            raise RubricError("Extraction call ceiling reached.")
        res = gw.chat(purpose=purpose, model=RUBRIC_MODEL, max_tokens=max_tokens, temperature=0.0, think=think,
                      json_mode=True, messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}])
        parsed, outcome = _judge(res.content, res.reasoning, res.finish_reason)
        res.telemetry["outcome"] = outcome
        calls.append({k: res.telemetry.get(k) for k in ("purpose", "model", "think", "max_tokens", "finish_reason",
                                                         "usage", "duration_seconds", "http_attempts", "outcome")})
        return parsed

    parsed = call("rubric_extract", True, cfg.rubric_max_tokens, ctx.user)
    if parsed is None:  # cut off / empty / not JSON / thinking loop: one controlled retry, thinking off
        parsed = call("rubric_retry_thinking_off", False, cfg.rubric_retry_max_tokens, ctx.user)
    raw_first = copy.deepcopy(parsed) if parsed is not None else None
    rubric = normalise(parsed) if parsed is not None else None
    problem = rubric_problem(rubric) if rubric is not None else "the answer was cut off or not valid JSON"
    if problem and len(calls) < MAX_EXTRACTION_CALLS:  # one targeted retry naming the gap (iTES)
        retry_user = (ctx.user if ctx.mode == "full_text" else ctx.full_user) + targeted_retry_suffix(problem)
        second_raw = call("rubric_targeted_retry", False, cfg.rubric_retry_max_tokens, retry_user)
        if second_raw is not None:  # iTES keeps the retry's answer, with its own remaining problem if any
            raw_first = copy.deepcopy(second_raw)
            rubric = normalise(second_raw)
            problem = rubric_problem(rubric)
    if rubric is None or (problem and any(f in problem for f in FATAL_PROBLEMS)):
        raise RubricError(
            f"The tender's evaluation tables could not be read ({problem}) after {len(calls)} extraction call(s). "
            "Check that the full RFP was uploaded."
        )
    if problem:
        rubric["tender_meta"]["extraction_warning"] = problem
    return Extraction(rubric, problem, calls, raw_first)
