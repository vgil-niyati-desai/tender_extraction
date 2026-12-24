"""A condition the tender states in two versions (its clause and a form, notice, corrigendum or reply to a query).

Nobody has to say which version is stricter (DECISIONS 11): the row is judged as it stands and once more as the other place states
it, and the lower answer is used. One exception: when one version is not met (Does Not Meet) and the other is met or partly met,
the row is Unable to Verify, because nobody knows which version is valid. Where the other version cannot be judged with certainty
the row is Unable to Verify too. Both versions and both answers are named, and the row is always put up for review.

The remark that two places differ comes from extraction (``ambiguities``). The fast model reads it and writes the condition as the
other place states it; code accepts only a text whose changed words all stand in the remark.
"""
from __future__ import annotations

import re
from typing import Any, Callable

from . import checks
from . import patterns as P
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


_NUMBER = re.compile(r"(?:(?:Rs\.?|INR|₹)\s*)?(\d+(?:\.\d+)?)\s*(?:\(\s*\w+\s*\)\s*)?((?:urban|co-?operative|state|district|central|similar|financial|consecutive|past|last)\s+)*"
                     r"(banks?|societies|clients?|customers?|projects?|years?|crores?|cr\b|lakhs?|branches|employees|UCBs?|months?|days?)", re.I)


def _numbers(text: str) -> dict[str, list[tuple[str, tuple[int, int]]]]:
    """{unit: [(figure, place)]} of the figures a text states with a unit ('20 banks', 'INR 2 Crores')."""
    out: dict[str, list] = {}
    for m in _NUMBER.finditer(text or ""):
        unit = re.sub(r"(?:ies|s)$", "", m.group(3).lower())
        unit = {"cr": "crore", "ucb": "bank", "societ": "bank"}.get(unit, unit)
        out.setdefault(unit, []).append((m.group(1), m.span(1)))
    return out


def by_figure(own: str, issue: str) -> str | None:
    """The other version when the two differ in ONE figure of the same unit ('3 banks' here, '20 banks' there): the condition with that
    figure put in. None when the remark gives no such pair or more than one."""
    from .experience import plain_numbers

    own, issue = plain_numbers(own), plain_numbers(issue)
    mine, theirs, found = _numbers(own), _numbers(issue), []
    for unit, figures in mine.items():
        values = {v for v, _ in figures}
        others = {v for v, _ in theirs.get(unit, [])}
        if len(values) == 1 and values <= others and len(others - values) == 1:
            found.append((figures[0], (others - values).pop()))
    if len(found) != 1:
        return None
    (_, (a, b)), new = found[0]
    return own[:a] + new + own[b:]


_ON_THAT_DAY = re.compile(r"(?:as\s+(?:of|on)\s+)?(?:the\s+)?(?:last\s+)?date\s+of\s+(?:the\s+)?(?:issue|publication|publishing|release|submission|bid\w*|opening)"
                          r"(?:\s+of\s+(?:this|the)\s+(?:RFP|tender|NIT|bid|EOI|document))?", re.I)


def by_date(own: str, issue: str) -> list[str]:
    """The versions of a condition when the two places differ only in a DATE ('date of issue': 27 May on the cover, 1 July in the
    clause): the condition judged on each of the two days. [] when the remark does not name exactly two days."""
    days = list(dict.fromkeys(d for m in P.DATE_TOKEN.finditer(issue or "") if (d := P._token_date(m))))
    if len(days) != 2:
        return []
    stated = [m for m in P.DATE_TOKEN.finditer(own or "") if P._token_date(m) in days]
    if len({P._token_date(m) for m in stated}) == 1:
        m, other = stated[0], next(d for d in days if d != P._token_date(stated[0]))
        return [f"{own[:m.start()]}{other:%d.%m.%Y}{own[m.end():]}"]
    m = _ON_THAT_DAY.search(own or "")
    return [f"{own[:m.start()]}as on {d:%d.%m.%Y}{own[m.end():]}" for d in sorted(days)] if m and not stated else []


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
        return by_figure(own, issue)  # nothing differs, or something was invented: only a single figure can still be put in
    return other


def _signature(verdict: dict[str, Any]) -> list[tuple]:
    return [(p.get("part"), p.get("verdict"), p.get("explanation")) for p in verdict.get("parts") or [] if not p.get("report")]


