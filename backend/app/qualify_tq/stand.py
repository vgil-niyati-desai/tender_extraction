"""May this row's Meets stand? The ONE place where that is asked for technical rows.

``why_not`` gets the whole condition, the questions that were really asked and what they rest on, and returns the reasons why nothing in the row may be called proven; [] lets it stand. It FAILS
CLOSED: an error, no model, no winner where one is set, or no complete list is a reason, never a pass. ``match`` lowers the row, names the reasons and flags it for a person.

ONE SETTING, ``MODE``, decides who is asked (coordinator, 23 Dec 2026; the winner comes from the comparison in issue_board/FALSE_MEETS_BAKEOFF.md):
  "own"      our own guard by words alone: until there is a winner
  "replace"  the winner alone: when it leaves no false Meets on the 60 technical cases of the arena
  "behind"   our guard first, then the winner on what our guard lets stand: when it leaves even one. It can then only take a Meets away
To put the winner in: set ``WINNER`` to a function (ctx, case) -> reasons, [] when the Meets may stand; ``case`` has the arena's format (as_case). Then set ``MODE``.
"""
from __future__ import annotations

from typing import Any, Callable

from backend.app.qualify import experience as X
from backend.app.qualify.context import Ctx

from . import items as I
from . import whole_row
from .asked import checklist


def by_words(ctx: Ctx, row: dict[str, Any]) -> list[str]:
    """The words and figures of the row that restrict something and stood in no question. The checklist says which of them ask something; without a whole list all of them do."""
    item, kind = row["item"], row["kind"]
    figures = {**item, **{k: X.plain_numbers(str(item[k])) for k in ("title", "description", "source_quote", "_parent_text") if item.get(k)}}  # 'five hundred employees' is 500
    asked = [X.plain_numbers(q) for q in row["asked"]]
    left = whole_row.unasked(figures, asked, row["tested"])
    if left and ctx.llm.enabled:
        got = checklist(ctx.llm, str(item.get("title") or ""), str(item.get("description") or item.get("source_quote") or ""), str(item.get("_parent_text") or ""), section=item["id"])
        if got["ok"]:  # (the list prints the row's own words: numbers in words too)
            # a heading names the subject; only where it goes into the question anyway (past work) can it restrict something
            title = whole_row.limits(str(item.get("title") or ""))
            settled = choices_asked(got["asked"], whole_row.limits(" ".join(asked)))  # 'NABL accreditation or recognition by BIS': one whole branch was looked at, that is enough
            said = whole_row.limits(X.plain_numbers(" ".join(a["words"] for a in got["asked"] if (a["either"] or " ")[0] not in settled and
                                                             not (a["kind"] == "unclear" and kind != I.EXPERIENCE and whole_row.limits(a["words"]) <= title))))
            left = [w for w in left if whole_row.limits(w) & said]
    return [f"the row also says '{', '.join(left[:8])}', which no check has looked at"] if left else []


def choices_asked(entries: list[dict[str, Any]], have: set[str]) -> set[str]:
    """The choices ('a' of 'a1', 'a2') of which one whole branch stands in the questions."""
    branches: dict[str, set[str]] = {}
    for a in entries:
        if a.get("either"):
            branches.setdefault(a["either"], set()).update(whole_row.limits(X.plain_numbers(a["words"])))
    return {mark[0] for mark, words in branches.items() if words and words <= have}


GUARD: Callable[[Any, dict[str, Any]], list[str]] = by_words
WINNER: Callable[[Any, dict[str, Any]], list[str]] | None = None
MODE = "own"  # "own" | "replace" | "behind"


# the arena's (PQ's) names for our kinds of row
_CHECK = {I.EXPERIENCE: "similar_experience", I.YEARS: "years_in_business", I.TURNOVER: "turnover", I.OTHER_FIN: "net_worth", I.CERT: "certification", I.OWNERSHIP: "product_ownership", I.PRESENCE: "local_presence",
          I.HEADCOUNT: "personnel", I.REGISTRATION: "tax_registration"}


def step_condition(item: dict[str, Any], scheme: dict[str, Any], proven: float | None) -> str | None:
    """What a bidder had to show for the step that is PROVEN (DECISIONS 15): all conditions of the row in its own words and the text of that step, without the higher steps. None: ask the whole
    text, because the row has no steps, its last one is reached, or it is not certain that nothing which holds for every step would be cut with the higher ones ('5 completed projects for a
    PSU: 10 marks; 3 such: 6 marks')."""
    from . import evidence as E
    full = min(float(scheme.get("full") or scheme.get("max_marks") or 0), float(scheme.get("max_marks") or 0))
    if not scheme.get("readable") or not proven or proven >= full - 1e-9 or scheme.get("kind") not in ("bands", "compound", "per_unit", "base_increment"):
        return None
    bands = [b for b in scheme.get("bands") or [] if b.get("marks") and b.get("label")]
    if scheme["kind"] in ("bands", "compound"):
        here = max((b for b in bands if b["marks"] <= proven + 1e-9), key=lambda b: b["marks"], default=None)
        if here is None:
            return None
        step, higher = str(here["label"]), [str(b["label"]) for b in bands if b["marks"] > proven + 1e-9]
    else:
        unit = {"projects": "projects", "clients": "clients", "years": "years", "certificates": "certificates", "employees": "employees", "states": "states"}.get(str(scheme.get("measure")))
        if not unit:
            return None
        n = proven / scheme["per"] * scheme["step"] if scheme["kind"] == "per_unit" else scheme["base_n"] + max(0.0, proven - scheme["base_marks"]) / scheme["inc"] * scheme["step"]
        step, higher = f"at least {n:g} {unit}", []
    own = E.conditions(item).rstrip(" .")
    text = f"{own}. The step to be shown: {step}."
    words = lambda t: {w for w in whole_row.limits(t) if not w[0].isdigit()}  # noqa: E731
    have, above = words(text), words(" . ".join(higher))
    if words(whole_row.marks_out(item)) - have - above:  # something of the row is in neither: do not cut
        return None
    if above - have and not words(step) - words(own):  # a word stands in a higher step only, and the step reached is a bare count: it may hold for that one too
        return None
    return text


