"""Key staff check API (DECISIONS 29): the staff demands of a tender, a background run of the staff matcher with the real kind gate behind it,
one check at a time across eligibility, technical and staff, failure, restart, freshness, and no answer of a closed (staff) kind anywhere.
The matcher is replaced by a stand-in that writes a staff run as qualify.pipeline.run(block="staff_requirements") does, with invented people and
papers; the gate (kind_gate.gate.gate_pq) is the real one. No PMS, no LLMThing.
"""
from __future__ import annotations

import copy
import json
import re
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import evidence_check, job_views, rubric_api, staff_check, technical_check
from backend.app.kind_gate import gate as G
from backend.app.kind_gate import kinds as K
from backend.app.main import app
from backend.app.qualify import link
from backend.app.rubric import jobs
from rubric_helpers import make_settings

ANSWER = re.compile(r"\b(?:Meets|Partially Meets|Does Not Meet)\b")
STAFF = [
    {"id": "ST-1", "title": "Project Manager", "requirement": "Project Manager: B.E./MCA with 10 years of experience and PMP certification. CV to be enclosed.",
     "evidence_required": "CV", "category": "personnel", "staff_kind": "role", "stage": "bid", "status": "active", "rfp_page": "p.21", "file": "rfp.pdf", "page": 21,
     "personnel": [{"role": "Project Manager", "count": 1, "years": 10, "degree": "B.E./MCA", "certificates": ["PMP"]}]},
    {"id": "ST-2", "title": "Number of employees", "requirement": "The bidder shall have at least 50 IT professionals on its payroll.",
     "evidence_required": "HR certificate", "category": "manpower_strength", "staff_kind": "headcount", "stage": "bid", "status": "active", "rfp_page": "p.20",
     "file": "rfp.pdf", "page": 20, "personnel": [{"role": "", "count": 50}]},
    {"id": "ST-3", "title": "Onsite support engineer", "requirement": "The selected agency shall deploy one onsite engineer after award.",
     "evidence_required": None, "category": "personnel", "staff_kind": "role", "stage": "post_award", "status": "active", "rfp_page": "p.40", "file": "rfp.pdf", "page": 40,
     "personnel": [{"role": "Onsite engineer", "count": 1}]},
]
RUBRIC = {"tender_meta": {"title": "Records portal (invented)", "final_submission_date": "15/01/2027"},
          "pq_criteria": [{"id": "PQ-1", "stage": "bid", "title": "Turnover", "requirement": "Average turnover of Rs 5 Cr"}],
          "staff_requirements": STAFF, "block_status": {"staff_requirements": {"state": "found", "not_read": [], "dropped": 0, "warnings": [], "complete": True}}}
EV = [{"id": "E1", "pms_doc_id": "bbbbbbbbbbbbbbbbbbbbbb01", "file_name": "CV_Person_A.pdf", "document_type": "CV", "page": 1,
       "quote": "Project Manager, 12 years, PMP certified", "fact": "12 years as project manager; PMP"}]
PLAN = {"ST-1": ("Meets", "staff_roles"), "ST-2": ("Does Not Meet", "personnel")}  # what the matcher may say; every staff kind is closed


