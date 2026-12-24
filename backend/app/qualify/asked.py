"""Every word and number of a staff row is one of three things: used by a check, known to ask nothing, or named as open. Nothing is dropped.

``role`` reads the words of a row about one role: what its years and projects are tied to, and what is left over. ``left_of_headcount`` does the same for a number of
people. The lists here hold only words that ask nothing. A word that is missing from them keeps a row from Meets and is named; it can never make one."""
from __future__ import annotations

import re
from typing import Any, Iterable

_UNITS = {w: n for n, w in enumerate(("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"), 1)}
_TENS = {w: n * 10 for n, w in enumerate(("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"), 2)} | {"fourty": 40}
_WORD = "(?:" + "|".join([*(f"{t}(?:[\\s-]+(?:{'|'.join(list(_UNITS)[:9])}))?" for t in _TENS), *sorted(_UNITS, key=len, reverse=True)]) + ")"
N = rf"(?:\d+(?:\.\d+)?|{_WORD})"
NUMBER = re.compile(rf"(?<![\w.])(?:{N})(?![\w]|\.\d)", re.I)
_PAIR = rf"(?P<n>{N})(?:\s*\(\s*(?P<m>{N})\s*\))?"
SPAN = re.compile(rf"(?<![\w.])(?:{_PAIR}\s*(?:\+|plus\b|or\s+more\b|and\s+above\b)?(?:\s*(?:-|–|to)\s*{N})?\s*(?:\+\s*)?(?:completed\s+|full\s+|calendar\s+)?(?P<u>years?|yrs?|months?|decades?)\b|(?P<a>an?|half\s+a)\s+(?P<ua>decade|year)\b)['’.]?", re.I)
_WINDOW = re.compile(r"\b(?:last|past|previous|preceding|recent|every|within|next|age|aged|old|below|under|than\s+age)\s*$", re.I)


def number(word: str) -> float:
    word = word.lower().strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", word):
        return float(word)
    return float(sum(_TENS.get(w) or _UNITS.get(w) or 0 for w in re.split(r"[\s-]+", word)))


def _years(m: re.Match) -> float:
    if m.group("a"):
        return (10.0 if m.group("ua").lower() == "decade" else 1.0) * (0.5 if m.group("a").lower().startswith("half") else 1.0)
    n = max(number(x) for x in (m.group("n"), m.group("m")) if x)
    unit = m.group("u").lower()
    return n / 12 if unit.startswith("month") else n * 10 if unit.startswith("decade") else n


def years_in(words: str) -> float | None:
    """The most years a text names; 0 when it holds no number at all, None when it holds one that is no understood number of years."""
    found = [_years(m) for m in SPAN.finditer(words)]
    rest = SPAN.sub(" ", words)
    if NUMBER.search(rest) or re.search(r"\d|\b(?:several|many|multiple|few|dozens?|scores?)\b", rest, re.I):
        return None
    return max(found, default=0.0)


_THING = r"(?:projects?|implementations?|assignments?|roll-?outs?|life\s?-?cycles?|deployments?)"
_NOT_A_THING = r"(?!\s+(?:managers?|leads?|leaders?|directors?|co-?ordinators?|engineers?|heads?|management|staff|experience|office|personnel|team))"
PROJECT = re.compile(rf"\b{_THING}\b{_NOT_A_THING}", re.I)


def projects_in(words: str) -> int | None:
    """How many projects a condition asks: the one number it names, two for a bare plural, one for a bare singular; None when it is not clear ('several', two different numbers)."""
    rest = SPAN.sub(" ", words)
    if re.search(r"\b(?:several|many|multiple|various|numerous|few|dozens?|scores?)\b", rest, re.I):
        return None
    rest = re.sub(rf"({N})\s*\(\s*({N})\s*\)", lambda m: f" {max(number(m.group(1)), number(m.group(2))):g} ", rest, flags=re.I)
    rest = re.sub(rf"({N})\s*(?:-|–|to)\s*{N}(?=\s)", r"\1", rest, flags=re.I)
    rest = re.sub(r"(?:\bRs\.?|₹|\bINR)\s*[\d.,]+\s*(?:crores?|cr|lakhs?|lacs?)?\b|\b[\d.,]+\s*(?:crores?|cr|lakhs?|lacs?)\b", " ", rest, flags=re.I)
    found = {number(m.group(0)) for m in NUMBER.finditer(rest)}
    if len(found) > 1 or re.search(r"\d", NUMBER.sub(" ", rest)) or any(f != int(f) or f < 1 for f in found):
        return None
    if found:
        return int(found.pop())
    return 2 if re.search(r"\b(?:projects|implementations|assignments|roll-?outs|life\s?-?cycles|deployments)\b", rest, re.I) else 1


