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

_GRAMMAR = """a an the of and or to for by with who whose which that is are be been has have had having shall should must will would may can it its their his her he she they them there this these those as at from on in into
each every all both per any one also following above given least minimum min at-least atleast less than more over exceeding s eg ie viz etc nos number numbers namely i e"""
_BIDDER = """bidder bidders agency company firm vendor applicant tenderer contractor propose proposes proposed proposing provide provides provided depute deputed deputing deploy deployed deploying deployment nominate nominated engage
appoint appointed identify name named names offer offered assign assigned submit needs need needed require requires required requirement requirements person persons candidate candidates resource resources personnel
position positions post posts role roles profile key staff member members people manpower team dedicated full time fulltime full-time possess possesses possessing hold holds holding individual individuals"""
_YEARS = "year years yr yrs experience experiences experienced exp work working worked total overall professional cumulative general completed months month decade"
NOTHING = set(f"{_GRAMMAR} {_BIDDER}".split())
# --- whole wordings that ask nothing more, by class; each class has a test that it is harmless and one that a condition beside it is kept
_FEWEST = re.compile(r"\b(?:not|no)\s+(?:less|fewer|lesser)\s+than\b|\bat\s*least\b|\bminimum(?:\s+of)?\b|\bmin\b\.?|\bmore\s+than\b|(?<=\d)\s*nos?\b\.?", re.I)  # 'not less than', '1 No.'
_PURPOSE = re.compile(r"\bfor\s+(?:the\s+)?(?:(?:proper|timely|successful|smooth|satisfactory|efficient)\s+(?:and\s+)?)*(?:execution|implementation|completion|delivery|performance)\s+of\s+(?:the|this)\s+(?:proposed\s+)?(?:project|work|works|assignment|contract)\b|"
                      r"\bfor\s+(?:the|this)\s+(?:proposed\s+)?project\b|(?<=\bdeployed)\s+(?:to|on|in)\s+(?:the|this)\s+project\b|(?<=\bassigned)\s+(?:to|on)\s+(?:the|this)\s+project\b", re.I)  # 'in the project' behind years is what they are tied to
