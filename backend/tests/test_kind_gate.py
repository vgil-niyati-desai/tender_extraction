"""The kind gate (DECISIONS 13): nothing the app may not decide yet is shown as its answer, and its own answer is kept."""
from __future__ import annotations

import copy
import json

import pytest

from backend.app import evidence_check
from backend.app.kind_gate import gate as G
from backend.app.kind_gate import kinds as K
from backend.app.qualify.checks import CATEGORY_MAP, CHECK_TYPES
from backend.app.qualify.policy import finalize
from backend.app.qualify.report import render_report
from backend.app.qualify_tq import items as I
from backend.app.qualify_tq import match as M

ALL = set(K.KINDS) - K.NEVER


def ev(i, fact="average turnover Rs 80 crore", **kw):
    return {"id": i, "pms_doc_id": "a" * 24, "file_name": f"{i}.pdf", "document_type": "CA Certificate", "page": 1, "quote": "Average 80.03 Cr", "fact": fact,
            "quote_verified": True, "extracted_by": "pattern", "values": {}, **kw}


def part(check, verdict="Meets", name="Average turnover", text="average Rs 80 crore against Rs 10 crore", ids=("E1",), **kw):
    return {"part": name, "check_type": check, "verdict": verdict, "explanation": text, "evidence_ids": list(ids), "decided_by": "rule", "gaps": [], "fixable": [], **kw}


def row(*parts, **kw):
    crit = {"id": "PQ-1", "title": "Turnover", "requirement": "r", "check_types": [p["check_type"] for p in parts]}
    out = finalize(crit, list(parts), [ev("E1"), ev("E2", "a paper read beside it")], not_used={"E2": "not needed"})
    return {**out, **kw}


def test_every_check_and_every_technical_type_has_a_kind():
    assert {t for t in {*CHECK_TYPES, *CATEGORY_MAP.values()} if K.pq_kinds({"parts": [{"check_type": t}]}) == [K.UNKNOWN]} == set()
    assert set(I.EVIDENCE_TYPES) <= set(K.TQ_TYPES)
    assert set(K.PQ_CHECKS.values()) | set(K.TQ_TYPES.values()) <= set(K.KINDS)


def test_at_the_start_no_kind_has_passed_and_the_file_lists_every_kind():
    data = json.loads(K.SETTINGS.read_text(encoding="utf-8"))["kinds"]
    assert set(data) == ALL and all(data[k][s] == "not passed" and data[k]["name"] == K.KINDS[k] for k in data for s in K.SIDES)
    assert K.passed("eligibility") == K.passed("technical") == set()


@pytest.mark.parametrize("text", ["", "{", "[]", '{"kinds": []}', '{"kinds": {"turnover": "passed"}}', '{"kinds": {"turnover": {"eligibility": "Passed"}}}',
                                  '{"kinds": {"no_check": {"eligibility": "passed"}, "unknown": {"eligibility": "passed"}, "new": {"eligibility": "passed"}}}'])
def test_a_settings_file_that_is_not_clear_lets_nothing_pass(tmp_path, text):
    file = tmp_path / "s.json"
    file.write_text(text)
    assert K.passed("eligibility", file) == set() and K.passed("eligibility", tmp_path / "none.json") == set()


@pytest.mark.parametrize("parts, kinds", [
    ([part("turnover"), part("financial_documents")], ["turnover"]),
    ([part("financial_documents")], ["net_worth_profit"]),
    ([part("years_in_business"), part("years_in_business", name="Years in the line of work: software")], ["company_age", "years_in_field"]),
    ([part("similar_experience", duration={"required_years": 3})], ["years_in_field", "past_work"]),
    ([part("tax_registration"), part("declaration", formality=True), part("other", report=True)], ["registration"]),
    ([part("tax_registration"), part("other", "Unable to Verify")], ["registration", "no_check"]),
    ([part("something_new")], ["unknown"]), ([part(None)], ["unknown"]), ([], ["unknown"])])
def test_the_kinds_of_a_row(parts, kinds):
    assert K.pq_kinds({"parts": parts}) == kinds


