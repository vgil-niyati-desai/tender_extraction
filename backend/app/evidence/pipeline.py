"""Condition-ledger evidence matching for PQ criteria and TQ items (no marks).

Stages (each a candidate replacement for the same stage in ``qualify/``):
  1. ledger.split        - conditions with exact tender words + completeness check   (replaces checks.classify /
                                                                                       routed_types / unchecked_parts)
  2. projects.retrieve   - candidates from records, full-text search, LLM screen    (replaces experience.retrieve)
  3. projects.proof_set  - the project's whole proof set                             (replaces experience._proof_docs)
  4. projects.judge_project / company.judge - one status per condition from quotes,
     then a refutation pass                                                          (replaces experience._judge/assess)
  5. verdict()           - Meets only when every condition is proven                 (replaces policy.combine for
                                                                                       these rows; policy guards reused)
Output: ``verdicts.json`` in schema ``qualify/2`` (fields only added: ``conditions``, ``ledger``, ``retrieval_log``,
``kind``) plus ``tq_items`` for technical-scoring rows.
"""
from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from typing import Any

from ..qualify import checks as QC
from ..qualify import experience as QX
from ..qualify import link
from ..qualify.context import Ctx, EvidenceBag, part
from ..qualify.llm import QualifyLLM
from ..qualify.patterns import parse_bid_date
from ..qualify.pipeline import load_criteria
from ..qualify.pms_client import ReadOnlyPMS
from ..qualify.policy import DNM, MEETS, PARTIAL, UTV, finalize
from ..qualify.report import write_outputs
from ..qualify_tq import items as TQI
from . import company, ledger, projects

SCHEMA_VERSION = "qualify/2"
ENGINE = "evidence-ledger/1"
STATUS_VERDICT = {"proven": MEETS, "close": PARTIAL, "contradicted": DNM, "not_proven": UTV, "not_checked": UTV,
                  "declaration": UTV, "not_applicable": UTV}
EXPERIENCE_TYPES = {"similar_experience", "compliance_experience"}


def required_count(text: str, kind: str) -> tuple[int, str | None]:
    if kind == "TQ":
        return 1, "technical-scoring item: the lowest slab needs one project; marks are not computed"
    pc = QX.project_count(text)
    if pc["n"]:
        return int(pc["n"]), pc.get("note")
    if pc["options"]:
        n = min(int(o.get("n") or 1) for o in pc["options"])
        return n, "count/value alternatives: the option with the fewest projects is checked; its value condition " \
                  "is judged against the first amount named"
    return 1, None


def _years_needed(c: dict[str, Any]) -> int | None:
    return QX.required_years(c["tender_words"])


def aggregate_projects(ctx: Ctx, crit: dict, text: str, pconds: list[dict], judged: list[dict], n: int,
                       kind: str) -> tuple[dict[str, dict], dict[str, Any]]:
    """Criterion-level status for each project condition, from the per-project statuses (projects counted once)."""
    excl = QX.govt_exclusion(crit)
    core = [c for c in pconds if c["kind"] != "years_experience"] or list(pconds)
    summary = {"qualifying": [], "close": [], "excluded": [], "best": None, "required": n}
    for j in judged:
        sts = {c["id"]: j["conditions"][c["id"]]["status"] for c in core}
        if excl and j.get("client_type") in ("govt", "psu", "govt_company"):
            summary["excluded"].append({"project": j["title"], "why": f"client type {j['client_type']} excluded by "
                                        f"'{excl}'"})
            continue
        if core and all(s == "proven" for s in sts.values()):
            summary["qualifying"].append(j)
        elif core and all(s in ("proven", "close") for s in sts.values()):
            summary["close"].append(j)
    out: dict[str, dict] = {}
    q = summary["qualifying"]

    def ev(js, cid):
        return [i for j in js for i in j["conditions"][cid].get("evidence_ids") or []]

    if len(q) >= n:
        used = q[:max(n, 1)]
        for c in core:
            out[c["id"]] = {"status": "proven", "evidence_ids": ev(used, c["id"]),
                            "reason": "shown by " + "; ".join(f"{j['title']}" for j in used)}
    else:
        pool = q + summary["close"] + [j for j in judged if j not in q and j not in summary["close"]
                                       and j["title"] not in {x["project"] for x in summary["excluded"]}]
        best = max(pool, key=lambda j: (sum(j["conditions"][c["id"]]["status"] == "proven" for c in core),
                                        sum(j["conditions"][c["id"]]["status"] == "close" for c in core)),
                   default=None) if pool else None
        summary["best"] = best["title"] if best else None
        for c in core:
            r = (best or {"conditions": {}})["conditions"].get(c["id"]) or {"status": "not_proven", "evidence_ids": [],
                                                                               "reason": "no candidate project"}
            st = r["status"]
            reason = r.get("reason") or ""
            if q and st == "proven":
                reason = f"{len(q)} of {n} projects shown: " + reason
            out[c["id"]] = {"status": st, "evidence_ids": list(r.get("evidence_ids") or []),
                            "reason": (f"closest project {best['title']}: " if best else "") + reason,
                            **({"review": r["review"]} if r.get("review") else {}),
                            **({"refuted": r["refuted"]} if r.get("refuted") else {})}
        if q and len(q) < n:
            summary["count_short"] = f"{len(q)} of {n} projects proven"
    for c in pconds:  # years of experience: from the earliest dated start of a project whose work is proven
        if c["kind"] != "years_experience":
            continue
        need = _years_needed(c)
        starts = []
        for j in q + summary["close"]:
            r = j["conditions"].get(c["id"]) or {}
            if r.get("status") not in ("proven", "close"):
                continue
            d = projects._date(r.get("date"))
            if d and r.get("evidence_ids"):
                starts.append((d, j, r))
        if not starts or not need or not ctx.bid_date:
            out[c["id"]] = {"status": "not_proven", "evidence_ids": [], "reason": "no quote-backed start date of a "
                            "matching project" if not starts else "years or bid date not read"}
            continue
        d, j, r = min(starts, key=lambda x: x[0])
        yrs = (ctx.bid_date - d).days / 365.25
        st = "proven" if yrs >= need and j in q else ("close" if yrs >= need else "not_proven")
        out[c["id"]] = {"status": st, "evidence_ids": r["evidence_ids"],
                        "reason": f"earliest start {d.isoformat()} ({j['title']}): {yrs:.1f} years against {need}"}
    return out, summary


