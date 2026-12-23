"""What does a requirement ASK? One LLMThing call per row returns the row's separate facts; code verifies the answer.

The planner never sees the company's documents and never gives a verdict. It names, for each fact, the verbatim words,
the existing check that could prove it (or "none"), whose condition it is, its numbers, period and qualifiers. Code
then checks that every word and number is in the row and that no substantial part of the requirement is left out;
otherwise it asks once more, and then the rules' plan stands and the row is flagged.
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from . import checks, patterns as P
from .context import part
from .policy import DNM, MEETS, PARTIAL, UTV, combine

PLAN_MODEL = "qwen3.8-27b"

# kind -> what the existing check can and cannot verify (shown to the planner), and the check type it runs
KINDS: dict[str, tuple[str, str | None]] = {
    "legal_entity": ("the kind of legal entity, registration or incorporation of the firm/company under an Act, place of "
                     "incorporation", "legal_entity"),
    "years_in_business": ("years since incorporation: in existence, in operation, or bare 'N years experience' with no "
                          "field of work named", "years_in_business"),
    "turnover": ("yearly or average turnover, its amount and financial years", "turnover"),
    "net_worth": ("net worth, its amount or sign and date", "net_worth"),
    "profit": ("net profit / no loss in named years", "profit"),
    "solvency": ("a bank solvency certificate", "solvency"),
    "liquid_assets": ("liquid assets, working capital, credit facility", "liquid_assets"),
    "financial_documents": ("audited statements or balance sheets of named years, asked for as such", "financial_documents"),
    "income_tax_returns": ("income-tax returns filed", "tax_registration"),
    "registration": ("one statutory registration: GST, PAN, TAN, EPF, ESI, shop and establishment, labour licence",
                     "tax_registration"),
    "certification": ("one named certificate, appraisal level or empanelment that is held (its standard, version, level, "
                      "validity and certified scope). It does NOT verify a listing on a registry web site",
                      "certification"),
    "local_presence": ("the bidder has an office, branch, support or development centre in a named place. It knows NOTHING "
                       "about data centres, recovery sites, security operations centres, plants or warehouses: use "
                       "none for those", "local_presence"),
    "headcount": ("the number of employees in total or per job role. It does NOT know at which office people work, what "
                  "they studied, or facts about them as persons", "personnel"),
    "experience": ("past projects and clients: kind of work, kind of client, value, number of projects, years of "
                   "experience in a field, look-back period, completion, a service or facility run or managed for "
                   "clients. ALL these properties of the projects belong in "
                   "ONE fact", "similar_experience"),
    "product_ownership": ("the bidder itself makes, owns or developed the product (is its OEM), with the copyright, patent or "
                          "IPR papers that show it", "product_ownership"),
    "oem_authorisation": ("an authorisation letter from the maker of the product", "oem_authorisation"),
    "authorisation_document": ("power of attorney or board resolution for the signatory: a fact to prove even when the row only asks "
                               "for the paper", "authorisation_document"),
    "none": ("a fact the bidder must PROVE that none of the checks above verifies", None),
}
HOLDERS = ("bidder", "each_member", "consortium", "oem", "cloud_provider", "subcontractor")
NATURES = ("prove", "declare", "paperwork")
THIRD_PARTIES = {"oem": "OEM", "cloud_provider": "cloud service provider", "subcontractor": "sub-contractor"}

SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["facts"],
    "properties": {"facts": {"type": "array", "minItems": 1, "maxItems": 14, "items": {
        "type": "object", "additionalProperties": False,
        "required": ["words", "nature", "kind", "holder", "numbers", "period", "qualifiers", "proof", "either_group"],
        "properties": {
            "words": {"type": "string"},
            "nature": {"type": "string", "enum": list(NATURES)},
            "kind": {"type": "string", "enum": list(KINDS)},
            "holder": {"type": "string", "enum": list(HOLDERS)},
            "numbers": {"type": "array", "maxItems": 8, "items": {
                "type": "object", "additionalProperties": False, "required": ["what", "value", "unit"],
                "properties": {"what": {"type": "string", "enum": ["amount", "count", "years", "people", "level",
                                                                   "percent"]},
                               "value": {"type": "number"},
                               "unit": {"type": "string", "enum": ["rupees", "thousand", "lakh", "crore", "none"]}}}},
            "period": {"type": "string"},
            "qualifiers": {"type": "array", "maxItems": 6, "items": {"type": "string"}},
            "proof": {"type": "string"},
            "either_group": {"type": "integer", "minimum": 0, "maximum": 5},
        }}}},
}

_SYSTEM = """You read one eligibility requirement of a tender and list the separate facts it asks for. You do not judge \
whether anybody meets it. Reply with JSON only.

