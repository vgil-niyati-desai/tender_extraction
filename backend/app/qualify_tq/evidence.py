"""Evidence for one technical-scoring row. Every check is the PQ matcher's own (``qualify.pipeline.evaluate``): the row is
written as an eligibility criterion without its marking words, and PQ retrieves, reads, judges and applies its rules
(work type, client, look-back window, value and date of one award, completion proof, templates, certificates in force
on the bid date, whose condition it is, conditions no check reads). Nothing of PQ is copied or changed here.

This module only turns what PQ proved into UNITS that earn marks:
  proven      PQ accepts it with every condition of the row
  possible    one named thing is missing (completion certificate, a date, the buyer's acceptance ...): `to_get` says what
  (anything else is listed with the reason and earns nothing)
"""
from __future__ import annotations

import re
from typing import Any

from backend.app.qualify import amounts as A
from backend.app.qualify import checks as C
from backend.app.qualify import patterns as P
from backend.app.qualify import periods as R
from backend.app.qualify import kinds, pipeline, single, unread, versions
from backend.app.qualify.context import PROOF_RANK, Ctx
from backend.app.qualify.experience import (AWARD_DOCS, award_amounts, by_client, client_identity, completion_proof, distinct_projects, lookback,
                                            needs_completion_proof, required_counts, status_date)
from backend.app.qualify.quotes import verify_quote

from . import items as I
from . import own_words as O
from . import scheme as S
from . import stand, whole_row

PROVEN, POSSIBLE = "proven", "possible"
_EXP = ("similar_experience", "compliance_experience")
_CMMI_ASKED = re.compile(r"CMMI\s+Institute|\bPARS\b|\bSCAMPI\b|apprais", re.I)
_CMMI_ISSUER = {"kind": "cmmi_institute", "bodies": ["CMMI Institute"]}


# ---------------------------------------------------------------- the row as a PQ criterion


_SCORING_LEAD = re.compile(r"^\s*(?:slab[\s-]*(?:based|wise)\s+)?(?:scoring|marking|evaluation|marks)\s+(?:is\s+|will\s+be\s+)?(?:based\s+)?on\s+(?:the\s+)?"
                           r"(?:number\s+of\s+)?", re.I)


_COLUMN = (r"(?:subject|title|name|nature|details?|description|year|date|period|duration|start|end|customer|client|clients|customers|organi[sz]ation|contact|person|persons|phone|telephone|mobile|fax|"
           r"e-?mail|address|designation|number|no|numbers|numbers?|value|cost|amount|status|assignment|assignments|project|projects|work|works|order|contract|id|ids|sl|sr|serial|of|the|and|with|"
           r"or|for|such|their|its|his|a|an|etc|along|in|on|as|per|format|prescribed|annexure|form)")
_COLUMNS = re.compile(rf"\s*,?\s*\b(?:indicating|stating|showing|mentioning|giving|containing|specifying|with\s+(?:the\s+)?details\s+(?:of|like|such\s+as))\b(?:[\s,;:/&()\-]+{_COLUMN}\b)+[\s)]*(?=[.;]|$)", re.I)
_HANDS_IN_A_LIST = re.compile(r"\b(?:attach|submit|furnish|enclose|provide|give|upload)\w*\b[^.;]{0,40}\b(?:list|statement|table|details|particulars)\b", re.I)
_ON_PROOFS = re.compile(r"(?:^|(?<=[.;]))\s*(?:the\s+)?(?:scores?|marks|points)\s+(?:will|shall|would|may|to)\s+be\s+(?:given|awarded|allotted|assigned)\s+(?:only\s+)?(?:on\s+the\s+basis\s+of|based\s+(?:up)?on|"
                        r"as\s+per|against)\s+(?:the\s+)?(?:submitted\s+)?(?:documentary\s+|supporting\s+)?(?:proofs?|evidences?|documents?)(?:\s+(?:submitted|enclosed|attached|provided|furnished))?\s*(?:[.;]|$)", re.I)


# 'Bidder must attach list of' main assignments performed during last 3 years: the list is the bidder's own paper (DECISIONS 16), what it lists is asked of the projects
_HAND_IN_A_LIST_OF = re.compile(r"(?:(?<=^)|(?<=[.;]\s))\s*(?:(?:the\s+)?(?:bidders?|tenderers?|agency|firm|company)\s+)?(?:(?:must|should|shall|has\s+to|have\s+to|is\s+to|are\s+to|will|may)\s+)?(?:also\s+)?"
                                r"(?:attach|submit|furnish|enclose|provide|upload)\s+(?:an?\s+|the\s+|its\s+|their\s+)?(?:list|statement|details|particulars)\s+of\s+(?=(?:[A-Za-z]+\s+){0,4}?(?:assignments?|projects?|works?|contracts?|orders?)\b)", re.I)


def without_columns(text: str) -> str:
    """The row's text without the column names of a list the bidder has to hand in ('attach list of main assignments ... indicating Subject, Year and Customer') and without 'score will be given on the
    basis of documentary proofs': no project shows such a thing. A tail that names anything else (a figure, a period, a kind of client or work) stays whole."""
    out = []
    for s in re.split(r"(?<=[.;])(?=\s)", _ON_PROOFS.sub(" ", text)):
        out.append(_COLUMNS.sub("", s) if _HANDS_IN_A_LIST.search(s) else s)
    text = " ".join("".join(out).split())
    return " ".join(_HAND_IN_A_LIST_OF.sub(" ", text).split())


def conditions(item: dict[str, Any]) -> str:
    """The row's conditions: its parent's (a heading row that carries conditions but no marks), its title when the text
    does not repeat it, and its text without marking clauses."""
    title = " ".join(str(item.get("title") or "").split()).strip(" .:")
    body = I.strip_marking(whole_row.without_notes(str(item.get("description") or item.get("source_quote") or "")))
    body = without_columns(_SCORING_LEAD.sub("", body))
    words = {w for w in re.findall(r"[a-z]{4,}", title.lower())}
    same = words and len(words & set(re.findall(r"[a-z]{4,}", body.lower()))) >= 0.7 * len(words)
    out = body if same else f"{title}. {body}".strip(" .") if body else title
    asks = {**item, "description": without_columns(whole_row.without_notes(str(item.get("description") or item.get("source_quote") or "")))}  # what is taken out above must not come back from here
    won = whole_row.from_marks(asks, f"{title}. {out}")  # what stands only in the marks sentence: '5 marks per ERP project under a single work order'
    out = f"{out.rstrip(' .')}. {won}" if won else out
    parent = str(item.get("_parent_text") or "").strip()
    return f"{parent.rstrip('.')}. {out}" if parent else out


def ask_pq(ctx: Ctx, item: dict[str, Any], requirement: str, category: str, *, part: str = "",
           proof: str | None = None, ours: bool = False) -> dict[str, Any]:
    """PQ's full verdict on one requirement of the row (its evidence ids carry the row id and the part). ``ours``: the question is our own fixed wording, of which the check reads every word. Such a
    question, and one about past work (two judge readings answer every attribute of it), needs no last word of PQ's; the row's free text does (stand.sub_question_needs_one)."""
    crit = {"id": f"{item['id']}{part}", "title": item.get("title"), "requirement": requirement, "category": category,
            "evidence_required": item.get("evidence_required") if proof is None else proof, "stage": "bid",
            "search_keywords": item.get("search_keywords") or [], "rfp_page": item.get("rfp_page")}
    return pipeline.evaluate(ctx, crit) if stand.sub_question_needs_one(ours or category.startswith("experience")) else before_last_word(ctx, crit)


def before_last_word(ctx: Ctx, crit: dict[str, Any]) -> dict[str, Any]:
    """PQ's answer as pipeline.evaluate gives it, without its last step (qualify/stand.last_word: taking the sentence apart, the winner). Only for a sub-question of a row that has a last word of its
    own: a Meets from here proves nothing until qualify_tq/stand.last_word let the row stand. A check that could not run still takes the Meets away here, and so does a time or an amount in the question
    that no check reads (PQ asks for these inside its last word)."""
    def judged(c: dict[str, Any]) -> dict[str, Any]:
        v = pipeline._judge_row(ctx, c)
        more = unread.unread_parts(c, list(v.get("check_types") or []), v.get("parts") or []) if v.get("basis") != "declaration" else []
        if not more:
            return v
        return {**v, "parts": [*v["parts"], *more], "verdict": I.UTV if v["verdict"] == I.MEETS else v["verdict"], "needs_review": True,
                "gaps": [*(v.get("gaps") or []), *(g for p in more for g in p.get("gaps") or [])]}
    verdict = versions.judge_versions(ctx, crit, judged)
    return {**kinds.label(single.could_not_run(ctx, verdict)), "without_last_word": True}


