"""Technical evidence check API: background run, one check at a time across eligibility and technical, failure, freshness,
shaping, and the kind gate on every screen and report: a kind that has not passed never shows Meets / Does Not Meet or
proven marks. The technical matcher (``qualify_tq.match.run``) is replaced by a fake that writes saved or made-up rows;
the gate (``kind_gate.run.run_tq``) and the report (``match.report``) are the real ones. No PMS, no LLMThing.
"""
from __future__ import annotations

import copy
import json
import re
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import evidence_check, job_views, rubric_api, technical_check
from backend.app.kind_gate import gate as G
from backend.app.kind_gate import kinds as K
from backend.app.main import app
from backend.app.qualify_tq import match
from backend.app.rubric import jobs
from rubric_helpers import make_settings

FIXTURE = Path(__file__).parent / "fixtures" / "technical" / "saved_tq_run.json"
SAVED = json.loads(FIXTURE.read_text(encoding="utf-8"))
VERDICT_WORDS = re.compile(r"\b(?:Meets|Does Not Meet|Partially Meets)\b")
OPEN_ALL = set(K.KINDS) - set(K.NEVER)

RUBRIC = {
    "tender_meta": {"title": "Cloud ERP", "final_submission_date": "18/12/2026"},
    "pq_criteria": [{"id": "PQ-1", "stage": "bid", "title": "Turnover", "requirement": "Average turnover of Rs 10 Cr"}],
    "evaluation_method": {"total_technical_marks": 100},
    "tq_criteria": [{"id": i["id"], "title": i["title"], "description": i.get("requirement"), "max_marks": i["max_marks"], "rfp_page": i.get("rfp_page")}
                    for i in SAVED["items"]],
}


def fake_match(*, gate: threading.Event | None = None, raise_exc: BaseException | None = None, error_all: bool = False,
               llm_errors: int = 0, calls: list | None = None):
    """Stands in for match.run: writes the saved rows (ungated) for the rows the rubric has, like the real run."""
    def run(rubric_path, out_dir, **kw):
        if calls is not None:
            calls.append((Path(rubric_path), Path(out_dir), kw))
        if gate is not None:
            assert gate.wait(10)
        if raise_exc is not None:
            raise raise_exc
        rubric = json.loads(Path(rubric_path).read_text(encoding="utf-8"))
        wanted = {r["id"] for r in rubric["tq_criteria"]}
        items = [copy.deepcopy(i) for i in SAVED["items"] if i["id"] in wanted]
        if error_all:
            items = [{"id": i["id"], "title": i["title"], "max_marks": i["max_marks"], "type": "error", "covered": False, "verdict": None,
                      "error": "TypeError: SECRET-RAW-ERROR", "condition_kinds": ["other"]} for i in items]
        out = {**copy.deepcopy(SAVED), "items": items, "totals": match.totals(items, 100.0),
               "metrics": {"llm": {"calls": 3, "errors": [{"purpose": "x", "message": "SECRET"}] * llm_errors}, "pms": {"network_calls": 2, "errors": 0}}}
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / "tq_verdicts.json").write_text(json.dumps(out), encoding="utf-8")
        return out
    return run


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    for module in (evidence_check, technical_check):
        monkeypatch.setattr(module, "_ACTIVE", None)
        monkeypatch.setattr(module, "_THREAD", None)
        monkeypatch.setattr(module, "PMS_CHECK", lambda: True)
    monkeypatch.setattr(match, "run", fake_match())
    settings = tmp_path / "gate.json"  # all kinds closed, as at the start
    settings.write_text(json.dumps({"show_hints": False, "kinds": {k: {"eligibility": "not passed", "technical": "not passed"} for k in K.KINDS}}))
    monkeypatch.setenv("KIND_GATE_SETTINGS", str(settings))
    yield
    technical_check.wait_idle(10)
    evidence_check.wait_idle(10)


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    cfg = make_settings(tmp_path)
    for module in (jobs, rubric_api, job_views):
        monkeypatch.setattr(module, "settings", cfg, raising=False)
    with TestClient(app) as c:
        yield c


def _job(client, rubric=RUBRIC) -> str:
    r = client.post("/api/jobs/import", files=[("rubric", ("rubric.json", json.dumps(rubric).encode(), "application/json"))])
    assert r.status_code == 201, r.text
    return r.json()["job_id"]


def _check(client, job_id):
    r = client.post(f"/api/jobs/{job_id}/technical-evidence/check", json={})
    if r.status_code == 202:
        assert technical_check.wait_idle(10)
    return r


def _open(tmp_path: Path, monkeypatch, kinds: set[str]) -> None:
    path = tmp_path / "gate_open.json"
    path.write_text(json.dumps({"kinds": {k: {"eligibility": "passed" if k in kinds else "x", "technical": "passed" if k in kinds else "x"} for k in K.KINDS}}))
    monkeypatch.setenv("KIND_GATE_SETTINGS", str(path))


def _words_on_screen(body: dict) -> str:
    """Every text the browser gets for the rows, except the tender's own titles."""
    rows = body["result"]["rows"].values()
    return json.dumps([{k: v for k, v in r.items() if k not in ("title", "id", "link")} for r in rows])


# ------------------------------------------------------------------ lifecycle

def test_never_checked_unknown_job_and_no_marks_table(client):
    job = _job(client)
    assert client.get(f"/api/jobs/{job}/technical-evidence/status").json() == {"state": "never", "busy_other": None, "running": None, "last_attempt": None}
    assert client.get(f"/api/jobs/{job}/technical-evidence").json()["result"] is None
    assert client.get("/api/jobs/00000000-0000-0000-0000-000000000000/technical-evidence").status_code == 404
    bare = _job(client, {**RUBRIC, "tq_criteria": [], "evaluation_method": {"type": "L1"}})
    r = _check(client, bare)
    assert r.status_code == 409 and r.json()["detail"] == technical_check.MSG_NO_ROWS
    lost = _job(client, {**RUBRIC, "tq_criteria": [], "evaluation_method": {"type": "QCBS", "technical_weight": 0.7}})  # C39: the table exists or was missed
    r = _check(client, lost)
    assert r.status_code == 409 and r.json()["detail"] == "The marks table was not found. Look for it in the tender."