def as_case(ctx: Ctx, row: dict[str, Any]) -> dict[str, Any]:
    """The row in the arena's format: the whole condition, the row's Meets with its parts, the quotes it rests on and the pages they stand on. The winner sees what it was scored on."""
    item, units = row["item"], [u for u in row["units"] if u["status"] == "proven"]
    quotes, pages = {}, {}
    for e in (e for u in units for e in u.get("_evidence") or []):
        name = str(e.get("file_name") or e.get("pms_doc_id") or "?")
        quotes.setdefault(str(e["id"]), {"id": str(e["id"]), "paper": name, "type": e.get("document_type"), "date": e.get("document_date"), "client": e.get("client"), "project": e.get("project_title"),
                                         "page": e.get("page"), "quote": e.get("quote"), "read_by": e.get("extracted_by"), "fact": e.get("fact")})
        if e.get("pms_doc_id") and e.get("page") is not None and str(e["page"]) not in pages.get(name, {}):
            pages.setdefault(name, {})[str(e["page"])] = str(ctx.doc(e["pms_doc_id"], max_chars=60000)[1].get(e["page"]) or "")
    tender, who = ctx.tender or {}, ctx.identity or {}
    parent = str(item.get("_parent_text") or "").strip()
    text = f"{item.get('title') or ''}. {item.get('description') or item.get('source_quote') or ''}"
    step = step_condition(item, row.get("scheme") or {}, row.get("proven_marks"))
    return {"id": str(item.get("id")), "condition": step or (f"{parent}. {text}" if parent else text), "proof_asked": str(item.get("evidence_required") or ""),
            "bid_date": ctx.bid_date.isoformat() if ctx.bid_date else None, "tender": {"title": tender.get("title")},
            "bidder": {"name": who.get("legal_name"), "pan": who.get("pan"), "cin": who.get("cin")},
            "row": {"verdict": "Meets", "checks": [_CHECK.get(row["kind"], row["kind"])], "explanation": "; ".join(str(u["unit"]) for u in units), "review": [],
                    "parts": [{"part": str(u["unit"]), "check_type": _CHECK.get(row["kind"], row["kind"]), "verdict": "Meets", "explanation": "; ".join(map(str, u.get("why") or [])),
                               "evidence": [str(e["id"]) for e in u.get("_evidence") or []], "formality": False} for u in units]},
            "evidence": list(quotes.values()), "pages": pages}


def _asked(guard: Callable[[], list[str]]) -> list[str]:
    try:
        return [str(x) for x in guard()]
    except Exception as error:  # noqa: BLE001 - it fails closed
        return [f"whether everything the row asks was checked could not be established ({type(error).__name__})"]


def _winner(ctx: Ctx, row: dict[str, Any]) -> list[str]:
    if WINNER is None:
        raise RuntimeError("no winner is put in")
    got = WINNER(ctx, as_case(ctx, row))
    if not isinstance(got, list):  # None or a bare yes is no answer
        raise TypeError("no list of reasons")
    return got


def why_not(ctx: Ctx, row: dict[str, Any]) -> list[str]:
    """``row``: item (title, description, _parent_text ...), kind (items.EXPERIENCE ...), asked (every question put and what a check used without one), tested (figures the marking scheme
    tests), units (what is called proven, with evidence and quotes), pq (PQ's verdicts and parts), unanswered (a question of this row that got no answer, in words)."""
    if not getattr(ctx.llm, "enabled", False) and not getattr(ctx.llm, "unguarded", ""):  # whoever proved it: that the WHOLE condition was read is what nobody could check
        return ["whether the whole condition was read could not be checked without a model: run this row again"]
    if row.get("unanswered"):
        return [f"whether the whole condition was read could not be checked ({row['unanswered']}): run this row again"]
    if MODE == "own":
        return _asked(lambda: GUARD(ctx, row))
    if MODE == "replace":
        return _asked(lambda: _winner(ctx, row))
    if MODE == "behind":
        return _asked(lambda: GUARD(ctx, row)) or _asked(lambda: _winner(ctx, row))
    return [f"whether everything the row asks was checked could not be established (unknown setting '{MODE}')"]
