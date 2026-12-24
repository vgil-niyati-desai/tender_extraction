"""Evidence-matching run: rubric -> classify -> retrieve (PMS) -> extract (patterns, LLM) -> judge (rules, LLM)
-> policy -> verdicts.json / report.md / metrics.json.

One pipeline for both modes. ``use_llm=False`` (``--no-llm``) is a diagnostic switch: the same retrieval, rules,
policy, schema and report, with every LLMThing call returning nothing.
"""
from __future__ import annotations

import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import checks, kinds, link, own_paper, papers, periods, services, single, staff, stand, unread, versions
from .context import Ctx, EvidenceBag, part
from .experience import check_experience, experience_text, min_value
from .llm import QualifyLLM
from . import patterns as P
from .patterns import parse_bid_date
from .pms_client import PMSError, ReadOnlyPMS
from .policy import UTV, finalize
from .report import write_outputs
from .template import flagged

SCHEMA_VERSION = "qualify/2"  # /2 adds the "extraction" block and criterion_fingerprint (link.py)


def load_criteria(rubric: dict[str, Any], only: list[str] | None = None, block: str | None = None) -> list[dict[str, Any]]:
    """Bid-stage eligibility criteria (``pq_criteria`` with stage 'bid', active); with ``block`` the rows of another block of the rubric."""
    if block not in (None, "staff_requirements"):
        raise ValueError(f"no check for the block {block!r}")
    rows = staff.rows(rubric) if block else \
        [c for c in rubric.get("pq_criteria") or []
         if (c.get("stage") or "bid") == "bid" and (c.get("status") or "active") == "active"]
    if only:
        wanted = [x.strip() for x in only if x.strip()]
        rows = [c for c in rows if c["id"] in wanted]
    return rows


def _run_check(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag, t: str):
    """(parts, basis, pms findings, retrieval info) for one check type."""
    if t in ("similar_experience", "compliance_experience"):
        got, retrieval = check_experience(ctx, crit, bag, t)
        return got, None, [], retrieval
    with ctx.stage("retrieve+rules"):
        if t == "legal_entity":
            place = checks.check_registration_state(ctx, crit, bag)
            entity = checks.check_legal_entity(ctx, crit, bag)
            if entity.get("no_entity_condition") and len(crit.get("check_types") or []) > 1:
                entity = None  # the row's own conditions are other checks' parts; no entity part to show
            aged = "years_in_business" not in (crit.get("check_types") or []) and any(a["about"] == "age" for a in periods.ages(crit.get("requirement")))
            age = [checks.check_years_in_business(ctx, crit, bag)] if aged else []  # 'incorporated not more than 10 years before the bid date'
            return ([entity] if entity else []) + ([place] if place else []) + age, None, [], {}
        if t == "years_in_business":
            field = checks.field_years_part(ctx, crit, bag)  # the company's age never shows years in a line of work
            return [checks.check_years_in_business(ctx, crit, bag)] + ([field] if field else []), None, [], {}
        if t == "turnover":
            return checks.check_turnover(ctx, crit, bag), None, [], {}
        if t == "net_worth":
            return checks.check_net_worth(ctx, crit, bag), None, [], {}
        if t == "profit":
            return checks.check_profit(ctx, crit, bag) + checks.profit_scope_parts(crit), None, [], {}
        if t == "solvency":
            return checks.check_solvency(ctx, crit, bag), None, [], {}
        if t == "financial_documents":
            return checks.check_financial_documents(ctx, crit, bag), None, [], {}
        if t == "certification":
            return checks.check_certification(ctx, crit, bag), None, [], {}
        if t == "tax_registration":
            return checks.check_tax_registration(ctx, crit, bag), None, [], {}
        if t == "local_presence":
            main = checks.check_local_presence(ctx, crit, bag)
            return [main] + ([] if main.get("formality") else checks.presence_proof_parts(ctx, crit, bag)), None, [], {}
        if t == "personnel":
            return staff.personnel(ctx, crit, bag) if ctx.staff_rows else checks.check_personnel(ctx, crit, bag), None, [], {}
        if t == staff.CHECK:
            return staff.check_roles(ctx, crit, bag), None, [], {}
        if t == "liquid_assets":
            return checks.check_liquid_assets(ctx, crit, bag), None, [], {}
        if t == "product_ownership":
            return checks.check_product_ownership(ctx, crit, bag), None, [], {}
        if t == "own_or_oem":
            return checks.check_own_or_oem(ctx, crit, bag), None, [], {}
        if t == "oem_authorisation":
            return checks.check_oem_authorisation(ctx, crit, bag), None, [], {}
        if t == "letter_if_applicable":
            got, basis, notes = checks.check_letter_if_applicable(ctx, crit, bag)
            return got, basis, notes, {}
        if t == "authorisation_document":
            return checks.check_authorisation_document(ctx, crit, bag), None, [], {}
        if t == "declaration":
            got, notes = checks.check_declaration(ctx, crit, bag)
            return got, "declaration", notes, {}
        # no check type covers the row: a formality is a declaration; otherwise PMS text is searched for its subject
        # (at most two searches) and a client order naming it gives at most Partially Meets
        got, basis, trace = checks.no_check_parts(ctx, crit, bag)
        return got, basis, [], trace