For every fact:
- words: the words of the requirement that state it, copied exactly, one continuous passage.
- nature: "prove" = a fact about the company, its people, work, papers or partners that documents can show. "declare" = \
a rule, promise, acceptance, fee, form, consent, or a clean-record statement (not blacklisted, no conflict of interest, \
no court case), or a technical feature of the offered product or service: the bidder only states or does it. A \
certificate, who made the product, and where or how often it is already in use are facts to prove, also when they are \
about the offered product or facility. "paperwork" = how papers are to be handed in, or which paper shows a \
fact already listed.
- kind: the check that could verify it:
{kinds}
  Use "none" when the check of the right topic would still leave the fact unverified. For nature "declare" or \
"paperwork" always use "none".
- holder: who must satisfy it. "bidder" unless the words put it on somebody else. "each_member" = every partner of a \
consortium separately; "consortium" = the partners together; "oem" = maker of the offered product; "cloud_provider" = \
the cloud or hosting company; "subcontractor".
- numbers: every minimum or limit in this fact (4 crore -> value 4, unit crore). Alternatives such as "one of 4 crore or \
two of 3 crore" are all listed.
- period: the words that give the years, look-back or reference date, copied exactly, else "".
- qualifiers: the words that narrow the fact (place, scope, field, type), copied exactly.
- proof: the words that name the accepted document, copied exactly, else "".
- either_group: 0 when the fact is required by itself. Facts that are alternatives of each other ("A or B") share the \
same number 1, 2, ...

