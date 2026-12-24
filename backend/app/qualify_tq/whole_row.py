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
    rf"\(?\s*\bmax(?:imum)?\.?\s*(?:marks?|points?|score)\s*(?:[:=-]|is|of)*\s*{_N}\s*(?:{_MK})?\s*\)?",
    rf"\(?\s*\b(?:subject\s+to\s+)?(?:an?\s+|the\s+)?(?:with\s+)?(?:overall\s+)?(?:max(?:imum)?\.?|ceiling|cap(?:ped)?)\b(?:\s+(?:of|at|to|score|marks?|points?|as|a|total|is|:|-))*\s*{_N}\s*(?:{_MK}|projects?|assignments?|orders?|works?)?\s*\)?",
    rf"\b(?:subject\s+to\s+)?up\s*to\s*(?:an?\s+)?(?:max(?:imum)?\s+(?:of\s+)?)?{_N}\s*{_MK}",
    rf"\b(?:score|marks?|points?)\s+(?:as|of|:|=|-)\s*{_N}\s*(?:{_MK})?",
    rf"(?:[:=\-]\s*)?{_N}\s*(?:\([^()]*\)\s*)?{_MK}(?:\s+each)?",
    rf"\b(?:full|partial|nil|zero|no|additional|extra|remaining|half)\s+{_MK}",
    rf"\b(?:{_MK})?\s*(?:shall|will|would|may|to)\s+be\s+(?:awarded|given|allotted|allocated|considered|counted|evaluated)\b(?:\s+to\s+(?:the\s+)?(?:bidders?|firms?|agenc(?:y|ies)|compan(?:y|ies)|those))?(?:\s+(?:who|which|that|having))?(?:\s+(?:have|has|is|are))?",
    r"\b(?:otherwise|else)\b[^.;|\n\])]*", r"\bbasis\s+of\s+marking\b|\bmarking\s+(?:scheme|criteria|system)\b|\bslabs?\b\s*:?",
    rf"\b{_MK}", r"^\W*(?:for\s+)?(?:per|each|every)\s+(?:project|assignment|order|work|contract|client)\b(?=\s+(?:successfully\s+)?\w+ed\b|\W*$)",
    r"^\W*(?:(?:for|per|if)\b\s*)?(?:each|every|per|any|for\s+each|for\s+every|if|when|for)\b")]
# 'any 1', '3 or more', 'up to 2', '>5 and <7' in front of what is counted
_COUNT = re.compile(rf"^\W*(?:(?:up\s*to|upto|above|below|more\s+than|less\s+than|at\s*least|minimum(?:\s+of)?|not\s+less\s+than|any|between|from|>=|<=|>|<)\s*)*{_N}"
                    rf"(?:\s*(?:-|to|and|&)\s*(?:<=?|>=?|up\s*to|less\s+than)?\s*{_N})?(?:\s*(?:\+|or\s+more|and\s+above|and\s+more|or\s+above|&\s*above))?\s*(?:nos?\.?\s*(?:of\s+)?)?", re.I)
_AMOUNT = re.compile(rf"(?:\b(?:of\s+)?(?:order\s+|contract\s+|project\s+)?(?:value|worth|cost(?:ing)?|amount(?:ing)?)?\s*(?:of|is|to)?\s*(?:>=|<=|>|<|more\s+than|less\s+than|at\s*least|minimum|not\s+less\s+than|above|below|between|up\s*to)?\s*)"
                     rf"(?:Rs\.?|INR)?\s*{_N}\s*(?:(?:-|to|and)\s*(?:Rs\.?|INR)?\s*{_N}\s*)?(?:crores?|cr\b\.?|lakhs?|lacs?)(?:\s*(?:or\s+more|and\s+above|or\s+above|each))*", re.I)
