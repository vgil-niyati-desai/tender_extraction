"""Named roles of a tender ('a project manager with 10 years and B.E.') against the CVs and certificates of the bidder's own people.

The staff register only says whom to look at. What proves is a page: the person's CV (dated jobs, degree) or the certificate itself (DECISIONS 13a).
A CV proves degree and years only where the tender asks for CVs as the proof; elsewhere it states them, and the part stays Partially Meets.
One person fills one role over all roles of the tender, and every condition of a role must hold for the same person. Never Does Not Meet: a paper
that is not on file is missing evidence. People are named by their staff number, never by name.

Headcounts and 'N certified people' stay with ``checks.check_personnel``.

Whose staff counts (DECISIONS 20): people employed by Fintech are the bidder's own. People whose employer PMS does not record are shown and not counted
until a person confirms them. ``OwnStaff`` puts this in front of PMS for a run over the staff rows, so that every check follows it. The tender's own
words come first: where it leaves out the manpower of parent, subsidiary or group companies, Fintech's people are shown and not counted.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from . import checks as C
from . import asked as A
from . import cv, education
from . import relevance as R
from . import patterns as P
from .context import Ctx, EvidenceBag, part
from .policy import MEETS, PARTIAL, UTV

CHECK = "staff_roles"
MAX_READ, MOST_READ = 40, 60  # people whose CVs are read for one role; more when more are asked
MAX_CVS = 3  # of one person
_NAMES = {"role": "work in the role", "degree": "degree", "years": "years of experience", "certificate": "certificate", "in_role": "years in this role", "field": "years in the work asked", "projects": "projects asked"}
JUDGED = ("field", "projects")  # what only the model can read (relevance.py)
SPARE, MOST_ASKED = 2, 6  # people beyond the number asked who are put before the model for one role, and at most
_ANOTHER_PERSON = re.compile(r"\b(?:report(?:ed|ing|s)?\s+to|assist\w*|support(?:ed|ing|s)?\s+(?:to|the)|under\s+(?:the|a)|work(?:ed|ing|s)?\s+(?:with|for)|co-?ordinat\w*\s+with|"
                             r"liais\w*|deputy)\b", re.I)
STILL_HERE = "check that the proposed people still work here and are free"


# the word of a title that says what the person is; the rest says of what ('Mobile' Lead, 'Security' Architect)
_HEADS = {"lead": r"lead|leader|head|principal", "manager": r"manager", "architect": r"architect", "engineer": r"engineer", "developer": r"developer|programmer", "administrator": r"administrator|admin|dba",
          "analyst": r"analyst", "designer": r"designer", "tester": r"tester", "consultant": r"consultant", "scientist": r"scientist", "specialist": r"specialist|expert", "trainer": r"trainer",
          "director": r"director", "coordinator": r"co-?ordinator", "officer": r"officer", "expert": r"expert|specialist"}
_SPELLED = ((re.compile(r"machine\s+learning", re.I), "ML"), (re.compile(r"artificial\s+intelligence", re.I), "AI"), (re.compile(r"\bgeographic(?:al)?\s+information\s+systems?", re.I), "GIS"),
            (re.compile(r"\bquality\s+assurance\b", re.I), "QA"))
_TITLE_ENDS = re.compile(r"\s*(?:[|,;:()•–—]|\s-\s|\bat\b|\bfrom\b|\bsince\b|\bin\b|\bfor\b)\s*", re.I)


def _head(title: str) -> str | None:
    return next((h for w in reversed(re.findall(r"[a-z]+", title.lower())) for h, rx in _HEADS.items() if re.fullmatch(rx, w)), None)


def _titles(role: str) -> list[str]:
    """'Solution/Security Architect' asks a solution architect or a security architect, not anything with 'solution'."""
    title = re.split(r"\s[-–:]\s|\(", role)[0].strip()
    parts = [t.strip() for t in re.split(r"/|,|\bor\b", title) if t.strip()]
    head = _head(parts[-1]) if parts else None
    return [t if _head(t) or not head else f"{t} {head}" for t in parts]


_BESIDE_A_TITLE = set("""senior sr lead chief principal head general group vice regional global it ict software technical technology erp sap crm banking core network networking security cyber web mobile application
applications delivery programme program infrastructure data cloud gis ai ml test testing qa quality system systems database service services implementation product business solution solutions digital
enterprise frontend backend fullstack full stack front end back java dotnet net python php android ios and cum project projects development functional operations""".split())


def _together(role: str, title: str) -> bool:
    """The words of the role stand side by side in the title: a 'Project Development Manager' is no project manager."""
    stem = lambda w: re.sub(r"(?:ing|er|or|s)$", "", w)  # noqa: E731
    words = [w for w in re.findall(r"[a-z]+", title.lower())]
    for rx, short in _SPELLED:
        role = rx.sub(short, role)
    for one in _titles(role):
        want = re.findall(r"[a-z]+", one.lower())
        same = lambda a, b: stem(a) == stem(b) or any(re.fullmatch(rx, a) and re.fullmatch(rx, b) for rx in _HEADS.values())  # noqa: E731
        if want and any(all(same(a, b) for a, b in zip(want, words[n:])) and len(words) - n >= len(want) for n in range(len(words))):
            return True
    return False


def _is_role(role: str, title: str) -> bool:
    """The title of a job is the role: _names_role, and every other word of it is a rank or a field of work. 'Under Project Manager', 'Project Manager was my superior' are none."""
    known = _BESIDE_A_TITLE | set(re.findall(r"[a-z]+", role.lower()))
    for rx, short in _SPELLED:
        title = rx.sub(short, title)
    return _names_role(role, title) and _together(role, title) and all(w in known or any(re.fullmatch(rx, w) for rx in _HEADS.values()) for w in re.findall(r"[a-z]+", title.lower()))


def _names_role(role: str, line: str) -> bool:
    """One title on the line is the role: the same kind of title with every word that says of what, and not that the person reported to it or assisted it."""
    if _ANOTHER_PERSON.search(line):
        return False
    for rx, short in _SPELLED:
        line, role = rx.sub(short, line), rx.sub(short, role)
    for title in _titles(role):
        head, words = _head(title), C._role_words(title)
        if not head and not words:
            continue
        for said in _TITLE_ENDS.split(line):
            if words <= C._role_words(said) and (not head or re.search(rf"\b(?:{_HEADS[head]})\b", said, re.I)):
                return True
    return False


_PEOPLE = r"(?:employees|staff|personnel|manpower|persons|people|workforce|workers|headcount)"
_EXPERTS = r"(?:professionals|experts|resources|team\s+members)"
_PLAIN_COUNT = re.compile(rf"^\s*(?:[\w/-]+\s+){{0,4}}?(?:{_PEOPLE}(?:\s+(?:in|at|overall|on)\b.*)?|{_EXPERTS}(?:\s+(?:in\s+India|overall|on\b.*))?)\s*$", re.I)
_BY_FIELD = re.compile(rf"\b(?:{_PEOPLE}|{_EXPERTS})\b", re.I)  # 'professionals in AI/ML, cloud ...': a group described by what it knows, no title a CV can carry


def role_row(crit: dict[str, Any]) -> bool:
    """The row names a role to be filled by a person, and is no plain headcount or count of certified people."""
    roles = [p for p in crit.get("personnel") or [] if isinstance(p, dict) and p.get("role")]
    return bool(roles) and len(named_roles(crit)) == len(roles)


def named_roles(crit: dict[str, Any]) -> list[dict[str, Any]]:
    """The roles of a row that a person fills; the others are numbers of people. A row can hold both ('100 employees and a project manager')."""
    return [p for p in crit.get("personnel") or [] if isinstance(p, dict) and p.get("role") and (is_a_team(p) or not C._GENERIC_ROLE.search(str(p["role"])) and not _counted(p, crit))]


_TEAM = re.compile(r"\b(?:key|proposed|project|core|dedicated)\s+(?:\w+\s+)?(?:personnel|staff|professionals?|experts?|people|persons|employees|resources|manpower|teams?)\s*$|\bteams?(?:\s+(?:structure|composition|members?|strength))?\s*$|"
                   r"\b(?:CVs?|profiles?|organi[sz]ation\s+chart|deployment\s+plan)\b", re.I)


def is_a_team(role: dict[str, Any]) -> bool:
    """'Proposed team', 'key personnel': people nobody has named by position. No title of a CV shows them, a person judges them."""
    return bool(_TEAM.search(str(role["role"]))) and (role.get("count") or 0) <= 1


_PAID = re.compile(r"\bpay\s?roll|\bon[\s-]?rolls?\b|\bon\s+(?:its|the|their)\s+rolls?\b", re.I)


_ONE_OF_THEM = re.compile(r"^\s*(?:(?:permanent|regular|full[\s-]?time|on-?roll|own)\s+)*(?:employee|person|staff\s+member|(?:(?:IT|software|technical|qualified|technically\s+qualified)\s+)+(?:professional|person|employee|expert))\s*$", re.I)


def _counted(role: dict[str, Any], crit: dict[str, Any]) -> bool:
    """A number of people and no role: 'employees in India', 40 of 'employee', or a group described by a field that must be on the payroll."""
    if _ONE_OF_THEM.search(str(role["role"])) and (role.get("count") or 0) > 1:
        return True
    return bool(_PLAIN_COUNT.search(str(role["role"])) or _BY_FIELD.search(str(role["role"])) and _PAID.search(str(crit.get("requirement") or "")))


def _many(role: str) -> str:
    return re.sub(r"\b(employee|person|professional|expert|member|engineer|developer)$", r"\1s", role.strip(), flags=re.I)


def _for_the_headcount(crit: dict[str, Any]) -> dict[str, Any]:
    """'employees in India' is a headcount, but checks.py knows only the bare word as one: such a row is read from its own sentence."""
    roles = [p for p in crit.get("personnel") or [] if isinstance(p, dict) and p.get("role")]
    odd = [p for p in roles if _counted(p, crit) and not C._GENERIC_ROLE.search(str(p["role"])) and not C._cert_count_ask(p)]
    if not odd or len(odd) != len(roles):
        return crit
    said, one = str(crit.get("requirement") or ""), odd[0]
    if len(odd) == 1 and one.get("count") and not C._headcounts(said) and not C._ON_PAYROLL.search(said):  # the number stands in another cell of the table, or in words
        many = _many(str(one["role"]))
        said = f"{said} (at least {int(one['count'])} {many} on its payroll)"
    return {**crit, "requirement": said, "personnel": [], "counted": odd}


def as_checked(crit: dict[str, Any]) -> dict[str, Any]:
    """The row as the last check reads it: without the marks it earns, words that only describe a total ('100 employees, including technical and support staff'), and of a headcount its day
    and 'permanent'. The rules have read them all, and this check could see none of them in a paper."""
    said = str(crit.get("requirement") or "")
    marks = _marks_named(crit)
    if marks:
        said = re.sub(r"\s*[:=–-]?\s*\b(\d+(?:\.\d+)?)\s*(?:marks?|points?)\b", lambda m: "" if float(m.group(1)) in marks else m.group(0), said, flags=re.I)
    said = _plain_total(said)
    if crit.get("_types") == ["personnel"]:  # the day a headcount is asked for is held against the payroll return by code (DECISIONS 21)
        said = re.sub(r"\b(?:permanent|regular)\s+(?=(?:employees|staff|personnel|manpower)\b)", "", said, flags=re.I)  # stays Meets with a note for a person (coordinator, 24 Dec)
        said = re.sub(rf"\s*,?\s*\b(?:as\s+)?(?:on|of|at)\s+(?:{A._DATE}|(?:the\s+)?(?:last\s+|due\s+|closing\s+)?date\s+of\s+(?:the\s+)?(?:bid\s+|tender\s+)?submission(?:\s+of\s+(?:the\s+)?(?:bids?|tenders?|proposals?))?|(?:the\s+)?bid\s+(?:submission\s+)?date)", "", said, flags=re.I)
    return {**crit, "requirement": said.strip()} if said.strip() and said != crit.get("requirement") else crit


def rows(rubric: dict[str, Any]) -> list[dict[str, Any]]:
    """The staff rows a run judges: those that decide the bid or earn marks. What only the winner must bring is not judged. Rows about people say which check
    reads them: a headcount to be shown by an undertaking is still a headcount."""
    return [{**r, "_types": [CHECK]} if role_row(r) else {**r, "_types": [CHECK, "personnel"]} if named_roles(r) else {**_for_the_headcount(r), "_types": ["personnel"]} if any(p.get("role") for p in r.get("personnel") or [] if isinstance(p, dict)) else r for r in rubric.get("staff_requirements") or []
            if (r.get("stage") or "bid") in ("bid", "scoring") and (r.get("status") or "active") == "active"]


def proofs_asked(crit: dict[str, Any], covered: set[str] | None = None) -> dict[str, list[str]]:
    """asked.proofs of a row: its proof field and the papers its own words ask for. ``covered``: the certificates that have a part of their own (None: none has), which
    'certificates' or their own names then mean."""
    stretches = [A.to_enclose(x) for x in A.paper_stretches(str(crit.get("requirement") or ""))]
    got = A.proofs([crit.get("evidence_required") or "", *(rest for _, rest in stretches)], [str(p["role"]) for p in crit.get("personnel") or [] if isinstance(p, dict) and p.get("role")])
    field = A.proofs([crit.get("evidence_required") or ""])["other"]  # 'submit relevant certificates' in the row's words names no paper; in its proof field it is one
    got["other"] = [x for x in got["other"] if x in field or not re.fullmatch(r"(?:(?:copies|copy|of|the|all)\s+)*relevant\s+(?:certificates?|documents?|papers?|proofs?)", x, re.I)]
    got["own"] = list(dict.fromkeys([*got["own"], *(x for ours, _ in stretches for x in ours)]))
    if len(named_roles(crit)) == len(crit.get("personnel") or []) and not crit.get("also"):  # beside a CV alone; in a row with a headcount the return is the headcount's
        got["other"] += got["payroll"]
    if covered is not None:
        def shown_apart(x: str) -> bool:
            named = {m.group(1).upper().replace(" ", "") for m in C._CERT_NAMED.finditer(x)}
            rest = " ".join(C._CERT_NAMED.sub(" ", x).split())
            return named <= covered and bool(re.fullmatch(r"(?:(?:relevant|valid|professional|copies|copy|of|the)\s*)*(?:certific(?:ates?|ations?))?(?:\s*of\s+(?:(?:the|each|all|such|certified)\s+)*(?:staff|employees?|persons?|people|personnel|professionals?|experts?|resources?|members?))?", rest, re.I)) and (bool(named) or "certific" in x.lower())
        got["other"] = [x for x in got["other"] if not shown_apart(x)]
    return got


def _certs_of(asks: dict[str, Any]) -> set[str] | None:
    return (asks.get("certificate") or set()) | (asks.get("certificate_any") or set()) or None


def cv_is_proof(crit: dict[str, Any], covered: set[str] | None = None) -> bool:
    """The tender takes a CV as the proof and asks for no other paper beside it: a second paper that is not on file is a proof that is missing (DECISIONS 13a). Papers the bidder
    writes himself are his to enclose (DECISIONS 16)."""
    got = proofs_asked(crit, covered)
    return bool(got["cv"]) and not got["other"]


# ---------------------------------------------------------------- people

OWN, ALSO_OWN, UNRECORDED = "VGIL", ("Fintech",), "Unknown"  # employers as the staff register writes them
MAX_UNRECORDED = 3  # people without a recorded employer named for one role


_OTHER_COMPANIES = re.compile(r"\b(?:parent|subsidiar(?:y|ies)|sister|group|holding|affiliated?|associated?)\b(?:[\s,/&]|\band\b|\bor\b|\bits\b|\bthe\b|\bparent\b|\bsubsidiar(?:y|ies)\b|\bsister\b|\bgroup\b|"
                              r"\bholding\b|\baffiliated?\b|\bassociated?\b)*\b(?:compan(?:y|ies)|concerns?|firms?|entit(?:y|ies))\b|\bsubsidiar(?:y|ies)\b|\baffiliates\b|\bsister\s+concerns?\b|\bgroup\s+strength\b", re.I)
_POINTS_BACK = re.compile(r"\b(?:their|they|these|those|them|such|the\s+same)\b", re.I)
_TAKEN_IN = re.compile(r"\b(?:may|can|shall|will|are|is)\s+(?:also\s+)?(?:be\s+)?(?:considered|counted|accepted|taken|allowed|included|eligible|permitted)\b", re.I)
_ON_TERMS = re.compile(r"\b(?:if|only|provided|subject\s+to|prior|approval|upto|up\s+to|maximum|not\s+more\s+than|with\s+(?:a|the|prior|written)|case\s+to\s+case|unless|except|but)\b", re.I)  # taken in, but on terms
_LEFT_OUT = re.compile(r"\b(?:shall|will|must|may|can|do|does)\s+not\W*$|\bnot\s+(?:be\s+)?(?:evaluated|assessed|entertained|relevant|admissible|valid)\b|\bnot\s+applicable\b|\b(?:ignored|disregarded|ineligible|left\s+out|barred|omitted)\b|\b(?:and|but)\s+not\s+(?:of|from|those)\b|\bother\s+than\s+those\b|\b(?:do|does|shall|will)\s+not\s+count\b|\b(?:not|never)\s+(?:be\s+)?(?:\w+\s+)?(?:considered|counted|reckoned|accepted|taken|allowed|eligible|permitted)\b|\bcannot\b|\bexclud(?:ed|ing)\b", re.I)
_BIDDER_ALONE = re.compile(r"\b(?:bidding\s+entity|bidder|bidding\s+company)\s+(?:itself|alone|only)\b", re.I)
_STAFF_WORDS = re.compile(r"\b(?:man\s?power|staff|employees?|personnel|resources|professionals|payroll)\b", re.I)
_ALIKE = re.compile(r"\b(?:experience|credentials?|certifications?)\b", re.I)


def staff_of_others(rubric: dict[str, Any]) -> tuple[str, str]:
    """What the tender says about the staff of the bidder's related companies: ('out', its words) when their staff does not count, ('ask', its words) when it
    leaves out their experience or certificates, or counts the bidding entity alone, without naming staff; ('', '') when it says nothing."""
    unclear = ""
    for r in [*(rubric.get("pq_criteria") or []), *(rubric.get("tq_criteria") or []), *(rubric.get("staff_requirements") or [])]:
        if (r.get("status") or "active") != "active":
            continue
        rule, said = whose_staff(str(r.get("requirement") or r.get("description") or ""))
        if rule == "out":
            return rule, said
        unclear = unclear or said
    return ("ask", unclear) if unclear else ("", "")


def whose_staff(text: str) -> tuple[str, str]:
    """staff_of_others for one text. A sentence about related companies and staff that is not understood is 'ask', never silence (DECISIONS 20)."""
    unclear, sentences = "", [s.strip() for s in re.split(r"(?<=[.;])\s+|\n", text) if s.strip()]
    for n, said in enumerate(sentences):
        others = bool(_OTHER_COMPANIES.search(said))
        after = sentences[n + 1] if others and n + 1 < len(sentences) and _POINTS_BACK.search(sentences[n + 1]) else ""
        whole = f"{said} {after}".strip()
        if (others and _LEFT_OUT.search(whole)) or _BIDDER_ALONE.search(said):
            if _STAFF_WORDS.search(whole):
                return "out", whole
            unclear = unclear or (whole if _ALIKE.search(whole) else "")
        elif others and _STAFF_WORDS.search(whole) and (not _TAKEN_IN.search(whole) or _ON_TERMS.search(whole)):
            unclear = unclear or whole
    return ("ask", unclear) if unclear else ("", "")


def words_on_staff(text: str) -> tuple[str, str]:
    """whose_staff for words that are known to be about whose staff counts: ('', '') only when they take the related companies in; not understood is 'ask'."""
    said = " ".join(str(text).split())
    taken = False
    for s in re.split(r"(?<=[.;])\s+", said):
        if not _OTHER_COMPANIES.search(s):
            continue
        if _LEFT_OUT.search(s) or re.search(r"\b(?:no|not|never|without|excludes?|only)\b", s, re.I) and not re.search(r"\bnot\s+only\b", s, re.I):
            return "out", said
        taken = bool(_TAKEN_IN.search(s)) and not _ON_TERMS.search(s)
        if not taken:
            return "ask", said
    return ("", "") if taken else whose_staff(said) if whose_staff(said)[0] == "out" else ("ask", said)


def whose(ctx: Ctx, row: dict[str, Any]) -> None:
    if isinstance(ctx.pms, OwnStaff):
        ctx.pms.for_row(row)


class OwnStaff:
    """PMS as it is, with the staff of ``ALSO_OWN`` counted under ``OWN``, unless the tender leaves them out (``rule``: see staff_of_others)."""

    def __init__(self, pms: Any, rule: tuple[str, str] = ("", "")):
        self._pms, self.rule, self._rule = pms, rule, rule
        self.also = () if rule[0] == "out" else ALSO_OWN

    def for_row(self, row: dict[str, Any]) -> None:
        """A row that carries the tender's words on whose staff counts (``who_counts``) goes by them, the others by the rule of the tender."""
        self.rule = words_on_staff(row["who_counts"]) if str(row.get("who_counts") or "").strip() else ("", "") if row.get("who_counts_silent") else self._rule
        self.also = () if self.rule[0] == "out" else ALSO_OWN

    def __getattr__(self, name: str) -> Any:
        return getattr(self._pms, name)

    def get(self, command: str, **args: Any) -> Any:
        if command == "staff_stats":
            got = self._pms.get(command, **args)
            counts = {c: n for c, n in got.get("by_company") or []}
            more = {c: counts.pop(c) for c in self.also if c in counts and OWN in counts}
            if more:
                counts[OWN] += sum(more.values())
            return {**got, "by_company": [[c, n] for c, n in counts.items()], "left_out": {c: counts[c] for c in ALSO_OWN if c in counts}, "own_by_company": {OWN: counts.get(OWN, 0) - sum(more.values()), **more}}
        if command == "staff" and args.get("company") == OWN:
            answers = [self._pms.get(command, **{**args, "company": c}) for c in (OWN, *self.also)]
            people = {str(p.get("id") or p.get("employee_code") or id(p)): p for a in answers for p in a.get("staff") or []}
            # what PMS counts beyond the rows it returned stays visible: the checks say when a list was cut
            cut = sum(max(0, int(a.get("count") or 0) - len(a.get("staff") or [])) for a in answers)
            return {**answers[0], "staff": list(people.values()), "count": len(people) + cut}
        return self._pms.get(command, **args)