_ONE_PERSON = re.compile(r"\b(?:the\s+same|one|a\s+single|the\s+same\s+single)\s+(?:person|resource|individual)\s+(?:may|can|could|shall\s+not|cannot|may\s+not)\s+(?:not\s+)?(?:hold|fill|be\s+(?:proposed|named)\s+for|perform|combine)\s+(?:more\s+than\s+one|two|several|multiple|both)\s+(?:roles?|positions?|posts?)\b", re.I)
# The next three hold only for one stretch of a sentence: it begins at words that say what it is about and ends before the first word that is about something else
_LINK = set("a an the of for to this that its their his her in on with along together as per by or each all any from is are duly effect".split())
PAPERS = set("""copy copies cv cvs resume resumes curriculum vitae hr human resources head certificate certificates self self-declaration declaration undertaking proof proofs supporting support document documents documentary evidence relevant letter
letters letterhead signed attested countersigned authorised authorized signatory bid tender proposal annexure annexures appendix form forms format proforma schedule prescribed enclosed given attached list lists detail details name names
designation designations appointment recent most latest provident fund pf epf esi esic return returns challan challans ecr signature seal stamp bidder company firm""".split())
_SUBMIT = r"(?:submit(?:s|ting)?|enclos(?:e|es|ing)|attach(?:es|ing)?|furnish(?:es|ing)?|upload(?:s|ing)?)"
_SUBMITTED = r"(?:submitted|enclosed|attached|furnished|uploaded|provided)"
_GIVE = re.compile(rf"\b{_SUBMIT}\b", re.I)
_GIVEN = re.compile(rf"\b(?:(?:shall|must|should|may|will|is|are)\s+(?:also\s+)?(?:to\s+)?be|to\s+be)\s+(?:duly\s+)?{_SUBMITTED}\b", re.I)
_PAPER_NOUN = re.compile(r"(?:^|(?<=[,;])|(?<=\band\b))\s*(?:(?:the|a|an|relevant|supporting|signed|most|recent|latest)\s+)*(?:E?PF|ESIC?|provident\s+fund|HR|human\s+resources?|cvs?|resumes?|copy|copies|certificates?|self[\s-]*declaration|declaration|undertaking|proofs?|documents?|documentary|supporting|(?:appointment\s+)?letters?|lists?|details)\b", re.I)
REPLACING = set("""award prior written approval consent permission authority client department purchaser employer owner equal equivalent better higher qualification qualifications without after contract period during except not no be shall must""".split())
_NOT_REPLACED = re.compile(r"\b(?:shall|must|will|may|should|can)\s*(?:not|never)\s+be\s+(?:substitut\w+|replac\w+|changed|withdrawn|removed)\b|\b(?:no|without(?:\s+any)?|any)\s+(?:substitut\w+|replacements?)\b", re.I)
_RELATED = r"(?:(?:its|their|the|any|of|and|or|/|,|other)\s+)*(?:(?:group|sister|parent|subsidiary|associated?|affiliated?|holding)(?:\s*(?:,|/|and|or)\s*(?:group|sister|parent|subsidiary|associated?|affiliated?|holding))*\s+(?:compan(?:y|ies)|concerns?|firms?|entit(?:y|ies))|subsidiaries|affiliates|sister\s+concerns?)"
_WHO_COUNTS = re.compile(rf"\b{_RELATED}\b", re.I)
_LEAVING_OUT = re.compile(rf"\s*,?\s*\b(?:excluding|except|other\s+than|not\s+(?:including|counting|of|from|in))\s+(?:those\s+(?:of|from)\s+|(?:the\s+)?(?:staff|employees|manpower)\s+of\s+)?{_RELATED}\b", re.I)
WHOSE = set("""considered counted count counts reckoned accepted acceptable allowed permitted eligible ineligible evaluated excluded excluding included including ignored disregarded employees employee staff manpower
payroll rolls no not never cannot also experience""".split())
_TOKEN = re.compile(r"[A-Za-z][A-Za-z'’]*|\d[\w.]*|\S")
_CODE = re.compile(r"[A-Z]{1,3}|\d+[A-Z]?|[IVXLC]+")


def _stretch(text: str, start: int, words: set[str]) -> int:
    """Where the stretch that begins at ``start`` ends: at the end of the text, or at the last comma or 'and' before a word that is not in ``words``."""
    cut, after_form = start, False
    for m in _TOKEN.finditer(text, start):
        t = m.group(0).rstrip(".") or "."
        if t in ",;" or t.lower() == "and":
            cut = m.start()
        elif t[0].isalnum():
            if t.lower() in ("form", "annexure", "appendix", "schedule", "proforma"):
                after_form = True
                continue
            if not (t.lower() in words or t.lower() in _LINK or after_form and _CODE.fullmatch(t)):
                return cut
            after_form = after_form and bool(_CODE.fullmatch(t))
        elif t not in "()/-–&.'’\"“”":
            return cut
    return len(text)


_MONTH_ASKED = r"(?:(?:for|of)\s+)?(?:the\s+)?(?:(?:immediately\s+)?(?:latest|last|preceding|previous)|most\s+recent)\s+(?:wage\s+|calendar\s+)?month(?!s|\w|\s*(?:\d|of\s))"
_PF = r"\b(?:E?PFO?|ESIC?|ECR|provident\s+fund)\b"
_LATEST_PF = re.compile(rf"(?P<a>{_PF}[^.;,\d]{{0,40}}?)\s*\(?\b{_MONTH_ASKED}\s*\)?|\b{_MONTH_ASKED}(?:['’]s)?\s+(?P<b>[^.;,\d]{{0,15}}?{_PF})", re.I)
_PF_PAPER = re.compile(rf"^(?:(?:a|an|the|copy|copies|of|latest|last|recent|most|paid|self|attested|proof)\s+)*{_PF}(?:\s*(?:and|&|/|or)\s*{_PF})*(?:\s+(?:payment|contribution|return))?\s*(?:challans?|returns?|ECR|receipts?)?(?:\s+(?:cop(?:y|ies)|latest))*$", re.I)