MAX_SCAN_NOTES = 4
SIGNED_BY_CLIENT = {"Contract", "Agreement", "Addendum"}  # papers that bind only with the client's signature


def only_contracts(p: dict[str, Any], by_id: dict[str, dict]) -> list[str]:
    """The contracts a part rests on with nothing beside them: no order, completion paper or client letter of the same project,
    and not enough other projects that count. A contract whose PMS note says both sides signed needs no remark."""
    if p.get("verdict") not in ("Meets", "Partially Meets"):
        return []
    status = "match" if p["verdict"] == "Meets" else ("match", "close")
    groups = [a.get("evidence_ids") or [] for a in p.get("assessments") or [] if a.get("status") in status and a.get("status")]
    bare, backed = [], 0
    for ids in groups or [p.get("evidence_ids") or []]:
        items = [by_id[i] for i in ids if i in by_id and by_id[i].get("extracted_by") != "pms_record"]
        if items and all(e.get("document_type") in SIGNED_BY_CLIENT for e in items) and not any(e.get("signed_by_both") for e in items):
            bare += [str(e.get("file_name")) for e in items if not flagged(e)]
        elif items:
            backed += 1
    needed = (p.get("project_count") or {}).get("required") or 1
    return list(dict.fromkeys(bare)) if backed < needed else []


def scan_notes(parts: list[dict[str, Any]], bag: EvidenceBag, asks_value: bool = True) -> None:
    """Badly scanned pages are put up for review: evidence whose words the scan garbled, and, on a part that is not met,
    the pages of projects that did not count where a figure or name cannot be read. Never changes a verdict."""
    by_id = {e["id"]: e for e in bag.items}
    for p in parts:
        garbled = sorted({f"{by_id[i].get('file_name')} p.{by_id[i].get('page')}" for i in p.get("evidence_ids") or []
                          if by_id.get(i, {}).get("scan_garbled")})
        notes = [f"scan garbled, read the page itself: {x}" for x in garbled[:MAX_SCAN_NOTES]]
        said = {f"PMS note on {e.get('file_name')} ({e['pms_note']['kind']}): '{e['pms_note']['quote']}'"
                for i in p.get("evidence_ids") or [] if (e := by_id.get(i, {})).get("pms_note")
                and (asks_value or e["pms_note"]["kind"] != "price not readable")}
        notes += sorted(said)[:MAX_SCAN_NOTES]
        unsigned = only_contracts(p, by_id)
        if unsigned:  # page text never shows a signature: a remark only, it changes no verdict
            notes.append("signature by the client not confirmed, and no other paper supports the project: "
                         + "; ".join(unsigned[:MAX_SCAN_NOTES]))
        if p.get("assessments") and p.get("verdict") != "Meets":
            counted = {a.get("project_id") for a in p["assessments"] if a.get("status") in ("match", "close")}
            notes += list(dict.fromkeys(r["reason"] for r in bag.rejected if r.get("unreadable")
                                        and r.get("project_id") not in counted))[:MAX_SCAN_NOTES]
        if notes:
            p["needs_review"] = list(p.get("needs_review") or []) + notes


def evaluate(ctx: Ctx, crit: dict[str, Any]) -> dict[str, Any]:
    """The verdict of a row, every part with its kind of condition (kinds.py)."""
    return kinds.label(_evaluate(ctx, crit))