def evidence_of(verdict: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {e["id"]: e for e in (verdict.get("evidence") or []) + (verdict.get("considered_not_used") or []) if e.get("id")}


def open_conditions(verdict: dict[str, Any], own: tuple[str, ...]) -> list[str]:
    """Conditions of the row that PQ did not prove, other than the row's own measured check: while one is open no unit is
    proven."""
    out = []
    for p in verdict.get("parts") or []:
        if p.get("unchecked_condition"):
            out.append(f"not checked: {p['unchecked_condition'][:140]}")
        elif p.get("check_type") not in own and not p.get("formality") and p.get("verdict") != I.MEETS:
            out.append(f"{p.get('part')}: {p.get('verdict')}")
        elif p.get("consistency") == "forced":
            out.append(f"{str(p.get('part'))[:80]}: the check's own text contradicts it")
    return list(dict.fromkeys(out))


# ---------------------------------------------------------------- past work

_AMT = re.compile(r"(?:(?:Rs\.?|INR|₹)\s*([\d,]+(?:\.\d+)?)\s*(?:/-)?\s*(crores?|cr\b|lakhs?|lacs?)?|(?<![\d,.])(\d{1,3}"
                  r"(?:,\d{2})+,\d{3})(?:\.\d+)?|([\d,]+(?:\.\d+)?)\s*(crores?|lakhs?|lacs?)\b)", re.I)
_EXCL = re.compile(r"(?:excl\w*|exclusives?\s+of|without)\s*(?:of\s+)?(?:GST|tax(?:es)?)|\bbase\b|before\s+(?:GST|tax)", re.I)
_INCL = re.compile(r"grand\s+total|\btotal\b|incl\w*|with\s+(?:GST|tax)|\bGST\b|\btax(?:es)?\b", re.I)


def project_value(quotes: list[str]) -> tuple[float, float]:
    """(largest amount not stated to include tax, largest amount of any kind), each judged from its own words. An amount its words call something else than the award's value (deposit,
    guarantee, estimate, turnover, money paid ...) is none: PQ's own distinction (award_amounts)."""
    clean = anyv = 0.0
    unit = {"crore": 1e7, "crores": 1e7, "cr": 1e7, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5}
    for q in quotes:
        other = {round(v) for v, k in award_amounts(q) if k in ("excluded", "paid")} - {round(v) for v, k in award_amounts(q) if k not in ("excluded", "paid")}
        taxy = bool(re.search(r"\bGST\b|\btax(?:es)?\b|grand\s+total", q, re.I))
        for m in _AMT.finditer(q):
            raw, u = (m.group(1), m.group(2)) if m.group(1) else ((m.group(3), None) if m.group(3) else (m.group(4), m.group(5)))
            try:
                v = float(raw.replace(",", "")) * unit.get((u or "").lower(), 1.0)
            except (TypeError, ValueError):
                continue
            if v < 1e5 or round(v) in other:
                continue
            before, after = q[max(0, m.start() - 50):m.start()], q[m.end():m.end() + 40]
            anyv = max(anyv, v)
            excl = _EXCL.search(before[-30:] + " " + after[:30]) or re.match(r"\s*(?:/-)?\s*(?:\+|plus)\s*(?:GST|tax)", after, re.I)
            if excl and not re.search(r"grand\s+total|=\s*$", before[-30:], re.I):
                clean = max(clean, v)
            elif not _INCL.search(before[-35:]) and not taxy:
                clean = max(clean, v)
    return clean, anyv


def order_value(papers: list[dict[str, Any]], cutoff: Any) -> tuple[float, float]:
    """(proven, possible) value of a project: from its order, contract or LoI, or from a client's paper whose own words state the order's value, dated by the day the row is judged at. A paper
    without a date shows a value that is possible only; one from after that day shows none; a presentation, invoice or balance sheet never does."""
    dated, undated = [], []
    for e in papers:
        day, kind = str(e.get("document_date") or "")[:10], e.get("document_type")
        if kind not in AWARD_DOCS and not any(k == "value" for _, k in award_amounts(str(e["quote"]))) or kind not in (*AWARD_DOCS, *_CLIENT_PAPERS):
            continue
        if re.fullmatch(r"\d{4}-\d\d-\d\d", day) and cutoff and day > cutoff.isoformat():
            continue
        (dated if re.fullmatch(r"\d{4}-\d\d-\d\d", day) else undated).append(str(e["quote"]))
    clean, anyv = project_value(dated)
    return clean, max(anyv, *project_value(undated))


_CLIENT_PAPERS = ("Completion Certificate", "Go-live Certificate", "Client Testimonial", "Installation Certificate")


def award_quotes(ctx: Ctx, pid: str | None) -> list[dict[str, Any]]:
    """Lines of the project's own award documents that state the award's value, quoted from the page (a scoring row that
    grades by order value names no minimum, so PQ does not look for the figure)."""
    if not pid:
        return []
    docs = [d for d in ctx.pms.get("project", id=pid).get("documents") or [] if d.get("document_type") in AWARD_DOCS]
    out = []
    for d in sorted(docs, key=lambda d: PROOF_RANK.get(d.get("document_type"), 9))[:3]:
        meta, pages = ctx.doc(d["id"], pages="1-10", max_chars=16000)
        for n, text in sorted(pages.items()):
            for line in text.splitlines():
                line = " ".join(line.split())
                if 8 <= len(line) <= 400 and any(k == "value" and v >= 1e5 for v, k in award_amounts(line)):
                    out.append({"id": f"award/{d['id']}/{n}/{len(out)}", "pms_doc_id": d["id"], "file_name": d.get("file_name"),
                                "document_type": d.get("document_type"), "document_date": d.get("document_date") or meta.get("document_date"), "page": n, "quote": line, "extracted_by": "pattern",
                                "fact": "award value stated in the document", "supports_part": "order value"})
    return out[:12]


def _clients_state(client: str, ev: list[dict[str, Any]], bidder: str) -> list[str]:
    """The state a project counts for is its CLIENT's: from the client's name, else the project's title, else its papers when they print one state only, the bidder's own address left out.
    [] when that does not tell: the project may then stand for any state, so it is possible only."""
    for text in (client, " ".join(dict.fromkeys(str(e.get("project_title") or "") for e in ev))):
        if len(got := _states(text)) == 1:
            return got
    lines = [q for e in ev for q in re.split(r"[\n;]|(?<=[a-z)])\.\s", str(e["quote"])) if not (bidder and re.search(r"\W+".join(map(re.escape, re.findall(r"\w+", bidder)[:2])), q, re.I))
             and not re.search(r"\b(?:registered\s+office|contractor|vendor|service\s+provider|bidder|agency)\b", q, re.I)]
    got = _states(" ".join(lines))
    return got if len(got) == 1 else []


def _states(text: str) -> list[str]:
    return sorted({s for s in P.STATES if re.search(rf"\b{re.escape(s)}\b", text or "", re.I)})


_PUBLIC_BODY = re.compile(r"\bmunicipal\s+(?:corporations?|councils?|bod(?:y|ies))|\bmunicipalit(?:y|ies)|\buniversit(?:y|ies)\b|\burban\s+local\s+bod", re.I)
_COMPANY = re.compile(r"\b(?:ltd|limited|pvt)\b", re.I)  # a 'Smart City Ltd' or a contractor whose work a municipal body uses


def to_get(a: dict[str, Any], client: str) -> str:
    """The paper that would turn a possible project into a proven one."""
    name = a["project"] + (f" ({client})" if client and client.lower() not in a["project"].lower() else "")
    why = " ".join(a.get("caveats") or [])
    if "not itself the kind of body" in why:
        return f"the buyer's word that work ordered by {client} counts, or a paper of the body itself"
    if "only award documents" in why:
        return f"completion / go-live certificate of {name}"
    if a.get("open_conditions"):
        return f"a client document of {name} that shows: {'; '.join(a['open_conditions'])[:160]}"
    if "still pending" in why:
        return f"completion certificate of {name} once the work is finished"
    if "template" in why:
        return f"the signed copy of the document of {name}"
    if "look-back" in why or "award date" in why:
        return f"a document of {name} that shows its date"
    if a.get("work_type") == "close":
        return f"the buyer's acceptance that {name}, a related kind of work, counts"
    return f"a client document of {name} that shows what is missing"


# reasons that settle that a project does not count: it is not a question of a missing paper
# (PQ's hard facts, by the words it gives for them: a project dropped for one of these stays dropped here too)
_SETTLED = re.compile(r"before the look-back start|no quoted amount|is after|award of this tender|excluded by|not development|different kind of work|value and date must come|"
                      r"before the period the condition asks|another kind of (?:bank|client)|not of the kind asked|(?<!partly shown by )(?:its )?papers (?:are )?dated after|only a panel letter|"
                      r", before the look-back|has no quote-backed award date", re.I)
_ONLY_KEPT = "both readings call it the work asked; its quotes speak only of supply, hosting or maintenance"
MAX_OPEN = 2  # a project that leaves more of the row's conditions unsaid is not one step short

_SIDE = {"scale", "client_size", "previous_vendor", "date", "proof_paper"}  # DECISIONS 5: all that a paper may leave unsaid
_GAP_SYSTEM = (
    "You check why a past project was not counted for a tender requirement. For each project you get its client, the verified "
    "quotes from its papers and the conditions its quotes do not show. For each condition give two answers.\n"
    "'kind', what the condition is about:\n"
    "- 'separate_thing': a second system, module or service that the requirement asks for BESIDES one the quotes do show, the two joined by "
    "'and', '&', '/' or a comma ('reconciliation' in 'switch integration & reconciliation')\n"
    "- 'work': any other condition on the work itself: what was done, or a property, technology, standard, certification or state of the "
    "same thing ('cloud based' of an ERP, 'live', 'computer vision')\n"
    "- 'client': what kind of organisation, industry or sector the client is, or a named client\n"
    "- 'place': the state, country, town or area\n"
    "- 'scale': how big the project is (value, users, branches, records, duration)\n"
    "- 'client_size': the client's own turnover, staff or size\n"
    "- 'previous_vendor': whose system was replaced, or where the data came from\n"
    "- 'date': when it was done\n"
    "- 'proof_paper': a paper the bidder must hand in ('WDC copy from client', 'copy of work order', 'client certificate enclosed'), not the work\n"
    "A condition that holds more than one of these takes the first that fits in this order: separate_thing, work, client, place, then the rest; but "
    "the part its quotes do show does not count ('data migration from another vendor's software' with the migration quoted is "
    "'previous_vendor').\n"
    "'answer': 'contradicted' when the client, its place, its kind or the quoted work shows that the condition is NOT true of this "
    "project, or 'not_stated' when the papers simply do not say it and it could well be true. When unsure answer 'contradicted'. "
    "Never say that a condition is met. Reply with JSON {\"answers\": [{\"project\": <number>, \"condition\": <number>, "
    "\"kind\": \"separate_thing|work|client|place|scale|client_size|previous_vendor|date|proof_paper\", \"answer\": \"contradicted|not_stated\"}]}.")


def out_of_time(ctx: Ctx, a: dict[str, Any], requirement: str) -> str | None:
    """PQ tests a project's dates only once its conditions are shown; a project taken up again here gets the same tests:
    its earliest date after the date the row is judged at, or its latest before the look-back window, and it cannot count."""
    dates = sorted(str(d[0]) for d in a.get("dates") or [])
    if not dates:
        return None
    cutoff = status_date(requirement) or P.reference_date(requirement, ctx.bid_date)[0]
    if cutoff and dates[0] > cutoff.isoformat():
        return f"its earliest quote-backed date {dates[0]} is after {cutoff.isoformat()}, the date the row is judged at"
    window = (lookback(requirement, ctx.bid_date) or {}).get("start")
    if window and dates[-1] < window.isoformat():
        return f"latest quote-backed date {dates[-1]} is before the look-back start {window.isoformat()}"
    return None


# what kind of bank a client is stands in its name, never in a quote: (the kind as a row asks it, a name of that kind, a name of another)
_COOP_BANK = r"(?:co-?\s*op(?:erative)?\.?|sahakari)\b.*\bbank\b|\bbank\b.*(?:co-?\s*op(?:erative)?|sahakari)"
_NAMED_KINDS = (
    (re.compile(r"\burban\s+co-?\s*op\w*\.?\s+(?:credit\s+)?banks?\b|\bUCBs?\b|\bnagari\s+(?:sahakari\s+)?banks?\b", re.I), re.compile(_COOP_BANK, re.I),
     re.compile(r"district\s+central|\bDCC\b|\bDCCB\b|zilla\s+madhyavarti|\bstate\s+co-?\s*op|\bapex\b|societ|patsanstha|saccos|\bcredit\s+union", re.I)),
    (re.compile(r"\bdistrict\s+(?:central\s+)?co-?\s*op\w*\.?\s+banks?\b|\bDCCBs?\b", re.I), re.compile(r"district\s+central|\bDCC\b|\bDCCB\b|zilla\s+madhyavarti", re.I), None),
)


def client_is(asked: str, client: str) -> bool | None:
    """Is the client of the kind of bank the condition names? From its name; None when the condition is about something else or the
    name does not tell. An 'urban co-operative bank' is a co-operative bank that is no state, apex or district central one."""
    client = re.sub(r"\([^()]*\)", " ", client).split(",")[0]  # 'Project X (World Bank), Dept. of Co-operation' is no bank
    for kind, yes, no in _NAMED_KINDS:
        if kind.search(asked) and client:
            return bool(yes.search(client)) and not (no and no.search(client))
    return None


_ONLY_CLIENT = re.compile(r"\b(?:client|customer|type\s+of|kind\s+of|organi[sz]ation|bank|banks|UCBs?)\b", re.I)
_WORK_WORDS = re.compile(r"implement|integrat|migrat|software|solution|system|deploy|develop|\blive\b|support|install", re.I)


def settle_client_kind(ctx: Ctx, part: dict[str, Any], by_id: dict[str, dict], requirement: str) -> None:
    """The judge reads quotes only, so 'client is an urban co-operative bank' is never shown and an apex bank may pass. Code reads the
    client's name: a condition that is only about the kind of client is shown by it, or the project is of another kind."""
    names = {a["n"]: a["text"] for a in part.get("attributes") or []}
    about = [n for n, t in names.items() if _ONLY_CLIENT.search(t) and not _WORK_WORDS.search(t) and client_is(t, "x bank") is not None]
    asked = client_is(requirement, "x bank") is not None
    for a in part.get("assessments") or []:
        client = next((str(by_id[i].get("client")) for i in a.get("evidence_ids") or [] if i in by_id and by_id[i].get("client")), "")
        if not asked or not client or a.get("work_type") == "different":
            continue
        if not client_is(requirement, client):
            if a["status"] in ("match", "close"):
                a["status"] = "related"
            a["caveats"] = list(a.get("caveats") or []) + [f"client {client} is not of the kind asked: excluded by its name"]
            continue
        _now_shown(ctx, a, [n for n in a.get("missing") or [] if n in about], requirement)


def _now_shown(ctx: Ctx, a: dict[str, Any], gone: list[int], requirement: str) -> None:
    """Conditions code has settled leave the project's list; with nothing left it counts, if its dates allow and nothing else spoke
    against it. Its completion paper is still asked for (_hold_to_completion)."""
    if not gone:
        return
    a["missing"] = [n for n in a["missing"] if n not in gone]
    a["shows"] = sorted({*(a.get("shows") or []), *gone})
    if a["missing"] or a["status"] != "related" or a.get("work_type") not in ("same", "close") or _SETTLED.search(" ".join(a.get("caveats") or [])):
        return
    late = out_of_time(ctx, a, requirement)
    if late:
        a["caveats"] = list(a.get("caveats") or []) + [late]
    else:
        a["status"] = "match" if a["work_type"] == "same" else "close"


_HOW_MANY_ATTR = re.compile(r"\W*(?:(?:the\s+)?(?:minimum|min\.?|required|total)\s+)?(?:number|no\.?|count|quantity)\s+of\s+(?:\w+\s+){0,3}?(?:projects?|clients?|customers?|"
                            r"banks?|societies|assignments?|works?|orders?|implementations?|institutions?|bodies|corporations?|states?)\b\W*(?:\(?\s*(?:at\s+least|"
                            r"minimum|min\.?|not\s+less\s+than|>=?|≥)?\s*\d*\+?\s*(?:\w+)?\s*\)?)?\W*", re.I)


def only_the_rows_words(part: dict[str, Any], requirement: str) -> list[str]:
    """Cuts out of the judge's conditions what the row does not say ('or similar IT systems'). Every project judged against such a condition has to
    show what is left: its completion paper is asked for that, and without it the project is possible at most (_hold_to_completion)."""
    found = []
    for a in part.get("attributes") or []:
        text, added = O.narrow(requirement, str(a.get("text") or ""))
        if added:
            a["text"], a["added_by_judge"] = text, added
            found += added
    return found


def settle_counts(ctx: Ctx, part: dict[str, Any], requirement: str) -> None:
    """How many projects or clients are needed is counted in code; no single project can show it."""
    counts = [a["n"] for a in part.get("attributes") or [] if _HOW_MANY_ATTR.fullmatch(a["text"])]
    for a in part.get("assessments") or []:
        _now_shown(ctx, a, [n for n in a.get("missing") or [] if n in counts], requirement)


_SYSTEM_WORD = re.compile(r"\b(?:systems?|softwares?|portals?|applications?|apps?|modules?|services?|solutions?|integrations?|platforms?|websites?|switch(?:es)?|networks?|reconciliation|"
                            r"migration|centres?|centers?|chatbots?|gateways?|erp|cbs|training|surveys?|helpdesk)\b", re.I)
_DESCRIPTION = re.compile(r"^(?:for|of|in|with|by|on|to|as|using|through|based|including|having|which|that)\b", re.I)


def separately_asked(requirement: str, one: str, other: str) -> bool:
    """The row asks for two things side by side: both conditions stand in it word for word, only 'and', '&' or a comma between them, and each names a system or a service. That is a
    fact of the row, so it is not asked of a model for every project anew. 'cloud based', 'live' or 'for hosting an ERP' describe the thing next to them and are none."""
    text, one, other = (" ".join(str(x).lower().split()).strip(" .") for x in (requirement, one, other))
    if not all(x and _SYSTEM_WORD.search(x) and not _DESCRIPTION.match(x) for x in (one, other)):
        return False
    join = r"\s*(?:,?\s*(?:and|&|as\s+well\s+as)\s+(?:also\s+|the\s+)?|,\s*)"
    return any(re.search(r"(?<!\w)" + re.escape(a) + join + re.escape(b) + r"(?!\w)", text) for a, b in ((one, other), (other, one)))


def one_step_short(ctx: Ctx, part: dict[str, Any], by_id: dict[str, dict], row_id: str, requirement: str) -> None:
    """PQ sets a project aside when a core condition is not shown, whether its papers contradict it or only do not say it. For
    marks the difference matters: work of the right kind whose papers leave at most MAX_OPEN SIDE conditions unsaid (its scale, its
    client's size, whose system it replaced, its date) is POSSIBLE (never proven), and what is unsaid is named. The work or thing
    asked, the kind of client and its place are never merely unsaid: a paper that does not show them is no evidence for the row.
    LLMThing says which it is; no answer means contradicted."""
    names = {a["n"]: a["text"] for a in part.get("attributes") or []}
    asked = []
    for a in part.get("assessments") or []:
        rule = [c for c in a.get("caveats") or [] if "its quotes show only supply" in c]  # a rule of words against two readings that both see everything asked: a doubt, no hard fact
        if rule and a["status"] == "related" and a.get("work_type") == "same" and a.get("shows") and not a.get("missing"):
            a["caveats"] = [c for c in a["caveats"] if c not in rule]
            if not _SETTLED.search(" ".join(a["caveats"])) and not out_of_time(ctx, a, requirement):
                a.update(status="close", open_conditions=[_ONLY_KEPT])
            a["caveats"].append(_ONLY_KEPT)
            continue
        caveats = " ".join(a.get("caveats") or [])
        if a["status"] != "related" or a.get("work_type") not in ("same", "close") or not a.get("evidence_ids") or \
                _SETTLED.search(caveats) or not a.get("shows") or len(a.get("missing") or []) > MAX_OPEN:
            continue
        late = out_of_time(ctx, a, requirement)
        if late:
            a["caveats"] = list(a.get("caveats") or []) + [late]
            continue
        if not a.get("dates") and lookback(requirement, ctx.bid_date) and "date not shown" not in caveats:
            a["caveats"] = list(a.get("caveats") or []) + ["date not shown in the documents, so it cannot be placed in the look-back period"]
        if not a.get("missing"):  # every condition shown; only its date could not be read
            if "date not shown" in caveats:
                a.update(status="close", open_conditions=["its date"])
            continue
        asked.append(a)
    if not asked or not ctx.llm.enabled:
        return
    lines = []
    for n, a in enumerate(asked, 1):
        ev = [by_id[i] for i in a["evidence_ids"] if i in by_id]
        lines.append(f"Project {n}: {a['project']} | client: {next((e.get('client') for e in ev if e.get('client')), '?')}\n  quotes: "
                     + " / ".join(" ".join(str(e["quote"]).split())[:220] for e in ev[:8])
                     + "\n  conditions not shown: " + "; ".join(f"[{m}] {names.get(m, m)}" for m in a["missing"]))
    got = ctx.llm.json_call("tq_gap", _GAP_SYSTEM, "\n".join(lines), model=ctx.llm.judge_model,
                            max_tokens=min(6000, 600 + 120 * len(asked)), section=row_id)
    said = {}
    for x in (got or {}).get("answers") or []:
        try:
            kind = x.get("kind")
            said[(int(x["project"]), int(x["condition"]))] = str(x.get("answer") or "") if kind in _SIDE else "part" if kind == "separate_thing" \
                else "not a side condition"
        except (KeyError, TypeError, ValueError):
            continue
    for n, a in enumerate(asked, 1):
        shown = [names.get(x, "") for x in a.get("shows") or []]
        answers = ["part" if a.get("work_type") == "same" and any(separately_asked(requirement, x, names.get(m, "")) for x in shown)
                   else said.get((n, m)) for m in a["missing"]]
        if all(x in ("not_stated", "part") for x in answers):
            # one of several things asked is not shown (DECISIONS 1): the project counts for the others, if its completion paper names one
            a.update(status="close", open_conditions=[names.get(m, str(m)) for m in a["missing"]], part_only="part" in answers)


_DONE_SYSTEM = (
    "You read completion papers (completion or go-live certificates, client letters) of past projects. For each paper you get the "
    "things a tender asks for. For each thing copy the words of THIS paper that say it was done, delivered, is live or in use: "
    "letter for letter, under 25 words, and they must name that very thing or an unmistakable other name of it (UPI for 'Unified "
    "Payments Interface'); a broad kind ('software', 'an IT system', 'a website') is named by any genuine member of it (a core banking "
    "solution is software). Another service of the same kind is not that thing: a letter about an IMPS switch names no ATM switch. "
    "Null when the paper does not name the thing, only orders or promises it, or names it as the client's own or somebody else's "
    "work. 'not_work' when the thing is no work or system but the kind of client, a place, a size, a value or a date. Reply with "
    "JSON {\"answers\": [{\"paper\": <number>, \"thing\": <number>, \"words\": \"...\"|null|\"not_work\"}]}.")


def _named_plainly(name: str, page: str) -> bool:
    """The name stands in the text as its own words, whatever the case, hyphens and spaces ('cKYC', 'C-KYC', 'e KYC')."""
    letters = re.sub(r"[^a-z0-9]", "", name.lower())
    return len(letters) >= 2 and bool(re.search(r"(?<![a-z0-9])" + r"[^a-z0-9]{0,3}".join(map(re.escape, letters)) + r"(?![a-z0-9])", page.lower()))


def named_when_done(ctx: Ctx, units: list[dict[str, Any]], row_id: str) -> dict[int, dict[str, dict[str, Any] | None]] | None:
    """{unit number: {asked thing: {quote, page, doc} | None}} for units with a real completion paper: is the asked thing named in
    THAT paper? An order next to a letter about something else proves the award of the one and the completion of the other. The
    words must stand on the paper's page, else they do not count; a thing that is no work ('a co-operative bank') is left out.
    None when the model did not answer."""
    papers, lines = [], []
    for n, u in enumerate(units):
        docs = {e["pms_doc_id"]: e for e in u["done"]}
        for d in docs:
            meta, pages = ctx.doc(d, pages="1-4", max_chars=7000)
            papers.append((n, d, meta, pages))
            lines.append(f"Paper {len(papers)}: {meta.get('file_name')} | client {docs[d].get('client')} | project {u['project']}\n things: "
                         + "; ".join(f"[{k}] {t}" for k, t in enumerate(u["things"], 1)) + "\n text: "
                         + " ".join(" ".join(pages.values()).split())[:3500])
    out: dict[int, dict[str, dict[str, Any] | None]] = {n: {t: None for t in u["things"]} for n, u in enumerate(units)}
    got = ctx.llm.json_call("tq_done", _DONE_SYSTEM, "\n\n".join(lines), max_tokens=min(6000, 300 + 80 * sum(
        len(units[p[0]]["things"]) for p in papers)), section=row_id)
    if not isinstance(got, dict) or not isinstance(got.get("answers"), list):
        return None
    said: dict[tuple[int, int], str] = {}
    for x in got["answers"]:
        try:
            said[(int(x["paper"]), int(x["thing"]))] = str(x.get("words") or "")
        except (KeyError, TypeError, ValueError):
            continue
    for k, (n, d, meta, pages) in enumerate(papers, 1):
        for m, t in enumerate(units[n]["things"], 1):
            words = said.get((k, m), "")
            if words == "not_work":
                out[n].pop(t, None)
                continue
            if t not in out[n] or out[n][t] or not words:
                continue
            check = verify_quote(words, pages, meta.get("file_name") or "")
            if not check["verified"]:  # a module list prints bare names ('* cKYC'), too short for the quote check
                check = _bare_name(words, pages) or check
            if units[n].get("strict") and not names_a_listed_noun(t, words):
                continue  # the judge had widened this condition: 'web based ERP software' is then no 'web portal'
            if not _abbreviations_there(t, " ".join(pages.values())):
                continue  # an IMPS letter is no letter about an ATM switch, whatever the model says
            if check["verified"] and (not units[n]["named"] or _names(t, check["text"], " ".join(pages.values()))):
                out[n][t] = {"quote": check["text"], "page": check["page"], "pms_doc_id": d, "file_name": meta.get("file_name")}
    return out


def _abbreviations_there(thing: str, paper: str) -> bool:
    """Every abbreviation the asked thing prints (outside brackets: those are examples) stands in the paper, short or written out."""
    for a in set(re.findall(r"\b[A-Z][A-Z0-9]{1,6}\b", re.sub(r"\([^()]*\)|\be\.?g\.?.*$", " ", thing))) - {"AND", "OR", "OF", "THE", "IT"}:
        if not _named_plainly(a, paper) and not re.search(r"\b" + r"[a-z]*[\s-]+(?:(?:and|of|for|the)\s+)?".join(re.escape(c) for c in a) + r"[a-z]*\b", paper, re.I):
            return False
    return True


_STATE_ONLY = set("live operational operation running in use status go completed completion complete successful successfully implemented state production "
                  "certified certification working stable".split())


def _is_state(thing: str) -> bool:
    """'Live/Operational status' says how a thing stands, not what it is."""
    words = re.findall(r"[a-z]+", re.sub(r"\([^()]*\)", " ", thing.lower()))
    return bool(words) and all(w in _STATE_ONLY for w in words)


def _names(thing: str, quote: str, paper: str) -> bool:
    """The quoted words name the listed thing: as printed, by its other name, or word by word ('ATM switch' in 'ATM EFT Payments Switch'; an
    abbreviation may stand elsewhere in the paper, its subject line for one)."""
    if _named_plainly(thing, quote) or _other_name(thing, quote):
        return True
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z\-]+", re.sub(r"\([^()]*\)", " ", thing)) if w.lower() not in ("and", "of", "the", "for", "to", "in", "with")]
    plain = [w for w in words if not w.isupper()]
    return len(words) >= 2 and bool(plain) and all(re.search(rf"\b{re.escape(w[:max(4, len(w) - 3)])}", quote, re.I) for w in plain) and \
        all(_named_plainly(w, paper) for w in words if w.isupper())