def _latest(text: str) -> str:
    """'PF challan of the latest month' is the latest challan; 'of the last 3 months' and 'of March 2026' stay as they are: a number or a date is a condition."""
    return _LATEST_PF.sub(lambda m: f"{m.group('a')} latest " if m.group("a") else f"latest {m.group('b')}", text)


def to_enclose(stretch: str) -> tuple[list[str], str]:
    """(the PF and ESI papers of a stretch that the row only wants handed in, the rest): no number, date, person or company is tied to them (coordinator, 24 Dec; DECISIONS 16)."""
    ours, rest = [], []
    for piece in re.split(r"\s*[;,]\s*|\s+(?:and|along\s+with|together\s+with|as\s+well\s+as)\s+", stretch):
        bare = " ".join(piece.split()).strip(" .()")
        (ours if _PF_PAPER.match(bare) else rest).append(bare)
    ours = [f"latest {' '.join(re.sub(r'(?i)\b(?:the\s+)?latest\b', ' ', x).split())}" if re.search(r"\blatest\b", x, re.I) else x for x in ours if x]
    return ours, ", ".join(x for x in rest if x)


def paper_stretches(text: str) -> list[str]:
    """The stretches of a row's own words that say which papers to give ('enclose CV and copy of appointment letter'), as _harmless_out takes them out."""
    out = []
    for sentence in sentences(_latest(text)):
        for m in _GIVE.finditer(sentence):
            if (end := _stretch(sentence, m.end(), PAPERS)) > m.end():
                out.append(sentence[m.end():end])
        for m in _GIVEN.finditer(sentence):
            begin = next((n.start() for n in _PAPER_NOUN.finditer(sentence, 0, m.start()) if _stretch(sentence[:m.start()], n.start(), PAPERS) == m.start()), None)
            if begin is not None:
                out.append(sentence[begin:m.start()] + " " + sentence[m.end():_stretch(sentence, m.end(), PAPERS)])
    return [" ".join(x.split()).strip(" ,.;") for x in out if x.strip(" ,.;")]


_FORM_NAME = re.compile(r"\(?\s*\b(?:(?:in|as\s+per|on)\s+)?(?:the\s+)?(?:(?:prescribed|enclosed|given|attached)\s+)?(?:(?:PQ|TQ|RFP|EOI|NIT)\s+)?(?:form(?:at)?|annexure|appendix|proforma|schedule)\b(?:\s*[-–]?\s*no\b)?(?:\s*[-–]?\s*(?:[A-Z]{1,3}\s*[-–.]?\s*)?(?:\d+[A-Z]?|[IVXLC]+|[A-Z])(?![a-z]))?(?:\s+part\s+\w{1,3}\b)?\s*\)?", re.I)
_CV = re.compile(r"\bcvs?\b|\bcurriculum\s+vitae\b|\bresumes?\b|\bbio-?\s?data\b", re.I)
_CV_WORDS = set("""a an the of for each every all any key proposed personnel person persons staff team member members expert experts professional professionals resource resources candidate candidates employee employees detailed detail details updated latest
recent complete copy copies submit enclose individual concerned such these their along""".split())
HR_CERTIFICATE_IS_OWN = True  # a certificate of the bidder's own HR is a paper he writes himself (coordinator, 24 Dec; DECISIONS 16): to enclose. The facts it would state still need their own proof

