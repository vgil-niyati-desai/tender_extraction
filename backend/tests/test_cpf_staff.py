"""The staff file for the runner of the sealed set. Tender, people and papers are made up; no model, no PMS."""
from __future__ import annotations

import copy
import importlib.util
import inspect
import json
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location("cpf_staff", Path(__file__).resolve().parents[2] / "benchmark" / "cpf_staff.py")
S = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S)

U, P, M = "Unable to Verify", "Partially Meets", "Meets"
HEADS = "The bidder must have at least 40 employees on its payroll"
TEAM = "Project Manager and Test Lead, each with five years of experience"


def key(**answers):
    row = lambda i, kind, page, quote, verdict, role, stage="bid", **kw: {"id": i, "kind": kind, "file": "main", "page": page, "quote": quote, "stage": stage, "personnel": [role],  # noqa: E731
                                                                         "answer": {"verdict": verdict, "also_acceptable": [], **kw}}
    return {"files": [{"id": "main"}], "rows": [
        row("h", "headcount", 4, HEADS, answers.get("h", M), {"role": "employees", "count": 40}, payroll_papers=[{"document": "e1"}]),
        row("pm", "role", 9, TEAM, answers.get("pm", U), {"role": "Project Manager", "count": 1, "experience_years": 5}),
        row("tl", "role", 9, TEAM, answers.get("tl", P), {"role": "Test Lead", "count": 1, "experience_years": 5}),
        row("t", "team_no_rule", 20, "Quality of the proposed team, 5 marks", U, {"role": "team"}, "scoring", marks_proven=0)]}


def app(*more, **verdicts):
    proof = [{"document": "e1", "file": "return.pdf", "page": 1, "quote": "RETURN STATEMENT", "shows": "44 members"}]
    row = lambda i, kind, page, text, title, verdict, stage="bid", **kw: {"id": i, "staff_kind": kind, "file": "main", "page": page, "requirement": text, "title": title, "stage": stage, "status": "active",  # noqa: E731
                                                                         "personnel": [{"role": title, "count": 40 if kind == "headcount" else 1, "experience_years": 5}], "verdict": verdict,
                                                                         "parts": [{"part": title, "verdict": verdict, "proof": proof if verdict in (M, P) else []}], **kw}
    return {S.BLOCK: [row("ST-1", "headcount", 4, HEADS + ".", "Number of employees", verdicts.get("h", M)), row("ST-2", "role", 9, TEAM, "Project Manager", verdicts.get("pm", U)),
                      row("ST-3", "role", 9, TEAM, "Test Lead", verdicts.get("tl", P)), row("ST-4", "team", 20, "Quality of the proposed team, 5 marks", "Proposed team", U, "scoring", proven_marks=0), *more]}


def by_id(result):
    return {r["id"]: r for r in result["rows"]}


def test_every_row_right_with_verdict_and_proof():
    got = S.score(key(), app())
    assert [r["id"] for r in got["rows"]] == ["h", "pm", "tl", "t"] and all(r["right"] is True for r in got["rows"]) and got["invented"] == 0
    h = by_id(got)["h"]
    assert h["to_rule_on"] and h["parts"][0]["proof"][0]["page"] == 1 and h["a_paper_of_the_key_is_cited"] is True
    assert by_id(got)["t"]["marks_right"] is True and got["counts"]["false_meets"] == 0 and got["counts"]["meets_kept"] == 1


def test_an_app_that_read_nothing_gets_nothing_right():
    for nothing in ({}, None):
        got = S.score(key(), nothing)
        assert len(got["rows"]) == 4 and not any(r["right"] or r["found"] for r in got["rows"]) and got["invented"] == 0


def test_a_false_meets_is_counted_and_an_accepted_answer_is_not():
    got = S.score(key(), app(pm=M))
    assert by_id(got)["pm"]["false_meets"] and not by_id(got)["pm"]["right"] and got["counts"]["false_meets"] == 1
    lenient = key()
    lenient["rows"][1]["answer"]["also_acceptable"] = [M]
    assert S.score(lenient, app(pm=M))["counts"]["false_meets"] == 0


