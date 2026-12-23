"""What a corrigendum does to the rows it names, applied in code to the list of changes the model extracted.

- a deletion: the row stays visible with ``status: deleted`` and ``deleted_by`` {file, page, quote}; it is no live condition any
  more (every reader of bid conditions takes active rows only). The words 'deleted / omitted / withdrawn' must be printed in the
  amendment beside the clause or its text. Deleting one sub-item or some words takes just these out of the row.
- a changed value: the row's ``requirement`` states it, ``requirement_before`` keeps the old text, and an old version of the
  same condition no longer competes with the new one.
- a change that names a clause without saying what becomes of it leaves the text alone and asks for a review.
"""
from __future__ import annotations

import re
from typing import Any

from .relations import _content, flat, fold_same, numbers, quantities

_GONE = r"(?:deleted|omitted|withdrawn|removed|dropped|struck\s+off|scrapped)"
_DELETES = re.compile(
    rf"(?i)^\W*(?:(?:this|the|said)\s+)?(?:(?:clause|criteri\w+|condition|item|row|point|para\w*|requirement|sub-?\s?clause)\s+)?{_GONE}\b"
    rf"|\b(?:stands?|is|are|was|were|has\s+been|have\s+been|shall\s+be|may\s+be|to\s+be|be)\s+(?:hereby\s+|now\s+|treated\s+as\s+|considered\s+(?:as\s+)?|read\s+as\s+)*{_GONE}\b"
    rf"|\b(?:is|are|stands?|shall\s+be)\s+(?:no\s+longer|not)\s+applicable\b|\bno\s+longer\s+(?:required|applicable)\b")
_NOT_DELETED = re.compile(rf"(?i)\bnot\s+(?:be\s+|been\s+)?{_GONE}\b|\b{_GONE}\b[^.;]{{0,30}}\b(?:and|but)\s+(?:is\s+|are\s+)?(?:replaced|substituted|re-?placed|revised|read)\b|\breplaced\s+(?:by|with)\b"
                          rf"|\b(?:kindly|please|request\w*|suggest\w*)\b[^.;]{{0,60}}\b(?:delete|remove|omit|waive|{_GONE[3:-1]})\b")
_QUOTED = re.compile(r"[\"\u201c\u2018']([^\"\u201c\u201d\u2018\u2019]{4,400})[\"\u201d\u2019']")
_PAGE_REF = re.compile(r"(?i)\b(?:pages?|pg|pp?)\b\s*(?:nos?|numbers?)?\s*[.:#-]*\s*\d+(?:\s*(?:-|to|&|and|,)\s*\d+)*(?:\s+of\s+\d+)?")
_LABEL = re.compile(r"\d{1,2}(?:\.\d{1,2}){0,3}(?:\s*\(\s*\w{1,4}\s*\))*")
_SUB_ONLY = re.compile(r"(?i)\b(?:sub-?\s?(?:clause|item|point|para\w*)|item|bullet|point)\s*(?:no\.?)?\s*\(?\s*([a-z]|[ivx]{1,4})\s*\)")
_ELIGIBILITY = re.compile(r"(?i)\beligib|\bpre-?\s?qualif|\bqualif|\bpq\b|\bpqc\b")
_SCORING = re.compile(r"(?i)\btechnical\s+(?:evaluation|scor|bid\s+evaluation|criteria|marks?)|\bscor(?:e|ing)\b|\bmarks?\b|\btq\b")
_IMPACTS = {"eligibility", "technical", "pq", "tq", "criteria"}
_PROOF_ONLY = re.compile(r"(?i)^\W*(?:self-?\s?certified\s+|certified\s+|valid\s+|true\s+|attested\s+|a\s+)*(?:cop(?:y|ies)|proof|certificates?|documentary|relevant|supporting|work\s+orders?|audited|details)\b"
                         r"|\b(?:submit|furnish|enclose|attach|upload|provide)\w*\b[^.;]{0,90}\b(?:proof|evidence|cop(?:y|ies)|certificates?|documents?|declaration|undertaking)\b")
VERSIONS_REASON = "the tender states this requirement in different versions; the stricter one governs here"


def is_deletion(after: Any) -> bool:
    text = re.sub(r"\s+", " ", str(after or "")).strip()
    return bool(text) and len(text.split()) <= 60 and bool(_DELETES.search(text)) and not _NOT_DELETED.search(text)