def names_a_listed_noun(condition: str, words: str) -> bool:
    """One of the things the condition lists ('web portal, chatbot, or WhatsApp bot') stands in the words by its own noun: 'Financial Inclusion Portal'
    is a portal, an ERP is none."""
    items = re.split(r"\s*(?:,|/|;|\bor\b|\band\b)\s*", re.sub(r"\([^()]*\)", " ", condition))
    nouns = {w[-1].lower().rstrip("s") for x in items if (w := re.findall(r"[A-Za-z][A-Za-z-]+", re.split(r"\b(?:for|in|at|with|by|from|during|within|to|on|under|as)\b", x)[0]))}
    said = {w.lower().rstrip("s") for w in re.findall(r"[A-Za-z][A-Za-z-]+", words or "")}
    return bool(nouns & said)


def _bare_name(words: str, pages: dict[int, str]) -> dict[str, Any] | None:
    """A quote that is only a name of up to three words: the line of the page on which it stands as words of its own."""
    name = " ".join(re.findall(r"[A-Za-z0-9][A-Za-z0-9\-/]*", words))
    if not name or len(name.split()) > 3:
        return None
    for n, text in sorted(pages.items()):
        line = next((x for x in text.splitlines() if _named_plainly(name, x)), None)
        if line:
            return {"verified": True, "page": n, "text": " ".join(line.split())[:200]}
    return None