def stated_versions(crit: dict[str, Any]) -> list[tuple[str, str]]:
    """[(what differs, the other text)] of a row the reading merged from several places: the other places that state the same condition. A blank
    form or a sentence on another matter that was merged with it is no version of it."""
    own = " ".join(str(crit.get("requirement") or "").split())
    mine, out = checks._content(own), []
    for v in crit.get("variants") or []:
        text = " ".join(str(v.get("text") or v.get("quote") or "").split()) if isinstance(v, dict) else ""
        theirs = checks._content(text)
        cut = text.rstrip(" .\u2026")
        if len(cut) >= 60 and own.lower().startswith(cut.lower()):
            continue  # the beginning of this very text, cut off: no other version
        if text and theirs != mine and not re.search(r"_{3,}|-{4,}|\.{5,}", text) and len(mine & theirs) >= max(3, 0.6 * len(mine), 0.6 * len(theirs)):
            out.append((" ".join(str(v.get("difference") or "two places of the tender differ").split()), text))
    return list(dict.fromkeys(out))


def judge_versions(ctx: Ctx, crit: dict[str, Any], judge: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """``judge(crit)`` for a row with one version; for a row the tender states in two, the answer of the stricter one."""
    verdict = judge(crit)
    remarks = [] if crit.get("variants") else checks.linked_remarks(crit, ctx.ambiguities)
    issues = checks.ask_two_versions(ctx, crit, remarks) if ctx.llm.enabled else \
        checks.tender_contradictions(crit, ctx.ambiguities) if remarks else []
    stated = stated_versions(crit) if verdict.get("basis") != "declaration" else []
    if (not issues and not stated) or verdict.get("basis") == "declaration":
        for issue in issues:
            _say(verdict, f"WARNING: the tender states this condition in two versions: {issue[:420]}")
        return verdict
    plain = {k: v for k, v in crit.items() if k not in _FROM_TEXT}
    own = verdict["verdict"]
    todo = [(issue, None) for issue in issues] + stated
    while todo:
        issue, other = todo.pop(0)
        given = (issue, other) in stated
        dated = by_date(" ".join(str(crit.get("requirement") or "").split()), issue) if other is None else []
        if dated:  # the two places differ in a day only: judged on each of them
            todo = [(issue, x) for x in dated] + todo
            continue
        other = other or other_condition(ctx, crit, issue)
        second = judge({**plain, "requirement": other}) if other else None
        if second and not set(second.get("check_types") or []) & {"similar_experience", "compliance_experience"} and \
                _signature(second) == _signature(judge(plain)) and not by_date(" ".join(str(crit.get("requirement") or "").split()), issue):
            second = None  # the checks give the same parts for both texts: they did not see the difference
        head = f"WARNING: the tender states this condition in two versions: {issue[:420]}"
        if second is None and given:
            continue  # both texts are known and the checks decide them alike; the row names its versions (checks.carry_variants)
        if second is None:
            text = f"the other version ('{(other or 'not stated clearly in the remark')[:220]}') could not be judged with certainty"
            p = part("The other version of this condition", "other", UTV, text, decided_by="rule",
                     gaps=["the stricter version of the condition is not shown to be met"])
            verdict = blocked(verdict, p)
            _say(verdict, f"{head} This row's own version: {own}; {text}, so the row is not shown to be met")
            continue
        lower = second if ORDER[second["verdict"]] < ORDER[verdict["verdict"]] else verdict
        text = f"{head} This row's own version: {own}. The other version ('{other[:260]}'): {second['verdict']}. The lower answer is used"
        pair = {verdict["verdict"], second["verdict"]}
        if DNM in pair and pair & {MEETS, PARTIAL}:  # nobody knows which version is valid: no verdict against the bidder
            fails = (other if second["verdict"] == DNM else str(crit.get("requirement") or ""))[:260]
            told = f"if the version '{fails}' applies, the bidder does not qualify; which version is valid is not known"
            base = second if second["verdict"] == DNM else verdict
            verdict = blocked(verdict if base is second else {**second, "requirement": crit.get("requirement")},
                              part("The other version of this condition", "other", UTV, told, decided_by="rule",
                                   gaps=["the tender must say which version is valid"]))
            _say(verdict, f"{text.replace(' The lower answer is used', '')} {told[0].upper() + told[1:]}")
            continue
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
