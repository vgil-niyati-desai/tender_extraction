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
from backend.app.qualify.experience import assess, check_experience, lookback_start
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
    early = certificate_verdict("27001", "2013", [_held("27001", "2022", date(2027, 10, 25))], date(2024, 6, 1))
    assert early["verdict"] == PARTIAL  # before the transition ended, :2013 was still certifiable
    older = certificate_verdict("9001", "2015", [_held("9001", "2008", date(2027, 1, 1))], BID)
    assert older["verdict"] == PARTIAL


def test_certificate_validity_on_the_bid_date():
    expired = certificate_verdict("9001", "2015", [_held("9001", "2015", date(2026, 6, 8))], BID)
    assert expired["verdict"] == DNM and expired["noncompliance"]
    renewed = certificate_verdict("9001", "2015", [_held("9001", "2015", date(2026, 6, 8)),
                                                   _held("9001", "2015", date(2027, 10, 25), date(2026, 10, 31))], BID)
    assert renewed["verdict"] == MEETS and renewed["chosen"]["valid_until"] == date(2027, 10, 25)
    unknown = certificate_verdict("9001", "2015", [_held("9001", "2015", None)], BID)
    assert unknown["verdict"] == PARTIAL
    absent = certificate_verdict("9001", "2015", [_held("27001", "2022", date(2027, 1, 1))], BID)
    assert absent["verdict"] == UTV and not absent["noncompliance"]
    audit = certificate_verdict("9001", "2015", [_held("9001", "2015", date(2027, 10, 25), date(2025, 11, 1),
                                                       surveillance=date(2026, 10, 25))], BID)
    assert audit["verdict"] == MEETS and any("surveillance" in n for n in audit["notes"])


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
    llm = QualifyLLM(enabled=False)
    ctx = Ctx(pms, llm, BID, {})
    crit = {"id": "PQ-4", "requirement": "Experience in developing websites for educational institutes during last "
                                         "five years", "search_keywords": ["website"]}
    parts, info = check_experience(ctx, crit, EvidenceBag("PQ-4"), "similar_experience")
    assert [p["verdict"] for p in parts] == [UTV] and info["candidates"]
    assert llm.calls == [] and all("/agent/" in c for c in calls)
    assert lookback_start(crit["requirement"], BID) == date(2021, 12, 2)


def _bag_with(*docs):
    bag = EvidenceBag("PQ-X")
    for doc_id, doc_type, dated in docs:
        meta = {"_id": doc_id, "file_name": f"{doc_id}.pdf", "document_type": doc_type, "document_date": dated}
        bag.add_quote(meta, {1: f"design and development of the web portal for client {doc_id} completed"},
                      f"design and development of the web portal for client {doc_id}", fact="web portal",
                      supports="website", extracted_by="llm", page=1)
    return bag


def _j(*projects, n=2, core=(1,)):
    return {"attributes": [{"n": i, "text": f"a{i}", "core": i in core} for i in range(1, n + 1)],
            "projects": [{"project": f"p{k}", "kind": kind, "evidence_ids": ids, "shows": shows,
                          "missing": [i for i in range(1, n + 1) if i not in shows], "reason": "r"}
                         for k, (kind, ids, shows) in enumerate(projects)]}


def test_judge_readings_become_verdicts_in_code_with_proof_and_window_rules():
    crit = {"id": "PQ-X"}
    bag = _bag_with(("loi", "LOI", "2022-05-09"), ("cc", "Completion Certificate", "2018-12-14"))
    assert assess(crit, "websites", _j(("same", ["PQ-X/E2"], [1, 2])), bag, None, BID, None)["verdict"] == MEETS
    # every core attribute shown -> close; a core attribute missing -> related (does not count)
    assert assess(crit, "websites", _j(("same", ["PQ-X/E2"], [1])), bag, None, BID, None)["verdict"] == PARTIAL
    assert assess(crit, "websites", _j(("same", ["PQ-X/E2"], [1]), n=3, core=(1, 2)), bag, None, BID,
                  None)["verdict"] == UTV
    # filler attributes invented by the judge are ignored
    filler = _j(("same", ["PQ-X/E2"], [1]), n=1)
    filler["attributes"].append({"n": 2, "text": "Client type: Not specified (any)", "core": False})
    filler["projects"][0]["missing"] = [2]
    assert assess(crit, "websites", filler, bag, None, BID, None)["verdict"] == MEETS
    # ... and so are years-of-experience / proof attributes (code checks those from dates and document types)
    years = _j(("same", ["PQ-X/E2"], [1]), n=1)
    years["attributes"].append({"n": 2, "text": "Minimum scale: 5 years of experience", "core": True})
    years["projects"][0]["missing"] = [2]
    assert assess(crit, "websites", years, bag, None, BID, None)["verdict"] == MEETS
    # another kind of work never counts, whatever it shows; unverified citations never count
    assert assess(crit, "websites", _j(("different", ["PQ-X/E2"], [1, 2])), bag, None, BID, None)["verdict"] == UTV
    assert assess(crit, "websites", _j(("same", ["PQ-X/E99"], [1, 2])), bag, None, BID, None)["verdict"] == UTV
    assert assess(crit, "websites", {"projects": [{"status": "does_not_meet"}]}, bag, None, BID, None)["verdict"] == UTV
    # a full match backed only by an LoI is close when the tender asks for completion certificates
    res = assess(crit, "websites", _j(("same", ["PQ-X/E1"], [1, 2])), bag, None, BID, "with the completion certificates")
    assert res["verdict"] == PARTIAL and res["decided_by"] == "rule+llm"
    # every document before the look-back start -> close
    res = assess(crit, "websites during last five years", _j(("same", ["PQ-X/E2"], [1, 2])), bag, date(2021, 12, 2),
                 BID, None)
    assert res["verdict"] == PARTIAL


def test_years_of_experience_rule_uses_the_dates_of_matching_work():
    bag = _bag_with(("new", "Completion Certificate", "2024-01-10"), ("old", "Completion Certificate", "2018-12-14"))
    text = "minimum 5 years of experience in Website Design"
    short = assess({"id": "PQ-X"}, text, _j(("same", ["PQ-X/E1"], [1, 2])), bag, None, BID, None)
    assert short["verdict"] == PARTIAL  # matching work only from 2024: < 5 years before the bid date
    both = _j(("same", ["PQ-X/E1"], [1, 2]), ("same", ["PQ-X/E2"], [1, 2]))
    assert assess({"id": "PQ-X"}, text, both, bag, None, BID, None)["verdict"] == MEETS


def test_a_pms_failure_in_one_check_type_leaves_the_other_parts_standing(tmp_path, monkeypatch):
    from backend.app.qualify import pipeline

    def entity(ctx, crit, bag):
        ev = bag.add_record("company", "record", fact="Public Limited Company", supports="entity")
        return {"part": "entity", "check_type": "legal_entity", "verdict": MEETS, "explanation": "", "evidence_ids": [ev],
                "decided_by": "rule"}

    def experience(ctx, crit, bag, t):
        raise PMSError("offline: no cached PMS response for project")

    monkeypatch.setattr(pipeline.checks, "check_legal_entity", entity)
    monkeypatch.setattr(pipeline, "check_experience", experience)
    ctx = Ctx(None, QualifyLLM(enabled=False), BID, {})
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
