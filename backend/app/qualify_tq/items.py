"""What earns a technical-scoring row's marks: which evidence check it needs, or why a person must score it.

The type comes from the whole row, in this order of trust: what the marking scheme counts, the proof the tender
accepts, then the condition's own words. A word such as 'experience', 'project' or 'certified' never decides alone:
'Project Manager experience' is a CV, 'certificate of completion for similar works' is past work, 'CA certificate for
turnover' is turnover. `sure` is False when only weak words speak; the caller may then ask the LLM (ask_type).

Pure functions except ask_type (one LLMThing call).
"""
from __future__ import annotations

import re
from typing import Any

from . import scheme as S

EXPERIENCE, YEARS, TURNOVER, OTHER_FIN = "experience", "years", "turnover", "other_financial"
CERT, OWNERSHIP, PRESENCE, HEADCOUNT, PERSON = "certification", "ownership", "presence", "headcount", "person"
REGISTRATION = "registration"
EVIDENCE_TYPES = (EXPERIENCE, YEARS, TURNOVER, OTHER_FIN, CERT, OWNERSHIP, PRESENCE, HEADCOUNT, REGISTRATION)
# the kinds of condition of DECISIONS 13, in its words: the gate that lets a kind decide, and the scorer per kind, read them from every row (``condition_kinds``)
CONDITION_KINDS = ("turnover", "net worth", "profit", "solvency", "certificates", "registration and tax", "company age", "years in a field", "past work", "staff", "office and place", "OEM", "person", "other")
_KIND_OF = {EXPERIENCE: "past work", TURNOVER: "turnover", CERT: "certificates", REGISTRATION: "registration and tax", PRESENCE: "office and place", HEADCOUNT: "staff", OWNERSHIP: "OEM", PERSON: "person"}
_KIND_OF_QUESTION = {"net_worth": "net worth", "profit": "profit", "solvency": "solvency", "years_in_business": "company age", "personnel": "staff", "local_presence": "office and place",
                     "tax_registration": "registration and tax", "certification": "certificates", "experience_similar_works": "past work"}


def condition_kinds(row_type_: str, questions: list[str], field: bool = False) -> list[str]:
    """Every kind of condition a row holds: its own and those of the further questions asked for it ('turnover with positive net worth'). A row follows its weakest kind."""
    own = [_KIND_OF[row_type_]] if row_type_ in _KIND_OF else []
    if row_type_ == YEARS:  # the firm's age, or its years in a line of work, which past work shows
        return ["years in a field" if field else "company age"]
    more = [_KIND_OF_QUESTION[q] for q in questions if q in _KIND_OF_QUESTION]
    return list(dict.fromkeys(own + more)) or ["other"]


MEETS, PARTIAL, UTV, DNM = "Meets", "Partially Meets", "Unable to Verify", "Does Not Meet"

