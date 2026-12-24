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

from .patterns import UDIN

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


_WORD = re.compile(r"[A-Za-z][A-Za-z'\u2019-]+|\d[\d.,/-]*")
# words that ask nothing when the model leaves them out: who is addressed, the form of a sentence, an amount repeated in words, a paper to hand in
_LIGHT = set("""a an the of in on to for and or by with as is are be been being was were shall should must will may can has have had having it its their his any all such that this these those which who whose from at under per into
    upon than then also only if not bidder bidders tenderer tenderers agency firm firms company vendor service provider applicant interested participation open eligible eligibility consortium partner partners member lead main required requirement
    essential mandatory necessary considered purpose arriving however time amended amendment amendments subsequent thereto till date support sr no sl serial number clause section point note rupees one two three four five six seven eight nine ten
    eleven twelve fifteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand lakh lakhs crore crores submit submitted submission provide provided furnish furnished enclose enclosed attach attached upload uploaded copy copies valid self-attested
    self attested certified certificate certificates certification certifications document documents documentary proof evidence technical bid bids tender along case following below above mentioned given shown i.e e.g ie eg etc viz posted achieved well so
    please respective relevant concerned competent authorities authority issued duly signed stamped clearly mentions legible letter letterhead format""".split())
_REASONED = re.compile(r"\b(?:cop(?:y|ies)|certificates?|certified|documents?|documentary|submit\w*|furnish\w*|enclos\w*|attach\w*|statement|filing|consortium|joint\s+venture|lead\s+(?:bidder|member)|partner|preferabl\w*|preference|if|in\s+case|"
                       r"^so\s+(?:that|as\s+to)|where(?:ver)?\s+applicable|considered|treated|for\s+example|MSMEs?|MSEs?|exempt\w*|last\s+date|date\s+of|note)\b", re.I)
_CHOICE = re.compile(r"\b(?:or|either|any\s+(?:one|two|three|four|\d)|one\s+of)\b|/", re.I)
_PURPOSE = re.compile(r"\bso\s+(?:that|as\s+to)\b[^.;,]*", re.I)  # what a condition is for, no demand
_COUNTED = re.compile(r"\bshall\s+be\s+(?:treated|considered|counted|taken)\b", re.I)


def _plain(word: str) -> str:
    return word.lower().replace("\u2019", "'").strip(".,/-'")


def _words(text: Any) -> list[str]:
    return [_plain(w) for w in _WORD.findall(str(text))]


def _light(word: str) -> bool:
    return len(word) < 3 or word[0].isdigit() or word in _LIGHT or all(w in _LIGHT for w in word.split("-"))


def _listed(condition: str) -> str:
    """The condition without the numbers of its own list ('1. PAN 2. GST'): they are no figures of a demand."""
    marks, want = [], 1
    for m in re.finditer(r"(?:^|(?<=[\s(:]))(\d)[.)]\s+(?=[A-Z(])", condition):
        if int(m.group(1)) == want:
            marks.append(m)
            want += 1
    if len(marks) > 1:
        for m in reversed(marks):
            condition = condition[:m.start()] + " " * (m.end() - m.start()) + condition[m.end():]
    return condition


def skipped(condition: str, demands: list[dict[str, Any]]) -> list[str]:
    """Pieces of the condition that stand in no demand although they say something: at least two words beyond the form of a sentence ('only bidders with
    their OWN OFFICE IN BIHAR'), or a name. A single filler word the model passed over ('posted', 'well') says nothing."""
    have, run, runs = {w for x in demands for w in _words(x["words"])}, [], []
    condition = _PURPOSE.sub(lambda m: " " * len(m.group(0)), condition)
    for m in _WORD.finditer(condition):
        if _plain(m.group(0)) in have:
            runs.append(run)
            run = []
        else:
            run.append(m)
    out = []
    for run in [*runs, run]:
        if not run:
            continue
        before, after = condition[:run[0].start()], condition[run[-1].end():]
        inside = condition[run[0].start():run[-1].end()]
        if not re.search(r"\b(?:and|with|having)\b|[.;]\s", inside, re.I) and (re.search(r"(?:/|\bor)\s*$", before, re.I) or re.match(r"\s*(?:/|or\b)", after, re.I) or re.search(r"^or\b|\bor$|/$", inside, re.I)):
            continue  # a branch of a choice whose other branch the model did take up
        if re.match(r"\s*:", after) and (not before.strip() or before.rstrip(" \t").endswith("\n")):
            continue  # a heading
        full = [m for m in run if not _light(_plain(m.group(0)))]
        name = [m for m in full if m.group(0)[0].isupper() and m.start() and not re.search(r"(?:[.;:\u2022]|\))\s*$", condition[:m.start()])]
        if len(full) >= 2 or name:
            text = " ".join(condition[run[0].start():run[-1].end()].split())
            around = condition[max(0, run[0].start() - 60):run[-1].end() + 60]
            if not _COUNTED.search(around):
                out.append(text)
    return out


