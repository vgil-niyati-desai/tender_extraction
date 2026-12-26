"""Unseen conditions as runnable rows, and the page a person reads. Made-up company, no model."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.app.kind_gate import gate as G
from backend.app.kind_gate import measure_rows as R
from backend.app.kind_gate import result_page as P
from backend.app.kind_gate import score as S
from backend.app.qualify import pipeline

UNSEEN = Path(S.__file__).with_name("example_unseen.json")


def test_the_example_runs_through_the_matcher_and_the_scorer(tmp_path):
    runs = {}
    for name, t in R.load(UNSEEN).items():
        (tmp_path / "rubric.json").write_text(json.dumps(t["rubric"]))
        pipeline.run(tmp_path / "rubric.json", tmp_path / name, use_llm=False, pms=R.PaperPMS(t["papers"], t["staff"]))
        runs[name] = [tmp_path / name]
    res = S.score(S.load_answers([UNSEEN]), runs)
    got = {r["row"]: r["got"][0] for r in res["rows"]}
    assert got["3"] == "Unable to Verify" and got["4"] == "Does Not Meet" and {got["1"], got["2"]} <= {"Meets", "Unable to Verify"}  # without a model a Meets may be held back
    assert not any(r["false_meets"] or r["false_dnm"] for r in res["rows"]) and all(r["proof_right"] for r in res["rows"] if r["verdict_right"])


def test_a_faulty_file_is_named_by_row_and_field_and_never_quoted(tmp_path):
    rows = [{"tender": "T", "row": "1", "requirement": "SECRET TEXT"}, {"tender": "T", "row": "2", "bid_date": "1/1/2026"},
            {"tender": "T", "row": "3", "requirement": "SECRET TEXT", "bid_date": "1/1/2026", "company": "None"}]
    (tmp_path / "a.json").write_text(json.dumps({"format": S.FORMAT, "rows": rows}))
    with pytest.raises(S.AnswerError) as error:
        R.load(tmp_path / "a.json")
    assert "row 1: needs bid_date; row 2: needs requirement; row 3: needs its company" in str(error.value) and "SECRET" not in str(error.value)


def test_whole_tenders_beside_the_rows(tmp_path):
    t = {"tender_meta": {"title": "T", "final_submission_date": "20/11/2026"}, "pq_criteria": [{"id": "PQ-1", "stage": "bid", "requirement": "GST"}, {"id": "PQ-2", "stage": "bid"}]}
    f = tmp_path / "a.json"
    f.write_text(json.dumps({"format": S.FORMAT, "tenders": {"T": t}, "rows": [{"tender": "T", "row": "PQ-1"}]}))
    got = R.load(f)["T"]
    assert got["rubric"]["pq_criteria"] == t["pq_criteria"] and got["papers"] is None
    f.write_text(json.dumps({"format": S.FORMAT, "tenders": {"T": t}, "rows": [{"tender": "T", "row": "PQ-2"}, {"tender": "T", "row": "PQ-9"}]}))
    with pytest.raises(S.AnswerError, match="row 1: its tender has no such condition with a text; row 2"):
        R.load(f)


def _run():
    part = {"part": "Turnover", "check_type": "turnover", "verdict": "Meets", "explanation": "average Rs 63 crore <b> (PMS look-up for reusable text failed: SECRET {'q': 1} (x))", "evidence_ids": ["E1"]}
    ev = {"id": "E1", "file_name": "CA & Co.pdf", "page": 2, "quote": "63 crore", "fact": "average 63 crore"}
    c = {"id": "PQ-1", "verdict": "Meets", "basis": "evidence", "parts": [part], "evidence": [ev], "gaps": ["FY 2021-22 not shown"], "fixable": ["CA certificate"], "review_reasons": []}
    rubric = {"tender_meta": {"title": "ERP", "authority": "Board"}, "pq_criteria": [
        {"id": "PQ-1", "stage": "bid", "title": "Turnover", "requirement": "Rs 50 crore", "rfp_page": "p.4"}, {"id": "PQ-2", "stage": "bid", "title": "Lost row", "requirement": "x"},
        {"id": "PQ-3", "stage": "submission", "title": "Form 7", "rfp_page": "p.9"}]}
    return rubric, {"criteria": [c]}


def test_the_page_names_every_condition_the_paper_with_its_page_and_what_is_missing():
    rubric, run = _run()
    text = P.page(rubric, G.gate_pq(run, set()), None, ["used while building"])
    for word in ("A person decides", "CA &amp; Co.pdf</b>, page 2", "FY 2021-22 not shown", "tender p.4", "Lost row", "Not checked", "Form 7", "p.9", "used while building", "&lt;b&gt;"):
        assert word in text, word
    assert ">Met<" not in text and "Meets" not in text and "SECRET" not in text


def test_the_first_line_of_a_technical_row_stands_before_everything_else():
    item = {"id": "TQ-1", "type": "experience", "covered": True, "title": "Projects", "requirement": "THE TEXT", "max_marks": 10.0, "proven_marks": 5.0, "possible_marks": 0.0, "units": [],
            "evidence": [], "pq": [], "verdict": "Partially Meets", "evidence_verdict": "Partially Meets", "summary": "Proven: Alpha Board."}
    text = P.page({"tender_meta": {"title": "T"}}, {}, {"items": [item], "totals": {}})
    assert text.index("Found by the app, a person confirms it: Alpha Board.") < text.index("THE TEXT") and "Proven: Alpha" not in text


def test_a_passed_kind_shows_its_answer_and_an_ungated_run_never_does(monkeypatch, tmp_path):
    rubric, run = _run()
    (tmp_path / "s.json").write_text(json.dumps({"kinds": {"turnover": {"eligibility": "passed"}}}))
    monkeypatch.setenv("KIND_GATE_SETTINGS", str(tmp_path / "s.json"))
    assert ">Met<" in P.page(rubric, G.gate_pq(run), None) and ">Met<" not in P.page(rubric, run, None)


def test_technical_rows_come_with_their_whole_tender(tmp_path):
    t = {"tender_meta": {"title": "T", "final_submission_date": "20/11/2026"}, "tq_criteria": [{"id": "TQ-1", "description": "5 marks per project", "max_marks": 10}]}
    f = tmp_path / "a.json"
    f.write_text(json.dumps({"format": S.FORMAT, "tenders": {"T": t}, "rows": [{"tender": "T", "row": "TQ-1", "side": "technical"}]}))
    assert R.load(f, "technical")["T"]["rubric"]["tq_criteria"] == t["tq_criteria"]
    for side, row, says in (("eligibility", "TQ-1", "other side"), ("technical", "TQ-9", "no such condition")):
        f.write_text(json.dumps({"format": S.FORMAT, "tenders": {"T": t}, "rows": [{"tender": "T", "row": row, "side": "technical"}]}))
        with pytest.raises(S.AnswerError, match=says):
            R.load(f, side)


def test_a_question_without_an_answer_is_said_on_the_page():
    rubric, run = _run()
    run["criteria"][0]["not_done"] = ["whether 'last' is covered"]
    text = P.page(rubric, G.gate_pq(run, set()), None)
    assert "run this row again" in text and "whether &#x27;last&#x27; is covered" in text


def _closed(**kw):
    rubric, run = _run()
    run["criteria"][0].update(kw)
    return rubric, G.gate_pq(run, set())


def test_all_parts_found_and_the_page_never_says_a_verdict():
    rubric, run = _closed()
    assert G.hint(run["criteria"][0]) == ("found", "All parts found, please confirm.")
    text = P.page(rubric, run, None, hints=True)
    assert "All parts found, please confirm." in text and "A person decides: all parts found, please confirm</td><td>1" in text and "it can be wrong" in text
    assert "A person decides</span>" in text and not any(w in text for w in ("Meets", "Does Not Meet", ">Met<"))


OK = {"part": "Turnover", "check_type": "turnover", "verdict": "Meets", "evidence_ids": ["E1"]}
HELD = {"part": "Not confirmed by the second check", "check_type": "other", "verdict": "Unable to Verify", "unchecked_condition": "'in Bihar'", "gaps": ["not confirmed by the second check: in Bihar"]}
NOT = {"part": "ISO 9001", "check_type": "certification", "verdict": "Unable to Verify"}


@pytest.mark.parametrize("change, group, says", [
    ({"verdict": "Unable to Verify", "parts": [OK, HELD], "not_confirmed": ["in Bihar"], "gaps": HELD["gaps"]}, "unconfirmed", "Papers found; not confirmed by the second check: 'in Bihar'. Please look at these."),
    ({"verdict": "Unable to Verify", "parts": [OK, HELD], "not_confirmed": ["Meets the rule"]}, "unconfirmed", "not confirmed by the second check: see below. Please look at these."),
    ({"verdict": "Unable to Verify", "parts": [OK, HELD], "not_checked": ["in Bihar"]}, "open", "Open point: nobody has checked 'in Bihar'. Please check."),
    ({"verdict": "Unable to Verify", "parts": [OK, {**NOT, "gaps": ["ISO 9001 certificate not in PMS"]}]}, "not_found", "Not found: ISO 9001 certificate not in PMS."),
    ({"verdict": "Partially Meets", "parts": [OK, {**NOT, "gaps": ["not shown: the proper facilities"]}]}, "not_found", "Not found: the proper facilities."),
    ({"verdict": "Unable to Verify", "parts": [{**NOT, "gaps": ["x not in PMS"]}, HELD], "not_confirmed": ["in Bihar"]}, "not_found", "Not found: x not in PMS."),  # known to be missing goes before not confirmed
    ({"verdict": "Does Not Meet", "parts": [{**OK, "verdict": "Does Not Meet", "explanation": "Does Not Meet: too low"}]}, "not_found", "Not found: Turnover, as the tender asks it."),
    ({"evidence": []}, "not_found", "Not found: a paper that shows it."),
    ({"verdict": "Partially Meets", "parts": [{**NOT, "verdict": "Partially Meets", "explanation": "dated after the bid", "evidence_ids": ["E1"]}], "gaps": []}, "open", "Open point: ISO 9001: dated after the bid. Please check."),  # open, but nothing is known to be missing
    ({"verdict": "Partially Meets", "parts": [{**NOT, "verdict": "Partially Meets", "gaps": ["turnover from software not separated", "a certification not tested"]}]}, "open", "Open point: turnover from software not separated; a certification not tested. Please check."),
    ({"verdict": "Unable to Verify", "parts": [], "gaps": []}, "open", "Open point: see below. Please check."),
    ({"verdict": "Unable to Verify", "parts": [{**NOT, "gaps": ["a certification not tested", "Trade License not in PMS"]}]}, "not_found", "Not found: Trade License not in PMS."),
    ({"verdict": "Unable to Verify", "parts": [OK, HELD], "not_done": ["last"], "not_confirmed": ["in Bihar"]}, "failed", "run this row again."),
    ({"verdict": "Unable to Verify", "parts": [{**NOT, "gaps": ["PMS read failed"]}]}, "failed", "run this row again.")])
def test_the_hint_says_missing_only_where_it_is_known(change, group, says):
    rubric, run = _closed(**change)
    got = G.hint(run["criteria"][0])
    assert got[0] == group and got[1].endswith(says) and "Meet" not in got[1] and bool(got[1]) is bool(says)
    text = P.page(rubric, run, None, hints=True)
    assert says.replace("'", "&#x27;") in text and "Meets" not in text


def test_the_hint_is_off_until_it_is_switched_on(monkeypatch, tmp_path):
    rubric, run = _closed()
    (tmp_path / "none.json").write_text(json.dumps({"kinds": {}}))  # without the key it stays off (settings.json itself has it on since 24 Dec 2026, Vansh)
    monkeypatch.setenv("KIND_GATE_SETTINGS", str(tmp_path / "none.json"))
    assert "All parts found" not in P.page(rubric, run, None) and "it can be wrong" not in P.page(rubric, run, None)
    for value, shown in ((True, True), ("true", False), (1, False), (False, False)):
        (tmp_path / "s.json").write_text(json.dumps({"show_hints": value, "kinds": {}}))
        monkeypatch.setenv("KIND_GATE_SETTINGS", str(tmp_path / "s.json"))
        assert ("All parts found" in P.page(rubric, run, None)) is shown


def test_no_hint_on_a_declaration_an_open_kind_or_a_technical_row():
    assert G.hint(_closed(basis="declaration", verdict="Unable to Verify")[1]["criteria"][0]) == ("", "")
    assert G.hint(G.gate_pq(_run()[1], {"turnover"})["criteria"][0]) == ("", "") and G.hint(_closed(error="x")[1]["criteria"][0])[0] == "failed"
    item = {"id": "TQ-1", "type": "experience", "covered": True, "title": "Projects", "max_marks": 10.0, "proven_marks": 10.0, "units": [], "evidence": [], "pq": [], "verdict": "Meets", "evidence_verdict": "Meets"}
    assert "All parts found" not in P.page({"tender_meta": {"title": "T"}}, {}, {"items": [item], "totals": {}}, hints=True)


def test_what_the_second_check_could_not_confirm_is_never_listed_as_missing():
    first = "Not confirmed by the second check: 'in Bihar'"
    rubric, run = _closed(verdict="Unable to Verify", parts=[OK, HELD], not_confirmed=["in Bihar"], gaps=[*HELD["gaps"], "check not done: x", "FY 2021-22 not in PMS"], review_reasons=[first])
    row, text = run["criteria"][0], P.page(rubric, run, None, hints=False)
    assert row["gaps"] == ["FY 2021-22 not in PMS"] and row["parts"][1]["gaps"] == [] and first in row["review_reasons"]
    missing = text.split("What is missing")[1].split("</ul>")[0]
    assert "FY 2021-22" in missing and "Bihar" not in missing and "Bihar" in text.split("Please check")[1]
    assert G.app_view(run)["criteria"][0]["gaps"][0] == HELD["gaps"][0]  # the app's own row is kept as it was


@pytest.mark.parametrize("basis", ["declaration", "deleted_by_corrigendum"])
def test_a_row_that_should_carry_no_answer_is_closed_when_it_does(basis):
    rubric, run = _run()
    run["criteria"][0].update(basis=basis, explanation="Meets: signed")
    row = G.at_reading(run)["criteria"][0]
    assert row["verdict"] == "Unable to Verify" and row["parts"][0]["verdict"] == "Unable to Verify" and "Meets" not in row["explanation"]
    assert "Meets" not in P.page(rubric, run, None, hints=True)
    run["criteria"][0].update(verdict="Unable to Verify", parts=[], explanation="the bidder signs it")
    assert G.at_reading(run)["criteria"][0]["explanation"] == "the bidder signs it"  # without an answer it stays as it was


def test_c39_a_marks_table_that_was_not_found_is_not_denied():
    say = lambda method, rows=(): P.page({"tender_meta": {"title": "T"}, "evaluation_method": method, "tq_criteria": list(rows)}, {}, None)  # noqa: E731
    lost = say({"type": "QCBS", "technical_weight": 0.7})
    assert "The marks table was not found. Look for it in the tender." in lost and "gives no technical marks" not in lost
    assert all("was not found" in say({"type": t}) for t in ("Quality and Cost Based Selection", "CQCCBS", "Quality-cum-Cost", "QBS"))
    assert all("gives no technical marks" in say({"type": t}) for t in ("L1", "Least Cost Selection", "Lowest price among technically qualified", None))
    assert "were not checked" in say({"type": "QCBS"}, [{"id": "TQ-1"}])