def stand_in(*, gate_event: threading.Event | None = None, raise_exc: BaseException | None = None, ungated: bool = False, calls: list | None = None):
    def run(rubric_path, out_dir, *, tender_id=None):
        if calls is not None:
            calls.append((Path(rubric_path), Path(out_dir), tender_id))
        if gate_event is not None:
            assert gate_event.wait(10)
        if raise_exc is not None:
            raise raise_exc
        raw, rubric = link.read_rubric(rubric_path)
        from backend.app.qualify import staff

        crit = []
        for row in staff.rows(rubric):
            verdict, check = PLAN.get(row["id"], ("Unable to Verify", "personnel"))
            crit.append({"id": row["id"], "title": row["title"], "requirement": row["requirement"], "verdict": verdict, "basis": "evidence", "confidence": "high",
                         "decided_by": "rule+llm", "explanation": f"[{row['title']}] {verdict}: 12 years as project manager against 10 asked",
                         "needs_review": False, "review_reasons": [], "evidence": EV, "considered_not_used": [], "gaps": ["PMP certificate not found in PMS"] if verdict != "Meets" else [],
                         "fixable": [], "actions": [], "check_types": [check],
                         "parts": [{"part": row["title"], "check_type": check, "verdict": verdict, "explanation": "12 years as project manager against 10 asked", "evidence_ids": ["E1"]}],
                         "criterion_fingerprint": link.criterion_fingerprint(row)})
        v = {"schema_version": "qualify/2", "mode": "hybrid", "generated_at": "2026-12-26T10:00:00", "criteria": crit,
             "extraction": link.extraction_block(raw, rubric, Path(rubric_path), tender_id=tender_id, tender_id_source="flag") | {"block": "staff_requirements"}}
        v = v if ungated else G.gate_pq(v)
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / "verdicts.json").write_text(json.dumps(v))
        (Path(out_dir) / "metrics.json").write_text(json.dumps({"pms": {"network_calls": 2, "errors": 0}, "llm": {"calls": 1, "errors": []}}))
        return {"verdicts": v}
    return run


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    for module in (evidence_check, technical_check, staff_check):
        monkeypatch.setattr(module, "_ACTIVE", None)
        monkeypatch.setattr(module, "_THREAD", None)
        monkeypatch.setattr(module, "PMS_CHECK", lambda: True)
    monkeypatch.setattr(staff_check, "RUNNER", stand_in())
    monkeypatch.delenv("KIND_GATE_SETTINGS", raising=False)  # the shipped settings: every kind closed, hints on
    evidence_check._LINK_CACHE.clear()
    yield
    staff_check.wait_idle(10)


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


def _check(client, job):
    r = client.post(f"/api/jobs/{job}/staff/check", json={})
    if r.status_code == 202:
        assert staff_check.wait_idle(10)
    return r


def test_every_staff_kind_is_closed_in_the_shipped_settings():
    assert {"staff", "staff_roles"} <= set(K.KINDS) and not K.passed("eligibility") & {"staff", "staff_roles"}


def test_demands_are_listed_before_any_check_and_a_tender_without_them_says_so(client):
    job = _job(client)
    body = client.get(f"/api/jobs/{job}/staff").json()
    assert body["state"] == "never" and body["result"] is None
    rows = {r["id"]: r for r in body["demands"]["rows"]}
    assert set(rows) == {"ST-1", "ST-2", "ST-3"} and rows["ST-1"]["roles"] == ["Project Manager"]
    assert rows["ST-1"]["judged"] and rows["ST-2"]["judged"] and not rows["ST-3"]["judged"]  # what only the winner brings is not judged
    old = _job(client, {k: v for k, v in RUBRIC.items() if k not in ("staff_requirements", "block_status")})
    assert client.get(f"/api/jobs/{old}/staff").json()["demands"]["read"] is False
    r = _check(client, old)
    assert r.status_code == 409 and r.json()["detail"] == staff_check.MSG_NOT_READ


def test_a_check_runs_the_staff_block_and_every_row_reads_a_person_decides(client, monkeypatch):
    calls: list = []
    monkeypatch.setattr(staff_check, "RUNNER", stand_in(calls=calls))
    job = _job(client)
    assert _check(client, job).status_code == 202
    rubric_path, out_dir, tender_id = calls[0]
    assert rubric_path == jobs.job_dir(job) / "rubric.json" and out_dir.parent == jobs.job_dir(job) / "staff" / "runs" and tender_id == job
    body = client.get(f"/api/jobs/{job}/staff").json()
    result = body["result"]
    assert body["state"] == "done" and result["freshness"] == "current"
    rows = result["criteria"]
    assert set(rows) == {"ST-1", "ST-2"} and all(r["shown"] and r["verdict"] == G.UTV and r["person_decides"] for r in rows.values())
    assert rows["ST-1"]["evidence"][0]["pms_doc_id"] == "bbbbbbbbbbbbbbbbbbbbbb01"  # View document
    assert rows["ST-1"]["kinds_not_passed"] and rows["ST-1"].get("hint")  # hints on (Vansh): a sorting line, never an answer
    text = json.dumps([{k: v for k, v in r.items() if k != "parts"} | {"parts": [{k: p[k] for k in p if k != "part"} for p in r["parts"]]} for r in rows.values()])
    assert not ANSWER.search(text)
    assert result["counts"]["meets"] == result["counts"]["not_met"] == 0 and result["counts"]["person"] == 2
    assert not (jobs.job_dir(job) / "desk.json").exists()


