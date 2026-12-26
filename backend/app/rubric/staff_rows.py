"""What a tender asks about the bidder's people: block ``staff_requirements`` of the rubric. A row has the fields of an eligibility row, so that
``qualify.pipeline.run(block="staff_requirements")`` judges it.

1. Pages: every page that has a word about people is asked (``asks_about_people``); the others cannot hold a demand about them.
2. ``list_reader.read_rows`` copies the demands (chunks, retry in halves, the words must stand on the page).
3. Code keeps a number only when the copied words print it, and says so on the row when one is dropped. A role must stand in the words too.
4. Corrigenda, oldest first. A change to a demand that is there takes its place, the first wording stays beside it; one that fits several, or none, is a
   row of its own put up for review.
5. Pages without an answer are in ``not_read``, dropped rows are counted, and the state then reads 'incomplete'.
"""
from __future__ import annotations

import re
from typing import Any

from ..settings import Settings
from .gateway import Gateway
from .list_reader import FAILED, Reading, add_blocks, amended, read_rows

BLOCK = "staff_requirements"
INCOMPLETE = "incomplete"
KINDS = ("headcount", "certified", "role", "team", "cv_format")
STAGES = {"bid": "bid", "scored": "scoring", "winner": "post_award", "form": "submission"}
FIELDS = ("kind", "when", "role", "count", "degree", "years", "field_years", "projects", "certificates", "proof", "marks", "change", "old")

SYSTEM = """You copy from pages of an Indian tender every demand about the PEOPLE of the bidder: how many employees, how many certified people, named roles (project manager, developer, database administrator ...) with degree, years of experience or certificates, a proposed team, CVs.
NOT such a demand: the buyer's own staff, users to be trained, payroll or HR functions of the software, labour law and wages, who signs the bid, contact persons, pre-bid questions, the experience of the company itself.

One row per demand. In a table of roles every role is a row of its own. "a team of 20 including a project manager and a test lead" gives three rows: the count, and each role.
- "text": the demand copied exactly as printed, word for word, with its numbers. For a role in a table: the words of that row of the table that name the role, the degree, the years and the certificates.
- "kind": "headcount" (a number of employees), "certified" (a number of people who hold certificates), "role" (a named position to be filled), "team" (a team or CVs that are scored without saying what each role needs), "cv_format" (a form for a CV or a staff list).
- "when": "bid" (the bidder must have it to qualify), "scored" (it earns marks), "winner" (only the selected bidder must bring it: "the selected agency shall deploy", "after award", onsite support during the contract), "form" (a form to fill in).
- "role": the position as printed, "" for a headcount. "count": the number of people asked, or null. "years": the least years of experience, or null.
- "degree": the degree or qualification asked, as printed, or "". "certificates": list of the certificates named, as printed.
- "field_years": years asked in a particular field or role, as printed ("3 years in SOC management"), or "". "projects": projects the person must have done, as printed, or "".
- "proof": the proof the tender asks for, as printed ("HR certificate", "CVs in Form F-7"), or "". "marks": the marks it earns, or null; for steps the highest.
- "page": the number after "p." in the line === [file p.N] === above the text.
Answer with JSON: {"rows": [{"text": "...", "kind": "...", "when": "...", "role": "...", "count": null, "years": null, "degree": "", "certificates": [], "field_years": "", "projects": "", "proof": "", "marks": null, "page": 1}]}. No such demand on these pages: {"rows": []}."""

CHANGES = SYSTEM + """

These pages are from a corrigendum, amendment or pre-bid reply. Return only demands that the tendering authority itself CHANGES, ADDS or DELETES here, never a bidder's question or suggestion, and nothing where the answer is "as per RFP" or "no change". Two more fields: "change": "replace", "add" or "delete"; "old": the earlier wording if it is printed here, copied, else ""."""

_PEOPLE = re.compile(
    r"\b(?:employees?|man\s?power|personnel|staff(?:s|ing)?|professionals?|work\s?force|head\s?count|pay\s?-?\s?rolls?|on\s+(?:its|their|the|company'?s?)\s+rolls?|"
    r"CVs?|curricul(?:um|a)\s+vitae|resumes?|bio-?\s?data|team\s+(?:leaders?|leads?|members?|composition|structure|size|strength)|project\s+team|resources?\s+(?:deploy\w*|persons?|profile\w*|plan\w*|to\s+be)|"
    r"(?:project|program(?:me)?|delivery|technical|test(?:ing)?|qa|security|operations?)\s+(?:managers?|leads?|leaders?|heads?)|business\s+analysts?|architects?|developers?|programmers?|engineers?|"
    r"administrators?|\bDBAs?\b|consultants?|experts?|specialists?|key\s+persons?|qualified\s+(?:persons?|people)|HR\s+(?:head|department|certificate|manager)|provident\s+fund|\bE?PF\b|\bESIC?\b|"
    r"technical\s+resources?|IT\s+resources?|resources)\b", re.I)


