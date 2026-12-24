"""The gate of DECISIONS 13, applied to a FINISHED verdict: a row with a kind that has not passed reads Unable to Verify, marked 'a person
decides', with the documents found, what each one shows and what is missing.

The app's own answer stays in the row for measuring: ``app_verdict`` (and ``app``: every field the gate changed, as it was). It is never
the row's answer. ``app_view`` gives it back. Pure functions on the dictionaries of verdicts.json / tq_verdicts.json.
"""
from __future__ import annotations

import copy
import re
from typing import Any

from .kinds import KINDS, passed, pq_kinds, tq_kinds

UTV = "Unable to Verify"
MARK = "A person decides"
MAX_ALSO_READ = 10
_VERDICT_WORD = re.compile(r"\b(?:Meets|Partially\s+Meets|Does\s+Not\s+Meet)\b")
_CAPPED = re.compile(r"[:;,]?\s*(?:counts|at\s+most)?\s*(?:at\s+most\s+)?(?:as\s+)?Partially\s+Meets(?=\s*[.;)]|\s*$)")


def told(text: Any) -> str:
    """The text without the app's verdict: a clause that speaks of Meets / Does Not Meet is left out, what the papers show stays."""
    if not text:
        return ""
    kept = []
    for line in str(text).split("\n"):
        line = re.sub(r"^\s*Forced to Partially Meets: the text says '[^']*' about this part\.\s*", "", line)
        for clause in re.split(r"(?<=[.;])\s+", _CAPPED.sub("", line)):
            clause = re.sub(r"^\s*(?:Meets|Partially Meets|Does Not Meet|Unable to Verify)\s*:\s*", "", clause)
            if clause.strip() and not _VERDICT_WORD.search(clause):
                kept.append(clause.strip())
    return re.sub(r"\bProven:", "Found:", " ".join(kept))  # the engine's word for its own judgement


_NOT_MISSING = re.compile(r"^\s*(?:not confirmed by the second check|check not done)\b", re.I)


def _missing(gaps: Any) -> list[str]:
    """The gaps without those the second check could not confirm or could not ask: these stand among the reasons to look, never under 'What is missing'."""
    return [g for g in _told_all(gaps) if not _NOT_MISSING.match(g)]


def _told_all(values: Any) -> list[str]:
    return list(dict.fromkeys(t for v in values or [] if (t := told(v))))


def _change(row: dict[str, Any], **new: Any) -> None:
    """Writes new values and keeps the old ones under ``app`` (``_added``: keys the engine had not written)."""
    app = row.setdefault("app", {"_added": []})
    for k in new:
        if k in row:
            app[k] = row[k]
        else:
            app["_added"].append(k)
    row.update(new)


_OWN = ("app_verdict", "app_evidence_verdict", "gate_kinds", "kinds_not_passed", "person_decides", "documents_found")


def _restore(row: dict[str, Any]) -> dict[str, Any]:
    """The row as the engine wrote it."""
    app = row.pop("app", None) or {}
    for k in (*app.pop("_added", []), *_OWN):
        row.pop(k, None)
    row.update(app)
    for part in (row.get("parts") or []) + (row.get("units") or []):
        if isinstance(part, dict) and "app" in part:
            _restore(part)
    return row


def names(kinds: list[str]) -> str:
    return "; ".join(KINDS[k] for k in kinds)


def _paper(e: dict[str, Any], use: str) -> dict[str, Any]:
    return {"file_name": e.get("file_name") or e.get("source") or "PMS record", "document_type": e.get("document_type"), "page": e.get("page"),
            "pms_doc_id": e.get("pms_doc_id"), "project_title": e.get("project_title"), "shows": told(e.get("fact")) or str(e.get("quote") or ""),
            "quote": e.get("quote"), "use": use}


def documents_found(row: dict[str, Any]) -> list[dict[str, Any]]:
    """What the app rests on first, then what it read and left aside, each with what it shows."""
    out = [_paper(e, "found for this condition") for e in row.get("evidence") or []]
    other = [e for e in row.get("considered_not_used") or [] if isinstance(e, dict) and (e.get("fact") or e.get("quote"))]
    return out + [_paper(e, "also read") for e in other[:MAX_ALSO_READ]]


