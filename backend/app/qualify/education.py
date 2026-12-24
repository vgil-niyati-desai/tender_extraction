"""Degrees as the PMS staff record writes them ('BE(IT)', 'BSC(CS)MCA', 'BACHELOR OF TECHNOLOGY - COMPUTER ENGINEERING'), against what a tender asks.

DECISIONS 22: education on the staff record proves that degree, and is marked ``FROM_RECORD``; where the tender wants degree certificates or copies as the proof
it is only possible. What an entry leaves open is not filled in: a 'BE' without a field is no computer degree, an unfinished course is no degree."""
from __future__ import annotations

import re
from typing import Any

from . import checks as C
from .cv import _DEGREES

FROM_RECORD = "degree from PMS record, certificate not attached"

_D = r"\.?\s?"
_NAMES = (
    ("BE", rf"\bB{_D}E\b|\bbachelor(?:['’]?s)?\s+(?:of|in)\s+(?:\w+\s+)?engineering\b"), ("BTECH", rf"\bB{_D}TECH\b|\bbachelor(?:['’]?s)?\s+(?:of|in)\s+technology\b"),
    ("ME", rf"\bM{_D}E\b|\bmasters?\s+(?:of|in)\s+(?:\w+\s+)?engineering\b"), ("MTECH", rf"\bM{_D}TECH\b|\bmasters?\s+(?:of|in)\s+technology\b"),
    ("MCA", rf"\bM{_D}C{_D}A\b|\bmasters?\s+(?:of|in)\s+computer\s+applications?\b"), ("BCA", rf"\bB{_D}C{_D}A\b|\bbachelor(?:['’]?s)?\s+(?:of|in)\s+computer\s+applications?\b"),
    ("MSC", rf"\bM{_D}SC\b|\bmasters?\s+of\s+science\b"), ("BSC", rf"\bB{_D}SC\b|\bbachelor(?:['’]?s)?\s+of\s+science\b"),
    ("MBA", rf"\bM{_D}B{_D}A\b|\bmasters?\s+(?:of|in)\s+business\s+administration\b"), ("BBA", rf"\bB{_D}B{_D}A\b"), ("MCOM", rf"\bM{_D}COM\b|\bmasters?\s+of\s+commerce\b"),
    ("BCOM", rf"\bB{_D}COM\b|\bbachelor(?:['’]?s)?\s+of\s+commerce\b"), ("MA", rf"\bM{_D}A\b|\bmasters?\s+of\s+arts\b"), ("BA", rf"(?<![\w.-])B{_D}A\b|\bbachelor(?:['’]?s)?\s+of\s+arts\b"),
    ("PHD", rf"\bPH{_D}D\b|\bdoctor(?:ate)?\b"), ("PGDM", r"\bPGDB?M\b"),
)
_NAMES = tuple((n, re.compile(rx, re.I)) for n, rx in _NAMES)
BACHELOR, MASTER = {"BE", "BTECH", "BCA", "BSC", "BBA", "BCOM", "BA"}, {"ME", "MTECH", "MCA", "MSC", "MBA", "MCOM", "MA"}
ENGINEER = {"BE", "BTECH", "ME", "MTECH"}
_LIKE = {"BE": {"BTECH"}, "BTECH": {"BE"}, "ME": {"MTECH"}, "MTECH": {"ME"}, "PGDBM": {"PGDM"}}  # the same degree under the name of another university
_HIGHER = {"BE": {"ME", "MTECH"}, "BTECH": {"ME", "MTECH"}, "BCA": {"MCA"}, "BSC": {"MSC"}, "BCOM": {"MCOM"}, "BBA": {"MBA"}, "BA": {"MA"}}
_UNFINISHED = re.compile(r"\bATKT\b|\bback\s?logs?\b|\brunning\b|\bcontinu|\bfail|\bdrop\s?out\b|\bstudying\b|\b(?:I{1,3}|[1-4])(?:st|nd|rd|th)\s+yr\b|\bbonafide\b|\bp[eu]rsu?ing\b|\bappear|\bfinal\b|\b[FST]Y\b|\bincomplete\b|\bdropped\b|\bdiscontinued\b|\b(?:I{1,3}|[1-4])(?:st|nd|rd|th)\s+year\b|\bexpected\b|\bawaited\b", re.I)
_COURSE = re.compile(r"\bcertificate\s+course\b|\bcertificate\s+in\b|\(\s*\w+\s+course\s*\)", re.I)
_LOWER = re.compile(r"^\W*(?:\w+\s+){0,3}(?:dip?lom\w*|dimploma|dmploma|depolama|poly(?:technic)?|ITI)\b", re.I)

