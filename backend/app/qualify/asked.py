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
each every all both per any one also following above given least minimum min at-least atleast less than more over exceeding s eg ie viz etc nos number numbers namely i e if"""
_BIDDER = """bidder bidders agency company firm vendor applicant tenderer contractor propose proposes proposed proposing provide provides provided depute deploy deployed deploying deployment nominate nominated engage
appoint appointed identify name named names offer offered assign assigned submit needs need needed require requires required requirement requirements person persons candidate candidates resource resources personnel
position positions post posts role roles profile key staff member members people manpower team dedicated full time fulltime full-time possess possesses possessing hold holds holding individual individuals"""
_YEARS = "year years yr yrs experience experiences experienced exp work working worked total overall professional cumulative general completed months month decade"
NOTHING = set(f"{_GRAMMAR} {_BIDDER}".split())
# --- whole wordings that ask nothing more, by class; each class has a test that it is harmless and one that a condition beside it is kept
_FEWEST = re.compile(r"\b(?:not|no)\s+(?:less|fewer|lesser)\s+than\b|\bat\s*least\b|\bminimum(?:\s+of)?\b|\bmin\b\.?|\bmore\s+than\b|(?<=\d)\s*nos?\b\.?", re.I)  # 'not less than', '1 No.'
_PURPOSE = re.compile(r"\bfor\s+(?:the\s+)?(?:(?:proper|timely|successful|smooth|satisfactory|efficient)\s+(?:and\s+)?)*(?:execution|implementation|completion|delivery|performance)\s+of\s+(?:the|this)\s+(?:proposed\s+)?(?:project|work|works|assignment|contract)\b|"
                      r"\b(?:for|to|in|on)\s+(?:the|this)\s+(?:proposed\s+)?project\b", re.I)
_PAPER_FORM = re.compile(r"\b(?:duly\s+)?(?:signed|certified|attested|countersigned)\s+by\s+(?:the\s+)?(?:authori[sz]ed\s+signatory|(?:head\s+of\s+)?(?:HR|human\s+resources?)(?:\s+(?:head|manager|department))?)(?:\s+of\s+the\s+(?:bidder|company|firm))?\b|"
                         r"\b(?:in|as\s+per)\s+(?:the\s+)?(?:(?:prescribed|enclosed|given|attached)\s+)?(?:form(?:at)?|annexure|appendix|proforma|schedule)(?:\s*[-–]?\s*(?:[A-Z]{1,3}\s*[-–.]?\s*)?\d*[A-Z]?)?(?=\W|$)|"
                         r"\brelevant\s+(?:certificates?|documents?|proofs?|papers?)\b|\bto\s+(?:this|that)\s+effect\b", re.I)
PAPERS = set("""submit submits submitted enclose enclosed attach attached furnish furnished upload uploaded copy copies cv cvs resume resumes curriculum vitae hr human resources head certificate certificates self self-declaration declaration
undertaking proof proofs supporting support document documents documentary evidence letter letters letterhead signed duly bid tender proposal along together annexure annexures form list lists listing details detail mentioning stating indicating
giving appointment recent most latest provident fund pf epf esi esic return returns challan challans ecr names designation designations signature seal stamp""".split())  # what a sentence about papers may say; read by the check of the proof
_PAPERS = re.compile(r"\b(?:submit\w*|enclos\w+|attach\w*|furnish\w*|upload\w*|cop(?:y|ies)\s+of|supporting\s+documents?|documentary\s+(?:evidence|proof)|undertaking|(?:self[\s-]*)?declaration)\b", re.I)
_REPLACING = re.compile(r"\bsubstitut\w*|\breplac\w*", re.I)  # a rule for the time after the award
REPLACING = set("""substitute substitutes substituted substitution replace replaced replacement replacements changed removed withdrawn award prior written approval consent permission authority client department purchaser employer owner equal equivalent
better higher qualification qualifications without after contract period during except not no be""".split())
# related companies: only the phrase is cut out, the rest of the sentence is read like any other
_RELATED = r"(?:(?:its|their|the|any|of|and|or|/|,|other)\s+)*(?:(?:group|sister|parent|subsidiary|associated?|affiliated?|holding)(?:\s*(?:,|/|and|or)\s*(?:group|sister|parent|subsidiary|associated?|affiliated?|holding))*\s+(?:compan(?:y|ies)|concerns?|firms?|entit(?:y|ies))|subsidiaries|affiliates|sister\s+concerns?)"
_WHO_COUNTS = re.compile(rf"\b{_RELATED}\b", re.I)
WHOSE = set("""considered counted count counts reckoned accepted acceptable allowed permitted eligible ineligible evaluated excluded excluding included including ignored disregarded only alone itself themselves employees employee staff manpower
payroll rolls no not never cannot also but purpose this criterion""".split())
_ONE_PERSON = re.compile(r"\b(?:the\s+same|one|a\s+single|the\s+same\s+single)\s+(?:person|resource|individual)\s+(?:may|can|could|shall\s+not|cannot|may\s+not)\s+(?:not\s+)?(?:hold|fill|be\s+(?:proposed|named)\s+for|perform|combine)\s+(?:more\s+than\s+one|two|several|multiple|both)\s+(?:roles?|positions?|posts?)\b", re.I)


def _harmless_out(text: str) -> str:
    for rx in (_ONE_PERSON, _PURPOSE, _PAPER_FORM):
        text = rx.sub(" ", text)
    return text


def _known_for(sentence: str) -> set[str]:
    """What this sentence may say besides, by what it is about."""
    return {*(PAPERS if _PAPERS.search(sentence) else ()), *(WHOSE if _WHO_COUNTS.search(sentence) else ()), *(REPLACING if _REPLACING.search(sentence) else ())}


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


_TITLED = r"(?:managers?|engineers?|developers?|leads?|leaders?|architects?|analysts?|administrators?|consultants?|designers?|testers?|specialists?|experts?|co-?ordinators?|officers?|trainers?|programmers?|directors?|scientists?)"
_OTHER_POSITION = re.compile(rf"(?:(?<=,)|(?<=\band\b)|(?<=\bor\b)|^)\s*(?:(?:an?|one|two|three|\d+)\s+)(?:[A-Za-z/&-]+\s+){{0,3}}?{_TITLED}\s*(?=,|\band\b|\bor\b|$)", re.I)
_JOINED = re.compile(rf"(?:(?:\b(?:an?|one|{N})\s+)?[§¤]\s*(?:\(\s*{N}\s*(?:nos?\.?)?\s*\)\s*)?)(?:(?:,|/|&|\band\b|\bor\b|,\s*and\b)\s*(?:(?:an?|one|{N})\s+)?[§¤]\s*(?:\(\s*{N}\s*(?:nos?\.?)?\s*\)\s*)?)+", re.I)


def _joined(said: str) -> str:
    """'a § and two ¤ with 10 years': what follows roles that are joined belongs to each of them. The number before § stays, the others are of other roles."""
    def one(m: re.Match) -> str:
        if "§" not in m.group(0):
            return " ¤ "
        own = re.search(rf"(?:\b(?P<n>an?|one|{N})\s+)?§", m.group(0), re.I)
        return f" {own.group('n') or ''} § " if own else " § "
    return _JOINED.sub(one, said)


def _own(sentence: str, role: str, others: list[str]) -> str | None:
    """The part of a sentence about this role: '§' stands for it, '¤' for another role. None when it speaks of another role only."""
    said = re.sub(_phrase(role), " § ", sentence, flags=re.I)
    for o in sorted(others, key=len, reverse=True):
        said = re.sub(_phrase(o), " ¤ ", said, flags=re.I)
    listed = _OTHER_POSITION.findall(said)
    if "§" in said and len(listed) >= 2:  # a list of positions of which the row names only one
        said = _OTHER_POSITION.sub(" ¤ ", said)
    said = _joined(said)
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
_IN_ROLE = re.compile(r"\b(?:as|in)\s+(?:an?\s+|the\s+)?(?:§|(?:(?:same|this|that|said)\s+)?(?:role|position|capacity|post)\b(?:\s+of\s+(?:an?\s+|the\s+)?§)?)", re.I)
_EXP = r"(?:(?:total|overall|cumulative|general|professional|work|working)\s+)*(?:experience|exp)\b\.?"
_PLAIN_YEARS = (  # the wordings in which years are years of any work; '№' stands for the number and its unit. A preposition that is left ties the years to something
    re.compile(rf"\b(?:(?:with|having|of|in)\s+)?(?:an?\s+|the\s+)?{_EXP}\s*(?:of|:|-|–|should\s+be|shall\s+be|must\s+be|is)?\s*(?=(?:an?\s+)?№|$)", re.I),
    re.compile(rf"\b(?:with|having|of|for)\s+(?:an?\s+)?(?=№)", re.I), re.compile(rf"№\s*(?:of\s+)?(?:{_EXP}|(?:work|service)\b)?", re.I), re.compile(r"\bin\s+(?:total|all)\b", re.I),
    re.compile(r"\b(?:as\s+)?on\s+(?:the\s+)?(?:(?:last|due|closing|bid)\s+)?(?:submission\s+)?date(?:\s+of\s+(?:the\s+)?(?:bid\s+)?submission(?:\s+of\s+(?:the\s+)?bids?)?)?\b", re.I),
)
_TIE = re.compile(r"\b(?:in|with|at|as|of|for|under|from|by|within|on|to|into|not|no|same|such|other)\b", re.I)


def _of_any_work(clause: str, known: Iterable[str]) -> bool:
    """The years of a clause ('№') are tied to nothing: every wording in it is a known plain one and no other word is left."""
    for rx in _PLAIN_YEARS:
        clause = rx.sub(" ", clause)
    return not _TIE.search(clause) and not left(clause.replace("§", " ").replace("¤", " "), known) and not re.search("[\ue000-\uf8ff]", clause)
_AFTER = re.compile(r"\bpost[\s-]*(?:qualification|graduation|degree)|\bafter\s+(?:graduat|qualif|obtaining|passing|completing)", re.I)
_TIED_ON = re.compile(r"^\W*(?:in|with|on|of|all|mostly|preferably|working|handling|managing|especially|within|out\s+of\s+which|at)\b", re.I)


def role(text: str, name: str, count: Any, years_field: Any, others: list[str], used: list[str], known: Iterable[str] = (), marks: Iterable[float] = ()) -> dict[str, Any]:
    """What the words of a row ask of one role: {total, in_role: years; field, projects: [{words, need}] (need None: not understood); unread: [words], qualified: the word stands right before the role}. ``used``: texts that have checks of
    their own (certificates, degrees); ``known``: further words that ask nothing here. ``years_field`` is the number the row gives beside its words: when the words do not
    print it, it is held against the role itself, the strictest reading."""
    out: dict[str, Any] = {"total": 0.0, "in_role": 0.0, "field": [], "projects": [], "unread": [], "qualified": False}
    printed, known = False, {*known, *_YEARS.split()}
    known_here, marks = known, set(marks)
    for sentence in sentences(text):
        said = _own(sentence, name, others)
        if said is None:
            continue
        said, hits = re.subn(r"\bqualified\s+(?=§)", " ", said, flags=re.I)  # right before the role; whether it asks anything is for the caller to say
        out["qualified"] = out["qualified"] or bool(hits)
        known = known_here | _known_for(sentence)
        texts: dict[str, str] = {}  # names with a check of their own keep their place: beside years they are what the years are tied to
        for u in sorted((u for u in used if u.strip()), key=len, reverse=True):
            mark = chr(0xE000 + len(texts))
            said, hits = re.subn(rf"(?<!\w){re.escape(u.strip())}(?!\w)", mark, said, flags=re.I)
            if hits:
                texts[mark] = u.strip()
        said = re.sub(rf"({N})\s*\(\s*({N})\s*\)", lambda m: f"{max(number(m.group(1)), number(m.group(2))):g}", said, flags=re.I)  # 'five (5)'
        said = _FEWEST.sub(" ", _WHO_COUNTS.sub(" ", _harmless_out(said)) if _known_for(sentence) & WHOSE and not SPAN.search(said) else _harmless_out(said))
        if marks:  # the marks of the row have a check of their own: a number is taken as them only when it is one and no thing it could count stands before it
            said = re.sub(rf"\b({N})\s*(?:marks?|points?)\b(?:\s+each\b)?", lambda m: " " if number(m.group(1)) in marks else m.group(0), said, flags=re.I)
            m = re.search(r"\s*[:=–-]\s*(\d+(?:\.\d+)?)\W*$", said)
            before = said[:m.start()] if m else ""
            named = re.search(r"\b(?:number|nos?|count|minimum|age)\W*$", before, re.I) or PROJECT.search(last := re.split(r"[,;:(]", before)[-1]) and not NUMBER.search(SPAN.sub(" ", last)) or re.search(r"\b(?:years?|yrs?|months?|experience)\W*$", before, re.I) and not SPAN.search(re.split(r"[,;:]", before)[-1])
            if m and float(m.group(1)) in marks and not named:
                said = said[:m.start()]
        if count and (m := re.search(rf"(?<![\w.]){_PAIR}\s*(?:nos?\.?\s*(?:of\s+)?)?(?=§)|(?<=§)\W*{_PAIR.replace('<n>', '<n2>').replace('<m>', '<m2>')}(?=\s*(?:nos?\b|[):,]|\W*$))", said, re.I)) and \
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
            if joined and c.startswith(":") and PROJECT.search(joined[-1]) and not NUMBER.search(SPAN.sub(" ", joined[-1])) and NUMBER.search(c) and not SPAN.search(c):
                joined[-1] += c  # 'projects: 5'
                continue
            hangs = joined and SPAN.search(joined[-1]) and not SPAN.search(c) and not PROJECT.search(c) and _TIED_ON.search(re.sub(r"^\W*(?:and\s+)?(?:not\s+)?", "", c)) and bare
            if hangs:
                joined[-1] += c
            else:
                joined.append(c)
        for c in joined:
            clause = " ".join(c.strip(" ,():").split())
            words = clause.replace("§", name).replace("¤", "another role")
            for mark, u in texts.items():
                words = words.replace(mark, u)
            words = " ".join(words.split())
            spans = list(SPAN.finditer(clause))
            if PROJECT.search(clause) and not (spans and re.search(r"\bprojects?\s+experience\b", clause, re.I)):
                out["projects"].append({"words": words, "need": projects_in(clause.replace("§", " "))})
                if not spans:
                    continue
            if not spans:
                apart = _IN_ROLE.sub(" ", clause)
                if left(clause.replace("§", " ").replace("¤", " "), known) or re.search(r"\bexperience\b", clause, re.I) and not _WHO_COUNTS.search(sentence) and not _of_any_work(apart, known):
                    out["unread"].append(words)
                continue
            if any(_WINDOW.search(clause[:m.start()]) or re.match(r"\s*(?:old|of\s+age)\b", clause[m.end():], re.I) for m in spans) or _AFTER.search(clause):
                out["unread"].append(words)
                continue
            n = max(map(_years, spans))
            printed = printed or n == years_field
            rest = SPAN.sub(" № ", clause)
            tied = _IN_ROLE.search(rest)
            if tied:
                rest = rest[:tied.start()] + " " + rest[tied.end():]
            if not _of_any_work(rest, known):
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
    r"\b(?:registered\s+)?(?:(?:under|with|having)\s+)?(?:the\s+)?(?:E?PFO?|ESIC?)(?:\s*(?:and|&|/|or)\s*(?:E?PFO?|ESIC?))?(?:\s+(?:registration|act|numbers?))?\b|\b\d+(?:\.\d+)?\s*(?:marks?|points?)\b|\b(?:marks?|points?)\s*[:=–-]?\s*\d+(?:\.\d+)?\b", re.I)
PLAIN = set("""employees employee staff staffs person persons people personnel manpower resources resource workers workforce members member strength heads headcount human regular permanent permanently full-time fulltime full time overall altogether
on-roll onroll on-rolls own in-house inhouse direct payroll rolls roll pay current existing active employed employ employs total up between plus being our size marks mark points point""".split())


def left_of_headcount(text: str, kind: str, counts: Iterable[float], roles: list[str], used: list[str], known: Iterable[str] = ()) -> str:
    """The words and numbers of a headcount row that no check uses and that are not known to ask nothing; '' when there are none. ``kind``: what the people must be, checked
    apart; ``counts``: the numbers of people asked; ``roles``: named roles of the row; ``used``: certificates with a part of their own."""
    out = []
    for sentence in sentences(text):
        about = _known_for(sentence)
        said = _FEWEST.sub(" ", _WHO_COUNTS.sub(" ", _harmless_out(sentence)))
        for r in roles:  # from a named role on, its own check reads the sentence
            if at := re.search(rf"(?:\band\s+|,\s*)?(?:an?\s+|\d+\s+)?{_phrase(r)}", said, re.I):
                said = said[:at.start()]
        if kind:  # 'IT professionals/software developers': being either is enough
            said = re.sub(rf"({re.escape(kind)})\s*(?:/|\bor\b)\s*(?:[\w-]+\s+){{0,2}}?{_TITLED[:-1]}|professionals?)\b", r"\1", said, flags=re.I)
        said = _NO_FURTHER.sub(" ", said)
        for u in sorted((u for u in [kind, *used] if u and u.strip()), key=len, reverse=True):
            said = re.sub(rf"(?<!\w){re.escape(u.strip())}(?!\w)", " ", said, flags=re.I)
        wanted = set(counts)
        said = re.sub(rf"(?<![\w.]){N}(?:\s+hundred)?(?![\w]|\.\d)", lambda m: " " if number(re.sub(r"\s+hundred$", "", m.group(0), flags=re.I)) * (100 if re.search(r"hundred$", m.group(0), re.I) else 1) in wanted else m.group(0), said, flags=re.I)
        if not about:  # 'at each position', 'for the post': a preposition that is left ties the people to something
            out += re.findall(rf"\b(?:in|at|as|for|from|within|under|not|no|same|such|other)\b(?!\s*$)|\bwith\b(?!\s*(?:\d|$))", re.sub(r"\s+", " ", said).strip(" .,;:"), re.I)
        out += left(said, {*PLAIN, *known, *about, *(("professional", "professionals", "expert", "experts") if kind else ())})
    return " ".join(out)[:160]


# words of a degree that education.asked reads, or that ask nothing beside it
DEGREE = set("""degree degrees graduate graduates graduation post postgraduate postgraduation bachelor bachelors bachelor's master masters master's be b.e b e btech b.tech tech me m.e m mtech m.tech mca bca bsc b.sc sc msc m.sc mba bba
bcom b.com com mcom m.com ba b.a ma m.a phd ph.d pgdm pgdbm engineering technology science sciences computer computers information IT cs cse ece ee electronics electrical telecommunication mechanical civil applications application
arts commerce business administration equivalent equivalents higher discipline disciplines stream streams branch branches field fields any recognized recognised university universities institute institution board technical qualification
qualifications qualified education educational regular engineer""".split())
CERTIFICATE = set("certified certification certifications certificate certificates valid active current holder holders credential".split())
_DEGREE_LINK = set("or in of a an the any from nor".split())
_DEGREE_CORE = re.compile(r"degrees?|graduat\w*|post-?graduat\w*|bachelor\w*|master['s]*|b\.?e|b\.?tech|m\.?e|m\.?tech|mca|bca|b\.?sc|m\.?sc|mba|bba|b\.?com|m\.?com|ph\.?d|pgdb?m", re.I)


def degree_phrases(text: str, diplomas: bool = False) -> list[str]:
    """The stretches of a text that speak of a degree and nothing else ('B.E. / B.Tech in Computer Science or equivalent'): what education.asked reads. A field of study that
    stands apart from them ('10 years IT experience') is no part of a degree. ``diplomas``: 'degree or diploma' too, where the caller has read the 'or'."""
    out, run = [], []
    tokens = list(re.finditer(r"[A-Za-z][A-Za-z.'’]*|[/(),]|[^\s]", text))
    for m in [*tokens, None]:
        word = m.group(0).rstrip(".") if m else ""
        if m and (word.lower() in DEGREE or diplomas and word.lower() in ("diploma", "diplomas") or word == "IT" or word.lower() in _DEGREE_LINK or word in "/(),") and word not in ("be", "me", "it", "ma"):
            run.append(m)
            continue
        while run and (run[-1].group(0) in "(," or run[-1].group(0).lower() in _DEGREE_LINK):
            run.pop()
        while run and (run[0].group(0) in "/)," or run[0].group(0).lower() in _DEGREE_LINK):
            run.pop(0)
        if any(_DEGREE_CORE.fullmatch(t.group(0).rstrip(".")) or diplomas and t.group(0).lower().startswith("diploma") for t in run):
            out.append(text[run[0].start():run[-1].end()].rstrip("."))
        run = []
    return out
