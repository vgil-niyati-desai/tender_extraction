"""Experience / similar-work criteria: retrieve VGIL's own proof of work from PMS, extract quote-verified facts with
the LLM, and let the LLM judge similarity part by part. The verdict is then computed in code (policy + proof-type
and look-back rules); the LLM never decides Does Not Meet.

Without the LLM (``--no-llm`` diagnostic mode) retrieval still runs (deterministic keywords), but no facts are
extracted and every part is Unable to Verify: similarity is not something a pattern can decide.
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

from .context import EXCLUDED_TYPES, PROOF_RANK, Ctx, EvidenceBag, part
from .policy import MEETS, PARTIAL, UTV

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
_STOP = set("the a an of and or in on for to with by from as at be is are any other its their this that shall should "
            "must have has having experience minimum during last years year five three two one bidder".split())
WINDOW_RX = re.compile(r"(?:last|past|preceding)\s+(\w+)\s+years", re.I)
NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ten": 10}
MAX_PROJECTS = 10
MAX_LOOSE_DOCS = 3
KEYWORD_ALWAYS = 6
PROJECT_PROOF = {k: v for k, v in PROOF_RANK.items() if k != "CA Certificate"}


def experience_text(crit: dict[str, Any]) -> str:
    """For a mixed criterion (entity + 'minimum 5 years of experience in X'), the experience sentence only."""
    req = crit.get("requirement") or ""
    sentences = re.split(r"(?<=[.])\s+|\.\s*(?=With\b)|(?<=\S)\s+(?=With minimum)", req)
    exp = [s for s in sentences if re.search(r"\bexperience\b", s, re.I)]
    return " ".join(exp).strip() or req


def lookback_start(text: str, bid_date: date | None) -> date | None:
    m = WINDOW_RX.search(text)
    if not m or not bid_date:
        return None
    n = int(m.group(1)) if m.group(1).isdigit() else NUM_WORDS.get(m.group(1).lower())
    if not n:
        return None
    try:
        return bid_date.replace(year=bid_date.year - n)
    except ValueError:
        return bid_date.replace(year=bid_date.year - n, day=28)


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


def _score(title: str, terms: list[str]) -> int:
    low = title.lower()
    return sum(2 if len(t) > 4 else 1 for t in terms if t.lower() in low)


def _llm_queries(ctx: Ctx, crit: dict, text: str) -> list[str]:
    got = ctx.llm.json_call(
        "queries",
        "You write short search queries (2-4 words each) to find a company's past project documents (work orders, "
        "completion certificates, contracts) that would prove a tender experience requirement. Include synonyms "
        "(e.g. website/web portal). Reply with JSON {\"queries\": [\"...\", ...]} with at most 4 queries.",
        f"Requirement: {text}", max_tokens=200, section=crit.get("id"))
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
        f"Requirement: {text}\n\nProjects (id | start | title | client | document types):\n{lines}",
        max_tokens=900, section=crit.get("id"))
    ids = {p["id"] for p in projects}
    return [(str(x.get("id")), str(x.get("why") or "")) for x in (got or {}).get("projects") or []
            if isinstance(x, dict) and x.get("id") in ids][:MAX_PROJECTS]


def retrieve(ctx: Ctx, crit: dict[str, Any], text: str) -> dict[str, Any]:
    terms = keyword_terms(crit, text)
    queries = list(terms[:5])
    if ctx.llm.enabled:
        for q in _llm_queries(ctx, crit, text):
            if q.lower() not in {x.lower() for x in queries}:
                queries.append(q)
    projects = ctx.projects()
    by_id = {p["id"]: p for p in projects}
    reasons: dict[str, list[str]] = {}

    def note(pid: str, why: str) -> None:
        reasons.setdefault(pid, []).append(why)

    for pid, why in _llm_shortlist(ctx, crit, text, projects) if ctx.llm.enabled else []:
        note(pid, f"LLM shortlist: {why}")
    loose_docs: dict[str, dict] = {}
    for q in queries:
        res = ctx.pms.get("search", q=q, limit=10)
        for r in res.get("results") or []:
            if r.get("document_type") in EXCLUDED_TYPES or r.get("category") == "Tender" or r.get("tender_id"):
                continue
            if r.get("project_id") in by_id:
                note(r["project_id"], f"search '{q}' matched {r.get('document_type')} {r.get('file_name')}")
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
    llm_first = [pid for pid in reasons if any(r.startswith("LLM") for r in reasons[pid])][:MAX_PROJECTS]
    keyword_top = [p["id"] for p, sc in scored[:KEYWORD_ALWAYS] if sc > 0]  # never crowded out by the shortlist
    rest = sorted((pid for pid in reasons if pid not in llm_first and pid not in keyword_top),
                  key=lambda pid: (-len(reasons[pid]), -_score(by_id[pid].get("title") or "", terms)))
    chosen = []
    for pid in llm_first + keyword_top + rest:
        if pid not in chosen:
            chosen.append(pid)
    chosen = chosen[:MAX_PROJECTS + KEYWORD_ALWAYS]
    return {"terms": terms, "queries": queries, "projects": [by_id[pid] for pid in chosen],
            "reasons": {pid: reasons[pid] for pid in chosen},
            "loose_docs": list(loose_docs.values())[:MAX_LOOSE_DOCS]}


def _proof_docs(ctx: Ctx, project: dict[str, Any]) -> tuple[dict, list[dict]]:
    detail = ctx.pms.get("project", id=project["id"])
    docs = [d for d in detail.get("documents") or [] if d.get("document_type") not in EXCLUDED_TYPES]
    docs.sort(key=lambda d: (PROOF_RANK.get(d.get("document_type"), 5), str(d.get("document_date") or "")))
    picked, kinds = [], set()
    for d in docs:  # the strongest proof, plus one award-type document for scope and dates
        k = "completion" if PROOF_RANK.get(d.get("document_type"), 5) <= 1 else "award"
        if k not in kinds:
            kinds.add(k)
            picked.append(d)
    return detail, picked[:2]


EXTRACT_SYSTEM = (
    "You read pages of one of the bidder's own past-work documents (work order, LoI, contract, completion "
    "certificate, client testimonial) and extract facts that are relevant to a tender requirement. Every fact must "
    "carry a short VERBATIM quote copied exactly from the page text (10-40 words, no paraphrase, no ellipsis) and "
    "its page number. Report what the document shows: the client, the work (e.g. website / web portal / ERP), "
    "dates, completion or go-live, scale (pages, users), technologies or compliance (CMS, migration, WCAG, GIGW, "
    "SEO, security, SSO, payment gateway, ERP integration). Do not infer what the page does not say. Reply with JSON "
    '{"relevant": true|false, "facts": [{"fact": "<one sentence>", "quote": "<verbatim>", "page": <n>, '
    '"aspect": "<which part of the requirement it bears on>"}]} with at most 6 facts.')


def _extract(ctx: Ctx, crit: dict, text: str, doc: dict, project: dict | None, bag: EvidenceBag) -> list[str]:
    meta, pages = ctx.doc(doc["id"], pages="1-4", max_chars=7000)
    if not pages:
        return []
    meta.setdefault("project_title", (project or {}).get("title"))
    meta.setdefault("client_name", (project or {}).get("client"))
    body = "\n\n".join(f"=== Page {n} ===\n{t}" for n, t in sorted(pages.items()))[:24000]
    got = ctx.llm.json_call(
        "extract", EXTRACT_SYSTEM,
        f"Tender requirement: {text}\n\nDocument: {meta.get('file_name')} ({meta.get('document_type')}, dated "
        f"{meta.get('document_date')}, client {meta.get('client_name')}, project {meta.get('project_title')})\n\n{body}",
        max_tokens=1500, section=crit.get("id"))
    ids = []
    for f in (got or {}).get("facts") or []:
        if not isinstance(f, dict) or not f.get("quote"):
            continue
        page = f.get("page") if isinstance(f.get("page"), int) else None
        eid = bag.add_quote(meta, pages, str(f["quote"]), page=page, extracted_by="llm", fact=str(f.get("fact") or ""),
                            supports=str(f.get("aspect") or ""),
                            values={"project_start": (project or {}).get("start_date"),
                                    "project_id": (project or {}).get("id")})
        if eid:
            ids.append(eid)
    return ids


JUDGE_SYSTEM = (
    "You are a strict tender evaluator. The requirement describes a kind of past work. First list the attributes the "
    "requirement actually states (never add an attribute it does not state, and never one that is 'not specified'): "
    "type of work, type of client, scale, named features, systems or standards, look-back period. Mark an attribute "
    "core=true when it defines the experience asked for (the type of work; the type of client if named; the named "
    "systems, standards or minimum scale that are the point of the criterion) and core=false for secondary details. "
    "Do not list a years-of-experience figure or the proof format (code checks those from dates and document types). "
    "Then group the verified evidence by project and, for EACH project, give the numbers of the attributes its quotes "
    "clearly show ('shows') and do not show ('missing'). Judge only from the quotes; never assume what is not quoted "
    "(a web portal LoI does not show CMS, WCAG, integrations or page counts unless quoted). Give 'kind': 'same' if "
    "the project is the same type of work as required (e.g. a website/web portal for a website requirement), "
    "'different' if it is another kind of work (ERP, auction system, banking software, mobile app, hosting only) even "
    "if web-based. Keep reasons under 35 words. Reply with JSON {\"attributes\": [{\"n\": 1, \"text\": \"...\", "
    "\"core\": true}], \"projects\": [{\"project\": \"<title or client>\", \"evidence_ids\": [\"...\"], \"kind\": "
    "\"same|different\", \"shows\": [1], \"missing\": [2], \"reason\": \"...\"}], \"summary\": \"<2 sentences>\", "
    "\"gaps\": [\"...\"], \"fixable\": [\"<document that would close a gap>\"]}")


def _judge(ctx: Ctx, crit: dict, text: str, bag: EvidenceBag, ids: list[str], window: date | None,
           proof: str | None) -> dict | None:
    items = [e for e in bag.items if e["id"] in ids]
    items.sort(key=lambda e: (str(e.get("project_title") or e.get("file_name")), e["id"]))
    listing = "\n".join(
        f"[{e['id']}] project: {e.get('project_title')} | client: {e.get('client')} | {e.get('document_type')} "
        f"{e.get('file_name')} dated {e.get('document_date')} p.{e.get('page')}\n    fact: {e.get('fact')}\n"
        f"    quote: \"{e['quote'][:350]}\"" for e in items)
    return ctx.llm.json_call(
        "judge", JUDGE_SYSTEM,
        f"Requirement: {text}\nProof the tender asks for: {proof or 'not stated'}\nBid date: {ctx.bid_date}\n"
        f"Look-back period starts: {window or 'not stated'}\n\nVerified evidence:\n{listing}",
        model=ctx.llm.judge_model, max_tokens=3000, section=crit.get("id"))


_FILLER = re.compile(r"not (?:specified|stated|mentioned)|\(any\)|^\W*(?:n/?a|none|any)\W*$", re.I)
# years of experience and the proof format are checked in code (dates, document types), never per project
_CODE_CHECKED = re.compile(r"\byears?\b[^.]{0,30}\bexperience\b|\bexperience\b[^.]{0,30}\byears?\b|"
                           r"^\W*(?:\d+\W+)?(?:required\s+)?proof\b|completion certificates?\b|work orders?\b", re.I)


def parse_attributes(raw: Any) -> list[dict[str, Any]]:
    """[{n, text, core}] from the judge; drops filler attributes ('Client type: not specified')."""
    out = []
    for i, a in enumerate(raw or [], 1):
        if isinstance(a, dict):
            n, text, core = a.get("n", i), str(a.get("text") or ""), bool(a.get("core"))
        else:
            text = str(a)
            m = re.match(r"\s*(\d+)[.)]\s*", text)
            n, core = (int(m.group(1)) if m else i), False
        try:
            n = int(n)
        except (TypeError, ValueError):
            n = i
        if text.strip() and not _FILLER.search(text) and not _CODE_CHECKED.search(text):
            out.append({"n": n, "text": text.strip(), "core": core})
    return out


_PROOF_COMPLETION = re.compile(r"completion|client certificate|testimonial", re.I)
_YEARS = re.compile(r"(\d+|one|two|three|four|five|six|seven|ten)\s+years?\s+(?:of\s+)?experience", re.I)


def assess(crit: dict, text: str, verdict: dict, bag: EvidenceBag, window: date | None, bid_date: date | None,
           proof: str | None) -> dict[str, Any]:
    """Turn the judge's per-project, per-attribute reading into one part, in code. Project status: every attribute
    shown -> match; every core attribute shown -> close; otherwise, a different kind of work, or no verified
    citation -> related (does not count). Experience years use the PMS project start date or the document date.
    Verdict: any match -> Meets; any close -> Partially Meets; else Unable to Verify (closest work named). The
    proof-type, look-back and years-of-experience rules may lower a match to close (decided_by rule+llm)."""
    by_id = {e["id"]: e for e in bag.items}
    needs_completion = bool(_PROOF_COMPLETION.search(proof or "") and not re.search(r"work orders?|LOI", proof or "", re.I))
    assessed, notes, rule_applied = [], [], False
    attrs = parse_attributes(verdict.get("attributes"))
    valid = {a["n"] for a in attrs}
    core = {a["n"] for a in attrs if a["core"]} or ({min(valid)} if valid else set())
    for jp in verdict.get("projects") or []:
        if not isinstance(jp, dict):
            continue
        ids = [i for i in jp.get("evidence_ids") or [] if i in by_id]
        shows = sorted({int(x) for x in jp.get("shows") or [] if str(x).strip().isdigit()} & valid)
        missing = sorted(valid - set(shows))
        # status computed in code from the judge's per-attribute reading: every attribute shown -> match; every
        # core attribute shown -> close; otherwise, another kind of work, or nothing verified cited -> related
        if not ids or str(jp.get("kind") or "").lower() != "same" or not valid:
            status = "related"
        elif not missing:
            status = "match"
        elif core <= set(shows):
            status = "close"
        else:
            status = "related"
        total = len(valid)
        why = [f"shows {len(shows)}/{total} attributes" + (f", core {sorted(core & set(shows))} of {sorted(core)}"
                                                            if core - set(shows) else "")]
        if status == "match" and needs_completion and not any(
                PROOF_RANK.get(by_id[i].get("document_type"), 5) <= 1 for i in ids):
            status, rule_applied = "close", True
            why.append("tender asks for completion/client certificates; only award documents cited")
        if status == "match" and window:
            dates = [str(by_id[i].get("document_date") or "") for i in ids]
            if dates and all(d and d < window.isoformat() for d in dates):
                status, rule_applied = "close", True
                why.append(f"all its documents are dated before the look-back start {window.isoformat()}")
        dates = sorted({str(d)[:10] for i in ids for d in (by_id[i].get("document_date"),
                                                           (by_id[i].get("values") or {}).get("project_start")) if d})
        assessed.append({"project": str(jp.get("project") or ""), "status": status, "kind": jp.get("kind"),
                         "evidence_ids": ids, "shows": shows, "missing": missing,
                         "reason": (str(jp.get("reason") or "") + " [" + "; ".join(why) + "]").strip(),
                         "earliest_date": dates[0] if dates else None})
    matches = [a for a in assessed if a["status"] == "match"]
    closes = [a for a in assessed if a["status"] == "close"]
    years = _YEARS.search(text)
    if years and bid_date and (matches or closes):
        n = int(years.group(1)) if years.group(1).isdigit() else NUM_WORDS[years.group(1).lower()]
        def span(group):
            firsts = [a["earliest_date"] for a in group if a["earliest_date"]]
            return (bid_date - date.fromisoformat(min(firsts)[:10])).days / 365.25 if firsts else 0.0
        span_match, span_all = span(matches), span(matches + closes)
        if matches and span_match < n:
            rule_applied = True
            notes.append(f"completed matching work spans {span_match:.1f} years before the bid date (< {n})")
            closes, matches = closes + matches, []
        if not matches and span_all >= n:
            notes.append(f"matching or close work from {span_all:.1f} years before the bid date (>= {n} years)")
        elif not matches:
            notes.append(f"matching or close work spans only {span_all:.1f} years (< {n})")
    if matches:
        v = MEETS
        used = matches + closes
        expl = "matching work: " + "; ".join(f"{a['project']} ({a['reason']})" for a in matches)
    elif closes:
        v = PARTIAL
        used = closes
        expl = "close but with caveats: " + "; ".join(f"{a['project']} ({a['reason']})" for a in closes)
    else:
        v = UTV
        used = []
        related = [a for a in assessed if a["status"] == "related"]
        expl = "no matching past work found in PMS" + (
            "; closest (does not count): " + "; ".join(f"{a['project']} ({a['reason']})" for a in related[:4])
            if related else "")
    ids = [i for a in used for i in a["evidence_ids"]]
    return {"verdict": v, "explanation": expl, "evidence_ids": list(dict.fromkeys(ids)), "assessments": assessed,
            "notes": notes + [f"judge summary: {verdict.get('summary')}"],
            "decided_by": "rule+llm" if rule_applied else "llm",
            "gaps": [str(g) for g in verdict.get("gaps") or []][:6],
            "fixable": [str(f) for f in verdict.get("fixable") or []][:6]}


def check_experience(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag, check_type: str) -> tuple[list[dict], dict]:
    text = experience_text(crit)
    window = lookback_start(text, ctx.bid_date)
    with ctx.stage("retrieve"):
        found = retrieve(ctx, crit, text)
        targets: list[tuple[dict, dict | None]] = []
        for p in found["projects"]:
            _, docs = _proof_docs(ctx, p)
            targets += [(d, p) for d in docs]
        targets += [(d, None) for d in found["loose_docs"]]
    candidates = [{"project_id": (p or {}).get("id"), "project": (p or {}).get("title"), "client": (p or {}).get("client"),
                   "pms_doc_id": d["id"], "file_name": d.get("file_name"), "document_type": d.get("document_type"),
                   "document_date": d.get("document_date"),
                   "why": found["reasons"].get((p or {}).get("id"), [d.get("why")])} for d, p in targets]
    info = {"queries": found["queries"], "candidates": candidates}
    if not ctx.llm.enabled:
        return [part(text, check_type, UTV, f"{len(candidates)} candidate documents retrieved; similarity needs the "
                     "LLM judge, which is off in the rules-only diagnostic mode", decided_by="none",
                     gaps=["similarity not judged (rules-only mode)"])], info
    with ctx.stage("extract"):
        for d, p in targets:  # read every candidate's pages first (PMS is sequential, rate-limited)
            ctx.doc(d["id"], pages="1-4", max_chars=7000)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda t: _extract(ctx, crit, text, t[0], t[1], bag), targets))
    ids = [i for r in results for i in r]
    proof = None if "legal_entity" in (crit.get("check_types") or []) else crit.get("evidence_required")
    with ctx.stage("judge"):
        verdict = _judge(ctx, crit, text, bag, ids, window, proof) if ids else None
    if ids and not verdict:
        return [part(text, check_type, UTV, "the LLM judge did not answer; evidence was found but not judged",
                     ids, decided_by="none", gaps=["judgement failed"])], info
    if not verdict:
        return [part(text, check_type, UTV, "no verified evidence for this experience found in PMS",
                     decided_by="none", gaps=["no matching past work found in PMS"],
                     fixable=["if such work exists, add its work order and completion certificate to PMS"])], info
    res = assess(crit, text, verdict, bag, window, ctx.bid_date, proof)
    p = part(text, check_type, res["verdict"], res["explanation"], res["evidence_ids"], decided_by=res["decided_by"],
             gaps=res["gaps"], fixable=res["fixable"], notes=res["notes"])
    p["assessments"] = res["assessments"]
    p["attributes"] = parse_attributes(verdict.get("attributes"))[:10]
    return [p], info
