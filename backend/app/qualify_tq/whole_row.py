"""Nothing a row prints is lost between its text and the question asked.

A row's condition often stands in its MARKS sentence: '5 marks for each completed ERP project of Rs 2 crore or more for a municipal body'. Cutting that sentence off as marking left only
the short title, and any ERP work then met the row. Here the words about marks are cut out of the sentence and what is left is a condition (from_marks). Afterwards the words of the whole
row that restrict something are compared with the questions really asked (unasked): what no question held was not checked, so nothing in that row may be proven.
Pure functions, no model."""
from __future__ import annotations

import re
from typing import Any

from . import scheme as S
from .asked import _words as content

_N, _MK = S._N, S._MK
_CLAUSE = re.compile(r"(?<=[;\n])|(?<!Rs)(?<!No)(?<!Nos)(?<!Cr)(?<!cr)(?<!viz)(?<!Lev)\.\s+(?=[A-Z0-9(<>*])")
_NOTE = re.compile(r"\(?\s*note\s*:.*$|\(\s*\*.*$|\bno\s+(?:slab|sub-?criteria|marking)[^.;]*\b(?:provided|given|printed)\b.*$", re.I | re.S)  # the extraction's or the tender's remark on its own table
_MARKS_TALK = [re.compile(p, re.I) for p in (
    rf"\(?\s*\b(?:subject\s+to\s+)?(?:an?\s+|the\s+)?(?:with\s+)?(?:overall\s+)?(?:max(?:imum)?\.?|ceiling|cap(?:ped)?)\b(?:\s+(?:of|at|to|score|marks?|points?|as|a|total|is|:|-))*\s*{_N}\s*(?:{_MK}|projects?|assignments?|orders?|works?)?\s*\)?",
    rf"\b(?:subject\s+to\s+)?up\s*to\s*(?:an?\s+)?(?:max(?:imum)?\s+(?:of\s+)?)?{_N}\s*{_MK}",
    rf"\b(?:score|marks?|points?)\s+(?:as|of|:|=|-)\s*{_N}\s*(?:{_MK})?",
    rf"(?:[:=\-]\s*)?{_N}\s*(?:\([^()]*\)\s*)?{_MK}(?:\s+each)?",
    rf"\b(?:full|partial|nil|zero|no|additional|extra|remaining|half)\s+{_MK}",
    rf"\b(?:{_MK})?\s*(?:shall|will|would|may|to)\s+be\s+(?:awarded|given|allotted|allocated|considered|counted|evaluated)\b(?:\s+to\s+(?:the\s+)?(?:bidders?|firms?|agenc(?:y|ies)|compan(?:y|ies)|those))?(?:\s+(?:who|which|that|having))?(?:\s+(?:have|has|is|are))?",
    r"\b(?:otherwise|else)\b.*$", r"\bbasis\s+of\s+marking\b|\bmarking\s+(?:scheme|criteria|system)\b|\bslabs?\b\s*:?",
    rf"\b{_MK}", r"^\W*(?:for\s+)?(?:per|each|every)\s+(?:project|assignment|order|work|contract|client)\b(?=\s+(?:successfully\s+)?\w+ed\b|\W*$)",
    r"^\W*(?:(?:for|per|if)\b\s*)?(?:each|every|per|any|for\s+each|for\s+every|if|when|for)\b")]
# 'any 1', '3 or more', 'up to 2', '>5 and <7' in front of what is counted
_COUNT = re.compile(rf"^\W*(?:(?:up\s*to|upto|above|below|more\s+than|less\s+than|at\s*least|minimum(?:\s+of)?|not\s+less\s+than|any|between|from|>=|<=|>|<)\s*)*{_N}"
                    rf"(?:\s*(?:-|to|and|&)\s*(?:<=?|>=?|up\s*to|less\s+than)?\s*{_N})?(?:\s*(?:\+|or\s+more|and\s+above|and\s+more|or\s+above|&\s*above))?\s*(?:nos?\.?\s*(?:of\s+)?)?", re.I)