# ---- why a person must score a row (the thing scored, not a passing mention)
PERSON_REASONS = [  # (reason, wording in the title or as the thing evaluated, wording in the accepted proof)
    ("key people / proposed team: scored from CVs",
     r"\bCVs?\b|curriculum|\bresumes?\b|key\s+(?:personnel|people|staff|experts?|professionals?)|(?:proposed|project|core|deployed|"
     r"implementation)\s+(?:team|resources?|manpower|personnel|staff)|team\s+(?:composition|structure|leader|lead|members?|strength)|"
     r"(?:project|programme|program|delivery)\s+(?:manager|director|head|lead)|consultants?\s+(?:team|proposed)|"
     r"functional\s+consultants?|(?:technical|solution|security|enterprise)\s+architect\b|resource\s+persons?|manpower\s+(?:deployment|"
     r"plan)|proposed\s+for\s+(?:deployment|the\s+project)",
     r"\bCVs?\b|curriculum|\bresumes?\b|bio-?data"),
    ("presentation / demonstration / proof of concept: scored by the committee",
     r"presentation|\bdemo(?:s|nstrations?)?\b|proof\s+of\s+concepts?|\bPoCs?\b|walk-?\s?through|simulation|prototype|interview|"
     r"\bresponses?\b[^.;]{0,30}\bquer",
     r"\bdemo(?:nstration)?s?\b|presentation|proof\s+of\s+concept|walk-?\s?through|test\s+login"),
    ("site visit: scored by the committee",
     r"(?:site|office|reference)s?\s+visits?|visit\s+to|(?:committee|purchaser|team)\s+(?:may|will|shall)\s+visit",
     r"(?:site\s+)?visits?\b"),
    ("approach, methodology or plan: scored by the committee",
     r"\bapproach\b|methodolog|work\s*plan|(?:implementation|project|training|exit|transition|migration|rollout|roll-out|deployment|"
     r"quality|risk)\s+(?:plan|strategy|approach)|\bstrategy\b|understanding\s+of|escalation|value\s+additions?|innovati\w+|"
     r"solution\s+(?:design|architecture)|self-?reliance|technology\s+stack|write-?up",
     r"approach\s+(?:paper|note)|methodology|write-?up|(?:plan|strategy)\s+document"),
    ("product features: checked against the requirement list, not from past documents",
     r"functional\s+(?:requirements?|compliance|coverage|specifications?)|feature|(?:product|technical|solution)\s+(?:capabilit\w+|"
     r"compliance|specifications?|features?)|compliance\s+(?:to|with|of|modules?|matrix)|(?:MIS|statutory)\b[^.;]{0,20}\breports?|"
     r"\bdeviations?\b|channel\s+security|usability",
     r"compliance\s+(?:matrix|sheet)|data\s*sheets?|brochures?|sample\s+reports?|screen\s*shots?|feature\s+list"),
    ("submission of documents in the tender's formats: checked by a person",
     r"(?:submission|completeness)\s+of\s+(?:the\s+)?(?:documents?|bid)|documents?\s+submission", r"copies\s+of\s+formats"),
    ("a market ranking of the product's maker: its published report is needed",
     r"gartner|forrester|magic\s+quadrant|\bIDC\b|OEM\s+leadership", r"gartner|forrester|\bIDC\b"),
]
_WORK_PROOF = re.compile(r"work\s*orders?|purchase\s+orders?|\bPOs?\b(?!\s*C)|\bWDC\b|completion|go-?\s*live|client\s+(?:\w+\s+)?(?:letters?|"
                         r"certificates?|references?|sign-?off|list)|(?:certificate|letter)s?\s+(?:from|of)\s+(?:the\s+)?(?:clients?|bank)|"
                         r"performance\s+(?:report|certificate)|contracts?|\bLOIs?\b|\bLOAs?\b|live\s+deployment|agreements?|"
                         r"audit\s+(?:reports?|trail)", re.I)
_OWN_PROOF = re.compile(r"copyright|\bIPR\b|source\s+code|patent|\bMAF\b|manufacturer'?s?\s+authori[sz]ation", re.I)
_FIN_PROOF = re.compile(r"audited|balance\s+sheet|\bCA\s+certificate|chartered\s+accountant|statutory\s+auditor|P\s*&\s*L|profit\s*(?:&|and)\s*loss",
                        re.I)
_STAFF_PROOF = re.compile(r"\bE?PF\b|\bEPFO\b|\bESIC?\b|payroll|HR\s+(?:head|manager|declaration|certificate)|employee\s+list", re.I)
_OFFICE_PROOF = re.compile(r"rent(?:al)?\s+agreement|lease|electricity\s+bill|trade\s+licen[cs]e|shop\s*(?:&|and)\s*establishment|"
                           r"list\s+of\s+cent", re.I)

# ---- the condition's own words
_ON_ROLLS = re.compile(r"\b(?:on|in)\s+(?:its|the|their|company'?s?|own)?\s*(?:company\s+|bidder'?s?\s+)?(?:pay\s*rolls?|rolls?)\b|"
                       r"\b(?:full[\s-]?time|permanent|regular|technical(?:ly\s+qualified)?|total|number\s+of|no\.?\s+of|\d+\+?)\s+(?:\w+\s+){0,2}"
                       r"employees\b|(?:man\s*power|staff|employee)\s+strength|\bon\s+roll", re.I)
_TURNOVER = re.compile(r"turnover|revenue\s+(?:from|of|in)|annual\s+revenue", re.I)
_OTHER_FIN = re.compile(r"net[\s-]*worth|\bprofit|solvency|liquid\s+assets|working\s+capital|credit\s+(?:rating|facility)", re.I)
_YEARS_OF_FIRM = re.compile(r"years?\s+(?:of\s+)?(?:operations?|existence|establishment|incorporation|standing|experience|in\s+(?:business|"
                            r"operation|existence))|years?\s+since\s+incorporation|(?:in\s+)?(?:existence|operation|operating|business)\b[^.;]"
                            r"{0,60}\byears?|standing\s+of\s+the\s+(?:firm|bidder|company)|\(\s*in\s+years\s*\)|"
                            r"experience\s+of\s+(?:the\s+)?(?:bidder|firm|company)\b[^.;]{0,30}\byears?|completed\s+year", re.I)