def _other_name(thing: str, words: str) -> bool:
    """An abbreviation written out or a name abbreviated: 'UPI' / 'Unified Payments Interface', either way round."""
    def initials(text: str) -> str:
        return "".join(w[0] for w in re.findall(r"[A-Za-z][A-Za-z]*", text) if w.lower() not in ("and", "of", "the", "for", "to", "in")).lower()
    short = re.sub(r"[^A-Za-z]", "", thing).lower()
    if len(short) <= 6 and short in initials(words):
        return True
    full = initials(thing)
    return len(full) >= 3 and _named_plainly(full, words)


def one_client_each(groups: list[list[dict]], by_id: dict[str, dict]) -> list[list[dict]]:
    """PQ joins projects whose titles share most words; two banks' 'ATM switch' projects are still two projects. A group is
    split when its members name different clients, unless they are the same PMS project or cite the same paper."""
    def who(a):
        ev = [by_id[i] for i in a["evidence_ids"] if i in by_id]
        names = [client_identity(str(e.get("client") or "")) for e in ev]
        return next((n for n in names if n), None), a.get("project_id"), {e.get("same_paper") or e.get("pms_doc_id") for e in ev if e.get("pms_doc_id")}
    out = []
    for g in groups:
        homes: list[list[dict]] = []
        for a in g:
            c, pid, docs = who(a)
            home = next((h for h in homes for b in h for c2, pid2, docs2 in [who(b)]
                         if (pid and pid == pid2) or docs & docs2 or not c or not c2 or c <= c2 or c2 <= c), None)
            if home is None:
                homes.append([a])
            else:
                home.append(a)
        out += homes
    return out


_ORDERS_ASKED = re.compile(r"\b(?:orders?|contracts?|projects?|works?|assignments?)\s+(?:received|awarded|bagged|won|in\s+hand|secured)\b", re.I)


_ITEM_SYSTEM = (
    "A tender asks for past work on any of several named things. For each project you get quotes from its papers and the names a reader "
    "found in them. A name can stand in a quote without the asked work: a report called after a regulator, its guidelines or standards to be "
    "followed, its fees, future modules it may ask for, cards it approves. For each name decide 'ordered' when the quotes say that the "
    "asked work with THAT thing was ordered, is in the scope or was done, else 'mentioned'. A thing that is itself a line of the order's list of "
    "modules, features, services or prices is 'ordered'; a line that only carries its name in the name of something else ('X Returns', 'X "
    "compliance report') is not. When unsure 'mentioned'. Reply with JSON "
    "{\"answers\": [{\"project\": <number>, \"name\": \"...\", \"answer\": \"ordered|mentioned\", \"why\": \"<under 12 words>\"}]}.")


def _own_line(thing: str, quote: str) -> bool:
    """The thing is an entry of its own in a list the paper prints ('BBPS (Bharat Bill Payment System)', '* cKYC', '2. Payroll - Rs 3 lakh'): after
    a line start, bullet or number, and followed by the end, a bracket, a price or the next entry, never by more words ('RBI Returns')."""
    letters = re.sub(r"[^a-z0-9]", "", thing.lower())
    name = r"[^a-z0-9\n]{0,3}".join(map(re.escape, letters))
    start = r"(?:^|\n|[•*|©+]|(?:^|\s)\(?(?:\d{1,2}|[a-h]|[ivx]{1,4})[.)])\s*"
    end = r"\s*(?:$|\n|[•*|©+;]|\([^()\n]{2,60}\)|[-–:|]\s*(?:Rs|INR|₹|\d))"
    return len(letters) >= 2 and bool(re.search(start + name + end, quote.lower().replace("rs", "Rs").replace("inr", "INR")))


def only_mentioned(ctx: Ctx, units: list[dict[str, Any]], requirement: str, row_id: str) -> dict[tuple[int, str], str]:
    """{(unit number, listed thing): why} for things whose name stands in the project's quotes without the asked work."""
    asked = [(n, u) for n, u in enumerate(units) if u["shown_items"]]
    if not asked or not ctx.llm.enabled:
        return {}
    lines = [f"Project {k}: {u['unit']} | names: {', '.join(u['shown_items'])}\n  quotes: " + " / ".join(
        " ".join(str(e["quote"]).split())[:300] for e in u["_evidence"] if e.get("extracted_by") != "pattern")[:2500] for k, (_, u) in enumerate(asked, 1)]
    got = ctx.llm.json_call("tq_item", _ITEM_SYSTEM, f"Asked: {requirement}\n\n" + "\n".join(lines), model=ctx.llm.judge_model if ITEM_JUDGE else None,
                            max_tokens=min(5000, 300 + 60 * sum(len(u["shown_items"]) for _, u in asked)), section=row_id)
    said = {}
    for x in (got or {}).get("answers") or []:
        try:
            said[(int(x["project"]), str(x.get("name")).lower())] = (str(x.get("answer")), str(x.get("why") or ""))
        except (KeyError, TypeError, ValueError):
            continue
    out = {}
    for k, (n, u) in enumerate(asked, 1):
        for t in u["shown_items"]:
            answer, why = said.get((k, t.lower()), ("", ""))  # no answer decides nothing: the thing stays possible
            if answer == "mentioned" and not any(_own_line(t, str(e["quote"])) for e in u["_evidence"]):
                out[(n, t)] = why
    return out


ITEM_JUDGE = False


def _drop_mentions(ctx: Ctx, units: list[dict[str, Any]], requirement: str, row_id: str) -> None:
    for (n, t), why in only_mentioned(ctx, units, requirement, row_id).items():
        u = units[n]
        u["shown_items"] = [x for x in u["shown_items"] if x != t]
        u["why"].append(f"{t} is only mentioned: {why}")
        if not u["shown_items"]:
            u["status"] = "dropped"


_NO_WORK = set("performed executed carried out done undertaken location located place within across geography country domestic "
                           "status type kind nature category name value cost amount rs inr crore crores lakh lakhs size scale duration period "
                           "date dated financial fy between since until till before after similar relevant past current".split())


def about_the_work(attribute: str) -> bool:
    """Does the condition name work or a thing, which a completion paper must name too? 'Work performed in India', 'Client is a Government
    department' or 'value of Rs 2 crore' do not: PQ judged them on all the project's papers."""
    if _is_state(attribute):
        return True
    states = {w.lower() for x in P.STATES for w in x.split()}
    return any(w.lower() not in _NO_WORK and w.lower() not in _NO_THING and w.lower() not in states for w in re.findall(r"[A-Za-z][A-Za-z'\-]+", attribute))


_UNPAID = re.compile(r"\bCSR\b|corporate\s+social\s+responsib\w+|\bpro[\s-]?bono\b|\bfree\s+of\s+(?:cost|charges?)\b|\bwithout\s+(?:any\s+)?(?:cost|charges?|"
                     r"remuneration|payment)\b|\bon\s+an?\s+honorary\s+basis\b", re.I)
_PAID_ASKED = re.compile(r"\bwork\s+orders?\b|\bpurchase\s+orders?\b|\bcontract\s+value\b|\b(?:value|worth|cost(?:ing)?)\s+(?:of|not|>=|≥|above|more|at\s+least|minimum|Rs|INR|₹)|"
                         r"\bpaid\b|\bcommercial(?:ly)?\b|\bclients?\b|\bcustomers?\b", re.I)


_SIGNED = re.compile(r"authori[sz]ed\s+signator|\bseal\b|\bstamp(?:ed)?\b|\[signature|\bsigned\b|\bsd/-", re.I)


def is_email(pages: dict[int, str]) -> bool:
    """A plain e-mail body: it opens with a From and a To line that each carry an address. A letter that prints 'From 2015 to date', 'To whom it
    may concern' and its office's address is a letter, and so is a signed or stamped one that was only sent by e-mail."""
    text = "\n".join(str(t) for _, t in sorted(pages.items()))
    head = text[:900]
    lines = [re.search(rf"^\W*{w}\b[^\n]*(?:\n[^\n]*){{0,2}}", head, re.I | re.M) for w in ("From", "To")]
    return all(m and re.search(r"[\w.]+@[\w.]+", m.group(0)) for m in lines) and not _SIGNED.search(text)