_TAX_FORM = re.compile(r"\bform\s*(?:no\.?\s*)?[-–]?\s*(16\s?[AB]?|26\s?AS|3C[A-D]|15C[AB]|24Q|12BA)\b", re.I)  # papers of the tax office, no form of the tender
_JOIN = re.compile(r"[;,&+\n]|(?<!\w)[-•](?!\w)|\b(?:and|with|along\s*with|together\s+with|as\s+well\s+as|plus)\b|/|\.\s", re.I)
_BY_ONE_OF = re.compile(r"\bby\s+(?:[\w ]{1,25},\s*)+[\w ]{1,25}\bor\s+[\w ]{1,25}", re.I)  # 'declaration by HR, CA or auditor': any of them may sign
_SIGNED = re.compile(r"\b(?:duly\s+)?(?:signed|attested|certified|countersigned|verified)\b(?:\s+by\s+.*)?$", re.I)
_OWN_NOUN = re.compile(r"\bundertaking\b|\b(?:self[\s-]*)?declaration\b|\bself[\s-]*(?:attested\s+)?certificate\b|\bcover(?:ing)?\s+letter\b", re.I)
_LIST = re.compile(r"\b(?:list|details|names?)\b", re.I)
_HR = re.compile(r"\b(?:HR|human\s+resources?)\b", re.I)
_OWN_WORDS = _CV_WORDS | set("""bidder bidders bidder's company company's firm agency hr human head department manager resources authorised authorized signatory managing director md ceo its own our letterhead letter non judicial stamp stamped paper on to this effect
duly in by from certificate certificates""".split())
_HR_STATES = set("""confirming certifying stating showing mentioning regarding that are is have employed working strength number total roll rolls payroll on-roll manpower employees experience years qualification qualifications
designation designations present""".split())  # what a certificate of the bidder's HR may be about
_PAYROLL_NOUN = re.compile(r"\b(?:E?PFO?|ESIC?|ECR|provident\s+fund|pay\s?roll|state\s+insurance)\b", re.I)
_PAYROLL_WORDS = _CV_WORDS | set("""epf epfo pf esi esic ecr provident fund payroll pay roll return returns challan challans statement statements record records register month months monthly last most three six proof paid contribution contributions as on dated date
january february march april may june july august september october november december jan feb mar apr jun jul aug sep sept oct nov dec state insurance""".split())


def _kind_of_paper(alt: str, roles: Iterable[str]) -> tuple[str, str, str]:
    """(kind, the paper, who signed it) of one paper named as proof: 'cv', 'payroll', 'own' (the bidder writes it himself, DECISIONS 16) or 'other'. A paper is one of the first
    three only when every word of it says so; whatever comes from, or is certified by, somebody else is 'other'."""
    signed = m.group(0) if (m := _SIGNED.search(alt)) and m.start() else ""
    bare = alt[:len(alt) - len(signed)].strip() if signed else alt
    signers = {w.lower() for w in _words(signed)} - {"signed", "attested", "certified", "countersigned", "verified"}
    ours = signers <= _OWN_WORDS
    rest = lambda text, known: [w for w in _words(text) if w.lower() not in known and not re.fullmatch(r"p?\d+[.\d]*", w)]  # noqa: E731
    if _CV.search(bare):
        about = _CV.sub(" ", bare)
        for r in roles:  # 'CV of the Project Manager'
            about = re.sub(_phrase(r), " ", about, flags=re.I)
        return ("cv" if not rest(about, _CV_WORDS) and signers <= _OWN_WORDS | {"candidate", "himself", "herself", "themselves"} else "other"), alt, signed
    if not ours:
        return "other", alt, ""
    if _PAYROLL_NOUN.search(bare) and not rest(bare, _PAYROLL_WORDS):
        return "payroll", alt, ""
    if _HR.search(bare) and re.search(r"\b(?:experience|qualifications?)\s+(?:certificates?|letters?)\b", bare, re.I):
        return "other", alt, ""  # an experience certificate is an earlier employer's, whoever hands it in; 'HR certificate confirming the experience' is the bidder's
    if _HR.search(bare) and re.search(r"\b(?:certificates?|letters?)\b", bare, re.I) and not _OWN_NOUN.search(bare):
        return ("own" if HR_CERTIFICATE_IS_OWN and not rest(bare, _OWN_WORDS | _HR_STATES) else "other"), alt, ""
    if _OWN_NOUN.search(bare) and not rest(_OWN_NOUN.sub(" ", bare), _OWN_WORDS):
        return "own", alt, ""
    if _LIST.search(bare) and not re.search(r"\b(?:from|by|issued|certified|certificate|letters?|slips?|approved)\b", bare, re.I):  # 'list of on-roll employees'
        return "own", alt, ""
    return "other", alt, ""


