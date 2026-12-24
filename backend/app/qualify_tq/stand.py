"""May this row's Meets stand? The ONE place where that is asked for technical rows (the eligibility rows have theirs in qualify/stand.py).

``last_word`` gets the whole condition, the questions that were really asked and what they rest on, and answers {"stands", "not_confirmed": [words], "error": str | None, "why": [sentences for the row],
"enclose": [papers the bidder writes himself]}: the form of qualify/stand.py. ``error`` is anything that kept the question from being answered ('could not be checked, run this row again') and is never mixed
with ``not_confirmed``: words the winner could not confirm in the cited papers, mostly because it could not read or place something; they are never said as missing or not met. It FAILS CLOSED: an error, no model, no winner where one is set, an unclear answer or no complete list never lets a row pass. ``match`` lowers the row, names the reasons and flags it.

ONE SETTING, ``MODE``, decides who is asked (coordinator, 23 Dec 2026; the winner comes from the comparison in issue_board/FALSE_MEETS_BAKEOFF.md):
  "own"      our own guard by words alone: chosen on the 60 technical cases (24 Dec: the second judge alone keeps 1 right one of 28). A sub-question that carries the
             row's free text keeps PQ's last word (sub_question_needs_one)
  "replace"  the winner alone: when it leaves no false Meets on the 60 technical cases of the arena
  "behind"   our guard first, then the winner on what our guard lets stand: when it leaves even one. It can then only take a Meets away
With "replace" and "behind" the winner is asked ONCE per row, for the whole row with the step reached, and the sub-questions to PQ run without PQ's last word (``whole_row_decides``, evidence.ask_pq): asking it for
each of them would cost double and be strict twice. That is safe only because nothing in a row is called proven before this place let it stand (match.evaluate_item).
To put the winner in: set ``WINNER`` to the function of qualify/stand.WINNER, (ctx, case) -> {"stands": bool, "not_shown": [words], "error": str | None}; ``case`` has the arena's format (as_case). Then set ``MODE``.
"""
from __future__ import annotations

import time
from typing import Any, Callable

from backend.app.qualify import experience as X
from backend.app.qualify import stand as pq_stand
from backend.app.qualify.context import Ctx
from backend.app.qualify.proof_check import winner as second_judge
from backend.app.qualify.enclosed import bidders_own_paper

from . import items as I
from . import whole_row
from .asked import checklist, leftover_asks_nothing, row_text


def by_words(ctx: Ctx, row: dict[str, Any]) -> list[str]:
    """The words and figures of the row that restrict something and stood in no question. The checklist says which of them ask something; without a whole list all of them do."""
    item, kind = row["item"], row["kind"]
    figures = {**item, **{k: X.plain_numbers(whole_row.without_notes(str(item[k]))) for k in ("title", "description", "source_quote", "_parent_text") if item.get(k)}}  # 'five hundred employees' is 500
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
        if left:  # marking tables talk ('any one of the two is sufficient', 'part of a year will be ignored'): asked directly, of both models
            text = row_text(str(item.get("title") or ""), whole_row.without_notes(str(item.get("description") or item.get("source_quote") or "")), str(item.get("_parent_text") or ""))
            if leftover_asks_nothing(ctx.llm, text, answered(row), left, section=item["id"]):
                left = []
    return [f"the row also says '{', '.join(left[:8])}', which no check has looked at"] if left else []


def answered(row: dict[str, Any]) -> list[str]:
    """What was asked and really answered with yes, in words. Of past work only the points every counted project shows; of turnover the figure that was worked out."""
    past = {str(v.get("id")) for v in row.get("past") or []}
    out = [str(q.get("requirement")) for q in row.get("pq") or [] if I.MEETS in (q.get("verdict"), q.get("before_last_word")) and str(q.get("id")) not in past]
    proven = [u for u in row.get("units") or [] if u.get("status") == "proven"]
    if proven:
        out += [f"every project that is counted shows: {a.get('text')}" for v in row.get("past") or [] for p in v.get("parts") or [] for a in p.get("attributes") or [] if a.get("core")]
        out += [f"shown and proven: {u['unit']}" for u in proven]
        if row["kind"] == I.TURNOVER and row.get("basis"):
            out.append(f"read from the certificates and held against the limits of the marks table: {row['basis']}")
    return list(dict.fromkeys(" ".join(x.split()) for x in out if x.strip()))


def choices_asked(entries: list[dict[str, Any]], have: set[str]) -> set[str]:
    """The choices ('a' of 'a1', 'a2') of which one whole branch stands in the questions."""
    branches: dict[str, set[str]] = {}
    for a in entries:
        if a.get("either"):
            branches.setdefault(a["either"], set()).update(whole_row.limits(X.plain_numbers(a["words"])))
    return {mark[0] for mark, words in branches.items() if words and words <= have}


GUARD: Callable[[Any, dict[str, Any]], list[str]] = by_words
WINNER: Callable[[Any, dict[str, Any]], dict[str, Any]] | None = second_judge  # approach B: the best net, no proof; it left 1 of 45 false Meets on the locked cases
MODE = "own"  # "own" | "replace" | "behind"


def whole_row_decides() -> bool:
    """The row's own last word is the winner's, so its sub-questions need none. With any other setting, also an unknown one, they keep PQ's."""
    return MODE in ("replace", "behind")