def unpaid(pages: dict[int, str]) -> str | None:
    """The paper's own words that the work was not paid for (the bidder's CSR activity, free of cost)."""
    for _, text in sorted(pages.items()):
        m = _UNPAID.search(text)
        if m and not re.search(r"(?:warranty|support|maintenance|training|upgrad\w+|spare)[^.\n]{0,60}$", text[max(0, m.start() - 70):m.start()], re.I):
            return " ".join(text[max(0, m.start() - 60):m.end() + 40].split())
    return None


_LATE = "partly shown by papers dated after"


def in_time(e: dict[str, Any], cutoff: Any) -> bool:
    """The paper's PMS record dates it on or before the day the row is judged at; an undated paper is not known to be in time."""
    day = str(e.get("document_date") or "")[:10]
    return bool(cutoff) and bool(re.fullmatch(r"\d{4}-\d\d-\d\d", day)) and day <= cutoff.isoformat()


def rule_ten(verdict: dict[str, Any]) -> tuple[str | None, dict[str, dict[str, Any]]]:
    """(what the condition asks of the work: orders | service | build | completed, {project id: what the client's papers say}) as PQ found it (DECISIONS 10, qualify/done.py)."""
    for t in (verdict.get("trace") or {}).get("parts") or []:
        if isinstance(t, dict) and t.get("work_kind"):
            return t["work_kind"], t.get("client_papers") or {}
    return None, {}


def _hold_to_completion(ctx: Ctx, units: list[dict[str, Any]], row_id: str, printed_list: bool, requirement: str = "",
                        kind: str | None = None, papers: dict[str, dict[str, Any]] | None = None) -> None:
    """A proven unit stays proven only for what its real completion paper names (DECISIONS 2). ``proven_items``: the listed things
    that paper names; a listed thing that only the order names is possible. Without a list, every asked work must be named.
    DECISIONS 10, as PQ read it (``kind``, ``papers``): a running service, or a build the row does not want finished, is shown by an order plus a sign that it began; a paper that closes
    the contract by its number, date or title closes the work in its scope. Things of a printed list must still be named one by one."""
    asked = []
    for u in units:
        if u["status"] == "dropped":
            continue
        by_id = {e["id"]: e for e in u["_evidence"]}
        done = [by_id[i] for i in completion_proof(list(by_id), by_id)[0]]
        if u["_late"]:  # a later paper beside it takes nothing from a completion paper that was there before the bid: judged on the timely papers alone
            cutoff = status_date(requirement) or P.reference_date(requirement, ctx.bid_date)[0]
            timely = [e for e in done if in_time(e, cutoff)]
            if timely:
                late = {e["id"] for e in u["_evidence"] if e.get("document_date") and not in_time(e, cutoff)}
                u["_evidence"] = [e for e in u["_evidence"] if e["id"] not in late]
                u["evidence_ids"] = [i for i in u["evidence_ids"] if i not in late]
                u.update(status=PROVEN, why=[w for w in u["why"] if not w.startswith(_LATE)], to_get=None)
                done, by_id = timely, {e["id"]: e for e in u["_evidence"]}
        info = u["status"] != PROVEN and not u["_part_only"]  # already only possible: its paper is read to SHOW the part it proves
        texts = {d: ctx.doc(d, pages="1-4", max_chars=7000)[1] for d in {e["pms_doc_id"] for e in done}} if ctx.llm.enabled else {}
        mails = {d for d, t in texts.items() if is_email(t)}
        if mails:
            done = [e for e in done if e["pms_doc_id"] not in mails]
            if not done and u["status"] == PROVEN:
                u.update(status=POSSIBLE, to_get=f"a signed completion paper of {u['unit']}",
                         why=u["why"] + ["its only completion paper is a printed e-mail, which nobody signed"])
                continue
        free = next((q for t in texts.values() if (q := unpaid(t))), None)
        if free:  # DECISIONS 6: the tender's wording governs; where it is silent, unpaid work is possible and never carries a Meets
            u["why"].append(f"the work was not paid for: '{free}'")
            if _PAID_ASKED.search(requirement):
                u["status"] = "dropped"
                continue
            u.update(status=POSSIBLE, to_get=f"the buyer's word that unpaid work counts ({u['unit']})")
        things = list(u["shown_items"]) or [t for t in u["_core"] if about_the_work(t)]
        said = (papers or {}).get(str(u.get("project_id"))) or {}
        if u["status"] == PROVEN and not u["shown_items"] and not printed_list and not u["_widened"]:
            # ``state`` tells why PQ said yes; without it only the start of a running service, which comes with its reason, is told apart
            if said.get("ok") and (kind in ("service", "build") and said.get("state") == "began" or kind == "service" and said.get("why")):
                u["why"].append(str(said.get("why") or f"its client's paper shows that the work is under way ('{str(said.get('words') or '')[:160]}')"))
                continue
            if said.get("ok") and done and said.get("state") == "contract":
                u["why"].append(f"its client's paper closes the whole contract, which contains this work ('{str(said.get('words') or '')[:160]}')")
                continue
        if info:
            if done and things:
                asked.append((u, {"done": done, "things": things, "project": u["unit"], "named": printed_list, "strict": u["_widened"], "info": True}))
        elif not done:  # also when the tender's proof list accepts work orders: they show the award (DECISIONS 2)
            u.update(status=POSSIBLE, to_get=f"completion / go-live certificate of {u['unit']}",
                     why=list(dict.fromkeys(u["why"] + ["only award documents: the award is shown, completed work is not"])))
        elif things:  # the things of a printed list must stand there by name; a kind of work may be named by a member of it
            asked.append((u, {"done": done, "things": things, "project": u["unit"], "named": printed_list, "strict": u["_widened"]}))
    if not asked or not ctx.llm.enabled:  # without the models nothing is judged at all (diagnostic mode)
        return
    answers = named_when_done(ctx, [x for _, x in asked], row_id)
    if answers is None:
        for u, x in asked:
            if x.get("info"):
                continue
            u.update(status=POSSIBLE, to_get=f"a look at the completion paper of {u['unit']}: does it name {', '.join(x['things'])}?"[:300],
                     why=u["why"] + ["whether its completion paper names what the row asks could not be checked"])
            if u["shown_items"]:
                u["proven_items"] = []
        return
    for n, got in answers.items():
        u = asked[n][0]
        open_ = [t for t, w in got.items() if not w]
        if u["shown_items"]:
            u["proven_items"] = [t for t, w in got.items() if w]
        u["named_when_done"] = {t: w for t, w in got.items() if w}
        if asked[n][1].get("info"):
            continue
        if open_:
            u["why"].append(f"its completion paper does not name {', '.join(open_)}: only the order does")
            u["to_get"] = f"a completion or go-live paper of {u['unit']} that names {', '.join(open_ + (u['_missing'] if u['_part_only'] else []))}"[:300]
            if not u["shown_items"] or not u["proven_items"]:
                u["status"] = POSSIBLE


def project_units(ctx: Ctx, verdict: dict[str, Any], *, count_clients: bool, want_value: bool = False, printed_list: bool = False,
                  counts_years: bool = False,
                  ) -> tuple[list[dict[str, Any]], list[str]]:
    """Distinct projects (or clients) PQ accepted (`match` -> proven) or found one step short (`close` -> possible)."""
    by_id = evidence_of(verdict)
    parts = [p for p in verdict.get("parts") or [] if p.get("check_type") in _EXP and p.get("assessments")]
    if not parts:
        return [], []
    p = parts[0]
    names = {a["n"]: a["text"] for a in p.get("attributes") or []}
    open_ = open_conditions(verdict, _EXP)
    # a row about years measures how many there are: 'N years not reached' says nothing against the projects themselves
    open_ += [g for g in p.get("gaps") or [] if not (counts_years and re.match(r"\d+ years", g)) and re.match(r"none of the projects shows|\d+ years (?:rest on|of experience not)|"
                                                         r"total branches", g)]
    doubted = {r.split(": the judge's own reason")[0] for r in verdict.get("review_reasons") or []
               if ": the judge's own reason" in r}
    widened = only_the_rows_words(p, str(verdict.get("requirement") or ""))
    names = {a["n"]: a["text"] for a in p.get("attributes") or []}
    settle_counts(ctx, p, str(verdict.get("requirement") or ""))
    settle_client_kind(ctx, p, by_id, str(verdict.get("requirement") or ""))
    one_step_short(ctx, p, by_id, str(verdict.get("id")), str(verdict.get("requirement") or ""))
    needs_done = needs_completion_proof(verdict.get("evidence_required"))
    counted = [a for a in p["assessments"] if a["status"] in ("match", "close") and a.get("evidence_ids")]
    groups = one_client_each(distinct_projects(counted, by_id), by_id)
    if count_clients:
        groups = by_client(groups, by_id)
    units = []
    for g in groups:
        g = sorted(g, key=lambda a: a["status"] != "match")
        a = g[0]
        ids = list(dict.fromkeys(i for x in g if x["status"] == a["status"]
                                 for i in x["evidence_ids"] + x["date_evidence_ids"] + x["value_evidence_ids"]))
        ev = [by_id[i] for i in ids if i in by_id]
        client = next((str(e.get("client")) for e in ev if e.get("client")), "")
        why = [c for c in a.get("caveats") or []]
        unsaid = [names.get(n, str(n)) for n in a.get("missing") or []]
        if unsaid:
            why.append("not shown: " + "; ".join(unsaid))
        status = PROVEN if a["status"] == "match" else POSSIBLE
        if status == PROVEN and a["project"] in doubted:
            status = POSSIBLE
            why.append("the judge's own reason contradicts its reading")
        done, forms = completion_proof([e["id"] for e in ev], {e["id"]: e for e in ev})  # PQ's own check
        if status == PROVEN and forms and not done:
            # a real order next to a completion letter that is still a form proves the order, not the completion
            status = POSSIBLE
            why.append(f"its completion paper ({next(e.get('file_name') for e in ev if e['id'] == forms[0])}) looks like an unfilled template")
        if widened and any(x.get("added_by_judge") and x["n"] in (a.get("shows") or []) for x in p.get("attributes") or []):
            why.append("judged against a condition the judge had widened by words the tender does not have: '" + "', '".join(widened) + "'")
            if status == PROVEN and not completion_proof([e["id"] for e in ev], {e["id"]: e for e in ev})[0]:
                status = POSSIBLE
        if status == PROVEN and _PUBLIC_BODY.search(str(verdict.get("requirement") or "")) and _COMPANY.search(client) \
                and not _PUBLIC_BODY.search(client):
            status = POSSIBLE
            why.append(f"its client is {client}, a company, not itself the kind of body the row names")
        if a.get("open_conditions") and needs_done and not done:
            why.append("only award documents: completed work is not shown")
        if status == PROVEN and open_:
            status = POSSIBLE
            why += open_
        extra = award_quotes(ctx, a.get("project_id")) if want_value else []
        cutoff = status_date(str(verdict.get("requirement") or "")) or P.reference_date(str(verdict.get("requirement") or ""), ctx.bid_date)[0]
        clean, anyv = order_value(ev + extra, cutoff)
        if extra:  # cite the line that states the largest value
            best = max(extra, key=lambda e: max(v for v, _ in award_amounts(e["quote"])))
            ev.append(best)
        units.append({"unit": a["project"], "client": client, "project_id": a.get("project_id"), "status": status,
                      "evidence_ids": [e["id"] for e in ev], "_evidence": ev, "why": why, "value_without_tax": clean,
                      "value_any": anyv, "states": _clients_state(client, ev, str(ctx.identity.get("legal_name") or "")),
                      "dates": a.get("dates"), "judge_reason": a.get("judge_reason"),
                      "shown_items": [x["option"] for x in a.get("alternatives_quoted") or []],
                      "_late": a["status"] == "close" and a.get("work_type") == "same" and not a.get("missing") and not open_ and not a.get("disputed")
                      and bool(a.get("caveats")) and all(str(c).startswith(_LATE) for c in a["caveats"]),
                      "_widened": bool(widened) and any(x.get("added_by_judge") and x["n"] in (a.get("shows") or []) for x in p.get("attributes") or []),
                      "_part_only": bool(a.get("part_only")), "_missing": list(a.get("open_conditions") or []),
                      "_core": [x["text"] for x in p.get("attributes") or [] if x.get("core") and x["n"] in (a.get("shows") or [])
                                and not (x.get("options") and a.get("alternatives_quoted"))],
                      "to_get": (f"the signed completion paper of {a['project']}" if "unfilled template" in " ".join(why) else
                                 to_get({**a, "caveats": why}, client)) if status == POSSIBLE else None})
    if printed_list:
        _drop_mentions(ctx, units, str(verdict.get("requirement") or ""), str(verdict.get("id")))
    kind, papers = rule_ten(verdict)
    if kind != "orders" and (needs_done or kind or not _ORDERS_ASKED.search(str(verdict.get("requirement") or ""))):
        _hold_to_completion(ctx, units, str(verdict.get("id")), printed_list, str(verdict.get("requirement") or ""), kind, papers)
    dropped = [f"{u['unit']}: {'; '.join(u['why'])}" for u in units if u["status"] == "dropped"]
    for u in units:
        if u.pop("_part_only") and not any(not _is_state(t) for t in u.get("named_when_done") or {}):  # a part of what is asked counts only when it is itself proven
            u["status"] = "dropped"
            dropped.append(f"{u['unit']}: {'; '.join(u['why'])}")
        u.pop("_core", None), u.pop("_missing", None), u.pop("_late", None), u.pop("_widened", None)
    units = [u for u in units if u["status"] != "dropped"]
    rejected = [f"{a['project']}: {'; '.join(a.get('caveats') or []) or a.get('judge_reason') or 'different work'}"
                for a in p["assessments"] if a["status"] == "related"]
    return units, dropped + rejected


