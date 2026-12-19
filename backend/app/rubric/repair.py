"""Optional gap repair (RUBRIC_REPAIR / --repair on): one focused follow-up call per section whose gap the source
text shows, naming the gap, then re-validation. Calls count within the extraction ceiling. Code never fills values:
it only decides whether to ask again, and whether the new answer for that section is kept.

Gaps looked for (generic, no tender-specific wording):
- details: an amendment that prints a new submission / opening date with no matching corrigenda_changes entry
  (validation's ``amendment_missing_change`` warnings);
- tq: a key-personnel / CV table on the pages of the CV rows lists many separately marked sub-criteria
  ("(1 marks)", "(2 Marks)" ...) while the rubric's CV rows record fewer than half as many marks;
- pq / tq: the table pages number their rows 1..N in sequence, no such run matches the rubric's row count, and the
  longest run is longer than it (rows were dropped).
A repaired section is kept only if it does not make the completeness check worse.
"""
from __future__ import annotations

import copy
import re
from typing import Any

from .extract import SECTION_KEYS, Context, Session
from .normalise import normalise, rubric_problem
from .validate import Page, Sources, pages_of

REPAIR_SUFFIX = ("\n\nA CHECK OF YOUR PREVIOUS ANSWER AGAINST THE TENDER TEXT FOUND THIS GAP: {gap}. Re-read those "
                 "pages and return this part of the rubric again, complete.")
MAIN_KEY = {"details": "tender_meta", "pq": "pq_criteria", "tq": "tq_criteria"}
_CV_ROW = re.compile(r"key\s+personnel|key\s+expert|curriculum\s+vitae|\bcvs?\b|\bresumes?\b|team\s+leader", re.I)
_SOURCE_SUBMARK = re.compile(r"\(\s*\d+(?:\.\d+)?\s*marks?\s*\)", re.I)
_RUBRIC_MARK = re.compile(r"\(\s*\d+(?:\.\d+)?\s*(?:marks?)?\s*\)|\b\d+(?:\.\d+)?\s*marks?\b", re.I)
_BARE_NUMBER = re.compile(r"^\s*(\d{1,2})\s*\.?\s*$")


def _row_pages(rubric: dict, rows: list[dict], base: list[Page]) -> list[Page]:
    info = {r["id"]: r for r in (rubric.get("validation") or {}).get("rows", [])}
    nums: set[int] = set()
    for row in rows:
        nums |= set(info.get(row.get("id"), {}).get("pages") or []) or pages_of(row.get("rfp_page"))
    return [p for p in base if p.page in nums]


def numbered_runs(pages: list[Page]) -> list[int]:
    """Lengths of every run 1, 2, 3 ... of bare row numbers (one number alone on a line) across the pages."""
    runs: list[int] = []
    current = 0
    for p in pages:
        for line in p.text.splitlines():
            m = _BARE_NUMBER.match(line)
            if not m:
                continue
            n = int(m.group(1))
            if n == 1:
                if current:
                    runs.append(current)
                current = 1
            elif current and n == current + 1:
                current = n
    if current:
        runs.append(current)
    return runs


def _span(pages: list[Page], base: list[Page]) -> list[Page]:
    if not pages:
        return []
    f = pages[0].file
    lo, hi = min(p.page for p in pages if p.file == f), max(p.page for p in pages if p.file == f)
    return [p for p in base if p.file == f and lo <= p.page <= hi + 1]


def find_gaps(rubric: dict, sources: Sources) -> dict[str, list[str]]:
    gaps: dict[str, list[str]] = {}
    warnings = (rubric.get("validation") or {}).get("warnings") or []
    missing = [w["message"] for w in warnings if w.get("check") == "amendment_missing_change"]
    if missing:
        gaps.setdefault("details", []).extend(missing)

    tq = rubric.get("tq_criteria") or []
    cv_rows = [r for r in tq if r.get("evaluation_mode") == "cv_rubric"
               or _CV_ROW.search(f"{r.get('title') or ''} {r.get('description') or ''}")]
    if cv_rows:
        span = _span(_row_pages(rubric, cv_rows, sources.base), sources.base)
        source_count = sum(len(_SOURCE_SUBMARK.findall(p.text)) for p in span)
        rubric_count = sum(len(r.get("slabs") or []) + len(_RUBRIC_MARK.findall(str(r.get("description") or "")))
                           for r in cv_rows)
        if source_count >= 3 and rubric_count < source_count / 2:
            label = sources.label(span)
            gaps.setdefault("tq", []).append(
                f"the key-personnel / CV table on {label} lists {source_count} separately marked sub-criteria, but "
                f"the rubric's CV rows record only {rubric_count} marks; give each role's sub-criteria and their marks")

    for kind, key, label in (("pq", "pq_criteria", "eligibility"), ("tq", "tq_criteria", "technical")):
        rows = rubric.get(key) or []
        if not rows:
            continue
        have = len({str(r.get("rfp_sl_no") or r.get("id")).strip() for r in rows})
        span = _span(_row_pages(rubric, rows, sources.base), sources.base)
        runs = numbered_runs(span)
        if runs and have not in runs and max(runs) > have:
            gaps.setdefault(kind, []).append(
                f"the {label} table on {sources.label(span)} numbers its rows 1 to {max(runs)}, but the rubric has "
                f"{have} {label} row number(s); include every numbered row")
    return gaps


def apply_section(raw: dict, section: str, answer: dict) -> dict:
    """The rubric with one section replaced by a new answer (ambiguities pooled)."""
    out = copy.deepcopy(raw)
    for key in SECTION_KEYS[section]:
        if key != "ambiguities" and key in answer:
            out[key] = answer[key]
    seen: set[str] = set()
    pooled = []
    for a in list(out.get("ambiguities") or []) + list(answer.get("ambiguities") or []):
        sig = re.sub(r"\s+", " ", str(a.get("quote") if isinstance(a, dict) else a)).strip().lower()
        if sig not in seen:
            seen.add(sig)
            pooled.append(a)
    out["ambiguities"] = pooled
    return out


def repair(session: Session, raw: dict, gaps: dict[str, list[str]], ctxs: dict[str, Context]) -> tuple[dict, list[dict[str, Any]]]:
    log: list[dict[str, Any]] = []
    for section in ("tq", "pq", "details"):
        if section not in gaps:
            continue
        gap = "; ".join(gaps[section])
        entry: dict[str, Any] = {"section": section, "gap": gap}
        log.append(entry)
        if session.remaining <= 0:
            entry["outcome"] = "skipped: extraction call ceiling reached"
            continue
        ctx = ctxs[section]
        user = (ctx.user if ctx.mode == "full_text" else ctx.full_user) + REPAIR_SUFFIX.format(gap=gap)
        answer = session.call("rubric_repair", section, False, session.cfg.rubric_retry_max_tokens, user)
        if not answer or not answer.get(MAIN_KEY[section]):
            entry["outcome"] = "rejected: no usable answer for this section"
            continue
        candidate = apply_section(raw, section, answer)
        before = rubric_problem(normalise(copy.deepcopy(raw)))
        after = rubric_problem(normalise(copy.deepcopy(candidate)))
        if after and not before:
            entry["outcome"] = f"rejected: the new answer fails the completeness check ({after})"
            continue
        raw = candidate
        entry["outcome"] = "accepted"
    return raw, log