Rules:
1. One fact per separately provable statement. Two registrations are two facts; two certificates are two facts.
2. A qualifier the check cannot verify is a SECOND fact with kind "none" (people working at a named place, a record \
listed on a public register, a rule that each partner must satisfy the row alone).
3. A document that only shows a fact already listed goes into that fact's "proof". It is a fact of its own only when it \
asks for more than the fact does.
4. Headings, explanations and definitions are not facts. Every condition in the text must be in some fact."""

# invented wordings, not taken from any tender
_EXAMPLES = [
    ("Title: Workshop strength\nRequirement: The applicant shall employ no fewer than 40 qualified welders at its Nagoya "
     "workshop and hold ISO 3834 certification. Attach the payroll sheet.\nProof asked: payroll sheet",
     {"facts": [
         {"words": "employ no fewer than 40 qualified welders", "nature": "prove", "kind": "headcount", "holder": "bidder",
          "numbers": [{"what": "people", "value": 40, "unit": "none"}], "period": "", "qualifiers": ["qualified welders"],
          "proof": "Attach the payroll sheet", "either_group": 0},
         {"words": "at its Nagoya workshop", "nature": "prove", "kind": "none", "holder": "bidder", "numbers": [],
          "period": "", "qualifiers": [], "proof": "", "either_group": 0},
         {"words": "hold ISO 3834 certification", "nature": "prove", "kind": "certification", "holder": "bidder",
          "numbers": [], "period": "", "qualifiers": [], "proof": "", "either_group": 0}]}),
    ("Title: Maker of the pumps\nRequirement: The pump manufacturer must have sold pumps for eight years and have yearly "
     "sales above 70 crore. The applicant accepts the penalty clause.\nProof asked: None",
     {"facts": [
         {"words": "The pump manufacturer must have sold pumps for eight years", "nature": "prove", "kind": "experience",
          "holder": "oem", "numbers": [{"what": "years", "value": 8, "unit": "none"}], "period": "", "qualifiers":
          ["pumps"], "proof": "", "either_group": 0},
         {"words": "have yearly sales above 70 crore", "nature": "prove", "kind": "turnover", "holder": "oem", "numbers":
          [{"what": "amount", "value": 70, "unit": "crore"}], "period": "", "qualifiers": [], "proof": "",
          "either_group": 0},
         {"words": "The applicant accepts the penalty clause", "nature": "declare", "kind": "none", "holder": "bidder",
          "numbers": [], "period": "", "qualifiers": [], "proof": "", "either_group": 0}]}),
]


def system_prompt() -> str:
    return _SYSTEM.replace("{kinds}", "\n".join(f"  {k}: {v[0]}." for k, v in KINDS.items()))


def user_prompt(crit: dict[str, Any]) -> str:
    return (f"Title: {crit.get('title') or ''}\nRequirement: {crit.get('requirement') or ''}\n"
            f"Proof asked: {crit.get('evidence_required') or 'None'}")


# ---------------------------------------------------------------- verification in code

_TOKEN = re.compile(r"[a-z0-9]+(?:[.,]\d+)*", re.I)
_STOP = set("a an the of and or in on for to with by from as at be is are was were been any all shall should must will may "
            "have has had having it its their his this that these those which who whom such other also only same said "
            "bidder bidders tenderer applicant company firm agency vendor following under per not no if into than then "
            "copy copies document documents submitted submit attached enclosed uploaded furnished provided proof etc".split())
# a sentence that only says which papers to hand in, a heading or an explanation: never an uncovered condition
_PAPER_SENTENCE = re.compile(r"\b(?:cop(?:y|ies)|certificates?|documents?|proof|evidence|annexure|format|letterhead|"
                             r"enclose[ds]?|submit(?:ted)?|attach(?:ed)?|upload(?:ed)?|furnish(?:ed)?)\b", re.I)
_CONDITION_WORD = re.compile(r"\b(?:must|should|shall|minimum|at\s+least|not\s+less|required|mandatory|need(?:s|ed)?|only|"
                             r"each|every)\b|\d", re.I)
# '.' ends a sentence only before a capital, digit or bullet ('i.e. a firm', 'Rs. 5' do not end one)
_SENTENCE_END = re.compile(r"(?<!\bRs)(?<!\bNo)(?<!\bi\.e)(?<!\be\.g)\.\s+(?=[A-Z0-9(\u2022])|[;\n]\s*")
_LEAD_IN = re.compile(r"\b(?:as\s+under|as\s+below|as\s+follows|(?:the\s+)?following|given\s+below|mentioned\s+below)\b"
                      r"[^\w]*(?:\w{1,3}\W*)?$", re.I)   # 'must hold the following: i' only introduces the list
MIN_UNCOVERED = 4   # content words in a row that no fact covers


def _tokens(text: str) -> list[tuple[str, int, int]]:
    return [(m.group(0).lower().replace(",", ""), m.start(), m.end()) for m in _TOKEN.finditer(text or "")]


def _find(needle: str, hay: list[tuple[str, int, int]]) -> set[int] | None:
    """Token positions of ``needle`` in the row; pieces joined with '...' are looked up one by one."""
    out: set[int] = set()
    words = [h[0] for h in hay]
    for piece in re.split(r"\.\.\.|…", needle or ""):
        toks = [t[0] for t in _tokens(piece)]
        if not toks:
            continue
        hits = [i for i in range(len(words) - len(toks) + 1) if words[i:i + len(toks)] == toks]
        if not hits:
            return None
        for i in hits:
            out |= set(range(i, i + len(toks)))
    return out or None


def _numbers_in(text: str) -> set[float]:
    out = {float(m.group(0).replace(",", "").rstrip(".")) for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", text or "")}
    low = (text or "").lower()
    out |= {float(v) for w, v in P.NUM_WORDS.items() if re.search(rf"\b{re.escape(w)}\b", low)}
    return out


_UNIT = {"rupees": 1.0, "none": 1.0, "thousand": 1e3, "lakh": 1e5, "crore": 1e7}


def verify_plan(crit: dict[str, Any], facts: list[dict[str, Any]]) -> dict[str, list[str]]:
    """{'words': [...], 'numbers': [...], 'uncovered': [...]}: what the plan says that the row does not, and what the
    row says that the plan leaves out."""
    req = crit.get("requirement") or ""
    text = "\n".join(str(crit.get(k) or "") for k in ("requirement", "evidence_required", "title"))
    hay, stated = _tokens(text), _numbers_in(text)
    covered: set[int] = set()
    bad_words, bad_numbers = [], []
    for f in facts:
        at = _find(f["words"], hay)
        if at is None:
            bad_words.append(f["words"])
        for extra in [f["words"], f.get("period"), f.get("proof"), *(f.get("qualifiers") or [])]:
            covered |= _find(extra, hay) or set() if extra else set()
        for n in f.get("numbers") or []:
            v = float(n["value"])
            if not any(abs(s - x) <= 1e-6 * max(1.0, abs(x)) for s in stated for x in (v, v * _UNIT[n["unit"]])):
                bad_numbers.append(f"{n['value']:g} {n['unit']}")
    uncovered = []
    cuts = [0] + [m.end() for m in _SENTENCE_END.finditer(req)] + [len(req)]
    for start, end in zip(cuts, cuts[1:]):
        if not _CONDITION_WORD.search(req[start:end]):
            continue
        run: list[int] = []
        idx = [i for i, t in enumerate(hay) if start <= t[1] < end]
        for i in idx + [-1]:
            if i != -1 and i not in covered:
                run.append(i)
                continue
            content = [hay[j][0] for j in run if hay[j][0] not in _STOP]
            if len(content) >= MIN_UNCOVERED:
                piece = " ".join(text[hay[run[0]][1]:hay[run[-1]][2]].split())
                heading = (run[0] == 0 and not _CONDITION_WORD.search(piece)) or _LEAD_IN.search(piece) or \
                    text[hay[run[-1]][2]:hay[run[-1]][2] + 2].lstrip().startswith(":")
                if not heading and not _PAPER_SENTENCE.search(piece):
                    uncovered.append(piece)
            run = []
    return {"words": bad_words, "numbers": bad_numbers, "uncovered": uncovered}


def problems(check: dict[str, list[str]]) -> list[str]:
    return [f"these words are not in the requirement: '{w}'" for w in check["words"]] + \
        [f"this number is not in the requirement: {n}" for n in check["numbers"]] + \
        [f"no fact covers this passage: '{u}'" for u in check["uncovered"]]


def plan_row(llm: Any, crit: dict[str, Any], model: str = PLAN_MODEL) -> dict[str, Any]:
    """{'facts': [...], 'ok': bool, 'problems': [...], 'attempts': n}. ``ok`` False: the rules' plan must stand."""
    user = user_prompt(crit)
    messages = "\n\n".join(f"Example input:\n{q}\nExample reply:\n{json.dumps(a)}" for q, a in _EXAMPLES)
    ask = f"{messages}\n\nNow the real requirement.\n{user}"
    best: dict[str, Any] = {"facts": [], "ok": False, "problems": ["no reply from the planner"], "attempts": 0}
    for attempt in (1, 2):
        got = llm.json_call("fact_plan", system_prompt(), ask, model=model, max_tokens=3500, section=crit.get("id"),
                            schema=SCHEMA)
        facts = _clean((got or {}).get("facts"))
        if facts:
            issues = problems(verify_plan(crit, facts))
            if not best["facts"] or len(issues) < len(best["problems"]):
                best = {"facts": facts, "ok": not issues, "problems": issues, "attempts": attempt}
            if not issues:
                break
            ask = (f"{messages}\n\nNow the real requirement.\n{user}\n\nAn earlier reply had these problems, fix them:\n- "
                   + "\n- ".join(issues[:8]))
        best["attempts"] = attempt
    return best


