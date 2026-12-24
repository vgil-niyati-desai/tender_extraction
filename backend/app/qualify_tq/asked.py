"""What a condition asks, phrase by phrase, so that nothing asked stays unchecked. For technical rows and for eligibility rows.

The judge model cuts the row into phrases, each asked (kind, scope) or not asked (papers, marks, heading, explanation). It only copies. Code guards the dangerous side: every phrase
stands in the row word for word, every content word at its place belongs to a phrase, and a phrase filed as not asked that holds a number, a period or a limiting word said by no
asked phrase is given back. So an error may cost a Meets, never give one. Format and use: issue_board/integration/CONDITION_FORMAT.md.
Standard library only and no import from either side: `from ..qualify_tq.asked import checklist` works from `qualify` too.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable

_WORD = re.compile(r"[A-Za-z][A-Za-z'\-]*[A-Za-z]|[A-Za-z]|\d[\d,.]*")
_FILLER = set(
    "a an the of or and in on for to with by from at as is are be been being was were has have had having it its their this that these those which who such same any all each every both only per "
    "etc eg e.g ie i.e viz not no than then also including include includes included if when should shall must may will would can could need needs bidder bidders bidder's tenderer firm agency company "
    "experience experienced past previous prior proven successfully successful relevant following above below mentioned given listed having done least minimum maximum at-least atleast "
    "number nos no less more upto up under against during within last years year there other others one two three project projects work works".split())


def flat(text: Any) -> str:
    return " ".join(str(text or "").replace("\u2013", "-").replace("\u2014", "-").split()).lower()


def row_text(title: str, text: str, parent: str = "") -> str:
    return "\n".join(x for x in (" ".join(str(title or "").split()), str(text or "").strip(), str(parent or "").strip()) if x)


def _number(x: Any) -> int | None:
    try:
        return int(float(str(x).replace(",", ""))) if x is not None and not isinstance(x, bool) else None
    except ValueError:
        return None


_LABEL = re.compile(r"^\s*(?:proofs?(?:\s+(?:documents?|of\s+\w+|details))?|documentary\s+proof(?:\s+details)?|documents?|evidence|scale|count|number(?:\s+of\s+\w+)?|type\s+of\s+work|work\s+type|industry|"
                    r"client(?:\s+type)?|location)\s*:\s*", re.I)


def _words(text: str) -> set[str]:
    out = set()
    for w in _WORD.findall(_LABEL.sub("", text)):
        w = w.lower().strip(".,")
        if w not in _FILLER or w.isdigit():
            out.add(re.sub(r"(?<=[a-z]{4})(?:ies|es|e|s|y)$", "", w))
    return out


_A_PAPER = re.compile(r"\bproofs?\b|\bdocument\w*|\bcertificates?\b|\bcop(?:y|ies)\b|\bletters?\b|\bcredentials?\b|\b(?:work|purchase)\s+orders?\b|\bP\.?O\.?\b|\blist\s+of\b|\bclient\s+list\b|\bmemorandum\b", re.I)
_COUNTED = _words("satisfactory audit audits report reports order orders contract contracts client clients customer customers bank banks society societies assignment assignments implementation "
                  "implementations certificate certificates such institution institutions university universities")
_A_NUMBER = re.compile(r"(?:>=|\u2265|>|\bat\s*least|\bminimum(?:\s+of)?|\bmin\.?|\bnot\s+less\s+than|\bmore\s+than)\s*(?:\(?\d{1,4}\)?|one|two|three|four|five|six|seven|eight|nine|ten|twenty|fifty|hundred)\+?(?:\s*\(\d{1,4}\))?\s+(?:[A-Za-z/&.()-]+\s+){0,4}?"
                       r"(?:projects?|works?|orders?|contracts?|assignments?|clients?|customers?|banks?|societies|audits?|reports?|institutions?|universit(?:y|ies))\b", re.I)


def not_asked_of_a_project(condition: str, others: list[str], row: str, got: dict[str, Any], figures: Callable[[str], str] = str) -> str | None:
    """'counting' or 'paperwork' when a condition the judge wrote is no condition of ONE project, else None. The judge's conditions stay the judge's: this only takes one out, and by
    construction nothing asked is lost with it. counting: '>=3 satisfactory audits', 'at least 20 banks'; whatever it holds besides the number and what is counted ('urban') stands in
    ANOTHER condition; the caller still has to count it over all projects. paperwork: only the row's sentences on papers hold its words, the rest of the row does not."""
    if not others:  # the only condition stays: a row that asks nothing would be met by everybody
        return None
    plain = figures(_LABEL.sub("", condition))
    have, held = _words(plain), _words(" ".join(others))
    if _A_NUMBER.search(plain):
        return "counting" if not {w for w in have if not w.isdigit()} - _COUNTED - held else None
    if not _A_PAPER.search(condition):  # 'client is a PSU' is a condition, also where the sentence on papers repeats it
        return None
    papers = [flat(p["words"]) for p in got.get("not_asked") or [] if p["why"] == "papers"] if got.get("ok") else []
    rest = flat(row)
    for p in papers:
        rest = rest.replace(p, " | ")
    inside = _words(" ".join(papers) + " proof detail document evidence copy")
    left = have - _words(rest)
    return "paperwork" if left and have <= inside | _words(rest) and left <= inside and left & _words(" ".join(papers)) else None