def test_a_false_meets_does_not_hide_in_a_second_copy_of_the_row():
    seen = app()
    twin = copy.deepcopy(seen[S.BLOCK][1]) | {"id": "ST-9", "page": 30, "verdict": M}
    seen[S.BLOCK].append(twin)
    got = S.score(key(), seen)
    assert by_id(got)["pm"]["false_meets"] and not by_id(got)["pm"]["right"] and got["invented"] == 0


def test_a_meets_without_a_document_and_page_is_not_right():
    for change in ({"page": None}, {"document": None}):
        seen = app()
        seen[S.BLOCK][0]["parts"][0]["proof"][0] = {**seen[S.BLOCK][0]["parts"][0]["proof"][0], **change}
        h = by_id(S.score(key(), seen))["h"]
        assert not h["right"] and h["proof_missing"] and not h["false_meets"]


def test_two_roles_of_one_sentence_are_told_apart_and_a_wrong_number_is_shown():
    seen = app(pm=U, tl=P)
    seen[S.BLOCK][1], seen[S.BLOCK][2] = seen[S.BLOCK][2], seen[S.BLOCK][1]
    seen[S.BLOCK][0]["personnel"][0]["count"] = 400
    got = by_id(S.score(key(), seen))
    assert got["pm"]["app_row"] == "ST-2" and got["tl"]["app_row"] == "ST-3" and got["h"]["numbers_right"] == {"count": False}


def test_a_demand_found_on_another_page_counts_and_a_foreign_one_is_invented():
    seen = app({"id": "ST-7", "staff_kind": "role", "file": "main", "page": 50, "requirement": "A cook with a clean apron", "title": "Cook", "stage": "bid", "status": "active", "verdict": M, "parts": []},
               {"id": "ST-8", "staff_kind": "role", "file": "main", "page": 51, "requirement": "A gardener after award", "title": "Gardener", "stage": "post_award", "status": "active"})
    seen[S.BLOCK][0]["page"] = 77
    got = S.score(key(), seen)
    assert by_id(got)["h"]["found"] and by_id(got)["h"]["page_right"] is False and (got["invented"], got["invented_meets"]) == (1, 1)


@pytest.mark.parametrize("change, says", [({"kind": "kitchen"}, "unknown kind"), ({"quote": ""}, "no quote"), ({"answer": {}}, "none of the four"), ({"id": "pm"}, "same id")])
def test_a_key_in_another_form_stops_the_scoring(change, says):
    k = key()
    k["rows"][0].update(change)
    with pytest.raises(ValueError, match=says):
        S.score(k, app())


def test_a_row_only_the_winner_needs_has_no_verdict_to_be_right():
    k = key()
    k["rows"][1] |= {"stage": "post_award", "answer": {}}
    assert by_id(S.score(k, app()))["pm"]["right"]


