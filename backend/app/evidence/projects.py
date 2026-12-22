"""Past-project conditions: retrieval for completeness, the whole proof set per project, strict per-condition
judging against quotes, and a refutation pass.

Retrieval (every source only ADDS candidates; each candidate keeps its reasons; what was left out is logged):
  1. structured fields of every PMS project record (title, client, scope summary, domains, tags) scored against the
     criterion's own words and close synonyms; the PQ deterministic candidate set (client type, record value,
     window) is added;
  2. PMS full-text search with the criterion's own words (each project-level condition's tender words and its key
     phrases);
  3. an LLM screen over the compact list of ALL project records (title, client, value, status), asked to include
     borderline ones.
Embeddings were not used: the app key is not allowed the embedding model.

Per candidate project the whole proof set is read: award (LoI / work order / contract / agreement / PO), completion
(completion certificate / client certificate / go-live), and later extensions or addenda.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

from ..qualify import experience as QX
from ..qualify.context import EXCLUDED_TYPES, PROOF_RANK, Ctx, EvidenceBag
from ..qualify.quotes import verify_quote
from .company import apply_objections
from .ledger import norm

MAX_JUDGED = 8           # projects whose proof sets are judged per criterion
MAX_DOCS_PER_PROJECT = 5
PAGES_PER_DOC = "1-4"
CHARS_PER_DOC = 7000
CHARS_PER_PROJECT = 26000
AWARD = {"LOI", "Work Order", "Purchase Order", "Contract", "Agreement", "Acceptance of Tender-cum-Order",
         "Acceptance of Quotation-cum-Order"}
DONE = {"Completion Certificate", "Client Testimonial", "Go-live Certificate"}
LATER = {"Addendum", "Extension", "Amendment"}
AMOUNT_KINDS = ("contract_value", "contract_value_with_tax", "tax", "bank_guarantee", "om_or_recurring_charge",
                "turnover", "component_or_rate", "other")

_STOP = set(QX._STOP) | set("such similar nature work works project projects system systems including like any "
                            "existing value worth not less than lakhs lakh crore crores rs inr each".split())


def _words(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z][a-z0-9\-]{2,}", (s or "").lower()) if w not in _STOP]


def search_queries(conds: list[dict[str, Any]], crit: dict[str, Any]) -> list[str]:
    """The criterion's own words: each project condition's tender words, plus 2-3 word phrases of the subject."""
    out: list[str] = []
    for c in conds:
        if c["kind"] in ("subject", "scope", "client_type", "years_experience"):
            w = _words(c["tender_words"])
            if w:
                out.append(" ".join(w[:6]))
            for i in range(0, max(0, len(w) - 1), 2):
                out.append(" ".join(w[i:i + 2]))
    for k in crit.get("search_keywords") or []:
        if isinstance(k, str) and not re.search(r"\d", k):
            out.append(k)
    seen, uniq = set(), []
    for q in out:
        if q.lower() not in seen and len(q) > 3:
            seen.add(q.lower())
            uniq.append(q)
    return uniq[:8]


SCREEN_SYSTEM = (
    "You screen a company's past projects for a tender requirement. From the numbered list, return the ids of EVERY "
    "project whose work could possibly satisfy the requirement's kind of work, including borderline and differently "
    "named ones (e.g. a welfare board's registration-and-benefits system IS a workflow-based government application; "
    "an ERP IS software development). Exclude only clearly unrelated work. Reply JSON {\"ids\": [\"P3\", ...]}.")


def _screen(ctx: Ctx, cid: str, text: str, projects: list[dict], full: str = "") -> list[tuple[str, str]]:
    out = []
    for start in range(0, len(projects), 70):
        chunk = projects[start:start + 70]
        lines = [f"P{start + i + 1}: {p.get('title')} | client: {p.get('client')} | value: {p.get('contract_value')} "
                 f"| {p.get('status')}" for i, p in enumerate(chunk)]
        got = ctx.llm.json_call("screen", SCREEN_SYSTEM, f"{QX._tender_context(ctx, full or text)}Requirement: {text}\n\nProjects:\n" + "\n".join(lines),
                                max_tokens=800, section=cid)
        for x in (got or {}).get("ids") or []:
            m = re.fullmatch(r"P?(\d+)", str(x).strip())
            if m and start < int(m.group(1)) <= start + len(chunk):
                out.append((projects[int(m.group(1)) - 1]["id"], "LLM screen of all project records"))
    return out


def retrieve(ctx: Ctx, crit: dict[str, Any], text: str, conds: list[dict[str, Any]], window: date | None) -> dict:
    projects = ctx.projects()
    by_id = {p["id"]: p for p in projects}
    reasons: dict[str, list[str]] = {}
    score: dict[str, float] = {}

    def note(pid: str, why: str, s: float) -> None:
        if pid in by_id:
            reasons.setdefault(pid, []).append(why)
            score[pid] = score.get(pid, 0.0) + s

    subject = " ".join(c["tender_words"] for c in conds if c["kind"] in ("subject", "scope", "years_experience")) or text
    terms = QX.keyword_terms(crit, subject)
    words = set(_words(subject)) | {t.lower() for t in terms}
    for p in projects:  # 1. structured fields against the criterion's own words and synonyms
        card = norm(" ".join(str(p.get(k) or "") for k in ("title", "client", "scope_summary", "domains", "tags")))
        hit = sorted(w for w in words if w in card)
        if hit:
            note(p["id"], f"record words: {', '.join(hit[:6])}", len(hit))
    for pid, why in QX.structured_candidates(text, projects, window=window, terms=terms):
        note(pid, "structured: " + "; ".join(why), 1.5)
    queries = search_queries(conds, crit)
    search_log = []
    for q in queries:  # 2. full-text search with the criterion's own words
        try:
            res = ctx.pms.get("search", q=q, limit=15)
        except Exception as error:  # noqa: BLE001 - a failed search is logged, never a verdict
            search_log.append({"q": q, "error": str(error)[:120]})
            continue
        hits = 0
        for r in res.get("results") or []:
            if r.get("document_type") in EXCLUDED_TYPES or r.get("category") == "Tender" or r.get("tender_id"):
                continue
            if r.get("project_id") in by_id:
                hits += 1
                note(r["project_id"], f"search '{q}': {r.get('document_type')} {r.get('file_name')}", 1.0)
        search_log.append({"q": q, "project_hits": hits})
    if ctx.llm.enabled:  # 3. LLM screen over every project record
        for pid, why in _screen(ctx, crit["id"], subject, projects, text):
            note(pid, why, 2.0)
    ranked = sorted(reasons, key=lambda pid: (-score[pid], -len(reasons[pid]), pid))
    chosen = ranked[:MAX_JUDGED]
    left = [{"project_id": pid, "title": by_id[pid].get("title"), "score": round(score[pid], 1),
             "reasons": reasons[pid][:3], "why_left_out": f"ranked below the top {MAX_JUDGED}"}
            for pid in ranked[MAX_JUDGED:]]
    return {"queries": queries, "search": search_log, "terms": terms,
            "candidates": [{"project_id": pid, "title": by_id[pid].get("title"), "client": by_id[pid].get("client"),
                            "score": round(score[pid], 1), "reasons": reasons[pid]} for pid in chosen],
            "left_out": left, "projects_total": len(projects), "embeddings": "not used (model not allowed for key)"}


def proof_set(ctx: Ctx, pid: str) -> tuple[dict, list[dict]]:
    """The project's whole proof set: completion-type, award-type and later documents, strongest first."""
    detail = ctx.pms.get("project", id=pid)
    docs = [d for d in detail.get("documents") or [] if d.get("document_type") not in EXCLUDED_TYPES]
    docs.sort(key=lambda d: (PROOF_RANK.get(d.get("document_type"), 5), str(d.get("document_date") or "")))
    picked, kinds = [], {"done": 0, "award": 0, "later": 0}
    for d in docs:
        t = d.get("document_type")
        k = "done" if t in DONE else "award" if t in AWARD else "later" if t in LATER else None
        if k is None or kinds[k] >= (2 if k != "later" else 1):
            continue
        kinds[k] += 1
        picked.append(d)
    return detail, picked[:MAX_DOCS_PER_PROJECT]