# ---- the checklist: every phrase of the row is asked or not asked; an error may cost a Meets, never give one ----
LIST_KINDS = ("work", "state", "standard", "count", "amount", "period", "client", "place", "limit", "bidder", "unclear")
WHY = ("papers", "marks", "heading", "explanation")

LIST_SYSTEM = (
    "You cut one condition of an Indian tender into phrases, so that somebody else can tick off each thing that is asked. Copy letter for letter, never change, add or join words. Every meaningful "
    "word of title and text stands in exactly one phrase, either in asked or in not_asked. Reply with one JSON object:\n"
    '{"asked": [{"words": "...", "kind": "work|state|standard|count|amount|period|client|place|limit|bidder", "scope": "each project|all projects|bidder", "of": <number of the entry it narrows>|null, '
    '"either": "a1"|null}], "not_asked": [{"words": "...", "why": "papers|marks|heading|explanation"}]}\n'
    "asked, one entry per thing that could be true or false by itself, however small:\n"
    "- work: a kind of work, system or service; state: completed, live, in operation, received; standard: a technology, standard or certificate asked of the work or the bidder, with its level;\n"
    "- count: how many projects, orders, clients, offices, people, with the number; amount: money asked, with the number; period: years of experience, of existence, or the span looked at, wherever it "
    "stands in the sentence;\n"
    "- client: who the client must be; place: where; bidder: what the bidder itself must be, have or have done (legal form, office, staff, profit);\n"
    "- limit: words that narrow another entry and could make it fail although the rest is true ('from dredging services' of a turnover, 'certified' of welders, 'own' of a yard, 'each', 'single', "
    "'consecutive'); of: that entry's number, counted from 1.\n"
    "- A second condition behind 'and', 'with', 'having' or a comma is an entry of its own, also in the same sentence.\n"
    "- either: for choices ('or', '/'). The letter is the choice, the figure the branch: 'Government / PSU / bank' are a1, a2, a3; entries that belong together in one branch share the mark: 'one yard of "
    "9 acres or two yards of 5 acres each' is 'one yard' b1, 'of 9 acres' b1, 'two yards' b2, 'of 5 acres each' b2. One whole branch is enough. Entries that hold for every branch have null.\n"
    "- scope: 'each project' when every counted project must show it, 'all projects' when projects are counted or taken together, 'bidder' when it is no matter of past projects.\n"
    "not_asked: papers (which papers to attach, what they must state), marks (how marks are given), heading (a title that only repeats what the text asks), explanation (definitions, references, "
    "remarks that ask nothing). When in doubt it is asked.\n"
    "Example. Title: Turnover and yard Text: Firm shall have average turnover of Rs. 9 Crore from dredging services in FY 2021-22 to 2023-24 and must possess own repair yard with 12 certified welders, "
    "as per CA certificate (Form 3)\n"
    '{"asked": [{"words": "average turnover of Rs. 9 Crore", "kind": "amount", "scope": "bidder", "of": null, "either": null}, {"words": "from dredging services", "kind": "limit", "scope": "bidder", '
    '"of": 1, "either": null}, {"words": "in FY 2021-22 to 2023-24", "kind": "period", "scope": "bidder", "of": 1, "either": null}, {"words": "own", "kind": "limit", "scope": "bidder", "of": 5, "either": null}, '
    '{"words": "repair yard", "kind": "bidder", "scope": "bidder", "of": null, "either": null}, {"words": "12", "kind": "count", "scope": "bidder", "of": 8, "either": null}, {"words": "certified", "kind": "limit", '
    '"scope": "bidder", "of": 8, "either": null}, {"words": "welders", "kind": "bidder", "scope": "bidder", "of": null, "either": null}], "not_asked": [{"words": "Turnover and yard", "why": "heading"}, '
    '{"words": "as per CA certificate (Form 3)", "why": "papers"}]}')

