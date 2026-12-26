"""Verdict policy, enforced in code (never only in a prompt).

* **Meets**: verified evidence covers every part of the requirement.
* **Partially Meets**: verified evidence covers some parts and others were looked for and not found, or covers it with a
  caveat (wrong FY window, LoI but no completion certificate, award but not completion...). A part no check read is
  something else: the row is then Unable to Verify, with the unread words and what is proven.
* **Does Not Meet**: ONLY when verified evidence positively shows non-compliance (turnover below the threshold for the
  required years, certificate expired before the bid date, entity type not permitted). A part may only carry it when
  it names the verified evidence items that show the non-compliance.
* **Unable to Verify**: no or insufficient verified evidence. Missing evidence is never converted into Does Not Meet.
* **Declaration items** (non-blacklisting, bid validity, undertakings): Unable to Verify with ``basis: declaration``
  and the action "bidder self-declaration/affidavit required". A formality inside a substantive criterion (e.g. "or
  an undertaking to open an office", "not under insolvency") becomes an action and does not lower the verdict of
  the evidence parts.

Two guards keep a Meets honest:

* **Consistency**: a part's explanation, gaps and notes are generated from its verdict. If any of that text still
  says something is not proven / lacking / missing while the verdict is Meets, the part is forced to Partially Meets
  and flagged for review (``consistency: forced``).
* **Quote-backed inputs**: a Meets may not rest on unverified inputs (``unverified_inputs``) or only on PMS record
  fields. The one exception is the staff register for personnel counts, which is the system of record for staff.
* **Template check**: a Meets may not rest only on documents that look like unfilled templates (template.py); such a
  part is capped at Partially Meets with "get the signed copy of ...".

Only the evidence a verdict used is listed under ``evidence``; everything else read is in ``considered_not_used``
with a reason.
"""
from __future__ import annotations

import re
from typing import Any

from .template import doubt, flagged

MEETS = "Meets"
PARTIAL = "Partially Meets"
DNM = "Does Not Meet"
UTV = "Unable to Verify"
VERDICTS = (MEETS, PARTIAL, DNM, UTV)
DECLARATION_ACTION = "bidder self-declaration/affidavit required"
NEGATIVE = re.compile(r"\b(?:not proven|not shown|not demonstrated|not established|lacks?|lacking|no evidence|"
                      r"does not (?:show|prove|establish|demonstrate|cover)|insufficient|unverified|"
                      r"cannot be verified|missing|not (?:found|provided|available))\b", re.I)
RECORD_OK_TYPES = {"personnel"}


def _verified_ids(evidence: list[dict[str, Any]]) -> set[str]:
    return {e["id"] for e in evidence if e.get("quote_verified")}


def _note(part: dict[str, Any], text: str) -> None:
    part.setdefault("policy_notes", []).append(text)


def _review(part: dict[str, Any], text: str) -> None:
    part.setdefault("needs_review", [])
    if text not in part["needs_review"]:
        part["needs_review"].append(text)


def doubtful_deciding(part: dict[str, Any], cited: list[dict[str, Any]]) -> list[str]:
    """The scanned figures a Meets rests on that no second reading confirms: one the explanation itself uses, or any
    when every quoted paper has one. A figure beside the point, or one that another paper backs, is no matter."""
    quoted = [e for e in cited if e.get("extracted_by") != "pms_record"]
    unsure = [(e, v) for e in quoted for v in e.get("doubtful") or []]
    if not unsure:
        return []
    said = re.sub(r"[,\s]", "", str(part.get("explanation") or ""))
    alone = all(e.get("doubtful") for e in quoted)
    hits = [f"'{v['value']}' on {e.get('file_name')} p.{e.get('page')}"
            + (f" (another reading: '{v['other']}')" if v.get("other") else "") for e, v in unsure
            if alone or (len(re.sub(r"\D", "", str(v["value"]))) >= 4 and re.sub(r"[,\s]", "", str(v["value"])) in said)]
    return list(dict.fromkeys(hits))[:4]