# ---------------------------------------------------------------- words that ask nothing

_GRAMMAR = """a an the of and or to for by with who whose which that is are be been has have had having shall should must will would may can it its their his her he she they them this these those as at from on in into
each every all both per any one such also same other following above given least minimum min at-least atleast not less than more over exceeding upto s eg ie viz etc no nos number numbers namely i e"""
_BIDDER = """bidder bidders agency company firm vendor applicant tenderer contractor propose proposes proposed proposing provide provides provided depute deploy deployed deploying deployment nominate nominated engage
appoint appointed identify name named names offer offered assign assigned submit needs need needed require requires required requirement requirements person persons candidate candidates resource resources personnel
position positions post posts role roles profile key staff member members people manpower team dedicated full time fulltime full-time possess possesses possessing hold holds holding individual individuals"""
_YEARS = "year years yr yrs experience experiences experienced exp work working worked total overall professional cumulative general completed months month decade"
NOTHING = set(f"{_GRAMMAR} {_BIDDER}".split())
PAPERS = set("""submit submits submitted enclose enclosed attach attached furnish furnished upload uploaded copy copies cv cvs resume resumes curriculum vitae hr certificate certificates self self-declaration declaration undertaking proof proofs
supporting document documents documentary evidence relevant letter letterhead signed bid tender proposal along format prescribed annexure annexures form list""".split())  # what a sentence about papers may say; read by the check of the proof
_PAPERS = re.compile(r"\b(?:submit\w*|enclos\w+|attach\w*|furnish\w*|upload\w*|cop(?:y|ies)\s+of|supporting\s+documents?|documentary\s+(?:evidence|proof)|undertaking|self[\s-]*declaration)\b", re.I)
_WHO_COUNTS = re.compile(r"\b(?:group|sister|parent|subsidiar\w+|associates?|affiliat\w+|holding)\b|\bsame\s+person\b|\bone\s+person\b", re.I)  # read by staff.whose_staff and _ROLES_MAY_SHARE


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[A-Za-z0-9)\]])(?<!\bRs)(?<!\bNo)(?<!\bNos)(?<!\bmin)(?<!\bMin)(?<!\bapprox)[.;]\s+(?=[A-Z(\d]|or\b)|;|\n", text) if s and s.strip(" .;,")]


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z][A-Za-z'’&+#/-]*|\d[\d.,]*", text)


def left(text: str, known: Iterable[str] = ()) -> list[str]:
    """The words and numbers of a text that are not known to ask nothing."""
    known = NOTHING | {k if k == "IT" else k.lower() for k in known}
    asks = lambda x: "IT" not in known if x == "IT" else x.lower() not in known  # noqa: E731  ('IT' is a field, 'it' is a word)
    return [w for w in _words(text) if any(asks(x) for x in re.split(r"[/&'’-]+", w.strip(".,'’")) if x)]


def _phrase(role: str) -> str:
    return r"\b" + r"[\s/-]+".join(re.escape(w) for w in re.findall(r"[\w&+#.]+", role)) + r"(?:s|es)?\b"


def _own(sentence: str, role: str, others: list[str]) -> str | None:
    """The part of a sentence about this role: '§' stands for it, '¤' for another role. None when it speaks of another role only."""
    said = re.sub(_phrase(role), " § ", sentence, flags=re.I)
    for o in sorted(others, key=len, reverse=True):
        said = re.sub(_phrase(o), " ¤ ", said, flags=re.I)
    if "¤" not in said:
        return said
    if "§" not in said:
        return None
    if re.search(r"\b(?:each|all|both|every)\b", said, re.I):
        return said
    at = said.index("§")
    after, before = said.find("¤", at), said.rfind("¤", 0, at)
    begins = max([before + 1, *(before + 1 + m.end() for m in re.finditer(r",|\band\b|\bwith\b", said[before + 1:at]))]) if before >= 0 else 0  # 'a ¤ on its payroll and a §'
    return said[begins:after if after >= 0 else len(said)]


def own_text(text: str, role: str, others: list[str]) -> str:
    """What a row says about one role, in the tender's words, other roles left out."""
    out = [(s, own) for s in sentences(text) if (own := _own(s, role, others)) is not None]
    return ". ".join(" ".join(own.replace("§", role).replace("¤", "[another role, judged apart]").split()) for _, own in out)


_CUT = re.compile(r"(?P<c>,|\s+and\s+|\s+with\s+|\s+who\s+|\s+having\s+|\bof\s+which\b|\bout\s+of\s+which\b|\bincluding\b|\(|\)|:)", re.I)
_IN_ROLE = re.compile(r"\b(?:as|in)\s+(?:an?\s+|the\s+)?(?:(?:same|this|that)\s+)?(?:§|(?:role|position|capacity|post)\b(?:\s+of\s+(?:an?\s+|the\s+)?§)?)", re.I)
_AFTER = re.compile(r"\bpost[\s-]*(?:qualification|graduation|degree)|\bafter\s+(?:graduat|qualif|obtaining|passing|completing)", re.I)
_TIED_ON = re.compile(r"^\W*(?:in|with|on|of|all|mostly|preferably|working|handling|managing|especially|within|out\s+of\s+which|at)\b", re.I)


def role(text: str, name: str, count: Any, years_field: Any, others: list[str], used: list[str], known: Iterable[str] = (), scored: bool = False) -> dict[str, Any]:
    """What the words of a row ask of one role: {total, in_role: years; field, projects: [{words, need}] (need None: not understood); unread: [words]}. ``used``: texts that have checks of
    their own (certificates, degrees); ``known``: further words that ask nothing here. ``years_field`` is the number the row gives beside its words: when the words do not
    print it, it is held against the role itself, the strictest reading."""
    out: dict[str, Any] = {"total": 0.0, "in_role": 0.0, "field": [], "projects": [], "unread": []}
    printed, known = False, {*known, *_YEARS.split()}
    known_here = known
    for sentence in sentences(text):
        said = _own(sentence, name, others)
        if said is None or _WHO_COUNTS.search(sentence):
            continue
        known = {*known, *PAPERS} if _PAPERS.search(sentence) and not SPAN.search(sentence) else known_here
        for u in sorted((u for u in used if u.strip()), key=len, reverse=True):
            said = re.sub(rf"(?<!\w){re.escape(u.strip())}(?!\w)", " ", said, flags=re.I)
        said = re.sub(rf"({N})\s*\(\s*({N})\s*\)", lambda m: f"{max(number(m.group(1)), number(m.group(2))):g}", said, flags=re.I)  # 'five (5)'
        said = re.sub(r"\b(?:for|to|in|on)\s+(?:the|this)\s+(?:proposed\s+)?project\b", " ", said, flags=re.I)
        if scored:  # the marks of the row have a check of their own
            said = re.sub(r"\s*[:=–-]\s*\d+(?:\.\d+)?\s*(?:marks?|points?)?\W*$|\b\d+(?:\.\d+)?\s*(?:marks?|points?)\b(?:\s+each\b)?", " ", said, flags=re.I)
        if count and (m := re.search(rf"(?<![\w.]){_PAIR}\s*(?:nos?\.?\s*(?:of\s+)?)?(?=§)|(?<=§)\W*{_PAIR.replace('<n>', '<n2>').replace('<m>', '<m2>')}(?=\s*(?:nos?\b|\W*$))", said, re.I)) and \
                {number(x) for x in m.groups() if x} == {float(count)}:
            said = said[:m.start()] + " " + said[m.end():]
        # clauses with the word that cut them off; a clause without years that hangs on one before it ('..., all in banking') belongs to it
        cuts = [0, *(c.start() for c in _CUT.finditer(said)), len(said)]
        clauses = [said[a:b] for a, b in zip(cuts, cuts[1:]) if said[a:b].strip(" ,():")]
        joined: list[str] = []
        for c in clauses:
            bare = c.strip(" ,():")
            if joined and c.startswith(",") and PROJECT.search(c) and not NUMBER.search(SPAN.sub(" ", c)) and NUMBER.search(SPAN.sub(" ", joined[-1])):
                joined[-1] += c  # '5 large, complex projects'
                continue
            hangs = joined and SPAN.search(joined[-1]) and not SPAN.search(c) and not PROJECT.search(c) and _TIED_ON.search(re.sub(r"^\W*(?:and\s+)?", "", c)) and left(bare.replace("§", " "), known)
            if hangs:
                joined[-1] += c
            else:
                joined.append(c)
        for c in joined:
            clause = " ".join(c.strip(" ,():").split())
            words = " ".join(clause.replace("§", name).replace("¤", "another role").split())
            spans = list(SPAN.finditer(clause))
            if PROJECT.search(clause) and not (spans and re.search(r"\bprojects?\s+experience\b", clause, re.I)):
                out["projects"].append({"words": words, "need": projects_in(clause.replace("§", " "))})
                if not spans:
                    continue
            if not spans:
                if left(clause.replace("§", " ").replace("¤", " "), known):
                    out["unread"].append(words)
                continue
            if any(_WINDOW.search(clause[:m.start()]) or re.match(r"\s*(?:old|of\s+age)\b", clause[m.end():], re.I) for m in spans) or _AFTER.search(clause):
                out["unread"].append(words)
                continue
            n = max(map(_years, spans))
            printed = printed or n == years_field
            rest = SPAN.sub(" ", clause)
            tied = _IN_ROLE.search(rest)
            if tied:
                rest = rest[:tied.start()] + " " + rest[tied.end():]
            if left(rest.replace("§", " ").replace("¤", " "), known):
                out["field"].append({"words": words, "need": n})
            elif tied:
                out["in_role"] = max(out["in_role"], n)
            else:
                out["total"] = max(out["total"], n)
    if years_field and not printed:
        out["in_role"] = max(out["in_role"], float(years_field))
    return out


# ---------------------------------------------------------------- a number of people

_DATE = r"(?:\d{1,2}(?:st|nd|rd|th)?[\s./-]*(?:day\s+of\s+)?(?:\d{1,2}|[A-Za-z]{3,9})[\s./,-]+\d{2,4}|[A-Za-z]{3,9}\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})"
_NO_FURTHER = re.compile(  # whole phrases that ask nothing more of the people counted; each is cut out as it stands and nothing behind it
    r"\b(?:on|under|in)\s+(?:its|the|their|his|our|bidder['’]?s?|company['’]?s?|firm['’]?s?|own|direct|\s)*(?:pay\s?rolls?|rolls?)(?:\s+of\s+(?:the\s+)?(?:bidder|company|firm))?\b|"
    rf"\b(?:as\s+)?(?:on|of)\s+{_DATE}|\b(?:as\s+)?(?:on|of|at)\s+(?:the\s+)?(?:last\s+|due\s+|closing\s+)?(?:date|day|time)(?:\s+(?:of|for)\s+(?:the\s+)?(?:submission(?:\s+of\s+(?:the\s+)?(?:bids?|tenders?|proposals?))?|bid(?:\s+submission|ding|s)?|tender|proposal))?\b|"
    r"\b(?:as\s+)?on\s+(?:the\s+)?bid\s+(?:date|submission\s+date)\b|\b(?:in|within)\s+(?:the\s+)?(?:india|company|firm|organi[sz]ation)\b|\bbased\s+in\s+india\b|\bon\s+a\s+(?:regular|permanent|full[\s-]?time)\s+basis\b|"
    r"\b(?:registered\s+)?(?:under|with|having)\s+(?:the\s+)?(?:E?PFO?|ESIC?)(?:\s*(?:and|&|/|or)\s*(?:E?PFO?|ESIC?))?(?:\s+(?:registration|act|numbers?))?\b|\b\d+(?:\.\d+)?\s*(?:marks?|points?)\b|\b(?:marks?|points?)\s*[:=–-]?\s*\d+(?:\.\d+)?\b", re.I)
PLAIN = set("""employees employee staff staffs person persons people personnel manpower resources resource workers workforce members member strength heads headcount human regular permanent permanently full-time fulltime full time
on-roll onroll on-rolls own in-house inhouse direct payroll rolls roll pay current existing active employed employ employs total up between plus being our size marks mark points point""".split())


def left_of_headcount(text: str, kind: str, counts: Iterable[float], roles: list[str], used: list[str], known: Iterable[str] = ()) -> str:
    """The words and numbers of a headcount row that no check uses and that are not known to ask nothing; '' when there are none. ``kind``: what the people must be, checked
    apart; ``counts``: the numbers of people asked; ``roles``: named roles of the row; ``used``: certificates with a part of their own."""
    out = []
    for sentence in sentences(text):
        if _WHO_COUNTS.search(sentence):
            continue
        papers = PAPERS if _PAPERS.search(sentence) and not NUMBER.search(sentence) else ()
        said = sentence
        for r in roles:  # from a named role on, its own check reads the sentence
            if at := re.search(rf"(?:\band\s+|,\s*)?(?:an?\s+|\d+\s+)?{_phrase(r)}", said, re.I):
                said = said[:at.start()]
        said = _NO_FURTHER.sub(" ", said)
        for u in sorted((u for u in [kind, *used] if u and u.strip()), key=len, reverse=True):
            said = re.sub(rf"(?<!\w){re.escape(u.strip())}(?!\w)", " ", said, flags=re.I)
        wanted = set(counts)
        said = re.sub(rf"(?<![\w.]){N}(?:\s+hundred)?(?![\w]|\.\d)", lambda m: " " if number(re.sub(r"\s+hundred$", "", m.group(0), flags=re.I)) * (100 if re.search(r"hundred$", m.group(0), re.I) else 1) in wanted else m.group(0), said, flags=re.I)
        out += left(said, {*PLAIN, *known, *papers})
    return " ".join(out)[:160]


# words of a degree that education.asked reads, or that ask nothing beside it
DEGREE = set("""degree degrees graduate graduates graduation post postgraduate postgraduation bachelor bachelors bachelor's master masters master's be b.e b e btech b.tech tech me m.e m mtech m.tech mca bca bsc b.sc sc msc m.sc mba bba
bcom b.com com mcom m.com ba b.a ma m.a phd ph.d pgdm pgdbm engineering technology science sciences computer computers information IT cs cse ece ee electronics electrical telecommunication mechanical civil applications application
arts commerce business administration equivalent equivalents higher discipline disciplines stream streams branch branches field fields any recognized recognised university universities institute institution board technical qualification
qualifications qualified education educational regular engineer""".split())
CERTIFICATE = set("certified certification certifications certificate certificates valid active current holder holders credential".split())
_DEGREE_LINK = set("or in of a an the any from nor".split())
_DEGREE_CORE = re.compile(r"degrees?|graduat\w*|post-?graduat\w*|bachelor\w*|master['s]*|b\.?e|b\.?tech|m\.?e|m\.?tech|mca|bca|b\.?sc|m\.?sc|mba|bba|b\.?com|m\.?com|ph\.?d|pgdb?m", re.I)


def degree_phrases(text: str) -> list[str]:
    """The stretches of a text that speak of a degree and nothing else ('B.E. / B.Tech in Computer Science or equivalent'): what education.asked reads. A field of study that
    stands apart from them ('10 years IT experience') is no part of a degree."""
    out, run = [], []
    tokens = list(re.finditer(r"[A-Za-z][A-Za-z.'’]*|[/(),]|[^\s]", text))
    for m in [*tokens, None]:
        word = m.group(0).rstrip(".") if m else ""
        if m and (word.lower() in DEGREE or word == "IT" or word.lower() in _DEGREE_LINK or word in "/(),") and word not in ("be", "me", "it", "ma"):
            run.append(m)
            continue
        while run and (run[-1].group(0) in "(," or run[-1].group(0).lower() in _DEGREE_LINK):
            run.pop()
        while run and (run[0].group(0) in "/)," or run[0].group(0).lower() in _DEGREE_LINK):
            run.pop(0)
        if any(_DEGREE_CORE.fullmatch(t.group(0).rstrip(".")) for t in run):
            out.append(text[run[0].start():run[-1].end()].rstrip("."))
        run = []
    return out
