"""A condition the tender states in two versions (its clause and a form, notice, corrigendum or reply to a query).

The stricter version governs until the tender's authority answers. Nobody has to say which one is stricter: the row is judged as
it stands and once more as the other place states it, and the lower answer is used. Where the other version cannot be judged with
certainty the row is Unable to Verify. Both versions are quoted, and the row is always put up for review.

The remark that two places differ comes from extraction (``ambiguities``). The fast model reads it and writes the condition as the
other place states it; code accepts only a text whose changed words all stand in the remark.
"""
from __future__ import annotations

import re
from typing import Any, Callable

from . import checks
from .context import Ctx, part
from .policy import DNM, MEETS, PARTIAL, UTV, blocked

ORDER = {DNM: 0, UTV: 1, PARTIAL: 2, MEETS: 3}
# fields read from the row's own text by extraction; the other version's text is judged without them
_FROM_TEXT = ("numeric_rule", "certifications", "personnel")
ASK_AUTHORITY = "ask the tender's authority in writing which version of this condition governs"
OTHER_SYSTEM = (
    "A tender states one condition in two places, differently. You get the condition as one place states it and a reader's remark about "
    "the difference. Write the condition as the OTHER place states it: copy the condition and change only what differs, using the "
    "words and figures of the remark. Add nothing the remark does not say. If the remark does not tell what the other place asks, "
    "answer null. Reply with JSON {\"other_condition\": \"...\"|null}.")


def other_condition(ctx: Ctx, crit: dict[str, Any], issue: str) -> str | None:
    """The row's condition as the other place states it, or None when it cannot be said with certainty."""
    if not ctx.llm.enabled:
        return None
    own = " ".join(str(crit.get("requirement") or "").split())
    got = ctx.llm.json_call("other_version", OTHER_SYSTEM, f"Condition: {own}\n\nRemark: {issue[:1200]}", max_tokens=200 + len(own) // 2,
                            section=crit.get("id"))
    other = " ".join(str((got or {}).get("other_condition") or "").split())
    changed = checks._content(other) - checks._content(own)
    lost = checks._content(own) - checks._content(other)
    if not other or not (changed or lost) or changed - checks._content(issue):
        return None  # nothing differs, or something was invented
    return other


def _signature(verdict: dict[str, Any]) -> list[tuple]:
    return [(p.get("part"), p.get("verdict"), p.get("explanation")) for p in verdict.get("parts") or [] if not p.get("report")]


def judge_versions(ctx: Ctx, crit: dict[str, Any], judge: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """``judge(crit)`` for a row with one version; for a row the tender states in two, the answer of the stricter one."""
    verdict = judge(crit)
    remarks = [] if crit.get("variants") else checks.linked_remarks(crit, ctx.ambiguities)
    issues = checks.ask_two_versions(ctx, crit, remarks) if ctx.llm.enabled else \
        checks.tender_contradictions(crit, ctx.ambiguities) if remarks else []
    if not issues or verdict.get("basis") == "declaration":
        for issue in issues:
            _say(verdict, f"WARNING: the tender states this condition in two versions: {issue[:420]}")
        return verdict
    plain = {k: v for k, v in crit.items() if k not in _FROM_TEXT}
    own = verdict["verdict"]
    for issue in issues:
        other = other_condition(ctx, crit, issue)
        second = judge({**plain, "requirement": other}) if other else None
        if second and not set(second.get("check_types") or []) & {"similar_experience", "compliance_experience"} and \
                _signature(second) == _signature(judge(plain)):
            second = None  # the checks give the same parts for both texts: they did not see the difference
        head = f"WARNING: the tender states this condition in two versions: {issue[:420]}"
        if second is None:
            text = f"the other version ('{(other or 'not stated clearly in the remark')[:220]}') could not be judged with certainty"
            p = part("The other version of this condition", "other", UTV, text, decided_by="rule",
                     gaps=["the stricter version of the condition is not shown to be met"])
            verdict = blocked(verdict, p)
            _say(verdict, f"{head} This row's own version: {own}; {text}, so the row is not shown to be met")
            continue
        lower = second if ORDER[second["verdict"]] < ORDER[verdict["verdict"]] else verdict
        text = f"{head} This row's own version: {own}. The other version ('{other[:260]}'): {second['verdict']}. The stricter one governs"
        if lower is second:
            verdict = {**second, "requirement": crit.get("requirement"), "judged_version": other}
        _say(verdict, text)
    return verdict


def _say(verdict: dict[str, Any], text: str) -> None:
    text = re.sub(r"\s+", " ", text)
    verdict["explanation"] = f"{text} | {verdict.get('explanation') or ''}"
    verdict["review_reasons"] = [text, *(verdict.get("review_reasons") or [])]
    verdict["needs_review"] = True
    if ASK_AUTHORITY not in (verdict.get("actions") or []):
        verdict["actions"] = [ASK_AUTHORITY, *(verdict.get("actions") or [])]