# words that restrict nothing: how marks are given, what a paper is, the bidder, plain nouns for a piece of work
# the closed class: words that join and point, and never name a thing
_FUNCTION = ("about above across after afterwards again against along already also although among amongst an and any anyone as at because been before being below besides between beyond both but by can could did do does down "
             "during each either else ever every few first for from further furthermore had has have having he hence her here hereby herein his how however if in into is it its itself just last later latest least less like "
             "many may more moreover most much must my neither next no none nor not now of off on once one only onward onwards or other others otherwise our out over own per rather same second shall she should since so some "
             "still such than that the their them then thence there thereafter thereby therefore therein thereof thereon these they third this those though through throughout thus till to together too toward towards two "
             "under unless until unto up upon us very via was we were what whatever when where whereas whereby wherein whether which while who whole whom whose why will with within without would yes yet you your "
             "reach reached reaches reaching satisfy satisfying satisfied satisfies fulfilled fulfils meet meets met comply complies complying desire desires desired call calls called said namely viz")
_NOISE = content(_FUNCTION + " " +
    "score scores scoring scored slab slabs basis based marking maximum max min full partial nil zero award awarded awarding given give allot allotted allocated carry carries carrying get gets earn earns additional extra "
    "remaining otherwise else proportionate proportionately rata prorata pro complied compliance comply yes count counted counting total criterion criteria sub provided indicate indicated column state states note formula "
    "subject desired evaluation evaluated evaluate considered consider committee respective respectively credential credentials assignment assignments order orders contract contracts client clients customer customers "
    "employee employees staff person persons personnel people payroll year years yrs yr crore crores lakh lakhs lac lacs cr rs inr value values mark marks point points pts rfp tender bid bids submission submitted submit "
    "proof proofs documentary document documents attach attached enclose enclosed enclosing copy copies supporting supported evidence number nos also shown show shows showing organisation organization per mention "
    "implementation implementations implemented implementing execute executed execution carried undertaken handled handling performed similar nature kind type types category particulars detail details above below agency's possess "
    "possessing possession equal than beyond existence existing established establishment incorporation incorporated none holding hold holds held having hon legible self attested notarised notarized stamped signed sealed letterhead uploaded upload scanned annexure annexures format formats page pages duly furnish furnished "
    "paper papers date dated ending ended such meeting fulfilling fulfil fulfilment requirement requirements required necessary mandatory capacity strength contractor contractors consultant consultants wise integrator integrators consortium partner partners availability available presence quality strength strengths capability capabilities technical qualification eligibility company's") - {"similar", "natur", "own", "first", "same"}


def _bare(text: str) -> str:
    """The clause without its words about marks."""
    for rx in _MARKS_TALK:
        text = rx.sub(" ", text)
    text = re.sub(r"\(\s*\)|\[\s*\]", " ", " ".join(text.split()))
    return re.sub(r"\s+([,.;)])", r"\1", " ".join(text.split())).strip(" ,;:.-=/&")


# one spelling for the usual short forms, so that 'live UCBs' under the title 'Urban Co-op Banks' is no new condition
_SHORT = [(re.compile(p, re.I), t) for p, t in ((r"\bUCBs?\b", " urban cooperative bank "), (r"\bDCCBs?\b", " district central cooperative bank "), (r"\bco-?\s?op(?:erative)?s?\b\.?", " cooperative "),
          (r"\bCBS\b", " core banking solution "), (r"\bgovt?s?\b\.?", " government "), (r"\bULBs?\b", " urban local body "), (r"\bbodies\b", " body "), (r"\bFYs?\b\.?", " financial year "),
          (r"\bsub-?\s?contract(?:ors?|ing|ed|s)?\b", " subcontracting "), (r"\bPSUs?\b", " public sector undertaking "), (r"\bsoftwares\b", " software "))]


def limits(text: str) -> set[str]:
    """The words of a text that restrict something, and its figures."""
    for short, long in _SHORT:
        text = short.sub(long, text)
    text = re.sub(r"\bsystem\s+integrators?\b|(?<=[A-Za-z])['\u2019]s\b", " ", re.sub(r"(?<=[A-Za-z])-(?=[A-Za-z])", " ", text), flags=re.I)  # 'web-based' is 'web based'
    return {w for w in content(text) if w not in _NOISE}


