"""The technical marks do not add up to the total: whose mistake is it?

- the total is wrong: 'Technical Evaluation (80 Marks)', 'Financial Evaluation (20 Marks)' - 100 is the sum of both;
- a row was missed: the printed table has rows no technical row covers, and exactly they make up the difference: they are added;
- the tender itself is inconsistent: every printed row is there, the printed subtotals add up to the same sum, the text says 'out of 100';
- otherwise nothing is decided and the rubric stays incomplete.
The verdict is kept in ``evaluation_method.marks_check``."""
from __future__ import annotations

import copy
import re
from itertools import combinations
from typing import Any

from .relations import _content

_TECH = re.compile(r"(?i)\btechnical\s+(?:bid\s+|proposal\s+)?(?:evaluation|scores?|scoring|criteria|marks|assessment|bid|proposal|qualification)\b[^\n.;]{0,45}?(?:[(\[:=\u2013-]|\bof\b|\bcarr(?:y|ies)\b|\bfor\b)\s*(?:(?:a\s+)?max(?:imum)?\.?\s*(?:of\s+|marks\s*[:=-]?\s*)?|total\s+)?(\d{2,3})\s*(?:marks?|points?)\b")
_FIN = re.compile(r"(?i)\b(?:financial|commercial|price)\s+(?:bid\s+|proposal\s+)?(?:evaluation|scores?|scoring|criteria|marks|assessment|bid|proposal)\b[^\n.;]{0,45}?(?:[(\[:=\u2013-]|\bof\b|\bcarr(?:y|ies)\b|\bfor\b)\s*(?:(?:a\s+)?max(?:imum)?\.?\s*(?:of\s+)?)?(\d{1,2})\s*(?:marks?|points?)\b")
_CONTENTS = re.compile(r"\.{4,}|\u2026{2,}")
_MINIMUM = re.compile(r"(?i)\b(?:minimum|at\s+least|not\s+less|qualify\w*|cut-?\s?off|pass(?:ing)?|secur\w+|scor(?:e|ing)\s+(?:of\s+)?(?:at|above|\d))\b")
_MARK_CELL = re.compile(r"(?i)^\W*(\d{1,3}(?:\.\d+)?)\s*(?:marks?|points?)?\W*$")
_MARKS_HEAD = re.compile(r"(?i)\bmax(?:imum)?\b|\bmarks?\b|\bpoints?\b|\bweightage\b|\bscores?\b")
_TOTAL = re.compile(r"(?i)^\W*(?:grand\s+|over-?\s?all\s+)?total\b|\bgrand\s+total\b")
_SUBTOTAL = re.compile(r"(?i)\bsub-?\s?total\b|\btotal\s*[,-]?\s*(?:part|section|category|\(?[a-h]\)?\s*$)")
_SLAB = re.compile(r"(?i)^\W*(?:[>\u2265<\u2264]|above|below|up\s*to|upto|more\s+than|less\s+than|between|from\s+\d|single|one|two|three|four|five|\d[\d.,]*\s*(?:-|to|\u2013|%|cr|lakh|years?|yrs|projects?|marks?)|yes\b|no\b)")


def printed_totals(pages: list[dict]) -> tuple[dict[float, str], dict[float, str]]:
    """({technical total: the line}, {financial total: the line}) as the tender prints them."""
    tech: dict[float, str] = {}
    fin: dict[float, str] = {}
    for p in pages:
        for line in (p.get("text") or "").splitlines():
            if _CONTENTS.search(line) or re.search(r"(?i)\billustrat|\bexample\b|\be\.g\b|\bobtain", line):
                continue
            for rx, out in ((_TECH, tech), (_FIN, fin)):
                m = rx.search(line)
                if m and not _MINIMUM.search(line[:m.start(1)]):
                    out.setdefault(float(m.group(1)), re.sub(r"\s+", " ", line).strip()[:200])
    return tech, fin