def test_read_goes_through_the_whole_app_with_both_snapshots(tmp_path, monkeypatch):
    from rubric_helpers import Recorder, base_pages, completion, make_settings, replay
    from backend.app import settings as app_settings
    from backend.app.qualify import pipeline as qualify
    from backend.app.rubric import gateway
    from test_qualify_staff_roles import PMS, ecr_pages

    assert list(inspect.signature(S.read).parameters) == ["files", "out"]
    rfp = tmp_path / "first" / "rfp.txt"
    rfp.parent.mkdir()
    said = "The bidder must have at least 40 employees on its payroll as on 01/02/2026"
    rfp.write_text("\n".join(p["text"] for p in base_pages()) + "\nTeam and staff of the bidder\n" + said + ".\n")

    def script(body, _n):
        if "about the PEOPLE of the bidder" in body["messages"][0]["content"]:
            return completion(json.dumps({"rows": [{"text": said, "kind": "headcount", "when": "bid", "role": "", "count": 40, "page": 1, "proof": "payroll return"}]}))
        return replay("1-gemma-nothink")

    cfg = make_settings(tmp_path / "s", rubric_staff=True)
    monkeypatch.setattr(app_settings, "settings", cfg)
    monkeypatch.setattr(gateway, "Gateway", lambda _s: Recorder(script).gateway(cfg))
    pms = PMS([])
    paper = {"id": "e1", "document_type": "PF Return (ECR)", "issue_date": "2026-01-10", "file_name": "EPF ECR return, wage month Dec 2025 (44 members).pdf"}
    pms.docs["e1"], ask = (paper, ecr_pages(44)), pms.get
    pms.get = lambda command, **a: {"company_documents": [dict(paper)]} if command == "company" else ask(command, **a)
    monkeypatch.setattr(S, "snapshots", lambda: pms)
    real = qualify.run
    monkeypatch.setattr(qualify, "run", lambda *a, **k: real(*a, **k, llm=qualify.QualifyLLM(enabled=False, unguarded="test of the rules alone")))
    got = S.read([{"id": "main", "path": str(rfp), "sha256": "", "pages": 1, "role": "rfp"}], tmp_path / "out")
    [row] = got[S.BLOCK]
    assert row["file"] == "main" and row["verdict"] == M and row["verdict_in_app"] == U, row
    assert any(e["document"] == "e1" and e["page"] == 1 for p in row["parts"] for e in p["proof"])
    json.dumps(got)


def test_a_snapshot_without_payroll_returns_stops_before_any_question(monkeypatch):
    from backend.app.qualify import checks, snapshot

    monkeypatch.setattr(snapshot, "StaffSnapshotPMS", lambda **_: object())
    monkeypatch.setattr(checks, "_ecr_docs", lambda _ctx: [])
    with pytest.raises(RuntimeError, match="payroll return"):
        S.snapshots()


def test_a_degree_on_the_staff_record_needs_no_page():  # DECISIONS 22
    seen = app()
    seen[S.BLOCK][0]["parts"].append({"part": "degree", "verdict": M, "proof": [{"document": None, "page": None, "quote": "education: BE(IT)", "degree_on_record": True}]})
    assert by_id(S.score(key(), seen))["h"]["right"]
    seen[S.BLOCK][0]["parts"][-1]["proof"][0]["degree_on_record"] = False
    assert not by_id(S.score(key(), seen))["h"]["right"]


# ---------------------------------------------------------------- judge()

from backend.app.qualify.pipeline import run as RUN  # noqa: E402  (before a test replaces it)

MANAGER, ENGINEERS = {"role": "Project manager", "count": 1}, {"role": "Network engineer", "count": 2}


@pytest.mark.parametrize("text, roles, want", [
    ("Project manager 5 marks; network engineers 2 marks each, maximum 4", [MANAGER, ENGINEERS], (9, [(5, 5), (4, 4)], None)),
    ("5 marks", [MANAGER], (5, None, False)), ("Project manager: 5 marks", [MANAGER], (5, [(5, 5)], None)),
    ("5 years: 2 marks; 10 years: 5 marks", [MANAGER], (5, None, True)), ("Team quality, maximum 10 marks", [MANAGER, ENGINEERS], (10, None, True)),
    ("Network engineer 2 marks each, maximum 10", [ENGINEERS], (10, [(4, 10)], None)), ("by the committee", [MANAGER], (None, None, None)), (None, [MANAGER], (None, None, None))])
def test_marks_in_words(text, roles, want):
    got = S.marks_of(text, roles)
    assert (got.get("max_marks"), got.get("role_marks") and [(o["earns"], o["most"]) for o in got["role_marks"]], got.get("marks_by_steps")) == want


@pytest.mark.parametrize("text", ["1 mark per year of experience", "Project Manager: 5 marks if PMP certified", "Up to 10 marks for Project Manager", "Project Manager 5 marks (B.E.)", "Project Manager > 5 years: 5 marks", "5 marks subject to interview",
                                  "Project Manager: 5 marks, PMP: 2 marks", "Project Manager 50% of 10 marks", "Marks for Project Manager at the discretion of the committee: 5 marks", "Project Manager with government work 5 marks"])