# the arena's (PQ's) names for our kinds of row
_CHECK = {I.EXPERIENCE: "similar_experience", I.YEARS: "years_in_business", I.TURNOVER: "turnover", I.OTHER_FIN: "net_worth", I.CERT: "certification", I.OWNERSHIP: "product_ownership", I.PRESENCE: "local_presence",
          I.HEADCOUNT: "personnel", I.REGISTRATION: "tax_registration"}


def sub_question_needs_one(read_whole: bool) -> bool:
    """Does a sub-question keep PQ's own last word? With "own" the row's free text does; past work and our own fixed wording (``read_whole``: every word of the question is read by its check) do not.
    With a winner behind or in place of our guard none does (whole_row_decides). An unknown setting keeps it for all."""
    return not whole_row_decides() and not (read_whole and MODE == "own")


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
    """The row in the arena's format, built by PQ's own function: the whole condition (or the step reached), what is called proven, the quotes it rests on and the text of every cited page. A page
    that cannot be read is an error there, never an empty page."""
    item, units = row["item"], [u for u in row["units"] if u["status"] == "proven"]
    evidence = list({str(e["id"]): e for u in units for e in u.get("_evidence") or []}.values())
    parent = str(item.get("_parent_text") or "").strip()
    text = f"{item.get('title') or ''}. {item.get('description') or item.get('source_quote') or ''}"
    step = step_condition(item, row.get("scheme") or {}, row.get("proven_marks"))
    return pq_stand.as_case(
        ctx, {"id": item.get("id"), "requirement": step or (f"{parent}. {text}" if parent else text), "evidence_required": item.get("evidence_required")},
        {"evidence": evidence, "check_types": [_CHECK.get(row["kind"], row["kind"])], "explanation": "; ".join(str(u["unit"]) for u in units),
         "parts": [{"part": str(u["unit"]), "verdict": "Meets", "explanation": "; ".join(map(str, u.get("why") or [])), "evidence_ids": [str(e["id"]) for e in u.get("_evidence") or []]} for u in units]})


def _said(stands: bool = False, not_confirmed: list[str] | None = None, error: str | None = None, why: list[str] | None = None, enclose: list[str] | None = None) -> dict[str, Any]:
    return {"stands": stands, "not_confirmed": not_confirmed or [], "error": error, "why": why or [], "enclose": enclose or []}


def _failed(what: str) -> dict[str, Any]:
    return _said(error=what, why=[f"whether the papers show the whole condition could not be checked ({what}): run this row again"])


def _guard(ctx: Ctx, row: dict[str, Any]) -> dict[str, Any]:
    try:
        why = [str(x) for x in GUARD(ctx, row)]
    except Exception as error:  # noqa: BLE001 - it fails closed
        return _said(error=type(error).__name__, why=[f"whether everything the row asks was checked could not be established ({type(error).__name__})"])
    return _said(stands=not why, why=why)


def _winner(ctx: Ctx, row: dict[str, Any]) -> dict[str, Any]:
    """The winner's answer, read by PQ's own rule: only a clear yes, or a clear no with its words, is an answer."""
    try:
        if WINNER is None:
            return _failed("no second check is set")
        case = as_case(ctx, row)
        got = WINNER(ctx, case)
        _, words, error = pq_stand._answer(got)
    except Exception as failed:  # noqa: BLE001 - whatever stops the last check, the row was not checked
        return _failed(f"the check stopped: {type(failed).__name__}")
    calls = got.get("model_calls") if isinstance(got, dict) else None
    if error:
        return {**_failed(error), "model_calls": calls}
    reasons = [" ".join(str(x).split()) for x in got["why"]] if isinstance(got.get("why"), list) else []
    whys = dict(zip(words, reasons)) if len(reasons) == len(words) else {}
    enclose = [w for w in words if bidders_own_paper(w, str(case.get("condition") or ""))]  # DECISIONS 16, PQ's rule: listed, never a reason against the row
    words = [w for w in words if w not in enclose]
    said = "; ".join(f"'{w}'" + (f" ({whys[w][:120]})" if whys.get(w) else "") for w in words)
    return {**_said(stands=not words, not_confirmed=words, why=[f"not confirmed by the second check: {said}"] if words else [], enclose=enclose), "model_calls": calls}


def last_word(ctx: Ctx, row: dict[str, Any]) -> dict[str, Any]:
    """``row``: item (title, description, _parent_text ...), kind (items.EXPERIENCE ...), asked (every question put and what a check used without one), tested (figures the marking scheme
    tests), units (what is called proven, with evidence and quotes), pq (PQ's verdicts and parts), unanswered (a question of this row that got no answer, in words)."""
    started = time.monotonic()
    if not getattr(ctx.llm, "enabled", False) and not getattr(ctx.llm, "unguarded", ""):  # whoever proved it: that the WHOLE condition was read is what nobody could check
        got = _said(error="no model available", why=["whether the whole condition was read could not be checked without a model: run this row again"])
    elif row.get("unanswered"):  # a sub-question failed: the row is not asked about half of what it needs
        got = _said(error=str(row["unanswered"]), why=[f"whether the whole condition was read could not be checked ({row['unanswered']}): run this row again"])
    elif MODE == "own":
        got = _guard(ctx, row)
    elif MODE == "replace":
        got = _winner(ctx, row)
    elif MODE == "behind":
        got = _guard(ctx, row)
        got = _winner(ctx, row) if got["stands"] else got
    else:
        got = _said(error="unknown setting", why=[f"whether everything the row asks was checked could not be established (unknown setting '{MODE}')"])
    return {**got, "seconds": round(time.monotonic() - started, 1)}