def _clean(raw: Any) -> list[dict[str, Any]]:
    """Facts with every field present and inside the closed lists; anything else is dropped (the coverage check then
    sees the gap)."""
    out = []
    for f in raw if isinstance(raw, list) else []:
        if not isinstance(f, dict) or not str(f.get("words") or "").strip() or f.get("kind") not in KINDS:
            continue
        nums = [n for n in f.get("numbers") or [] if isinstance(n, dict) and isinstance(n.get("value"), (int, float))]
        nature = f.get("nature") if f.get("nature") in NATURES else "prove"
        out.append({"words": str(f["words"]).strip(), "nature": nature,
                    "kind": f["kind"] if nature == "prove" else "none",
                    "holder": f.get("holder") if f.get("holder") in HOLDERS else "bidder",
                    "numbers": [{"what": n.get("what") or "count", "value": float(n["value"]),
                                 "unit": n.get("unit") if n.get("unit") in _UNIT else "none"} for n in nums],
                    "period": str(f.get("period") or ""), "proof": str(f.get("proof") or ""),
                    "qualifiers": [str(q) for q in f.get("qualifiers") or [] if str(q).strip()],
                    "either_group": int(f.get("either_group") or 0)})
    return out


# ---------------------------------------------------------------- from facts to the existing checks