def test_marks_with_a_condition_or_steps_are_never_full_marks_for_the_role(tmp_path, monkeypatch, text):
    from test_qualify_staff_roles import cv_text

    people = [{"designation": "PROJECT MANAGER", "cvs": [cv_text("Project Manager", "Jan 2012")]}]
    asks = {"id": "a", "requirement": "A Project manager", "stage": "scoring", "evidence_required": "CVs", "personnel": [MANAGER]}
    got, _ = _judge(tmp_path, monkeypatch, [{**asks, "marks": text}], people)
    assert (got["a"]["verdict"], got["a"]["proven_marks"]) == (U, 0)
    got, _ = _judge(tmp_path / "plain", monkeypatch, [{**asks, "marks": "Project Manager: 5 marks"}], people)
    assert (got["a"]["verdict"], got["a"]["proven_marks"]) == (M, 5)


def _judge(tmp_path, monkeypatch, rows, people=(), payroll=44, on_return=(), when="14.10.2026"):
    from backend.app.qualify import pipeline as qualify
    from test_qualify_staff_roles import PMS, ecr_pages

    pms = PMS(people)
    paper = {"id": "e1", "document_type": "PF Return (ECR)", "issue_date": "2026-09-10", "file_name": f"EPF ECR return, wage month Aug 2026 ({payroll} members).pdf"}
    pms.docs["e1"], ask = (paper, ecr_pages(payroll, None, on_return)), pms.get
    pms.get = lambda command, **a: {"company_documents": [dict(paper)]} if command == "company" else ask(command, **a)
    monkeypatch.setattr(S, "snapshots", lambda: pms)
    monkeypatch.setattr(qualify, "run", lambda *a, **k: RUN(*a, **k, llm=qualify.QualifyLLM(enabled=False, unguarded="test of the rules alone")))
    base = {"title": "t", "evidence_required": None, "category": "personnel", "stage": "bid", "status": "active", "clause": "4", "rfp_page": "p.31-32", "as_on": None, "who_counts": None, "who_counts_silent": True, "marks": None}
    got = S.judge({"tender_meta": {"title": "Library", "authority": "Board", "final_submission_date": when, "bid_date_source": "notice"}, S.BLOCK: [{**base, **r} for r in rows]}, tmp_path / "out")
    json.dumps(got)
    return {r["id"]: r for r in got["rows"]}, got


def test_judge_answers_every_row_once_with_people_papers_and_marks(tmp_path, monkeypatch):
    from test_qualify_staff_roles import cv_text, manager

    rows = [{"id": "a", "requirement": "The bidder must have at least 40 employees on its payroll.", "personnel": [{"role": "employee", "count": 40}]},
            {"id": "b", "requirement": "Project manager. Two network engineers.", "stage": "scoring", "evidence_required": "CVs", "marks": "Project manager 5 marks; network engineers 2 marks each, maximum 4",
             "personnel": [MANAGER, ENGINEERS]},
            {"id": "c", "requirement": "Support staff after award", "stage": "post_award", "personnel": [MANAGER]},
            {"id": "d", "requirement": "At least 45 employees", "personnel": [{"role": "employees", "count": 45}]}]
    got, whole = _judge(tmp_path, monkeypatch, rows, [manager(), {"designation": "NETWORK ENGINEER", "cvs": [cv_text("Network Engineer", "Jan 2015")]}])
    assert [r["id"] for r in whole["rows"]] == ["a", "b", "c", "d"] and whole["bid_date"] == "2026-10-14"
    assert got["a"]["verdict"] == M and any(e["document"] == "e1" and e["page"] == 1 for p in got["a"]["parts"] for e in p["proof"])
    for r in whole["rows"]:  # nothing without a page stands under the proof
        assert all(e["document"] and e["page"] or e["degree_on_record"] for p in r["parts"] for e in p["proof"]) and all(p["proof"] for p in r["parts"] if p["verdict"] == M)
    assert any(e["quote"].startswith("PMS staff register") for e in got["a"]["parts"][0]["also_seen"])
    assert (got["b"]["verdict"], got["b"]["proven_marks"], got["b"]["possible_marks"], got["b"]["max_marks"]) == (P, 5, 4, 9)
    assert {"staff_id": "p1", "for": "Project manager: work in the role", "shown": True, "papers": ["cv1-0"]} in got["b"]["people"]
    assert got["c"]["verdict"] == U and "not judged" in got["c"]["error"] and got["d"]["verdict"] != M