def proofs(texts: Iterable[str], roles: Iterable[str] = ()) -> dict[str, list[str]]:
    """The papers a row asks as proof, by what each is (_kind_of_paper), and ``signed``: who is to sign the CV. 'CV or appointment letter' is met by the first kind that can be."""
    out: dict[str, list[str]] = {"cv": [], "payroll": [], "own": [], "other": [], "signed": []}
    roles = list(roles)
    for text in texts:
        text = _TAX_FORM.sub(r"tax-paper-\1", str(text or ""))
        text = _GIVE.sub(" ", _GIVEN.sub(" ", re.sub(r"\b(signed|attested)\s+and\s+(?:stamped|sealed)\b", r"\1", re.sub(r"\bno\.\s*(?=\w)", "no ", text, flags=re.I), flags=re.I)))
        text = _BY_ONE_OF.sub(lambda m: m.group(0).replace(",", " or "), text)
        for piece in _JOIN.split(text):
            found = []
            for alt in re.split(r"\bor\b", piece, flags=re.I):
                whole = " ".join(alt.split()).strip(" .()[]:")
                alt = " ".join(_FORM_NAME.sub(" ", alt).split()).strip(" .()[]:")  # 'CVs in Form F-7'
                if whole and not alt:  # a form that stands alone: whose it is nobody says ('CV, Form 12')
                    found.append(("other", whole, ""))
                    continue
                alt = alt.replace("tax-paper-", "Form ")
                if (m := _SIGNED.match(alt)) and m.end() == len(alt) and {w.lower() for w in _words(alt)} <= _OWN_WORDS | {"signed", "attested", "certified", "countersigned", "verified", "candidate"}:
                    out["signed"].append(alt)  # 'CVs of the team, signed'
                    continue
                if alt and re.search(r"\bcop(?:y|ies)\b", alt, re.I) and not _CV.search(alt) or alt and not all(w.lower() in _CV_WORDS or re.fullmatch(r"p?\d+[.\d]*", w) for w in _words(alt)):
                    found.append(_kind_of_paper(alt, roles))
            best = next((f for kind in ("cv", "payroll", "own", "other") for f in found if f[0] == kind), None)
            if best:
                out[best[0]].append(best[1][:len(best[1]) - len(best[2])].strip() if best[2] else best[1])
                out["signed"] += [best[2]] if best[2] else []
    return {k: list(dict.fromkeys(v)) for k, v in out.items()}


def _harmless_out(text: str) -> str:
    """The text without the stretches that ask nothing of the people: which papers to give, no change of staff later, whose staff counts, for what the people are."""
    text = _latest(text)
    text = re.sub(r"\b(?<=bidder )(?:shall|must|should|has\s+to)\s+(?:en)?list\b", " ", text, flags=re.I)  # 'the bidder shall list not fewer than 20 ...'
    text = _LEAVING_OUT.sub(" ", _PURPOSE.sub(" ", _ONE_PERSON.sub(" ", text)))
    for m in reversed(list(_GIVE.finditer(text))):
        end = _stretch(text, m.end(), PAPERS)
        text = text[:m.start()] + " " + text[end:] if end > m.end() else text
    for m in reversed(list(_GIVEN.finditer(text))):
        begin = next((n.start() for n in _PAPER_NOUN.finditer(text, 0, m.start()) if _stretch(text[:m.start()], n.start(), PAPERS) == m.start()), None)
        text = text[:begin] + " " + text[_stretch(text, m.end(), PAPERS):] if begin is not None else text
    for m in reversed(list(_NOT_REPLACED.finditer(text))):
        text = text[:m.start()] + " " + text[max(m.end(), _stretch(text, m.end(), REPLACING)):]
    parts = re.split(r"(,|;|\band\b)", text, flags=re.I)  # a clause about the staff of related companies and nothing else
    return "".join(" " if _WHO_COUNTS.search(p) and not left(_WHO_COUNTS.sub(" ", p), WHOSE) and not re.search(r"[§¤\d]", p) else p for p in parts)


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


