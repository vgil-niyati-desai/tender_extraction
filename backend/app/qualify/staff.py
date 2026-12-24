"""Named roles of a tender ('a project manager with 10 years and B.E.') against the CVs and certificates of the bidder's own people.

The staff register only says whom to look at. What proves is a page: the person's CV (dated jobs, degree) or the certificate itself (DECISIONS 13a).
A CV proves degree and years only where the tender asks for CVs as the proof; elsewhere it states them, and the part stays Partially Meets.
One person fills one role over all roles of the tender, and every condition of a role must hold for the same person. Never Does Not Meet: a paper
that is not on file is missing evidence. People are named by their staff number, never by name.

Headcounts and 'N certified people' stay with ``checks.check_personnel``.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from . import checks as C
from . import cv
from . import patterns as P
from .context import Ctx, EvidenceBag, part
from .policy import MEETS, PARTIAL, UTV

CHECK = "staff_roles"
MAX_READ, MOST_READ = 12, 40  # people whose CVs are read for one role; more when more are asked
MAX_CVS = 3  # of one person
_CV_IS_PROOF = re.compile(r"\bCVs?\b|curriculum\s+vitae|\bresumes?\b|bio-?\s?data", re.I)
_OTHER_PROOF = re.compile(r"(?:degree|educational?|qualification|experience|relieving)\s+(?:\w+\s+){0,2}(?:certificates?|letters?)|certificates?\s+of\s+(?:qualification|education|experience)|"
                          r"documentary\s+proofs?|supporting\s+documents?", re.I)
_NAMES = {"role": "work in the role", "degree": "degree", "years": "years of experience", "certificate": "certificate"}
_ANOTHER_PERSON = re.compile(r"\b(?:report(?:ed|ing|s)?\s+to|assist\w*|support(?:ed|ing|s)?\s+(?:to|the)|under\s+(?:the|a)|work(?:ed|ing|s)?\s+(?:with|for)|co-?ordinat\w*\s+with|"
                             r"liais\w*|deputy)\b", re.I)
STILL_HERE = "check that the proposed people still work here and are free"


def _names_role(role: str, line: str) -> bool:
    """The line of a CV says this person had the role: every word of it, and not that they reported to it or assisted it."""
    alternatives = [w for alt in re.split(r"/|,|\bor\b", re.split(r"\s[-–:]\s|\(", role)[0]) if (w := C._role_words(alt))]
    return any(w <= C._role_words(line) for w in alternatives) and not _ANOTHER_PERSON.search(line)


def role_row(crit: dict[str, Any]) -> bool:
    """The row names a role to be filled by a person, and is no plain headcount or count of certified people."""
    roles = [p for p in crit.get("personnel") or [] if isinstance(p, dict) and p.get("role")]
    return bool(roles) and not any(C._GENERIC_ROLE.search(str(p["role"])) for p in roles)


def rows(rubric: dict[str, Any]) -> list[dict[str, Any]]:
    """The staff rows a run judges: those that decide the bid or earn marks. What only the winner must bring is not judged. Role rows say which check reads them."""
    return [{**r, "_types": [CHECK]} if role_row(r) else r for r in rubric.get("staff_requirements") or []
            if (r.get("stage") or "bid") in ("bid", "scoring") and (r.get("status") or "active") == "active"]


def cv_is_proof(crit: dict[str, Any]) -> bool:
    """The tender takes a CV as the proof, and asks for no certificate of degree or experience beside it."""
    text = f"{crit.get('evidence_required') or ''} {crit.get('requirement') or ''}"
    return bool(_CV_IS_PROOF.search(text)) and not _OTHER_PROOF.search(text)


# ---------------------------------------------------------------- people

def _company(ctx: Ctx) -> str | None:
    return "VGIL" if "VGIL" in dict((c, n) for c, n in ctx.pms.get("staff_stats").get("by_company") or []) else None


def _label(person: dict[str, Any]) -> str:
    return f"staff {person.get('employee_code') or person.get('id')}"


def _people(ctx: Ctx, role: str, ref: date | None) -> list[dict[str, Any]]:
    """The bidder's own people for a role, those whose title says it first, then those whose CV names it, then the longest experience. Nobody who joined
    after the date asked, and nobody of another company."""
    company = _company(ctx)
    words = next((k for rx, k in C.ROLE_KEYWORDS if re.search(rx, role, re.I)), None) or [w.upper() for w in sorted(C._role_words(role))]
    found: dict[str, dict[str, Any]] = {}
    for ask in [{}, *({"designation": w} for w in words)]:
        for p in ctx.pms.get("staff", company=company, **ask).get("staff") or []:
            found.setdefault(str(p.get("id") or p.get("employee_code")), p)
    names_it = {str(h.get("id")) for h in ctx.pms.get("search", q=role, type="Resume CV", limit=25).get("results") or []}
    out = []
    for p in found.values():
        joined = P.parse_tender_date(str(p.get("date_of_joining") or "")) if p.get("date_of_joining") else None
        if (company and p.get("company") not in (None, company)) or (ref and joined and joined > ref):
            continue
        fits, named = C._holds_role(role, str(p.get("designation") or "")), bool(names_it & {str(i) for i in p.get("cv_document_ids") or []})
        if p.get("designation") and fits or named:
            out.append((not fits, not named, -(C._person_years(p, ref) or 0), str(p.get("id")), p))
    return [x[-1] for x in sorted(out, key=lambda x: x[:-1])]


# ---------------------------------------------------------------- one person against one role

def _cvs(ctx: Ctx, person: dict[str, Any]) -> list[tuple[dict, dict[int, str]]]:
    return [got for i in list(person.get("cv_document_ids") or [])[:MAX_CVS] if (got := ctx.doc(str(i), None, 60000)) and any(got[1].values())]


def _shown(paper: tuple[dict, dict[int, str]], hit: dict[str, Any], says: str, stated: bool) -> dict[str, Any]:
    return {"meta": paper[0], "pages": paper[1], "page": hit["page"], "quote": hit["quote"], "says": says, "stated": stated}


def _years(papers: list, need: float, ref: date, stated: bool) -> dict[str, Any] | str:
    """The dated jobs of the CV that shows the fewest months; two CVs a year or more apart are said. A text: why the years are not shown."""
    read = [(cv.months_worked(found, ref), n, found) for n, (_, pages) in enumerate(papers) if (found := cv.jobs(pages))]
    if not read:
        return "no dated jobs could be read in the CV"
    months, n, found = min(read, key=lambda x: x[:2])
    if months < need * 12:
        return f"the CV's dated jobs add up to {months / 12:.1f} years, {need:g} years are asked"
    counted = sorted((j for j in found if j["start"] < ref), key=lambda j: j["start"])
    # the lines that carry the count; the quote of each is on its own page
    got = {"lines": [_shown(papers[n], j, f"{months / 12:.1f} years in dated jobs up to {ref:%d.%m.%Y} ({need:g} years asked)", stated) for j in counted]}
    if max(x[0] for x in read) - months >= 12:
        got["review"] = "the person's CVs differ by a year or more in experience; the shorter one is used"
    return got


def _certificate(ctx: Ctx, person: dict[str, Any], names: set[str]) -> dict[str, Any] | None:
    """The certificate paper in the person's own name that carries one of the names asked."""
    who = [w for w in re.findall(r"[a-z]+", str(person.get("full_name") or "").lower()) if len(w) > 2]
    if len(who) < 2:
        return None  # one word names nobody for certain
    for hit in ctx.pms.get("search", q=str(person["full_name"]), type="Certification", limit=20).get("results") or []:
        meta, pages = ctx.doc(str(hit["id"]))
        for n, text in pages.items():
            words = set(re.findall(r"[a-z]+", text.lower()))
            line = next((line.strip() for line in text.split("\n") if any(C._entry_holds(line, x) for x in names)), None) if set(who) <= words else None
            if line:
                return _shown((meta, pages), {"page": n, "quote": line}, "certificate in the person's name", False)
    return None