def test_one_check_at_a_time_across_all_three_checks(client, monkeypatch):
    event = threading.Event()
    monkeypatch.setattr(staff_check, "RUNNER", stand_in(gate_event=event))
    job, other = _job(client), _job(client)
    assert client.post(f"/api/jobs/{job}/staff/check").status_code == 202
    try:
        for path in ("staff/check", "evidence/check", "technical-evidence/check"):
            r = client.post(f"/api/jobs/{other}/{path}")
            assert r.status_code == 409 and "Records portal" in r.json()["detail"], path
        assert client.get(f"/api/jobs/{other}/evidence/status").json()["busy_other"] == {"title": "Records portal (invented)"}
    finally:
        event.set()
    assert staff_check.wait_idle(10)


def test_a_failed_or_ungated_run_keeps_the_previous_result_and_leaves_nothing_on_disk(client, monkeypatch):
    job = _job(client)
    _check(client, job)
    first = client.get(f"/api/jobs/{job}/staff").json()["result"]["run_id"]
    for runner in (stand_in(raise_exc=RuntimeError("SECRET")), stand_in(ungated=True)):
        monkeypatch.setattr(staff_check, "RUNNER", runner)
        _check(client, job)
        body = client.get(f"/api/jobs/{job}/staff").json()
        assert body["state"] == "failed" and body["result"]["run_id"] == first and "SECRET" not in json.dumps(body)
        failed = jobs.job_dir(job) / "staff" / "runs" / body["last_attempt"]["run_id"]
        assert not (failed / "verdicts.json").exists() and not (failed / "report.md").exists()


def test_a_run_cut_by_a_restart_reads_interrupted(client):
    job = _job(client)
    d = jobs.job_dir(job) / "staff"
    (d / "runs" / "20261226-100000").mkdir(parents=True)
    (d / "state.json").write_text(json.dumps({"attempts": [{"run_id": "20261226-100000", "status": "running"}], "latest_done": None, "audit": []}))
    assert client.get(f"/api/jobs/{job}/staff").json()["state"] == "interrupted"


def test_a_changed_demand_hides_only_its_row(client):
    job = _job(client)
    _check(client, job)
    path = jobs.job_dir(job) / "rubric.json"
    rubric = json.loads(path.read_text())
    rubric["staff_requirements"][1]["requirement"] = "The bidder shall have at least 80 IT professionals on its payroll."
    path.write_text(json.dumps(rubric))
    evidence_check._LINK_CACHE.clear()
    rows = client.get(f"/api/jobs/{job}/staff").json()["result"]["criteria"]
    assert rows["ST-1"]["shown"] and not rows["ST-2"]["shown"]


def test_staff_and_eligibility_runs_are_kept_apart(client):
    """A staff run never shows on the Eligibility tab, and an eligibility run never on Team & product."""
    job = _job(client)
    _check(client, job)
    assert client.get(f"/api/jobs/{job}/evidence").json()["result"] is None
    assert not (jobs.job_dir(job) / "evidence").exists()


# ------------------------------------------------------------------ the second deploy: one job, every tab, every kind closed

def _shown_text(rows: dict) -> str:
    """What the browser gets for the suggestion of each shown row (the tender's own titles and part names left out)."""
    return json.dumps([{k: v for k, v in r.items() if k not in ("parts", "title", "id", "link")} | {"parts": [{k: p[k] for k in p if k != "part"} for p in r.get("parts") or []]}
                       for r in rows.values() if r.get("shown")])


