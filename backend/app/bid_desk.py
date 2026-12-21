"""Bid desk: the company's own working state for each tender (additive; extraction is untouched).

For every rubric job the company records where the tender stands in its pipeline, its own status for each bid-stage
eligibility criterion ("can we qualify?"), optional self-assessed technical marks, the bid / no-bid decision with a
reason, the result, and an audit log of every change (who, what, when). Stored next to the job as ``desk.json``.

- ``GET  /api/jobs/{id}/desk``             the state (defaults when nothing was recorded yet)
- ``PUT  /api/jobs/{id}/desk/criteria``    {criterion_id, status, note, evaluator}
- ``PUT  /api/jobs/{id}/desk/scores``      {criterion_id, marks | null, note, evaluator}
- ``POST /api/jobs/{id}/desk/decision``    {decision: bid | no_bid, reason, evaluator}
- ``POST /api/jobs/{id}/desk/stage``       {stage, result?, note, evaluator}

Every change is recorded under the signed-in username (an ``evaluator`` sent by the client is ignored when
there is a session). No automatic check against company data is made here;
``company_check`` on each criterion is reserved for that (always null for now).
"""
from __future__ import annotations

import json
import threading
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from .rubric import jobs
from .storage import utc_now, write_json_atomic

router = APIRouter(prefix="/api")
DESK_FILE = "desk.json"
STAGES = ("screening", "decided", "preparing", "submitted", "result")
CRITERION_STATUSES = ("not_checked", "meets", "not_met", "need_doc")
NOTE_REQUIRED = ("not_met", "need_doc")
RESULTS = ("won", "lost", "cancelled")
_LOCK = threading.Lock()


def default_state() -> dict[str, Any]:
    return {"stage": "screening", "decision": None, "result": None, "criteria": {}, "scores": {}, "audit": [],
            "updated_at": None}


def _path(job_id: str):
    try:
        directory = jobs.job_dir(job_id)
    except FileNotFoundError as error:
        raise HTTPException(404, "Job not found.") from error
    if not (directory / "status.json").is_file():
        raise HTTPException(404, "Job not found.")
    return directory / DESK_FILE


def read_state(job_id: str) -> dict[str, Any]:
    path = _path(job_id)
    if not path.is_file():
        return default_state()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default_state()
    state = default_state()
    state.update({k: v for k, v in data.items() if k in state})
    return state


def summary(job_id: str) -> dict[str, Any]:
    """Compact state for lists and the pipeline dashboard."""
    try:
        s = read_state(job_id)
    except HTTPException:
        s = default_state()
    counts = {k: 0 for k in CRITERION_STATUSES if k != "not_checked"}
    for c in s["criteria"].values():
        if c.get("status") in counts:
            counts[c["status"]] += 1
    return {"stage": s["stage"], "decision": s["decision"], "result": s["result"], "criteria": counts,
            "scored": len(s["scores"]), "updated_at": s["updated_at"], "audit_entries": len(s["audit"])}


def _rubric(job_id: str) -> dict:
    try:
        return jobs.read_rubric(job_id)
    except (FileNotFoundError, ValueError, OSError) as error:
        raise HTTPException(409, "The rubric of this job is not ready.") from error


class _Change(BaseModel):
    evaluator: str = Field(default="", max_length=80)  # replaced by the signed-in username
    note: str = Field(default="", max_length=2000)

    @field_validator("evaluator", "note")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @field_validator("evaluator")
    @classmethod
    def _named(cls, v: str) -> str:
        if not v:
            raise ValueError("Enter the evaluator's name.")
        return v


class CriterionChange(_Change):
    criterion_id: str = Field(min_length=1, max_length=120)
    status: Literal["not_checked", "meets", "not_met", "need_doc"]


class ScoreChange(_Change):
    criterion_id: str = Field(min_length=1, max_length=120)
    marks: float | None = None


class DecisionChange(_Change):
    decision: Literal["bid", "no_bid"]
    reason: str = Field(min_length=1, max_length=2000)

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("A reason is required for the decision.")
        return v


class StageChange(_Change):
    stage: Literal["screening", "decided", "preparing", "submitted", "result"]
    result: Literal["won", "lost", "cancelled"] | None = None


def _signed(change: _Change, request: Request) -> None:
    """Record the change under the signed-in user."""
    user = getattr(request.state, "user", None)
    if user is not None:
        change.evaluator = user.username
    if not change.evaluator:
        raise HTTPException(422, "Sign in to record changes.")


def _mutate(job_id: str, fn) -> dict[str, Any]:
    path = _path(job_id)
    with _LOCK:
        state = read_state(job_id)
        entry = fn(state)
        now = utc_now()
        entry["at"] = now
        state["audit"].append(entry)
        state["updated_at"] = now
        write_json_atomic(path, state)
    return state


