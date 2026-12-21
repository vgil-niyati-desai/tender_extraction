"""Verdict policy, enforced in code (never only in a prompt).

* **Meets**: verified evidence covers every part of the requirement.
* **Partially Meets**: verified evidence covers some parts, or covers it with a caveat (wrong FY window, LoI but no
  completion certificate, award but not completion...).
* **Does Not Meet**: ONLY when verified evidence positively shows non-compliance (turnover below the threshold for the
  required years, certificate expired before the bid date, entity type not permitted). A part may only carry it when
  it names the verified evidence items that show the non-compliance.
* **Unable to Verify**: no or insufficient verified evidence. Missing evidence is never converted into Does Not Meet.
* **Declaration items** (non-blacklisting, bid validity, undertakings): Unable to Verify with ``basis: declaration``
  and the action "bidder self-declaration/affidavit required".
"""
from __future__ import annotations

from typing import Any

MEETS = "Meets"
PARTIAL = "Partially Meets"
DNM = "Does Not Meet"
UTV = "Unable to Verify"
VERDICTS = (MEETS, PARTIAL, DNM, UTV)
DECLARATION_ACTION = "bidder self-declaration/affidavit required"


def _verified_ids(evidence: list[dict[str, Any]]) -> set[str]:
    return {e["id"] for e in evidence if e.get("quote_verified")}


def enforce_part(part: dict[str, Any], evidence: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply the policy to one part of a requirement. Returns the (possibly corrected) part."""
    verified = _verified_ids(evidence)
    cited = [i for i in part.get("evidence_ids", []) if i in verified]
    dropped = [i for i in part.get("evidence_ids", []) if i not in verified]
    part["evidence_ids"] = cited
    if dropped:
        part.setdefault("policy_notes", []).append(f"unverified evidence ignored: {', '.join(dropped)}")
    verdict = part.get("verdict")
    if verdict not in VERDICTS:
        part.setdefault("policy_notes", []).append(f"unknown verdict {verdict!r} -> {UTV}")
        verdict = UTV
    if verdict == DNM:
        proof = [i for i in part.get("noncompliance_evidence_ids", []) if i in verified]
        if not proof:
            part.setdefault("policy_notes", []).append(
                "Does Not Meet needs verified evidence that shows non-compliance; none cited -> Unable to Verify")
            verdict = UTV
        part["noncompliance_evidence_ids"] = proof
    if verdict in (MEETS, PARTIAL) and not cited:
        part.setdefault("policy_notes", []).append(f"{verdict} without verified evidence -> {UTV}")
        verdict = UTV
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
    """high: decided by rules on pattern-read or structured evidence, no ID flags; low: evidence exists but could not
    be judged; medium: everything else (any LLM judgement, flags, or nothing found)."""
    if verdict == UTV:
        return "low" if any(p.get("evidence_ids") for p in parts) else "medium"
    cited = {i for p in parts for i in p.get("evidence_ids", [])}
    kinds = {e.get("extracted_by") for e in evidence if e["id"] in cited}
    if decided_by(parts) == "rule" and kinds <= {"pattern", "pms_record"} and not flags:
        return "high"
    return "medium"


def finalize(criterion: dict[str, Any], parts: list[dict[str, Any]], evidence: list[dict[str, Any]], *,
             basis: str | None = None, actions: list[str] | None = None, flags: list[str] | None = None,
             explanation: str = "") -> dict[str, Any]:
    flags = list(flags or [])
    actions = list(actions or [])
    parts = [enforce_part(dict(p), evidence) for p in parts]
    if basis == "declaration":
        verdict = UTV
        for p in parts:
            p["verdict"] = UTV
        if DECLARATION_ACTION not in actions:
            actions.insert(0, DECLARATION_ACTION)
    else:
        verdict = combine(parts)
        if basis is None:
            basis = "evidence" if any(p.get("evidence_ids") for p in parts) else "no_evidence"
    gaps = [g for p in parts for g in p.get("gaps", [])]
    fixable = [f for p in parts for f in p.get("fixable", [])]
    if not explanation:
        explanation = " ".join(f"[{p['part']}] {p['verdict']}: {p.get('explanation', '')}".strip() for p in parts)
    cited = {i for p in parts for i in p.get("evidence_ids", [])}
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
        "explanation": explanation,
        "parts": parts,
        "evidence": [e for e in evidence if e["id"] in cited or e.get("quote_verified")],
        "gaps": gaps,
        "fixable": fixable,
        "actions": actions,
        "flags": flags,
    }