def _idle(words: str, condition: str) -> bool:
    """Has code a reason, too, to believe that these words ask nothing? They are a paper to hand in, a branch of a choice, a rule for another kind of
    bidder, a way of counting; or they name no thing a check knows and no figure."""
    from .single import _TYPES

    if not re.search(r"\d", _REFERENCE.sub("", words)) and not any(re.search(rx, words, re.I) for _, rx in _TYPES) or _REASONED.search(words):
        return True
    at = " ".join(condition.split()).lower().find(" ".join(words.split()).lower())
    flat = " ".join(condition.split())
    return at < 0 or bool(_CHOICE.search(flat[max(0, at - 40):at + len(words) + 25])) or bool(re.search(r"\bany\s+(?:one|two|three|four|\d)\b", flat[:at], re.I))


def uncovered(condition: str, demands: list[dict[str, Any]], count: int) -> list[tuple[str, str, str]]:
    """[(words, why, what the model said)] of the demands no result answers, and what the model left out of the condition."""
    out = []
    for x in demands:
        said, words = str(x["covered"]).lower(), " ".join(str(x["words"]).split())
        by = [int(b) for b in (x.get("by") if isinstance(x.get("by"), list) else []) if str(b).isdigit() and 1 <= int(b) <= count]
        if said in ("wider", "no") or said == "yes" and not by:
            out.append((words, str(x.get("why") or "no result is named for it"), said))
        elif said == "nothing asked" and not _idle(words, condition):
            out.append((words, "said to ask nothing, but it names something that can be checked", "no"))
    bare = lambda t: {re.sub(r"[,.]", "", m) for m in _FIGURE.findall(str(t))}  # noqa: E731
    have = bare(" ".join(str(x["words"]) for x in demands))
    lost = [m for m in dict.fromkeys(_FIGURE.findall(_REFERENCE.sub("", _listed(condition)))) if re.sub(r"[,.]", "", m) not in have]
    out += [(", ".join(lost[:6]), "this figure of the condition was not accounted for", "left out")] if lost else []
    return out + [(w[:200], "this part of the condition was not accounted for", "left out") for w in skipped(condition, demands)]


# ---------------------------------------------------------------- what code settles after the answer

# a paper that is asked only as the proof of something: (words that name it, document types that are it)
_PROOFS = [
    (re.compile(r"chartered\s+accountant|\bCA\b|statutory\s+auditor|\bauditor'?s?\s+certificate|company\s+secretary", re.I), ("CA Certificate", "Financial Statement")),
    (re.compile(r"audited|balance\s+sheets?|annual\s+(?:accounts|reports?)|financial\s+statements?|profit\s*(?:and|&)\s*loss|\bP\s*&\s*L\b", re.I), ("Financial Statement",)),
    (re.compile(r"certificates?\s+of\s+incorporation|incorporation\s+certificate|memorandum|articles\s+of\s+association", re.I), ("Incorporation Certificate", "Memorandum of Association", "Articles of Association")),
    (re.compile(r"\bGST\b[^.;]{0,30}certificate|certificate[^.;]{0,30}\bGST\b", re.I), ("GST Registration Certificate",)),
    (re.compile(r"\bPAN\s+card|copy\s+of\s+(?:the\s+)?PAN\b", re.I), ("PAN Card",)),
]
_SPECIAL_FORM = re.compile(r"\b(?:notar\w+|stamp\s+paper|naming\s+this|specific\w*|prescribed|format|annexure)\b", re.I)
# 'with a summary on the company's letterhead': the bidder writes it himself; a declaration or a certificate on it is something else
_OWN_LETTER = re.compile(r"\b(?:compan(?:y|ies)|bidder|firm|agency)(?:['\u2019]s|s['\u2019])?\s+letter\s*-?\s*head\b|\bcover(?:ing)?\s+(?:page|letter)\b", re.I)
_NOT_JUST_A_LETTER = re.compile(r"\b(?:declar\w*|undertak\w*|affidavit|certif\w*|auditor|accountant|OEM|client|\d)", re.I)
_SAME_NAME = re.compile(r"\W*(?:the\s+)?names?\b[^.;]*\b(?:documents?|papers?|certificates?)\b[^.;]*\b(?:same|identical|match\w*|tally|linked)\b[^.;]*\W*", re.I)
_OPERATIONS_ONLY = re.compile(r"\W*(?:only\s+)?(?:the\s+)?(?:revenues?|turnover)\s+from\s+(?:business\s+|the\s+)?operations?\s*(?:\(?\s*(?:excluding|without|and\s+not)\s+(?:any\s+)?other\s+income\s*\)?)?\s*(?:shall|will|should|is|to)\s+be\s+"
                              r"(?:considered|counted|taken)\W*", re.I)