@pytest.mark.parametrize("verdict", ["Meets", "Partially Meets", "Does Not Meet"])
def test_a_kind_that_has_not_passed_reads_unable_to_verify_with_documents_and_gaps(verdict):
    r = row(part("turnover", verdict, gaps=["FY 2024-25 still open"], noncompliance_evidence_ids=["E1"]))
    assert r["verdict"] == verdict
    g = G.gate_pq_row(r, set())
    assert g["verdict"] == "Unable to Verify" and g["person_decides"] and g["kinds_not_passed"] == ["turnover"] and g["app_verdict"] == verdict
    assert g["explanation"].startswith("A person decides") and "average Rs 80 crore against Rs 10 crore" in g["explanation"] and g["gaps"] == ["FY 2024-25 still open"]
    assert [(d["file_name"], d["shows"], d["use"]) for d in g["documents_found"]] == [
        ("E1.pdf", "average turnover Rs 80 crore", "found for this condition"), ("E2.pdf", "a paper read beside it", "also read")]
    assert g["parts"][0]["verdict"] == "Unable to Verify" and g["needs_review"] and g["review_reasons"][0].startswith("A person decides")
    assert r["verdict"] == verdict and "app_verdict" not in r  # the engine's own row is not touched


def shown(r):
    """All the row says to a reader, without what is kept for measuring."""
    r = {k: v for k, v in copy.deepcopy(r).items() if k not in ("app", "app_verdict", "app_evidence_verdict")}
    for p in (r.get("parts") or []) + (r.get("units") or []):
        p.pop("app", None)
    return json.dumps(r)


def test_the_apps_own_answer_is_nowhere_in_the_words():
    r = row(part("similar_experience", "Partially Meets", "Similar work", "Close: Alpha Town [related but different kind of system (work type close): counts at most as "
                 "Partially Meets]. Order of Rs 9 lakh; two values for the same award; counts at most as Partially Meets.",
                 needs_review=["two judge readings disagree (Meets vs Partially Meets): merged per project -> Partially Meets", "read the page: 9 lakh"],
                 gaps=["related but different kind of system (work type close): counts at most as Partially Meets"]),
            flags=["at most Partially Meets: a stated condition is not checked (x)"], not_checked=["from port services"])
    r["explanation"] = "Meets, but not checked: 'from port services'.\n" + r["explanation"]
    g = G.gate_pq_row(r, set())
    for word in ("Partially Meets", "Meets", "Does Not Meet"):
        assert word not in shown(g)
    assert "Order of Rs 9 lakh" in g["explanation"] and "read the page: 9 lakh" in g["review_reasons"] and "not checked: 'from port services'" in g["gaps"]
    assert g["not_checked"] == []  # the screen would head it with 'Meets, but not checked'


def test_a_row_follows_its_weakest_part_and_a_passed_part_keeps_its_answer():
    r = row(part("turnover"), part("net_worth", name="Net worth"))
    assert G.gate_pq_row(r, {"turnover", "net_worth_profit"})["verdict"] == "Meets"
    g = G.gate_pq_row(r, {"turnover"})
    assert g["verdict"] == "Unable to Verify" and [p["verdict"] for p in g["parts"]] == ["Meets", "Unable to Verify"] and g["kinds_not_passed"] == ["net_worth_profit"]


def test_an_open_row_of_a_passed_kind_with_papers_goes_to_a_person_and_never_reads_no_proof_found():
    held = {**row(part("turnover")), "verdict": "Unable to Verify", "explanation": "Not checked: 'from port services'. Proven: average 80 crore."}
    g = G.gate_pq_row(held, {"turnover"})
    assert g["person_decides"] and g["documents_found"] and g["kinds_not_passed"] == [] and g["verdict"] == "Unable to Verify" and g["explanation"] == held["explanation"]
    assert G.told(held["explanation"]) == "Not checked: 'from port services'. Found: average 80 crore."
    empty = {**held, "evidence": [], "considered_not_used": []}
    assert not G.gate_pq_row(empty, {"turnover"})["person_decides"]
    assert G.gate_tq_row(tq(proven=0.0, possible=10.0, verdict="Unable to Verify", evidence_verdict="Unable to Verify"), {"past_work"})["person_decides"]


def test_conditions_no_check_covers_and_unknown_kinds_never_pass():
    for check in ("other", "something_new"):
        assert G.gate_pq_row(row(part(check)), set(K.KINDS) - K.NEVER)["verdict"] == "Unable to Verify"


def test_a_declaration_stays_a_declaration_and_a_deleted_row_is_left_alone():
    d = G.gate_pq_row(row(part("declaration", "Unable to Verify"), basis="declaration"), set())
    assert d["basis"] == "declaration" and d["person_decides"] and d["app_verdict"] == "Unable to Verify"
    x = G.gate_pq_row(row(part("deleted", "Unable to Verify"), basis="deleted_by_corrigendum"), set())
    assert not x["person_decides"]


