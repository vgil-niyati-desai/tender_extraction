"""Experience / similar-work criteria.

1. Retrieve VGIL's own proof of work from PMS (projects, search, project records).
2. Extract facts with the LLM (every quote verified on the page; every fact checked against its quote, facts.py) and
   dates with patterns (quote-backed, with a role: start / award / end / document).
3. The LLM judge reads, per project, only: kind of work (same/different), which requirement attributes the quotes
   show, and which alternative ('A, B, or C') each project shows.
4. Code computes everything else and the verdict: project status (match / close / related), proof type, look-back
   window and years of experience from quote-backed dates only (a PMS record date can never lift a verdict; it is
   shown as unverified with a needs-review flag), then generates the explanation, gaps and fixes FROM that verdict.

Without the LLM (``--no-llm`` diagnostic mode) retrieval still runs, but nothing is extracted or judged and every
experience part is Unable to Verify.
"""
from __future__ import annotations

import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from difflib import SequenceMatcher
from typing import Any

from . import amounts, periods
from . import done as DN
from . import facts as F
from . import pages as PG
from .alternatives import item_match, match_option, requirement_lists, split_alternatives
from .context import EXCLUDED_TYPES, PROOF_RANK, Ctx, EvidenceBag, part
from . import patterns as P
from .patterns import date_facts
from .pms_client import PMSError
from .policy import MEETS, NEGATIVE, PARTIAL, UTV
from .second_text import PMS_PAGES
from .template import doubt, flagged

SYNONYMS = {
    "website": ["website", "web portal", "portal", "web application", "web solution"],
    "web": ["web portal", "website", "web-based"],
    "educational": ["university", "college", "school", "education", "institute"],
    "institute": ["university", "college", "institute"],
    "cms": ["content management", "CMS"],
    "migration": ["data migration", "content migration"],
    "erp": ["ERP"],
    "payment gateway": ["payment gateway", "online payment"],
    "sso": ["single sign-on", "SSO"],
    "admission": ["admission"],
    "examination": ["examination"],
    "wcag": ["WCAG", "accessibility"],
    "gigw": ["GIGW", "government websites guidelines"],
    "seo": ["SEO", "search engine optimization"],
    "security": ["security audit", "VAPT", "security hardening"],
    "e-commerce": ["e-commerce", "ecommerce"],
}
# a part of a system that orders list under another name: searched, and looked for on the pages, under both names
OTHER_NAMES = {
    r"(?:regulatory|statutory)\s+(?:reporting|reports?|returns?)": ["RBI returns", "statutory reports", "regulatory reporting"],
}


def other_names(text: str) -> list[str]:
    return [n for rx, names in OTHER_NAMES.items() if re.search(rf"\b{rx}\b", text or "", re.I) for n in names]


_STOP = set("the a an of and or in on for to with by from as at be is are any other its their this that shall should "
            "must have has having experience minimum during last years year five three two one bidder".split())
# 'last five years', 'last 5 (five) financial years', 'preceding three fiscal years', 'past seven calendar years'
WINDOW_RX = re.compile(r"\b(?:last|past|preceding|previous)\s+(?:(\d+)|([a-z]+))\s*(?:\(\s*(?:\d+|[a-z]+)\s*\)\s*)?"
                       r"(financial\s+|fiscal\s+|calendar\s+)?years?\b", re.I)
NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20}
MAX_PROJECTS = 10
# how two judge readings are combined: 'project' (one attribute set, per-project / per-attribute intersection) or
# 'verdict' (each reading assessed alone, the more cautious verdict kept). QUALIFY_JUDGE_MERGE is a test knob.
JUDGE_MERGE = __import__("os").environ.get("QUALIFY_JUDGE_MERGE", "project")
MAX_LOOSE_DOCS = 3
# PMS mixes tender files, CVs and staff certificates into every answer (about 6 of 10 hits); they are dropped here, so with 10 hits
# only a few client papers were left. One call costs the same whatever its limit
SEARCH_LIMIT = 100
KEYWORD_ALWAYS = 6
PROJECT_PROOF = {k: v for k, v in PROOF_RANK.items() if k != "CA Certificate"}


def experience_text(crit: dict[str, Any]) -> str:
    """The whole requirement for an experience criterion; for a mixed criterion (entity + 'minimum 5 years of
    experience in X') only its experience sentence."""
    req = crit.get("requirement") or ""
    types = set(crit.get("check_types") or [])
    if not types or types <= {"similar_experience", "compliance_experience"}:
        return req
    sentences = re.split(r"(?<=[.])\s+|\.\s*(?=With\b)|(?<=\S)\s+(?=With minimum)", req)
    exp = [s for s in sentences if re.search(r"\bexperience\b", s, re.I)]
    return " ".join(exp).strip() or req


def lookback(text: str, bid_date: date | None) -> dict[str, Any] | None:
    """The look-back window from the shared resolver (``patterns.period``), only when the text names one ('in the
    last N (financial) years' ...). 'last N years' counts back from the criterion's own 'as on' date, else the bid
    date; 'last N financial years' starts on 1 April of the first of the last N completed financial years; an explicit
    FY list starts on 1 April of its first year. None when the text names no window."""
    per = periods.read(text, bid_date)
    if per["kind"] == "explicit" and not periods.relative_match(periods.plain(text)) and not _DONE_IN.search(periods.plain(text)):
        return None  # years named for something else (turnover, a certificate), not for the work
    return per if per["kind"] or per["problem"] else None


# '... completed / executed / awarded during FY 2024-25'
_DONE_IN = re.compile(r"\b(?:complet\w+|execut\w+|implement\w+|deliver\w+|award\w*|receiv\w+|undertak\w+|carried\s+out|done|developed|worked?|projects?|orders?)\b[^.;]{0,120}?"
                      r"\b(?:during|in|for|within|over|from|between)\s+(?:the\s+)?(?:each\s+of\s+)?(?:the\s+)?(?:FY|financial\s+years?|years?)?\s*:?\s*(?:20)?\d\d\s*[-–/]", re.I)


_A_TIME = re.compile(r"\b(?:\d{1,2}|" + "|".join(P.NUM_WORDS) + r")\s*(?:\(\s*\w+\s*\)\s*)?(?:\w+\s+){0,2}?(?:years?|FYs?|F\.\s?Y)\b|"
                     r"\b(?:since|after|from|before|preceding)\s+(?:the\s+)?(?:" + P._DATE_TEXT + ")", re.I)
WINDOW_SYSTEM = (
    "You read one condition of a tender about a bidder's past projects. Decide whether it limits WHEN the projects must have been done "
    "(a look-back period such as 'during the N years ending on the bid date' or 'executed since <date>'). Not such a limit: the age of the "
    "company, years of experience of the bidder or its staff, the length of a contract, a warranty, how long records are kept, a period "
    "for turnover. Copy the words that set the limit exactly. Reply with JSON {\"limit\": true|false, \"words\": \"...\", \"years\": "
    "<number or null>, \"financial_years\": true|false, \"counted_back_from\": \"<date as written, or null for the bid date>\", "
    "\"since\": \"<first day as written, or null>\"}.")


def ask_window(ctx: Ctx, crit: dict, text: str) -> dict[str, Any] | None:
    """The look-back period of a condition that names a number of years or a date in a form the rules do not read: the fast
    model copies the words, code takes number and dates from those words only. Same shape as ``lookback``."""
    if not ctx.llm.enabled or not _A_TIME.search(_YEARS.sub(" ", periods.plain(text))):
        return None
    got = ctx.llm.json_call("window", WINDOW_SYSTEM, f"Condition: {text}", max_tokens=200, section=crit.get("id"))
    if got is None:  # no answer: the limit is unknown, never 'no limit'
        return {"kind": None, "n": None, "financial": False, "fys": [], "start": None, "how": "not determined", "assumed": False,
                "problem": "the question whether it limits when the work was done gave no answer", "not_yet_audited": None}
    words = " ".join(str(got.get("words") or "").split())
    if got.get("limit") is not True or len(words) < 8 or words.lower() not in " ".join((text or "").split()).lower():
        return None
    since = P.parse_tender_date(str(got.get("since") or "")) if got.get("since") and str(got["since"]) in words else None
    if since:
        return {"kind": "relative", "n": None, "financial": False, "fys": [], "start": since, "how": f"'{words}' in the requirement",
                "assumed": False, "problem": None, "not_yet_audited": None}
    m = re.search(r"\b(\d{1,2})\s+(?:\w+\s+){0,2}?years\b", periods.plain(words), re.I)
    n = int(m.group(1)) if m else None
    if not n or str(got.get("years")) != str(n):  # the model's number must be the one in its own words
        return None
    ref = str(got.get("counted_back_from") or "")
    ref = ref if ref and ref in (text or "") and P.parse_tender_date(ref) else ""
    financial = bool(re.search(r"\b(?:financial|fiscal)\b|\bF\.?\s?Ys?\b", words, re.I))
    per = P.period(f"last {n} {'financial ' if financial else ''}years" + (f" as on {ref}" if ref else ""), ctx.bid_date)
    return {**per, "how": f"{per['how']} (read from '{words}')"} if per.get("start") or per.get("problem") else None


def lookback_start(text: str, bid_date: date | None) -> date | None:
    per = lookback(text, bid_date)
    return per["start"] if per else None


def keyword_terms(crit: dict[str, Any], text: str) -> list[str]:
    terms: list[str] = []
    low = text.lower()
    for key, syns in SYNONYMS.items():
        if re.search(rf"\b{re.escape(key)}(?:s|es)?\b", low):
            terms += syns
    for kw in crit.get("search_keywords") or []:
        if not re.search(r"\d", kw) and kw.lower() not in _STOP:
            terms.append(kw)
    seen, out = set(), []
    for t in terms:
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out[:10]


# words that never name a kind of work: a requirement whose own terms are only these ('similar work', 'estimated
# cost', 'work order') does not say what 'similar' is
_GENERIC_WORK = set("similar work works nature estimated cost value order orders copy copies project projects "
                    "assignment assignments contract contracts executed completed job jobs kind type same such related "
                    "detailed below each least completion certificate certificates proof purchase letter award "
                    "intent".split())


# keyword-table entries that name the tender's client, not a kind of work
_CLIENT_KEYS = {"educational", "institute"}


def own_work_terms(terms: list[str]) -> list[str]:
    """The search terms that name a kind of work (not 'similar work', 'estimated cost', numbers or percentages)."""
    return [t for t in terms if not re.search(r"\d|%", t)
            and any(w not in _GENERIC_WORK and w not in _STOP for w in re.findall(r"[a-z]+", t.lower()))]


def scope_terms(tender: dict[str, Any] | None) -> list[str]:
    """Search terms for the kind of work the tender itself is for (its title and brief), at the level of the
    keyword table ('Academic ERP System' -> 'ERP'): used when a requirement asks for 'similar' work and does not say
    what that is. Retrieval only."""
    t = tender or {}
    low = f"{t.get('title') or ''}. {t.get('executive_brief') or ''}".lower()
    terms = [x for key, syns in SYNONYMS.items() if key not in _CLIENT_KEYS
             and re.search(rf"\b{re.escape(key)}(?:s|es)?\b", low) for x in syns]
    return list(dict.fromkeys(terms))[:10]


def similar_undefined(text: str, terms: list[str]) -> bool:
    """'similar work(s)' with no kind of work named in the requirement's own words or search terms."""
    return bool(_SIMILAR.search(text or "")) and not own_work_terms(terms)


def _score(title: str, terms: list[str]) -> int:
    low = title.lower()
    return sum(2 if len(t) > 4 else 1 for t in terms if t.lower() in low)


def _llm_queries(ctx: Ctx, crit: dict, text: str) -> list[str]:
    got = ctx.llm.json_call(
        "queries",
        "You write short search queries (2-4 words each) to find a company's past project documents (work orders, "
        "completion certificates, contracts) that would prove a tender experience requirement. Include synonyms "
        "(e.g. website/web portal). When the requirement only says 'similar work', the queries name the kind of "
        "work the tender is for (e.g. 'ERP software', 'mobile app development'), never 'similar work' itself. Reply "
        "with JSON {\"queries\": [\"...\", ...]} with at most 4 queries.",
        f"{_tender_context(ctx, text)}Requirement: {text}", max_tokens=200, section=crit.get("id"))
    return [str(q)[:60] for q in (got or {}).get("queries") or [] if isinstance(q, str)][:4]


def _llm_shortlist(ctx: Ctx, crit: dict, text: str, projects: list[dict]) -> list[tuple[str, str]]:
    lines = "\n".join(
        f"{p['id']} | {p.get('start_date') or '?'} | {p.get('title')} | {p.get('client')} | "
        f"{', '.join(sorted({d.get('document_type') or '' for d in p.get('documents') or []}))}"
        for p in projects)
    got = ctx.llm.json_call(
        "shortlist",
        "You pick which of a company's past projects could be evidence for a tender experience requirement. Be "
        "inclusive of partial matches (e.g. a web portal for a government body is relevant to 'website development'; "
        "an ERP for a college is relevant to 'educational institutes'), but skip clearly unrelated work. Reply with "
        "JSON {\"projects\": [{\"id\": \"<project id>\", \"why\": \"<short>\"}]} with at most 10 projects, most "
        "relevant first. Use only ids from the list.",
        f"{_tender_context(ctx, text)}Requirement: {text}\n\nProjects (id | start | title | client | document types):\n{lines}",
        max_tokens=900, section=crit.get("id"))
    ids = {p["id"] for p in projects}
    return [(str(x.get("id")), str(x.get("why") or "")) for x in (got or {}).get("projects") or []
            if isinstance(x, dict) and x.get("id") in ids][:MAX_PROJECTS]


VALUE_CANDIDATES = 4
_CLIENT_WORDS = {
    "government": r"government|govt|department|directorate|ministry|commission|state\b|municipal|nagar|zilla|district",
    "statutory": r"board|authority|commission|council|statutory|corporation\b(?!.*bank)",
    "psu": r"\b(?:psu|undertaking|nigam|corporation)\b",
    "university": r"universit|college|institute",
    "bank": r"\bbank\b|co-?operative|sahakari|saccos|financ|insurance|\bNBFC\b|credit\s+societ",
}
# the requirement lists banks / financial institutions among the allowed clients
_REQ_BANK = re.compile(r"\bBFSI\b|\bbank(?:s|ing)?\b|financial\s+institutions?|co-?operative\s+(?:banks?|credit|"
                       r"societ)|insurance\s+compan|\bNBFCs?\b|\bRRBs?\b", re.I)
_REQ_ANY_CLIENT = re.compile(r"other\s+than\s+gov|non[\s-]*gov(?:ernmen)?t|private\s+(?:sector|clients?|organi[sz]ations?)|"
                             r"any\s+(?:client|organi[sz]ation)", re.I)


def value_candidates(text: str, projects: list[dict]) -> list[str]:
    """Projects to READ when the requirement sets a minimum contract value: PMS record value at or above it and a
    client whose name fits the client types the requirement lists. The record value only chooses what to read; the
    verdict uses amounts quoted on the pages."""
    threshold = min_value(text)
    if not threshold:
        return []
    kinds = [k for k, rx in _CLIENT_WORDS.items() if re.search(k[:5], text, re.I)]
    banks_ok = bool(_REQ_BANK.search(text or ""))  # 'Government / PSU / BFSI sector': bank orders are allowed clients
    if banks_ok:
        kinds.append("bank")
    if _REQ_ANY_CLIENT.search(text or ""):  # 'Govt. or other than Govt.': any client
        kinds, banks_ok = [], True
    def value(p):
        try:
            return float(str(p.get("contract_value") or 0))
        except ValueError:
            return 0.0
    wants_govt = bool(_REQ_GOVT.search(text or ""))
    hits = [p for p in projects if value(p) >= threshold and (not kinds or any(
        re.search(_CLIENT_WORDS[k], str(p.get("client") or ""), re.I) for k in kinds))
        and not (wants_govt and not banks_ok
                 and re.search(r"co-?operative|sahakari|saccos|\bbank\b", str(p.get("client") or ""), re.I))]
    hits.sort(key=lambda p: -value(p))
    return [p["id"] for p in hits[:VALUE_CANDIDATES]]


DET_CANDIDATES = 12  # structured candidates always read (bounded); LLM / search suggestions only add to them
_GOVT_FAMILY = (r"government|govt|department|directorate|ministry|commission|state\b|municipal|nagar|zilla|district|"
                r"board|authority|council|corporation\b|nigam|undertaking|\bpsu\b|universit|college|institute|mission|"
                r"society\b(?!.*co-?op)|agency|parishad|panchayat|smart\s+city|police|court|railway")
_NON_GOVT_CLIENT = re.compile(r"co-?operative|sahakari|saccos|\bbank\b|pvt\.?|private|\bltd\b(?!.*(?:corporation|nigam))",
                              re.I)
_REQ_GOVT = re.compile(r"gov(?:ernmen)?t|\bPSUs?\b|public\s+sector|statutory|state\s*/|central\s*/|semi[\s-]*gov|"
                       r"municipal|urban\s+local|autonomous", re.I)


def _record_value(p: dict) -> float:
    try:
        return float(str(p.get("contract_value") or 0))
    except ValueError:
        return 0.0


def structured_candidates(text: str, projects: list[dict], *, window: date | None, terms: list[str],
                          cap: int = DET_CANDIDATES) -> list[tuple[str, list[str]]]:
    """A deterministic candidate set from the PMS project records and the requirement's own conditions: work words
    (in the title, client or document names), client type, record value against the minimum, and record dates
    against the look-back window. Retrieval only (the record fields choose what to READ; the verdict uses quotes).
    Returns [(project id, reasons)] ranked by the number of conditions met, bounded by DET_CANDIDATES."""
    options = count_options(text)
    threshold = min(o["value"] for o in options) if options else value_threshold(text)
    wants_govt = bool(_REQ_GOVT.search(text or ""))
    rows = []
    for p in projects:
        names = " ".join([str(p.get("title") or ""), str(p.get("client") or "")] +
                         [str(d.get("file_name") or "") for d in p.get("documents") or []][:8])
        work = _score(names, terms)
        why = []
        if work:
            why.append(f"work words in title/client/documents (score {work})")
        client = str(p.get("client") or "")
        govt = bool(re.search(_GOVT_FAMILY, client, re.I)) and not _NON_GOVT_CLIENT.search(client)
        if wants_govt and govt:
            why.append(f"client looks government/public ('{client[:60]}')")
        value = _record_value(p)
        if threshold and value >= threshold:
            why.append(f"PMS record value ₹{value / 1e5:,.0f} lakh >= ₹{threshold / 1e5:,.0f} lakh")
        last = str(p.get("end_date") or "") or ("9999" if str(p.get("status") or "").lower() == "ongoing" else "") \
            or str(p.get("start_date") or "")
        if window and last and last >= window.isoformat():
            why.append(f"record dates reach the look-back window ({'ongoing' if last == '9999' else last[:10]} >= "
                       f"{window.isoformat()})")
        proof = min((PROJECT_PROOF.get(d.get("document_type"), 5) for d in p.get("documents") or []), default=9)
        # the requirement's client type is a condition of the set (LLM suggestions may still add others); then
        # eligible: the work words match, or client type and the minimum value both fit
        if wants_govt and not govt:
            continue
        if not work and not (wants_govt and govt and threshold and value >= threshold):
            continue
        rows.append((len(why), work, -proof, value, p["id"], why))
    rows.sort(key=lambda r: (-r[0], -r[1], -r[2], -r[3], r[4]))
    return [(r[4], r[5]) for r in rows[:cap]]


MAX_COUNT_CANDIDATES = 48  # 'at least N clients': read every plausible project, within this bound


def count_bound(text: str) -> int | None:
    """For a requirement that counts projects / clients ('at least 10 clients'), how many candidates to read: all
    plausible ones (twice the number asked plus a margin), never fewer than the usual set, at most the bound."""
    n = project_count(text)["n"] or max((o["n"] for o in count_options(text)), default=0)
    if not n or n < 2:
        return None
    return min(MAX_COUNT_CANDIDATES, max(DET_CANDIDATES, 2 * n + 4))


def client_fits(text: str, client: str) -> bool:
    """The client is of a kind the requirement names (government / public body, bank). False where it names no kind, or
    accepts private clients as well: then the kind says nothing."""
    if _REQ_ANY_CLIENT.search(text or ""):
        return False
    govt = bool(re.search(_GOVT_FAMILY, client or "", re.I)) and not _NON_GOVT_CLIENT.search(client or "")
    return bool(_REQ_GOVT.search(text or "")) and govt or \
        bool(_REQ_BANK.search(text or "") and re.search(_CLIENT_WORDS["bank"], client or "", re.I))


MAX_BY_TITLE = 4  # places beyond the limit for projects whose title shares rare words with the condition
_PLAIN = set("experience implementation implementing implemented bidder project projects work works should have years last minimum value "
             "similar values services service system systems software solution solutions development develop developed agency firm company india "
             "least copy order orders completion certificate certificates client clients government organization organisation department "
             "undertaking state central bank banks cooperative urban public sector following including maintenance support".split())


def _title_words(text: str) -> set[str]:
    words = (w for w in re.findall(r"[a-z][a-z0-9-]{2,}", (text or "").lower()) if w not in _STOP and w not in _PLAIN)
    return {re.sub(r"(?:ing|ed|es|s)$", "", w) if len(w) > 4 else w for w in words}


def title_weight(text: str, projects: list[dict]) -> dict[str, float]:
    """{project id: weight of the condition's words in its title}; a word few titles have weighs more."""
    titles = {p["id"]: _title_words(p.get("title") or "") for p in projects}
    asked, n = _title_words(text), len(titles) + 1
    return {pid: sum(math.log(n / (1 + sum(w in t for t in titles.values()))) for w in words & asked) for pid, words in titles.items()}


def rank_rest(text: str, projects: list[dict], reasons: dict[str, list[str]], terms: list[str]) -> list[str]:
    """The order of the projects only the searches found: a client of the kind asked for first (long agreements contain every
    word, so the number of searches alone favours them), then a completion paper found while two searches or more lead to the project,
    then the number of searches."""
    def key(p: dict) -> tuple:
        why = reasons[p["id"]]
        searches = {r.split("' matched ")[0] for r in why if "' matched " in r}
        done = len(searches) > 1 and any(f" matched {t}" in r for r in why for t in ("Completion Certificate", "Go-live Certificate",
                                                                                     "Client Testimonial"))
        return (not client_fits(text, str(p.get("client") or "")), not done, -len(why), -_score(p.get("title") or "", terms))
    return [p["id"] for p in sorted(projects, key=key)]


MAX_PICKED = 30  # a safety net only: what stays unread is named in the row
PICK_AT_ONCE = 20
PICK_SYSTEM = (
    "A tender asks a bidder for past work. You get one line per past project of the bidder: its number, title, client, dates, the kinds of "
    "papers held, and the text of its completion paper or client letter where there is one. Grade every project by what its papers could show: "
    "2 = the work asked for, or one of the items asked for, is named in its title or in a line; 1 = the title and lines do not name it, but a "
    "project of this kind usually contains it; 0 = its work is of another kind, or its client is clearly of a kind the condition does not "
    "accept. The title often names only the main work: a contract about something else can hold the asked item as a module or a duty. Give "
    "every number a grade. Reply with JSON {\"2\": [numbers], \"1\": [numbers], \"0\": [numbers]}.")


def project_card(ctx: Ctx, n: int, p: dict, reasons: list[str]) -> str:
    """One project in a few lines: its record and the text of its own completion papers, or, without one, what the searches matched."""
    docs = p.get("documents") or []
    line = (f"{n}. {p.get('title')} | {str(p.get('client') or '')[:70]} | {str(p.get('start_date') or '?')[:10]} to {str(p.get('end_date') or '?')[:10]} | "
            f"{', '.join(sorted({d.get('document_type') or '' for d in docs}))}")
    papers = sorted((d for d in docs if d.get("document_type") in DN.CLIENT_PAPERS), key=lambda d: DN.CLIENT_PAPERS.index(d["document_type"]))
    shown = 0
    for d in papers:
        try:
            _, pages = ctx.doc(d["id"], max_chars=60000)
        except PMSError:
            continue
        if text := DN.paper_text(pages):
            line += f"\n   {d['document_type']}: \"{text[:(700, 350)[shown]]}\""
            shown += 1
            if shown == 2:
                break
    if not shown:
        found = [r.split("' matched ", 1)[1] for r in reasons if "' matched " in r]
        line += " | only orders or contracts" + (": " + "; ".join(dict.fromkeys(found))[:160] if found else "")
    return line


def pick_projects(ctx: Ctx, crit: dict[str, Any], text: str, projects: list[dict], reasons: dict[str, list[str]]) -> list[tuple[str, str]]:
    """Of the projects the fixed list leaves out, those whose own papers name the work asked for (project id, reason): the fast model
    grades a short card of every one. It only ADDS to the list; a project it gives no grade is added too."""
    out = []
    for i in range(0, len(projects), PICK_AT_ONCE):
        group = projects[i:i + PICK_AT_ONCE]
        cards = "\n".join(project_card(ctx, n, p, reasons.get(p["id"]) or []) for n, p in enumerate(group, 1))
        got = ctx.llm.json_call("pick", PICK_SYSTEM, f"{_tender_context(ctx, text)}Condition: {text[:1500]}\n\nProjects:\n{cards}",
                                max_tokens=700, section=crit.get("id"))
        if not isinstance(got, dict):
            continue  # no answer: the fixed list stands, the rest stays named as unread
        graded = {int(x): int(g) for g in ("0", "1", "2") for x in got.get(g) or [] if str(x).isdigit()}
        out += [(p["id"], "its own papers name the work asked for") for n, p in enumerate(group, 1) if graded.get(n, 2) == 2]
    return out


def retrieve(ctx: Ctx, crit: dict[str, Any], text: str, window: date | None = None) -> dict[str, Any]:
    """Candidate projects for an experience criterion. A deterministic, bounded set from the PMS project records
    and the requirement's own conditions comes first and is always read; keyword search hits, the record-value
    candidates and the LLM's suggestions (queries, shortlist) only ADD to it, up to the overall bound. Every
    candidate carries the reasons it was included."""
    terms = keyword_terms(crit, text)
    if similar_undefined(text, terms):  # 'similar work' undefined: search for the kind of work the tender is for
        terms = list(dict.fromkeys(scope_terms(ctx.tender) + terms))[:10]
    queries = list(terms[:5])
    queries += [n for n in other_names(text) if n.lower() not in {q.lower() for q in queries}]
    if ctx.llm.enabled:
        for q in _llm_queries(ctx, crit, text):
            if q.lower() not in {x.lower() for x in queries}:
                queries.append(q)
    projects = ctx.projects()
    by_id = {p["id"]: p for p in projects}
    reasons: dict[str, list[str]] = {}

    def note(pid: str, why: str) -> None:
        reasons.setdefault(pid, []).append(why)

    bound = count_bound(text)
    structured = structured_candidates(text, projects, window=window, terms=terms, cap=bound or DET_CANDIDATES)
    for pid, why in structured:
        note(pid, "structured: " + "; ".join(why))
    for pid, why in _llm_shortlist(ctx, crit, text, projects) if ctx.llm.enabled else []:
        note(pid, f"LLM shortlist: {why}")
    loose_docs: dict[str, dict] = {}
    matched: dict[str, dict[str, dict]] = {}  # project id -> its papers a search found
    for q in queries:
        res = ctx.pms.get("search", q=q, limit=SEARCH_LIMIT)
        for r in res.get("results") or []:
            if r.get("document_type") in EXCLUDED_TYPES or r.get("category") == "Tender" or r.get("tender_id"):
                continue
            if r.get("project_id") in by_id:
                note(r["project_id"], f"search '{q}' matched {r.get('document_type')} {r.get('file_name')}")
                hit = matched.setdefault(r["project_id"], {}).setdefault(r["id"], {**r, "found_by": 0})
                hit["found_by"] += 1
            elif r.get("document_type") in PROJECT_PROOF and r["id"] not in loose_docs:
                loose_docs[r["id"]] = {**r, "why": f"search '{q}'"}
    def best_proof(p: dict) -> int:
        return min((PROJECT_PROOF.get(d.get("document_type"), 5) for d in p.get("documents") or []), default=9)

    # ties: projects holding their own completion proof first, then the most recent
    scored = sorted(((p, _score(f"{p.get('title')} {p.get('client')}", terms)) for p in projects),
                    key=lambda x: (-x[1], best_proof(x[0])))
    for p, sc in scored[:MAX_PROJECTS]:
        if sc > 0:
            note(p["id"], f"title keywords (score {sc})")
    for pid in value_candidates(text, projects):
        note(pid, "PMS record value reaches the requirement's minimum and the client type fits (retrieval only)")
    det = [pid for pid, _ in structured]
    llm_first = [pid for pid in reasons if pid not in det and
                 any(r.startswith("LLM") or r.startswith("PMS record value") for r in reasons[pid])]
    llm_first = llm_first[:MAX_PROJECTS + VALUE_CANDIDATES]
    keyword_top = [p["id"] for p, sc in scored[:KEYWORD_ALWAYS] if sc > 0]  # never crowded out by the shortlist
    rest = rank_rest(text, [by_id[pid] for pid in reasons if pid not in det and pid not in llm_first and pid not in keyword_top],
                     reasons, terms)
    chosen = list(dict.fromkeys(det + keyword_top + llm_first + rest))  # the deterministic set is never displaced
    limit = max(len(det), MAX_PROJECTS + KEYWORD_ALWAYS + VALUE_CANDIDATES, bound or 0)
    chosen, unread = chosen[:limit], chosen[limit:]
    weight = title_weight(text, projects) if unread else {}
    extra = sorted((pid for pid in unread if weight[pid] >= 2), key=lambda pid: -weight[pid])[:MAX_BY_TITLE]
    chosen, unread = chosen + extra, [pid for pid in unread if pid not in extra]
    if unread and ctx.llm.enabled:  # the order alone cuts projects whose own completion paper names the work
        picked = pick_projects(ctx, crit, text, [by_id[pid] for pid in unread], reasons)
        for pid, why in picked[:MAX_PICKED]:
            note(pid, why)
        picked_ids = [pid for pid, _ in picked[:MAX_PICKED]]
        chosen, unread = chosen + picked_ids, [pid for pid in unread if pid not in picked_ids]
    return {"terms": terms, "queries": queries, "projects": [by_id[pid] for pid in chosen],
            "reasons": {pid: reasons[pid] for pid in chosen}, "structured": det, "matched": matched,
            "unread": [by_id[pid] for pid in unread],
            "loose_docs": list(loose_docs.values())[:MAX_LOOSE_DOCS]}