# asks for whatever else a law may require and names nothing: 'and other statutory registrations'
_NAMES_NOTHING = re.compile(r"\W*(?:(?:possess|have|hold|and|all|any|valid)\s+)*(?:the\s+)?other\s+(?:applicable\s+|relevant\s+|required\s+|necessary\s+)*(?:statutory\s+)?(?:registrations?|licen[cs]es?|approvals?|clearances?|compliances?)"
                            r"(?:\s+(?:as\s+)?(?:required|applicable)(?:\s+(?:by|under)\s+(?:the\s+)?law)?)?\W*", re.I)
# the accounts themselves and their years, nothing else: 'Audited balance sheet of last three FY 2023-24, 2022-23 is to be submitted', 'the schedules and other Financial Statements'
_ACCOUNTS_ONLY = re.compile(r"\W*(?:(?:the|of|and|&|for|is|are|to|be|submitted|furnished|enclosed|attached|submit|furnish|cop(?:y|ies)|also|other|its|all|annual|audited|financial|statements?|accounts?|reports?|schedules?|balance|sheets?|"
                            r"profit\s+(?:and|&)\s+loss|P\s*&\s*L|last|two|three|years?|FYs?|20\d\d\s*-\s*\d{2,4})\W+)*(?:schedules?|statements?|sheets?|accounts?|reports?|submitted|furnished|enclosed|attached|years?|20\d\d\s*-\s*\d{2,4})\W*", re.I)
_BARE_YEARS = re.compile(r"\W*(?:having\s+|(?:should|must)\s+have\s+)?(?:at\s+least\s+|minimum\s+(?:of\s+)?)?\d{1,2}\+?\s+years?['\u2019]?\s+(?:of\s+)?experience\W*", re.I)


# words a demand for a proof may hold besides the paper's own name; anything else is a demand of its own ('that the bidder is not a sick company')
_OF_A_PROOF = set("""a an the of from by to for in on with and or as is are be its their same shall should must will has have copy copies certificate certificates certified certifying certify document documents documentary udin bearing schedule schedules other supporting proof evidence submit
    submitted submission furnish furnished provide provided enclose enclosed attach attached upload uploaded produce produced duly signed sign seal stamp stamped issued bidder bidders tenderer company companies agency firm valid self attested self-attested
    authorised authorized signatory chartered accountant accountants ca statutory auditor auditors auditor's secretary practicing practising audited balance sheet sheets annual accounts account report reports financial statement statements profit loss
    incorporation registrar roc memorandum articles association moa aoa such gst registration pan card clearly mentions mentioning mention indicating showing stating value respective registration number numbers ca's last three two years year fy f.y along bid tender
    technical financial immediately preceding also same relevant support llp agreement""".split())


def _core_name(text: Any) -> str:
    """A company's name for a comparison: capitals only, without 'Private Limited' (it goes when the company goes public)."""
    return re.sub(r"[^A-Z]", "", re.sub(r"\b(?:PRIVATE|PVT|LIMITED|LTD|LLP)\b", " ", str(text or "").upper()))