# 'the bidder and the partner, if any': the row stands for a sole bidder too
_IF_ANY = re.compile(r"\bif\s+any\b|\bif\s+applicable\b|\bin\s+(?:the\s+)?case\s+of\s+(?:a\s+|an\s+)?(?:consortium|joint|JV)|"
                     r"\bif\s+(?:the\s+)?bid(?:der)?\b[^.;]{0,40}\b(?:consortium|joint|JV)", re.I)


_ON_PROJECTS = re.compile(r"\b(?:projects?|implementations?|similar\s+works?|assignments?|clients?)\b", re.I)


def _short(words: str, n: int = 160) -> str:
    words = " ".join(words.split())
    return words if len(words) <= n else words[:n].rsplit(" ", 1)[0] + " ..."


# 'the OEM and/or its authorised partner', 'the bidder / OEM', 'the cloud provider or the bidder': the words let the
# bidder satisfy it, so the bidder's own proof counts
_THIRD = (r"(?:OEM|original\s+equipment\s+manufacturer|manufacturer|principal|cloud\s+(?:service\s+)?provider|CSP|"
          r"sub-?\s?contractor)s?(?:\s*\([^)]{0,30}\))?")
_OWN = (r"(?:(?:lead\s+|prime\s+|principal\s+|sole\s+)?(?:bidder|tenderer|applicant)|(?:its\s+|their\s+|the\s+|an?\s+)?"
        r"(?:authori[sz]ed|certified|implementation)\s+(?:\w+\s+)?(?:partner|representative|dealer|reseller))s?"
        r"(?:\s*\([^)]{0,30}\))?")
_OR = r"\s*(?:and\s*/\s*or|or|/)\s*(?:the\s+|an?\s+|its\s+|their\s+)?"
_EITHER_PARTY = re.compile(rf"(?:\b(?:the\s+)?(?:{_OWN}){_OR})?\b(?:the\s+)?(?:{_THIRD}{_OR}{_OWN}|{_OWN}{_OR}{_THIRD})\b", re.I)


def either_party(requirement: str, words: str) -> bool:
    """The sentence that states the fact lets the bidder or a third party satisfy it."""
    if _EITHER_PARTY.search(words):
        return True
    at = (requirement or "").find(words)
    if at < 0:
        return False
    starts = [m.end() for m in _SENTENCE_END.finditer(requirement, 0, at)]
    return bool(_EITHER_PARTY.search(requirement[starts[-1] if starts else 0:at + len(words)]))


def plan_all(llm: Any, criteria: list[dict[str, Any]], workers: int = 3) -> dict[str, dict[str, Any]]:
    """The verified plan of every row, read before the checks run (the calls are independent of each other)."""
    if not llm.enabled or not criteria:
        return {}
    with ThreadPoolExecutor(workers) as pool:
        return dict(zip([c["id"] for c in criteria], pool.map(lambda c: plan_row(llm, c), criteria)))