def labels_of(ref: Any) -> set[str]:
    """The clause numbers a reference names; the page it stands on is none."""
    return {re.sub(r"\s+", "", x) for x in _LABEL.findall(_PAGE_REF.sub(" ", str(ref or "")))}


def _row_label(row: dict) -> str:
    return re.sub(r"(?i)^(?:pq|sl|sr|no|clause|s)?[.\s-]*(?=\d)", "", re.sub(r"\s+", "", str(row.get("rfp_sl_no") or ""))).strip(".").lower()


def _share(passage: Any, text: Any, with_numbers: bool = True) -> float:
    a, b = _content(passage), _content(text)
    if not with_numbers:
        a, b = {w for w in a if not re.search(r"\d", w)}, {w for w in b if not re.search(r"\d", w)}
    return len(a & b) / len(a) if a else 0.0


def _texts(row: dict) -> str:
    return " ".join(str(row.get(k) or "") for k in ("title", "requirement", "requirement_before", "source_quote"))


def _locate(passage: str, text: str) -> tuple[int, int] | None:
    """Where the words of the passage stand in the text, whatever the spacing and punctuation."""
    words = re.findall(r"[^\W_]+", passage)
    if not words:
        return None
    m = re.search(r"(?i)(?<![^\W_])" + r"[\W_]+".join(map(re.escape, words)) + r"(?![^\W_])", text)
    return m.span() if m else None


def _targets(change: dict, passage: str, rows: list[dict], deletion: bool) -> list[dict]:
    """The rows a change is about: by the old text it quotes, else by the clause number when that names one row."""
    ref = f"{change.get('clause_ref') or ''}"
    impact = str(change.get("impact") or "").lower()
    labels = {x.lower() for x in labels_of(ref)}
    bases = labels | {re.sub(r"\(.*$", "", x) for x in labels}
    live = [r for r in rows if isinstance(r, dict)]
    if len(_content(passage)) >= 4:
        scored = [(_share(passage, _texts(r), deletion), r) for r in live]
        best = max((s for s, _ in scored), default=0.0)
        hits = [r for s, r in scored if s >= max(0.8, best - 0.05)]
        named = [r for r in hits if _row_label(r) in bases]
        if hits:
            return named + [r for r in hits if r not in named and (not named or r.get("harvested"))]
    if deletion and impact not in _IMPACTS and not _ELIGIBILITY.search(ref + " " + str(change.get("after") or "")):
        return []
    found = [r for r in live if _row_label(r) in labels] or [r for r in live if _row_label(r) in bases]
    if all(x.isdigit() for x in labels) and impact not in _IMPACTS and not _ELIGIBILITY.search(ref):
        return []  # 'item 3' of what? a bare number needs the eligibility table to be named
    if len(found) != 1 or len(_content(passage)) >= 4 and _share(passage, _texts(found[0]), False) < 0.4:
        return []
    return found


def _pages_of(name: Any, amendments: list[tuple[str, list[dict]]]) -> list[dict] | None:
    n = str(name or "").lower()
    return next((p for f, p in amendments if f.lower() == n), None) or (next((p for f, p in amendments if n and (n in f.lower() or f.lower() in n)), None))


NOT_THE_AUTHORITY = "the authority's reply keeps the tender as it is (a bidder's query is no amendment)"


def _rows_of(pages: list[dict]) -> list[dict]:
    """The table rows of an amendment file, read once per run."""
    from .qa import table_rows  # noqa: PLC0415

    key = (id(pages), len(pages))
    if key not in _ROWS:
        if len(_ROWS) > 40:
            _ROWS.clear()
        _ROWS[key] = (pages, table_rows(pages))  # the list itself is held, so its id is not used again
    return _ROWS[key][1]


_ROWS: dict[tuple[int, int], tuple[list[dict], list[dict]]] = {}


def who_says(changes: list[dict], amendments: list[tuple[str, list[dict]]]) -> None:
    """Marks every change that is not the authority's own word: ``not_a_change`` (the reply keeps the tender) or
    ``speaker: unclear``. Neither rewrites a row or a date."""
    from .authority import verdict  # noqa: PLC0415

    for c in changes:
        if c.get("not_a_change") or c.get("speaker"):
            continue
        pages = _pages_of(c.get("source_file"), amendments)
        v = verdict(c, pages, _rows_of(pages)) if pages else "unclear"
        if v == "no":
            c["not_a_change"] = NOT_THE_AUTHORITY
        elif v == "unclear":
            c["speaker"] = "unclear"


