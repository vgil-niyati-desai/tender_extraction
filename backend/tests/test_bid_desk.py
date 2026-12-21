"""Bid desk store and decisions API (company-side working state; no model calls)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import bid_desk, job_views, rubric_api
from backend.app.main import app
from backend.app.rubric import jobs
from rubric_helpers import make_settings

RUBRIC = {
    "tender_meta": {"title": "PMU", "final_submission_date": "12 Aug 2026, 3:00 PM", "emd_amount": "INR 1,00,000/-"},
    "pq_criteria": [{"id": "PQ-1", "stage": "bid", "title": "Turnover"}, {"id": "PQ-2", "stage": "bid", "title": "Experience"},
                    {"id": "PQ-H3", "stage": "submission", "title": "Forms"},
                    {"id": "PQ-4", "stage": "bid", "status": "deleted", "title": "Old"}],
    "tq_criteria": [{"id": "TQ-1", "max_marks": 10}, {"id": "TQ-5", "is_group": True, "max_marks": 0, "group_max": 25},
                    {"id": "TQ-9", "max_marks": 0}],
    "validation": {"status": "complete", "completeness_problem": None},
}
WHO = "A. Evaluator"


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    cfg = make_settings(tmp_path)
    for module in (jobs, rubric_api, job_views):
        monkeypatch.setattr(module, "settings", cfg, raising=False)
    with TestClient(app) as c:
        yield c


def _job(client) -> str:
    r = client.post("/api/jobs/import", files=[("rubric", ("rubric.json", json.dumps(RUBRIC).encode(), "application/json"))])
    assert r.status_code == 201, r.text
    return r.json()["job_id"]


def test_defaults_and_list_summary(client):
    job_id = _job(client)
    state = client.get(f"/api/jobs/{job_id}/desk").json()
    assert state == bid_desk.default_state()
    listed = client.get("/api/jobs").json()[0]
    assert listed["deadline"] == "12 Aug 2026, 3:00 PM" and listed["emd"] == "INR 1,00,000/-"
    assert listed["bid_stage_total"] == 2  # active bid-stage rows only
    assert listed["desk"]["stage"] == "screening" and listed["desk"]["decision"] is None
    assert client.get("/api/jobs/00000000-0000-0000-0000-000000000000/desk").status_code == 404


def test_criterion_statuses_need_notes_and_are_audited(client):
    job_id = _job(client)
    url = f"/api/jobs/{job_id}/desk/criteria"
    assert client.put(url, json={"criterion_id": "PQ-1", "status": "meets", "evaluator": WHO}).status_code == 200
    r = client.put(url, json={"criterion_id": "PQ-2", "status": "not_met", "evaluator": WHO, "note": ""})
    assert r.status_code == 422  # a "doesn't meet" needs a note
    r = client.put(url, json={"criterion_id": "PQ-2", "status": "need_doc", "evaluator": WHO, "note": "ask CA for FY25 certificate"})
    state = r.json()
    assert state["criteria"]["PQ-2"]["status"] == "need_doc" and state["criteria"]["PQ-2"]["company_check"] is None
    assert client.put(url, json={"criterion_id": "PQ-99", "status": "meets", "evaluator": WHO}).status_code == 422
    assert client.put(url, json={"criterion_id": "PQ-1", "status": "maybe", "evaluator": WHO}).status_code == 422
    assert client.put(url, json={"criterion_id": "PQ-1", "status": "meets", "evaluator": "  "}).status_code == 422
    state = client.put(url, json={"criterion_id": "PQ-1", "status": "not_checked", "evaluator": WHO}).json()
    assert "PQ-1" not in state["criteria"]
    assert [(a["action"], a["target"], a["from"], a["to"]) for a in state["audit"]] == [
        ("criterion", "PQ-1", "not_checked", "meets"), ("criterion", "PQ-2", "not_checked", "need_doc"),
        ("criterion", "PQ-1", "meets", "not_checked")]
    assert all(a["by"] == WHO and a["at"] for a in state["audit"])
    assert client.get("/api/jobs").json()[0]["desk"]["criteria"] == {"meets": 0, "not_met": 0, "need_doc": 1}


def test_self_scores_are_bounded_by_the_criterion_marks(client):
    job_id = _job(client)
    url = f"/api/jobs/{job_id}/desk/scores"
    assert client.put(url, json={"criterion_id": "TQ-1", "marks": 7.5, "evaluator": WHO}).json()["scores"]["TQ-1"]["marks"] == 7.5
    assert client.put(url, json={"criterion_id": "TQ-1", "marks": 11, "evaluator": WHO}).status_code == 422
    assert client.put(url, json={"criterion_id": "TQ-1", "marks": -1, "evaluator": WHO}).status_code == 422
    assert client.put(url, json={"criterion_id": "TQ-5", "marks": 20, "evaluator": WHO}).status_code == 200  # group max 25
    assert client.put(url, json={"criterion_id": "TQ-9", "marks": 3, "evaluator": WHO}).status_code == 200  # no max printed
    assert client.put(url, json={"criterion_id": "TQ-77", "marks": 1, "evaluator": WHO}).status_code == 422
    state = client.put(url, json={"criterion_id": "TQ-1", "marks": None, "evaluator": WHO}).json()
    assert "TQ-1" not in state["scores"] and state["audit"][-1]["from"] == 7.5


def test_decision_and_stage_flow(client):
    job_id = _job(client)
    dec = f"/api/jobs/{job_id}/desk/decision"
    stage = f"/api/jobs/{job_id}/desk/stage"
    assert client.post(dec, json={"decision": "no_bid", "reason": " ", "evaluator": WHO}).status_code == 422
    assert client.post(stage, json={"stage": "preparing", "evaluator": WHO}).status_code == 409  # no decision yet
    state = client.post(dec, json={"decision": "no_bid", "reason": "Turnover below ₹20 crore", "evaluator": WHO}).json()
    assert state["stage"] == "decided" and state["decision"]["value"] == "no_bid"
    assert client.post(stage, json={"stage": "preparing", "evaluator": WHO}).status_code == 409  # no-bid cannot prepare
    assert client.post(stage, json={"stage": "screening", "evaluator": WHO}).status_code == 422  # reopening needs a note
    state = client.post(stage, json={"stage": "screening", "evaluator": WHO, "note": "Corrigendum lowered turnover"}).json()
    assert state["stage"] == "screening" and state["decision"] is None
    client.post(dec, json={"decision": "bid", "reason": "Meets all criteria", "evaluator": WHO})
    assert client.post(stage, json={"stage": "preparing", "evaluator": WHO}).json()["stage"] == "preparing"
    assert client.post(stage, json={"stage": "submitted", "evaluator": WHO}).json()["stage"] == "submitted"
    assert client.post(stage, json={"stage": "result", "evaluator": WHO}).status_code == 422
    state = client.post(stage, json={"stage": "result", "result": "won", "note": "L1", "evaluator": WHO}).json()
    assert state["result"]["value"] == "won"
    assert [a["action"] for a in state["audit"]] == ["decision", "stage", "decision", "stage", "stage", "stage"]
    assert state["audit"][-1]["to"] == "result:won"
    summary = client.get("/api/jobs").json()[0]["desk"]
    assert summary["stage"] == "result" and summary["result"]["value"] == "won" and summary["audit_entries"] == 6
    # stored next to the job, survives a re-read
    assert json.loads((jobs.job_dir(job_id) / "desk.json").read_text())["stage"] == "result"


def test_desk_on_a_job_without_rubric(client):
    job = jobs.create([], [])
    assert client.get(f"/api/jobs/{job.job_id}/desk").json()["stage"] == "screening"
    r = client.put(f"/api/jobs/{job.job_id}/desk/criteria", json={"criterion_id": "PQ-1", "status": "meets", "evaluator": WHO})
    assert r.status_code == 409