@router.get("/jobs/{job_id}/desk")
async def get_desk(job_id: str) -> dict[str, Any]:
    return read_state(job_id)


@router.put("/jobs/{job_id}/desk/criteria")
async def set_criterion(job_id: str, change: CriterionChange, request: Request) -> dict[str, Any]:
    _signed(change, request)
    rows = {str(r.get("id")) for r in _rubric(job_id).get("pq_criteria") or [] if isinstance(r, dict)}
    if change.criterion_id not in rows:
        raise HTTPException(422, f"{change.criterion_id} is not an eligibility criterion of this tender.")
    if change.status in NOTE_REQUIRED and not change.note:
        raise HTTPException(422, "Add a note saying what is missing or why the criterion is not met.")

    def fn(state):
        before = (state["criteria"].get(change.criterion_id) or {}).get("status", "not_checked")
        if change.status == "not_checked":
            state["criteria"].pop(change.criterion_id, None)
        else:
            state["criteria"][change.criterion_id] = {"status": change.status, "note": change.note,
                                                      "by": change.evaluator, "at": utc_now(), "company_check": None}
        return {"by": change.evaluator, "action": "criterion", "target": change.criterion_id, "from": before,
                "to": change.status, "note": change.note}

    return _mutate(job_id, fn)


def _max_marks(row: dict) -> float | None:
    for key in ("group_max", "max_marks") if row.get("is_group") else ("max_marks",):
        try:
            v = float(row.get(key))
        except (TypeError, ValueError):
            continue
        if v > 0:
            return v
    return None


@router.put("/jobs/{job_id}/desk/scores")
async def set_score(job_id: str, change: ScoreChange, request: Request) -> dict[str, Any]:
    _signed(change, request)
    rows = {str(r.get("id")): r for r in _rubric(job_id).get("tq_criteria") or [] if isinstance(r, dict)}
    if change.criterion_id not in rows:
        raise HTTPException(422, f"{change.criterion_id} is not a technical criterion of this tender.")
    top = _max_marks(rows[change.criterion_id])
    if change.marks is not None and (change.marks < 0 or (top is not None and change.marks > top + 1e-9)):
        raise HTTPException(422, f"Marks must be between 0 and {top:g}." if top is not None else "Marks cannot be negative.")

    def fn(state):
        before = (state["scores"].get(change.criterion_id) or {}).get("marks")
        if change.marks is None:
            state["scores"].pop(change.criterion_id, None)
        else:
            state["scores"][change.criterion_id] = {"marks": change.marks, "note": change.note, "by": change.evaluator,
                                                    "at": utc_now()}
        return {"by": change.evaluator, "action": "score", "target": change.criterion_id, "from": before,
                "to": change.marks, "note": change.note}

    return _mutate(job_id, fn)


@router.post("/jobs/{job_id}/desk/decision")
async def decide(job_id: str, change: DecisionChange, request: Request) -> dict[str, Any]:
    _signed(change, request)
    _rubric(job_id)

    def fn(state):
        before = (state["decision"] or {}).get("value")
        state["decision"] = {"value": change.decision, "reason": change.reason, "by": change.evaluator, "at": utc_now()}
        state["stage"] = "decided"
        state["result"] = None
        return {"by": change.evaluator, "action": "decision", "target": "tender", "from": before,
                "to": change.decision, "note": change.reason}

    return _mutate(job_id, fn)


@router.post("/jobs/{job_id}/desk/stage")
async def move_stage(job_id: str, change: StageChange, request: Request) -> dict[str, Any]:
    _signed(change, request)
    state_now = read_state(job_id)
    decision = (state_now["decision"] or {}).get("value")
    if change.stage in ("preparing", "submitted", "result") and decision != "bid":
        raise HTTPException(409, "Decide to bid before moving the tender to this stage.")
    if change.stage == "decided" and not decision:
        raise HTTPException(409, "Record the bid / no-bid decision first.")
    if change.stage == "result" and change.result is None:
        raise HTTPException(422, "Say what the result was (won, lost or cancelled).")
    if change.stage == "screening" and not change.note:
        raise HTTPException(422, "Add a note saying why the tender goes back to screening.")

    def fn(state):
        before = state["stage"]
        state["stage"] = change.stage
        if change.stage == "screening":
            state["decision"] = None
            state["result"] = None
        if change.stage == "result":
            state["result"] = {"value": change.result, "note": change.note, "by": change.evaluator, "at": utc_now()}
        elif change.stage != "result":
            state["result"] = None
        return {"by": change.evaluator, "action": "stage", "target": "tender", "from": before,
                "to": change.stage if change.stage != "result" else f"result:{change.result}", "note": change.note}

    return _mutate(job_id, fn)