def _printed(change: dict, passage: str, amendments: list[tuple[str, list[dict]]]) -> dict | None:
    """Where the amendment prints the deletion: the deleting words close to the clause number or to the deleted text."""
    name = str(change.get("source_file") or "")
    pages = _pages_of(name, amendments)
    if pages is None:
        return None
    m = re.search(r"\d+", str(change.get("page") or ""))
    first = int(m.group(0)) if m else None
    labels = labels_of(change.get("clause_ref"))
    for p in sorted(pages, key=lambda p: p.get("page") != first):
        text = re.sub(r"<[^>]+>", " ", str(p.get("text") or ""))
        for g in re.finditer(rf"(?i)\b(?:{_GONE[3:-1]}|not\s+applicable|no\s+longer)\b", text):
            around = text[max(0, g.start() - 700):g.end() + 300]
            if passage and _share(passage, around) >= 0.8 or any(re.search(rf"(?<![\d.]){re.escape(x.split('(')[0])}(?!\.?\d)", around) for x in labels):
                lo = max((text.rfind(s, 0, g.start()) + 1 for s in (".\n", "\n\n", ". ")), default=0)
                quote = re.sub(r"\s+", " ", text[max(lo, g.start() - 200):g.end()]).strip()
                return {"file": name, "page": f"p.{p['page']}", "quote": quote}
    return None


def _review(row: dict, reason: str) -> None:
    row["needs_review"] = True
    reasons = row.setdefault("review_reasons", [])
    if isinstance(reasons, list) and reason not in reasons:
        reasons.append(reason)


def _without_item(text: str, sub: str) -> str | None:
    """The text without its item '(b) ...'; None when the items are not printed in it."""
    m = re.search(rf"(?i)(?:(?<=\s)|^)\(?{re.escape(sub)}[.)]\s+", text)
    if not m:
        return None
    nxt = {"i": "ii", "ii": "iii", "iii": "iv", "iv": "v", "v": "vi", "vi": "vii"}.get(sub.lower()) if sub.lower() in ("ii", "iii", "iv", "vi") or \
        sub.lower() in ("i", "v") and re.search(r"(?i)(?:\s|^)\(?ii[.)]\s", text) else chr(ord(sub[0]) + 1) if len(sub) == 1 else None
    after = re.search(rf"(?i)\s\(?{re.escape(nxt)}[.)]\s+", text[m.end():]) if nxt else None
    if after:
        end = m.end() + after.start()
    else:  # the last item: up to the end of its sentence
        stop = re.search(r"[.;](?=\s|$)", text[m.end():])
        end = m.end() + stop.end() if stop else len(text)
    return re.sub(r"\s+", " ", text[:m.start()].rstrip(" ,") + " " + text[end:].lstrip(" ,;")).strip()


def _asks_nothing_more(rest: str) -> bool:
    sents = [s for s in re.split(r"(?<=[.;])\s+", rest) if len(_content(s)) >= 2]
    return all(_PROOF_ONLY.search(s) or len(_content(s)) < 3 for s in sents)


