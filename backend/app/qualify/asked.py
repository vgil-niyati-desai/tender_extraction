"""What a tender's own words tie the years and projects of a role to. The fields of a row say '10 years'; only the sentence says 'as Project Manager', 'in banking software' or
nothing more. Years of any work prove only the last. What is not known to ask nothing more is something more."""
from __future__ import annotations

import re
from typing import Any

_WORDS = {w: n for n, w in enumerate(("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "fifteen", "twenty"), 1)} | {"fifteen": 15, "twenty": 20}
_N = r"(?:\d+(?:\.\d+)?|" + "|".join(_WORDS) + r")"
YEARS = re.compile(rf"(?<![\w.])(?P<n>{_N})(?:\s*\(\s*(?P<m>{_N})\s*\))?(?:\s*(?:-|–|to)\s*{_N})?\s*\+?\s*(?:years?|yrs?)\b\.?", re.I)
PROJECTS = re.compile(rf"(?<![\w.])(?P<n>{_N})(?:\s*\(\s*{_N}\s*\))?\s*\+?\s+(?!(?:years?|yrs?)\b)(?:[\w/&-]+\s+){{0,5}}?(?:projects|project|implementations?|assignments?|roll-?outs?|life\s?cycles?)\b(?!\s+(?:manager|lead|leader|director|coordinator|engineer|head|management))", re.I)
_CUT = re.compile(r"[;\n]|\s\.\s|(?<=[a-z)])\.\s+|,|\s+and\s+|\s+with\s+|\s+who\s+|\s+having\s+|\bof\s+which\b|\bout\s+of\s+which\b|\bincluding\b", re.I)
_NOTHING_MORE = set("""year years yr yrs of experience experiences exp work working total overall minimum min at least atleast not less than more or above over professional having have has had with must should shall
be is are the a an possess possessing for each plus required require requires candidate person bidder propose proposed provide deploy who whose their his her its and to by on date bid in one two three
four five six seven eight nine ten eleven twelve fifteen twenty key personnel profile resource name named full time""".split())
_WINDOW = re.compile(r"\b(?:last|past|previous|preceding|recent)\s*$", re.I)


def number(word: str) -> float:
    return float(_WORDS.get(word.lower()) or word)


def _stems(text: str) -> set[str]:
    return {re.sub(r"(?:ment|er|ing|s)$", "", w) for w in re.findall(r"[a-z]+", text.lower())}


def _own_text(text: str, role: str, others: list[str]) -> str:
    """The sentences of a row that speak of this role: without those that name only another role of the row."""
    mine, rest = _stems(role), [_stems(o) for o in others if _stems(o) != _stems(role)]
    out = [s for s in re.split(r"(?<=[a-z)\]])[.;]\s+|\n", text) if mine <= _stems(s) or not any(o and o <= _stems(s) for o in rest)]
    return " . ".join(out)


def years(text: str, role: str, years_field: Any, others: list[str] = ()) -> dict[str, Any]:
    """{total: years of any work, in_role: years under this title, field: [{words, need}] for a person or the model to judge, unread: [words]}. ``years_field`` is the number the row
    gives apart from its words: when the words do not print it, it is held against the role itself, the strictest reading."""
    out: dict[str, Any] = {"total": 0.0, "in_role": 0.0, "field": [], "unread": []}
    text, printed = _own_text(text, role, list(others)), False
    title = _stems(role)
    for m in YEARS.finditer(text):
        n = number(m.group("m") or m.group("n"))
        start = [0, *(c.end() for c in _CUT.finditer(text, 0, m.start()))][-1]
        after = _CUT.search(text, m.end())
        clause = " ".join(text[start:after.start() if after else len(text)].split())
        if _WINDOW.search(text[:m.start()]):
            out["unread"].append(clause)
            continue
        printed = printed or n == years_field
        if re.search(r"\bpost[\s-]*(?:qualification|graduation|degree)|\bafter\s+(?:graduat|qualif|obtaining|passing)", clause, re.I):
            out["unread"].append(clause)
            continue
        tied = re.search(r"\b(?:as|in)\s+(?:an?\s+|the\s+)?(?P<w>[\w\s/-]+)", clause, re.I)
        if tied and (title <= _stems(tied.group("w")) and len(_stems(tied.group("w")) - title - {w for x in _NOTHING_MORE for w in _stems(x)}) == 0 or re.fullmatch(r"(?:same|this|that)?\s*(?:role|position|capacity|post)\b.*", tied.group("w").strip(), re.I)):
            out["in_role"] = max(out["in_role"], n)
            continue
        more = [w for w in re.findall(r"[a-z][\w'-]*", clause.lower()) if w not in _NOTHING_MORE and re.sub(r"(?:ment|er|ing|s)$", "", w) not in title]
        if more:
            out["field"].append({"words": clause, "need": n})
        else:
            out["total"] = max(out["total"], n)
    if years_field and not printed:
        out["in_role"] = max(out["in_role"], float(years_field))
    return out


def projects(text: str, role: str, others: list[str] = ()) -> list[str]:
    """The clauses that ask a number of projects of this role."""
    text = _own_text(text, role, list(others))
    out = []
    for m in PROJECTS.finditer(text):
        before = [c.end() for c in _CUT.finditer(text, 0, m.start())]
        after = re.search(r"[;,\n]|\s\.\s|(?<=[a-z)])\.\s+|\s+and\s+have\b", text[m.end():])
        out.append(" ".join(text[before[-1] if before else 0:m.end() + after.start() if after else len(text)].split()))
    return out