def assess(ctx: Ctx, person: dict[str, Any], role: str, asks: dict[str, Any], ref: date | None, stated: bool) -> dict[str, Any]:
    """{person, shown: {condition: what shows it}, open: {condition: why not}, review}. ``stated``: a CV is the person's word here, not the proof asked."""
    out: dict[str, Any] = {"person": person, "shown": {}, "open": {}, "review": []}
    papers = _cvs(ctx, person)

    def put(key: str, got: Any, why: str) -> None:
        if got:
            out["shown"][key] = got
        else:
            out["open"][key] = why

    line = next(((p, hit) for p in papers if (hit := cv.says_role(p[1], lambda t: _names_role(role, t)))), None)
    put("role", line and _shown(*line, "the CV names the role", False), "no job in the CV names this role" if papers else "no readable CV on file")
    if "degree" in asks:
        held = next(((p, d) for p in papers for d in cv.degrees(p[1]) if d["degree"] in asks["degree"]), None)
        put("degree", held and _shown(*held, f"{held[1]['degree']} in the CV", stated), f"{' / '.join(sorted(asks['degree']))} not read in the CV")
    if "years" in asks:
        got = _years(papers, asks["years"], ref, stated) if ref and papers else "no readable CV on file" if ref else "the bid date is not known"
        put("years", None if isinstance(got, str) else got, got if isinstance(got, str) else "")
        if isinstance(got, dict) and got.get("review"):
            out["review"].append(got["review"])
    every, one = asks.get("certificate") or set(), asks.get("certificate_any") or set()
    if every or one:
        papers_ = [_certificate(ctx, person, {x}) for x in sorted(every)] if every else [_certificate(ctx, person, one)]
        put("certificate", {"lines": papers_} if all(papers_) else None, f"no certificate paper for {' / '.join(sorted(every | one))} in this person's name")
    return out