def say_who_counts(ctx: Ctx, parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The parts of a headcount or a count of certified people, each with whose staff it counts."""
    stats = ctx.pms.get("staff_stats")
    own, unrecorded = stats.get("own_by_company") or {}, dict((c, n) for c, n in stats.get("by_company") or []).get(UNRECORDED)
    who = "Counted as own staff: " + " and ".join(f"{n} {c}" for c, n in own.items()) + " on the staff register." if len(own) > 1 else ""
    left = " and ".join(f"{n} {c}" for c, n in (stats.get("left_out") or {}).items())
    for p in parts:
        if left:
            p["needs_review"] = [*(p.get("needs_review") or []), f"{left} staff are not counted: the tender says '{ctx.pms.rule[1][:200]}'"]
        elif who and ctx.pms.rule[0] == "ask":
            p["needs_review"] = [*(p.get("needs_review") or []), _ask_note(ctx)]
        if who:
            p["explanation"] = f"{p.get('explanation') or ''} {who}".strip()
        if unrecorded:
            p["needs_review"] = [*(p.get("needs_review") or []), f"{unrecorded} people on the staff register have no recorded employer; they count only after a person confirms them"]
    return parts


def _ask_note(ctx: Ctx) -> str:
    return f"{' and '.join(ALSO_OWN)} staff are counted as own staff, but the tender says '{ctx.pms.rule[1][:200]}': ask the authority or propose VGIL staff"


_PERMANENT = re.compile(r"\b(?:permanent(?:ly)?|regular)\b", re.I)
NOT_PERMANENCE = "The payroll return shows employees on the company's rolls; it doesn't state permanence. Attach an HR certificate if the buyer asks."  # coordinator, 24 Dec: no reason against the row


def personnel(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """Headcounts and counts of certified people of a staff row. The headcount is that of checks.check_personnel; a certified person counts only with the
    certificate itself (DECISIONS 13a), where that check goes by the staff register."""
    if named := named_roles(crit):  # those have their own check
        crit = _for_the_headcount({**crit, "personnel": [p for p in crit["personnel"] if p not in named], "also": [str(p["role"]) for p in named]})
    parts = say_who_counts(ctx, C.check_personnel(ctx, crit, bag))
    ref = P.reference_date(crit.get("requirement") or "", ctx.bid_date)[0]
    parts = _payroll_rule(ctx, crit, bag, parts)
    if (certified := {a["count"] for a in certified_asks(crit)}) and not _PAID.search(str(crit.get("requirement") or "")):  # '10 staff with CISA' is no headcount of 10 beside it
        parts = [p for p in parts if not ((m := re.match(r"At least (\d+) employees", str(p["part"]))) and int(m.group(1)) in certified)]
    for ask in certified_asks(crit):
        at = next((n for n, p in enumerate(parts) if p["part"] == ask["role"]), None)
        got = _certified(ctx, ask, ref, bag)
        parts = [*parts, got] if at is None else [*parts[:at], got, *parts[at + 1:]]
    names = {n for a in certified_asks(crit) for n in a["names"]} if certified else None
    papers = proofs_asked({**crit, "also": True}, names)  # 'copies of certificates' are what the certified part shows
    # what the tender wants besides stands with the headcount, else with the certified people, else with the first part: it never goes unnamed
    if head := next((p for p in parts if p.get("payroll_shown") is not None), None) or next((p for p in parts if "people_shown" in p), None) or next(iter(parts), None):
        head["actions"] = [*(head.get("actions") or []), *(f"{C.TO_ENCLOSE}{x}" for x in [*papers["own"], *papers["cv"]])]
        if head.get("payroll_shown") is not None and _PERMANENT.search(str(crit.get("requirement") or "")):
            head["needs_review"] = [*(head.get("needs_review") or []), NOT_PERMANENCE]
        if papers["other"]:  # a paper of somebody else that is asked as proof and is not shown (DECISIONS 13a, 16)
            head["verdict"] = PARTIAL if head["verdict"] == MEETS else head["verdict"]
            head["gaps"] = [*(head.get("gaps") or []), f"asked as proof and not shown: {'; '.join(papers['other'])}"]
    return parts or [part(str(crit.get("title") or "People"), "personnel", UTV, "what this row asks about people could not be read", gaps=["not checked automatically: " + str(crit.get("requirement") or "")[:160]])]


_PLAIN_KIND = r"(?:technical|non-?technical|support|supporting|administrative|administration|admin|managerial|management|implementation|field|office|sales|marketing|finance|accounts|HR|operations?|operational|maintenance|project|development|clerical|both|all|its|the|other|and|or|staff|staffs|personnel|employees|manpower|resources|teams?|people|persons)"
_DESCRIBED = re.compile(rf"[,\s]*\b(?:including|incl\b\.?|inclusive\s+of)\s+(?:{_PLAIN_KIND}\b[\s,/&]*)+(?=$|[.;)(]|[a-z])", re.I)


def _plain_total(text: str) -> str:
    """'100 employees, including technical and support staff' without the words that only describe the total. 'Consisting of', 'comprising' and 'covering' speak of all of them and stay, and
    so does everything behind the plain names of staff ('including technical staff, each of them a graduate')."""
    return re.sub(r"\s+(?=[.,;)])", "", _DESCRIBED.sub(" ", text)).strip()


_KIND_OF_STAFF = re.compile(r"\b(?:technically\s+qualified|technical\w*|qualified|certified|skilled|experts?|specialists?|engineers?|professionals?|graduates?|software|developers?)\b|\b(?-i:IT)\b", re.I)
_BUSY_WITH = re.compile(r"\b(?:working|engaged|deployed|experienced?|speciali[sz]\w+)\s+(?:on|in|with)\b", re.I)
_PROFESSIONAL = re.compile(  # certificates with a known name, of technical work; no name of a maker or an institute alone
    r"\b(?:CCNA|CCNP|CCIE|CISSP|CISA|CISM|CRISC|CEH|OSCP|OCP|OCA|MCSE|RHCE|RHCSA|CKA)\b|\bcertified\s+ethical\s+hacker\b|\bAWS\s+Certified\s+\w+|\b(?:Microsoft|Azure|Google\s+Cloud|Salesforce)\s+Certified\b|"
    r"\bOracle\b.{0,40}\bCertified\s+(?:\w+\s+)?(?:Associate|Professional|Master|Expert|Architect)\b|\bRed\s?Hat\s+Certified\b", re.I)
_DONE = re.compile(r"\bhas\s+(?:successfully\s+)?completed\b|\bskill\s+(?:competency|certificate|development)|\bNCVET\b", re.I)  # a course, not a degree or profession
_DEGREES = {"BE", "BTECH", "ME", "MTECH", "BCA", "MCA"}


_COUNTED = re.compile(r"\d\s*\)?\s+((?:[\w&-]+\s+){0,4}?(?:engineers?|professionals?|experts?|specialists?|graduates?|developers?|programmers?|testers?|administrators?|consultants?|manpower|staff|personnel|employees|resources|persons|people)(?:\s+(?:engineers?|graduates?|professionals?))?)\b", re.I)
_NO_FURTHER = re.compile(  # what may stand behind the people counted without asking anything more of them
    r"\b(?:on|under|in)\s+(?:its|the|their|his|our|bidder['’]?s?|company['’]?s?|firm['’]?s?|own|direct|\s)*(?:pay\s?rolls?|rolls?)(?:\s+of\s+(?:the\s+)?(?:bidder|company|firm))?\b|\bas\s+(?:on|of)\b[^.;]*|\bon\s+\d{1,2}(?:st|nd|rd|th)?[\s./-]+(?:\d{1,2}|[A-Za-z]{3,9})[\s./,-]+\d{4}|\bon\s+(?:the\s+)?(?:last\s+)?(?:date|day)\b[^.;]*|"
    r"\bat\s+the\s+time\s+of\b[^.;]*|\b(?:in|within)\s+(?:the\s+)?(?:india|company|firm|organi[sz]ation)\b|\bbased\s+in\s+india\b|\bwith\s+the\s+(?:bidder|company|firm)\b|\bemployed\b|\bon\s+a\s+(?:regular|permanent|full[\s-]?time)\s+basis\b|"
    r"\((?:at\s+least|in\s+words)[^)]*\)|\b(?:is|are)\s+(?:needed|required)\b|\bpermanently\b|\band\b|\bor\s+more\b", re.I)


_PLAIN_PEOPLE = set("""employees employee staff staffs person persons people personnel manpower resources resource workers workforce members member strength heads headcount nos no numbers number of or and more
regular permanent full-time fulltime full time on-roll onroll on-rolls own in-house inhouse the its their company bidder firm on in payroll rolls roll total minimum least at than above over plus having being up to between upto exceeding mark marks point points
employed s his our direct pay human working active current existing dedicated shall must should will may be is are have has it they there""".split())  # '100 of these' is a bare number of people; any other word says what they must be


def _without_roles(crit: dict[str, Any]) -> str:
    """The words of a row about its number of people: what it says about a named role of the same row is left to the check of that role. A stretch about a role runs from its
    name to the next number of people or to words that speak of everybody, else to the end of the sentence."""
    said = str(crit.get("requirement") or "")
    if not crit.get("also"):
        return said
    counts = {float(p["count"]) for p in crit.get("counted") or crit.get("personnel") or [] if isinstance(p, dict) and p.get("count")}
    counts |= {c - 1 for c in counts}
    out = []
    for sentence in A.sentences(said):
        for role in sorted(crit["also"], key=len, reverse=True):
            for m in reversed(list(re.finditer(rf"(?:(?:^|,|\band\b|\bincluding\b)\s*)+(?:(?P<n>an?|{A.N})\s+)?{A._phrase(role)}|\b(?P<n2>an?|{A.N})\s+{A._phrase(role)}", sentence, re.I))):
                n = m.group("n") or m.group("n2")
                if n and A.number(n) in counts and A.number(n) > 1:  # '100 engineers' is the number of people itself
                    continue
                ends = [x.start() for x in A.NUMBER.finditer(sentence, m.end()) if A.number(x.group(0)) in counts and A.number(x.group(0)) > 1]
                ends += [x.start() for x in re.compile(r"\b(?:each|all|both|every|they|these|those|employees|staff)\b", re.I).finditer(sentence, m.end())]
                sentence = f"{sentence[:m.start()]} ; {sentence[min(ends):] if ends else ''}"
        out.append(sentence.strip(" ;,"))
    return ". ".join(x for x in out if x)


def kind_asked(crit: dict[str, Any]) -> str | None:
    """What the counted people must be beyond being employed ('technical experts'); None for a plain headcount."""
    said = _plain_total(_without_roles(crit))
    about = " ".join(s for s in re.split(r"(?<=[.;])\s+|\n", said) if _STAFF_WORDS.search(s) or _BY_FIELD.search(s) or _PAID.search(s))
    counted = next((w for m in _COUNTED.finditer(about) if _KIND_OF_STAFF.search(w := " ".join(C._ANY_STAFF.sub(" ", m.group(1)).split()))), None)  # the whole phrase: 'technical support engineers'
    counted = counted or next((w for rx in (C._ON_PAYROLL, _COUNTED) for m in rx.finditer(about) if (w := " ".join(x for x in re.findall(r"[A-Za-z][\w&-]*", _PAID.sub(" ", m.group(0))) if x.lower() not in _PLAIN_PEOPLE))), None)
    kind = counted or C.staff_kind(said) or ((m := _KIND_OF_STAFF.search(about)) and m.group(0))
    return kind or ((m := _BUSY_WITH.search(about)) and m.group(0)) or None


def _middles_agree(one: list[str], other: list[str]) -> bool:
    """Middle names or initials: where both sides give some, each of the shorter side is one of the other's, or its initial."""
    few, more = sorted((one, other), key=len)
    return all(any(a == b or min(len(a), len(b)) == 1 and a[0] == b[0] for b in more) for a in few)


def left_open(crit: dict[str, Any], kind: str | None, behind: list[dict[str, Any]] | None = None) -> str:
    """The words and numbers of a headcount row that nothing reads (asked.left_of_headcount). ``behind``: degrees named behind the people have their own check."""
    said = _plain_total(_without_roles(crit))
    counts = {float(p["count"]) for p in crit.get("counted") or crit.get("personnel") or [] if isinstance(p, dict) and p.get("count")}
    counts = counts | {c - 1 for c in counts} or {float(m.group(1).replace(",", "")) for m in [*C._headcounts(said), *C._ON_PAYROLL.finditer(said)]}  # 'more than 100' is 101 in a row
    counts |= {float(x.replace(",", "")) for m in re.finditer(r"(\d[\d,]*)\s*(?:to|-|–|and\s+up\s*to|up\s*to)\s*(\d[\d,]*)|(?:more|less|not\s+less)\s+than\s+(\d[\d,]*)|up\s*to\s+(\d[\d,]*)", said, re.I) for x in m.groups() if x} if crit.get("stage") == "scoring" else set()
    used = [m.group(0) for m in C._CERT_NAMED.finditer(said)] + (sorted(A.CERTIFICATE) if certified_asks(crit) else [])
    if certified_asks(crit):
        said = re.sub(r"\b(?:certifi\w+|certificates?)\s+(?:in|as|for|of|from)\b(?=\W*(?:the\s+)?(?:[A-Z]{3,}|Certified))", " ", said)  # 'certification in CISA'
    if education.takes_diplomas(crit):
        said = re.sub(r"[^.;]*\bdiploma\s+holders?\b[^.;]*", " ", said, flags=re.I)
    for phrase in A.degree_phrases(said, True) if behind is not None else ():
        said = re.sub(rf"(?:\b(?:with|having|holding|possessing|who\s+hold)\s+(?:an?\s+)?)?{re.escape(phrase)}", " ", said, flags=re.I)
    known = [x for w in further_asked(crit).split() for x in re.split(r"[/&-]", w)] if behind is not None else []
    return A.left_of_headcount(said, kind or "", counts, crit.get("also") or [], used, known)


def further_asked(crit: dict[str, Any]) -> str:
    """What the tender asks of the counted people beyond being so many and of that kind ('certified in ITIL', 'in the field of AI', 'such as developers'): the words behind
    them that are not known to ask nothing. '' when there are none."""
    said = _plain_total(_without_roles(crit))
    for sentence in re.split(r"(?<=[.;])\s+|\n", said):
        for m in _COUNTED.finditer(sentence):
            left = _NO_FURTHER.sub(" ", sentence[m.end():])
            for role in crit.get("also") or []:  # a role of the same row has a check of its own
                left = left[:at.start()] if (at := re.search(rf"\b(?:\w+\s+)?{re.escape(role)}", left, re.I)) else left
            left = re.sub(r"\d+(?:\.\d+)?\s*(?:marks?|points?)|\b(?:marks?|points?)\b|\bPF\b|\bESIC?\b|\bEPF\w*|\bregist\w+|\bunder\b|\bhaving\b(?=\s+E?PF)", " ", left, flags=re.I)
            if words := re.findall(r"[A-Za-z][\w+#.-]*", left):
                return " ".join(words)[:120]
    return ""


def _on_the_return(ctx: Ctx, ecr: dict[str, Any], unsure: list[tuple[dict[str, Any], int]] | None = None) -> list[tuple[dict[str, Any], int]]:
    """[(person of the staff register, line of the return)]: first and last name of one person in the line of one member, no middle name that disagrees, and
    nobody who joined after the wage month. A name that fits two is left out. ``unsure`` takes those whose middle name disagrees, for a person to confirm."""
    words = lambda s: [w for w in re.findall(r"[a-z]+", str(s or "").lower()) if w not in ("mr", "mrs", "ms", "dr", "shri", "smt", "er", "kum")]  # noqa: E731
    month = next((C._ecr_month(d, w) for d, _, w in C._ecr_docs(ctx) if d["id"] == ecr["doc"]["id"]), None)
    lines: dict[int, list[str]] = {}
    for text in ctx.doc(str(ecr["doc"]["id"]), None, 400000)[1].values():
        found = list(re.finditer(r"(?<!\S)(\d{1,5})\s+\d{12}(?!\d)", text))
        for m, after in zip(found, [*(x.start() for x in found[1:]), len(text)]):
            lines[int(m.group(1))] = words(re.match(r"\D*", text[m.end():after]).group(0))
    fits, own = [], ctx.pms.get("staff", company=OWN).get("staff") or []
    ids = {str(p.get("id")) for p in own}
    for p in [*own, *(q for q in _everybody(ctx) if str(q.get("id")) not in ids)]:  # a line that also fits somebody who is not known to be the bidder's own is nobody's
        who, joined = words(p.get("full_name")), P.parse_tender_date(str(p.get("date_of_joining") or "")) if p.get("date_of_joining") else None
        if len(who) < 2 or len(who[0]) < 2 or len(who[-1]) < 2 or month and joined and (joined.year, joined.month) > month:
            continue
        for n, name in lines.items():
            if {who[0], who[-1]} <= set(name):  # sure when the same two names stand at the ends on both sides, in either order
                fits.append((p, n, {who[0], who[-1]} == {name[0], name[-1]} and _middles_agree(who[1:-1], name[1:-1])))
    alone = [(p, n, agree) for p, n, agree in fits if sum(q is p for q, _, _ in fits) == 1 and sum(k == n for _, k, _ in fits) == 1]
    alone = [x for x in alone if str(x[0].get("id")) in ids]
    if unsure is not None:
        unsure += [(p, n) for p, n, agree in alone if not agree]
    return [(p, n) for p, n, agree in alone if agree]


def _everybody(ctx: Ctx) -> list[dict[str, Any]]:
    """Everybody on the staff register, of whatever employer or none: whose name a paper could carry, not who counts."""
    if getattr(ctx, "_everybody", None) is None:
        companies = dict.fromkeys([OWN, *ALSO_OWN, UNRECORDED, *(c for c, _ in ctx.pms.get("staff_stats").get("by_company") or []), None])
        answers = [ctx.pms.get("staff", **({"company": c} if c else {})) for c in companies]
        ctx._everybody = list({str(p.get("id")): p for a in answers for p in a.get("staff") or []}.values())
    return ctx._everybody


_FORMS = {"mr", "mrs", "ms", "miss", "dr", "shri", "sri", "smt", "er", "kum", "kumari", "prof", "ca", "adv"}


def _same_person(one: dict[str, Any], other: dict[str, Any]) -> bool:
    """Two records of the register that could be one person: the same CV, or the same first and last name (an initial stands for the name) with no middle name or date of birth that
    disagrees. They count once until a person says otherwise."""
    if str(one.get("id")) == str(other.get("id")) or {str(i) for i in one.get("cv_document_ids") or []} & {str(i) for i in other.get("cv_document_ids") or []}:
        return True
    a, b = ([w for w in re.findall(r"\w+", str(p.get("full_name") or "").lower()) if w not in _FORMS] for p in (one, other))
    born = {str(p.get("date_of_birth")) for p in (one, other) if p.get("date_of_birth")}
    if not a or not b or len(born) > 1:
        return False
    if len(a) == 1 or len(b) == 1:
        return a == b
    alike = lambda x, y: x == y or min(len(x), len(y)) == 1 and x[0] == y[0]  # noqa: E731
    return any(alike(a[0], x) and alike(a[-1], y) and (len(a[0]) > 1 and a[0] == x or len(a[-1]) > 1 and a[-1] == y) for x, y in ((b[0], b[-1]), (b[-1], b[0]))) and _middles_agree(a[1:-1], b[1:-1])


def _cv_text(ctx: Ctx, person: dict[str, Any]) -> set[str]:
    """The person's CVs as bare words, without the name: the same text under two records is one person, however the name is spelled."""
    name = set(re.findall(r"\w+", str(person.get("full_name") or "").lower()))
    texts = [" ".join(w for _, line in cv._lines(pages)[2:] for w in re.findall(r"\w+", line.lower()) if w not in name) for _, pages in _cvs(ctx, person)]
    return {t for t in texts if len(t) > 60}


def _namesakes(ctx: Ctx, person: dict[str, Any]) -> list[dict[str, Any]]:
    """The others on the register with the same first and last name."""
    ends = lambda p: {w[0], w[-1]} if (w := re.findall(r"\w+", str(p.get("full_name") or "").lower())) else set()  # noqa: E731
    return [p for p in _everybody(ctx) if str(p.get("id")) != str(person.get("id")) and ends(p) and ends(p) == ends(person)]


def _name_stands(text: str, person: dict[str, Any]) -> bool:
    """The person's name stands on the page as one name: first and last with nothing but middle names between them, none of which disagrees."""
    who = re.findall(r"[a-z]+", str(person.get("full_name") or "").lower())
    if len(who) < 2:
        return False
    for first, last in ((who[0], who[-1]), (who[-1], who[0])):
        if re.search(rf"\b{first}\W+{last}\b", text, re.I):  # also over a line break
            return True
        if any(_middles_agree(who[1:-1], m.group(1).lower().split()) for m in re.finditer(rf"\b{first}[ .]+((?:[a-z]+[ .]+){{1,2}}){last}\b", text.replace(".", " "), re.I)):
            return True
    return False


def _shows_kind(ctx: Ctx, person: dict[str, Any], kind: str, by_cv: bool, ref: date, behind: list[dict[str, Any]] | None = None, diplomas: bool = False) -> dict[str, Any] | None:
    """What shows a person to be of the kind asked: a degree or professional certificate filed as theirs with their name on it (a course is none); a CV where the
    tender takes CVs, if every CV of the person shows it; else a degree on the staff record (DECISIONS 22). ``behind``: degrees the tender names besides, each must be held;
    ``diplomas``: the tender takes a diploma for it."""
    def enough(degrees: list[dict[str, Any]]) -> dict[str, Any] | None:
        held = education.of_kind(degrees, kind)
        named = [education.holds(degrees, a) for a in behind or []]
        return (named[0] if named else held) if held and all(named) else None

    for type_ in ("Educational Certificate", "Certification") if not education.is_a_job(kind) else ():
        for meta, pages, n, text in _own_papers(ctx, person, type_):
            if _in_force(text, ref):
                continue
            if held := enough(education.on_paper(text, ref.year + 1, _name(person))):
                return _shown((meta, pages), {"page": n, "quote": held["entry"]}, "degree certificate in the person's name", False)
            line = next((s.strip() for s in text.split("\n") if _PROFESSIONAL.search(s)), None)
            if line and not behind and re.search(r"\btechnical|\bqualified\b|\b(?-i:IT|ICT)\b", kind, re.I) and not _ATTENDED.search(text) and not _DONE.search(text) and _is_award(text):
                return _shown((meta, pages), {"page": n, "quote": line}, "professional certificate in the person's name", False)
    papers = _cvs(ctx, person) if by_cv and not behind else []
    titles = [re.sub(r"s$", "", kind)] if education.is_a_job(kind) else ["Software Developer", "Software Engineer", "Programmer"]
    trained = re.search(r"qualified|graduate|technical", kind, re.I) and not education.is_a_job(kind)
    seen = [next((d for d in cv.degrees(pages, ref) if d["degree"] in _DEGREES), None) if trained else
            cv.says_role(pages, lambda t: any(_is_role(x, t) for x in titles)) for _, pages in papers]
    if seen and all(seen):
        return _shown(papers[0], seen[0], "the CV shows it", False)
    held = enough(education.recorded(person, ref.year))
    if not held and diplomas and re.search(r"\b(?-i:IT|ICT)\b|\btechnical|\bqualified\b", kind, re.I) and not education.is_a_job(kind) and all(not a["fields"] or "computing" in a["fields"] for a in behind or []):
        held = education.computing_diploma(person, ref.year)
    return _recorded(held) if held else None


def _recorded(held: dict[str, Any]) -> dict[str, Any]:
    return {"record": held["entry"], "says": f"{held['entry']} ({education.FROM_RECORD})", "stated": False}


def _name(person: dict[str, Any]) -> list[str]:
    return [w for w in re.findall(r"[a-z]+", str(person.get("full_name") or "").lower()) if len(w) > 1]


def _own_papers(ctx: Ctx, person: dict[str, Any], type_: str) -> list[tuple[dict, dict[int, str], int, str]]:
    """[(document, pages, page, its text)] of the papers of a type filed under the person's staff id, pages that carry the first and the last name."""
    who, out = re.findall(r"[a-z]+", str(person.get("full_name") or "").lower()), []
    if len(who) < 2:
        return []
    for hit in ctx.pms.get("search", q=str(person["full_name"]), type=type_, limit=50).get("results") or []:
        meta, pages = ctx.doc(str(hit["id"]))
        if meta.get("employee_id") == person.get("id"):
            out += [(meta, pages, n, text) for n, text in pages.items() if {who[0], who[-1]} <= set(re.findall(r"[a-z]+", text.lower()))]
    return out


def _cite(bag: EvidenceBag, person: dict[str, Any], x: dict[str, Any], fact: str, supports: str) -> str | None:
    """The evidence of one finding: a line on a page, or the entry of the staff record (named by staff number)."""
    whose_ = {"staff_id": str(person.get("id") or "")}
    if "record" in x:
        return bag.add_record("staff", f"PMS staff record of {_label(person)}, education: {x['record']}", fact=fact, supports=supports, values={"recorded_degree": True, **whose_})
    return bag.add_quote(x["meta"], x["pages"], x["quote"], fact=fact, supports=supports, extracted_by="pattern", page=x["page"], values=whose_)


def _of_the_kind(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag, p: dict[str, Any], ecr: dict[str, Any], kind: str, ref: date) -> None:
    """DECISIONS 21.4: the total of a payroll return proves the number of people only. What they must be counts for those on the return, matched by name, whose
    own paper shows it."""
    need = int(re.match(r"At least (\d+)", p["part"]).group(1))
    unsure: list[tuple[dict[str, Any], int]] = []
    listed, shown, ids, on_record, only_possible = _on_the_return(ctx, ecr, unsure), [], [], [], []
    wants_papers, certified = education.wants_papers(crit), bool(certified_asks(crit))
    behind, diplomas = education.asked_behind(further_asked(crit)), education.takes_diplomas(crit)
    if behind == [] and not diplomas:
        behind = None  # a diploma is named in a way that is not understood
    for person, line in listed:
        got = _shows_kind(ctx, person, kind, cv_is_proof(crit), ref, behind, diplomas)
        if got and (kept := _cite(bag, person, got, f"{_label(person)}, line {line} of the payroll return: {got['says']}", kind)):
            ids.append(kept)
            if "record" in got and wants_papers:
                only_possible.append(_label(person))
                continue
            shown.append(_label(person))
            p.setdefault("people", []).append({**_named(person, shown=True), "payroll_line": line})
            on_record += [_label(person)] if "record" in got else []
    engineers = [rec for person, _ in listed if not education.of_kind(rec := education.recorded(person, ref.year), kind) and any(d["degree"] in education.ENGINEER for d in rec)]
    no_field = sum(1 for rec in engineers if not any(d["fields"] for d in rec if d["degree"] in education.ENGINEER))
    busy = left_open(crit, kind, behind) or ((m := _BUSY_WITH.search(str(crit.get("requirement") or ""))) and m.group(0)) or ""
    proven = len(shown) >= need and not busy and not certified  # people with certificates are counted by those, in a part of their own
    p["qualified_shown"] = 0 if busy else len(shown)
    p["evidence_ids"] += ids
    p["explanation"] = f"{p['explanation']} The payroll return proves the number of people only. {len(listed)} of its {ecr['members']} members were each matched by name to a person of their own on the staff register; " \
        f"{len(shown)} of these are shown to be '{kind}' ({need} asked), {len(on_record)} of them by a {education.FROM_RECORD}."
    if unsure:
        p["needs_review"] = [*(p.get("needs_review") or []), "not counted, the name on the return is not quite the same, a person confirms: " + ", ".join(f"{_label(q)} (line {n})" for q, n in unsure[:20])]
    if on_record:
        p["needs_review"] = [*(p.get("needs_review") or []), f"{education.FROM_RECORD}: {', '.join(on_record)}"]
        p["fixable"] = [*(p.get("fixable") or []), f"degree certificates of {len(on_record)} people whose degree stands on the PMS record only"]
    p["explanation"] = re.sub(r"; not checked: whether \d+ of them are [^(]*\([^)]*\)", "", p["explanation"])  # checked here
    p["gaps"] = [g for g in p.get("gaps") or [] if not re.fullmatch(r"\d+ .* staff not shown", g)]
    p["needs_review"] = [x for x in p.get("needs_review") or [] if not x.startswith("not checked: that ")]
    if proven:
        if p["verdict"] == PARTIAL and ecr["members"] >= need and not p["gaps"]:  # only the kind was open
            p["verdict"] = MEETS
        p["needs_review"] = [*p["needs_review"], STILL_HERE, "people were matched to the payroll return by name: check for namesakes"]
        return
    if busy and len(shown) >= need and not certified and p["verdict"] in (MEETS, PARTIAL) and not p["gaps"]:
        p["open_words"] = [busy]
    if p["verdict"] == MEETS:
        p["verdict"] = PARTIAL
    gap = (f"'{kind}' shown for {len(shown)} of the {need} people asked" if len(shown) < need else f"{len(shown)} people are shown to be '{kind}' ({need} asked)") + \
        ("; the certificates the row asks for are counted in a part of their own" if certified else "") + (f"; what the tender asks of them besides ('{busy}') is for a person to confirm" if busy else "") + \
        (f"; {len(only_possible)} more have the degree on the PMS record, but the tender asks for the certificates" if only_possible else "") + \
        (f"; {no_field} more have an engineering degree whose field is not recorded" if no_field and len(shown) < need else "") + \
        (f"; {len(engineers) - no_field} more have an engineering degree in another field: possible, a person decides" if len(engineers) > no_field and len(shown) < need else "")
    p["gaps"] = [gap, *(p.get("gaps") or [])]
    p["fixable"] = [*(p.get("fixable") or []), "degree or professional certificates of staff who are on the payroll return"]


def certified_asks(crit: dict[str, Any]) -> list[dict[str, Any]]:
    """The counts of people with certificates of a row: those checks.py reads, and every certificate named in the row that it does not read. A name that is asked never gets lost."""
    asks = [dict(a) for a in C._certified_counts(crit)[0]]
    said, roles = str(crit.get("requirement") or ""), [p for p in crit.get("counted") or crit.get("personnel") or [] if isinstance(p, dict)]
    listed = [str(c) for p in roles for c in p.get("certifications") or []]
    names = {m.group(1).upper().replace(" ", "") for t in [said, *listed] for m in C._CERT_NAMED.finditer(t)}
    for a in asks:
        a["names"] = set(a["names"]) | (names if len(asks) == 1 else set())
        a["every"] = len(a["names"]) > 1 and not _any_of(a["names"], crit)
    if not asks and (names or listed):
        count = next((int(p["count"]) for p in roles if p.get("count")), None) or next((int(m.group(1).replace(",", "")) for m in C._headcounts(said)), 1)
        asks = [{"role": f"{count} people with " + (" / ".join(sorted(names)) or "; ".join(listed)[:80]), "count": count, "names": names, "any": False, "every": len(names) > 1 and not _any_of(names, crit)}]
    return asks


_COUNT_SENTENCE = re.compile(r"\bpay\s?roll|\brolls?\b|\bexperts?\b|\bspecialists?\b|\bdevelopers?\b", re.I)


def still_unchecked(parts: list[dict[str, Any]], unchecked: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The conditions no check read, without the sentence of the headcount itself: '100 on its payroll' and '20 experts' are words checks.py does not know as staff."""
    counted = any(str(p.get("part")).startswith("At least ") for p in parts)
    return [u for u in unchecked if not (counted and str(u.get("part")).startswith("Condition not checked") and re.search(r"\d", u["part"]) and _COUNT_SENTENCE.search(str(u["explanation"])))]


_AND_ESI = re.compile(r"\bE?PF\b\W+(?:and|&)\W+\bESIC?\b|\bESIC?\b\W+(?:and|&)\W+\bE?PF\b", re.I)


def _payroll_page(ctx: Ctx, bag: EvidenceBag, ecr: dict[str, Any]) -> str | None:
    """The evidence of a payroll return as a page: its heading line, when the member lines on its pages (serial number, then a 12-digit member number)
    run from 1 to the number it is said to have. No line with a person's data is quoted."""
    meta, pages = ctx.doc(str(ecr["doc"]["id"]), None, 400000)
    lines = [m for t in pages.values() for m in re.findall(r"(?<!\S)(\d{1,5})\s+(\d{12})(?!\d)", t)]
    head = next(((n, line.strip()) for n, t in sorted(pages.items()) for line in t.split("\n") if re.search(r"return\s+statement", line, re.I)), None)
    if {int(serial) for serial, _ in lines} != set(range(1, ecr["members"] + 1)) or len({number for _, number in lines}) != ecr["members"] or not head:
        return None
    return bag.add_quote(meta, pages, head[1], fact=f"EPF return, {ecr['period']}: {ecr['members']} members, lines 1 to {ecr['members']} on its {len(pages)} pages", supports="headcount",
                         extracted_by="pattern", page=head[0], values={"epf_members": ecr["members"], "period": ecr["period"]})


def _payroll_rule(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag, parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """DECISIONS 21 on headcounts: only a payroll paper dated on or before the date asked proves the number, and it is cited with its page. A later one is
    shown and proves nothing."""
    text = f"{crit.get('requirement') or ''} {crit.get('evidence_required') or ''}"
    heads = [p for p in parts if p.get("check_type") == "personnel" and re.match(r"At least \d+ employees", str(p.get("part")))]
    if not heads:
        return parts
    ecr, (month, cutoff, _) = C.pick_ecr(ctx, text), C._payroll_cutoff(ctx, text)
    dated, ref = cutoff is not None, P.reference_date(text, ctx.bid_date)[0]
    if ecr and not month and dated:  # the return for the month of the bid is filed after that month
        spoken = next((C._ecr_month(d, w) for d, _, w in C._ecr_docs(ctx) if d["id"] == ecr["doc"]["id"]), None)
        filed = P.parse_tender_date(str(ecr["doc"].get("issue_date") or ""))
        if not spoken or spoken >= cutoff or filed and ref and filed > ref:
            late, ecr = ecr, None
        else:
            late = None
    else:
        late = None
    if not ecr and dated and not late and (later := C._ecr_docs(ctx)):
        d, members, period = min(later, key=lambda x: C._ecr_month(x[0], x[2]) or (9999, 12))
        late = {"doc": d, "members": members, "period": C._ecr_label(period)}
    page = _payroll_page(ctx, bag, ecr) if ecr and dated else None
    shown = late and (next((e["id"] for e in bag.items if e.get("pms_doc_id") == str(late["doc"]["id"])), None) or C._record_ecr(bag, late, "headcount"))  # information, with its date
    for p in heads:
        if page:
            p["evidence_ids"].append(page)
            p["payroll_shown"] = ecr["members"]
            if p["verdict"] == UTV and ecr["members"] >= int(re.match(r"At least (\d+)", p["part"]).group(1)) and p.get("place"):
                p["verdict"] = PARTIAL  # DECISIONS 21.4: the number is proven, where they work is not
            if (kind := kind_asked(crit)) and ref:
                _of_the_kind(ctx, crit, bag, p, ecr, kind, ref)
            elif (more := left_open(crit, None)) and not p.get("place"):  # '100 employees with 5 years of experience'
                if p["verdict"] == MEETS:
                    p["verdict"], p["open_words"] = PARTIAL, [more]
                p["gaps"] = [*(p.get("gaps") or []), f"what the tender asks of these people besides ('{more}') is not shown"]
            continue
        why = "the date the number is asked for is not known" if not dated else "the number of members could not be confirmed on the pages of the payroll return" if ecr else \
            "no payroll paper dated on or before the date asked is on file; a later one does not prove the number"
        if p["verdict"] in (MEETS, PARTIAL):
            p["verdict"] = UTV
        p["gaps"] = [why, *(p.get("gaps") or [])]
        p["evidence_ids"] = list(dict.fromkeys([*p["evidence_ids"], *([shown] if shown else [])]))
    if _AND_ESI.search(str(crit.get("requirement") or "")):
        parts.append(part("The same people under ESI", "personnel", UTV, "the tender asks for PF and ESI; the EPF return says nothing of ESI, and the ESI registration names no people",
                          gaps=["ESI return that lists the employees"], fixable=["ESIC contribution return for the date asked"]))
    return parts


def _certified(ctx: Ctx, ask: dict[str, Any], ref: date | None, bag: EvidenceBag) -> dict[str, Any]:
    """'N people holding CEH / CISSP': different people, each with the certificate paper. Where the tender names no certificate, who counts is for a person to say."""
    role, need, names = ask["role"], ask["count"], set(ask["names"])
    own = {str(p.get("id")): p for p in ctx.pms.get("staff", company=OWN).get("staff") or []}
    wanted = {n for x in names for n in (x, _IN_FULL.get(re.sub(r"\W", "", x).upper(), x))}
    on_list = [p for p in own.values() if any((any(C._entry_holds(str(c), x) for x in wanted) if wanted else C._is_certification(str(c))) for c in p.get("certifications") or [])]
    if not names:
        text = f"the tender does not say which certificate counts; {len(on_list)} people have a professional certificate named on the staff register"
        return part(role, "certified_people", UTV, text, gaps=[f"{role}: a person decides which certificates count"], fixable=[f"certificates of the {role}"])
    filed = {str(ctx.doc(str(h["id"]))[0].get("employee_id")) for x in sorted(wanted) for h in ctx.pms.get("search", q=x, type="Certification", limit=50).get("results") or []}
    held, ids, why, who, counted = [], [], [], [], []
    for p in {str(p.get("id")): p for p in [*on_list, *(own[i] for i in sorted(filed) if i in own)]}.values():
        joined = P.parse_tender_date(str(p.get("date_of_joining") or "")) if p.get("date_of_joining") else None
        if ref and joined and joined > ref:
            why.append(f"{_label(p)}: joined on {joined:%d.%m.%Y}, after the date asked")
            continue
        looked = [_certificate(ctx, p, {x}, ref) for x in sorted(names)] if ask["every"] else [_certificate(ctx, p, names, ref)]
        if not all(paper for paper, _ in looked):
            if p in on_list or any("is on file" in reason for _, reason in looked):
                why.append(f"{_label(p)}: {'; '.join(reason for _, reason in looked if reason)}")
            continue
        kept = [_cite(bag, p, x, f"{_label(p)}: {x['says']}", role) for x, _ in looked]
        if all(kept) and any(_same_person(p, q) or _cv_text(ctx, p) & _cv_text(ctx, q) for q in counted):
            why.append(f"{_label(p)}: has the same name or CV as somebody counted already, a person confirms that they are two people")
        elif all(kept):
            counted.append(p)
            held.append(_label(p))
            who.append(_named(p, shown=True))
            ids += kept
    text = f"{len(held)} of {need} shown by the certificate itself" + (f": {', '.join(held)}" if held else "")
    out = part(role, "certified_people", MEETS if len(held) >= need else PARTIAL if held else UTV, text, ids,
               gaps=[f"{role}: {' / '.join(sorted(names))} shown for {len(held)} of {need}", *why[:6]] if len(held) < need else [], fixable=[f"certificates of the {role}"] if len(held) < need else [])
    out["people_shown"], out["people"] = len(held), who
    out["needs_review"] = ([STILL_HERE] if held else []) + (["the tender also accepts another certification, which is not counted here"] if ask["any"] else [])
    return out


def _label(person: dict[str, Any]) -> str:
    other = f" ({person['company']})" if person.get("company") in ALSO_OWN else ""
    return f"staff {person.get('employee_code') or person.get('id')}{other}"


def _named(person: dict[str, Any], *, shown: bool) -> dict[str, Any]:
    """A person as data beside the sentences of a part: by staff id and number, never by name. ``shown``: the part is proven for this person."""
    return {"staff_id": str(person.get("id") or ""), "employee_code": person.get("employee_code"), "company": person.get("company"), "shown": shown}


def _people(ctx: Ctx, role: str, ref: date | None, company: str = OWN) -> list[dict[str, Any]]:
    """The people of an employer for a role, those whose title says it first, then those whose CV names it, then the longest experience. Nobody who joined
    after the date asked. A record without an employer is never one of the bidder's own."""
    allowed = {OWN: (OWN, *getattr(ctx.pms, "also", ALSO_OWN)), UNRECORDED: (UNRECORDED, None, "")}.get(company, (company,))
    words = next((k for rx, k in C.ROLE_KEYWORDS if re.search(rx, role, re.I)), None) or [w.upper() for w in sorted(C._role_words(role))]
    found: dict[str, dict[str, Any]] = {}
    for ask in [{}, *({"designation": w} for w in words)]:
        for p in ctx.pms.get("staff", company=company, **ask).get("staff") or []:
            found.setdefault(str(p.get("id") or p.get("employee_code")), p)
    names_it = {str(h.get("id")) for h in ctx.pms.get("search", q=role, type="Resume CV", limit=100).get("results") or []}
    out = []
    for p in found.values():
        joined = P.parse_tender_date(str(p.get("date_of_joining") or "")) if p.get("date_of_joining") else None
        if p.get("company") not in allowed or (ref and joined and joined > ref):
            continue
        fits, named = C._holds_role(role, str(p.get("designation") or "")), bool(names_it & {str(i) for i in p.get("cv_document_ids") or []})
        if p.get("designation") and fits or named:
            out.append((not fits, not named, -(C._person_years(p, ref) or 0), str(p.get("id")), p))
    return [x[-1] for x in sorted(out, key=lambda x: x[:-1])]


# ---------------------------------------------------------------- one person against one role

def _cvs(ctx: Ctx, person: dict[str, Any]) -> list[tuple[dict, dict[int, str]]]:
    return [got for i in list(person.get("cv_document_ids") or [])[:MAX_CVS] if (got := ctx.doc(str(i), None, 60000)) and any(got[1].values())]


def _shown(paper: tuple[dict, dict[int, str]], hit: dict[str, Any], says: str, stated: bool) -> dict[str, Any]:
    return {"meta": paper[0], "pages": paper[1], "page": hit["page"], "quote": hit["quote"], "says": says, "stated": stated}


def _contradict(one: list[dict[str, Any]], other: list[dict[str, Any]]) -> bool:
    """Two CVs give the same job, the one that still runs or one with the same end, a start a year or more apart. A CV that only leaves jobs out says nothing against the other."""
    month = lambda d: d.year * 12 + d.month  # noqa: E731
    first = lambda jobs, end: min((month(j["start"]) for j in jobs if (month(j["end"]) if j["end"] else None) == end), default=None)  # noqa: E731
    ends = {month(j["end"]) if j["end"] else None for j in one} & {month(j["end"]) if j["end"] else None for j in other}
    return any(abs(first(one, e) - first(other, e)) >= 12 for e in ends)


def _ended(found: list[dict[str, Any]], pages: dict[int, str], person: dict[str, Any], said: list[str]) -> list[dict[str, Any]]:
    """The jobs of a CV, one that 'still runs' ended where that is no longer known to be true: a job begun before the person joined the bidder is another employer's (or
    contradicts the register) and counts to the day of the CV, else to the day of joining, else not at all."""
    joined = P.parse_tender_date(str(person.get("date_of_joining") or "")) if person.get("date_of_joining") else None
    written, out = cv.written_on(pages), []
    lines = [line for _, line in cv._lines(pages)]
    for number, j in enumerate(found):
        j = {**j, "number": number}  # its place among cv.jobs: a job that is left out must not move the titles of the others
        at = next((n for n, line in enumerate(lines) if j["quote"].startswith(line)), None)
        beside = [x for x in lines[max(0, at - 2):at + 3] if not cv._SPAN.search(x)] if at is not None and not cv._EMPLOYER.search(j["quote"]) else []  # an employer on the line itself is the employer; the next job's is none
        here = _HERE.search(" ".join([j["quote"], *beside]))
        if not j.get("named", True):
            said.append(f"a period from {j['start']:%m.%Y} is not counted: the CV names no employer and no title for it")
            continue
        if j["end"] is None and not here and joined and j["start"] >= date(joined.year, joined.month, 1):
            said.append(f"a job from {j['start']:%m.%Y} that 'still runs' is not counted: the CV does not name the bidder as its employer, while the person has been on the staff register since {joined:%m.%Y}")
            continue
        if j["end"] is None and not here:
            end = min((d for d in (written, joined) if d), default=j["start"])
            j = {**j, "end": max(end, j["start"])}
            said.append(f"a job that 'still runs' in the CV is counted up to {j['end']:%m.%Y}, " + ("the day the CV was written or the person joined" if written or joined else "as nothing says how long it ran"))
        out.append(j)
    return out


def _jobs_read(person: dict[str, Any], papers: list, ref: date) -> tuple[int, int, list[dict[str, Any]], bool, list[str]] | None:
    """(months, number of the CV, its jobs, whether the CVs contradict each other, what was said of running jobs): the fullest CV, or the shortest where they contradict."""
    ended: list[str] = []
    read = [(cv.months_worked(found, ref), n, found) for n, (_, pages) in enumerate(papers) if (found := _ended(cv.jobs(pages), pages, person, ended))]
    if not read:
        return None
    raw = {n: cv.jobs(papers[n][1]) for _, n, _ in read}  # a running job that is not counted can still speak against another CV
    apart = any(_contradict(a[2], b[2]) or _contradict(raw[a[1]], raw[b[1]]) for k, a in enumerate(read) for b in read[k + 1:])
    late = [d for _, pages in papers if (d := cv.written_on(pages)) and d > ref]
    if late:
        ended.append(f"the CV is dated {max(late):%d.%m.%Y}, after the last day for bids: a person confirms that it may be used")
    ended = list(dict.fromkeys(ended))
    return (*(min if apart else max)(read, key=lambda x: x[:2]), apart, ended)


def _judged(ctx: Ctx, crit: dict[str, Any], role: dict[str, Any], asks: dict[str, Any], found: list[dict[str, Any]], ref: date | None, stated: bool) -> None:
    """Puts the people who show everything else before the model, for the conditions only it can read, until enough of them show those too. Everybody else keeps them
    open: ``unasked`` says that nobody has looked, which is no answer against the person."""
    wanted = [k for k in JUDGED if k in asks]
    if not wanted:
        return
    name, need, asked, good = str(role["role"]), _need(role), 0, 0
    for a in found:
        why = "not looked at, as another condition is open" if a["open"] else "the tender does not take a CV as the proof" if stated else "the bid date is not known" if ref is None else \
            "a person compares it with the CV, no model was asked" if not ctx.llm.enabled else "not looked at, enough others were" if good >= need + SPARE or asked >= need + MOST_ASKED else ""
        if why:
            a["open"] |= {k: f"not checked: {asks[k]['words']} ({why})" for k in wanted}
            a["unasked"] = set(wanted)
            continue
        asked += 1
        papers, section = _cvs(ctx, a["person"]), f"{crit.get('id')} {_label(a['person'])}"
        for k in wanted:
            if k == "field":
                read = _jobs_read(a["person"], papers, ref)
                n, lines, says = read[1] if read else 0, [], "no dated jobs could be read in the CV"
                for one in asks[k]["all"] if read else ():
                    got, says = R.in_field(ctx, name, one["words"], one["need"], papers[n][1], read[2], ref, section)
                    lines = [*lines, *got] if got else None
                    if not got:
                        break
            else:
                n = max(range(len(papers)), key=lambda i: sum(map(len, papers[i][1].values())))
                lines, says = R.projects(ctx, name, asks[k]["words"], asks[k]["need"], papers[n][1], section)
            if not lines:
                a["open"][k] = says
                break  # one condition not shown is enough: the next question is saved
            a["shown"][k] = {"lines": [_shown(papers[n], x, says, False) for x in lines]}
            a["review"].append(f"{_label(a['person'])}: {says}: compare with the quoted lines")
        a["open"] |= {k: "not looked at, as another condition is open" for k in wanted if k not in a["shown"] and k not in a["open"]}
        good += not a["open"]


def _years(person: dict[str, Any], papers: list, need: float, ref: date, stated: bool) -> dict[str, Any] | str:
    """The dated jobs of the fullest CV; where two CVs contradict each other about a job, those of the one with the fewest months, and it is said. A text: why
    the years are not shown."""
    if not (read := _jobs_read(person, papers, ref)):
        return "no dated jobs could be read in the CV"
    months, n, found, apart, ended = read
    if months < need * 12:
        return f"the CV's dated jobs add up to {months / 12:.1f} years, {need:g} years are asked" + (f" ({'; '.join(ended[:3])})" if ended else "")
    counted = sorted((j for j in found if j["start"] < ref), key=lambda j: j["start"])
    # the lines that carry the count; the quote of each is on its own page
    got = {"lines": [_shown(papers[n], j, f"{months / 12:.1f} years in dated jobs up to {ref:%d.%m.%Y} ({need:g} years asked)", stated) for j in counted]}
    notes = (["the person's CVs differ by a year or more about the same job; the shorter count is used"] if apart else []) + ended
    if notes:
        got["review"] = "; ".join(notes)
    return got


def _years_in_role(person: dict[str, Any], papers: list, role: str, need: float, ref: date, stated: bool) -> dict[str, Any] | str:
    """The years of the dated jobs whose title is the role; no other job counts, however long."""
    if not (read := _jobs_read(person, papers, ref)):
        return "no dated jobs could be read in the CV"
    _, n, found, _, ended = read
    titled = cv.titled_jobs(papers[n][1])
    mine = [(j, t) for j in found if (t := titled[j["number"]])["title"] and t["sure"] and _is_role(role, t["title"])]
    months = cv.months_worked([j for j, _ in mine], ref)
    if not mine or months < need * 12:
        return f"the CV's dated jobs with this title add up to {months / 12:.1f} years, {need:g} years in the role are asked"
    says = f"{months / 12:.1f} years in jobs with this title up to {ref:%d.%m.%Y} ({need:g} years asked)"
    got: dict[str, Any] = {"lines": [_shown(papers[n], x, says, stated) for j, t in mine for x in R._once([{"page": j["page"], "quote": j["quote"]}, {"page": t["title_page"], "quote": t["title_quote"]}])]}
    if ended:
        got["review"] = "; ".join(ended)
    return got


# what a certificate prints for the letters a tender uses; checks._entry_holds spells out only names of four letters and more
_IN_FULL = {"CEH": "Certified Ethical Hacker", "PMP": "Project Management Professional", "CSM": "Certified ScrumMaster", "OCP": "Oracle Certified Professional",
            "OCA": "Oracle Certified Associate", "CKA": "Certified Kubernetes Administrator"}
_ATTENDED = re.compile(r"certificate\s+of\s+(?:completion|participation|attendance|training)|\b(?:courses?|workshop|webinar|bootcamp|training\s+program\w*|simulation)\b", re.I)
_LASTS = re.compile(r"\bexpir\w+|\bvalid\s+(?:for|until|till|through|up\s*to|thru)\b|\brenew\w+", re.I)


_NO_AWARD = re.compile(r"\bmock\b|\bpractice\s+(?:test|exam|paper|question)|\bscore\s+(?:report|card)\b|\bapplication\b|\bregist(?:ration|ered)\s+(?:for|confirm|no|number|is|has)|\badmit\s+card\b|\bhall\s+ticket\b|\binvoice\b|\breceipt\b|"
                       r"\bprep(?:aration|aratory|aring)?\b|\bvoucher\b|\bexam(?:ination)?\s+(?:schedule|appointment|confirmation)\b|\bsample\b|\bnot\s+(?:passed|certified|awarded)\b|\beligib\w+|\bPDUs?\b|\bcontact\s+hours\b|"
                       r"\bmembership\b|\bmember\s+of\b|\bstudent\b|\bprovisional\w*|\bawaited\b|\bbooked\b|\bbooking\b|\bappointment\b|\bconfirmation\b|\bbring\b|\btest(?:ing)?\s+cent(?:re|er)\b|\battend(?:ed|ance|ing)?\b|\byour\s+exam\w*|\breschedul\w+|\bto\s+be\s+held\b|\bsuspended\b|\brevoked\b|\bcancelled\b|\bwithdrawn\b|\bfail(?:ed|s)?\b|\bintend\w*|\bcandidate\s+for\b", re.I)
_AWARD = re.compile(  # the page says that the person has it; a number, a date of validity or 'this is to certify that' alone says nothing
    r"\b(?:awarded|bestowed|granted|conferred|holds?|earned|achieved|attained|obtained)\b(?:\s+(?:up)?on\b[^.]{0,60})?\s+(?:the\s+|an?\s+)?(?:[\w-]+\s+){0,6}?(?:designation|credential|certification|certificate|title|status)\b|"
    r"\bis\s+(?:hereby\s+|now\s+)?(?:an?\s+)?(?:\w+\s+)?certified\b|\bhas\s+been\s+(?:certified|awarded|granted|conferred|recogni[sz]ed)\b|\b(?:passed|completed|met|fulfilled|satisfied)\s+(?:all\s+)?(?:the\s+)?(?:\w+\s+){0,5}?(?:requirements?|exam(?:ination)?s?|certification|criteria)\b|"
    r"\bpassing\s+the\s+(?:\w+\s+){0,3}?exam\w*|\bhas\s+(?:achieved|earned|attained)\s+(?:the\s+)?(?:[\w-]+\s+){0,2}?certified\b|\bcompleted\s+all\b|\brecogni[sz]ed\s+(?:by|as)\b", re.I)
_VERIFIED = (re.compile(r"\b(?:validat|verif)\w*\b[^\n]{0,40}\b(?:at|authenticity|https?|www)\b", re.I), re.compile(r"\b(?:validation|certification|credential|verification)\s+(?:number|id|no)\b", re.I), re.compile(r"\bexpir\w+|\bvalid\s+(?:until|till|through)\b", re.I), _PROFESSIONAL)  # the layout of makers who print no sentence: all four


def _is_award(text: str) -> bool:
    """The page grants the certificate; it is no mock test, application, registration, receipt or preparation course that names it."""
    return (bool(_AWARD.search(text)) or all(rx.search(text) for rx in _VERIFIED)) and not _NO_AWARD.search(text)


def _in_force(text: str, ref: date | None) -> str:
    """Why the certificate on this page does not show that it was held on ``ref`` (DECISIONS 14); '' when it does."""
    days = [d for m in P.DATE_TOKEN.finditer(text) if (d := P._token_date(m))]
    if ref is None:
        return "the bid date is not known"
    if not days:
        return "no issue date could be read on it"
    if min(days) > ref:
        return f"issued on {min(days):%d.%m.%Y}, after the date asked"
    if _LASTS.search(text) and (max(days) == min(days) or max(days) < ref):
        return f"it ran out on {max(days):%d.%m.%Y}" if max(days) != min(days) else "it speaks of a limited validity whose end could not be read"
    return ""


def _certificate(ctx: Ctx, person: dict[str, Any], names: set[str], ref: date | None) -> tuple[dict[str, Any] | None, str]:
    """(the certificate paper that carries one of the names asked, '') or (None, why). It must be the person's: filed under their staff id where PMS records one,
    and with their first and last name on the page. A course or a certificate that did not hold on ``ref`` is none."""
    asked = " / ".join(sorted(names))
    who = [w for w in re.findall(r"[a-z]+", str(person.get("full_name") or "").lower()) if len(w) > 1]
    if len(who) < 2:
        return None, "the staff record has no full name to look for on a certificate"
    why = f"no certificate paper for {asked} in this person's name"
    wanted = {n for x in names for n in (x, _IN_FULL.get(re.sub(r"\W", "", x).upper(), x))}
    for hit in ctx.pms.get("search", q=str(person["full_name"]), type="Certification", limit=50).get("results") or []:
        meta, pages = ctx.doc(str(hit["id"]))
        if meta.get("employee_id") not in (None, "", person.get("id")):
            continue
        for n, text in pages.items():
            if not {who[0], who[-1]} <= set(re.findall(r"[a-z]+", text.lower())):
                continue
            lines = [x.strip() for x in text.split("\n") if x.strip()]
            line = next((s for s in [*lines, *(f"{a} {b}" for a, b in zip(lines, lines[1:]))] if any(C._entry_holds(s, x) for x in wanted)), None)
            if line is None or _ATTENDED.search(text) or not _is_award(text):
                continue
            if not meta.get("employee_id") and (not _name_stands(text, person) or _namesakes(ctx, person)):  # filed under nobody: only the name says whose it is
                why = f"possible, not proven: a certificate for {asked} is on file, filed under nobody, and its name could be somebody else's"
                continue
            if bad := _in_force(text, ref):
                why = f"a certificate for {asked} is on file, but {bad}"
                continue
            whose = "" if meta.get("employee_id") else "; the paper is filed under nobody: check for namesakes"
            return _shown((meta, pages), {"page": n, "quote": line}, f"certificate for {asked} in the person's name, in force on {ref:%d.%m.%Y}{whose}", False), ""
    return None, why


_HERE = re.compile(r"virtual\s+galaxy|\bVGIL\b|\bVGIPL\b|\bVGIL\s+fintech\b", re.I)


def _other_job(papers: list, role: str) -> str:
    """What another CV of the person says instead of the role; '' when every readable CV names it."""
    for meta, pages in papers:
        put = cv.proposed_position(pages)
        if put and not _names_role(role, put["position"]):
            return f"puts this person forward as '{put['position']}', not as {role} ({meta.get('file_name') if not meta.get('_id') else 'document ' + str(meta['_id'])})"
        if not put and not cv.says_role(pages, lambda t: _is_role(role, t)):
            return f"does not name the role {role}" + (f" (document {meta['_id']})" if meta.get("_id") else "")
    return ""


def _before_joining(papers: list, person: dict[str, Any]) -> date | None:
    """The start of a running job at the bidder that a CV puts a year or more before the day the person joined."""
    joined = P.parse_tender_date(str(person.get("date_of_joining") or "")) if person.get("date_of_joining") else None
    starts = [j["start"] for _, pages in papers for j in cv.jobs(pages) if j["end"] is None and _HERE.search(j["quote"])]
    early = min(starts, default=None)
    return early if joined and early and (joined.year - early.year) * 12 + joined.month - early.month >= 12 else None


def _degree(ctx: Ctx, person: dict[str, Any], papers: list, asks: dict[str, Any], ref: date | None, stated: bool) -> tuple[dict[str, Any] | None, str]:
    """(what shows every degree asked, '') or (None, why). For each: the certificate, a CV where that is the proof asked, the staff record (DECISIONS 22: not where
    the tender wants the certificates), and last a CV that is only the person's word."""
    lines, review = [], []
    record, in_cv = education.recorded(person, ref.year if ref else None), [(p, d, education.recorded({"education": [d["quote"]]})) for p in papers for d in cv.degrees(p[1], ref)]
    for ask in asks["degrees_asked"]:
        said = next((_shown(p, d, f"{d['degree']} in the CV", stated) for p, d, read in in_cv if education.holds(read, ask)), None)
        held, paper = education.holds(record, ask), None
        for meta, pages, n, text in _own_papers(ctx, person, "Educational Certificate"):
            if not paper and (got := education.holds(education.on_paper(text, ref.year + 1 if ref else None, _name(person)), ask)) and not _in_force(text, ref):
                paper = _shown((meta, pages), {"page": n, "quote": got["entry"]}, "degree certificate in the person's name", False)
        if paper or said and not stated:
            lines.append(paper or said)
        elif held and not asks.get("degree_papers"):
            lines.append(_recorded(held))
            review.append(f"{education.FROM_RECORD}: {_label(person)}" + (", and the CV reads another degree: compare the two" if in_cv and not said else ""))
        elif said:
            lines.append(said)
        else:
            return None, f"{ask['said']}: " + (f"possible, not proven: {held['entry']} stands on the PMS record, but the tender asks for the certificate" if held else
                                               "the field the tender names is not known to this check" if ask["unread"] else
                                               "the degree is there, its field is not recorded" if any(d["degree"] in ask["degrees"] and not d["fields"] for d in record) else "not in the CV, on the PMS record or on a certificate")
    lines.sort(key=lambda x: not x["stated"])  # the weakest first: it decides how the condition reads
    return {"lines": lines, "review": "; ".join(dict.fromkeys(review))}, ""


def assess(ctx: Ctx, person: dict[str, Any], role: str, asks: dict[str, Any], ref: date | None, stated: bool) -> dict[str, Any]:
    """{person, shown: {condition: what shows it}, open: {condition: why not}, review}. ``stated``: a CV is the person's word here, not the proof asked."""
    out: dict[str, Any] = {"person": person, "shown": {}, "open": {}, "review": []}
    papers = _cvs(ctx, person)
    out["cv_text"] = _cv_text(ctx, person)

    def put(key: str, got: Any, why: str) -> None:
        if got:
            out["shown"][key] = got
        else:
            out["open"][key] = why

    line = next(((p, hit) for p in papers if (hit := cv.says_role(p[1], lambda t: _is_role(role, t)))), None)
    put("role", line and _shown(*line, "a dated job in the CV has this title", stated), "no dated job in the CV has this title" if papers else "no readable CV on file")
    if not line and (loose := next(((p, hit) for p in papers if (hit := cv.names_role(p[1], lambda t: _names_role(role, t)))), None)):
        out["possible"] = _shown(*loose, "the CV names the role, but not as the title of a dated job", False)
        out["open"]["role"] = "possible, not proven: the CV names the role, but no dated job has this title"
    if "degree" in asks:
        got, why = _degree(ctx, person, papers, asks, ref, stated)
        put("degree", got, why)
        if got:
            out["review"] += [got["review"]] if got.get("review") else []
    if "years" in asks:
        got = _years(person, papers, asks["years"], ref, stated) if ref and papers else "no readable CV on file" if ref else "the bid date is not known"
        put("years", None if isinstance(got, str) else got, got if isinstance(got, str) else "")
        if isinstance(got, dict) and got.get("review"):
            out["review"].append(got["review"])
    if "in_role" in asks:
        got = _years_in_role(person, papers, role, asks["in_role"], ref, stated) if ref and papers else "no readable CV on file" if ref else "the bid date is not known"
        put("in_role", None if isinstance(got, str) else got, got if isinstance(got, str) else "")
    every, one = asks.get("certificate") or set(), asks.get("certificate_any") or set()
    if every or one:
        looked = [_certificate(ctx, person, {x}, ref) for x in sorted(every)] if every else [_certificate(ctx, person, one, ref)]
        put("certificate", {"lines": [paper for paper, _ in looked]} if all(paper for paper, _ in looked) else None, "; ".join(why for _, why in looked if why))
    if "role" in out["shown"] and (against := _other_job(papers, role)):  # DECISIONS 21: papers that disagree prove only what each of them shows
        out["disputed"] = f"possible, not proven: another CV of {_label(person)} {against}"
        out["possible"], out["open"]["role"] = out["shown"].pop("role"), out["disputed"]
    elif "years" in out["shown"] and (early := _before_joining(papers, person)):
        out["disputed"] = f"possible, not proven: a CV of {_label(person)} has them at the company since {early:%m.%Y}, the staff register since {person['date_of_joining']}"
        out["possible"], out["open"]["years"] = out["shown"].pop("years"), out["disputed"]
    if "role" in out["open"]:  # thirty years of something else fill no role: nothing else about this person counts
        out["open"] |= {k: "not counted, as the role itself is not " + ("settled" if out.get("disputed") else "shown") for k in out["shown"]}
        out["shown"] = {}
    return out


# ---------------------------------------------------------------- one person, one role

def assign(slots: list[tuple[Any, list[dict[str, Any]]]]) -> dict[Any, dict[str, Any]]:
    """{slot: assessment}: as many slots as can be filled by people who show every condition, each person once; the slots left get the free person who shows
    most. ``slots``: [(slot, its assessments, best first)]."""
    first: dict[str, str] = {}  # record -> the record it counts as: two of one name fill one place
    people = {str(a["person"].get("id") or a["person"].get("employee_code")): a for _, found in slots for a in found}
    for i, a in people.items():
        first[i] = next((first[k] for k in first if _same_person(people[k]["person"], a["person"]) or people[k].get("cv_text", set()) & a.get("cv_text", set())), i)
    who = lambda a: first[str(a["person"].get("id") or a["person"].get("employee_code"))]  # noqa: E731
    full = {s: [a for a in found if not a["open"]] for s, found in slots}
    rest = {s: [a for a in found if a["open"] and set(a["open"]) <= a.get("unasked", set())] for s, found in slots}  # only the model's conditions are open
    holder: dict[str, Any] = {}  # person -> slot
    chosen: dict[Any, dict[str, Any]] = {}

    def seat(slot: Any, tried: set[str]) -> bool:
        for a in full[slot]:
            if who(a) in tried:
                continue
            tried.add(who(a))
            if who(a) not in holder or seat(holder[who(a)], tried):
                holder[who(a)], chosen[slot] = slot, a
                return True
        return False

    for slot, _ in slots:
        seat(slot, set())
    proven, full = set(holder), rest  # then those nobody has looked at, without moving anybody who shows everything
    for slot, _ in slots:
        if slot not in chosen:
            seat(slot, set(proven))
    for slot, found in slots:
        free = [a for a in found if who(a) not in holder] if slot not in chosen else []
        if free:
            best = max(free, key=lambda a: (len(a["shown"]), bool(a.get("possible"))))
            holder[who(best)], chosen[slot] = slot, best
    return chosen


def _need(role: dict[str, Any]) -> int:
    return max(1, int(role["count"])) if isinstance(role.get("count"), (int, float)) and not isinstance(role.get("count"), bool) else 1


def _roles(ctx: Ctx, crit: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any], date | None, bool]]:
    named = named_roles(crit)
    ref = P.reference_date(crit.get("requirement") or "", ctx.bid_date)[0]
    out = []
    for p, a in zip(named, C._role_asks({"personnel": [_from_the_words(p, crit) for p in named]})):
        p = _from_the_words(p, crit)
        if certs := (a.get("certificate") or set()) | (a.get("certificate_any") or set()):  # each is asked, unless the tender's own words say 'or' between them
            a = {k: v for k, v in a.items() if k not in ("certificate", "certificate_any")} | {"certificate_any" if len(certs) > 1 and _any_of(certs, crit) else "certificate": certs}
        if wanted := education.asked(p.get("qualification")):  # with the field, and every degree of 'MBA and a graduate in Engineering'
            a = {**{k: v for k, v in a.items() if k not in ("degree_kind", "branch")}, "degree": set().union(*(w["degrees"] for w in wanted)), "degrees_asked": wanted, "degree_papers": education.wants_papers(crit)}
        elif "degree" in a:
            a = {**a, "degrees_asked": [{"degrees": a["degree"], "fields": set(), "said": " / ".join(sorted(a["degree"])), "unread": False}], "degree_papers": education.wants_papers(crit)}
        a = {k: v for k, v in a.items() if k not in ("role_years", "cycles")}  # read from the words themselves, next
        # every word and number of the row about this role: tied to a check, known to ask nothing, or open (asked.py)
        words = _what_is_asked(p, a, crit)
        for key in ("years", "in_role"):
            if words[key]:
                a = {**a, key: max(words[key], a.get(key) or 0)}
        if words["field"]:
            a = {**a, "field": {"words": "; ".join(f["words"] for f in words["field"]), "all": words["field"]}}
        if words["projects"]:
            a = {**a, "projects": {"words": "; ".join(dict.fromkeys(f["words"] for f in words["projects"])), "need": max(f["need"] for f in words["projects"])}}
        if words["unread"]:
            a = {**a, "unread": words["unread"]}
        if words["positions"]:
            a = {**a, "positions": words["positions"]}
        out.append((p, a, ref, not cv_is_proof(crit, _certs_of(a))))
    return out


def _others(role: dict[str, Any], crit: dict[str, Any]) -> list[str]:
    return [str(q["role"]) for q in crit.get("personnel") or [] if isinstance(q, dict) and q.get("role") and str(q["role"]).lower() != str(role["role"]).lower()]


def _from_the_words(role: dict[str, Any], crit: dict[str, Any]) -> dict[str, Any]:
    """The role with a degree or certificate that only the row's sentence names: a field left empty is no proof that nothing is asked."""
    own = re.sub(A._phrase(str(role["role"])), " ", A.own_text(str(crit.get("requirement") or ""), str(role["role"]), _others(role, crit)), flags=re.I)
    plain = lambda t: re.sub(r"\b(?:be|me|ma|am|ca)\b", " ", t)  # noqa: E731  ('should be MCA' asks no B.E.)
    out, own = {**role, **({"qualification": plain(str(role["qualification"]))} if role.get("qualification") else {})}, plain(own)
    if not role.get("qualification") and (any(rx.search(own) for _, rx in cv._DEGREES) or re.search(r"\b(?:degree|graduate|bachelor|post[\s-]?graduate)\b", own, re.I)):
        out["qualification"] = own
        out["qualification_from_words"] = True
    known = {m.group(1).upper().replace(" ", "") for c in [*(role.get("certifications") or []), str(role.get("qualification") or "")] for m in C._CERT_NAMED.finditer(str(c))}
    if more := {m.group(1).upper().replace(" ", "") for m in C._CERT_NAMED.finditer(own)} - known:
        out["certifications"] = [*(role.get("certifications") or []), *sorted(more)]
    return out


def _marks_named(crit: dict[str, Any]) -> set[float]:
    """The numbers of marks a scored row names in its marks rule."""
    if crit.get("stage") != "scoring":
        return set()
    return {float(x) for x in re.findall(r"\d+(?:\.\d+)?", f"{crit.get('marking') or crit.get('marks') or ''} {crit.get('max_marks') or ''}")}


def _what_is_asked(role: dict[str, Any], asks: dict[str, Any], crit: dict[str, Any]) -> dict[str, Any]:
    """{years, in_role, field, projects, unread} of a role from its fields and from all the words of the row. A number that is not understood leaves the condition unread."""
    name, others = str(role["role"]), _others(role, crit)
    names = [str(c) for c in role.get("certifications") or []] + [m.group(0) for m in C._CERT_NAMED.finditer(f"{crit.get('requirement') or ''} {role.get('qualification') or ''}")]
    known = {*(A.CERTIFICATE if names else ()), *(w.lower() for c in names for w in re.findall(r"\w+", c))}
    if "degrees_asked" in asks:  # the degree has a check of its own; its words are used where they speak of it, and nowhere else
        names += [d for t in (crit.get("requirement"), role.get("qualification")) for d in A.degree_phrases(str(t or ""))]
    said = A.role(str(crit.get("requirement") or ""), name, role.get("count") or 1, role.get("experience_years"), others, names, known, marks=_marks_named(crit))
    out = {"years": said["total"], "in_role": said["in_role"], "field": list(said["field"]), "projects": list(said["projects"]), "unread": list(said["unread"])}
    if role.get("qualification") and not role.get("qualification_from_words"):  # the field of the row can say more than the sentence
        more = A.role(str(role["qualification"]), name, role.get("count") or 1, None, others, names, known)
        out["years"], out["in_role"] = max(out["years"], more["total"]), max(out["in_role"], more["in_role"])
        for key in ("field", "projects", "unread"):
            out[key] += [x for x in more[key] if x not in out[key]]
    if own := " ".join(str(role.get("field_years") or "").split()):
        need = R.years_asked(own, role.get("experience_years"))
        out["field"] = [f for f in out["field"] if not (need is not None and f["need"] <= need and _tokens(f["words"]) <= _tokens(own))]
        if not any(f["need"] >= (need or 0) and _tokens(own) <= _tokens(f["words"]) for f in out["field"]) or need is None:
            out["field"].append({"words": own, "need": need})
    if own := " ".join(str(role.get("projects") or "").split()):
        out["projects"].append({"words": own, "need": R.projects_asked(own)})
    told = _tokens(f"{role.get('field_years') or ''} {role.get('projects') or ''}")  # words that the model is asked about anyway
    out["unread"] = [u for u in out["unread"] if not _tokens(u) <= told | A.NOTHING]
    for key in ("field", "projects"):
        out["unread"] += [f"{f['words']} (the number is not understood)" for f in out[key] if f["need"] is None]
        out[key] = [f for f in out[key] if f["need"] is not None]
    own = any(asks.get(k) for k in ("degrees_asked", "degree_kind", "years", "certificate", "certificate_any", "cert_other")) or any(out[k] for k in ("years", "in_role", "field", "projects"))
    if said["qualified"] and not own:  # 'a qualified DBA': for what, the tender does not say. With requirements of its own the word asks nothing beyond them (coordinator, 24 Dec)
        out["unread"].append(f"qualified {name}")
    out["unread"] = list(dict.fromkeys(out["unread"]))
    out["positions"] = said["positions"]
    return out


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower())) - {"of", "the", "in", "a", "an", "at", "least", "minimum", "years", "year", "experience"}