def printed_rows(pages: list[dict]) -> list[dict]:
    """[{file, page, label, text, marks, kind: row | subtotal | total}] of the marks tables on the pages."""
    from .doc_extract import fix_glyphs  # noqa: PLC0415
    from .qa import table_rows  # noqa: PLC0415

    out: list[dict] = []
    for p in sorted(pages, key=lambda p: (str(p.get("file")), p["page"])):
        column: float | None = None
        width = 0
        for r in table_rows([p]):
            cells = [fix_glyphs(c) for c in r["cells"]]
            head = [i for i, c in enumerate(cells) if c and len(c) <= 30 and _MARKS_HEAD.search(c) and not _MARK_CELL.match(c)]
            if head and not any(_MARK_CELL.match(c) for c in cells[1:] if c):
                best = [i for i in head if re.search(r"(?i)max", cells[i])] or head
                column, width = float(best[-1]), len(cells)
                continue
            filled = [i for i, c in enumerate(cells) if c]
            numeric = [i for i in filled if _MARK_CELL.match(cells[i]) and i != filled[0]]
            if not numeric or len(filled) < 2:
                continue
            at = min(numeric, key=lambda i: abs(i - column)) if column is not None and len(cells) == width else numeric[-1]
            if column is not None and len(cells) == width and abs(at - column) > 2:
                continue
            words = [cells[i] for i in filled if i != at]
            label = words[0] if re.fullmatch(r"\W*(?:[A-Za-z]{0,3}\W*)?\d{0,2}(?:\.\d{1,2})*\W*(?:\(?[a-z]\))?\W*", words[0]) and len(words[0]) <= 8 else ""
            text = " ".join(words[1:] if label else words)
            if len(_content(text)) < 1:
                continue
            kind = "subtotal" if _SUBTOTAL.search(text) else "total" if _TOTAL.search(f"{label} {text}".strip()) or _TOTAL.search(words[0]) else "row"
            out.append({"file": p.get("file", ""), "page": p["page"], "label": label.strip(" ."), "text": text, "name": words[1] if label and len(words) > 1 else words[0],
                        "marks": float(_MARK_CELL.match(cells[at]).group(1)), "kind": kind})
    return out


def _pages_of(rubric: dict, pages: list[dict]) -> list[dict]:
    """The pages the technical rows cite, the pages between them, and the marks-table pages next to them."""
    from .extract import marks_table_keys  # noqa: PLC0415

    cited: set[tuple[str, int]] = set()
    names = {str(p.get("file") or "") for p in pages}
    for r in rubric.get("tq_criteria") or []:
        ref = str(r.get("rfp_page") or "")
        file = next((n for n in sorted(names, key=len, reverse=True) if n and n in ref), next(iter(names)) if len(names) == 1 else "")
        nums = [int(x) for x in re.findall(r"\d+", ref.replace(file, " "))]
        cited |= {(file, n) for n in nums}
    keys = marks_table_keys(pages)
    near = {(p.get("file", ""), p["page"]) for p in pages if any(f in (p.get("file", ""), "") and abs(p["page"] - n) <= 1 for f, n in cited)}
    near |= {k for k in keys if any(k[0] == f and abs(k[1] - n) <= 4 for f, n in cited)}
    return [p for p in pages if (p.get("file", ""), p["page"]) in near]


def _covers(tq: dict, row: dict) -> bool:
    mine = _content(f"{tq.get('title') or ''} {tq.get('description') or ''} {tq.get('source_quote') or ''}")  # not its clause: that is the whole table
    words = _content(row["text"])
    name = _content(row["name"])
    return len(words & mine) >= 0.5 * len(words) or len(name) >= 2 and len(name & mine) >= 0.8 * len(name)


def _label(value: Any) -> str:
    return re.sub(r"[^a-z0-9.]", "", str(value or "").lower()).strip(".")