def gate_pq_row(row: dict[str, Any], ok: set[str]) -> dict[str, Any]:
    """One eligibility row. ``ok``: the kinds that have passed."""
    row = _restore(copy.deepcopy(row))
    kinds = pq_kinds(row)
    closed = [k for k in kinds if k not in ok]
    row.update(app_verdict=row.get("verdict"), gate_kinds=kinds, kinds_not_passed=closed, person_decides=False)
    says = {x.get("verdict") for x in [row, *[p for p in row.get("parts") or [] if isinstance(p, dict)]]} - {None, UTV}  # an answer in the row or in a part of it
    if row.get("basis") == "deleted_by_corrigendum" and not (says and closed):  # a deleted row is no condition any more
        return row
    if not closed:
        if row.get("verdict") == UTV and row.get("basis") != "declaration" and row.get("evidence") and not row.get("error"):
            row.update(person_decides=True, documents_found=documents_found(row))  # papers were found, only not everything is settled: never 'no proof found'
        return row
    row["person_decides"] = True
    row["documents_found"] = documents_found(row)
    if row.get("basis") == "declaration" and not says:  # already Unable to Verify; the bidder signs it. Checked, not believed: with any answer in it, it is closed like the others
        return row
    parts = [p for p in row.get("parts") or [] if isinstance(p, dict)]
    for p in parts:  # a part whose own kind has passed keeps its answer; the row follows its weakest part
        if p.get("formality") or p.get("report") or set(pq_kinds({"parts": [p]})) - ok:
            _change(p, verdict=UTV, explanation=told(p.get("explanation")), needs_review=_told_all(p.get("needs_review")),
                    gaps=_missing(p.get("gaps")), notes=_told_all(p.get("notes")), policy_notes=[])
    why = f"{MARK}: the app may not yet decide this kind of condition ({names(closed)})."
    found = "; ".join(f"{p.get('part')}: {t.rstrip(' .;')}" for p in parts if (t := told(p.get("explanation"))))
    if row.get("proven_marks"):  # a scored staff row: proven marks of a kind that has not passed are possible marks
        _change(row, proven_marks=0.0, possible_marks=round(float(row["proven_marks"]) + float(row.get("possible_marks") or 0), 2), evidence_verdict=UTV)
    _change(row, verdict=UTV, explanation=f"{why}\nWhat was found: {found or 'nothing that shows it.'}", needs_review=True,
            review_reasons=[why, *_told_all(row.get("review_reasons"))], flags=_told_all(row.get("flags")),
            gaps=_missing(row.get("gaps")) + [f"not checked: '{w}'" for w in row.get("not_checked") or []], not_checked=[],
            confidence="low", decided_by="person")
    return row


def _found(text: Any) -> str:
    return re.sub(r"\bproven\b", "found", told(text))


def _first_line(text: Any) -> str:
    """The technical matcher's one sentence without its own judgement: what it calls proven is found, and a person confirms it."""
    s = re.sub(r"^Proven:", "Found by the app, a person confirms it:", str(text or ""))
    s = re.sub(r" That alone is below the lowest step\.|; up to [\d.]+ of [\d.]+ marks are possible", "", s)
    return told(s)


def gate_tq_row(row: dict[str, Any], ok: set[str]) -> dict[str, Any]:
    """One technical row: proven marks of a kind that has not passed become possible marks, its proven projects and papers possible ones."""
    row = _restore(copy.deepcopy(row))
    kinds = tq_kinds(row)
    closed = [k for k in kinds if k not in ok]
    row.update(app_verdict=row.get("verdict"), app_evidence_verdict=row.get("evidence_verdict"), gate_kinds=kinds, kinds_not_passed=closed, person_decides=bool(closed))
    if not closed and not row.get("error") and tq_answer(row) == UTV and row.get("units"):
        row.update(person_decides=True, documents_found=documents_found(row))
    if not closed or row.get("error"):
        return row
    row["documents_found"] = documents_found(row)
    why = f"{MARK}: the app may not yet decide this kind of condition ({names(closed)})."
    for u in row.get("units") or []:
        if u.get("status") == "proven":
            _change(u, status="possible", to_get=u.get("to_get") or f"a person confirms what the papers of {u.get('unit')} show",
                    why=[*_told_all(u.get("why")), "found by the app, not confirmed by a person"], proven_items=[])
        else:
            _change(u, why=_told_all(u.get("why")))
    proven, possible = float(row.get("proven_marks") or 0), float(row.get("possible_marks") or 0)
    marks = {"proven_marks": 0.0, "possible_marks": round(proven + possible, 2)} if row.get("proven_marks") is not None else {}
    if row.get("summary"):
        _change(row, summary=_first_line(row["summary"]))
    if row.get("step") is not None:
        _change(row, step=None)
    _change(row, verdict=UTV, evidence_verdict=UTV, basis=_found(row.get("basis")) or None, pq=[], notes=[t for n in row.get("notes") or [] if (t := _found(n))],
            needs_review=[why, *(t for r in row.get("needs_review") or [] if not str(r).startswith("proven experience marks") and (t := _found(r)))],
            to_get=list(dict.fromkeys([u["to_get"] for u in row.get("units") or [] if u.get("to_get")] + list(row.get("to_get") or [])))[:12], **marks)
    return row