def test_no_tab_shows_an_answer_of_a_closed_kind(client, monkeypatch):
    """Eligibility, Technical, Team & product and the commercial / financial page of ONE job, where the matcher said Meets or Does Not Meet."""
    import test_technical_check as T
    from test_evidence_check import fake_runner

    from backend.app.qualify_tq import match

    def pq(rubric_path, out_dir, *, tender_id=None):
        res = fake_runner()(rubric_path, out_dir, tender_id=tender_id)
        v = G.gate_pq(res["verdicts"])
        (Path(out_dir) / "verdicts.json").write_text(json.dumps(v))
        return {"verdicts": v}
    monkeypatch.setattr(evidence_check, "RUNNER", pq)
    monkeypatch.setattr(evidence_check, "at_reading", G.at_reading)
    monkeypatch.setattr(match, "run", T.fake_match())
    rubric = {**RUBRIC, "pq_criteria": [{"id": "PQ-1", "stage": "bid", "title": "Turnover", "requirement": "Average turnover of Rs 10 Cr"},
                                         {"id": "PQ-2", "stage": "bid", "title": "Experience", "requirement": "Two similar projects"}],
              "tq_criteria": T.RUBRIC["tq_criteria"], "evaluation_method": T.RUBRIC["evaluation_method"],
              "commercial_terms": [{"id": "CT-1", "topic": "performance_security", "name": "Performance security", "text": "Performance security of 10% of the contract value.",
                                    "file": "rfp.pdf", "page": 30, "values": {"percent": 10}}],
              "price_schedule": [], "price_rules": [],
              "block_status": {**RUBRIC["block_status"], **{b: {"state": "found", "not_read": [], "dropped": 0} for b in ("commercial_terms", "price_schedule", "price_rules")}}}
    job = _job(client, rubric)
    for path, module in (("evidence", evidence_check), ("technical-evidence", technical_check), ("staff", staff_check)):
        assert client.post(f"/api/jobs/{job}/{path}/check").status_code == 202, path
        assert module.wait_idle(10)
    pq_rows = client.get(f"/api/jobs/{job}/evidence").json()["result"]["criteria"]
    tq_rows = client.get(f"/api/jobs/{job}/technical-evidence").json()["result"]["rows"]
    st_rows = client.get(f"/api/jobs/{job}/staff").json()["result"]["criteria"]
    assert pq_rows and tq_rows and st_rows
    for name, rows in (("eligibility", pq_rows), ("technical", tq_rows), ("staff", st_rows)):
        assert not ANSWER.search(_shown_text(rows)), name
        assert all(r.get("person_decides") or not r.get("covered", True) or r.get("basis") == "declaration" for r in rows.values() if r.get("shown")), name
    assert all(not r.get("proven_marks") for r in tq_rows.values() if r.get("shown"))
    commercial = client.get(f"/api/jobs/{job}/commercial").json()
    assert commercial["read"] and len(commercial["profile"]["limits"]) == 15 and not any(x["confirmed"] for x in commercial["profile"]["limits"])
    assert not ANSWER.search(json.dumps({k: commercial[k] for k in ("terms", "term_findings", "findings", "price_rules")}))


# ------------------------------------------------------------------ live PMS in production, and a loud failure when it does not answer

