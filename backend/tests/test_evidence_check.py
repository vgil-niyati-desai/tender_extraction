"""Evidence check API (EVIDENCE_API.md v1): background run, one at a time, restart, failure, shaping, freshness.

The matcher is replaced by a fake runner that writes a verdicts.json with REAL extraction blocks and criterion
fingerprints (``link.extraction_block`` / ``link.criterion_fingerprint``), so freshness comes from the real
``link.check_link``. No PMS, no LLMThing.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import evidence_check, job_views, rubric_api
from backend.app.llmthing import LLMThingError
from backend.app.main import app
from backend.app.qualify import link, pipeline
from backend.app.qualify.pms_client import PMSError
from backend.app.rubric import jobs
from rubric_helpers import make_settings
from test_auth import ADMIN, _login, env  # noqa: F401 - env is a fixture (real sign-in guard)

RUBRIC = {
    "tender_meta": {"title": "Smart classrooms", "final_submission_date": "12/08/2026"},
    "pq_criteria": [
        {"id": "PQ-1", "stage": "bid", "title": "Turnover", "requirement": "Average turnover of Rs 10 Cr"},
        {"id": "PQ-2", "stage": "bid", "title": "Experience", "requirement": "Two similar projects"},
        {"id": "PQ-3", "stage": "bid", "title": "Declaration", "requirement": "Not blacklisted (affidavit)"},
        {"id": "PQ-H4", "stage": "submission", "title": "Forms"},
    ],
}
PLAN = {  # verdict, basis per criterion id
    "PQ-1": ("Meets", "evidence"),
    "PQ-2": ("Partially Meets", "evidence"),
    "PQ-3": ("Unable to Verify", "declaration"),
}
FORBIDDEN = ("trace", "pms_cache", "doc-77", "considered_not_used", "pms_findings", "decided_by",
             "criterion_fingerprint", "rubric_sha256", "gemma", "qwen", "SECRET-RAW-ERROR")


def fake_runner(*, gate: threading.Event | None = None, raise_exc: BaseException | None = None,
                error_all: bool = False, errors: tuple[str, ...] = (), calls: list | None = None,
                pms_partial: tuple[str, ...] = (), llm_errors: int = 0):
    def run(rubric_path: Path, out_dir: Path, *, tender_id: str | None = None):
        if calls is not None:
            calls.append((Path(rubric_path), Path(out_dir), tender_id))
        if gate is not None:
            assert gate.wait(10)
        if raise_exc is not None:
            raise raise_exc
        raw, rubric = link.read_rubric(rubric_path)
        criteria = []
        for row in pipeline.load_criteria(rubric):
            verdict, basis = PLAN.get(row["id"], ("Unable to Verify", "no_evidence"))
            c = {"id": row["id"], "title": row.get("title"), "verdict": verdict, "basis": basis,
                 "decided_by": "rule+llm", "confidence": "high", "explanation": f"{row['id']} explained",
                 "needs_review": verdict == "Partially Meets", "review_reasons": ["two judge readings disagree"],
                 "parts": [{"part": row.get("title"), "check_type": "other", "verdict": verdict,
                            "explanation": "part text", "evidence_ids": ["E1"], "decided_by": "llm",
                            "gaps": ["gap"], "fixable": ["fix"], "needs_review": [], "consistency": "ok",
                            "assessments": [{"judge_reason": "qwen3.8 said so"}]}],
                 "evidence": [{"id": "E1", "pms_doc_id": "doc-77", "file_name": "CA.pdf", "document_type": "CA Certificate",
                               "document_date": "2025-04-01", "project_title": None, "client": None, "page": 2,
                               "quote": "Turnover 12 Cr", "fact": "turnover 12 Cr", "quote_verified": True,
                               "template": {"level": "warning", "signals": ["blank"]}, "extracted_by": "pattern"}],
                 "considered_not_used": [{"file_name": "x.pdf"}], "pms_findings": ["pms says"],
                 "gaps": ["g"], "fixable": ["f"], "actions": ["a"], "flags": ["ID cross-check failed: SECRET-RAW-ERROR"],
                 "trace": {"parts": [{"judge_raw": "gemma raw"}]},
                 "criterion_fingerprint": link.criterion_fingerprint(row)}
            if error_all or row["id"] in errors:
                c["error"] = "TypeError: SECRET-RAW-ERROR"
                c["explanation"] = "evaluation failed: TypeError: SECRET-RAW-ERROR"
                c["parts"][0]["explanation"] = "evaluation failed: TypeError: SECRET-RAW-ERROR"
            if row["id"] in pms_partial:  # what pipeline.evaluate records when one PMS read fails inside a check
                c["verdict"], c["basis"] = "Unable to Verify", "no_evidence"
                c["explanation"] = "[Turnover] Unable to Verify: PMS data not available: SECRET-RAW-ERROR 502"
                c["parts"] = [{"part": row.get("title"), "check_type": "turnover", "verdict": "Unable to Verify",
                               "explanation": "PMS data not available: SECRET-RAW-ERROR 502", "decided_by": "none",
                               "gaps": ["PMS read failed"], "fixable": [], "needs_review": [], "evidence_ids": []}]
            criteria.append(c)
        verdicts = {"schema_version": "qualify/2", "mode": "hybrid", "generated_at": "2026-12-22T10:00:00",
                    "extraction": link.extraction_block(raw, rubric, Path(rubric_path), tender_id=tender_id,
                                                        tender_id_source="flag"),
                    "criteria": criteria}
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "verdicts.json").write_text(json.dumps(verdicts), encoding="utf-8")
        llm = {"calls": 4, "errors": [{"purpose": "judge", "code": "TIMEOUT", "message": "SECRET-RAW-ERROR"}] * llm_errors}
        (out_dir / "metrics.json").write_text(json.dumps({"pms": {"network_calls": 3, "errors": 0}, "llm": llm}),
                                              encoding="utf-8")
        return {"verdicts": verdicts}
    return run


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    monkeypatch.setattr(evidence_check, "_ACTIVE", None)
    monkeypatch.setattr(evidence_check, "_THREAD", None)
    monkeypatch.setattr(evidence_check, "PMS_CHECK", lambda: True)
    monkeypatch.setattr(evidence_check, "RUNNER", fake_runner())
    monkeypatch.setattr(evidence_check, "at_reading", lambda v: v)  # the kind gate has tests of its own (test_kind_gate.py)
    evidence_check._LINK_CACHE.clear()
    yield
    evidence_check.wait_idle(10)


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    cfg = make_settings(tmp_path)
    for module in (jobs, rubric_api, job_views):
        monkeypatch.setattr(module, "settings", cfg, raising=False)
    with TestClient(app) as c:
        yield c


def _job(client, rubric=RUBRIC, headers=None) -> str:
    r = client.post("/api/jobs/import", headers=headers or {},
                    files=[("rubric", ("rubric.json", json.dumps(rubric).encode(), "application/json"))])
    assert r.status_code == 201, r.text
    return r.json()["job_id"]


def _check(client, job_id, **kw):
    r = client.post(f"/api/jobs/{job_id}/evidence/check", **kw)
    if r.status_code == 202:
        assert evidence_check.wait_idle(10)
    return r


def _state_file(job_id) -> dict:
    return json.loads((jobs.job_dir(job_id) / "evidence" / "state.json").read_text())


def _rewrite_rubric(job_id, fn) -> None:
    path = jobs.job_dir(job_id) / "rubric.json"
    rubric = json.loads(path.read_text())
    fn(rubric)
    path.write_text(json.dumps(rubric, indent=1))


def _row(rubric, cid):
    return next(r for r in rubric["pq_criteria"] if r["id"] == cid)


# ------------------------------------------------------------------ auth (real guard)

@pytest.mark.real_auth
def test_session_and_csrf_are_required(env, monkeypatch):  # noqa: F811
    with TestClient(app, base_url="https://testserver") as c:
        fake_id = "3f8b2a0e-1c2d-4e5f-8a9b-0c1d2e3f4a5b"
        for method, path in (("GET", f"/api/jobs/{fake_id}/evidence"), ("GET", f"/api/jobs/{fake_id}/evidence/status"),
                             ("POST", f"/api/jobs/{fake_id}/evidence/check")):
            r = c.request(method, path)
            assert r.status_code == 401 and r.json()["code"] == "AUTH_REQUIRED"
        csrf = _login(c).json()["csrf_token"]
        job = _job(c, headers={"X-CSRF-Token": csrf})
        assert c.post(f"/api/jobs/{job}/evidence/check").status_code == 403
        assert c.post(f"/api/jobs/{job}/evidence/check", headers={"X-CSRF-Token": "nope"}).status_code == 403
        assert _state_file_missing(job)
        r = _check(c, job, headers={"X-CSRF-Token": csrf})
        assert r.status_code == 202 and r.json()["state"] == "running" and r.json()["running"]["by"] == ADMIN
        body = c.get(f"/api/jobs/{job}/evidence").json()
        assert body["state"] == "done" and body["result"]["by"] == ADMIN
        assert _state_file(job)["audit"][0]["by"] == ADMIN


def _state_file_missing(job_id) -> bool:
    return not (jobs.job_dir(job_id) / "evidence" / "state.json").exists()


# ------------------------------------------------------------------ lifecycle

def test_never_checked_and_unknown_job(client):
    job = _job(client)
    status = client.get(f"/api/jobs/{job}/evidence/status").json()
    assert status == {"state": "never", "busy_other": None, "running": None, "last_attempt": None}
    full = client.get(f"/api/jobs/{job}/evidence").json()
    assert full["result"] is None and full["state"] == "never"
    assert client.get("/api/jobs/00000000-0000-0000-0000-000000000000/evidence").status_code == 404
    assert client.get("/api/jobs/not-a-uuid/evidence/status").status_code == 404
    assert client.post("/api/jobs/00000000-0000-0000-0000-000000000000/evidence/check").status_code == 404


def test_a_check_runs_in_the_background_and_is_audited(client, monkeypatch):
    calls: list = []
    monkeypatch.setattr(evidence_check, "RUNNER", fake_runner(calls=calls))
    job = _job(client)
    r = _check(client, job, json={})
    assert r.status_code == 202
    run_id = r.json()["running"]["run_id"]
    assert len(run_id) == 15 and run_id[8] == "-"
    rubric_path, out_dir, tender_id = calls[0]
    directory = jobs.job_dir(job)
    assert rubric_path == directory / "rubric.json" and out_dir == directory / "evidence" / "runs" / run_id
    assert tender_id == job
    state = _state_file(job)
    assert state["latest_done"] == run_id and state["attempts"][0]["status"] == "done"
    assert [a["action"] for a in state["audit"]] == ["check_started", "check_done"]
    status = client.get(f"/api/jobs/{job}/evidence/status").json()
    assert set(status) == {"state", "busy_other", "running", "last_attempt"}  # light: no result
    assert status["state"] == "done" and status["running"] is None and status["last_attempt"]["run_id"] == run_id


def test_one_check_at_a_time_across_the_app(client, monkeypatch):
    gate = threading.Event()
    monkeypatch.setattr(evidence_check, "RUNNER", fake_runner(gate=gate))
    job_a, job_b = _job(client), _job(client, {**RUBRIC, "tender_meta": {"title": "Other tender"}})
    try:
        r = client.post(f"/api/jobs/{job_a}/evidence/check")
        assert r.status_code == 202
        again = client.post(f"/api/jobs/{job_a}/evidence/check")
        assert again.status_code == 409
        assert again.json()["detail"] == "Another check is running for Smart classrooms. Try again when it finishes."
        assert client.post(f"/api/jobs/{job_b}/evidence/check").status_code == 409
        a = client.get(f"/api/jobs/{job_a}/evidence/status").json()
        assert a["state"] == "running" and a["busy_other"] is None and a["running"]["run_id"] == r.json()["running"]["run_id"]
        assert a["running"]["elapsed_s"] >= 0
        b = client.get(f"/api/jobs/{job_b}/evidence/status").json()
        assert b["state"] == "never" and b["busy_other"] == {"title": "Smart classrooms"} and b["running"] is None
    finally:
        gate.set()
    assert evidence_check.wait_idle(10)
    assert client.get(f"/api/jobs/{job_a}/evidence/status").json()["state"] == "done"
    assert _check(client, job_b).status_code == 202  # free again
    assert len(_state_file(job_a)["attempts"]) == 1


def test_restart_marks_a_running_attempt_interrupted(client):
    job = _job(client)
    directory = jobs.job_dir(job)
    (directory / "evidence").mkdir()
    (directory / "evidence" / "state.json").write_text(json.dumps({
        "attempts": [{"run_id": "20261222-100000", "status": "running", "started_at": "2026-12-22T10:00:00+00:00",
                      "finished_at": None, "by": "admin", "message": ""}],
        "latest_done": None, "audit": []}))
    body = client.get(f"/api/jobs/{job}/evidence").json()
    assert body["state"] == "interrupted" and body["running"] is None
    assert body["last_attempt"]["message"] == "The check stopped when the app restarted. Check again."
    saved = _state_file(job)
    assert saved["attempts"][0]["status"] == "interrupted" and saved["attempts"][0]["finished_at"]
    assert saved["audit"][-1]["action"] == "check_interrupted"
    assert _check(client, job).status_code == 202  # can check again


@pytest.mark.parametrize("runner, message", [
    (fake_runner(raise_exc=PMSError("SECRET-RAW-ERROR token")), evidence_check.MSG_PMS),
    (fake_runner(raise_exc=LLMThingError("LLMTHING_DOWN", "SECRET-RAW-ERROR")), evidence_check.MSG_LLM),
    (fake_runner(raise_exc=ValueError("SECRET-RAW-ERROR")), evidence_check.MSG_GENERIC),
    (fake_runner(error_all=True), evidence_check.MSG_GENERIC),
    (fake_runner(pms_partial=("PQ-2",)), evidence_check.MSG_PMS_PARTIAL),   # one PMS read failed: not "no proof"
    (fake_runner(llm_errors=1), evidence_check.MSG_LLM_PARTIAL),            # an LLMThing call failed
])
def test_failure_keeps_the_previous_result(client, monkeypatch, runner, message):
    job = _job(client)
    first = _check(client, job).json()["running"]["run_id"]
    monkeypatch.setattr(evidence_check, "RUNNER", runner)
    assert _check(client, job).status_code == 202
    body = client.get(f"/api/jobs/{job}/evidence").json()
    assert body["state"] == "failed" and body["last_attempt"]["message"] == message
    assert body["result"]["run_id"] == first and body["result"]["criteria"]["PQ-1"]["shown"]
    assert "SECRET-RAW-ERROR" not in json.dumps(body)
    state = _state_file(job)
    assert state["latest_done"] == first and state["attempts"][-1]["status"] == "failed"
    assert state["audit"][-1]["action"] == "check_failed" and "SECRET-RAW-ERROR" not in json.dumps(state)


def test_prechecks(client, monkeypatch):
    job = _job(client)
    monkeypatch.setattr(evidence_check, "PMS_CHECK", lambda: False)
    r = client.post(f"/api/jobs/{job}/evidence/check")
    assert r.status_code == 503 and r.json()["detail"] == "Company documents are not connected on this server."
    monkeypatch.setattr(evidence_check, "PMS_CHECK", lambda: True)
    (jobs.job_dir(job) / "rubric.json").unlink()
    assert client.post(f"/api/jobs/{job}/evidence/check").status_code == 409
    no_bid = _job(client, {"tender_meta": {}, "pq_criteria": [{"id": "PQ-H1", "stage": "submission"}]})
    assert client.post(f"/api/jobs/{no_bid}/evidence/check").status_code == 409
    assert evidence_check._ACTIVE is None


def test_pms_config_check(monkeypatch, tmp_path):
    monkeypatch.setattr(evidence_check.pms_client, "CONFIG", tmp_path / "missing.json")
    monkeypatch.delenv("PMS_URL", raising=False)
    monkeypatch.delenv("PMS_TOKEN", raising=False)
    assert evidence_check.pms_configured() is False
    monkeypatch.setenv("PMS_URL", "https://pms.example")
    monkeypatch.setenv("PMS_TOKEN", "t")
    assert evidence_check.pms_configured() is True

    def boom(_path):
        raise RuntimeError("bad config")
    monkeypatch.setattr(evidence_check.pms_client, "_load_config", boom)
    assert evidence_check.pms_configured() is False


# ------------------------------------------------------------------ shaping and freshness

def test_result_is_whitelisted_and_counted(client, monkeypatch):
    monkeypatch.setattr(evidence_check, "RUNNER", fake_runner(errors=("PQ-2",)))
    job = _job(client)
    _check(client, job)
    body = client.get(f"/api/jobs/{job}/evidence").json()
    text = json.dumps(body)
    for word in FORBIDDEN:
        assert word not in text, word
    result = body["result"]
    assert result["freshness"] == "current" and result["new_ids"] == [] and result["by"] == "A. Evaluator"
    assert set(result["criteria"]) == {"PQ-1", "PQ-2", "PQ-3"}
    pq1 = result["criteria"]["PQ-1"]
    assert pq1["shown"] and pq1["link"] == "unchanged" and pq1["verdict"] == "Meets" and pq1["error"] is False
    assert pq1["evidence"][0] == {"id": "E1", "file_name": "CA.pdf", "document_type": "CA Certificate",
                                  "document_date": "2025-04-01", "project_title": None, "client": None, "page": 2,
                                  "quote": "Turnover 12 Cr", "fact": "turnover 12 Cr", "template_level": "warning"}
    assert pq1["parts"][0] == {"part": "Turnover", "verdict": "Meets", "explanation": "part text", "gaps": ["gap"],
                               "fixable": ["fix"], "needs_review": [], "evidence_ids": ["E1"], "actions": [],
                               "unchecked_condition": None}
    assert pq1["similar_work"] is False
    pq2 = result["criteria"]["PQ-2"]
    assert pq2["shown"] and pq2["error"] is True and pq2["parts"] == [] and pq2["evidence"] == []
    assert result["counts"] == {"meets": 1, "partial": 1, "not_met": 0, "unverified": 0, "declaration": 1}


def test_a_changed_criterion_is_hidden_and_new_rows_are_listed(client):
    job = _job(client)
    _check(client, job)

    def change(rubric):
        _row(rubric, "PQ-2")["requirement"] = "Three similar projects"
        rubric["pq_criteria"].append({"id": "PQ-9", "stage": "bid", "title": "ISO"})
    _rewrite_rubric(job, change)
    result = client.get(f"/api/jobs/{job}/evidence").json()["result"]
    assert result["freshness"] == "outdated"
    assert result["criteria"]["PQ-2"] == {"link": "changed", "shown": False}
    assert result["criteria"]["PQ-1"]["shown"] and result["criteria"]["PQ-3"]["shown"]
    assert result["new_ids"] == ["PQ-9"]
    assert result["counts"] == {"meets": 1, "partial": 0, "not_met": 0, "unverified": 0, "declaration": 1}


def test_reformatted_rubric_is_equivalent(client):
    job = _job(client)
    _check(client, job)
    _rewrite_rubric(job, lambda rubric: _row(rubric, "PQ-1").update(source_spans=[{"page": 3}]))  # excluded field
    result = client.get(f"/api/jobs/{job}/evidence").json()["result"]
    assert result["freshness"] == "equivalent" and all(c["shown"] for c in result["criteria"].values())


def test_swapped_ids_show_neither(client):
    job = _job(client)
    _check(client, job)

    def swap(rubric):
        a, b = _row(rubric, "PQ-1"), _row(rubric, "PQ-2")
        for key in ("title", "requirement"):
            a[key], b[key] = b[key], a[key]
    _rewrite_rubric(job, swap)
    result = client.get(f"/api/jobs/{job}/evidence").json()["result"]
    assert result["freshness"] == "outdated"
    for cid in ("PQ-1", "PQ-2"):
        assert result["criteria"][cid] == {"link": "changed", "shown": False}
    assert result["criteria"]["PQ-3"]["shown"]


def test_a_removed_criterion_is_missing(client):
    job = _job(client)
    _check(client, job)
    _rewrite_rubric(job, lambda rubric: _row(rubric, "PQ-3").update(status="deleted"))
    result = client.get(f"/api/jobs/{job}/evidence").json()["result"]
    assert result["criteria"]["PQ-3"] == {"link": "missing", "shown": False}


@pytest.mark.parametrize("damage", [
    lambda v: v.update(schema_version="qualify/1") or v.pop("extraction"),
    lambda v: v.pop("extraction"),
    lambda v: v.update(schema_version="qualify/9"),
    lambda v: v["extraction"].update(fingerprint_scheme="qualify-link/0", rubric_sha256="0" * 64),
])
def test_unknown_runs_show_nothing(client, damage):
    job = _job(client)
    run_id = _check(client, job).json()["running"]["run_id"]
    path = jobs.job_dir(job) / "evidence" / "runs" / run_id / "verdicts.json"
    verdicts = json.loads(path.read_text())
    damage(verdicts)
    path.write_text(json.dumps(verdicts))
    result = client.get(f"/api/jobs/{job}/evidence").json()["result"]
    assert result["freshness"] == "unknown" and result["new_ids"] == []
    assert not any(c["shown"] for c in result["criteria"].values())
    assert all(set(c) == {"link", "shown"} for c in result["criteria"].values())
    assert result["counts"] == {"meets": 0, "partial": 0, "not_met": 0, "unverified": 0, "declaration": 0}


def test_unreadable_verdicts_do_not_crash(client):
    job = _job(client)
    run_id = _check(client, job).json()["running"]["run_id"]
    (jobs.job_dir(job) / "evidence" / "runs" / run_id / "verdicts.json").write_text("{not json")
    result = client.get(f"/api/jobs/{job}/evidence").json()["result"]
    assert result["freshness"] == "unknown" and result["criteria"] == {}


def test_desk_is_untouched(client):
    job = _job(client)
    r = client.put(f"/api/jobs/{job}/desk/criteria", json={"criterion_id": "PQ-1", "status": "meets", "evaluator": "x"})
    assert r.status_code == 200
    desk = jobs.job_dir(job) / "desk.json"
    before = desk.read_bytes()
    _check(client, job)
    client.get(f"/api/jobs/{job}/evidence")
    assert desk.read_bytes() == before
    other = _job(client)
    _check(client, other)
    assert not (jobs.job_dir(other) / "desk.json").exists()


def test_raw_pms_errors_never_reach_the_browser():
    c = {"verdict": "Unable to Verify", "basis": "no_evidence", "explanation": "[Turnover] Unable to Verify: PMS data not available: SECRET-RAW-ERROR",
         "review_reasons": ["PMS data not available: SECRET-RAW-ERROR"],
         "parts": [{"part": "Turnover", "verdict": "Unable to Verify", "explanation": "PMS data not available: SECRET-RAW-ERROR",
                    "gaps": ["PMS data not available: SECRET-RAW-ERROR"], "needs_review": ["PMS data not available: x SECRET-RAW-ERROR"]}]}
    shaped = evidence_check._shape_criterion(c)
    assert "SECRET-RAW-ERROR" not in json.dumps(shaped)
    assert "company documents could not be read" in shaped["explanation"]


def test_part_actions_and_unchecked_conditions_are_passed_through():
    c = {"verdict": "Partially Meets", "basis": "evidence", "explanation": "x",
         "parts": [{"part": "CMMI", "verdict": "Meets", "explanation": "ok", "actions": ["declaration of good standing"]},
                   {"part": "Condition: CMMI website", "verdict": "Unable to Verify", "explanation": "not checked",
                    "unchecked_condition": "CMMI website", "needs_review": ["condition not checked automatically"]}]}
    shaped = evidence_check._shape_criterion(c)
    assert shaped["parts"][0]["actions"] == ["declaration of good standing"] and shaped["parts"][0]["unchecked_condition"] is None
    assert shaped["parts"][1]["unchecked_condition"] == "CMMI website"


def test_similar_work_flag_and_pms_document_ids():
    base = {"verdict": "Meets", "basis": "evidence", "explanation": "x", "parts": [],
            "evidence": [{"id": "E1", "pms_doc_id": "6ae82658dda165d0ad80467a", "file_name": "WO.pdf", "page": 3},
                         {"id": "E2", "pms_doc_id": "not-a-doc-id", "file_name": "x.pdf", "page": 1},
                         {"id": "E3", "pms_doc_id": None, "file_name": "Staff register", "page": None}]}
    shaped = evidence_check._shape_criterion({**base, "check_types": ["similar_experience"]})
    assert shaped["similar_work"] is True
    assert shaped["evidence"][0]["pms_doc_id"] == "6ae82658dda165d0ad80467a"
    assert "pms_doc_id" not in shaped["evidence"][1] and "pms_doc_id" not in shaped["evidence"][2]
    assert evidence_check._shape_criterion({**base, "check_types": ["legal_entity"]})["similar_work"] is False
    assert evidence_check._shape_criterion({**base, "check_types": ["compliance_experience"]})["similar_work"] is True
    # a legal-entity criterion with an experience part (the engine's own part check type decides)
    mixed = {**base, "check_types": ["legal_entity"], "parts": [{"part": "Entity", "check_type": "legal_entity"},
                                                                {"part": "5 years in IT", "check_type": "similar_experience"}]}
    assert evidence_check._shape_criterion(mixed)["similar_work"] is True