def _any_of(names: set[str], crit: dict[str, Any]) -> bool:
    """The tender asks one of these certificates and not each of them: only 'or' or '/' stands between two names somewhere, 'and' nowhere, or 'any of' right before the list."""
    text = f"{crit.get('requirement') or ''} . " + " . ".join(str(p.get("qualification") or "") for p in crit.get("personnel") or [] if isinstance(p, dict))
    at = [m for m in C._CERT_NAMED.finditer(text) if m.group(1).upper().replace(" ", "") in names]
    if len({m.group(1).upper().replace(" ", "") for m in at}) < len(names):
        return False
    between = [" ".join(re.sub(r"\b(?:certifi(?:ed|cates?|cations?)|the|an?)\b", " ", text[a.end():b.start()], flags=re.I).split()).lower() for a, b in zip(at, at[1:])]
    if not all(re.fullmatch(r"[\s,/]*(?:or)?[\s,/]*", x) for x in between):
        return False
    return any("/" in x or "or" in x for x in between) or bool(re.search(r"\b(?:any|either|one)(?:\s+one)?(?:\s+of)?(?:\s+the\s+following)?(?:\s+certifi\w+)?\W*$", text[:at[0].start()], re.I))


def _row_key(row: dict[str, Any]) -> tuple:
    return row.get("id"), repr(row.get("personnel")), row.get("requirement"), row.get("evidence_required")