JUDGE_SYSTEM = (
    "You check ONE of the bidder's past projects against tender conditions, strictly. You get the conditions and the "
    "pages of the project's own documents. For EACH condition decide, from the pages only:\n"
    "- proven: a quote, AS WRITTEN, shows this condition is met by THIS project. A quote about something adjacent "
    "is NOT proof (e.g. APIs to a bank or to weighing scales do not prove integration with existing government "
    "applications; an e-auction portal is not an institutional website; maintenance or hosting is not development).\n"
    "- close: the work is a related but different kind of system than the condition names.\n"
    "Judge the kind of work at the condition's level of generality: proof need not use the tender's exact word if the "
    "quoted text describes work that IS that kind (e.g. an online system taking applications or registrations "
    "through scrutiny and approval to a decision is a workflow-based application, whatever it is called).\n"
    "- not_proven: the pages do not show it.\n"
    "Check roles: who is the client (the issuer of the order/certificate), who integrates with what, who did the "
    "work. For amounts say what the amount IS: contract_value (the price of the work, without tax), "
    "contract_value_with_tax (a total including GST/tax), tax, bank_guarantee (performance security / BG / EMD), "
    "om_or_recurring_charge (later O&M / AMC / per-month or per-unit charges), turnover, component_or_rate, other. "
    "For completion say whether the document shows the work COMPLETED / live (completion certificate, go-live, "
    "client certificate of satisfactory completion) or only AWARDED (LoI, work order, agreement). For dates give the "
    "date as printed and its role (start, award, completion, document). For a years_experience condition, the "
    "status says whether this project IS that kind of work, and the date is the EARLIEST start or award date "
    "printed for it.\n"
    "Quotes must be copied VERBATIM from one page (8-40 words), with that page's document number and page number.\n"
    'Reply JSON {"conditions": [{"id": "C1", "status": "proven|close|not_proven", "doc": <document number>, '
    '"page": <n>, "quote": "<verbatim>", "reason": "<one line>", "amount_inr": <number or null>, "amount_kind": '
    '"<kind or null>", "completed": true|false|null, "date": "<as printed or null>", "date_role": "<role or null>"}], '
    '"client": "<client as printed>", "client_type": "govt|psu|govt_company|private|cooperative|educational|'
    'international|unknown"}')