_COUNT_NOUN = {"clients": "clients", "states": "projects", "projects": "projects"}


MAX_SILENT_COUNT = 4
_NO_THING = set("live implementation implementations implemented implementing deployment deployments deployed installation installations installed "
                "experience experienced number numbers count successful successfully completed completion running operational client clients "
                "customer customers bank banks urban rural co-op coop co-operative cooperative ucb ucbs society societies credit district central "
                "state apex municipal corporation corporations municipality municipalities council councils body bodies local government govt "
                "department departments psu psus public sector private organisation organization organisations organizations institution "
                "institutions company companies university universities college colleges hospital hospitals industry industries in at of for "
                "with to by from the a an and or any all other bidder bidder's has have having had should must shall be been is are project "
                "projects work works reference references sites site india minimum least more than during last years year no nos on as".split())


def _NAMES_A_THING(text: str) -> bool:
    """The row says WHAT was implemented; False when it only says that something is live, how often and for whom."""
    words = re.findall(r"[A-Za-z][A-Za-z'\-]*", re.sub(r"\bco[\s-]+op", "co-op", text, flags=re.I))
    states = {w.lower() for x in P.STATES for w in x.split()}
    if not re.search(r"\b(?:live|implement|deploy|install)", text, re.I):
        return True  # 'Experience in Municipal Corporations': any work counts
    return any(w.lower() not in _NO_THING and w.lower() not in states for w in words)


def tender_product(tender: dict[str, Any] | None) -> str | None:
    """The software a tender buys, from its title: 'Core Banking Solution', 'ERP Software'."""
    title = " ".join(str((tender or {}).get("title") or "").split())
    m = re.search(r"\b((?:(?!(?:Implementation|Procurement|Supply|Maintenance|Development|Design|Selection|Customi[sz]ation|Providing|Of|For|And|"
                  r"The)\b)[A-Z][\w-]*\s+){1,4}(?:Software|Solutions?|Systems?|Application|Platform|Portal))\b", title)
    return m.group(1) if m else "ERP software" if re.search(r"\bERP\b", title) else None


def with_search_words(item: dict[str, Any], text: str, tender: dict[str, Any] | None) -> dict[str, Any]:
    """A row that names no software ('Live implementation in urban co-op banks') also gives PQ no word to search it by: the tender's
    product and its abbreviation go first among the search words, else only projects with 'live' or 'implementation' in their title are read."""
    product = None if _NAMES_A_THING(text) else tender_product(tender)
    if not product:
        return item
    title = " ".join(str((tender or {}).get("title") or "").split())
    short = re.search(re.escape(product) + r"\s*\(([A-Z]{2,6})\)", title)
    words = [re.sub(r"\s+(?:Software|Solutions?|Systems?|Application|Platform|Portal)$", "", product)] + ([short.group(1)] if short else [])
    return {**item, "search_keywords": words + [w for w in item.get("search_keywords") or [] if w not in words]}


def experience_requirement(text: str, scheme: dict[str, Any], floor: float | None, tender: dict[str, Any] | None = None) -> str:
    """The row's conditions plus how many are worth finding, so that PQ reads every plausible project (it bounds its
    search by the number asked), and the smallest order value any slab accepts."""
    out = text
    if scheme.get("measure") == "states":  # the number of states is counted in code; no single project shows it
        out = re.sub(r"\s*(?:in|across|from)\s+(?:different|two\s+or\s+more|2\s+or\s+more|multiple|various|several)\s+"
                     r"states?(?:\s*/\s*UTs?)?\b", "", out, flags=re.I)
    if not _NAMES_A_THING(out):  # 'Live implementation in urban co-op banks': of the software this tender buys
        product = tender_product(tender)
        if product:
            done = re.search(r"\b(?:implement\w*|deploy\w*|install\w*|roll-?\s?outs?|commission\w*)\b", out, re.I)
            out = f"{out[:done.end()]} of {product}{out[done.end():]}" if done else f"{product}: {out}"
    need = S.top_need(scheme) if scheme.get("measure") in ("projects", "clients", "states") or \
        scheme["kind"] in ("compound", "per_unit") else None
    # a judge can take 'at least 4 projects' for a condition of EACH project, so the number is added only when it makes PQ read
    # more candidates than it reads anyway (count_bound: 2n + 4 against 12)
    if need and need > MAX_SILENT_COUNT and not required_counts(out):
        noun = "projects"
        if scheme.get("measure") == "clients":
            m = re.search(r"\b(banks|UCBs|societies|unions|clients|customers|institutions|organi[sz]ations)\b", text, re.I)
            noun = m.group(1).lower() if m and m.group(1).lower() != "unions" else "clients"
        out = f"{out.rstrip('. ')}. At least {int(need)} {noun}."
    if floor and not re.search(r"\b(?:value|cost|worth)\b[^.;]{0,60}\d", out, re.I):
        out = f"{out.rstrip('. ')}. Each project of value not less than Rs. {floor / 1e7:g} crore."
    return out


# ---------------------------------------------------------------- rows about a list of things ('all modules', per module)

_ALL_OF = re.compile(r"\ball\s+(?:of\s+)?(?:the\s+)?(?:above\s+|listed\s+|said\s+|these\s+|required\s+|following\s+)?(?:modules?|systems?|"
                     r"items?|services?|channels?|components?|integrations?|features?)\b|\b(?:with|of|for)\s+all\b", re.I)


def listed_things(text: str) -> tuple[str, list[str]]:
    """(what is asked of them, the things) of a printed list of at least three: 'Integration with regulators (A, B, C etc.)',
    'A, B, C, D', '... out of the below listed modules: A, B, C.'"""
    m = re.search(r"\b(?:modules?|systems?|services?|items?|areas?)\s*(?:are|is|as\s+follows)?\s*:\s*([^.;]+)", text, re.I) or \
        re.search(r"\(([^()]*,[^()]*,[^()]*)\)", text)
    lead = text[:m.start()] if m else ""
    raw = m.group(1) if m else re.split(r"\.\s", text)[0]
    raw = re.sub(r"\b(?:e\.g\.?|such\s+as|like|viz\.?)\s*,?", "", re.sub(r"\betc\b\.?", "", raw, flags=re.I), flags=re.I)
    got = [" ".join(re.sub(r"^\s*(?:and|&|or)\s+", "", x, flags=re.I).split()).strip(" .") for x in raw.split(",")]
    got = [x for x in got if x and len(x.split()) <= 7]
    return (" ".join(lead.split()), got) if len(got) >= 3 else ("", [])


_LIST_FILLER = re.compile(r"\s+(?:modules?|systems?|management|ordering|services?|incoming|inline|outbound)\b", re.I)


def short_name(thing: str) -> str:
    """The words of a listed thing that a client's paper would use: its acronym when printed ('... (MRP)'), else its first
    part without filler ('Inventory Accounting & Control' -> 'Inventory Accounting', 'Sales and Invoicing' -> 'Sales')."""
    m = re.search(r"\(\s*([A-Z]{2,6})\s*\)", thing)
    if m:
        return m.group(1)
    head = re.split(r"\s+(?:and|&|for)\s+|\s*[-,/(]\s+", re.sub(r"^(\w+ \w+)-(?=[A-Z])", r"\1, ", thing))[0].strip()
    short = " ".join(_LIST_FILLER.sub("", head).split())  # a filler word in front belongs to the name
    return short if re.search(r"[A-Za-z]{2,}", short) else " ".join(thing.split())


def list_requirement(lead: str, things: list[str]) -> str:
    """The list as alternatives (PQ records per project, with quoted words, which are shown), so code can count them."""
    kind = re.sub(r"\b(?:out\s+of\s+)?(?:the\s+)?(?:below|following)?\s*listed\s*$", "", lead or "Implementation", flags=re.I)
    return f"{kind.rstrip('. ')}. Experience with {', '.join(things[:-1])} or {things[-1]}."


# ---------------------------------------------------------------- certificates

_CMM = re.compile(r"\bCMMI?\b\s*[-:]?\s*(?:maturity\s+)?(?:level|lev\.?|ML|L)?\s*[-:.]?\s*(\d)", re.I)
_CERT_TOKEN = re.compile(r"ISO\s*(?:/\s*IEC\s*)?[-:]?\s*\d{4,5}(?:-\d)?(?:\s*:\s*\d{4})?|" + _CMM.pattern + r"|\bSTQC\b|\bCERT-?\s?In\b|"
                         r"\bSA\s*8000\b|\bOHSAS\s*18001\b|\bHACCP\b|\bFSSAI\b|\bNAB[LH]\b|\bGMP\b|\bPCI[\s-]?DSS\b|\bSOC\s*[123]\b|\bTier\s*(?:-\s*)?(?:III|IV|3|4)\b", re.I)


_SINGLE_ORDER = re.compile(r"\b(?:under\s+|in\s+|through\s+|against\s+)?(?:a\s+|one\s+)?single\s+(?:work\s+|purchase\s+)?(?:order|contract)s?\b", re.I)


_SIMILAR_IS = re.compile(r"\bsimilar\s+(?:type\s+of\s+|kind\s+of\s+|nature\s+of\s+)?[a-z]+\s*\(([^()]{3,120})\)", re.I)