def settle(crit: dict[str, Any], plan: dict[str, Any] | None, rule_types: list[str]) -> dict[str, Any] | None:
    """What the row runs: {'types', 'holder', 'facts', 'blockers', 'members', 'either', 'declares', 'min_years',
    'differs'}. None: no usable plan, the rules' types stand."""
    if not plan or not plan.get("ok"):
        return None
    facts = []
    for f in plan["facts"]:
        t = KINDS[f["kind"]][1]
        if f["nature"] == "prove" and f["kind"] == "local_presence" and not checks.type_matches(
                "local_presence", {"title": "", "requirement": f["words"]}):
            f, t = {**f, "kind": "none"}, None   # a facility, not an office
        if t == "similar_experience" and "compliance_experience" in rule_types:
            t = "compliance_experience"
        holder = f["holder"]
        if holder in THIRD_PARTIES and either_party(crit.get("requirement") or "", f["words"]):
            holder = "bidder"
        facts.append({**f, "holder": holder, "check": t})
    if any(f["check"] in ("similar_experience", "compliance_experience") for f in facts):
        # a further condition on the projects themselves is read by the experience judge, which sees the whole row
        facts = [f for f in facts if f["check"] or f["nature"] != "prove" or not _ON_PROJECTS.search(f["words"])]
    prove = [f for f in facts if f["nature"] == "prove"]
    declares = [f["words"] for f in facts if f["nature"] == "declare"]
    types = list(dict.fromkeys(f["check"] for f in prove if f["check"]))
    groups: dict[int, list[str]] = {}
    for f in prove:
        if f["either_group"]:
            groups.setdefault(f["either_group"], []).append(f["check"] or "none")
    required = {f["check"] or "none" for f in prove if not f["either_group"]}
    either = [sorted(set(g)) for g in groups.values() if len(set(g)) > 1 and not set(g) & required]
    if ["oem_authorisation", "product_ownership"] in either:   # 'the OEM or its authorised partner' has its own check
        either.remove(["oem_authorisation", "product_ownership"])
        types = ["own_or_oem"] + [t for t in types if t not in ("oem_authorisation", "product_ownership")]
    # the papers a financial row names as proof stay a part of their own (existing rule)
    if types and "financial_documents" in checks.routed_types(crit, types[:1]) and "financial_documents" not in types:
        types.append("financial_documents")
    blockers = [f for f in prove if f["check"] is None]
    if not prove:
        types = ["declaration"]
    elif not types:
        types = ["other"]
    third = {t: {f["holder"] for f in prove if f["check"] == t} for t in types}
    held = {t: THIRD_PARTIES[next(iter(h))] for t, h in third.items() if len(h) == 1 and next(iter(h)) in THIRD_PARTIES}
    members = [f["words"] for f in prove if f["holder"] == "each_member"]
    if members and _IF_ANY.search(crit.get("requirement") or ""):
        members = []
    years = {n["value"] for f in prove if f["kind"] == "years_in_business" for n in f["numbers"] if n["what"] == "years"}
    return {"types": types, "holder": held, "facts": facts, "all_facts": plan["facts"], "blockers": blockers, "members": members, "either": either,
            "declares": declares, "min_years": years.pop() if len(years) == 1 else None,
            "differs": sorted(set(types) ^ set(rule_types))}


MODES = ("off", "add", "replace")   # the rules alone | the rules' plan plus what the planner adds | the planner's plan
_NO_CHECK = {"other", "declaration"}


def supplement(crit: dict[str, Any], plan: dict[str, Any] | None, rule_types: list[str]) -> dict[str, Any] | None:
    """Mode 'add': the rules' types stay. A kind of check only the planner names runs beside them, and the row is
    flagged when the two disagree on the kind. None: no usable plan, nothing is added."""
    s = settle(crit, plan, rule_types)
    if s is None:
        return None
    added = [t for t in s["types"] if t not in rule_types and t not in _NO_CHECK]
    dropped = [t for t in rule_types if t not in s["types"] and t not in _NO_CHECK]
    # 'other' only says that the rules found no check for the row; it gives way to a check the planner found
    types = [t for t in rule_types if not (added and t == "other")] + added
    return {**s, "types": types, "added": added, "differs": sorted(added + dropped), "rules_only": dropped,
            "min_years": s["min_years"] if "years_in_business" in added else None}


def _already_named(words: str, parts: list[dict[str, Any]]) -> bool:
    """A rule already shows this fact as a part of its own that is unchecked or a formality."""
    want = {t[0] for t in _tokens(words)} - _STOP
    for p in parts:
        if p.get("formality") or p.get("unchecked_condition"):
            have = {t[0] for t in _tokens(" ".join([p.get("part") or "", *(p.get("actions") or [])]))}
            if want and len(want & have) >= 0.6 * len(want):
                return True
    return False


# any paper from or about the maker that the row could be asking for
_MAKER_PAPER = re.compile(r"authori[sz]ation|letter\s+of\s+authori|\bMAF\b|\b(?:letter|certificate|undertaking|confirmation|"
                          r"agreement)s?\s+(?:\w+\s+){0,2}?(?:from|by|of|with)\s+(?:the\s+)?(?:\w+\s+)?(?:OEM|principal|"
                          r"manufacturer|vendor)|(?:OEM|partner(?:ship)?|manufacturer|vendor|principal)(?:'s|s')?\s+(?:\w+\s+)?"
                          r"(?:letter|certificate|undertaking|agreement|form)|certified\s+by\s+(?:the\s+)?(?:OEM|principal|"
                          r"manufacturer|vendor)", re.I)