def test_production_runs_the_staff_block_on_the_live_pms_client_and_fails_loudly(client, monkeypatch):
    """The app's own runner (run_pq -> qualify.pipeline.run, not the stand-in) builds the LIVE read-only PMS client with the app's token: not
    offline, no replay folders, never the development snapshot reader. Here its network call fails: the run reads failed, says so, and
    keeps the previous result. Only the network call is replaced; the model is off."""
    from backend.app.qualify import pipeline, snapshot
    from backend.app.qualify.llm import QualifyLLM
    from backend.app.qualify.pms_client import PMSError, ReadOnlyPMS

    built: list = []

    class LivePMS(ReadOnlyPMS):  # the real client; only the request to the PMS server fails
        def __init__(self, cache_dir, **kw):
            built.append((Path(cache_dir), kw))
            super().__init__(cache_dir, **kw)

        def _send(self, command, args):
            raise PMSError(f"PMS {command} did not answer (ConnectTimeout)")

    def no_snapshot(*a, **k):
        raise AssertionError("the development snapshot reader must never be used by the app")
    from backend.app.qualify import pms_client

    monkeypatch.setattr(pms_client, "ReadOnlyPMS", LivePMS)  # staff_check._run_staff builds the client itself (inside CheckedPMS)
    monkeypatch.setattr(pipeline, "ReadOnlyPMS", LivePMS)
    monkeypatch.setattr(pipeline, "QualifyLLM", lambda enabled=True, **kw: QualifyLLM(enabled=False))
    monkeypatch.setattr(snapshot.SnapshotPMS, "__init__", no_snapshot)
    job = _job(client)
    _check(client, job)  # a first, good run with the stand-in
    first = client.get(f"/api/jobs/{job}/staff").json()["result"]["run_id"]
    monkeypatch.setattr(staff_check, "RUNNER", staff_check._run_staff)  # the production runner
    assert staff_check._run_staff.__module__ == "backend.app.staff_check"
    _check(client, job)
    body = client.get(f"/api/jobs/{job}/staff").json()
    assert built, "the live client was not built"
    cache_dir, kw = built[-1]
    assert cache_dir.parent.parent.name == "runs" and cache_dir.name == "pms_cache" and not kw.get("offline") and not kw.get("replay_dirs")
    assert body["state"] == "failed" and body["last_attempt"]["message"] in (evidence_check.MSG_PMS, evidence_check.MSG_PMS_PARTIAL)
    assert body["result"]["run_id"] == first  # the previous result stays


@pytest.mark.parametrize("pms, row_error", [({"network_calls": 10, "errors": 3}, None), ({"network_calls": 10, "errors": 0}, "PMSError: PMS staff did not answer")])
def test_a_staff_run_with_any_unanswered_pms_read_fails(client, monkeypatch, pms, row_error):
    """Incomplete is failed: some reads unanswered (counted by the client), or a row that errored on PMS outside the per-check guard."""
    inner = stand_in()

    def run(rubric_path, out_dir, *, tender_id=None):
        res = inner(rubric_path, out_dir, tender_id=tender_id)
        if row_error:
            v = json.loads((Path(out_dir) / "verdicts.json").read_text())
            v["criteria"][0]["error"] = row_error
            (Path(out_dir) / "verdicts.json").write_text(json.dumps(v))
        (Path(out_dir) / "metrics.json").write_text(json.dumps({"pms": pms, "llm": {"calls": 1, "errors": []}}))
        return res
    job = _job(client)
    _check(client, job)
    monkeypatch.setattr(staff_check, "RUNNER", run)
    _check(client, job)
    body = client.get(f"/api/jobs/{job}/staff").json()
    assert body["state"] == "failed" and body["last_attempt"]["message"] == evidence_check.MSG_PMS_PARTIAL and body["result"] is not None


# ------------------------------------------------------------------ review of 9538e5b / 212a912: D1 to D7

def test_d1_a_reading_that_failed_never_says_the_tender_asks_nothing(client):
    failed = {**RUBRIC, "staff_requirements": [], "block_status": {"staff_requirements": {"state": "failed", "not_read": [], "dropped": 0,
                                                                                            "warnings": ["Staff requirements: the reading failed"], "complete": False}}}
    job = _job(client, failed)
    demands = client.get(f"/api/jobs/{job}/staff").json()["demands"]
    assert demands["read"] and demands["reading"]["complete"] is False
    r = _check(client, job)
    assert r.status_code == 409 and r.json()["detail"] == staff_check.MSG_NOT_COMPLETE and "asks nothing" not in r.json()["detail"]
    whole = _job(client, {**RUBRIC, "staff_requirements": [STAFF[2]]})  # read to the end, only a post-award demand
    r = _check(client, whole)
    assert r.status_code == 409 and r.json()["detail"] == staff_check.MSG_NO_ROWS