def _delete(row: dict, change: dict, passage: str, where: dict) -> None:
    req = str(row.get("requirement") or "")
    ref = str(change.get("clause_ref") or "")
    said = f"{ref} {change.get('after') or ''}"
    subs = [m.group(1) for x in labels_of(ref) if x.lower() != _row_label(row) and x.lower().startswith(_row_label(row) + "(")
            for m in [re.search(r"\((\w{1,4})\)$", x)] if m] or [m.group(1) for m in [_SUB_ONLY.search(said)] if m and not _row_label(row).endswith(f"({m.group(1).lower()})")]
    rest: str | None = None
    if subs:
        rest = _without_item(req, subs[0])
        if rest is None and len(_content(passage)) < 3:
            _review(row, f"{where['file']} deletes sub-item ({subs[0]}) of this clause; the item is not marked in the text")
            row["amendment_text"] = change.get("after")
            return
    if rest is None and passage:
        at = _locate(passage, req)
        if at:
            rest = re.sub(r"\s+([,.;])", r"\1", re.sub(r"\s+", " ", req[:at[0]].rstrip(" ,") + " " + req[at[1]:])).strip(" ,;")
        elif len(_content(passage)) >= 4 and _share(req, passage) < 0.6:
            _review(row, f"{where['file']} deletes part of this clause; the part could not be told apart in the text")
            row["amendment_text"] = change.get("after")
            return
    if rest is not None and not _asks_nothing_more(rest):
        row.setdefault("requirement_before", req)
        row.update(requirement=rest, amendment_text=change.get("after"), deleted_text=[*(row.get("deleted_text") or []), where])
        at = _locate(str(row.get("source_quote") or ""), rest)
        if not at:
            row["source_quote"] = max(re.split(r"(?<=[.;])\s+", rest), key=len)
        return
    row["status"], row["deleted_by"] = "deleted", where
    row["amendment_text"] = change.get("after")


def _set_requirement(row: dict, text: str, change: dict) -> None:
    old = str(row.get("requirement") or "")
    row.setdefault("requirement_before", old)
    row["requirement"] = text
    row["amended_by"] = change.get("source_file")
    if numbers(old) != numbers(text):  # a value read from the old text
        for k in ("numeric_rule", "formula"):
            row.pop(k, None)


def _drop_old_versions(row: dict, change: dict) -> None:
    """The old text of an amended condition is no version of it any more."""
    vs = row.get("variants")
    if not isinstance(vs, list):
        return
    gone = numbers(change.get("before")) - numbers(change.get("after"))
    new = numbers(change.get("after")) - numbers(change.get("before"))
    keep = [v for v in vs if not (gone & numbers(v.get("text")) and not (new and new <= numbers(v.get("text"))))]
    if len(keep) == len(vs):
        return
    if len(keep) < 2:
        row.pop("variants")
        row["review_reasons"] = [x for x in row.get("review_reasons") or [] if x != VERSIONS_REASON]
        if not row["review_reasons"]:
            row.pop("review_reasons")
            row["needs_review"] = False
    else:
        row["variants"] = keep
        if not any(v.get("governs") for v in keep):
            keep[0]["governs"] = True


def _change(row: dict, change: dict) -> None:
    before, after = str(change.get("before") or "").strip(), re.sub(r"\s+", " ", str(change["after"])).strip()
    req = str(row.get("requirement") or "")
    row["amendment_text"] = change.get("after")
    old_n, new_n = numbers(before) - numbers(after), numbers(after) - numbers(before)
    at = _locate(before, req) if before else None
    if flat(after) and f" {flat(after)} " in f" {flat(req)} " or \
            new_n and new_n <= numbers(req) and not old_n & numbers(req) and _share(after, req) >= 0.8:  # written with the new text already
        row["amended_by"] = change.get("source_file")
    elif at:
        _set_requirement(row, req[:at[0]] + after.rstrip(".") + req[at[1]:], change)  # the changed words, in their place
        if len(after) >= 25:
            row["source_quote"] = after
    elif len(after) >= 40 and (max(_share(after, _texts(row), False), _share(req, after, False)) >= 0.4):
        _set_requirement(row, after, change)
        row["source_quote"] = after
    elif new_n and new_n <= numbers(req) and not old_n & numbers(req):
        row["amended_by"] = change.get("source_file")  # the row was written with the new value
    elif new_n and (old_n & numbers(req) or not before and len(after) < 40 and quantities(after)):
        _set_requirement(row, f"{req.rstrip('. ')}. [Amended by {change.get('source_file')}: {before + ' -> ' if before else ''}{after}]", change)
        _review(row, "a corrigendum changes a value of this requirement; the new value is added at its end")
    else:
        _review(row, f"{change.get('source_file')} refers to this clause; its text could not be applied to the row")
    _drop_old_versions(row, change)