_FIELDS = (  # short forms only in capitals
    ("computing", re.compile(r"(?i:\bco[mn]puter|\bcomp\b|\binformation\s+tech|\bsoftware\b|\bdata\s+science\b|\bart\w*\s+intelligence\b|\bmachine\s+learning\b|\bcyber|\binformatics\b)|\b(?:CS|CSE|IT|AI|MCA|BCA)\b")),
    ("electronics", re.compile(r"(?i:\bele[ck]?tronic|\btele\s?com)|\b(?:E&TC|ENTC|EXTC|ETC|ET&C|ECE|EC|E&C)(?!\w)")), ("electrical", re.compile(r"(?i:\belectrical\b)|\bEE\b")),
    ("mechanical", re.compile(r"(?i:\bmech)|\bME\b")), ("civil", re.compile(r"(?i:\bcivil\b)")), ("networking", re.compile(r"(?i:\bnetwork)")),
    ("finance", re.compile(r"(?i:\bfin(?:a+nce)?\b|\baccount|\bbanking\b)")), ("marketing", re.compile(r"(?i:\bmarketing\b)")), ("personnel", re.compile(r"(?i:\bhuman\s+resource|\bpersonn?el\b)|\bHR\b")),
    ("mathematics", re.compile(r"(?i:\bmath|\bstatistic)")), ("science", re.compile(r"(?i:\bphysics\b|\bchemi?e?stry\b|\bbiotech)")),
)
_ANY_FIELD = re.compile(r"\bany\s+(?:\w+\s+)?(?:discipline|stream|branch|field|subject|speciali[sz]ation)s?\b", re.I)
_WANTS_PAPERS = re.compile(
    r"\b(?:degree|educational?|academic|qualification)s?\b[\s\w,/&]{0,30}?\b(?:certificates?|cop(?:y|ies)|testimonials?|mark\s?-?sheets?)\b|"
    r"\b(?:cop(?:y|ies)|certificates?|proofs?)\s+of\s+(?:\w+\s+){0,3}?(?:degrees?|education\w*|academic|qualifications?)\b|\bmark\s?-?sheets?\b", re.I)
_BESIDE = re.compile(r"\b(?:premier|reputed|top|NIRF|IITs?|NITs?|first\s+class|first\s+division|distinction)\b|\d\s*%", re.I)


def fields_of(text: str) -> set[str]:
    return {name for name, rx in _FIELDS if rx.search(text)}