def says_what_similar_is(requirement: str, points: str) -> bool:
    """'similar assignments (Website/Software/Mobile App)': the bracket right behind the word names kinds of systems, and every restricting word of it stands in a point of the judge. A bracket about
    anything else ('similar works (in Goa)') defines nothing, and 'similar' without one stays an open word."""
    found = _SIMILAR_IS.findall(requirement)
    return bool(found) and all(_SYSTEM_WORD.search(x) and whole_row.limits(x) and whole_row.limits(x) <= whole_row.limits(points) and not re.search(r"\d|\b(?:not|no|only|except|excluding|etc)\b", x, re.I) for x in found) and \
        len(found) == len(re.findall(r"\bsimilar\b", requirement, re.I))


def read_of_past_work(v: dict[str, Any], units: list[dict[str, Any]]) -> list[str]:
    """What was really looked at in a question about past work: the points both readings of the judge answered, and what code reads (the period, amounts, how many). The question's own words are no
    proof of that: a point the judge left out of its list ('not as a sub-contractor') was seen by nobody."""
    text = str(v.get("requirement") or "")
    judged = [a for p in v.get("parts") or [] for a in p.get("attributes") or [] if a.get("core")]
    flagged = " ".join(str(p.get("unchecked_condition") or "") for p in v.get("parts") or [])
    out = [f"{a.get('text')} {' '.join(str(o.get('option') if isinstance(o, dict) else o) for o in a.get('options') or [])}" for p in v.get("parts") or [] for a in p.get("attributes") or []]
    out += [x for x in [*R.limits(text), *(a.text for a in A.read_amounts(text))] if x not in flagged]
    out.append("valued value worth completed completion successful successfully executed project projects work works order orders experience")  # finished work and its value: completion_proof, order_value
    if says_what_similar_is(text, " ".join(f"{a.get('text')} {' '.join(str(o.get('option') if isinstance(o, dict) else o) for o in a.get('options') or [])}" for a in judged)):
        out.append("similar")
    least = max((a.inr for a in A.read_amounts(text) if a.inr), default=None)
    proven = [u for u in units if u.get("status") == PROVEN]
    if least and proven and _SINGLE_ORDER.search(text) and all(any(x >= least for e in u.get("_evidence") or [] for x, _ in award_amounts(str(e.get("quote")))) for u in proven):
        out.append("single work order contract")  # one paper of one order states the whole value
    if proven:
        out.append("1 one")  # one project is there; more than one is counted against the marks table
    return out


def only_a_name(label: str) -> bool:
    """The label is the name of a known certificate and nothing else: 'ISO/IEC 27001:2022', not 'ISO 9001 certificate for the Pune office'."""
    rest = _CERT_TOKEN.sub(" ", label)
    return bool(_CERT_TOKEN.search(label)) and not re.sub(r"\b(?:a|an|the|only|valid|having|holding|bidder|is|has|certificates?|certification|certified|appraisal|level|lev|leve|or|above|up|higher|IEC|ISO|BIS|IS|CMMI?|\d)\b|[\W_]+", "", rest, flags=re.I)


def cert_requirement(label: str) -> str:
    m = _CMM.search(label)
    if m:
        return f"The bidder should have a valid CMMI Level {m.group(1)} or above appraisal."
    lab = re.sub(r"^\s*(?:only|valid|having|holding|bidder\s+(?:is|having|has))\s+", "", label, flags=re.I).strip(" .")
    if len(lab.split()) > 9 or re.search(r"\b(?:should|must|shall)\b", lab, re.I):
        return lab
    return f"The bidder should have a valid {lab}" + ("." if re.search(r"certifi|empanel|accredit", lab, re.I) else " certificate.")


def held_back(v: dict[str, Any]) -> str | None:
    """PQ's reason when it holds an answer back: the papers for what was asked are named, but a condition was not checked (or no model could check it), so the row is Unable to Verify.
    That is not 'not shown': the marks stay possible, never proven and never gone. None when nothing was found, or when the answer is not held back."""
    if v.get("verdict") != I.UTV:
        return None
    parts = v.get("parts") or []
    found = any(p.get("verdict") in (I.MEETS, I.PARTIAL) and p.get("evidence_ids") for p in parts)
    held = [p for p in parts if p.get("unchecked_condition") is not None or p.get("asked_of") or p.get("blocks")]
    if not found or not (held or v.get("not_checked")):
        return None
    said = next((str(p["explanation"]) for p in held if p.get("explanation")), "") or "not checked: " + "; ".join(map(str, v.get("not_checked") or []))
    return f"PQ holds this back: {' '.join(said.split())[:260]}"


def cert_unit(ctx: Ctx, item: dict[str, Any], label: str, n: int, marks: float | None = None) -> dict[str, Any]:
    """One certificate through PQ's certificate check; 'A or B' names alternatives, the best of them counts."""
    whole = _CERT_TOKEN.findall(label) and [m.group(0) for m in _CERT_TOKEN.finditer(label)]
    options = whole if whole and len(whole) > 1 and re.search(r"\bor\b|/", label, re.I) else [label]
    best = None
    for k, opt in enumerate(options):
        v = ask_pq(ctx, item, cert_requirement(opt), "certification", part=f".c{n}{'abcdefgh'[k] if len(options) > 1 else ''}",
                   proof="", ours=only_a_name(opt))
        ids = list(dict.fromkeys(i for p in v["parts"] for i in p.get("evidence_ids") or []))
        by_id = evidence_of(v)
        ev = [by_id[i] for i in ids if i in by_id]
        open_ = open_conditions(v, ("certification",))
        held = held_back(v)
        status = PROVEN if v["verdict"] == I.MEETS and ev and not open_ else POSSIBLE if (v["verdict"] in (I.MEETS, I.PARTIAL) or held) and ev \
            else "not shown"
        why, get = ([held] if held else []) + [v["explanation"][:300]], None
        if _CMM.search(opt) and status == PROVEN:
            # DECISIONS 3: any certification body's certificate of the level counts and its issuer is named for the reader; when the
            # tender itself asks for the CMMI Institute, PARS or an appraisal report, that certificate is not enough
            issuer = [P.certificate_issuer(ctx.doc(e["pms_doc_id"], max_chars=60000)[1].get(e["page"]) or "", _CMMI_ISSUER)
                      for e in ev if e.get("pms_doc_id")]
            if not any(x["status"] == "named" for x in issuer):
                seen = next((x["quote"] for x in issuer if x.get("quote")), None)
                note = "the certificate does not name the CMMI Institute or a lead appraiser" + (f" (it names '{seen}')" if seen else "")
                if _CMMI_ASKED.search(" ".join(str(item.get(k) or "") for k in ("title", "description", "evidence_required"))):
                    status = "not shown"
                    why.append(note + ", and the tender asks for that appraisal")
                    get = "the CMMI Institute appraisal record (PARS) for the level"
                else:
                    why.append(note)
                    v["review_reasons"] = (v.get("review_reasons") or []) + [f"{opt}: {note}; the tender does not ask who issued it"]
        if status == POSSIBLE and not get:
            get = "; ".join(v.get("fixable") or open_)[:200] or f"proof that settles: {why[0][:120]}"
        if status == "not shown":
            get = get or f"{opt} certificate, if held"
        u = {"unit": opt if len(options) > 1 else label, "marks": marks, "status": status, "evidence_ids": [e["id"] for e in ev],
             "_evidence": ev, "why": why, "to_get": get, "needs_review": v.get("review_reasons") or []}
        rank = {PROVEN: 0, POSSIBLE: 1}.get(status, 2)
        if best is None or rank < best[0]:
            best = (rank, u)
        if rank == 0:
            break
    return best[1]


def certificate_family(name: str) -> str:
    """One key per certificate whatever its edition: 'ISO 9001:2008', 'ISO 9001:2015' and 'ISO/IEC 9001' are one, ISO 20000-1 is ISO 20000."""
    m = re.search(r"(?<!\d)(\d{4,5})(?!\d)", name) if re.match(r"\W*ISO", name, re.I) else None
    return m.group(1) if m else re.sub(r"\W", "", name).lower()


def held_certificates(ctx: Ctx, text: str) -> list[tuple[str, bool]]:
    """(certificate, named by the row): those the row names; when its list is open ('e.g.', 'etc.') every other ISO standard
    and the CMMI level the company holds may be offered, but only the buyer can say that they count (named False). A row that
    names none ('ISO certificates of the bidder') asks for any of them, so all count as named."""
    named = [" ".join(m.group(0).split()) for m in _CERT_TOKEN.finditer(text)]
    slash = re.search(r"ISO\s*(\d{4,5})((?:\s*(?:/|,|and|&)\s*\d{4,5})+)", text)  # 'ISO 9001 / 20000 / 27001'
    if slash:
        named += [f"ISO {n}" for n in re.findall(r"\d{4,5}", slash.group(2))]
    key = lambda s: certificate_family(s)  # noqa: E731 - 'ISO 9001' and 'ISO 9001:2015' are one certificate
    out = {key(n): (n, True) for n in named}
    if not named or re.search(r"\be\.?g\b|\betc\b|such\s+as|any\s+other|or\s+similar|\bor\s+equivalent", text, re.I):
        for h in C._held_iso(ctx, None):
            fam = str(h["family"])
            out.setdefault(certificate_family(f"ISO {fam}"), (f"ISO {fam}", not named))
        if not any("cmm" in k for k in out) and ctx.company_docs_of("CMMI"):
            out["cmmi"] = ("CMMI Level 1", not named)
    return list(out.values())


# ---------------------------------------------------------------- turnover


def turnover_years(ctx: Ctx, text: str) -> dict[str, Any]:
    """The financial years a row asks about, by PQ's one reader of periods (qualify/periods.py)."""
    return C.fy_period(ctx, text)


def period_words(text: str) -> list[str]:
    """The words by which a text names its period and its reference date, as the reader of periods takes them: what a check that used the reader has looked at."""
    plain = R.plain(text)
    m, as_on = R.relative_match(plain), R.as_on_date(text)[1]
    named = [plain[a:b] for _, a, b, _ in R.fy_mentions(plain)]
    return [x for x in (m.group(0) if m else None, as_on, *named) if x]


def period_asked(ctx: Ctx, text: str, thing: str) -> tuple[str, int | None]:
    """(' in FY 2022-23, 2023-24, 2024-25' or ' as on 31.03.2025' or '', number of years) for the clause of the row that speaks of ``thing``: the question carries the very years the reader found."""
    clause = A.clause(text, thing)
    per = C.fy_period(ctx, clause, None)
    as_on = R.as_on_date(clause)[1]
    if per.get("fys"):
        return f" in {'each of ' if per.get('each') else ''}FY {', '.join(per['fys'])}", len(per["fys"])
    return (f" {as_on}" if as_on else ""), per.get("n")


# 'Alpha Software Technologies Pvt. Ltd.': a company's name says nothing about what its turnover comes from
_COMPANY_NAME = re.compile(r"\b(?:M/s\.?\s*)?(?:[A-Z][\w&.'-]*\s+){1,7}?(?:\(\s*(?:India|I)\s*\)\s*)?(?:Pvt\b\.?\s*|Private\s+)?(?:Ltd\b\.?|Limited\b|LLP\b|PVT\b\.?\s*LTD\b\.?|LIMITED\b)")