_CERT_NAME = re.compile(r"\bISO\b|\bCMMI?\b|\bSTQC\b|\bCERT-?In\b|\bPCI[\s-]?DSS\b|\bSOC\s*[123]\b|quality\s+certif|certifications?\s+held|"
                        r"(?:product|security|quality)\s+certificat|empanel+(?:ed|ment)|accredit|security\s+audit\s+certificat", re.I)
_OWN = re.compile(r"\b(?:be|is|being)\s+(?:an?\s+|the\s+)?(?:OEM|original\s+(?:equipment|software)|owner|developer)\b|\bIPR\b|copyright|"
                  r"source\s+code|own(?:s|ership)?\s+(?:of\s+)?(?:the\s+)?(?:product|software|source|solution)|manufacturer'?s?\s+"
                  r"authori[sz]ation|\bMAF\b|authori[sz]ed\s+(?:partner|reseller)", re.I)
_OFFICE = re.compile(r"\b(?:local|branch|registered|head|corporate|regional)?\s*(?:/\s*\w+\s+)*(?:offices?|HQ|headquarters?)\b|"
                     r"(?:support|service|development|delivery)\s+cent(?:re|er)s?|local\s+presence", re.I)
_WORK = re.compile(r"\bexperience\b|\bprojects?\b|assignments?|\b(?:work|purchase)\s*orders?|\borders?\b|\bexecuted\b|implement(?:ed|ation)|"
                   r"install\s?ations?|\bintegrat(?:ed|ion|ing)|\bmigrat\w+|\blive\b|clients?\b|clientele|similar\s+works?|credentials?|"
                   r"deploy(?:ed|ments?)|\bdeliver(?:ed|y)\b|worked\s+with|drill", re.I)
_REGISTRATION = re.compile(r"\bGST(?:IN)?\b|\bPAN\b|certificate\s+of\s+incorporation|\bCOI\b|\bEPFO?\b|\bESIC?\b|"
                           r"statutory\s+registrations?|regulatory\s+doc\w*|\bMSME\b|\bUdyam\b", re.I)
_SELF_ONLY = re.compile(r"self[\s-]*(?:certif\w+|declaration)|undertaking|declaration", re.I)


def asks_ownership(item: dict[str, Any]) -> bool:
    """The row, or the proof it accepts, asks who owns or makes the software, or the maker's authorisation."""
    return bool(_OWN.search(f"{item.get('title') or ''}. {item.get('description') or ''}") or _OWN_PROOF.search(printed_proof(item)))


def printed_proof(item: dict[str, Any]) -> str:
    return " ".join(str(item.get("evidence_required") or "").split())


def _thing_scored(item: dict[str, Any]) -> str:
    """The title and the row's text without its marking clauses."""
    return f"{item.get('title') or ''}. {strip_marking(str(item.get('description') or item.get('source_quote') or ''))}"


_MARK_TOKEN = rf"(?:{S._N}|nil|zero)\s*{S._MK}"
_MARK_HEAD = re.compile(r"\b(?:(?:basis\s+of|method\s+of)\s+marking|marking\s+(?:scheme|criteria|system)|scoring(?:\s+pattern)?|slabs?|marks?\s+(?:"
                        r"distribution|allocation|break-?up)|(?:marks|points)\s+(?:would|will|shall)\s+be\s+(?:awarded|given|allotted))\b"
                        r"[^:;\n]{0,40}:\s*", re.I)