def _evaluate(ctx: Ctx, crit: dict[str, Any]) -> dict[str, Any]:
    """The verdict of a row; of a condition the tender states in two versions, that of the stricter one (versions.py)."""
    verdict = versions.judge_versions(ctx, crit, lambda c: _judge_row(ctx, c))
    return stand.last_word(ctx, staff.as_checked(crit) if getattr(ctx, "staff_rows", None) else crit, single.could_not_run(ctx, verdict), _judge_row)  # the one place where a Meets is let through


def meets_stands(ctx: Ctx, row: dict[str, Any], verdict: dict[str, Any], evidence: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Approach A alone, whatever the setting of stand.py: may this row's Meets stand? {"stands": bool, "unread": [words no check read], "not_shown": [words looked for and not shown], "row": the
    verdict that follows}. ``verdict`` as evaluate() writes it; ``evidence`` replaces its papers. The tender's papers are read through ``ctx``."""
    given = {**verdict, "evidence": evidence} if evidence is not None else verdict
    after = single.safeguard(ctx, row, given, _judge_row)
    return {"stands": after.get("verdict") == "Meets", "unread": list(after.get("not_checked") or []),
            "not_shown": [p["asked_words"] for p in after.get("parts") or [] if p.get("asked_words") and p.get("verdict") != "Meets"], "row": after}


