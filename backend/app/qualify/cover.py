"""The last check of a Meets: do the results cover EVERYTHING the condition asks? (fix round 1, 24 Dec 2026)

Of 49 wrong Meets of the rules 47 were demands no check had looked at ('and ISO 14001', 'in Bihar', 'from software development', 'without a break');
none was a figure or a date read wrongly. So this check does not read the papers again. The model gets the condition and the list of what was
checked, in plain words, and writes down every demand with the results that answer it. It does no sums and doubts no result.

Code trusts the list only so far: a covered demand names its result, every figure of the condition stands in some demand, and a check's own name
that merely repeats the condition is left out ('At least 300 employees on its payroll in Bihar' said nothing about Bihar).

Wording and code were fixed before the test half of the comparison (integration/round1/ROUND1.md); a change makes it another check than the one
that was measured."""
from __future__ import annotations

import re
from typing import Any

SYSTEM = (
    "A program has checked a bidder against ONE condition of an Indian public tender. You get the condition and the numbered RESULTS of the checks. The "
    "results are true. Every figure, date and sum in them was worked out by a program and is right: never recalculate, never doubt them, never ask for the "
    "paper behind them.\n"
    "Your only task: do the results cover EVERYTHING the condition asks of this bidder? A result can be true and still answer only a part of the "
    "condition, or a wider question than the condition asks.\n"
    "1. Go through the condition from its first word to its last and write down each separate demand, in the condition's own words, together with "
    "everything that narrows it: which business the money comes from, in which place, by whom or for whom, which kind or level, since when, without a "
    "break, until when, how many, and everything after 'and', 'with', 'having', 'including', 'of which'.\n"
    "2. For each demand give 'by', the numbers of the results that answer it, and 'covered':\n"
    "  'yes': the results answer exactly this demand, in the same or in other words, or with a stricter figure;\n"
    "  'wider': a result only answers a wider or a different question. The turnover of a company is not its turnover from one kind of work or one country; "
    "employees are not employees in one town or with one qualification; a registration is not a registration in another state or with another body; one "
    "certificate is not another one, nor one for another office; an office is not an office with a number of engineers; the age of a company is not years "
    "in one trade or one state; a certificate valid now is not one held without a break; a company is not a listed one; an authority to sign is not a "
    "notarised power of attorney; accounts of three years are not accounts of ten;\n"
    "  'no': no result deals with it;\n"
    "  'nothing asked': the words ask nothing that this bidder could fail: a paper that only serves as proof of a demand that is covered (its CA "
    "certificate, copy, balance sheet, letterhead; papers that are missing are reported elsewhere), who is addressed, 'required', 'essential', a heading, "
    "a reason, how something is counted, the last date of the bid as the day to look at, the form of a copy (signed, attested, uploaded), an example, a "
    "preference, a branch of a choice whose other branch is covered, or a rule for another kind of bidder (a consortium, an MSME, a foreign firm).\n"
    "3. Whose condition is it? If it must be met by somebody else than the bidder (a manufacturer, a collaborator, a parent company, a sub-contractor), "
    "results about the bidder do not cover it: 'no'.\n"
    "Reply with JSON {\"demands\":[{\"words\":\"...\",\"by\":[1],\"covered\":\"yes|wider|no|nothing asked\",\"why\":\"<at most 12 words, only when wider or no>\"}]}")

_FIGURE = re.compile(r"\d[\d,.]*\d|\d")
_REFERENCE = re.compile(r"\b(?:clause|section|sub-?section|annexure|form|table|para|sr\.?\s*no\.?|act,?|page)\s*[\d.()]+", re.I)
_ANSWERS = ("yes", "wider", "no", "nothing asked")


def _repeats(part: Any, condition: str) -> bool:
    """A part's name that only repeats the condition says nothing about what was looked at."""
    words = lambda t: re.findall(r"[a-z]{4,}", str(t).lower())  # noqa: E731
    name, asked = words(part), set(words(condition))
    return len(name) >= 4 and sum(w in asked for w in name) >= 0.7 * len(name) and not re.search(r"FY|>=|<=|ISO|CMMI|assumed", str(part))


def results(case: dict[str, Any]) -> list[str]:
    """What was checked and is met, in plain words, then the standing facts of the company."""
    out, enclosed = [], []
    for p in case["row"]["parts"]:
        text = " ".join(str(p.get("explanation")).split())[:600]
        if p.get("formality"):
            if re.search(r"bidder prepares|bank account|declaration|affidavit", f"{p.get('part')} {text}", re.I):
                enclosed.append(str(p.get("part"))[:80])
        elif p.get("verdict") == "Meets":
            out.append(text if _repeats(p.get("part"), case["condition"]) else f"{p.get('part')}: {text}")
    if enclosed:
        out.append("The bidder writes or encloses these himself, they are no question here: " + "; ".join(enclosed))
    return out + [f"The bidder: {x}" for x in case.get("standing") or []]


def question(case: dict[str, Any], listed: list[str]) -> str:
    return (f"CONDITION: {' '.join(case['condition'].split())[:6000]}\n\nLast day for bids: {case.get('bid_date') or 'not known'}\n\nRESULTS (all met):\n"
            + "\n".join(f"{n}. {x}" for n, x in enumerate(listed, 1)))


def _readable(answer: Any) -> bool:
    demands = answer.get("demands") if isinstance(answer, dict) else None
    return isinstance(demands, list) and bool(demands) and all(
        isinstance(x, dict) and str(x.get("words") or "").strip() and str(x.get("covered")).lower() in _ANSWERS for x in demands)


def uncovered(condition: str, demands: list[dict[str, Any]], count: int) -> list[tuple[str, str]]:
    """[(words, why)] of the demands no result answers, and the figures of the condition that stand in no demand."""
    out = []
    for x in demands:
        said = str(x["covered"]).lower()
        by = [int(b) for b in (x.get("by") if isinstance(x.get("by"), list) else []) if str(b).isdigit() and 1 <= int(b) <= count]
        if said in ("wider", "no") or said == "yes" and not by:
            out.append((" ".join(str(x["words"]).split()), str(x.get("why") or "no result is named for it")))
    bare = lambda t: {re.sub(r"[,.]", "", m) for m in _FIGURE.findall(str(t))}  # noqa: E731
    have = bare(" ".join(str(x["words"]) for x in demands))
    lost = [m for m in dict.fromkeys(_FIGURE.findall(_REFERENCE.sub("", condition))) if re.sub(r"[,.]", "", m) not in have]
    return out + ([(", ".join(lost[:6]), "this figure of the condition was not accounted for")] if lost else [])


def judge(case: dict[str, Any], llm: Any) -> dict[str, Any]:
    """{"stands", "not_shown", "why", "error", "model_calls"}. Fails closed: no answer or an unreadable one is an error, never a yes."""
    listed = results(case)
    answer = llm.json_call("cover", SYSTEM, question(case, listed), model=llm.judge_model, max_tokens=2500, section=case.get("id"))
    if not _readable(answer):
        return {"stands": False, "not_shown": [], "why": [], "error": "no answer" if answer is None else "unreadable answer", "model_calls": 1}
    left = uncovered(case["condition"], answer["demands"], len(listed))
    return {"stands": not left, "not_shown": [w for w, _ in left], "why": [y for _, y in left], "error": None, "model_calls": 1}


def winner(ctx: Any, case: dict[str, Any]) -> dict[str, Any]:
    """For stand.WINNER: with the model of the run and the standing facts of the company."""
    from .single import standing_facts

    return judge({**case, "standing": standing_facts(ctx)}, ctx.llm)