# what must not vanish into 'not asked' unless an asked phrase says it too
_WEIGHT = re.compile(r"\d|\b(?:two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|twenty|thirty|fifty|hundred|lakhs?|crores?|years?|months?|only|own|each|every|both|single|same|consecutive|india|state|"
                     r"must|shall\s+have|should\s+have|at\s*least|minimum|not\s+less)\b", re.I)


def checklist(llm: Any, title: str, text: str, parent: str = "", *, model: str | None = None, section: str | None = None) -> dict[str, Any]:
    """{asked: [{n, words, kind, scope, of, either}], not_asked: [{words, why}], ok, problems, tries}. ``either`` 'a1', 'a2': branches of choice a; entries with the same mark belong
    together, one whole branch is enough. ok False: the list is not complete, so nothing may be Meets on its strength."""
    row = row_text(title, text, parent)
    user = f"Title: {' '.join(str(title or '').split())}\nText: {text}" + (f"\nPrinted above it, applies too: {parent}" if parent else "")
    best: dict[str, Any] | None = None
    note = ""
    for attempt in (1, 2, 3):
        raw = llm.json_call("asked_list", LIST_SYSTEM, user + note, model=model or llm.judge_model, max_tokens=3000, section=section)
        if not isinstance(raw, dict):
            continue
        asked = [{"n": n, "words": " ".join(str(a.get("words") or "").split()).strip(" ;,"), "kind": a.get("kind") if a.get("kind") in LIST_KINDS else "unclear",
                  "scope": a.get("scope") if a.get("scope") in ("each project", "all projects", "bidder") else "each project", "of": _number(a.get("of")), "either": m.group(0) if (m := re.match(r"[a-z]\d{1,2}$", str(a.get("either") or "").strip().lower())) else None}
                 for n, a in enumerate((x for x in raw.get("asked") or [] if isinstance(x, dict)), 1)]
        rest = [{"words": " ".join(str(a.get("words") or "").split()).strip(" ;,"), "why": a.get("why") if a.get("why") in WHY else "explanation"} for a in raw.get("not_asked") or [] if isinstance(a, dict)]
        got = {"asked": [a for a in asked if a["words"]], "not_asked": [a for a in rest if a["words"]]}
        bad = _list_problems(row, got)
        if best is None or len(bad) < len(best["problems"]):
            best = {**got, "problems": bad, "tries": attempt}
        if not bad:
            break
        note = "\n\nYour last answer: " + json.dumps(raw, ensure_ascii=False) + "\nWrong with it: " + "; ".join(bad) + ". Give the whole object again, corrected."
    if best is None:
        return {"asked": [], "not_asked": [], "problems": ["no answer"], "tries": 3, "ok": False}
    best["asked"] = [a for a in best["asked"] if not _SAYS_NOTHING.fullmatch(a["words"])]
    marks = {a["either"] for a in best["asked"] if a["either"]}
    for a in best["asked"]:  # one branch alone is no choice: then it is asked
        if a["either"] and not any(m[0] == a["either"][0] and m != a["either"] for m in marks):
            a["either"] = None
    _give_back(best)
    return {**best, "ok": not best["problems"]}