REFUTE_SYSTEM = (
    "You are a strict reviewer trying to BREAK claims that a past project proves tender conditions. For each claim "
    "you get the condition, the quote offered as proof, and the project's pages. Find a concrete reason, quoted from "
    "the pages, why the quote does NOT prove the condition as written: the quote is about something adjacent; the "
    "roles are wrong (another party is the client, the integration is with a non-government system); the amount is "
    "tax, a bank guarantee, an O&M/recurring charge, a rate, or a total with tax; the document shows award, not "
    "completion; the date is outside the period; the issuer is not the client. The absence of the tender's exact "
    "word is NOT a reason when the quoted text describes work of that kind. If the proof stands, say so. Do not "
    "invent problems: a reason needs a verbatim quote from the pages (or 'none').\n"
    'Reply JSON {"claims": [{"id": "C1", "broken": true|false, "reason": "<one line>", "quote": "<verbatim or '
    'none>"}]}')


def _pages_block(docs: list[tuple[dict, dict[int, str]]]) -> str:
    out, size = [], 0
    for n, (meta, pages) in enumerate(docs, 1):
        head = f"##### Document {n}: {meta.get('file_name')} ({meta.get('document_type')}, dated " \
               f"{meta.get('document_date')})"
        out.append(head)
        for pg, txt in sorted(pages.items()):
            chunk = f"=== Document {n} page {pg} ===\n{txt}"
            if size + len(chunk) > CHARS_PER_PROJECT:
                out.append(f"[document {n} page {pg} and later not shown: length limit]")
                break
            out.append(chunk)
            size += len(chunk)
    return "\n".join(out)


def _cond_lines(conds: list[dict[str, Any]]) -> str:
    return "\n".join(f"{c['id']} ({c['kind']}): \"{c['tender_words']}\" - must show: {c['must_show'] or c['tender_words']}"
                     for c in conds)


