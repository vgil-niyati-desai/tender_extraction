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

from . import amounts, operating_revenue
from .enclosed import OWN_PAPER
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
# words that ask nothing when the model leaves them out: who is addressed, the form of a sentence, a paper to hand in. Every one is here by name; a word that
# restricts (not, only, without, a party, a number) is none of them
_LIGHT = set("""a an the of in on to for and or by with as is are be been being was were shall should must will may can has have had having it its their his any all such that this these those which who whose from at under
    per into upon than then also bidder bidders tenderer tenderers agency firm firms company vendor service provider applicant interested participation open eligible eligibility main required requirement
    essential mandatory necessary considered purpose arriving however time amended amendment amendments subsequent thereto till date support sr no sl serial number clause section point note rupees submit
    submitted submission provide provided furnish furnished enclose enclosed attach attached upload uploaded copy copies valid self-attested self attested certified certificate certificates certification
    certifications document documents documentary proof evidence technical bid bids tender along case following below above mentioned given shown i.e e.g ie eg etc viz posted achieved well so please respective
    relevant concerned competent authorities authority issued duly signed stamped clearly mentions legible letter letterhead format each certifying body validity period proceedings supporting details""".split())
_LIMITS = re.compile(r"\b(?:not|no|never|only|without|except|excluding|consortium|partners?|members?|solely|exclusively)\b", re.I)
_NUMBER_WORD = re.compile(rf"(?:{amounts.NUMBER_WORDS})", re.I)
_IN_WORDS = re.compile(r"(?:\b(?:rupees|crores?|lakhs?|lacs?|thousand|hundred|paise)\b)", re.I)
# a rule for another kind of bidder: 'if' alone is not enough, 'If the bidder has no office in Bihar, it must open one' is about this one
_ANOTHER_KIND = r"(?:consorti\w+|joint\s+ventures?|\bJVs?\b|MSMEs?|\bMSEs?\b|start-?ups?|foreign|manufacturers?|dealers?|distributors?)"
_FOR_OTHERS = re.compile(rf"\W*(?:note\W+)?(?:(?:if\s+(?:any|applicable)|where(?:ver)?\s+applicable|for\s+example|preferabl[ey]|e\.g\.?)\b|(?:if|in\s+case(?:\s+of)?|where)\b(?:(?!\b(?:not|no|non|other\s+than|except\w*|without|neither|nor)\b)[^,.;]){{0,60}}?{_ANOTHER_KIND}\b(?![^,.;]{{0,40}}\b(?:not|no|cannot|never|nor|without)\b)|for\s+(?:the\s+)?{_ANOTHER_KIND})", re.I)
# the form of a sentence: 'Participation is open only to', 'The bidder / consortium partner must', 'subject to Clause 2.2', 'all subsidiaries shall be treated as one entity'
_FORM = re.compile(r"\bparticipation\s+is\s+open\s+(?:only\s+)?to\b|(?<=bidder)\s*(?:/|or)\s*(?:the\s+)?(?:lead\s+)?consortium\s+(?:partner|member)\b|\bsubject\s+to\s+(?:clause|section)\s+[\d.]+|"
                   r"\ball\s+(?:\w+[\s/,]+){1,8}(?:shall|will)\s+be\s+(?:treated|considered)\s+as\s+(?:one|a\s+single)\s+entity\b", re.I)