def _judge_row(ctx: Ctx, crit: dict[str, Any]) -> dict[str, Any]:
    started = time.monotonic()
    bag = EvidenceBag(crit["id"])
    with ctx.stage("classify"):
        if crit.get("_only"):  # one condition of a row, taken out of its sentence (single.py)
            types, how = list(crit["_only"]), "rule"
        elif crit.get("_types"):  # decided again on a shorter text (read_test): the same checks look at it
            types, how = [t for t in crit["_types"] if t not in ("similar_experience", "compliance_experience")], "rule"
        else:
            types, how = checks.classify(crit, ctx)
            types = checks.routed_types(crit, types)
    original_requirement = crit.get("requirement")
    crit = {**crit, "check_types": types}
    estimate = P.estimate_inr((ctx.tender or {}).get("estimated_value"))
    if estimate and P.with_estimate(crit.get("requirement") or "", estimate) != crit.get("requirement"):
        crit["requirement"] = P.with_estimate(crit["requirement"], estimate)  # '% of the estimated cost' in rupees
        crit["estimate_note"] = f"the tender's estimated value Rs {estimate:,.0f} (tender_meta) is used for the percentages"
    parts: list[dict[str, Any]] = []
    basis, actions, notes = None, [], []
    ctx.gate_log = {}  # which company papers this row looks at, and whose they are (own_paper)
    retrieval: dict[str, Any] = {}
    other_bidder = checks.not_applicable_parts(ctx, crit, bag)  # a foreign bidder's duty: not this bidder's condition
    if other_bidder:
        verdict = finalize(crit, other_bidder, bag.items, basis="not_applicable", not_used=bag.not_used)
        verdict.update(classified_by="rule", condition_holder="foreign bidder", template_checks=[], pms_findings=[],
                       trace={"retrieval": {}, "rejected_quotes": bag.rejected, "parts": []},
                       seconds=round(time.monotonic() - started, 2))
        return verdict
    for t in types:
        try:
            got, basis_t, notes_t, retrieval_t = _run_check(ctx, crit, bag, t)
        except PMSError as error:  # PMS unavailable for this check: that part only is Unable to Verify
            got, basis_t, notes_t, retrieval_t = [part(crit.get("title") or "Requirement", t, UTV,
                                                       f"PMS data not available: {error}", decided_by="none",
                                                       gaps=["PMS read failed"])], None, [], {}
            if t == "declaration":  # a declaration needs no PMS read: it stays a declaration
                got[0].update(explanation="a self-declaration item: PMS cannot prove it; the bidder provides it "
                              f"(PMS look-up for reusable text failed: {error})", decided_by="rule", gaps=[])
                basis_t = "declaration"
        if t == "declaration" and len(types) > 1:  # an undertaking that also encloses proof: the undertaking is an
            for p in got:                            # action for the bidder, the proof parts decide
                p["formality"] = True
            basis_t = None
        parts += got
        basis = basis_t or basis
        notes += notes_t
        retrieval = retrieval_t or retrieval
    own_paper.close_row(ctx, parts, bag)  # another company's paper, a cancelled one, one dated after the bid
    # time and money of the condition no check read. A guarded row is taken apart first (single.py) and each condition comes here on its own:
    # done for the whole sentence it would stop a Meets before its second condition was looked at
    if basis != "declaration" and (crit.get("_only") or not ctx.llm.enabled or getattr(ctx.llm, "unguarded", "")):
        parts += unread.unread_parts(crit, types, parts)
    unchecked = checks.unchecked_parts(crit, types)  # conditions with no automatic check are shown, never skipped
    parts += staff.still_unchecked(parts, unchecked) if ctx.staff_rows else unchecked
    review = checks.classification_notes(crit, types)  # wording and category disagree: say so
    if review and parts:
        target = next((p for p in parts if not p.get("formality")), parts[0])
        target["needs_review"] = list(target.get("needs_review") or []) + review
    if set(types) & {"similar_experience", "compliance_experience"}:
        parts += checks.any_n_proof_parts(ctx, crit)  # 'any two of these proofs': N kinds must exist in PMS
    if any(p.get("verdict") == "Meets" for p in parts):  # no Meets while a named proof kind is absent from PMS
        named = {p["part"] for p in parts}
        norm = lambda t: (t or "").lower().replace("license", "licence")  # noqa: E731
        parts += [x for x in checks.missing_proof_parts(ctx, crit, types) if x["part"] not in named
                  and not any(norm(x["part"].split(": ", 1)[-1]) in norm(p.get("part")) for p in parts)]
    for p in parts:  # Does Not Meet only from a check whose type the requirement's own words ask for
        if p.get("verdict") == "Does Not Meet" and not checks.type_matches(p.get("check_type") or "", crit):
            p["verdict"] = UTV
            p["explanation"] = (f"not used: a {p.get('check_type')} check is not what this requirement asks for. "
                                + p["explanation"])
            p["noncompliance_evidence_ids"] = []
            p.setdefault("needs_review", []).append(f"Does Not Meet from a {p.get('check_type')} check that the "
                                                    "requirement does not ask for was set aside")
    parts = checks.facility_certificate_parts(crit, parts)  # certificates asked of a proposed DC / DRC / facility
    if "certification" in types:  # the bidder must host from a graded data centre: a client's hosting paper is partial proof
        try:
            parts += services.graded_hosting_parts(ctx, crit, bag)
        except PMSError as error:
            notes.append(f"past hosting could not be searched: {error}")
    try:  # only the bidder's own product is accepted, but a client's paper names another company behind it
        parts += services.other_provider_parts(ctx, crit, bag)
    except PMSError as error:
        notes.append(f"client papers could not be searched for another provider: {error}")
        parts += services.provider_not_searched(crit, error)
    holder = checks.condition_holder(crit)
    if holder:  # whose condition: a third party's is never decided from the bidder's own documents
        parts = checks.third_party_parts(crit, parts, holder)
    if ctx.bid_date is None:  # never a silent 'today': every part that needed the bid date says so
        for p in parts:
            if p.get("check_type") == "certification":
                ctx.bid_date_review(p, f"certificate validity was checked against the run date "
                                       f"{date.today().isoformat()} instead")
            if p.get("check_type") == "years_in_business" and not P.as_on_date(crit.get("requirement") or "")[0]:
                ctx.bid_date_review(p, "years in business need a reference date")
    paper_lines: list[dict[str, Any]] = []
    if basis != "declaration" and any(not p.get("formality") for p in parts):
        try:
            paper_lines, shown = papers.paper_report(ctx, crit, parts, bag)  # every paper the row names: found or not
            parts += [shown] if shown else []
        except PMSError as error:
            notes.append(f"papers named by the row could not be listed: {error}")
    flags = []
    if set(types) & {"legal_entity", "tax_registration", "local_presence"}:
        flags = ctx.id_flags  # filled by the identity cross-check before the criteria run
    with ctx.stage("template_check"):
        cited = {i for p in parts for i in p.get("evidence_ids", [])}
        ctx.annotate_templates([e for e in bag.items if e["id"] in cited])
    scan_notes(parts, bag, asks_value=bool(min_value(experience_text(crit))))
    if basis != "declaration" and any(not p.get("formality") for p in parts):
        parts += checks.demanded_papers(ctx, crit, parts)
    checks.only_if_available(crit, parts)
    verdict = finalize(crit, parts, bag.items, basis=basis, actions=actions, flags=flags, not_used=bag.not_used)
    verdict["proof_papers"] = paper_lines
    checks.carry_variants(crit, verdict)  # extraction's conflicting versions and its review flag reach the verdict
    verdict["condition_holder"] = holder or "bidder"
    if crit.get("estimate_note") and "requirement" in verdict:
        verdict["requirement"] = original_requirement  # the row as extracted; the rupee figures are in the explanation
    verdict["template_checks"] = [
        {"pms_doc_id": d, "file_name": r.get("file_name"), "level": r["level"], "note": r["note"],
         "signals": r["signals"], "pages_scanned": r["pages_scanned"]}
        for d, r in sorted(ctx._templates.items())
        if r["level"] != "clean" and d in {e.get("pms_doc_id") for e in bag.items}]
    verdict["classified_by"] = how
    verdict["pms_findings"] = notes
    # documents read for this criterion that gave no verified evidence at all
    with_evidence = {e.get("pms_doc_id") for e in bag.items}
    for c in retrieval.get("candidates") or []:
        if c.get("pms_doc_id") not in with_evidence:
            verdict["considered_not_used"].append({
                "pms_doc_id": c.get("pms_doc_id"), "file_name": c.get("file_name"),
                "document_type": c.get("document_type"), "project_title": c.get("project"),
                "reason": "candidate read; no verified fact relevant to the requirement"})
    verdict["trace"] = {"retrieval": retrieval, "rejected_quotes": bag.rejected,
                        "parts": [{"part": p["part"], **p.pop("trace", {})} for p in verdict["parts"]]}
    verdict["seconds"] = round(time.monotonic() - started, 2)
    if flags and verdict["verdict"] != UTV:
        verdict["explanation"] += " ID mismatches on company documents are flagged below; the issuing authority's " \
                                  "certificate is used."
    return verdict


