"""Company-level conditions (entity, age, registrations, financials, certificates, listing, office, staff):
judged one condition at a time against verified quotes from company documents, then a refutation pass.

Evidence comes from the PQ document checks (``qualify.checks``), which read company documents with patterns and
verify every quote on its page; their computed results (e.g. "average turnover ₹121.22 Cr") are passed as
code-computed facts WITH the evidence ids they rest on. Which PQ checks run is decided here from the ledger's
condition kinds (not only from the PQ classifier), so a GST or PAN condition inside a legal-entity criterion is
always read. The PQ parts' verdicts are inputs, not the result: each condition gets its own status.
"""
from __future__ import annotations

import re
from typing import Any

from ..qualify import checks as QC
from ..qualify.context import Ctx, EvidenceBag
from ..qualify.pipeline import _run_check
from ..qualify.pms_client import PMSError
from .ledger import APPLIES_RX


def ledger_applies(words: str) -> bool:
    return bool(APPLIES_RX.search(words) or re.search(r"foreign|consortium|joint\s+venture|start-?up|\bMSEs?\b", words, re.I))

KIND_CHECKS = {
    "entity": ["legal_entity"], "age": ["years_in_business"], "registration": ["tax_registration"],
    "certificate": ["certification"], "listing": ["certification"], "place": ["local_presence"],
    "staff": ["personnel"],
}
FIN_CHECKS = [("turnover", r"turnover|revenue"), ("net_worth", r"net[\s-]*worth|erod"),
              ("profit", r"profit|loss"), ("solvency", r"solvency")]
NEVER_CONTRADICTED = {"staff", "listing", "declaration", "other", "certificate", "place", "scope", "subject",
                      "years_experience", "count"}
# a payroll / headcount condition, whatever kind the splitter gave it: a shortfall is never Does Not Meet
PAYROLL_RX = re.compile(r"\b\d+\s*(?:\(\w+\)\s*)?(?:[a-z]+\s+){0,2}(?:workers|employees|staff|personnel|manpower|"
                        r"professionals|engineers)\b|pay\s*roll|challans?\b", re.I)


def checks_for(conds: list[dict[str, Any]], pq_types: list[str]) -> list[str]:
    types = [t for t in pq_types if t not in ("similar_experience", "compliance_experience", "declaration")]
    for c in conds:
        if c["applies_to"] != "company":
            continue
        for t in KIND_CHECKS.get(c["kind"], []):
            if t not in types:
                types.append(t)
        if c["kind"] == "financial":
            for t, rx in FIN_CHECKS:
                if re.search(rx, c["tender_words"], re.I) and t not in types:
                    types.append(t)
    return types


def run_checks(ctx: Ctx, crit: dict[str, Any], types: list[str], bag: EvidenceBag) -> tuple[list[dict], list[str]]:
    parts, log = [], []
    for t in types:
        try:
            got, _, _, _ = _run_check(ctx, {**crit, "check_types": types}, bag, t)
            parts += got
            log.append(f"{t}: {len(got)} part(s)")
        except PMSError as error:
            log.append(f"{t}: PMS read failed ({error})")
        except Exception as error:  # noqa: BLE001 - one failing check is logged, its conditions stay unproven
            log.append(f"{t}: failed ({type(error).__name__}: {error})")
    return parts, log


JUDGE_SYSTEM = (
    "You check tender conditions about the bidder company against evidence from its own documents. Each evidence "
    "item has an id, the document, page and a VERBATIM quote; some items are figures computed by code from quoted "
    "documents (they say so, with the ids they rest on). For EACH condition decide, strictly:\n"
    "- proven: the cited quotes, as written, show the condition is met (right document, right measure, right period, "
    "right holder). Turnover never proves net worth or solvency; net worth never proves solvency; a certification "
    "body's 'certificate of compliance' is not an official CMMI appraisal; a registration certificate proves the "
    "registration, not an up-to-date return.\n"
    "- contradicted: the cited quotes show the condition is NOT met (e.g. a figure below the minimum, an entity type "
    "not allowed, a certificate expired before the bid date).\n"
    "- not_proven: no evidence item shows it either way.\n"
    "- not_applicable: ONLY for a condition that applies to another class of bidder (foreign bidders, consortium/JV, "
    "start-ups, MSEs) when the evidence shows the bidder is not in that class (e.g. incorporated in India, bidding "
    "alone); cite that evidence.\n"
    "Policies (apply them): an office or presence in a place is proven by a registration certificate (e.g. GST "
    "principal or additional place of business) with an address in that place; a newer version of the same "
    "standard that supersedes the named one (ISO/IEC 27001:2022 for :2013, ISO 9001:2015 for :2008) satisfies a "
    "certificate condition; the staff register is the system of record for a list of staff and their roles (a "
    "payroll / EPF count matters only where a number of employees on the payroll is asked); SEGMENT_RULE\n"
    "Read each condition's own period: 'up-to-date Income Tax Return' means the latest return, not the company-age "
    "window of another condition. Cite evidence ids; never cite an item that does not bear on the condition.\n"
    'Reply JSON {"conditions": [{"id": "C1", "status": "proven|contradicted|not_proven", "evidence_ids": ["..."], '
    '"reason": "<one line naming the figure/date/holder that decides>"}]} (status may also be not_applicable)')