def test_a_check_runs_on_a_snapshot_with_the_gate_and_is_audited(client, monkeypatch):
    calls: list = []
    monkeypatch.setattr(match, "run", fake_match(calls=calls))
    job = _job(client)
    r = _check(client, job)
    assert r.status_code == 202
    run_id = r.json()["running"]["run_id"]
    rubric_path, out_dir, _ = calls[0]
    run_dir = jobs.job_dir(job) / "technical" / "runs" / run_id
    assert out_dir == run_dir and rubric_path == run_dir / "rubric.json"
    assert rubric_path.read_bytes() == (jobs.job_dir(job) / "rubric.json").read_bytes()
    stored = json.loads((run_dir / "tq_verdicts.json").read_text())
    assert stored["kind_gate"]["passed"] == []  # written through the gate
    state = json.loads((jobs.job_dir(job) / "technical" / "state.json").read_text())
    assert state["latest_done"] == run_id and [a["action"] for a in state["audit"]] == ["check_started", "check_done"]
    body = client.get(f"/api/jobs/{job}/technical-evidence").json()
    assert body["state"] == "done" and body["result"]["freshness"] == "current" and body["result"]["totals_complete"]
    assert not (jobs.job_dir(job) / "desk.json").exists()  # the team's own marking is never touched


def test_one_check_at_a_time_across_eligibility_and_technical(client, monkeypatch):
    gate = threading.Event()
    monkeypatch.setattr(match, "run", fake_match(gate=gate))
    job, other = _job(client), _job(client, {**RUBRIC, "tender_meta": {"title": "Other tender"}})
    assert client.post(f"/api/jobs/{job}/technical-evidence/check").status_code == 202
    try:
        busy = client.post(f"/api/jobs/{other}/technical-evidence/check")
        assert busy.status_code == 409 and "Cloud ERP" in busy.json()["detail"]
        pq = client.post(f"/api/jobs/{other}/evidence/check")
        assert pq.status_code == 409 and "Cloud ERP" in pq.json()["detail"]
        assert client.get(f"/api/jobs/{other}/evidence/status").json()["busy_other"] == {"title": "Cloud ERP"}
        assert client.get(f"/api/jobs/{job}/technical-evidence/status").json()["busy_other"] is None
        assert client.get(f"/api/jobs/{job}/evidence/status").json()["busy_other"] == {"title": "Cloud ERP"}
    finally:
        gate.set()
    assert technical_check.wait_idle(10)
    assert client.get(f"/api/jobs/{other}/evidence/status").json()["busy_other"] is None


@pytest.mark.parametrize("runner, message", [
    (fake_match(raise_exc=RuntimeError("SECRET-RAW-ERROR")), evidence_check.MSG_GENERIC),
    (fake_match(error_all=True), evidence_check.MSG_GENERIC),
    (fake_match(llm_errors=2), technical_check.MSG_PARTIAL_LLM),
])
def test_failure_keeps_the_previous_result(client, monkeypatch, runner, message):
    job = _job(client)
    assert _check(client, job).status_code == 202
    first = client.get(f"/api/jobs/{job}/technical-evidence").json()["result"]["run_id"]
    monkeypatch.setattr(match, "run", runner)
    assert _check(client, job).status_code == 202
    body = client.get(f"/api/jobs/{job}/technical-evidence").json()
    assert body["state"] == "failed" and body["last_attempt"]["message"] == message
    assert body["result"]["run_id"] == first and "SECRET" not in json.dumps(body)


def test_a_check_cut_by_a_restart_reads_interrupted(client):
    job = _job(client)
    directory = jobs.job_dir(job)
    (directory / "technical").mkdir()
    (directory / "technical" / "state.json").write_text(json.dumps({"attempts": [{"run_id": "20261224-100000", "status": "running", "by": "x"}], "latest_done": None, "audit": []}))
    body = client.get(f"/api/jobs/{job}/technical-evidence").json()
    assert body["state"] == "interrupted" and body["last_attempt"]["message"] == evidence_check.MSG_INTERRUPTED


def test_no_pms_no_check(client, monkeypatch):
    monkeypatch.setattr(technical_check, "PMS_CHECK", lambda: False)
    r = _check(client, _job(client))
    assert r.status_code == 503 and r.json()["detail"] == evidence_check.MSG_NO_PMS


# ------------------------------------------------------------------ the gate on screen and in the report

def test_a_closed_kind_never_shows_an_answer_or_proven_marks(client):
    job = _job(client)
    _check(client, job)
    body = client.get(f"/api/jobs/{job}/technical-evidence").json()
    rows = body["result"]["rows"]
    assert set(rows) == {i["id"] for i in SAVED["items"]}
    covered = [r for r in rows.values() if r["covered"]]
    assert covered and all(r["verdict"] == G.UTV and r["person_decides"] for r in covered)
    assert all(not r["proven_marks"] for r in rows.values())
    assert all(u["status"] != "proven" for r in rows.values() for u in r["units"])
    assert not VERDICT_WORDS.search(_words_on_screen(body))
    assert not re.search(r"\bProven:", _words_on_screen(body))
    assert body["result"]["totals"]["proven_marks"] == 0
    assert body["result"]["counts"]["meets"] == body["result"]["counts"]["partial"] == body["result"]["counts"]["not_met"] == 0
    tq1 = rows["TQ-1"]  # the saved run proved 10 marks here: now they are possible, with the papers
    assert tq1["possible_marks"] == 10 and tq1["evidence"] and tq1["kinds_not_passed"] == ["Age of the company"]
    assert tq1["evidence"][0]["pms_doc_id"] == "6a954a67e1fa19e1090eb968"
    person = rows["TQ-8"]  # people score it: marks for a person, no suggestion
    assert person["needs_person_marks"] == 10 and person["verdict"] is None
    run_dir = next((jobs.job_dir(job) / "technical" / "runs").iterdir())
    report = (run_dir / "tq_report.md").read_text()
    assert not re.search(r"\*Evidence:\* (?:Meets|Partially Meets|Does Not Meet)|\bProven:", report)


def test_a_setting_opened_later_never_opens_a_stored_run(client, tmp_path, monkeypatch):
    job = _job(client)
    _check(client, job)  # made while everything was closed
    _open(tmp_path, monkeypatch, OPEN_ALL)
    rows = client.get(f"/api/jobs/{job}/technical-evidence").json()["result"]["rows"]
    assert all(not r["proven_marks"] for r in rows.values())