# the texts qualify/staff.py and qualify/relevance.py write beside a gap (their f-strings, filled in)
STAFF_TEXTS = [
    ("the CV's dated jobs add up to 3.1 years, 20 years are asked", "the CV's dated jobs add up to 3.1 years"),
    ("the CV's dated jobs with this title add up to 2.5 years, 5 years in the role are asked", "the CV's dated jobs with this title add up to 2.5 years"),
    ("3 people are shown to be 'B.E.' (5 asked)", "3 people are shown to be 'B.E.'"),
    ("'B.E.' shown for 3 of the 5 people asked", None),
    ("Project Manager: PMP shown for 1 of 2", None),
    ("possible, not proven: the CV shows 4.0 years of 'SAP', 7 are asked", None),
    ("1 of 2 shown, 10 years asked (Person A: 12 years)", None),
    ("Person A: joined on 01.02.2025, after the date asked", "Person A: joined on 01.02.2025"),  # judged only by the tender's date, and a sentence of its own: the fact stays
    ("CV of the Project Manager not found in PMS", "CV of the Project Manager not found in PMS"),
]


@pytest.mark.parametrize("text, kept", STAFF_TEXTS)
def test_d2_no_limit_of_the_tender_beside_our_figure(text, kept):
    from backend.app.kind_gate import wording

    got = wording.missing([text])
    assert not any(re.search(r"\b\d+(?:\.\d+)?\s*(?:years?\s*)?(?:in the role\s*)?(?:are\s+|is\s+)?asked\b|\(\d+ asked\)|\d+ of (?:the )?\d+", g) for g in got), got
    assert got == ([kept] if kept else [wording.OPEN_GAP])


def test_d2_d3_on_the_screen_with_the_real_gate(client, monkeypatch):
    """A closed staff row: the gap keeps the CV's figure without the 20 years asked; a row with no paper never points to papers."""
    inner = stand_in()

    def run(rubric_path, out_dir, *, tender_id=None):
        res = inner(rubric_path, out_dir, tender_id=tender_id)
        v = G.app_view(json.loads((Path(out_dir) / "verdicts.json").read_text()))
        v["criteria"][0].update(gaps=["the CV's dated jobs add up to 3.1 years, 20 years are asked"], verdict="Does Not Meet")
        v["criteria"][1].update(evidence=[], explanation="[Number of employees] Unable to Verify: nobody on the staff register could be matched", gaps=["no employee list in PMS"])
        v["criteria"][1]["parts"][0].update(evidence_ids=[], explanation="")
        v = G.gate_pq(v)
        (Path(out_dir) / "verdicts.json").write_text(json.dumps(v))
        return {"verdicts": v}
    monkeypatch.setattr(staff_check, "RUNNER", run)
    job = _job(client)
    _check(client, job)
    rows = client.get(f"/api/jobs/{job}/staff").json()["result"]["criteria"]
    assert "the CV's dated jobs add up to 3.1 years" in rows["ST-1"]["gaps"] and "20 years" not in json.dumps(rows["ST-1"])
    nopaper = json.dumps(rows["ST-2"])
    assert rows["ST-2"]["evidence"] == [] and "see the papers" not in nopaper.lower() and "See the papers found" not in nopaper
    assert "What was found: nothing that shows it." in rows["ST-2"]["explanation"]


def test_d5_an_imported_rubric_with_an_unfinished_staff_block_is_incomplete(client):
    rubric = {**RUBRIC, "block_status": {"staff_requirements": {"state": "incomplete", "not_read": [{"file": "rfp.pdf", "page": 20}], "dropped": 0,
                                                                 "warnings": ["Staff requirements: no answer for rfp.pdf p.20"], "complete": False}}}
    job = _job(client, rubric)
    status = json.loads((jobs.job_dir(job) / "status.json").read_text())
    assert status["status"] == "incomplete" and "Staff requirements: no answer for rfp.pdf p.20" in status["completeness_problem"]
    whole = json.loads((jobs.job_dir(_job(client)) / "status.json").read_text())
    assert whole["status"] == "complete" and not whole["completeness_problem"]