def tq_answer(row: dict[str, Any]) -> str | None:
    """The one answer of a technical row (DECISIONS 15): what its proven marks say, also where people give the marks. None: the row failed."""
    if row.get("error"):
        return None
    return row.get("verdict") or row.get("evidence_verdict") or UTV


def answer_of_marks(row: dict[str, Any]) -> tuple[str, ...] | None:
    """What rule 15 allows for the row's proven marks: all of them Meets, a lower step Partially Meets, none Unable to Verify or, on a fact, Does Not Meet.
    It holds with and without steps, also where people give the marks. None: the row failed, or shows proven marks without a maximum to hold them against."""
    if row.get("error"):
        return None
    proven, most = float(row.get("proven_marks") or 0), float(row.get("max_marks") or 0)
    if proven <= 0:
        return (UTV, "Does Not Meet")
    if not row.get("marks_calculated") or not most:
        return None
    return ("Meets",) if proven >= most - 1e-6 else ("Partially Meets",)


def _passed(side: str, ok: set[str] | None) -> set[str]:
    return passed(side) if ok is None else set(ok)


def gate_pq(verdicts: dict[str, Any], ok: set[str] | None = None) -> dict[str, Any]:
    """verdicts.json through the gate; a new dictionary. ``ok`` None: the kinds of settings.json."""
    ok = _passed("eligibility", ok)
    rows = [gate_pq_row(c, ok) if isinstance(c, dict) else c for c in verdicts.get("criteria") or []]
    summary: dict[str, int] = {}
    for r in rows:
        if isinstance(r, dict):
            summary[str(r.get("verdict"))] = summary.get(str(r.get("verdict")), 0) + 1
    decl = sum(1 for r in rows if isinstance(r, dict) and r.get("basis") == "declaration")
    person = sum(1 for r in rows if isinstance(r, dict) and r.get("person_decides") and r.get("basis") != "declaration")
    summary |= {"of which declarations/formalities": decl} if decl else {}
    summary |= {"of which a person decides": person} if person else {}
    before = verdicts.get("app_summary", verdicts.get("summary"))
    return {**verdicts, "criteria": rows, "summary": summary, "app_summary": before, "kind_gate": {"rule": "DECISIONS 13", "passed": sorted(ok)}}


def gate_tq(out: dict[str, Any], ok: set[str] | None = None) -> dict[str, Any]:
    """tq_verdicts.json through the gate, with its totals."""
    ok = _passed("technical", ok)
    rows = [gate_tq_row(r, ok) for r in out.get("items") or []]
    before = out.get("app_totals", out.get("totals"))
    totals = {**(before or {}), **{k: round(sum(float(r.get(k) or 0) for r in rows), 2) for k in ("proven_marks", "possible_marks")}}
    return {**out, "items": rows, "totals": totals, "app_totals": before, "kind_gate": {"rule": "DECISIONS 13", "passed": sorted(ok)}}


def app_view(data: dict[str, Any]) -> dict[str, Any]:
    """The run as the engine wrote it, for measuring and verifying. A run that never met the gate comes back unchanged."""
    if "kind_gate" not in data:
        return data
    data = {k: v for k, v in copy.deepcopy(data).items() if k != "kind_gate"}
    for rows, now, before in (("criteria", "summary", "app_summary"), ("items", "totals", "app_totals")):
        if rows in data:
            data[rows] = [_restore(r) if isinstance(r, dict) else r for r in data[rows]]
            old = data.pop(before, None)
            data.pop(now, None) if old is None else data.update({now: old})
    return data