def test_a_kind_open_when_the_run_was_made_and_now_shows_the_apps_marks(client, tmp_path, monkeypatch):
    _open(tmp_path, monkeypatch, {"years_in_field", "company_age"})
    job = _job(client)
    _check(client, job)
    rows = client.get(f"/api/jobs/{job}/technical-evidence").json()["result"]["rows"]
    assert rows["TQ-1"]["proven_marks"] == 10 and rows["TQ-1"]["verdict"] == "Meets" and not rows["TQ-1"]["person_decides"]
    assert rows["TQ-7a"]["proven_marks"] == 0 and rows["TQ-7a"]["person_decides"]  # certificates stay closed
    monkeypatch.setenv("KIND_GATE_SETTINGS", str(tmp_path / "gate.json"))  # closed again: the stored run closes too
    rows = client.get(f"/api/jobs/{job}/technical-evidence").json()["result"]["rows"]
    assert rows["TQ-1"]["proven_marks"] == 0 and rows["TQ-1"]["verdict"] == G.UTV


def test_the_browser_gets_only_whitelisted_fields(client):
    job = _job(client)
    _check(client, job)
    text = json.dumps(client.get(f"/api/jobs/{job}/technical-evidence").json())
    for word in ("reading", "scheme", "app_verdict", "\"app\"", "pms_cache", "extracted_by", "fact_check", "values", "type_reason", "\"pq\""):
        assert word not in text, word


def test_eligibility_rows_of_a_closed_kind_show_no_answer_on_screen(client, monkeypatch):
    """The same promise for the Eligibility tab, with the real gate (the evidence tests replace it)."""
    from test_evidence_check import fake_runner

    from backend.app.kind_gate.run import run_pq  # noqa: F401 - the app's runner, here with a fake matcher behind it

    def gated(rubric_path, out_dir, *, tender_id=None):
        res = fake_runner()(rubric_path, out_dir, tender_id=tender_id)
        v = G.gate_pq(res["verdicts"])
        (Path(out_dir) / "verdicts.json").write_text(json.dumps(v), encoding="utf-8")
        return {"verdicts": v}
    monkeypatch.setattr(evidence_check, "RUNNER", gated)
    job = _job(client, {**RUBRIC, "pq_criteria": [{"id": "PQ-1", "stage": "bid", "title": "Turnover", "requirement": "Average turnover of Rs 10 Cr"},
                                                   {"id": "PQ-2", "stage": "bid", "title": "Experience", "requirement": "Two similar projects"}]})
    assert client.post(f"/api/jobs/{job}/evidence/check").status_code == 202
    assert evidence_check.wait_idle(10)
    result = client.get(f"/api/jobs/{job}/evidence").json()["result"]
    shown = [c for c in result["criteria"].values() if c["shown"]]
    assert shown and all(c["verdict"] == G.UTV and c.get("person_decides") for c in shown)
    assert not VERDICT_WORDS.search(json.dumps([{k: v for k, v in c.items() if k != "parts"} | {"parts": [{k: p[k] for k in p if k != "part"} for p in c["parts"]]} for c in shown]))
    assert result["counts"]["meets"] == result["counts"]["partial"] == result["counts"]["not_met"] == 0
    assert all("hint" not in c for c in shown)  # the hint is off by default


def test_the_hint_shows_only_when_the_setting_says_so(client, tmp_path, monkeypatch):
    path = tmp_path / "gate_hints.json"
    path.write_text(json.dumps({"show_hints": True, "kinds": {}}))
    monkeypatch.setenv("KIND_GATE_SETTINGS", str(path))
    assert K.hints_on() and not K.passed("eligibility")
    row = G.gate_pq_row({"id": "PQ-1", "verdict": "Meets", "basis": "evidence", "evidence": [{"id": "E1", "file_name": "CA.pdf", "fact": "turnover 12 Cr"}],
                         "parts": [{"part": "Turnover", "check_type": "turnover", "verdict": "Meets", "explanation": "12 Cr", "evidence_ids": ["E1"]}]}, set())
    shaped = evidence_check._shape_criterion(row)
    assert shaped["hint"] == "All parts found, please confirm." and not VERDICT_WORDS.search(shaped["hint"])
    monkeypatch.setattr(evidence_check, "HINTS", lambda: False)
    assert "hint" not in evidence_check._shape_criterion(row)


# ------------------------------------------------------------------ freshness

def test_a_changed_row_is_hidden_and_the_totals_say_they_are_incomplete(client):
    job = _job(client)
    _check(client, job)
    path = jobs.job_dir(job) / "rubric.json"
    rubric = json.loads(path.read_text())
    rubric["tq_criteria"][0]["max_marks"] = 12
    rubric["tq_criteria"].append({"id": "TQ-99", "title": "New row", "max_marks": 3})
    path.write_text(json.dumps(rubric))
    result = client.get(f"/api/jobs/{job}/technical-evidence").json()["result"]
    assert result["freshness"] == "outdated" and result["rows"]["TQ-1"] == {"link": "changed", "shown": False}
    assert result["rows"]["TQ-2"]["shown"] and result["new_ids"] == ["TQ-99"] and not result["totals_complete"]
    assert result["heading_minimums"] == []


def test_a_changed_marking_method_hides_every_row(client):
    job = _job(client)
    _check(client, job)
    path = jobs.job_dir(job) / "rubric.json"
    rubric = json.loads(path.read_text())
    rubric["evaluation_method"]["total_technical_marks"] = 90
    path.write_text(json.dumps(rubric))
    rows = client.get(f"/api/jobs/{job}/technical-evidence").json()["result"]["rows"]
    assert not any(r["shown"] for r in rows.values())


def test_the_same_content_written_again_is_equivalent(client):
    job = _job(client)
    _check(client, job)
    path = jobs.job_dir(job) / "rubric.json"
    path.write_text(json.dumps(json.loads(path.read_text()), indent=3))
    assert client.get(f"/api/jobs/{job}/technical-evidence").json()["result"]["freshness"] == "equivalent"


# ------------------------------------------------------------------ extraction warnings on the job