def unclaimed(rubric: dict, rows: list[dict], own: list[dict] | None = None, orphans: list[dict] | None = None,
              loose: list[dict] | None = None) -> list[dict]:
    """Printed rows with marks that no technical row covers; the slabs of a covered row are none. ``own`` receives the criteria of
    the table: every row that is neither a slab nor a part of the row before it; ``orphans`` the technical rows no printed row was
    read for (a row cut by a page break); ``loose`` the rows without a number under a numbered one: its parts, or criteria."""
    tq = rubric.get("tq_criteria") or []
    printed = {_label(r["label"]) for r in rows if r["label"]}

    def number(t: dict) -> str:
        """The printed row a technical row belongs to: its own number, or for 5(a), 5(b) the 5 when only that is printed."""
        own_no = _label(t.get("rfp_sl_no"))
        m = re.match(r"\d+(?:\.\d+)*(?=[a-z])", own_no)
        return m.group(0) if own_no not in printed and m and m.group(0) in printed else own_no

    groups: dict[str, float] = {}
    for t in tq:
        groups[number(t)] = groups.get(number(t), 0.0) + float(t.get("max_marks") or 0)
    out: list[dict] = []
    owner: dict | None = None  # the last printed row that is a criterion of its own
    free = {id(t) for t in tq}
    seen: set[int] = set()
    for r in rows:
        if r["kind"] != "row":
            owner = None
            continue
        child = owner is not None and (r["label"].startswith(owner["label"] + ".") if r["label"] and owner["label"] else not r["label"] and bool(owner["label"])) and r["marks"] <= owner["marks"]
        if child or _SLAB.search(r["name"]) and (owner is not None and not r["label"]):
            if loose is not None and not r["label"] and not _SLAB.search(r["name"]) and not any(_covers(t, r) for t in tq):
                loose.append(r)
            continue
        if own is not None:
            own.append(r)
        if r["label"] and abs(groups.get(_label(r["label"]), -1.0) - r["marks"]) < 0.01:  # split into parts with the row's number
            parts = {id(t) for t in tq if number(t) == _label(r["label"])}
            free -= parts
            seen |= parts
            owner = r
            continue
        hit = next((t for t in tq if id(t) in free and _covers(t, r) and abs((float(t.get("max_marks") or 0) or float(t.get("group_max") or 0)) - r["marks"]) < 0.01), None) \
            or next((t for t in tq if _covers(t, r)), None)
        if hit is None:
            out.append(r)
        else:
            free.discard(id(hit))
            seen.add(id(hit))
        owner = r
    if orphans is not None:
        orphans += [t for t in tq if id(t) not in seen]
    return out


def _scoring_part(rows: list[dict], tq: list[dict]) -> list[dict]:
    """The rows from the first to the last table with a technical row in it; a table ends with its total (payment milestones after
    it have figures too)."""
    parts: list[list[dict]] = [[]]
    for r in rows:
        parts[-1].append(r)
        if r["kind"] == "total" or r["kind"] == "subtotal" and re.search(r"(?i)\band\b|\ball\b|\+", r["text"]):
            parts.append([])
    return [r for part in parts if any(r["kind"] == "row" and any(_covers(t, r) for t in tq) for r in part) for r in part]


def _missing(rows: list[dict], gap: float) -> list[dict] | None:
    """The only choice of unclaimed rows whose marks are exactly the difference; None when there is none or more than one."""
    if not rows or gap <= 0:
        return None
    if abs(sum(r["marks"] for r in rows) - gap) < 0.01:
        return rows
    if len(rows) > 12:
        return None
    fits = [c for n in range(1, min(4, len(rows)) + 1) for c in combinations(rows, n) if abs(sum(r["marks"] for r in c) - gap) < 0.01]
    return list(fits[0]) if len(fits) == 1 else None


