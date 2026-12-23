"""One sentence, several conditions: a row reads Meets only when each of them is met.

'The bidder should have an average annual turnover of Rs. 25 crore and a positive net worth': every check reads the one thing it knows,
the rest of the sentence was lost without a word. So a row that would read Meets is taken apart first, in its own words
(``qualify_tq.asked.checklist``: every word stands in some phrase or is named as filler, checked by code):

1. phrases that belong together (a thing and what narrows it) form a single condition: the row's text with the words of the other
   conditions cut out, so the lead-in and the subject stay;
2. WHO must show it: the bidder, or another party (OEM, sub-contractor, consortium member). The bidder's papers count for another party
   only when the bidder is that party for the product offered;
3. each condition goes through the existing checks as a row of its own. What no check reads is not checked;
4. inside a condition every narrowing phrase must have been read ('listed', 'in Bihar', 'for the last three years'): read_test.py. What
   the papers settle in other words the judge model says once, with words of the findings that code looks up.

A condition that was not checked makes the row Unable to Verify: its first line names those words and what is proven. A condition that was
looked at and is not shown makes it Partially Meets. The safeguard fails closed: without a model, without a complete list of the phrases,
after an error or a timeout the row is Unable to Verify too. An error may cost a Meets, never give one.
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable

from . import checks
from . import patterns as P
from . import read_test as RT
from ..qualify_tq.asked import checklist
from .context import Ctx, EvidenceBag, part
from .kinds import OF_CHECK, of_words
from .pms_client import PMSError
from .policy import DNM, MEETS, PARTIAL, UTV, combine

PAST_WORK = ("similar_experience", "compliance_experience")
ENCLOSED = "the bidder writes or encloses this himself"
# which check reads a condition that stands alone, by the words of its own phrases; the first that fits
_TYPES = (
    ("solvency", r"\bsolvency\b"), ("net_worth", r"net[\s-]*worth"), ("turnover", r"turn\s*-?over|\brevenues?\b"),
    ("profit", r"\bprofit|\bloss(?:es)?\b|\bPAT\b"), ("certification", r"\bISO\b|\bCMMI\b|certifi(?:ed|cates?|cations?)\b|accredit"),
    ("personnel", r"\bemployees?\b|\bstaff\b|\bpersonnel\b|manpower|\bengineers?\b|\bprofessionals?\b|\bdevelopers?\b|\bexperts?\b|on\s+(?:its|their|the)\s+(?:pay)?rolls?"),
    ("tax_registration", r"\bGST(?:IN)?\b|\bPAN\b|\bEPFO?\b|\bESIC?\b|income\s*-?\s*tax|\bITRs?\b|professional\s+tax"),
    ("similar_experience", r"\b(?:projects?|works?\s+orders?|purchase\s+orders?|contracts?|assignments?)\b|\bexperience\b|\b(?:implemented|executed)\b"),
    ("local_presence", r"\boffices?\b|\bpresence\b|\bbranch(?:es)?\b"),
    ("years_in_business", r"\b(?:existence|operations?|operating|operational|in\s+business|establish\w*|incorporated)\b[^.;]{0,60}\byears?\b|\byears?\b[^.;]{0,40}\b(?:existence|operation)"),
    ("legal_entity", r"\bcompan(?:y|ies)\b|\bfirm\b|partnership|proprietor|\bLLP\b|\bincorporated\b|legal\s+entity|companies\s+act"))


LONG = 1500  # above this the list of a whole row is refused every second time (measured by the technical worker)
PIECE = 700


def _clauses(text: str) -> list[str]:
    """A text split by code alone: its sentences, those at ';' and ', ' and before 'and'."""
    out = []
    for s in checks.condition_sentences(text):
        out += [x.strip(" ,;.:") for x in re.split(r";|,(?=\s)|\s+(?=and\s)", s)]
    return [re.sub(r"^and\s+", "", x, flags=re.I) for x in out if RT._content(x)]


def _pieces(text: str) -> list[str]:
    """A long row in pieces for one list each: whole sentences while they fit, a longer sentence at its semicolons."""
    out: list[str] = []
    for s in checks.condition_sentences(text):
        for x in ([s] if len(s) <= PIECE else [y.strip() for y in re.split(r"(?<=;)\s+", s) if y.strip()]):
            if out and len(out[-1]) + len(x) < PIECE:
                out[-1] = f"{out[-1]} {x}"
            else:
                out.append(x)
    return out


def _only_declared(sentence: str) -> bool:
    """A sentence that only asks for a declaration: nothing a check or a paper could show."""
    return bool(checks._DECLARATION.search(sentence)) and not any(re.search(rx, sentence, re.I) for t, rx in _TYPES if t not in ("legal_entity", "similar_experience")) and not re.search(r"\d{2,}", sentence)


def take_apart(ctx: Ctx, row: str, section: Any = None) -> dict[str, Any]:
    """The list of a row's phrases and how it was made. path 'list': one list of the whole row; 'pieces': a long row split by code first, one
    list for each piece; 'code': the list was refused, the clauses of the code are the phrases. ``unlisted``: pieces nobody could list."""
    if len(row) <= LONG:
        got = checklist(ctx.llm, "", row, section=section)
        if got.get("ok") or not got.get("asked"):  # no answer at all is no reason to go on without the model
            return {**got, "path": "list", "unlisted": [], "declared": []}
        return {"ok": True, "problems": got["problems"], "path": "code", "unlisted": [], "declared": [],
                "asked": [{"n": n, "words": w, "kind": "unclear", "scope": "bidder", "of": None, "either": None} for n, w in enumerate(_clauses(row), 1)]}
    declared = [s for s in checks.condition_sentences(row) if _only_declared(s)]
    asked: list[dict[str, Any]] = []
    unanswered: list[str] = []
    unlisted, letters = [], iter("abcdefghijklmnopqrstuvwxyz")
    for piece in _pieces(" ".join(s for s in checks.condition_sentences(row) if s not in declared)):
        got = checklist(ctx.llm, "", piece, section=section)
        if not got.get("ok"):
            (unanswered if got.get("problems") == ["no answer"] else unlisted).append(piece)
            continue
        base, own = max([a["n"] for a in asked], default=0), {}
        for a in got["asked"]:
            mark = a.get("either")
            if mark and mark[0] not in own:
                own[mark[0]] = next(letters, None)
            asked.append({**a, "n": a["n"] + base, "of": a["of"] + base if a.get("of") else None, "either": own[mark[0]] + mark[1:] if mark and own[mark[0]] else None})
    problems = [] if asked else ["no piece of the row could be listed"] if unlisted else ["no answer"]
    return {"ok": bool(asked), "problems": problems, "path": "pieces", "asked": asked, "unlisted": unlisted, "unanswered": unanswered, "declared": declared}


def _spans(text: str, words: str) -> list[tuple[int, int]]:
    rx = r"\s+".join(re.escape(w) for w in words.split())
    return [m.span() for m in re.finditer(rf"(?<!\w){rx}(?!\w)", text, re.I)] if rx else []


def _sentence_of(text: str, at: int) -> str:
    out, start = "", 0
    for s in checks.condition_sentences(text):
        k = text.find(s, start)
        if k < 0 or k > at:
            break
        out, start = s, k + 1
    return out or text


_BOTH = re.compile(r"\bwhich\s*ever\s+is\s+(?:the\s+)?(?:higher|highest|more|greater|later|latest|stricter)\b", re.I)


class Condition:
    """The phrases of one condition and its own text."""

    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []
        self.text, self.who, self.sentence = "", "", ""
        self.types: list[str] = []

    @property
    def words(self) -> str:
        return " ".join(e["words"] for e in self.entries)


def conditions(row: str, asked: list[dict[str, Any]]) -> list[Condition]:
    """The single conditions of a row. An entry that narrows another belongs to it; the branches of a choice ('A or B') stay together,
    their checks read the choice; a bare state, period or limit without an owner belongs to its neighbour in the sentence."""
    entries = [dict(a) for a in asked if RT._content(a["words"]) and _spans(row, a["words"])]  # the row's title is the app's own wording, not the tender's
    used: list[tuple[int, int]] = []
    for e in entries:
        free = [s for s in _spans(row, e["words"]) if not any(a < s[1] and s[0] < b for a, b in used)]
        e["at"] = free[0] if free else None
        if e["at"]:
            used.append(e["at"])
    here = [e for e in entries if e["at"]]
    by_n = {e["n"]: e for e in entries}

    def is_thing(e: dict[str, Any]) -> bool:  # it can stand alone: it names what a check reads, or a work, standard or demand of its own
        return any(re.search(rx, e["words"], re.I) for _, rx in _TYPES) and e["kind"] != "period" or e["kind"] in ("work", "standard", "bidder")

    def owner(e: dict[str, Any]) -> dict[str, Any] | None:
        seen = set()
        while e.get("of") in by_n and e["n"] not in seen:
            seen.add(e["n"])
            e = by_n[e["of"]]
        return e if e["n"] not in seen or not seen else None  # it points at itself, or in a circle
    root, weak = {}, []
    for e in entries:
        top = owner(e)
        root[e["n"]] = top["n"] if top else e["n"]
        if e["at"] and (not top or not is_thing(top)) and not is_thing(e):  # the list names no usable owner: the nearest thing in the sentence
            weak.append(e)
    for e in weak:
        near = [x for x in here if x is not e and x not in weak and is_thing(by_n[root[x["n"]]]) and _sentence_of(row, x["at"][0]) == _sentence_of(row, e["at"][0])]
        if near:
            root[e["n"]] = root[min(near, key=lambda x: min(abs(x["at"][0] - e["at"][1]), abs(e["at"][0] - x["at"][1])))["n"]]
    for w in (e for e in here if _BOTH.search(e["words"])):  # 'Rs. 50 crore or twice the bid value, whichever is higher' offers no choice: both are asked
        for e in here:
            if _sentence_of(row, e["at"][0]) == _sentence_of(row, w["at"][0]):
                e["either"] = None
    inside = None
    for e in sorted(here, key=lambda e: e["at"]):  # 'or a joint venture (subject to clause 9)': the bracket belongs to the branch right before it
        if inside and not e.get("either") and e["words"].startswith("(") and not row[inside["at"][1]:e["at"][0]].strip():
            e["either"] = inside["either"]
        inside = e if e.get("either") else None
    for letter in {e["either"][0] for e in entries if e.get("either")}:
        same = [root[e["n"]] for e in entries if e.get("either") and e["either"][0] == letter]
        for n, r in list(root.items()):
            if r in same:
                root[n] = same[0]
    out: dict[int, Condition] = {}
    for e in sorted(entries, key=lambda e: e["at"] or (0, 0)):
        out.setdefault(root[e["n"]], Condition()).entries.append(e)
    for c in out.values():
        dated = any(e["kind"] == "period" for e in c.entries)  # a condition without a period of its own keeps the one its sentence states
        others = [e["at"] for d in out.values() if d is not c for e in d.entries if e["at"] and (dated or e["kind"] != "period")]
        text, end = "", 0
        for a, b in sorted(others):
            text, end = text + row[end:a] + " ", max(end, b)
        c.text = re.sub(r"\s+([.,;:)])", r"\1", " ".join((text + row[end:]).split()))
        first = next((e["at"][0] for e in c.entries if e["at"]), 0)
        c.sentence = _clause_of(_sentence_of(row, first), row, first)
        c.types = [t for t, rx in _TYPES if re.search(rx, c.words, re.I)][:1]
    return list(out.values())


# ---------------------------------------------------------------- who must show it

_PARTY = (r"OEMs?|original\s+equipment\s+manufacturers?|manufacturers?|makers?|principals?|sub-?\s?contractors?|sub-?\s?vendors?|(?:all\s+|each\s+|every\s+|the\s+other\s+|any\s+)?"
          r"(?:consortium|JV|joint\s+venture)\s+(?:partners?|members?)|(?:each|every|all|the\s+other)\s+(?:partners?|members?)(?:\s+of\s+(?:the\s+)?(?:consortium|JV|joint\s+venture))?|"
          r"cloud\s+service\s+providers?|CSPs?|hosting\s+(?:service\s+)?providers?|data\s*cent(?:re|er)\s+(?:service\s+)?providers?")
_PARTY_SUBJECT = re.compile(rf"^\W*(?:\(?\w{{1,3}}[.)]\s*)?(?:(?:the|an?|their|its|bidder(?:'?s)?|bidders'|tenderer'?s|any|every|each)\s+)*(?:proposed\s+|offered\s+|respective\s+|quoted\s+)?(?P<who>{_PARTY})(?P<of>[^.;]{{0,70}}?)\s+"
                            r"(?:should|must|shall|has|have|is|are|needs?|will)\b", re.I)
_BIDDER_TOO = re.compile(r"\b(?:bidders?|tenderers?|applicants?|SI|system\s+integrators?)\s*(?:/|\bor\b|\band\s*/\s*or\b)|(?:/|\bor\b|\band\s*/\s*or\b)\s*(?:the\s+)?(?:bidders?|tenderers?|applicants?)\b", re.I)
_HARDWARE = re.compile(r"\b(?:servers?|storage|UPS|switch(?:es)?|routers?|firewalls?|desktops?|laptops?|printers?|scanners?|cameras?|hardware|network(?:ing)?\s+equipment|racks?|batter(?:y|ies)|"
                       r"generators?|cables?|devices?|machines?|terminals?)\b", re.I)


# 'the bidder should have ..., and the OEM must hold ...': a new subject begins inside the sentence
_NEW_SUBJECT = re.compile(rf"(?:[,;:]\s*(?:and\s+|while\s+|but\s+)?|\b(?:and|while|whereas|but|as\s+well\s+as)\s+)(?=(?:(?:the|its|their|an?|each|every|all|bidder(?:'?s)?|proposed|offered|respective)\s+)*"
                          rf"(?:{_PARTY}|bidders?|tenderers?|applicants?|agency|firm|company)\b[^.;,]{{0,70}}?\s(?:should|must|shall|has|have|is|are|needs?|will)\b)", re.I)


def _clause_of(sentence: str, row: str, at: int) -> str:
    """The part of a sentence with the subject that a phrase at ``at`` of the row belongs to."""
    start = max(0, row.rfind(sentence, 0, at + 1))
    cuts = [0, *[m.end() for m in _NEW_SUBJECT.finditer(sentence)], len(sentence)]
    return next((sentence[a:b].strip() for a, b in zip(cuts, cuts[1:]) if start + a <= at < start + b), sentence)


def other_party(sentence: str) -> str | None:
    """The party a sentence binds when it is not the bidder; None when the bidder is named beside it as one who may show it."""
    m = _PARTY_SUBJECT.match(sentence or "")
    if not m or _BIDDER_TOO.search((sentence or "")[:m.end()]):
        return None
    return " ".join(m.group("who").split())


def bidder_is_maker(ctx: Ctx, sentence: str) -> str | None:
    """The bidder is itself the OEM of the product this tender buys: its own registration names that product. Never for hardware."""
    if _HARDWARE.search(sentence or ""):
        return None
    if "maker" not in ctx.identity:
        ctx.identity["maker"] = None
        try:
            bag = EvidenceBag("maker")
            got = checks.check_product_ownership(ctx, {"id": "maker", "requirement": "Only the Original Software Developer shall bid"}, bag)
            if got and all(p["verdict"] == MEETS for p in got):
                ctx.identity["maker"] = got[0]["explanation"]
        except PMSError:
            pass
    return ctx.identity["maker"]


# ---------------------------------------------------------------- what the papers show of the company itself

def standing_facts(ctx: Ctx) -> list[str]:
    """Facts of the bidder that hold for every row, read from its own papers: they settle phrases like 'in operation' or 'in India'."""
    if "standing" in ctx.identity:
        return ctx.identity["standing"]
    out = ["in this bid (not in past projects) the bidder bids alone, as one company: it is its own lead member, without consortium partner"]
    try:
        inc, name = ctx.identity.get("incorporated"), ctx.identity.get("legal_name")
        if inc:
            out.append(f"{name or 'the bidder'} is a company incorporated in India on {inc.isoformat()}")
        if re.match(r"[UL]\d{5}", str(ctx.identity.get("cin") or "")):
            out.append("the company is " + ("listed on a stock exchange" if ctx.identity["cin"][0] == "L" else "not listed on any stock exchange (unlisted)") + f": CIN {ctx.identity['cin']}")
        years = sorted({fy for d in ctx.company_docs_of("Financial Statement") for fy in re.findall(r"20\d\d\s*-\s*(?:20)?\d\d", f"{d.get('file_name')} {d.get('title') or ''}")})
        if years:
            out.append(f"the company is in operation: annual accounts on file for {years[0]} to {years[-1]}")
        addr = checks.registered_address(ctx)
        if addr:
            out.append(f"registered office in India: {' '.join(addr[3].split())[:160]}")
        gst = checks._gst_cert(ctx)
        if gst:
            out.append(f"registered for GST in {gst[3].get('state') or P.STATE_CODES.get(gst[3]['gstin'][:2])}, GSTIN {gst[3]['gstin']}")
    except PMSError:
        pass
    ctx.identity["standing"] = out
    return out


# ---------------------------------------------------------------- deciding

def safeguard(ctx: Ctx, crit: dict[str, Any], verdict: dict[str, Any], judge: Callable[[Ctx, dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """``verdict`` when every single condition of the row is met; whatever keeps this from being checked takes the Meets away."""
    if verdict.get("verdict") != MEETS:
        return verdict
    if not getattr(ctx.llm, "enabled", False):
        return _hold(verdict, [], [], None, undone=["whether every condition of the row is covered (no model available)"])
    try:
        started = time.monotonic()
        listed = take_apart(ctx, str(crit.get("requirement") or "").replace("\u2019", "'"), crit.get("id"))
        got = hold(ctx, {**crit, "_types": verdict.get("check_types") or []}, verdict, listed, judge)
        return {**got, "read_test": {**(got.get("read_test") or {}), "path": listed.get("path"), "seconds": round(time.monotonic() - started, 1)}}
    except Exception as error:  # noqa: BLE001 - whatever stops the safeguard, the Meets was not checked
        return _hold(verdict, [], [], {"asked": [], "problems": [str(error)[:200]]}, undone=[f"whether every condition of the row is covered (the check stopped: {type(error).__name__})"])


def _hold(verdict: dict[str, Any], left: list[str], more: list[dict[str, Any]], listed: Any, stands_in: dict[str, str] | None = None,
          undone: list[str] | None = None, confirmed: bool | None = None,
          whys: dict[str, str] | None = None) -> dict[str, Any]:
    """The row with the conditions that are not met or were not checked: its own parts stay, the first line names the words. ``left``: words
    nobody checked, for a person to read. ``undone``: the check could not be done, a technical fault; the row should be run again.
    ``confirmed`` False: the second check (stand.py) could not confirm ``left``, for the reasons in ``whys``. Mostly it could not read or place
    something: that is never said as missing or not met."""
    said_as, name, told = ("Not confirmed by the second check", "Not confirmed by the second check", "the second check of the cited papers could not confirm this") if confirmed is False else \
        ("Not checked", "Asked, but not checked", "no check reads this and the papers do not settle it")
    parts, first, gaps = list(verdict.get("parts") or []), [], []
    for p in more:
        parts.append(p)
        gaps += p.get("gaps") or []
    known = [OF_CHECK[t] for t in verdict.get("check_types") or [] if t in OF_CHECK]
    if undone:
        said = "; ".join(f"'{w}'" for w in undone)
        p = part("Check not done", "other", UTV, f"technical: the question about this got no answer, run the row again: {said}", decided_by="none", gaps=[f"check not done: {w}" for w in undone])
        p.update(needs_review=[f"check not done, run again: {said}"], unchecked_condition=said, kind=of_words(undone[0]) or (stands_in or {}).get(undone[0]) or (known[0] if known else "other"))
        parts.append(p)
        gaps += p["gaps"]
        first.append(f"The check could not be done (no answer), run this row again: {said}")
    if left:
        by_kind: dict[str, list[str]] = {}
        for w in left:  # of the kind its own words ask for, else of the condition it stands in
            by_kind.setdefault(of_words(w) or (stands_in or {}).get(w) or (known[0] if known else "other"), []).append(w)
        for kind, words in by_kind.items():
            said = "; ".join(f"'{w}'" for w in words)
            reasons = "; ".join(f"'{w[:80]}': {whys[w]}" for w in words if whys and whys.get(w))
            p = part(name, "other", UTV, f"{told}: {said}" + (f". Reason: {reasons}" if reasons else ""), decided_by="rule", gaps=[f"{said_as.lower()}: {w}" for w in words])
            p.update(needs_review=[f"{said_as.lower()}: {said}"], unchecked_condition=said, kind=kind)
            parts.append(p)
            gaps += p["gaps"]
        first.append(f"{said_as}: " + "; ".join(f"'{w}'" for w in left))
    first += [f"Not checked: '{p['asked_words']}' is asked of the {p['asked_of']}, whose own papers are needed" if p.get("asked_of") else f"Not shown: '{p['asked_words']}' ({p['verdict']})"
              for p in more if p["verdict"] != MEETS and p.get("asked_words")]
    looked = [p for p in parts if not p.get("formality") and not p.get("report") and p.get("unchecked_condition") is None and not p.get("asked_of")]
    whole = combine(looked)  # Partially Meets: this is proven and that was looked for and is not shown
    whole = whole if whole != MEETS else UTV
    unread = RT._content(" ".join([*left, *[str(p.get("asked_words")) for p in more if p.get("asked_of")]]))
    # a part's name may repeat the words nobody read: then its reason says what is proven
    proven = list(dict.fromkeys(str(p.get("explanation") if RT._content(p.get("part")) & unread else p.get("part")) for p in looked if p["verdict"] == MEETS))
    line = ". ".join(first + (["Proven: " + "; ".join(x[:80] for x in proven[:4])] if proven else []))
    return {**verdict, "verdict": whole, "parts": parts, "gaps": [*(verdict.get("gaps") or []), *gaps], "not_checked": [] if confirmed is False else left, "not_confirmed": left if confirmed is False else [], "not_done": list(undone or []), "needs_review": True, "confidence": "low" if whole == UTV else "medium",
            "review_reasons": [*first, *(verdict.get("review_reasons") or [])], "explanation": f"{line}.\n{verdict.get('explanation') or ''}", "read_test": listed}


def could_not_run(ctx: Ctx, verdict: dict[str, Any]) -> dict[str, Any]:
    """A check that did not run is said on the row and never leaves a plain Meets: the bid date is not known, or a cited paper could not be
    looked at for unfilled fields."""
    if verdict.get("verdict") != MEETS:
        return verdict
    open_, undone = [], []
    if ctx.bid_date is None and any("bid date not read" in x for x in verdict.get("review_reasons") or []):
        open_.append("whether it holds on the bid date, which is not known")
    cited = {i for p in verdict.get("parts") or [] for i in p.get("evidence_ids") or []}
    unseen = sorted({str(e.get("file_name")) for e in verdict.get("evidence") or [] if e["id"] in cited and (e.get("template") or {}).get("level") == "unknown"})
    if unseen:
        undone.append(f"whether {', '.join(unseen[:3])} is a filled-in paper")
    return _hold(verdict, open_, [], None, undone=undone) if open_ or undone else verdict


def hold(ctx: Ctx, crit: dict[str, Any], verdict: dict[str, Any], listed: dict[str, Any], judge: Callable[[Ctx, dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """``verdict`` of a row that would read Meets, kept only when every single condition is met and every phrase was read."""
    if verdict.get("verdict") != MEETS or verdict.get("basis") == "declaration":
        return verdict
    row = str(crit.get("requirement") or "").replace("\u2019", "'")
    crit = {**crit, "requirement": row}
    if not listed.get("ok"):
        problems = listed.get("problems") or ["no answer"]
        why, silent = "the condition could not be taken apart: " + "; ".join(problems)[:160], problems == ["no answer"]
        return _hold(verdict, [] if silent else [why], [], {"asked": [], "problems": listed.get("problems")}, undone=["whether every condition of the row is covered"] if silent else None)
    parts, more, open_ = conditions(row, listed["asked"]), [], []
    own_types = [t for t in verdict.get("check_types") or []]
    said = RT.findings(verdict)
    if own_types and set(own_types) <= set(PAST_WORK):  # code never takes a condition of the work apart from the judge's reading of it
        parts = [c for c in parts if c.types and c.types[0] not in PAST_WORK] + _merged([c for c in parts if not c.types or c.types[0] in PAST_WORK])
    forms = [c for c in parts if c.types == ["legal_entity"] and not other_party(c.sentence)]
    if len(forms) > 1:  # the bidder has one legal form: the forms a row lists are a choice, never several conditions
        parts = [c for c in parts if c not in forms] + _merged(forms)
    first_of: dict[str, Condition] = {}
    searched: list[tuple[Condition, dict[str, Any]]] = []
    for c in parts:
        key = c.types[0] if c.types else ""
        c_types = [key] if key else []
        party = other_party(c.sentence)
        if party:
            maker = bidder_is_maker(ctx, c.sentence) if re.match(r"OEM|original|manufacturer|maker|principal", party, re.I) else None
            if not maker:
                p = part(f"To be shown by the {party}", "other", UTV, f"asked of the {party}, not of the bidder: the bidder's own papers do not show it", decided_by="rule",
                         gaps=[f"the {party}'s own papers"], fixable=[f"the {party}'s certificate or document"])
                p.update(asked_words=c.words[:160], asked_of=party, kind=OF_CHECK[key] if key else of_words(c.words) or "other", needs_review=[f"asked of the {party}: its own papers are needed for '{c.words[:120]}'"])
                more.append(p)
                continue
            said.append(f"the bidder is itself the {party} of the product offered: {maker}")
        alone = key and key not in first_of and (key in own_types or not own_types)
        if key and not alone and key not in PAST_WORK or key in PAST_WORK and not set(own_types) & set(PAST_WORK):
            alone = not _unread(ctx, {**crit, "_types": own_types}, c, judge)  # another check of the row reads all of it ('15 years experience')
            for e in c.entries:
                if not alone:
                    e.pop("how", None)
        if alone or not key or len(parts) == 1:  # the row's own checks decided it
            first_of.setdefault(key, c)
            open_ += _unread(ctx, {**crit, "_types": own_types}, c, judge)
            continue
        sub = {**{k: v for k, v in crit.items() if k not in ("numeric_rule", "certifications", "personnel", "parts", "clause_text")}, "requirement": c.text, "title": "", "category": ""}
        got = judge(ctx, {**sub, "_only": c_types} if key not in PAST_WORK else {**sub, "_only": c_types, "_past": True})
        if got["verdict"] == MEETS:
            said += RT.findings(got)
            open_ += _unread(ctx, {**sub, "_types": c_types}, c, judge)
        elif got["verdict"] == UTV:  # nothing found for it: the other findings may settle it, else it was not checked
            open_ += [e for e in c.entries if not e.get("how")]
            if gap := _looked_for(got):
                searched.append((c, gap))
        else:
            worst = next((p for v in (DNM, UTV, PARTIAL) for p in got["parts"] if p["verdict"] == v and not p.get("formality")), got["parts"][0])
            worst = worst if worst["verdict"] != MEETS else {**worst, "verdict": got["verdict"]}
            p = {**worst, "asked_words": c.words[:160], "part": f"{worst['part']}"}
            verdict = {**verdict, "evidence": [*(verdict.get("evidence") or []), *(got.get("evidence") or [])]}
            more.append(p)
    left, undone = _settle(ctx, crit, parts, open_, said)
    undone += [f"{' '.join(p.split())[:160]} (this part of the row)" for p in listed.get("unanswered") or []]
    left += [f"{' '.join(p.split())[:160]} (this part of the row could not be taken apart)" for p in listed.get("unlisted") or []]
    for c, gap in searched:  # a check looked for it and found none, and nothing else settles it: not shown, which is more than not checked
        words = [e["words"] for e in c.entries if e["words"] in left]
        if words:
            left = [w for w in left if w not in words]
            more.append({**gap, "asked_words": "; ".join(words)[:160]})
    if listed.get("path") == "code":
        verdict = {**verdict, "review_reasons": [*(verdict.get("review_reasons") or []), "the row was taken apart by code alone: its list of conditions was refused"]}
    if listed.get("declared"):
        verdict = {**verdict, "review_reasons": [*(verdict.get("review_reasons") or []), *(f"the bidder declares this itself: '{' '.join(s.split())[:200]}'" for s in listed["declared"])]}
    listed_already = [RT._content(a[len(checks.TO_ENCLOSE):]) for a in verdict.get("actions") or [] if str(a).startswith(checks.TO_ENCLOSE)]
    enclose = list(dict.fromkeys(f"{checks.TO_ENCLOSE}{e['words']}" for c in parts for e in c.entries if e.get("how") == ENCLOSED
                                 and not any(RT._content(e["words"]) <= known for known in listed_already)))
    if enclose:
        verdict = {**verdict, "actions": list(dict.fromkeys([*(verdict.get("actions") or []), *enclose]))}
    record = {"asked": [{k: v for k, v in e.items() if k != "at"} for c in parts for e in c.entries], "problems": []}
    if not left and not more and not undone:
        return {**verdict, "read_test": record}
    stands_in = {w: OF_CHECK[c.types[0]] for w in left + undone for c in parts if c.types and any(e["words"] == w or w.startswith(f"{e.get('words')} (of ") or f"(of '{e['words'][:80]}')" in w for e in c.entries)}
    return _hold(verdict, left, more, record, stands_in, undone)


def _looked_for(got: dict[str, Any]) -> dict[str, Any] | None:
    """The part of a check that searched the papers and found nothing: it names what is missing (its gaps). A check that could not read the
    condition, or did not get its papers, names none: then None, and the condition stays not checked."""
    parts = [p for p in got.get("parts") or [] if not p.get("formality") or p.get("unchecked_condition")]
    open_ = [p for p in parts if p["verdict"] != MEETS]
    sure = [p for p in open_ if p.get("gaps") and p.get("decided_by") != "none" and not p.get("unchecked_condition") and "PMS read failed" not in p["gaps"]]
    return open_[0] if open_ and len(sure) == len(open_) else None


def _merged(group: list[Condition]) -> list[Condition]:
    if len(group) < 2:
        return group
    whole = Condition()
    for c in group:
        whole.entries += c.entries
    whole.sentence, whole.types, whole.text = group[0].sentence, group[0].types if group[0].types == ["legal_entity"] else [PAST_WORK[0]], group[0].text
    return [whole]


# 'must belong to any one of the below categories': the categories themselves are phrases of their own
_LEAD = re.compile(r"\W*(?:(?:must|should|shall)\s+)?(?:(?:belong|fall|be)\s+(?:to|in|into|under|within|from)?\s*)?(?:any\s+)?(?:one|either)?\s*(?:of\s+)?the\s+(?:below|following|above)(?:[\s-]+(?:mentioned|given|listed|stated))?\s+"
                   r"(?:categor(?:y|ies)|types?|forms?|criteria|conditions?)\W*", re.I)
# papers the bidder writes or encloses himself (DECISIONS 16); never one that a bank, auditor, registrar, client or certifier issues
_SELF_WRITTEN = re.compile(r"\W*(?:(?:a|an|the|its|their|submit|enclose|attach|provide|furnish|duly|signed|stamped|filled(?:[\s-]*in|[\s-]*up)?|and|with|copy\s+of)\s+)*"
                           r"(?:(?:company|organi[sz]ation(?:al)?|firm|bidder(?:'s)?|corporate)\s+profile|bank\s+(?:account\s+)?details|cover(?:ing)?\s+letter|"
                           r"(?:tender|bid|application|prescribed)\s+(?:form|format)|undertaking|self[\s-]*(?:declaration|undertaking))"
                           r"(?:\s+(?:on|in|of|as\s+per|with|the|its|their|bidder(?:'s)?|company(?:'s)?|firm(?:'s)?|letter\s*-?\s*head|prescribed|format|annexure|form|seal|signature|and|[A-Z]|\d{1,2}))*\W*", re.I)
_AUTHORITY = re.compile(r"\W*(?:duly\s+)?(?:issued|granted|given)\s+by\s+(?:the\s+)?(?:competent|appropriate|concerned|relevant)\s+(?:statutory\s+|government\s+)?authorit(?:y|ies)\W*", re.I)
# 'as on the date of bid submission', 'valid as on the last date of the tender': the bid date, which every check uses
_BID_DAY = re.compile(r"\W*(?:valid\s+)?(?:as\s+(?:on|of|at)|on)\s+(?:the\s+)?(?:last\s+|due\s+|closing\s+)?(?:(?:date|day|time)\s+(?:and\s+time\s+)?(?:of|for)\s+(?:the\s+)?)?(?:\w+\s+){0,4}?"
                      r"(?:bid(?:ding)?|tender|RFP|NIT|EOI|submission|publication|issue|opening|proposal)(?:\s+(?:of\s+)?(?:this\s+|the\s+)?(?:bids?|tender|RFP|NIT|EOI|submission|proposal|due\s+date|date))*\W*", re.I)


def _spelt_out(phrase: str) -> str:
    """'Original Equipment Manufacturer (OEM)' is one term: its words are not looked at one by one."""
    for m in re.finditer(r"\(\s*([A-Z]{2,6})\s*\)", phrase):
        words = list(re.finditer(r"[A-Za-z]+", phrase[:m.start()]))[-len(m.group(1)):]
        if [w.group(0)[0].upper() for w in words] == list(m.group(1)):
            return phrase[:words[0].start()] + " " + _spelt_out(phrase[m.end():])
    return phrase


def _unread(ctx: Ctx, crit: dict[str, Any], c: Condition, judge: Any) -> list[dict[str, Any]]:
    """The phrases of the condition no rule reads (read_test: the decision stays the same, and says the same, without them)."""
    row = str(crit.get("requirement") or "")
    replays = [r for (cid, _), r in ctx.replays.items() if cid == crit["id"]]
    todo = []
    for e in c.entries:
        if RT._preferred(row, e["words"]):
            e["how"] = "a preference, not a condition"
        elif _LEAD.fullmatch(e["words"]):
            e["how"] = "announces the list that follows"
        elif _SELF_WRITTEN.fullmatch(e["words"]):
            e["how"] = ENCLOSED
        elif _AUTHORITY.fullmatch(e["words"]):
            e["how"] = "names nobody: a registration is always issued so"
        elif _BID_DAY.fullmatch(e["words"]):
            e["how"] = "the day every check looks at"
        else:
            todo.append(e)
    rules = RT.read_by_rules(ctx, crit, judge, [e["words"] for e in todo])
    for e in todo:
        if e["words"] in rules:
            e["how"] = rules[e["words"]]
        elif any(RT._content(e["words"]) <= r["seen"] for r in replays):
            e["how"] = "seen by both readings on the counted projects"
        elif any(r["again"](e["words"]) for r in replays):
            e["how"] = "read by the past-work rules"
    left = [e for e in todo if not e.get("how")]
    # a phrase is read for some of its words, 'a LISTED public limited company', 'in EACH of the last three years': the others by themselves
    single_words = {}
    for e in todo:
        if e.get("how") == "read by a rule":
            for w in re.findall(r"[A-Za-z][A-Za-z-]{3,}", _spelt_out(e["words"])):
                if RT._content(w) and len(RT._content(e["words"])) > 1:
                    single_words.setdefault(w, e)
    known = RT.read_by_rules(ctx, crit, judge, list(single_words))
    seen = set().union(*[r["seen"] for r in replays]) if replays else set()
    for w, e in single_words.items():
        if w not in known and not RT._content(w) <= seen:
            left.append({**{k: v for k, v in e.items() if k != "how"}, "words": w, "in": e["words"]})  # still open, although its phrase was read
    return left


def _settle(ctx: Ctx, crit: dict[str, Any], parts: list[Condition], open_: list[dict[str, Any]], said: list[str]) -> tuple[list[str], list[str]]:
    """(words nobody read or settled, words whose question got no answer): the second is a technical fault, to be run again."""
    arranged = [RT._content(x) for x in said if x.startswith("the bidder declares or arranges: ")]
    for e in open_:  # the row lists it already as something to arrange or declare ('bank account details')
        words = RT._content(e["words"])
        if any(len(words & a) >= max(1, 0.6 * len(words)) for a in arranged):
            e["how"] = "listed for the bidder to arrange"
    open_ = [e for e in open_ if not e.get("how")]
    said = list(dict.fromkeys(said)) + standing_facts(ctx)
    for r in (r for (cid, _), r in ctx.replays.items() if cid == crit["id"]):
        said += r["conditions"]
    RT._ask_findings(ctx, crit, open_, said)
    left = [e for e in open_ if not e.get("how")]
    for e in open_:
        if e.get("in") and not e.get("how"):
            e["words"] = f"{e['words']} (of '{e['in'][:80]}')"
        elif e.get("in"):  # the trace: a word the rule passed over, and what settled it
            for whole in (x for c in parts for x in c.entries if x["words"] == e["in"]):
                whole.setdefault("word_by_word", {})[e["words"]] = e["how"]
    entries = [e for c in parts for e in c.entries]
    for letter in {e["either"][0] for e in entries if e.get("either")}:  # one whole branch of a choice is enough
        branches: dict[str, list[dict]] = {}
        for e in entries:
            if e.get("either") and e["either"][0] == letter:
                branches.setdefault(e["either"], []).append(e)
        if any(all(e.get("how") for e in b) for b in branches.values()):
            left = [e for e in left if not (e.get("either") and e["either"][0] == letter)]
    undone = list(dict.fromkeys(e["words"] for e in left if e.get("no_answer")))
    return [w for w in dict.fromkeys(e["words"] for e in left) if w not in undone], undone