def _list_problems(row: str, got: dict[str, Any]) -> list[str]:
    text, phrases = flat(row), [a["words"] for a in got["asked"] + got["not_asked"]]
    out = [f"not printed in the row like this: '{p}'" for p in phrases if flat(p) not in text]
    if not got["asked"]:
        out.append("asked is empty")
    # by place, not by word: 'awarded' in the heading does not say that the 'awarded' of the sentence was seen. A phrase not asked covers one place only, an asked one every place.
    rest, whole = text, {flat(a["words"]) for a in got["asked"]}
    for p in sorted({flat(p) for p in phrases}, key=len, reverse=True):
        rest = rest.replace(p, " | ", -1 if p in whole else 2 if text.startswith(f"{p} {p}") else 1)  # the title is often printed twice
    rest = re.sub(r"\((?:s|es|ies)\)", " ", rest)  # the plural of 'bidder(s)' is no word of its own
    placed = {w.lower() for a in got["asked"] for w in _WORD.findall(a["words"])}
    left = list(dict.fromkeys(w for w in _WORD.findall(rest) if w.lower() not in placed and (w.lower() not in _LIGHT or w[0].isdigit()) and not re.fullmatch(r"[a-hivx]{1,4}|\d{1,2}[.)]", w.lower())))
    return out + (["words of the row in no phrase: " + ", ".join(left[:16])] if left else [])


_LIGHT = set("a an the of or and in on for to with by from at as is are be been being was were has have had having it its their this that these those which who such any per etc viz then also if when should shall must "
             "may will would can could bidder bidders bidder's tenderer firm agency company agency's required necessary essential mandatory "
             "considered counted eligible experience project projects work works listed below above following mentioned given criteria".split())


_SAYS_NOTHING = re.compile(r"(?:(?:is|are|be|shall|should|must|will|also)\s+)*(?:required|necessary|essential|mandatory|considered|counted|eligible)", re.I)


# words of headings that name no thing: 'Technical Capability', 'Legal Status', 'Manpower Strength'
_HEADING = _words("legal status entity type age vintage duration strength manpower staff profitability financial finance capability capabilities capacity criteria criterion profile standing eligibility eligible "
                  "quality certificate certification registration blacklisting non-blacklisting presence local performance technical general coverage scale size compliance similar sector sectors sectoral covered "
                  "handling handled declaration declarations form preference exception exceptions annual average turnover net worth years year pre-qualification qualification requirement requirements minimum "
                  "evaluation parameter parameters credentials credential details detail part section clause annexure bid tender scoring score marks points business operations operation existence facility facilities "
                  "implemented implementation successfully big")
# a phrase about marks without its words about marks: '5 marks for each completed ERP project of Rs 2 crore' leaves 'completed ERP project of Rs 2 crore'
_ABOUT_MARKS = re.compile(r"\b(?:max(?:imum)?|subject\s+to(?:\s+a)?|up\s*to|upto)\b[^.;,()]{0,25}?\d[\d.]*\s*(?:marks?|points?|pts)\b|\b\d[\d.]*\s*(?:\(\w+\)\s*)?(?:marks?|points?|pts)\b|\b(?:marks?|points?|score)\s*(?:[:=-]|of|as)*\s*\d[\d.]*|"
                          r"[:=-]\s*\d[\d.]*(?=\s*(?:[;,.)]|$))|\bmax(?:imum)?\W+\d+\s+(?:projects?|assignments?|orders?|works?|clients?)\b", re.I)
_MARKS_WORDS = _words("mark marks point points score scores scoring scored slab slabs basis marking max full partial partly nil zero no award awarded awarding given give allot allotted allocated carry carries get gets earn additional extra "
                      "remaining otherwise else proportionate proportionately pro rata complied compliance comply count counts counted counting total criterion considered basis based subject respectively bidder bidders "
                      "client clients order orders contract contracts assignment assignments number numbers equal per cent admissible highest lowest documentary proof proofs committee evaluation evaluated year years yr yrs admissible marked module modules covered below above many how provides provide credential credentials slabwise wise crore crores cr lakh lakhs rs inr upto up sector sectors one two three four five six seven eight nine ten twelve fifteen twenty")