def recorded(person: dict[str, Any], year: int | None = None) -> list[dict[str, Any]]:
    """[{degree, fields, entry}] of a staff record. An entry that names the year of the bid or a later one may not have been held on that day."""
    out = []
    for entry in person.get("education") or []:
        entry = " ".join(str(entry).split())
        years = [int(y) for y in re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", entry)]
        if _LOWER.search(entry):  # 'POLY(IT)BE(IT)': the degree stands behind the diploma
            entry = entry.partition(")")[2].strip()
        if not entry or _COURSE.search(entry) or _UNFINISHED.search(entry) or (year and years and max(years) >= year):
            continue
        bare = re.sub(r"\([^)]*\)?", lambda m: " " * len(m.group(0)), entry)  # 'BE(ME)' is a mechanical B.E., no M.E.
        found = sorted((m.start(), name) for name, rx in _NAMES if (m := rx.search(bare)))
        for k, (at, name) in enumerate(found):
            said = entry[at:found[k + 1][0] if k + 1 < len(found) else len(entry)]
            out.append({"degree": name, "fields": {"computing"} if name in ("MCA", "BCA") else fields_of(re.sub(r"^M\.?\s?E\b", " ", said, flags=re.I) if name == "ME" else said), "entry": entry})
    return out


def asked(qualification: Any) -> list[dict[str, Any]]:
    """The degrees a role asks for, one entry per degree that must be held: {degrees, fields (empty: any), said, unread (a field that is not known here)}."""
    out: list[dict[str, Any]] = []
    text = str(qualification or "")
    for _, rx in _DEGREES:  # 'B.E. IT' is one demand, its dots end no sentence
        text = re.sub(rf"(?:{rx.pattern})\.?", lambda m: m.group(0).replace(".", "") + " " if "." in m.group(0) and not re.search(r"\w{6}", m.group(0)) else m.group(0), text)
    for clause in C._clauses(text):
        clause = re.sub(r"\b(?:be|me|ma|am|ca)\b", " ", clause)  # words, not degrees
        if opt := C._OPTIONAL.search(clause):
            clause = clause[:opt.start()].rpartition(",")[0] if len(clause[opt.end():].split()) < 3 else clause[:opt.start()]  # 'B.E., MBA preferred' keeps the B.E.
        first = len(out)
        for said in re.split(r"\band\b(?!\s*/)|\bwith\b|\+(?!\w)", clause):
            names = {C._norm_degree(m.group(1)) for m in C._DEGREE_TOKEN.finditer(said)} - {"CA", "ICWA", "CMA"}
            engineer = re.search(r"\bengineer(?:ing)?\b", said, re.I)
            if not names and re.search(r"\btechnical\s+graduat", said, re.I):
                out.append({"degrees": ENGINEER | {"MCA", "BCA"}, "fields": set(), "said": said.strip(), "unread": False})
                continue
            if not names and re.search(r"\bpost[\s-]?graduat|\bmasters?\b", said, re.I):
                names = {"ME", "MTECH"} if engineer else set(MASTER)
            elif not names and re.search(r"\bgraduat|\bbachelor|\bdegree\b", said, re.I) and not re.search(r"\bdiploma\b", said, re.I):
                names = {"BE", "BTECH"} if engineer else BACHELOR | MASTER  # a post-graduate is a graduate
            if not names:
                if len(out) > first and fields_of(said) and not re.search(r"\bcertif", said, re.I):  # 'B.E. in Computer Science and Electronics'
                    out[-1]["fields"] |= fields_of(said)
                continue
            names = names | {x for n in names for x in _LIKE.get(n, ())}
            if re.search(r"\bor\s+(?:higher|above)\b|\bminimum\b|\bat\s+least\b", said, re.I):
                names |= {x for n in names for x in _HIGHER.get(n, ())}
            field = "" if _ANY_FIELD.search(said) else " ".join(re.findall(r"\bin\s+(.+)|\(([^)]*)\)", said, re.I) and [a or b for a, b in re.findall(r"\bin\s+(.+)|\(([^)]*)\)", said, re.I)])
            fields = fields_of(field) or (set() if _ANY_FIELD.search(said) else fields_of(C._DEGREE_TOKEN.sub(" ", re.sub(r"\d.*", " ", said))) - {"finance", "marketing", "personnel"})  # 'B.E. IT'
            plain = re.sub(r"\b(?:engineering|technology|science|relevant|related|field|discipline|or|equivalent|higher|from|an?|the|recogni[sz]ed|university|institut\w+)\b|\W", "", field, flags=re.I)
            out.append({"degrees": names, "fields": fields, "said": " ".join(said.split()), "unread": bool(plain) and not fields})
    return out


def holds(degrees: list[dict[str, Any]], ask: dict[str, Any]) -> dict[str, Any] | None:
    """The recorded degree that is the one asked, in a field asked. None too when the tender's field is not known here or the record names no field."""
    return next((d for d in degrees if d["degree"] in ask["degrees"] and not ask["unread"] and (not ask["fields"] or ask["fields"] & d["fields"])), None)


def is_a_job(kind: str) -> bool:
    """'network engineers', 'software professionals', 'technical support staff': what the people do, which no degree shows (DECISIONS 22 is about education only)."""
    if re.search(r"\b(?:developers?|programmers?|testers?|administrators?|analysts?|architects?|designers?|consultants?|managers?|support|network\w*|security|software|hardware|cloud|database|field|service|maintenance)\b", kind, re.I):
        return True
    return bool(re.search(r"\bengineers?\b", kind, re.I)) and not re.search(r"\bgraduate|\bqualified\b", kind, re.I)


_NO_DEGREE_PAPER = re.compile(
    r"\bbona\s?fide\b|\btransfer\s+certificate\b|\bleaving\s+certificate\b|\bmigration\b|\bsemester\b|\bstatement\s+of\s+marks?\b|\bmarks?\s?-?\s?(?:sheet|memo|list)\b|\bgrade\s+(?:card|sheet)\b|"
    r"\bfail(?:ed|s)?\b|\bATKT\b|\bstudents?\b|\bstudying\b|\badmit\s+card\b|\bhall\s+ticket\b|\bnot\b|\bappl(?:y|ied|ication)\b|\beligib\w+|\bscholarship\b|\bfees?\b|\breceipt\b|\badmission\b|\bleading\s+to\b|"
    r"\b(?:first|second|third|fourth|fifth|final|1st|2nd|3rd|4th)\s+(?:year|part|rank|prize)\b|\bpart\s*-?\s*(?:I+|\d)\b|\bsubjects?\b|\battempt\b|\brank\b|\bprize\b|\bdegree\s+course\b|\bcourse\s+of\s+study\b|\bpursuing\b", re.I)
_NAMED = "(?:" + "|".join(rx.pattern for _, rx in _DEGREES) + r"|(?i:\b(?:bachelor|master)(?:['’]?s)?\s+of\s+(?:engineering|technology|science|commerce|arts|computer\s+applications?|business\s+administration)\b))"
_BEHIND = r"(?:\s*\([^)]{2,60}\)|\s+in\s+[A-Z][\w&,/ ]{2,60}?(?=\s+(?:has|have|is|was|at|on|with|held|examination|\d)|[.;\n]|$))?"
_CONFERS = tuple(re.compile(rx) for rx in (  # the words of the award and the degree in one sentence; nothing else counts
    rf"(?i:\b(?:(?:has|have|having)\s+been|was|were|is|are|is\s+hereby|are\s+hereby|hereby)\s+(?:duly\s+)?(?:conferred|awarded|admitted\s+to)(?:\s+(?:with|upon|on))?\s+the\s+degree\s+of)\s+(?P<d>{_NAMED}{_BEHIND})",
    rf"(?i:\bthe\s+degree\s+of)\s+(?P<d>{_NAMED}{_BEHIND})(?i:\s+(?:has\s+been|have\s+been|is|was|is\s+hereby)\s+(?:duly\s+)?(?:conferred|awarded))",
    rf"(?i:\bpassed\s+the)\s+(?P<d>{_NAMED}{_BEHIND})(?i:\s+(?:degree\s+)?examination)",
    rf"(?i:^\W*(?:[\w.,' ]{{0,80}}\s)?(?:passing\s+certificate|convocation))\W+(?P<d>{_NAMED}(?:\s+(?!in\b)[A-Z][\w& ]{{2,40}}?(?=\s+\d|$)|{_BEHIND}))",
))


_NO_NAME = set("""this that the it is certificate certified certify certifies university institute college board state provisional degree convocation passing examination held in of and he she his her mr mrs ms dr shri smt kumari above
said has have been was on at by reg no number roll seat nagpur pune mumbai maharashtra india technological academic senate council hereby bachelor master engineering technology science faculty department""".split())


def _of_somebody_else(before: str, who: list[str]) -> bool:
    """The words before an award name a person who is not the one the paper is filed under."""
    names = [w for w in re.findall(r"\b[A-Z][A-Za-z]+\b", before) if w.lower() not in _NO_NAME]
    pairs = re.findall(r"\b([A-Z][A-Za-z]+)\s+(?:[A-Z][A-Za-z.]*\s+)?([A-Z][A-Za-z]+)\b", before)
    named = [p for p in pairs if not {x.lower() for x in p} & _NO_NAME]
    return bool(who and names and named and not {x.lower() for x in re.findall(r"[A-Za-z]+", " ".join(named[-1]))} & set(who))  # the name nearest to the award


def on_paper(text: str, year: int | None = None, who: list[str] | None = None) -> list[dict[str, Any]]:
    """The degrees a page confers, each with the words that name it. The award and the degree must stand in one sentence; a page that is anything else (a mark sheet, an
    application, one year or one subject passed, a prize) confers none, whatever it names. Capitals decide: 'to be' is no B.E."""
    flat = " ".join(text.split())
    if _NO_DEGREE_PAPER.search(flat):
        return []
    return [{**d, "entry": said} for rx in _CONFERS for m in rx.finditer(flat) if not _of_somebody_else(re.split(r"(?<=[a-z\d])\.\s", flat[:m.start()])[-1][-160:], who or []) and
            not re.search(r"\b(?:shall|will|would|may|to)\s+(?:be\s+)?$", flat[:m.start()], re.I) for said in [m.group("d").strip()] for d in recorded({"education": [said]}, year)]


def of_kind(degrees: list[dict[str, Any]], kind: str) -> dict[str, Any] | None:
    """The recorded degree that makes a person one of the kind a headcount asks for ('technically qualified', 'IT professionals', 'civil graduates'). None for a kind that is
    a job ('developers') or says nothing a degree could show ('experts')."""
    if is_a_job(kind) or re.search(r"\bcertified\b", kind, re.I):
        return None
    if branch := fields_of(kind):  # the field the tender names must stand on the record
        degrees = [d for d in degrees if d["fields"] & branch]
    computing = next((d for d in degrees if "computing" in d["fields"] and d["degree"] in ENGINEER | {"MCA", "BCA", "BSC", "MSC"}), None)
    if re.search(r"\b(?-i:IT|ICT)\b", kind, re.I):
        return computing
    if re.search(r"\btechnical|\bqualified\b|\bgraduate\s+engineers?\b|\bengineering\s+graduates?\b", kind, re.I):
        return computing or next((d for d in degrees if d["degree"] in ENGINEER), None)
    if re.search(r"\bpost\s?-?\s?graduates?\b", kind, re.I):
        return next((d for d in degrees if d["degree"] in MASTER), None)
    return (degrees or [None])[0] if re.search(r"\bgraduates?\b", kind, re.I) else None


_DIPLOMA = re.compile(r"\bG\s?NIIT\b|\bPG\s?-?\s?DCA\w*|\bPG\s?-?\s?DAC\b|\bDOEACC\W+['‘]?[OABC]['’]?\W*\s?-?\s?LEVEL\b|\bADCSS?AA?\b", re.I)  # titles that are a diploma in computing by themselves
_NO_COMPUTING = re.compile(r"\btyping\b|\btally\b|\bDTP\b|\boffice\s+automation\b|\bMS\s?-?\s?(?:CIT|office)\b|\baccount|\bdesign|\banimation\b|\boperator\b|\bbasic\b", re.I)


def computing_diploma(person: dict[str, Any], year: int | None = None) -> dict[str, Any] | None:
    """A finished diploma in computing on the staff record ('DIPLOMA(IT)', 'POLY(CS)', GNIIT). It counts only where the tender accepts diplomas."""
    for entry in person.get("education") or []:
        entry = " ".join(str(entry).split())
        years = [int(y) for y in re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", entry)]
        diploma = _DIPLOMA.search(entry) or (_LOWER.search(entry) and not re.search(r"\bITI\b", entry, re.I) and "computing" in fields_of(entry))
        if diploma and not _NO_COMPUTING.search(entry) and not _UNFINISHED.search(entry) and not _COURSE.search(entry) and not (year and years and max(years) >= year):
            return {"degree": "DIPLOMA", "fields": {"computing"}, "entry": entry}
    return None


def takes_diplomas(crit: dict[str, Any]) -> bool:
    """The tender itself says that a diploma is enough: 'degree or diploma', 'diploma holders are accepted'. Named beside 'and' or 'not' it is something else."""
    text = f"{crit.get('requirement') or ''} . {crit.get('evidence_required') or ''}"
    said = [s for s in re.split(r"(?<=[a-z)])[.;]\s+|\s\.\s|\n", text) if re.search(r"\bdiplomas?\b", s, re.I)]
    return bool(said) and all(re.search(r"(?:/|\bor\b)\s*(?:an?\s+)?(?:\w+\s+)?diplomas?\b|\bdiplomas?\s*(?:/|\bor\b)|\bdiploma\s+holders?\s+(?:are|will\s+be|shall\s+be|may\s+be)\s+(?:also\s+)?(?:accepted|considered|eligible|allowed)\b|"
                                        r"\b(?:with|having|holding)\s+an?\s+diploma\b", s, re.I) and not re.search(r"\bnot\b|\bno\b|\band\s+(?:an?\s+)?(?:\w+\s+)?diploma", s, re.I) for s in said)


_ONLY_A_DEGREE = set("""with having holding possessing who hold have has a an any the degree degrees diploma diplomas bachelor bachelors master masters graduate graduates graduation graduated in of or computer computers
science sciences it information technology engineering application applications software higher holder holders qualification qualifications s b e be tech btech m me mtech mca bca sc bsc msc""".split())


def asked_behind(words: str) -> list[dict[str, Any]] | None:
    """What stands behind the people counted, when it asks a degree and nothing else ('with a degree or diploma in computer science'): the degrees as in asked(), [] when a
    diploma alone is named. None when any word asks something more."""
    if not re.search(r"\b(?:degree|diploma|bachelor|master|graduat\w*|MCA|BCA|B\.?\s?E\b|[BM]\.?\s?Tech|[BM]\.?\s?Sc)", words, re.I) or not {w for w in re.findall(r"[a-z]+", words.lower())} <= _ONLY_A_DEGREE:
        return None
    return asked(re.sub(r"(?:/|\bor\b)?\s*(?:\ban?\s+)?\bdiplomas?\b\s*(?:/|\bor\b)?", " ", words, flags=re.I))


def wants_papers(crit: dict[str, Any]) -> bool:
    """The tender asks for degree certificates, copies or mark sheets as the proof: the record alone is then only possible."""
    return bool(_WANTS_PAPERS.search(f"{crit.get('evidence_required') or ''} . {crit.get('requirement') or ''}"))


def more_asked(qualification: Any) -> str:
    """A condition beside the degree that the record cannot show ('from a premier institute', '60 %'); '' when there is none."""
    m = _BESIDE.search(str(qualification or ""))
    return m.group(0) if m else ""