REFUTE_SYSTEM = (
    "You are a strict reviewer trying to BREAK claims that evidence proves tender conditions about a company. For "
    "each claim (condition, cited evidence quotes) find a concrete reason why the quotes do NOT prove the condition "
    "as written: wrong measure (turnover for net worth, net worth for solvency), wrong period or year, wrong holder, "
    "expired, wrong issuer (a certification body's compliance certificate is not an official appraisal), a "
    "registration that is not the return asked for. Do not object to what these policies accept: a registration "
    "address proves an office in that place; a superseding newer version of a standard satisfies the named one; the "
    "staff register is the record of staff lists. The reason must quote the evidence or the condition verbatim; "
    "if the claim stands say broken=false. Object only to what the condition itself asks, in its own period: never "
    "ask for a year, document or detail the condition does not name.\n"
    'Reply JSON {"claims": [{"id": "C1", "broken": true|false, "reason": "<one line>", "quote": "<verbatim or none>"}]}')


def _evidence_lines(bag: EvidenceBag, parts: list[dict]) -> str:
    lines = []
    for e in bag.items:
        loc = f"{e.get('file_name')} p.{e.get('page')}" if e.get("page") else f"{e.get('source') or 'PMS record'}"
        lines.append(f"[{e['id']}] {e.get('document_type') or ''} {loc}: \"{(e.get('quote') or '')[:500]}\" "
                     f"(fact: {(e.get('fact') or '')[:200]})")
    for i, p in enumerate(parts, 1):
        lines.append(f"[computed-{i}] computed by code ({p.get('check_type')}: {p.get('part')}): "
                     f"{(p.get('explanation') or '')[:400]} (rests on {', '.join(p.get('evidence_ids') or []) or 'nothing'})")
    return "\n".join(lines)


SEGMENT_PQ = ("a turnover segment ('from IT/software services') is shown when the turnover document states it or "
              "the company's Memorandum main object is that business (PQ policy).")
SEGMENT_TQ = "a turnover segment ('from IT business', 'from India operations') is shown only when the turnover " \
             "document itself states it (technical-scoring policy)."


def judge(ctx: Ctx, crit: dict[str, Any], text: str, conds: list[dict[str, Any]], bag: EvidenceBag,
          parts: list[dict], kind: str = "PQ") -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if not conds:
        return out
    if not bag.items or not ctx.llm.enabled:
        for c in conds:
            out[c["id"]] = {"status": "not_proven", "evidence_ids": [], "reason": "no verified company evidence"
                            if not bag.items else "LLM disabled"}
        return out
    ev = _evidence_lines(bag, parts)
    cl = "\n".join(f"{c['id']} ({c['kind']}): \"{c['tender_words']}\" - must show: {c['must_show'] or c['tender_words']}"
                   for c in conds)
    bid = ctx.bid_date.isoformat() if ctx.bid_date else "unknown"
    system = JUDGE_SYSTEM.replace("SEGMENT_RULE", SEGMENT_PQ if kind == "PQ" else SEGMENT_TQ)
    got = ctx.llm.json_call("judge_company", system, f"Criterion: {text}\nBid date: {bid}\n\nConditions:\n{cl}"
                            f"\n\nEvidence:\n{ev}", model=ctx.llm.judge_model, max_tokens=2500,
                            section=crit["id"]) or {}
    ids = {e["id"] for e in bag.items}
    computed = {f"computed-{i}": p for i, p in enumerate(parts, 1)}
    by_c = {str(x.get("id")): x for x in got.get("conditions") or [] if isinstance(x, dict)}
    for c in conds:
        x = by_c.get(c["id"]) or {}
        st = str(x.get("status") or "not_proven")
        cited = []
        for i in x.get("evidence_ids") or []:
            i = str(i)
            if i in ids:
                cited.append(i)
            elif i in computed:
                cited += [j for j in computed[i].get("evidence_ids") or [] if j in ids]
        cited = list(dict.fromkeys(cited))
        res = {"status": st if st in ("proven", "contradicted", "not_proven", "not_applicable") else "not_proven",
               "evidence_ids": cited, "reason": str(x.get("reason") or "")[:300]}
        if res["status"] == "not_applicable" and c["kind"] != "applicability" and \
                not ledger_applies(c["tender_words"]):
            res.update(status="not_proven", reason="not applicable only for clauses about another class of bidder: "
                       + res["reason"])
        if res["status"] != "not_proven" and not cited:
            res.update(status="not_proven", reason="no verified evidence cited: " + res["reason"])
        if res["status"] == "contradicted" and (c["kind"] == "staff" or PAYROLL_RX.search(c["tender_words"])):
            res.update(status="close", review="payroll / staff shortfall: shown fewer than required (never Does Not "
                       "Meet; Partially Meets as in the PQ policy)")
        elif res["status"] == "contradicted" and c["kind"] in NEVER_CONTRADICTED:
            res.update(status="not_proven", review=f"a {c['kind']} condition is never Does Not Meet by policy")
        out[c["id"]] = res
    _refute(ctx, crit, text, conds, out, bag)
    return out