_A_SLAB = re.compile(r"^\W*(?:(?:up\s*to|above|below|more\s+than|less\s+than|at\s*least|minimum|between|from|any|>=|<=|[<>\u2265\u2264])\s*)*\d+(?:\s*(?:-|\u2013|to|and|&)\s*[<>]?=?\s*\d+)?(?:\s*(?:\+|or\s+more|and\s+above|or\s+above))?\s*(?=[A-Za-z])", re.I)


_LIMIT_FIGURE = re.compile(r"\d[\d,.]*\s*(?:crores?|cr\b|lakhs?|lacs?|%|branches|users|beds|months?)|\b(?:last|past|previous|preceding)\s+(?:\w+\s+)?\(?\d+\)?\s+(?:\w+\s+)?years?", re.I)


_LIST_NO = re.compile(r"(?:^|(?<=[;:,\n ]))\(?(?:[ivx]{1,4}|[a-h]|\d{1,2})[.)]\s+(?=\S)|\bi\.\s?e\.", re.I)


def _restricts(marks: str) -> bool:
    """Does a phrase filed under 'marks' also say which projects count? '10 marks per project under a single work order' does, '1-2 projects: 5, 3 or more: 10' does not."""
    marks = _LIST_NO.sub(" ", marks)
    rest = _ABOUT_MARKS.sub(" ; ", marks)
    rest = " ".join(_A_SLAB.sub("", x) for x in re.split(r"[;|\n]", rest))
    figure = _LIMIT_FIGURE.search(rest) and re.search(r"\b(?:projects?|orders?|contracts?|works?|assignments?|each|per)\b", rest, re.I)  # 'up to Rs 5 Cr: 5 marks' is a slab
    return bool(figure) or bool({w for w in _words(rest) if not w[0].isdigit()} - _MARKS_WORDS)


_OPENING = re.compile(r"[^.;:]{0,70}\b(?:should|shall|must|has\s+to|have\s+to|may|will)(?:\s+(?:also|have|be|show|possess|submit|itself|been|executed)){0,4}\s*[-:]?|\(?\s*rupees\b[^()]*\)?|\(?\w{1,3}[.)]?|[\d.]+", re.I)


def _give_back(got: dict[str, Any]) -> None:
    """A phrase filed as not asked that says something no asked phrase says goes back to the asked ones as 'unclear': a heading that names a thing ('Live implementation in urban co-op
    banks' over a text that only counts them), an explanation with a number, a place or a limiting word, a paper that asks for a number of clients."""
    said = _words(" ".join(a["words"] for a in got["asked"]))
    for a in list(got["not_asked"]):
        new = _words(a["words"]) - said
        if a["why"] == "marks" and new and _restricts(a["words"]):  # by the words no asked phrase has
            left = " ".join(w for w in _WORD.findall(_ABOUT_MARKS.sub(" ", _LIST_NO.sub(" ", a["words"]))) if _words(w) - said - _MARKS_WORDS and not w[0].isdigit())
            if left or _LIMIT_FIGURE.search(_ABOUT_MARKS.sub(" ", a["words"])):
                got["not_asked"].remove(a)
                got["asked"].append({"n": max([x["n"] for x in got["asked"]], default=0) + 1, "words": a["words"], "kind": "unclear", "scope": "each project", "of": None, "either": None})
            continue
        if not new or _OPENING.fullmatch(a["words"]):
            continue
        if a["why"] == "heading" and {w for w in new if not w.isdigit()} - _HEADING or a["why"] == "explanation" and _WEIGHT.search(a["words"]) \
                or a["why"] == "papers" and _A_NUMBER.search(a["words"]):  # 'go-live certificates from at least ten clients'
            got["not_asked"].remove(a)
            got["asked"].append({"n": max([x["n"] for x in got["asked"]], default=0) + 1, "words": a["words"], "kind": "unclear", "scope": "each project", "of": None, "either": None})