# ---------------------------------------------------------------- one person, one role

def assign(slots: list[tuple[Any, list[dict[str, Any]]]]) -> dict[Any, dict[str, Any]]:
    """{slot: assessment}: as many slots as can be filled by people who show every condition, each person once; the slots left get the free person who shows
    most. ``slots``: [(slot, its assessments, best first)]."""
    who = lambda a: str(a["person"].get("id") or a["person"].get("employee_code"))  # noqa: E731
    full = {s: [a for a in found if not a["open"]] for s, found in slots}
    holder: dict[str, Any] = {}  # person -> slot
    chosen: dict[Any, dict[str, Any]] = {}

    def seat(slot: Any, tried: set[str]) -> bool:
        for a in full[slot]:
            if who(a) in tried:
                continue
            tried.add(who(a))
            if who(a) not in holder or seat(holder[who(a)], tried):
                holder[who(a)], chosen[slot] = slot, a
                return True
        return False

    for slot, _ in slots:
        seat(slot, set())
    for slot, found in slots:
        free = [a for a in found if who(a) not in holder] if slot not in chosen else []
        if free:
            best = max(free, key=lambda a: len(a["shown"]))
            holder[who(best)], chosen[slot] = slot, best
    return chosen


def _need(role: dict[str, Any]) -> int:
    return max(1, int(role["count"])) if isinstance(role.get("count"), (int, float)) and not isinstance(role.get("count"), bool) else 1


def _roles(ctx: Ctx, crit: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any], date | None, bool]]:
    named = [p for p in crit.get("personnel") or [] if isinstance(p, dict) and p.get("role")]
    ref = P.reference_date(crit.get("requirement") or "", ctx.bid_date)[0]
    return [(p, a, ref, not cv_is_proof(crit)) for p, a in zip(named, C._role_asks({"personnel": named}))]