def test_extraction_warnings_from_status_and_rubric(tmp_path):
    from backend.app.read_warnings import extraction_warnings

    (tmp_path / "status.json").write_text(json.dumps({"status": "incomplete", "completeness_problem": "a step failed: corrigendum 2 not read",
                                                      "pages_failed": 2, "issues": ["amendment pages could not be read: C2.pdf page(s) 3",
                                                                                    "B.pdf has the same text as A.pdf; the duplicate was not used",
                                                                                    "Traceback (most recent call last) SECRET"]}))
    (tmp_path / "rubric.json").write_text(json.dumps({"tender_meta": {"extraction_warning": "amendment pages could not be read: C2.pdf page(s) 3; text cut at page 40"},
                                                      "validation": {"warnings": [{"check": "reading", "message": "text cut at page 40"},
                                                                                  {"check": "gap", "message": "dates: not stated"}]}}))
    w = extraction_warnings(tmp_path)
    assert w == ["The reading is incomplete: a step failed: corrigendum 2 not read", "2 pages could not be read.",
                 "Amendment pages could not be read: C2.pdf page(s) 3", "A step of the reading failed (details are in the server log).", "Text cut at page 40"]
    assert extraction_warnings(tmp_path / "missing") == []


def test_both_sections_get_the_warnings_and_every_result_the_note(client, monkeypatch):
    from backend.app.read_warnings import READ_NOTE
    from test_evidence_check import fake_runner

    job = _job(client)
    _check(client, job)
    monkeypatch.setattr(evidence_check, "RUNNER", fake_runner())
    assert client.post(f"/api/jobs/{job}/evidence/check").status_code == 202 and evidence_check.wait_idle(10)
    tq, pq = (client.get(f"/api/jobs/{job}/{p}").json() for p in ("technical-evidence", "evidence"))
    assert tq["extraction_warnings"] == pq["extraction_warnings"] == []
    assert not any("read_note" in r for r in tq["result"]["rows"].values())
    status = jobs.job_dir(job) / "status.json"
    s = json.loads(status.read_text())
    status.write_text(json.dumps({**s, "issues": ["RFP pages could not be read from the image: rfp.pdf p.4"]}))
    tq, pq = (client.get(f"/api/jobs/{job}/{p}").json() for p in ("technical-evidence", "evidence"))
    assert tq["extraction_warnings"] == pq["extraction_warnings"] == ["RFP pages could not be read from the image: rfp.pdf p.4"]
    assert all(r["read_note"] == READ_NOTE for r in tq["result"]["rows"].values() if r["shown"])
    assert all(c["read_note"] == READ_NOTE for c in pq["result"]["criteria"].values() if c["shown"])


# ------------------------------------------------------------------ independent review of 955ad8d: findings 1 to 6

ANSWER_WORDS = re.compile(r"\b(?:Meets|Partially Meets|Does Not Meet)\b|\bProven:")


def _report(job) -> str:
    run_dir = next((jobs.job_dir(job) / "technical" / "runs").iterdir())
    return (run_dir / "tq_report.md").read_text()


def test_no_free_text_of_a_closed_row_names_an_answer(client, monkeypatch):
    """Finding 1: the matcher copies eligibility answers into open points and other texts; none may reach a screen or the report."""
    saved = copy.deepcopy(SAVED)
    said = "net worth of ₹10 Cr: [Net worth FY 2025-26] Does Not Meet: net worth 6 Cr is below 10 Cr"
    for i in saved["items"]:
        if not i.get("covered"):
            continue
        for key in ("to_confirm", "to_get", "needs_review", "notes", "not_counted"):
            i[key] = list(i.get(key) or []) + [said, "positive net worth: Partially Meets (one year missing)"]
        i.update(person_reason=f"the marks could not be calculated; {said}", basis=f"Proven: {said}", summary=f"Proven: ISO 9001. {said}",
                 step={"reached": None, "next": None, "text": "Meets the top step"})
        for u in i.get("units") or []:
            u.update(why=list(u.get("why") or []) + [said], to_get=f"proof that settles: [ISO 45001] Partially Meets: validity on the bid date")
    monkeypatch.setattr(sys.modules[__name__], "SAVED", saved)
    job = _job(client)
    _check(client, job)
    body = client.get(f"/api/jobs/{job}/technical-evidence").json()
    assert not ANSWER_WORDS.search(_words_on_screen(body))
    assert "net worth 6 Cr" in _words_on_screen(body) and "below" not in _words_on_screen(body)  # the figure stays, the verdict and the comparison with the limit go
    report = "\n".join(l for l in _report(job).split("\n") if not l.startswith(("## ", "| Row", "|---")))
    assert not ANSWER_WORDS.search(report.replace("*Evidence:* Unable to Verify", ""))


def test_open_points_of_the_real_matcher_carry_no_answer(monkeypatch):
    """Finding 1 with the matcher's own code (the reviewer's scenario): net worth answered Does Not Meet, all kinds closed."""
    from datetime import date
    from types import SimpleNamespace as NS

    from backend.app.qualify import pipeline
    from backend.app.qualify_tq import evidence as E
    from test_qualify_tq_whole_row import item, pq_answer, turnover_of

    monkeypatch.setattr(E.C, "fy_period", lambda c, t, d=None: E.R.read(t, c.bid_date, financial=True))
    monkeypatch.setattr(E, "turnover", lambda *a: {**turnover_of(20)(*a), "net_worth": "Meets"})
    monkeypatch.setattr(pipeline, "_judge_row", lambda c, crit: {**pq_answer("net_worth", "nothing")(c, None, crit["requirement"], None),
                                                                 "verdict": "Does Not Meet", "explanation": "[Net worth FY 2025-26] Does Not Meet: net worth 6 Cr is below 10 Cr"})
    ctx = NS(llm=NS(enabled=False, unguarded="test of the rules alone"), tender={}, bid_date=date(2026, 6, 1), identity={"incorporated": date(1997, 1, 1), "legal_name": "X"},
             ambiguities=[], doc=lambda *a, **k: ({}, {1: "x"}), company_docs=lambda: [])
    row = match.evaluate_item(ctx, item("Annual turnover", "Average annual turnover of Rs. 5 crore and a positive net worth not below Rs. 10 crore: 10 marks."))
    out = technical_check.at_reading({"items": [row], "totals": match.totals([row], 10.0), "tender": {"title": "t", "bid_date": None, "bid_date_source": ""}})
    shaped = technical_check.shape_row(out["items"][0])
    assert shaped["person_decides"] and not ANSWER_WORDS.search(json.dumps({k: v for k, v in shaped.items() if k != "title"}))
    assert not [l for l in match.report(out).split("\n") if ANSWER_WORDS.search(l) and not l.startswith(("## ", "|"))]


