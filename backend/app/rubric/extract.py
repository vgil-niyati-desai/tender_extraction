"""Rubric extraction on LLMThing gemma-4-26b-a4b, with a hard ceiling of three calls per tender (single mode).

Options (settings / CLI flags; defaults = the configuration below): RUBRIC_FIRST_THINK on|off for the first call;
RUBRIC_MODE single|sectioned - sectioned asks for the same iTES schema in three focused calls (details + method +
amendments + ambiguities / pq_criteria / tq_criteria) on the same input, merges them and then runs the same
normalisation and validation; per section one thinking-off fallback and one targeted retry, ceiling 6 calls.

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
import json
import re
from dataclasses import dataclass, field
from typing import Any

from ..settings import RUBRIC_MODEL, RUBRIC_STRONG_MODEL, Settings
from .gateway import Gateway, GatewayError, parse_json_lenient
from .unanswered import FOUND_NOTHING, LIMIT, TOO_LONG, note_gap, why_not
from .normalise import FATAL_PROBLEMS, normalise, rubric_problem
from .page_filter import non_rule_page_keys
from .page_reader import bad_reading
from .prompt import SCHEMA_HINT, SYSTEM, build_user

MAX_EXTRACTION_CALLS = 3  # single mode
MAX_SECTIONED_CALLS = 12  # 3 sections + up to 6 amendment calls (files / chunks) + retries
MAX_AMENDMENT_CALLS = 6
AMENDMENT_CHUNK_PAGES = 15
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


ITES_ANCHORS = [
    ("important details", 12), ("eligibility criteria", 18), ("pre-qualification", 18), ("pre qualification", 18),
    ("minimum eligibility", 18), ("technical evaluation criteria", 18), ("bid evaluation process", 18),
    ("qcbs", 12), ("quality cum cost", 12), ("quality and cost", 12), ("normalized technical", 12),
    ("normalized commercial", 12), ("earnest money", 10), ("marks allotted", 14), ("mandatory criteria", 18),
    ("evaluation criteria", 16), ("qualification criteria", 18), ("marking scheme", 16),
    ("minimum technical score", 16), ("technical score", 12), ("key expert", 12), ("points", 4), ("marks", 6),
]
# Sectioned mode: the same scoring (a keyword weight >= 14 marks a table header and pulls the next 1-4 pages),
# with generic keywords for the part of the schema each call asks for.
SECTION_ANCHORS = {
    "details": [
        ("important dates", 18), ("important details", 14), ("key dates", 14), ("schedule of bidding", 14),
        ("notice inviting", 12), ("last date", 10), ("due date", 8), ("bid submission", 8), ("opening of", 6),
        ("earnest money", 12), ("bid security", 10), ("tender fee", 10), ("processing fee", 10), ("document fee", 8),
        ("bid validity", 10), ("method of selection", 16), ("selection method", 16), ("evaluation process", 16),
        ("evaluation methodology", 16), ("bid evaluation", 14), ("qcbs", 12), ("quality and cost", 12),
        ("quality cum cost", 12), ("least cost", 12), ("lowest", 6), ("minimum technical score", 14),
        ("qualifying marks", 10), ("technical score", 8), ("financial score", 8), ("weightage", 8),
    ],
    "pq": [
        ("eligibility criteria", 18), ("pre-qualification", 18), ("pre qualification", 18), ("prequalification", 18),
        ("minimum eligibility", 18), ("qualification criteria", 18), ("mandatory criteria", 18), ("eligibility", 8),
        ("documentary evidence", 8), ("supporting document", 6), ("turnover", 6), ("net worth", 6),
    ],
    "tq": [
        ("technical evaluation", 18), ("technical qualification", 18), ("technical criteria", 16),
        ("evaluation criteria", 14), ("marking scheme", 16), ("marks allotted", 14), ("max marks", 14),
        ("maximum marks", 14), ("key personnel", 14), ("key expert", 14), ("curriculum vitae", 14),
        ("technical score", 12), ("presentation", 6), ("marks", 6), ("points", 4),
    ],
}


DETAILS_MUST = re.compile(r"(?i)\b(emd|earnest\s+money|bid\s+security|tender\s+fee|processing\s+fee|document\s+fee|"
                          r"cost\s+of\s+(?:the\s+)?(?:tender|bid)\s+document|bid\s+validity|validity\s+of\s+(?:the\s+)?"
                          r"(?:bid|offer|tender|proposal))\b")


def score_pages(pages: list[dict], anchors: list[tuple[str, int]] | None = None,
                front_bonus: bool = True, boost: re.Pattern | None = None) -> dict[tuple, int]:
    """iTES page scoring: keyword weights; a keyword of weight >= 14 marks a table header and lifts the next 1-4 pages."""
    anchor_keywords = anchors or ITES_ANCHORS
    by_key = {(p.get("file"), p["page"]): p for p in pages}
    scores: dict[tuple, int] = {}
    filter_forms = anchors in (SECTION_ANCHORS.get("pq"), SECTION_ANCHORS.get("tq"))
    toc_keys, form_keys = non_rule_page_keys(pages)
    skip_keys = toc_keys | (form_keys if filter_forms else set())
    for p in pages:
        raw_text = p.get("text") or ""
        key = (p.get("file"), p["page"])
        if key in toc_keys:
            continue
        if key in skip_keys and not (boost is not None and boost.search(raw_text.lower())):
            continue
        pno, low = p["page"], raw_text.lower()
        sc = 12 if (front_bonus and pno <= 5) else 0
        is_table_anchor = False
        for kw, w in anchor_keywords:
            if kw in low:
                sc += w
                is_table_anchor = is_table_anchor or w >= 14
        if boost is not None and boost.search(low):
            sc += 60  # always sent (fees / EMD / validity pages, typed or OCR)
        if sc > 0:
            scores[key] = max(scores.get(key, 0), sc)
        if is_table_anchor and pno > 3:
            for offset in (1, 2, 3, 4):
                nk = (p.get("file"), pno + offset)
                if nk in by_key and nk not in skip_keys:
                    scores[nk] = max(scores.get(nk, 0), 15 - offset)
    return scores


# A marks-column header ("Max Marks", "Maximum Marks", "Max. Marks"), also when the PDF text breaks it over lines
# ("Max.\nMark\ns"), which the plain keyword match misses.
MARKS_HEADER = re.compile(r"(?i)\bmax(?:imum)?\s*\.?\s*marks?\b")


def marks_table_keys(pages: list[dict]) -> set[tuple]:
    """tq: the pages of a marks table - a page with a marks-column header and the next 1-4 pages (its continuation).
    Ranked ahead of every other page, so a tight budget never drops the scoring table for higher-scoring prose."""
    by_key = {(p.get("file"), p["page"]): p for p in pages}
    toc_keys, form_keys = non_rule_page_keys(pages)
    skip = toc_keys | form_keys
    keys: set[tuple] = set()
    for key, p in by_key.items():
        if key in skip or not MARKS_HEADER.search(p.get("text") or ""):
            continue
        keys.add(key)
        for offset in (1, 2, 3, 4):
            nk = (key[0], key[1] + offset)
            if nk in by_key and nk not in skip:
                keys.add(nk)
    return keys


MAX_TQ_IMAGES = 4  # the LLMThing gateway accepts at most 4 images per prompt for gemma-4-26b-a4b
IMAGE_MAX_SIDE = 1600
IMAGE_NOTE = ("\n\nIMAGES: pictures of the technical-evaluation pages listed below are attached, each after its "
              "label. Where the text above and a picture disagree about which marks belong to which row or slab, the "
              "picture is authoritative.")


def tq_page_images(base_pages: list[dict], limit: int = MAX_TQ_IMAGES,
                   table_first: bool = False) -> list[tuple[str, str]]:
    """(label, JPEG data URL) for the highest-scoring technical-table pages (same scoring), in page order.
    ``table_first`` (tq sent as key pages): the marks-table pages (``marks_table_keys``) come first."""
    import base64

    import pymupdf

    with_path = [p for p in base_pages if p.get("path")]
    scores = score_pages(with_path, SECTION_ANCHORS["tq"], front_bonus=False)
    first = marks_table_keys(with_path) if table_first else set()
    for k in first:
        scores.setdefault(k, 0)
    top = sorted(sorted(scores.items(), key=lambda x: (x[0] not in first, -x[1], str(x[0][0]), x[0][1]))[:limit],
                 key=lambda x: (str(x[0][0]), x[0][1]))
    by_key = {(p.get("file"), p["page"]): p for p in base_pages}
    out = []
    for (fname, pno), _ in top:
        page = by_key[(fname, pno)]
        try:
            with pymupdf.open(page["path"]) as doc:
                pg = doc[pno - 1]
                zoom = IMAGE_MAX_SIDE / max(pg.rect.width, pg.rect.height)
                jpg = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("jpeg", jpg_quality=80)
        except Exception:  # noqa: BLE001 - no image for this page; the text is still sent
            continue
        out.append((f"[{fname} p.{pno}]", "data:image/jpeg;base64," + base64.b64encode(jpg).decode("ascii")))
    return out


def select_rfp_key_pages(pages: list[dict], max_chars: int = 58000, anchors: list[tuple[str, int]] | None = None,
                         front_bonus: bool = True, boost: re.Pattern | None = None,
                         first: set[tuple] | None = None) -> str:
    """iTES ``_select_rfp_key_pages``: the highest-signal pages AND contiguous table continuation pages.
    Pages in ``first`` (tq: the marks table, ``marks_table_keys``) are taken before all others."""
    by_key = {(p.get("file"), p["page"]): p for p in pages}
    scores = score_pages(pages, anchors, front_bonus, boost)
    first = first or set()
    for k in first:
        scores.setdefault(k, 0)
    ranked = sorted(scores.items(), key=lambda x: (x[0] not in first, -x[1], str(x[0][0]), x[0][1]))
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
    images: list[tuple[str, str]] = field(default_factory=list)  # (label, data URL), tq section only
    build_seconds: float = 0.0
    pages: list[dict] = field(default_factory=list)  # the pages behind an amendments-section context (C4 table rows)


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


SECTIONS = ("details", "pq", "tq")
SECTION_KEYS = {
    "details": ("tender_meta", "evaluation_method", "corrigenda_changes", "ambiguities", "contract_terms"),
    "pq": ("pq_criteria", "ambiguities"),
    "tq": ("tq_criteria", "ambiguities"),
}
SECTION_INSTRUCTIONS = {
    "details": (
        "\n\nTHIS CALL COVERS ONLY: tender_meta, evaluation_method, corrigenda_changes, ambiguities and contract_terms. "
        "Return a JSON object with exactly these five top-level keys. Leave out pq_criteria and tq_criteria: they are "
        "extracted in separate calls. All rules above still apply. If a notice covers several packages or works, use "
        "only the values of this tender's package (the base RFP's name of work / package). Also: "
        "original_submission_date is the bid submission deadline before any extension - never the publication or "
        "issue date; original_bid_open_date is the bid opening date before any extension. "
        "A notice or portal page that restates the tender's own details is not an amendment: record a change in "
        "corrigenda_changes only when a document states a new value replacing an earlier one, one entry for each "
        "changed value (an extension that moves the submission deadline, the bid opening and the pre-bid date gives "
        "three entries). "
        "When the tender document and a portal page or notice disagree on a value, use the tender document's value "
        "and record the disagreement in ambiguities. Never fill a field the documents do not state: use null. "
        "Fill these tender_meta fields too (null when not stated): tender_fee (the tender document cost only), "
        "processing_fee (e-procurement / tender processing / portal fee), other_fees, estimated_value, "
        "contract_duration, work_location ({\"state\": ..., \"district\": ...}), pre_bid_meeting "
        "({\"date\": ..., \"venue\": ...}), submission_mode (online | offline | both), consortium_jv_allowed "
        "({\"allowed\": true/false, \"conditions\": ...}), mse_startup_relaxations (EMD / fee / turnover / experience "
        "exemptions for MSEs or start-ups, as stated), performance_security (as stated, e.g. a percentage), "
        "scope_summary (2-3 plain sentences), domain_keywords (5-10 keywords from the scope). "
        "Also return tender_meta.field_sources, an object keyed by field name: for every tender_meta field you fill, "
        "a list of {\"file\": ..., \"page\": ..., \"value\": ..., \"quote\": \"exact text\"} - one entry for each "
        "document that states it, including documents that state a different value - e.g. "
        "\"field_sources\": {\"bid_validity_days\": [{\"file\": \"RFP.pdf\", \"page\": \"p.7\", \"value\": 180, "
        "\"quote\": \"Bid validity period 180 days\"}], \"submission_mode\": [...]}. "
        "If AMENDMENT CHANGES ALREADY EXTRACTED are listed below, corrigenda_changes needs only the date, fee and "
        "other tender-detail changes."
    ),
    "pq": (
        "\n\nTHIS CALL COVERS ONLY pq_criteria: every numbered row of the eligibility / pre-qualification table, with "
        "any amendment applied. Return a JSON object with the top-level key pq_criteria (and ambiguities, for "
        "contradictory or unclear wording in these rows). All rules above still apply. Each row's requirement is the "
        "COMPLETE clause text up to the next numbered clause - every sentence, with every number in it, and any table "
        "inside the clause (a table inside a clause is part of the clause) - and an amendment is applied only to the "
        "clause it names."
    ),
    "tq": (
        "\n\nTHIS CALL COVERS ONLY tq_criteria: every row of the technical evaluation table, including key-personnel / "
        "CV sub-tables with each sub-criterion and its marks, and every separately marked item as its own row as the "
        "rules above say, with any amendment applied. A table inside a clause is part of the clause. A per-unit rule "
        "(e.g. 'N marks per project, maximum M') goes in marks_per_unit, unit and cap on that row, not in slabs. Return a JSON object with the top-level key tq_criteria (and "
        "ambiguities, for contradictory or unclear wording in these rows). All rules above still apply."
    ),
}


def build_section_context(base_pages: list[dict], amendments: list[tuple[str, list[dict]]], cfg: Settings,
                          section: str) -> Context:
    """One sectioned call's input: the whole RFP when it fits the budget, else that section's key pages.
    The details call gets the amendment texts in full (up to two thirds of the budget)."""
    budget = input_budget_tokens(cfg)
    budget_chars = int(budget * CHARS_PER_TOKEN)
    corr_blocks = [amendment_block(n, pgs) for n, pgs in amendments]
    corr = "\n".join(corr_blocks)
    corr_cap = max(20_000, budget_chars * 2 // 3 if section == "details" else budget_chars // 3)
    if len(corr) > corr_cap:
        per = max(4_000, corr_cap // max(1, len(corr_blocks)))
        corr = "\n".join(b[:per] for b in corr_blocks)
    instr = SECTION_INSTRUCTIONS[section]
    full_rfp = "".join(page_block(p) for p in base_pages)
    fixed = len(SYSTEM) + len(build_user("", corr)) + len(instr)
    if fixed + len(full_rfp) <= budget_chars:
        user = build_user(full_rfp, corr) + instr
        return Context(user, user, "full_text", estimate_tokens(SYSTEM, user), budget, len(base_pages), len(base_pages))
    room = max(10_000, budget_chars - fixed)
    key = select_rfp_key_pages(base_pages, max_chars=room, anchors=SECTION_ANCHORS[section],
                               front_bonus=section == "details", boost=DETAILS_MUST if section == "details" else None,
                               first=marks_table_keys(base_pages) if section == "tq" else None)
    user = build_user(key, corr) + instr
    return Context(user, build_user(full_rfp[:room], corr) + instr, "key_pages", estimate_tokens(SYSTEM, user), budget,
                   len(base_pages), key.count("\n=== ["))


AMENDMENT_INSTRUCTION = (
    "\n\nTHIS CALL COVERS ONLY the changes made by the ONE amendment file above (a corrigendum, addendum or pre-bid "
    "reply table). List in corrigenda_changes every row, clause, form, format or annexure that it amends, replaces, "
    "adds or deletes, each with source_file, clause_ref, before (the old text or value as the file states it), after "
    "(the new text or value) and impact - one entry for each changed value (an extension that moves the submission "
    "deadline and the bid opening date gives two entries). A query answered 'as per RFP', 'as per RFP / Corrigendum-N', 'no change', "
    "'remains same', 'not accepted', 'clarified' / 'clarification only' or 'refer Corrigendum-N' without new text is "
    "NOT a change (a reply that refers to a corrigendum points to that corrigendum's own change: do not repeat it). "
    "Return a JSON object with the single top-level key corrigenda_changes."
)
_TABLE_LIKE = re.compile(r"(?i)\b(quer(?:y|ies)|clarifications?|repl(?:y|ies)|responses?|amended|modified|revised|"
                         r"replaced|substituted|read\s+as)\b")


def amendment_contexts(amendments: list[tuple[str, list[dict]]], cfg: Settings) -> list[tuple[str, Context]]:
    """B / R7: every amendment file that is over 2 pages or table-like (query / reply / amended clause) gets the
    amendments call on its own text; a file over AMENDMENT_CHUNK_PAGES pages is read in page chunks. Largest files
    first; the reading asks at most MAX_AMENDMENT_CALLS of them and says which stayed open. Each context's ``mode`` holds its label
    (file and pages)."""
    budget = input_budget_tokens(cfg)
    room = int(budget * CHARS_PER_TOKEN) - len(SYSTEM) - len(SCHEMA_HINT) - len(AMENDMENT_INSTRUCTION) - 1000
    from .classify import is_notice  # noqa: PLC0415

    def notice(n: str, pgs: list[dict]) -> bool:
        role = (pgs[0].get("doc_role") if pgs else "") or ""
        if role:  # C2: the file's role decides
            return role in ("notice", "annexure_price_form", "base_rfp")
        return is_notice(n, "\n".join(p.get("text") or "" for p in pgs))

    picked = [(n, pgs) for n, pgs in amendments
              if not notice(n, pgs)  # S2 / C2: notices and forms are not amendments
              and (len(pgs) > 2 or len(_TABLE_LIKE.findall("\n".join(p.get("text") or "" for p in pgs))) >= 3)]
    picked.sort(key=lambda x: -sum(len(p.get("text") or "") for p in x[1]))
    out = []
    for name, pgs in picked:
        for i in range(0, len(pgs), AMENDMENT_CHUNK_PAGES):
            chunk = pgs[i:i + AMENDMENT_CHUNK_PAGES]
            label = name if len(pgs) <= AMENDMENT_CHUNK_PAGES else f"{name} p.{chunk[0]['page']}-{chunk[-1]['page']}"
            block = amendment_block(name, chunk)[: max(10_000, room)]
            user = (f"Extract the changes made by this amendment file"
                    f"{' (pages ' + str(chunk[0]['page']) + '-' + str(chunk[-1]['page']) + ' of ' + str(len(pgs)) + ')' if label != name else ''}"
                    f".\n\n{SCHEMA_HINT}\n\n================ AMENDMENT FILE ================\n{block}" + AMENDMENT_INSTRUCTION)
            out.append((name, Context(user, user, label, estimate_tokens(SYSTEM, user), budget, 0, len(chunk), pages=chunk)))
    return out


def build_section_contexts(base_pages: list[dict], amendments: list[tuple[str, list[dict]]],
                           cfg: Settings) -> dict[str, Context]:
    import time

    ctxs = {}
    import dataclasses as _dc
    for s in SECTIONS:
        t0 = time.perf_counter()
        s_cfg = (
            _dc.replace(cfg, rubric_context_tokens=min(cfg.rubric_context_tokens, 58000))
            if s in ("pq", "tq") and "qwen" in RUBRIC_STRONG_MODEL.lower()
            else cfg
        )
        ctxs[s] = build_section_context(base_pages, amendments, s_cfg, s)
        ctxs[s].build_seconds = round(time.perf_counter() - t0, 3)
    if cfg.rubric_tq_images:
        t0 = time.perf_counter()
        ctxs["tq"].images = tq_page_images(base_pages, table_first=ctxs["tq"].mode == "key_pages")
        ctxs["tq"].build_seconds = round(ctxs["tq"].build_seconds + time.perf_counter() - t0, 3)
    return ctxs


@dataclass
class Extraction:
    rubric: dict
    problem: str
    calls: list[dict[str, Any]] = field(default_factory=list)
    raw_first: dict | None = None  # the answer that was used, exactly as the model gave it (raw-vs-validated scoring)
    session: "Session | None" = None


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


class Session:
    """The extraction call budget of one tender: 3 calls in single mode, 6 in sectioned mode (gap repairs included).
    The ceiling is enforced here, whatever the callers do."""

    def __init__(self, gw: Gateway, cfg: Settings, ceiling: int):
        self.gw, self.cfg, self.ceiling = gw, cfg, ceiling
        self.calls: list[dict[str, Any]] = []
        self.qa: dict[str, dict] = {}

    @property
    def remaining(self) -> int:
        return self.ceiling - len(self.calls)

    def call(self, purpose: str, section: str, think: bool, max_tokens: int, user: str,
             images: list[tuple[str, str]] | None = None, detail: str | None = None,
             model_override: str | None = None) -> dict | None:
        if self.remaining <= 0:
            raise RubricError("Extraction call ceiling reached.")
        content: Any = user
        if images:
            content = [{"type": "text", "text": user + IMAGE_NOTE}]
            for label, url in images:
                content += [{"type": "text", "text": label}, {"type": "image_url", "image_url": {"url": url}}]
        model_name = model_override or (RUBRIC_STRONG_MODEL if section in ("pq", "tq", "amendments") else RUBRIC_MODEL)
        try:
            res = self.gw.chat(purpose=purpose, section=section, model=model_name, max_tokens=max_tokens,
                               temperature=0.0, think=think, json_mode=True,
                               messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}])
        except GatewayError as exc:
            if "maximum context length" in str(exc).lower() and model_name != RUBRIC_MODEL:
                model_name = RUBRIC_MODEL
                res = self.gw.chat(purpose=purpose, section=section, model=model_name, max_tokens=max_tokens,
                                   temperature=0.0, think=think, json_mode=True,
                                   messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}])
                note_gap(self.gw, purpose if purpose == "rubric_marks_recheck" else "rubric_extract", section=section, why=TOO_LONG, stand_in=RUBRIC_MODEL)
            else:
                raise
        parsed, outcome = _judge(res.content, res.reasoning, res.finish_reason)
        res.telemetry["outcome"] = outcome
        res.telemetry["images"] = len(images or [])
        if detail:
            res.telemetry["detail"] = detail
        self.calls.append({k: res.telemetry.get(k) for k in ("purpose", "section", "model", "think", "max_tokens",
                                                              "finish_reason", "usage", "duration_seconds",
                                                              "http_attempts", "outcome", "images", "detail")})
        return parsed

    def first_with_fallback(self, section: str, user: str, images: list | None = None) -> dict | None:
        """The first call (thinking per RUBRIC_FIRST_THINK); if its answer is cut off / empty / not JSON / a
        thinking loop, one controlled retry with thinking off."""
        sec_max = (20000 if section == "pq" else (9000 if section == "tq" else self.cfg.rubric_max_tokens)) if not self.cfg.rubric_first_think else self.cfg.rubric_max_tokens
        try:
            parsed = self.call("rubric_extract", section, self.cfg.rubric_first_think, sec_max, user,
                               images)
            why = why_not()
        except GatewayError as error:  # the server failed for longer than the retries last: the second call, on the other model, decides
            parsed, why = None, why_not(error)
        empty_pq = (section == "pq" and isinstance(parsed, dict) and not (parsed.get("pq_criteria") or []))
        if parsed is None or empty_pq:
            fb_model = RUBRIC_MODEL if section in ("pq", "tq", "amendments") and RUBRIC_STRONG_MODEL != RUBRIC_MODEL else None
            alt = self.call("rubric_retry_thinking_off", section, False, self.cfg.rubric_retry_max_tokens, user,
                            images, model_override=fb_model)
            if alt is not None and (not empty_pq or (alt.get("pq_criteria") or [])):
                parsed = alt
                if fb_model:
                    note_gap(self.gw, "rubric_extract", section=section, why=FOUND_NOTHING if empty_pq else why, stand_in=fb_model)
            elif parsed is None or alt is None:  # also: the main model found no row and the second question was not answered
                note_gap(self.gw, "rubric_extract", section=section, why=why_not() if parsed is not None else why)
        return parsed


def merge_sections(parts: dict[str, dict | None]) -> dict:
    """One rubric from the section answers: each section contributes only its own keys; ambiguities are pooled."""
    out: dict[str, Any] = {}
    ambiguities: list = []
    seen: set[str] = set()
    for section in SECTIONS:
        part = parts.get(section)
        if not isinstance(part, dict):
            continue
        for key in SECTION_KEYS[section]:
            if key == "ambiguities":
                for a in part.get("ambiguities") or []:
                    sig = re.sub(r"\s+", " ", str(a.get("quote") if isinstance(a, dict) else a)).strip().lower()
                    if sig not in seen:
                        seen.add(sig)
                        ambiguities.append(a)
            elif key in part:
                out[key] = part[key]
    out["ambiguities"] = ambiguities
    return out


def section_for_problem(problem: str) -> str:
    if "eligibility" in problem:
        return "pq"
    if "technical" in problem:
        return "tq"
    return "details"


def _finish(rubric: dict | None, problem: str, session: Session, allow_empty_pq: bool = False) -> None:
    fatal = tuple(f for f in FATAL_PROBLEMS if not (allow_empty_pq and f == "no eligibility"))
    if rubric is None or (problem and any(f in problem for f in fatal)):
        raise RubricError(
            f"The tender's evaluation tables could not be read ({problem}) after {len(session.calls)} extraction "
            "call(s). Check that the full RFP was uploaded."
        )
    if problem:
        rubric["tender_meta"]["extraction_warning"] = problem


def extract_single(session: Session, ctx: Context) -> Extraction:
    parsed = session.first_with_fallback("all", ctx.user)
    raw = copy.deepcopy(parsed) if parsed is not None else None
    rubric = normalise(parsed) if parsed is not None else None
    # C6: a completeness gap is flagged (extraction_warning / validation), never re-asked
    problem = rubric_problem(rubric) if rubric is not None else "the answer was cut off or not valid JSON"
    _finish(rubric, problem, session)
    return Extraction(rubric, problem, session.calls, raw)


def _change_key(c: dict) -> tuple[str, str]:
    return (re.sub(r"\W+", "", str(c.get("source_file") or "").lower()), re.sub(r"\s+", " ", str(c.get("after") or "")).strip().lower())


def run_amendment_section(session: Session, amend_ctxs: list[tuple[str, Context]],
                          ctxs: dict[str, Context]) -> tuple[list[dict], set[str]]:
    """B: one call per picked amendment file (with its thinking-off fallback); the changes are then given to the
    details / pq / tq calls (and their retries) to apply."""
    changes: list[dict] = []
    covered: set[str] = set()
    used = 0
    # C4: a reply / corrigendum TABLE is read row by row (rows split in code, each row classified); only amendment rows
    # become changes. A file without such a table keeps the whole-text call below.
    from .qa import classify_rows, table_rows  # noqa: PLC0415

    session.qa = {}
    by_file: dict[str, list[dict]] = {}
    for name, ctx in amend_ctxs:
        by_file.setdefault(name, []).extend(ctx.pages)
    table_open: dict[str, tuple[int, str]] = {}  # files with rows nobody answered: their whole text is asked as well
    for name, pages in by_file.items():
        rows = table_rows(pages)
        if len(rows) >= 4:
            res = classify_rows(name, rows, session.gw, session.cfg)
            session.qa[name] = {"rows": res.rows, "by_class": res.by_class, "calls": res.calls,
                                "changes": len(res.changes), "unanswered": res.unanswered}
            changes.extend(res.changes)
            if res.unanswered:
                table_open[name] = (res.unanswered, res.why)
            elif res.calls:
                covered.add(name)
    parts_open: dict[str, list[str]] = {}
    for name, ctx in amend_ctxs:
        if name in covered and name in session.qa:
            continue
        # the three sections always keep their first calls; amendment calls (fallbacks included) stay <= 6
        if session.remaining <= len(SECTIONS) or used >= MAX_AMENDMENT_CALLS:
            parts_open.setdefault(name, []).append(LIMIT)
            continue
        answer, why = None, ""
        for purpose, think, room in (("rubric_extract", session.cfg.rubric_first_think, session.cfg.rubric_max_tokens),
                                     ("rubric_retry_thinking_off", False, session.cfg.rubric_retry_max_tokens)):
            if used and purpose != "rubric_extract" and (used >= MAX_AMENDMENT_CALLS or session.remaining <= len(SECTIONS)):
                break
            used += 1
            try:
                answer = session.call(purpose, "amendments", think, room, ctx.user, detail=ctx.mode)
                why = why_not()
            except GatewayError as error:
                why = why_not(error)
            if not isinstance((answer or {}).get("corrigenda_changes"), list):
                answer = None  # '{}' says nothing about the file; 'no changes' is an empty list
            if answer is not None:
                break
        if answer is None:
            parts_open.setdefault(name, []).append(why)
        if not answer:
            continue
        for c in answer.get("corrigenda_changes") or []:
            if isinstance(c, dict) and (c.get("after") or c.get("before")):
                c["source_file"] = c.get("source_file") or name
                c["extracted_by"], c["_asked_in"] = "amendments_section", name
                changes.append(c)
    # a file counts as read only when every part of it was: until then the changes the details call found in it are kept as well
    for name in by_file:
        if name in parts_open:
            for why in dict.fromkeys(parts_open[name]):
                note_gap(session.gw, "rubric_extract", parts_open[name].count(why), section="amendments", why=why)
        elif name not in table_open:
            covered.add(name)
        # rows of its table stayed open: 'no changes' in the whole text is a weak answer against them
        if name in table_open and (name in parts_open or not any(c.get("extracted_by") == "amendments_section" and c.get("_asked_in") == name for c in changes)):
            note_gap(session.gw, "rubric_qa_rows", table_open[name][0], why=table_open[name][1])
    for c in changes:
        c.pop("_asked_in", None)
    from .amend import who_says  # noqa: PLC0415

    texts: dict[str, list[dict]] = {}
    for name, ctx in amend_ctxs:
        texts.setdefault(name, []).extend(ctx.pages or [])
    who_says(changes, list(texts.items()))  # a bidder's query is never handed on as an amendment
    for c in changes:
        if c.get("speaker") == "unclear":
            c.pop("speaker")  # judged again on the whole file before any row is touched
            c["_unclear"] = True
    changes = [c for c in changes if not c.get("not_a_change")]
    if changes:
        listing = json.dumps([{k: c.get(k) for k in ("source_file", "clause_ref", "before", "after", "impact")}
                              for c in changes if not c.pop("_unclear", False)], ensure_ascii=False)[:30_000]
        suffix = ("\n\nAMENDMENT CHANGES ALREADY EXTRACTED (apply these amendments to the rows they name):\n" + listing)
        for ctx in ctxs.values():
            ctx.user += suffix
            ctx.full_user += suffix
    return changes, covered


def merge_changes(details_changes: list, amend_changes: list[dict], covered: set[str]) -> list[dict]:
    """Amendment-section changes, plus the details call's changes for files it did not cover and its date / fee /
    tender-detail changes; one entry per (file, after)."""
    out, seen = [], set()
    for c in amend_changes:
        if _change_key(c) not in seen:
            seen.add(_change_key(c))
            out.append(c)
    for c in details_changes or []:
        if not isinstance(c, dict):
            continue
        name = str(c.get("source_file") or "")
        from .validate import dates_in  # noqa: PLC0415 - the one shared date parser

        meta_change = str(c.get("impact") or "").lower() in ("date", "fee", "fees", "meta", "tender details") or \
            bool(dates_in(c.get("after")))
        if (name not in covered or meta_change) and _change_key(c) not in seen:
            seen.add(_change_key(c))
            out.append(c)
    return out


def extract_sectioned(session: Session, ctxs: dict[str, Context],
                      amend_ctxs: list[tuple[str, Context]] | None = None,
                      allow_empty_pq: bool = False) -> Extraction:
    """B: the amendment files first; then three focused calls (details / pq / tq) on the same input, run at the same
    time, merged. A completeness gap is flagged, not re-asked (C6)."""
    import concurrent.futures as cf

    amend_changes, covered = run_amendment_section(session, amend_ctxs or [], ctxs)
    with cf.ThreadPoolExecutor(len(SECTIONS)) as ex:
        futures = {s: ex.submit(session.first_with_fallback, s, ctxs[s].user, ctxs[s].images) for s in SECTIONS}
        parts: dict[str, dict | None] = {s: f.result() for s, f in futures.items()}
    # C6: no targeted retry - a completeness gap is flagged, never re-asked
    merged = merge_sections(parts)
    if amend_changes or covered:
        merged["corrigenda_changes"] = merge_changes(merged.get("corrigenda_changes"), amend_changes, covered)
    rubric = normalise(copy.deepcopy(merged))
    problem = rubric_problem(rubric)
    missing = [s for s in SECTIONS if parts[s] is None]
    if missing and not problem:
        problem = f"no usable answer for section(s) {', '.join(missing)}"
    _finish(rubric, problem, session, allow_empty_pq=allow_empty_pq)
    return Extraction(rubric, problem, session.calls, merged)


def extract_rubric(gw: Gateway, ctx: Context, cfg: Settings, ctxs: dict[str, Context] | None = None,
                   session: Session | None = None, amend_ctxs: list[tuple[str, Context]] | None = None,
                   allow_empty_pq: bool = False) -> Extraction:
    """Single mode (one iTES call) or sectioned mode (``cfg.rubric_mode``)."""
    if cfg.rubric_mode == "sectioned":
        session = session or Session(gw, cfg, MAX_SECTIONED_CALLS)
        ex = extract_sectioned(session, ctxs or {}, amend_ctxs, allow_empty_pq=allow_empty_pq)
    else:
        session = session or Session(gw, cfg, MAX_EXTRACTION_CALLS)
        ex = extract_single(session, ctx)
    ex.session = session
    return ex