def test_judge_uses_the_day_the_tender_names(tmp_path, monkeypatch):
    rows = [{"id": i, "requirement": "At least 40 employees on its payroll", "as_on": day, "personnel": [{"role": "employees", "count": 40}]} for i, day in (("then", "31.03.2026"), ("now", "last day of the bid"), ("too", "as on 30th September, 2026"))]
    got, _ = _judge(tmp_path, monkeypatch, rows)
    assert (got["then"]["verdict"], got["now"]["verdict"], got["too"]["verdict"]) == (U, M, M)  # the return on file is of August 2026


def test_judge_stops_on_a_date_it_cannot_read_and_on_two_rows_with_one_id(tmp_path, monkeypatch):
    one = {"id": "a", "requirement": "At least 40 employees", "personnel": [{"role": "employees", "count": 40}]}
    with pytest.raises(ValueError, match="last day"):
        _judge(tmp_path, monkeypatch, [one], when="soon")
    with pytest.raises(ValueError, match="same id"):
        _judge(tmp_path / "x", monkeypatch, [one, one])


def test_judge_names_the_person_behind_every_paper_and_every_recorded_degree(tmp_path, monkeypatch):
    from test_qualify_staff_roles import cv_text, manager

    people = [manager(full_name="Asha Kumar", education=["BE(IT)"], cvs=[cv_text("Project Manager", "Jan 2012", degree="")]), {"full_name": "Ravi Shah", "education": ["MCA"]}]
    rows = [{"id": "role", "requirement": "A Project manager, B.E.", "evidence_required": "CVs", "personnel": [{**MANAGER, "qualification": "B.E."}]},
            {"id": "count", "requirement": "At least 2 IT professionals on its payroll", "personnel": [{"role": "IT professional", "count": 2}]}]
    got, _ = _judge(tmp_path, monkeypatch, rows, people, on_return=("ASHA KUMAR", "RAVI SHAH"))
    of = lambda i: {(e["staff_id"], e["degree_on_record"]) for p in got[i]["parts"] for e in p["proof"]}  # noqa: E731
    assert got["role"]["verdict"] == got["count"]["verdict"] == M
    assert of("role") == {("p1", False), ("p1", True)} and of("count") == {(None, False), ("p1", True), ("p2", True)}  # the return itself is nobody's paper


@pytest.mark.parametrize("words, marks, want", [
    ("More than 40 employees: 10 marks", "10 marks", (M, 10)), ("More than 40 employees", "10 marks", (M, 10)), ("More than 50 employees: 10 marks", "10 marks", (U, 0)),
    ("40 to 80 employees - 5 marks", "10 marks", (U, 0)), ("More than 40 employees with ten years of experience", "10 marks", (U, 0)), ("More than 40 employees", "40 to 80 employees: 5 marks; more than 80 employees: 10 marks", (P, 5)),
    ("More than 40 employees", "Up to 10 marks", (U, 0))])
def test_marks_of_a_headcount(tmp_path, monkeypatch, words, marks, want):
    got, _ = _judge(tmp_path, monkeypatch, [{"id": "a", "requirement": words, "stage": "scoring", "marks": marks, "personnel": [{"role": "employees", "count": 41 if "50" not in words else 51}]}])
    assert (got["a"]["verdict"], got["a"]["proven_marks"]) == want