def settle_marks(rubric: dict, pages: list[dict]) -> dict[str, Any] | None:
    """Decides a conflict between the technical rows and the total; None when there is none."""
    from .normalise import num, tq_groups  # noqa: PLC0415

    em = rubric.get("evaluation_method") or {}
    tq = rubric.get("tq_criteria") or []
    total = num(em.get("total_technical_marks"))
    if not tq or not total:
        return None
    have = sum(tq_groups(rubric).values())
    if abs(have - total) <= 0.5:
        return None
    check: dict[str, Any] = {"rows_sum": have, "stated_total": total}
    tech, fin = printed_totals(pages)
    if have in tech and total not in tech and (any(abs(have + f - total) < 0.01 for f in fin) or not fin):
        em["total_technical_marks_by_model"], em["total_technical_marks"] = total, have
        check.update(verdict="total_corrected", stated_total=have, quote=tech[have],
                     note=f"the technical part carries {have:g} marks; {total:g} is the technical and the financial part together")
        em["marks_check"] = check
        return check
    rows = _scoring_part(printed_rows(_pages_of(rubric, pages)), tq)
    own: list[dict] = []
    orphans: list[dict] = []
    loose: list[dict] = []
    free = unclaimed(rubric, rows, own, orphans, loose)
    # rows are only added when the printed table as a whole (with the rows a page break hid from it) makes the total: then nothing
    # in it was misread
    whole = sum(r["marks"] for r in own if r["marks"] < total) + sum(float(t.get("max_marks") or 0) for t in orphans)
    target = next((t for t in dict.fromkeys([total, *tech]) if abs(whole - t) < 0.01), None)
    if target is None:  # 'Presentation before the committee 15' without a number: a criterion when the table needs it for its total
        target = total
        more = _missing([r for r in loose if r["marks"] < total], total - whole)
        if more:
            whole += sum(r["marks"] for r in more)
            free = [r for r in rows if any(r is x for x in free + more)]
    found = _missing([r for r in free if r["marks"] < total], target - have) if abs(whole - target) < 0.01 else None
    if found:
        used = {str(r.get("id") or "") for r in tq}
        several = len({p.get("file") for p in pages}) > 1
        n = len(tq)
        for r in found:
            n += 1
            while f"TQ-{n}" in used:
                n += 1
            used.add(f"TQ-{n}")
            tq.append({"id": f"TQ-{n}", "rfp_sl_no": r["label"] or f"{r['name'][:40]}", "title": r["name"][:120], "description": r["text"][:900], "max_marks": r["marks"],
                       "rfp_page": f"{r['file']} p.{r['page']}" if several else f"p.{r['page']}", "source_quote": r["name"], "slabs": [], "recovered_from_table": True, "needs_review": True,
                       "review_reasons": ["read from the printed marks table by code: the other rows leave exactly these marks open"]})
        if target != total:
            em["total_technical_marks_by_model"], em["total_technical_marks"] = total, target
        check.update(verdict="rows_recovered", stated_total=target, rows=[f"{r['name'][:80]}: {r['marks']:g}" for r in found])
        em["marks_check"] = check
        return check
    subtotals = [r["marks"] for r in rows if r["kind"] == "subtotal"]
    criteria = [r for r in rows if r["kind"] == "row"]
    if not free and (len(subtotals) >= 2 and abs(sum(subtotals) - have) < 0.01 or
                     len(criteria) >= 3 and any(r["kind"] == "total" and abs(r["marks"] - have) < 0.01 for r in rows)):
        check.update(verdict="tender_inconsistent", subtotals=subtotals,
                     note=f"every printed row is there and adds up to {have:g}, the tender says {total:g}: a contradiction in the tender, to be asked in the pre-bid queries")
        em["marks_check"] = check
        amb = rubric.setdefault("ambiguities", [])
        issue = f"the technical marks printed in the table add up to {have:g}, the text says {total:g}"
        if isinstance(amb, list) and not any(issue == a.get("issue") for a in amb if isinstance(a, dict)):
            amb.append({"page": str(tq[-1].get("rfp_page") or ""), "quote": next((f"{r['text']} {r['marks']:g}" for r in rows if r["kind"] != "row"), ""), "issue": issue, "origin": "marks_check"})
        return check
    check.update(verdict="unresolved", unclaimed=[f"p.{r['page']} {r['name'][:80]}: {r['marks']:g}" for r in free][:12])
    em["marks_check"] = check
    return check


_EACH = re.compile(r"(?i)(?:minimum|at\s*least|not\s+less\s+than)\s+(?:of\s+)?(\d{1,2}(?:\.\d+)?)\s*(?:%|per\s?cent)[^.%]{0,80}?\b(?:in|under|for|from)\s+each\s+(?:and\s+every\s+)?(?:one\s+)?(?:of\s+the\s+)?(?:(?!project|work|year|bidder)[\w-]+\s+){0,4}?"
                   r"(?:parameters?|criteri(?:a|on)|heads?|sections?|categor(?:y|ies)|components?)\b")


def minimum_in_each(rubric: dict, pages: list[dict]) -> list[dict]:
    """'... minimum 70% qualifying marks in each of the broad evaluation parameters': the pass mark holds for every head of the
    marks table (A, B, C ...), so each head gets its ``category_minimums`` entry. An answer of the model is left as it is."""
    em = rubric.get("evaluation_method")
    tq = [t for t in rubric.get("tq_criteria") or [] if isinstance(t, dict) and t.get("id")]
    if not isinstance(em, dict) or em.get("category_minimums") or not tq:
        return []
    hit = next(((m, p) for p in pages for m in [_EACH.search(re.sub(r"\s+", " ", str(p.get("text") or "")))] if m), None)
    if hit is None:
        return []
    heads: dict[str, list[dict]] = {}
    for t in tq:
        m = re.match(r"\W*([A-Za-z]|\d{1,2})(?![A-Za-z0-9])", str(t.get("rfp_sl_no") or ""))
        if not m:
            return []  # a row whose head is not known: the rule stays in the text only
        heads.setdefault(m.group(1).upper(), []).append(t)
    if len(heads) < 2:
        return []
    m, p = hit
    em["category_minimums"] = [{"name": f"{h}: {rows[0].get('title') or ''}" if len(rows) == 1 else h, "criterion_ids": [t["id"] for t in rows], "min_percent": float(m.group(1)),
                                "page": f"p.{p.get('page')}", "quote": m.group(0)} for h, rows in heads.items()]
    return em["category_minimums"]