_AMOUNT = re.compile(rf"(?:\b(?:of\s+)?(?:order\s+|contract\s+|project\s+)?(?:value|worth|cost(?:ing)?|amount(?:ing)?)?\s*(?:of|is|to)?\s*(?:>=|<=|>|<|more\s+than|less\s+than|at\s*least|minimum|not\s+less\s+than|above|below|between|up\s*to)?\s*)"
                     rf"(?:Rs\.?|INR)?\s*{_N}\s*(?:(?:-|to|and)\s*(?:Rs\.?|INR)?\s*{_N}\s*)?(?:crores?|cr\b\.?|lakhs?|lacs?)(?:\s*(?:or\s+more|and\s+above|or\s+above|each))*", re.I)
# words that restrict nothing: how marks are given, what a paper is, the bidder, plain nouns for a piece of work
_NOISE = content(
    "score scores scoring scored slab slabs basis based marking maximum max min full partial nil zero award awarded awarding given give allot allotted allocated carry carries carrying get gets earn earns additional extra "
    "remaining otherwise else proportionate proportionately rata prorata pro complied compliance comply yes count counted counting total criterion criteria sub provided indicate indicated column state states note formula "
    "subject desired evaluation evaluated evaluate considered consider committee respective respectively credential credentials assignment assignments order orders contract contracts client clients customer customers "
    "employee employees staff person persons personnel people payroll year years yrs yr crore crores lakh lakhs lac lacs cr rs inr value values mark marks point points pts rfp tender bid bids submission submitted submit "
    "proof proofs documentary document documents attach attached enclose enclosed enclosing copy copies supporting supported evidence number nos also shown show shows showing organisation organization per mention "
    "implementation implementations implemented implementing execute executed execution carried undertaken handled handling performed similar nature kind type types category particulars detail details above below agency's possess "
    "possessing possession equal than beyond existence existing established establishment incorporation incorporated none holding hold holds held having hon legible self attested notarised notarized stamped signed sealed letterhead uploaded upload scanned annexure annexures format formats page pages duly furnish furnished "
    "paper papers date dated ending ended such meeting fulfilling fulfil fulfilment requirement requirements required necessary mandatory capacity strength contractor contractors consultant consultants wise integrator integrators consortium partner partners availability available presence quality strength strengths capability capabilities technical qualification eligibility company's") - {"similar", "natur"}


def _bare(text: str) -> str:
    """The clause without its words about marks."""
    for rx in _MARKS_TALK:
        text = rx.sub(" ", text)
    text = re.sub(r"\(\s*\)|\[\s*\]", " ", " ".join(text.split()))
    return re.sub(r"\s+([,.;)])", r"\1", " ".join(text.split())).strip(" ,;:.-=/&")


# one spelling for the usual short forms, so that 'live UCBs' under the title 'Urban Co-op Banks' is no new condition
_SHORT = [(re.compile(p, re.I), t) for p, t in ((r"\bUCBs?\b", " urban cooperative bank "), (r"\bDCCBs?\b", " district central cooperative bank "), (r"\bco-?\s?op(?:erative)?s?\b\.?", " cooperative "),
          (r"\bCBS\b", " core banking solution "), (r"\bgovt?s?\b\.?", " government "), (r"\bULBs?\b", " urban local body "), (r"\bbodies\b", " body "), (r"\bFYs?\b\.?", " financial year "),
          (r"\bPSUs?\b", " public sector undertaking "), (r"\bsoftwares\b", " software "))]


def limits(text: str) -> set[str]:
    """The words of a text that restrict something, and its figures."""
    for short, long in _SHORT:
        text = short.sub(long, text)
    text = re.sub(r"\bsystem\s+integrators?\b|(?<=[A-Za-z])['\u2019]s\b", " ", re.sub(r"(?<=[A-Za-z])-(?=[A-Za-z])", " ", text), flags=re.I)  # 'web-based' is 'web based'
    return {w for w in content(text) if w not in _NOISE}