def asks_about_people(page: dict[str, Any]) -> bool:
    return bool(_PEOPLE.search(str(page.get("text") or "")))


def _printed(number: Any, words: str) -> bool:
    from ..qualify_tq.scheme import number as read_number

    if isinstance(number, bool) or not isinstance(number, (int, float)):
        return False
    text = re.sub(r"(?<=\d),(?=\d)", "", words)
    said = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", text)} | {v for w in re.findall(r"[a-z]+(?:[ -][a-z]+)?", text.lower()) for x in (w, *re.split(r"[ -]", w)) if (v := read_number(x)) is not None}
    return float(number) in said or float(number) - 1 in said and bool(re.search(r"\b(?:more\s+than|above|over|exceeding)\b|>", text, re.I))


def _norm(text: Any) -> str:
    return " ".join(re.findall(r"[a-z0-9+#]+", str(text or "").lower()))


def _in(part: Any, words: str) -> bool:
    """Most words of ``part`` stand in ``words``. One of letters only ('B.E.', 'M. Tech') must stand there with these letters, whatever dots are between."""
    letters = re.sub(r"[^A-Za-z0-9]", "", str(part or ""))
    if 2 <= len(letters) <= 6 and re.search(r"(?<!\w)" + r"[.\s]*".join(map(re.escape, letters)) + r"(?!\w)", words):
        return True
    asked = [w for w in _norm(part).split() if len(w) > 1]
    have = set(_norm(words).split())
    return bool(asked) and sum(w in have or w.rstrip("s") in have or w + "s" in have for w in asked) >= 0.75 * len(asked)


def _number(value: Any) -> float | int | None:
    if isinstance(value, str) and (m := re.fullmatch(r"\s*(\d[\d,]*(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?|marks?)?\s*", value, re.I)):
        value = float(m.group(1).replace(",", ""))
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    return int(value) if float(value).is_integer() else value


def to_row(got: dict[str, Any]) -> dict[str, Any]:
    """An eligibility row out of what the model copied. Whatever the copied words do not print is dropped, and said."""
    words, review = got["text"], []
    kind = got.get("kind") if got.get("kind") in KINDS else None
    if kind is None:
        kind = "role" if str(got.get("role") or "").strip() else "headcount" if _number(got.get("count")) else "team"
        review.append("what kind of demand this is was not clear")
    stage = STAGES.get(str(got.get("when") or ""))
    if stage is None:  # never thrown out of the check on a guess
        stage = "submission" if kind == "cv_format" else "bid"
        review.append("whether it decides the bid, earns marks or binds only the winner was not clear")

    def kept(name: str, said: str) -> Any:
        value = _number(got.get(name))
        if value is None or _printed(value, words):
            return value
        review.append(f"{said} {value} is not printed in these words and was left out")
        return None

    def as_printed(name: str, said: str) -> str | None:
        value = " ".join(str(got.get(name) or "").split())
        if not value or _in(value, words):
            return value or None
        review.append(f"{said} '{value[:80]}' is not printed in these words and was left out")
        return None

    role, count, years = as_printed("role", "the role"), kept("count", "the number"), kept("years", "the years")
    degree, field_years, projects = as_printed("degree", "the degree"), as_printed("field_years", "the field"), as_printed("projects", "the projects")
    certificates = []
    for c in got.get("certificates") if isinstance(got.get("certificates"), list) else []:
        if isinstance(c, str) and c.strip():
            if _in(c, words):
                certificates.append(" ".join(c.split()))
            else:
                review.append(f"the certificate '{c.strip()[:60]}' is not printed in these words and was left out")
    if kind == "headcount" and count is None:
        review.append("no number of people could be read")
    if kind == "role" and not role:
        kind = "team"
        review.append("no role could be read")
    person = {k: v for k, v in {"role": role or {"headcount": "employees", "certified": "certified professionals"}.get(kind, "team"), "count": count, "qualification": degree, "experience_years": years,
                                "certifications": certificates or None, "field_years": field_years, "projects": projects}.items() if v is not None}
    row = {"title": role or {"headcount": "Number of employees", "certified": "Certified people", "cv_format": "CV or staff list in a set form"}.get(kind, "Proposed team"), "requirement": words,
           "evidence_required": " ".join(str(got.get("proof") or "").split()) or None, "category": "manpower_strength" if kind == "headcount" else "personnel", "staff_kind": kind, "stage": stage, "status": "active",
           "personnel": [person] if kind in ("role", "certified", "headcount") else [], "file": got["file"], "page": got["page"], "rfp_page": f"p.{got['page']}", "source_quote": words[:200]}
    if (marks := _number(got.get("marks"))) is not None:
        row["max_marks"] = marks
    if review:
        row |= {"needs_review": True, "review_reasons": review}
    return row