_OF_CONSORTIUM = re.compile(r"\W*(?:and\s+)?(?:the\s+|each\s+|every\s+|other\s+)?consortium\s+(?:partner|member)s?\s*,?\s*if\s+any\b", re.I)  # this bidder bids alone
_CONTRACT_DUTY = re.compile(r"\b(?:will|shall)\s+be\s+responsible\s+for\b", re.I)  # after the award; no condition for bidding
_AT_THE_BID = re.compile(r"\b(?:at\s+the\s+time\s+of|on\s+the\s+(?:last\s+)?(?:date|day)\s+of|before|prior\s+to)\s+(?:the\s+)?(?:bid\w*|tender|submi\w+)|\balready\b|\bon\s+(?:its|their|the)\s+(?:pay)?rolls?\b|\bhaving\b|\bas\s+on\b", re.I)
_AVERAGED = re.compile(r"\b(?:shall|will|would)\s+(?:also\s+)?be\s+(?:considered|counted|taken)\s+(?:for|in)\s+(?:working\s+out|calculating|computing|arriving\s+at|determining)\s+(?:the\s+)?average\W*$", re.I)
# the papers and names of a legal form the bidder does not have; the entity check has compared the forms the condition allows
_ENTITY_PART = "Legal entity registered in India"
_FORM_WORDS = set("""partnership partnerships proprietary proprietorship proprietor sole llp deed firm firms registrar registered registration act indian limited liability society societies trust entity legal either incorporation incorporated under self-certified
    signatory authorized authorised articles association associations memorandum moa aoa if any roc company companies self support gazette""".split())
# what somebody else gains from it: 'so that the Board can reach its staff'
_PURPOSE = re.compile(r"\W*so\s+(?:that|as)\s+(?:the\s+)?(?!bidder|firm|company|agency|vendor|it\b|they\b)[A-Za-z]+(?:\s+[A-Za-z]+)?\s+(?:can|may|could|is\s+able)\b[^\d]*", re.I)


_NEVER_KNOWN = {"not", "no", "never", "only", "without", "except", "excluding"}  # said once about one thing, they say nothing about another


def _told(case: dict[str, Any]) -> str:
    """What the checks have shown, in their own words."""
    return " ".join(f"{p.get('part')} {p.get('explanation')}" for p in case["row"]["parts"] if p.get("verdict") == "Meets")


def _shown(case: dict[str, Any]) -> str:
    """What the checks have shown and what the row lists as written or enclosed by the bidder himself."""
    return _told(case) + ". " + ". ".join(_enclosed(case))


def _enclosed(case: dict[str, Any]) -> list[str]:
    return [str(p.get("part"))[:80] for p in case["row"]["parts"] if p.get("formality") and re.search(r"bidder prepares|bank account|declaration|affidavit", f"{p.get('part')} {p.get('explanation')}", re.I)]


def _plain(word: str) -> str:
    return word.lower().replace("\u2019", "'").strip(".,/-'")


def _words(text: Any) -> list[str]:
    return [_plain(w) for w in _WORD.findall(str(text))]


def _light(word: str) -> bool:
    word = word.removesuffix("'s")
    return word != "no" and len(word) < 3 or word[0].isdigit() or word in _LIGHT or all(w in _LIGHT for w in word.split("-"))


def _pairs(text: str) -> set[tuple[str, str]]:
    words = _words(text)
    return set(zip(words, words[1:]))


def _known(m: re.Match, text: str, words: set[str], pairs: set[tuple[str, str]]) -> bool:
    """Is this word of ``text`` among ``words``? 'not', 'only' and their like only together with the word behind them: a 'not' said about one thing says
    nothing about another."""
    w = _plain(m.group(0))
    if w not in _NEVER_KNOWN:
        return w in words
    behind = _WORD.search(text, m.end())
    return bool(behind) and (w, _plain(behind.group(0))) in pairs


