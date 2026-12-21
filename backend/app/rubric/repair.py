"""Optional gap repair (RUBRIC_REPAIR / --repair on): one focused follow-up call per section whose gap the source
text shows, naming the gap, then re-validation. Calls count within the extraction ceiling. Code never fills values:
it only decides whether to ask again, and whether the new answer for that section is kept.

Gaps looked for (generic, no tender-specific wording):
- details: an amendment that prints a new submission / opening date with no matching corrigenda_changes entry
  (validation's ``amendment_missing_change`` warnings);
- tq: a key-personnel / CV table on the pages of the CV rows lists many separately marked sub-criteria
  ("(1 marks)", "(2 Marks)" ...) while the rubric's CV rows record fewer than half as many marks;
Always-on (``validation_gaps``, one targeted retry per section within the ceiling): the original submission date is
not on a deadline line; pq rows whose text is in neither the RFP nor an amendment; numbered clauses (1, 2 ... /
3.1, 3.2 ... / (1), (2) ...) on the table pages that no row carries.
A repaired section is kept only if it does not make the completeness check worse.
"""
from __future__ import annotations

import copy
import re
from typing import Any

from .extract import SECTION_KEYS, Context, Session
from .normalise import normalise, rubric_problem, tq_groups
from .validate import Page, Sources, pages_of

REPAIR_SUFFIX = ("\n\nA CHECK OF YOUR PREVIOUS ANSWER AGAINST THE TENDER TEXT FOUND THIS GAP: {gap}. Re-read those "
                 "pages and return this part of the rubric again, complete.")
MAIN_KEY = {"details": "tender_meta", "pq": "pq_criteria", "tq": "tq_criteria"}
_CV_ROW = re.compile(r"key\s+personnel|key\s+expert|curriculum\s+vitae|\bcvs?\b|\bresumes?\b|team\s+leader", re.I)
_SOURCE_SUBMARK = re.compile(r"\(\s*\d+(?:\.\d+)?\s*marks?\s*\)", re.I)
_RUBRIC_MARK = re.compile(r"\(\s*\d+(?:\.\d+)?\s*(?:marks?)?\s*\)|\b\d+(?:\.\d+)?\s*marks?\b", re.I)
_BARE_NUMBER = re.compile(r"^\s*(\d{1,2})\s*\.?\s*$")  # used by numbered_runs (kept for callers)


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

    return gaps


_LABEL = re.compile(r"^\s*(\(\d{1,2}\)|\d{1,2}(?:\.\d{1,2}){0,2})\.?(?=\s|$)")


def _norm_label(v: Any) -> str:
    t = re.sub(r"\s+", "", str(v or "")).lower().strip(".")
    t = re.sub(r"\((\d{1,2})\)", r".\1", t).strip(".")
    return t


def clause_runs(pages: list[Page]) -> list[list[str]]:
    """Runs of consecutive clause numbers at line starts, per numbering family: 1, 2, 3 ... / 3.1, 3.2 ... /
    (1), (2) ... A run restarts at 1."""
    families: dict[tuple[str, str], list[list[str]]] = {}
    for p in pages:
        for line in p.text.splitlines():
            m = _LABEL.match(line)
            if not m:
                continue
            raw = m.group(1)
            if raw.startswith("("):
                fam, n, full = ("paren", ""), int(raw.strip("()")), raw.strip("()")
            elif "." in raw:
                parent, last = raw.rsplit(".", 1)
                fam, n, full = ("dot", parent), int(last), raw
            else:
                fam, n, full = ("int", ""), int(raw), raw
            runs = families.setdefault(fam, [])
            if n == 1:
                runs.append([full])
            elif runs and runs[-1] and int(runs[-1][-1].rsplit(".", 1)[-1]) == n - 1:
                runs[-1].append(full)
    return [r for runs in families.values() for r in runs]


def missing_clause_numbers(rows: list[dict], pages: list[Page]) -> list[str]:
    """Clause numbers of the numbered table on these pages that no row carries (best-matching run, >= 2 matches)."""
    have = {_norm_label(r.get("rfp_sl_no") or r.get("id")) for r in rows}

    def matches(label: str) -> bool:
        lab = _norm_label(label)
        return any(h == lab or h.endswith("." + lab) for h in have)

    best, best_hits = [], 0
    for run in clause_runs(pages):
        hits = sum(1 for lab in run if matches(lab))
        if hits > best_hits or (hits == best_hits and len(run) > len(best)):
            best, best_hits = run, hits
    if best_hits < 2:
        return []
    return [lab for lab in best if not matches(lab)]


