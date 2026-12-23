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


def _row_areas(rubric: dict, rows: list[dict], base: list[Page]) -> list[tuple[list[Page], list[dict]]]:
    """The areas the rows were read from: per file, neighbouring cited pages (and the page before and after), with the rows citing
    them. A row cited 80 pages away is another area, not one span over everything between."""
    info = {r["id"]: r for r in (rubric.get("validation") or {}).get("rows", [])}
    files = list(dict.fromkeys(p.file for p in base))
    cited: dict[str, dict[int, list[dict]]] = {}
    for row in rows:
        ref = str(row.get("rfp_page") or "")
        file = next((f for f in files if f in ref), files[0] if len(files) == 1 else None)
        if file is None:
            continue
        for n in set(info.get(row.get("id"), {}).get("pages") or []) or pages_of(ref.replace(file, "")):
            cited.setdefault(file, {}).setdefault(n, []).append(row)
    out = []
    for file, by_page in cited.items():
        nums = sorted(by_page)
        groups = [[nums[0]]]
        for n in nums[1:]:
            groups[-1].append(n) if n - groups[-1][-1] <= 2 else groups.append([n])
        for g in groups:
            members = list({id(r): r for n in g for r in by_page[n]}.values())
            out.append(([p for p in base if p.file == file and g[0] - 1 <= p.page <= g[-1] + 1], members))
    return out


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


_CONDITION = re.compile(r"(?i)\b(?:shall|must|should|minimum|at\s+least|not\s+less\s+than|valid|certificat\w*|registration|registered|experience|"
                        r"turnover|net\s*-?\s*worth|required|eligib\w*|undertaking|declaration)\b")


def _numbered_lists(pages: list[Page]) -> list[list[tuple[str, int, str]]]:
    """Printed numbered lists as (label, page, first text of the item): one numbering family (1, 2 ... / 5.1, 5.2 ... /
    (1), (2) ...), in order, on the same or the next page. A skipped number (a list printed 4, 6) does not end a list."""
    lists: dict[tuple, list[list[tuple[str, int, str]]]] = {}
    for p in pages:
        lines = p.text.splitlines()
        for k, line in enumerate(lines):
            m = _LABEL.match(line)
            if not m:
                continue
            raw = m.group(1)
            text = " ".join([line[m.end():]] + lines[k + 1:k + 6]).strip()
            if raw.startswith("("):
                fam, n, full = (p.file, "paren", ""), int(raw.strip("()")), raw.strip("()")
            elif "." in raw:
                parent, last = raw.rsplit(".", 1)
                fam, n, full = (p.file, "dot", parent), int(last), raw
            else:
                fam, n, full = (p.file, "int", ""), int(raw), raw
            runs = lists.setdefault(fam, [])
            open_run = runs[-1] if runs else None
            if n == 1:
                runs.append([(full, p.page, text)])
            elif open_run and p.page - open_run[-1][1] <= 1 and 1 <= n - int(open_run[-1][0].rsplit(".", 1)[-1]) <= 2:
                open_run.append((full, p.page, text))
    return [r for runs in lists.values() for r in runs]


def missing_clause_numbers(rows: list[dict], pages: list[Page], wanted: re.Pattern | None = None) -> list[str]:
    """Numbers of the lists the rows were read from that no row carries. A list counts as "the rows' list" only when at
    least two rows AND at least 40 % of its items match it: an unrelated numbered list on the same pages never does.
    Every such list is checked, not only the best one. ``wanted``: when fewer than 60 % of
    a list's items are rows, a missing item is reported only if its text matches."""
    have: set[str] = set()
    for r in rows:
        for v in [r.get("rfp_sl_no") or r.get("id")] + [x.get("clause") for x in r.get("variants") or [] if isinstance(x, dict)] \
                + [x.get("rfp_sl_no") for x in r.get("parts") or [] if isinstance(x, dict)]:
            if v:
                have.add(_norm_label(v))

    def matches(label: str) -> bool:
        lab = _norm_label(label)
        return any(h == lab or h.endswith("." + lab) or (h.startswith(lab) and not h[len(lab)].isdigit()
                                                         and not re.match(r"\.\d", h[len(lab):])) for h in have)

    out: list[str] = []
    for items in _numbered_lists(pages):
        labels = [lab for lab, _, _ in items]
        hits = [lab for lab in labels if matches(lab)]
        if len(hits) >= 2 and len(hits) >= 0.4 * len(labels):
            out += [lab for lab, _, text in items if lab not in hits and lab not in out
                    and (wanted is None or len(hits) >= 0.6 * len(labels) or wanted.search(text))]
    return out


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
        if kind == "pq":  # a list of submission instructions with a condition or two in it is not the eligibility list
            rows = [r for r in rows if str(r.get("stage") or "bid") == "bid"]
        for span, group in _row_areas(rubric, rows, sources.base):
            missing = missing_clause_numbers(group, span, _CONDITION if kind == "pq" else None)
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