def _content(text: str, known: str = "") -> list[str]:
    """The words of ``text`` that say something: not light, not in ``known``; a number in words counts, except in an amount written out ('Rupees Fifty Crore
    only') or beside its own figure ('three (3)')."""
    out, amount, words, pairs = [], bool(_IN_WORDS.search(text)), set(_words(known)), _pairs(known)
    for m in _WORD.finditer(text):
        w = _plain(m.group(0))
        if not w or _known(m, text, words, pairs):
            continue
        parts = w.split("-")
        if all(_NUMBER_WORD.fullmatch(x) or _IN_WORDS.fullmatch(x) for x in parts):
            if amount or re.match(r"\s*\(\s*\d", text[m.end():]):
                continue
        elif w == "only" and re.search(r"(?:rupees|crores?|lakhs?|lacs?|thousand|hundred|paise)\W*$", text[:m.start()], re.I) or _light(w):
            continue
        out.append(w)
    return out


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
    """Pieces of the condition that stand in no demand although they say something. ONE word beyond the form of a sentence is enough ('from SOFTWARE',
    'and NOT be blacklisted', 'for FIVE years')."""
    have, pairs, run, runs = {w for x in demands for w in _words(x["words"])}, {t for x in demands for t in _pairs(x["words"])}, [], []
    condition = _FORM.sub(lambda m: re.sub(r"\w", " ", m.group(0)), re.sub(r"(?<=[a-z])- (?=[a-z])", "", condition))
    for m in _WORD.finditer(condition):
        if _known(m, condition, have, pairs):
            runs.append(run)
            run = []
        else:
            run.append(m)
    out = []
    for run in [*runs, run]:
        if not run:
            continue
        a, b = run[0].start(), run[-1].end()
        before, after, inside = condition[:a], condition[b:], condition[a:b]
        joined = re.search(r"\b(?:and|with|having)\b|[.;]\s", inside, re.I) or _LIMITS.search(inside)
        if not joined and (re.search(r"(?:/|\bor)\s*$", before, re.I) or re.match(r"\s*(?:/|or\b)", after, re.I) or re.search(r"^or\b|\bor$|/$", inside, re.I)):
            continue  # a branch of a choice whose other branch the model did take up
        if re.match(r"\s*:", after) and (not before.strip() or before.rstrip(" \t").endswith("\n")):
            continue  # a heading
        if _content(condition[max(0, a - 12):a] * bool(_IN_WORDS.search(before[-12:])) + inside + (after[:6] if re.match(r"\s*\(\s*\d", after) else "")):
            out.append(" ".join(inside.split()))
    return out


_HANDED = re.compile(r"\b(?:cop(?:y|ies)|submit\w*|furnish\w*|enclos\w*|attach\w*|upload\w*|provid\w*)\b", re.I)


# a list of papers that stands for the other branch: 'Or income tax filing certificates and CA certificate Form 26 AS to be submitted'
_PAPERS_ONLY = re.compile(r"(?:(?:the|a|of|CA|income|tax|filing|audited|form|26\s*AS|certificates?|returns?|statements?|to|be|submitted|enclosed|attached|furnished)\b[\s,]*)+", re.I)


def _spans(words: str, text: str) -> list[tuple[int, int]]:
    """Where a demand stands in the condition; when the model shortened it, where its beginning and its end stand (three words at least)."""
    if (k := text.find(words)) >= 0:
        return [(k, k + len(words))]
    w = words.split()
    heads = (" ".join(w[:n]) for n in range(len(w) - 1, 2, -1))
    tails = (" ".join(w[-n:]) for n in range(len(w) - 1, 2, -1))
    return [(text.find(x), text.find(x) + len(x)) for part in (heads, tails) if (x := next((x for x in part if x in text), None))]