def test_a_closed_row_that_fails_on_a_fact_decides_no_minimum_and_no_total(client, monkeypatch):
    """Finding 2: 'not available' marks of a closed row go to a person; the heading minimum stays open."""
    saved = copy.deepcopy(SAVED)
    it = next(i for i in saved["items"] if i["covered"])
    it.update(verdict="Does Not Meet", evidence_verdict="Does Not Meet", proven_marks=0.0, possible_marks=0.0, needs_person_marks=0.0,
              not_available_marks=it["max_marks"], basis="average turnover 3 Cr, below the lowest slab of 5 Cr", step=None)
    monkeypatch.setattr(sys.modules[__name__], "SAVED", saved)
    rubric = copy.deepcopy(RUBRIC)
    rubric["evaluation_method"]["category_minimums"] = [{"name": "Financial strength", "min_percent": 60, "criterion_ids": [it["id"]]}]
    job = _job(client, rubric)
    _check(client, job)
    result = client.get(f"/api/jobs/{job}/technical-evidence").json()["result"]
    row = result["rows"][it["id"]]
    assert row["verdict"] == G.UTV and row["not_available_marks"] == 0 and row["needs_person_marks"] == it["max_marks"]
    assert [m["state"] for m in result["heading_minimums"]] == ["open"]
    total = result["totals"]
    assert total["proven_marks"] + total["possible_marks"] + total["needs_person_marks"] + total["not_available_marks"] == pytest.approx(total["max_marks"])


def test_a_run_with_failed_pms_reads_fails_and_keeps_the_previous_result(client, monkeypatch):
    """Finding 3: rows would read 'Nothing found in PMS', which is untrue."""
    job = _job(client)
    _check(client, job)
    first = client.get(f"/api/jobs/{job}/technical-evidence").json()["result"]["run_id"]
    inner = fake_match()

    def run(rubric_path, out_dir, **kw):
        out = inner(rubric_path, out_dir, **kw)
        out["metrics"] = {"llm": {"calls": 3, "errors": []}, "pms": {"network_calls": 40, "errors": 25}}
        (Path(out_dir) / "tq_verdicts.json").write_text(json.dumps(out))
        return out
    monkeypatch.setattr(match, "run", run)
    _check(client, job)
    body = client.get(f"/api/jobs/{job}/technical-evidence").json()
    assert body["state"] == "failed" and body["last_attempt"]["message"] == evidence_check.MSG_PMS_PARTIAL and body["result"]["run_id"] == first


def test_a_run_stopped_before_the_gate_leaves_no_answer_on_disk(client, monkeypatch):
    """Finding 4: match.run writes the app's own answer first; a stop before the gate must not leave it."""
    from backend.app.kind_gate import run as gate_run

    inner = fake_match()

    def run(rubric_path, out_dir, **kw):
        out = inner(rubric_path, out_dir, **kw)
        (Path(out_dir) / "tq_report.md").write_text(match.report(out))
        return out
    monkeypatch.setattr(match, "run", run)
    monkeypatch.setattr(gate_run, "gate_tq", lambda *a: (_ for _ in ()).throw(SystemExit("killed")))
    job = _job(client)
    _check(client, job)
    run_dir = next((jobs.job_dir(job) / "technical" / "runs").iterdir())
    assert client.get(f"/api/jobs/{job}/technical-evidence").json()["state"] == "failed"
    assert not (run_dir / "tq_report.md").exists() and not (run_dir / "tq_verdicts.json").exists()


def test_an_interrupted_run_leaves_no_ungated_files(client):
    job = _job(client)
    run_dir = jobs.job_dir(job) / "technical" / "runs" / "20261224-100000"
    run_dir.mkdir(parents=True)
    (run_dir / "tq_verdicts.json").write_text(json.dumps(SAVED))  # the matcher's own answer, no gate
    (run_dir / "tq_report.md").write_text("Proven: x")
    (jobs.job_dir(job) / "technical" / "state.json").write_text(json.dumps({"attempts": [{"run_id": "20261224-100000", "status": "running"}], "latest_done": None, "audit": []}))
    assert client.get(f"/api/jobs/{job}/technical-evidence").json()["state"] == "interrupted"
    assert not (run_dir / "tq_verdicts.json").exists() and not (run_dir / "tq_report.md").exists()


def test_eligibility_runs_that_fail_leave_no_ungated_files(client, monkeypatch):
    def run(rubric_path, out_dir, *, tender_id=None):
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / "verdicts.json").write_text(json.dumps({"criteria": [{"id": "PQ-1", "verdict": "Meets"}]}))
        (Path(out_dir) / "report.md").write_text("Meets")
        raise RuntimeError("stopped before the gate")
    monkeypatch.setattr(evidence_check, "RUNNER", run)
    job = _job(client)
    assert client.post(f"/api/jobs/{job}/evidence/check").status_code == 202 and evidence_check.wait_idle(10)
    run_dir = next((jobs.job_dir(job) / "evidence" / "runs").iterdir())
    assert not (run_dir / "verdicts.json").exists() and not (run_dir / "report.md").exists()


def test_one_unread_corrigendum_is_one_line_and_the_limit_says_so(tmp_path):
    """Finding 5."""
    from backend.app.read_warnings import MAX_WARNINGS, extraction_warnings

    m = ("MODEL GAP: reading the corrigenda got no answer for 1 item(s) (the model server failed (HTTP 500)); conditions, amounts and dates "
         "may be the old ones; do not rely on them before the corrigendum is read")
    (tmp_path / "status.json").write_text(json.dumps({"status": "incomplete", "completeness_problem": m, "issues": [m]}))
    (tmp_path / "rubric.json").write_text(json.dumps({"tender_meta": {"extraction_warning": m}, "extraction": {"unanswered": [{"message": m}]},
                                                      "validation": {"completeness_problem": m, "warnings": [{"check": "reading", "message": m}]}}))
    assert len(extraction_warnings(tmp_path)) == 1
    many = [f"RFP page {n} could not be read from the image" for n in range(20)]
    (tmp_path / "status.json").write_text(json.dumps({"issues": many}))
    (tmp_path / "rubric.json").write_text("{}")
    w = extraction_warnings(tmp_path)
    assert len(w) == MAX_WARNINGS and w[-1] == f"And {20 - MAX_WARNINGS + 1} more warnings in the job's reading log."