def strip_marking(text: str) -> str:
    """A row's text without the clauses that only say how marks are given. A condition inside a marking clause ('full
    marks if all modules are implemented') stays, without the marks."""
    t = re.sub(rf"\(?\s*\bmax(?:imum)?\.?\s*(?:marks?|points?|score)\s*(?:[:=-]|is|of)*\s*{S._N}\s*(?:{S._MK})?\s*\)?\s*[.;]?", " ", S.normalise(text), flags=re.I)  # 'Maximum Marks: 15'
    head = _MARK_HEAD.search(t)
    if head and len(t[:head.start()].split()) >= 4:
        t = t[:head.start()]
    keep = []
    for clause in re.split(r"(?<=[;\n])|(?<!Rs)(?<!No)(?<!Nos)(?<!Cr)(?<!cr)(?<!viz)(?<!Lev)\.\s+(?=[A-Z0-9(<>*])", t):
        sep = "; " if clause.rstrip().endswith(";") else ". "
        c = clause.strip(" ;\n")
        if not c:
            continue
        full = S._FULL.search(c + ".")
        if full:
            c = c[:full.start()] + " " + full.group(1)
        c = re.sub(r"(?:,|;|\band\b)?\s*\b(?:otherwise|else)\b.*$", "", c, flags=re.I)
        if S._PER.search(c) or S._PER_AFTER.search(c):  # '5 marks per project', '3 marks each, max 12'
            before = re.split(_MARK_TOKEN, c, maxsplit=1, flags=re.I)[0]
            c = before if len(before.split()) >= 5 else ""
        elif S.pairs(c):  # 'A: 5 marks': a slab; its label is read by the scheme, a longer clause keeps its words
            c = re.sub(rf"\s*[:=\-(\[]*\s*{_MARK_TOKEN}\s*[)\]]?", " ", c, flags=re.I)
            c = c if len(c.split()) >= 7 and not S.bounds(c) else ""
        elif re.search(_MARK_TOKEN, c, re.I) or S._PRORATA.search(c) or S._PARTIAL.search(c):
            c = re.sub(rf"(?:{_MARK_TOKEN})(?:\s+(?:if|for|when)\s+(?:complied|compliance))?", " ", c, flags=re.I)
            c = "" if S._PRORATA.search(c) or S._PARTIAL.search(c) or len(c.split()) < 4 else c
        if re.fullmatch(r"\W*(?:based\s+on\b.*)?\W*", c, re.I) and len(c.split()) < 3:
            c = ""
        if c.strip():
            keep.append(c.strip(" ;,.-") + sep)
    return re.sub(r"\s+", " ", "".join(keep)).strip(" ;.")


_PERIOD_OF_WORKS = re.compile(r"\b(?:(?:in|during|within|over|for)\s+)?(?:any\s+of\s+)?(?:the\s+)?(?:last|past|previous|preceding)\s+(?:\(?\w+\)?\s+){1,3}?years?\b|"
                              r"\b(?:operation|operational|live|running|use|maintained|working)\b[^.;]{0,25}?\b(?:since|for|from)\b[^.;]{0,20}?\byears?\b", re.I)
_DID_WORKS = re.compile(r"\b(?:constructed|supplied|installed|implemented|developed|printed|executed|completed|delivered|built|laid|commissioned|carried\s+out|undertaken|provided|rolled\s+out)\b", re.I)


def _years_of_the_firm(text: str) -> bool:
    """The years counted are the firm's own, not the period in which works were done or how long a system has been live."""
    rest = _PERIOD_OF_WORKS.sub(" ", text)
    return bool(re.search(r"\b(?:years?|yrs?)\b", rest, re.I)) or not _DID_WORKS.search(text)