def _idle(words: str, condition: str, case: dict[str, Any] | None, shown: list[str]) -> bool:
    """The model says these words ask nothing. Code agrees only when it sees why: nothing is left in them beside the form of a sentence and what was
    checked; the paper they name only proves that and is on file (``settled``); a rule for another kind of bidder; a branch of a choice whose other branch is shown; what somebody
    else gains from it. A name, a place, a standard, a figure or a negation is never idle, and a word no check knows is a reason to hold."""
    if _FOR_OTHERS.match(words) or _PURPOSE.fullmatch(words):
        return True
    rest = OWN_PAPER.sub(" ", words)  # bank details, a company profile: listed under what the bidder encloses (``judge``), the rest must be idle by itself
    if rest != words and _HANDED.search(words):
        words = rest
    if case and settled(words, case):
        return True
    if _OF_CONSORTIUM.match(words) or _AVERAGED.search(words):
        return True
    left = _content(_REFERENCE.sub(" ", words), _shown(case) if case else "")
    if case and re.search(r"partnership|propriet|\bLLP\b|societ|trust|registrar\s+of\s+firms", words, re.I) and all(w in _FORM_WORDS or re.fullmatch(r"(?:18|19|20)\d\d", w) for w in left) and any(
            p.get("part") == _ENTITY_PART and p.get("verdict") == "Meets" and re.search(r"\bCompany\b", str(p.get("explanation"))) for p in case["row"]["parts"]):
        return True
    if not left and not re.search(r"\d", _REFERENCE.sub("", words)) and not any(rx.search(words) for rx, _ in _PROOFS):
        return True
    flat = " ".join(condition.split())
    at = flat.lower().find(" ".join(words.split()).lower())
    if at < 0:
        return False
    before, after = flat[:at], flat[at + len(words):]
    said = re.split(r"[.;]\s", before)[-1] + words + re.split(r"[.;]\s", after)[0]
    if _CONTRACT_DUTY.search(said) and not _AT_THE_BID.search(said):
        return True
    if _LIMITS.search(words):
        return False
    first, *more = re.split(r"\s*(?:,\s*)?\b(?:and|with|having|as\s+well\s+as|along\s+with)\b\s*|[.,;]\s+", words)
    if any(m.strip() and not (_PAPERS_ONLY.fullmatch(m.strip()) or _idle(m.strip(), condition, case, shown)) for m in more):
        return False  # 'PAN, and an office in Bihar': the branch excuses only itself
    # a branch of a choice, but only beside a branch a result was named for: 'ISO 27001 or CMMI Level 5' with neither shown is an open demand
    met = [span for w in shown for span in _spans(w, flat.lower())]
    if (m := re.search(r"\W*(?:/|\bor)\W*(?:an?\s+|the\s+)?$", before, re.I)) and any(a < m.start() <= b + 2 for a, b in met):
        return True
    end = at + len(words)
    if (m := re.match(r"\W*(?:/|\bor\b)\W*(?:an?\s+|the\s+)?", after, re.I)) and any(a <= end + m.end() < b for a, b in met):
        return True
    if (m := re.match(r"(?:or|either)\b", words, re.I)) and any(a < at <= b + 3 for a, b in met):
        return True
    listing = list(re.finditer(r"\b(?:any\s+(one|two|three|four|\d)|(one)\s+of)\b", before, re.I))
    return bool(listing) and sum(a >= listing[-1].end() for a, _ in met) >= int(amounts.number(listing[-1].group(1) or listing[-1].group(2)) or 99)


def uncovered(condition: str, demands: list[dict[str, Any]], count: int, case: dict[str, Any] | None = None) -> list[tuple[str, str, str]]:
    """[(words, why, what the model said)] of the demands no result answers, and what the model left out of the condition."""
    results_of = lambda x: [int(b) for b in (x.get("by") if isinstance(x.get("by"), list) else []) if str(b).isdigit() and 1 <= int(b) <= count]  # noqa: E731
    met = [" ".join(str(x["words"]).split()).strip(" .,;").lower() for x in demands if str(x["covered"]).lower() == "yes" and results_of(x) or
           case and str(x["covered"]).lower() != "wider" and settled(" ".join(str(x["words"]).split()), case, str(x["covered"]).lower())]
    out = []
    for x in demands:
        said, words = str(x["covered"]).lower(), " ".join(str(x["words"]).split())
        by = results_of(x)
        if said in ("wider", "no") or said == "yes" and not by:
            out.append((words, str(x.get("why") or "no result is named for it"), said))
        elif said == "nothing asked" and not _idle(words, condition, case, met):
            out.append((words, "said to ask nothing, but it names something that can be checked", "no"))
    bare = lambda t: {re.sub(r"[,.]", "", m) for m in _FIGURE.findall(str(t))}  # noqa: E731
    have = bare(" ".join(str(x["words"]) for x in demands))
    lost = [m for m in dict.fromkeys(_FIGURE.findall(_REFERENCE.sub("", _listed(condition)))) if re.sub(r"[,.]", "", m) not in have]
    out += [(", ".join(lost[:6]), "this figure of the condition was not accounted for", "left out")] if lost else []
    return out + [(w[:200], "this part of the condition was not accounted for", "left out") for w in skipped(_listed(condition), demands)]