class _Inner:
    """A stand-in transport for CheckedPMS: answers as given, keeps stats like the real client."""
    def __init__(self, answers):
        self.answers, self.stats = answers, {"errors": 0, "network_calls": 0}

    def get(self, command, **args):
        self.stats["network_calls"] += 1
        got = self.answers[command]
        return got(args) if callable(got) else got

    def close(self):
        pass


@pytest.mark.parametrize("answers, call, why", [
    ({"staff": {"staff": [{"id": 1}, {"id": 2}], "count": 300}}, ("staff", {"company": "VGIL"}), "count 300"),
    ({"staff": {"error": "server busy"}}, ("staff", {"company": "VGIL"}), "no list"),
    ({"staff": {"staff": [], "count": 0}, "staff_stats": {"by_company": [["VGIL", 100]]}}, ("staff", {"company": "VGIL"}), "staff_stats counts 100"),
    ({"staff_stats": {"error": "x"}}, ("staff_stats", {}), "no by_company"),
    ({"doc": {"document": {"id": "d"}}}, ("doc", {"id": "d", "pages": "1-2"}), "no document or no pages"),
    ({"doc": {"document": {"id": "d"}, "pages": {"1": "[cut: ask for this page alone]", "2": "text"}}}, ("doc", {"id": "d", "pages": "1-2"}), "cut mark"),
    ({"doc": {"document": {"id": "d"}, "pages": {}, "pages_available": [1, 2]}}, ("doc", {"id": "d"}), "no page came back"),
    ({"doc": {"document": {"id": "d"}, "pages": {"1": "[cut: ask for this page with pages=]"}}}, ("doc", {"id": "d"}), "cut mark"),
])
def test_d7_an_incomplete_pms_answer_fails_and_is_counted(answers, call, why):
    from backend.app.qualify.pms_client import PMSError

    inner = _Inner(answers)
    pms = staff_check.CheckedPMS(inner)
    with pytest.raises(PMSError, match=why):
        pms.get(call[0], **call[1])
    assert inner.stats["errors"] == 1  # so _judge fails the run


@pytest.mark.parametrize("answers, call", [
    ({"staff": {"staff": [], "count": 0}}, ("staff", {"company": "VGIL", "designation": "architect"})),  # an empty filtered list is a normal answer
    ({"staff": {"staff": [{"id": 1}], "count": 1}}, ("staff", {"company": "VGIL"})),
    ({"staff": {"staff": [], "count": 0}, "staff_stats": {"by_company": [["Fintech", 3]]}}, ("staff", {"company": "VGIL"})),
    ({"staff": {"staff": [], "count": 0}, "staff_stats": {"by_company": [["Fintech", 3]]}}, ("staff", {"company": "Fintech"})),  # rule 3 is for VGIL's own list
    ({"doc": {"document": {"id": "d"}, "pages": {"1": ""}}}, ("doc", {"id": "d", "pages": "1"})),  # a scan without text: no readable CV, not a failure
    ({"doc": {"document": {"id": "d"}, "pages": {}, "pages_available": []}}, ("doc", {"id": "d"})),  # PMS lists no page: a document without text (review R3)
    ({"doc": {"document": {"id": "d"}, "pages": {"1": "CV text", "2": "[cut: ask for this page with pages=2]"}}}, ("doc", {"id": "d"})),  # a long CV cut after page 1, not asked by page
    ({"doc": {"document": {"id": "d"}, "pages": [{"page": 1, "text": "CV"}]}}, ("doc", {"id": "d", "pages": "1"})),  # pages as a list
])
def test_d7_complete_answers_pass(answers, call):
    inner = _Inner(answers)
    staff_check.CheckedPMS(inner).get(call[0], **call[1])
    assert inner.stats["errors"] == 0