def judge_project(ctx: Ctx, crit: dict[str, Any], text: str, conds: list[dict[str, Any]], pid: str,
                  bag: EvidenceBag) -> dict[str, Any]:
    detail, picked = proof_set(ctx, pid)
    docs = []
    for d in picked:
        meta, pages = ctx.doc(d["id"], pages=PAGES_PER_DOC, max_chars=CHARS_PER_DOC)
        meta = {**meta, "_id": d["id"]}
        meta.setdefault("project_title", detail.get("title"))
        meta.setdefault("client_name", (detail.get("client") or {}).get("name") if isinstance(detail.get("client"),
                                                                                              dict) else detail.get("client"))
        if pages:
            docs.append((meta, pages))
    out = {"project_id": pid, "title": detail.get("title"), "client": detail.get("client"),
           "documents_read": [{"pms_doc_id": m["_id"], "file_name": m.get("file_name"),
                               "document_type": m.get("document_type"), "pages": sorted(p)} for m, p in docs],
           "conditions": {}, "client_type": "unknown"}
    if not docs or not ctx.llm.enabled:
        for c in conds:
            out["conditions"][c["id"]] = {"status": "not_proven", "reason": "no readable proof document" if not docs
                                          else "LLM disabled", "evidence_ids": []}
        return out
    block = _pages_block(docs)
    user = (f"{QX._tender_context(ctx, text)}Tender criterion: {text}\n\nConditions:\n{_cond_lines(conds)}\n\nProject record: {detail.get('title')} "
            f"| client {detail.get('client')}\n\n{block}")
    got = ctx.llm.json_call("judge_project", JUDGE_SYSTEM, user, model=ctx.llm.judge_model, max_tokens=3000,
                            section=crit["id"]) or {}
    out["client_type"] = str(got.get("client_type") or "unknown")
    out["client_printed"] = got.get("client")
    by_c = {str(x.get("id")): x for x in got.get("conditions") or [] if isinstance(x, dict)}
    for c in conds:
        x = by_c.get(c["id"]) or {}
        st = str(x.get("status") or "not_proven")
        st = st if st in ("proven", "close", "not_proven") else "not_proven"
        res = {"status": st, "reason": str(x.get("reason") or "")[:300], "evidence_ids": [],
               "amount_inr": x.get("amount_inr"), "amount_kind": x.get("amount_kind"), "completed": x.get("completed"),
               "date": x.get("date"), "date_role": x.get("date_role")}
        if st in ("proven", "close"):
            eid = _add(docs, x, bag, c, pid)
            if eid is None:
                res.update(status="not_proven", reason="quote offered as proof was not found on the page: "
                           + res["reason"], quote_rejected=str(x.get("quote") or "")[:200])
            else:
                res["evidence_ids"] = [eid]
        out["conditions"][c["id"]] = res
    _code_checks(ctx, text, conds, out, bag)
    _refute(ctx, crit, text, conds, out, block, docs, bag)
    return out


def _add(docs, x: dict, bag: EvidenceBag, c: dict, pid: str) -> str | None:
    quote = str(x.get("quote") or "").strip()
    if len(quote) < 8:
        return None
    try:
        n = int(x.get("doc") or 0)
    except (TypeError, ValueError):
        n = 0
    order = ([docs[n - 1]] if 0 < n <= len(docs) else []) + [d for i, d in enumerate(docs) if i != n - 1]
    page = x.get("page") if isinstance(x.get("page"), int) else None
    for meta, pages in order:  # the claimed document first, then the others of the same project
        if verify_quote(quote, pages, meta.get("file_name") or "", page)["verified"]:
            return bag.add_quote(meta, pages, quote, page=page, extracted_by="llm",
                                 fact=f"{c['id']}: {str(x.get('reason') or '')[:200]}", supports=c["id"],
                                 values={"project_id": pid, "condition": c["id"]})
    return None


def _code_checks(ctx: Ctx, text: str, conds: list[dict[str, Any]], out: dict, bag: EvidenceBag) -> None:
    """What an amount is, its threshold, award versus completion, dates against the window: checked in code."""
    items = {e["id"]: e for e in bag.items}
    for c in conds:
        r = out["conditions"][c["id"]]
        if r["status"] != "proven":
            continue
        if c["kind"] == "value":
            need = QX.value_threshold(c["tender_words"]) or QX.value_threshold(text)
            kind = str(r.get("amount_kind") or "")
            quotes = [items[i]["quote"] for i in r["evidence_ids"] if i in items]
            amounts = QX.quoted_amounts(quotes)
            amt = max(amounts) if amounts else None
            if kind not in ("contract_value", "contract_value_with_tax"):
                r.update(status="not_proven", reason=f"the quoted amount is {kind or 'not labelled'}, not the "
                         f"contract value", code_check="amount kind")
            elif amt is None:
                r.update(status="not_proven", reason="no amount in the quote", code_check="amount in quote")
            elif need and amt + 1 < need:
                r.update(status="not_proven", reason=f"quoted ₹{amt / 1e7:.2f} Cr is below ₹{need / 1e7:.2f} Cr",
                         code_check="threshold")
            elif need and kind == "contract_value_with_tax":
                r.update(status="not_proven", reason=f"₹{amt / 1e7:.2f} Cr includes tax; the value without tax is not "
                         "shown to reach the minimum", code_check="tax-inclusive", possible=True)
        if c["kind"] == "completion" and r.get("completed") is False:
            r.update(status="not_proven", reason="the documents show award, not completion", code_check="completion")
        if c["kind"] == "period":
            per = QX.lookback(c["tender_words"], ctx.bid_date) or QX.lookback(text, ctx.bid_date)
            d = _date(r.get("date"))
            quotes = " ".join(items[i]["quote"] for i in r["evidence_ids"] if i in items)
            if per and per.get("start"):
                if d is None:
                    r.update(status="not_proven", reason="no readable date in the proof", code_check="window")
                elif d < per["start"]:
                    r.update(status="not_proven", reason=f"{d.isoformat()} is before the window start "
                             f"{per['start'].isoformat()}", code_check="window")
                elif _date_digits(r.get("date")) and _date_digits(r.get("date")) not in re.sub(r"\D", "", quotes):
                    r.update(status="not_proven", reason="the date is not in the quoted text", code_check="window")