# all that a row says which asks only how old the company is: 'registered in India for at least 5 years', 'established five years ago'
_AGE_WORDS = content("company companies firm agency bidder age aged old standing existence existing incorporated incorporation inception established establishment founded formed registered registration register business "
                     "operating operation operations operational functioning function working running active india indian act legal entity ago before prior bid date continuously continuous completed complete years year month months "
                     "one two three four five six seven eight nine ten twelve fifteen twenty")


def asks_company_age_only(text: str) -> bool:
    """Years are asked, and nothing in the text names a line of work, a place or another thing beside the company's own age."""
    if not re.search(r"\b(?:years?|yrs?|age)\b", text, re.I):
        return False
    words = {w for w in limits(re.sub(r"\bcompanies\s+act(?:\s*,?\s*(?:19|20)\d\d(?:\s*(?:/|or)\s*(?:19|20)?\d\d)?)?", " ", _bare(text), flags=re.I)) if not w[0].isdigit()}
    return not words - _AGE_WORDS and bool(re.search(r"\b(?:exist\w*|incorporat\w+|inception|establish\w*|found\w+|formed|register\w*|business|operat\w+|function\w*|standing|age|old|running|working)\b", text, re.I))


_NOTE_OF_THE_READING = re.compile(r"\bNo\s+(?:slab\s+tables?|slabs|sub-?\s?criteria|(?:marking|scoring)\s+(?:scheme|table|rule)|marks?\s+(?:table|break-?\s?up|split))\b[^.;()]{0,70}\b(?:provided|given|printed|stated|specified)\b"
                                  r"[^.;()]*(?:;[^.;()]*\bmarks\s+are\s+allocated\b[^.;()]*)?[.;]?|"
                                  r"\(\s*Note\s*:\s*(?:the\s+)?(?:RFP|NIT|tender|column|marks\s+column)(?:\s+text)?\s+(?:states?|says?|indicates?|shows?|gives?|prints?)\b"
                                  r"(?=[^()]*\b(?:marks?|points?|maximum|max|slabs?|score)\b)(?![^()]*\b(?:only|not|counted|considered|eligible|valid|issued|must|shall|should|required|completed|clients?|projects?)\b)[^()]*\)", re.I)


def without_notes(text: str) -> str:
    """Only remarks on missing slabs or on the marks themselves; whatever else a note says is a condition of the tender. The row without what the reading of the tender wrote about it ('No slab table or sub-criteria are provided in the RFP; the 5 marks are allocated to this single criterion.'): the tender asks no
    bidder for that."""
    return _NOTE_OF_THE_READING.sub(" ", text)


def marks_out(item: dict[str, Any]) -> str:
    """The row's title and text without its words about marks."""
    return " . ".join([str(item.get("title") or ""), *[_bare(x) for x in _lines(item)]])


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
    return _with_the_rest(item, said, out)


def _with_the_rest(item: dict[str, Any], said: str, out: list[str]) -> str:
    """The lines whose words are still in neither: a bracket behind the slabs, a cell behind '|', a half sentence after 'marks for every university where ...'. Slabs that each name something
    else stay out: they are the marking scheme's, and what no check looks at is named by unasked()."""
    have = limits(" ".join([said, *out]))
    lines = [(line, [_bare(x) for x, m in S.pairs(line) if m > 0]) for line in _lines(item)]
    slabs = [x for _, labels in lines for x in labels]
    for line, labels in lines:
        if labels and len(slabs) > 1:  # behind or between the slabs: what is in no label
            rest = _bare(re.sub(r"\s+", " ", _without(line, [x for x, _ in S.pairs(line)])))
        else:
            rest = _bare(line)
        new = {w for w in limits(rest) if not w[0].isdigit()} - have - (limits(" ".join(slabs)) if len(slabs) > 1 else set())
        if new:
            out.append(rest[:400])
            have |= limits(rest)
    return ". ".join(x[:1].upper() + x[1:] for x in out)