def test_two_rows_with_one_id_are_neither_shown_nor_added(client, monkeypatch):
    """Finding 6."""
    saved = copy.deepcopy(SAVED)
    twin = copy.deepcopy(saved["items"][0])
    saved["items"].append(twin)
    monkeypatch.setattr(sys.modules[__name__], "SAVED", saved)
    job = _job(client)
    _check(client, job)
    result = client.get(f"/api/jobs/{job}/technical-evidence").json()["result"]
    assert result["rows"][twin["id"]] == {"link": "duplicate", "shown": False} and not result["totals_complete"]
    assert result["totals"]["max_marks"] == sum(i["max_marks"] for i in SAVED["items"][1:-1])


def test_no_real_warning_is_lost_beside_another(tmp_path):
    """Review of 77364ce: short messages that stand only in extraction_warning, and 'p.4' beside 'p.40', are shown."""
    from backend.app.read_warnings import extraction_warnings

    gap = "MODEL GAP: reading the corrigenda got no answer for 1 item(s); conditions, amounts and dates may be the old ones"
    for short in ("technical rows add up to 90, not 100", "no eligibility criteria found"):
        (tmp_path / "status.json").write_text(json.dumps({"issues": [gap]}))
        (tmp_path / "rubric.json").write_text(json.dumps({"tender_meta": {"extraction_warning": f"{short}; {gap}"}}))
        w = extraction_warnings(tmp_path)
        assert len(w) == 2 and w[1].lower() == short and w[0].startswith("MODEL GAP")
    four, forty = "RFP pages could not be read from the image: rfp.pdf p.4", "RFP pages could not be read from the image: rfp.pdf p.40"
    (tmp_path / "status.json").write_text(json.dumps({"issues": [forty, four]}))
    (tmp_path / "rubric.json").write_text(json.dumps({"tender_meta": {"extraction_warning": f"{forty}; {four}; text cut at page 40"}}))
    assert extraction_warnings(tmp_path) == [forty, four, "Text cut at page 40"]


# ------------------------------------------------------------------ the settings as deployed (Vansh, 24 Dec 2026)

def test_the_deployed_settings_show_hints_with_every_kind_closed_and_no_answer(client, monkeypatch):
    """settings.json itself (no override): hints on, no kind open; every closed eligibility row carries a hint and none names an answer."""
    monkeypatch.delenv("KIND_GATE_SETTINGS", raising=False)
    assert K.hints_on() and K.passed("eligibility") == set() and K.passed("technical") == set()
    ev = [{"id": "E1", "file_name": "CA.pdf", "page": 2, "quote": "Turnover 12 Cr", "fact": "average turnover 12 Cr"}]
    rows = [  # what the matcher may say, for several kinds
        {"id": "PQ-1", "verdict": "Meets", "basis": "evidence", "evidence": ev,
         "parts": [{"part": "Average turnover", "check_type": "turnover", "verdict": "Meets", "explanation": "average 12 Cr against 10 Cr", "evidence_ids": ["E1"]}]},
        {"id": "PQ-2", "verdict": "Does Not Meet", "basis": "evidence", "evidence": ev,
         "parts": [{"part": "Net worth", "check_type": "net_worth", "verdict": "Does Not Meet", "explanation": "net worth 6 Cr is below 10 Cr", "evidence_ids": ["E1"]}]},
        {"id": "PQ-3", "verdict": "Partially Meets", "basis": "evidence", "evidence": ev, "gaps": ["completion certificate not found in PMS"],
         "parts": [{"part": "Similar projects", "check_type": "similar_experience", "verdict": "Partially Meets", "explanation": "one of two projects shown",
                    "gaps": ["completion certificate not found in PMS"], "evidence_ids": ["E1"]}]},
        {"id": "PQ-4", "verdict": "Unable to Verify", "basis": "no_evidence", "evidence": [], "gaps": ["ISO 9001 not found in PMS"],
         "parts": [{"part": "ISO 9001", "check_type": "certification", "verdict": "Unable to Verify", "explanation": "no certificate", "gaps": ["ISO 9001 not found in PMS"]}]},
    ]

    def gated(rubric_path, out_dir, *, tender_id=None):
        from backend.app.qualify import link

        raw, rubric = link.read_rubric(rubric_path)
        by_id = {r["id"]: r for r in rubric["pq_criteria"]}
        crit = [{**r, "criterion_fingerprint": link.criterion_fingerprint(by_id[r["id"]])} for r in copy.deepcopy(rows)]
        v = G.gate_pq({"schema_version": "qualify/2", "extraction": link.extraction_block(raw, rubric, Path(rubric_path), tender_id=tender_id, tender_id_source="flag"),
                       "criteria": crit})
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / "verdicts.json").write_text(json.dumps(v))
        (Path(out_dir) / "metrics.json").write_text(json.dumps({"pms": {"network_calls": 1, "errors": 0}, "llm": {"calls": 0}}))
        return {"verdicts": v}
    monkeypatch.setattr(evidence_check, "RUNNER", gated)
    monkeypatch.setattr(evidence_check, "at_reading", G.at_reading)
    rubric = {**RUBRIC, "pq_criteria": [{"id": r["id"], "stage": "bid", "title": r["parts"][0]["part"], "requirement": r["parts"][0]["part"]} for r in rows]}
    job = _job(client, rubric)
    assert client.post(f"/api/jobs/{job}/evidence/check").status_code == 202 and evidence_check.wait_idle(10)
    result = client.get(f"/api/jobs/{job}/evidence").json()["result"]
    shown = [c for c in result["criteria"].values() if c["shown"]]
    assert len(shown) == 4 and all(c["verdict"] == G.UTV and c["person_decides"] for c in shown)
    hints = {cid: c.get("hint") for cid, c in result["criteria"].items()}
    assert all(hints.values()), hints
    assert hints["PQ-1"] == "All parts found, please confirm."
    assert hints["PQ-4"].startswith("Not found:")
    text = json.dumps([{k: v for k, v in c.items() if k != "parts"} | {"parts": [{k: p[k] for k in p if k != "part"} for p in c["parts"]]} for c in shown])
    assert not VERDICT_WORDS.search(text)
    assert result["counts"]["meets"] == result["counts"]["partial"] == result["counts"]["not_met"] == 0