# ---------------------------------------------------------------- what code settles after the answer

# a paper that is asked only as the proof of something: (words that name it, document types that are it)
_PROOFS = [
    (re.compile(r"chartered\s+accountant|\bCA\b|statutory\s+auditor|\bauditor'?s?\s+certificate|company\s+secretary", re.I), ("CA Certificate", "Financial Statement")),
    (re.compile(r"audited|balance\s+sheets?|annual\s+(?:accounts|reports?)|financial\s+statements?|profit\s*(?:and|&)\s*loss|\bP\s*&\s*L\b", re.I), ("Financial Statement",)),
    (re.compile(r"certificates?\s+of\s+incorporation|incorporation\s+certificate|memorandum|articles\s+of\s+association", re.I), ("Incorporation Certificate", "Memorandum of Association", "Articles of Association")),
    (re.compile(r"partnership\s+deed", re.I), ("Partnership Deed",)),
    (re.compile(r"\b(?:company|firm)(?:'s)?\s+registration\s+certificate|certificate\s+of\s+registration\s+of\s+the\s+(?:company|firm)", re.I), ("Incorporation Certificate",)),
    (re.compile(r"\bGST\b[^.;]{0,30}certificate|certificate[^.;]{0,30}\bGST\b", re.I), ("GST Registration Certificate",)),
    (re.compile(r"\bboard(?:'s)?\s+resolution|resolution\s+of\s+the\s+board", re.I), ("Board Resolution",)),
    (re.compile(r"power\s+of\s+attorney", re.I), ("Power of Attorney",)),
    (re.compile(r"\bPAN\s+card|copy\s+of\s+(?:the\s+)?PAN\b", re.I), ("PAN Card",)),
]
_SPECIAL_FORM = re.compile(r"\b(?:notar\w+|stamp\s+paper|naming\s+this|specific\w*|prescribed|format|annexure)\b", re.I)
_SAME_NAME = re.compile(r"\W*(?:the\s+)?names?\b[^.;]*\b(?:documents?|papers?|certificates?)\b[^.;]*\b(?:same|identical|match\w*|tally|linked)\b[^.;]*\W*", re.I)
_OPERATIONS_ONLY = re.compile(r"\W*(?:only\s+)?(?:the\s+)?(?:revenues?|turnover)\s+from\s+(?:business\s+|the\s+)?operations?\s*(?:\(?\s*(?:excluding|without|and\s+not)\s+(?:any\s+)?other\s+income\s*\)?)?\s*(?:shall|will|should|is|to)\s+be\s+"
                              r"(?:considered|counted|taken)\W*", re.I)
# asks for whatever else a law may require and names nothing: 'and other statutory registrations'
_NAMES_NOTHING = re.compile(r"\W*(?:(?:possess|have|hold|and|all|any|valid)\s+)*(?:the\s+)?other\s+(?:applicable\s+|relevant\s+|required\s+|necessary\s+)*(?:statutory\s+)?(?:registrations?|licen[cs]es?|approvals?|clearances?|compliances?)"
                            r"(?:\s+(?:as\s+)?(?:required|applicable)(?:\s+(?:by|under)\s+(?:the\s+)?law)?)?\W*", re.I)
