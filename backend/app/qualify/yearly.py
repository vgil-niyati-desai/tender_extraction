"""How a condition wants yearly figures counted (average, each year, total over the years, N of the last M years) and the verdict on them.
Used for turnover, net profit and net worth, so that 'cumulative Rs 150 crore in three years' is never tested year by year."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from .amounts import NUMBER_WORDS, Amount, Asked, number
from .periods import plain
from .policy import DNM, MEETS, PARTIAL, UTV
from .rules import turnover_verdict

_AVERAGE = re.compile(r"\b(?:average|avg|mean|MAAT|AATO?)\b", re.I)
_EACH = re.compile(r"\b(?:each|every|per\s+annum|per\s+year|p\.\s?a\.|year\s+on\s+year|yearly|all\s+the)\b", re.I)
_TOTAL = re.compile(r"\b(?:cumulative(?:ly)?|aggregat\w+|combined|(?:put|taken|added)\s+together|sum\s+(?:total\s+)?of|in\s+total|in\s+all(?=\s*(?:[.,;)]|$|should|shall|must|of\s+(?:Rs|INR|₹)))|totall?ing)\b", re.I)
_TOTAL_WEAK = re.compile(r"\btotal\b", re.I)
_ANNUAL = re.compile(r"\bannual\b", re.I)
_N_OF = re.compile(rf"(?:\b(?:at\s*-?\s*least|atleast|minimum(?:\s+of)?|min\.?|any|in|for|not\s+less\s+than)\s+){{1,3}}(?P<n>\d{{1,2}}|{NUMBER_WORDS})\s*(?:\(\s*\w+\s*\)\s*)?(?:(?:financial|fiscal)\s+)?(?:years?\s+)?"
                   r"(?:out\s+of|of|in|during|from|within)\s+(?:the\s+)?(?:immediately\s+)?(?:last|past|preceding|previous)?\s*(?P<m>\d{1,2}|" + NUMBER_WORDS + r")(?:\s+(?:[a-z]+\s+){0,3}?years\b|(?=\s*(?:[.,;)]|$)))", re.I)
_ANY_ONE = re.compile(r"\bany\s+(?:one|1|single|of\s+the)\b(?!\s+of\s+(?:the\s+following|these|them))[^.;]{0,25}?\b(?:years?|last|past|preceding|previous|FYs?)\b", re.I)


# a prohibition ('not below', 'no loss') covers every year; 'not less than X' is only a way to say 'at least X'
_NEVER = re.compile(r"\b(?:not|never|no)\b(?!\s+(?:be\s+)?(?:less|lower|lesser)\s+than)(?=[^.;]{0,60}?\b(?:below|under|fall\w*|drop\w*|loss(?:es)?|negative|erod\w*|incur\w*|declin\w*)\b)", re.I)
_AT_LEAST_NOT = re.compile(r"\bnot\s+(?:be\s+)?(?:less|lower|lesser)\s+than\b", re.I)


@dataclass(frozen=True)
class Mode:
    way: str            # 'average', 'each', 'total', 'some' (N of the years), 'open' (every year or any one of them), or not said: 'annual' (each year or an average), 'plain' (or a total)
    n: int = 0          # for 'some'

    @property
    def said(self) -> str:
        return {"average": "average", "each": "in each year", "total": "total over the years", "some": f"in at least {self.n} of the years", "annual": "per year", "plain": "per year", "open": "per year"}[self.way]


def mode_of(text: str | None) -> Mode:
    t = plain(text)
    m = _N_OF.search(t)
    if m:
        n, of = number(m.group("n")), number(m.group("m"))
        if n and of and n < of:
            return Mode("some", n)
    if _TOTAL.search(t):
        return Mode("total")
    if _AVERAGE.search(t):
        return Mode("average")
    if one := _ANY_ONE.search(t):
        before = re.split(r"[.;]\s+(?=[A-Z])", t[max(0, one.start() - 120):one.start()])[-1]
        single = re.match(r"any\s+(?:one|1|single)\b", one.group(0), re.I)
        if not single and _NEVER.search(before):
            return Mode("each")  # 'must not have been below Rs 30 crore at the end of any of the years': in every one of them
        if not single and _AT_LEAST_NOT.search(before):
            return Mode("open")  # 'not less than Rs 5 crore in any of the last three years': every year, or one is enough; the text does not say
        return Mode("some", 1)
    if _EACH.search(t):
        return Mode("each")
    if _TOTAL_WEAK.search(t) and not _ANNUAL.search(t):
        return Mode("total")
    return Mode("annual" if _ANNUAL.search(t) else "plain")


_SPLIT = re.compile(r"[,;]|\b(?:with|and|having|subject\s+to|provided)\b|\.\s", re.I)


def tests(text: str, ask: Asked) -> list[tuple[Amount, Mode]]:
    """Each amount with the way it is counted: 'Rs 25 crore in each of the last three years with an average of Rs 65 crore' gives two tests."""
    whole, spans = mode_of(text), sorted((a for a in ask.values if a.end), key=lambda a: a.start)
    if len(spans) < 2:
        both = len(spans) == 1 and _AVERAGE.search(text) and re.search(r"\bminimum\b[^.;]{0,40}\bin\s+each\b", text, re.I)
        return [(a, whole) for a in ask.values] + ([(spans[0], Mode("each"))] if both else [])
    out = []
    for i, a in enumerate(spans):
        left = text[spans[i - 1].end if i else 0:a.start]
        right = text[a.end:spans[i + 1].start if i + 1 < len(spans) else len(text)]
        if i and (cut := list(_SPLIT.finditer(left))):
            left = left[cut[0].start():]
        if i + 1 < len(spans) and (cut := _SPLIT.search(right)):
            right = right[:cut.start()]
        own = mode_of(left + " # " + right)
        out.append((a, whole if own.way in ("plain", "annual") else own))
    return out


def _lakh(v: float) -> str:
    return f"₹{v / 1e5:,.2f} lakh"


def one_test(window: list[str], need: Amount, mode: Mode, certs: list[dict[str, Any]]) -> dict[str, Any]:
    """The verdict on one amount. Same shape as rules.turnover_verdict, which finds the figures and does 'average', 'each' and 'one year'."""
    base = turnover_verdict(window, need.inr, mode.way == "average", certs, any_year=mode.way == "some" and mode.n == 1)
    values = {fy: v for fy, v in (base.get("values") or {}).items() if fy != "average"}
    if need.limit == "min" and values and (open_ := [fy for fy in window if fy not in values]):  # the years on file may decide it whatever the others show
        below, said = [fy for fy in window if values.get(fy, need.inr) < need.inr], ", ".join(f"{fy}: {_lakh(values[fy])}" for fy in window if fy in values)
        if mode.way == "each" and below:
            return {**base, "verdict": DNM, "explanation": f"FY {', '.join(below)} below {_lakh(need.inr)} ({said}); FY {', '.join(open_)} not evidenced", "noncompliance": list(base["evidence_ids"])}
        if mode.way == "average" and sum(values.values()) / len(window) >= need.inr:  # a turnover is never below zero
            return {**base, "verdict": MEETS, "explanation": f"the years shown ({said}) already bring the average of all {len(window)} years to {_lakh(need.inr)}; FY {', '.join(open_)} not evidenced"}
    if need.limit == "min" and mode.way in ("average", "each") or need.limit == "min" and mode.way == "some" and mode.n == 1 or not values:
        return base
    shown, missing = ", ".join(f"{fy}: {_lakh(values[fy])}" for fy in window if fy in values), [fy for fy in window if fy not in values]
    out = {**base, "noncompliance": []}
    sign, word = (1, ">=") if need.limit == "min" else (-1, "<=")

    def ok(v: float) -> bool:
        return sign * v >= sign * need.inr
    all_ids = list(base["evidence_ids"])
    if mode.way == "some":
        good, bad = [fy for fy in window if fy in values and ok(values[fy])], [fy for fy in window if fy in values and not ok(values[fy])]
        if len(good) >= mode.n:
            out.update(verdict=MEETS, explanation=f"{len(good)} of {len(window)} years {word} {_lakh(need.inr)}, {mode.n} needed ({shown})")
        elif len(window) - len(bad) < mode.n:
            out.update(verdict=DNM, explanation=f"at most {len(window) - len(bad)} of {len(window)} years can be {word} {_lakh(need.inr)}, {mode.n} needed ({shown})", noncompliance=all_ids)
        else:
            out.update(verdict=PARTIAL if good else UTV, explanation=f"{len(good)} of the {mode.n} years needed are {word} {_lakh(need.inr)} ({shown}); FY {', '.join(missing)} open")
        return out
    if mode.way == "open":
        good = [fy for fy in window if fy in values and ok(values[fy])]
        if len(good) == len(window):
            out.update(verdict=MEETS, explanation=f"every year {word} {_lakh(need.inr)} ({shown})")
        elif good or missing:
            out.update(verdict=UTV, explanation=f"the condition does not say whether one year is enough: {word} {_lakh(need.inr)} in FY {', '.join(good) or 'none'} ({shown})" + (f"; FY {', '.join(missing)} open" if missing else ""))
            out["ask"] = "ask the authority whether one of the years is enough"
        else:
            out.update(verdict=DNM, explanation=f"no year {word} {_lakh(need.inr)} ({shown})", noncompliance=all_ids)
        return out
    total = sum(values.values())
    if mode.way in ("plain", "annual") and need.limit == "min":
        # the text does not say 'each', 'average' or 'total': refused only when the figures fail in every reading
        avg = total / len(window)
        if base["verdict"] == DNM and not missing and (total if mode.way == "plain" else avg) >= need.inr:
            low = min(values, key=values.get)
            ways = [f"in each year: lowest {_lakh(values[low])} (FY {low}), {'reached' if values[low] >= need.inr else 'not reached'}", f"as an average: {_lakh(avg)}, {'reached' if avg >= need.inr else 'not reached'}"]
            if mode.way == "plain":
                ways.append(f"in total: {_lakh(total)}, reached")
            out.update(verdict=UTV, explanation=f"the condition does not say how {_lakh(need.inr)} is counted; {'; '.join(ways)} ({shown})")
            out["ask"] = "ask the authority how the turnover is counted"
            return out
        return base
    if mode.way in ("total", "average") or need.limit == "max" and mode.way in ("plain", "annual"):
        n = 1 if mode.way == "total" else len(window)
        figure, name = total / n, "total" if mode.way == "total" else "average"
        if missing:
            enough = mode.way == "total" and need.limit == "min" and total >= need.inr
            out.update(verdict=MEETS if enough else UTV, explanation=f"{name} of the years shown {_lakh(figure)} ({shown})" + (f" already reaches {_lakh(need.inr)}" if enough else f"; FY {', '.join(missing)} not evidenced"))
        elif ok(figure):
            out.update(verdict=MEETS, explanation=f"{name} {_lakh(figure)} {word} {_lakh(need.inr)} ({shown})")
        else:
            out.update(verdict=DNM, explanation=f"{name} {_lakh(figure)} is not {word} {_lakh(need.inr)} ({shown})", noncompliance=all_ids)
        return out
    bad = [fy for fy in window if fy in values and not ok(values[fy])]  # 'each', not more than
    out.update(verdict=DNM if bad else UTV if missing else MEETS, noncompliance=all_ids if bad else [],
               explanation=f"FY {', '.join(bad)} not {word} {_lakh(need.inr)} ({shown})" if bad else f"every year {word} {_lakh(need.inr)} ({shown})")
    return out


def verdict(text: str, window: list[str], ask: Asked, certs: list[dict[str, Any]]) -> dict[str, Any]:
    """All amounts of the condition together. Amounts counted in different ways must all hold; several amounts counted the same way (lots,
    zones, slabs) are one question that only the bid answers: met when the highest is met, refused when the lowest is not, else open."""
    done = [(a, m, one_test(window, a, m, certs)) for a, m in tests(text, ask)]
    if len(done) == 1:
        return {**done[0][2], "mode": done[0][1]}
    by_way: dict[tuple, list] = {}
    for a, m, r in done:
        by_way.setdefault((m, a.limit), []).append((a, r))
    groups = []
    for (m, _), items in by_way.items():
        got = {r["verdict"] for _, r in items}
        if len(got) == 1:
            groups.append((m, items[0][1] | {"explanation": items[0][1]["explanation"] if len(items) == 1 else "; ".join(r["explanation"] for _, r in items)}))
        else:
            what = "; ".join(f"{(a.lot + ': ') if a.lot else ''}{a.text}: {r['verdict']}" for a, r in items)
            groups.append((m, {**items[0][1], "verdict": UTV, "noncompliance": [], "explanation": f"the condition names several amounts and which one applies is open ({what}). {items[0][1]['explanation']}",
                               "ask": "say which lot, zone or bid size the bid is for"}))
    order = {DNM: 0, UTV: 1, PARTIAL: 2, MEETS: 3}
    worst = min(groups, key=lambda g: order[g[1]["verdict"]])
    ids = list(dict.fromkeys(i for _, r in groups for i in r["evidence_ids"]))
    return {**worst[1], "mode": worst[0], "evidence_ids": ids, "explanation": "; ".join(f"{m.said}: {r['explanation']}" for m, r in groups) if len(groups) > 1 else worst[1]["explanation"]}


def before_the_bid(certs: list[dict[str, Any]], bid: date | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(papers that existed on the bid date or carry no date, papers dated after it)."""
    late = [c for c in certs if bid and c.get("issued") and c["issued"] > bid]
    return [c for c in certs if c not in late], late