def no_maker_letter(crit: dict[str, Any], settled: dict[str, Any]) -> bool:
    """The rules sent the row to the OEM-letter check, but the plan accounts for every word of it (the either-party
    subject aside), names another check, and neither the plan nor the row's own words ask for a paper of the maker."""
    req = crit.get("requirement") or ""
    if "oem_authorisation" not in settled.get("rules_only", []) or not settled["added"] or \
            _MAKER_PAPER.search(f"{req}\n{crit.get('evidence_required') or ''}"):
        return False
    hay = _tokens(req)
    seen: set[int] = set()
    for f in settled["all_facts"]:
        for words in (f["words"], f["period"], f["proof"], *f["qualifiers"]):
            seen |= _find(words, hay) or set() if words else set()
    subject = [m.span() for m in _EITHER_PARTY.finditer(req)]
    return all(i in seen or t in _STOP or any(a <= start < b for a, b in subject) for i, (t, start, _) in enumerate(hay))


_PAPER_NAME = re.compile(r"(?<=ISO\s)\d{4,5}|(?<=ISO)\d{4,5}|(?<=IEC\s)\d{4,5}|\b(?:CMMI|PCI|SOC|STQC|GST|PAN|TAN|EPF|ESI|"
                         r"TIA)(?=\b|IN\b|C\b|-|\d)", re.I)


def _unproved_papers(settled: dict[str, Any], parts: list[dict[str, Any]]) -> list[str]:
    """Certificates and registrations the plan lists by name that no part of the checks speaks of: one certificate
    found must not stand for its neighbours in the list."""
    said = " ".join(f"{p.get('part')} {p.get('explanation')}" for p in parts if p.get("check_type") in
                    ("certification", "tax_registration")).upper()
    out = []
    for f in settled["facts"]:
        if f["nature"] == "prove" and f["check"] in ("certification", "tax_registration") and not f["either_group"]:
            names = {n.upper() for n in _PAPER_NAME.findall(f["words"])}
            if names and not any(n in said for n in names):
                out.append(f["words"])
    return out