# the accounts themselves and their years, nothing else: 'Audited balance sheet of last three FY 2023-24, 2022-23 is to be submitted', 'the schedules and other Financial Statements'
_ACCOUNTS_ONLY = re.compile(r"\W*(?:(?:the|of|and|&|for|is|are|to|be|submitted|furnished|enclosed|attached|submit|furnish|cop(?:y|ies)|also|other|its|all|annual|audited|financial|statements?|accounts?|reports?|schedules?|balance|sheets?|"
                            r"profit\s+(?:and|&)\s+loss|P\s*&\s*L|last|two|three|years?|FYs?|20\d\d\s*-\s*\d{2,4})\W+)*(?:schedules?|statements?|sheets?|accounts?|reports?|submitted|furnished|enclosed|attached|years?|20\d\d\s*-\s*\d{2,4})\W*", re.I)
# 'a certified copy of the board resolution': how the copy looks is no other demand than the paper itself, which must be on file
_COPY_OF = re.compile(r"\W*(?:an?\s+|the\s+)?(?:(?:self|certified|attested|signed|stamped|true|photo|and|duly|valid|legible)[\s-]+)*cop(?:y|ies)\s+of\b", re.I)
_OF_AN_AUDITOR = re.compile(r"\bCA\b|accountant|auditor|secretary|audited|statements?|accounts?|sheets?", re.I)
_BARE_YEARS = re.compile(r"\W*(?:having\s+|(?:should|must)\s+have\s+)?(?:at\s+least\s+|minimum\s+(?:of\s+)?)?\d{1,2}\+?\s+years?['\u2019]?\s+(?:of\s+)?experience\W*", re.I)


# words a demand for a proof may hold besides the paper's own name; anything else is a demand of its own ('that the bidder is not a sick company')
_OF_A_PROOF = set("""a an the of from by to for in on with and or as is are be its their same shall should must will has have copy copies certificate certificates certified certifying certify document documents documentary udin bearing schedule schedules other supporting proof evidence submit
    submitted submission furnish furnished provide provided enclose enclosed attach attached upload uploaded produce produced duly signed sign seal stamp stamped issued bidder bidders tenderer company companies agency firm valid self attested self-attested
    authorised authorized signatory chartered accountant accountants ca statutory auditor auditors auditor's secretary practicing practising audited balance sheet sheets annual accounts account report reports financial statement statements profit loss
    incorporation registrar roc memorandum articles association moa aoa such registration card clearly mentions mentioning mention indicating showing stating value respective registration number numbers ca's last three two years year fy f.y along bid tender
    technical financial immediately preceding also same relevant support llp agreement partnership deed associations if any self-certified""".split())


def _core_name(text: Any) -> str:
    """A company's name for a comparison: capitals only, without 'Private Limited' (it goes when the company goes public)."""
    return re.sub(r"[^A-Z]", "", re.sub(r"\b(?:PRIVATE|PVT|LIMITED|LTD|LLP)\b", " ", str(text or "").upper()))