def _plan(ctx: Ctx, crit: dict[str, Any]) -> dict[Any, dict[str, Any]]:
    """Who is proposed for which role, worked out once over all role rows of the tender. A row in another wording (a second version) gets a plan of its own."""
    key = lambda c: (c.get("id"), repr(c.get("personnel")), c.get("requirement"), c.get("evidence_required"))  # noqa: E731
    plans = ctx.__dict__.setdefault("_staff_plans", {})
    every = [r for r in getattr(ctx, "staff_rows", []) if role_row(r)]
    group = every if key(crit) in {key(r) for r in every} else [crit]
    at = tuple(key(r) for r in group)
    if at not in plans:
        slots, apart = [], []  # apart: roles of a row whose tender lets one person hold several; only within one role are people counted once
        for r in group:
            shared = C._ROLES_MAY_SHARE.search(f"{r.get('requirement') or ''} {r.get('evidence_required') or ''}")
            for n, (role, asks, ref, stated) in enumerate(_roles(ctx, r)):
                people = _people(ctx, str(role["role"]), ref)
                found = [assess(ctx, p, str(role["role"]), asks, ref, stated) for p in people[:min(MOST_READ, max(MAX_READ, 2 * _need(role)))]]
                own = [((key(r), n, k), found) for k in range(_need(role))]
                if shared:
                    apart.append(own)
                else:
                    slots += own
        plans[at] = {k: v for some in [slots, *apart] for k, v in assign(some).items()}
    return {(n, k): a for (row, n, k), a in plans[at].items() if row == key(crit)}


def check_roles(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """The parts of a row of roles: for each role, each condition over the people proposed for it."""
    plan, parts = _plan(ctx, crit), []
    for n, (role, asks, ref, _) in enumerate(_roles(ctx, crit)):
        name, need = str(role["role"]), _need(role)
        people = [plan[(n, k)] for k in range(need) if (n, k) in plan]
        for cond in ["role", *(k for k in ("degree", "years", "certificate") if k in asks or k == "certificate" and "certificate_any" in asks)]:
            ids, says, why, stated, full = [], [], [], False, 0
            for a in people:
                got = a["shown"].get(cond)
                if not got:
                    why.append(f"{_label(a['person'])}: {a['open'].get(cond)}")
                    continue
                lines = got.get("lines") or [got]
                kept = [i for x in lines if (i := bag.add_quote(x["meta"], x["pages"], x["quote"], fact=f"{_label(a['person'])}: {x['says']}", supports=f"{name}: {_NAMES[cond]}",
                                                                extracted_by="pattern", page=x["page"]))]
                if len(kept) < len(lines):  # a line the page does not show carries no count
                    why.append(f"{_label(a['person'])}: a line of the paper could not be confirmed on its page")
                    continue
                ids, full, stated = ids + kept, full + 1, stated or lines[0]["stated"]
                says.append(f"{_label(a['person'])}: {lines[0]['says']}")
            verdict = MEETS if full >= need and not stated else PARTIAL if full else UTV
            text = f"{full} of {need} shown" + (f" ({'; '.join(says)})" if says else "")
            gaps = [f"{name}: {_NAMES[cond]} shown for {full} of {need}"] + why[:4] if full < need else []
            if not people:
                gaps.append(f"nobody on the staff register or in the CVs could be matched to the role '{name}'")
            fix = [f"CV and certificates of the proposed {name}"] if full < need else []
            if stated and full:
                gaps.append(f"{name}: the {_NAMES[cond]} stands in the CV only; the tender's own proof is still to be added")
                fix.append(f"certificate for the {_NAMES[cond]} of the proposed {name}")
            p = part(f"{name}: {_NAMES[cond]}", CHECK, verdict, text, ids, gaps=gaps, fixable=fix)
            if ids:
                p["needs_review"] = list(dict.fromkeys([STILL_HERE, *(r for a in people for r in a["review"])]))
            parts.append(p)
        tested = {k for k in asks if k in ("degree", "years", "certificate", "certificate_any")}
        open_ = C._untested_part(name, asks, {"certificate" if k == "certificate_any" else k for k in tested})
        for extra in ("field_years", "projects"):  # read from the tender, but judging a CV against them needs the model step
            if role.get(extra) and not open_:
                open_ = part(f"{name}: conditions not checked", CHECK, UTV, "", gaps=[])
            if role.get(extra):
                open_["gaps"] = [*open_.get("gaps", []), f"{name}: {extra.replace('_', ' ')} not checked: {role[extra]}"]
        if open_:
            parts.append({**open_, "check_type": CHECK, "explanation": open_["explanation"] or "a person compares these with the CV"})
    return parts