def at_reading(verdicts: dict[str, Any]) -> dict[str, Any]:
    """A stored eligibility run when it is shown. A kind must have passed when the run was made AND still count as passed; a run made
    before the gate existed was never measured, so none of its kinds has."""
    if not verdicts.get("criteria"):
        return verdicts
    then = set((verdicts.get("kind_gate") or {}).get("passed") or [])
    return gate_pq(verdicts, then & passed("eligibility"))


# what the hint beside 'A person decides' can say (coordinator, 23 Dec 2026), and what else a closed row can be
HINTS = {"found": "all parts found, please confirm", "unconfirmed": "papers found, not confirmed by the second check", "not_found": "something was not found",
         "failed": "could not be checked, run again", "open": "an open point, please check", "declaration": "the bidder declares this, no hint"}
# what the matcher writes when it looked and did not find; 'turnover from software not separated' or 'not tested' is an open point, nothing that is missing
_LOOKED = re.compile(r"\bnot (?:found )?in PMS\b|\bnot (?:found|shown)\b|\bno matching\b|\bnone of\b|\bnot on the staff register\b|\bafter the bid date\b|\bonly award documents\b", re.I)
_NO_ANSWER = re.compile(r"PMS read failed|check not done|PMS data not available", re.I)


def hint_group(row: dict[str, Any]) -> tuple[str, list[str]]:
    """(group of HINTS, what it names) for an eligibility row AS THE APP DECIDED IT. "Not found" only where the app looked and names what it did not find, or where a
    fact speaks against the condition; a row that only the last check held back is "unconfirmed"; anything else open is "open": nothing is called missing on a guess."""
    if row.get("basis") == "declaration":
        return "declaration", []
    own = [p for p in row.get("parts") or [] if isinstance(p, dict) and not p.get("report") and p.get("unchecked_condition") is None and not p.get("formality")]
    gaps = [str(g) for p in own if p.get("verdict") != "Meets" for g in p.get("gaps") or []] + ([] if own else [str(g) for g in row.get("gaps") or []])
    if row.get("error") or row.get("not_done") or any(_NO_ANSWER.search(g) for g in gaps):
        return "failed", []
    if row.get("verdict") == "Meets":
        return ("found", []) if row.get("evidence") else ("not_found", ["a paper that shows it"])
    against = [f"{t.rstrip(' .:;')}, as the tender asks it" for p in own if p.get("verdict") == "Does Not Meet" and not p.get("gaps") and (t := told(p.get("part")))]
    if what := list(dict.fromkeys([re.sub(r"^\s*not (?:shown|found)\s*:\s*", "", g, flags=re.I).rstrip(" .;") for g in _told_all(gaps) if _LOOKED.search(g)] + against)):
        return "not_found", what
    words = _told_all(row.get("not_confirmed"))
    if row.get("not_confirmed") and own and row.get("evidence") and all(p.get("verdict") == "Meets" for p in own):
        return "unconfirmed", [f"'{w}'" for w in words]
    points = [t.rstrip(" .;") for t in _told_all(gaps)] + [f"nobody has checked '{w}'" for w in _told_all(row.get("not_checked"))]  # the second check was not asked about these
    for p in own:
        if p.get("verdict") != "Meets" and not p.get("gaps"):  # no gap is named: what the part itself says
            name, why = told(p.get("part")).rstrip(" .:;"), told(p.get("explanation")).rstrip(" .;")
            points.append(": ".join(x if len(x) <= 160 else x[:160].rsplit(" ", 1)[0] + " …" for x in (name, why) if x))
    return "open", list(dict.fromkeys(x for x in points if x))


def hint(row: dict[str, Any]) -> tuple[str, str]:
    """(group, line) for a CLOSED eligibility row, beside 'A person decides'. It sorts the work and is no answer: never the word of a verdict.
    ('', '') for a row the gate did not close, and a declaration of the bidder (it has its own line)."""
    if not row.get("person_decides") or not row.get("kinds_not_passed"):
        return "", ""
    group, what = hint_group(_restore(copy.deepcopy(row)))
    named = "; ".join(what[:4]) + (f"; and {len(what) - 4} more" if len(what) > 4 else "")
    line = {"found": "All parts found, please confirm.", "failed": "Could not be checked for a technical reason, run this row again.", "not_found": f"Not found: {named}.",
            "unconfirmed": f"Papers found; not confirmed by the second check: {named or 'see below'}. Please look at these.",
            "open": f"Open point: {named or 'see below'}. Please check."}.get(group, "")
    return (group, line) if line else ("", "")
