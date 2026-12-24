"""How a condition wants yearly figures counted (average, each year, total over the years, N of the last M years) and the verdict on them.
Used for turnover, net profit and net worth, so that 'cumulative Rs 150 crore in three years' is never tested year by year."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from .amounts import NUMBER_WORDS, Amount, Asked, number
from .periods import FY, plain
from .policy import DNM, MEETS, PARTIAL, UTV
from .rules import turnover_verdict

_AVERAGE = re.compile(r"\b(?:average|avg|mean|MAAT|AATO?)\b", re.I)
_EACH = re.compile(r"\b(?:each|every|per\s+annum|per\s+year|p\.\s?a\.|year\s+on\s+year|yearly|all\s+the)\b", re.I)
_TOTAL = re.compile(r"\b(?:cumulative(?:ly)?|aggregat\w+|combined|(?:put|taken|added)\s+together|sum\s+(?:total\s+)?of|in\s+total|in\s+all(?=\s*(?:[.,;)]|$|should|shall|must|of\s+(?:Rs|INR|₹)))|totall?ing)\b", re.I)
_TOTAL_WEAK = re.compile(r"\btotal\b", re.I)
_ANNUAL = re.compile(r"\bannual\b", re.I)
_N_OF = re.compile(rf"(?:\b(?:at\s*-?\s*least|atleast|minimum(?:\s+of)?|min\.?|any|in|for|not\s+less\s+than)\s+){{1,3}}(?P<n>\d{{1,2}}|{NUMBER_WORDS})\s*(?:\(\s*\w+\s*\)\s*)?(?:(?:financial|fiscal)\s+)?(?:years?\s+)?"
                   r"(?:out\s+of|of|in|during|from|within)\s+(?:the\s+)?(?:immediately\s+)?(?:last|past|preceding|previous)?\s*(?P<m>\d{1,2}|" + NUMBER_WORDS + r")(?:\s+(?:[a-z]+\s+){0,3}?years\b|(?=\s*(?:[.,;)]|$)))", re.I)
_N_OF_THESE = re.compile(rf"\b(?:at\s*-?\s*least|atleast|minimum(?:\s+of)?|any|in)\s+(?P<n>\d{{1,2}}|{NUMBER_WORDS})\s+(?:out\s+)?of\s+(?:these|those|the\s+said)\s+(?:\w+\s+){{0,2}}years\b", re.I)
_ANY_ONE = re.compile(r"\bany\s+(?:one|1|single|of\s+the)\b(?!\s+of\s+(?:the\s+following|these(?!\s+(?:\w+\s+){0,2}years)|them))[^.;]{0,25}?\b(?:years?|last|past|preceding|previous|FYs?)\b", re.I)


# a prohibition ('not below', 'no loss') covers every year; 'not less than X' is only a way to say 'at least X'
_NEVER = re.compile(r"\b(?:not|never|no)\b(?!\s+(?:be\s+)?(?:less|lower|lesser)\s+than)(?=[^.;]{0,60}?\b(?:below|under|fall\w*|drop\w*|loss(?:es)?|negative|erod\w*|incur\w*|declin\w*)\b)", re.I)
_AT_LEAST_NOT = re.compile(r"\bnot\s+(?:be\s+)?(?:less|lower|lesser)\s+than\b", re.I)


@dataclass(frozen=True)
class Mode:
    way: str            # 'average', 'each', 'total', 'some' (N of the years), 'open' (every year or any one of them), or not said: 'annual' (each year or an average), 'plain' (or a total),
    #                     'latest' (the last of the years; only beside another amount), 'either' ("total net profit of X" without years: a sum of years, or only the word for the whole profit)
    n: int = 0          # for 'some'

    @property
    def said(self) -> str:
        return {"average": "average", "each": "in each year", "total": "total over the years", "some": f"in at least {self.n} of the years", "annual": "per year", "plain": "per year", "open": "per year", "either": "per year", "latest": "in the last of the years"}[self.way]


_SEVERAL = re.compile(rf"\b(?:\d{{1,2}}|{NUMBER_WORDS})\s+(?:\(\s*\w+\s*\)\s*)?(?:(?:consecutive|financial|fiscal|preceding|previous|last|completed|audited|immediate(?:ly)?)\s+)*(?:years|FYs)\b|\b(?:these|those|all\s+the)\s+years\b", re.I)


def several_years(text: str) -> bool:
    """Does the text name more than one year to add up?"""
    return any(not re.match(r"(?:1|one)\b", m.group(0), re.I) for m in _SEVERAL.finditer(text)) or len({m.group(0) for m in FY.finditer(text)}) > 1


def mode_of(text: str | None) -> Mode:
    t = plain(text)
    m = _N_OF.search(t)
    if m:
        n, of = number(m.group("n")), number(m.group("m"))
        if n and of and n < of:
            return Mode("some", n)
    if m := _N_OF_THESE.search(t):
        return Mode("some", number(m.group("n")) or 1)
    if (whole := _TOTAL.search(t)) and (several_years(t) or not re.match(r"aggregat|combined", whole.group(0), re.I)):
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
    if (whole or _TOTAL_WEAK.search(t)) and not _ANNUAL.search(t):
        return Mode("total" if several_years(t) else "either")
    return Mode("annual" if _ANNUAL.search(t) else "plain")


_OR = r"\bor\b(?!\s+(?:more|above|higher|greater|equal|better|over)\b)"
_SPLIT = re.compile(rf"[,;]|\b(?:with|and|having|subject\s+to|provided)\b|{_OR}|\.\s", re.I)


_POSITIVE = re.compile(r"\bpositive\b|\bprofit[\s-]*making\b|\bprofitable\b|\b(?:not|never|no|without)\b[^.;,]{0,40}?\b(?:negative|loss(?:es)?|eroded\s+completely)\b", re.I)


def _segment(text: str, start: int, end: int) -> tuple[int, int]:
    """The piece between two commas, 'and', 'with' ... in which these words stand."""
    left = [0, *(c.end() for c in _SPLIT.finditer(text) if c.end() <= start)]
    right = _SPLIT.search(text, end)
    return left[-1], right.start() if right else len(text)


_LATEST = re.compile(r"\b(?:last|latest|preceding|previous|current|most\s+recent)\s+(?:(?:completed|audited|financial|fiscal|accounting|immediate(?:ly)?|preceding)\s+)*(?:year|FY)\b(?!s)", re.I)
_NAMES_A_PERIOD = re.compile(r"\byears?\b|\bFYs?\b|\b20\d\d\b|\bas\s+(?:on|at|of)\b|\bend(?:ing|ed)\b|\bannum\b", re.I)
_LOT = re.compile(r"\b(?:lots?|zones?|packages?|categor(?:y|ies)|schedules?|groups?|slabs?|regions?)\b", re.I)


def _own_way(piece: str, whole: Mode) -> Mode:
    """How the amount in this piece of a condition is counted. It takes over the way of the whole text only when its piece says nothing of its own about
    time, or names a lot: 'an average of Rs 5 crore over the last three years and at least Rs 3 crore in the last financial year' is no second average."""
    own = mode_of(piece)
    if own.way not in ("plain", "annual", "either"):
        return own
    if own.way == "either" and several_years(plain(piece)):
        return Mode("total")
    if _LOT.search(piece) or not _NAMES_A_PERIOD.search(piece):
        return whole if own.way != "either" else own
    if _LATEST.search(piece) and not several_years(plain(piece)):
        return Mode("latest")
    return whole if whole.way in ("plain", "annual") else Mode("open")  # a period of its own that is not read: decided only when every year agrees


_BRANCH = re.compile(_OR, re.I)


def alike(text: str, done: list[tuple[Amount, Mode]]) -> list[int]:
    """One number per amount: amounts with the same number are one question that only the bid answers, lots or zones counted in the same way, or the
    branches of an 'or'. Such a question is met when all of them are met and refused when all of them fail; else it is open."""
    ids = list(range(len(done)))
    for i, (a, m) in enumerate(done):
        for k, (b, n) in enumerate(done[:i]):
            if (m, a.limit) == (n, b.limit) or a.end and b.end and k == i - 1 and _BRANCH.search(text[b.end:a.start]):
                ids = [ids[k] if x == ids[i] else x for x in ids]
    return ids


def tests(text: str, ask: Asked) -> list[tuple[Amount, Mode]]:
    """Each amount with the way it is counted: 'Rs 25 crore in each of the last three years with an average of Rs 65 crore' gives two tests."""
    whole, spans = mode_of(text), sorted((a for a in ask.values if a.end), key=lambda a: a.start)
    if len(spans) < 2:
        if spans:  # 'a total of X over the years and a positive net worth in each of them': the way of the amount is not that of its neighbour
            rest, shift = text, 0
            for m in _POSITIVE.finditer(text):
                x, y = _segment(text, m.start(), m.end())
                if not x <= spans[0].start < y:
                    rest, shift = rest[:x - shift] + " " + rest[y - shift:], shift + (y - x) - 1
            whole = mode_of(rest)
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
        out.append((a, _own_way(left + " # " + right, whole)))
    return out


def _lakh(v: float) -> str:
    return f"₹{v / 1e5:,.2f} lakh"


# ------------------------------------------------------------------ the same arithmetic behind every yearly figure


@dataclass(frozen=True)
class Demand:
    need: float         # rupees; 0.0: above zero
    mode: Mode
    most: bool = False  # not more than
    question: int = -1  # demands with the same number are one question (``alike``)


def demands(part_of_text: str, asked: Asked) -> list[Demand]:
    """Every amount with its own way of counting the years, and 'positive in each year' beside an amount as a demand of its own. ``asked`` is read
    from this very text (the clause that speaks of the figure)."""
    each = tests(part_of_text, asked)
    out = [Demand(a.inr, m, a.limit == "max", q) for (a, m), q in zip(each, alike(part_of_text, each))]
    if not asked.values:  # 'positive', or an amount nobody could read: above zero is then the least that must hold
        return [Demand(0.0, mode_of(part_of_text))]
    for m in _POSITIVE.finditer(part_of_text):
        x, y = _segment(part_of_text, m.start(), m.end())
        if any(x <= a.start < y for a in asked.values if a.end):
            continue  # 'a positive net worth of at least Rs 5 crore': the amount says more
        own = mode_of(part_of_text[x:y])
        out.append(Demand(0.0, own if own.way in ("each", "some", "open") else Mode("open")))  # not said in which years: decided only when all agree
    return list(dict.fromkeys(out))


def holds(d: Demand, values: dict[str, float], window: list[str]) -> str:
    """MEETS, DNM or UTV (open) for one demand on a figure that can sink again (net worth, profit, working capital)."""
    ok = (lambda v: v <= d.need) if d.most else (lambda v: v >= d.need if d.need else v > 0)
    known = [values[fy] for fy in window if fy in values]
    good, missing = sum(map(ok, known)), len(window) - len(known)
    low = len(known) - good
    if not known:
        return UTV
    if d.mode.way == "latest":
        return UTV if window[-1] not in values else MEETS if ok(values[window[-1]]) else DNM
    if d.mode.way in ("average", "total"):
        return UTV if missing else MEETS if ok(sum(known) / (len(window) if d.mode.way == "average" else 1)) else DNM
    if d.mode.way == "either":
        return MEETS if good == len(window) else DNM if not missing and low and not ok(sum(known)) else UTV
    if d.mode.way == "open":
        return MEETS if good == len(window) else DNM if low == len(window) else UTV
    need = d.mode.n if d.mode.way == "some" else len(window)
    return MEETS if good >= need else DNM if good + missing < need else UTV


def all_hold(wanted: list[Demand], values: dict[str, float], others: dict[str, list[float]], window: list[str]) -> str:
    """All demands together. ``others``: figures of other papers for the same year that contradict the one used. An answer stands only when it is the
    same with the lowest and with the highest of them."""
    got = set()
    for pick in (min, max):
        figures = {fy: pick([v, *others.get(fy, [])]) for fy, v in values.items()}
        by_question: dict[int, set[str]] = {}
        for i, d in enumerate(wanted):
            by_question.setdefault(d.question if d.question >= 0 else 1000 + i, set()).add(holds(d, figures, window))
        each = [next(iter(v)) if len(v) == 1 else UTV for v in by_question.values()]
        got.add(DNM if DNM in each else MEETS if all(e == MEETS for e in each) else UTV)
    return got.pop() if len(got) == 1 else UTV


def contradicts(a: float, b: float) -> bool:
    return abs(a - b) > max(1.0, 0.005 * max(abs(a), abs(b)))  # a figure rounded to lakhs or crores is no difference


def confirm(p: dict[str, Any], wanted: list[Demand], values: dict[str, float], others: dict[str, list[float]], window: list[str], may_refuse: bool) -> None:
    """The last look at a part that says Meets or Does Not Meet: it stands only when this arithmetic gives the same. It never raises an open part."""
    if p.get("verdict") not in (MEETS, DNM) or not values:
        return
    got = all_hold(wanted, values, others, window)
    if got == p["verdict"]:
        return
    lakh = lambda v: _lakh(v) if v else "zero"  # noqa: E731
    say = "; ".join(f"{'at most' if d.most else 'above' if not d.need else 'at least'} {lakh(d.need)} {'in total or per year' if d.mode.way == 'either' else d.mode.said}: {({MEETS: 'reached', DNM: 'not reached'}).get(holds(d, values, window), 'open')}" for d in wanted)
    for fy, more in sorted(others.items()):
        say += f"; FY {fy}: the papers on file disagree ({', '.join(_lakh(v) for v in dict.fromkeys([values[fy], *more]))})" if fy in values else ""
    if got == DNM and may_refuse:
        p.update(verdict=DNM, noncompliance_evidence_ids=list(p.get("evidence_ids") or []))
    else:
        p.update(verdict=UTV, noncompliance_evidence_ids=[], gaps=[*(p.get("gaps") or []), "whether every amount asked is reached"])
    p["explanation"] = f"{p['explanation']}; {say}"


def one_test(window: list[str], need: Amount, mode: Mode, certs: list[dict[str, Any]]) -> dict[str, Any]:
    """The verdict on one amount. Same shape as rules.turnover_verdict, which finds the figures and does 'average', 'each' and 'one year'."""
    if mode.way == "latest":
        return one_test(window[-1:], need, Mode("each"), certs)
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
    if mode.way == "either":
        mode = Mode("plain")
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
    by_way: dict[int, list] = {}
    for (a, m, r), q in zip(done, alike(text, [(a, m) for a, m, _ in done])):
        by_way.setdefault(q, []).append((a, r))
    ways = {q: m for (_, m, _), q in reversed(list(zip(done, alike(text, [(a, m) for a, m, _ in done]))))}
    groups = []
    for q, items in by_way.items():
        m = ways[q]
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
