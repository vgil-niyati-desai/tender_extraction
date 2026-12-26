"""Commercial terms and the financial bid of one tender, for the screen.

- ``GET  /api/jobs/{id}/commercial``            the terms with their flags, the price lines, rules and traps, the last exemption answer
- ``POST /api/jobs/{id}/commercial/exemption``  looks the Udyam class up in PMS (read-only) and keeps the answer

Flags and traps are worked out when they are asked for, so a changed limit shows at once. Nothing here writes to the rubric, the desk or PMS.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from . import evidence_check as ec
from .commercial import exemption, flags
from .commercial.profile import load
from .qualify import link
from .qualify import patterns as P
from .qualify.context import Ctx
from .qualify.pms_client import PMSError, ReadOnlyPMS
from .storage import utc_now, write_json_atomic

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")
SAVED = "commercial-exemption.json"
BLOCKS = ("commercial_terms", "price_schedule", "price_rules")
PMS = ReadOnlyPMS


def _rubric(job_id: str) -> tuple[Path, dict[str, Any]]:
    directory = ec._job_dir(job_id)
    try:
        return directory, link.read_rubric(directory / "rubric.json")[1]
    except (OSError, ValueError) as error:
        raise HTTPException(409, ec.MSG_NO_RUBRIC) from error


def _rows(rubric: dict[str, Any], block: str) -> list[dict[str, Any]]:
    return [r for r in rubric.get(block) or [] if isinstance(r, dict) and r.get("id") and r.get("text")]


def _asked(rubric: dict[str, Any]) -> list[dict[str, Any]]:
    return [r for r in _rows(rubric, "commercial_terms") if r.get("topic") == "emd_exemption"]


def _basis(rubric: dict[str, Any]) -> str:
    """What an exemption answer rests on in the tender: when any of it changes, the saved answer is no longer shown."""
    meta = rubric.get("tender_meta") or {}
    return link._sha(link.canonical({"rows": _asked(rubric), "dates": [meta.get("final_submission_date"), meta.get("original_submission_date")], "changes": rubric.get("corrigenda_changes")}))


@router.get("/jobs/{job_id}/commercial")
def get_commercial(job_id: str) -> dict[str, Any]:
    directory, rubric = _rubric(job_id)
    status = rubric.get("block_status") if isinstance(rubric.get("block_status"), dict) else {}
    profile, terms = load(), _rows(rubric, "commercial_terms")
    shown = flags.view(rubric, profile)
    saved = None
    try:
        saved = json.loads((directory / SAVED).read_text(encoding="utf-8"))
        saved = saved if saved.get("basis") == _basis(rubric) else None
    except (OSError, ValueError, AttributeError):
        saved = None
    return {
        "read": all(b in status for b in BLOCKS),  # false: a tender analysed before these blocks existed
        "status": {b: status.get(b) for b in BLOCKS},
        "terms": shown["terms"], "term_findings": shown["term_findings"],
        "silent": flags.silent(terms, status.get("commercial_terms") or {}),
        "profile": {"version": profile.version, "problems": list(profile.problems), "unconfirmed": sum(not x.confirmed for x in profile.limits.values()),
                    # every limit the flags compare with, shown with its state (DECISIONS 29: the defaults are marked "default, to confirm")
                    "limits": [{"key": x.key, "label": x.label, "value": x.value, "unit": x.unit, "confirmed": x.confirmed} for x in profile.limits.values()]},
        "price_lines": _rows(rubric, "price_schedule"), "price_rules": shown["price_rules"], "findings": shown["findings"],
        "exemption": {k: saved[k] for k in ("answers", "checked_at", "by")} if saved else None, "can_check_exemption": bool(_asked(rubric)) and ec.pms_configured(),
    }


@router.post("/jobs/{job_id}/commercial/exemption")
def check_exemption(job_id: str, request: Request) -> dict[str, Any]:
    directory, rubric = _rubric(job_id)
    rows = _asked(rubric)
    if not rows:
        raise HTTPException(409, "The tender offers no exemption to check.")
    if not ec.pms_configured():
        raise HTTPException(503, ec.MSG_NO_PMS)
    meta = rubric.get("tender_meta") or {}
    bid = P.amended_bid_date(P.parse_bid_date(str(meta.get("final_submission_date") or meta.get("original_submission_date") or "")), rubric.get("corrigenda_changes"))
    pms = PMS(directory / "commercial-pms" / utc_now().replace(":", "-"))
    try:
        ctx = Ctx(pms, None, bid, meta)
        answers = [exemption.judge(r, ctx) for r in rows]
    except PMSError as error:  # an unanswered question is never 'no certificate'
        logger.warning("Exemption check %s: %s", job_id, type(error).__name__)
        raise HTTPException(502, ec.MSG_PMS) from error
    finally:
        pms.close()
    user = getattr(request.state, "user", None)
    saved = {"basis": _basis(rubric), "answers": answers, "checked_at": utc_now(), "by": user.username if user else ""}
    write_json_atomic(directory / SAVED, saved)
    return {k: saved[k] for k in ("answers", "checked_at", "by")}