def verdict(conds: list[dict[str, Any]]) -> tuple[str, str]:
    """(verdict, basis) from the condition statuses. Meets only when every substantive condition is proven."""
    subst = [c for c in conds if c["status"] not in ("declaration", "not_applicable")]
    if not subst:
        return (UTV, "declaration") if conds else (UTV, "no_evidence")
    if any(c["status"] == "contradicted" for c in subst):
        return DNM, "evidence"
    if all(c["status"] == "proven" for c in subst):
        return MEETS, "evidence"
    if not any(c["status"] in ("proven", "close") for c in subst):
        return UTV, "no_evidence" if not any(c.get("evidence_ids") for c in subst) else "evidence"
    core = [c for c in subst if c.get("core")]
    if core and not any(c["status"] in ("proven", "close") for c in core):
        return UTV, "evidence"  # the main thing asked is not shown
    if any(c["kind"] == "scope" and c["applies_to"] == "company" and c["status"] != "proven" for c in subst) and \
            any(c["kind"] == "certificate" for c in subst):
        return UTV, "evidence"  # a certificate whose scope is not shown stays Unable to Verify (PQ policy)
    return PARTIAL, "evidence"


def evaluate(ctx: Ctx, row: dict[str, Any], kind: str = "PQ") -> dict[str, Any]:
    t0 = time.monotonic()
    calls0 = len(ctx.llm.calls)
    bag = EvidenceBag(row["id"])
    text = ledger.condition_text(row, kind)
    crit = dict(row) if kind == "PQ" else {"id": row["id"], "title": row.get("title"), "requirement": text,
                                           "evidence_required": row.get("evidence_required"),
                                           "rfp_page": row.get("rfp_page"), "category": None,
                                           "search_keywords": row.get("search_keywords")}
    with ctx.stage("ledger"):
        led = ledger.split(ctx.llm, row["id"], text)
    conds = led["conditions"]
    if kind == "PQ":
        pq_types, how = QC.classify(crit, ctx)
        pq_types = QC.routed_types(crit, pq_types)
    else:
        t, _ = TQI.item_type(row)
        pq_types, how = {TQI.FINANCIAL: ["turnover"], TQI.CERTIFICATION: ["certification"]}.get(t, []), "tq_item_type"
    for c in conds:
        if c.get("forced_status"):
            c["status"] = c["forced_status"]
            c["reason"] = "requirement phrase not covered by any condition: " + (
                "bidder declaration" if c["status"] == "declaration" else "not checked")
        elif c["kind"] == "declaration" or re.search(ledger.DECLARATION_RX, c["tender_words"], re.I):
            c["status"], c["reason"] = "declaration", "bidder self-declaration / affidavit / undertaking"
        elif company.official_listing(c):
            c["status"], c["reason"] = "not_checked", "listing on an official site needs a look-up; not checked"
    open_c = [c for c in conds if "status" not in c]
    pconds = [c for c in open_c if c["applies_to"] == "project" or c["kind"] == "years_experience"]
    for c in pconds:  # for past work the main thing asked is the kind of work, nothing else
        c["core"] = c["kind"] in ("subject", "years_experience")
    cconds = [c for c in open_c if c not in pconds]
    retrieval: dict[str, Any] = {}
    summary: dict[str, Any] = {}
    judged: list[dict] = []
    options = sorted({c["option"] for c in conds if c.get("option")})
    count_conds = [c for c in cconds if c["kind"] == "count"]
    if pconds:
        with ctx.stage("retrieve"):
            window = QX.lookback_start(text, ctx.bid_date)
            retrieval = projects.retrieve(ctx, crit, text, pconds, window)
        with ctx.stage("judge_projects"):
            judged = projects.judge_projects(ctx, crit, text, pconds, [c["project_id"] for c in retrieval["candidates"]],
                                             bag)
        per_option = {}
        for k in (options or [None]):  # each alternative route is aggregated on its own
            pk = [c for c in pconds if not options or c.get("option") in (None, k)]
            ck = [c for c in count_conds if not options or c.get("option") in (None, k)]
            n, count_note = required_count(" ".join(c["tender_words"] for c in ck) if ck else text, kind)
            res, summ = aggregate_projects(ctx, crit, text, pk, judged, n, kind) if pk else ({}, {"qualifying": [],
                                                                                                "required": n})
            if count_note:
                summ["count_note"] = count_note
            q = summ.get("qualifying") or []
            for c in ck:
                res[c["id"]] = {"status": "proven" if pk and len(q) >= n else "not_proven",
                                "evidence_ids": [i for j in q[:n] for cc in pk for i in
                                                 j["conditions"].get(cc["id"], {}).get("evidence_ids") or []][:6]
                                if pk and len(q) >= n else [],
                                "reason": f"{len(q)} of {n} distinct projects prove every project condition"}
            per_option[k] = (res, summ)
        for k, (res, _) in per_option.items():
            for c in pconds + count_conds:
                if c["id"] in res and (not options or c.get("option") in (k,) or
                                       (c.get("option") is None and k == (options or [None])[0])):
                    c.update(res[c["id"]])
        summary = per_option[(options or [None])[0]][1]
        summary_by_option = {str(k): {kk: ([x["title"] for x in vv] if kk in ("qualifying", "close") else vv)
                                      for kk, vv in sm.items()} for k, (_, sm) in per_option.items()}
    else:
        per_option, summary_by_option = {}, {}
    cconds = [c for c in cconds if not (c in count_conds and pconds)]
    pq_parts, check_log = [], []
    if cconds:
        types = company.checks_for(cconds, [t for t in pq_types if t not in EXPERIENCE_TYPES])
        with ctx.stage("company_checks"):
            pq_parts, check_log = company.run_checks(ctx, crit, types, bag)
        with ctx.stage("judge_company"):
            res = company.judge(ctx, crit, text, cconds, bag, pq_parts, kind)
        for c in cconds:
            c.update(res.get(c["id"]) or {"status": "not_proven", "evidence_ids": [], "reason": "not judged"})
    # policy guards reused: verified ids only, Does Not Meet needs non-compliance evidence, templates, record-only
    with ctx.stage("template_check"):
        cited = {i for c in conds for i in c.get("evidence_ids") or []}
        ctx.annotate_templates([e for e in bag.items if e["id"] in cited])
    parts = []
    for c in conds:
        v = STATUS_VERDICT[c["status"]]
        p = part(f"{c['id']} {c['kind']}: {c['tender_words']}", "personnel" if c["kind"] == "staff" else c["kind"], v, c.get("reason") or "",
                 c.get("evidence_ids") or [], decided_by="llm" if c.get("source") == "llm" else "rule",
                 noncompliance=c.get("evidence_ids") if c["status"] == "contradicted" else None,
                 gaps=[f"not proven: {c['tender_words']}"] if c["status"] in ("not_proven", "not_checked") else None)
        if c["status"] == "not_applicable":
            p["formality"] = True
        if c["status"] == "declaration":
            p["formality"] = True
            p["actions"] = [f"bidder declaration needed: {c['tender_words']}"]
        if c.get("review"):
            p["needs_review"] = [c["review"]]
        if c["status"] == "not_checked":
            p["needs_review"] = [f"condition not checked: {c['tender_words']}"]
        parts.append(p)
    fin = finalize(crit, parts, bag.items)
    for c, p in zip(conds, fin["parts"]):  # policy guards may lower a proven condition
        if c["status"] == "proven" and p["verdict"] != MEETS:
            c["status"], c["guard"] = "not_proven", "; ".join(p.get("policy_notes") or p.get("needs_review") or [])
        if c["status"] == "contradicted" and p["verdict"] != DNM:
            c["status"] = "not_proven"
    if options:  # alternatives: any one route suffices; the best route decides
        rank = {MEETS: 3, PARTIAL: 2, UTV: 1, DNM: 0}
        routes = []
        for k in options:
            ck = []
            for c in conds:
                if c.get("option") not in (None, k):
                    continue
                if c.get("option") is None and c["id"] in (per_option.get(k, ({}, {}))[0]):
                    c2 = {**c, **per_option[k][0][c["id"]]}
                else:
                    c2 = c
                ck.append(c2)
            routes.append((rank[verdict(ck)[0]], k, ck))
        best = max(routes, key=lambda r: r[0])
        v, basis = verdict(best[2])
        chosen = {c["id"]: c for c in best[2]}
        for c in conds:
            if c["id"] in chosen:
                c.update({kk: chosen[c["id"]][kk] for kk in ("status", "reason", "evidence_ids") if kk in chosen[c["id"]]})
            elif c.get("option"):
                c["route_not_used"] = True
        fin["options"] = {"routes": [{"option": k, "verdict": next(x for x, y in rank.items() if y == r)}
                                     for r, k, _ in routes], "used": best[1]}
    else:
        v, basis = verdict(conds)
    if kind == "TQ" and pconds and v == PARTIAL and not any(
            (sm.get("qualifying") if isinstance(sm, dict) else None) for _, sm in per_option.values()):
        v = UTV  # technical scoring: no project proves every condition, so no slab is reached
        fin.setdefault("review_reasons", []).append("TQ: partly shown, but no project proves every condition")
    fin["verdict"], fin["basis"] = v, basis
    fin["explanation"] = _explain(v, conds, summary)
    fin["kind"] = kind
    fin["check_types"] = pq_types
    fin["classified_by"] = how
    fin["conditions"] = [{k: c.get(k) for k in ("id", "kind", "tender_words", "must_show", "applies_to", "core",
                                                 "source", "status", "reason", "evidence_ids", "review", "refuted",
                                                 "guard", "option", "route_not_used")} for c in conds]
    fin["ledger"] = {"text": text, "rejected": led["rejected"], "uncovered_phrases": led["uncovered_phrases"]}
    fin["retrieval_log"] = {**retrieval, "company_checks": check_log,
                            "projects_judged": [{"project_id": j["project_id"], "title": j["title"],
                                                 "client_type": j.get("client_type"),
                                                 "documents_read": j["documents_read"],
                                                 "statuses": {k: x["status"] for k, x in j["conditions"].items()},
                                                 "reasons": {k: x.get("reason") for k, x in j["conditions"].items()}}
                                                for j in judged],
                            "project_summary": {k: ([x["title"] for x in val] if k in ("qualifying", "close") else val)
                                                for k, val in summary.items()},
                            "project_summary_by_option": summary_by_option}
    review = [r for c in conds for r in ([c["review"]] if c.get("review") else [])]
    review += [f"not checked: {c['tender_words']}" for c in conds if c["status"] == "not_checked"]
    if any(c.get("refuted") for c in conds):
        review.append("a refutation broke a condition the judge had proven; cautious result kept")
    fin["review_reasons"] = list(dict.fromkeys(fin["review_reasons"] + review))
    fin["needs_review"] = bool(fin["review_reasons"])
    fin["trace"] = {"rejected_quotes": bag.rejected, "llm_calls": len(ctx.llm.calls) - calls0}
    fin["seconds"] = round(time.monotonic() - t0, 2)
    return fin