def _date_digits(s: Any) -> str:
    m = re.search(r"(19|20)\d\d", str(s or ""))
    return m.group(0) if m else ""


_MON = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}


def _date(s: Any) -> date | None:
    """A date as printed: 21.09.2023, 21/09/23, 2023-09-21, 21 Sep 2023, 21st September, 2023, September 21, 2023."""
    t = str(s or "").strip().lower()
    if not t:
        return None
    try:
        m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", t)
        if m:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        m = re.search(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})\b", t)
        if m:
            y = int(m.group(3))
            return date(y + 2000 if y < 100 else y, int(m.group(2)), int(m.group(1)))
        m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s*(?:of\s+)?([a-z]{3})[a-z]*\.?,?\s*(\d{4})\b", t)
        if m and m.group(2) in _MON:
            return date(int(m.group(3)), _MON[m.group(2)], int(m.group(1)))
        m = re.search(r"\b([a-z]{3})[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s*(\d{4})\b", t)
        if m and m.group(1) in _MON:
            return date(int(m.group(3)), _MON[m.group(1)], int(m.group(2)))
        m = re.search(r"\b([a-z]{3})[a-z]*\.?,?\s*(\d{4})\b", t)
        if m and m.group(1) in _MON:
            return date(int(m.group(2)), _MON[m.group(1)], 1)
    except ValueError:
        return None
    return None


def _refute(ctx: Ctx, crit: dict, text: str, conds: list[dict], out: dict, block: str, docs, bag: EvidenceBag) -> None:
    items = {e["id"]: e for e in bag.items}
    claims = [(c, out["conditions"][c["id"]]) for c in conds if out["conditions"][c["id"]]["status"] == "proven"]
    if not claims:
        return
    lines = "\n".join(f"{c['id']} ({c['kind']}): condition \"{c['tender_words']}\" (must show: "
                      f"{c['must_show'] or c['tender_words']}); proof quote: \"{items[r['evidence_ids'][0]]['quote']}\""
                      for c, r in claims if r["evidence_ids"] and r["evidence_ids"][0] in items)
    got = ctx.llm.json_call("refute_project", REFUTE_SYSTEM, f"Tender criterion: {text}\n\nClaims:\n{lines}\n\n{block}",
                            model=ctx.llm.judge_model, max_tokens=1800, section=crit["id"]) or {}
    all_text = "\n".join(t for _, pages in docs for t in pages.values())
    broken = []
    for x in got.get("claims") or []:
        if not isinstance(x, dict) or not x.get("broken"):
            continue
        r = out["conditions"].get(str(x.get("id")))
        if not r or r["status"] != "proven":
            continue
        q = str(x.get("quote") or "").strip()
        if len(q) >= 8 and q.lower() != "none" and verify_quote(q, {1: all_text})["verified"]:
            broken.append((str(x.get("id")), str(x.get("reason") or "")[:400], q[:300]))
        else:
            r.setdefault("review", f"refutation objected without a verified quote: {str(x.get('reason'))[:200]}")
    proofs = {cid: [items[i]["quote"] for i in out["conditions"][cid]["evidence_ids"] if i in items]
              for cid, _, _ in broken}
    apply_objections(ctx, crit, text, {c["id"]: c for c in conds}, out["conditions"], broken, proofs)


def judge_projects(ctx: Ctx, crit: dict, text: str, conds: list[dict], pids: list[str], bag: EvidenceBag) -> list[dict]:
    with ThreadPoolExecutor(max_workers=3) as pool:
        return list(pool.map(lambda pid: judge_project(ctx, crit, text, conds, pid, bag), pids))