def validation_gaps(rubric: dict, sources: Sources) -> dict[str, list[str]]:
    """Gaps that always get one targeted retry of their section (within the ceiling): F3, F5b, F5c."""
    gaps: dict[str, list[str]] = {}
    for w in (rubric.get("validation") or {}).get("warnings") or []:
        if w.get("check") == "key_dates" and "original_submission_date" in w["message"] and "deadline line gives" in w["message"]:
            gaps.setdefault("details", []).append(
                w["message"] + ". original_submission_date is the bid submission deadline before any extension, never "
                "the publication or issue date")
    info = {r["id"]: r for r in (rubric.get("validation") or {}).get("rows", [])}
    lost = [r["id"] for r in rubric.get("pq_criteria") or [] if info.get(r.get("id"), {}).get("evidence_status") == "not_found_in_source"]
    if lost:
        gaps.setdefault("pq", []).append(
            f"the text of row(s) {', '.join(lost)} is found neither in the RFP nor in any amendment; copy each clause "
            "exactly as printed, and apply an amendment only to the clause it names")
    for kind, key, label in (("pq", "pq_criteria", "eligibility"), ("tq", "tq_criteria", "technical")):
        rows = rubric.get(key) or []
        if not rows:
            continue
        span = _span(_row_pages(rubric, rows, sources.base), sources.base)
        missing = missing_clause_numbers(rows, span)
        if missing:
            gaps.setdefault(kind, []).append(
                f"the {label} table on {sources.label(span)} has numbered clause(s) {', '.join(missing)} that the "
                f"rubric does not include; include every numbered clause")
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


def repair(session: Session, raw: dict, gaps: dict[str, list[str]], ctxs: dict[str, Context],
           repair_sections: set[str] | None = None) -> tuple[dict, list[dict[str, Any]]]:
    """One call per section with a gap. Purpose ``rubric_repair`` when the section has a --repair gap, else
    ``rubric_validation_retry`` (the always-on targeted retries)."""
    repair_sections = set(gaps) if repair_sections is None else repair_sections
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
        purpose = "rubric_repair" if section in repair_sections else "rubric_validation_retry"
        entry["purpose"] = purpose
        answer = session.call(purpose, section, False, session.cfg.rubric_retry_max_tokens, user, ctx.images)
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


MARKS_SUFFIX = ("\n\nA CHECK OF YOUR PREVIOUS ANSWER FOUND A CONFLICT (not a gap): {problem}. Re-read the technical "
                "evaluation table and its page images and return tq_criteria again with each row's marks exactly as "
                "printed (a sub-row's marks belong to its group, not added to it).")


def marks_conflict(r: dict) -> str:
    """The technical rows' marks against the tender's printed total ('' = consistent or nothing to compare)."""
    try:
        total = float((r.get("evaluation_method") or {}).get("total_technical_marks") or 0)
        tq_sum = sum(tq_groups(r).values())
    except (TypeError, ValueError):
        return ""
    if r.get("tq_criteria") and total and abs(tq_sum - total) > 0.5:
        return f"technical rows add up to {tq_sum:g} but the tender's total is {total:g}"
    return ""


def recheck_marks(session: Session, raw: dict, ctx: Context, problem: str) -> tuple[dict | None, dict[str, Any]]:
    """C6-compatible consistency re-ask: the technical rows contradict the tender's printed total, so the tq section is
    asked once to re-read its marks. Code keeps the new answer only when its rows add up to the printed total and it
    keeps most rows; otherwise the first answer stays (flagged)."""
    entry: dict[str, Any] = {"section": "tq", "purpose": "rubric_marks_recheck", "conflict": problem}
    if session.remaining <= 0:
        entry["outcome"] = "skipped: extraction call ceiling reached"
        return None, entry
    user = (ctx.user if ctx.mode == "full_text" else ctx.full_user) + MARKS_SUFFIX.format(problem=problem)
    answer = session.call("rubric_marks_recheck", "tq", False, session.cfg.rubric_retry_max_tokens, user, ctx.images)
    if not answer or not answer.get("tq_criteria"):
        entry["outcome"] = "rejected: no usable answer"
        return None, entry
    candidate = apply_section(raw, "tq", answer)
    conflict = marks_conflict(normalise(copy.deepcopy(candidate)))
    if conflict:
        entry["outcome"] = f"rejected: still in conflict ({conflict})"
        return None, entry
    if len(candidate.get("tq_criteria") or []) < 0.7 * len(raw.get("tq_criteria") or []):
        entry["outcome"] = "rejected: the new answer drops rows"
        return None, entry
    entry["outcome"] = "accepted"
    return candidate, entry
