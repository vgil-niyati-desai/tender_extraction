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