def _without(line: str, labels: list[str]) -> str:
    line = S.normalise(line)
    for x in sorted(labels, key=len, reverse=True):
        line = line.replace(x, " ", 1)
    return line


def _lines(item: dict[str, Any]) -> list[str]:
    body = S.normalise(without_notes(str(item.get("description") or item.get("source_quote") or "")))  # what a note says counts ('Note: only certificates of a NABCB body are counted')
    return [x.strip() for x in re.split(r"[\n|;\[\]]|(?<!Rs)(?<!No)(?<!Nos)(?<!Cr)(?<!cr)(?<!viz)\.\s+(?=[A-Z0-9(])|\((?=[^()]{30,}\))", body) if x.strip()]


# a size that is no count of projects and no money: '300 beds', '1,000 buses', '3 lakh meters'
_SIZE = re.compile(r"(?<![\d.,])(\d[\d,.]*)\s*(?:(?:lakhs?|crores?|thousand|million)\s+)?(?!(?:lakhs?|crores?|cr|or|and|to|each|marks?|points?|pts|nos?|years?|yrs?|months?|projects?|works?|orders?|contracts?|assignments?|"
                   r"clients?|customers?|systems?|installations?|implementations?|sites?|states?|modules?|certificates?|certifications?|employees?|persons?|people|staff|in|of|for|per|above|below|more|less|upto|such|other|similar|"
                   r"banks?|ucbs?|dccbs?|societ(?:y|ies)|unions?|institut\w+|universit(?:y|ies)|colleges?|municipal\w*|corporations?|departments?|organi[sz]ations?|hospitals?|agenc(?:y|ies)|bodies|offices?|cent(?:re|er)s?|audits?|reports?|"
                   r"completed|valid|live|number|operational|and|with|by|from|the|a|is|are|was|were|will|shall|ka|x)\b)([A-Za-z]{4,})", re.I)


# who somebody is towards the buyer: filler in 'the contractor should have ...', a condition in 'not as a consortium partner'
_PARTY = re.compile(r"(?:sub-?)?(?:contractors?|consultants?|consorti(?:um|a)|partners?|integrators?|vendors?|suppliers?|agents?|dealers?|resellers?|members?|associates?|agenc(?:y|ies)|jv|joint|venture)$", re.I)
_OPENS = re.compile(r"\b(not|no|nor|neither|without|except(?:ing|ed)?|excluding|other\s+than|only|as(?:\s+an?)?)\s+((?:[A-Za-z][A-Za-z'\u2019/-]*[\s,]*){1,6})", re.I)
# a 'not' about the marks, the bid or a figure, never about the bidder: 'not exceeding 9', 'will not be added', 'not less than', 'no extra credit'
_NOT_OF_MARKS = set("more less later earlier exceed exceeds exceeding exceeded beyond above below be been is are was were will shall may can to add added count counted consider considered entertain entertained accept accepted allow "
                    "allowed award awarded give given get gets carry carries earn earns score scored applicable require required necessary mandatory limited mark marks point points credit credits extra additional weightage claim claimed "
                    "increase increased partial proportionate change changed responsible available submitted enclosed furnished found legible complete completed incomplete met meeting meet comply complying received any other such the a an of for "
                    "in on at by from than and or it its their this that these those so also only if then case bid bids tender tenders bidder bidders proposal evaluation evaluated opening date time number nos no not as with per criterion criteria marking otherwise else yes rs inr cr crore crores lakh lakhs year years month months".split())


# a clause that leaves something out, on whichever side of it the party stands: 'projects executed as consortium partner will not be counted', 'consortium experience shall not be considered'
_LEAVES_OUT = re.compile(r"\b(?:not|no|nor|neither|without|cannot|never|except(?:ing|ed)?|exclu\w*|ineligible|disqualif\w*|disallow\w*|reject\w*|ignored|barred|debarred|zero|nil)\b(?!\s+(?:be\s+)?(?:less|more|later|earlier|exceed\w*|added|below|above|older)\b)", re.I)