def settled(words: str, case: dict[str, Any], said: str = "no") -> str | None:
    """Why an open demand holds nothing back: the paper that only proves a checked value is on file, or the words name nothing a paper could show.
    None: it stays open. The model's 'wider' is overruled only for the accounts themselves, whose years code counts, and for the look of a copy; a demand that says anything beyond the
    paper's name and the checked thing is one of its own."""
    if _NAMES_NOTHING.fullmatch(words):
        return "names no further registration"
    parts = [p for p in case["row"]["parts"] if p.get("verdict") == "Meets"]
    told = _told(case)
    if _BARE_YEARS.fullmatch(words) and "read as the company's age" in told:
        return "the check read it as the company's age and says so"
    cited = {str(e.get("paper")): str(e.get("type")) for e in case.get("evidence") or []}
    text = {name: " ".join((case.get("pages") or {}).get(name, {}).values()) for name in cited}
    if _SAME_NAME.fullmatch(words) and text and (name := _core_name((case.get("bidder") or {}).get("name"))) and all(name in _core_name(t) for t in text.values()):
        return "every paper named here carries the bidder's name"
    if _OPERATIONS_ONLY.fullmatch(words) and operating_revenue.SHOWN in told:
        return "the check compared the figures with the revenue from operations of the accounts"
    if said == "left out" or said == "wider" and not (_ACCOUNTS_ONLY.fullmatch(words) or _COPY_OF.match(words) and not _OF_AN_AUDITOR.search(words)) or _SPECIAL_FORM.search(words):
        return None
    named = [types for rx, types in _PROOFS if rx.search(words)]
    seen = set(_words(_shown(case)))
    more = [w for w in _words(_REFERENCE.sub(" ", words)) if w not in _OF_A_PROOF and w.replace("'s", "") not in _OF_A_PROOF and w not in seen and not re.fullmatch(r"\d+|20\d\d.*", w)]
    if not named or more:
        return None
    if re.search(r"\bUDIN\b", words) and not any(UDIN.search(text[n]) for n, kind in cited.items() if any(kind in types for types in named)):
        return None  # the number of the certificate is asked: only a cited paper that shows one
    on_file = {str(e.get("type")) for e in case.get("evidence") or []}
    listed = next((str(p.get("explanation")) for p in parts if p.get("part") == "Papers the row names"), "")
    held = lambda types: bool(on_file & set(types)) or bool(listed) and any(rx.search(listed) for rx, t in _PROOFS if t == types)  # noqa: E731
    if not (any if re.search(r"\bor\b|/|\bif\s+any\b", words) else all)(held(types) for types in named):
        return None
    if any(types == ("Financial Statement",) for types in named):  # the accounts themselves: as many years as are asked, each on file
        shown = " ".join([listed, *(str(p.get("part")) for p in parts if str(p.get("part")).startswith("Audited balance sheet")), *(n for n, kind in cited.items() if kind == "Financial Statement")])
        have = _years_in(shown)
        count = re.search(rf"(?<![\d-])\b(\d{{1,2}}|{amounts.NUMBER_WORDS})\b(?!\s*-)[^.;\d]{{0,30}}(?:\(\s*\d+\s*\)\s*)?(?:\w+\s+){{0,3}}?(?:years?|FYs?)\b", words, re.I)
        asked = int(amounts.number(count.group(1)) or 99) if count else 0
        if not _years_in(words) <= have or len(have) < asked:
            return None
    elif (years := _years_in(words)) and not years <= _years_in(told) or not years and re.search(r"\byears\b", words, re.I) and not _years_in(told):
        return None
    return "the paper is on file"


def _years_in(text: str) -> set[int]:
    """The financial years a text names, by the year they begin in ('2023-24', '2023-2024')."""
    return {int(a) for a, b in re.findall(r"(20\d\d)\s*-\s*(?:20)?(\d\d)(?!\d)", text) if int(b) == (int(a) + 1) % 100}


def judge(case: dict[str, Any], llm: Any) -> dict[str, Any]:
    """{"stands", "not_shown", "why", "error", "model_calls"}. Fails closed: no answer or an unreadable one is an error, never a yes."""
    listed = results(case)
    answer = llm.json_call("cover", SYSTEM, question(case, listed), model=llm.judge_model, max_tokens=2500, section=case.get("id"))
    if not _readable(answer):
        return {"stands": False, "not_shown": [], "why": [], "error": "no answer" if answer is None else "unreadable answer", "model_calls": 1}
    left = [(w, y) for w, y, said in uncovered(case["condition"], answer["demands"], len(listed), case) if not settled(w, case, said)]
    own = [m.group(0) for x in answer["demands"] if str(x["covered"]).lower() == "nothing asked" and _HANDED.search(str(x["words"])) for m in OWN_PAPER.finditer(str(x["words"]))]
    return {"enclose": list(dict.fromkeys(" ".join(w.split()) for w in own)), "stands": not left, "not_shown": [w for w, _ in left], "why": [y for _, y in left], "error": None, "model_calls": 1}


def winner(ctx: Any, case: dict[str, Any]) -> dict[str, Any]:
    """For stand.WINNER: with the model of the run and the standing facts of the company."""
    from .single import standing_facts

    return judge({**case, "standing": standing_facts(ctx)}, ctx.llm)