def other_positions(sentence: str, role: str, others: list[str]) -> list[str]:
    """The positions a list names beside the role that are no role of the row: '..., a GIS lead and a Test lead'. Nothing here checks them."""
    said = re.sub(_phrase(role), " § ", sentence, flags=re.I)
    for o in sorted(others, key=len, reverse=True):
        said = re.sub(_phrase(o), " ¤ ", said, flags=re.I)
    found = [" ".join(re.sub(r"^\W*(?:an?|one|two|three|\d+)\s+", "", m.group(0).strip(), flags=re.I).split()) for m in _OTHER_POSITION.finditer(said)]
    return found if "§" in said and len(found) >= 2 else []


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
    begins = max([before + 1, *(before + 1 + m.end() for m in re.finditer(r",|\band\b|\bwith\b|\bincluding\b", said[before + 1:at], re.I))]) if before >= 0 else 0  # 'a ¤ on its payroll and a §'
    if after < 0:
        return said[begins:]
    return re.sub(rf"(?:,|\band\b)\s*(?:(?:at\s+least|minimum(?:\s+of)?|not\s+(?:less|fewer)\s+than|more\s+than|over|an?)\s+)*(?:{N}\s+)?$", " ", said[begins:after], flags=re.I)  # '... and 100 ¤': their number is theirs


def own_text(text: str, role: str, others: list[str]) -> str:
    """What a row says about one role, in the tender's words, other roles left out."""
    out = [(s, own) for s in sentences(text) if (own := _own(s, role, others)) is not None]
    return ". ".join(" ".join(own.replace("§", role).replace("¤", "[another role, judged apart]").split()) for _, own in out)


_CUT = re.compile(r"(?P<c>,|\s+and\s+|\s+with\s+|\s+who\s+|\s+having\s+|\bof\s+which\b|\bout\s+of\s+which\b|\bincluding\b|\(|\)|:)", re.I)
_IN_ROLE = re.compile(r"\b(?:as|in)\s+(?:an?\s+|the\s+)?(?:§|(?:(?:same|this|that|said)\s+)?(?:role|position|capacity|post)\b(?:\s+of\s+(?:an?\s+|the\s+)?§)?)", re.I)
_EXP = r"(?:(?:total|overall|cumulative|general|professional|work|working)\s+)*(?:experience|exp)\b\.?"
_PLAIN_YEARS = (  # the wordings in which years are years of any work; '№' stands for the number and its unit. A preposition that is left ties the years to something
    re.compile(rf"\b(?:(?:with|having|of|in)\s+)?(?:an?\s+|the\s+)?{_EXP}\s*(?:of|:|-|–|should\s+be|shall\s+be|must\s+be|is)?\s*(?=(?:an?\s+)?№)", re.I),
    re.compile(rf"^\W*(?:(?:must|should|shall|who)\s+)*(?:(?:have|has|having|with|possess\w*)\s+)?(?:an?\s+|the\s+)?{_EXP}\W*$", re.I),  # experience and nothing else; 'bidder experience' is something else
    re.compile(rf"\b(?:with|having|of|for)\s+(?:an?\s+)?(?=№)", re.I), re.compile(rf"№\s*(?:of\s+)?(?:{_EXP}|(?:work|service)\b)?", re.I), re.compile(r"\bin\s+(?:total|all)\b", re.I),
    re.compile(r"\b(?:as\s+)?on\s+(?:the\s+)?(?:(?:last|due|closing|bid)\s+)?(?:submission\s+)?date(?:\s+of\s+(?:the\s+)?(?:bid\s+)?submission(?:\s+of\s+(?:the\s+)?bids?)?)?\b", re.I),
)
_TIE = re.compile(r"\b(?:in|with|at|as|of|for|under|from|by|within|on|to|into|not|no|same|such|other)\b", re.I)


