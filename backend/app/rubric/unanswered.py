"""Questions the model never answered, and answers of the small model in place of the main one, said openly.

A step that gets no answer goes on with what it has. The rubric then looks complete and is not: conditions are missing, or a stage was
not checked. Every step notes such a question on its gateway (``note_gap``), after its own second try, so a question that was answered
in the end is no gap. The pipeline turns the notes into warnings (``say_gaps``): in the rubric, its report and the job log."""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# purpose: (what was asked, what it means for the rubric, whether it can change what the bidder is told)
_STEPS: dict[str, tuple[str, str, bool]] = {
    "rubric_extract": ("reading the {section}", "this part may be missing or incomplete", True),
    "rubric_harvest_classify": ("sorting the tender's clauses", "conditions may be missing", True),
    "rubric_harvest_second_look": ("looking again at clauses that may be conditions", "conditions may be listed as formalities", True),
    "rubric_harvest_extract": ("reading conditions from the clauses", "conditions may be missing or cut", True),
    "rubric_harvest_name": ("naming the formalities", "only their titles are affected", False),
    "rubric_harvest_verify": ("checking at which stage a condition applies", "conditions may be listed that apply later", True),
    "rubric_relate": ("comparing conditions with each other", "a condition may be listed twice", True),
    "rubric_other_gate": ("telling formalities from conditions", "formalities may be listed as conditions", True),
    "rubric_consolidate": ("comparing conditions with each other", "a condition may be listed twice", True),
    "rubric_fact_enrich": ("completing conditions from their page", "conditions may lack a detail", True),
    "rubric_file_roles": ("telling corrigenda from notices", "a corrigendum may not have been applied", True),
    "rubric_qa_rows": ("reading the replies to bidders' queries", "changes made by the replies may be missing", True),
    "rubric_marks_recheck": ("reading the marks again", "the marks may not add up", True),
    "rubric_second_opinion": ("the second opinion on uncertain values", "they were not checked a second time", False),
}
FOUND_NOTHING, TOO_LONG, LIMIT = "it found no row", "the text was too long for the main model", "the limit of questions was reached"
OLD_VALUES = "conditions, amounts and dates may be the old ones; do not rely on them before the corrigendum is read"
_SECTIONS = {"pq": "eligibility table", "tq": "technical criteria", "amendments": "corrigenda", "details": "tender details", "all": "tender"}


def note_gap(gw: Any, purpose: str, count: int = 1, section: str = "", why: str = "", stand_in: str = "") -> None:
    """``count`` questions (or clauses, rows, files) of a step stayed without an answer; with ``stand_in`` another model answered."""
    gaps = getattr(gw, "gaps", None)
    if gaps is not None and count > 0:
        gaps.append({"purpose": purpose, "count": count, "section": section, "why": why, "stand_in": stand_in})


def why_not(error: BaseException | None = None, finish_reason: str | None = None) -> str:
    code = getattr(error, "status_code", None)
    if error is not None and (code or getattr(error, "code", None)):
        return f"the model server failed ({'HTTP ' + str(code) if code else error.code})"  # type: ignore[attr-defined]
    return "the answer was cut off" if finish_reason == "length" else "the answer was not usable"


def gap_messages(gaps: list[dict]) -> list[tuple[str, bool, bool]]:
    """[(one sentence, whether it can change what the bidder is told, whether a corrigendum was not read)], the same step once with its
    counts added up."""
    out: list[tuple[str, bool, bool]] = []
    merged: dict[tuple[str, str, str], dict] = {}
    for g in gaps:
        key = (g["purpose"], g["section"], g["stand_in"])
        m = merged.setdefault(key, dict(g, count=0, why=[]))
        m["count"] += g["count"]
        if g["why"] and g["why"] not in m["why"]:
            m["why"].append(g["why"])
    for (purpose, section, stand_in), g in merged.items():
        asked, effect, matters = _STEPS.get(purpose, (purpose, "the rubric may be incomplete", True))
        asked = asked.format(section=_SECTIONS.get(section, section or "tender"))
        reason = f" ({'; '.join(g['why'])})" if g["why"] else ""
        if stand_in:
            because = TOO_LONG if TOO_LONG in g["why"] else "the main model found nothing there" if FOUND_NOTHING in g["why"] else f"the main model gave no usable answer{reason}"
            out.append((f"MODEL STAND-IN: {asked} was done by the smaller model {stand_in}, because {because}; "
                        "check this part against the tender", True, False))
        else:
            unread = purpose == "rubric_qa_rows" or section == "amendments"
            out.append((f"MODEL GAP: {asked} got no answer for {g['count']} item(s){reason}; {OLD_VALUES if unread else effect}", matters, unread))
    return out


def say_gaps(rubric: dict, gaps: list[dict], issues: list[str]) -> list[dict]:
    """The notes as warnings: in ``validation.warnings`` and the job's ``issues``, in the server log, and on top of the rubric
    (``flag_gaps``). Returned for ``extraction.unanswered``, so that a revalidation can say them again."""
    said = [{"message": m, "affects_conditions": matters, "corrigendum_unread": unread} for m, matters, unread in gap_messages(gaps)]
    validation = rubric.setdefault("validation", {})
    for x in said:
        logger.warning("rubric: %s", x["message"])
        if x["message"] not in issues:
            issues.append(x["message"])
        validation.setdefault("warnings", []).append({"check": "reading", "row": None, "severity": "warning", "message": x["message"]})
        if isinstance(validation.get("counts"), dict):
            validation["counts"]["warnings"] = int(validation["counts"].get("warnings") or 0) + 1
    flag_gaps(rubric, said)
    return said


def flag_gaps(rubric: dict, said: list[dict]) -> None:
    """What the bidder is told can change: the sentence goes into the extraction warning on top of the rubric and its report. While a
    corrigendum is unread the rubric is not complete: its values may be the old ones, and nobody downstream reads a warning."""
    meta, validation = rubric.setdefault("tender_meta", {}), rubric.setdefault("validation", {})
    for x in said:
        before = str(meta.get("extraction_warning") or "")
        if x["affects_conditions"] and x["message"] not in before:
            meta["extraction_warning"] = f"{before}; {x['message']}" if before else x["message"]
        if x["corrigendum_unread"]:
            validation["status"] = "incomplete"
            problem = str(validation.get("completeness_problem") or "")
            if x["message"] not in problem:
                validation["completeness_problem"] = f"{problem}; {x['message']}" if problem else x["message"]