def _same_demand(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a["staff_kind"] != b["staff_kind"] or a["stage"] != b["stage"]:
        return False
    return a["staff_kind"] != "role" or _norm(a["title"]) == _norm(b["title"])


def apply_changes(rows: list[dict[str, Any]], changes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows after one amendment. A change belongs to the demand whose old wording it quotes, else to the only one of its kind, role and stage."""
    rows = list(rows)
    for got in changes:
        new, old, change = to_row(got), got.get("old"), got.get("change")
        live = [n for n, r in enumerate(rows) if r["status"] == "active"]
        fits = [n for n in live if old and len(_norm(old).split()) >= 4 and _in(old, rows[n]["requirement"]) and _in(rows[n]["requirement"], str(old))] or [n for n in live if _same_demand(rows[n], new)]
        if change != "add" and len(fits) == 1:
            n = fits[0]
            if change == "delete":
                rows[n] = {**rows[n], "status": "deleted", "deleted_by": {"file": new["file"], "page": new["page"], "quote": new["requirement"]}}
            elif _norm(rows[n]["requirement"]) != _norm(new["requirement"]):
                rows[n] = amended(rows[n], new)
            continue
        if change == "add" and any(_norm(rows[n]["requirement"]) == _norm(new["requirement"]) for n in live):
            continue
        why = "an amendment adds this demand" if change == "add" else "an amendment changes a demand about staff, but which one could not be told"
        if change == "delete":  # nothing to judge: a person looks where it belongs
            new["stage"] = "submission"
        rows.append({**new, "amended_by": new["file"], "needs_review": True, "review_reasons": [*new.get("review_reasons", []), why]})
    return rows


def _distinct(row: dict[str, Any]) -> tuple:
    return row.get("kind"), row.get("role"), row.get("count"), row.get("when")


def read(pages: list[dict[str, Any]], amendments: list[tuple[str, list[dict[str, Any]]]], gateway: Gateway, cfg: Settings) -> Reading:
    """The reader for ``list_reader.add_blocks``."""
    def ask(some: list[dict[str, Any]], system: str, purpose: str) -> Reading:
        # a page that could not be read has no words to look for: it goes along, so that it is named
        asked = [p for p in some if asks_about_people(p) or p.get("method") not in (None, "digital") and not str(p.get("text") or "").strip()]
        counts["pages"] += len(some)
        counts["asked"] += len(asked)
        return read_rows(asked, gateway, cfg, purpose=purpose, system=system, fields=FIELDS, distinct=_distinct)

    counts = {"pages": 0, "asked": 0}
    base = ask(pages, SYSTEM, "rubric_staff")
    rows, not_read, dropped = [to_row(r) for r in base.rows], list(base.not_read), base.dropped
    for _, some in amendments:
        got = ask(some, CHANGES, "rubric_staff_changes")
        rows, not_read, dropped = apply_changes(rows, got.rows), not_read + got.not_read, dropped + got.dropped
    for n, r in enumerate(rows, 1):
        r["id"] = f"ST-{n}"
    return Reading(rows=rows, not_read=not_read, dropped=dropped, state=INCOMPLETE if not_read or dropped else None, info={"counts": {**counts, "rows": len(rows)}})


def link_to_marks(rubric: dict[str, Any]) -> None:
    """``scored_by``: the row of the technical marks table a scored staff row was read from, when exactly one on that page says it; its steps are read from there."""
    for r in rubric.get(BLOCK) or []:
        if r.get("stage") != "scoring":
            continue
        near = [q for q in rubric.get("tq_criteria") or [] if re.search(rf"(?<!\d){r['page']}(?!\d)", str(q.get("rfp_page") or "")) and
                (_in(r["requirement"], f"{q.get('title')} {q.get('description')}") or _in(q.get("source_quote") or q.get("title"), r["requirement"]))]
        if len(near) == 1:
            r["scored_by"] = near[0].get("id")


def add(rubric: dict[str, Any], pages: list[dict[str, Any]], amendments: list[tuple[str, list[dict[str, Any]]]], gateway: Any, cfg: Settings) -> list[str]:
    """Reads the block into the finished rubric; what it misses, in plain sentences."""
    add_blocks(rubric, pages, amendments, gateway, cfg, {BLOCK: read})
    link_to_marks(rubric)
    status, out = rubric["block_status"][BLOCK], []
    if status["state"] == FAILED:
        out.append("What the tender asks about staff could not be read. Run the reading again.")
    if status["not_read"]:
        out.append("Staff requirements: no answer for " + ", ".join(f"{x['file']} p.{x['page']}" for x in status["not_read"][:12]) +
                   (f" and {len(status['not_read']) - 12} more pages" if len(status["not_read"]) > 12 else ""))
    if status["dropped"]:
        out.append(f"Staff requirements: {status['dropped']} passages were left out because their words do not stand on the page")
    status["warnings"], status["complete"] = out, not out
    return out