def apply_changes(rubric: dict, amendments: list[tuple[str, list[dict]]] | None = None) -> int:
    """Every criteria change applied to the rows it is about, in the order of the amendments. Returns the changes applied."""
    pq = [r for r in rubric.get("pq_criteria") or [] if isinstance(r, dict)]
    tq = [r for r in rubric.get("tq_criteria") or [] if isinstance(r, dict)]
    order = {n: i for i, (n, _) in enumerate(amendments or [])}
    if amendments is not None:
        who_says([c for c in rubric.get("corrigenda_changes") or [] if isinstance(c, dict)], amendments)
    applied = 0
    merged: set[int] = set()
    for c in sorted(rubric.get("corrigenda_changes") or [], key=lambda c: order.get(str(c.get("source_file") or ""), -1)):
        after = str(c.get("after") or "").strip()
        if not after or c.get("not_a_change"):
            continue
        impact, ref = str(c.get("impact") or "").lower(), str(c.get("clause_ref") or "")
        passage = str(c.get("before") or "").strip()
        deletion = is_deletion(after)
        if deletion:
            quoted = _QUOTED.search(after)
            if quoted and (len(_content(passage)) < 4 or _share(quoted.group(1), passage) < 0.9 or "word" in after.lower()):
                passage = quoted.group(1)
        elif impact not in _IMPACTS:
            continue
        scoring = bool(_SCORING.search(ref)) and not _ELIGIBILITY.search(ref)
        hits = [] if scoring else [r for r in _targets(c, passage, pq, deletion) if id(r) not in merged]
        if not hits:
            if not deletion and c.get("speaker") != "unclear":  # a scoring row records the amendment
                named = [r for r in tq if _row_label(r) in {x.lower() for x in labels_of(ref)}]
                if len(named) == 1 and not [r for r in pq if not scoring and _row_label(r) == _row_label(named[0])]:
                    named[0]["amendment_text"] = c["after"]
                    applied += 1
            continue
        if c.get("speaker") == "unclear":  # the text stays; the change is listed beside it for a person to decide
            for r in hits:
                if not (flat(after) and flat(after) in flat(r.get("requirement"))):
                    r["amendment_text"] = c.get("after")
                    _review(r, f"{c.get('source_file')} may change this clause, but it is not clear that the authority says so: \"{after[:160]}\"")
            continue
        where = {"file": c.get("source_file"), "page": c.get("page"), "quote": after}
        if deletion and amendments is not None:
            where = _printed(c, passage, amendments)
            if where is None:
                for r in hits:
                    _review(r, f"{c.get('source_file')} was read as deleting this clause, but the deletion is not printed beside it")
                continue
        done: list[dict] = []
        for r in hits:
            if r.get("amendment_text") == c.get("after") and (r.get("deleted_by") or r.get("deleted_text") or r.get("requirement_before") or r.get("amended_by")):
                continue  # applied before (a saved rubric is validated again)
            if deletion:
                _delete(r, c, passage, where)
            else:
                if r.get("deleted_by") and r["deleted_by"].get("file") != c.get("source_file"):  # a later corrigendum restores it
                    r["status"] = "active"
                    r.pop("deleted_by")
                _change(r, c)
            done.append(r)
        applied += bool(done)
        for r in done:  # the old clause, read once more from the RFP, now says what the amended row says
            twin = next((o for o in done if o is not r and id(o) not in merged and flat(o.get("requirement")) == flat(r.get("requirement"))), None)
            if r.get("harvested") and twin is not None and not deletion:
                fold_same(twin, r)
                merged.add(id(r))
    if amendments is not None:
        _check_model_edits(pq, amendments)
    if merged:
        rubric["pq_criteria"] = [r for r in rubric["pq_criteria"] if id(r) not in merged]
    return applied


def _check_model_edits(rows: list[dict], amendments: list[tuple[str, list[dict]]]) -> None:
    """A row the model wrote as amended: its text must be the authority's too."""
    from .authority import verdict  # noqa: PLC0415

    for r in rows:
        if not r.get("amended_by") or r.get("amendment_text") or r.get("requirement_before"):
            continue
        pages = _pages_of(r["amended_by"], amendments)
        if pages and verdict({"after": r.get("requirement"), "before": ""}, pages, _rows_of(pages)) == "no":
            _review(r, f"the amended text comes from a query in {r['amended_by']} that the authority did not accept; check it against the RFP")


_DATE_KINDS = (
    ("submission", "original_submission_date", "final_submission_date",
     re.compile(r"(?i)\bsubmi(?:ssion|t)|\blast\s+date|\bdue\s+date|\bclosing|\bdeadline|\bend\s+date|\breceipt\s+of")),
    ("opening", "original_bid_open_date", "final_bid_open_date", re.compile(r"(?i)\bopen(?:ing|ed)?\b")))