def test_d7_the_production_runner_puts_the_check_around_the_live_client(monkeypatch, tmp_path):
    from backend.app.qualify import pms_client

    seen = {}
    monkeypatch.setattr(staff_check, "run_pq", lambda rubric_path, out_dir, **kw: seen.update(kw) or {})
    from backend.app.qualify import pipeline

    monkeypatch.setattr(pipeline, "ReadOnlyPMS", lambda cache_dir, **kw: _Inner({}) if not kw.get("offline") and not kw.get("replay_dirs") else None)
    staff_check._run_staff(tmp_path / "rubric.json", tmp_path / "out", tender_id="x")
    assert isinstance(seen["pms"], staff_check.CheckedPMS) and isinstance(seen["pms"]._pms, _Inner) and seen["block"] == "staff_requirements"


def test_d6_the_exemption_route_gives_no_answer_of_a_closed_kind(client, monkeypatch):
    """The exemption answer on Conditions, through the route (the leak test across all tabs did not call it)."""
    import test_commercial_api as C

    from backend.app import commercial_api

    monkeypatch.setattr(commercial_api, "PMS", C.PMS)
    monkeypatch.setattr(evidence_check, "pms_configured", lambda: True)
    rubric = {**RUBRIC, "tender_meta": {**RUBRIC["tender_meta"], "final_submission_date": "01/08/2025"},
              "commercial_terms": [{"id": "CT-2", "topic": "emd_exemption", "name": "Exemption from the EMD", "text": "MSEs are exempted from EMD.", "file": "rfp.pdf", "page": 4, "who": ["MSE"]}],
              "price_schedule": [], "price_rules": [],
              "block_status": {**RUBRIC["block_status"], **{b: {"state": "found", "not_read": [], "dropped": 0} for b in ("commercial_terms", "price_schedule", "price_rules")}}}
    job = _job(client, rubric)
    got = client.post(f"/api/jobs/{job}/commercial/exemption").json()
    answer = got["answers"][0]
    assert answer["person_decides"] and answer["verdict"] == G.UTV
    assert answer["explanation"] == "VGIL's Udyam certificate: Medium for 2025-26. The tender names: Micro and Small. Keep the EMD or fee ready until a person has decided."
    text = json.dumps(answer)
    assert not ANSWER.search(text) and "Not exempt" not in text and "asks for" not in text and "Micro or Small" not in text
    assert client.get(f"/api/jobs/{job}/commercial").json()["exemption"]["answers"][0] == answer


@pytest.mark.parametrize("cert, cls", [("1 2025-26 Medium 01/04/2025", "Medium"), ("1 2025-26 Micro 01/04/2025", "Micro")])
def test_r2_an_msme_tender_always_carries_the_general_warning_and_names_the_other_ways(cert, cls):
    """Review R2: where the tender writes MSME, the warning that such exemptions are normally for Micro and Small stands whatever VGIL's class (so it
    gives nothing away), and the other ways the tender opens are named; the kind is closed."""
    from datetime import date

    import test_commercial_api as C

    from backend.app.commercial.exemption import judge
    from backend.app.qualify.context import Ctx

    class PMS(C.PMS):
        def get(self, command, **args):
            got = super().get(command, **args)
            return {**got, "pages": {"1": "UDYAM REGISTRATION NUMBER UDYAM-MH-20-0000001 NAME OF ENTERPRISE VIRTUAL GALAXY INFOTECH LIMITED " + cert}} if command == "doc" else got
    got = judge({"id": "CT-1", "topic": "emd_exemption", "text": "x", "who": ["MSME", "startup"]}, Ctx(PMS(), None, date(2025, 8, 1), {}), set())
    assert got["person_decides"] and got["verdict"] == G.UTV
    assert got["explanation"].startswith(f"VGIL's Udyam certificate: {cls} for 2025-26. The tender names: Micro, Small and Medium (MSME).")
    assert "It also names: a start-up recognition." in got["explanation"]
    assert "Such exemptions are normally for Micro and Small enterprises only, also where a tender writes MSME: ask the buyer before the last date." in got["explanation"]
    assert not ANSWER.search(json.dumps(got)) and "exempt by size" not in json.dumps(got)