def _explain(v: str, conds: list[dict], summary: dict) -> str:
    def line(c):
        return f"{c['id']} {c['status'].replace('_', ' ')}: \"{c['tender_words']}\""
    head = {MEETS: "Every condition is proven by quoted evidence.",
            PARTIAL: "Some conditions are proven, others are not.",
            DNM: "Quoted evidence shows a condition is not met.",
            UTV: "The main condition is not proven by quoted evidence."}[v]
    if v == UTV and all(c["status"] == "declaration" for c in conds):
        head = "Declaration only: the bidder's own declaration is needed."
    extra = f" {summary['count_short']}." if summary.get("count_short") else ""
    return head + extra + " " + "; ".join(line(c) for c in conds)


def run(rubric_path: Path, out_dir: Path, *, use_llm: bool = True, only: list[str] | None = None,
        replay_dirs: list[Path] | None = None, offline: bool = False, include_tq: bool = True,
        workers: int = 3) -> dict[str, Any]:
    t0 = time.monotonic()
    out_dir.mkdir(parents=True, exist_ok=True)
    raw, rubric = link.read_rubric(rubric_path)
    meta = rubric.get("tender_meta") or {}
    bid_text = meta.get("final_submission_date") or meta.get("original_submission_date") or ""
    bid_date = parse_bid_date(bid_text)
    pms = ReadOnlyPMS(out_dir / "pms_cache", offline=offline, replay_dirs=replay_dirs)
    llm = QualifyLLM(enabled=use_llm)
    ctx = Ctx(pms, llm, bid_date, meta)
    pq = load_criteria(rubric, only)
    tq = [i for i in rubric.get("tq_criteria") or [] if include_tq and (not only or i["id"] in only)]
    try:
        QC.id_crosscheck(ctx)
    except Exception as error:  # noqa: BLE001
        ctx.id_flags = [f"ID cross-check failed: {error}"]
    def one(kind: str, row: dict[str, Any]) -> dict[str, Any]:
        fp = link.criterion_fingerprint(row)
        if kind == "TQ":
            t, why = TQI.item_type(row)
            if t not in (TQI.EXPERIENCE, TQI.FINANCIAL, TQI.CERTIFICATION):
                return {"id": row["id"], "title": row.get("title"), "kind": "TQ", "verdict": None, "covered": False,
                        "reason": why, "criterion_fingerprint": fp}
        try:
            r = evaluate(ctx, row, kind)
        except Exception as error:  # noqa: BLE001 - reported, never turned into a verdict
            r = finalize(row, [part(row.get("title") or "Requirement", "other", UTV, f"evaluation failed: "
                                    f"{type(error).__name__}: {error}", decided_by="none")], [])
            r["error"] = f"{type(error).__name__}: {error}"
            r["kind"] = kind
        r["criterion_fingerprint"] = fp
        return r

    jobs = [("PQ", r) for r in pq] + [("TQ", r) for r in tq]
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:  # criteria in parallel; order kept
        done = list(pool.map(lambda j: one(*j), jobs))
    results = [r for (k, _), r in zip(jobs, done) if k == "PQ"]
    tq_rows = [r for (k, _), r in zip(jobs, done) if k == "TQ"]
    summary: dict[str, int] = {}
    for r in results:
        summary[r["verdict"]] = summary.get(r["verdict"], 0) + 1
    verdicts = {
        "schema_version": SCHEMA_VERSION, "engine": ENGINE, "mode": "hybrid" if llm.enabled else "rules_only",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "tender": {"title": meta.get("title"), "authority": meta.get("authority"),
                   "reference_no": meta.get("reference_no"), "rubric": str(rubric_path),
                   "bid_date": bid_date.isoformat() if bid_date else None, "bid_date_source": bid_text},
        "extraction": link.extraction_block(raw, rubric, rubric_path, tender_id=None, tender_id_source=None, only=only),
        "company": {k: (v.isoformat() if isinstance(v, date) else v) for k, v in ctx.identity.items()},
        "id_crosscheck": ctx.id_flags, "summary": summary, "criteria": results, "tq_items": tq_rows,
    }
    pms.close()
    llm.close()
    metrics = {"mode": verdicts["mode"], "engine": ENGINE, "total_seconds": round(time.monotonic() - t0, 2),
               "stages_seconds": {k: round(v, 2) for k, v in ctx.stage_seconds.items()},
               "per_criterion_seconds": {r["id"]: r.get("seconds") for r in results + tq_rows},
               "llm": llm.metrics(), "pms": {**pms.stats, "seconds": round(pms.stats["seconds"], 2)},
               "evidence_items": sum(len(r.get("evidence") or []) for r in results + tq_rows),
               "needs_review": [r["id"] for r in results + tq_rows if r.get("needs_review")],
               "consistency_forced": 0, "template_flags": {}, "fact_check": {},
               "rejected_quotes": sum(len((r.get("trace") or {}).get("rejected_quotes") or []) for r in results),
               "considered_not_used": sum(len(r.get("considered_not_used") or []) for r in results)}
    write_outputs(out_dir, verdicts, metrics)
    return {"verdicts": verdicts, "metrics": metrics, "out_dir": str(out_dir)}