def marks_from_steps(rubric: dict, sources: Any) -> int:
    """A row read with 0 marks whose own steps give marks ('5 modules: 2, more than 8 modules: 5') is worth its highest step - also one
    taken for the heading of its parts (1.2 beside 1.2(b)) when no part has these steps. Tried on a copy and kept only when all rows,
    with a scaled section if the tender has one, then add up to the printed total."""
    from .repair import marks_conflict, scale_groups  # noqa: PLC0415

    if not marks_conflict(rubric):
        return 0
    trial = copy.deepcopy(rubric)
    done = 0
    for t in trial.get("tq_criteria") or []:
        if not isinstance(t, dict) or float(t.get("max_marks") or 0) > 0:
            continue
        steps = [float(x["marks"]) for x in t.get("slabs") or [] if isinstance(x, dict) and isinstance(x.get("marks"), (int, float))]
        own = str(t.get("rfp_sl_no") or "").strip()
        parts = [o for o in trial["tq_criteria"] if o is not t and isinstance(o, dict) and own and str(o.get("rfp_sl_no") or "").startswith(own) and o.get("slabs")]
        if not steps or max(steps) <= 0 or any(p["slabs"] == t["slabs"] for p in parts):
            continue
        t["max_marks"], t["max_marks_from_steps"] = max(steps), True
        t.pop("is_group", None)
        done += 1
    if not done:
        return 0
    if marks_conflict(trial):
        scale_groups(trial, sources)
    if marks_conflict(trial):
        return 0
    rubric["tq_criteria"] = trial["tq_criteria"]
    return done


_WEIGHTED_STAGE = re.compile(r"(?i)\b(stage|section|part|phase)\s+([A-Z]|[IVX]{1,4}|\d)\s*\(\s*(\d{1,2})\s*%\s*(?:in\s+)?weight")


def scoring_tables(pages: list[dict]) -> list[str]:
    """Where a tender prints its scoring scheme more than once: 'Stage A (40% weight ...)' on page 7 for one kind of bidder and again on
    page 14 for another. [] for one scheme."""
    seen: dict[str, list[tuple[str, int]]] = {}
    for p in pages:
        for m in _WEIGHTED_STAGE.finditer(re.sub(r"\s+", " ", str(p.get("text") or ""))):
            seen.setdefault(f"{m.group(1).lower()} {m.group(2).upper()}", []).append((str(p.get("file") or ""), int(p.get("page") or 0)))
    for places in seen.values():
        starts = [places[0]]
        for f, n in places[1:]:
            if f != starts[-1][0] or n - starts[-1][1] >= 3:
                starts.append((f, n))
        if len(starts) > 1:
            return [f"p.{n}" for _, n in starts]
    return []


def say_if_reliable(rubric: dict, pages: list[dict]) -> bool | None:
    """``evaluation_method.marks_reliable``: False when nothing may be scored on the technical marks, with ``marks_note`` in plain
    words; None when the tender scores nothing or prints no total to compare with."""
    from .repair import marks_conflict  # noqa: PLC0415

    em = rubric.get("evaluation_method")
    tq = [t for t in rubric.get("tq_criteria") or [] if isinstance(t, dict)]
    if not isinstance(em, dict):
        return None
    tables, problem = scoring_tables(pages) if tq else [], marks_conflict(rubric)
    note = ""
    if tables:
        note = (f"The tender prints its scoring scheme {len(tables)} times ({', '.join(tables)}), so there is more than one scoring table, as a rule for different kinds of bidder. "
                "The rows here do not say which table they belong to: do not score on them.")
    elif (em.get("marks_check") or {}).get("verdict") == "tender_inconsistent":
        c = em["marks_check"]
        note = (f"The tender contradicts itself: every printed row is here and they add up to {float(c.get('rows_sum') or 0):g} marks, but the tender says {float(c.get('stated_total') or 0):g}. "
                "Ask the authority; do not score on these marks before that.")
    elif problem:
        note = f"The technical marks are not reliable: {problem}. Do not score on them before the marks table has been checked."
    em["marks_reliable"] = False if note else True if tq and em.get("total_technical_marks") else None
    em.pop("marks_note", None)
    if note:
        em["marks_note"] = note
    for t in tq:
        reasons = [x for x in t.get("review_reasons") or [] if x != _NOT_RELIABLE]
        if note:
            t["needs_review"], t["review_reasons"] = True, [*reasons, _NOT_RELIABLE]
        elif len(reasons) != len(t.get("review_reasons") or []):
            t["review_reasons"], t["needs_review"] = reasons, bool(reasons)
    return em["marks_reliable"]