def _fact_counts(results: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in results:
        for e in (r.get("evidence") or []) + (r.get("considered_not_used") or []):
            st = (e.get("fact_check") or {}).get("status")
            if st:
                out[st] = out.get(st, 0) + 1
    return out


def run(rubric_path: Path, out_dir: Path, *, use_llm: bool = True, only: list[str] | None = None,
        replay_dirs: list[Path] | None = None, offline: bool = False, pms: ReadOnlyPMS | None = None,
        llm: QualifyLLM | None = None, tender_id: str | None = None, block: str | None = None) -> dict[str, Any]:
    t0 = time.monotonic()
    tender_id, tender_id_source = link.resolve_tender_id(rubric_path, tender_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    raw, rubric = link.read_rubric(rubric_path)  # hashed and parsed from the same bytes
    meta = rubric.get("tender_meta") or {}
    bid_text = meta.get("final_submission_date") or meta.get("original_submission_date") or ""
    bid_date = P.amended_bid_date(parse_bid_date(bid_text), rubric.get("corrigenda_changes"))  # latest extension wins
    pms = pms or ReadOnlyPMS(out_dir / "pms_cache", offline=offline, replay_dirs=replay_dirs)
    pms = staff.OwnStaff(pms, staff.staff_of_others(rubric)) if block else pms  # DECISIONS 20
    llm = llm or QualifyLLM(enabled=use_llm)
    ctx = Ctx(pms, llm, bid_date, meta)
    criteria = load_criteria(rubric, only, block)
    ctx.rows = load_criteria(rubric)
    ctx.staff_rows = load_criteria(rubric, None, block) if block else []  # one person fills one role over all of them
    ctx.ambiguities = [a for a in rubric.get("ambiguities") or [] if isinstance(a, dict)]
    with ctx.stage("identity"):
        try:
            checks.id_crosscheck(ctx)
        except Exception as error:  # noqa: BLE001 - a cross-check failure must not stop the run
            ctx.id_flags = [f"ID cross-check failed: {error}"]
    results = []
    for crit in criteria:
        fingerprint = link.criterion_fingerprint(crit)  # of the row as extracted, before anything reads it
        deleted = checks.deleted_by_corrigendum(crit, rubric.get("corrigenda_changes"))
        if deleted:  # shown as deleted by the corrigendum, never judged
            where = " ".join(str(x) for x in (deleted.get("source_file"), deleted.get("page")) if x)
            r = finalize({**crit, "check_types": ["deleted"]}, [part(
                crit.get("title") or "Requirement", "other", UTV,
                f"deleted by corrigendum{' (' + where + ')' if where else ''}: {deleted['why']}; not judged",
                decided_by="rule")], [])
            r["basis"], r["deleted_by_corrigendum"] = "deleted_by_corrigendum", deleted
            r["actions"] = []
            r["criterion_fingerprint"] = fingerprint
            results.append(kinds.label(r))
            continue
        try:
            if block:
                staff.whose(ctx, crit)
            got = evaluate(ctx, crit)
            results.append(staff.with_marks(ctx, crit, got, rubric.get("tq_criteria") or [], evaluate) if block else got)
        except Exception as error:  # noqa: BLE001 - one criterion failing is reported, never turned into a verdict
            results.append(finalize(crit, [part(crit.get("title") or "Requirement", "other", UTV,
                                                f"evaluation failed: {type(error).__name__}: {error}",
                                                decided_by="none", gaps=["evaluation error"])], []))
            results[-1]["error"] = f"{type(error).__name__}: {error}"
            results[-1] = kinds.label(results[-1])
        results[-1]["criterion_fingerprint"] = fingerprint
    with ctx.stage("identity"):  # rerun over every company document read during the run
        flags = checks.id_crosscheck(ctx)
    for r in results:
        if set(r.get("check_types") or []) & {"legal_entity", "tax_registration", "local_presence"}:
            r["flags"] = flags
    summary: dict[str, int] = {}
    for r in results:
        summary[r["verdict"]] = summary.get(r["verdict"], 0) + 1
    formalities = sum(1 for r in results if r.get("basis") == "declaration")
    if formalities:  # declarations/formalities are Unable to Verify by policy; count them apart from evidence gaps
        summary["of which declarations/formalities"] = formalities
    identity = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in ctx.identity.items()}
    verdicts = {
        "schema_version": SCHEMA_VERSION,
        "mode": "hybrid" if llm.enabled else "rules_only",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "tender": {"title": meta.get("title"), "authority": meta.get("authority"),
                   "reference_no": meta.get("reference_no"), "rubric": str(rubric_path),
                   "bid_date": bid_date.isoformat() if bid_date else None, "bid_date_source": bid_text},
        "extraction": link.extraction_block(raw, rubric, rubric_path, tender_id=tender_id,
                                            tender_id_source=tender_id_source, only=only) | ({"block": block} if block else {}),
        "company": identity,
        "id_crosscheck": flags,
        "summary": summary,
        "criteria": results,
    }
    pms.close()
    llm.close()
    metrics = {
        "mode": verdicts["mode"],
        "total_seconds": round(time.monotonic() - t0, 2),
        "stages_seconds": {k: round(v, 2) for k, v in ctx.stage_seconds.items()},
        "per_criterion_seconds": {r["id"]: r.get("seconds") for r in results},
        "llm": llm.metrics(),
        "pms": {**pms.stats, "seconds": round(pms.stats["seconds"], 2)},
        "evidence_items": sum(len(r.get("evidence") or []) for r in results),
        "rejected_quotes": sum(len((r.get("trace") or {}).get("rejected_quotes") or []) for r in results),
        "considered_not_used": sum(len(r.get("considered_not_used") or []) for r in results),
        "needs_review": [r["id"] for r in results if r.get("needs_review")],
        "consistency_forced": sum(1 for r in results for p in r.get("parts") or [] if p.get("consistency") == "forced"),
        "template_flags": {lvl: sorted({t["file_name"] for r in results for t in r.get("template_checks") or []
                                        if t["level"] == lvl}) for lvl in ("template", "warning")},
        "fact_check": _fact_counts(results),
    }
    write_outputs(out_dir, verdicts, metrics)
    return {"verdicts": verdicts, "metrics": metrics, "out_dir": str(out_dir)}