def _of_any_work(clause: str, known: Iterable[str]) -> bool:
    """The years of a clause ('№') are tied to nothing: every wording in it is a known plain one and no other word is left."""
    clause = clause.replace("§", " ").replace("¤", " ")
    for rx in _PLAIN_YEARS:
        clause = rx.sub(" ", clause)
    return not _TIE.search(clause) and not re.search(r"\bexp(?:erienced?|eriences)?\b", clause, re.I) and not left(clause, known) and not re.search("[\ue000-\uf8ff]", clause)
_AFTER = re.compile(r"\bpost[\s-]*(?:qualification|graduation|degree)|\bafter\s+(?:graduat|qualif|obtaining|passing|completing)", re.I)
_TIED_ON = re.compile(r"^\W*(?:in|with|on|of|all|mostly|preferably|working|handling|managing|especially|within|out\s+of\s+which|at)\b", re.I)


def role(text: str, name: str, count: Any, years_field: Any, others: list[str], used: list[str], known: Iterable[str] = (), marks: Iterable[float] = ()) -> dict[str, Any]:
    """What the words of a row ask of one role: {total, in_role: years; field, projects: [{words, need}] (need None: not understood); unread: [words], qualified: the word stands right before the role}. ``used``: texts that have checks of
    their own (certificates, degrees); ``known``: further words that ask nothing here. ``years_field`` is the number the row gives beside its words: when the words do not
    print it, it is held against the role itself, the strictest reading."""
    out: dict[str, Any] = {"total": 0.0, "in_role": 0.0, "field": [], "projects": [], "unread": [], "qualified": False, "positions": []}
    printed, known = False, {*known, *_YEARS.split()}
    known_here, marks = known, set(marks)
    for sentence in sentences(text):
        said = _own(sentence, name, others)
        if said is None:
            continue
        said, hits = re.subn(r"\bqualified\s+(?=§)", " ", said, flags=re.I)  # right before the role; whether it asks anything is for the caller to say
        out["qualified"] = out["qualified"] or bool(hits)
        known = known_here
        out["positions"] += [p for p in other_positions(sentence, name, others) if p not in out["positions"]]
        texts: dict[str, str] = {}  # names with a check of their own keep their place: beside years they are what the years are tied to
        for u in sorted((u for u in used if u.strip()), key=len, reverse=True):
            mark = chr(0xE000 + len(texts))
            said, hits = re.subn(rf"(?<!\w){re.escape(u.strip())}(?!\w)", mark, said, flags=re.I)
            if hits:
                texts[mark] = u.strip()
        said = re.sub(rf"({N})\s*\(\s*({N})\s*\)", lambda m: f"{max(number(m.group(1)), number(m.group(2))):g}", said, flags=re.I)  # 'five (5)'
        said = _FEWEST.sub(" ", _harmless_out(said))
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
            if PROJECT.search(clause) and not (spans and not NUMBER.search(SPAN.sub(" ", clause)) and not re.search(r"\b(?:several|multiple|many|various)\b", clause, re.I)):  # '5 years in e-governance projects' asks years, no number of projects
                out["projects"].append({"words": words, "need": projects_in(clause.replace("§", " "))})
                if not spans:
                    continue
            if not spans:
                apart = _IN_ROLE.sub(" ", clause)
                if left(clause.replace("§", " ").replace("¤", " "), known) or re.search(r"\bexperience\b", clause, re.I) and not _of_any_work(apart, known):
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
        said = _FEWEST.sub(" ", _harmless_out(sentence))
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
        # 'at each position', 'for the post': a preposition that is left ties the people to something
        out += re.findall(rf"\b(?:in|at|as|for|from|within|under|not|no|same|such|other)\b(?!\s*$)|\bwith\b(?!\s*(?:\d|$))", re.sub(r"\s+", " ", said).strip(" .,;:"), re.I)
        out += left(said, {*PLAIN, *known, *(("professional", "professionals", "expert", "experts") if kind else ())})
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