def negated(whole: str, asked: list[str]) -> list[str]:
    """Words that are filler by themselves but ask for something behind 'not', 'without', 'except', 'other than', 'only', 'as a': 'not as a consortium partner', 'not for a contractor'. Those that stand in
    nothing that was asked."""
    said = {w.rstrip("s") for a in asked for w in re.findall(r"[a-z]+", a.lower())}
    out = []
    for m in _OPENS.finditer(whole):
        words = re.findall(r"[A-Za-z]+", m.group(2))
        party = [w for w in words if _PARTY.match(w)]
        if re.match(r"as\b", m.group(1), re.I):  # 'as consortium partner', not 'as per ... of the contractor'
            party = [w for w in words[:2] if _PARTY.match(w)]
        plain = [] if re.match(r"only|as\b", m.group(1), re.I) else [w for w in words[:4] if w.lower() not in _NOT_OF_MARKS]
        out += [w for w in party or (plain if not any(limits(w) for w in words[:4]) else []) if w.lower().rstrip("s") not in said]
    for clause in re.split(r"[.;\n|()\[\]]+", whole):
        if _LEAVES_OUT.search(clause):
            out += [w for w in re.findall(r"[A-Za-z]+", clause) if _PARTY.match(w) and w.lower().rstrip("s") not in said]
    return out


def unasked(item: dict[str, Any], asked: list[str], tested: list[str] = ()) -> list[str]:
    """Printed words and figures that restrict something and stand in nothing that was asked or measured (``asked``). The row's whole text is read, with only the marks and their figures taken
    out, so nothing is lost by the way a table was flattened. The figures of slabs are the marking scheme's, unless they are a size ('300 beds'):
    ``tested`` holds the figures the scheme tests, which say nothing about beds."""
    from . import items as I
    body = S.normalise(without_notes(str(item.get("description") or item.get("source_quote") or "")))  # what a note says counts ('Note: only certificates of a NABCB body are counted')
    whole = " . ".join([str(item.get("title") or ""), *[_bare(x) for x in _lines(item)], str(item.get("_parent_text") or "")])
    slabs = [x for line in _lines(item) for x, m in S.pairs(line) if m > 0]  # one label is no scale: its figures are conditions ('net worth of Rs 5 crore: 5 marks')
    plain = f"{item.get('title') or ''}. " + (I.strip_marking(body) if len(slabs) > 1 else " . ".join(_bare(x) for x in _lines(item)))
    have, figures = limits(" ".join(asked)), {w.strip(".,").replace(",", "") for w in re.findall(r"\d[\d,.]*", " ".join(asked))}
    out = []
    for w in re.findall(r"\bsystem\s+integrators?\b|\bco-?\s?op\b|[A-Za-z][A-Za-z'\u2019\-]*[A-Za-z]", whole, re.I):
        c = limits(w)
        if c and not c <= have:
            out.append(w)
    counted = [m.group(2).lower() for x in slabs for m in _SIZE.finditer(x) if not re.search(r"lakh|crore", m.group(0), re.I)
               and (c := _COUNT.match(x)) and m.start(1) < c.end()] if len(slabs) > 1 else []  # the label begins with its count
    # '2 buildings: 4 marks; 5 buildings: 12 marks' counts buildings, the scheme tests it; 'a fleet of 100 ambulances: 6 marks; of 50: 3' is the size of one project
    sizes = [m.group(1) for m in _SIZE.finditer(whole) if counted.count(m.group(2).lower()) < 2]
    for w, known in [(w, figures | set(tested)) for w in re.findall(r"(?<![\d.,])\d[\d,.]*", plain)] + [(w, figures) for w in sizes]:
        n = w.strip(".,").replace(",", "")
        if re.fullmatch(r"\d+(?:\.\d+)?", n) and n not in known and f"{float(n):g}" not in known:
            out.append(w.strip(".,"))
    return list(dict.fromkeys([*out, *negated(f"{item.get('title') or ''}. {body}. {item.get('_parent_text') or ''}", asked)]))