def test_the_shipped_settings_file_has_hints_on_and_no_kind_passed():
    """Review of c117765, test 1: the file itself, not a copy."""
    data = json.loads(K.SETTINGS.read_text(encoding="utf-8"))
    assert data["show_hints"] is True
    assert not [k for k, v in data["kinds"].items() for side in K.SIDES if v.get(side) == "passed"]


def test_the_shipped_settings_technical_side_and_report_name_no_answer(client, monkeypatch):
    """Test 2, technical: with settings.json itself, a new run shows no answer on screen or in tq_report.md."""
    monkeypatch.delenv("KIND_GATE_SETTINGS", raising=False)
    job = _job(client)
    _check(client, job)
    body = client.get(f"/api/jobs/{job}/technical-evidence").json()
    assert not ANSWER_WORDS.search(_words_on_screen(body)) and body["result"]["totals"]["proven_marks"] == 0
    report = "\n".join(l for l in _report(job).split("\n") if not l.startswith(("## ", "| Row", "|---")))
    assert not ANSWER_WORDS.search(report.replace("*Evidence:* Unable to Verify", ""))


def _pq_job_with(client, monkeypatch, rows, *, gate: bool):
    """An eligibility job whose stored run holds ``rows``; ``gate`` False: a run as fa6284e stored it (no kind_gate key)."""
    from backend.app.kind_gate.run import run_pq  # noqa: F401
    from backend.app.qualify import link
    from backend.app.qualify.report import write_outputs

    def run(rubric_path, out_dir, *, tender_id=None):
        raw, rubric = link.read_rubric(rubric_path)
        by_id = {r["id"]: r for r in rubric["pq_criteria"]}
        crit = [{"title": r["id"], "confidence": "high", "decided_by": "rule+llm", **r, "criterion_fingerprint": link.criterion_fingerprint(by_id[r["id"]])}
                for r in copy.deepcopy(rows)]
        v = {"schema_version": "qualify/2", "mode": "hybrid", "generated_at": "2026-12-24T10:00:00", "summary": {},
             "tender": {"title": "Cloud ERP", "bid_date": "2026-12-18", "bid_date_source": "18/12/2026"}, "extraction": link.extraction_block(raw, rubric, Path(rubric_path), tender_id=tender_id, tender_id_source="flag"), "criteria": crit}
        v = G.gate_pq(v) if gate else v
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / "verdicts.json").write_text(json.dumps(v))
        metrics = {"pms": {"network_calls": 1, "errors": 0, "cache_hits": 0, "replayed": 0}, "llm": {"calls": 0, "errors": []}, "total_seconds": 1}
        (Path(out_dir) / "metrics.json").write_text(json.dumps(metrics))
        if gate:
            write_outputs(Path(out_dir), v, json.loads((Path(out_dir) / "metrics.json").read_text()))
        return {"verdicts": v}
    monkeypatch.setattr(evidence_check, "RUNNER", run)
    monkeypatch.setattr(evidence_check, "at_reading", G.at_reading)
    rubric = {**RUBRIC, "pq_criteria": [{"id": r["id"], "stage": "bid", "title": r["id"], "requirement": f"condition {r['id']}"} for r in rows]}
    job = _job(client, rubric)
    assert client.post(f"/api/jobs/{job}/evidence/check").status_code == 202 and evidence_check.wait_idle(10)
    return job, client.get(f"/api/jobs/{job}/evidence").json()["result"]


EV = [{"id": "E1", "file_name": "CA.pdf", "page": 2, "quote": "Turnover 12 Cr", "fact": "average turnover 12 Cr"}]
MEETS_ROW = {"id": "PQ-1", "verdict": "Meets", "basis": "evidence", "evidence": EV,
             "parts": [{"part": "Average turnover", "check_type": "turnover", "verdict": "Meets", "explanation": "average 12 Cr", "evidence_ids": ["E1"]}]}
DECLARATION = {"id": "PQ-2", "verdict": "Unable to Verify", "basis": "declaration", "evidence": [],
               "parts": [{"part": "Not blacklisted", "check_type": "declaration", "verdict": "Unable to Verify", "explanation": "the bidder declares it"}]}
ERROR_ROW = {"id": "PQ-3", "verdict": "Unable to Verify", "basis": "no_evidence", "error": "TypeError: x", "evidence": [],
             "parts": [{"part": "Turnover", "check_type": "turnover", "verdict": "Unable to Verify", "explanation": "evaluation failed"}]}


def test_the_shipped_settings_eligibility_report_names_no_answer(client, monkeypatch):
    """Test 2, eligibility: a new run shows its hint; no answer in verdict, parts, counts or report.md."""
    monkeypatch.delenv("KIND_GATE_SETTINGS", raising=False)
    job, result = _pq_job_with(client, monkeypatch, [MEETS_ROW], gate=True)
    c = result["criteria"]["PQ-1"]
    assert c["hint"] == "All parts found, please confirm." and c["verdict"] == G.UTV and result["counts"]["meets"] == 0
    assert not VERDICT_WORDS.search(json.dumps([{k: p[k] for k in p if k != "part"} for p in c["parts"]]))
    report = (next((jobs.job_dir(job) / "evidence" / "runs").iterdir()) / "report.md").read_text()
    assert "PQ-1" in report and not re.search(r"\*\*(?:Meets|Partially Meets|Does Not Meet)\*\*|\| (?:Meets|Partially Meets|Does Not Meet) \|", report)