def row_type(item: dict[str, Any], scheme: dict[str, Any] | None = None) -> dict[str, Any]:
    """{type, sure, why}. `why` is shown to the user; for 'person' it is the reason a person must score the row."""
    scheme = scheme or S.read(item)
    title, proof = str(item.get("title") or ""), printed_proof(item)
    scored = _thing_scored(item)
    body = str(item.get("description") or item.get("source_quote") or "")
    whole = f"{title}. {body}"
    mode, measure = str(item.get("evaluation_mode") or ""), scheme.get("measure")

    def got(t: str, why: str, sure: bool = True) -> dict[str, Any]:
        return {"type": t, "sure": sure, "why": why}

    if _REGISTRATION.search(title) or len(set(x.lower() for x in _REGISTRATION.findall(scored))) >= 2:
        return got(REGISTRATION, "the company's own registrations (GST, PAN, incorporation, EPF ...)")
    from .whole_row import asks_company_age_only
    if asks_company_age_only(strip_marking(body) or title) and _years_of_the_firm(whole) and (measure in (None, "years") or not _WORK.search(title)):
        return got(YEARS, "how long the company has existed")
    on_rolls = bool(_ON_ROLLS.search(whole)) or bool(_STAFF_PROOF.search(proof))
    proposed = re.search(r"\bproposed\b|\bCVs?\b|curriculum|resource\s+person|deploy(?:ed|ment)\s+on\s+this", f"{whole} {proof}", re.I)
    if on_rolls and not proposed and not _WORK_PROOF.search(proof):
        return got(HEADCOUNT, "number of people on the firm's rolls")
    if _OWN_PROOF.search(proof) and not re.search(PERSON_REASONS[1][1], title, re.I):
        return got(OWNERSHIP, "ownership of the product (IPR / copyright) or its maker's authorisation")
    # a person scores it: said by the title, or by the accepted proof, unless the proof is papers of finished work
    work_proof = bool(_WORK_PROOF.search(proof))
    for reason, words, proofs in PERSON_REASONS:
        in_title, in_proof = re.search(words, title, re.I), re.search(proofs, proof, re.I)
        if in_title and re.match(r"\s*\w*\s*(?:past\s+)?experience\s+(?:in|of|on|with)\b", title, re.I) and \
                not reason.startswith("key people"):
            in_title = None  # 'Experience in training delivery': past work
        if in_title and work_proof and not in_proof:
            continue  # its proof is work orders / completion certificates: past work of the firm
        if in_title or in_proof or (mode == "committee_hitl" and re.search(words, body, re.I)):
            return got(PERSON, reason)
        lead = re.search(rf"\b(?:evaluat\w+|assess\w+|based\s+(?:up)?on|judged|scored)\b[^.;]{{0,60}}?(?:{words})", body, re.I)
        if lead and not work_proof:
            return got(PERSON, reason, sure=mode != "deterministic_slab")
    if mode == "cv_rubric" and not work_proof:
        return got(PERSON, PERSON_REASONS[0][0])
    # what the scheme counts
    if _TURNOVER.search(whole) and (measure in (None, "rupees") or not _WORK_PROOF.search(proof)) and \
            not re.search(r"(?:client|customer|company)\W+(?:\w+\W+){0,3}turnover", scored, re.I):
        return got(TURNOVER, "turnover from CA certificates / audited statements")
    if _OTHER_FIN.search(title) or (_OTHER_FIN.search(scored) and _FIN_PROOF.search(proof) and not _WORK.search(title)):
        return got(OTHER_FIN, "net worth / profit / solvency from the company's financial papers")
    if measure == "years" and not _years_of_the_firm(whole):  # 'one RCC bridge during the last ten years': the years are the period of the works
        measure = None
    if measure == "years" and scheme["kind"] in ("bands", "per_unit", "base_increment", "all_or_nothing", "proportional"):
        return got(YEARS, "years the firm has worked")
    if _YEARS_OF_FIRM.search(scored) and _years_of_the_firm(whole) and not _WORK_PROOF.search(proof) and measure in (None, "years"):
        return got(YEARS, "years the firm has worked", sure=measure == "years")
    if measure == "centres" or (_OFFICE.search(title) and not work_proof) or _OFFICE_PROOF.search(proof):
        return got(PRESENCE, "an office or support centre at a place")
    if _OWN_PROOF.search(proof) or (_OWN.search(scored) and not work_proof):
        return got(OWNERSHIP, "ownership of the product (IPR / copyright) or its maker's authorisation")
    if work_proof and not re.search(r"\bISO\b|\bCMMI?\b|\bSTQC\b", whole, re.I):
        return got(EXPERIENCE, "past work of the firm (its proof is work orders / completion certificates)")
    labels = " ".join(str(b.get("label") or "") for b in scheme.get("bands") or [])
    if measure == "certificates" and not re.search(r"completion|works?\b|client", scored, re.I) or _CERT_NAME.search(title) or \
            (_CERT_NAME.search(f"{scored} {labels}") and not _WORK.search(title)):
        return got(CERT, "certificates held by the bidder")
    if measure in ("projects", "clients", "states") or work_proof:
        return got(EXPERIENCE, "past work of the firm")
    if _WORK.search(scored):
        return got(EXPERIENCE, "past work of the firm", sure=bool(_WORK.search(title)) and mode != "committee_hitl")
    if _OFFICE.search(scored):
        return got(PRESENCE, "an office or support centre at a place", sure=False)
    return got(PERSON, "no check of past documents fits this row; a person must score it", sure=False)


_TYPE_HELP = {
    EXPERIENCE: "past projects, clients, live installations, integrations or migrations the FIRM has done",
    YEARS: "how many years the firm has existed or worked in a field",
    TURNOVER: "the firm's turnover / revenue", OTHER_FIN: "net worth, profit, solvency or other financial figures",
    REGISTRATION: "the company's own registrations: GST, PAN, certificate of incorporation, EPF, ESI, Udyam",
    CERT: "certificates or empanelments held by the bidder or its product (ISO, CMMI, STQC ...)",
    OWNERSHIP: "the bidder owns or makes the product (OEM, IPR, copyright) or is authorised by its maker",
    PRESENCE: "an office, centre or team at a place", HEADCOUNT: "number of employees on the firm's rolls",
    PERSON: "something people must look at: presentation, demo, proof of concept, approach, plan, CVs or proposed "
            "team, product features or specifications, site visit, format of the documents",
}