def add_to_rules(crit: dict[str, Any], settled: dict[str, Any], parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Mode 'add', on the parts of the rules' checks and the added ones: a fact no check covers is named and blocks
    Meets; a disagreement on the kind of check is flagged. Nothing the rules returned is changed or removed."""
    out = []
    for p in parts:   # only the added checks: whose fact it is comes from the plan that asked for them
        holder = settled["holder"].get(p.get("check_type")) if p.get("check_type") in settled["added"] else None
        out += checks.third_party_parts({}, [p], holder) if holder else [p]
    if settled["types"] != ["other"]:
        met = {p.get("check_type") for p in out if p.get("verdict") == MEETS}
        other_way = {f["either_group"] for f in settled["facts"] if f["either_group"] and f["check"] in met}
        open_facts = [f["words"] for f in settled["blockers"] if f["either_group"] not in other_way] + \
            _unproved_papers(settled, out)
        out += [_unchecked(w, "no automatic check verifies this fact", "condition not checked automatically")
                for w in open_facts if not _already_named(w, parts)]
        if settled["members"]:
            out.append(_unchecked("; ".join(settled["members"]), "every consortium member must satisfy this on its own, "
                                  "and only the bidder's papers are in PMS", "to be shown for every member"))
    if no_maker_letter(crit, settled):
        for p in out:
            if p.get("check_type") == "oem_authorisation" and p.get("verdict") != MEETS:
                p["formality"] = True   # shown, not counted
                p["notes"] = list(p.get("notes") or []) + ["not counted: the row asks for no letter or certificate of the "
                                                           "maker"]
    if settled["differs"] and out:
        out[0].setdefault("needs_review", []).append(_disagreement(settled["added"], settled["rules_only"]))
    return out


def _disagreement(plan_only: list[str], rules_only: list[str]) -> str:
    said = [f"{t.replace('_', ' ')} only in the plan" for t in plan_only] + \
        [f"{t.replace('_', ' ')} only in the rules" for t in rules_only]
    return f"the plan and the wording rules read this row differently ({', '.join(said)})"


def check_row(crit: dict[str, Any], settled: dict[str, Any] | None, check_type: str) -> dict[str, Any]:
    """The row a check reads: the row itself, with the plan's years for a years-in-business fact (a row may state
    several periods, and the check would take the first one)."""
    if settled and check_type == "years_in_business" and settled["min_years"]:
        return {**crit, "numeric_rule": {**(crit.get("numeric_rule") or {}), "min_value": settled["min_years"]}}
    return crit


def _unchecked(words: str, why: str, review: str) -> dict[str, Any]:
    p = part(f"Condition: {_short(words, 90)}", "other", UTV, f"{why}: '{_short(words)}'", decided_by="none",
             gaps=[f"not checked automatically: {_short(words)}"], fixable=[f"proof of: {_short(words)}"])
    p["needs_review"] = [f"{review}: {_short(words)}"]
    p["unchecked_condition"] = _short(words)
    return p


def apply(crit: dict[str, Any], settled: dict[str, Any], parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The guards of the plan on the parts the checks returned. It can only hold a verdict back, except that one
    satisfied alternative of 'A or B' is enough."""
    out = []
    for p in parts:   # a third party's fact is never decided from the bidder's papers
        holder = settled["holder"].get(p.get("check_type"))
        out += checks.third_party_parts(crit, [p], holder) if holder else [p]
    whole_row_open = settled["types"] == ["other"]   # the 'no automatic check' part already stands for the row
    blockers = [] if whole_row_open else [
        {**_unchecked(f["words"], "no automatic check verifies this fact", "condition not checked automatically"),
         "either_group": f["either_group"]} for f in settled["blockers"]]
    for names in settled["either"]:
        mine = {n: [p for p in out if p.get("check_type") == n and not p.get("formality")] for n in names if n != "none"}
        if "none" in names:
            mine["none"] = [b for b in blockers if b["either_group"]]
        mine = {n: ps for n, ps in mine.items() if ps}
        if len(mine) < 2:
            continue
        rank = {MEETS: 3, PARTIAL: 2, UTV: 1, DNM: 0}
        best = max(mine, key=lambda n: rank[combine(mine[n])])
        for n, ps in mine.items():
            for p in ps if n != best else []:
                p["formality"] = True   # shown, not counted: the row accepts the other alternative
                p["notes"] = list(p.get("notes") or []) + [f"alternative to the {best.replace('_', ' ')} condition"]
    for b in blockers:
        b.pop("either_group", None)
    out += blockers
    if not whole_row_open:
        out += [_unchecked(w, "no check found this paper", "not found by any check") for w in _unproved_papers(settled, out)]
    if settled["members"]:
        out.append(_unchecked("; ".join(settled["members"]), "every consortium member must satisfy this on its own, and "
                              "only the bidder's papers are in PMS", "to be shown for every member"))
    if any(not p.get("formality") for p in out) and settled["types"] != ["declaration"]:
        for words in settled["declares"][:4]:
            p = part(f"Declaration: {_short(words, 80)}", "declaration", UTV, "a rule or undertaking the bidder declares",
                     decided_by="rule")
            p["formality"] = True
            p["actions"] = [f"declare or accept: {_short(words)}"]
            out.append(p)
    if settled["differs"] and out:   # two readings of the row disagree: the plan is used, a person is told
        out[0].setdefault("needs_review", []).append(_disagreement(
            [t for t in settled["differs"] if t in settled["types"]],
            [t for t in settled["differs"] if t not in settled["types"]]))
    return out


def describe(plan: dict[str, Any] | None, settled: dict[str, Any] | None, rule_types: list[str],
             mode: str = "replace") -> dict[str, Any]:
    """The plan as recorded in verdicts.json."""
    if not plan:
        return {"source": "rules"}
    source = ("plan" if mode == "replace" else "rules+plan") if settled else "rules"
    return {"source": source, "rule_types": rule_types, "added": (settled or {}).get("added", []),
            "facts": plan["facts"], "problems": plan["problems"], "attempts": plan["attempts"],
            "differs_from_rules": settled["differs"] if settled else []}