def _marks_clauses(text: str) -> list[tuple[bool, list[str]]]:
    """Per clause that speaks of marks: (is it a slab 'label: marks', what it prints without the marks)."""
    out = []
    for clause in _CLAUSE.split(_NOTE.sub(" ", S.normalise(text))):
        c = clause.strip(" ;\n")
        if not c or not re.search(rf"{_N}\s*{_MK}|\b(?:full|partial)\s+{_MK}|{_MK}\s*[:=-]\s*{_N}", c, re.I):
            if not (c and S.pairs(c)):
                continue
        slabs = [label for label, m in S.pairs(c) if m > 0] if not (S._PER.search(c) or S._PER_AFTER.search(c)) else []
        got = [y for y in ([_bare(x) for x in slabs] or [_bare(c)]) if y]
        if got:
            out.append((bool(slabs), got))
    return out


def from_marks(item: dict[str, Any], said: str) -> str:
    """The conditions that stand only in the row's marks sentence, as printed; '' when ``said`` (what is asked anyway) holds them all. Slabs that each name something else are the marking
    scheme's business: only what ALL paid slabs have in common is a condition."""
    groups = _marks_clauses(str(item.get("description") or item.get("source_quote") or ""))
    slabs = [x for slab, g in groups if slab for x in g]
    per = [x for slab, g in groups if not slab for x in g]
    if len(slabs) == 1:  # one label only is no scale: 'ERP in a municipal body: 10 marks'
        per, slabs = per + slabs, []
    have, out = limits(said), []
    for x in per:
        x = _COUNT.sub("", x) if re.match(rf"^\W*{_N}\W*$", x) else x
        new = limits(x) - have
        if new:
            out.append(x)
            have |= limits(x)
    if slabs:
        short = [" ".join(_COUNT.sub("", _AMOUNT.sub(" ", x)).split()).strip(" ,;:.-") for x in slabs]
        shared = set.intersection(*[{w for w in limits(x) if not w.isdigit()} for x in short])
        speaking = [x for x in short if {w for w in limits(x) if not w.isdigit()}]
        if len(speaking) == 1 and speaking[0] == short[0]:  # 'work of road resurfacing of Rs 8 crore ...: 8; two such works: 12': the first label says what is counted, the others only how many
            lead = _COUNT.sub("", slabs[0])
            if limits(lead) - have:
                out.append(re.sub(r"\s*[:,-]\s*(?:\d+\s*)?\w+\s*$", "", lead) if re.search(r":\s*(?:\d+\s*)?\w+\s*$", lead) else lead)
            return ". ".join(x[:1].upper() + x[1:] for x in out)
        best = min((x for x in short if {w for w in limits(x) if not w.isdigit()} == shared), key=len, default="")
        if best and shared - have:
            out.append(best)
    return ". ".join(x[:1].upper() + x[1:] for x in out)


def unasked(item: dict[str, Any], asked: list[str]) -> list[str]:
    """Printed words and figures that restrict something and stand in nothing that was asked or measured (``asked``). The figures of slabs are the marking scheme's."""
    from . import items as I
    body = str(item.get("description") or item.get("source_quote") or "")
    plain = f"{item.get('title') or ''}. {I.strip_marking(_NOTE.sub(' ', body))}. {item.get('_parent_text') or ''}"
    marks = [x for _, g in _marks_clauses(body) for x in g]
    have = limits(" ".join(asked))
    words = lambda t: re.findall(r"\bsystem\s+integrators?\b|\bco-?\s?op\b|[A-Za-z][A-Za-z'\u2019\-]*[A-Za-z]|\d[\d,.]*", t, re.I)  # noqa: E731
    out = []
    for text, slab in [(plain, False)] + [(x, True) for x in marks]:
        for w in words(text):
            c = limits(w)
            if not c or c <= have or (w[0].isdigit() and slab):
                continue
            out.append(w)
    return list(dict.fromkeys(out))