_SCALE_RULES = (
    # "Ps = calculated Ps / 100 * 70"
    re.compile(r"(?i)/\s*(?P<raw>\d{2,4})\s*\)?\s*[*x\u00d7]\s*(?P<to>\d{1,3})\b"),
    # "= marks x 70 / 100"
    re.compile(r"(?i)[*x\u00d7]\s*\(?\s*(?P<to>\d{1,3})\s*/\s*(?P<raw>\d{2,4})\b"),
    # "marks out of 100 will be scaled / converted / normalised / prorated / reduced to 70"
    re.compile(r"(?i)out\s+of\s+(?P<raw>\d{2,4})\b[^.\n]{0,120}?\b(?:scaled|converted|normali[sz]ed|pro-?rated|reduced|brought)\b"
               r"[^.\n]{0,40}?\bto\s+(?:a\s+(?:scale|maximum|weightage)\s+of\s+)?(?P<to>\d{1,3})\b"),
)


def scale_groups(rubric: dict, sources: Sources) -> int:
    """A section scored out of A and scaled to B ("points out of 100, x 70 / 100"): its rows count with their scaled marks.
    Applied only when the tender prints the rule, one section's rows add up to exactly A, and with B in place of A all
    rows add up to the printed total. ``raw_max_marks`` keeps the printed marks (slabs stay as printed) and
    ``marks_scale`` = {"raw_total", "scaled_to", "factor"} documents it."""
    rows = [r for r in rubric.get("tq_criteria") or [] if isinstance(r, dict)]
    if not rows or any(r.get("marks_scale") for r in rows) or not marks_conflict(rubric):
        return 0
    total = float((rubric.get("evaluation_method") or {}).get("total_technical_marks") or 0)
    marks = {id(r): float(r.get("max_marks") or 0) for r in rows if not r.get("is_group")}
    current = sum(tq_groups(rubric).values())
    groups: dict[str, list[dict]] = {}
    for r in rows:
        m = re.match(r"\s*(?:tq[-\s]*)?([a-z]?\d{1,2}|[a-z])\b", str(r.get("rfp_sl_no") or ""), re.I)
        if m and id(r) in marks:
            groups.setdefault(m.group(1).lower(), []).append(r)
    text = "\n".join(p.text for p in sources.base)
    found = {(float(m.group("raw")), float(m.group("to"))) for rx in _SCALE_RULES for m in rx.finditer(text)}
    hits = [(g, raw, to) for raw, to in found for g in groups.values()
            if 0 < to < raw and abs(sum(marks[id(r)] for r in g) - raw) < 0.01 and abs(current - raw + to - total) < 0.5]
    if len(hits) != 1:
        return 0
    group, raw, to = hits[0]
    for r in group:
        r["raw_max_marks"] = r["max_marks"]
        r["max_marks"] = round(marks[id(r)] * to / raw, 4)
        r["marks_scale"] = {"raw_total": raw, "scaled_to": to, "factor": round(to / raw, 6)}
    tm = rubric.get("tender_meta") or {}
    if str(tm.get("extraction_warning") or "").startswith("technical rows add up"):
        tm["extraction_warning"] = None
    return len(group)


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
    if ((r.get("evaluation_method") or {}).get("marks_check") or {}).get("verdict") == "tender_inconsistent":
        return ""  # every printed row is there; the tender contradicts itself
    if r.get("tq_criteria") and total and abs(tq_sum - total) > 0.5:
        return f"technical rows add up to {tq_sum:g} but the tender's total is {total:g}"
    return ""


def missing_marks_hint(check: dict | None) -> str:
    """Where to look: how many marks are open and which printed rows no technical row covers."""
    if not check or check.get("verdict") != "unresolved":
        return ""
    gap = float(check.get("stated_total") or 0) - float(check.get("rows_sum") or 0)
    if gap <= 0:
        return ""
    rows = "; ".join(check.get("unclaimed") or [])
    return (f" {gap:g} marks are not covered by any row. Look for a row continued on the next page, a row without a number, and a "
            f"presentation, demonstration or interview row; also make sure that the total is the total of the TECHNICAL part alone."
            + (f" Printed rows that no returned row covers: {rows}." if rows else ""))


def recheck_marks(session: Session, raw: dict, ctx: Context, problem: str, check: dict | None = None) -> tuple[dict | None, dict[str, Any]]:
    """C6-compatible consistency re-ask: the technical rows contradict the tender's printed total, so the tq section is
    asked once to re-read its marks. Code keeps the new answer only when its rows add up to the printed total and it
    keeps most rows; otherwise the first answer stays (flagged)."""
    entry: dict[str, Any] = {"section": "tq", "purpose": "rubric_marks_recheck", "conflict": problem}
    if session.remaining <= 0:
        entry["outcome"] = "skipped: extraction call ceiling reached"
        return None, entry
    user = (ctx.user if ctx.mode == "full_text" else ctx.full_user) + MARKS_SUFFIX.format(problem=problem) + missing_marks_hint(check)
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
