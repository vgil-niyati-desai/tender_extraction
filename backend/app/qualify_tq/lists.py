"""Rows that ask for past work covering a LIST of things ('all modules', 'each of the following', '1 mark for each of').

The matcher asks one question about the whole list, with the things as alternatives ('A, B or C'): every project then says, with
quoted words, which of them it shows, and code counts them. The question is the ROW'S OWN CONDITION with the list put where the
row says 'all', 'each' or 'the above': 'proven live integration with all' becomes 'proven live integration with RBI, NPCI or
UIDAI'. Dropping 'live integration' would let any mention of a name count.

Two ways to build it, in this order: a rule for the plain wordings, else one LLMThing call. Whatever the model writes is checked
against the row: every thing printed there and none left out, no word the row does not use, no condition lost. A reading that
fails the check is not used.
"""
from __future__ import annotations

import re
from typing import Any

from . import items as I
from . import scheme as S

SLOT = "{LIST}"

# ---------------------------------------------------------------- words

_GLUE = set("a an the of or and in on for to with by from at as is are be been being has have had having was were it its his their "
            "them they this that these those which who whose where when what whether there here same such any some one ones not no nor "
            "if else than then so also only just but per via into onto over under upto up out do does did done should shall must may "
            "might will would can could need needs needed bidder bidders tenderer agency firm company vendor applicant party own "
            "past previous prior experience experienced proven project projects work works etc eg ie viz namely including include "
            "includes included covering cover covers covered like using use used provide provided following below above mentioned "
            "listed said given stated aforesaid all each every both entire complete whole full set suite list various respective "
            "minimum min atleast least maximum max nos number".split())
# nouns that only call the things a list, words of the marking rule and of the proof: they may be dropped
_LIST_NOUN = set("module modules system systems subsystem subsystems sub-systems item items service services function functions "
                 "functionality functionalities component components feature features channel channels tool tools area areas solution "
                 "solutions category categories block blocks building state states language languages application applications "
                 "portal portals data gateway gateways regulator regulators standard standards name names type types kind kinds "
                 "product products option options".split())
_MARKING = set("mark marks marking marked point points score scores scoring scored award awarded awarding allot alloted allotted "
               "weightage evaluation evaluated proportionate proportionately pro-rata prorata otherwise zero nil partial half "
               "qualifying subject yes certificate certificates proof document documents copy copies letter letters".split())
# how many of the things are needed is counted in code, so the sentence may leave these out (but never add them)
_HOW_MANY = set("two three four five six seven eight nine ten eleven twelve required requires get gets given must".split())
_WORD = re.compile(r"[A-Za-z][A-Za-z\-]*[A-Za-z]|\d[\d,.]*\d|\d")


def _stem(w: str) -> str:
    w = w.lower().strip("-")
    for end in ("ations", "ation", "ating", "ated", "ates", "ions", "ing", "ion", "ies", "ed", "es", "e", "s", "y"):
        if w.endswith(end) and len(w) - len(end) >= 4:
            return w[: -len(end)]
    return w


def _words(text: str) -> list[str]:
    return [w for w in _WORD.findall(text or "")]


def _flat(text: str) -> str:
    return " ".join(str(text or "").split()).lower()


def join(things: list[str]) -> str:
    """'A, B or C': the matcher reads this as alternatives. A thing's own commas would split it."""
    clean = [re.sub(r"\s*,\s*", " ", t) for t in things]
    return clean[0] if len(clean) == 1 else f"{', '.join(clean[:-1])} or {clean[-1]}"


# ---------------------------------------------------------------- the check


def problems(row_text: str, things: list[str], asked: str) -> list[str]:
    """Why a (things, sentence) reading must not be used; empty when it stands. ``row_text`` is the row's title and text."""
    row = _flat(row_text)
    out = []
    if len({_flat(t) for t in things}) != len(things) or len(things) < 2:
        return ["fewer than two different things"]
    out += [f"not printed in the row: {t}" for t in things if _flat(t) not in row]
    if out:
        return out
    if asked.count(SLOT) != 1:
        return [f"the sentence must hold {SLOT} once"]
    left = _left_out(row_text, things)
    if left:
        out.append(f"part of the printed list is left out: {left}")
    known = {_stem(w) for w in _words(row_text)}
    added = [w for w in _words(asked.replace(SLOT, " ")) if w.lower() not in _GLUE and _stem(w) not in known]
    if added:
        out.append("words the row does not use: " + ", ".join(dict.fromkeys(added)))
    marks = [w for w in _words(asked.replace(SLOT, " ")) if w.lower() in _MARKING and w.lower() not in ("standard",)]
    if [w for w in marks if w.lower().startswith(("mark", "score", "point", "award", "allot", "zero", "nil", "otherwise"))]:
        out.append("speaks of marks")
    lost = lost_conditions(row_text, things, asked)
    if lost:
        out.append("conditions lost: " + ", ".join(lost))
    return out