def verdict(max_marks: float, proven: float, possible: float, below_lowest: bool = False) -> str:
    """Meets = proof reaches full marks; Partially Meets = some marks proven or possible; Does Not Meet only when a
    quoted figure falls below the lowest slab; otherwise Unable to Verify."""
    if max_marks and proven >= max_marks - 1e-9:
        return MEETS
    if proven > 0 or possible > 0:
        return PARTIAL
    return DNM if below_lowest else UTV


_PRINTS_MARKS = re.compile(r"\d\s*(?:marks?|points?)\b|\b(?:marks?|points?)\s*[:=-]?\s*\d|\bfull\s+(?:marks|points)\b", re.I)


def _plain(text: Any) -> str:
    return " ".join(re.findall(r"[a-z]+|\d+(?:\.\d+)?|[<>=&]+", S.normalise(str(text or "")).lower()))


def _next(clause: str, at: int, label: str, labels: list[str]) -> int:
    """Where the next slab's label begins behind ``at``; the end of the clause when none does."""
    return min((m.start() + at for o in labels if o != label for m in re.finditer(rf"(?<![\w.<>=]){re.escape(o)}(?![\w])", clause[at:])), default=len(clause))


def with_printed_slabs(item: dict[str, Any]) -> dict[str, Any]:
    """A reading may keep the marks table apart from the row's text (``slabs``, printed in ``clause_text``). It is then written into the text as other readings print it ('Slabs: 5 to 10 yrs = 5 marks;
    ...'), so that every later step sees one form. Only when the row's text prints no marks, and every slab stands in the tender's own clause: its label once, its figure first behind it or in it, and no slab that the reading leaves out. A slab that is
    not printed there, or printed twice ('2 marks / project' for two parts of the row), is taken from
    the row altogether: a person scores it."""
    text = str(item.get("description") or item.get("source_quote") or "")
    slabs = [x for x in item.get("slabs") or [] if isinstance(x, dict)]
    clause = _plain(item.get("clause_text"))
    if not slabs or not clause or _PRINTS_MARKS.search(text) or S.pairs(S.normalise(text)):  # '1 project: 8; 2 or more projects: 10' prints them too
        return item
    unconfirmed = {**item, "slabs": [], "_marks_unconfirmed": True}  # nobody may read marks from a list that the tender's own clause does not bear out
    out, labels, most = [], [_plain(x.get("label")) for x in slabs], float(item.get("max_marks") or 0)
    for x, label in zip(slabs, labels):
        marks = x.get("marks")
        if not label or isinstance(marks, bool) or not isinstance(marks, (int, float)) or not 0 <= marks <= float(item.get("max_marks") or 0):
            return unconfirmed
        at = [m.end() for m in re.finditer(rf"(?<![\w.<>=]){re.escape(label)}(?![\w])", clause)]
        if len(at) != 1:
            return unconfirmed
        if _PRINTS_MARKS.search(str(x["label"])):  # '5 marks per project': the label holds the figure
            if f"{marks:g}" not in label.split():
                return unconfirmed
            out.append(str(x["label"]).strip(" .;"))
            figures = clause[at[0]:_next(clause, at[0], label, labels)].split()
            if [w for w in figures if w != f"{most:g}"]:
                return unconfirmed
            continue
        behind = [w for w in clause[at[0]:_next(clause, at[0], label, labels)].split() if w not in ("=", "marks", "mark", "points", "point")]
        # its own figure stands first; behind it only the column of the row's maximum. Anything else is a slab the reading does not have, or another figure than the printed one
        if not behind or behind[0] != f"{marks:g}" or [w for w in behind[1:] if w != f"{most:g}"]:
            return unconfirmed
        out.append(f"{str(x['label']).strip(' .;:=')} = {marks:g} marks")
    if len(set(labels)) != len(labels):
        return unconfirmed
    return {**item, "description": f"{text.rstrip()}{'' if text.rstrip().endswith('.') else '.'} Slabs: {'; '.join(out)}.", "slabs": []}  # the list itself would be read as a second, other scale
