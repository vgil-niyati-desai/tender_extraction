"""Who has the last word on a Meets of an eligibility row. The ONE place where that is asked (the technical rows have theirs in qualify_tq/stand.py).

ONE SETTING, ``STAND``:
  "winner"  one check per row, chosen by the kind of its conditions (``by_kind``; fix round 1, 24 Dec 2026, integration/round1/ROUND1.md):
            company papers (turnover, net worth, certificates, registration, age, office ...): does what was checked cover everything the condition asks?
            (cover.py). Past work, staff, own product and OEM: the papers are read anew against the condition (proof_check.py); there a wrong Meets is
            mostly a misread paper, and the first question does not see the papers
  "split"   our own check: the row is taken apart into its single conditions, each must be read (single.py); not asked in "winner"
  "both"    a Meets stands only when both let it stand: the splitting first, then the winner
``WINNER`` is a function (ctx, case) -> {"stands": bool, "not_shown": [words], "error": str | None}. ``case`` has the arena's
format (``as_case``); ``error`` is anything that kept the question from being answered, never mixed with ``not_shown``.

It FAILS CLOSED in every mode. No model, no winner, an error, a timeout, an unclear answer or an unknown setting: Unable to Verify, 'the check could
not be done, run this row again'. Words the second check does not confirm: Unable to Verify, naming them and why. What a check looked for and did not find stays Partially
Meets. Outside the switch, in every mode: the gate for company papers, an unclear list of certificates, a check that could not run
(single.could_not_run) and the papers the bidder encloses himself."""
from __future__ import annotations

import re
import time
from typing import Any, Callable

from . import checks, cover, kinds, proof_check, single
from . import read_test as RT
from . import staff_last
from .context import Ctx
from .enclosed import bidders_own_paper
from .policy import DNM, MEETS, PARTIAL, UTV

_FROM_THE_PAPERS = {kinds.PAST_WORK, kinds.STAFF, kinds.STAFF_ROLES, kinds.OEM}


def by_kind(ctx: Ctx, case: dict[str, Any]) -> dict[str, Any]:
    """The check that has the last word on this row. One condition from the papers is enough for the check that reads them."""
    if getattr(ctx, "staff_rows", None):  # a row of the staff block: people have a check of their own; nothing else ever comes here
        return staff_last.winner(ctx, case)
    row = case["row"]
    of = {kinds.of_part(p, row["checks"]) for p in row["parts"] if not p.get("formality")} | {kinds.OF_CHECK.get(t) for t in row["checks"]}
    return (proof_check if of & _FROM_THE_PAPERS else cover).winner(ctx, case)


STAND = "winner"  # "split" | "winner" | "both"
WINNER: Callable[[Ctx, dict[str, Any]], dict[str, Any]] | None = by_kind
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
        verdict = _ask_winner(ctx, crit, verdict, judge)
    return verdict


# the check that can look for a demand on its own, by the words of the demand (single._TYPES knows the others)
_ALSO = (("financial_documents", re.compile(r"\baudited\b|balance\s+sheets?|annual\s+accounts", re.I)), ("liquid_assets", re.compile(r"working\s+capital|current\s+ratio|liquid\s+assets", re.I)))
_ALONE = {"net_worth", "turnover", "profit", "solvency", "certification", "personnel", "tax_registration", "local_presence", "financial_documents", "liquid_assets"}


def looked_for(ctx: Ctx, crit: dict[str, Any], verdict: dict[str, Any], words: str, judge: Callable[[Ctx, dict[str, Any]], dict[str, Any]]) -> dict[str, Any] | None:
    """A demand nobody had checked ('and must hold ISO 14001 certification'), sent through the check that knows its kind, by the rules alone. A part
    that is met, or was looked for and is not there; None when no check knows it, when the row's own check is of that kind already (it has just
    answered a wider question), or when that check could not read it. A fragment of a sentence never refuses the bidder."""
    kind = next((t for t, rx in _ALSO if rx.search(words)), None) or next((t for t, rx in single._TYPES if re.search(rx, words, re.I)), None)
    if kind not in _ALONE or kind in (verdict.get("check_types") or []) or single.other_party(str(crit.get("requirement") or "")):
        return None
    alone = {k: v for k, v in crit.items() if k not in ("numeric_rule", "certifications", "personnel", "parts", "clause_text", "variants", "evidence_required")}
    said = " ".join(words.split()).strip(" .,;")
    got = judge(RT._rules_only(ctx), {**alone, "title": "", "category": "", "requirement": f"The bidder should have {said}." if not re.match(r"(?:must|should|shall|have|has|hold|be|submit)\b", said, re.I) else f"The bidder {said}.",
                                      "_only": [kind]})
    if got["verdict"] == MEETS:
        p = next((p for p in got["parts"] if p["verdict"] == MEETS and not p.get("formality")), None)
        return {**p, "evidence_of": got.get("evidence") or []} if p else None
    gap = single._looked_for(got) or next((p for p in got["parts"] if p["verdict"] in (PARTIAL, DNM) and not p.get("formality")), None)
    if not gap:
        return None
    return {**gap, "verdict": PARTIAL if gap["verdict"] == PARTIAL else UTV, "noncompliance_evidence_ids": [], "asked_words": said[:160], "evidence_of": got.get("evidence") or []}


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
    if getattr(ctx, "staff_rows", None):  # the lines around a job can run over to the next page
        staff_last.pages_beside(ctx, verdict, pages)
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


def _ask_winner(ctx: Ctx, crit: dict[str, Any], verdict: dict[str, Any], judge: Callable[[Ctx, dict[str, Any]], dict[str, Any]] | None = None, again: bool = True) -> dict[str, Any]:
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
    listed = " ".join([str(verdict.get("actions") or ""), *(str(p.get("part")) for p in verdict.get("parts") or [] if p.get("formality"))]).lower()
    enclosed += [str(w) for w in (got.get("enclose") or [] if isinstance(got, dict) else []) if str(w).lower() not in listed]
    if enclosed:
        verdict = {**verdict, "actions": list(dict.fromkeys([*(verdict.get("actions") or []), *(f"{checks.TO_ENCLOSE}{w}" for w in enclosed)]))}
    if error:
        verdict = single._hold(verdict, [], [], verdict.get("read_test"), undone=[f"whether the cited papers show every condition of the row ({error})"])
    elif words:
        found = {w: p for w in words if judge and (p := looked_for(ctx, crit, verdict, w, judge))}
        shown, gaps = [p for p in found.values() if p["verdict"] == MEETS], [p for p in found.values() if p["verdict"] != MEETS]
        extra = [e for p in found.values() for e in p.pop("evidence_of")]
        verdict = {**verdict, "evidence": [*(verdict.get("evidence") or []), *extra]}
        if shown and again and not gaps and len(found) == len(words):  # every open demand is met by a check of its own: asked once more with these results
            more = {**verdict, "parts": [*(verdict.get("parts") or []), *shown]}
            verdict = _ask_winner(ctx, crit, more, None, again=False)
            return {**verdict, "last_word": {**verdict["last_word"], "seconds": round(time.monotonic() - started, 1), "model_calls": (trace["model_calls"] or 0) + (verdict["last_word"]["model_calls"] or 0), "looked_for": list(found)}}
        verdict = single._hold({**verdict, "parts": [*(verdict.get("parts") or []), *shown]}, [w for w in words if w not in found or found[w]["verdict"] == MEETS], gaps, verdict.get("read_test"), confirmed=False, whys=whys)
        trace["looked_for"] = list(found)
    return {**verdict, "last_word": trace}