def _spans(text: str, things: list[str]) -> list[tuple[int, int]]:
    """Where the things stand as one printed list: the tightest run of all of them, in any order."""
    low = text.lower()
    best: list[tuple[int, int]] = []
    first = [m.start() for m in re.finditer(re.escape(things[0].lower()), low)]
    for at in first or [0]:
        spans = []
        for t in things:
            hits = [m.span() for m in re.finditer(r"\s+".join(map(re.escape, t.lower().split())), low)]
            if not hits:
                return []
            spans.append(min(hits, key=lambda h: abs(h[0] - at)))
        spans.sort()
        if not best or spans[-1][1] - spans[0][0] < best[-1][1] - best[0][0]:
            best = spans
    return best


def _left_out(text: str, things: list[str]) -> str:
    """Words printed between the things that belong to none of them: an item the reading dropped or cut short."""
    spans = _spans(text, things)
    gaps = [text[a[1]:b[0]] for a, b in zip(spans, spans[1:])]
    extra = [w for g in gaps for w in _words(re.sub(r"\(?\b(?:[ivx]{1,4}|[a-h]|\d{1,2})\)", " ", g))
             if w.lower() not in _GLUE and not re.fullmatch(r"[ivx]{1,4}|[a-h]|\d{1,2}", w.lower())]
    return " ".join(extra)[:80]


def _condition_text(title: str, body: str) -> str:
    """The row's text without the clauses that only give marks."""
    return I.strip_marking(body) or title


def lost_conditions(row_text: str, things: list[str], asked: str) -> list[str]:
    """Content words of the row's own condition (its text without marking clauses) that the sentence dropped."""
    title, _, body = row_text.partition("\n")
    text = _condition_text(title, body)
    for t in sorted(things, key=len, reverse=True):
        text = re.sub(r"\s+".join(map(re.escape, t.split())), " ", text, flags=re.I)
    have = {_stem(w) for w in _words(asked)}
    skip = _GLUE | _LIST_NOUN | _MARKING | _HOW_MANY
    return list(dict.fromkeys(w for w in _words(text) if w.lower() not in skip and not re.fullmatch(r"\d{1,2}|[ivx]{1,4}|[a-h]", w.lower())
                              and _stem(w) not in have))


# ---------------------------------------------------------------- the rule: the plain wordings

_LISTED = r"(?:above|below|following|listed|said|these|those|required|mentioned|given|stated)"
_THING_NOUN = r"(?:modules?|(?:sub-?)?systems?|items?|services?|channels?|components?|integrations?|features?|functions?|tools?)"
_ALL_WORDS = re.compile(rf"\b(?:all|each|every\s+one|any)\b(?:\s+(?:of|the|{_LISTED}))*(?:\s+{_THING_NOUN})?(?:\s+(?:{_LISTED}|above))*"
                        r"(?=\s*(?:[.,;]|$|\b(?:is|are|was|were|has|have|had|been|being|be|implemented|integrated|and|in|for|with|on|to)\b))",
                        re.I)


def printed_list(text: str) -> list[str]:
    """The things of a plainly printed list of at least three: in brackets, after a colon, or a comma list that is the text itself.
    [] when it is not plain: an item too long to be a name, or a last item that may be two ('X, Y & Z')."""
    m = re.search(r"\(([^()]*,[^()]*,[^()]*)\)", text) or \
        re.search(rf"\b{_THING_NOUN}\s*(?:are|is|as\s+follows)?\s*:\s*([^.;]+)", text, re.I)
    raw = m.group(1) if m else re.split(r"\.\s|\n", text)[0]
    raw = re.sub(r"\b(?:e\.g\.?|such\s+as|like|viz\.?)\s*,?", "", re.sub(r"\betc\b\.?", "", raw, flags=re.I), flags=re.I)
    got = [" ".join(re.sub(r"^\s*(?:and|&|or)\s+", "", x, flags=re.I).split()).strip(" .") for x in raw.split(",")]
    got = [x for x in got if x]
    plain = len(got) >= 3 and all(len(x.split()) <= 5 and ":" not in x for x in got) and not re.search(r"\s(?:and|&|or)\s", got[-1], re.I)
    return got if plain else []


_BEFORE_SLOT = re.compile(r"\b(?:(?:the|a|an)\s+)?(?:(?:complete|entire|whole|full)\s+(?:data\s+)?(?:set|suite|range|list)(?:\s+listed)?(?:\s+of)?|both|(?:all|each|every\s+one|any)"
                          rf"(?:\s+(?:of|the|two|three|four|five|six|seven|eight|nine|ten|\d+|{_LISTED}))*(?:\s+{_THING_NOUN})?)\s*[:\-]?\s*(?=\{{LIST\}})", re.I)


def tidy(asked: str, things: list[str]) -> str:
    """The model's sentence with the list as the slot: it often writes the things out (in braces or not) or leaves 'all the above'
    where they stand. 'all four {LIST}' becomes '{LIST}'."""
    asked = " ".join(str(asked or "").split()).strip(" .")
    if SLOT not in asked:
        braces = re.search(r"\{[^{}]*\}", asked)
        spans = _spans(asked, things) if things else []
        if braces and all(t.lower() in braces.group(0).lower() for t in things):
            asked = asked[:braces.start()] + SLOT + asked[braces.end():]
        elif spans and not _left_out(asked, things):
            asked = asked[:spans[0][0]] + SLOT + asked[spans[-1][1]:]
        elif len(_ALL_WORDS.findall(asked)) == 1:
            asked = _ALL_WORDS.sub(SLOT, asked)
    return " ".join(_BEFORE_SLOT.sub("", asked).split())