def settled(words: str, case: dict[str, Any], said: str = "no") -> str | None:
    """Why an open demand holds nothing back: the paper that only proves a checked value is on file, or the words name nothing a paper could show.
    None: it stays open. The model's 'wider' is overruled only for the accounts themselves, whose years code counts; a demand that says anything beyond the
    paper's name and the checked thing is one of its own."""
    if _NAMES_NOTHING.fullmatch(words):
        return "names no further registration"
    parts = [p for p in case["row"]["parts"] if p.get("verdict") == "Meets"]
    told = " ".join(f"{p.get('part')} {p.get('explanation')}" for p in parts)
    if _BARE_YEARS.fullmatch(words) and "read as the company's age" in told:
        return "the check read it as the company's age and says so"
    cited = {str(e.get("paper")): str(e.get("type")) for e in case.get("evidence") or []}
    text = {name: " ".join((case.get("pages") or {}).get(name, {}).values()) for name in cited}
    if _SAME_NAME.fullmatch(words) and text and (name := _core_name((case.get("bidder") or {}).get("name"))) and all(name in _core_name(t) for t in text.values()):
        return "every paper named here carries the bidder's name"
    if _OPERATIONS_ONLY.fullmatch(words) and any(re.search(r"revenues?\s+from\s+operations?", t, re.I) for t in text.values()):
        return "the figures are revenue from operations"
    if said == "left out" or said == "wider" and not _ACCOUNTS_ONLY.fullmatch(words) or _SPECIAL_FORM.search(words):
        return None
    if _OWN_LETTER.search(words) and not _NOT_JUST_A_LETTER.search(words):
        return "the bidder writes it himself"
    named = [types for rx, types in _PROOFS if rx.search(words)]
    more = [w for w in _words(_REFERENCE.sub(" ", words)) if w not in _OF_A_PROOF and w.replace("'s", "") not in _OF_A_PROOF and w not in _words(told) and not re.fullmatch(r"\d+|20\d\d.*", w)]
    if not named or more:
        return None
    if re.search(r"\bUDIN\b", words) and not any(UDIN.search(text[n]) for n, kind in cited.items() if any(kind in types for types in named)):
        return None  # the number of the certificate is asked: only a cited paper that shows one
    on_file = {str(e.get("type")) for e in case.get("evidence") or []}
    listed = next((str(p.get("explanation")) for p in parts if p.get("part") == "Papers the row names"), "")
    years = set(re.findall(r"20\d\d\s*-\s*\d{2,4}", words))
    shown = {re.sub(r"\s", "", y)[:5] + re.sub(r"\s", "", y)[-2:] for y in re.findall(r"20\d\d\s*-\s*\d{2,4}", told)}
    if years and not {re.sub(r"\s", "", y)[:5] + re.sub(r"\s", "", y)[-2:] for y in years} <= shown or not years and re.search(r"\b(?:all|\d{1,2}|four|five|six|seven|eight|nine|ten)\b[^.;]{0,20}\byears?\b", words, re.I):
        return None
    if any(on_file & set(types) for types in named) or listed and any(rx.search(listed) for rx, types in _PROOFS if types in named):
        return "the paper is on file"
    return None


def judge(case: dict[str, Any], llm: Any) -> dict[str, Any]:
    """{"stands", "not_shown", "why", "error", "model_calls"}. Fails closed: no answer or an unreadable one is an error, never a yes."""
    listed = results(case)
    answer = llm.json_call("cover", SYSTEM, question(case, listed), model=llm.judge_model, max_tokens=2500, section=case.get("id"))
    if not _readable(answer):
        return {"stands": False, "not_shown": [], "why": [], "error": "no answer" if answer is None else "unreadable answer", "model_calls": 1}
    left = [(w, y) for w, y, said in uncovered(case["condition"], answer["demands"], len(listed)) if not settled(w, case, said)]
    return {"stands": not left, "not_shown": [w for w, _ in left], "why": [y for _, y in left], "error": None, "model_calls": 1}


def winner(ctx: Any, case: dict[str, Any]) -> dict[str, Any]:
    """For stand.WINNER: with the model of the run and the standing facts of the company."""
    from .single import standing_facts

    return judge({**case, "standing": standing_facts(ctx)}, ctx.llm)