_OTHER_DATE = re.compile(r"(?i)\bpre-?\s?bid|\bclarif|\bquer(?:y|ies)|\bpublish|\bpublication|\bvalid|\bdownload|\bstart|\bsale\b|\bpresentation|\bwebsite|\bcompletion|\bdemonstration|\bfinancial\s+bid\s+open|\bprice\s+bid\s+open")


def apply_dates(rubric: dict, names: list[str], base: dict[str, list], quoted: dict[str, list] | None = None) -> list[str]:
    """The final date = the last amendment that moves it; the original = the date the first one replaces, as the RFP prints it.
    Only accepted changes count, and a date is only moved later. ``quoted``: the dates the amendment files themselves print as this
    deadline - when the uploaded RFP is the revised one, the date it had before is printed only there."""
    from .validate import dates_in  # noqa: PLC0415

    meta = rubric.setdefault("tender_meta", {})
    order = {n: i for i, n in enumerate(names)}
    said: list[str] = []
    changes = sorted((c for c in rubric.get("corrigenda_changes") or [] if isinstance(c, dict) and not c.get("not_a_change") and c.get("speaker") != "unclear"),
                     key=lambda c: order.get(str(c.get("source_file") or ""), -1))
    for k, (kind, first_field, final_field, label) in enumerate(_DATE_KINDS):
        other = _DATE_KINDS[1 - k]
        steps: list[tuple[Any, Any, str]] = []
        for c in changes:
            after, before = dates_in(c.get("after")), dates_in(c.get("before"))
            if not after:
                continue
            ref = f"{c.get('clause_ref') or ''}"
            words = f"{ref} {c.get('before') or ''} {c.get('after') or ''}"
            if _OTHER_DATE.search(words):
                continue
            mine, theirs = bool(label.search(ref) or label.search(words)), bool(other[3].search(ref) or not label.search(ref) and other[3].search(words))
            new = after[0]
            if mine and theirs:
                if len(after) < 2:
                    if other[3].search(ref) and not label.search(ref):
                        continue
                    if kind == "opening" and other[3].search(ref):
                        continue
                else:
                    new = after[0] if kind == "submission" else after[-1]
            elif not mine:
                known = set(base.get(kind) or []) | set(dates_in(meta.get(first_field)))
                if theirs or not before or before[0] not in known or before[0] in (base.get(other[0]) or []):
                    continue  # not said to be this date, and not the date it replaces
            old = before[0] if before else None
            if old and new < old or steps and new < steps[-1][1]:
                continue
            steps.append((old, new, str(c.get("after"))))
        if not steps:
            continue
        final, text = steps[-1][1], steps[-1][2]
        have = dates_in(meta.get(final_field))
        olds = {o for o, _, _ in steps if o} | {n for _, n, _ in steps[:-1]}
        if have[:1] != [final] and (not have or have[0] < final or have[0] in olds):
            meta[f"{final_field}_by_model"] = meta.get(final_field)
            meta[final_field] = text if len(text) <= 40 and len(dates_in(text)) == 1 else final.strftime("%d.%m.%Y")
            said.append(f"tender_meta.{final_field} set to {meta[final_field]!r}: the last amendment that moves it (was {meta[f'{final_field}_by_model']!r})")
        printed = base.get(kind) or []
        first = steps[0][0] if steps[0][0] and (steps[0][0] in printed or not printed) else printed[0] if len(printed) == 1 else steps[0][0]
        if first is None and final not in printed:
            older = sorted({d for d in (quoted or {}).get(kind) or [] if d < steps[0][1]})
            first = older[0] if len(older) == 1 else None
        have = dates_in(meta.get(first_field))
        if first and have[:1] != [first] and have and have[0] in {n for _, n, _ in steps} and have[0] not in printed:  # an amended date is no original
            meta[f"{first_field}_by_model"] = meta.get(first_field)
            meta[first_field] = first.strftime("%d.%m.%Y")
            said.append(f"tender_meta.{first_field} set to {meta[first_field]!r}: the date before the first amendment (was {meta[f'{first_field}_by_model']!r})")
    return said