def _refute(ctx: Ctx, crit: dict, text: str, conds: list[dict], out: dict, bag: EvidenceBag) -> None:
    items = {e["id"]: e for e in bag.items}
    claims = [c for c in conds if out[c["id"]]["status"] == "proven"]
    if not claims:
        return
    lines = "\n".join(f"{c['id']} ({c['kind']}): \"{c['tender_words']}\"; cited: " + " | ".join(
        f"[{i}] {items[i].get('file_name')}: \"{(items[i].get('quote') or '')[:300]}\"" for i in out[c["id"]]["evidence_ids"])
        for c in claims)
    got = ctx.llm.json_call("refute_company", REFUTE_SYSTEM, f"Criterion: {text}\n\nClaims:\n{lines}",
                            model=ctx.llm.judge_model, max_tokens=1500, section=crit["id"]) or {}
    corpus = (text + "\n" + "\n".join(items[i].get("quote") or "" for c in claims for i in out[c["id"]]["evidence_ids"])).lower()
    broken = []
    for x in got.get("claims") or []:
        if not isinstance(x, dict) or not x.get("broken"):
            continue
        r = out.get(str(x.get("id")))
        if not r or r["status"] != "proven":
            continue
        q = " ".join(str(x.get("quote") or "").split()).lower()
        if len(q) >= 6 and q != "none" and q in " ".join(corpus.split()):
            broken.append((str(x.get("id")), str(x.get("reason") or "")[:400], q[:300]))
        else:
            r.setdefault("review", f"refutation objected without a verified quote: {str(x.get('reason'))[:200]}")
    conds_by = {c["id"]: c for c in conds}
    proofs = {cid: [items[i].get("quote") or "" for i in out[cid]["evidence_ids"] if i in items] for cid, _, _ in broken}
    apply_objections(ctx, crit, text, conds_by, out, broken, proofs)


ADJUDICATE_SYSTEM = (
    "You settle objections to evidence claims. For each item you get a tender condition (its exact words), the "
    "proof quotes and an objection. The objection is VALID only if it shows that the quotes, as written, do not "
    "prove the condition as the tender words state it (wrong measure, wrong subject, wrong role or client, wrong "
    "amount type, award not completion, outside the condition's own period, wrong holder or issuer). It is INVALID "
    "if it asks for something the condition does not ask (another year, another document, extra detail), only "
    "notes that the tender's exact word is missing while the quotes describe that kind of thing, or contradicts the "
    "quotes. Reply JSON {\"items\": [{\"id\": \"C1\", \"valid\": true|false, \"why\": \"<one line>\"}]}")


def apply_objections(ctx: Ctx, crit: dict, text: str, conds_by: dict, out: dict, broken: list, proofs: dict) -> None:
    """A quoted objection from the refutation pass is settled once; a valid one makes the condition not proven,
    an invalid one leaves it proven with a review flag (the disagreement is always visible)."""
    if not broken:
        return
    lines = "\n".join(f"{cid}: condition \"{conds_by[cid]['tender_words']}\"; proof: "
                      + " | ".join(f'"{q[:300]}"' for q in proofs.get(cid) or [])
                      + f"; objection: {reason} (quoting \"{q}\")" for cid, reason, q in broken)
    got = ctx.llm.json_call("adjudicate", ADJUDICATE_SYSTEM, f"Criterion: {text}\n\n{lines}",
                            model=ctx.llm.judge_model, max_tokens=1200, section=crit["id"]) or {}
    verdicts = {str(x.get("id")): x for x in got.get("items") or [] if isinstance(x, dict)}
    for cid, reason, q in broken:
        r = out[cid]
        x = verdicts.get(cid) or {}
        if x.get("valid") is False:
            r["review"] = f"refutation objected ({reason[:160]}) but the objection was judged invalid: " \
                          f"{str(x.get('why'))[:160]}"
            r["objection"] = {"reason": reason, "quote": q, "valid": False, "why": str(x.get("why"))[:300]}
        else:  # valid, or unsettled: the cautious result
            r.update(status="not_proven", refuted={"reason": reason, "quote": q, "why": str(x.get("why"))[:300]},
                     review="refutation gave a quoted reason; the cautious result is kept")


def official_listing(c: dict[str, Any]) -> bool:
    return c["kind"] == "listing" or bool(QC._OFFICIAL_SITE.search(c["tender_words"]))