def enforce_part(part: dict[str, Any], evidence: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply the policy to one part of a requirement. Returns the (possibly corrected) part."""
    by_id = {e["id"]: e for e in evidence}
    verified = _verified_ids(evidence)
    cited = [i for i in part.get("evidence_ids", []) if i in verified]
    dropped = [i for i in part.get("evidence_ids", []) if i not in verified]
    part["evidence_ids"] = cited
    part.setdefault("needs_review", [])
    if dropped:
        _note(part, f"unverified evidence ignored: {', '.join(dropped)}")
    verdict = part.get("verdict")
    if verdict not in VERDICTS:
        _note(part, f"unknown verdict {verdict!r} -> {UTV}")
        verdict = UTV
    if verdict == DNM:
        proof = [i for i in part.get("noncompliance_evidence_ids", []) if i in verified]
        if not proof:
            _note(part, "Does Not Meet needs verified evidence that shows non-compliance; none cited -> Unable to Verify")
            verdict = UTV
        part["noncompliance_evidence_ids"] = proof
    if verdict in (MEETS, PARTIAL) and not cited:
        _note(part, f"{verdict} without verified evidence -> {UTV}")
        verdict = UTV
    if verdict == MEETS:
        templ = [i for i in cited if flagged(by_id[i])]
        if templ and len(templ) < len(cited):  # other documents carry the Meets: the template is not cited under it
            cited = [i for i in cited if i not in templ]
            part["evidence_ids"] = cited
            files = sorted({f"{by_id[i].get('file_name')}, {doubt(by_id[i])}" for i in templ})
            _note(part, "shown as a warning, not as proof: " + "; ".join(files))
        if part.get("unverified_inputs"):
            verdict = PARTIAL
            _review(part, "Meets would rest on unverified inputs: " + "; ".join(part["unverified_inputs"]))
        elif cited and all(flagged(by_id[i]) for i in cited
                           if by_id[i].get("extracted_by") != "pms_record") and \
                any(by_id[i].get("extracted_by") != "pms_record" for i in cited):
            verdict = PARTIAL
            files = sorted({by_id[i].get("file_name") for i in cited if flagged(by_id[i])})
            _review(part, "Meets would rest only on " + "; ".join(sorted({f"{by_id[i].get('file_name')}, {doubt(by_id[i])}"
                                                                          for i in cited if flagged(by_id[i])})))
            part.setdefault("fixable", []).extend(f"get the signed copy of {f}" for f in files)
        elif unsure := doubtful_deciding(part, [by_id[i] for i in cited]):
            verdict = UTV
            _review(part, "read the page: " + "; ".join(unsure))
            part["explanation"] = "Not confirmed: " + "; ".join(unsure) + ". " + str(part.get("explanation") or "")
        elif part.get("check_type") not in RECORD_OK_TYPES and cited and \
                all(by_id[i].get("extracted_by") == "pms_record" for i in cited) and \
                not (part.get("check_type") == "staff_roles" and str(part.get("part")).endswith(": degree")
                     and all((by_id[i].get("values") or {}).get("recorded_degree") for i in cited)):  # DECISIONS 22: a degree on the staff record shows a degree, nothing else
            verdict = PARTIAL
            _review(part, "Meets would rest only on PMS record fields, not on a quoted document")
    if verdict == MEETS and part.get("assessments"):
        # whatever lowered a project after the verdict was worked out: a Meets needs a project that still fully counts
        def stands(a: dict[str, Any]) -> bool:
            ids = [i for i in a.get("evidence_ids") or [] if i in verified]
            return bool(ids) and not all(flagged(by_id[i]) for i in ids)
        left = {a.get("status") for a in part["assessments"] if stands(a)}
        if "match" not in left:
            verdict = PARTIAL if "close" in left else UTV
            _review(part, "no project that fully counts is left behind this verdict")
            part["explanation"] = f"No project fully counts any more -> {verdict}. " + str(part.get("explanation") or "")
    if verdict == MEETS:
        text = " ".join([str(part.get("explanation") or "")] + [str(x) for x in part.get("gaps") or []]
                        + [str(x) for x in part.get("notes") or []])
        m = NEGATIVE.search(text)
        if m:
            verdict = PARTIAL
            part["consistency"] = "forced"
            part["explanation"] = f"Forced to {PARTIAL}: the text says '{m.group(0)}' about this part. " + \
                str(part.get("explanation") or "")
            _review(part, f"verdict text contradicted Meets ('{m.group(0)}')")
    part.setdefault("consistency", "ok")
    part["verdict"] = verdict
    return part


def combine(parts: list[dict[str, Any]]) -> str:
    verdicts = [p["verdict"] for p in parts]
    if not verdicts:
        return UTV
    if DNM in verdicts:
        return DNM
    if all(v == MEETS for v in verdicts):
        return MEETS
    if any(v in (MEETS, PARTIAL) for v in verdicts):
        return PARTIAL
    return UTV


def blocked(verdict: dict[str, Any], p: dict[str, Any]) -> dict[str, Any]:
    """A finished verdict with one more part that decides the row: Unable to Verify, unless it is already Does Not Meet."""
    p = {**p, "blocks": True}
    return {**verdict, "parts": [*(verdict.get("parts") or []), p], "gaps": [*(verdict.get("gaps") or []), *(p.get("gaps") or [])],
            "verdict": verdict["verdict"] if verdict["verdict"] == DNM else UTV,
            "confidence": verdict.get("confidence") if verdict["verdict"] == DNM else "low"}


def decided_by(parts: list[dict[str, Any]]) -> str:
    kinds = {p.get("decided_by") for p in parts if p.get("decided_by") in ("rule", "llm", "rule+llm")}
    if not kinds:
        return "none"
    if kinds == {"rule"}:
        return "rule"
    if kinds == {"llm"}:
        return "llm"
    return "rule+llm"


def confidence(verdict: str, parts: list[dict[str, Any]], evidence: list[dict[str, Any]], flags: list[str]) -> str:
    """high: decided by rules on pattern-read or structured evidence, no ID flags or review items; low: evidence
    exists but could not be judged; medium: everything else (any LLM judgement, flags, or nothing found)."""
    if verdict == UTV:
        return "low" if any(p.get("evidence_ids") for p in parts) else "medium"
    cited = {i for p in parts for i in p.get("evidence_ids", [])}
    kinds = {e.get("extracted_by") for e in evidence if e["id"] in cited}
    if decided_by(parts) == "rule" and kinds <= {"pattern", "pms_record"} and not flags and \
            not any(p.get("needs_review") for p in parts):
        return "high"
    return "medium"


def _each(parts: list[dict[str, Any]]) -> str:
    return " ".join(f"[{p['part']}] {p['verdict']}: {p.get('explanation', '')}".strip() for p in parts)


def finalize(criterion: dict[str, Any], parts: list[dict[str, Any]], evidence: list[dict[str, Any]], *,
             basis: str | None = None, actions: list[str] | None = None, flags: list[str] | None = None,
             explanation: str = "", not_used: dict[str, str] | None = None) -> dict[str, Any]:
    flags = list(flags or [])
    actions = list(actions or [])
    # a report of the papers a row names is no judgement: shown as written, it changes neither verdict nor basis
    parts = [{"needs_review": [], "consistency": "ok", **p} if p.get("report") else enforce_part(dict(p), evidence)
             for p in parts]
    # a formality inside a substantive criterion (an undertaking it accepts, a declaration it adds) is an action for
    # the bidder, never an evidence failure: it does not lower the verdict of the evidence parts
    for p in parts:
        for a in p.get("actions") or []:
            if a not in actions:
                actions.append(a)
    substantive = [p for p in parts if not p.get("formality")]
    not_checked: list[str] = []
    if basis != "declaration" and parts and not substantive:
        basis = "declaration"
    if basis == "declaration":
        verdict = UTV
        for p in parts:
            p["verdict"] = UTV
        # a part whose own action is the thing to submit (a client list to attach) needs no affidavit on top
        if DECLARATION_ACTION not in actions and not any(p.get("own_action_only") for p in parts):
            actions.insert(0, DECLARATION_ACTION)
    else:
        verdict = combine(substantive)
        if verdict != DNM and any(p.get("blocks") for p in substantive):
            verdict = UTV  # an open point that decides the whole row (another company's product, a stricter version)
        unchecked = [p["unchecked_condition"] for p in parts if p.get("unchecked_condition")]
        looked = [p for p in substantive if not (p.get("unchecked_condition") and p["verdict"] == UTV)]
        if unchecked and looked and combine(looked) == MEETS and verdict != DNM:  # proven parts stay Meets; a part nobody read leaves the row open
            verdict, not_checked = UTV, [str(u)[:160] for u in unchecked]
            flags = flags + [f"Unable to Verify: a stated condition is not checked ({unchecked[0][:100]})"]
        if basis is None:
            basis = "evidence" if any(p.get("evidence_ids") for p in parts if not p.get("report")) else "no_evidence"
    gaps = [g for p in parts for g in p.get("gaps", [])]
    if not_checked and not explanation:
        shown = [str(p.get("part"))[:80] for p in substantive if p["verdict"] == MEETS]
        explanation = "Not checked: " + "; ".join(f"'{w}'" for w in not_checked) + ". Proven: " + "; ".join(shown[:4]) + ".\n" + _each(parts)
    fixable = [f for p in parts for f in p.get("fixable", [])]
    explanation = explanation or _each(parts)
    cited = {i for p in parts for i in p.get("evidence_ids", [])} | \
        {i for p in parts for i in p.get("noncompliance_evidence_ids", [])}
    reasons = not_used or {}
    used = [e for e in evidence if e["id"] in cited]
    considered = [{**e, "reason": reasons.get(e["id"]) or "verified, but not needed for the verdict"}
                  for e in evidence if e["id"] not in cited]
    review = [r for p in parts for r in p.get("needs_review") or []]
    return {
        "id": criterion["id"],
        "title": criterion.get("title"),
        "requirement": criterion.get("requirement"),
        "evidence_required": criterion.get("evidence_required"),
        "rfp_page": criterion.get("rfp_page"),
        "category": criterion.get("category"),
        "check_types": criterion.get("check_types", []),
        "verdict": verdict,
        "basis": basis,
        "decided_by": "rule" if basis == "declaration" else decided_by(parts),
        "confidence": "high" if basis == "declaration" else confidence(verdict, parts, evidence, flags),
        "needs_review": bool(review or not_checked),
        "review_reasons": review,
        "explanation": explanation,
        "parts": parts,
        "evidence": used,
        "considered_not_used": considered,
        "gaps": gaps,
        "fixable": fixable,
        "actions": actions,
        "flags": flags,
        **({"not_checked": not_checked} if not_checked else {}),
    }