def by_rule(title: str, body: str) -> dict[str, Any] | None:
    """'<condition> with all' / 'all modules <condition>': the printed list takes the place of 'all'."""
    things = printed_list(f"{title}\n{body}")
    text = _condition_text(title, body)
    m = _ALL_WORDS.search(text) if things else None
    if not m or len(_ALL_WORDS.findall(text)) != 1:
        return None
    asked = re.sub(r"^\s*(?:if|when|whether)\s+", "", " ".join((text[:m.start()] + SLOT + text[m.end():]).split()), flags=re.I)
    return None if problems(f"{title}\n{body}", things, asked) else {"things": things, "asked": asked, "source": "rule"}


# ---------------------------------------------------------------- the model's reading, checked

_SYSTEM = (
    "You read one row of a tender's technical marking table. Some rows ask the bidder for past work that covers a LIST of things "
    "(modules, systems, services, regulators, standards, places, languages ...), each of which must be shown. If this row does, write:\n"
    "- 'things': every item of the list, copied letter for letter, without its number or bullet, an item's own '&' or brackets kept; "
    "none left out, 'etc.' ignored.\n"
    f"- 'asked': ONE phrase with the row's own condition, holding {SLOT} exactly once where the things stand, e.g. 'proven live "
    f"integration with {SLOT}', '{SLOT} implemented for a municipal body and in use for one year'. Use the row's own words. Keep EVERY "
    "condition: what was done (integrated, implemented, migrated, audited ...), its state (live, in production, operational, handed "
    "over), what it was done to or with, the kind of client, the place, the standard, the period and the scale. Leave out: marks and how "
    "they are given, how MANY of the things are needed ('all', 'any three', 'at least 4 of'), the papers to submit, and 'the bidder "
    "should have'.\n"
    "Not such a list, answer 'things': [] and 'asked': null: papers to submit as proof; the activities of one job (design, development, "
    "testing); kinds of client joined by 'or' or '/'; certificates the bidder itself holds; the bidder's own offices, turnover or staff; "
    "financial years; marks slabs; topics of a presentation or plan.\n"
    'Reply with one JSON object: {"things": ["..."], "asked": "..."}')

_EACH = re.compile(r"\b(?:both|all|each|every|per)\b", re.I)
_MAYBE = re.compile(r"\b(?:all|each|every|both|entire|complete|following|below|above|mentioned)\b|[,;/&\n].*[,;/&\n]|\([^()]*,[^()]*\)", re.I | re.S)


def ask(llm, title: str, body: str, *, model: str | None = None, section: str | None = None) -> dict[str, Any] | None:
    """The model's reading when it stands the check, with one second try that names what was wrong; else None. {'things': []} when
    the model says that the row asks for no list."""
    user = f"Title: {title}\nText: {body[:2500]}"
    note = ""
    for _ in range(2):
        got = llm.json_call("tq_list", _SYSTEM, user + note, model=model or llm.fast_model, max_tokens=500, section=section)
        if not isinstance(got, dict):
            return None
        things = [re.sub(r"^(?:and|&|or)\s+", "", " ".join(str(t).split()).strip(" .;,"), flags=re.I) for t in got.get("things") or [] if str(t).strip()]
        if not things or (len(things) == 2 and not _EACH.search(f"{title}. {body}")):
            # 'integration with A and B' is one condition with two parts; as a list, two half-fitting projects would make it whole
            return {"things": [], "asked": None, "source": "llm"}
        asked = tidy(got.get("asked"), things)
        bad = problems(f"{title}\n{body}", things, asked)
        if not bad:
            return {"things": things, "asked": asked, "source": "llm"}
        note = f"\n\nYour last answer was {{'things': {things}, 'asked': '{asked}'}}. Wrong with it: {'; '.join(bad)}. Correct it."
    return None


def read(title: str, body: str, llm=None, section: str | None = None) -> dict[str, Any] | None:
    """{things, asked, source} or None when the row asks for no list or none could be read safely."""
    title, body = " ".join(str(title or "").split()), str(body or "").strip()
    got = by_rule(title, body)
    if got is None and llm is not None and llm.enabled and _MAYBE.search(f"{title}\n{body}"):
        got = ask(llm, title, body, section=section)
    return got if got and got["things"] else None


def question(got: dict[str, Any], names: dict[str, str] | None = None) -> str:
    """The requirement the matcher is asked, the things as alternatives. ``names``: a shorter name per thing, when wanted."""
    text = got["asked"].replace(SLOT, join([(names or {}).get(t, t) for t in got["things"]]))
    return text[:1].upper() + text[1:].rstrip(" .") + "."
