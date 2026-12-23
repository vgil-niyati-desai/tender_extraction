"""Who has the last word on a Meets of an eligibility row. The ONE place where that is asked (the technical rows have theirs in qualify_tq/stand.py).

ONE SETTING, ``STAND``:
  "winner"  the last check the coordinator chose (23 Dec 2026, issue_board/FALSE_MEETS_BAKEOFF.md): a second judge who never sees our answer
            (proof_check.py). It is the best net, not a proof: on unseen cases it left 1 of 45 false Meets and kept 13 of 42 right ones
  "split"   our own check: the row is taken apart into its single conditions, each must be read (single.py); not asked in "winner"
  "both"    a Meets stands only when both let it stand: the splitting first, then the winner
``WINNER`` is a function (ctx, case) -> {"stands": bool, "not_shown": [words], "error": str | None}. ``case`` has the arena's
format (``as_case``); ``error`` is anything that kept the question from being answered, never mixed with ``not_shown``.

It FAILS CLOSED in every mode. No model, no winner, an error, a timeout, an unclear answer or an unknown setting: Unable to Verify, 'the check could
not be done, run this row again'. Words the second check does not confirm: Unable to Verify, naming them and why. What a check looked for and did not find stays Partially
Meets. Outside the switch, in every mode: the gate for company papers, an unclear list of certificates, a check that could not run
(single.could_not_run) and the papers the bidder encloses himself."""
from __future__ import annotations

import time
from typing import Any, Callable

from . import checks, single
from .context import Ctx
from .enclosed import bidders_own_paper
from .policy import MEETS
from .proof_check import winner

STAND = "winner"  # "split" | "winner" | "both"
WINNER: Callable[[Ctx, dict[str, Any]], dict[str, Any]] | None = winner
MODES = ("split", "winner", "both")
_READ_BY = {"pattern": "rule", "llm": "model", "pms_record": "record"}


def last_word(ctx: Ctx, crit: dict[str, Any], verdict: dict[str, Any], judge: Callable[[Ctx, dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """The row as it leaves the matcher. A verdict other than Meets passes unchanged; a Meets only when the checkers of the setting let it stand."""
    if verdict.get("verdict") != MEETS:
        return verdict
    if why := getattr(ctx.llm, "unguarded", ""):  # a run that says why it shows what the rules alone say (tests, measurements); never the app
        return {**verdict, "unguarded": why}
    if STAND not in MODES:
        return single._hold(verdict, [], [], None, undone=[f"whether every condition of the row is covered (unknown setting '{STAND}')"])
    if STAND in ("split", "both"):
        verdict = single.safeguard(ctx, crit, verdict, judge)
    if STAND in ("winner", "both") and verdict.get("verdict") == MEETS:
        verdict = _ask_winner(ctx, crit, verdict)
    return verdict


def as_case(ctx: Ctx, crit: dict[str, Any], verdict: dict[str, Any]) -> dict[str, Any]:
    """The row in the arena's format: the winner sees what it was scored on. Of two versions of a condition the one that was judged; of the papers those
    the row cites, with the whole text of every cited page."""
    evidence, pages = [], {}
    for e in verdict.get("evidence") or []:
        name = str(e.get("file_name") or e.get("pms_doc_id") or "record")
        evidence.append({"id": str(e.get("id")), "paper": name, "type": e.get("document_type"), "date": e.get("document_date"), "client": e.get("client"), "project": e.get("project_title"),
                         "page": e.get("page"), "quote": e.get("quote"), "read_by": _READ_BY.get(str(e.get("extracted_by")), "model"), "fact": e.get("fact")})
        if e.get("pms_doc_id") and e.get("page") is not None and str(e["page"]) not in pages.get(name, {}):
            text = ctx.doc(e["pms_doc_id"], pages=str(e["page"]), max_chars=60000)[1].get(e["page"])  # this page only: a late page of a long contract too
            if not text:
                raise LookupError("the text of a cited page is not available")
            pages.setdefault(name, {})[str(e["page"])] = str(text)
    tender, who = ctx.tender or {}, ctx.identity or {}
    return {"id": str(crit.get("id")), "condition": str(verdict.get("judged_version") or crit.get("requirement") or ""), "proof_asked": str(crit.get("evidence_required") or ""),
            "bid_date": ctx.bid_date.isoformat() if ctx.bid_date else None,
            "tender": {k: tender.get(k) for k in ("title", "authority", "scope", "estimated_value") if tender.get(k)},
            "bidder": {"name": who.get("legal_name"), "pan": who.get("pan"), "cin": who.get("cin")},
            "row": {"verdict": MEETS, "checks": list(verdict.get("check_types") or []), "explanation": verdict.get("explanation"), "review": list(verdict.get("review_reasons") or []),
                    "parts": [{"part": p.get("part"), "verdict": p.get("verdict"), "explanation": p.get("explanation"), "evidence": list(p.get("evidence_ids") or []), "formality": bool(p.get("formality"))}
                              for p in verdict.get("parts") or []]},
            "evidence": evidence, "pages": pages}


def _answer(got: Any) -> tuple[bool, list[str], str | None]:
    """(stands, words not shown, what kept it from an answer). Only a clear yes or a clear no with its words is an answer."""
    if not isinstance(got, dict):
        return False, [], "no answer"
    if got.get("error"):
        return False, [], str(got["error"])[:160]
    words = got.get("not_shown")
    if not isinstance(got.get("stands"), bool) or not isinstance(words, list):
        return False, [], "unclear answer"
    words = [" ".join(str(w).split()) for w in words if str(w or "").strip()]
    if got["stands"] == bool(words):  # a yes that names missing words, or a no that names none
        return False, [], "unclear answer"
    return got["stands"], words, None


def _ask_winner(ctx: Ctx, crit: dict[str, Any], verdict: dict[str, Any]) -> dict[str, Any]:
    started, got = time.monotonic(), None
    try:
        if not getattr(ctx.llm, "enabled", False):
            words, error = [], "no model available"
        elif WINNER is None:
            words, error = [], "no second check is set"
        else:
            got = WINNER(ctx, as_case(ctx, crit, verdict))
            _, words, error = _answer(got)
    except Exception as failed:  # noqa: BLE001 - whatever stops the last check, the Meets was not checked
        words, error = [], f"the check stopped: {type(failed).__name__}"
    trace = {"seconds": round(time.monotonic() - started, 1), "model_calls": got.get("model_calls") if isinstance(got, dict) else None, "not_confirmed": words, "error": error}
    reasons = [str(x) for x in got.get("why") or []] if isinstance(got, dict) and isinstance(got.get("why"), list) else []
    whys = dict(zip(words, reasons)) if len(reasons) == len(words) else {}
    condition = str(verdict.get("judged_version") or crit.get("requirement") or "")
    enclosed = [w for w in words if bidders_own_paper(w, condition)]  # DECISIONS 16: listed, never a reason against the row
    words = [w for w in words if w not in enclosed]
    if enclosed:
        verdict = {**verdict, "actions": list(dict.fromkeys([*(verdict.get("actions") or []), *(f"{checks.TO_ENCLOSE}{w}" for w in enclosed)]))}
    if error:
        verdict = single._hold(verdict, [], [], verdict.get("read_test"), undone=[f"whether the cited papers show every condition of the row ({error})"])
    elif words:
        verdict = single._hold(verdict, words, [], verdict.get("read_test"), confirmed=False, whys=whys)
    return {**verdict, "last_word": trace}
