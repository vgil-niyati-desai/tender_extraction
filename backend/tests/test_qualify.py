"""Evidence matching (backend/app/qualify): rules, verdict policy, quote verification, read-only PMS client.

Fixtures in fixtures/qualify are real PMS ``doc`` responses (company certificates). No test touches the network:
PMS goes through an httpx.MockTransport and LLMThing is switched off or mocked.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from backend.app.qualify import patterns as P
from backend.app.qualify.checks import classify
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.experience import (assess, check_experience, govt_exclusion, lookback_start,
                                              parse_attributes, required_years, validate_options)
from backend.app.qualify.alternatives import split_rule
from backend.app.qualify.facts import check_fact, check_items
from backend.app.qualify.policy import NEGATIVE
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.pms_client import PMSError, PMSWriteRefused, ReadOnlyPMS, check_read, pages_of
from backend.app.qualify.policy import DNM, MEETS, PARTIAL, UTV, enforce_part, finalize
from backend.app.qualify.quotes import verify_quote
from backend.app.qualify.rules import certificate_verdict, turnover_verdict, years_between, years_in_business

FIX = Path(__file__).parent / "fixtures" / "qualify"
BID = date(2026, 12, 2)


def _pages(name: str) -> dict[int, str]:
    return pages_of(json.loads((FIX / name).read_text(encoding="utf-8")))


def _cfg(tmp_path: Path) -> Path:
    path = tmp_path / "cli.json"
    path.write_text(json.dumps({"url": "http://127.0.0.1:9/api", "token": "pms-test-token-not-real"}))
    return path


# ---------------------------------------------------------------- read-only PMS client


@pytest.mark.parametrize("command", ["research-add", "rfp-upload", "report", "decide", "research_add", "upload",
                                     "../admin", "doc/../decide", ""])
def test_pms_client_refuses_write_and_unknown_commands_before_any_network(tmp_path, command):
    seen = []
    pms = ReadOnlyPMS(tmp_path / "c", config_path=_cfg(tmp_path),
                      transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, json={})))
    with pytest.raises(PMSWriteRefused):
        pms.get(command, id="x")
    assert seen == []


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "post"])
def test_pms_client_refuses_every_non_get_method(tmp_path, method):
    seen = []
    pms = ReadOnlyPMS(tmp_path / "c", config_path=_cfg(tmp_path),
                      transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, json={})))
    with pytest.raises(PMSWriteRefused):
        pms.request(method, "company")
    for fn in (pms.post, pms.put, pms.patch, pms.delete):
        with pytest.raises(PMSWriteRefused):
            fn("/agent/report", json={"x": 1})
    with pytest.raises(PMSWriteRefused):
        check_read("company", {}, method)
    with pytest.raises(PMSWriteRefused):
        check_read("company", {"bad key!": 1})
    assert seen == []


def test_pms_client_sends_only_get_agent_reads_with_the_cli_user_agent_and_caches(tmp_path):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"count": 1, "results": [{"id": "d1"}]})

    pms = ReadOnlyPMS(tmp_path / "c", config_path=_cfg(tmp_path), transport=httpx.MockTransport(handler),
                      min_interval=0)
    assert pms.get("search", q="web portal", limit=5)["count"] == 1
    assert pms.get("search", q="web portal", limit=5)["count"] == 1  # second time from the cache
    assert len(seen) == 1
    req = seen[0]
    assert req.method == "GET" and req.url.path == "/api/agent/search"
    assert dict(req.url.params) == {"q": "web portal", "limit": "5"}
    assert "pms-cli" in req.headers["user-agent"] and req.headers["authorization"] == "Bearer pms-test-token-not-real"
    cached = list((tmp_path / "c").glob("search__*.json"))
    assert len(cached) == 1 and "pms-test-token-not-real" not in cached[0].read_text()
    assert pms.stats["network_calls"] == 1 and pms.stats["cache_hits"] == 1


def test_pms_client_offline_replays_a_cache_and_never_calls_the_network(tmp_path):
    first = ReadOnlyPMS(tmp_path / "a", config_path=_cfg(tmp_path), min_interval=0,
                        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"projects": []})))
    first.get("projects", limit=500)
    second = ReadOnlyPMS(tmp_path / "b", offline=True, replay_dirs=[tmp_path / "a"], config_path=_cfg(tmp_path),
                         transport=httpx.MockTransport(lambda r: pytest.fail("network call in offline mode")))
    assert second.get("projects", limit=500) == {"projects": []}
    assert second.stats["replayed"] == 1
    with pytest.raises(PMSError):
        second.get("company", full=1)


def test_pages_of_accepts_dict_and_list_shapes_and_skips_cut_pages():
    assert pages_of({"pages": {"1": "a", "2": "[cut: ask for this page with pages=]"}}) == {1: "a"}
    assert pages_of({"pages_available": [3, 4], "pages": ["x", "y"]}) == {3: "x", 4: "y"}
    assert pages_of({"pages": [{"page": 2, "text": "z"}]}) == {2: "z"}


# ---------------------------------------------------------------- deterministic patterns + rules


def test_turnover_tables_in_both_layouts_from_real_ca_certificates():
    rows = P.turnover_table(_pages("ca_turnover_rows.json")[1])
    assert [(r["fy"], r["amount"]) for r in rows] == [("2022-23", 584839949.0), ("2023-24", 614639455.0),
                                                      ("2024-25", 1201435081.0)]
    cols = P.turnover_table(_pages("ca_turnover_columns.json")[1])  # years as columns, 'Annual Turnover' row
    assert [(r["fy"], r["amount"]) for r in cols] == [("2022-23", 584839949.0), ("2023-24", 614639455.0),
                                                      ("2024-25", 1201435081.0)]
    assert cols[0]["layout"] == "columns"  # not the 'Total Assets' row that follows the header


def test_fy_window_explicit_or_relative_to_the_bid_date():
    req = "average annual turnover of at least ₹ 50 lacs during the last Three financial years (2022–23 to 2024–25)"
    assert P.required_fy_window(req, BID)[0] == ["2022-23", "2023-24", "2024-25"]
    assert P.required_fy_window("in the last three financial years", BID)[0] == ["2023-24", "2024-25", "2025-26"]
    assert P.required_fy_window("in the last three financial years", date(2026, 2, 10))[0] == \
        ["2022-23", "2023-24", "2024-25"]
    assert P.required_amount_inr(req, {"min_value": 50, "unit": "INR_Lacs"}) == 5_000_000


def _cert(name, values, issued=None):
    return {"name": name, "issued": issued, "values": values, "ev": {fy: f"{name}/{fy}" for fy in values}}


def test_turnover_rule_prefers_the_certificate_covering_the_exact_window():
    window = ["2022-23", "2023-24", "2024-25"]
    certs = [_cert("old", {"2021-22": 4e8, "2022-23": 5.8e8, "2023-24": 6.1e8}),
             _cert("exact", {"2022-23": 5.8e8, "2023-24": 6.1e8, "2024-25": 1.2e9})]
    res = turnover_verdict(window, 5e6, True, certs)
    assert res["verdict"] == MEETS and res["evidence_ids"] == ["exact/2022-23", "exact/2023-24", "exact/2024-25"]
    assert not res["fixable"]


def test_turnover_rule_combines_certificates_with_a_fix_note_and_flags_a_missing_year():
    window = ["2022-23", "2023-24", "2024-25"]
    combined = turnover_verdict(window, 5e6, True, [_cert("a", {"2022-23": 5.8e8, "2023-24": 6.1e8}),
                                                    _cert("b", {"2024-25": 1.2e9})])
    assert combined["verdict"] == MEETS and combined["fixable"]  # ask the CA for one certificate
    missing = turnover_verdict(window, 5e6, True, [_cert("a", {"2022-23": 5.8e8, "2023-24": 6.1e8})])
    assert missing["verdict"] == PARTIAL and "2024-25" in missing["explanation"]


def test_turnover_rule_below_threshold_is_positive_non_compliance_but_no_figures_is_unable_to_verify():
    window = ["2022-23", "2023-24", "2024-25"]
    low = turnover_verdict(window, 5e7, True, [_cert("a", {"2022-23": 1e7, "2023-24": 2e7, "2024-25": 3e7})])
    assert low["verdict"] == DNM and len(low["noncompliance"]) == 3
    nothing = turnover_verdict(window, 5e7, True, [])
    assert nothing["verdict"] == UTV


def test_certificate_facts_from_both_iso_layouts():
    jpg = P.certificate_facts(_pages("iso9001_jpg.json")[1])
    assert (jpg["standards"][0]["family"], jpg["standards"][0]["version"]) == ("9001", "2015")
    assert jpg["certificate_number"] == "IN58347A"
    assert jpg["dates"]["recertification_due"]["date"] == date(2027, 10, 25)
    assert jpg["dates"]["surveillance_or_expiry"]["date"] == date(2026, 10, 25)
    pdf = P.certificate_facts(_pages("iso27001_2022.json")[1])  # dates listed before their labels
    assert pdf["standards"][0]["version"] == "2022"
    assert pdf["dates"]["issued"]["date"] == date(2026, 8, 18)
    assert pdf["dates"]["recertification_due"]["date"] == date(2027, 10, 25)


def _held(family, version, until, issued=date(2026, 1, 1), surveillance=None, number="X1"):
    return {"family": family, "version": version, "valid_until": until, "issued": issued,
            "surveillance": surveillance, "certificate_number": number}


def test_certificate_equivalence_newer_version_meets_with_a_note_after_the_transition():
    res = certificate_verdict("27001", "2013", [_held("27001", "2022", date(2027, 10, 25))], BID)
    assert res["verdict"] == MEETS and "supersedes" in res["notes"][0]
    # issued before the early bid date, so only the version question is tested (a certificate first issued after the
    # bid date is Unable to Verify on its own: see test_a_certificate_edition_issued_after_the_bid_date_...)
    early = certificate_verdict("27001", "2013", [_held("27001", "2022", date(2027, 10, 25), issued=date(2023, 1, 1))],
                                date(2024, 6, 1))
    assert early["verdict"] == PARTIAL  # before the transition ended, :2013 was still certifiable
    older = certificate_verdict("9001", "2015", [_held("9001", "2008", date(2027, 1, 1))], BID)
    assert older["verdict"] == PARTIAL


def test_certificate_validity_on_the_bid_date():
    expired = certificate_verdict("9001", "2015", [_held("9001", "2015", date(2026, 6, 8))], BID)
    assert expired["verdict"] == UTV and "expired on 2026-06-08" in expired["explanation"] and "may be missing from PMS" in expired["explanation"]  # rule 14
    renewed = certificate_verdict("9001", "2015", [_held("9001", "2015", date(2026, 6, 8)),
                                                   _held("9001", "2015", date(2027, 10, 25), date(2026, 10, 31))], BID)
    assert renewed["verdict"] == MEETS and renewed["chosen"]["valid_until"] == date(2027, 10, 25)
    unknown = certificate_verdict("9001", "2015", [_held("9001", "2015", None)], BID)
    assert unknown["verdict"] == PARTIAL
    absent = certificate_verdict("9001", "2015", [_held("27001", "2022", date(2027, 1, 1))], BID)
    assert absent["verdict"] == UTV and not absent["noncompliance"]
    # the audit / expiry date counts, not the end of the three-year cycle; a later edition of the same number covers it
    first = {**_held("9001", "2015", date(2026, 10, 25), date(2025, 11, 1)), "cycle_end": date(2027, 10, 25),
             "initial": date(2024, 10, 26)}
    due = certificate_verdict("9001", "2015", [first], BID)
    assert due["verdict"] == UTV and "2026-10-25" in due["explanation"] and not due["noncompliance"]
    nxt = {**first, "valid_until": date(2027, 10, 25), "issued": date(2026, 10, 31)}
    assert certificate_verdict("9001", "2015", [first, nxt], BID)["verdict"] == MEETS
    between = certificate_verdict("9001", "2015", [first, nxt], date(2026, 10, 28))
    assert between["verdict"] == PARTIAL and "audit was passed in time is not shown" in between["explanation"]
    # the copy issued by the bid date is the one used, though a later one runs longer; a later copy alone says so
    used = certificate_verdict("9001", "2015", [first, nxt], date(2026, 5, 1))
    assert used["verdict"] == MEETS and used["chosen"]["issued"] == date(2025, 11, 1) and not used["notes"]
    only_later = certificate_verdict("9001", "2015", [nxt], date(2026, 5, 1))
    assert only_later["verdict"] == PARTIAL and "dated 2026-10-31, after the bid date" in only_later["explanation"]  # rule 14
    over = {**first, "cycle_end": date(2026, 11, 1)}
    assert certificate_verdict("9001", "2015", [over], BID)["verdict"] == UTV


def test_years_in_business_from_the_incorporation_date():
    inc = P.incorporation_dates(_pages("incorporation.json")[1])
    assert inc and inc[0]["date"] == date(1997, 9, 12)  # 'TWELFTH day of SEPTEMBER NINETEEN NINETY SEVEN'
    assert P.incorporation_dates(_pages("pan_card.json")[1])[0]["date"] == date(1997, 9, 12)
    assert years_in_business(date(1997, 9, 12), BID, 5)[0] == MEETS
    assert years_in_business(date(2023, 1, 1), BID, 5)[0] == DNM
    assert abs(years_between(date(2021, 12, 2), BID) - 5.0) < 0.01


def test_gst_certificate_body_and_the_pan_card_gstin_trap():
    gst = P.gst_certificate(_pages("gst_reg06.json")[1])
    assert gst["gstin"] == "27AAACV5098G1Z1" and gst["state"] == "Maharashtra"
    assert gst["constitution"] == "Public Limited Company"
    pan_page = _pages("pan_card.json")[1]
    assert P.pan_from_card(pan_page)["pan"] == "AAACV5098G"
    # the PAN card's letterhead prints a different GSTIN: it is reported, never picked as the company's GSTIN
    assert [m["value"] for m in P.gstin_mentions(pan_page)] == ["27AACV0598G1Z1"]
    assert P.gst_certificate(pan_page) is None


def test_id_crosscheck_flags_letterhead_variants():
    from backend.app.qualify.rules import gstin_pan_consistent, id_variants

    flags = id_variants("27AAACV5098G1Z1", [{"value": "27AACV0598G1Z1", "file_name": "PAN.pdf", "page": 1},
                                            {"value": "27AAACV5098G1Z1", "file_name": "GST.pdf", "page": 1}], "GSTIN")
    assert len(flags) == 1 and "PAN.pdf" in flags[0]
    assert gstin_pan_consistent("27AAACV5098G1Z1", "AAACV5098G")
    assert not gstin_pan_consistent("27AACV0598G1Z1", "AAACV5098G")


# ---------------------------------------------------------------- quote verification


def test_quotes_are_verified_against_the_page_and_relocated_to_the_right_page():
    pages = {1: "intro", 2: _pages("ca_turnover_rows.json")[1]}
    ok = verify_quote("2024-2025\nINR\n-\n1,20,14,35,081/-", pages, "ca.pdf", claimed_page=1)
    assert ok["verified"] and ok["page"] == 2
    fuzzy = verify_quote("This certificate is issued at the request of the management of the Company for tender "
                         "submission purposes", pages)
    assert fuzzy["verified"]
    made_up = verify_quote("The company completed a 1,000 page university website with CMS migration", pages)
    assert not made_up["verified"]


def test_evidence_bag_drops_unverified_llm_quotes():
    bag = EvidenceBag("PQ-5")
    meta = {"_id": "d1", "file_name": "wo.pdf", "document_type": "Work Order"}
    pages = {1: "Work order for design and development of the web portal for MAGNET project, Pune."}
    good = bag.add_quote(meta, pages, "design and development of the web portal for MAGNET project", fact="web portal",
                         supports="website", extracted_by="llm", page=1)
    bad = bag.add_quote(meta, pages, "1,000 page university website migrated to Drupal CMS", fact="invented",
                        supports="scale", extracted_by="llm", page=1)
    assert good == "PQ-5/E1" and bad is None
    assert len(bag.items) == 1 and len(bag.rejected) == 1


# ---------------------------------------------------------------- verdict policy


def _ev(i, verified=True):
    return {"id": i, "quote_verified": verified, "extracted_by": "pattern"}


def test_missing_evidence_is_unable_to_verify_never_does_not_meet():
    p = enforce_part({"part": "x", "verdict": DNM, "evidence_ids": [], "noncompliance_evidence_ids": []}, [])
    assert p["verdict"] == UTV
    p = enforce_part({"part": "x", "verdict": DNM, "evidence_ids": ["E1"], "noncompliance_evidence_ids": ["E1"]},
                     [_ev("E1", verified=False)])
    assert p["verdict"] == UTV  # an unverified quote cannot prove non-compliance
    p = enforce_part({"part": "x", "verdict": DNM, "evidence_ids": ["E1"], "noncompliance_evidence_ids": ["E1"]},
                     [_ev("E1")])
    assert p["verdict"] == DNM
    p = enforce_part({"part": "x", "verdict": MEETS, "evidence_ids": ["E9"]}, [_ev("E1")])
    assert p["verdict"] == UTV  # Meets needs verified evidence too


def test_parts_combine_and_declarations_are_unable_to_verify_with_an_action():
    crit = {"id": "PQ-2", "title": "t", "requirement": "r"}
    mixed = finalize(crit, [{"part": "entity", "verdict": MEETS, "evidence_ids": ["E1"], "decided_by": "rule"},
                            {"part": "experience", "verdict": UTV, "evidence_ids": [], "decided_by": "none"}], [_ev("E1")])
    assert mixed["verdict"] == PARTIAL and mixed["decided_by"] == "rule"
    none = finalize(crit, [{"part": "a", "verdict": UTV, "evidence_ids": []}], [])
    assert none["verdict"] == UTV and none["basis"] == "no_evidence" and none["decided_by"] == "none"
    decl = finalize(crit, [{"part": "blacklisting", "verdict": MEETS, "evidence_ids": ["E1"]}], [_ev("E1")],
                    basis="declaration")
    assert decl["verdict"] == UTV and decl["basis"] == "declaration"
    assert "bidder self-declaration/affidavit required" in decl["actions"]


def test_classification_is_deterministic_for_known_categories():
    assert classify({"category": "turnover", "requirement": "x"}) == (["turnover"], "rule")
    assert classify({"category": "legal_entity", "requirement": "Private Limited ... With minimum 5 years of "
                                                                "experience in Website Design"})[0] == \
        ["legal_entity", "similar_experience"]
    assert classify({"category": "spec_compliance", "requirement": "Experience in implementation of WCAG"})[0] == \
        ["compliance_experience"]
    assert classify({"category": "other", "title": "Bid Validity",
                     "requirement": "Bids shall remain valid for a period of 120 days"})[0] == ["declaration"]
    assert classify({"category": "other", "title": "Odd", "requirement": "something else"}) == (["other"], "default")


def test_experience_without_llm_is_unable_to_verify_and_makes_no_llm_call(tmp_path):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/projects"):
            return httpx.Response(200, json={"projects": [{"id": "p1", "title": "Web portal for MAGNET", "client": "PMU",
                                                           "documents": []}]})
        if request.url.path.endswith("/project"):
            return httpx.Response(200, json={"documents": [{"id": "d1", "document_type": "LOI",
                                                            "file_name": "loi.pdf", "document_date": "2022-05-09"}]})
        return httpx.Response(200, json={"results": []})

    pms = ReadOnlyPMS(tmp_path / "c", config_path=_cfg(tmp_path), transport=httpx.MockTransport(handler), min_interval=0)
    llm = QualifyLLM(enabled=False, unguarded="test of the rules alone")
    ctx = Ctx(pms, llm, BID, {})
    crit = {"id": "PQ-4", "requirement": "Experience in developing websites for educational institutes during last "
                                         "five years", "search_keywords": ["website"]}
    parts, info = check_experience(ctx, crit, EvidenceBag("PQ-4"), "similar_experience")
    assert [p["verdict"] for p in parts] == [UTV] and info["candidates"]
    assert llm.calls == [] and all("/agent/" in c for c in calls)
    assert lookback_start(crit["requirement"], BID) == date(2021, 12, 2)


def test_a_pms_failure_in_one_check_type_leaves_the_other_parts_standing(tmp_path, monkeypatch):
    from backend.app.qualify import pipeline

    def entity(ctx, crit, bag):
        ev = bag.add_quote({"_id": "inc"}, {1: "Constitution of Business Public Limited Company"},
                           "Constitution of Business Public Limited Company", fact="Public Limited Company",
                           supports="entity", extracted_by="pattern", page=1)
        return {"part": "entity", "check_type": "legal_entity", "verdict": MEETS, "explanation": "", "evidence_ids": [ev],
                "decided_by": "rule"}

    def experience(ctx, crit, bag, t):
        raise PMSError("offline: no cached PMS response for project")

    monkeypatch.setattr(pipeline.checks, "check_legal_entity", entity)
    monkeypatch.setattr(pipeline, "check_experience", experience)
    ctx = Ctx(None, QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    out = pipeline.evaluate(ctx, {"id": "PQ-2", "category": "legal_entity", "requirement": "Private Limited ... "
                                  "With minimum 5 years of experience in Website Design"})
    assert [p["verdict"] for p in out["parts"]] == [MEETS, UTV] and out["verdict"] == PARTIAL


def test_compare_two_runs_side_by_side(tmp_path):
    from backend.app.qualify.report import compare, write_outputs

    def run(name, mode, verdict, by, extracted):
        ev = [{"id": "PQ-2/E1", "quote_verified": True, "extracted_by": extracted, "file_name": "cc.pdf", "page": 1,
               "fact": "web portal completed"}]
        crit = {"id": "PQ-2", "title": "Experience", "verdict": verdict, "decided_by": by, "confidence": "medium",
                "explanation": "", "parts": [{"part": "x", "verdict": verdict, "evidence_ids": ["PQ-2/E1"]}],
                "evidence": ev}
        v = {"mode": mode, "generated_at": "t", "tender": {}, "summary": {verdict: 1}, "criteria": [crit]}
        m = {"total_seconds": 1.0, "llm": {"calls": 3 if mode == "hybrid" else 0}, "pms": {"network_calls": 1,
             "cache_hits": 0, "replayed": 0}}
        d = tmp_path / name
        d.mkdir()
        write_outputs(d, v, m)
        return d

    a = run("a", "hybrid", MEETS, "rule+llm", "llm")
    b = run("b", "rules_only", UTV, "none", "pattern")
    md, data = compare(a, b)
    assert "LLMThing changed 1 of 1 verdicts" in data["summary"] and "PQ-2 Unable to Verify -> Meets" in data["summary"]
    assert data["rows"][0]["llm_only_evidence"] == ["cc.pdf p.1: web portal completed"]
    assert "| PQ-2 |" in md and (a / "report.md").is_file()



# ---------------------------------------------------------------- experience: judge reading -> verdict in code
# (fix 1 one consistent verdict, fix 2 quote-backed dates, fix 3 alternatives, fix 5 used vs considered)


def _project_bag(*projects):
    """projects: (pid, doc_type, [(date iso, role)]). Returns the bag and {pid: llm evidence id}."""
    bag, ids = EvidenceBag("PQ-X"), {}
    for pid, doc_type, dates in projects:
        meta = {"_id": f"d-{pid}", "file_name": f"{pid}.pdf", "document_type": doc_type}
        lines = [f"design and development of the web portal for client {pid} completed"] + \
                [f"Ref No.: 1 Dated- {d[8:10]}.{d[5:7]}.{d[0:4]}" for d, _ in dates]
        pages = {1: "\n".join(lines)}
        ids[pid] = bag.add_quote(meta, pages, f"design and development of the web portal for client {pid}",
                                 fact="web portal design and development", supports="website", extracted_by="llm",
                                 page=1, values={"project_id": pid})
        for d, role in dates:
            bag.add_quote(meta, pages, f"Ref No.: 1 Dated- {d[8:10]}.{d[5:7]}.{d[0:4]}", fact=f"{role} date {d}",
                          supports="dates", extracted_by="pattern", page=1,
                          values={"project_id": pid, "date": d, "role": role, "document_type": doc_type})
    return bag, ids


def _reading(*projects, attrs=None):
    """projects: (name, evidence id, kind, shows, options_shown)."""
    attrs = attrs or [{"n": 1, "text": "Type of work: website design and development", "core": True}]
    return {"attributes": attrs, "summary": "free text from the judge: lacks proof of 5 years",
            "projects": [{"project": name, "evidence_ids": [eid], "work_type": kind, "shows": shows,
                          "options_shown": opts or {}, "reason": "r", "client_type": ct}
                         for name, eid, kind, shows, opts, *rest in projects for ct in [rest[0] if rest else "unknown"]]}


def test_look_back_window_uses_quote_backed_dates_only():
    bag, ids = _project_bag(("old", "Completion Certificate", [("2019-12-23", "end")]), ("nodate", "Completion Certificate", []))
    text = "websites during last five years"
    old = assess(text, _reading(("old", ids["old"], "same", [1], None)), bag, window=date(2021, 12, 2), bid_date=BID,
                 years_n=None, proof=None, alts=None)
    assert old["verdict"] == UTV and "before the look-back start" in str(old["assessments"][0]["caveats"])
    nodate = assess(text, _reading(("nd", ids["nodate"], "same", [1], None)), bag, window=date(2021, 12, 2),
                    bid_date=BID, years_n=None, proof=None, alts=None, pms_dates={"nodate": "2024-01-01"})
    # no date on any paper: possible, never proven, and only because the unverified record date fits; said for review
    assert nodate["verdict"] == PARTIAL and "unverified" in str(nodate["needs_review"])
    unknown = assess(text, _reading(("nd", ids["nodate"], "same", [1], None)), bag, window=date(2021, 12, 2),
                     bid_date=BID, years_n=None, proof=None, alts=None, pms_dates={"nodate": "2019-01-01"})
    assert unknown["verdict"] == UTV and "date not shown in the documents" in str(unknown["assessments"][0]["caveats"])


def test_project_status_rules_and_used_vs_not_used_evidence():
    bag, ids = _project_bag(("loi", "LOI", [("2022-05-09", "award")]), ("cc", "Completion Certificate", []),
                            ("erp", "Work Order", []))
    two = [{"n": 1, "text": "work", "core": True}, {"n": 2, "text": "CMS implementation", "core": False}]
    r = assess("websites", _reading(("loi", ids["loi"], "same", [1, 2], None)), bag, window=None, bid_date=BID,
               years_n=None, proof="with the completion certificates", alts=None)
    assert r["verdict"] == PARTIAL and r["decided_by"] == "rule+llm"  # award documents only
    assert assess("websites", _reading(("cc", ids["cc"], "same", [1], None)), bag, window=None, bid_date=BID,
                  years_n=None, proof="completion certificates", alts=None)["verdict"] == MEETS
    close = assess("websites", _reading(("cc", ids["cc"], "same", [1], None), attrs=two), bag, window=None,
                   bid_date=BID, years_n=None, proof=None, alts=None)
    assert close["verdict"] == PARTIAL and any("CMS implementation" in g for g in close["gaps"])
    mixed = assess("websites", _reading(("cc", ids["cc"], "same", [1], None), ("erp", ids["erp"], "different", [1], None)),
                   bag, window=None, bid_date=BID, years_n=None, proof=None, alts=None)
    assert mixed["verdict"] == MEETS and ids["erp"] not in mixed["evidence_ids"] and ids["erp"] in mixed["not_used"]
    assert assess("websites", _reading(("x", "PQ-X/E99", "same", [1], None)), bag, window=None, bid_date=BID,
                  years_n=None, proof=None, alts=None)["verdict"] == UTV
    # finalize lists only the evidence the verdict used; the rest is considered_not_used with a reason
    out = finalize({"id": "PQ-X"}, [{"part": "w", "check_type": "similar_experience", "verdict": mixed["verdict"],
                                     "evidence_ids": mixed["evidence_ids"], "explanation": mixed["explanation"],
                                     "decided_by": "llm"}], bag.items, not_used=mixed["not_used"])
    assert {e["id"] for e in out["evidence"]} == set(mixed["evidence_ids"])
    reasons = {e["id"]: e["reason"] for e in out["considered_not_used"]}
    assert ids["erp"] in reasons and "does not count" in reasons[ids["erp"]]


def test_judge_attributes_drop_filler_and_code_checked_items():
    got = parse_attributes([{"n": 1, "text": "Type of work: websites", "core": True},
                            {"n": 2, "text": "Client type: Not specified (any)"},
                            {"n": 3, "text": "Minimum 5 years of experience", "core": True},
                            {"n": 4, "text": "Look-back period: last five years", "core": True},
                            {"n": 5, "text": "Proof: completion certificates"}])
    assert [a["n"] for a in got] == [1]
    assert required_years("With minimum 5 years of experience in Website Design") == 5


# ---------------------------------------------------------------- fix 4: facts stay within their quote


def test_fact_check_flags_added_claims_and_numbers():
    quote = "The bidder has been providing Banking, ERP and related IT services to TPDC SACCOS Ltd since 2018"
    assert check_fact("The bidder provided ERP and IT services to TPDC SACCOS", quote)["status"] == "supported"
    bad = check_fact("The bidder is developing and maintaining software for TPDC SACCOS", quote)
    assert bad["status"] == "unsupported" and "maintain" in bad["missing_terms"]
    assert check_fact("ERP services since 2016", quote)["missing_numbers"] == ["2016"]
    assert check_fact("4,597 housing societies benefitted", "In all around 4,597 no. of Co-operative Housing "
                      "Societies have been benefitted")["status"] == "supported"


class _FakeLLM:
    enabled = True

    def __init__(self, answer):
        self.answer, self.calls = answer, 0

    def json_call(self, *a, **k):
        self.calls += 1
        return self.answer


def test_check_items_rewrites_or_replaces_unsupported_facts():
    quote = "The bidder has been providing Banking, ERP and related IT services to TPDC SACCOS Ltd"
    items = [{"id": "E1", "extracted_by": "llm", "quote": quote, "fact": "developing and maintaining software"},
             {"id": "E2", "extracted_by": "llm", "quote": quote, "fact": "maintained the ERP for TPDC"},
             {"id": "E3", "extracted_by": "llm", "quote": quote, "fact": "Banking and ERP services to TPDC SACCOS"},
             {"id": "E4", "extracted_by": "pattern", "quote": "2022-2023 INR 58,48,39,949", "fact": "turnover"}]
    llm = _FakeLLM({"items": [{"id": "E1", "supported": False, "rewrite": "provides Banking, ERP and IT services"},
                              {"id": "E2", "supported": True, "rewrite": "maintained the ERP"}]})
    counts = check_items(items, llm)
    assert llm.calls == 1  # one batched call
    assert items[0]["fact"] == "provides Banking, ERP and IT services" and items[0]["fact_check"]["status"] == "rewritten"
    assert items[1]["fact_check"]["status"] == "replaced" and items[1]["fact"].startswith("Document states:")
    assert items[2]["fact_check"]["status"] == "supported" and "fact_check" not in items[3]
    assert counts == {"supported": 1, "rewritten": 1, "replaced": 1}  # the model's "supported" alone never passes
    offline = [{"id": "E1", "extracted_by": "llm", "quote": quote, "fact": "maintaining software"}]
    check_items(offline, None)
    assert offline[0]["fact_check"]["status"] == "replaced"


def test_composite_quotes_are_marked():
    bag = EvidenceBag("PQ-X")
    page = {1: "Design and Development of web Portal for the client.\nMore unrelated words here today.\n"
               "Then implementation / Customization of web pages for the users"}
    eid = bag.add_quote({"_id": "d"}, page, "Design and Development of web Portal implementation / Customization of web",
                        fact="web portal design", supports="w", extracted_by="llm", page=1)
    item = bag.items[0]
    assert eid and item["composite"] is (" … " in item["quote"])
    assert NEGATIVE.search("lacks proof of the required duration") and not NEGATIVE.search("Match: UP Beej portal.")


def test_verify_run_rechecks_quotes_facts_and_verdict_text(tmp_path):
    from backend.app.qualify.report import write_outputs
    from backend.app.qualify.verify import verify_run

    page = _pages("ca_turnover_rows.json")[1]
    ev = [{"id": "PQ-3/E1", "pms_doc_id": "d1", "file_name": "ca.pdf", "document_type": "CA Certificate", "page": 1,
           "quote": "2024-2025\nINR\n-\n1,20,14,35,081", "extracted_by": "pattern", "fact": "turnover FY 2024-25",
           "template": {"level": "clean"}},
          {"id": "PQ-3/E2", "pms_doc_id": "d1", "file_name": "ca.pdf", "document_type": "CA Certificate", "page": 1,
           "quote": "certificate is issued at the request of the management", "extracted_by": "llm",
           "fact": "the CA maintained the company's software", "template": {"level": "clean"}}]
    parts = [{"part": "turnover", "verdict": MEETS, "evidence_ids": ["PQ-3/E1"], "explanation": "average ok"},
             {"part": "segment", "verdict": MEETS, "evidence_ids": ["PQ-3/E2"], "explanation": "x", "gaps": ["no evidence of IT"]}]
    v = {"mode": "hybrid", "generated_at": "t", "tender": {}, "summary": {}, "criteria": [
        {"id": "PQ-3", "title": "t", "verdict": MEETS, "decided_by": "rule", "confidence": "high", "explanation": "",
         "parts": parts, "evidence": ev}]}
    run = tmp_path / "run"
    run.mkdir()
    write_outputs(run, v, {"total_seconds": 0, "llm": {"calls": 0}, "pms": {"network_calls": 0, "cache_hits": 0, "replayed": 0}})
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"document": {"file_name": "ca.pdf", "document_type": "CA Certificate"},
                                         "pages_available": [1], "pages": {"1": page}})

    pms = ReadOnlyPMS(tmp_path / "vc", config_path=_cfg(tmp_path), transport=httpx.MockTransport(handler), min_interval=0)
    res = verify_run(run, pms)
    c = res["counts"]
    assert c["quotes_checked"] == 2 and c["quote_on_page"] == 2 and c["file_type_match"] == 2
    assert c["llm_facts"] == 1 and c["llm_facts_within_quote"] == 0  # 'maintained' is not in the quote
    assert c["parts"] == 2 and c["parts_consistent"] == 1  # 'no evidence' on a Meets part
    # one read of the cited page, one full read for the template re-check; GET only
    assert len(res["problems"]) == 2 and all(r.method == "GET" for r in seen) and len(seen) == 2


def test_fact_check_tolerates_ocr_and_composite_gaps():
    assert check_fact("operated the e-commerce portal", "designed, developed, implemented and Operated the "
                      "E-Commerce ponal and is providing")["status"] == "supported"
    assert check_fact("API for payment gateway integration", "Design, Development & Implementation of Application "
                      "Program Interface (API) for Paytuent Gateway Integration")["status"] == "supported"
    assert check_fact("integrate the payment gateway of IndusInd Bank", "To integrate the payment … gateway of "
                      "indusind Bank … with the Software system")["status"] == "supported"
    assert check_fact("maintained the portal", "Operated the E-Commerce ponal")["status"] == "unsupported"



def test_composite_quote_fragments_are_checked_one_by_one():
    from backend.app.qualify.quotes import fragments_on_page

    page = "To\nintegrate\nthe payment and\ngateway of indusind Bank with the Software system for ease of transactions"
    assert fragments_on_page("To\nintegrate\nthe payment … gateway of indusind Bank … with the Software system", page)
    assert not fragments_on_page("To integrate … the SSO module", page)



# ---------------------------------------------------------------- round 3 policies

def test_years_run_from_the_earliest_quoted_start_of_a_matching_project_to_the_bid_date():
    upb = _pages("upbeej_reference_letter.json")[1]
    facts = P.date_facts(upb)
    assert ("2018-12-24", "start") in [(f["date"].isoformat(), f["role"]) for f in facts]
    mcdc = P.date_facts(_pages("mcdc_work_execution.json")[1])
    # the certificate's own date is a document date; the 'Ref: your letter / email dated' lines are reference dates
    assert {(f["date"].isoformat(), f["role"]) for f in mcdc} == {("2020-10-12", "document"), ("2020-04-19", "reference"),
                                                                 ("2020-10-12", "reference")}
    # PQ-2 shape: UP Beej (same, quoted start 24.12.2018), MCDC 2020, MAGNET LoI 2022 -> 7.9 years since the first
    bag, ids = _project_bag(("upb", "Client Testimonial", [("2018-12-24", "start")]),
                            ("mcdc", "Completion Certificate", [("2020-10-12", "document")]),
                            ("magnet", "LOI", [("2022-05-09", "award")]))
    text = "With minimum 5 years of experience in Website Design"
    res = assess(text, _reading(("UP Beej e-commerce portal", ids["upb"], "same", [1], None),
                                ("MCDC portal", ids["mcdc"], "same", [1], None),
                                ("MAGNET portal", ids["magnet"], "same", [1], None)),
                 bag, window=None, bid_date=BID, years_n=5, proof=None, alts=None)
    d = res["duration"]
    assert res["verdict"] == MEETS and d["first_date"] == "2018-12-24" and d["years_since_first"] == 7.9
    assert d["dated_work_span_years"] == 1.8  # shown for transparency, does not decide; LoI-only MAGNET is not deciding
    assert "7.9 years since the first proven project on 2018-12-24" in res["explanation"]
    assert "dated work 2018-12-24 to 2020-10-12 (1.8 years)" in res["explanation"] and not res["gaps"]
    magnet = next(a for a in res["assessments"] if a["project"] == "MAGNET portal")
    assert magnet["status"] == "close" and any("award is shown, completed work is not" in c for c in magnet["caveats"])
    assert set(d["evidence_ids"]) <= set(res["evidence_ids"])
    # a matching project that starts too late -> Partially Meets
    late = assess(text, _reading(("MAGNET", ids["magnet"], "same", [1], None)), bag, window=None, bid_date=BID,
                  years_n=5, proof=None, alts=None)
    assert late["verdict"] == PARTIAL and any("not proven" in g for g in late["gaps"])
    # a close project cannot anchor a Meets, even when it reaches back far enough
    anchored_close = assess(text, _reading(("UP Beej", ids["upb"], "close", [1], None),
                                           ("MAGNET", ids["magnet"], "same", [1], None)),
                            bag, window=None, bid_date=BID, years_n=5, proof=None, alts=None)
    assert anchored_close["verdict"] == PARTIAL  # both close now (the LoI-only one proves award only): no Meets
    only_close = assess(text, _reading(("UP Beej", ids["upb"], "close", [1], None)), bag, window=None, bid_date=BID,
                        years_n=5, proof=None, alts=None)
    assert only_close["verdict"] == PARTIAL and only_close["duration"]["anchored_on"] == "close"
    assert any("close (related but different) project" in g for g in only_close["gaps"])
    # a testimonial's own issue date is not a start; the PMS record start is shown, never used
    bag2, ids2 = _project_bag(("upb", "Client Testimonial", [("2026-07-18", "document")]))
    res2 = assess(text, _reading(("UP Beej", ids2["upb"], "same", [1], None)), bag2, window=None, bid_date=BID,
                  years_n=5, proof=None, alts=None, pms_dates={"upb": "2018-12-24"})
    assert res2["verdict"] == PARTIAL and res2["needs_review"]


def test_close_work_type_caps_a_project_at_partially_meets():
    bag, ids = _project_bag(("mahacot", "Client Testimonial", []), ("erp", "Work Order", []))
    res = assess("websites", _reading(("MahaCot e-auction / financial inclusion portal", ids["mahacot"], "close", [1], None)),
                 bag, window=None, bid_date=BID, years_n=None, proof=None, alts=None)
    assert res["verdict"] == PARTIAL and "related but different kind of system" in res["explanation"]
    assert res["decided_by"] == "rule+llm"
    different = assess("websites", _reading(("ERP", ids["erp"], "different", [1], None)), bag, window=None,
                       bid_date=BID, years_n=None, proof=None, alts=None)
    assert different["verdict"] == UTV


def test_government_exclusion_comes_from_the_row_and_is_applied_in_code():
    pq4 = {"requirement": "Experience in developing/redeveloping websites for private or autonomous educational "
                          "institutes, colleges, or companies during last five years", "applies_if": "other than Govt. sector"}
    assert govt_exclusion(pq4) == "other than Govt. sector"
    assert govt_exclusion({"requirement": "websites for companies", "applies_if": None}) is None
    alts = split_rule(pq4["requirement"])
    bag, ids = _project_bag(("upb", "Completion Certificate", [("2023-01-18", "document")]))
    attrs = [{"n": 1, "text": "Type of work: websites", "core": True},
             {"n": 2, "text": "Client type", "core": True, "options": alts["options"]}]
    reading = _reading(("UP Beej Vikas Nigam Ltd portal", ids["upb"], "same", [1],
                        {"2": [{"option": "companies", "quoted_as": "web portal for client upb"}]}, "govt_company"),
                       attrs=attrs)
    excluded = assess(pq4["requirement"], reading, bag, window=date(2021, 12, 2), bid_date=BID, years_n=None,
                      proof=None, alts=alts, exclusion=govt_exclusion(pq4))
    assert excluded["verdict"] == UTV
    assert "excluded by 'other than Govt. sector'" in excluded["explanation"]
    assert "client is govt company" in excluded["explanation"]
    # without the exclusion, a government-owned company counts as a company
    counted = assess(pq4["requirement"], reading, bag, window=date(2021, 12, 2), bid_date=BID, years_n=None,
                     proof=None, alts=alts, exclusion=None)
    assert counted["verdict"] == MEETS and counted["assessments"][0]["alternatives_shown"] == ["companies"]
    # a private client is not affected by the exclusion
    reading["projects"][0]["client_type"] = "private"
    assert assess(pq4["requirement"], reading, bag, window=date(2021, 12, 2), bid_date=BID, years_n=None, proof=None,
                  alts=alts, exclusion="other than Govt. sector")["verdict"] == MEETS


def test_alternative_labels_come_from_the_quoted_text():
    options = ["ERP", "Admission", "Payment Gateway", "SSO", "other enterprise applications"]
    quotes = ["making finance available to farmers through various financial service providers integrated with "
              "thise-Commerce portal.", "To integrate the payment … gateway of indusind Bank … with the Software system"]
    got = validate_options([{"option": "ERP", "quoted_as": "financial service providers integrated"}], options, quotes, False)
    assert got == [{"option": "other enterprise applications", "quoted_as": "financial service providers integrated",
                    "relabelled_from": "ERP"}]
    assert validate_options([{"option": "Payment Gateway", "quoted_as": "integrate the payment gateway"}], options,
                            quotes, False)[0]["option"] == "Payment Gateway"
    assert validate_options([{"option": "SSO", "quoted_as": "single sign-on module"}], options, quotes, False) == []
    assert validate_options([{"option": "ERP", "quoted_as": "financial service providers"}], options[:4], quotes,
                            False) == []  # no catch-all to relabel to: dropped
    pq4 = ["private or autonomous educational institutes", "colleges", "companies"]
    assert validate_options([{"option": "companies", "quoted_as": "financial service providers"}], pq4, quotes,
                            True)[0]["option"] == "companies"  # client options need quoted words, not the literal label


def test_alternatives_split_and_any_one_alternative_satisfies():
    pq4 = split_rule("Experience in developing/redeveloping websites for private or autonomous educational institutes,"
                     " colleges, or companies during last five years")
    assert pq4["options"] == ["private or autonomous educational institutes", "colleges", "companies"]
    assert pq4["tail"] == "during last five years" and pq4["source"] == "rule"
    pq9 = split_rule("Experience in integrating institutional websites with ERP, Admission, Examination, Recruitment, "
                     "Payment Gateway, SSO or other enterprise applications")
    assert pq9["options"][0] == "ERP" and pq9["options"][-1] == "other enterprise applications"
    assert split_rule("Experience in implementation of WCAG 2.1 AA, GIGW compliance, SEO optimization and Security "
                      "Hardening") is None  # an 'and' list is conjunctive
    bag, ids = _project_bag(("x", "Completion Certificate", []))
    attrs = [{"n": 1, "text": "Integration of institutional websites", "core": True, "options": pq9["options"]}]
    none = assess("websites", _reading(("portal", ids["x"], "same", [], {"1": []}), attrs=attrs), bag, window=None,
                  bid_date=BID, years_n=None, proof=None, alts=pq9)
    assert none["verdict"] == UTV and "none shown" in none["explanation"]


def test_personnel_explanation_carries_the_epf_caveat(tmp_path):
    from backend.app.qualify.checks import check_personnel

    def handler(request):
        path = request.url.path
        if path.endswith("/staff_stats"):
            return httpx.Response(200, json={"by_company": [["VGIL", 484]]})
        if path.endswith("/staff"):
            return httpx.Response(200, json={"count": 76, "staff": [{"designation": "SOFTWARE DEVELOPER"}]})
        return httpx.Response(200, json={"company_documents": [
            {"id": "ecr", "document_type": "PF Return (ECR)", "file_name": "EPF ECR return (103 members).pdf",
             "issue_date": "2026-05-06"}]})

    pms = ReadOnlyPMS(tmp_path / "c", config_path=_cfg(tmp_path), transport=httpx.MockTransport(handler), min_interval=0)
    ctx = Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    parts = check_personnel(ctx, {"id": "PQ-7", "personnel": [{"role": "software developers"}]}, EvidenceBag("PQ-7"))
    assert parts[0]["verdict"] == MEETS
    assert "EPF ECR return (wage month not stated) lists 103 members vs 484 VGIL staff" in parts[0]["explanation"]



def test_client_name_ocr_and_client_option_detection():
    from backend.app.qualify.experience import _in_quotes

    q = ["Virtual Galaxy Infotech Pvt. Lid. has been awarded the project for UP Bee} Vikas Nigam Limited, under UPDESCO."]
    assert _in_quotes("Uttar Pradesh Beej Vikas Nigam Limited", q, 0.6)
    assert not _in_quotes("Uttar Pradesh Beej Vikas Nigam Limited", q)  # system names need every word
    # PQ-9's list is systems, not clients, even though the attribute says 'institutional': ERP is checked literally
    bag, ids = _project_bag(("upb", "Completion Certificate", []))
    pq9 = split_rule("Experience in integrating institutional websites with ERP, Admission, Examination, Recruitment, "
                     "Payment Gateway, SSO or other enterprise applications")
    attrs = [{"n": 1, "text": "Integration of institutional websites with enterprise applications", "core": True,
              "options": pq9["options"]}]
    reading = _reading(("UP Beej portal", ids["upb"], "same", [1],
                        {"1": [{"option": "ERP", "quoted_as": "web portal for client upb"}]}), attrs=attrs)
    res = assess("integrating websites", reading, bag, window=None, bid_date=BID, years_n=None, proof=None, alts=pq9)
    assert res["assessments"][0]["alternatives_shown"] == ["other enterprise applications"]
    assert res["assessments"][0]["alternatives_quoted"][0]["relabelled_from"] == "ERP"
    # an excluded government client is named as excluded even when its quoted name would not match
    pq4 = split_rule("websites for private or autonomous educational institutes, colleges, or companies in five years")
    attrs4 = [{"n": 1, "text": "websites", "core": True}, {"n": 2, "text": "Client", "core": True,
                                                         "options": pq4["options"]}]
    r4 = _reading(("UP Beej", ids["upb"], "same", [1], {"2": [{"option": "companies", "quoted_as": "Some Other Name"}]},
                   "govt_company"), attrs=attrs4)
    out = assess("websites", r4, bag, window=None, bid_date=BID, years_n=None, proof=None, alts=pq4,
                 exclusion="other than Govt. sector")
    assert out["verdict"] == UTV and "excluded by 'other than Govt. sector'" in out["explanation"]



def test_meets_text_lists_only_deciding_projects_and_no_future_dates():
    bag, ids = _project_bag(("upb", "Client Testimonial", [("2018-12-24", "start")]),
                            ("saccos", "Contract", [("2023-10-03", "start"), ("2028-10-02", "end")]))
    res = assess("With minimum 5 years of experience in Website Design",
                 _reading(("UP Beej", ids["upb"], "same", [1], None), ("SACCOS member portal", ids["saccos"], "close", [1], None)),
                 bag, window=None, bid_date=BID, years_n=5, proof=None, alts=None)
    assert res["verdict"] == MEETS and not res["gaps"] and "SACCOS" not in res["explanation"]
    assert res["duration"]["dated_work_to"] == "2018-12-24"  # the 2028 contract end is neither deciding nor past
    assert ids["saccos"] in res["not_used"] and ids["saccos"] not in res["evidence_ids"]



# ---------------------------------------------------------------- round 4: unfilled-template check

def test_template_scan_flags_the_unissued_reference_letter():
    from backend.app.qualify.template import scan

    res = scan({"document_type": "Client Testimonial"}, _pages("upbeej_reference_letter.json"))
    assert res["level"] == "template"
    kinds = {(s["kind"], s["page"]) for s in res["signals"] if s["strength"] == "strong"}
    assert ("issuing_instruction", 1) in kinds and ("unresolved_choice", 1) in kinds
    assert any("(To be issued on Client's Letterhead)" in s["quote"] for s in res["signals"])
    assert "signed copy not confirmed" in res["note"] and "unsigned" not in res["note"]


def test_template_scan_false_positives_stay_clean_or_warning():
    from backend.app.qualify.template import scan

    # the OCR reader's own marks show a signature/stamp IS there; real certificates stay clean
    assert scan({"document_type": "ISO Certificate"}, _pages("iso9001_jpg.json"))["level"] == "clean"
    assert scan({"document_type": "Completion Certificate"}, _pages("mcdc_work_execution.json"))["level"] == "clean"
    assert scan({}, {1: "Certificate\n[Signature]\n[Stamp: R D S & ASSOCIATES NAGPUR]\n[illegible]"})["level"] == "clean"
    # slashes between ordinary words are not choices; a filled status is fine
    assert scan({}, {1: "Scope: Design / Development / Maintenance of portal\nStatus: Completed"})["level"] == "clean"
    # a few blank fields or a lone unresolved choice on a printed form: warning only
    assert scan({}, {1: "Work completion certificate\nName: ________\nDesignation: ________\n"})["level"] == "warning"
    assert scan({}, {1: "Completion certificate for the portal\nWhether completed: Yes / No\nSigned"})["level"] == "warning"
    # a tender form reproduced in the annexure of a long contract: warning, not a cap
    contract = {n: f"Contract clause {n} text" for n in range(1, 7)}
    contract[5] = "Annexure: Format of client certificate (To be issued on Client's Letterhead) [Name of client]"
    assert scan({"document_type": "Contract"}, contract)["level"] == "warning"
    # but the same signs on a short letter's own pages cap it
    assert scan({"document_type": "Client Testimonial"}, {1: contract[5]})["level"] == "template"
    assert scan({}, {1: "Client: [insert name]\nValue: XXXX"})["level"] == "template"


def _flag(bag, pid):
    for e in bag.items:
        if (e.get("values") or {}).get("project_id") == pid:
            e["template"] = {"level": "template", "note": "looks like an unfilled template; signed copy not confirmed",
                             "signals": [{"kind": "issuing_instruction", "strength": "strong", "page": 1,
                                          "quote": "(To be issued on Client's Letterhead)"}]}


def test_template_dates_cannot_anchor_meets_and_template_only_projects_are_capped():
    text = "With minimum 5 years of experience in Website Design"
    bag, ids = _project_bag(("upb", "Client Testimonial", [("2018-12-24", "start")]),
                            ("magnet", "LOI", [("2022-05-09", "award")]))
    _flag(bag, "upb")
    reading = _reading(("UP Beej", ids["upb"], "same", [1], None), ("MAGNET", ids["magnet"], "same", [1], None))
    res = assess(text, reading, bag, window=None, bid_date=BID, years_n=5, proof=None, alts=None)
    assert res["verdict"] == PARTIAL  # UP Beej rests only on the template-looking letter; MAGNET starts too late
    assert any("(To be issued on Client's Letterhead)" in g and "signed copy not confirmed" in g for g in res["gaps"])
    assert any(f.startswith("get the signed copy of upb.pdf") for f in res["fixable"])
    assert "unsigned" not in res["explanation"]
    # an independent unflagged matching document that reaches 5 years keeps the Meets
    bag2, ids2 = _project_bag(("upb", "Client Testimonial", [("2018-12-24", "start")]),
                              ("mcdc", "Completion Certificate", [("2020-10-12", "document")]))
    _flag(bag2, "upb")
    res2 = assess(text, _reading(("UP Beej", ids2["upb"], "same", [1], None), ("MCDC", ids2["mcdc"], "same", [1], None)),
                  bag2, window=None, bid_date=BID, years_n=5, proof=None, alts=None)
    assert res2["verdict"] == MEETS and res2["duration"]["first_date"] == "2020-10-12"  # done-by date of the certificate


def test_policy_caps_a_meets_that_rests_only_on_template_documents():
    ev = [{"id": "E1", "quote_verified": True, "extracted_by": "pattern", "file_name": "letter.pdf",
           "template": {"level": "template"}},
          {"id": "E2", "quote_verified": True, "extracted_by": "pattern", "file_name": "cert.pdf",
           "template": {"level": "clean"}}]
    capped = enforce_part({"part": "x", "verdict": MEETS, "evidence_ids": ["E1"], "explanation": "ok"}, ev)
    assert capped["verdict"] == PARTIAL and "get the signed copy of letter.pdf" in capped["fixable"]
    assert enforce_part({"part": "x", "verdict": MEETS, "evidence_ids": ["E1", "E2"], "explanation": "ok"},
                        ev)["verdict"] == MEETS  # independent unflagged evidence


def test_verify_catches_a_missing_template_cap(tmp_path):
    from backend.app.qualify.report import write_outputs
    from backend.app.qualify.verify import verify_run

    letter = _pages("upbeej_reference_letter.json")
    ev = [{"id": "PQ-2/E1", "pms_doc_id": "b4087", "file_name": "B4-087.pdf", "document_type": "Client Testimonial",
           "page": 1, "quote": "Ref No.: 6636 Dated- 24.12.2018", "extracted_by": "pattern", "fact": "award date",
           "template": {"level": "clean"}}]
    v = {"mode": "hybrid", "generated_at": "t", "tender": {}, "summary": {}, "criteria": [
        {"id": "PQ-2", "title": "t", "verdict": MEETS, "decided_by": "rule+llm", "confidence": "medium",
         "explanation": "", "evidence": ev, "parts": [{"part": "years", "verdict": MEETS, "evidence_ids": ["PQ-2/E1"],
                                                       "explanation": "Match.", "duration": {"evidence_ids": ["PQ-2/E1"]}}]}]}
    run = tmp_path / "run"
    run.mkdir()
    write_outputs(run, v, {"total_seconds": 0, "llm": {"calls": 0}, "pms": {"network_calls": 0, "cache_hits": 0, "replayed": 0}})

    def handler(request):
        return httpx.Response(200, json={"document": {"file_name": "B4-087.pdf", "document_type": "Client Testimonial"},
                                         "pages_available": [1, 2], "pages": {str(k): t for k, t in letter.items()}})

    pms = ReadOnlyPMS(tmp_path / "vc", config_path=_cfg(tmp_path), transport=httpx.MockTransport(handler), min_interval=0)
    problems = verify_run(run, pms)["problems"]
    assert any("template level clean in the run, template on re-check" in p for p in problems)
    assert any("Meets rests only on template-looking documents" in p for p in problems)
    assert any("Meets anchored on a template-looking document" in p for p in problems)


# ---------------------------------------------------------------- round 4: general fixes found on three more tenders

def test_classification_of_undertakings_forms_and_formality_categories():
    ipr = {"category": "legal_entity", "requirement": "I/We …………………hereby confirm that our Company has not violated / "
           "infringed on any Indian or foreign trademark, patent or other intellectual property rights."}
    assert classify(ipr)[0] == ["declaration"]
    form = {"category": "experience_similar_works", "requirement": "Separate sheets to be provided for each project "
            "being submitted by the Bidder. Name of Project, Name of the client, Start Date, Date of Go-Live."}
    assert classify(form)[0] == ["declaration"]
    for cat in ("jv_consortium", "bid_security", "land_border_restriction"):
        assert classify({"category": cat, "requirement": "Allowed Not allowed"})[0] == ["declaration"]
    assert classify({"category": "net_worth", "requirement": "Positive net worth as on 31.03.2026"})[0] == ["net_worth"]
    assert classify({"category": "financial_strength", "requirement": "audited copies of Income Tax Return; Balance "
                     "Sheet and Profit & Loss Account for the last three financial years with UDIN"})[0] == \
        ["financial_documents"]
    assert classify({"category": "manpower_strength", "requirement": "Minimum of 250 employees"})[0] == ["personnel"]
    # a substantive criterion that also asks for an affidavit keeps its check type
    assert classify({"category": "personnel", "requirement": "EPF challans of 300 housekeeping workers; affidavit "
                     "that the workers are only for housekeeping"})[0] == ["personnel"]
    assert classify({"category": "legal_entity", "requirement": "must have completed at least 3 years of existence"
                     })[0] == ["legal_entity", "years_in_business"]


def test_entity_types_and_reference_dates():
    from backend.app.qualify.checks import _allowed_entities, entity_allowed

    ap = _allowed_entities("Company registered under the Companies Act, 1956/2013, or LLP under the LLP Act, 2008.")
    assert "Company" in ap and "Limited Liability Partnership" in ap
    assert entity_allowed("Public Limited Company", ap)
    jk = _allowed_entities("Any Sole Proprietorship Firm, Partnership Firm, Public Limited Company or Private Limited "
                           "Company having an office in India can bid")
    assert "Company" not in jk and entity_allowed("Public Limited Company", jk)
    assert not entity_allowed("Public Limited Company", ["Limited Liability Partnership"])
    assert P.reference_date("8 years of experience as on 31.03.2026.", BID) == (date(2026, 3, 31),
                                                                                "'as on 31.03.2026' in the requirement")
    assert P.reference_date("3 years of existence as on Bid Due Date", BID)[0] == BID
    assert required_years("Minimum eight (8) years of experience in software development") == 8


def test_financial_patterns_on_real_documents():
    nw = P.net_worth_facts(_pages("networth_certificate.json")[1])
    assert {(f["fy"], f["amount"]) for f in nw} == {("2025-26", 2184547266.0)}  # not the share capital row
    cols = P.net_worth_facts(_pages("ca_turnover_columns.json")[1])
    assert [(f["fy"], f["amount"]) for f in cols] == [("2022-23", 275169753.0), ("2023-24", 435683937.0),
                                                      ("2024-25", 931913633.0)]
    assert [f["fy"] for f in P.itr_facts(_pages("itr_ack_ay2024_25.json")[1])] == ["2023-24"]
    cm = P.cmmi_facts(_pages("cmmi_ml5.json")[1])
    assert cm["level"] == 5 and cm["valid_until"] == date(2029, 9, 16)
    assert P.UDIN.search(_pages("networth_certificate.json")[1]).group(1) == "26608681SPOBNS8789"


def test_turnover_segment_and_certificate_scope_are_read_from_the_requirement():
    from backend.app.qualify.checks import _required_certs, _required_cmmi, turnover_segment
    from backend.app.qualify.scope import required_scopes

    assert turnover_segment("average annual turnover of at least ₹ 50 lacs during the last three financial years "
                            "(2022–23 to 2024–25) from IT/Software services.") == "IT/Software"
    assert turnover_segment("Average Annual financial turnover of related services during the last three years "
                            "should be at least Rs. 3 cr.") == "related services"
    assert turnover_segment("minimum annual average turnover of Rs. 5 Crores in the last three years") is None
    req = required_scopes("ISO 9001:2015, or latest updated version of the Certification in providing quality "
                          "Housekeeping Facility Services.")
    assert [(r["certificate"], r["scope"]) for r in req] == [("ISO 9001:2015", "quality Housekeeping Facility Services")]
    ap9 = {"requirement": "Valid ISO 9001:2015 and ISO/IEC 27001:2022 certificates. And should be minimum of CMMI "
                          "level 3 Company.",
           "certifications": [{"type": "ISO", "standard": "ISO 9001:2015"}, {"type": "ISO", "standard": "ISO/IEC 27001:2022"},
                              {"type": "CMMI", "standard": "Level 3"}]}
    assert [(f, v) for f, v, _ in _required_certs(ap9)] == [("9001", "2015"), ("27001", "2022")]
    assert _required_cmmi(ap9) == 3


def test_headcount_uses_register_and_payroll_proof(tmp_path):
    from backend.app.qualify.checks import check_personnel

    def handler(request):
        path = request.url.path
        if path.endswith("/staff_stats"):
            return httpx.Response(200, json={"by_company": [["VGIL", 484], ["Fintech", 38]]})
        return httpx.Response(200, json={"company_documents": [
            {"id": "ecr", "document_type": "PF Return (ECR)", "file_name": "EPF ECR return (103 members).pdf",
             "issue_date": "2026-03-20"}]})  # filed before the row's 31.03.2026

    pms = ReadOnlyPMS(tmp_path / "c", config_path=_cfg(tmp_path), transport=httpx.MockTransport(handler), min_interval=0)
    ctx = Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    req = ("Minimum of 250 employees on the rolls in India and a minimum of 500 employees overall, as on 31.03.2026. "
           "Certificate from the Head of HR, supported by EPFO ECR/challan.")
    parts = check_personnel(ctx, {"id": "PQ-4", "requirement": req}, EvidenceBag("PQ-4"))
    assert [p["verdict"] for p in parts] == [PARTIAL, UTV]  # 484 >= 250 but EPF shows 103; 484 < 500
    assert "103 members" in parts[0]["explanation"] and parts[0]["needs_review"]
    assert all("SUPPORT" not in str(p) for p in parts)  # 'supported by' is not a role
    out = finalize({"id": "PQ-4"}, parts, [])
    assert out["verdict"] != MEETS


def test_registrations_are_each_a_part(tmp_path):
    from backend.app.qualify.checks import check_tax_registration

    gst, pan = _pages("gst_reg06.json"), _pages("pan_card.json")
    docs = {"gst": ("GST Registration Certificate", "27AAACV5098G1Z1", gst),
            "pan": ("PAN Card", "AAACV5098G", pan),
            "pf": ("PF Registration", "NGNAG0064041000", {1: "PROVIDENT FUND CODE NUMBER INTIMATION\nCode Number : "
                                                             "NGNAG0064041000"}),
            "itr": ("Income Tax Return", "789237111301224", _pages("itr_ack_ay2024_25.json"))}

    def handler(request):
        if request.url.path.endswith("/company"):
            return httpx.Response(200, json={"company_documents": [
                {"id": k, "document_type": t, "file_name": f"{k}.pdf", "certificate_number": n, "category": "x"}
                for k, (t, n, _) in docs.items()]})
        k = request.url.params["id"]
        t, n, pages = docs[k]
        return httpx.Response(200, json={"document": {"file_name": f"{k}.pdf", "document_type": t},
                                         "pages_available": list(pages), "pages": {str(a): b for a, b in pages.items()}})

    pms = ReadOnlyPMS(tmp_path / "c", config_path=_cfg(tmp_path), transport=httpx.MockTransport(handler), min_interval=0)
    ctx = Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), date(2025, 1, 10), {})
    req = ("registrations towards incorporation of the firm, EPF, ESI registration, GST registration etc. The bidder "
           "shall also possess PAN; Income Tax Returns filed for FY 2023-24")
    parts = {p["part"]: p["verdict"] for p in check_tax_registration(ctx, {"id": "PQ-9", "requirement": req},
                                                                       EvidenceBag("PQ-9"))}
    assert parts["GST registration"] == MEETS and parts["PAN"] == MEETS and parts["EPF registration"] == MEETS
    assert parts["ESI registration"] == UTV and parts["Certificate of incorporation"] == UTV
    assert parts["Income-tax returns for FY 2023-24"] == MEETS


def test_formality_parts_become_actions_not_evidence_failures():
    ev = [{"id": "E1", "quote_verified": True, "extracted_by": "pattern", "template": {"level": "clean"}}]
    formal = {"part": "Not under insolvency", "check_type": "declaration", "verdict": UTV, "evidence_ids": [],
              "formality": True, "actions": ["declaration that the company is not under insolvency"]}
    out = finalize({"id": "PQ-6"}, [{"part": "net worth", "verdict": MEETS, "evidence_ids": ["E1"],
                                     "explanation": "net worth 2025-26: ₹218.45 Cr"}, formal], ev)
    assert out["verdict"] == MEETS and "declaration that the company is not under insolvency" in out["actions"]
    only = finalize({"id": "PQ-11"}, [formal], ev)
    assert only["verdict"] == UTV and only["basis"] == "declaration"


def test_pure_experience_criteria_send_the_whole_requirement_and_the_tender_scope():
    from backend.app.qualify.experience import _tender_context, experience_text

    req = ("The Bidder should have successfully designed, developed, and implemented at least one similar project "
           "involving an AI-powered building plan scrutiny system. The Bidder shall furnish documentary evidence of "
           "such experience.")
    assert experience_text({"requirement": req, "check_types": ["similar_experience"]}) == req
    mixed = experience_text({"requirement": "The bidder shall be a Private Limited Company. With minimum 5 years of "
                                            "experience in Website Design", "check_types": ["legal_entity", "similar_experience"]})
    assert mixed.startswith("With minimum 5 years")
    ctx = Ctx(None, QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {"title": "Housekeeping manpower for the Shrine Board"})
    assert "Housekeeping manpower" in _tender_context(ctx) and "THIS tender" in _tender_context(ctx)


def test_go_live_certificates_count_as_completion_proof():
    bag, ids = _project_bag(("loi", "LOI", [("2022-05-09", "award")]))
    res = assess("AI-powered building plan scrutiny system", _reading(("portal", ids["loi"], "same", [1], None)), bag,
                 window=None, bid_date=BID, years_n=None, proof="work order & certificate for GO-live of the project",
                 alts=None)
    assert res["verdict"] == PARTIAL and any("award documents" in c for a in res["assessments"] for c in a["caveats"])


def test_conjunctive_proof_value_threshold_and_payroll_part():
    from backend.app.qualify.experience import needs_completion_proof, quoted_amounts, value_threshold

    assert needs_completion_proof("work order & certificate for GO-live of the project")
    assert not needs_completion_proof("Copies of work orders/ LOIs/ completion certificates.")
    assert needs_completion_proof("Separate lists ... with the completion certificates.")
    assert value_threshold("each of value not less than Rs.250 Lakhs, involving design") == 25_000_000
    assert max(quoted_amounts(["The final cost of the assigned work is Rs.5,47,00,000/- (Rupees Five Crore)"])) == 54_700_000
    assert max(quoted_amounts(["contract value Rs. 1.13 Cr"])) == 11_300_000
    bag, ids = _project_bag(("mlwb", "Agreement", []))
    attrs = [{"n": 1, "text": "Type of work: workflow application", "core": True},
             {"n": 2, "text": "Project value not less than Rs.250 Lakhs", "core": True}]
    res = assess("At least one project ... each of value not less than Rs.250 Lakhs",
                 _reading(("MLWB", ids["mlwb"], "same", [1, 2], None), attrs=attrs), bag, window=None, bid_date=BID,
                 years_n=None, proof=None, alts=None)
    assert res["verdict"] == UTV and "no quoted amount reaches ₹250 lakh" in str(res["assessments"][0]["caveats"])
    jk2 = {"category": "experience_similar_works", "requirement": "operational experience of facility management "
           "services for not less than 3 years ... with not less than 300 employees on its payroll."}
    assert classify(jk2)[0] == ["similar_experience", "personnel"]


def test_pms_client_waits_out_rate_limits(tmp_path):
    answers = [httpx.Response(429, json={"detail": "Too many requests"})] * 3 + [httpx.Response(200, json={"ok": 1})]
    seen, slept = [], []

    def handler(request):
        seen.append(request.method)
        return answers[len(seen) - 1]

    pms = ReadOnlyPMS(tmp_path / "c", config_path=_cfg(tmp_path), transport=httpx.MockTransport(handler), min_interval=0,
                      sleep=slept.append)
    assert pms.get("overview") == {"ok": 1}
    assert seen == ["GET"] * 4 and slept == [15.0, 30.0, 60.0] and pms.stats["rate_limited"] == 3


def test_fix_round_regressions_amounts_alternatives_and_scope_context():
    from backend.app.qualify.experience import _tender_context, quoted_amounts

    assert max(quoted_amounts(["Grand Total 4,62,78,299/- 84,21,714/- 5,47,00,013/-"])) == 54_700_013
    assert quoted_amounts(["Ref No. 2019 dated 12.10.2020"]) == []
    # the judge put the alternatives in its own 'Client type' attribute without an options list
    pq8 = split_rule("At least one project for any Central/State Government, PSU, University or Statutory Body, each of "
                     "value not less than Rs.250 Lakhs")
    bag, ids = _project_bag(("mlwb", "Completion Certificate", []))
    attrs = [{"n": 1, "text": "Client type: Central/State Government, PSU, University or Statutory Body", "core": True},
             {"n": 2, "text": "Work: workflow-based application", "core": True}]
    res = assess("project for Govt/PSU/University/Statutory Body", _reading(
        ("MLWB", ids["mlwb"], "same", [2], {"1": [{"option": pq8["options"][0], "quoted_as": "web portal for client mlwb"}]}),
        attrs=attrs), bag, window=None, bid_date=BID, years_n=None, proof=None, alts=pq8)
    assert res["verdict"] == MEETS and len(res["attributes"]) == 2
    ctx = Ctx(None, QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {"title": "AP public libraries AI platform"})
    assert _tender_context(ctx, "Minimum eight (8) years of experience in software development") == ""
    assert "AP public libraries" in _tender_context(ctx, "similar services completed in the last three years")



# ---------------------------------------------------------------- accuracy round: similar work and staff counts
# (each loosening has a guard: a wrong neighbour must still fail)

def test_development_needs_development_not_hosting_amc_or_supply():
    from backend.app.qualify.experience import service_only

    req = "experience in software development / design and implementation of web portals"
    assert service_only(req, ["providing cloud server / hosting services for the portal for 3 years"])
    assert service_only(req, ["Comprehensive Annual Maintenance Contract (CMC) of the software at the hospital"])
    assert service_only(req, ["Supply of 50 user licences of the accounting package (resale)"])
    assert not service_only(req, ["design, development, implementation and hosting of the web portal"])
    assert not service_only("experience in data-centre hosting services", ["cloud server hosting for 3 years"])
    bag, ids = _project_bag(("host", "Work Order", [("2024-01-10", "award")]))
    bag.items[0]["quote"] = "Work Order for providing cloud server / hosting services for the portal"
    res = assess("design and development of websites", _reading(("Hosting order", ids["host"], "same", [1], None)),
                 bag, window=None, bid_date=BID, years_n=None, proof="work orders / LOIs", alts=None)
    assert res["verdict"] == UTV and res["assessments"][0]["work_type"] == "different"


def test_neighbouring_systems_and_other_fields_do_not_count_as_the_named_type():
    bag, ids = _project_bag(("auction", "Completion Certificate", []), ("it", "Completion Certificate", []))
    # an e-auction portal judged 'close' for an institutional-website requirement stays Partially Meets
    close = assess("websites for institutions", _reading(("E-auction portal", ids["auction"], "close", [1], None)),
                   bag, window=None, bid_date=BID, years_n=None, proof=None, alts=None)
    assert close["verdict"] == PARTIAL
    # IT work for a housekeeping requirement is 'different': never counts
    other = assess("housekeeping and sanitation services", _reading(("IT system", ids["it"], "different", [1], None)),
                   bag, window=None, bid_date=BID, years_n=None, proof=None, alts=None)
    assert other["verdict"] == UTV


def test_award_documents_prove_award_not_completed_work():
    from backend.app.qualify.experience import needs_completion_proof

    assert needs_completion_proof(None) and needs_completion_proof("")  # experience = work done, by default
    assert not needs_completion_proof("Copies of work orders/ LOIs/ completion certificates.")  # tender accepts awards
    assert needs_completion_proof("work order & certificate for go-live")
    bag, ids = _project_bag(("loi", "LOI", [("2022-05-09", "award")]), ("cc", "Completion Certificate", []))
    loi = assess("web portal development", _reading(("LoI project", ids["loi"], "same", [1], None)), bag, window=None,
                 bid_date=BID, years_n=None, proof=None, alts=None)
    assert loi["verdict"] == PARTIAL
    accepted = assess("web portal development", _reading(("LoI project", ids["loi"], "same", [1], None)), bag,
                      window=None, bid_date=BID, years_n=None, proof="Copies of work orders/ LOIs/ completion certificates",
                      alts=None)
    assert accepted["verdict"] == PARTIAL  # that the tender lists a work order says which paper, not that the work was done
    received = assess("orders received for web portal development", _reading(("LoI project", ids["loi"], "same", [1], None)), bag,
                      window=None, bid_date=BID, years_n=None, proof="Copies of work orders", alts=None)
    assert received["verdict"] == MEETS


def test_letter_email_tender_and_reference_dates_never_anchor_experience():
    page = ("Date: 15.03.2023\nRef: 1) your letter dated: 01.02.2015\n2) our e-mail dated 03.02.2015\n"
            "Tender No. 12/2014 dated 10.12.2014\nWork Order No. 44 dated 20.06.2016\nThis is to certify that the "
            "portal was completed.")
    roles = {(f["date"].isoformat(), f["role"]) for f in P.date_facts(page)}
    assert ("2015-02-01", "reference") in roles and ("2015-02-03", "reference") in roles
    assert ("2014-12-10", "reference") in roles and ("2016-06-20", "award") in roles
    assert ("2023-03-15", "document") in roles
    text = "minimum 5 years of experience in website development"
    bag, ids = _project_bag(("p", "Completion Certificate", [("2015-02-01", "reference")]))
    res = assess(text, _reading(("p", ids["p"], "same", [1], None)), bag, window=None, bid_date=BID, years_n=5,
                 proof=None, alts=None)
    assert res["verdict"] == PARTIAL and res["duration"]["first_date"] is None  # a reference date is not a start
    # without a stated start, the certificate's own date is the date by which the work is proven done
    bag2, ids2 = _project_bag(("p", "Completion Certificate", [("2020-10-12", "document")]))
    res2 = assess(text, _reading(("p", ids2["p"], "same", [1], None)), bag2, window=None, bid_date=BID, years_n=5,
                  proof=None, alts=None)
    assert res2["verdict"] == MEETS and res2["duration"]["first_date"] == "2020-10-12"
    bag3, ids3 = _project_bag(("p", "Completion Certificate", [("2023-03-15", "document")]))
    res3 = assess(text, _reading(("p", ids3["p"], "same", [1], None)), bag3, window=None, bid_date=BID, years_n=5,
                  proof=None, alts=None)
    assert res3["verdict"] == PARTIAL  # proven done only by 2023: under 5 years before the bid date


def test_value_candidates_choose_what_to_read_by_value_and_client_type():
    from backend.app.qualify.experience import value_candidates

    projects = [
        {"id": "board", "client": "State Labour Welfare Board", "contract_value": "54700013"},
        {"id": "dept", "client": "Department of Public Works", "contract_value": "30000000"},
        {"id": "bank", "client": "District Central Co-operative Bank Ltd", "contract_value": "90000000"},
        {"id": "small", "client": "Municipal Council", "contract_value": "2000000"},
        {"id": "pvt", "client": "Acme Retail Pvt Ltd", "contract_value": "80000000"}]
    text = ("At least one project for any Central/State Government, PSU, University or Statutory Body, each of value not "
            "less than Rs.250 Lakhs")
    assert value_candidates(text, projects) == ["board", "dept"]
    assert value_candidates("At least one website project", projects) == []


def _staff_pms(tmp_path, docs, by_company=(("VGIL", 484),)):
    def handler(request):
        path = request.url.path
        if path.endswith("/staff_stats"):
            return httpx.Response(200, json={"by_company": [list(x) for x in by_company]})
        if path.endswith("/staff"):
            return httpx.Response(200, json={"count": 0, "staff": []})
        return httpx.Response(200, json={"company_documents": docs})
    return ReadOnlyPMS(tmp_path / "c", config_path=_cfg(tmp_path), transport=httpx.MockTransport(handler), min_interval=0)


ECR_DOCS = [{"id": "mar", "document_type": "PF Return (ECR)", "issue_date": "2026-04-14",
             "file_name": "EPF ECR return, wage month Mar 2026 (102 members).pdf"},
            {"id": "apr", "document_type": "PF Return (ECR)", "issue_date": "2026-05-06",
             "file_name": "EPF ECR return, wage month Apr 2026 (103 members).pdf"}]


def test_headcount_uses_the_payroll_proof_for_the_period_asked_and_reports_the_shortfall(tmp_path):
    from backend.app.qualify.checks import check_personnel

    ctx = Ctx(_staff_pms(tmp_path, ECR_DOCS), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    req = ("Minimum of 250 employees on the rolls in India, as on 31.03.2026. Certificate from HR, supported by EPFO "
           "ECR/challan for March 2026 for employees in India.")
    p = check_personnel(ctx, {"id": "PQ-4", "requirement": req}, EvidenceBag("PQ-4"))[0]
    assert p["verdict"] == PARTIAL  # mapping unchanged: never Does Not Meet from this check
    assert p["shortfall"] == {"required": 250, "shown": 102, "source": "EPF ECR return, wage month Mar 2026 (102 members).pdf",
                              "period": "wage month Mar 2026", "measure": "the EPF ECR return"}
    assert p["explanation"].startswith("Shortfall: the EPF ECR return shows 102 against 250 required")
    assert p["gaps"][0].startswith("Shortfall:") and any("policy decision" in r for r in p["needs_review"])
    # a period not in PMS: the latest is used and the gap is said
    req2 = "Minimum of 250 employees on the rolls, supported by EPFO ECR for June 2026."
    p2 = check_personnel(ctx, {"id": "X", "requirement": req2}, EvidenceBag("X"))[0]
    assert p2["shortfall"]["period"] == "wage month Apr 2026" and any("not in PMS" in n for n in p2["notes"])


def test_generic_headcount_roles_and_role_without_designation_show_the_payroll_count(tmp_path):
    from backend.app.qualify.checks import check_personnel

    ctx = Ctx(_staff_pms(tmp_path, ECR_DOCS), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    # 'Employees' is a headcount, not a job title
    p = check_personnel(ctx, {"id": "PQ-2", "requirement": "with not less than 300 employees on its payroll",
                              "personnel": [{"role": "Employees", "count": 300}]}, EvidenceBag("PQ-2"))[0]
    assert p["part"].startswith("At least 300 employees") and p["verdict"] == PARTIAL and p["shortfall"]["shown"] == 103
    # a specific role the register does not hold still surfaces the payroll proof and the shortfall
    q = check_personnel(ctx, {"id": "PQ-10", "requirement": "latest EPF and ESIC challans of 300 housekeeping workers",
                              "personnel": [{"role": "Housekeeping Workers", "count": 300}]}, EvidenceBag("PQ-10"))[0]
    assert q["verdict"] == UTV and q["shortfall"]["required"] == 300 and q["shortfall"]["shown"] == 103
    assert "lists 103 members in all" in q["explanation"] and q["evidence_ids"]


def test_qualification_and_institute_conditions_are_recognised(tmp_path):
    from backend.app.qualify.checks import check_personnel

    ctx = Ctx(_staff_pms(tmp_path, ECR_DOCS), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    req = ("The bidder must have on its roll at least 15 technically qualified professionals from Premier Institutes. "
           "'Premier Institutes' shall mean institutions ranked among the Top 100 in the NIRF Engineering Ranking.")
    p = check_personnel(ctx, {"id": "PQ-3", "requirement": req,
                              "personnel": [{"role": "Technically qualified professional", "count": 15}]},
                        EvidenceBag("PQ-3"))[0]
    assert p["verdict"] == UTV and "records degrees but not the institute" in p["explanation"]
    assert "no designation" not in p["explanation"]
    # a plain role count without an institute condition is not caught by this rule
    r = check_personnel(ctx, {"id": "Y", "requirement": "at least 5 software developers on the rolls",
                              "personnel": [{"role": "software developers", "count": 5}]}, EvidenceBag("Y"))[0]
    assert "institute" not in r["explanation"]


def test_certificate_held_but_scope_not_covering_the_work_is_unable_to_verify_naming_both(tmp_path):
    from backend.app.qualify.checks import check_certification

    iso = _pages("iso9001_jpg.json")  # a genuine ISO 9001:2015 certificate whose scope is software / IT

    def handler(request):
        if request.url.path.endswith("/company"):
            return httpx.Response(200, json={"company_documents": [
                {"id": "iso", "document_type": "ISO Certificate", "category": "Certifications",
                 "file_name": "ISO 9001.jpg", "certificate_number": "IN58347A"}]})
        return httpx.Response(200, json={"document": {"file_name": "ISO 9001.jpg", "document_type": "ISO Certificate"},
                                         "pages_available": [1], "pages": {"1": iso[1]}})

    pms = ReadOnlyPMS(tmp_path / "c", config_path=_cfg(tmp_path), transport=httpx.MockTransport(handler), min_interval=0)
    ctx = Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), date(2026, 5, 1), {})  # before this edition's audit date
    scoped = {"id": "PQ-3", "requirement": "The bidder should possess ISO 9001:2015, or latest updated version of the "
              "Certification in providing quality Housekeeping Facility Services.",
              "certifications": [{"type": "ISO", "standard": "ISO 9001:2015"}]}
    p = check_certification(ctx, scoped, EvidenceBag("PQ-3"))[0]
    assert p["verdict"] == UTV and p["evidence_ids"]  # the held certificate is cited
    assert "9001:2015 valid until 2026-10-25" in p["explanation"]
    assert p["scope_check"]["result"] in ("not_covered", "unclear")  # no LLM here: differing wording is unclear
    assert "in providing quality Housekeeping Facility Services" in p["explanation"]  # required scope quoted
    assert "Software Product Development" in p["explanation"]  # actual scope quoted
    # the same certificate without a scope condition meets
    plain = {"id": "PQ-6", "requirement": "valid ISO 9001:2015 certificate",
             "certifications": [{"type": "ISO", "standard": "ISO 9001:2015"}]}
    assert check_certification(ctx, plain, EvidenceBag("PQ-6"))[0]["verdict"] == MEETS


# ---------------------------------------------------------------- certificate scope (scope.py): matching and mismatching

from backend.app.qualify import scope as SC  # noqa: E402


def _cert_page(holder, address, standard, scope, extra=""):
    return {1: f"CERTIFICATE\nThis is to certify that\n{holder}\n{address}\nhas been found to conform to\n{standard}\n"
               f"This certificate is valid for the following scope of operations:\n{scope}\n"
               f"Certificate No : QX-1234\nDate of this Certificate 01 March 2026\n{extra}"}


class _ScopeLLM:
    enabled = True

    def __init__(self, answers):
        self.answers, self.calls = answers, 0

    def json_call(self, *a, **k):
        self.calls += 1
        return {"elements": [{"element": e, "status": st, "certificate_words": w} for e, (st, w) in self.answers.items()]}


def _outcome(requirement, page, llm=None, holder="Asha Facility Services Pvt Ltd"):
    req = SC.required_scopes(requirement)
    assert req, "the requirement should carry a scope condition"
    return SC.scope_outcome(req[0], {"file_name": "cert.pdf", "pages": page, "holder_expected": holder}, llm)


def test_scope_exact_and_synonym_and_broader_matches():
    page = _cert_page("ASHA FACILITY SERVICES PVT LTD", "12, MG Road, Pune 411001, India", "ISO 9001:2015",
                      "Housekeeping and sanitation services for hospitals and hotels")
    out = _outcome("The bidder shall hold ISO 9001:2015 for housekeeping services.", page)
    assert out["result"] == "covered" and out["scope_check"]["method"] == "rule"
    # same meaning, different words: decided by the LLM, words checked in the scope
    page2 = _cert_page("ASHA FACILITY SERVICES PVT LTD", "12, MG Road, Pune 411001, India", "ISO 14001:2015",
                       "Collection, segregation and scientific disposal of municipal solid waste")
    llm = _ScopeLLM({"garbage removal": ("covered", "Collection, segregation and scientific disposal of municipal solid waste")})
    out2 = _outcome("ISO 14001:2015 certificate in the field of garbage removal.", page2, llm)
    assert out2["result"] == "covered" and out2["scope_check"]["method"] == "llm" and llm.calls == 1
    # a broader certificate scope that genuinely includes the need
    page3 = _cert_page("SWIFT MOVERS LOGISTICS LIMITED", "Plot 4, Sector 9, Navi Mumbai 400703, India", "ISO 9001:2015",
                       "Integrated logistics: road, rail and air freight forwarding and warehousing")
    llm3 = _ScopeLLM({"goods transport by truck": ("covered", "road, rail and air freight forwarding")})
    assert _outcome("ISO 9001:2015 with scope covering goods transport by truck.", page3, llm3,
                    "Swift Movers Logistics Ltd")["result"] == "covered"


def test_scope_mismatches_never_pass_on_shared_or_identity_words():
    # narrower certificate does not cover a broader ask (two activities, one covered) -> partly
    page = _cert_page("NIMBUS DATA SYSTEMS LIMITED", "5, Park Street, Kolkata 700016, India", "ISO/IEC 27001:2022",
                      "Design of data centre facilities")
    llm = _ScopeLLM({"data centre design": ("covered", "Design of data centre facilities"),
                     "data centre operations": ("not_covered", "")})
    out = _outcome("ISO/IEC 27001:2022 with scope covering data centre design, data centre operations.", page, llm,
                   "Nimbus Data Systems Ltd")
    assert out["result"] == "partly"
    # unrelated scope
    page2 = _cert_page("NIMBUS DATA SYSTEMS LIMITED", "5, Park Street, Kolkata 700016, India", "ISO 9001:2015",
                       "Software product development and IT managed services")
    llm2 = _ScopeLLM({"housekeeping facility management": ("not_covered", "")})
    assert _outcome("ISO 9001:2015 for housekeeping facility management.", page2, llm2,
                    "Nimbus Data Systems Ltd")["result"] == "not_covered"
    # only generic words shared ('facility management services'): never decided by overlap; no LLM -> unclear
    page3 = _cert_page("NIMBUS DATA SYSTEMS LIMITED", "5, Park Street, Kolkata 700016, India", "ISO 9001:2015",
                       "IT facility management services")
    out3 = _outcome("ISO 9001:2015 for facility management services.", page3, None, "Nimbus Data Systems Ltd")
    assert out3["result"] == "unclear"
    # the required words appear only in the company name and address, never in the scope
    page4 = _cert_page("CIVIL CONSTRUCTION TRADERS PVT LTD", "Civil Lines, Construction Nagar, Indore 452001, India",
                       "ISO 14001:2015", "Trading of cement, steel and building materials")
    llm4 = _ScopeLLM({"civil construction": ("covered", "CIVIL CONSTRUCTION TRADERS")})  # cites the name: rejected
    out4 = _outcome("ISO 14001:2015 in the field of civil construction.", page4, llm4, "Civil Construction Traders")
    assert out4["result"] == "not_covered" and "civil" not in out4["scope_check"]["actual"]["text"].lower()


def test_scope_unreadable_holder_site_cmmi_model_and_no_scope():
    no_scope = {1: "CERTIFICATE\nThis is to certify that\nNIMBUS DATA SYSTEMS LIMITED\n5, Park Street, Kolkata 700016\n"
                   "conforms to ISO/IEC 27001:2022\nCertificate No : QX-77\nPage 1 of 2 (scope in appendix)"}
    out = _outcome("ISO/IEC 27001:2022 with scope covering cloud hosting.", no_scope, None, "Nimbus Data Systems Ltd")
    assert out["result"] == "unreadable"
    other = _cert_page("NIMBUS CLOUD LLP", "5, Park Street, Kolkata 700016, India", "ISO 9001:2015", "Cloud hosting")
    assert _outcome("ISO 9001:2015 for cloud hosting.", other, None, "Nimbus Data Systems Ltd")["result"] == "holder_mismatch"
    site_page = _cert_page("NIMBUS DATA SYSTEMS LIMITED", "Tower B, Sector 62, Noida 201301, India", "ISO 22301:2019",
                           "Business continuity of the data centre at Noida")
    req = SC.required_scopes("ISO 22301:2019 for business continuity for its facility at Hyderabad.")
    out_site = SC.scope_outcome(req[0], {"file_name": "c.pdf", "pages": site_page, "holder_expected": "Nimbus Data Systems"})
    assert any(e["element"].startswith("site: Hyderabad") and e["status"] == "not_covered"
               for e in out_site["scope_check"]["elements"])
    cmmi = {1: "Certificate\nThis is to certify that\nNIMBUS DATA SYSTEMS LIMITED\nhas been appraised at\n"
               "CMMI-SVC Maturity Level 3\nScope: infrastructure support services"}
    req_c = [r for r in SC.required_scopes("The bidder should be appraised at CMMI-DEV Level 3 or above.")
             if r.get("cmmi_model")]
    assert SC.scope_outcome(req_c[0], {"file_name": "c.pdf", "pages": cmmi, "holder_expected": "Nimbus Data Systems"}
                            )["result"] == "not_covered"
    # no scope named -> no scope condition at all; standard titles and validity words are not scope
    assert SC.required_scopes("Valid ISO 9001:2015 (Quality) and ISO 27001:2013 (Information Security) certificates.") == []
    assert SC.required_scopes("ISO 9001:2015 certificate in the name of the bidder from an accredited body.") == []
    assert SC.required_scopes("ISO 9001:2015 for similar scope as this tender.") == []
    assert SC.scope_notes("ISO 9001:2015 for similar scope as this tender.")


def test_scope_attaches_to_the_certificate_it_follows():
    req = SC.required_scopes("Valid ISO 9001:2015, ISO/IEC 27001:2022 and ISO/IEC 20000-1:2018 for IT service "
                             "management of data centre operations.")
    assert [r["certificate"] for r in req] == ["ISO/IEC 20000-1:2018"]
    assert SC.required_scopes("Empanelment with CERT-In for web application security audit, mobile application "
                              "audit.")[0]["certificate"] == "CERT-In"


def _cert_ctx(tmp_path, docs, pages):
    def handler(request):
        if request.url.path.endswith("/company"):
            return httpx.Response(200, json={"company_documents": docs})
        k = request.url.params["id"]
        return httpx.Response(200, json={"document": {"file_name": f"{k}.pdf", "document_type": "ISO Certificate",
                                                      "_id": k}, "pages_available": [1], "pages": {"1": pages[k][1]}})
    tmp_path.mkdir(parents=True, exist_ok=True)
    pms = ReadOnlyPMS(tmp_path / "c", config_path=_cfg(tmp_path), transport=httpx.MockTransport(handler), min_interval=0)
    ctx = Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    ctx.identity["legal_name"] = "ASHA FACILITY SERVICES PVT LTD"
    return ctx


def _iso_doc(k, number):
    return {"id": k, "document_type": "ISO Certificate", "category": "Certifications", "file_name": f"{k} 9001.pdf",
            "certificate_number": number}


def test_scope_in_certificate_checks_best_valid_fit_expiry_and_no_scope(tmp_path):
    from backend.app.qualify.checks import check_certification

    table = "Date of initial registration\\nDate of this Certificate\\nRecertification Due\\n{a}\\n{b}\\n{c}"
    older = _cert_page("ASHA FACILITY SERVICES PVT LTD", "12, MG Road, Pune 411001, India", "ISO 9001:2015",
                       "Housekeeping and sanitation services",
                       table.format(a="01 March 2024", b="01 March 2025", c="28 February 2028").replace("\\n", "\n"))
    newer = _cert_page("ASHA FACILITY SERVICES PVT LTD", "12, MG Road, Pune 411001, India", "ISO 9001:2015",
                       "Security guarding services",
                       table.format(a="01 June 2025", b="01 June 2026", c="31 May 2029").replace("\\n", "\n"))
    ctx = _cert_ctx(tmp_path, [_iso_doc("older", "IN1"), _iso_doc("newer", "IN2")], {"older": older, "newer": newer})
    crit = {"id": "Q", "requirement": "The bidder shall hold a valid ISO 9001:2015 certificate for housekeeping services.",
            "certifications": [{"type": "ISO", "standard": "ISO 9001:2015"}]}
    p = check_certification(ctx, crit, EvidenceBag("Q"))[0]
    assert p["verdict"] == MEETS and p["scope_check"]["certificate"] == "older.pdf"  # the older valid one fits
    assert p["scope_check"]["actual"]["evidence_id"] in p["evidence_ids"]
    # no scope asked: unchanged (the newest valid certificate, Meets)
    plain = check_certification(ctx, {**crit, "requirement": "valid ISO 9001:2015 certificate"}, EvidenceBag("R"))[0]
    assert plain["verdict"] == MEETS and "scope_check" not in plain
    # an expired certificate with a matching scope is missing proof, never a refusal (rule 14)
    expired = _cert_page("ASHA FACILITY SERVICES PVT LTD", "12, MG Road, Pune 411001, India", "ISO 9001:2015",
                         "Housekeeping and sanitation services",
                         table.format(a="01 March 2020", b="01 March 2021", c="28 February 2023").replace("\\n", "\n"))
    ctx2 = _cert_ctx(tmp_path / "x", [_iso_doc("exp", "IN3")], {"exp": expired})
    assert check_certification(ctx2, crit, EvidenceBag("S"))[0]["verdict"] == UTV


def test_named_certificates_go_through_the_same_generic_path(tmp_path):
    from backend.app.qualify.checks import _named_certificates, check_certification

    assert _named_certificates({"requirement": "Empanelment with CERT-In for web application audit."}) == ["CERT-In"]
    page = {1: "Government of India\nCERT-In\nThis is to certify that\nASHA FACILITY SERVICES PVT LTD\n12, MG Road, Pune "
               "411001, India\nis empanelled as an information security auditing organisation\nScope: web application "
               "security audit, network penetration testing\nValid until 31 December 2027"}

    def handler(request):
        if request.url.path.endswith("/company"):
            return httpx.Response(200, json={"company_documents": [
                {"id": "ci", "document_type": "CERT-In Empanelment", "category": "Certifications",
                 "file_name": "CERT-In empanelment letter.pdf"}]})
        return httpx.Response(200, json={"document": {"file_name": "CERT-In empanelment letter.pdf",
                                                      "document_type": "CERT-In Empanelment", "_id": "ci"},
                                         "pages_available": [1], "pages": {"1": page[1]}})

    pms = ReadOnlyPMS(tmp_path / "c", config_path=_cfg(tmp_path), transport=httpx.MockTransport(handler), min_interval=0)
    ctx = Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    ctx.identity["legal_name"] = "ASHA FACILITY SERVICES PVT LTD"
    crit = {"id": "C", "requirement": "Empanelment with CERT-In for web application security audit, mobile application "
                                      "security audit."}
    p = check_certification(ctx, crit, EvidenceBag("C"))[-1]
    assert p["part"] == "CERT-In certificate" and p["scope_check"]["result"] in ("partly", "unclear")
    assert p["verdict"] in (PARTIAL, UTV) and p["verdict"] != MEETS



# ---------------------------------------------------------------- corrective pass: look-back, hard guards, cautious readings

def test_lookback_windows_financial_years_numbers_and_as_on_dates():
    ref = date(2026, 12, 23)
    assert lookback_start("At least one project in the last five financial years", ref) == date(2021, 4, 1)
    assert lookback_start("in the last 5 (five) financial years", ref) == date(2021, 4, 1)
    assert lookback_start("during last five years", ref) == date(2021, 12, 23)
    assert lookback_start("in the preceding three fiscal years", date(2026, 2, 10)) == date(2022, 4, 1)
    assert lookback_start("completed in the last seven years as on 31.03.2026", ref) == date(2019, 3, 31)
    assert lookback_start("services over the last three years (2023-24, 2024-25 and 2025-26)", ref) == date(2023, 4, 1)
    assert lookback_start("experience in website development", ref) is None
    assert P.required_fy_window("turnover in the last 3 (three) financial years", ref)[0] == \
        ["2023-24", "2024-25", "2025-26"]


def test_window_edges_and_hard_guards_hold_whatever_the_judge_says():
    window = date(2021, 4, 1)
    bag, ids = _project_bag(("edge", "Completion Certificate", [("2021-04-01", "document")]),
                            ("before", "Completion Certificate", [("2021-03-31", "document")]))
    text = "at least one web portal project in the last five financial years"
    on = assess(text, _reading(("edge", ids["edge"], "same", [1], None)), bag, window=window, bid_date=BID,
                years_n=None, proof=None, alts=None)
    assert on["verdict"] == MEETS
    off = assess(text, _reading(("before", ids["before"], "same", [1], None)), bag, window=window, bid_date=BID,
                 years_n=None, proof=None, alts=None)
    assert off["verdict"] == UTV and off["assessments"][0]["status"] == "related"
    # under value: the judge reads every attribute as shown, the quoted amount is below the minimum
    bag2, ids2 = _project_bag(("small", "Completion Certificate", []))
    bag2.items[0]["quote"] = "Total charges for two years = Rs.1,13,70,516 for design and development of the portal"
    attrs = [{"n": 1, "text": "web portal development", "core": True},
             {"n": 2, "text": "Project value not less than Rs.250 Lakhs", "core": True}]
    req = "at least one web portal project, each of value not less than Rs.250 Lakhs"
    under = assess(req, _reading(("small", ids2["small"], "same", [1, 2], None), attrs=attrs), bag2, window=None,
                   bid_date=BID, years_n=None, proof=None, alts=None)
    assert under["verdict"] == UTV and "no quoted amount reaches ₹250 lakh" in str(under["assessments"][0]["caveats"])
    # the judge leaving the value out does not let it pass either
    omitted = assess(req, _reading(("small", ids2["small"], "same", [1], None)), bag2, window=None, bid_date=BID,
                     years_n=None, proof=None, alts=None)
    assert omitted["verdict"] == UTV


def test_disagreeing_judge_readings_resolve_to_the_cautious_verdict():
    from backend.app.qualify.experience import pick_cautious

    out = pick_cautious([{"verdict": MEETS, "needs_review": [], "decided_by": "llm"},
                         {"verdict": UTV, "needs_review": [], "decided_by": "llm"}])
    assert out["verdict"] == UTV and out["readings"] == [MEETS, UTV] and any("disagree" in r for r in out["needs_review"])
    same = pick_cautious([{"verdict": PARTIAL, "needs_review": [], "decided_by": "llm"},
                          {"verdict": PARTIAL, "needs_review": [], "decided_by": "llm"}])
    assert same["verdict"] == PARTIAL and not same["needs_review"]


class _CaseLLM:
    """Answers the scope comparison from the case's own element expectations (the LLM's judgement is not under test
    here; extraction, holder, readability and the verdict mapping are)."""
    enabled = True

    def __init__(self, case, scope_text):
        self.case, self.scope = case, scope_text

    def json_call(self, purpose, system, user, **k):
        from difflib import SequenceMatcher
        out = []
        for line in user.split("Certificate scope")[0].splitlines():
            if not line.startswith("- "):
                continue
            el = line[2:].strip()
            best = max(self.case["elements"] or [{"element": "", "expected": "not_covered"}],
                       key=lambda e: SequenceMatcher(None, e["element"].lower(), el.lower()).ratio())
            words = " ".join(self.scope.split()[:4])
            out.append({"element": el, "status": best["expected"], "certificate_words": words})
        return {"elements": out}


def test_scope_cases_v1_regression_set():
    import re as _re

    cases = json.loads((FIX / "scope_cases_v1.json").read_text(encoding="utf-8"))
    mapping = {"partly_covered": "partly", "scope_not_readable": "unreadable"}
    misses = []
    for c in cases:
        fam = _re.search(r"ISO\s*(?:/\s*IEC\s*)?(\d{4,5}(?:-\d)?)|CMMI|STQC|CERT-?In", c["certificate_type"], _re.I)
        key = (fam.group(1) or fam.group(0)) if fam else c["certificate_type"]
        reqs = SC.required_scopes(c["requirement"])
        req = next((r for r in reqs if _re.search(_re.escape(key), r["certificate"], _re.I)
                    or (key.upper().startswith("CMMI") and "CMMI" in r["certificate"].upper())), None)
        expected = mapping.get(c["expected"], c["expected"])
        if req is None:
            got = "no_scope_required"
        else:
            pages = {1: c["certificate_text"]}
            actual = SC.certificate_scope(pages)
            llm = _CaseLLM(c, actual["text"] if actual else "")
            got = SC.scope_outcome(req, {"file_name": "c", "pages": pages, "holder_expected": c["bidder_name"]}, llm)["result"]
        if got != expected:
            misses.append((c["id"], expected, got))
    assert misses == []


# ---------------------------------------------------------------- fix round: project count, periods, net profit

from backend.app.qualify.experience import (count_options, distinct_projects, lookback, pick_cautious,  # noqa: E402
                                              project_count, required_counts)


def test_project_count_reads_the_number_asked_and_ignores_marks_years_amounts_lists_and_staff():
    assert required_counts("prior experience of implementing Two government Software Development Services Projects") == [2]
    assert required_counts("at least 2 Live Mobile Application Project for State Government") == [2]
    assert required_counts("at least one (1) project of similar nature") == [1]
    assert required_counts("Similar projects: minimum 2 nos. in the last 7 years") == [2]
    for text in ("1 mark per project, maximum 5 marks", "5 years of experience in software projects",
                 "Rs. 5 Cr projects completed", "2. Projects completed in the last three years",
                 "with 300 employees deployed on projects", "websites during last five years",
                 "must have CMMI 3 certificate and published on the official CMMI Website", "Schedule 2 works"):
        assert required_counts(text) == [] and project_count(text)["n"] is None, text
    opts = count_options("Three similar completed services costing not less than 40% i.e. Rs. 2 cr approx or Two "
                         "similar completed services costing not less than 50% i.e. Rs. 2.5 cr approx or One similar "
                         "completed service costing not less than 80% i.e. Rs. 4 cr approx")
    assert [(o["n"], o["value"]) for o in opts] == [(3, 2e7), (2, 2.5e7), (1, 4e7)]


def _count_bag(*projects):
    """projects: (pid, doc id, client, title words, amount text). One llm evidence item per entry."""
    bag, ids = EvidenceBag("PQ-C"), {}
    for pid, doc, client, title, amount in projects:
        meta = {"_id": doc, "file_name": f"{doc}.pdf", "document_type": "Completion Certificate", "client_name": client}
        quote = f"design and development of the {title} for {client} completed, contract value {amount}"
        pages = {1: quote}
        ids[(pid, doc)] = bag.add_quote(meta, pages, quote, fact=f"{title} built", supports="work", extracted_by="llm",
                                        page=1, values={"project_id": pid})
    return bag, ids


def _count_reading(entries):
    attrs = [{"n": 1, "text": "Type of work: software development", "core": True}]
    return {"attributes": attrs, "summary": "", "projects": [
        {"project": name, "evidence_ids": [eid], "work_type": "same", "shows": [1], "options_shown": {},
         "reason": "r", "client_type": "govt"} for name, eid in entries]}


TWO = "experience of implementing Two government software development projects"


def test_one_project_in_two_documents_or_records_counts_once_and_two_asked_is_partially_meets():
    bag, ids = _count_bag(("p1", "d1", "State Board", "web portal", "Rs. 6 Cr"),
                          ("p1", "d2", "State Board", "web portal", "Rs. 6 Cr"),
                          ("p9", "d9", "State Board", "integrated web portal", "Rs. 6 Cr"))
    same_pid = _count_reading([("Portal (work order)", ids[("p1", "d1")]), ("Portal (completion)", ids[("p1", "d2")])])
    r = assess(TWO, same_pid, bag, window=None, bid_date=BID, years_n=None, proof=None, alts=None)
    assert r["verdict"] == PARTIAL and r["project_count"]["shortfall"] == "1 of 2 shown"
    assert "1 of 2 shown" in r["explanation"] and any("1 of 2" in g for g in r["gaps"])
    # two PMS records of one project (same client, largely the same title) count once
    records = _count_reading([("State Board web portal", ids[("p1", "d1")]),
                              ("State Board integrated web portal", ids[("p9", "d9")])])
    assert assess(TWO, records, bag, window=None, bid_date=BID, years_n=None, proof=None,
                  alts=None)["verdict"] == PARTIAL


def test_two_distinct_qualifying_projects_meet_a_two_project_requirement():
    bag, ids = _count_bag(("a", "da", "Water Board", "billing system", "Rs. 6 Cr"),
                          ("b", "db", "Labour Department", "welfare portal", "Rs. 7 Cr"))
    r = assess(TWO, _count_reading([("Billing", ids[("a", "da")]), ("Welfare", ids[("b", "db")])]), bag,
               window=None, bid_date=BID, years_n=None, proof=None, alts=None)
    assert r["verdict"] == MEETS and "2 distinct projects shown, 2 required" in r["explanation"]


def test_two_asked_with_one_under_value_or_one_out_of_window_is_not_meets():
    text = TWO + ". Each project must be worth at least Rs. 5 Cr."
    bag, ids = _count_bag(("a", "da", "Water Board", "billing system", "Rs. 6 Cr"),
                          ("b", "db", "Labour Department", "welfare portal", "Rs. 1.13 Cr"))
    r = assess(text, _count_reading([("Billing", ids[("a", "da")]), ("Welfare", ids[("b", "db")])]), bag,
               window=None, bid_date=BID, years_n=None, proof=None, alts=None)
    assert r["verdict"] == PARTIAL and r["project_count"]["counted"] == ["Billing"]
    old, oid = _project_bag(("new", "Completion Certificate", [("2024-03-01", "end")]),
                            ("old", "Completion Certificate", [("2017-03-01", "end")]))
    reading = _reading(("New portal", oid["new"], "same", [1], None), ("Old portal", oid["old"], "same", [1], None))
    w = assess(TWO + " in the last 5 years", reading, old, window=date(2021, 12, 2), bid_date=BID, years_n=None,
               proof=None, alts=None)
    assert w["verdict"] == PARTIAL and w["project_count"]["shortfall"] == "1 of 2 shown"


def test_close_projects_never_count_and_marks_per_project_keeps_todays_behaviour():
    bag, ids = _count_bag(("a", "da", "Water Board", "billing system", "Rs. 6 Cr"),
                          ("b", "db", "Labour Department", "welfare portal", "Rs. 7 Cr"))
    reading = _count_reading([("Billing", ids[("a", "da")]), ("Welfare", ids[("b", "db")])])
    reading["projects"][1]["work_type"] = "close"
    assert assess(TWO, reading, bag, window=None, bid_date=BID, years_n=None, proof=None,
                  alts=None)["verdict"] == PARTIAL
    one = _count_reading([("Billing", ids[("a", "da")])])
    marks = "software development projects for government clients: 1 mark per project, maximum 5 marks"
    assert assess(marks, one, bag, window=None, bid_date=BID, years_n=None, proof=None,
                  alts=None)["verdict"] == MEETS


def test_count_value_options_the_best_satisfied_option_decides():
    text = ("Three similar completed services costing not less than Rs. 2 cr or Two similar completed services "
            "costing not less than Rs. 2.5 cr or One similar completed service costing not less than Rs. 4 cr")
    bag, ids = _count_bag(("a", "da", "Hospital Trust", "housekeeping service", "Rs. 4.5 cr"),
                          ("b", "db", "Shrine Board", "sanitation service", "Rs. 2.2 cr"))
    big = assess(text, _count_reading([("Hospital", ids[("a", "da")])]), bag, window=None, bid_date=BID,
                 years_n=None, proof=None, alts={"options": ["Three similar ...", "Two similar ..."], "source": "llm"})
    assert big["verdict"] == MEETS and big["project_count"]["satisfied_option"]["n"] == 1
    small = assess(text, _count_reading([("Shrine", ids[("b", "db")])]), bag, window=None, bid_date=BID,
                   years_n=None, proof=None, alts=None)
    assert small["verdict"] == PARTIAL and "no option is met" in small["explanation"]


def test_both_judge_readings_go_through_the_count_and_disagreement_is_cautious():
    bag, ids = _count_bag(("a", "da", "Water Board", "billing system", "Rs. 6 Cr"),
                          ("b", "db", "Labour Department", "welfare portal", "Rs. 7 Cr"))
    two = assess(TWO, _count_reading([("Billing", ids[("a", "da")]), ("Welfare", ids[("b", "db")])]), bag,
                 window=None, bid_date=BID, years_n=None, proof=None, alts=None)
    one = assess(TWO, _count_reading([("Billing", ids[("a", "da")])]), bag, window=None, bid_date=BID,
                 years_n=None, proof=None, alts=None)
    picked = pick_cautious([two, one])
    assert picked["verdict"] == PARTIAL and any("disagree" in r for r in picked["needs_review"])


def test_tender_dates_with_two_digit_years_and_an_unreadable_bid_date():
    assert P.parse_bid_date("12.11.26 15:00Hrs") == date(2026, 11, 12)
    assert P.parse_bid_date("12/11/26") == date(2026, 11, 12) and P.parse_bid_date("12-11-26") == date(2026, 11, 12)
    assert P.parse_bid_date("12/11/2026") == date(2026, 11, 12) and P.parse_bid_date("version 1.2.3") is None
    assert P.parse_bid_date("to be announced") is None
    per = P.period("positive net worth of last three years", None, financial=True)
    assert per["fys"] == [] and "bid date could not be read" in per["problem"]
    assert "bid date could not be read" in lookback("websites during last five years", None)["problem"]


def test_one_period_resolver_for_named_indian_financial_years():
    def fys(text, bid=date(2026, 11, 12)):
        return P.period(text, bid, financial=True)["fys"]
    expect = ["2023-24", "2024-25", "2025-26"]
    assert fys("profitable for the last three years as on 31st March 2026") == expect
    assert fys("average turnover of last 3 (three) financial years as on 31.03.2026") == expect
    assert fys("net profit in each of the last three financial years ending March 31, 2026") == expect
    assert fys("last three years as at 31.03.26") == expect
    assert fys("last 3 FYs as on 15.03.2026") == ["2022-23", "2023-24", "2024-25"]  # FY 2025-26 not ended yet
    assumed = P.period("preceding three years", date(2026, 11, 12), financial=True)
    assert assumed["fys"] == expect and assumed["assumed"] and "assumed" in assumed["how"]
    assert P.period("preceding three years", date(2026, 2, 10), financial=True)["fys"] == \
        ["2022-23", "2023-24", "2024-25"]
    assert fys("FY 2021-22, 2022-23 and 2023-24") == ["2021-22", "2022-23", "2023-24"]
    assert P.period("in the last 5 years", date(2026, 11, 12))["start"] == date(2021, 11, 12)
    assert P.period("in the last 5 financial years as on 31.03.2026", None)["start"] == date(2021, 4, 1)


class _DocCtx(Ctx):
    def __init__(self, docs, bid=date(2026, 11, 12)):
        super().__init__(None, QualifyLLM(enabled=False, unguarded="test of the rules alone"), bid, {"final_submission_date": "12.11.26"})
        self._fake = docs

    def company_docs(self):
        return [{"id": i, "document_type": t, "file_name": f"{i}.pdf"} for i, (t, _) in self._fake.items()]

    def doc(self, doc_id, pages=None, max_chars=12000):
        t, pgs = self._fake[doc_id]
        return {"_id": doc_id, "file_name": f"{doc_id}.pdf", "document_type": t}, pgs


PL = """Profit and Loss for the year ended 31st March {y1}
(Fig in ₹ in Lakhs)
| | PARTICULARS | Note No. | 31st March {y1} | 31st March {y0} |
| I. | Revenue from operations | 2.20 | 12,014.35 | 6,146.39 |
| IX. | Profit before tax ( VII - VIII ) | | 4,533.41 | 2,223.30 |
| | b) Current tax relating to prior years (net) | 2.12 | 87.02 | (1.93) |
| XII. | Profit / (loss) for the period ( XI + XIV ) | | {p1} | {p0} |"""
PROFIT_REQ = {"id": "PQ-P", "requirement": "The Bidder shall be a profit making company as on March 31, 2026 (earned "
              "net profit in each of the last three financial years) as evidenced by the audited accounts."}


def test_net_profit_is_its_own_check_from_audited_statements_with_columns_in_either_order():
    from backend.app.qualify.checks import check_profit
    docs = {"fs26": ("Financial Statement", {2: PL.format(y1=2026, y0=2025, p1="5,100.00", p0="3,211.83")}),
            "fs24": ("Financial Statement", {2: PL.format(y1=2024, y0=2023, p1="1,605.14", p0="352.03")})}
    p = check_profit(_DocCtx(docs), PROFIT_REQ, EvidenceBag("PQ-P"))[0]
    assert p["verdict"] == MEETS and "FY 2023-24, 2024-25, 2025-26" in p["part"]
    assert "160,514,000" not in p["explanation"]  # amounts in crore in the text, from lakh figures
    # columns in reverse order: the earlier year first
    rev = PL.replace("31st March {y1} | 31st March {y0}", "31st March {y0} | 31st March {y1}")
    docs = {"fs": ("Financial Statement", {2: rev.format(y1=2026, y0=2025, p1="(50.00)", p0="3,211.83")})}
    facts = {f["fy"]: f["amount"] for f in P.profit_facts(docs["fs"][1][2]) if f["kind"] == "PAT"}
    assert facts == {"2024-25": -5_000_000.0, "2025-26": 321_183_000.0}


def test_profit_counter_cases_pbt_only_loss_year_missing_year_and_turnover_never_proves_profit():
    from backend.app.qualify.checks import check_profit
    loss = {"fs26": ("Financial Statement", {2: PL.format(y1=2026, y0=2025, p1="(120.50)", p0="3,211.83")}),
            "fs24": ("Financial Statement", {2: PL.format(y1=2024, y0=2023, p1="1,605.14", p0="352.03")})}
    p = check_profit(_DocCtx(loss), PROFIT_REQ, EvidenceBag("PQ-P"))[0]
    assert p["verdict"] == DNM and "loss" in p["explanation"] and p["noncompliance_evidence_ids"]
    missing = {"fs26": loss["fs24"]}  # only FY 2022-23 and 2023-24
    p = check_profit(_DocCtx(missing), PROFIT_REQ, EvidenceBag("PQ-P"))[0]
    assert p["verdict"] == PARTIAL and "FY 2024-25, 2025-26 not shown" in p["explanation"]
    pbt = ("Financial Year\nTurnover\n(₹ in Crores)\nProfit Before Tax\n(₹ in Crores)\nNet Worth\n(₹ in Crores)\n"
           "FY 2023–24\n61.46\n22.23\n43.57\nFY 2024–25\n120.14\n45.33\n93.19\nFY 2025–26\n182.05\n60.10\n150.00")
    p = check_profit(_DocCtx({"ca": ("CA Certificate", {1: pbt})}), PROFIT_REQ, EvidenceBag("PQ-P"))[0]
    assert p["verdict"] == UTV and "PBT is not net profit after tax" in p["explanation"]
    turnover_only = "Year 2023-24 | Year 2024-25 | Year 2025-26\nAnnual Turnover\n61,46,39,455\n1,20,14,35,081\n1,82,05,64,291"
    p = check_profit(_DocCtx({"ca": ("CA Certificate", {1: turnover_only})}), PROFIT_REQ, EvidenceBag("PQ-P"))[0]
    assert p["verdict"] == UTV


def test_profit_from_ca_tables_with_years_as_columns_and_as_rows():
    cols = ("Year 2022-\n2023\nYear 2023-\n2024\nYear 2024-\n2025\n5\nProfits Before Taxes\n4,87,81,414\n22,23,29,958\n"
            "45,33,41,528\n6\nProfits After Taxes\n3,52,03,161\n16,05,14,184\n32,11,83,726\n7\nNet Worth [= 1 – 3]")
    got = {(f["fy"], f["kind"]): f["amount"] for f in P.profit_facts(cols)}
    assert got[("2024-25", "PAT")] == 321183726 and got[("2024-25", "PBT")] == 453341528
    rows = ("Financial Year\nTurnover\n(₹ in Crores)\nOperating Profit\n(₹ in Crores)\nNet Profit\n(₹ in Crores)\n"
            "Net Worth\n(₹ in Crores)\nFY 2022–23\n58.48\n3.60\n3.52\n27.52\nFY 2023–24\n61.46\n16.10\n16.05\n43.57")
    got = {f["fy"]: f["amount"] for f in P.profit_facts(rows) if f["kind"] == "PAT"}
    assert got == {"2022-23": 35_200_000.0, "2023-24": 160_500_000.0}  # Net Profit column, not Operating Profit


def test_profit_classification_and_turnover_with_profit_gets_two_parts():
    assert classify({"category": "financial", "requirement": PROFIT_REQ["requirement"]})[0] == ["profit"]
    both = ("The Bidder shall be a profitable vendor for the last three years as on 31st March 2026 and must have "
            "average annual turnover of not less than Rs. 5 Cr. in the last three financial years")
    assert classify({"category": "turnover", "requirement": both})[0] == ["turnover", "profit"]
    assert classify({"category": "financial", "requirement": "Copies of audited balance sheet and profit and loss "
                     "account for the last three financial years"})[0] == ["financial_documents"]


def test_unreadable_bid_date_is_said_and_flagged_never_a_silent_today():
    from backend.app.qualify.checks import check_profit
    ctx = _DocCtx({}, bid=None)
    p = check_profit(ctx, {"id": "PQ-P", "requirement": "should not have incurred loss in the last three years"},
                     EvidenceBag("PQ-P"))[0]
    assert p["verdict"] == UTV and any("bid date not read from '12.11.26'" in r for r in p["needs_review"])


# ---------------------------------------------------------------- targeted fixes: solvency, retrieval, conditions, scope


def _scope_case_results(name):
    import re as _re
    cases = json.loads((FIX / name).read_text(encoding="utf-8"))
    mapping = {"partly_covered": "partly", "scope_not_readable": "unreadable"}
    out = []
    for c in cases:
        fam = _re.search(r"ISO\s*(?:/\s*IEC\s*)?(\d{4,5}(?:-\d)?)|CMMI|STQC|CERT-?In", c["certificate_type"], _re.I)
        key = (fam.group(1) or fam.group(0)) if fam else c["certificate_type"]
        reqs = SC.required_scopes(c["requirement"])
        req = next((r for r in reqs if _re.search(_re.escape(key.split("-")[0]), r["certificate"], _re.I)
                    or (key.upper().startswith("CMMI") and "CMMI" in r["certificate"].upper())), None)
        expected = mapping.get(c["expected"], c["expected"])
        if req is None:
            got = "unclear" if SC.unrecognised_scope(c["requirement"]) else "no_scope_required"
        else:
            pages = {1: c["certificate_text"]}
            actual = SC.certificate_scope(pages)
            llm = _CaseLLM(c, actual["text"] if actual else "")
            got = SC.scope_outcome(req, {"file_name": "c", "pages": pages, "holder_expected": c["bidder_name"]}, llm)["result"]
        out.append((c["id"], expected, got))
    return out


def test_scope_cases_v2_never_pass_silently_or_falsely_cover():
    """The 23-case set as a normal test set: no case where a scope is asked may come out covered or 'no scope
    required' unless that is the expected answer. Cautious misses (unreadable / partly / not covered instead of the
    expected label) are documented limitations and listed here so a change in them is visible."""
    results = _scope_case_results("scope_cases_v2.json")
    false_pass = [(i, e, g) for i, e, g in results if g in ("covered", "no_scope_required") and g != e]
    assert false_pass == []
    cautious = sorted(i for i, e, g in results if g != e)
    assert cautious == ["N14", "N18", "N2", "N21", "N22", "N23"], cautious  # all err to unclear/unreadable/not covered


def test_solvency_is_its_own_check_and_never_net_worth():
    req = ("The bidder shall submit a Bank Solvency Certificate for a minimum amount of ₹100 Crores (Rupees One "
           "Hundred Crore only), issued by any Scheduled Commercial Bank in India.")
    assert classify({"category": "financial", "requirement": req})[0] == ["solvency"]
    assert classify({"category": "net_worth", "requirement": req + " The net worth shall be positive."})[0] == \
        ["solvency", "net_worth"]
    from backend.app.qualify.checks import check_solvency, type_matches
    nw = {"ca": ("CA Certificate", {1: "Net Worth as at 31 March 2026 is Rs. 2,18,45,47,266"}),
          "rfp": ("Tender Document", {1: "Bidder shall submit a Bank Solvency Certificate of Rs. 50 Crore"})}
    p = check_solvency(_DocCtx(nw), {"id": "PQ-S", "requirement": req}, EvidenceBag("PQ-S"))[0]
    assert p["verdict"] == UTV and p["actions"] == ["get a bank solvency certificate for ₹100.00 Cr"]
    sol = {"sol": ("Bank Solvency Certificate", {1: "STATE BANK OF INDIA\nSOLVENCY CERTIFICATE\nDate: 05/12/2026\n"
                                                    "This is to certify that the solvency of M/s Example Ltd is to the "
                                                    "extent of Rs. 120 crore."})}
    late = check_solvency(_DocCtx(sol), {"id": "PQ-S", "requirement": req}, EvidenceBag("PQ-S"))[0]  # dated after the bid of 12.11.2026
    assert late["verdict"] == UTV and "05/12/2026" in late["explanation"] and "after the bid date" in late["explanation"]
    sol = {"sol": ("Bank Solvency Certificate", {1: sol["sol"][1][1].replace("05/12/2026", "05/10/2026")})}
    assert check_solvency(_DocCtx(sol), {"id": "PQ-S", "requirement": req}, EvidenceBag("PQ-S"))[0]["verdict"] == MEETS
    low = {"sol": ("Bank Solvency Certificate", {1: sol["sol"][1][1].replace("120 crore", "40 crore")})}
    assert check_solvency(_DocCtx(low), {"id": "PQ-S", "requirement": req}, EvidenceBag("PQ-S"))[0]["verdict"] == DNM
    assert not type_matches("net_worth", {"requirement": req}) and type_matches("solvency", {"requirement": req})


def test_does_not_meet_only_from_a_check_type_the_requirement_asks_for(tmp_path, monkeypatch):
    from backend.app import qualify
    from backend.app.qualify import checks as CH, pipeline as PL
    monkeypatch.setattr(CH, "classify", lambda crit, ctx=None: (["net_worth"], "llm"))
    monkeypatch.setattr(CH, "check_net_worth", lambda ctx, crit, bag: [
        {"part": "Net worth", "check_type": "net_worth", "verdict": DNM, "explanation": "below", "evidence_ids": [],
         "decided_by": "rule", "gaps": [], "fixable": [], "noncompliance_evidence_ids": [], "notes": []}])
    ctx = _DocCtx({})
    out = PL.evaluate(ctx, {"id": "PQ-G", "title": "Bank guarantee", "requirement": "Bank guarantee of Rs. 5 crore"})
    assert out["verdict"] != DNM and out["needs_review"]
    del qualify


def test_structured_candidates_are_deterministic_and_bounded():
    from backend.app.qualify.experience import DET_CANDIDATES, structured_candidates
    projects = [{"id": f"p{i}", "title": f"Web portal development {i}", "client": "State Labour Welfare Board",
                 "contract_value": str(6e7 if i % 2 else 1e6), "start_date": "2022-01-01", "end_date": "2024-01-01",
                 "status": "Completed", "documents": [{"document_type": "Completion Certificate", "file_name": "cc.pdf"}]}
                for i in range(30)]
    projects.append({"id": "bank", "title": "Core banking", "client": "Urban Co-operative Bank", "contract_value": "9e7",
                     "start_date": "2023-01-01", "end_date": None, "status": "Ongoing", "documents": []})
    text = "Two government software development projects in the last 5 years, each worth atleast Rs. 5Cr"
    a = structured_candidates(text, projects, window=date(2021, 11, 12), terms=["portal", "development"])
    b = structured_candidates(text, list(reversed(projects)), window=date(2021, 11, 12), terms=["portal", "development"])
    assert a == b and len(a) == DET_CANDIDATES
    assert all("record value" in " ".join(why) for _, why in a)  # the projects meeting the value come first
    assert "bank" not in [pid for pid, _ in a]
    from backend.app.qualify.experience import value_threshold
    assert value_threshold("Each project must be worth atleast Rs. 5Cr.") == 5e7


def test_skipped_conditions_are_routed_or_shown_and_boilerplate_is_not_flagged():
    from backend.app.qualify.checks import routed_types, unchecked_parts
    le = {"requirement": "The bidder must be a company registered in India under Indian Companies Act 1956/2013, "
          "since last 07 years as on 31st March 2026. The bidder must have GST registration & up- to-date Income Tax "
          "Return, PAN Number as on 31st March 2026."}
    assert routed_types(le, ["legal_entity"]) == ["legal_entity", "years_in_business", "tax_registration"]
    plain = {"requirement": "The bidder shall be a company registered under the Companies Act 2013. Documents to be "
             "submitted: Certificate of Incorporation, GST certificate, PAN card."}
    assert routed_types(plain, ["legal_entity"]) == ["legal_entity"]  # a list of documents is not a condition
    listed = {"requirement": "The Bidder should be a company. For domestic Bidders: a) Valid copy of the Certificate "
              "of Incorporation b) Valid copy of PAN and GST certification."}
    assert routed_types(listed, ["legal_entity"]) == ["legal_entity"]
    assert routed_types({"requirement": "Registered company under the Companies Act."}, ["legal_entity"]) == \
        ["legal_entity"]
    cmmi = {"requirement": "The Bidder must have CMMI 3 certificate and published on the official CMMI Website with "
            "Valid appraisal."}
    got = unchecked_parts(cmmi, ["certification"])
    assert len(got) == 1 and got[0]["verdict"] == UTV and got[0]["needs_review"]
    for boiler in ("The bidder must have a valid CMMI Level 3 certificate. Copy of the certificate to be uploaded.",
                   "ISO 9001:2015 certificate. The certificate shall be uploaded on the e-procurement portal."):
        assert unchecked_parts({"requirement": boiler}, ["certification"]) == []
    bag = EvidenceBag("PQ-C")
    eid = bag.add_quote({"_id": "c", "file_name": "c.pdf", "document_type": "CMMI Certificate"}, {1: "CMMI Level 5"},
                        "CMMI Level 5", fact="level 5", supports="cmmi", extracted_by="pattern", page=1)
    combined = finalize({"id": "PQ-C"}, [
        {"part": "CMMI", "check_type": "certification", "verdict": MEETS, "explanation": "level 5", "evidence_ids": [eid],
         "decided_by": "rule"}, got[0]], bag.items)
    assert combined["verdict"] == UTV and combined["needs_review"] and combined["explanation"].startswith("Not checked: ")
    assert "Proven: CMMI" in combined["explanation"].split("\n")[0]


def test_net_worth_erosion_is_computed_from_the_same_figures():
    from backend.app.qualify.checks import check_net_worth
    table = ("Year 2023-24 | Year 2024-25 | Year 2025-26\nNet Worth\n{a}\n{b}\n{c}")
    req = {"id": "PQ-N", "requirement": "The Net Worth of the bidder should not be negative and should not have "
           "eroded by more than 30% in the last (3) financial years i.e., FY 2023-24, FY 2024-25 & FY 2025-26."}
    ok = _DocCtx({"ca": ("CA Certificate", {1: table.format(a="43,56,83,937", b="93,19,13,633", c="2,18,45,47,266")})})
    parts = check_net_worth(ok, req, EvidenceBag("PQ-N"))
    assert [p["verdict"] for p in parts] == [MEETS, MEETS] and "eroded" in parts[1]["part"]
    fall = _DocCtx({"ca": ("CA Certificate", {1: table.format(a="93,19,13,633", b="43,56,83,937", c="45,00,00,000")})})
    assert check_net_worth(fall, req, EvidenceBag("PQ-N"))[1]["verdict"] == DNM
    assert len(check_net_worth(ok, {"id": "PQ-N", "requirement": "Positive net worth in FY 2023-24, 2024-25 and "
                                     "2025-26"}, EvidenceBag("PQ-N"))) == 1


def test_undertaking_alternative_for_an_office_is_an_action():
    from backend.app.qualify.checks import check_local_presence
    import inspect
    assert "undertak" in inspect.getsource(check_local_presence)
    import re as _re
    rx = _re.search(r"\bundertak(?:e|ing)\s+(?:to|for)\s+(?:the\s+)?(?:establish|open|set\s*(?:ting)?\s*up)",
                    "the bidder should give an undertaking for establishment of an office", _re.I)
    assert rx


def test_unrecognised_scope_wording_is_unclear_never_a_silent_pass():
    assert SC.unrecognised_scope("The bidder must possess ISO 9001:2015 whose coverage must extend to housekeeping, "
                                 "with the scope as per Annexure.") is not None
    assert SC.unrecognised_scope("The bidder must possess a valid ISO 9001:2015 certificate.") is None
    assert SC.unrecognised_scope("ISO 27001 certificate valid for the bid validity period.") is None


def test_up_to_date_itr_is_the_latest_return_due_not_another_conditions_period():
    from backend.app.qualify.checks import _ITR_UP_TO_DATE, latest_due_fy
    assert latest_due_fy(date(2026, 3, 31)) == "2024-25"   # FY 2025-26 return not yet due on 31.03.2026
    assert latest_due_fy(date(2026, 12, 28)) == "2025-26"  # due 31.10.2026, so required by December
    assert _ITR_UP_TO_DATE.search("GST registration & up- to-date Income Tax Return, PAN Number")
    assert _ITR_UP_TO_DATE.search("must have GST registration & up-to-date Income Tax Return")
    assert not _ITR_UP_TO_DATE.search("Income Tax Returns filed for FY 2022-23, 2023-24 and 2024-25")  # counter-case