# ---------------------------------------------------------------- marks of one role in a row of several need the last check too

def _two_roles(tmp_path, monkeypatch, winner, *, enabled=True, unguarded="", people=1):
    from backend.app.qualify import pipeline as qualify, stand
    from backend.app.qualify.llm import QualifyLLM
    from test_qualify_relevance import Model
    from test_qualify_staff_roles import PMS, cv_text

    model, cases = Model(), []
    model.enabled, model.unguarded, model.errors = enabled, unguarded, []
    model.metrics, model.close, model.calls = QualifyLLM(enabled=False).metrics, (lambda: None), []
    pms = PMS([{"designation": "PROJECT MANAGER", "cvs": [cv_text("Project Manager", "Jan 2012")]}, {"designation": "NETWORK ENGINEER", "cvs": [cv_text("Network Engineer", "Jan 2012")]}][:people])
    monkeypatch.setattr(S, "snapshots", lambda: pms)
    monkeypatch.setattr(qualify, "run", lambda *a, **k: RUN(*a, **k, llm=model))
    monkeypatch.setattr(stand, "WINNER", lambda _ctx, case: (cases.append(case), winner(case) if callable(winner) else winner)[1])
    rows = [{"id": "a", "title": "Team", "requirement": "Project manager with 8 years of experience. One network engineer.", "evidence_required": "CVs", "stage": "scoring", "status": "active", "who_counts_silent": True,
             "marks": "Project manager 5 marks; network engineer 4 marks", "personnel": [{**MANAGER, "experience_years": 8}, {"role": "Network engineer", "count": 1}]}]
    got = S.judge({"tender_meta": {"title": "Library", "final_submission_date": "14.10.2026"}, S.BLOCK: rows}, tmp_path / "out")["rows"][0]
    return got, cases


STANDS = {"stands": True, "not_shown": [], "error": None}


def test_a_role_earns_its_marks_only_when_the_last_check_lets_it_stand(tmp_path, monkeypatch):
    got, [case] = _two_roles(tmp_path, monkeypatch, STANDS)
    assert (got["verdict"], got["proven_marks"], got["possible_marks"]) == (P, 5, 0)
    assert "8 years" in case["condition"] and "network" not in case["condition"].lower() and case["evidence"] and case["pages"]  # this role alone, with its papers


@pytest.mark.parametrize("winner, says", [
    ({"stands": False, "not_shown": ["8 years of experience"], "error": None}, "does not confirm: 8 years of experience"), ({"stands": True, "not_shown": [], "error": "timeout"}, "could not be done (timeout)"), (None, "could not be done"), ({}, "could not be done"),
    ({"stands": True, "not_shown": ["x"], "error": None}, "could not be done"), ({"stands": "yes", "not_shown": []}, "could not be done"), (lambda _case: 1 / 0, "could not be done")])
def test_a_role_without_a_clear_yes_of_the_last_check_has_no_proven_marks(tmp_path, monkeypatch, winner, says):
    got, cases = _two_roles(tmp_path, monkeypatch, winner)
    assert cases and (got["verdict"], got["proven_marks"], got["possible_marks"]) == (U, 0, 5) and any(says in r for r in got["review_reasons"])


def test_without_a_model_no_role_has_proven_marks(tmp_path, monkeypatch):
    got, cases = _two_roles(tmp_path, monkeypatch, STANDS, enabled=False)
    assert not cases and (got["verdict"], got["proven_marks"], got["possible_marks"]) == (U, 0, 5)


def test_a_row_whose_every_role_stands_is_checked_once_as_a_whole(tmp_path, monkeypatch):
    got, cases = _two_roles(tmp_path, monkeypatch, STANDS, people=2)
    assert len(cases) == 1 and (got["verdict"], got["proven_marks"]) == (M, 9)
    got, cases = _two_roles(tmp_path / "no", monkeypatch, {"stands": False, "not_shown": ["8 years"], "error": None}, people=2)
    assert got["verdict"] == U and got["proven_marks"] == 0