def _plan(ctx: Ctx, crit: dict[str, Any]) -> dict[Any, dict[str, Any]]:
    """Who is proposed for which role, worked out once over all role rows of the tender. A row in another wording (a second version) gets a plan of its own."""
    key = _row_key
    plans = ctx.__dict__.setdefault("_staff_plans", {})
    every = [r for r in getattr(ctx, "staff_rows", []) if named_roles(r)]
    group = every if key(crit) in {key(r) for r in every} else [crit]
    at = tuple(key(r) for r in group)
    if at not in plans:
        slots, apart = [], []  # apart: roles of a row whose tender lets one person hold several; only within one role are people counted once
        for r in group:
            whose(ctx, r)
            shared = C._ROLES_MAY_SHARE.search(f"{r.get('requirement') or ''} {r.get('evidence_required') or ''}")
            for n, (role, asks, ref, stated) in enumerate(_roles(ctx, r)):
                if is_a_team(role):
                    continue
                people = _people(ctx, str(role["role"]), ref)
                found = [assess(ctx, p, str(role["role"]), asks, ref, stated) for p in people[:min(MOST_READ, max(MAX_READ, 2 * _need(role)))]]
                _judged(ctx, r, role, asks, found, ref, stated)
                own = [((key(r), n, k), found) for k in range(_need(role))]
                if shared:
                    apart.append(own)
                else:
                    slots += own
        whose(ctx, crit)
        plans[at] = {k: v for some in [slots, *apart] for k, v in assign(some).items()}
    return {(n, k): a for (row, n, k), a in plans[at].items() if row == key(crit)}