def test_the_app_view_is_the_run_as_it_was_and_the_gate_can_be_applied_twice():
    run = {"schema_version": "qualify/2", "summary": {"Meets": 2}, "criteria": [row(part("turnover")), row(part("tax_registration", needs_review=["x"]))]}
    once = G.gate_pq(run, {"turnover"})
    assert once["summary"] == {"Meets": 1, "Unable to Verify": 1, "of which a person decides": 1} and once["app_summary"] == {"Meets": 2}
    stored = json.loads(json.dumps(once))
    assert G.app_view(stored) == json.loads(json.dumps(run)) == G.app_view(run)
    assert G.gate_pq(once, {"turnover"}) == once and [c["app_verdict"] for c in G.gate_pq(once, set())["criteria"]] == ["Meets", "Meets"]


def test_a_stored_run_is_never_opened_by_a_later_setting(monkeypatch, tmp_path):
    file = tmp_path / "s.json"
    monkeypatch.setenv("KIND_GATE_SETTINGS", str(file))
    run = {"criteria": [row(part("turnover"))]}
    file.write_text(json.dumps({"kinds": {"turnover": {"eligibility": "passed"}}}))
    assert G.at_reading(run)["criteria"][0]["verdict"] == "Unable to Verify"  # made before the gate existed
    assert G.at_reading(G.gate_pq(run, set()))["criteria"][0]["verdict"] == "Unable to Verify"  # made before the kind passed
    made = G.gate_pq(run)
    assert G.at_reading(made)["criteria"][0]["verdict"] == "Meets"
    file.write_text("{}")  # the kind is taken back
    assert G.at_reading(made)["criteria"][0]["verdict"] == "Unable to Verify"


def test_a_failed_pms_read_is_still_seen_behind_the_gate():
    r = row(part("turnover", "Unable to Verify", text="PMS data not available: timeout", ids=(), gaps=["PMS read failed"]))
    assert evidence_check._pms_failed(G.gate_pq_row(r, set()))


def test_the_browser_gets_the_mark_and_not_the_apps_answer():
    out = evidence_check._shape_criterion(G.gate_pq_row(row(part("turnover")), set()))
    assert out["person_decides"] and out["verdict"] == "Unable to Verify" and "Meets" not in json.dumps(out) and "app" not in out
    assert out["also_read"] == [{"file_name": "E2.pdf", "page": 1, "shows": "a paper read beside it"}] and out["evidence"]


def test_the_report_shows_no_answer_of_a_closed_kind():
    v = {"tender": {}, "mode": "hybrid", "generated_at": "t", "summary": {}, "criteria": [G.gate_pq_row(row(part("turnover")), set())]}
    m = {"total_seconds": 1, "llm": {"calls": 0}, "pms": {"network_calls": 0, "cache_hits": 0, "replayed": 0}}
    text = render_report(v, m)
    assert "Meets" not in text.replace("Does Not Meet only when verified", "") and "A person decides" in text


# ---------------------------------------------------------------- technical rows

def tq(proven=8.0, possible=2.0, **kw):
    return {"id": "TQ-1", "title": "Portals", "type": "experience", "covered": True, "max_marks": 10.0, "verdict": "Partially Meets", "evidence_verdict": "Meets",
            "proven_marks": proven, "possible_marks": possible, "needs_person_marks": 0.0, "not_available_marks": 10.0 - proven - possible, "marks_calculated": True,
            "basis": "1 project(s) proven", "notes": ["1 of the 2 projects the row gives full marks for are proven"], "to_get": [],
            "needs_review": ["proven experience marks: read the cited documents before relying on them"],
            "units": [{"unit": "Alpha", "status": "proven", "why": [], "to_get": None, "evidence_ids": ["E1"], "proven_items": ["portal"]},
                      {"unit": "Beta", "status": "possible", "why": ["no certificate"], "to_get": "certificate of Beta", "evidence_ids": ["E2"]}],
            "evidence": [ev("E1"), ev("E2")], "pq": [{"check_types": ["similar_experience"], "verdict": "Meets"}], **kw}


def test_technical_marks_of_a_closed_kind_are_possible_never_proven():
    g = G.gate_tq_row(tq(), set())
    assert (g["proven_marks"], g["possible_marks"], g["not_available_marks"]) == (0.0, 10.0, 0.0) and g["verdict"] == g["evidence_verdict"] == "Unable to Verify"
    assert [u["status"] for u in g["units"]] == ["possible", "possible"] and g["units"][0]["to_get"] and g["app_verdict"] == "Partially Meets"
    assert "proven" not in " ".join([g["basis"], *g["notes"], *g["needs_review"]]) and "Meets" not in shown(g)
    assert G.gate_tq_row(tq(), {"past_work"})["proven_marks"] == 8.0
    assert G.gate_tq_row(tq(type="new", pq=[]), ALL)["proven_marks"] == 0.0  # a type nobody mapped


