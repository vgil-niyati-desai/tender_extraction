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
FOUND_NOTHING = "it found no row"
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


def gap_messages(gaps: list[dict]) -> list[tuple[str, bool]]:
    """[(one sentence, whether it can change what the bidder is told)], the same step once with its counts added up."""
    out: list[tuple[str, bool]] = []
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
            because = "found nothing there" if FOUND_NOTHING in g["why"] else f"gave no usable answer{reason}"
            out.append((f"MODEL STAND-IN: {asked} was done by the smaller model {stand_in}, because the main model {because}; "
                        "check this part against the tender", True))
        else:
            out.append((f"MODEL GAP: {asked} got no answer for {g['count']} item(s){reason}; {effect}", matters))
    return out


def say_gaps(rubric: dict, gaps: list[dict], issues: list[str]) -> list[str]:
    """The notes as warnings: in ``validation.warnings`` and the job's ``issues``, in the server log, and - when what the bidder is told
    can change - in the extraction warning on top of the rubric and its report."""
    said = gap_messages(gaps)
    meta, validation = rubric.setdefault("tender_meta", {}), rubric.setdefault("validation", {})
    for message, matters in said:
        logger.warning("rubric: %s", message)
        if message not in issues:
            issues.append(message)
        validation.setdefault("warnings", []).append({"check": "reading", "row": None, "severity": "warning", "message": message})
        if isinstance(validation.get("counts"), dict):
            validation["counts"]["warnings"] = int(validation["counts"].get("warnings") or 0) + 1
        before = str(meta.get("extraction_warning") or "")
        if matters and message not in before:
            meta["extraction_warning"] = f"{before}; {message}" if before else message
    return [m for m, _ in said]