def check_roles(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """The parts of a row of roles: for each role, each condition over the people proposed for it."""
    plan, parts = _plan(ctx, crit), []
    for n, (role, asks, ref, _) in enumerate(_roles(ctx, crit)):
        name, need = str(role["role"]), _need(role)
        if is_a_team(role):
            parts.append(part(f"{name}: for a person to judge", CHECK, UTV, "the tender names no position, degree or years here that a CV could be held against", gaps=[f"{name}: the tender names no position; a person proposes and judges the team"]))
            continue
        people = [plan[(n, k)] for k in range(need) if (n, k) in plan]
        papers = proofs_asked(crit, _certs_of(asks))
        for cond in ["role", *(k for k in ("degree", "years", "in_role", "certificate", *JUDGED) if k in asks or k == "certificate" and "certificate_any" in asks)]:
            ids, says, why, stated, full, possible, who = [], [], [], False, 0, 0, {id(a): _named(a["person"], shown=False) for a in people}
            for a in people:
                got = a["shown"].get(cond)
                if not got:
                    why.append(f"{_label(a['person'])}: {a['open'].get(cond)}")
                    maybe = a.get("possible") if cond == ("role" if "role" in a["open"] else "years") else None
                    for x in (maybe.get("lines") or [maybe]) if maybe else []:  # shown to the person who decides, proves nothing
                        seen = _cite(bag, a["person"], x, f"{_label(a['person'])}: {x['says']} (disputed)", f"{name}: {_NAMES[cond]}")
                        ids += [seen] if seen else []
                        possible += 1
                    continue
                lines = got.get("lines") or [got]
                kept = [i for x in lines if (i := _cite(bag, a["person"], x, f"{_label(a['person'])}: {x['says']}", f"{name}: {_NAMES[cond]}"))]
                if len(kept) < len(lines):  # a line the page does not show carries no count
                    why.append(f"{_label(a['person'])}: a line of the paper could not be confirmed on its page")
                    continue
                who[id(a)]["shown"] = not lines[0]["stated"]
                ids, full, stated = ids + kept, full + 1, stated or lines[0]["stated"]
                says.append(f"{_label(a['person'])}: {lines[0]['says']}")
            loose = cond == "role" and bool(_BY_FIELD.search(name))
            verdict = MEETS if full >= need and not stated and not loose else PARTIAL if full else UTV
            text = f"{full} of {need} shown" + (f", {asks['years']:g} years asked" if cond == "years" else "") + (f" ({'; '.join(says)})" if says else "")
            gaps = [f"{name}: {_NAMES[cond]} shown for {full} of {need}"] + why[:4] if full < need else []
            if not people:
                gaps.append(f"nobody on the staff register or in the CVs could be matched to the role '{name}'")
            fix = [f"CV and certificates of the proposed {name}"] if full < need else []
            if loose and full:
                gaps.append(f"{name}: described by a field and not by a title; a person decides who belongs to it")
            if stated and full:
                gaps.append(f"{name}: the {_NAMES[cond]} stands in the CV only; the tender's own proof is still to be added" + (f": {'; '.join(papers['other'])}" if papers["other"] else ""))
                fix.append(f"certificate for the {_NAMES[cond]} of the proposed {name}")
            p = part(f"{name}: {_NAMES[cond]}", CHECK, verdict, text, ids, gaps=gaps, fixable=fix)
            p["people"] = list(who.values())
            if cond in JUDGED:
                p["decided_by"] = "llm" if full else p["decided_by"]
                p["possible"] = not full or None
                p["gaps"] = p["gaps"] or ([f"{name}: {_NAMES[cond]} not checked: {asks[cond]['words']}"] if full < need else [])
            if possible:
                p["possible"] = True
                p["needs_review"] = [w for w in why if "possible, not proven" in w]
            if full and any("record" in x for a in people for x in (a["shown"].get(cond) or {}).get("lines") or []):
                p["fixable"] = [*p["fixable"], f"degree certificate of the proposed {name}"]
            if cond == "degree" and any("possible, not proven" in w for w in why):
                p["needs_review"] = [w for w in why if "possible, not proven" in w]
            if ids and full:
                p["needs_review"] = list(dict.fromkeys([STILL_HERE, *(r for a in people for r in a["review"])]))
            parts.append(p)
        tested = {k for k in asks if k in ("degree", "years", "certificate", "certificate_any")}
        open_ = C._untested_part(name, asks, {"certificate" if k == "certificate_any" else k for k in tested})
        checked = [_tokens(str(q["role"])) for r in [crit, *getattr(ctx, "staff_rows", [])] for q in named_roles(r)]  # a position with a row of its own is checked there
        if apart := [p for p in asks.get("positions") or [] if _tokens(p) not in checked]:
            open_ = open_ or part(f"{name}: conditions not checked", CHECK, UTV, "", gaps=[])
            open_["gaps"] = [*open_.get("gaps", []), f"other positions named in this row are not checked: {'; '.join(apart)}"]
        only_words = not open_ and not education.more_asked(role.get("qualification"))
        for words in asks.get("unread") or []:
            open_ = open_ or part(f"{name}: conditions not checked", CHECK, UTV, "", gaps=[])
            open_["gaps"] = [*open_.get("gaps", []), f"{name}: not checked automatically: {words}"]
        if beside := education.more_asked(role.get("qualification")):  # 'from a premier institute', '60 %'
            open_ = open_ or part(f"{name}: conditions not checked", CHECK, UTV, "", gaps=[])
            open_["gaps"] = [*open_.get("gaps", []), f"{name}: '{beside}' in the qualification not checked"]
        first = next(p for p in parts if p["part"] == f"{name}: {_NAMES['role']}")
        # the bidder's own to write or sign: named, no reason against the row (DECISIONS 16; for the signature the coordinator, 24 Dec)
        if papers["own"] or papers["signed"]:
            first["actions"] = [*(f"{C.TO_ENCLOSE}{x}" for x in papers["own"]), *(f"to arrange: CV {x}" for x in papers["signed"])]
            first["needs_review"] = [*(first.get("needs_review") or []), *(f"not seen on the CV on file: {x}" for x in papers["signed"])]
        rule, words = getattr(ctx.pms, "rule", ("", ""))
        if rule == "out" and (left := [p for c in ALSO_OWN for p in _people(ctx, name, ref, c)]):
            first["needs_review"] = [*(first.get("needs_review") or []), f"{name}: {', '.join(_label(p) for p in left[:MAX_UNRECORDED])} not counted: the tender says '{words[:200]}'"]
        if rule == "ask" and any(a["person"].get("company") in ALSO_OWN for a in people):
            first["needs_review"] = [*(first.get("needs_review") or []), _ask_note(ctx)]
        if unrecorded := [assess(ctx, p, name, asks, ref, False) for p in _people(ctx, name, ref, UNRECORDED)[:MAX_UNRECORDED]]:
            shown = "; ".join(f"{_label(a['person'])} (the papers show: {', '.join(_NAMES[k] for k in a['shown']) or 'nothing yet'})" for a in unrecorded)
            first["needs_review"] = [*(first.get("needs_review") or []), f"{name}: employer not recorded, counted only after a person confirms: {shown}"]
        if open_ and only_words:
            open_["open_words"] = list(asks["unread"])  # nothing else keeps this part open: material for asked.py
        if open_:
            parts.append({**open_, "check_type": CHECK, "explanation": open_["explanation"] or "a person compares these with the CV"})
    return parts or [part(str(crit.get("title") or "People"), CHECK, UTV, "no position is named here that a CV could be held against", gaps=["not checked automatically: " + str(crit.get("requirement") or "")[:160]])]


# ---------------------------------------------------------------- marks

def _scale(row: dict[str, Any], tq: list[dict[str, Any]]) -> dict[str, Any]:
    """The row of the marks table this staff row was read from, with all its steps; else the staff row itself."""
    named = next((q for q in tq if row.get("scored_by") and q.get("id") == row["scored_by"]), None)
    if named:
        return {**named, "max_marks": row.get("max_marks") or named.get("max_marks")}
    return {"id": row["id"], "title": row.get("title"), "description": row.get("marking") or row.get("requirement"), "max_marks": row.get("max_marks") or 0, "slabs": row.get("slabs") or []}


def _payroll(ctx: Ctx, parts: list[dict[str, Any]]) -> tuple[int | None, int]:
    """(people the cited payroll paper shows for the date asked, people on the staff register)."""
    return next((p["payroll_shown"] for p in parts if p.get("payroll_shown") is not None), None), dict((c, n) for c, n in ctx.pms.get("staff_stats").get("by_company") or []).get(OWN, 0)


def _role_stands(ctx: Ctx, row: dict[str, Any], role: dict[str, Any], verdict: dict[str, Any], judge: Any) -> tuple[bool, str]:
    """(may this role earn its marks, why not). Where the row is not met as a whole, a role whose every part is proven is judged as a row of its own: its own sentences, the same
    people, every check and the last one."""
    if verdict.get("verdict") == MEETS:
        return True, ""
    alone = {"id": f"{row.get('id')}/{role['role']}", "title": str(role["role"]), "personnel": [role], "_types": [CHECK], "requirement": A.own_text(str(row.get("requirement") or ""), str(role["role"]), _others(role, row)) or str(role["role"])}
    same = {k: a for (n, k), a in _plan(ctx, row).items() if named_roles(row)[n] is role}
    return _stands_alone(ctx, row, alone, judge, same)


def _count_stands(ctx: Ctx, row: dict[str, Any], what: str, judge: Any) -> tuple[bool, str]:
    """The same for a step of a headcount: the number that earns the step is a row of its own."""
    return _stands_alone(ctx, row, {"id": f"{row.get('id')}/step", "title": what, "personnel": [], "_types": ["personnel"], "requirement": f"The bidder must have at least {what}"}, judge)


def _stands_alone(ctx: Ctx, row: dict[str, Any], alone: dict[str, Any], judge: Any, people: dict[int, dict[str, Any]] | None = None) -> tuple[bool, str]:
    """No check, no model, no answer or a doubt: no marks."""
    if judge is None:
        return bool(getattr(ctx.llm, "unguarded", "")), "the last check was not run"
    alone = {**{k: v for k, v in row.items() if k not in ("role_marks", "marking", "max_marks", "marks", "marks_by_steps", "counted", "also", "check_types")}, **alone}
    if people is not None:
        ctx.__dict__.setdefault("_staff_plans", {})[(_row_key(alone),)] = {(_row_key(alone), 0, k): a for k, a in people.items()}
    try:
        got = judge(ctx, alone)
    except Exception as failed:  # noqa: BLE001 - whatever stops the last check, this was not checked
        return False, f"the last check could not be done ({type(failed).__name__}), run this row again"
    if got.get("verdict") == MEETS:
        return True, ""
    trace = got.get("last_word") or {}
    if trace.get("not_confirmed"):
        return False, "the last check does not confirm: " + "; ".join(map(str, trace["not_confirmed"]))
    return False, f"the last check could not be done ({trace['error']}), run this row again" if trace.get("error") else "it is not met when it is judged alone: " + "; ".join(map(str, (got.get("gaps") or [])[:2]))


_MARKS_SAID = re.compile(r"(\d+(?:\.\d+)?)\s*(?:marks?|points?)\b", re.I)


def with_marks(ctx: Ctx, row: dict[str, Any], verdict: dict[str, Any], tq: list[dict[str, Any]], judge: Any = None) -> dict[str, Any]:
    """A scored staff row with its marks, and the one answer they give (DECISIONS 15): all proven Meets, some Partially Meets, none Unable to Verify. The
    marks table is read by ``qualify_tq.scheme``. ``judge(ctx, row)`` is pipeline.evaluate: marks for a part of a row are proven only when that part is met as a row of its own. Full marks are proven only where the row itself came through every check as Meets. Without a printed rule a
    person gives the marks."""
    from ..qualify_tq import scheme as S

    if row.get("stage") != "scoring" or verdict.get("error") or verdict.get("basis") == "deleted_by_corrigendum":
        return verdict
    item, note = _scale(row, tq), ""
    most, own = float(item.get("max_marks") or 0), [p for p in verdict["parts"] if not p.get("report") and not p.get("formality")]
    proven, possible, held = 0.0, 0.0, []
    roles = [p for p in own if p.get("check_type") == CHECK]
    certified = next((p for p in own if "people_shown" in p), None)
    rule = S.read(item) if most else {"kind": "person", "person_reason": "the marks of this row are not printed or were not read"}
    if (teams := named_roles(row)) and all(is_a_team(p) for p in teams):
        rule, note = {"kind": "person"}, "the tender prints no rule that a paper could be held against"
    elif row.get("role_marks") is not None:  # marks printed per role: a role earns its marks when every part of it is proven
        for role, m in zip(row["personnel"], row["role_marks"]):
            mine = [p for p in own if str(p.get("part")).startswith(f"{role['role']}: ")]
            stands, why = _role_stands(ctx, row, role, verdict, judge) if m and mine and all(p["verdict"] == MEETS for p in mine) else (False, "")
            held += [f"{role['role']}: no marks proven, {why}"] if why else []
            if stands:
                proven += m["earns"]
            elif m and any(p["verdict"] in (MEETS, PARTIAL) or p.get("possible") for p in mine):
                possible += m["most"]
        possible = min(possible, most - proven)
        note = "marks per role, as printed" + "".join(f"; {h}" for h in held)
    elif row.get("marks_by_steps") is False and row.get("max_marks") and not named_roles(row) and {float(x) for x in _MARKS_SAID.findall(str(row.get("requirement") or ""))} <= {most}:
        rule = {"kind": "plain"}  # one number of marks for the headcount as it stands, and no step in its own words
        proven, possible = (most, 0.0) if verdict["verdict"] == MEETS else (0.0, most)
    elif role_row(row) and row.get("marks_by_steps"):
        possible, note = most, "the marks rise in steps; a person counts which step the people reach"
    elif role_row(row) and len(row.get("personnel") or []) == 1 and row.get("max_marks") and not any(_BY_FIELD.search(str(p["role"])) for p in row["personnel"]):  # marks of one role
        shown = any(p["verdict"] in (MEETS, PARTIAL) or p.get("possible") for p in roles)
        proven, possible = (most, 0.0) if verdict["verdict"] == MEETS else (0.0, most if shown else 0.0)
    elif rule["kind"] == "person" or named_roles(row):
        note = rule.get("person_reason") or "the tender prints no rule that turns these people into marks"
    elif certified:
        proven = S.marks_range(rule, certified["people_shown"])[0]
        note = f"{certified['people_shown']} people with the certificate itself"
    else:
        paid, listed = _payroll(ctx, own)
        kind, known = kind_asked(row), next((p["qualified_shown"] for p in own if "qualified_shown" in p), 0)
        reached, hoped = (S.marks_range(rule, n)[0] if n else 0.0 for n in (paid, listed))
        elsewhere = any(p.get("place") for p in own)  # the total is no count of the people at the place asked
        proven = 0.0 if paid is None or elsewhere else reached if not kind else S.marks_range(rule, known)[0] if known else 0.0
        possible = max(reached, hoped) - proven
        note = f"{paid if paid is not None else 'no'} people on the payroll paper for the date asked, {listed} on the staff register" + \
            (f"; the payroll paper does not say who is '{kind}', shown for {known} by their own papers" if kind else "")
    if 0 < proven < most and row.get("role_marks") is None:  # a step below the full marks: the row's own check says nothing of it
        step = f"{certified['people_shown']} staff with {' or '.join(sorted(certified_asks(row)[0]['names']))}" if certified else f"{known if kind else paid} {kind or 'employees'} on its payroll"
        stands, why = _count_stands(ctx, row, step, judge)
        if not stands:
            proven, possible, held = 0.0, min(most, proven + possible), [*held, f"no marks proven for the step reached, {why}"]
            note += f"; {held[-1]}"
    if proven >= most > 0 and verdict["verdict"] != MEETS:  # a check held the row back: full marks are not proven past it
        proven, possible = 0.0, most
    person = most - proven - possible if rule["kind"] == "person" and not proven and not possible else 0.0
    answer = MEETS if most and proven >= most else PARTIAL if proven > 0 else UTV  # DECISIONS 15 for every scored row; 21.4 gives Partially Meets to pass/fail rows only
    line = f"Marks: {proven:g} of {most:g} proven, {possible:g} more possible" + (f", {person:g} given by a person" if person else "") + (f" ({note})" if note else "") + "."
    if held:
        verdict = {**verdict, "review_reasons": [*(verdict.get("review_reasons") or []), *held], "needs_review": True}
    return {**verdict, "verdict": answer, "evidence_verdict": verdict["verdict"], "max_marks": most, "proven_marks": round(proven, 2), "possible_marks": round(possible, 2),
            "needs_person_marks": round(person, 2), "explanation": f"{line}\n{verdict.get('explanation') or ''}"}