_LEFT_SYSTEM = (
    "One row of a tender's marking table was turned into questions about the bidder; papers answered them with yes. Some words of the row stood in no question. Decide for these words only: does the row ask "
    "the bidder for ANYTHING MORE with them than the questions already asked?\n"
    "They ask for more when they name, restrict or exclude something about what the bidder must be, have, show or have done: a kind of work, client, staff, product, paper or issuer, a place, a period, a date, a "
    "size, a quality, an 'only', a 'not', an exception, a thing that is also required, or how much of something is needed. A sentence about marks asks for more when it says what does not count or what must "
    "be true to earn them, unless a question says the same.\n"
    "They ask for nothing more only when they\n"
    "- 'marks': say how many marks are given, added, shared or capped, or that nothing is given to a bidder who does not meet what the questions ask;\n"
    "- 'repeats': say again, in the same or other words, what a question asks (give its number);\n"
    "- 'procedure': say what the committee or the bidder does with the bid, not what the bidder must have.\n"
    "When a word could be meant both ways it asks for more. Copy the words of the row exactly, as whole phrases; every word of the list must stand in one of your phrases.\n"
    'Reply with one JSON object: {"more": [{"words": "...", "asks": "..."}], "nothing_more": [{"words": "...", "why": "marks|repeats|procedure", "question": 1}]}')


# words that ask for something whoever is asked about them: who issues, accepts or registers, what is left out, whose it is
_NEVER_LEFT = re.compile(r"\b(?:issu\w+|empanel\w*|accredit\w*|approv\w*|authori[sz]\w*|recogni[sz]\w*|registered|affiliat\w*|audited|attested|notari[sz]\w*|exclu\w*|except\w*|unless|other\s+than|outside|own|abroad|foreign|"
                         r"government|govt|private|public|state|central|national|international|sub-?contract\w*|joint|consortium|partner|parent|subsidiary|group|single|consecutive|continuous\w*|live|running|operational)\b", re.I)


def _is_a_name(word: str, row: str) -> bool:
    """'NABCB', 'Goa': an abbreviation, or a word printed with a capital in the middle of a sentence and never without one."""
    if re.fullmatch(r"[A-Z][A-Z0-9&.-]+", word):
        return True
    inside = re.findall(rf"(?<=[a-z,] ){re.escape(word)}\b", row)
    return word[:1].isupper() and bool(inside) and not re.search(rf"\b{re.escape(word.lower())}\b", row)


def leftover_asks_nothing(llm: Any, row: str, questions: list[str], left: list[str], *, section: str | None = None) -> bool:
    """May the words that stood in no question be left alone? Only when both models, each on its own, say that they ask for nothing more and account for every one of them. Anything else (no answer, a
    demand, a word missing, a question number that does not exist, a figure with its unit, a name, a word such as 'issued', 'approved', 'except', 'own') is no: the row is held as before."""
    if not left or not questions or any(n in _numbers(m.group(0)) for m in _LIMIT_FIGURE.finditer(row) for n in left if n[:1].isdigit()) or \
            any(_NEVER_LEFT.search(w) or _is_a_name(w, row) for w in left):
        return False
    listed = "\n".join(f"{n}. {q}" for n, q in enumerate(questions, 1))
    user = f"Row:\n{row}\n\nQuestions already answered with yes:\n{listed}\n\nWords that stood in no question: {', '.join(left)}"
    for model in dict.fromkeys((llm.fast_model, llm.judge_model)):
        got = llm.json_call("asked_left", _LEFT_SYSTEM, user, model=model, max_tokens=900, section=section)
        if not isinstance(got, dict) or not isinstance(got.get("nothing_more"), list) or got.get("more") != []:
            return False
        phrases = []
        for x in got["nothing_more"]:
            if not isinstance(x, dict) or flat(x.get("words")) not in flat(row) or x.get("why") not in ("marks", "repeats", "procedure"):
                return False
            if x["why"] == "repeats" and not (isinstance(x.get("question"), int) and not isinstance(x["question"], bool) and 1 <= x["question"] <= len(questions)):
                return False
            phrases.append(flat(x["words"]))
        have = set(re.findall(r"[a-z]+|\d[\d,.]*\d|\d", " ".join(phrases)))
        if any(not set(re.findall(r"[a-z]+|\d[\d,.]*\d|\d", flat(w))) <= have for w in left):
            return False
    return True


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d[\d,.]*\d|\d", text))