def states_the_segment(page: str, words: list[str], company: str = "") -> bool:
    """The certificate itself says that the turnover is FROM this line of business: 'turnover from software development'. The words in the company's name do not say it."""
    text = " ".join((page or "").split())
    if company:
        text = re.sub(re.escape(" ".join(company.split())), " ", text, flags=re.I)
    text = _COMPANY_NAME.sub(" ", text)
    for m in re.finditer(r"\b(?:turnover|revenue|receipts|sales)\b[^.;]{0,80}?\b(?:from|of|in\s+respect\s+of|on\s+account\s+of|towards|arising\s+out\s+of|derived\s+from)\b([^.;]{0,140})", text, re.I):
        found = [w for w in words if re.search(rf"\b{re.escape(w)}", m.group(1), re.I)]
        if 2 * len(found) >= len(words):
            return True
    return False


def turnover(ctx: Ctx, item: dict[str, Any], scheme: dict[str, Any], text: str) -> dict[str, Any]:
    """The turnover figure the row measures (average, cumulative, or the lowest year when each year must reach it)."""
    per = turnover_years(ctx, text)
    fys = per["fys"]
    how = "average" if re.search(r"\b(?:average|avg)\b", text, re.I) else \
        "cumulative" if re.search(r"\bcumulative|\baggregate|\btotal\s+(?:turnover|of)|\bsum\b|combined", text, re.I) else "lowest"
    los = [b["lo"] for b in scheme.get("bands") or [] if b.get("lo")] + ([scheme["target"]] if scheme.get("target") else [])
    ask = (min(los) if los else 1e7) / (len(fys) if how == "cumulative" and fys else 1)
    segment = C.turnover_segment(text) or next((m.group(1).strip() for m in [re.search(
        r"turnover\s*\(?\s*from\s+([A-Za-z/&, ]{3,90}?)\s*(?:\)|of\s+the\s+company|during|in\s+the|for\s+the|since|$)", text, re.I)] if m), None)
    req = (f"{'Average annual' if how == 'average' else 'Annual'} turnover of not less than Rs. {ask / 1e7:.4g} Crore"
           + f" during FY {', '.join(fys)}.")
    out = {"fys": fys, "period_how": per.get("problem") or per.get("how"), "how": how, "segment": segment, "values": {},
           "missing": list(fys), "measure": None, "open": [], "_evidence": []}
    if not fys:
        out["open"].append(f"the financial years could not be set: {out['period_how']}")
        return out
    v = ask_pq(ctx, item, req, "turnover", part=".t", ours=True)
    by_id = evidence_of(v)
    main = next((p for p in v["parts"] if p.get("check_type") == "turnover"), None)
    if held := held_back(v):
        out["open"].append(held)
    for i in (main or {}).get("evidence_ids") or []:
        val = (by_id.get(i) or {}).get("values") or {}
        if val.get("fy") in fys and val.get("amount_inr") is not None and val["fy"] not in out["values"]:
            out["values"][val["fy"]] = float(val["amount_inr"])
            out["_evidence"].append(by_id[i])
    out["missing"] = [fy for fy in fys if fy not in out["values"]]
    if not out["missing"]:
        nums = [out["values"][fy] for fy in fys]
        out["measure"] = sum(nums) / len(nums) if how == "average" else sum(nums) if how == "cumulative" else min(nums)
    if segment:
        words = [w for w in re.findall(r"[A-Za-z]{3,}", segment) if w.lower() not in (
            "from", "business", "services", "sector", "related", "and", "the", "work", "works", "projects")]
        pages = [(ctx.doc(e["pms_doc_id"], max_chars=60000)[1].get(e["page"]) or "") for e in out["_evidence"]]
        if not words or not pages or not all(states_the_segment(p, words, str(ctx.identity.get("legal_name") or "")) for p in pages):
            out["open"].append(f"the certificates give total turnover; turnover from {segment} is not separated")
    if re.search(r"net[\s-]*worth", text, re.I):  # 'turnover ... with positive net worth': a condition of its own
        nw = ask_pq(ctx, item, f"The bidder should have a positive net worth in each of FY {', '.join(fys)}.", "net_worth",
                    part=".n", ours=True)
        nw_ids = evidence_of(nw)
        out["_evidence"] += [nw_ids[i] for p in nw["parts"] for i in p.get("evidence_ids") or [] if i in nw_ids]
        out["net_worth"] = nw["verdict"]
        if nw["verdict"] != I.MEETS:
            out["open"].append(f"positive net worth: {nw['verdict']} ({nw['explanation'][:160]})")
    return out


# ---------------------------------------------------------------- years the firm has worked

_GENERIC_YEARS = set("presence bidder firm company agency tenderer years year operation operations existence incorporation "
                     "incorporated standing experience since completed minimum least with have having should must shall been "
                     "working work works business relevant supporting document documents attached number total thereafter "
                     "every additional subject overall maximum domain operating field not less than from date the and for "
                     "established establishment age old proof".split())


_DELIVERED = re.compile(r"\b(?:projects?|assignments?|contracts?|orders?|clients?|customers?|similar\s+(?:works?|services?|nature)|works?\s+(?:executed|completed)|executed|"
                        r"completed|delivered|deliver(?:y|ing)|implement\w*|install\w*|integrat\w+|migrat\w+|maintain\w*)\b", re.I)


def asks_time_in_field(text: str) -> bool:
    """DECISIONS 8: 'experience of the company in the software development domain (1 mark per year)' asks HOW LONG the firm has been in the field;
    'years of completed similar works' asks for years of work delivered to clients. The row's own words decide."""
    return not _DELIVERED.search(re.sub(r"completed\s+years?", " ", text, flags=re.I))


_SOFTWARE_FIELD = re.compile(r"software|application|\bERP\b|\bIT\b|information\s+technology|programming|e-?governance|computer", re.I)


# a field that any software of the company's own shows (DECISIONS 8); anything beyond these words names a kind of software
_ANY_SOFTWARE = set("software softwares development developing developer developers developed design designing application applications app apps it ites information technology technologies programming computer computers computerisation "
                    "computerization solution solutions system systems service services product products domain field industry sector business company firm and or of in the for related customisation customization implementation "
                    "implementing maintenance support experience work works area line engineering enabled".split())
_WRITTEN_OUT = {"erp": r"\bERP\b|enterprise\s+resource\s+planning", "cbs": r"\bCBS\b|core\s+banking", "gis": r"\bGIS\b|geographic", "his": r"\bHIS\b|hospital\s+information", "hmis": r"\bHMIS\b|hospital\s+(?:management|information)",
                "e-governance": r"e-?\s?governance", "egovernance": r"e-?\s?governance"}


def _field_word_there(word: str, text: str) -> bool:
    return bool(re.search(_WRITTEN_OUT.get(word.lower(), r"\b" + re.escape(re.sub(r"(?:ies|es|s|y)$", "", word)) ), text, re.I))


def registered_since(ctx: Ctx, field: str) -> dict[str, Any] | None:
    """{year, evidence}: the earliest first publication of a software work of the company in the Copyright Register, when the field asked is software.
    A dated official paper that shows the activity in that year; the register gives a year only, so the year counts from its end."""
    if not _SOFTWARE_FIELD.search(field or ""):
        return None
    special = [w for w in re.findall(r"[A-Za-z][A-Za-z-]+", field) if w.lower() not in _ANY_SOFTWARE]  # 'GIS software', 'e-governance': the registered work must be of that kind
    best = None
    for d in ctx.company_docs():
        if not re.search(r"copyright", f"{d.get('document_type')} {d.get('file_name')}", re.I):
            continue
        meta, pages = ctx.doc(d["id"])
        for n, text in sorted(pages.items()):
            if not re.search(r"software\s+work", text, re.I) or special and not all(_field_word_there(w, text) for w in special):
                continue
            line = re.search(r"year\s+and\s+country\s+of\s+first(?:(?!\n\W*1[01]\W).){0,400}?\b((?:19|20)\d{2})\s+IN[DI]\w*", text, re.I | re.S)
            clear = bool(line) and "publication" in line.group(0).lower()  # of two extracts of one year, the one whose line can be read
            if line and (best is None or (int(line.group(1)), not clear) < (best["year"], not best["clear"])):
                at = line.start(1)
                best = {"year": int(line.group(1)), "clear": clear, "evidence": {
                    "id": f"register/{d['id']}/{n}", "pms_doc_id": d["id"], "file_name": d.get("file_name") or meta.get("file_name"),
                    "document_type": d.get("document_type") or meta.get("document_type"), "page": n, "quote": text[at:line.end()].strip(), "extracted_by": "pattern",
                    "fact": f"software work first published in {line.group(1)} (Copyright Register)", "supports_part": "years in the field"}}
    return best


def field_of_work(text: str) -> str | None:
    """The kind of work whose years are asked ('software development'), None when only the firm's age is asked."""
    if whole_row.asks_company_age_only(text):
        return None
    t = re.sub(r"\([^)]*years?[^)]*\)", " ", text, flags=re.I)
    words = [w for w in re.findall(r"[A-Za-z]{2,}", t) if w.lower() not in _GENERIC_YEARS]
    if not [w for w in words if len(w) > 2 or w.isupper()]:
        return None
    similar = re.search(r"\bsimilar\s+(?:nature\s+of\s+)?(?:works?|projects?|assignments?|services?|jobs?)\b(?:\s+(?:in|for)\s+[A-Za-z ]{2,40}?(?=\s*(?:[.,;:]|$)))?", t, re.I)
    if similar:  # work like this tender's: the words after 'in' are its place, not its kind
        return " ".join(similar.group(0).split())
    places = {x.lower() for x in P.STATES} | {"india", "abroad", "the country"}
    best = ""
    for m in re.finditer(r"\b(?:in|of)\s+(?:the\s+)?(?:(?:field|area)\s+of\s+)?(?=([A-Za-z /&-]{2,80}?)\s*(?:\b(?:domain|business|field|"
                         r"sector|for|in|during)\b|[.,;]|$))", t):
        phrase = " ".join(m.group(1).split())
        if phrase and phrase.lower() not in places and not any(w.lower() in _GENERIC_YEARS - {"and", "the", "of"} for w in re.findall(r"[A-Za-z]+", phrase)):
            best = phrase  # the last phrase that names a kind of work and nothing else
    return best or " ".join(t.split())[:120]


# ---------------------------------------------------------------- ownership

_NO_PRODUCT = set("the a an of be is being should must shall bidder oem original equipment manufacturer software developer owner "
                  "owners ipr copyright intellectual property rights right source code own owns product products solution solutions "
                  "system application proposed offered quoted said ready made readymade proven fully web based cloud native that "
                  "which complies comply compliant with functional requirements requirement specified in rfp tender eoi document "
                  "this its for and or vest have has holding valid ownership certificate registration name by to as per compliance".split())


_WEB = re.compile(r"\b(?:fully\s+)?(?:web|browser|cloud)[\s-]*(?:based|native|enabled)\b", re.I)
_IN_USE = re.compile(r"\bproven\b|\bready[\s-]*made\b|\blive\b|\bin\s+use\b", re.I)
_FITS_TENDER = re.compile(r"\b(?:compl(?:y|ies|iant|iance)|meets?|conforms?)\b[^.;]{0,60}\b(?:requirements?|specifications?)\b", re.I)


def use_question(text: str, tender: dict[str, Any] | None) -> str | None:
    """'Ready-made and proven fully web based software': what an ownership paper cannot show and client papers can."""
    web, used = _WEB.search(text), _IN_USE.search(text)
    if not web and not used:
        return None
    said = [f"{' '.join(web.group(0).split())}"] if web else []
    return f"The bidder's {tender_product(tender) or 'software'} is {' and '.join(said + ['in use at clients'])}."


def names_no_product(text: str) -> bool:
    """'The bidder should be the OEM of a web-based solution that complies with the RFP': the product is the one the tender
    buys, not one the row names."""
    return not [w for w in re.findall(r"[A-Za-z]{2,}", text) if w.lower() not in _NO_PRODUCT]