def test_the_first_line_of_a_closed_kind_calls_nothing_proven():
    says = "Proven: Alpha Board. That alone is below the lowest step. Found, not proven: Beta; Gamma; up to 5 of 10 marks are possible. Why only possible: no completion paper."
    g = G.gate_tq_row(tq(summary=says, step="1 project"), set())
    assert g["summary"] == "Found by the app, a person confirms it: Alpha Board. Found, not proven: Beta; Gamma. Why only possible: no completion paper." and g["step"] is None
    assert "Proven:" not in M.report(G.gate_tq({"schema_version": "x", "tender": {"title": "T", "bid_date": None, "bid_date_source": ""}, "items": [tq(summary=says)],
                                                "totals": M.totals([tq()], 10.0)}, set()))
    assert G.gate_tq_row(tq(summary=says), {"past_work"})["summary"] == says and G._restore(json.loads(json.dumps(g)))["summary"] == says


def test_technical_kinds_and_rows_people_score():
    assert K.tq_kinds(tq(type="turnover", pq=[{"check_types": ["turnover"]}, {"check_types": ["net_worth"]}])) == ["turnover", "net_worth_profit"]
    years = lambda *t: K.tq_kinds(tq(type="years", pq=[{"check_types": [x]} for x in t]))  # noqa: E731
    assert years("years_in_business") == ["company_age"] and years("years_in_business", "similar_experience") == ["years_in_field"]
    person = {"id": "TQ-2", "type": "person", "covered": False, "verdict": None, "proven_marks": None, "needs_person_marks": 5.0, "max_marks": 5.0}
    g = G.gate_tq_row(person, set())
    assert not g["person_decides"] and g["needs_person_marks"] == 5.0 and g["verdict"] is None


def test_technical_totals_and_report_follow_and_the_app_view_gives_the_run_back():
    out = {"schema_version": "qualify_tq/2", "tender": {"title": "T", "bid_date": None, "bid_date_source": ""}, "items": [tq()], "totals": M.totals([tq()], 10.0)}
    g = G.gate_tq(out, set())
    assert g["totals"]["proven_marks"] == 0.0 and g["totals"]["possible_marks"] == 10.0 and g["app_totals"]["proven_marks"] == 8.0
    assert "0 proven, 10 possible" in M.report(g) and "- proven:" not in M.report(g)
    assert G.app_view(json.loads(json.dumps(g))) == json.loads(json.dumps(out))


def test_the_kinds_the_technical_matcher_writes_are_all_known_and_can_only_add():
    assert set(getattr(I, "CONDITION_KINDS", ())) - {"person"} <= set(K.TQ_WORDS) and set(K.TQ_WORDS.values()) <= set(K.KINDS)
    assert K.tq_kinds(tq(condition_kinds=["past work", "solvency"])) == ["solvency_credit", "past_work"]
    assert K.tq_kinds(tq(condition_kinds=["a new word"])) == ["past_work", "unknown"]
    assert K.tq_kinds(tq(type="years", pq=[], condition_kinds=["years in a field"])) == ["years_in_field"]


def test_the_kinds_the_eligibility_matcher_writes_are_known_and_agree_with_the_gate():
    from backend.app.qualify import kinds as Q
    assert set(Q.KINDS) == set(K.PQ_WORDS) and set(K.PQ_WORDS.values()) <= set(K.KINDS)
    for check, word in Q.OF_CHECK.items():
        if check != "financial_documents":  # the gate counts the accounts with the figure they stand beside
            assert K.PQ_CHECKS[check] == K.PQ_WORDS[word], check


def test_words_nobody_read_have_their_own_kind_and_other_never_passes():
    unread = lambda kind: part("other", "Unable to Verify", "Asked, but not checked", "no check reads this", (), kind=kind, unchecked_condition="x")  # noqa: E731
    assert K.pq_kinds({"parts": [part("turnover", kind="turnover"), unread("solvency")]}) == ["turnover", "solvency_credit"]
    assert K.pq_kinds({"parts": [part("turnover", kind="turnover"), unread("other")]}) == ["turnover", "no_check"]
    assert K.pq_kinds({"parts": [part("turnover", kind="a new word")]}) == ["turnover", "unknown"]


def test_the_matchers_own_fields_come_back_unchanged():
    r = {**row(part("turnover", kind="turnover")), "kinds": ["turnover"], "not_checked": ["annual"], "not_done": ["last"]}
    g = G.gate_pq_row(r, set())
    assert g["kinds"] == ["turnover"] and g["gate_kinds"] == ["turnover"] and g["not_done"] == ["last"] and G._restore(json.loads(json.dumps(g))) == json.loads(json.dumps(r))