def test_a_run_from_before_the_gate_is_closed_and_never_gets_a_new_runs_hint(client, monkeypatch):
    """Test 3: runs stored by fa6284e (no kind_gate key) have no last check behind their Meets."""
    monkeypatch.delenv("KIND_GATE_SETTINGS", raising=False)
    _, result = _pq_job_with(client, monkeypatch, [MEETS_ROW, DECLARATION, ERROR_ROW], gate=False)
    c = result["criteria"]["PQ-1"]
    assert c["verdict"] == G.UTV and c["person_decides"] and c["hint"] == evidence_check.OLD_RUN_HINT
    text = json.dumps(result)
    assert "All parts found" not in text and "not confirmed by the second check" not in text
    assert "hint" not in result["criteria"]["PQ-2"] and "hint" not in result["criteria"]["PQ-3"]  # test 4, old run


def test_no_hint_on_a_declaration_or_an_error_row(client, monkeypatch):
    """Test 4, new run."""
    monkeypatch.delenv("KIND_GATE_SETTINGS", raising=False)
    _, result = _pq_job_with(client, monkeypatch, [MEETS_ROW, DECLARATION, ERROR_ROW], gate=True)
    assert result["criteria"]["PQ-1"]["hint"] == "All parts found, please confirm."
    assert "hint" not in result["criteria"]["PQ-2"] and "hint" not in result["criteria"]["PQ-3"]


# ------------------------------------------------------------------ runs stored by fa6284e (rolled-back deploy of 663f6dd)

OLD = Path(__file__).parent / "fixtures" / "old_run_fa6284e"


def _old_job(client, rubric_bytes: bytes | None = None, scheme: str | None = None) -> str:
    """A job holding the fa6284e run as it is on disk: the fixed rubric.json bytes, state.json and verdicts.json (scheme /1)."""
    job = _job(client, json.loads((OLD / "rubric.json").read_text(encoding="utf-8")))
    d = jobs.job_dir(job)
    (d / "rubric.json").write_bytes(rubric_bytes if rubric_bytes is not None else (OLD / "rubric.json").read_bytes())
    run = d / "evidence" / "runs" / "20261222-094321"
    run.mkdir(parents=True)
    verdicts = json.loads((OLD / "verdicts.json").read_text(encoding="utf-8"))
    if scheme:
        verdicts["extraction"]["fingerprint_scheme"] = scheme
    (run / "verdicts.json").write_text(json.dumps(verdicts), encoding="utf-8")
    (d / "evidence" / "state.json").write_text((OLD / "state.json").read_text(encoding="utf-8"))
    return job


def _old_rubric(change) -> bytes:
    rubric = json.loads((OLD / "rubric.json").read_text(encoding="utf-8"))
    change(rubric)
    return json.dumps(rubric, indent=2).encode()


@pytest.fixture()
def real_gate(monkeypatch):
    monkeypatch.delenv("KIND_GATE_SETTINGS", raising=False)  # the shipped settings: hints on, every kind closed
    monkeypatch.setattr(evidence_check, "at_reading", G.at_reading)
    evidence_check._LINK_CACHE.clear()


def test_an_old_run_shows_every_row_with_its_papers_and_the_earlier_version_line(client, real_gate):
    assert json.loads((OLD / "verdicts.json").read_text())["extraction"]["fingerprint_scheme"] == "qualify-link/1"
    job = _old_job(client)
    body = client.get(f"/api/jobs/{job}/evidence").json()
    result = body["result"]
    assert result["freshness"] == "current"
    rows = result["criteria"]
    assert set(rows) == {"PQ-1", "PQ-2", "PQ-3", "PQ-4"} and all(r["shown"] for r in rows.values())
    for cid, doc in (("PQ-1", "aaaaaaaaaaaaaaaaaaaaaa01"), ("PQ-2", "aaaaaaaaaaaaaaaaaaaaaa02")):
        r = rows[cid]
        assert r["verdict"] == G.UTV and r["person_decides"] and r["hint"] == evidence_check.OLD_RUN_HINT
        assert [e["pms_doc_id"] for e in r["evidence"]] == [doc]  # the papers, so "View document" shows
    assert rows["PQ-3"]["basis"] == "declaration" and "hint" not in rows["PQ-3"]
    assert rows["PQ-4"]["error"] and "hint" not in rows["PQ-4"]
    text = json.dumps(result)
    assert not VERDICT_WORDS.search(json.dumps([{k: v for k, v in r.items() if k != "parts"} | {"parts": [{k: p[k] for k in p if k != "part"} for p in r["parts"]]}
                                                for r in rows.values()]))
    assert "All parts found" not in text and "not confirmed by the second check" not in text
    assert result["counts"]["meets"] == result["counts"]["partial"] == result["counts"]["not_met"] == 0 and result["counts"]["person"] == 3  # PQ-4 errored: still a person decides
    assert client.get(f"/api/jobs/{job}/technical-evidence").json() | {"extraction_warnings": []} == {
        "state": "never", "busy_other": None, "running": None, "last_attempt": None, "result": None, "extraction_warnings": []}


@pytest.mark.parametrize("label, change, hidden", [
    ("saved again", lambda r: None, set()),
    ("unrelated field", lambda r: r.setdefault("validation", {"note": "x"}), set()),
    ("reference_no (never recorded by scheme /1)", lambda r: r["tender_meta"].update(reference_no="NEW/REF"), set()),
    ("estimated_value (never recorded by scheme /1)", lambda r: r["tender_meta"].update(estimated_value="Rs. 9 Cr"), set()),
    ("title", lambda r: r["tender_meta"].update(title="Another tender"), {"PQ-1", "PQ-2", "PQ-3", "PQ-4"}),
    ("bid date", lambda r: r["tender_meta"].update(final_submission_date="01.03.2027"), {"PQ-1", "PQ-2", "PQ-3", "PQ-4"}),
    ("one requirement", lambda r: r["pq_criteria"][1].update(requirement="The bidder shall hold a valid GST and PAN registration."), {"PQ-2"}),
])
def test_an_old_run_against_a_changed_rubric(client, real_gate, label, change, hidden):
    job = _old_job(client, _old_rubric(change))
    rows = client.get(f"/api/jobs/{job}/evidence").json()["result"]["criteria"]
    assert {cid for cid, r in rows.items() if not r["shown"]} == hidden, label


def test_a_run_of_an_unknown_scheme_shows_nothing(client, real_gate):
    job = _old_job(client, _old_rubric(lambda r: None), scheme="qualify-link/9")
    result = client.get(f"/api/jobs/{job}/evidence").json()["result"]
    assert result["freshness"] == "unknown" and not any(r["shown"] for r in result["criteria"].values())