_CLIENT_STOP = {"the", "ltd", "limited", "pvt", "private", "bank", "co", "op", "operative", "cooperative", "and", "of",
                "sahakari", "society", "district", "central", "urban", "state"}


def _client_key(name: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{3,}", (name or "").lower()) if w not in _CLIENT_STOP}


def _unlinked_completion(ctx: Ctx, projects: list[dict], targets: list[tuple[dict, dict | None]]) -> list[tuple[dict, dict]]:
    """For a project read only through award documents: a completion / go-live / client certificate in PMS for the
    same client that is filed under another project record (or none). Matched by the client's distinctive name words
    (all of them); the certificate's own text still has to show the work."""
    have = {d["id"] for d, _ in targets}
    done_for = {(p or {}).get("id") for d, p in targets if PROOF_RANK.get(d.get("document_type"), 5) <= 1}
    out = []
    for p in projects:
        if p["id"] in done_for:
            continue
        key = _client_key(p.get("client") or "")
        if not key:
            continue
        res = ctx.pms.get("search", q=" ".join(sorted(key))[:60], limit=SEARCH_LIMIT)
        for r in res.get("results") or []:
            if r["id"] in have or r.get("document_type") not in DONE_DOCS or r.get("tender_id") or \
                    r.get("category") == "Tender":
                continue
            if key <= _client_key(f"{r.get('client') or ''} {r.get('file_name') or ''}"):
                out.append(({**r, "why": f"completion-type document of the same client ({r.get('client')}) filed "
                                         "under another PMS record"}, p))
                have.add(r["id"])
                break
    return out


def _out_of_range(d: dict, window: date | None, cutoff: date | None) -> bool:
    """The document is dated after the reference (bid) date or before the look-back start."""
    try:
        when = date.fromisoformat(str(d.get("document_date") or "")[:10])
    except ValueError:
        return False
    return bool((cutoff and when > cutoff) or (window and when < window))


MAX_EARLIER_CONTRACTS = 4


def earlier_contracts(all_projects: list[dict], found: list[dict], window: date | None,
                      cutoff: date | None, terms: list[str] | None = None) -> list[tuple[dict, str]]:
    """Several contracts of one client: for a retrieved project whose every dated award / completion document is
    after the reference date (or before the look-back start), the same client's other PMS project record that holds
    such a document inside the range ([(project, why)]; one per project, the best title match to the requirement's
    terms first, then the most recent in range; bounded). A later order never hides earlier contracts the tender
    accepts; their own pages still have to show the work."""
    if not cutoff and not window:
        return []
    have = {p["id"] for p in found}

    def proof(p):
        return [d for d in p.get("documents") or [] if d.get("document_type") in AWARD_OR_COMPLETION
                and str(d.get("document_date") or "")[:10]]
    out = []
    for p in found:
        docs = proof(p)
        if not docs or not all(_out_of_range(d, window, cutoff) for d in docs):
            continue
        key = client_identity(p.get("client") or "")
        if not key:
            continue
        best = None
        for q in all_projects:
            if q["id"] in have or client_identity(q.get("client") or "") != key:
                continue
            inside = sorted((d for d in proof(q) if not _out_of_range(d, window, cutoff)),
                            key=lambda d: str(d.get("document_date")))
            if inside:
                rank = (_score(f"{q.get('title')} {q.get('scope_summary') or ''}", terms or []),
                        str(inside[-1].get("document_date")))
                if best is None or rank > best[0]:
                    best = (rank, q, inside[-1])
        if best:
            _, q, d = best
            have.add(q["id"])
            out.append((q, f"earlier contract of the same client ({q.get('client')}): {d.get('document_type')} of "
                           f"{str(d.get('document_date'))[:10]}; '{p.get('title')}' is dated only outside the range"))
    return out[:MAX_EARLIER_CONTRACTS]


MAX_CONTINUING = 4


def _when(value: Any) -> date | None:
    """A PMS record date ('2024-08-01', or a bare year '2019' read as its last day); None when unreadable."""
    s = str(value or "").strip()[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return date(int(s), 12, 31) if re.fullmatch(r"(?:19|20)\d\d", s) else None


def _record_span(p: dict, cutoff: date | None = None) -> tuple[date | None, date | None]:
    """Earliest and latest date of a PMS project record (its award / completion documents, start and end dates; an
    ongoing record runs to the reference date). Retrieval only: it chooses what to read."""
    ds = [_when(d.get("document_date")) for d in p.get("documents") or [] if d.get("document_type") in AWARD_OR_COMPLETION]
    ds += [_when(p.get("start_date")), _when(p.get("end_date"))]
    if cutoff and str(p.get("status") or "").lower() == "ongoing":
        ds.append(cutoff)
    ds = [d for d in ds if d]
    return (min(ds), max(ds)) if ds else (None, None)


def _name_words(text: str, client: str = "") -> set[str]:
    """Distinctive words of a project title, without generic work / organisation words and the client's own name."""
    def words(t):
        return {w for w in re.findall(r"[a-z0-9&]{3,}", (t or "").lower()) if w not in _TITLE_STOP
                and w not in _GENERIC_ORG and w not in _STOP}
    return words(text) - words(client)


def continuing_orders(all_projects: list[dict], found: list[dict], window: date | None,
                      cutoff: date | None) -> list[tuple[dict, dict, str]]:
    """A project whose PMS record ends before the look-back start, and a later order of the SAME project filed as
    another record (same client, an O&M / maintenance / AMC / renewal / extension title, at least two distinctive
    title words in common) whose record reaches into the window: [(project, continuing record, why)], one per
    project, bounded. Retrieval only: the continuing order's own pages must name the project and give the dates."""
    if not window:
        return []
    out = []
    for p in found:
        _, last = _record_span(p, cutoff)
        key = client_identity(p.get("client") or "")
        if not last or last >= window or not key:
            continue
        words = _name_words(p.get("title") or "", p.get("client") or "")
        best = None
        for q in all_projects:
            if q["id"] == p["id"] or client_identity(q.get("client") or "") != key:
                continue
            names = " ".join([str(q.get("title") or "")] + [str(d.get("file_name") or "") for d in q.get("documents") or []])
            first_q, last_q = _record_span(q, cutoff)
            shared = words & _name_words(q.get("title") or "", q.get("client") or "")
            if not _SEPARATE_AWARD.search(names) or len(shared) < 2 or not last_q or last_q < window or \
                    (cutoff and first_q and first_q > cutoff):
                continue
            rank = (len(shared), last_q)
            if best is None or rank > best[0]:
                best = (rank, q)
        if best:
            q = best[1]
            out.append((p, q, f"continuing order of the same project ({q.get('title')}): its record runs to "
                              f"{best[0][1].isoformat()}; '{p.get('title')}' ends before the look-back start"))
    return out[:MAX_CONTINUING]


def continuation_link(pages: dict[int, str], title: str, client: str = "") -> tuple[int, str] | None:
    """(page, passage) where a continuing order's own text names the project it continues: a passage of up to three
    lines holding most (at least 60%, at least two) of the project title's distinctive words. None when no passage
    does: a PMS record link alone never joins two orders."""
    words = _name_words(title, client)
    if len(words) < 2:
        return None
    need = max(2, -(-len(words) * 3 // 5))
    for n, text in sorted(pages.items()):
        lines = (text or "").split("\n")
        for i in range(len(lines)):
            span = "\n".join(lines[i:i + 3]).strip()
            if len(words & set(re.findall(r"[a-z0-9&]{3,}", span.lower()))) >= need:
                return n, span[:400]
    return None


def _proof_docs(ctx: Ctx, project: dict[str, Any], want_value: bool = False, window: date | None = None,
                cutoff: date | None = None) -> tuple[dict, list[dict]]:
    """The project's PMS record and its strongest own proof: one completion-type and one award-type document (and,
    when a contract value matters, one more award document: the LoI / work order usually states the value). A
    document dated inside the look-back window and on or before the reference date comes first: a later order (or
    an older one outside the window) never hides a contract the tender accepts."""
    detail = ctx.pms.get("project", id=project["id"])
    docs = [d for d in detail.get("documents") or [] if d.get("document_type") not in EXCLUDED_TYPES]
    docs.sort(key=lambda d: (_out_of_range(d, window, cutoff), PROOF_RANK.get(d.get("document_type"), 5),
                             str(d.get("document_date") or "")))
    picked, kinds = [], set()
    for d in docs:  # the strongest proof, plus one award-type document for scope and dates
        k = "completion" if PROOF_RANK.get(d.get("document_type"), 5) <= 1 else "award"
        if k not in kinds:
            kinds.add(k)
            picked.append(d)
    if want_value:
        extra = [d for d in docs if d not in picked and d.get("document_type") in ("LOI", "Work Order", "Purchase Order",
                                                                                 "Contract", "Agreement")]
        extra.sort(key=lambda d: (_out_of_range(d, window, cutoff), ("LOI", "Work Order", "Purchase Order", "Contract",
                                                                    "Agreement").index(d["document_type"])))
        picked += extra[:1]
        return detail, picked[:3]
    return detail, picked[:2]


MAX_MATCHED_PAPERS = 4
MAX_MATCHED_READ = 12  # how many of the papers found are looked at for it, those found by most searches first
# capitals that name a client type, a paper or a duty, not the work
_NOT_WORK_NAMES = set("bfsi psu psus govt govt. rfp rfq eoi loi loa po wo nit tor msme mse nsic gst pan inr rs csp asp msp si oem jv "
                      "bank india indian pq tq udin ca cv and or the of".split())


def work_names(crit: dict, text: str) -> list[str]:
    """What the requirement names: its acronyms and mixed-case names ('C-SOC', 'MeitY') and its search phrases."""
    out = [w for w in re.findall(r"\b[A-Za-z][\w-]*[A-Z][\w-]*", text or "") if w.lower() not in _NOT_WORK_NAMES and len(w) >= 3]
    out += [str(k) for k in crit.get("search_keywords") or [] if " " in str(k).strip() and not re.search(r"\d", str(k))
            and not all(w in _GENERIC_WORK or w in _NOT_WORK_NAMES for w in re.findall(r"[a-z]+", str(k).lower()))]
    return list(dict.fromkeys(x.lower() for x in out))


def matched_papers(ctx: Ctx, crit: dict, text: str, found: dict, targets: list[tuple[dict, dict | None]],
                   window: date | None, cutoff: date | None) -> list[tuple[dict, dict, list[str]]]:
    """Papers a search found that ``_proof_docs`` left out (it takes one completion and one award paper per project, so
    the order hides the agreement): [(document, project, the words)]. Added only when the paper states a distinctive
    name of the requirement (work_names) that no chosen paper of its project states, is dated in range, and within a bound."""
    have = {d["id"] for d, _ in targets}
    projects = {p["id"]: p for p in found["projects"]}
    left = [(d, projects[pid]) for pid, docs in (found.get("matched") or {}).items() if pid in projects
            for d in docs.values() if d["id"] not in have and d.get("document_type") in AWARD_OR_COMPLETION
            and not _out_of_range(d, window, cutoff)]
    if not left:
        return []
    left = sorted(left, key=lambda x: (-int(x[0].get("found_by") or 0), str(x[0]["id"])))[:MAX_MATCHED_READ]
    named = other_names(text)
    terms = work_names(crit, text)
    if not terms and not named:
        return []
    texts: dict[str, str] = {}
    for d in [d for d, _ in targets] + [d for d, _ in left]:
        try:
            texts[d["id"]] = " ".join(PG.whole_text(ctx, d["id"])[1].values())
        except PMSError:
            continue
    holds = {i: PG.held(terms + named, t) for i, t in texts.items()}
    rare = {t for t in terms if sum(t in h for h in holds.values()) * 4 <= len(holds)} | set(named)
    out = []
    for d, p in left:
        chosen = set().union(*(holds.get(x["id"], set()) for x, q in targets if (q or {}).get("id") == p["id"]), set())
        if named and chosen & set(named):  # the part is already shown under one of its names
            chosen |= set(named)
        new = sorted((holds.get(d["id"], set()) & rare) - chosen)
        if new:
            out.append((d, p, new))
    out.sort(key=lambda x: (-len(x[2]), str(x[0].get("document_date") or ""), x[0]["id"]))
    picked, per = [], set()
    for x in out:  # one paper of a project
        if x[1]["id"] not in per:
            per.add(x[1]["id"])
            picked.append(x)
    return picked[:MAX_MATCHED_PAPERS]


EXTRACT_SYSTEM = (
    "You read pages of one of the bidder's own past-work documents (work order, LoI, contract, completion "
    "certificate, client testimonial) and extract facts that are relevant to a tender requirement. Every fact must "
    "carry a short VERBATIM quote copied exactly from the page text (10-40 words, no paraphrase, no ellipsis) and "
    "its page number, and the fact must say ONLY what its quote says (no added actions such as 'maintained' or "
    "'integrated' unless the quote says so). Report: the client and what kind of organisation it is, the work (e.g. "
    "website / web portal / ERP), completion or go-live, scale (pages, users), technologies or compliance (CMS, "
    "migration, WCAG, GIGW, SEO, security, SSO, payment gateway, ERP integration). Reply with JSON "
    '{"relevant": true|false, "facts": [{"fact": "<one sentence>", "quote": "<verbatim>", "page": <n>, '
    '"aspect": "<which part of the requirement it bears on>"}]} with at most 6 facts.')
# only for a row with a minimum value: the award's own total must be quoted, not just a component or an instalment
VALUE_EXTRACT_NOTE = (
    "The requirement sets a minimum value: if the page states the value of the order / contract, quote the TOTAL "
    "(grand total, total contract / order value, with its figure exactly as printed), not only a component line, a "
    "yearly instalment or a security / bank-guarantee amount.\n")
# only for a row with a minimum value (judge message)
VALUE_JUDGE_NOTE = (
    "MINIMUM VALUE: a project's value is its award's total (LoI / work order / purchase order / original contract, "
    "all components); a later renewal, extension, O&M, AMC or support contract of the same project is a smaller part "
    "of it and never replaces the award's value. Code checks the quoted amounts.\n")
# roles that place a project in time; 'reference' dates (letters, e-mails, tenders, 'Ref ... dated') never do
ACTIVITY_ROLES = {"start", "award", "end"}
AWARD_DOCS = {"Work Order", "LOI", "Contract", "Agreement", "Purchase Order", "Acceptance of Tender-cum-Order",
              "Acceptance of Quotation-cum-Order", "Addendum"}
# a completion-type document's own date is the date by which it proves the work was done
DONE_DOCS = {"Completion Certificate", "Go-live Certificate", "Client Testimonial"}
AWARD_OR_COMPLETION = AWARD_DOCS | DONE_DOCS
MAX_DATE_DOCS = 2


def _read(ctx: Ctx, doc_id: str, value: bool = False) -> tuple[dict, dict[int, str]]:
    """Pages read from a proof document; for a row with a minimum value an award document is read further (the
    price schedule of a multi-year agreement is often after page 4)."""
    return ctx.doc(doc_id, pages="1-10", max_chars=16000) if value else ctx.doc(doc_id, pages="1-4", max_chars=7000)


def _read_for(ctx: Ctx, crit: dict, text: str, doc: dict) -> tuple[dict, dict[int, str]]:
    """The pages of a proof document read for this requirement: all of a short one; of a long one the first pages and
    those that hold most of the requirement's words, wherever they stand (pages.py)."""
    value = bool(min_value(text)) and doc.get("document_type") in AWARD_DOCS
    about, pages = _read(ctx, doc["id"], value=value)
    if len(about.get("_pages_available") or []) <= len(pages):
        return about, pages
    about, whole = PG.whole_text(ctx, doc["id"])
    if named := other_names(text):
        crit = {**crit, "search_keywords": list(crit.get("search_keywords") or []) + named}
    return about, {n: whole[n] for n in PG.choose(crit, text, whole, value=value)}


def _extract(ctx: Ctx, crit: dict, text: str, doc: dict, project: dict | None, bag: EvidenceBag) -> list[str]:
    return _keep_facts(_ask_facts(ctx, crit, text, doc, project), project, bag)


def _ask_facts(ctx: Ctx, crit: dict, text: str, doc: dict, project: dict | None) -> tuple[dict, dict[int, str], Any]:
    meta, pages = _read_for(ctx, crit, text, doc)
    if not pages:
        return meta, pages, None
    meta.setdefault("project_title", (project or {}).get("title"))
    meta.setdefault("client_name", (project or {}).get("client"))
    body = "\n\n".join(f"=== Page {n} ===\n{t}" for n, t in sorted(pages.items()))[:30000]
    value_note = VALUE_EXTRACT_NOTE if min_value(text) else ""
    got = ctx.llm.json_call(
        "extract", EXTRACT_SYSTEM,
        f"{_tender_context(ctx, text)}Tender requirement: {text}\n{value_note}\nDocument: {meta.get('file_name')} ({meta.get('document_type')}, client "
        f"{meta.get('client_name')}, project {meta.get('project_title')})\n\n{body}",
        max_tokens=1500, section=crit.get("id"))
    return meta, pages, got


_CV_STRONG = re.compile(r"curriculum\s+vitae|\bbio-?\s?data\b|c[ae]r+ier\s+objective|(?:(?:father|husband)'?s?\s+name|marital\s+status|date\s+of\s+birth)\s*[:|\-]|"
                        r"proposed\s+(?:position|role)\s*(?:/|:|for)|name\s+of\s+(?:the\s+)?(?:expert|staff\s+member)|technical\s+skills\s*:", re.I)
_CV_SIGNS = [re.compile(x, re.I) for x in (
    r"curriculum\s+vitae|\bbio-?\s?data\b|\br[eé]sum[eé]\b", r"c[ae]r+ier\s+(?:objective|summary|profile)", r"(?:(?:father|husband)'?s?\s+name|marital\s+status|date\s+of\s+birth)\s*[:|\-]",
    r"(?:technical|key)\s+skills|skill\s+set|professional\s+summary", r"(?:work|professional|employment)\s+(?:experience|record|history)",
    r"proposed\s+(?:position|role)|name\s+of\s+(?:the\s+)?(?:expert|staff)", r"\bb\.?\s?e\.?\s*\(|\bm\.?c\.?a\b|\bh\.?s\.?c\b|\bs\.?s\.?c\b|cgpa",
    r"\brole\s*(?:(?:&|and)\s*responsibilit\w+)?\s*:", r"currently\s+working|previously\s+work", r"mobile\s+no\.?[^\n]{0,40}\n?[^\n]{0,30}e-?mail")]


def cv_page(text: str) -> bool:
    """A page of a staff member's CV annexed to a contract: what stands there is the firm's own account of its people's work,
    never the client's word about a project."""
    return bool(_CV_STRONG.search(text or "")) and sum(bool(rx.search(text)) for rx in _CV_SIGNS) >= 3


def _keep_facts(asked: tuple[dict, dict[int, str], Any], project: dict | None, bag: EvidenceBag) -> list[str]:
    meta, pages, got = asked
    ids = []
    for f in (got or {}).get("facts") or []:
        if not isinstance(f, dict) or not f.get("quote"):
            continue
        page = f.get("page") if isinstance(f.get("page"), int) else None
        eid = bag.add_quote(meta, pages, str(f["quote"]), page=page, extracted_by="llm", fact=str(f.get("fact") or ""),
                            supports=str(f.get("aspect") or ""), values={"project_id": (project or {}).get("id")})
        if eid and cv_page(pages.get(next(e["page"] for e in bag.items if e["id"] == eid)) or ""):
            item = next(e for e in bag.items if e["id"] == eid)
            bag.items.remove(item)
            bag.rejected.append({**{k: item.get(k) for k in ("pms_doc_id", "file_name", "document_type", "project_title", "client")}, "claimed_page": item["page"],
                                 "quote": item["quote"][:300], "fact": item["fact"], "extracted_by": "llm", "project_id": (project or {}).get("id"),
                                 "reason": f"a staff CV annexed to the paper ({item['file_name']} p.{item['page']}): the firm's own account, not the client's"})
            eid = None
        if eid:
            ids.append(eid)
    return ids


# the order's own date printed next to its number on the order itself: 'PO No. 4500012345 Dt. 05.01.2024', 'Work Order
# No. WO/12/2024 Dtd. 12-03-2024', 'LoI No. 7, dated 3rd March 2025'; or labelled 'Order Date: 12.03.2024'. An offer,
# quotation or reference date ('Offer Dated 04-02-2025', 'Date. : 04/02/2025' under 'Party Ref') is not the order's.
_ORDER_NOUN = (r"(?:P\.?\s*O\.?|W\.?\s*O\.?|Work\s*Order|Purchase\s*Order|Supply\s*Order|Service\s*Order|LO[IA]|"
               r"Letter\s+of\s+(?:Intent|Award|Acceptance)|Agreement|Contract)")
_ORDER_NO_DATED = re.compile(_ORDER_NOUN + r"\s*(?:No|N0|Number|#)\.?\s*[:.\-]?\s*[A-Za-z0-9/().\-_ ]{1,40}?[,;]?\s*"
                             r"(?:Dt|Dtd|Dated|Date)\b\.?\s*[:.\-]?\s*$", re.I)
# 'Dt.12-03-2024': a date glued to the abbreviation (the general date token wants a space or line start before it)
_GLUED_DATE = re.compile(r"(?:(?<=Dt\.)|(?<=Dtd\.)|(?<=DT\.)|(?<=DTD\.))\d{1,2}[./-]\d{1,2}[./-](?:19|20)\d{2}(?!\d|[/.-]\d)")
_ORDER_DATE_LABEL = re.compile(r"\b(?:" + _ORDER_NOUN + r"|Order)\s+Date\s*[:.\-]?\s*$", re.I)


def order_date_facts(text: str) -> list[dict[str, Any]]:
    """[{date, role: 'award', quote}] for an order's own date printed on it next to its number ('PO No. ... Dt. ...')
    or under an 'Order Date' label: formats the general date labels (patterns.date_facts) do not read. The quote is
    the exact page substring (label, number and date)."""
    out = []
    tokens = [(m, P._token_date(m)) for m in P.DATE_TOKEN.finditer(text or "")]
    tokens += [(m, P.parse_date(m.group(0))) for m in _GLUED_DATE.finditer(text or "")]
    for m, value in sorted(tokens, key=lambda t: t[0].start()):
        if not value:
            continue
        line = text[max(0, m.start() - 90):m.start()].split("\n")[-1]
        label = _ORDER_NO_DATED.search(line)
        if not label:
            before = text[max(0, m.start() - 40):m.start()]
            label = _ORDER_DATE_LABEL.search(before)
            line = before
        if label:
            start = m.start() - (len(line) - label.start())
            out.append({"date": value, "role": "award", "quote": text[start:m.end()].strip()})
    return out


_MONTHS = ("january february march april may june july august september october november december jan feb mar apr jun jul aug sep "
           "sept oct nov dec").split()
# '(... called the "Contract") is made the 1oth day of the month of febaucdry, 2026 between': the year is printed clearly
_MADE_IN = re.compile(r"\b(?:contract|agreement)\b[^.]{0,60}?\b(?:made|executed|entered\s+into)\b[^.]{0,40}?day\b[^.\d]{0,24}?"
                      r"([A-Za-z]{3,12})\s*[,.]?\s*(20\d{2})(?!\d)", re.I)


def made_in_year(text: str) -> list[dict[str, Any]]:
    """[{year, quote}] from the sentence that says when a contract was made, when its month is misread by the scan but its
    year is not. A blank ('day of ______, 2025') is an unsigned form and gives nothing; a readable month is a date."""
    out = []
    for m in _MADE_IN.finditer(text or ""):
        if m.group(1).lower() not in _MONTHS and m.group(1).lower() not in ("the", "month", "this") \
                and not re.search(r"_{3,}|\.{4,}", m.group(0)):
            out.append({"year": int(m.group(2)), "quote": m.group(0).strip()})
    return out


# the day of a registration, a licence, a guarantee or the tender, printed near the paper's own date
_NOT_ITS_OWN_DATE = re.compile(r"\bReg(?:d|n|istration)?\b\.?\s*(?:No|:)|licen[cs]e|guarant|\be-?tender\b|\bRFP\b|quotation", re.I)


def _dates(ctx: Ctx, doc: dict, project: dict | None, bag: EvidenceBag, continues: str | None = None) -> list[str]:
    """Quote-backed, role-labelled dates printed on a document (patterns only). ``continues``: the project this
    document's order continues (a later O&M / maintenance / extension order of it)."""
    meta, pages = _read(ctx, doc["id"])
    meta.setdefault("project_title", (project or {}).get("title"))
    meta.setdefault("client_name", (project or {}).get("client"))
    ids = []
    for n, t in sorted(pages.items()):
        found = date_facts(t)
        if meta.get("document_type") in AWARD_DOCS:  # the order's own date next to its number ('PO No. ... Dt. ...')
            have = {(d["date"], d["role"]) for d in found}
            found += [d for d in order_date_facts(t) if (d["date"], "award") not in have
                      and (d["date"], "document") not in have]
        for d in found:
            eid = bag.add_quote(meta, pages, d["quote"], page=n, extracted_by="pattern",
                                fact=f"{d['role']} date {d['date'].isoformat()}", supports="dates",
                                values={"project_id": (project or {}).get("id"), "date": d["date"].isoformat(),
                                        "role": d["role"], "document_type": meta.get("document_type"),
                                        **({"continues": continues} if continues else {})})
            if eid:
                ids.append(eid)
        # the other text of the page (PMS's own) may still hold the label the better one lost ('No. CTN/2023-24/ Date: 22-09-2023'
        # on one line): its dates count too, where both texts read the same day
        other = (meta.get(PMS_PAGES) or {}).get(n)
        if other and other != t:
            days: dict[date, str] = {}
            for m in P.DATE_TOKEN.finditer(t):
                if (v := P._token_date(m)) and v not in days:
                    days[v] = " ".join(t[max(0, m.start() - 75):m.start()].split())
            referred = {d["date"] for d in found if d["role"] == "reference"}
            record = _when(meta.get("document_date"))
            have_days = {(d["date"], d["role"]) for d in found}
            more = date_facts(other) + (order_date_facts(other) if meta.get("document_type") in AWARD_DOCS else [])
            for d in more:
                if (d["date"], d["role"]) in have_days or d["date"] not in days or (d["role"] == "award" and (d["date"], "document") in have_days):
                    continue
                if d["date"] in referred or _NOT_ITS_OWN_DATE.search(days[d["date"]]) or \
                        (record and abs((record - d["date"]).days) > 5 * 366):  # another paper's date, or a slip of the pen
                    continue
                have_days.add((d["date"], d["role"]))
                eid = bag.add_quote(meta, {n: other}, d["quote"], page=n, extracted_by="pattern",
                                    fact=f"{d['role']} date {d['date'].isoformat()}", supports="dates",
                                    values={"project_id": (project or {}).get("id"), "date": d["date"].isoformat(),
                                            "role": d["role"], "document_type": meta.get("document_type"),
                                            **({"continues": continues} if continues else {})})
                if eid:
                    ids.append(eid)
        for d in made_in_year(t) if meta.get("document_type") in AWARD_DOCS else []:
            bag.add_quote(meta, pages, d["quote"], page=n, extracted_by="pattern", supports="dates",
                          fact=f"made in {d['year']}; the scan does not show day and month clearly",
                          values={"project_id": (project or {}).get("id"), "made_in": d["year"],
                                  "document_type": meta.get("document_type")})
    return ids


JUDGE_SYSTEM = (
    "You are a strict tender evaluator. The requirement describes a kind of past work. First list the attributes the "
    "requirement actually states (never add one it does not state, never one that is 'not specified'): type of work, "
    "type of client, scale, named features, systems or standards. Mark an attribute core=true when it defines the "
    "experience asked for (the type of work; the type of client if named; the named systems, standards or minimum "
    "scale that are the point of the criterion), core=false for secondary details. Do NOT list years of experience, "
    "the look-back period or the proof format: code checks those from quote-backed dates and document types (also "
    "'N years of professional practice or equivalent experience'). If the message lists ALTERNATIVES, list them as "
    "ONE attribute with an 'options' array (any one option satisfies it). If it lists things EACH ASKED, list them "
    "likewise as ONE attribute with an 'options' array; there every option is asked, so judge each option on its "
    "own. Give each listed group its own attribute; never merge two groups into one attribute. Then group the "
    "verified evidence by project and, for EACH project, give:\n"
    "- 'work_type': compare at the level of generality the requirement uses. If it names a BROAD category (e.g. "
    "'software development', 'IT systems'), any genuine member of it is 'same' (an ERP, core-banking, portal or app "
    "the bidder designed and built is software development). If it names a SPECIFIC system type (e.g. "
    "'institutional website', 'building-plan scrutiny system'), only that type is 'same' and a neighbouring system "
    "is 'close' (an e-auction or financial-inclusion portal for an 'institutional website'; an ERP with a web front "
    "end for a 'website'). For website requirements any website or portal people use in a browser is a website. "
    "Supply, licence resale, hosting or AMC/maintenance alone is NOT development: 'different' for a development "
    "requirement. Work outside the requirement's field (e.g. IT work for a housekeeping requirement) is 'different'.\n"
    "- 'client_type': one of govt (ministry, department, government project unit), psu (public sector undertaking), "
    "govt_company (company owned by a government, e.g. a state 'Nigam Ltd' or 'Corporation Ltd'), private, "
    "cooperative, educational, ngo, international, unknown.\n"
    "- 'shows' / 'missing': the numbers of the attributes its quotes clearly show / do not show.\n"
    "- 'options_shown': {\"<attribute number>\": [{\"option\": \"<one option exactly as listed>\", \"quoted_as\": "
    "\"<the words in the quote that show it>\"}]}, with EVERY option of the attribute that its quotes show (not "
    "only the first), for every attribute that has options. Judge each option exactly as written; do not carry a "
    "word from one option to another, and do not reject an option because the client is government-owned (report client_type; "
    "code applies any exclusion). Use a named option (e.g. 'ERP') only if the quote names it; otherwise use a "
    "catch-all option such as 'other ...' with the quoted words.\n"
    "Judge only from the quotes; never assume what is not quoted. Keep reasons under 30 words. Reply with JSON "
    "{\"attributes\": [{\"n\": 1, \"text\": \"...\", \"core\": true, \"options\": [\"...\"]}], \"projects\": "
    "[{\"project\": \"<title or client>\", \"evidence_ids\": [\"...\"], \"work_type\": \"same|close|different\", "
    "\"client_type\": \"...\", \"shows\": [1], \"missing\": [2], \"options_shown\": {\"2\": [{\"option\": \"...\", "
    "\"quoted_as\": \"...\"}]}, \"reason\": \"...\"}], \"summary\": \"<2 sentences>\"}")


_SIMILAR = re.compile(r"\b(?:similar|related|same\s+nature|such)\b", re.I)


def _tender_context(ctx: Ctx, text: str | None = None) -> str:
    """What the tender is for, so that 'similar services' means similar to THIS tender's work. Only for requirements
    that say 'similar' / 'related': a generic one ('8 years of experience in software development') is judged
    against its own words, not narrowed to the tender's scope."""
    if text is not None and not _SIMILAR.search(text):
        return ""
    t = ctx.tender or {}
    title, brief = t.get("title") or "", t.get("executive_brief") or ""
    if not title and not brief:
        return ""
    return (f"This tender is for: {title}. {brief[:400]}\n'Similar' / 'related' work in the requirement means work "
            "similar to THIS tender's scope, not to the bidder's own line of business. If the requirement does not "
            "itself say what kind of work is similar, the type-of-work attribute is the kind of work this tender's "
            "scope is for, named at the level of its system or service category (e.g. 'ERP software development', "
            "'mobile app development', 'cloud hosting and O&M'), without this tender's own client, sector, programme "
            "or module names; that kind of system or service done for another client or sector is 'same'.\n\n")


_WT_ORDER = {"different": 0, "close": 1, "part": 2, "same": 3}


def merge_readings(first: dict, second: dict, bag: EvidenceBag) -> dict:
    """Two readings of the same evidence against the same attributes, merged per project and per attribute: an
    attribute counts as shown only if BOTH readings show it, the work type is the more cautious one, and an
    alternative counts only if both name it. A project only one reading lists is kept with nothing shown. The merge itself
    never shows more than either reading; what only ONE reading sees is kept beside it under 'wide' (unless both call the
    work different): assess uses it for a project that would be dropped otherwise, at most as possible, never counted."""
    by_id = {e["id"]: e for e in bag.items}

    def pid_of(jp: dict) -> str | None:
        pids = [(by_id.get(i, {}).get("values") or {}).get("project_id") for i in jp.get("evidence_ids") or []]
        pids = [x for x in pids if x]
        return max(dict.fromkeys(pids), key=pids.count) if pids else None

    def key(jp: dict) -> tuple:
        return (pid_of(jp), frozenset(jp.get("evidence_ids") or []))

    others = [jp for jp in second.get("projects") or [] if isinstance(jp, dict)]
    out = []
    used: list[dict] = []

    def wide(a: dict | None, b: dict | None) -> dict | None:
        """What at least one of the two readings sees, with the words for the doubt; None when both say 'different work'."""
        both = [x for x in (a, b) if x is not None]
        yes = [x for x in both if str(x.get("work_type") or "different") in ("same", "close", "part")]
        if not yes:
            return None
        said = [" ".join(str(x.get("reason") or "").split())[:160] for x in (a or {}, b or {})]
        if len(both) == 1:
            doubt = f"only one of the two readings lists it ('{said[0] or said[1]}')"
        elif len(yes) == 1:
            no = b if yes[0] is a else a
            doubt = (f"the two readings disagree: one calls it the {'same' if yes[0].get('work_type') == 'same' else 'a related'} work "
                     f"('{' '.join(str(yes[0].get('reason') or '').split())[:160]}'), the other a different one "
                     f"('{' '.join(str(no.get('reason') or '').split())[:160]}')").replace("the a related", "a related")
        else:
            doubt = "the two readings do not see the same parts of what is asked"
        opts: dict[str, list] = {}
        for x in yes:
            for n, entries in (x.get("options_shown") or {}).items():
                opts.setdefault(str(n), []).extend(entries if isinstance(entries, list) else [entries])
        kinds = [str(x.get("work_type")) for x in yes]
        return {**yes[0], "work_type": max(kinds, key=lambda w: _WT_ORDER.get(w, 0)), "options_shown": opts, "doubt": doubt,
                "shows": sorted({int(n) for x in yes for n in x.get("shows") or [] if str(n).isdigit()}),
                "evidence_ids": list(dict.fromkeys(i for x in both for i in x.get("evidence_ids") or []))}

    for jp in first.get("projects") or []:
        if not isinstance(jp, dict):
            continue
        k = key(jp)
        twin = next((o for o in others if (k[0] and pid_of(o) == k[0]) or (k[1] & frozenset(o.get("evidence_ids") or []))),
                    None)
        m = dict(jp)
        used.append(twin) if twin is not None else None
        m["wide"] = wide(jp, twin)
        if twin is None:
            m.update(shows=[], options_shown={}, work_type="different",
                     reason=f"{jp.get('reason') or ''} [only one reading listed this project]")
        else:
            m["shows"] = sorted({int(x) for x in jp.get("shows") or [] if str(x).isdigit()} &
                                {int(x) for x in twin.get("shows") or [] if str(x).isdigit()})
            a, b = str(jp.get("work_type") or "different"), str(twin.get("work_type") or "different")
            m["work_type"] = min((a, b), key=lambda w: _WT_ORDER.get(w, 0))
            opts = {}
            for n, entries in (jp.get("options_shown") or {}).items():
                other = (twin.get("options_shown") or {}).get(n) or (twin.get("options_shown") or {}).get(str(n)) or []
                names = {str(e.get("option") if isinstance(e, dict) else e) for e in other}
                keep = [e for e in entries if str(e.get("option") if isinstance(e, dict) else e) in names]
                if keep:
                    opts[n] = keep
            m["options_shown"] = opts
            m["evidence_ids"] = list(dict.fromkeys((jp.get("evidence_ids") or []) + (twin.get("evidence_ids") or [])))
        out.append(m)
    for o in others:  # listed by the second reading only
        if not any(o is u for u in used) and (w := wide(None, o)):
            out.append({**o, "shows": [], "options_shown": {}, "work_type": "different", "wide": w})
    return {**first, "projects": out, "summary": first.get("summary")}


def pick_cautious(results: list[dict]) -> dict:
    """Several judge readings of the same evidence: the most cautious verdict wins; disagreement is flagged."""
    order = {UTV: 0, PARTIAL: 1, MEETS: 2}
    best = min(results, key=lambda r: order.get(r["verdict"], 0))
    if len({r["verdict"] for r in results}) > 1:
        best["needs_review"] = best["needs_review"] + [
            "two judge readings disagree (" + " vs ".join(r["verdict"] for r in results) + "): the more cautious "
            "verdict is used"]
        best["decided_by"] = "rule+llm"
    best["readings"] = [r["verdict"] for r in results]
    return best


def _judge(ctx: Ctx, crit: dict, text: str, bag: EvidenceBag, ids: list[str], alts: dict | None,
           reverse: bool = False, fixed_attrs: list[dict] | None = None) -> dict | None:
    items = [e for e in bag.items if e["id"] in ids]
    items.sort(key=lambda e: (str(e.get("project_title") or e.get("file_name")), e["id"]), reverse=reverse)
    listing = "\n".join(
        f"[{e['id']}] project: {e.get('project_title')} | client: {e.get('client')} | {e.get('document_type')} "
        f"{e.get('file_name')} p.{e.get('page')}\n    fact: {e.get('fact')}\n    quote: \"{e['quote'][:350]}\""
        for e in items)
    alt_line = VALUE_JUDGE_NOTE if (value_threshold(text) or count_options(text)) else ""
    for lst in requirement_lists(text, alts):  # the 'or' list first, then the 'and' / slash lists
        if lst["mode"] == "all":
            alt_line += ("EACH ASKED (every one of these is asked; judge each one): " + " | ".join(lst["options"])
                         + ("\n  These may come from DIFFERENT projects: rate each project's 'work_type' against "
                            "the one(s) it shows, so a project that does one of them is not 'different' because it "
                            "does not do the others." if lst.get("scope") == "bidder" else "") + "\n")
        else:
            alt_line += "ALTERNATIVES (any one satisfies): " + " | ".join(lst["options"]) + "\n"
    if fixed_attrs:  # the second reading answers the same questions as the first
        alt_line += ("Use EXACTLY these attributes (same numbers, texts, core flags and options); do not add, drop, "
                     "merge or renumber any, and return them unchanged in 'attributes': "
                     + json.dumps([{k: a.get(k) for k in ("n", "text", "core", "options")} for a in fixed_attrs],
                                  ensure_ascii=False) + "\n")
    return ctx.llm.json_call(
        "judge", JUDGE_SYSTEM, f"{_tender_context(ctx, text)}Requirement: {text}\n{alt_line}\nVerified evidence:\n{listing}",
        # the answer grows with projects x options: a fixed 3000-token cap cut a 60-item answer off mid-JSON
        model=ctx.llm.judge_model, max_tokens=min(8000, 2500 + 60 * len(items)), section=crit.get("id"))


# Asked only when no project counts: the judge names a contract by its main work, so a duty of it ('the vendor shall
# also set up the control room') is lost. The answer can lift a row to Partially Meets, never higher (assess: 'part').
DUTY_SYSTEM = (
    "You read quotes from a bidder's past contracts, orders and certificates. A tender requirement asks for one kind of "
    "work. The main work of each contract is another one, but a contract can hold the asked work as one of its duties. "
    "Find the quotes that THEMSELVES state that the bidder (vendor, company, contractor, service provider) shall do, or "
    "has done, exactly the asked work. Not such a quote: one that only mentions the asked thing, uses it, connects to it, "
    "monitors through it, leaves it to the client or somebody else, or states a similar but different work. Usually no "
    "quote qualifies; then return an empty list. When the requirement asks for several works or clients, a contract is "
    "judged as one of them. Reply with JSON {\"duties\": [{\"evidence_id\": \"...\", \"words\": \"<the words of the quote "
    "that state the duty, copied exactly>\", \"shows\": [<numbers of the attributes these words show>]}]}")


def _duties(ctx: Ctx, crit: dict, text: str, bag: EvidenceBag, reading: dict) -> dict[str, set[int]]:
    """{evidence id: attribute numbers} for the quotes that state the asked work as a duty of a contract the judge named
    by another main work. Two readings in opposite orders; only what both find, with words that stand in the quote."""
    attrs = parse_attributes(reading.get("attributes"))
    others = [i for jp in reading.get("projects") or [] if isinstance(jp, dict)
              and str(jp.get("work_type") or "different") != "same" for i in jp.get("evidence_ids") or []]
    by_id = {e["id"]: e for e in bag.items}
    items = [by_id[i] for i in dict.fromkeys(others) if i in by_id and by_id[i].get("extracted_by") == "llm"]
    if not attrs or not items:
        return {}
    valid = {a["n"] for a in attrs}

    def ask(order: list[dict]) -> dict[str, set[int]]:
        listing = "\n".join(f"[{e['id']}] {e.get('document_type')} of {e.get('client')}, main work: {e.get('project_title')}"
                            f"\n    quote: \"{e['quote'][:350]}\"" for e in order)
        got = ctx.llm.json_call(
            "duties", DUTY_SYSTEM, f"{_tender_context(ctx, text)}Requirement: {text}\nAttributes: "
            + json.dumps([{k: a[k] for k in ("n", "text", "options")} for a in attrs], ensure_ascii=False)
            + f"\n\nQuotes:\n{listing}", model=ctx.llm.judge_model, max_tokens=1200, section=crit.get("id"))
        out: dict[str, set[int]] = {}
        for d in (got or {}).get("duties") or []:
            if not isinstance(d, dict) or d.get("evidence_id") not in by_id:
                continue
            words = _plain(str(d.get("words") or ""))
            shows = {int(x) for x in d.get("shows") or [] if str(x).strip().isdigit()} & valid
            if len(words.split()) >= 4 and words in _plain(by_id[d["evidence_id"]]["quote"]) and shows:
                out[d["evidence_id"]] = shows
        return out

    first = ask(items)
    second = ask(items[::-1]) if first else {}
    return {i: first[i] & second[i] for i in first if i in second and first[i] & second[i]}


def _plain(s: str) -> str:
    return " ".join(re.findall(r"\w+", s.lower()))


def with_duties(reading: dict, duties: dict[str, set[int]], bag: EvidenceBag) -> dict:
    """The reading with each project that holds such a duty marked work_type 'part' and showing what the duty shows."""
    pid = {e["id"]: (e.get("values") or {}).get("project_id") for e in bag.items}
    projects = []
    for jp in reading.get("projects") or []:
        ids = list(jp.get("evidence_ids") or []) if isinstance(jp, dict) else []
        own = {pid.get(i) for i in ids} - {None}
        hit = [i for i in duties if i in ids or pid.get(i) in own]
        if hit and str(jp.get("work_type") or "different") != "same":
            jp = {**jp, "work_type": "part", "evidence_ids": list(dict.fromkeys(ids + hit)),
                  "shows": sorted({int(x) for x in jp.get("shows") or [] if str(x).isdigit()}.union(*(duties[i] for i in hit)))}
        projects.append(jp)
    return {**reading, "projects": projects}


_PROOF_COMPLETION = re.compile(r"completion|client certificate|testimonial|go-?\s*live|performance certificate|"
                               r"satisfactory\s+(?:completion|performance)", re.I)
# 'N years of experience'; 'N years of professional practice (or equivalent experience)' is the same check: the
# bidder's years, counted in code (scope=bidder, check=code), never asked of a project
_YEARS = re.compile(r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty)"
                    r"\s*(?:\(\s*\d+\s*\))?\s+years?['’]?\s+(?:of\s+)?(?:relevant\s+|working\s+)?"
                    r"(?:experience|(?:professional\s+)?practice)", re.I)
# a completion-type document whose own words say the work (go-live, completion) is still to come
PENDING = re.compile(r"\bwill\s+(?:perform|complete|carry\s+out|do)\s+(?:the\s+)?(?:go[\s-]*live|completion|"
                     r"implementation)|\bwill\s+go[\s-]*live\b|\bgo[\s-]*live\s+(?:is\s+)?(?:pending|awaited|"
                     r"scheduled)|\b(?:yet|still)\s+to\s+(?:go[\s-]*live|be\s+(?:completed|implemented|live))|"
                     r"\bexpected\s+to\s+(?:go[\s-]*live|be\s+(?:completed|live))\b|\bunder\s+implementation\b|"
                     r"\bimplementation\s+(?:is\s+)?(?:in\s+progress|under\s+way|underway|ongoing|pending)\b|"
                     r"\b(?:UAT|go[\s-]*live|roll[\s-]*out|migration)\s+(?:is\s+)?(?:in\s+progress|pending|awaited|yet\s+to)",
                     re.I)


_AS_OF = re.compile(r"\b(?:as\s+(?:of|on)|by|before|till|until|up\s*to)\s+(?:the\s+)?(\d{1,2}(?:st|nd|rd|th)?[./\s-]+"
                    r"(?:\d{1,2}|[A-Za-z]{3,9})[./,\s-]+\d{2,4}|[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})", re.I)


def status_date(text: str) -> date | None:
    """The date a status is asked at ('live in 20 banks as of 31.12.2025', 'as on 31.03.2026')."""
    m = _AS_OF.search(text or "")
    return P.parse_date(m.group(1)) if m else None


# 'N projects (including cloud-based ERP implementation)', '... including one for a PSU / Govt department': what the
# SET of projects must include, not a property of every project
_INCLUDING = re.compile(r"\(\s*including\s+(?:at\s+least\s+)?(?:one\s+|1\s+|a\s+)?([^)]{3,120})\)|"
                        r"\b(?:(?:including|of\s+which)\s+(?:at\s+least\s+)?(?:one|1|a|an)|along\s+with\s+(?:at\s+least\s+)?"
                        r"(?:one|1))\s+(?:\(\s*\d\s*\)\s*)?"
                        r"(?:project|work|assignment|order|client|implementation)?\s*(?:for|of|with|in|from|at)?\s*"
                        r"([^;]{3,160})", re.I)


# 'should have experience of A and must have experience of B for at least 2 clients': two experience clauses, only
# one of which is counted. The uncounted one (A) is a condition of the bidder's work as a whole (any one project
# shows it), not of every counted project.
_AND_MODAL = re.compile(r"\s+(?:and|&)\s+(?:also\s+)?(?:(?:the\s+)?(?:bidder|firm|agency|company|tenderer)\s+)?"
                        r"(?:must|should|shall)\s+(?:also\s+)?(?:have|possess)\b", re.I)
_EXPERIENCE_OF = re.compile(r"\b(?:have|possess)\s+(?:the\s+|an?\s+|prior\s+|proven\s+|relevant\s+)?experiences?\s+"
                            r"(?:of|in|on|with)\s+", re.I)


def _uncounted_clause(text: str) -> str | None:
    for sentence in re.split(r"(?<=[.;])\s+", text or ""):
        m = _AND_MODAL.search(sentence)
        if not m:
            continue
        left, right = sentence[:m.start()], sentence[m.start():]
        counted_left, counted_right = bool(required_counts(left)), bool(required_counts(right))
        if counted_left == counted_right:
            continue
        free = right if counted_left else left
        e = _EXPERIENCE_OF.search(free)
        if not e:
            continue
        got = WINDOW_RX.split(free[e.end():])[0]
        got = re.sub(r"\s+(?:during|in|within|over)(?:\s+the)?\s*$", "", got).strip(" ,;.")
        if len(got) >= 3:
            return " ".join(got.split())
    return None


def set_condition(text: str) -> str | None:
    """What the SET of projects must include ('including one for a PSU'), or an uncounted experience clause next
    to a counted one ('experience of working on cross platforms and ... for at least 2 clients')."""
    m = _INCLUDING.search(text or "")
    if not m:
        return _uncounted_clause(text)
    got = re.split(r"\.\s+(?=[A-Z])|\.$", m.group(1) or m.group(2))[0]
    return " ".join(got.split()) or None


def _overlap(a: str, b: str) -> float:
    ta = {w for w in re.findall(r"[a-z]{3,}", a.lower()) if w not in _STOP}
    tb = {w for w in re.findall(r"[a-z]{3,}", b.lower()) if w not in _STOP}
    return len(ta & tb) / max(1, min(len(ta), len(tb))) if ta and tb else 0.0


_AWARD_PAPER = r"work\s+orders?|\bLOIs?\b|letters?\s+of\s+(?:intent|award)|contracts?|purchase\s+orders?|agreements?"


def needs_completion_proof(proof: str | None) -> bool:
    """Must a project show completed work (completion / go-live / client certificate)? Yes by default: experience is
    work done, and an LoI or work order proves award only. No when the tender's proof list accepts award documents
    ('work orders / LOIs / completion certificates' are alternatives). 'work order & certificate for go-live' asks
    for both."""
    proof = proof or ""
    award = re.search(r"work\s+orders?|\bLOIs?\b|letters?\s+of\s+(?:intent|award)|contracts?|purchase\s+orders?|agreements?", proof, re.I)
    if not _PROOF_COMPLETION.search(proof):
        # experience means work done: an LoI / work order proves award, not completion, unless the tender's own proof
        # list accepts award documents
        return not award
    award = re.search(r"work\s+orders?|\bLOIs?\b|letters?\s+of\s+(?:intent|award)|contracts?|purchase\s+orders?|agreements?", proof, re.I)
    if not award:
        return True
    choices = [c for c in re.split(r"\bOR\b|\bor\b(?=\s+(?:\(?\w{1,3}[.)]))|(?:^|[\s:;,])\(?(?:\d{1,2}|[a-hA-H]|[ivx]{1,4})[.)]\s+|;|\n", proof)
               if c and re.search(_AWARD_PAPER + "|" + _PROOF_COMPLETION.pattern, c, re.I)]
    if len(choices) > 1 and re.search(r"(?i:\bany\s+(?:one|1)\s+of\b|\beither\b)|\bOR\b", proof):
        # numbered or 'OR' choices: the award is enough only where one of the choices is an order with no certificate beside it
        return not any(re.search(_AWARD_PAPER, c, re.I) and not re.search(r"certificat|" + _PROOF_COMPLETION.pattern, c, re.I) for c in choices)
    return bool(re.search(r"(?:orders?|\bLOIs?\b|contracts?|agreements?)\s*(?:&|\+|\bplus\b|and|along\s+with|with|against)\s*(?:\w+\s+){0,2}?(?:work\s+)?"
                          r"(?:completion|certificate|go-?\s*live|client|performance)|\b(?:completion|go-?\s*live)[^.;]{0,30}(?:&|\+|\bplus\b|\band\b|along\s+with)"
                          r"[^.;]{0,20}(?:orders?|contracts?|agreements?)|\border\s+alone\b|(?:work\s+orders?|\bLOIs?\b|contracts?)\s*(?:&|\+|\bplus\b|and|along\s+with|with)\s*(?:the\s+|a\s+)?(?:work\s+)?"
                          r"(?:completion|certificate|go-?\s*live|client|performance)", proof, re.I))


_WORK_DONE = re.compile(r"\b(?:have|has|having|had)\s+(?:\w+\s+){0,2}?(?:implemented|completed|executed|delivered|commissioned|developed|deployed|"
                        r"installed|set\s*-?\s*up|carried\s+out|undertaken\s+and\s+completed)\b|\bsuccessful(?:ly)?\s+(?:implement|complet|execut|deliver|"
                        r"commission|deploy)\w*", re.I)
_ORDER_ENOUGH = re.compile(r"\b(?:received|awarded|been\s+awarded|secured|obtained)\b[^.;]{0,60}\b(?:orders?|contracts?|projects?|works?)\b|\bon-?going\b|"
                           r"\bin\s+progress\b|\bunder\s+(?:execution|implementation)\b", re.I)


WORK_STATE_SYSTEM = (
    "You read one condition of a tender about a bidder's past work. Decide which state of that work it asks for. \"finished\": its words say "
    "the work must have been done (completed, implemented, executed, supplied, successfully delivered ...), or it says that ongoing work or "
    "orders in hand do not count. \"unfinished_accepted\": its words accept work that is still going on or in hand, or it asks only that an "
    "order or contract was received or awarded. \"not_said\": it only asks for experience of some work. Words about the age of the company, "
    "financial years, registrations, certificates, or the client still using or supporting the finished system do not decide. Copy the words "
    "that decide exactly from the condition. Reply with JSON {\"state\": \"finished\"|\"unfinished_accepted\"|\"not_said\", \"words\": \"...\"}.")


def work_state(text: str) -> str:
    """'unfinished_accepted' | 'finished' | 'not_said', by the usual wordings."""
    text = _YEARS_DONE.sub("", text or "")
    if _ORDER_ENOUGH.search(text):
        return "unfinished_accepted"
    return "finished" if _WORK_DONE.search(text) else "not_said"


# 'in the last completed financial year', 'having completed five years': about time, not about the work
_YEARS_DONE = re.compile(r"\bcompleted\s+(?=(?:[\w()]+\s+){0,3}(?:years?|FYs?)\b)", re.I)
_DONE_FORM = re.compile(r"\b(?:\w{2,}ed|done|built|sold|set\s*-?\s*up|undertaken|run|completion|not|nor|only|excluding|excluded)\b", re.I)


def ask_work_state(ctx: Ctx, crit: dict, text: str) -> str | None:
    """Does the condition accept unfinished work? The fast model reads it and copies the deciding words, which must be the condition's
    own. Without a usable answer the stricter reading holds: unfinished work is not taken as accepted."""
    if not ctx.llm.enabled or needs_completion_proof(crit.get("evidence_required")) and (crit.get("evidence_required") or "").strip():
        return None  # the papers the tender names settle it
    text = _YEARS_DONE.sub("", text or "")
    strict = "finished" if _WORK_DONE.search(text) else "not_said"
    got = ctx.llm.json_call("work_state", WORK_STATE_SYSTEM, f"Condition: {text}", max_tokens=160, section=crit.get("id")) or {}
    state, words = got.get("state"), " ".join(str(got.get("words") or "").split()).strip(" .\"'")
    if state == "not_said":
        return state
    if state not in ("finished", "unfinished_accepted") or len(words) < 4 or words.lower() not in " ".join((text or "").split()).lower():
        return strict
    if state == "unfinished_accepted" and re.search(r"\b(?:not\s+be\s+(?:counted|considered)|excluded|excluding)\b", words, re.I):
        return "finished"  # it names unfinished work to leave it out
    if state == "finished" and not _DONE_FORM.search(words):
        return "not_said"  # 'experience of supplying ...' says nothing about finished work
    return state


def work_kind(text: str, proof: str | None, kind: str | None = None) -> str:
    """What the condition asks of the work (done.KINDS). A completion paper the tender itself demands beside the order asks for finished
    work; that it merely lists an order among the papers it accepts changes nothing."""
    kind = kind or DN.condition_kind(text)
    if (proof or "").strip() and _PROOF_COMPLETION.search(proof or "") and needs_completion_proof(proof):
        # ongoing work may count, but the client's certificate asked beside the order must still show that it is under way
        return "build" if kind == "orders" else "completed"
    return kind


def completion_needed(text: str, proof: str | None, state: str | None = None) -> bool:
    """Must a counted project show finished work? The papers the tender names govern: a completion paper asked is needed, and where orders
    or agreements are accepted the award is enough unless the condition's own words ask for finished work. Without named papers
    experience means work done, unless the condition accepts unfinished work."""
    state = state or work_state(text)
    if not (proof or "").strip() or not re.search(r"[A-Za-z]{4}", proof or ""):
        return state != "unfinished_accepted"
    return needs_completion_proof(proof) or state == "finished"


_FILLER = re.compile(r"not (?:specified|stated|mentioned)|\(any\)|^\W*(?:n/?a|none|any)\W*$", re.I)
# years of experience, the look-back period and the proof format are checked in code, never per project
# a status asked at a date ('live as of 31.12.2025', 'as on date of bid'): code checks the date, the judge does not
_STATUS_AT = re.compile(r"\s*\b(?:(?:be\s+)?(?:live|operational|running|in\s+operation)\s+)?(?:as\s+(?:of|on)|by|before|till|"
                        r"until|up\s*to)\s+(?:the\s+)?(?:\d{1,2}(?:st|nd|rd|th)?[./\s-]+(?:\d{1,2}|[A-Za-z]{3,9})"
                        r"[./,\s-]+\d{2,4}|date\s+of\s+(?:the\s+)?(?:bid\s+submission|bid\s+opening|bid|submission|opening)\w*)", re.I)
_CODE_CHECKED = re.compile(r"\byears?\b[^.]{0,30}\bexperience\b|\bexperience\b[^.]{0,30}\byears?\b|look-?back|"
                           r"\byears?\b[^.]{0,30}\bpractice\b|\bpractice\b[^.]{0,30}\byears?\b|"
                           r"\blast\s+\w+\s+years\b|time\s*frame|period\b|"
                           r"^\W*(?:\d+\W+)?(?:required\s+)?proof\b|completion certificates?\b|work orders?\b", re.I)


_N_OF_YEARS = r"(\d{1,2}|" + "|".join(NUM_WORDS) + r")\s*\+?\s*(?:\(\s*\w+\s*\)\s*)?\+?\s*years?\b['’]?"
_AT_LEAST = r"(?:(?:a|the|minimum|min\.?|period|at\s*least|more\s+than|not\s+less\s+than|exceeding|of|over|last|past)\s+){0,5}"
# the same demand in other word orders: '5+ years of proven experience', 'experience in X for at least 5 years', 'in the business
# of X for the last three years'
_YEARS_OTHER = (
    re.compile(_N_OF_YEARS + r"\s+(?:of\s+)?(?:[\w-]+\s+){0,3}?(?:experience|practice)\b", re.I),
    re.compile(r"\bexperience\b[^.;]{0,160}?\b(?:for|of|over|with|minimum|at\s*least|exceeding|not\s+less\s+than|more\s+than)\s+" + _AT_LEAST
               + _N_OF_YEARS, re.I),
    re.compile(r"\b(?:in\s+the\s+(?:business|field|domain)\s+of|engaged\s+in|(?:been|working|operating|presence)\s+in\s+(?:the\s+)?[\w/&\- ]{2,60}?\s"
               r"(?:field|business|sector|industry|domain))\b[^.;]{0,160}?\b(?:for|over|since|exceeding)\s+" + _AT_LEAST + _N_OF_YEARS, re.I))
_WITHIN_YEARS = re.compile(r"\b(?:last|past|preceding|previous|within|every|each|per)\s+(?:the\s+)?(?:\w+\s+)?$", re.I)
_CONTRACT_YEARS = re.compile(r"\b(?:contract|agreement|warranty|tenure|duration|validity|valid|AMC|CMC)\b[^.;]{0,30}$", re.I)


_TRACK_RECORD = re.compile(r"(\d{1,2})\+?\s+years\s+(?:of\s+)?(?:\w+\s+){0,2}?track\s+record", re.I)


def _years_match(text: str) -> re.Match | None:
    """The years of experience asked, in a text whose lengths of time are written one way (periods.plain, whole years for months)."""
    text = _whole_years(text)
    if m := _TRACK_RECORD.search(text):
        return m
    if m := _YEARS.search(text):
        return m
    for k, rx in enumerate(_YEARS_OTHER):
        for m in rx.finditer(text):
            before = text[:m.start(1)]
            if not _CONTRACT_YEARS.search(before) and (k == 2 or not _WITHIN_YEARS.search(before)):
                return m
    return None


def _whole_years(text: str) -> str:
    """'60 months of experience' -> '5 years of experience' (a part of a year counts as a year asked)."""
    return re.sub(r"\b(\d{2,3})(\+?)\s+months(?=\s+(?:of\s+)?(?:\w+\s+){0,3}?(?:experience|practice)\b)", lambda m: f"{math.ceil(int(m.group(1)) / 12)}{m.group(2)} years",
                  periods.plain(text), flags=re.I)


def required_years(text: str) -> int | None:
    m = _years_match(text)
    if not m:
        return None
    return int(m.group(1)) if m.group(1).isdigit() else NUM_WORDS.get(m.group(1).lower())


_NOT_WORK_YEARS = re.compile(r"\b(?:contract|agreement|warranty|tenure|duration|validity|valid|AMC|CMC|maintenance|support|O\s*&\s*M|renew\w*|"
                             r"turnover|profit|net\s*-?\s*worth|balance\s+sheets?|statements?|returns?)\b", re.I)
_NOT_WORK_MONEY = re.compile(r"\b(?:turnover|net\s*-?\s*worth|EMD|earnest|solvency|estimated|tender\s+(?:value|fee)|processing|guarantee|security|"
                             r"penalt\w*|capital|credit)\b", re.I)


def unread_figures(text: str, attrs: list[dict] | None = None, window_years: int | None = None) -> list[str]:
    """Years and amounts a condition about past work states that no rule reads and no condition of the judge holds: nobody has
    checked them, so the row cannot be met on them (never silently the looser condition)."""
    said, held, out = _whole_years(text), " | ".join(periods.plain(a["text"]) for a in attrs or []), []
    known = [m.span() for m in WINDOW_RX.finditer(said)] + [m.span() for m in (periods.relative_match(said), _years_match(text)) if m]
    for m in re.finditer(r"\b" + _N_OF_YEARS, said, re.I):
        n = int(m.group(1)) if m.group(1).isdigit() else NUM_WORDS[m.group(1).lower()]
        near = said[max(0, m.start() - 60):m.end() + 30]
        if any(a < m.end() and m.start() < b for a, b in known) or n == window_years or _NOT_WORK_YEARS.search(near):
            continue
        if not re.search(rf"\b(?:{n}|{m.group(1)})\b[^|]{{0,20}}years?", held, re.I):
            out.append(" ".join(m.group(0).split()))
    for m in _EACH_YEAR.finditer(said):  # one project every year: the dates of the projects are not laid out over the years
        if not re.search(r"\b(?:each|every|per)\b[^|]{0,40}\b(?:year|FY)", held, re.I):
            out.append(" ".join(m.group(0).split()))
    # every amount of the condition is used (the minimum value, an option's value) or named here
    used = {value_threshold(text)} | {o["value"] for o in count_options(text)}
    if per_total := total_value(text):
        used.add(per_total)
    used.discard(None)
    for a in amounts.read_amounts(text):
        if a.about in ("value", None, "estimate") and a.inr not in used and (a.inr is None or a.inr >= 1e5) and \
                not _NOT_WORK_MONEY.search((text or "")[max(0, a.start - 90):a.start]):
            digits = re.escape(re.sub(r"[^\d.,]", "", a.text).strip(".,"))
            if not digits or not re.search(rf"(?<![\d.]){digits}(?![\d])", held):
                out.append(a.text)
    for x in amounts.shares(text):
        if not x["known"] and not re.search(r"\bturnover|net\s*-?worth|solvency|EMD|guarantee|security\b", (text or "")[max(0, x["start"] - 90):x["start"]], re.I):
            out.append(f"{x['text']} (the {x['base']} is not known)")  # also when the judge holds it: nobody can compare with a sum that is not known
    if not amounts.shares(text) and value_threshold(text) is None and total_value(text) is None:
        out += amounts.unread_bound(text or "", "value")  # 'of value not less than the amount stated in Annexure 4'
    return list(dict.fromkeys(out))


_EACH_YEAR = re.compile(r"\b(?:each|every)\s+(?:of\s+)?(?:the\s+)?(?:(?:last|past|preceding|previous)\s+)?(?:\d{1,2}\s+)?(?:(?:financial|fiscal|calendar|consecutive)\s+)*years?\b", re.I)


# the documents asked as proof are checked in code (needs_completion_proof), never as an attribute of the work
_PROOF_SEGMENT = re.compile(r"purchase\s+orders?|go-?\s*live\s+certificates?|client\s+(?:list|references?|"
                            r"certificates?)|confirmation\s+letters?|self-?\s*declaration|\bproof\s+of\b|"
                            r"\bLOIs?\b|letters?\s+of\s+(?:intent|award)", re.I)
# a per-project scale condition ('20 or more branches', '5 modules', '20+ users'): a project that shows the kind of
# work but not the scale is close (Partially Meets, naming the scale), never a match
_SCALE = re.compile(r"(?:\b\d[\d,]*\+?|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|twenty|fifty|hundred)\b)"
                    r"[^.;]{0,25}\b(?:branches|users|modules|employees|seats|sites|locations|accounts|members|beds|"
                    r"villages|offices|outlets|terminals|transactions)\b", re.I)


def _strip_proof(text: str) -> str:
    """An attribute without its proof-document clause ('...; Client list with Purchase Orders or Go-Live
    Certificates'): the work it names stays an attribute, the proof list does not."""
    segs = [x for x in re.split(r"\s*;\s*", text) if x.strip()]
    keep = [x for x in segs if not _PROOF_SEGMENT.search(x)]
    return "; ".join(keep).strip()


_ROLE = (r"(?:the\s+|its\s+|their\s+)?(?:lead\s+)?(?:bidders?|OEMs?|original\s+equipment\s+manufacturers?|"
         r"authori[sz]ed\s+(?:partners?|resellers?|distributors?)|partners?|system\s+integrators?|SIs?|service\s+"
         r"providers?|vendors?|agency|agencies|firms?|tenderers?|consortium(?:\s+members?)?|lead\s+members?|"
         r"members?)")
_ROLE_ONLY = re.compile(rf"(?:(?:entity|bidder|who|subject|party|role|bidder\s+type|eligible\s+entity)\s*[:\-]\s*)?"
                        rf"{_ROLE}(?:\s*(?:,|/|and/or|and|or)\s*{_ROLE})*", re.I)


def _raw_attributes(raw: Any):
    for i, a in enumerate(raw or [], 1):
        if isinstance(a, dict):
            n, text, core = a.get("n", i), str(a.get("text") or ""), bool(a.get("core"))
            options = [str(o) for o in a.get("options") or [] if str(o).strip()]
        else:
            text = str(a)
            m = re.match(r"\s*(\d+)[.)]\s*", text)
            n, core, options = (int(m.group(1)) if m else i), False, []
        try:
            n = int(n)
        except (TypeError, ValueError):
            n = i
        yield n, text, core, options


def _code_checks_all(text: str, own: str, texts: list[str]) -> bool:
    """A condition on years of experience, the look-back period or the proof is the code's only when it asks nothing else: 'work orders
    from Central ministries', 'a warranty period of three years' and 'work order management module' stay the judge's."""
    if re.match(r"\W*(?:required\s+)?proof\b", text, re.I):
        return True
    if _years_match(text) or re.search(r"\bpractice\b[^.]{0,30}\byears?\b", text, re.I):
        return True  # 'ten years of experience in X': counted from the first project that shows X
    years = {float(m.group(1) if m.group(1).isdigit() else NUM_WORDS[m.group(1).lower()]) for m in
             [x for x in (_years_match(text),) if x] + [x for x in re.finditer(r"\b(?:last|past|preceding|previous|within)\s+(?:the\s+)?(?:last\s+)?" + _N_OF_YEARS, text, re.I)]}
    left = _demand_left(re.sub(r"look-?\s?back(?:\s+(?:period|window))?|\b(?:time\s*frame|period)\s*:", " ", text, flags=re.I), years)
    return not left or _said_elsewhere(left, [t for t in texts if t != own])


def code_checked_attributes(raw: Any) -> list[dict[str, Any]]:
    """The judge's attributes that code checks instead of the judge (years of experience or of professional
    practice, the look-back period, the proof format): {n, text, core: False, options, mode, scope: bidder,
    check: code}. They are never a per-project attribute (parse_attributes drops them)."""
    return [{"n": n, "text": text.strip(), "core": False, "options": options, "mode": "any", "scope": "bidder",
             "check": "code"}
            for n, text, core, options in _raw_attributes(raw)
            if text.strip() and not _FILLER.search(text) and _CODE_CHECKED.search(text)
            and _code_checks_all(text, text, [t for _, t, _, _ in _raw_attributes(raw)])]


def parse_attributes(raw: Any) -> list[dict[str, Any]]:
    """[{n, text, core, options, mode, scope, check}] from the judge; drops filler, code-checked attributes and
    proof-document clauses; a per-project scale condition is never core. mode / scope / check are set by code
    (assess ties the requirement's option lists to attributes); the defaults (any, project, judge) are today's
    reading: one option is enough, ONE project must show every attribute, the judge reads it."""
    out, texts = [], [t for _, t, _, _ in _raw_attributes(raw)]
    for n, text, core, options in _raw_attributes(raw):
        text0 = text
        if not options:
            text = _strip_proof(text)
        text = _STATUS_AT.sub("", text).strip(" ;,:-")
        if re.fullmatch(r"(?:live|operational|running|status|go-?live|in\s+operation)?", text.strip(), re.I):
            text = ""
        if _ROLE_ONLY.fullmatch(text.strip()):
            text = ""  # who may qualify ('Entity: the OEM or its authorised partner') is never a property of the work
        if text.strip() and not _FILLER.search(text) and not (_CODE_CHECKED.search(text) and _code_checks_all(text, text0, texts)):
            if _SCALE.search(text) and not options:
                core = False
            out.append({"n": n, "text": text.strip(), "core": core, "options": options, "mode": "any",
                        "scope": "project", "check": "judge"})
    return out


# words of a judge's condition that carry no demand of their own beside the count, amount, years or proof the code checks itself
_CODE_WORDS = set("""at least atleast minimum min maximum more less than not of or and above over exceeding upto up to in on for from by with within during a an the each every one single any all total overall
is are be been have has having should must number nos no scale criteria criterion threshold value values valued cost amount worth price fee fees contract contracts order orders work works project projects
assignment assignments client clients customer customers distinct different separate satisfied similar rs inr rupees crore crores cr lakh lakhs lac lacs experience experienced year years yrs last past
preceding previous financial completed completion complete executed successfully successful implemented implementation implementing proof proofs document documents documentary evidence certificate
certificates copy copies go live golive letter letters credential credentials required relevant working professional practice equivalent purchase agreement agreements po loi estimated same more""".split())


def _demand_left(text: str, numbers: set[float]) -> set[str]:
    """What a condition of the judge asks beyond what code checks itself: its words that name something, and figures other than
    ``numbers`` (the counts, amounts and years code uses). Code may only take over a condition of which nothing is left."""
    t = plain_numbers(text or "")
    left = set()
    for a in reversed(amounts.read_amounts(t)):
        if a.inr not in numbers:
            left.add(a.text)
        t = f"{t[:a.start]} {t[a.end:]}"
    for w in re.findall(r"[A-Za-z]+(?:[/-]\d+)?|\d+(?:\.\d+)?", t):
        if w[0].isdigit():
            if float(w) not in numbers:
                left.add(w)
        elif w.lower() not in _CODE_WORDS and w.lower() not in NUM_WORDS and len(w) > 1:
            left.add(re.sub(r"(?<=[a-z]{3})(?:ies|es|s|y)$", "", w.lower()))
    return left


def _said_elsewhere(left: set[str], others: list[str]) -> bool:
    words = {re.sub(r"(?<=[a-z]{3})(?:ies|es|s|y)$", "", w.lower()) for o in others for w in re.findall(r"[A-Za-z]+|\d+(?:\.\d+)?", o)}
    return left <= words


def _is_count_attr(text: str) -> bool:
    """An attribute that states how MANY projects / clients ('at least 3 Urban Co-operative Banks', 'minimum of 200
    Co-operative Banks/Societies'): the number is counted in code over distinct matching projects."""
    return bool(required_counts(text)) or bool(re.search(r"\b(?:at\s+least|minimum(?:\s+of)?|not\s+less\s+than)\s+"
                                                         r"(?:\w+\s+)?\(?\d+\+?\)?\s+(?:[A-Za-z/&-]+\.?\s+){0,4}"
                                                         r"(?:banks?|societ\w+|clients?|customers?|institutions?|"
                                                         r"organi[sz]ations?|UCBs?|projects?)\b", text, re.I))


def _years(a: date, b: date) -> float:
    return (b - a).days / 365.25


def completion_proof(ids: list[str], by_id: dict[str, dict]) -> tuple[list[str], list[str]]:
    """(real, template): the completion-type papers (completion / go-live certificate, client testimonial) among
    ``ids``, split into real ones and ones that look like an unfilled template ('[Bank Name]'). A template completion
    letter next to a real order proves the order, never the completion. Shared by the PQ and TQ matchers."""
    done = [i for i in ids if i in by_id and PROOF_RANK.get(by_id[i].get("document_type"), 5) <= 1]
    return [i for i in done if not flagged(by_id[i])], [i for i in done if flagged(by_id[i])]


def template_ref(e: dict) -> str:
    sig = ((e.get("template") or {}).get("signals") or [{}])[0]
    trigger = f" (p.{sig.get('page')}: '{sig.get('quote')}')" if sig.get("quote") and \
        (e.get("template") or {}).get("level") == "template" else ""
    return f"{e.get('file_name')}, {doubt(e)}{trigger}"


def _activity_dates(bag: EvidenceBag, pid: str | None, unflagged_only: bool = False) -> list[tuple[date, str, str]]:
    """(date, evidence id, role) printed on this project's documents. A testimonial/reference letter's own issue date
    is not an activity date; its quoted contract period or order date is. ``unflagged_only`` drops dates that are
    only on documents that look like unfilled templates."""
    out = []
    for e in bag.items:
        v = e.get("values") or {}
        if not pid or v.get("project_id") != pid or not v.get("date") or e.get("extracted_by") != "pattern":
            continue
        if unflagged_only and flagged(e):
            continue
        role = v.get("role")
        if role in ACTIVITY_ROLES:
            out.append((date.fromisoformat(v["date"]), e["id"], role))
        elif role == "document" and v.get("document_type") in AWARD_DOCS:
            out.append((date.fromisoformat(v["date"]), e["id"], "award"))
        elif role == "document" and v.get("document_type") in DONE_DOCS:
            out.append((date.fromisoformat(v["date"]), e["id"], "done_by"))
    return sorted(out)


# what may stay unsaid in the papers and still leave the project possible: something about the client, never the work
_SIDE_CONDITION = re.compile(r"\b(?:client|company|customer|organi[sz]ation)\w*\W+(?:\w+\W+){0,3}?turnover|\bturnover\s+of\s+(?:the\s+)?(?:client|customer|company)|"
                             r"\b(?:previous|earlier|existing)\s+vendor", re.I)


def other_kind_of_bank(asked: str, client_names: list[str]) -> str | None:
    """The condition asks for one kind of co-operative bank and the client's own name says another ('... District Central
    Co-operative Bank' for urban banks): a fact, no doubt between two readings. None when the name does not tell."""
    want = {k for k, rx in (("bank-urban", r"\burban\b|\bUCBs?\b"), ("bank-dccb", r"\bdistrict\s+central\b|\bDCCBs?\b"),
                            ("bank-state", r"\bstate\s+co-?\s?op|\bapex\b")) if re.search(rx, asked or "", re.I)}
    for name in client_names if want else []:
        is_ = next((k for k, rx in _CLIENT_KIND if re.search(rx, name or "", re.I)), None)
        is_ = "bank-state" if is_ == "bank-apex" else is_
        if is_ in ("bank-urban", "bank-dccb", "bank-state") and is_ not in want:
            return f"client {name}: another kind of bank than asked"
    return None


_PAPERS_ASKED = re.compile(r"^\W*(?:proof|cop(?:y|ies)|documentary|evidence|credentials?|submission|details?|list)\b|"
                           r"\b(?:PO|purchase\s+order|work\s+order|certificate|sign-?off)\s+cop(?:y|ies)\b", re.I)


def _why_not(a: dict, attr_list) -> str:
    bits = []
    if a.get("work_type", a.get("kind")) == "different":
        bits.append("a different kind of work")
    elif a.get("work_type") == "close":
        bits.append("a related but different kind of system")
    bits += [c for c in a.get("caveats") or [] if "excluded by" in c or "not development" in c
             or "another kind of client" in c or c.startswith("date not shown")
             or "look-back start" in c or "the date the requirement is judged at" in c or "no quoted amount" in c]
    missing = [n for n in a["missing"] if n != a.get("excluded_attr")]
    if missing:
        bits.append("does not show " + attr_list(missing))
    if a["alternatives_shown"]:
        bits.append("shows alternative " + ", ".join(a["alternatives_shown"]))
    if not a["evidence_ids"]:
        bits.append("no verified quote cited")
    return f"{a['project']} ({'; '.join(bits) or 'judged not relevant'})"


GOVT_EXCLUSION = re.compile(r"other\s+than\s+(?:the\s+)?gov(?:ernmen)?t\.?(?:\s+sector)?|excluding\s+gov(?:ernmen)?t|"
                            r"non[- ]gov(?:ernmen)?t(?:al)?\s+(?:clients?|sector|organi[sz]ations?)|"
                            r"private\s+sector\s+only", re.I)
GOVT_TYPES = {"govt", "government", "psu", "govt_company", "government_company", "state_government"}
# an alternatives list is about the CLIENT when its options are kinds of organisation
_CLIENT_OPTION = re.compile(r"institut|college|universit|school|compan|firm|bank|department|government|ministr|"
                            r"organi[sz]ation|societ|corporation|ngo|psu|undertaking|board|authorit", re.I)
_CATCH_ALL = re.compile(r"^\s*(?:other|any other|similar|or similar|etc)\b", re.I)


# an attribute that states the minimum value (whole words: 'Rs' inside 'Universities' is no rupee sign)
VALUE_ATTR = re.compile(r"\b(?:value|cost|amount|worth|fees?|price|lakhs?|lacs?|crores?)\b|\bRs\b\.?|\bINR\b|₹", re.I)

# Specific kinds of client a requirement can ask for: (label, the kind as the requirement names it, the kind in a
# client's name, judge client_type values of that kind). A requirement that names only such kinds is not met by a
# client of another kind, however close the work.
CLIENT_KINDS = (
    ("educational institution",
     re.compile(r"\buniversit(?:y|ies)\b|\bcolleges?\b|\bschools?\b|\beducational\b|\bacademic\s+institut\w*|"
                r"\binstitut(?:es?|ions?)\s+of\s+(?:higher\s+)?(?:education|learning)", re.I),
     re.compile(r"universit|college|school|vidyalaya|vidyapee?th|academy|\binstitute\b|\bIIT|\bIIM|\bNIT\b|educat|"
                r"shiksha", re.I), {"educational"}),
    ("bank / financial institution",
     re.compile(r"\bbanks?\b|financial\s+institutions?|\bNBFCs?\b|\bRRBs?\b|credit\s+societ\w*|insurance\s+compan\w*",
                re.I),
     re.compile(_CLIENT_WORDS["bank"], re.I), {"cooperative"}),
    ("municipal body",
     re.compile(r"\bmunicipal\w*|urban\s+local\s+bod\w*|\bULBs?\b|nagar\s+(?:nigam|palika|parishad|panchayat)", re.I),
     re.compile(r"municipal|nagar\s+(?:nigam|palika|parishad|panchayat)|mahanagar|corporation\s+of\s+(?:greater\s+)?"
                r"[a-z]+|city\s+corporation|\bULB\b|cantonment|smart\s+city", re.I), set()),
    ("hospital / health institution",
     re.compile(r"\bhospitals?\b|health\s*care\s+(?:institution|facilit|provider)\w*|medical\s+(?:colleges?|institut\w*)",
                re.I),
     re.compile(r"hospital|medical|health|\bAIIMS\b|clinic|arogya|aarogya", re.I), set()),
)
# a client attribute in the judge's words: labelled as the client ('Type of client: banks') or nothing but the kind
# ('Government Universities', 'at least 3 Urban Co-operative Banks')
_CLIENT_LABEL = re.compile(r"^\s*(?:(?:type\s+of\s+|kind\s+of\s+)?(?:client|customer|organi[sz]ation|institution)s?"
                           r"(?:\s+type)?\s*[:\-]\s*)", re.I)


def _kinds_named(phrase: str) -> list[str]:
    return [label for label, req, _, _ in CLIENT_KINDS if req.search(phrase or "")]


def asked_client_kinds(options: list[str], client_attr: bool, attrs: list[dict], text: str,
                       alt_n: int | None = None) -> tuple[list[str], int | None]:
    """The specific client kinds the requirement allows and the attribute that carries them ([], None when it allows
    any client, or names a broad kind such as 'government departments' among them). From client alternatives
    ('Central Government educational institutions, Government Universities, or Deemed Universities': each option must
    name a kind), else from a judge attribute that is only the client kind, which the requirement itself names."""
    if client_attr and options:
        per = [_kinds_named(o) for o in options if not _CATCH_ALL.search(o)]
        if per and all(per) and not any(_CATCH_ALL.search(o) for o in options):
            return sorted({k for ks in per for k in ks}), alt_n
        return [], None
    for a in attrs:
        if a["options"] or not a["core"]:
            continue
        body = _CLIENT_LABEL.sub("", a["text"]).strip()
        labelled = body != a["text"].strip()
        kinds = [k for k in _kinds_named(body) if k in _kinds_named(text)]
        if not kinds:
            continue
        rest = body
        for _, req, _, _ in CLIENT_KINDS:
            rest = req.sub(" ", rest)
        # nothing but the kind: at most a count and a few qualifying words ('Central Government', 'Urban Co-operative')
        bare = len(re.findall(r"[A-Za-z]{3,}", rest)) <= 4 and not re.search(
            r"\b(?:integrat|interfac|connect|payment|gateway|module|system|software|portal|with|for|of)\w*", rest, re.I)
        if labelled or bare:
            return kinds, a["n"]
    return [], None


def client_kind_miss(kinds: list[str], client_names: list[str], client_type: str,
                     option_quoted: bool = False) -> str | None:
    """Why the project's client is of another kind than the ones asked (None when it is of an asked kind or cannot be
    told). Only lowers, never raises: it needs the client's name (from its PMS documents), and neither that name nor
    the judge's client_type shows an asked kind. A client of unknown type whose asked kind the judge quoted is left to
    that quote; without a client name nothing is decided here."""
    names = [n for n in dict.fromkeys(client_names) if n and n.strip()]
    if not names:
        return None
    for label, _, client_rx, types in CLIENT_KINDS:
        if label in kinds and (client_type in types or any(client_rx.search(n) for n in names)):
            return None
    if client_type in ("", "unknown") and option_quoted:
        return None
    who = names[0]
    typ = f" ({client_type.replace('_', ' ')})" if client_type and client_type != "unknown" else ""
    return (f"client {who}{typ} is not of the kind asked ({' / '.join(kinds)}): a project for another kind of client "
            "does not count")


def govt_exclusion(crit: dict[str, Any]) -> str | None:
    """The phrase that excludes government clients ('other than Govt. sector'), from the requirement, the row's
    applies_if or its evidence text; None when the row carries no such exclusion."""
    for field in ("requirement", "applies_if", "evidence_required", "clause_text"):
        m = GOVT_EXCLUSION.search(str(crit.get(field) or ""))
        if m:
            return m.group(0)
    return None


def _in_quotes(words: str, quotes: list[str], share: float = 1.0) -> bool:
    """The quoted words are in one of the project's verified quotes (normalised; OCR-tolerant word match). ``share``
    < 1 accepts a name when that share of its words is there ('Uttar Pradesh Beej Vikas Nigam Limited' vs an OCR'd
    'UP Bee} Vikas Nigam Limited')."""
    w = F.norm(words)
    w = re.sub(r"\s*…\s*", " ", w).strip()
    if not w:
        return False
    for q in quotes:
        qn = re.sub(r"\s*…\s*", " ", F.norm(q))
        if w in qn:
            return True
        q_words = re.findall(r"[a-z][a-z\-]+", qn)
        terms = [t for t in re.findall(r"[a-z][a-z\-]{2,}", w) if t not in F._STOP]
        hits = [t for t in terms if F._has(t, qn, q_words) or any(
            len(qw) >= 3 and SequenceMatcher(None, t, qw).ratio() >= 0.75 for qw in q_words)]
        if terms and len(hits) >= share * len(terms):
            return True
    return False


def validate_options(entries: Any, options: list[str], quotes: list[str], client_attr: bool, loose: bool = False) -> list[dict[str, str]]:
    """Alternatives a project shows, with labels that come from the quoted text: each needs quoted words found in the
    project's quotes; a named (non client-type) option must itself be named in the quotes, else it is relabelled to
    the catch-all option ('other ...') when the requirement has one, else dropped. ``loose``: an option the reading names
    with words that stand in the quotes is kept though its own label is not printed (a soya mill is 'Processing industry'):
    only for a project shown as possible."""
    out: list[dict[str, str]] = []
    catch_all = next((o for o in options if _CATCH_ALL.search(o)), None)
    for entry in entries if isinstance(entries, list) else [entries]:
        if isinstance(entry, dict):
            label, quoted = str(entry.get("option") or ""), str(entry.get("quoted_as") or "")
        else:
            label, quoted = str(entry or ""), ""
        option = match_option(label, options)
        if not option:
            continue
        if not quoted:
            quoted = option if _in_quotes(option, quotes) else ""
        if not quoted or not _in_quotes(quoted, quotes, 0.6 if client_attr else 1.0):
            continue
        if not client_attr and not _CATCH_ALL.search(option):
            named = [t for t in re.findall(r"[a-z][a-z\-]{1,}", F.norm(option)) if t not in F._STOP]
            if not (_in_quotes(option, quotes) or (named and all(_in_quotes(t, quotes) for t in named))):
                if loose:
                    out.append({"option": option, "quoted_as": quoted, "unprinted": True})
                elif catch_all:
                    out.append({"option": catch_all, "quoted_as": quoted, "relabelled_from": option})
                continue
        out.append({"option": option, "quoted_as": quoted})
    seen, uniq = set(), []
    for o in out:
        if o["option"] not in seen:
            seen.add(o["option"])
            uniq.append(o)
    return uniq


_COMPONENT_VALUE = re.compile(r"(?:Rs\.?|INR|₹)\s*[\d,.]+[^;]{0,60}?\bfor\s+(?:the\s+)?([\w &/,\-]{3,80}?)\s+(?:component|portion|part)\b", re.I)

def min_value(text: str) -> float | None:
    """The lowest project value the requirement accepts: its minimum value, or the smallest value among its
    count/value options ('one work of Rs 2 crore OR two of Rs 1.5 crore ...'). Decides whether award documents are
    read for their value; the verdict checks each option in assess()."""
    options = count_options(text)
    return min(o["value"] for o in options) if options else value_threshold(text) or total_value(text)


def value_threshold(text: str) -> float | None:
    """'each of value not less than Rs.250 Lakhs' -> 25,000,000 (INR); also 'project fee at least INR 2 Crores' and
    'of value Rs. 2 crore or more'."""
    if total_value(text) is not None:  # asked of all projects together, never of one
        return None
    got = [a for a in amounts.read_amounts(text) if a.about == "value" and a.limit == "min" and a.inr is not None and not a.plain
           and not _NOT_WORK_MONEY.search((text or "")[max(0, a.start - 60):a.start])]
    return got[0].inr if got else None


# 'projects with a total value of Rs 3 crore', 'aggregate value of all works': added up over the projects that count
_ALL_TOGETHER = re.compile(r"\b(?:aggregate|cumulative|combined|total)\s+(?:\w+\s+){0,2}?(?:value|cost|worth|amount)\b|\b(?:aggregating|totall?ing|adding\s+up)\s+to\b|\b(?:value|cost|worth|amount)s?\b[^.;]{0,40}?\b(?:put\s+together|taken\s+together|in\s+aggregate|collectively|cumulatively)\b", re.I)
_SEVERAL = re.compile(r"\b(?:projects|works|orders|contracts|assignments|implementations|engagements)\b", re.I)


def total_value(text: str) -> float | None:
    """The value all counted projects must reach together; None when a value is asked of each project or of one ('one order of total value ...')."""
    m = _ALL_TOGETHER.search(text or "")
    if not m or not _SEVERAL.search(text) or re.search(r"\b(?:each|every|one|single|1)\b[^.;]{0,60}$", text[:m.start()], re.I) and not re.search(r"aggregate|cumulative|combined|together", m.group(0), re.I):
        return None
    got = [a for a in amounts.read_amounts(text) if a.about in ("value", None) and a.limit == "min" and a.inr is not None and not a.plain and a.start >= m.start() - 60]
    return got[0].inr if len(got) == 1 else None


def quoted_amounts(quotes: list[str]) -> list[float]:
    """Rupee amounts in quotes: with Rs./INR/₹ or a lakh/crore unit, or written in Indian lakh grouping
    ('5,47,00,013/-'), which in these documents is always a rupee figure."""
    return [a.inr for q in quotes for a in amounts.read_amounts(q) if a.inr is not None]


_DEV_REQ = re.compile(r"\b(?:design|develop|build|creat|implement|customi[sz])\w*", re.I)
_DEV_DONE = re.compile(r"\b(?:design(?:ed|ing)?|develop(?:ed|ing|ment)?|buil[dt]|customi[sz]\w*|programm\w*|coding|"
                       r"implement(?:ed|ing|ation)?|creat(?:ed|ion))\b", re.I)
_SERVICE_ONLY = re.compile(r"\b(?:hosting|cloud\s+server|co-?location|data\s*cent(?:re|er)\s+(?:services|rental)|"
                           r"annual\s+maintenance|AMC|CMC|maintenance\s+contract|O\s*&\s*M|operations?\s+(?:and|&)\s+"
                           r"maintenance|support\s+(?:and|&)\s+maintenance|supply|licen[cs]es?|resale|subscription|"
                           r"rental|manpower\s+supply)\b", re.I)


_COUNT_NOUN = (r"(?:projects?|works?|assignments?|contracts?|orders?|implementations?|deployments?|installations?|"
               r"engagements?|services?|clients?|customers?|apps?|applications?|portals?|websites?|systems?|"
               r"banks?|societ(?:y|ies)|UCBs?|institutions?|" + (_ORG_NOUN := r"corporations|departments|governments|municipalities|ULBs|"
               r"PSUs|hospitals|universities|colleges|authorities|ministries|undertakings") + r")")  # plural only: 'two government projects'
_COUNT_NUM = r"((?!(?:19|20)\d\d\b)\d{1,5}|one|two|three|four|five|six|seven|eight|nine|ten)"
# '15+ satisfied urban co-operative banks', '100 Co-op. Banks': a '+' after the number and abbreviated words count
_COUNT_BEFORE = re.compile(r"(?<![\d.,₹])(?<!Rs\.)(?<!Rs)(?<!INR)\b" + _COUNT_NUM + r"\b\+?\s*(?:\(\s*(?:\d{1,2}|[a-z]+)\s*\)\s*)?"
                           r"(?:nos?\.?\s*\)?\s*(?:of\s+)?)?((?:[A-Za-z/&\-]+\.?\s+){0,7}?)" + _COUNT_NOUN + r"\b", re.I)
_COUNT_AFTER = re.compile(_COUNT_NOUN + r"[^.;\d]{0,40}?(?:at\s+least|atleast|minimum(?:\s+of)?|min\.?|not\s+less\s+than)\s+"
                          + _COUNT_NUM + r"\s*(?:\(\s*\w+\s*\)\s*)?nos?\b", re.I)
# words between the number and the noun that make it something other than a count of projects
_NOT_A_COUNT = re.compile(r"\b(?:marks?|points?|scores?|per|each|years?|months?|days?|lakhs?|lacs?|crores?|cr|rs|inr|"
                          r"employees?|staff|persons?|personnel|manpower|engineers?|professionals?|resources?|members?|"
                          r"workers?|percent|times|sites?|locations?|users?|seats?|beds?|branch(?:es)?)\b|%", re.I)


# what an amount in an award quote is: the words between it and the amount before it (a table row inherits the
# label of the amount just before it: 'Grand Total 4,62,78,299/- 84,21,714/- 5,47,00,013/-')
_INCL_TAX = re.compile(r"(?:incl\.?|including|inclusive\s+of|exclusive\s+of|excluding|exclusive\s+of|plus|with|\+)\s*"
                       r"(?:all\s+)?(?:applicable\s+)?(?:@?\s*\d{1,2}(?:\.\d+)?\s*%\s*)?(?:GST|taxes?|duties)", re.I)
_WITHOUT_TAX = re.compile(r"\b(?:excl\w*\.?|exclusive\s+of|without|net\s+of|before)\s*(?:of\s+)?(?:the\s+)?(?:all\s+)?(?:applicable\s+)?(?:GST|taxes?)\b", re.I)
_WITH_TAX = re.compile(r"\b(?:incl\w*\.?|inclusive\s+of)\s*(?:of\s+)?(?:all\s+)?(?:applicable\s+)?(?:@?\s*(?P<r>\d{1,2}(?:\.\d+)?)\s*%\s*)?(?:GST|taxes?)\b", re.I)


def net_of_tax(text: str, quote: str, value: float) -> float | None:
    """The value without GST when the condition asks for it and the paper's figure includes it (18% when the paper gives no rate); else None."""
    m = _WITH_TAX.search(quote or "")
    return value / (1 + float(m.group("r") or 18) / 100) if m and _WITHOUT_TAX.search(text or "") else None


_NOT_AWARD_VALUE = re.compile(r"\bEMD\b|earnest|guarantee|\bP?\.?B\.?G\b|security|penalt|liquidated|\bL\.?D\.?\b|"
                              r"turnover|estimat|\btax(?:es)?\b|\b[CSI]?GST\b|\bTDS\b|insurance|deposit|net\s*-?worth|"
                              r"advance|retention|interest|consortium|joint\s+venture|\bJV\b|tender\s+fee|"
                              r"processing\s+fee|stamp", re.I)
_AWARD_VALUE = re.compile(r"contract|order|\bvalue\b|total|\bfees?\b|sum\s+of|consideration|amounting|price|charges|"
                          r"\bcost\b|grand", re.I)


# what a programme costs or a bank lends ('Total Project Cost is USD 300 Million (approx. Rs. 2100 Crores)'), not a contract
_FUNDING = re.compile(r"\b(?:USD|US\s?\$|EUR)\s*[\d.,]+\s*(?:million|billion|mn|bn)\b|\bloan\s+(?:of|amount)|"
                      r"\bfunded\s+by\b|financial\s+support\s+from", re.I)


# money the client says it has paid ('Payment already made ... Rs. 2,28,09,556'): what was paid, never the order's value
_PAID = re.compile(r"\bpayments?\s+(?:\w+\s+){0,4}?(?:made|released|received|paid)\b|\b(?:amount|sum)\s+(?:\w+\s+){0,2}?(?:paid|released|received)\b|"
                   r"\b(?:has|have|had|been|was|were|already)\s+(?:\w+\s+)?paid\b", re.I)
_TO_BE_PAID = re.compile(r"\b(?:will|shall|to|must|may|can)\s+(?:be\s+|have\s+)?(?:\w+\s+)?(?:made|released|received|paid)\b", re.I)


def award_amounts(quote: str) -> list[tuple[float, str | None]]:
    """(amount, kind) for each rupee amount in a quote: 'value' when the words before it state the award's value
    (contract / order value, total fee, 'for a sum of'), 'excluded' when they name an EMD, guarantee / security,
    penalty, turnover, estimate, tax alone or a consortium total, 'paid' when they say the money was paid (not the
    value of the order), None when nothing says what it is."""
    spans = [(a.start, a.end, a.inr) for a in amounts.read_amounts(quote, twice=True) if a.inr is not None]
    spans.sort()
    out, prev_end, prev_kind = [], None, None
    for a, b, v in spans:
        window = quote[max(prev_end or 0, a - 100):a]
        window = _INCL_TAX.sub(" ", window)
        if _NOT_AWARD_VALUE.search(window) or _FUNDING.search(quote[max(0, a - 100):a]):
            kind = "excluded"
        elif _PAID.search(window) and not _TO_BE_PAID.search(window):
            kind = "paid"
        elif _AWARD_VALUE.search(window):
            kind = "value"
        elif prev_end is not None and not re.search(r"[A-Za-z]{3,}", window):
            kind = prev_kind  # the next cell of the same table row
        else:
            kind = None
        out.append((v, kind))
        prev_end, prev_kind = b, kind
    return out


def project_values(bag_items: list[dict], ids: list[str], pid: str | None) -> list[tuple[float, str]]:
    """Each award value of the project, one per quote (its largest amount that counts), largest first.
    A quote the judge cited counts with any amount not named as something else (EMD, guarantee, turnover, estimate,
    tax ...); a further quote on an award document filed under the same PMS project, which the judge did not cite,
    counts only with an amount its own words state as the award's value. Every amount is a verbatim quote on a PMS
    page; a PMS record value is never used and another project's quote is never borrowed."""
    by_id = {e["id"]: e for e in bag_items}
    cited = [i for i in ids if i in by_id]
    extra = []
    if pid:
        extra = [e["id"] for e in bag_items if e["id"] not in cited and e.get("extracted_by") == "llm"
                 and (e.get("values") or {}).get("project_id") == pid and e.get("document_type") in AWARD_DOCS
                 and not flagged(e)]
    out = []
    for i in cited + extra:
        ok = ("value", None) if i in cited else ("value",)
        amounts = [v for v, kind in award_amounts(by_id[i]["quote"]) if kind in ok]
        if amounts:
            out.append((max(amounts), i))
    return sorted(out, key=lambda x: -x[0])


_AMENDMENT = re.compile(r"amend|addend|corrigend|revised|revision", re.I)
_SEPARATE_AWARD = re.compile(r"\bAMC\b|annual\s+maintenance|\bO\s*&\s*M\b|operations?\s+(?:and|&)\s+maintenance|"
                             r"renewal|renewed|extension|extended|maintenance\s+(?:contract|agreement|services?)|"
                             r"support\s+(?:contract|agreement|services?)|\bATS\b|annual\s+technical\s+support|"
                             r"post[\s-]*implementation", re.I)


def award_relation(award: dict, other: dict) -> str:
    """How the document of a smaller value ('other') relates to the award's: 'same' (the same LoI / order / contract,
    or its amendment), 'separate' (the other is a later AMC / O&M / renewal / extension / support contract, an award
    of its own: said by its type, file name, quote, or a PMS project title of its own) or 'unknown'."""
    if award.get("pms_doc_id") and award.get("pms_doc_id") == other.get("pms_doc_id"):
        return "same"
    if any(_AMENDMENT.search(f"{e.get('document_type') or ''} {e.get('file_name') or ''}") for e in (award, other)):
        return "same"
    own = f"{other.get('document_type') or ''} {other.get('file_name') or ''} {other.get('quote') or ''}"
    title = str(other.get("project_title") or "")
    if _SEPARATE_AWARD.search(own) or (title and title != str(award.get("project_title") or "")
                                       and _SEPARATE_AWARD.search(title)):
        return "separate"
    return "unknown"


_AWARD_WINDOW = re.compile(
    r"\b(?:work\s+orders?|purchase\s+orders?|orders?|LoIs?|LoAs?|letters?\s+of\s+(?:intent|award|acceptance)|"
    r"contracts?|agreements?)\b[^.;]{0,40}?\b(?:issued|awarded|placed|signed|executed|dated)\s+"
    r"(?:in|during|within|between|from|on\s+or\s+after|after|since)\b|"
    r"\bdate\s+of\s+(?:the\s+)?(?:award|work\s+order|order|LoI|LoA|contract|agreement)\b|"
    r"\b(?:awarded|issued|placed|received)\s+(?:in|during|within|between|from|on\s+or\s+after|after|since)\b", re.I)


def award_window(text: str) -> bool:
    """True when the look-back window is on the award date ('the work order should be issued between ...',
    'awarded in the last 5 years', 'date of the contract'), not on completion or ongoing work."""
    return bool(_AWARD_WINDOW.search(text or ""))


# 'completed in the last 5 years': the window is on completion, which a later O&M / maintenance order never shows
# (within one sentence: a '.' ends it only before a capital, so 'Rs. 50 Lakhs' does not; 'completion certificate' is
# a proof document, not the window)
_IN_SENTENCE = r"(?:(?!\.\s+[A-Z])[^;]){0,160}?"
_COMPLETION_WINDOW = re.compile(
    r"\bcomplet(?:ed|ion)\b(?!\s+certificates?)" + _IN_SENTENCE + r"\b(?:in|during|within|over)\s+(?:the\s+)?"
    r"(?:last|past|preceding|previous)\b|"
    r"\b(?:last|past|preceding|previous)\s+\w+\s*(?:\(\s*\w+\s*\)\s*)?(?:financial\s+|fiscal\s+|calendar\s+)?(?:years?|yrs?\.?|months?)"
    r"[^.;]{0,30}?\bcomplet(?:ed|ion)\b(?!\s+certificates?)", re.I)


_ORDERS_IN_PERIOD = re.compile(r"\b(?:received|awarded|secured|obtained|bagged|won)\b[^.;]{0,200}?\b(?:last|past|preceding|previous)\s+(?:\w+\s+){0,2}?"
                               r"(?:\(\s*\w+\s*\)\s*)?(?:\w+\s+)?(?:years?|yrs?|months?)\b", re.I)


_ORDER_RECEIVED = re.compile(r"\b(?:received|secured|obtained|bagged|won)\b[^.;]{0,40}?\b(?:work\s+|purchase\s+)?(?:orders?|contracts?|LO[IA]s?)\b", re.I)


def orders_in_period(text: str, kind: str) -> bool:
    """The condition asks for orders RECEIVED in a period: only the date of the order places a project in it, never its completion."""
    return (kind == "orders" or bool(_ORDER_RECEIVED.search(text or ""))) and (award_window(text) or bool(_ORDERS_IN_PERIOD.search(text or "")))


_COMPLETION_ASKED = re.compile(r"\bcomplet(?:ed|ion|ing)\b(?!\s+certificates?)", re.I)


def continuing_window(text: str) -> bool:
    """The look-back window is on work done or ongoing work ('executed ... in the last three years'), so a continuing
    order of the same project (O&M / maintenance / extension) may supply the date that places it in the window. Not
    when the window is on the award date (the same award must give date and value: same_award_value) or on
    completion."""
    return not award_window(text) and not _COMPLETION_WINDOW.search(text or "")


def continuing_dates(bag: EvidenceBag, pid: str | None) -> list[tuple[date, str, str, str]]:
    """(date, evidence id, role, link evidence id) printed on the continuing orders of this project: start / award /
    end dates, or an award document's own date, on a continuing order whose own text names the project
    (continuation_link, the link quote). [] when no continuing order names it."""
    if not pid:
        return []
    links = {e.get("pms_doc_id"): e["id"] for e in bag.items
             if (e.get("values") or {}).get("continues") == pid and (e.get("values") or {}).get("link")}
    out = []
    for e in bag.items:
        v = e.get("values") or {}
        if v.get("continues") != pid or not v.get("date") or e.get("extracted_by") != "pattern" or \
                e.get("pms_doc_id") not in links:
            continue
        role = v.get("role") if v.get("role") in ACTIVITY_ROLES else \
            "award" if v.get("role") == "document" and v.get("document_type") in AWARD_DOCS else None
        if role:
            out.append((date.fromisoformat(v["date"]), e["id"], role, links[e.get("pms_doc_id")]))
    return sorted(out)


def same_award_value(award_values: list[tuple[float, str]], dates: list[tuple[date, str, str]],
                     by_id: dict[str, dict], threshold: float, window: date) -> dict[str, Any]:
    """With the window on the award date, the SAME award document must give both a value reaching the minimum and
    an award / start date inside the window; a value and a date from two awards of one project (an old order and a
    later renewal / O&M / AMC contract) are never combined. Returns {'pair': (value, value id, date id) or None,
    'state': 'ok' | 'undated' (a passing award without a quote-backed date of its own) | 'out', 'big': the largest
    passing award (value, id, latest own date or None), 'small_inside': the largest in-window award below the
    minimum (value, id, date) or None}."""
    def own_dates(eid):
        doc = (by_id.get(eid) or {}).get("pms_doc_id")
        return [(d, i) for d, i, role in dates if role in ("award", "start") and doc
                and (by_id.get(i) or {}).get("pms_doc_id") == doc]
    big, small_inside, undated = None, None, False
    for v, eid in award_values:
        own = own_dates(eid)
        inside = [x for x in own if x[0] >= window]
        if v >= threshold:
            if inside:
                return {"pair": (v, eid, inside[-1][1]), "state": "ok", "big": None, "small_inside": None}
            undated = undated or not own
            if big is None:
                big = (v, eid, own[-1][0] if own else None)
        elif inside and small_inside is None:
            small_inside = (v, eid, inside[-1][0])
    return {"pair": None, "state": "undated" if undated else "out", "big": big, "small_inside": small_inside}


def paid_amount(bag_items: list[dict], ids: list[str]) -> tuple[float, str | None]:
    """The largest amount a cited quote says was paid for the work, and its evidence id."""
    got = [(v, e["id"]) for e in bag_items if e["id"] in ids for v, kind in award_amounts(e.get("quote") or "") if kind == "paid"]
    return max(got) if got else (0.0, None)


def project_value(bag_items: list[dict], ids: list[str], pid: str | None) -> tuple[float, str | None]:
    """The project's largest award value (amount, evidence id); see project_values."""
    vals = project_values(bag_items, ids, pid)
    return vals[0] if vals else (0.0, None)


def _num(word: str) -> int | None:
    return int(word) if word.isdigit() else P.NUM_WORDS.get(word.lower())


_UNITS = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
                                     "eighteen nineteen".split())}
_TENS = {w: n * 10 for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_BIG = {"hundred": 100, "thousand": 1000}
_WORD_NUMBER = re.compile(r"\b(?:(?:" + "|".join([*_UNITS, *_TENS, *_BIG]) + r")(?:\s+and\s+(?=(?:" + "|".join([*_UNITS, *_TENS]) + r")\b)|[\s-]+|\b))+", re.I)


def _word_value(words: str) -> int | None:
    total = part = 0
    for w in re.findall(r"[a-z]+", words.lower()):
        if w in _UNITS or w in _TENS:
            part += _UNITS.get(w, 0) + _TENS.get(w, 0)
        elif w in _BIG:
            part = max(part, 1) * _BIG[w]
            if w == "thousand":
                total, part = total + part, 0
    return total + part or None


def plain_numbers(text: str) -> str:
    """The text with every number as one figure: 'two hundred (200)', 'twenty five' and '1,000' -> '200', '25', '1000'. A bracketed
    figure that repeats the words goes with them; one that says something else stays."""
    def figure(m: re.Match) -> str:
        n = _word_value(m.group(0))
        return f"{n} " if n else m.group(0)
    text = re.sub(r"\byrs?\b\.?", "years", text or "", flags=re.I)
    text = re.sub(r"\b(?:one|a)\s+dozen\b", "12", re.sub(r"\bhalf\s+a\s+dozen\b", "6", text, flags=re.I), flags=re.I)
    text = re.sub(r"\b(two|three|four|five)\s+dozens?\b", lambda m: str(12 * _UNITS[m.group(1).lower()]), text, flags=re.I)
    out = _WORD_NUMBER.sub(figure, text)
    out = re.sub(r"(?<![\d,.])(\d{1,2}),(\d{3})\b(?![,.]\d)", r"\1\2", out)
    return re.sub(r"\b(\d+)\s*(?:nos?\.?\s*)?\(\s*0*\1\s*\)", r"\1", out)


_NUMBERED = re.compile(r"\b(?:CMMI|level|ML|ISO|version|phase|tier|grade|class|category|cat\.?|schedule|annex\w*|"
                       r"clause|section|form|no\.?|sl\.?|item|para)\s*[-:.]?\s*$", re.I)


def required_counts(text: str) -> list[int]:
    """Every 'N projects' the requirement states ('Two government software projects', 'at least one (1) project',
    'similar works: minimum 2 nos.'), excluding marks per project, years, amounts, list numbers and staff counts."""
    text = plain_numbers(text)
    out = []
    for m in _COUNT_BEFORE.finditer(text or ""):
        before = (text or "")[max(0, m.start() - 20):m.start()]
        if _NOT_A_COUNT.search(m.group(2) or "") or re.match(r"\s*[.)]", (text or "")[m.end(1):m.end(1) + 2]) or \
                _NUMBERED.search(before) or \
                re.search(r"\b(?:certificat\w*|and|with|having)\b", m.group(2) or "", re.I):
            continue
        n = _num(m.group(1))
        if n:
            out.append(n)
    for m in _COUNT_AFTER.finditer(text or ""):
        n = _num(m.group(1))
        if n:
            out.append(n)
    return out


_NUMBER_OF = re.compile(r"\b((?!(?:19|20)\d\d\b)\d{1,5})\b\+?\s*(?:nos?\.?\s*(?:of\s+)?)?((?:(?!\d)[A-Za-z/&.()-]+\s+){0,5}?)(banks?|societies|UCBs?|DCCBs?|clients?|"
                        r"customers?|projects?|institutions?|organi[sz]ations?|" + _ORG_NOUN + r")\b", re.I)


def _asked_numbers(text: str) -> list[int]:
    """Numbers of clients or projects a condition states ('200 Co-operative Banks/Societies'), from 2 upwards."""
    text = plain_numbers(text)
    return list(dict.fromkeys(int(m.group(1)) for m in _NUMBER_OF.finditer(text) if int(m.group(1)) >= 2
                              and not _NUMBERED.search(text[max(0, m.start() - 20):m.start()])
                              and not _NOT_A_COUNT.search(m.group(2)) and not re.search(r"\b(?:of|for|from|with|by|to|in|per)\b", m.group(2), re.I)))


def count_options(text: str) -> list[dict[str, Any]]:
    """'three similar works of ₹A, or two of ₹B, or one of ₹C': [{n, value, text}] when at least two alternatives
    each state their own count and rupee value; [] otherwise."""
    opts = []
    for seg in re.split(r"\bor\b|;", text or "", flags=re.I):
        counts = required_counts(seg)
        amounts = [v for v in quoted_amounts([seg]) if v >= 1e5]
        if len(counts) == 1 and amounts:
            opts.append({"n": counts[0], "value": min(amounts), "text": " ".join(seg.split())[:160]})
    return opts if len(opts) >= 2 else []


def project_count(text: str) -> dict[str, Any]:
    """{n, options, note}: n is the number of distinct qualifying projects asked for (None = not stated); options
    are count/value alternatives, each with its own count and value."""
    options = count_options(text)
    if options:
        return {"n": None, "options": options, "note": None}
    counts = required_counts(text)
    if not counts:
        return {"n": None, "options": [], "note": None}
    if len(set(counts)) > 1:
        return {"n": max(counts), "options": [], "note": f"the requirement names several counts "
                f"({', '.join(map(str, counts))}); the largest is used"}
    return {"n": counts[0], "options": [], "note": None}


# 'at least 100 co-operative banks', '15+ satisfied clients': the requirement counts CLIENTS, not projects, so several
# projects of one client count once
_CLIENT_COUNT_NOUN = re.compile(r"\b(?:banks?|societ(?:y|ies)|UCBs?|clients?|customers?|institutions?|"
                                r"organi[sz]ations?|" + _ORG_NOUN + r")\b", re.I)


def counts_clients(text: str) -> bool:
    """The counted noun of the requirement's number is a client ('100 Co-op. Banks'), not a project."""
    counted = required_counts(text)
    if not counted:
        return False
    text = plain_numbers(text)
    for m in _COUNT_BEFORE.finditer(text or ""):
        if _num(m.group(1)) in counted and not _NOT_A_COUNT.search(m.group(2) or ""):
            return bool(_CLIENT_COUNT_NOUN.fullmatch(m.group(0).split()[-1]))
    for m in _COUNT_AFTER.finditer(text or ""):
        return bool(_CLIENT_COUNT_NOUN.fullmatch(m.group(0).split()[0]))
    return False


# 'more than 200+ branches collectively from all clients', '200 branches in all': a TOTAL over all clients, never a
# condition on one project
_TOTAL_WORD = r"(?:collectively|cumulative(?:ly)?|in\s+all|in\s+total|aggregate|together|combined|put\s+together)"
_BRANCH_TOTAL = re.compile(r"(\d[\d,]*)\s*\+?\s*branches\b[^.;]{0,40}?\b" + _TOTAL_WORD + r"|\b(?:total|aggregate|"
                           r"cumulative|combined)\s+(?:of\s+)?(?:at\s+least\s+|minimum\s+(?:of\s+)?|more\s+than\s+)?"
                           r"(\d[\d,]*)\s*\+?\s*branches\b", re.I)
_BRANCHES_QUOTED = re.compile(r"(?<![\d,.])(\d[\d,]{0,5})\s*\+?\s*(?:nos\.?\s*(?:of\s+)?)?(?:\w+\s+)?branch(?:es)?\b", re.I)


def branch_total(text: str) -> int | None:
    """N of 'N branches collectively / in all' (summed over distinct clients in code), else None."""
    m = _BRANCH_TOTAL.search(text or "")
    if not m:
        return None
    n = int((m.group(1) or m.group(2)).replace(",", ""))
    return n if n > 1 else None


def quoted_branches(quotes: list[str]) -> int:
    """The largest branch count quoted for one project ('HO + 93 branches', '94 branches'), 0 if none."""
    got = [int(m.group(1).replace(",", "")) for q in quotes for m in _BRANCHES_QUOTED.finditer(q or "")]
    return max([n for n in got if 0 < n < 100000], default=0)


def _is_total_attr(text: str, total: int | None) -> bool:
    return bool(total) and bool(re.search(r"branch", text, re.I)) and \
        (bool(re.search(_TOTAL_WORD, text, re.I)) or bool(re.search(rf"\b{total}\b", text)))


_TITLE_STOP = set("the a an of and or in on for to with by from at project projects system systems services service "
                  "software development implementation design supply work works ltd limited pvt private".split())


_GENERIC_ORG = set("district central co-operative cooperative co-op bank banks urban state nagari sahakari society "
                   "societies mercantile peoples people's apex town city multistate credit primary agricultural "
                   "department government govt board corporation nigam authority municipal council university "
                   "college institute".split())


def _tokens(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9&'-]+", (s or "").lower()) if len(w) > 2 and w not in _TITLE_STOP}


def _distinct(s: str) -> set[str]:
    return {w for w in _tokens(s) if w not in _GENERIC_ORG}


def distinct_projects(projects: list[dict[str, Any]], by_id: dict[str, dict]) -> list[list[dict[str, Any]]]:
    """Group assessed projects that are one project: the same PMS project, a shared source document (also when that paper
    is filed twice, same_paper.py), or the same
    client with largely the same title (several documents, phases or PMS records of one project count once)."""
    def info(a):
        items = [by_id[i] for i in a["evidence_ids"] if i in by_id]
        return ({e.get("same_paper") or e.get("pms_doc_id") for e in items if e.get("pms_doc_id")},
                next((k for k in (client_identity(str(e.get("client") or "")) for e in items) if k), None),
                _tokens(a["project"]))
    groups: list[list[dict[str, Any]]] = []
    for a in projects:
        docs, client, title = info(a)
        home = None
        for g in groups:
            for b in g:
                bdocs, bclient, btitle = info(b)
                same_pid = a["project_id"] and a["project_id"] == b["project_id"]
                same_doc = bool(docs & bdocs)
                clients_differ = same_client(client, bclient) is False  # never generic words such as 'sahakari'
                if clients_differ and not same_pid and not same_doc:
                    continue  # two clients' projects are two projects, however alike their titles
                da, db = _distinct(a["project"]), _distinct(b["project"])
                if da and db and not (da & db) and not same_pid and not same_doc:
                    continue  # 'Buldana DCCB' and 'Yavatmal DCCB' share only generic words: two clients
                overlap = len(title & btitle) / max(1, min(len(title), len(btitle))) if title and btitle else 0
                if same_pid or same_doc or (not clients_differ and overlap >= 0.6):
                    home = g
                    break
            if home is not None:
                break
        if home is None:
            groups.append([a])
        else:
            home.append(a)
    return groups


def _filed_twice(groups: list[list[dict[str, Any]]], by_id: dict[str, dict]) -> list[str]:
    """A line for every group that holds two PMS projects because one paper is filed under both."""
    out = []
    for g in groups:
        papers: dict[str, dict[Any, str]] = {}
        for a in g:
            for e in (by_id[i] for i in a["evidence_ids"] if i in by_id):
                if e.get("same_paper"):
                    papers.setdefault(e["same_paper"], {})[a["project_id"]] = str(e.get("file_name"))
        for files in papers.values():
            if len(files) > 1:
                out.append(f"the same paper is filed under two projects in PMS ({' and '.join(sorted(files.values()))}): counted "
                           "once; check which project it belongs to")
    return list(dict.fromkeys(out))


_LEGAL_WORDS = {"the", "ltd", "limited", "pvt", "private", "and", "of", "co", "op", "operative", "cooperative",
                "bank"}


# words that say what KIND of body a client is, never which one ('sahakari', 'saccos', 'maryadit', 'mahila',
# 'development', a state or country name): two clients sharing only these are two clients
_CLIENT_GENERIC = _GENERIC_ORG | _LEGAL_WORDS | set(
    "co-op co-operative sahkari sahakari sah nagarik karmachari employees employee staff savings credit saccos society "
    "societies multi multi-state patsanstha pat sanstha maryadit mahila women karkhana sakhar sugar factory mills "
    "federation foundation group trust fund agency directorate project pmu piu dept development marketing medical "
    "zilla parishad prathamik shikshak teachers apex nagar mahanagar regional rural cooperation dist hospital "
    "indian".split()) - {"state"}
_PLACE_NAMES = {w.lower() for st in P.STATES for w in st.split()} | set(
    "india tanzania malawi botswana zimbabwe kenya uganda nigeria nepal bangladesh".split())
# the kind of body; for banks the kind of bank too: a district central bank and an urban bank of one town are two
_CLIENT_KIND = [("bank-dccb", r"district\s+central[^,]*\bbank\b|\bDCCB\b"),
                ("bank-urban", r"\burban\b[^,]*\bbank\b|\bbank\b[^,]*\burban\b"),
                ("bank-state", r"\bstate\s+co-?\s?op[^,]*\bbank\b"), ("bank-apex", r"\bapex\b[^,]*\bbank\b"),
                ("bank", r"\bbank\b"), ("society", r"\bsociet(?:y|ies)\b|\bsaccos\b|patsanstha|pat\.?\s*sanstha"),
                ("factory", r"karkhana|\bsugar\b|\bmills?\b"), ("education", r"college|universit|institute|school")]
# 'Dean, Government Medical College, Nagpur': a role before the name is not the client
_ROLE_FIRST = re.compile(r"^\s*(?:the\s+)?(?:dean|principal|director|registrar|general\s+manager|manager|ceo|"
                         r"chief\s+executive\s+officer|chairman|secretary|commissioner|officer|head)\s*$", re.I)


def client_identity(name: str) -> frozenset[str] | None:
    """Which client a name is: its distinctive words before the first comma, with what is in brackets and the words
    that only say what kind of body it is left out, plus a '#kind' marker (bank / society / factory / education)
    ('The Alpha Urban Co-operative Bank Ltd, Town' -> {alpha, #bank}; 'Alpha Mahila Multi-State Society' ->
    {alpha, #society}). None when nothing distinctive is left."""
    parts = [x for x in (name or "").split(",")]
    while len(parts) > 1 and _ROLE_FIRST.match(parts[0]):
        parts = parts[1:]
    head = re.sub(r"\([^)]*\)", " ", parts[0])
    head = re.split(r"\b(?:trading\s+as|t/a)\b", head, flags=re.I)[0]
    words = {w for w in re.findall(r"[a-z]{3,}", head.lower()) if w not in _CLIENT_GENERIC}
    if words and words <= _PLACE_NAMES:  # 'Maharashtra ... Board' / 'Maharashtra ... Corporation': a state alone is
        words |= {w for w in re.findall(r"[a-z]{3,}", head.lower())  # no client; keep what it is too
                  if w not in _LEGAL_WORDS and w not in {"the", "and", "ltd", "limited"}}
    if not words and len(parts) > 1:  # 'The City Co-operative Bank Ltd, Mysuru': the place is all that tells it apart
        words = {f"@{w}" for w in re.findall(r"[a-z]{3,}", parts[1].lower())}
    if not words:
        return None
    kind = next((k for k, rx in _CLIENT_KIND if re.search(rx, head, re.I)), None)
    return frozenset(words | ({f"#{kind}"} if kind else set()))


def same_client(a: frozenset[str] | None, b: frozenset[str] | None) -> bool | None:
    """True / False when both names are readable, None when either is not. One client written two ways keeps its
    distinctive words ('Wazo Hill SACCOS Ltd' / 'Wazo Hill Savings & Credit Co-operative Society Ltd'; 'Reserve Bank
    of Malawi for Malawi Agricultural and Industrial Investment Corporation' / 'Malawi Agricultural and Industrial
    Investment Corporation'): the same, or the shorter (2+ words) inside the longer. A single shared word (a town)
    or a different kind of body (a bank and a society of one name) is two clients."""
    if not a or not b:
        return None
    ka, kb = {w for w in a if w.startswith("#")}, {w for w in b if w.startswith("#")}
    if ka and kb and ka != kb:
        return False
    wa, wb = a - ka, b - kb
    if wa == wb:
        return True
    small, big = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    return len(small) >= 2 and small <= big


def by_client(groups: list[list[dict[str, Any]]], by_id: dict[str, dict]) -> list[list[dict[str, Any]]]:
    """Project groups merged by client (the distinctive words of the client named on the cited documents): for a
    requirement that counts clients, several projects or contracts of one client count once."""
    def key(g):
        for a in g:
            for i in a["evidence_ids"]:
                k = client_identity(str((by_id.get(i) or {}).get("client") or ""))
                if k:
                    return k
        return None
    out: list[list[dict[str, Any]]] = []
    keys: list[frozenset | None] = []
    for g in groups:
        k = key(g)
        home = next((n for n, k2 in enumerate(keys) if same_client(k, k2)), None)
        if home is not None:
            out[home].extend(g)
        else:
            out.append(list(g))
            keys.append(k)
    return out


def service_only(requirement: str, quotes: list[str]) -> bool:
    """The requirement asks for development-type work but the project's quotes show only supply, licences, hosting
    or maintenance (no design / development / implementation of their own)."""
    if not _DEV_REQ.search(requirement or ""):
        return False
    joined = " ".join(quotes)
    return bool(_SERVICE_ONLY.search(joined)) and not _DEV_DONE.search(joined)


def _ref_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def own_award(own_ref: str | None, items: list[dict]) -> str | None:
    """The file whose name or quote carries this tender's own reference number (from the rubric's tender_meta),
    i.e. the award of the tender being judged; None when the reference is unknown or too short to be distinctive."""
    key = _ref_key(own_ref)
    if len(key) < 8 or not re.search(r"\d{3,}", key):
        return None
    for e in items:
        if key in _ref_key(f"{e.get('file_name') or ''} {e.get('quote') or ''}"):
            return str(e.get("file_name") or e.get("id"))
    return None


_ATTR_LABEL = re.compile(r"^\s*(?:(?:prior|proven|relevant)\s+)?(?:experience|expertise)\s+(?:of|in|on|with)\s+", re.I)


def _covers(items: list[str], labels: list[str]) -> dict[str, list[str]]:
    """item -> the labels (the judge's option words) that name it."""
    return {i: [lab for lab in labels if item_match(i, lab) >= 0.5] for i in items}


def tie_lists(attrs: list[dict], lists: list[dict], taken: set[int] | None = None) -> list[dict[str, Any]]:
    """Tie each joined option list (alternatives.joined_lists: 'and' lists mode=all, slash lists mode=any) to its OWN
    attribute, never to an attribute another list holds:
      * kind 'options': the attribute whose options name at least half of the list's items (and two or more);
      * kind 'attrs': a mode=all, scope=bidder list whose items are each an attribute of their own (the judge read
        'experience in A and B' as attributes 'A' and 'B'), one item per attribute, every item placed.
    A list no attribute carries is left untied: nothing the judge did not read is asked of a project."""
    taken = set(taken or ())
    ties: list[dict[str, Any]] = []

    def self_only(a: dict) -> bool:  # the judge listed the attribute itself as its only 'option': no real options
        opts = a.get("options") or []
        return len(opts) == 1 and item_match(opts[0], _ATTR_LABEL.sub("", a["text"])) >= 0.9
    for k, lst in enumerate(lists):
        items = lst["options"]
        best = (0, None)
        for a in attrs:
            if not a["options"] or self_only(a) or a["n"] in taken:
                continue
            score = sum(1 for labs in _covers(items, a["options"]).values() if labs)
            if score > best[0]:
                best = (score, a)
        if best[1] is not None and best[0] >= max(2, (len(items) + 1) // 2):
            a = best[1]
            taken.add(a["n"])
            a["mode"], a["scope"] = lst["mode"], lst["scope"]
            ties.append({"id": k, "kind": "options", "n": a["n"], "list": lst, "items": items,
                         "labels": _covers(items, a["options"])})
            continue
        if lst["mode"] == "all" and lst["scope"] == "bidder":
            free = [a for a in attrs if (not a["options"] or self_only(a)) and a["n"] not in taken]
            placed: dict[str, int] = {}
            for i in items:
                scored = sorted(((item_match(i, _ATTR_LABEL.sub("", a["text"])), a["n"]) for a in free), reverse=True)
                if scored and scored[0][0] >= 0.5 and (len(scored) == 1 or scored[1][0] < scored[0][0]):
                    placed[i] = scored[0][1]
            # every item its own attribute, and no attribute that names two items ('A and B' read as one attribute)
            if len(placed) == len(items) and len(set(placed.values())) == len(items) and not any(
                    sum(item_match(i, _ATTR_LABEL.sub("", a["text"])) >= 0.5 for i in items) > 1
                    for a in free if a["n"] in placed.values()):
                for a in attrs:
                    if a["n"] in placed.values():
                        a["scope"], a["mode"] = "bidder", "all"
                taken |= set(placed.values())
                ties.append({"id": k, "kind": "attrs", "list": lst, "items": items, "attr_items": placed})
                continue
        ties.append({"id": k, "kind": "untied", "list": lst, "items": items})
    return ties


def assess(text: str, verdict: dict, bag: EvidenceBag, *, window: date | None, bid_date: date | None,
           years_n: int | None, proof: str | None, alts: dict | None,
           pms_dates: dict[str, str | None] | None = None, exclusion: str | None = None,
           own_ref: str | None = None, state: str | None = None, kind: str | None = None,
           done: dict[str, dict[str, Any]] | None = None, unchecked: tuple[str, ...] = (), window_years: int | None = None,
           window_end: date | None = None) -> dict[str, Any]:
    """Compute the experience verdict in code from the judge's structured reading and quote-backed dates, then write
    the explanation, gaps and fixes from that verdict. Pure function (no PMS, no LLM).

    Project status:
      * work_type 'different', or no verified quote cited -> related (does not count);
      * every attribute shown and work_type 'same' -> match; every core attribute shown -> close;
      * work_type 'close' (a related but different system) caps the project at close (Partially Meets);
      * award documents only where the tender asks for completion/client certificates -> close;
      * no quote-backed date of the project inside the look-back window -> close.
    Alternatives: any one option satisfies; labels must come from the quoted text; a row that excludes government
    clients ('other than Govt. sector') makes govt / PSU / government-company clients count for no client option.
    Template check: a project whose cited documents all look like unfilled templates (template.py), or whose only
    look-back date is on such a document, is at most close; a start date only on such a document cannot anchor Meets.
    Verdict: any match -> Meets; any close -> Partially Meets; else Unable to Verify.
    Years of experience ('minimum N years of experience'): from the earliest quote-backed start of a MATCH project
    (work_type same) to the bid date. A close project can anchor at most Partially Meets. The span of dated work is
    shown for transparency but does not decide. PMS record dates are shown as unverified and never lift a verdict.
    """
    pms_dates = pms_dates or {}
    by_id = {e["id"]: e for e in bag.items}
    # what the condition asks decides what an order proves, never the list of papers the tender accepts (DECISIONS 10)
    kind = kind or work_kind(text, proof)
    needs_completion = kind != "orders"
    done = done or {}
    attrs = parse_attributes(verdict.get("attributes"))
    cinfo = project_count(text)
    group_attrs: list[tuple[dict, int]] = []  # 'at least two for Central ministries': the count is code's, whom it is for the judge's
    if cinfo["n"] or cinfo["options"]:  # the number of projects is counted in code, not read per project
        own = {float(x) for x in required_counts(text)} | {float(o["n"]) for o in cinfo["options"]} | {float(o["value"]) for o in cinfo["options"]}
        kinds = [label + " " + " ".join(rx.findall(text)[:3] if not rx.groups else []) for label, rx, *_ in CLIENT_KINDS if rx.search(text)]
        for a in [a for a in attrs if _is_count_attr(a["text"]) and not a["options"]]:
            left = _demand_left(a["text"], own)
            if left and not _said_elsewhere(left, [b["text"] for b in attrs if b is not a] + kinds):
                stated = [int(x) for x in required_counts(a["text"])]
                if any(re.fullmatch(r"\d+(?:\.\d+)?", w) for w in left) or not stated:
                    a["keep"] = True  # another figure ('50 branches', 'SAP S/4 HANA'): no count of projects
                else:
                    group_attrs.append((a, max(stated)))
        # an attribute whose only 'options' are counts too ('Minimum scale: 5 banks', options ['5 or more banks'])
        # is the same count, not alternatives of the work
        attrs = [a for a in attrs if a.pop("keep", False) or not _is_count_attr(a["text"]) or
                 (a["options"] and (cinfo["options"] or not all(_is_count_attr(o) for o in a["options"])))]
    total_branches = branch_total(text)
    if total_branches:  # a total over all clients ('200+ branches collectively') is summed in code, never per project
        attrs = [a for a in attrs if not _is_total_attr(a["text"], total_branches)]
    # every option list of the requirement: the 'or' list (unless code-checked: 'N years of practice | equivalent
    # experience'), then the 'and' lists (each item asked) and slash lists; a counted requirement keeps the
    # one-project reading of its lists
    lists = [dict(x) for x in requirement_lists(text, alts)]
    for lst in lists:
        if cinfo["n"] or cinfo["options"]:
            lst["scope"] = "project"
    primary = next((x for x in lists if x.get("primary")), None)
    ties = tie_lists(attrs, [x for x in lists if not x.get("primary")])
    taken = {t["n"] for t in ties if t["kind"] == "options"} | {
        n for t in ties if t["kind"] == "attrs" for n in t["attr_items"].values()}
    options = [] if cinfo["options"] or not primary else primary["options"]  # count/value options are counted
    if options and all(_ROLE_ONLY.fullmatch(str(o).strip()) for o in options):
        options = []  # 'the OEM and/or its authorised partner': who may qualify, not alternatives of the work
    alt_attr = None
    if options:  # the attribute that carries the alternatives: the judge's, else a new one added by code
        # the judge's attribute whose options name the alternatives; else its first free attribute with options
        free = [a for a in attrs if a["options"] and a["n"] not in taken]
        scored = [(sum(1 for labs in _covers(options, a["options"]).values() if labs), a) for a in free]
        best = max(scored, key=lambda x: x[0], default=(0, None))
        alt_attr = best[1] if best[0] > 0 else (free[0] if free else None)
        if alt_attr is None:  # the judge wrote the alternatives into an attribute without listing them as options
            named = [(sum(1 for o in options if re.search(re.escape(o.split()[-1]), a["text"], re.I)), a)
                     for a in attrs if a["n"] not in taken]
            best = max(named, key=lambda x: x[0], default=(0, None))
            if best[1] is not None and best[0] >= max(2, (len(options) + 1) // 2):
                alt_attr = best[1]
                alt_attr["options"] = options
        if alt_attr is None:
            alt_attr = {"n": max([a["n"] for a in attrs] or [0]) + 1, "text": "one of: " + " | ".join(options),
                        "core": True, "options": options}
            attrs.append(alt_attr)
        alt_attr["core"] = True
    client_attr = bool(options) and sum(bool(_CLIENT_OPTION.search(o)) for o in options) * 2 >= len(options)
    # the specific client kinds asked ('universities', 'banks', ...): a client of another kind never counts
    client_kinds, client_kind_attr = asked_client_kinds(options, client_attr, attrs, text,
                                                        alt_attr["n"] if alt_attr else None)
    set_text = set_condition(text)
    # an attribute with a single 'option' (the attribute itself) has no alternatives: it can be the set condition
    set_attrs = {a["n"] for a in attrs if set_text and len(a["options"] or []) <= 1 and
                 _overlap(a["text"], set_text) >= 0.6}
    for a in attrs:
        if a["n"] in set_attrs:
            a["core"] = False
            a["set_level"] = True
            a["scope"] = "bidder"
    # things asked of the bidder's work as a whole, each its own attribute ('experience in A and B'): any project
    # may show each; a project counts only if it shows at least one of them
    bidder_ns = {n for t in ties if t["kind"] == "attrs" for n in t["attr_items"].values()} - set_attrs
    option_ties = [t for t in ties if t["kind"] == "options"]
    valid = {a["n"] for a in attrs} - set_attrs - bidder_ns
    group_ns = {a["n"] for a, _ in group_attrs}
    core = {a["n"] for a in attrs if a["core"] and a["n"] not in bidder_ns} or ({min(valid)} if valid else set())
    names = {a["n"]: a["text"] for a in attrs}
    assessed, review, rule_applied = [], [], False
    template_fixes: list[str] = []
    template_gaps: list[str] = []
    # a row that only names papers to attach asks for no work: two readings that differ on a paper are no doubt about a project
    papers_only = bool(core) and all(_PAPERS_ASKED.search(names[n]) for n in core if n in names)
    todo = [jp for jp in verdict.get("projects") or [] if isinstance(jp, dict)]
    while todo:
        jp = todo.pop(0)
        doubt = jp.get("doubt")  # the second look at a dropped project, on what at least one reading sees
        said_before = len(review)
        ids = [i for i in jp.get("evidence_ids") or [] if i in by_id and by_id[i].get("extracted_by") == "llm"]
        pids = [(by_id[i].get("values") or {}).get("project_id") for i in ids]
        pid = max(dict.fromkeys(x for x in pids if x), key=pids.count) if any(pids) else None  # a tie: the first cited
        shown_by = done.get(pid) if pid else None  # what the client's papers say about the asked work (done.py)
        ids += [i for i in (shown_by or {}).get("evidence_ids") or [] if i in by_id and i not in ids]
        quotes = [by_id[i]["quote"] for i in ids]
        # the second look may take the industry from the project's title or its client ('soya unit'): possible at most
        named_by = list(dict.fromkeys(str(by_id[i].get(k) or "") for i in ids for k in ("project_title", "client"))) if doubt else []
        said_shown = {int(x) for x in jp.get("shows") or [] if str(x).strip().isdigit()}
        shows = said_shown & (valid | set_attrs | bidder_ns)
        work_type = str(jp.get("work_type") or jp.get("kind") or "").lower()
        in_larger = work_type == "part"  # a duty of a larger contract: the asked work, but its own completion is not shown
        work_type = "same" if in_larger else work_type if work_type in ("same", "close", "different") else "different"
        if work_type != "different" and service_only(text, quotes):
            why_pre = ["its quotes show only supply / hosting / maintenance, not development"]
            if not doubt:
                work_type, rule_applied = "different", True
        else:
            why_pre = []
        client_type = str(jp.get("client_type") or "unknown").lower()
        why = list(why_pre)
        excluded_attr = None
        chosen: list[dict[str, str]] = []
        if alt_attr is not None:
            shown = jp.get("options_shown") or {}
            raw = shown.get(str(alt_attr["n"])) or shown.get(alt_attr["n"]) or []
            if raw and client_attr and exclusion and client_type in GOVT_TYPES:
                # the row excludes government clients: a client option claimed for one never counts
                rule_applied = True
                why.append(f"client is {client_type.replace('_', ' ')}: excluded by '{exclusion}'")
                chosen = []
                excluded_attr = alt_attr["n"]
            else:
                chosen = validate_options(raw, options, quotes + named_by, client_attr, loose=bool(doubt))
        kind_miss = None
        if client_kinds and client_kind_attr is not None and client_kind_attr not in set_attrs and excluded_attr is None:
            kind_miss = client_kind_miss(client_kinds, [str(by_id[i].get("client") or "") for i in ids], client_type,
                                         option_quoted=bool(chosen))
            if kind_miss:  # neither 'close' nor a counted option: the client is of another kind than asked
                rule_applied = True
                why.append(kind_miss)
                chosen = []
                shows.discard(client_kind_attr)
        if alt_attr is not None:
            if any(c.get("relabelled_from") for c in chosen):
                rule_applied = True
            shows.discard(alt_attr["n"])
            if chosen:
                shows.add(alt_attr["n"])
        lists_shown: dict[int, list[str]] = {}
        lists_quoted: list[dict[str, str]] = []
        for t in option_ties:  # each list on its own attribute
            a_t = next(a for a in attrs if a["n"] == t["n"])
            shown_t = jp.get("options_shown") or {}
            raw_t = shown_t.get(str(t["n"])) or shown_t.get(t["n"]) or []
            client_t = sum(bool(_CLIENT_OPTION.search(o)) for o in a_t["options"]) * 2 >= len(a_t["options"])
            if raw_t and client_t and exclusion and client_type in GOVT_TYPES:
                rule_applied = True
                why.append(f"client is {client_type.replace('_', ' ')}: excluded by '{exclusion}'")
                got_t = []
            else:
                got_t = validate_options(raw_t, a_t["options"], quotes + named_by, client_t, loose=bool(doubt))
            if any(c.get("relabelled_from") for c in got_t):
                rule_applied = True
            items_t = [i for i in t["items"] if any(c["option"] in t["labels"][i] for c in got_t)]
            lists_shown[t["id"]] = items_t
            lists_quoted += got_t
            shows.discard(t["n"])
            if t["list"]["mode"] == "all" and t["list"]["scope"] == "project":
                if items_t and len(items_t) == len(t["items"]):  # ONE project must show every item
                    shows.add(t["n"])
                elif items_t:
                    rule_applied = True
                    why.append("shows only " + ", ".join(items_t) + " of " + " | ".join(t["items"])
                               + " (each one is asked of the same project)")
            elif got_t:  # one option is enough (any), or the kind of work for a list asked of the bidder (all)
                shows.add(t["n"])
        threshold = min(o["value"] for o in cinfo["options"]) if cinfo["options"] else value_threshold(text)
        named = _COMPONENT_VALUE.search(text)
        own_amounts = {float(threshold or 0)} | {float(o["value"]) for o in cinfo["options"]} | {float(o["n"]) for o in cinfo["options"]} | {float(x) for x in required_counts(text)}
        component = "|".join(re.escape(w) for w in re.findall(r"[A-Za-z]{5,}", named.group(1))) if named and threshold else ""
        # the largest quote-backed amount of the project (its award, not a later renewal / O&M contract)
        award_values = project_values(bag.items, ids, pid)
        best_amount, value_eid = award_values[0] if award_values else (0.0, None)
        value_conflict = None
        value_ids: list[str] = []
        under_value = False
        only_paid = False
        award_undated = False
        paired_date: str | None = None
        dates = own_dates = _activity_dates(bag, pid)
        for other in dict.fromkeys(x for x in pids if x and x != pid):
            # the cited quotes come from several PMS records (contracts) of the work: a later order of one record
            # never hides the dates of an earlier contract the judge cited for the same work
            dates = sorted(set(dates) | set(_activity_dates(bag, other)))
        if threshold and window and best_amount >= threshold and award_window(text):
            same = same_award_value(award_values, dates, by_id, threshold, window)
            if same["pair"]:  # one award document gives both the value and the in-window date
                best_amount, value_eid, paired_date = same["pair"]
            else:
                rule_applied = True
                bv, bid_, bdate = same["big"]
                small = same["small_inside"]
                small_txt = (f"; its award inside the window ({small[1]}, {small[2].isoformat()}) is only "
                             f"₹{small[0] / 1e5:,.2f} lakh" if small else "")
                no_reach = (f"no award of the project dated inside the window reaches ₹{threshold / 1e5:,.0f} lakh"
                            + (f" (largest: ₹{small[0] / 1e5:,.2f} lakh, {small[1]}, dated {small[2].isoformat()})"
                               if small else ""))
                if same["state"] == "undated":  # the passing award's own date is not quoted: cannot place it
                    award_undated = True
                    why.append(f"the award giving ₹{bv / 1e5:,.2f} lakh ({bid_}) has no quote-backed award date of "
                               f"its own to place it in the look-back window (from {window.isoformat()}){small_txt}; "
                               "a date of another document of the project is not used")
                else:  # value and date from two different awards: never combined
                    best_amount, value_eid = (small[0], small[1]) if small else (0.0, None)
                    under_value = True
                    why.append(f"the award giving ₹{bv / 1e5:,.2f} lakh ({bid_}) is dated {bdate.isoformat()}, before "
                               f"the look-back start {window.isoformat()}; {no_reach}; value and date must come from "
                               "the same award")
        if total_value(text):  # the total is added up below, never asked of this project
            shows |= {a["n"] for a in attrs if _ALL_TOGETHER.search(a["text"]) and amounts.read_amounts(a["text"])}
        if threshold:  # a minimum contract value is checked in code against amounts quoted on the project's pages
            about_value = {a["n"] for a in attrs if a["n"] != client_kind_attr and VALUE_ATTR.search(a["text"])}
            # code answers for a condition only when nothing but the amount it compares is in it ('online fee collection', 'another of 5 crore')
            value_attrs = {a["n"] for a in attrs if a["n"] in about_value and (not (left := _demand_left(a["text"], own_amounts)) or not any(
                re.search(r"\d", w) for w in left) and _said_elsewhere(left, [b["text"] for b in attrs if b is not a]))}
            best = best_amount
            if under_value:  # the passing value is on an award outside the window (said above)
                shows -= about_value
            elif best >= threshold:
                if component and not re.search(rf"(?:{component})(?:(?!\btotal\b|\bcontract\b)[^;]){{0,60}}?(?:Rs\.?|INR|₹|\d)",
                                                str((by_id.get(value_eid) or {}).get("quote") or ""), re.I):
                    # the condition asks for the value of one component: the total of a larger contract does not show it
                    value_conflict = (f"₹{best / 1e5:,.2f} lakh is the value of the whole contract; the value of the part asked "
                                      "for is not stated separately")
                    why.append(value_conflict)
                    review.append(f"{jp.get('project')}: {value_conflict}")
                    rule_applied = True
                net = net_of_tax(text, str((by_id.get(value_eid) or {}).get("quote") or ""), best)
                if net is not None and net < threshold and not value_conflict:
                    value_conflict = f"₹{best / 1e5:,.2f} lakh includes GST; without it the value is about ₹{net / 1e5:,.2f} lakh, below ₹{threshold / 1e5:,.2f} lakh"
                    why.append(value_conflict)
                    review.append(f"{jp.get('project')}: {value_conflict}")
                    rule_applied = True
                if value_eid and value_eid not in ids:  # the award amount the judge did not cite is cited here
                    value_ids.append(value_eid)
                shows |= value_attrs
                # two values for what may be the SAME award (one LoI / order / contract or its amendment) and only
                # the larger passes: at most Partially Meets. A later AMC / O&M / renewal contract is an award of its
                # own and is no conflict: the original award counts on its own proof.
                lower = [(v, i, award_relation(by_id[value_eid], by_id[i])) for v, i in award_values[1:]
                         if v < threshold and value_eid in by_id and i in by_id]
                lower = [x for x in lower if x[2] != "separate"]
                if lower and not value_conflict:
                    how = "the same award" if lower[0][2] == "same" else "the same award or not (cannot tell)"
                    value_conflict = (f"two values for {how}: ₹{best / 1e5:,.2f} lakh ({value_eid}) reaches "
                                      f"₹{threshold / 1e5:,.0f} lakh, ₹{lower[0][0] / 1e5:,.2f} lakh ({lower[0][1]}) "
                                      f"does not; counts at most as Partially Meets")
                    why.append(value_conflict)
                    review.append(f"{jp.get('project')}: {value_conflict}")
                    rule_applied = True
            elif not best and (paid := paid_amount(bag.items, ids))[0] >= threshold:
                # only the money paid is stated and it reaches the minimum: the order's value is likely enough, not shown
                shows |= value_attrs
                only_paid, rule_applied = True, True
                why.append(f"₹{paid[0] / 1e5:,.2f} lakh is the amount paid ({paid[1]}), not the value of the order; the order "
                           "value is not shown")
                review.append(f"{jp.get('project')}: get the order or contract that states its value")
            else:  # whatever the judge read: no quoted amount reaches the minimum -> the project cannot count
                shows -= about_value
                under_value = True
                rule_applied = True
                why.append(f"no quoted amount reaches ₹{threshold / 1e5:,.0f} lakh"
                           + (f" (largest quoted ₹{best / 1e5:,.2f} lakh)" if best else ""))
        set_shown = shows & set_attrs
        bidder_shown = shows & bidder_ns
        shows = shows - set_attrs - bidder_ns
        unsaid: set[int] = set()
        bank_miss = other_kind_of_bank(text, [str(by_id[i].get("client") or "") for i in ids])  # a fact, for counted projects too
        if doubt:  # a side condition about the client that no paper states does not end the doubt (DECISIONS 5)
            unsaid = {n for n in valid - shows if _SIDE_CONDITION.search(names.get(n, ""))}
            why += [f"not stated: {names[n]}" for n in sorted(unsaid)]
            shows = shows | (unsaid if core & shows or not core else set())
        missing = sorted(valid - shows)
        if not ids or work_type == "different" or not (valid or bidder_ns):
            status = "related"
        elif bidder_ns and not bidder_shown:  # none of the things asked of the bidder
            status = "related"
        elif not missing:
            status = "match"
        elif core <= shows:
            status = "close"
        else:
            status = "related"
        if (under_value or bank_miss) and status in ("match", "close"):
            status = "related"
            why += [bank_miss] if bank_miss else []
        if kind_miss and status in ("match", "close"):
            status = "related"
        if value_conflict and status == "match":
            status = "close"
        if (award_undated or only_paid) and status == "match":
            status = "close"
        if status == "match" and work_type == "close":
            status, rule_applied = "close", True
        if in_larger and status in ("match", "close"):
            status, rule_applied = "close", True
            why.append("the asked work is one duty of a larger contract; that this part was completed is not stated: counts "
                       "at most as Partially Meets")
        if status == "close" and work_type == "close":
            why.append("related but different kind of system (work type close): counts at most as Partially Meets")
        pending = [i for i in ids if PROOF_RANK.get(by_id[i].get("document_type"), 5) <= 1
                   and PENDING.search(by_id[i]["quote"])]
        pending_docs = {by_id[i].get("pms_doc_id") for i in pending}
        real_done, template_done = completion_proof(ids, by_id)
        done_ids = [i for i in real_done if by_id[i].get("pms_doc_id") not in pending_docs]
        if shown_by is not None and needs_completion and status in ("match", "close") and not (template_done and not real_done):
            if shown_by["ok"]:
                done_ids = done_ids or ids
            else:
                if status == "match":
                    status, rule_applied = "close", True
                why.append(shown_by["why"])
                done_ids = ids  # said: no second reason about the same paper
        elif status in ("match", "close") and pending and not done_ids:
            if status == "match":
                status, rule_applied = "close", True
            why.append("its completion-type document says the work is still pending ('"
                       + " ".join(PENDING.search(by_id[pending[0]]["quote"]).group(0).split()) + "'): completed work "
                       "is not shown")
        elif status == "match" and needs_completion and not done_ids:
            status, rule_applied = "close", True
            if template_done:
                refs = sorted({template_ref(by_id[i]) for i in template_done})
                why.append("its completion paper " + "; ".join(refs) + ": the award is shown, completed work is not")
                template_fixes.extend(f"get the signed copy of {by_id[i].get('file_name')}" for i in template_done)
            else:
                why.append("only award documents (LoI / work order / contract): award is shown, completed work is not")
        if status in ("match", "close") and ids and all(by_id[i].get("document_type") == "Empanelment Letter" for i in ids):
            status, rule_applied = "related", True
            why.append("only a panel letter: it shows neither an order nor work done")
        if status == "match" and ids and all(flagged(by_id[i]) for i in ids):
            status, rule_applied = "close", True
            refs = sorted({template_ref(by_id[i]) for i in ids})
            why.append("rests only on " + "; ".join(refs))
            template_fixes.extend(f"get the signed copy of {by_id[i].get('file_name')}" for i in ids)
        date_ids: list[str] = []
        undated_status = None  # the status it would have if a quote-backed date placed it in the window
        cutoff = status_date(text) or bid_date
        dated_docs = {by_id[eid].get("pms_doc_id") for _, eid, _ in dates if eid in by_id}
        early = [i for i in ids if cutoff and by_id[i].get("document_type") in AWARD_DOCS and by_id[i].get("pms_doc_id") not in dated_docs
                 and (rec := _when(by_id[i].get("document_date"))) and rec <= cutoff and (not window or rec >= window)]
        if cutoff and dates and status in ("match", "close") and min(d for d, _, _ in dates) > cutoff and early:
            # its order is in time by the PMS record, only its later paper shows a date on the page: possible, not proven
            status, rule_applied = "close", True
            e = by_id[early[0]]
            why.append(f"no date can be read on its order ({e.get('file_name')}); only the PMS record says {str(e.get('document_date'))[:10]} (unverified)")
            review.append(f"{jp.get('project')}: read the date of the order on {e.get('file_name')}; its other paper is dated after the bid")
            dates = []
        elif cutoff and dates and status in ("match", "close") and all(r == "end" and d > cutoff for d, _, r in dates):
            # only the END of the contract is read, and it lies after the bid: when it began is not shown
            status, rule_applied = "close", True
            why.append(f"only the end of its contract is dated ({max(d for d, _, _ in dates).isoformat()}); when it began is not shown")
            review.append(f"{jp.get('project')}: read the start of the contract period on its papers")
        elif cutoff and dates and status in ("match", "close") and min(d for d, _, _ in dates) > cutoff:
            status, rule_applied = "related", True  # every quote-backed date of the work is after the reference date
            why.append(f"its earliest quote-backed date {min(d for d, _, _ in dates).isoformat()} is after "
                       f"{cutoff.isoformat()}, the date the requirement is judged at")
        # papers the PMS record dates after the reference date could not be submitted with the bid. The record date never
        # proves a project, but it stops one: a page date that says otherwise is a misread scan or another paper's date
        late = [i for i in ids if cutoff and (rec := _when(by_id[i].get("document_date"))) and rec > cutoff]
        if late and status in ("match", "close"):
            late_papers = "; ".join(sorted({f"{by_id[i].get('file_name')} ({str(by_id[i].get('document_date'))[:10]})" for i in late}))
            stated = any(d <= cutoff and by_id[eid].get("document_type") in DONE_DOCS for d, eid, _ in dates if eid in by_id)
            if len(late) < len(ids) or stated:  # earlier papers remain, or a client's later letter states an earlier fact
                status, rule_applied = "close" if status == "match" else status, True
                why.append(f"partly shown by papers dated after {cutoff.isoformat()}: {late_papers}")
            else:
                status, rule_applied = "related", True
                why.append(f"its papers are dated after {cutoff.isoformat()}, the date the requirement is judged at: {late_papers}")
                review.append(f"{jp.get('project')}: not counted, its papers are dated after the bid ({late_papers}); if a date is wrong in "
                              "PMS, correct it there")
        # a project the judge put together from two PMS records may not borrow the other record's date: when only that one
        # places it in time, the work of this record is not shown to be done by then
        def in_time(ds):
            return [d for d in ds if (not cutoff or d[0] <= cutoff) and (not window or d[0] >= window)]
        if status == "match" and own_dates and not in_time(own_dates) and in_time(dates):
            status, rule_applied = "close", True
            why.append("its own dates (" + ", ".join(d.isoformat() for d, _, _ in own_dates[:3]) + ") do not place it in time; the date "
                       "that does belongs to another contract of the same client")
        if window and status in ("match", "close"):
            order_dates = [d for d in dates if d[2] in ("award", "start")]
            on_order = orders_in_period(text, kind)
            inside = [d for d in (order_dates if on_order else dates) if d[0] >= window]
            clean_inside = [d for d in inside if not flagged(by_id.get(d[1]))]
            if inside and status == "match" and not clean_inside:
                status, rule_applied = "close", True
                why.append(f"its only look-back date is on {template_ref(by_id[inside[-1][1]])}")
                template_fixes.append(f"get the signed copy of {by_id[inside[-1][1]].get('file_name')}")
            cont = continuing_dates(bag, pid) if not inside and not on_order and continuing_window(text) else []
            cont_in = [d for d in cont if d[0] >= window and (not cutoff or d[0] <= cutoff)]
            # an order that began by the reference date and runs past it: the work is ongoing in the window
            ongoing = [d for d in cont if cutoff and d[0] > cutoff] if any(
                cutoff and d[0] <= cutoff and d[2] in ("award", "start") for d in cont) else []
            if paired_date:  # the date of the very award that gives the value
                date_ids.append(paired_date)
            elif inside:
                date_ids.append((clean_inside or inside)[-1][1])
            elif cont_in or ongoing:  # a continuing order of the same project places the work in the window
                use = (cont_in or ongoing)[-1]
                date_ids += [use[1], use[3]]
                rule_applied = True
                own = (f"its own latest quote-backed date {dates[-1][0].isoformat()} is before the look-back start"
                       if dates else "its own documents carry no quote-backed date")
                why.append(f"continuing order of the same project ({by_id[use[3]].get('file_name')}, which names it) "
                           f"dated to {use[0].isoformat()} places the work in the look-back window (from "
                           f"{window.isoformat()}); {own}")
            elif on_order and dates and not order_dates:  # its work is dated, the order itself is not
                status, rule_applied = "close", True
                why.append(f"the date of its order is not shown (the condition asks for orders received from {window.isoformat()})")
            elif on_order and dates:
                status, rule_applied = "related", True
                why.append(f"its order is dated {order_dates[-1][0].isoformat()}, before the period the condition asks for (from {window.isoformat()})")
            elif dates:  # proven outside the window: whatever the judge read, the project cannot count
                status, rule_applied = "related", True
                why.append(f"latest quote-backed date {dates[-1][0].isoformat()} is before the look-back start "
                           f"{window.isoformat()}")
            elif year_only := [e for e in bag.items if (e.get("values") or {}).get("made_in") and not flagged(e)
                               and e["values"].get("project_id") == pid and date(e["values"]["made_in"], 1, 1) >= window
                               and (not cutoff or (date(e["values"]["made_in"], 1, 1) <= cutoff
                                                   and str(pms_dates.get(pid) or "")[:10] <= cutoff.isoformat()))]:
                # only the year of signing can be read: inside the window by its year, never more than Partially Meets
                date_ids.append(year_only[0]["id"])
                rule_applied, status = True, "close"
                note = (f"the scan shows only the year of signing ({year_only[0]['values']['made_in']}, "
                        f"{year_only[0].get('file_name')} p.{year_only[0].get('page')}): day and month are not readable")
                why.append(note)
                review.append(f"{jp.get('project')}: {note}; read the date on the page itself")
            elif status in ("match", "close") and work_type == "same" and not missing and (
                    rec := _when(pms_dates.get(pid))) and window <= rec <= (cutoff or rec):
                # everything asked is quoted and no paper shows a date: the date is the one side condition left open. The
                # PMS record's date is not proof: possible, never proven
                undated_status, rule_applied, status = status, True, "close"
                note = f"no date can be read on its papers; only the PMS record says {rec.isoformat()} (unverified)"
                why.append(note)
                review.append(f"{jp.get('project')}: {note}: read the signing date on the paper itself before relying on it")
            else:  # a look-back window and no quote-backed date: the project cannot count
                if status in ("match", "close"):
                    undated_status = status
                    status, rule_applied = "related", True
                why.append("date not shown in the documents (no quote-backed date to place it in the look-back period)")
                if pms_dates.get(pid) and pms_dates[pid] >= window.isoformat():
                    review.append(f"{jp.get('project')}: PMS record date {pms_dates[pid]} (unverified) would place it "
                                  "in the look-back period; it is not used")
        if status == "match" and ids and all(by_id[i].get("contractor") for i in ids if by_id[i].get("extracted_by") != "pms_record"):
            status, rule_applied = "close", True  # work done through another company is possible, not proven (DECISIONS 7)
            why.append(f"its papers name {by_id[ids[0]].get('contractor')} as the contractor and do not name the bidder")
            review.append(f"{jp.get('project')}: its papers are made out to {by_id[ids[0]].get('contractor')}, not to the bidder")
        if window_end and status == "match" and dates and not paired_date:  # the period has an end: the work (or its completion) must lie before it too
            done_in = [d for d in dates if d[2] in ("end", "done_by")] if _COMPLETION_ASKED.search(text) else dates
            if not any((not window or d[0] >= window) and d[0] <= window_end for d in done_in):
                status, rule_applied = "close", True
                why.append(f"the period asked ends on {window_end.isoformat()}; its papers show " + (f"{'completion by' if done_in is not dates else 'the date'} "
                           + ", ".join(d[0].isoformat() for d in done_in[:2]) if done_in else "no date of completion"))
        own = own_award(own_ref, [by_id[i] for i in ids])
        if own:  # the award of the very tender being judged is never past experience for it
            undated_status = None
            if status in ("match", "close"):
                status, rule_applied = "related", True
            why.append(f"it is the award of this tender itself (reference {own_ref} on {own}); never past experience")
        if status == "match" and NEGATIVE.search(str(jp.get("reason") or "")):
            review.append(f"{jp.get('project')}: the judge's own reason says '{NEGATIVE.search(str(jp.get('reason'))).group(0)}' "
                          "for a project it rated as fully matching")
        if status == "related" and not doubt and jp.get("wide") and not papers_only and not kind_miss and not under_value and not own and not bank_miss:
            # dropped by one reading or by a word pattern, not by two agreeing readings or a hard fact: looked at once more
            del review[said_before:]
            todo.insert(0, {**jp["wide"], "strict": {"why": why, "work_type": work_type, "missing": missing}})
            continue
        if doubt:
            if status in ("match", "close"):
                status, rule_applied = "close", True
                before = (jp.get("strict") or {}).get("why") or []
                unseen = [names.get(n, str(n)) for n in (jp.get("strict") or {}).get("missing") or [] if n in shows and n not in unsaid]
                unsaid_only = "same parts" in doubt and not before and not unseen and any(w.startswith("not stated: ") for w in why)
                reason = doubt if "disagree" in doubt or "only one of" in doubt or not before else before[0]
                if unsaid_only:
                    reason = next(w for w in why if w.startswith("not stated: "))
                    why.remove(reason)
                if "same parts" in reason and unseen:
                    reason += f" (only one sees: {'; '.join(unseen)})"
                why.insert(0, reason + ": possible, not counted")
                review.append(f"{jp.get('project')}: decide whether it shows what is asked; {reason}")
            else:  # it stays dropped: with the reasons of the first look
                why = list(dict.fromkeys(((jp.get("strict") or {}).get("why") or []) + why))
        assessed.append({"set_shown": sorted(set_shown), "bidder_shown": sorted(bidder_shown), "group_shown": sorted(said_shown & group_ns),
                         "lists_shown": lists_shown, "lists_quoted": lists_quoted,
                         "project": str(jp.get("project") or ""), "project_id": pid,
                         "status": status,
                         "kind": work_type, "work_type": work_type, "client_type": client_type,
                         "evidence_ids": ids, "date_evidence_ids": date_ids, "value_evidence_ids": value_ids,
                         "value_evidence_id": value_eid if threshold else None,
                         "dates": [(d.isoformat(), r) for d, _, r in dates], "undated_status": undated_status,
                         "shows": sorted(shows), "missing": missing,
                         "alternatives_shown": [c["option"] for c in chosen],
                         "alternatives_quoted": chosen, "caveats": why, "excluded_attr": excluded_attr,
                         "judge_reason": str(jp.get("reason") or ""), "best_amount": best_amount})
    matches = [a for a in assessed if a["status"] == "match"]
    closes = [a for a in assessed if a["status"] == "close"]
    used_projects = matches + closes
    duration: dict[str, Any] | None = None
    years_ok = True
    if years_n:
        def first_start(group, unflagged_only=False):
            ds = [(d, eid, a["project"]) for a in group
                  for d, eid, _ in _activity_dates(bag, a["project_id"], unflagged_only)]
            return min(ds) if ds else None
        anchor_meets = first_start(matches, unflagged_only=True)   # only an unflagged date can decide a Meets
        anchor_flagged = first_start(matches)
        anchor_any = first_start(used_projects)
        if anchor_flagged and bid_date and flagged(by_id.get(anchor_flagged[1])) and \
                _years(anchor_flagged[0], bid_date) >= years_n and \
                not (anchor_meets and _years(anchor_meets[0], bid_date) >= years_n):
            e = by_id[anchor_flagged[1]]
            rule_applied = True
            template_gaps.append(f"the start date that gives {years_n} years ({anchor_flagged[0].isoformat()}, "
                                 f"{_years(anchor_flagged[0], bid_date):.1f} years) is only on {template_ref(e)}")
            template_fixes.append(f"get the signed copy of {e.get('file_name')} (or another signed document that "
                                  f"states the {anchor_flagged[0].isoformat()} start)")
        deciding = matches if (anchor_meets and _years(anchor_meets[0], bid_date or anchor_meets[0]) >= years_n) \
            else used_projects
        all_dates = sorted(d for a in deciding for d, _, _ in _activity_dates(bag, a["project_id"])
                           if not bid_date or d <= bid_date)
        duration = {"required_years": years_n, "rule": "earliest quote-backed start of matching work to the bid date",
                    "years_since_first": None, "first_date": None, "first_project": None, "anchored_on": None,
                    "dated_work_from": all_dates[0].isoformat() if all_dates else None,
                    "dated_work_to": all_dates[-1].isoformat() if all_dates else None,
                    "dated_work_span_years": round(_years(all_dates[0], all_dates[-1]), 1) if all_dates else None,
                    "evidence_ids": []}
        years_ok = False
        anchor = anchor_meets or anchor_any
        if anchor and bid_date:
            since = _years(anchor[0], bid_date)
            duration.update(years_since_first=round(since, 1), first_date=anchor[0].isoformat(),
                            first_project=anchor[2], anchored_on="match" if anchor_meets else "close",
                            evidence_ids=[anchor[1]])
            years_ok = bool(anchor_meets) and since >= years_n
            if not anchor_meets and since >= years_n:
                rule_applied = True  # only a close project reaches back far enough: at most Partially Meets

        def earlier_record(a: dict) -> bool:  # the PMS record claims an earlier start than any quoted date
            record = pms_dates.get(a["project_id"])
            quoted = [d for d, _, _ in _activity_dates(bag, a["project_id"])]
            return bool(record) and (not quoted or record < min(quoted).isoformat())
        unverified = [(pms_dates[a["project_id"]], a["project"]) for a in used_projects if earlier_record(a)]
        if not years_ok and unverified:
            earliest = min(unverified)
            review.append(f"PMS record start {earliest[0]} for {earliest[1]} (unverified) would change the years of "
                          "experience; it is not used")
    # ---- verdict in code
    if matches:
        verdict_value = MEETS
    elif closes:
        verdict_value = PARTIAL
    else:
        verdict_value = UTV
    # a number of clients or projects that neither code counts nor the judge holds as an attribute: nobody has checked it
    unread = [n for n in _asked_numbers(text) if not cinfo["options"] and n > (cinfo["n"] or 0) and n != total_branches
              and not any(re.search(rf"\b{n}\b", plain_numbers(a["text"])) for a in attrs)]
    if unread and verdict_value == MEETS:
        verdict_value, rule_applied = PARTIAL, True
        review.append(f"the number {', '.join(map(str, unread))} of the condition was not checked")
    open_points = list(unchecked) + [f"'{x}'" for x in unread_figures(text, attrs, window_years)]
    if open_points and verdict_value == MEETS:  # what nobody checked is never taken as met
        verdict_value, rule_applied = PARTIAL, True
    review += [f"not checked: {x}" for x in open_points]
    for a, need in group_attrs:  # code counts the projects, the judge says for which of them the rest of the line is shown
        seen = len({m["project_id"] or m["project"] for m in matches if a["n"] in m["group_shown"]})
        if matches and seen < need:
            group_gap = f"'{a['text']}': shown for {seen} of the {len(matches)} counted projects, {need} asked"
            if verdict_value == MEETS:
                verdict_value, rule_applied = PARTIAL, True
            open_points.append(group_gap)
            review.append(group_gap)
    # ---- number of projects (in code): distinct projects that pass every per-project condition ('match');
    # close projects never count towards the number
    count = {"required": cinfo["n"], "options": cinfo["options"], "counted": [], "satisfied_option": None,
             "note": cinfo["note"]}
    groups = distinct_projects(matches, by_id)
    if cinfo["n"] and counts_clients(text):  # clients are counted: several projects of one client count once
        groups = by_client(groups, by_id)
    count["counted"] = [g[0]["project"] for g in groups]
    count_line = None
    if cinfo["options"] and matches:
        best = None
        for o in cinfo["options"]:
            ok = [g for g in groups if max(a["best_amount"] for a in g) >= o["value"]]
            o_res = {**o, "shown": len(ok), "projects": [g[0]["project"] for g in ok]}
            if len(ok) >= o["n"] and (best is None or o["n"] <= best["n"]):
                best = o_res
            count.setdefault("by_option", []).append(o_res)
        if best:
            count["satisfied_option"] = best
            count_line = (f"Count: {best['shown']} distinct project(s) of at least ₹{best['value'] / 1e5:,.0f} lakh "
                          f"shown, {best['n']} required by the option '{best['text']}' ({'; '.join(best['projects'])}).")
        else:
            verdict_value, rule_applied = PARTIAL, True
            near = max(count["by_option"], key=lambda o: (o["shown"] / o["n"], -o["n"]))
            count_line = (f"Count: no option is met; closest: {near['shown']} of {near['n']} shown for '{near['text']}'"
                          + (f" ({'; '.join(near['projects'])})" if near["projects"] else "") + ".")
            count["shortfall"] = f"{near['shown']} of {near['n']} shown"
    elif cinfo["n"] and cinfo["n"] > 1 and matches:
        unit = "clients" if counts_clients(text) else "projects"
        if len(groups) >= cinfo["n"]:
            count_line = (f"Count: {len(groups)} distinct {unit} shown, {cinfo['n']} required "
                          f"({'; '.join(count['counted'])}).")
        else:
            verdict_value, rule_applied = PARTIAL, True
            count_line = (f"Count: {len(groups)} of {cinfo['n']}{' clients' if unit == 'clients' else ''} shown; counted: {'; '.join(count['counted'])}. "
                          + ("The number is added up over distinct clients across projects, never asked of one "
                             "project; a client counts only if its project meets every other condition."
                             if unit == "clients" else
                             "A project counts only if it meets every condition; documents, phases or records of one "
                             "project count once."))
            count["shortfall"] = f"{len(groups)} of {cinfo['n']} shown"
    if (whole := total_value(text)) and matches:  # a value asked of all projects together is added up over the ones that count
        each = [max(a["best_amount"] or 0 for a in g) for g in groups]
        said = f"Total value: ₹{sum(each) / 1e5:,.2f} lakh over {len(groups)} project(s) that count, ₹{whole / 1e5:,.2f} lakh asked."
        count_line = f"{count_line} {said}" if count_line else said
        if sum(each) < whole:
            verdict_value, rule_applied = PARTIAL, True
            count["shortfall"] = count.get("shortfall") or f"₹{sum(each) / 1e5:,.2f} of ₹{whole / 1e5:,.2f} lakh shown"
    if cinfo["note"]:
        review.append(cinfo["note"])
    review += _filed_twice(groups, by_id)
    branch_line = None
    if total_branches and (matches or closes):  # branches of distinct clients added up across projects
        b_groups = by_client(distinct_projects(matches or closes, by_id), by_id)
        per = [(quoted_branches([by_id[i]["quote"] for a in g for i in a["evidence_ids"] if i in by_id]),
                g[0]["project"]) for g in b_groups]
        per = [(n, name) for n, name in per if n]
        summed = sum(n for n, _ in per)
        shown_txt = "; ".join(f"{name}: {n}" for n, name in per)
        if summed >= total_branches and matches:
            branch_line = (f"Branches: {summed} quoted across {len(per)} distinct clients, at least {total_branches} "
                           f"required in all ({shown_txt}).")
        else:
            if verdict_value == MEETS:
                verdict_value, rule_applied = PARTIAL, True
            branch_line = (f"Branches: {summed} of {total_branches} shown across distinct clients"
                           + (f" ({shown_txt})" if shown_txt else " (no branch count quoted)")
                           + "; the total is added up over clients, never asked of one project.")
            count["branch_shortfall"] = f"{summed} of {total_branches} branches shown"
    if years_n and verdict_value == MEETS and not years_ok:
        verdict_value, rule_applied = PARTIAL, True
    set_gap = None
    if set_attrs and verdict_value in (MEETS, PARTIAL):
        deciding = matches if verdict_value == MEETS else used_projects
        if not any(set(a["set_shown"]) & set_attrs for a in deciding):
            set_gap = f"none of the projects shows {set_text} (the projects must include one)"
            elsewhere = [a for a in assessed if a not in deciding and set(a["set_shown"]) & set_attrs]
            if elsewhere:  # shown, but by a project that does not count (e.g. outside the look-back window)
                set_gap += (f"; shown only by {elsewhere[0]['project']}, which does not count ("
                            + ("; ".join(elsewhere[0]["caveats"]) or "it fails another condition") + ")")
            if verdict_value == MEETS:
                verdict_value, rule_applied = PARTIAL, True
    # things asked of the bidder's work as a whole, each one ('A, B and C'): every item must be shown by some
    # project that counts; an item no project shows (or only a close one) holds the verdict at Partially Meets
    each_lines: list[str] = []
    each_gaps: list[str] = []

    def covered(t: dict, group: list[dict]) -> dict[str, list[str]]:  # item -> the projects that show it
        got: dict[str, list[str]] = {}
        for a in group:
            its = (a["lists_shown"].get(t["id"]) or [] if t["kind"] == "options"
                   else [i for i, n in t["attr_items"].items() if n in a["bidder_shown"]])
            named = (done.get(a["project_id"]) or {}).get("items")
            if group is matches and named is not None:  # proven only where the client's paper names this very item
                its = [i for i in its if i in named]
            for i in its:
                got.setdefault(i, []).append(a["project"])
        return got

    for t in ties:
        if t["list"]["scope"] != "bidder" or t["list"]["mode"] != "all" or t["kind"] == "untied" or \
                verdict_value not in (MEETS, PARTIAL):
            continue
        by_match, by_used = covered(t, matches), covered(t, used_projects)
        not_any = [i for i in t["items"] if i not in by_used]
        only_close = [i for i in t["items"] if i in by_used and i not in by_match]
        if verdict_value == MEETS and (not_any or only_close):
            verdict_value, rule_applied = PARTIAL, True
        shown_txt = "; ".join(f"{i} ({', '.join(dict.fromkeys(by_used[i]))})" for i in t["items"] if i in by_used)
        each_lines.append(f"Each asked ({t['list']['phrase']}; any project may show each): "
                          + (f"shown: {shown_txt}" if shown_txt else "none shown")
                          + (f"; not shown by any project: {', '.join(not_any)}" if not_any else "")
                          + (f"; shown only by a close project: {', '.join(only_close)}" if only_close else "") + ".")
        if not_any:
            each_gaps.append(f"not shown by any project: {', '.join(not_any)} (each one is asked: "
                             f"{t['list']['phrase']})")
        if only_close:
            each_gaps.append(f"shown only by a close project (Partially Meets): {', '.join(only_close)}")
    # ---- text generated from the verdict
    def attr_list(ns):
        return "; ".join(names.get(n, str(n)) for n in ns)

    def alt_txt(a: dict) -> str:
        return ", ".join(f"{c['option']} (quoted: '{c['quoted_as'][:60]}')" for c in a["alternatives_quoted"])

    lines, gaps, fixable = list(each_lines), list(each_gaps), []
    if each_gaps:
        fixable.append("work orders and completion certificates of projects that show the items not shown, if any")
    if set_gap:
        lines.append(f"Set condition: {set_gap}.")
        gaps.append(set_gap)
    if count.get("shortfall"):
        lines.append(count_line)
        gaps.append(f"number of projects: {count['shortfall']}")
        fixable.append("work orders and completion certificates of further qualifying projects, if any")
    kind_n = cinfo["n"] or 1
    if alts and options:
        via = sorted({o for a in used_projects for o in a["alternatives_shown"]})
        none_txt = (f"0 of {kind_n} {' | '.join(options)} shown." if client_kinds and client_kind_attr == (alt_attr or {}).get("n")
                    else "none shown.")
        lines.append(f"Alternatives ({alts.get('source')} split): {' | '.join(options)}; "
                     + (f"shown: {', '.join(via)}." if via else none_txt)
                     + (f" Government clients excluded ('{exclusion}')." if exclusion and client_attr else ""))
    if client_kinds and client_kind_attr is not None and not (alt_attr and client_kind_attr == alt_attr["n"]) \
            and not any(client_kind_attr in a["shows"] for a in used_projects):
        kind_line = f"0 of {kind_n} {names.get(client_kind_attr, ' / '.join(client_kinds))} shown"
        lines.append(f"Client kind: {kind_line}.")
        gaps.append(f"client kind: {kind_line}")
    for a in matches:
        lines.append(f"Match: {a['project']} shows {attr_list(a['shows'] + a['bidder_shown'])}"
                     + (f" (alternative: {alt_txt(a)})" if a["alternatives_quoted"] else "")
                     + "".join(f"; {c}" for c in a["caveats"] if c.startswith("continuing order")) + ".")
    shown_closes = closes if verdict_value != MEETS else []
    for a in shown_closes:
        missing_txt = attr_list(a["missing"])
        lines.append(f"Close: {a['project']} shows {attr_list(a['shows'] + a['bidder_shown'])}"
                     + (f" (alternative: {alt_txt(a)})" if a["alternatives_quoted"] else "")
                     + (f"; not shown: {missing_txt}" if missing_txt else "")
                     + (f"; {'; '.join(a['caveats'])}" if a["caveats"] else "") + ".")
        if missing_txt:
            gaps.append(f"{a['project']}: not shown: {missing_txt}")
        for c in a["caveats"]:
            gaps.append(f"{a['project']}: {c}")
    if verdict_value == PARTIAL:
        near = [a for a in assessed if a["status"] == "related" and a["work_type"] in ("same", "close")
                and (a["shows"] or a["bidder_shown"])]
        near.sort(key=lambda a: (a["work_type"] != "same", -len(a["shows"]) - len(a["bidder_shown"])))
        if near:
            lines.append("Read, not counted: " + "; ".join(_why_not(a, attr_list) for a in near[:3])[:700] + ".")
    if count_line and not count.get("shortfall"):
        lines.append(count_line)
    if branch_line:
        lines.append(branch_line)
        if count.get("branch_shortfall"):
            gaps.append(f"total branches: {count['branch_shortfall']}")
            fixable.append("work orders or client certificates that state the branch count of further clients")
    if duration:
        if duration["first_date"]:
            lines.append(f"Experience: {duration['years_since_first']} years since the first proven project on "
                         f"{duration['first_date']} ({duration['first_project']}, a {duration['anchored_on']} "
                         f"project) to the bid date; dated work {duration['dated_work_from']} to "
                         f"{duration['dated_work_to']} ({duration['dated_work_span_years']} years). Required "
                         f"{years_n} years, measured from the first proven project.")
        else:
            lines.append(f"Experience: no quote-backed start date for the matching work (required {years_n} years).")
        if not years_ok and used_projects:
            if duration["first_date"] and duration["anchored_on"] == "close" and duration["years_since_first"] >= years_n:
                gaps.append(f"{years_n} years rest on a close (related but different) project; no matching project "
                            "with a quoted start date reaches back that far")
            else:
                gaps.append(f"{years_n} years of experience not proven by a quote-backed start date "
                            f"(shown: {duration['years_since_first'] or 0} years)")
            fixable.append("a work order, contract or client letter that states the start date of the earliest "
                           "matching project")
    if verdict_value != MEETS and (template_gaps or template_fixes):
        for g in template_gaps:
            lines.append("Template check: " + g + ".")
        gaps.extend(template_gaps)
        fixable.extend(dict.fromkeys(template_fixes))
    if open_points:
        lines.append("Not checked: " + "; ".join(open_points) + ".")
        gaps.extend(f"not checked: {x}" for x in open_points)
    if verdict_value == UTV:
        related = [a for a in assessed if a["status"] == "related" and a["work_type"] in ("same", "close")]
        related += [a for a in assessed if a["status"] == "related" and a["work_type"] == "different"
                    and (a["shows"] or a["alternatives_shown"])]
        shown_any = {n for a in assessed if a["evidence_ids"] for n in a["shows"] + a["bidder_shown"]}
        unshown = sorted((core | bidder_ns) - shown_any)
        if related:
            best = max(related, key=lambda a: (a["work_type"] == "same", len(set(a["shows"]) & core),
                                               len(a["shows"]) + len(a["bidder_shown"])))
            shows_txt = attr_list(best["shows"] + best["bidder_shown"]) or "none of the requirement's attributes"
            lacks = [n for n in best["missing"] if n != best.get("excluded_attr")]
            lack_bits = (["not shown: " + attr_list(lacks)] if lacks else []) + list(best["caveats"])
            lead = (f"No project counts. Closest: {best['project']} shows {shows_txt}; it lacks: "
                    + ("; ".join(lack_bits) or "a condition the judge did not name") + ".")
            lines.insert(0, lead)
            if unshown:
                lines.insert(1, f"No assessed project shows: {attr_list(unshown)}.")
            if len(related) > 1:
                lines.append("Other projects read, not counted: " + "; ".join(
                    _why_not(a, attr_list) for a in related if a is not best)[:900] + ".")
            gaps.append(f"no project counts; closest: {best['project']}"
                        + (f"; not shown by any project: {attr_list(unshown)}" if unshown else ""))
        else:
            core_txt = attr_list(sorted(core | bidder_ns)) or text
            lines.insert(0, f"No past work in PMS shows {core_txt}.")
            gaps.append(f"no past work in PMS shows {core_txt}")
        fixable.append("if such work exists: its work order and completion/client certificate in PMS")
    if verdict_value == PARTIAL and any("award documents" in c for a in closes for c in a["caveats"]):
        fixable.append("completion or client certificates for the projects above")
    deciding_projects = matches if verdict_value == MEETS else used_projects
    used_ids = list(dict.fromkeys(
        [i for a in deciding_projects for i in a["evidence_ids"] + a["date_evidence_ids"] + a["value_evidence_ids"]]
        + ((duration or {}).get("evidence_ids") or [])))
    not_used = {}
    if verdict_value == MEETS:
        for a in closes:
            for i in a["evidence_ids"]:
                if i not in used_ids:
                    not_used[i] = f"not needed: matching projects decide; {a['project']} is only close ({'; '.join(a['caveats'])})"
    for a in assessed:
        if a["status"] == "related":
            for i in a["evidence_ids"]:
                not_used[i] = "does not count: " + _why_not(a, attr_list)
    return {"verdict": verdict_value, "explanation": " ".join(lines), "gaps": gaps, "fixable": fixable,
            "evidence_ids": used_ids, "assessments": assessed, "attributes": attrs, "duration": duration,
            "ties": [{"scope": t["list"]["scope"], "mode": t["list"]["mode"], "items": list(t["items"])} for t in ties if t["kind"] != "untied"],
            "alternatives": alts, "needs_review": review, "decided_by": "rule+llm" if rule_applied else "llm",
            "requirement_lists": [{**tie["list"], "tie": tie["kind"], "attribute": tie.get("n"),
                                   "attributes": tie.get("attr_items")} for tie in ties] + (
                [{**primary, "tie": "options" if alt_attr else "untied",
                  "attribute": alt_attr["n"] if alt_attr else None}] if primary else []),
            "code_checked": code_checked_attributes(verdict.get("attributes")),
            "project_count": count,
            "not_used": not_used, "judge_summary": verdict.get("summary"), "exclusion": exclusion}


def _read_continuing(ctx: Ctx, found: list[dict], window: date, cutoff: date | None, bag: EvidenceBag) -> list[dict]:
    """Read the continuing orders of projects that end before the look-back start (continuing_orders): on each of
    its award documents (up to MAX_DATE_DOCS, in-window first) whose own text names the project, the naming passage
    and the printed dates are kept as quotes, marked as continuing that project."""
    out = []
    for p, q, why in continuing_orders(ctx.projects(), found, window, cutoff):
        detail = ctx.pms.get("project", id=q["id"])
        docs = [d for d in detail.get("documents") or [] if d.get("document_type") in AWARD_DOCS]
        docs.sort(key=lambda d: (_out_of_range(d, window, cutoff), str(d.get("document_date") or "")))
        record = {"id": q["id"], "title": detail.get("title") or q.get("title"),
                  "client": detail.get("client") or q.get("client")}
        for d in docs[:MAX_DATE_DOCS]:
            meta, pages = _read(ctx, d["id"])
            link = continuation_link(pages, p.get("title") or "", p.get("client") or "")
            if not link:
                continue
            meta.setdefault("project_title", record["title"])
            meta.setdefault("client_name", record["client"])
            eid = bag.add_quote(meta, pages, link[1], page=link[0], extracted_by="pattern",
                                fact=f"continuing order of '{p.get('title')}'", supports="continuation",
                                values={"project_id": q["id"], "continues": p["id"], "link": True})
            if eid:
                _dates(ctx, d, record, bag, continues=p["id"])
                out.append({"project_id": p["id"], "continuing_record": q["id"], "pms_doc_id": d["id"],
                            "file_name": d.get("file_name"), "why": why})
    return out


ONLY_AWARD = "only award documents"


def _would_count(a: dict) -> bool:
    """The project counts, or only a completion paper is missing."""
    return a["status"] == "match" or a["status"] == "close" and any(ONLY_AWARD in c for c in a["caveats"])


def _shown_done(ctx: Ctx, crit: dict, res: dict, kind: str, targets: list, details: dict, bag: EvidenceBag, bid: date | None) -> dict[str, dict[str, Any]]:
    """{project id: {ok, why, items, evidence_ids}} for the projects that would count, or only miss a completion paper: what the
    client's own papers say about the asked work, and for a running service what the order says about its start (done.py)."""
    want = [a for a in res["assessments"] if a["project_id"] and _would_count(a)]
    lists = [t for t in res.get("ties") or [] if t["scope"] == "bidder" and t["mode"] == "all"]
    asked = [a["text"] for a in res["attributes"] if a["core"] and not VALUE_ATTR.search(a["text"]) and not _PAPERS_ASKED.search(a["text"])
             and not _SIDE_CONDITION.search(a["text"]) and not re.match(r"\W*(?:type\s+of\s+)?client", a["text"], re.I)] or [experience_text(crit)]
    projects, docs_of = [], {}
    for pid in dict.fromkeys(a["project_id"] for a in want):
        listed = {d["id"]: d for d in (details.get(pid) or {}).get("documents") or []}
        listed.update({d["id"]: d for d, p in targets if (p or {}).get("id") == pid})
        by_id = {e["id"]: e for e in bag.items}
        for x in (x for x in want if x["project_id"] == pid):  # and every paper the judge cited, also of the client's other PMS project
            for e in (by_id[i] for i in x["evidence_ids"] if i in by_id and by_id[i].get("pms_doc_id")):
                listed.setdefault(e["pms_doc_id"], {"id": e["pms_doc_id"], "document_type": e.get("document_type"), "document_date": e.get("document_date")})
        papers, award, awards, forms = [], None, [], []
        cited = {by_id[i].get("pms_doc_id") for x in want if x["project_id"] == pid for i in x["evidence_ids"] if i in by_id}
        for d in sorted(listed.values(), key=lambda d: d["id"] not in cited):  # only the first few papers are asked about: the cited ones lead
            kind_of = d.get("document_type")
            if kind_of not in DN.CLIENT_PAPERS and kind_of not in AWARD_DOCS:
                continue
            try:
                if kind_of in DN.CLIENT_PAPERS:
                    if (ctx.template_scan(d["id"]).get("level") == "template"):
                        forms.append(str(d.get("file_name") or d["id"]))
                        continue
                    meta, pages = ctx.doc(d["id"], max_chars=60000)
                    if (text := DN.paper_text(pages)) and len(text) >= 60:
                        papers.append((str(meta.get("file_name")), text))
                        docs_of[pid, str(meta.get("file_name"))] = (meta, pages)
                else:
                    awards.append(d)
                    if award is None or str(d.get("document_date") or "9") < str(award.get("document_date") or "9"):
                        award = d
            except PMSError:
                continue
        a = next(x for x in want if x["project_id"] == pid)
        by_id = {e["id"]: e for e in bag.items}
        scope = " | ".join(dict.fromkeys(" ".join(str(by_id[i]["quote"]).split())[:240] for i in a["evidence_ids"] if i in by_id
                                         and by_id[i].get("document_type") in AWARD_DOCS))
        projects.append({"key": pid, "title": (details.get(pid) or {}).get("title") or a["project"], "number": (award or {}).get("reference_number"),
                         "date": (award or {}).get("document_date"), "scope": scope, "papers": papers, "award": award, "awards": awards, "forms": forms,
                         "held": any(by_id[i].get("document_type") in DN.CLIENT_PAPERS for i in a["evidence_ids"] if i in by_id)})
    out: dict[str, dict[str, Any]] = {}
    with_paper = [p for p in projects if p["papers"]]

    def keep(p: dict, got: dict) -> list[str]:
        if not got.get("words") or (p["key"], got.get("paper")) not in docs_of:
            return []
        meta, pages = docs_of[p["key"], got["paper"]]
        eid = bag.add_quote(meta, pages, got["words"], fact=f"the client's paper: {got['words'][:200]}", supports="completion", extracted_by="llm",
                            values={"project_id": p["key"]})
        return [eid] if eid else []

    if lists:  # 'experience in A and B': each item on its own
        items = {i: DN.ask_papers(ctx.llm, i, with_paper, crit.get("id"), kind) for t in lists for i in t["items"]}
        for p in with_paper:
            good = {i for i, got in items.items() if DN.proven(kind, got[p["key"]]["state"])}
            out[p["key"]] = {"ok": True, "why": "", "items": sorted(good), "evidence_ids": [e for i in good for e in keep(p, items[i][p["key"]])]}
        for p in projects:  # no paper that can be asked about names any item
            out.setdefault(p["key"], {"ok": True, "why": "", "items": [], "evidence_ids": []})
        return out
    said = DN.ask_papers(ctx.llm, "; ".join(asked), with_paper, crit.get("id"), kind) if with_paper else {}
    for p in projects:
        got = said.get(p["key"]) or {}
        ok = bool(got) and DN.proven(kind, got["state"])
        why = "" if ok else DN.reason(got) if got else ""
        ids = keep(p, got) if ok else []
        if not ok and kind == "service" and p["award"]:
            try:
                pages = PG.whole_text(ctx, p["award"]["id"])[1]
            except PMSError:
                pages = {}
            award_day = _when(p["award"].get("document_date"))
            plans = {}  # the plan for go-live often stands in another file of the same contract
            for d in p["awards"][:4] if pages else []:
                try:
                    for t in PG.whole_text(ctx, d["id"])[1].values():  # and late in it, in the terms of reference
                        plans[len(plans)] = t
                except PMSError:
                    continue
            start = DN.service_start(ctx.llm, DN.order_windows(pages), award_day, bid, crit.get("id"), plans) if pages else None
            if start:
                ok, why = start["began"], start["why"] if not got or got["state"] in ("nothing", "unclear", "unasked") else f"{why}; {start['why']}"
        if not got and not why and p["held"]:  # a completion paper was cited, but none could be read and asked about: not proven
            why = f"its completion paper ({p['forms'][0]}) looks like a form that was not filled in: possible, not proven" if p["forms"] else \
                "its completion paper could not be read for the asked work: possible, not proven"
        if got or why or kind == "service":
            out[p["key"]] = {"ok": ok, "why": why, "items": None, "evidence_ids": ids, "state": got.get("state"), "words": got.get("words")}
    return out


def _rules_read(t: str, bid: date | None, kind: str) -> list[Any]:
    """What the rules for past work take from a condition, also where the projects pass it easily."""
    per = lookback(t, bid)
    return [required_years(t), per and [str(per.get("start")), per.get("fys")], value_threshold(t), [(o["n"], o["value"]) for o in count_options(t)], required_counts(t),
            counts_clients(t), branch_total(t), status_date(t), orders_in_period(t, kind), bool(_COMPONENT_VALUE.search(t)), bool(set_condition(t)), DN.condition_kind(t)]


def _replay(crit: dict, text: str, res: dict, readings: list[dict], bag: EvidenceBag, bid: date | None, kind: str, per: dict | None, one_on: Any) -> dict[str, Any]:
    """For read_test: what both readings saw on the counted projects, and whether the rules decide or read differently without a phrase.
    No model is asked."""
    from .read_test import _content, _cut, _same

    merged = merge_readings(readings[0], readings[1], bag) if len(readings) == 2 else readings[0]
    counted = [a for a in res["assessments"] if a["status"] == "match"]
    conditions = [a["text"] for a in res["attributes"]]
    conditions += [str(o.get("option") if isinstance(o, dict) else o) for a in counted for o in a.get("alternatives_shown") or []]
    conditions += [i for t in res.get("ties") or [] for i in t["items"]]
    window_words = str((per or {}).get("how") or "") if "read from" in str((per or {}).get("how")) else ""

    def said(t: str) -> str:
        got = one_on(t, json.loads(json.dumps(merged)))
        return json.dumps([got["verdict"], got["explanation"], [(a["project_id"], a["status"], a["caveats"]) for a in got["assessments"]], got["project_count"], got["duration"]],
                          ensure_ascii=False, default=str)

    def again(words: str) -> bool:
        short = _cut(text, words)
        if short == text:
            return False
        if window_words and _content(words) and _content(words) <= _content(window_words):
            return True
        return _rules_read(short, bid, kind) != _rules_read(text, bid, kind) or not _same(said(text), said(short), words)

    return {"seen": _content(" ".join(conditions)), "conditions": conditions, "again": again}


def check_experience(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag, check_type: str) -> tuple[list[dict], dict]:
    text = experience_text(crit)
    per = lookback(text, ctx.bid_date) or ask_window(ctx, crit, text)
    window = per["start"] if per else None
    window_problem = per["problem"] if per else None
    unchecked = [f"the period of the condition ({window_problem})"] if window_problem else []
    years_n = required_years(text)
    alts = split_alternatives(text, ctx.llm if ctx.llm.enabled else None, crit.get("id"))
    cutoff = status_date(text) or P.reference_date(text, ctx.bid_date)[0]
    with ctx.stage("retrieve"):
        found = retrieve(ctx, crit, text, window)
        for q, why in earlier_contracts(ctx.projects(), found["projects"], window, cutoff, found["terms"]):
            found["projects"].append(q)
            found["reasons"][q["id"]] = [why]
        targets: list[tuple[dict, dict | None]] = []
        details: dict[str, dict] = {}
        for p in found["projects"]:
            detail, docs = _proof_docs(ctx, p, want_value=bool(min_value(text)), window=window, cutoff=cutoff)
            details[p["id"]] = detail
            targets += [(d, p) for d in docs]
        for d, p, words in matched_papers(ctx, crit, text, found, targets, window, cutoff):
            targets.append((d, p))
            found["reasons"].setdefault(p["id"], []).append(f"{d.get('file_name')} read too: it states {', '.join(words)}")
        if count_bound(text):
            targets += _unlinked_completion(ctx, found["projects"], targets)
        targets += [(d, None) for d in found["loose_docs"]]
    candidates = [{"project_id": (p or {}).get("id"), "project": (p or {}).get("title"), "client": (p or {}).get("client"),
                   "pms_doc_id": d["id"], "file_name": d.get("file_name"), "document_type": d.get("document_type"),
                   "document_date": d.get("document_date"),
                   "why": found["reasons"].get((p or {}).get("id"), [d.get("why")])} for d, p in targets]
    info = {"queries": found["queries"], "candidates": candidates, "alternatives": alts,
            "structured_candidates": found.get("structured") or [],
            "projects_left_unread": [{"project_id": q["id"], "project": q.get("title"), "client": q.get("client")}
                                     for q in found["unread"]],
            "candidate_reasons": {pid: why for pid, why in (found.get("reasons") or {}).items()}}
    if not ctx.llm.enabled:
        p = part(text, check_type, UTV, f"{len(candidates)} candidate documents retrieved; similarity is not judged "
                 "in the rules-only diagnostic mode", decided_by="none", gaps=["similarity not judged (rules-only mode)"])
        p["alternatives"] = alts
        return [p], info
    with ctx.stage("extract"):
        for d, p in targets:  # read every candidate's pages first (PMS is sequential, rate-limited)
            _read_for(ctx, crit, text, d)
        with ThreadPoolExecutor(max_workers=4) as pool:
            asked = list(pool.map(lambda t: _ask_facts(ctx, crit, text, t[0], t[1]), targets))
        # kept in the order of the documents, not of the answers: the same evidence always gets the same numbers, so the
        # judge is asked the same question in every run
        results = [_keep_facts(got, p, bag) for got, (_, p) in zip(asked, targets)]
        for d, p in targets:
            _dates(ctx, d, p, bag)
        if window and continuing_window(text):
            info["continuing_orders"] = _read_continuing(ctx, found["projects"], window, cutoff, bag)
        fact_counts = F.check_items(bag.items, ctx.llm, crit.get("id"))
    ids = [i for r in results for i in r]
    with ctx.stage("judge"):
        # two independent readings (evidence in opposite orders); the verdict never rests on one judge sample
        first = _judge(ctx, crit, text, bag, ids, alts) if ids else None
        second = None
        if first:
            second = _judge(ctx, crit, text, bag, ids, alts, reverse=True,
                            fixed_attrs=(parse_attributes(first.get("attributes")) or None)
                            if JUDGE_MERGE == "project" else None)
            if second and JUDGE_MERGE == "project":
                second = {**second, "attributes": first.get("attributes")}
        readings = [r for r in (first, second) if r]
        verdict = readings[0] if readings else None
    if first and not second:  # the verdict never rests on one judge sample
        unchecked.append("the second independent reading of the evidence, which gave no answer")
    info["fact_check"] = fact_counts
    if ids and not verdict:
        return [part(text, check_type, UTV, "the LLM judge did not answer; evidence was found but not judged",
                     decided_by="none", gaps=["judgement failed"])], info
    if not verdict:
        return [part(text, check_type, UTV, "No verified evidence for this experience was found in PMS.",
                     decided_by="none", gaps=["no matching past work found in PMS"],
                     fixable=["if such work exists, add its work order and completion certificate to PMS"])], info
    proof = None if "legal_entity" in (crit.get("check_types") or []) else crit.get("evidence_required")
    pms_dates = {pid: d.get("start_date") for pid, d in details.items()}
    exclusion = govt_exclusion(crit)
    with ctx.stage("template_check"):
        ctx.annotate_templates(bag.items)
    ref_date, _ = P.reference_date(text, ctx.bid_date)
    kind = work_kind(text, proof, DN.ask_kind(ctx.llm, text, crit.get("id")))
    info["work_kind"] = kind
    done: dict[str, dict[str, Any]] = {}

    def one(r: dict) -> dict:
        return assess(text, r, bag, window=window, bid_date=ref_date, years_n=years_n, proof=proof, alts=alts,
                      pms_dates=pms_dates, exclusion=exclusion, own_ref=(ctx.tender or {}).get("reference_no"), kind=kind, done=done,
                      unchecked=tuple(unchecked), window_years=(per or {}).get("n"), window_end=(per or {}).get("end"))

    def one_on(t: str, r: dict) -> dict:  # the same readings, papers and dates, the condition in another wording: rules only
        again = lookback(t, ctx.bid_date) if per and "read from" not in str(per.get("how")) else per
        return assess(t, r, bag, window=again["start"] if again else None, bid_date=P.reference_date(t, ctx.bid_date)[0], years_n=required_years(t), proof=proof,
                      alts=alts, pms_dates=pms_dates, exclusion=exclusion, own_ref=(ctx.tender or {}).get("reference_no"), kind=kind, done=done,
                      unchecked=tuple(unchecked), window_years=(per or {}).get("n"), window_end=(again or {}).get("end"))

    duties: dict[str, set[int]] = {}

    def cautious() -> dict:
        if JUDGE_MERGE == "project" and len(readings) == 2:
            # one verdict from the merged reading; the two single-reading verdicts are kept for the trace
            singles = [one(r)["verdict"] for r in readings]
            merged = merge_readings(readings[0], readings[1], bag)
            res = one(with_duties(merged, duties, bag) if duties else merged)
            res["readings"] = singles
            if len(set(singles)) > 1:
                res["needs_review"] = res["needs_review"] + [
                    "two judge readings disagree (" + " vs ".join(singles) + "): merged per project and attribute "
                    f"(shown only where both readings show it) -> {res['verdict']}"]
                res["decided_by"] = "rule+llm"
            return res
        return pick_cautious([one(r) for r in readings])

    res = cautious()
    if res["verdict"] == UTV and JUDGE_MERGE == "project" and len(readings) == 2:
        with ctx.stage("judge"):
            duties = _duties(ctx, crit, text, bag, merge_readings(readings[0], readings[1], bag))
        if duties:
            info["duties_of_larger_contracts"] = {i: sorted(n) for i, n in duties.items()}
            res = cautious()
    asked_of: set[str] = set()

    def papers_asked(res: dict) -> dict:
        """The verdict once the papers of every project that would count have been asked about: a completion paper counts only for the
        work it names, an order only as DECISIONS 10 says. Also of a project that counts only later, when its date was found."""
        for _ in range(4):
            new = [a for a in res["assessments"] if a["project_id"] and a["project_id"] not in asked_of and _would_count(a)]
            if kind == "orders" or not new:
                return res
            asked_of.update(a["project_id"] for a in new)
            with ctx.stage("client_papers"):
                got = _shown_done(ctx, crit, {**res, "assessments": new}, kind, targets, details, bag, ref_date)
            if got:
                done.update(got)
                with ctx.stage("template_check"):
                    ctx.annotate_templates(bag.items)
                res = cautious()
        return res

    res = papers_asked(res)
    # Dates that would decide the verdict but are only in a PMS record: fetch more of the project's own documents
    # (those named in the record's notes first, then the earliest) and quote their dates.
    def needs_dates(a: dict) -> bool:  # no quote-backed date, or the PMS record claims an earlier start
        record = pms_dates.get(a["project_id"])
        quoted = min((d for d, _ in a["dates"]), default=None)
        return not quoted or bool(record and record < quoted)

    # a project that would count but shows no quote-backed date ('date not shown in the documents') is read further:
    # its own orders (PO / work order / LoI / agreement) state their date
    need = [a for a in res["assessments"] if (a["status"] in ("match", "close") or a.get("undated_status"))
            and (years_n or window) and a["project_id"] and needs_dates(a)]
    fetched = 0
    with ctx.stage("retrieve"):
        for a in need:
            pid = a["project_id"]
            detail = details.get(pid) or {}
            read = {d["id"] for d, _ in targets}
            notes = str(detail.get("notes") or "")
            extra = [d for d in detail.get("documents") or [] if d["id"] not in read
                     and d.get("document_type") not in EXCLUDED_TYPES]
            extra.sort(key=lambda d: (d.get("document_type") not in AWARD_DOCS, str(d.get("file_name") or "")[:6] not in notes,
                                      str(d.get("document_date") or "9")))
            for d in extra[:MAX_DATE_DOCS]:
                _dates(ctx, d, {"id": pid, "title": detail.get("title"), "client": detail.get("client")}, bag)
                targets.append((d, {"id": pid}))
                fetched += 1
    if fetched:
        with ctx.stage("template_check"):
            ctx.annotate_templates(bag.items)
        res = papers_asked(cautious())
    if done:
        info["client_papers"] = {pid: {k: v for k, v in d.items() if k != "evidence_ids"} for pid, d in done.items()}
    info["date_documents_fetched"] = fetched
    explanation = res["explanation"]
    if window_problem:  # a look-back window is never skipped silently
        explanation += f" Look-back window not applied: {window_problem}; older projects were not excluded."
    p = part(text, check_type, res["verdict"], explanation, res["evidence_ids"], decided_by=res["decided_by"],
             gaps=res["gaps"], fixable=res["fixable"])
    p.update(assessments=res["assessments"], attributes=res["attributes"], duration=res["duration"],
             alternatives=res["alternatives"], needs_review=res["needs_review"], govt_exclusion=res["exclusion"],
             project_count=res.get("project_count"))
    if found["unread"]:  # the reading has a limit: the row says what it left out
        names = "; ".join(str(q.get("client") or q.get("title")) for q in found["unread"][:3])
        more = (f"PMS has {len(found['unread'])} more projects that fit the search; {len(found['projects'])} were read. "
                f"Next in line: {names}")
        (p["notes"] if res["verdict"] == MEETS else p["needs_review"]).append(more)
    if window_problem:
        ctx.bid_date_review(p, "the look-back window could not be set, so older projects were not excluded")
    if ctx.bid_date is None and years_n:
        ctx.bid_date_review(p, "years of experience need a reference date")
    ctx.replays[crit["id"], check_type] = _replay(crit, text, res, readings, bag, ctx.bid_date, kind, per, one_on)
    p["trace"] = {"judge_summary": res["judge_summary"], "judge_raw": verdict, "judge_readings": res.get("readings"),
                  "judge_raw_second": readings[1] if len(readings) > 1 else None}
    bag.not_used.update(res["not_used"])
    return [p], info