_NOT_RELIABLE = "the technical marks of this tender are not reliable (see evaluation_method.marks_note)"


def _squeezed(text: str) -> tuple[str, list[int]]:
    """The text without spaces, in small letters, and where each of its characters stands in the original."""
    at = [i for i, ch in enumerate(text) if not ch.isspace()]
    return "".join(text[i].lower()[:1] or text[i] for i in at), at


def _next_number(text: str, at: list[int], start: int) -> list[int]:
    """[where the next numbered row of the printed table begins], also when the rubric has no such row: '8.' after '7.'. A row whose own
    number is not printed ends at the first number of one line that is followed by words. Positions in the text without spaces."""
    here = at[start]
    own = re.match(r"\s*(\d{1,2})(?=[.)\s])", text[here:]) or re.search(r"(?:^|\n)\s*(\d{1,2})[.)]?\s*$", text[max(0, here - 12):here])
    after = text[here + 1:]
    if own:
        m = re.search(rf"\n\s*{int(own.group(1)) + 1}(?:[.)]\s*|\s*\n\s*|\s+)(?=[A-Za-z(])", after)
    else:
        m = re.search(r"\n\s*\d{1,2}[.)]\s*\n?\s*(?=[A-Z][a-z])", after)
    if not m:
        return []
    raw = here + 1 + m.start()
    return [next((i for i, x in enumerate(at) if x > raw), len(at))]


def whole_scored_text(rubric: dict, pages: list[dict]) -> int:
    """A scored row's ``clause_text`` holds every step of its marks that is printed: a text that ends after the first step ('2 to 5 crore 5')
    is taken on to the last one, from the page itself. Never past the start of the next scored row; a row whose steps are worded otherwise
    than printed keeps its text. Runs last, so no check and no total depends on it. Returns how many rows were completed."""
    rows = [r for r in rubric.get("tq_criteria") or [] if isinstance(r, dict)]
    opening = {id(r): [_squeezed(str(r.get(k) or ""))[0][:45] for k in ("clause_text", "source_quote", "description")] for r in rows}
    done = 0
    for r in rows:
        labels = [_squeezed(str(s["label"]))[0] for s in r.get("slabs") or [] if isinstance(s, dict) and s.get("label")]
        have = _squeezed(str(r.get("clause_text") or ""))[0]
        if not labels or all(x in have for x in labels):
            continue
        file, _, numbers = str(r.get("rfp_page") or "").rpartition("p.")
        nums = [int(n) for n in re.findall(r"\d+", numbers)]
        here = [p for p in pages if nums and nums[0] <= int(p.get("page") or 0) <= nums[-1] + 1 and (not file.strip() or p.get("file") == file.strip())]
        if len({p.get("file") for p in here}) != 1:
            continue
        text = "\n".join(str(p.get("text") or "") for p in here)
        flat, at = _squeezed(text)
        start = next((i for o in opening[id(r)] if len(o) >= 12 and flat.count(o) == 1 for i in [flat.find(o)]), -1)
        if start < 0:
            continue
        others = [i for x in rows if x is not r for o in opening[id(x)] if len(o) >= 12 and o not in opening[id(r)] for i in [flat.find(o, start + 1)] if i > start]
        stop = min([*others, start + 3000, len(flat), *_next_number(text, at, start)])
        ends = [(i + len(x)) for x in labels for i in [flat.find(x, start, stop)] if i >= 0]
        if len(ends) < len(labels):  # one step is worded otherwise than printed: a text that stops before it would look complete
            continue
        end = max(ends)
        marks = re.match(r"\s*[:=\u2013-]?\s*\d+(?:\.\d+)?\s*(?:marks?)?(?![\w.])", text[at[end - 1] + 1:], re.I)  # the marks printed beside the last step
        new = text[at[start]:at[end - 1] + 1 + (marks.end() if marks else 0)].strip()
        if len(new) > len(str(r.get("clause_text") or "")):
            r["clause_text"] = new
            done += 1
    return done
