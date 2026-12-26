"""Technical evidence check: run the technical matcher (``qualify_tq.match``, with the kind gate behind it) for one tender
on request, and show its suggested marks.

Everything here is a suggestion only: no check reads or writes ``desk.json`` (the team's own scores) or the decision.
It works like the eligibility check (``evidence_check``) and shares its rule of one check at a time across the whole app.

- ``GET  /api/jobs/{id}/technical-evidence``          state, last attempt and the latest successful result (shaped)
- ``GET  /api/jobs/{id}/technical-evidence/status``   the light version for polling
- ``POST /api/jobs/{id}/technical-evidence/check``    start a check (202)

Storage, next to the job::

    <job_dir>/technical/state.json                        attempts + latest_done + audit (atomic writes)
    <job_dir>/technical/runs/<run_id>/rubric.json          the exact rubric bytes the run judged (a snapshot)
    <job_dir>/technical/runs/<run_id>/fingerprints.json    per-row fingerprints of that snapshot (freshness)
    <job_dir>/technical/runs/<run_id>/tq_verdicts.json ...  match.run out_dir, gated (kind_gate.run.run_tq)

The gate is applied again whenever a run is shown (``at_reading``): a kind must have passed when the run was made AND
still count as passed now. Marks of a kind that has not passed are possible, never proven; such a row reads
"A person decides".
"""
from __future__ import annotations

import copy
import json
import logging
import re
import shutil
import threading
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from . import evidence_check as ec
from .kind_gate import wording
from .kind_gate import kinds as gate_kinds
from .kind_gate.gate import UTV, gate_tq, told
from .kind_gate.run import run_tq
from .qualify import link
from .rubric.normalise import MARKS_NOT_FOUND, marks_not_found
from .storage import utc_now, write_json_atomic

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

TQ_DIR = "technical"
VERDICTS = "tq_verdicts.json"
FINGERPRINTS = "fingerprints.json"
SNAPSHOT = "rubric.json"
SUPPORTED_SCHEMAS = ("qualify_tq/2",)

MSG_NO_ROWS = "This tender has no technical marks table to check."
MSG_PARTIAL_LLM = "The checking service did not answer for some rows. Check again. The previous result is kept."
REPORT = "tq_report.md"


def _run_matcher(rubric_path: Path, out_dir: Path) -> Any:
    return RUNNER(rubric_path, out_dir)


RUNNER: Callable[..., Any] = run_tq  # the technical matcher with the kind gate behind it (DECISIONS 13)
PMS_CHECK: Callable[[], bool] = ec.pms_configured

_ACTIVE: dict[str, Any] | None = None
_THREAD: threading.Thread | None = None
_LOCK = ec._LOCK  # one lock for both checks: "one check at a time" holds across eligibility and technical


def _active() -> dict[str, Any] | None:
    return _ACTIVE


ec.OTHER_CHECKS.append(_active)


def busy() -> dict[str, Any] | None:
    """The check running anywhere in the app."""
    return _ACTIVE or ec.busy()


# --------------------------------------------------------------------------- storage

def read_state(directory: Path) -> dict[str, Any]:
    path = directory / TQ_DIR / ec.STATE_FILE
    state = ec.default_state()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return state
    if isinstance(data, dict):
        state.update({k: v for k, v in data.items() if k in state})
    for key in ("attempts", "audit"):
        if not isinstance(state[key], list):
            state[key] = []
    return state


def _write_state(directory: Path, state: dict[str, Any]) -> None:
    write_json_atomic(directory / TQ_DIR / ec.STATE_FILE, state)


def _new_run_id(directory: Path) -> str:
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    for step in range(120):
        run_id = (now + timedelta(seconds=step)).strftime("%Y%m%d-%H%M%S")
        if not (directory / TQ_DIR / "runs" / run_id).exists():
            return run_id
    raise HTTPException(409, "A check was started a moment ago. Try again.")


def _reconcile(job_id: str, directory: Path) -> dict[str, Any]:
    with _LOCK:
        state = read_state(directory)
        live = _ACTIVE if _ACTIVE and _ACTIVE["job_id"] == job_id else None
        changed = False
        for attempt in state["attempts"]:
            if attempt.get("status") == "running" and (live is None or live["run_id"] != attempt.get("run_id")):
                attempt.update(status="interrupted", finished_at=utc_now(), message=ec.MSG_INTERRUPTED)
                if attempt.get("run_id"):
                    drop_unshown(directory / TQ_DIR / "runs" / str(attempt["run_id"]))
                ec._audit(state, attempt.get("by") or "system", "check_interrupted", attempt.get("run_id") or "",
                          "the app restarted while the check was running")
                changed = True
        if changed:
            _write_state(directory, state)
        return state


# --------------------------------------------------------------------------- freshness

def active_rows(rubric: dict[str, Any]) -> list[dict[str, Any]]:
    return [x for x in rubric.get("tq_criteria") or [] if isinstance(x, dict) and x.get("id") and (x.get("status") or "active") == "active"]


def context_fingerprint(rubric: dict[str, Any]) -> str:
    """What every technical row also reads besides its own row: the tender fields, the marking method (totals, minimums,
    whether the marks are reliable), amended dates and conditions stated twice."""
    return link._sha(link.canonical({"tender": link.tender_values(rubric), "method": rubric.get("evaluation_method"),
                                     "corrigenda": rubric.get("corrigenda_changes"), "ambiguities": rubric.get("ambiguities")}))


def fingerprints(rubric: dict[str, Any]) -> dict[str, Any]:
    return {"context": context_fingerprint(rubric), "rows": {str(r["id"]): link.criterion_fingerprint(r) for r in active_rows(rubric)}}


def freshness(run_dir: Path, rubric_path: Path) -> tuple[str, dict[str, str], list[str]]:
    """(current | equivalent | outdated | unknown, {row id: unchanged | changed | missing}, new row ids)."""
    try:
        then = json.loads((run_dir / FINGERPRINTS).read_text(encoding="utf-8"))
        raw, rubric = link.read_rubric(rubric_path)
        snap = (run_dir / SNAPSHOT).read_bytes()
    except (OSError, ValueError):
        return "unknown", {}, []
    if not isinstance(then, dict) or not isinstance(then.get("rows"), dict):
        return "unknown", {}, []
    now = fingerprints(rubric)
    same_context = now["context"] == then.get("context")
    rows: dict[str, str] = {}
    for rid, fp in then["rows"].items():
        rows[rid] = "missing" if rid not in now["rows"] else "unchanged" if same_context and now["rows"][rid] == fp else "changed"
    new = [rid for rid in now["rows"] if rid not in then["rows"]]
    if raw == snap:
        return "current", rows, new
    return ("equivalent" if all(s == "unchanged" for s in rows.values()) and not new else "outdated"), rows, new


# --------------------------------------------------------------------------- the background run

def _judge_output(out_dir: Path) -> tuple[str, str, str]:
    try:
        out = json.loads((out_dir / VERDICTS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "failed", ec.MSG_GENERIC, "tq_verdicts.json missing or unreadable"
    items = [r for r in out.get("items") or [] if isinstance(r, dict)]
    if items and all(r.get("error") for r in items):
        return "failed", ec.MSG_GENERIC, "every row errored"
    metrics = out.get("metrics") if isinstance(out.get("metrics"), dict) else {}
    llm = metrics.get("llm") if isinstance(metrics.get("llm"), dict) else {}
    pms = metrics.get("pms") if isinstance(metrics.get("pms"), dict) else {}
    if "kind_gate" not in out:  # the gate did not finish: nothing of this run may be shown
        return "failed", ec.MSG_GENERIC, "tq_verdicts.json was not written through the kind gate"
    if llm.get("errors"):
        return "failed", MSG_PARTIAL_LLM, f"{len(llm['errors'])} LLMThing call(s) failed"
    if pms.get("errors"):  # counted only when the client's own retries failed: those rows would read "nothing found", which is untrue
        no_read = not (pms.get("network_calls") or pms.get("cache_hits") or pms.get("replayed"))
        return "failed", ec.MSG_PMS if no_read else ec.MSG_PMS_PARTIAL, f"{pms['errors']} PMS read(s) failed"
    return "done", "", ""


def drop_unshown(run_dir: Path) -> None:
    """A run that did not end 'done' keeps no report, and no verdicts the gate did not write (finding 4 of the review)."""
    (run_dir / REPORT).unlink(missing_ok=True)
    try:
        gated = "kind_gate" in json.loads((run_dir / VERDICTS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        gated = False
    if not gated:
        (run_dir / VERDICTS).unlink(missing_ok=True)


def _worker(job_id: str, directory: Path, run_id: str, by: str) -> None:
    global _ACTIVE
    out_dir = directory / TQ_DIR / "runs" / run_id
    status, message, note = "failed", ec.MSG_GENERIC, ""
    try:
        snapshot = out_dir / SNAPSHOT
        shutil.copyfile(directory / "rubric.json", snapshot)  # the run and its fingerprints read the same bytes
        _, rubric = link.read_rubric(snapshot)
        write_json_atomic(out_dir / FINGERPRINTS, fingerprints(rubric))
        _run_matcher(snapshot, out_dir)
        status, message, note = _judge_output(out_dir)
        if status == "done":  # the report is written again from what the screen shows
            from .qualify_tq import match

            stored = json.loads((out_dir / VERDICTS).read_text(encoding="utf-8"))
            (out_dir / REPORT).write_text(match.report(at_reading(stored)), encoding="utf-8")
        else:
            logger.warning("Technical check %s/%s failed: %s", job_id, run_id, note)
    except BaseException as error:  # noqa: BLE001 - every failure is recorded; details stay in the server log
        logger.exception("Technical check %s/%s failed", job_id, run_id)
        status, message, note = "failed", ec._classify(error), type(error).__name__
    finally:
        if status != "done":
            try:
                drop_unshown(out_dir)
            except OSError:
                logger.exception("Technical check %s/%s: unshown files could not be removed", job_id, run_id)
        with _LOCK:
            try:
                if not (directory / "status.json").is_file():  # the job was removed during the run: nothing is written back
                    return
                state = read_state(directory)
                for attempt in state["attempts"]:
                    if attempt.get("run_id") == run_id:
                        attempt.update(status=status, finished_at=utc_now(), message=message)
                if status == "done":
                    state["latest_done"] = run_id
                ec._audit(state, by, "check_done" if status == "done" else "check_failed", run_id, note)
                _write_state(directory, state)
            except Exception:  # noqa: BLE001
                logger.exception("Technical check %s/%s: state.json could not be written", job_id, run_id)
            finally:
                if _ACTIVE and _ACTIVE["run_id"] == run_id and _ACTIVE["job_id"] == job_id:
                    _ACTIVE = None


def wait_idle(timeout: float = 10.0) -> bool:
    thread = _THREAD
    if thread is not None:
        thread.join(timeout)
    return _ACTIVE is None


# --------------------------------------------------------------------------- shaping (whitelist: nothing else reaches the browser)

def at_reading(out: dict[str, Any]) -> dict[str, Any]:
    """A stored technical run when it is shown: a kind must have passed when the run was made AND still count as passed.
    A run that never met the gate was never measured, so none of its kinds has."""
    if not out.get("items"):
        return out
    then = set((out.get("kind_gate") or {}).get("passed") or [])
    return close_rows(gate_tq(out, then & gate_kinds.passed("technical")))


_VERDICT_TAG = re.compile(r"\s*\b(?:Meets|Partially\s+Meets|Does\s+Not\s+Meet|Unable\s+to\s+Verify)\s*:\s*")


def neutral(text: Any) -> Any:
    """Free text of a closed row without the app's verdict: a tag like 'Does Not Meet:' goes, the fact stays; a clause that still
    names a verdict is left out (gate.told)."""
    if not isinstance(text, str) or not text:
        return text
    return told(re.sub(r"\bProven:", "Found:", _VERDICT_TAG.sub(" ", text)))


def _neutral_all(value: Any) -> Any:
    if isinstance(value, str):
        return neutral(value)
    if isinstance(value, list):
        return [x for x in (_neutral_all(v) for v in value) if x not in ("", None)]
    if isinstance(value, dict):
        return {k: _neutral_all(v) for k, v in value.items()}
    return value


TEXT_FIELDS = ("summary", "basis", "person_reason", "to_get", "to_confirm", "needs_review", "notes", "not_counted", "step")
TOTAL_KEYS = ("proven_marks", "possible_marks", "needs_person_marks", "not_available_marks")


def close_rows(out: dict[str, Any]) -> dict[str, Any]:
    """What the gate leaves in a closed technical row, made safe for the screen and the report (review findings 1 and 2):
    every free text loses the app's verdict, and marks the app called 'not available' go to a person (a paper may be there
    and only its figure too low: that is the app's answer, which a closed kind may not give). Totals follow."""
    out = copy.deepcopy(out)
    for r in out.get("items") or []:
        if not isinstance(r, dict) or r.get("error") or not r.get("kinds_not_passed"):
            continue
        for key in TEXT_FIELDS:
            if r.get(key) is not None:
                r[key] = _neutral_all(r[key])
        for u in r.get("units") or []:
            if isinstance(u, dict):
                for key in ("unit", "why", "to_get"):
                    if u.get(key) is not None:
                        u[key] = _neutral_all(u[key])
        gone = float(r.get("not_available_marks") or 0)
        if gone and r.get("needs_person_marks") is not None:
            r["needs_person_marks"] = round(float(r.get("needs_person_marks") or 0) + gone, 2)
            r["not_available_marks"] = 0.0
    totals = out.get("totals")
    if isinstance(totals, dict) and totals.get("max_marks") is not None:
        rows = [r for r in out.get("items") or [] if isinstance(r, dict)]
        totals.update({k: round(sum(float(r.get(k) or 0) for r in rows), 2) for k in TOTAL_KEYS})
    return out


def _num(x: Any) -> float | None:
    try:
        return None if x is None else round(float(x), 2)
    except (TypeError, ValueError):
        return None


def _evidence(e: dict[str, Any]) -> dict[str, Any]:
    template = e.get("template") if isinstance(e.get("template"), dict) else {}
    level = template.get("level")
    out = {k: e.get(k) for k in ("id", "file_name", "document_type", "project_title", "client", "page", "quote", "fact")}
    out["fact"] = ec._scrub(out["fact"]) if out["fact"] else out["fact"]
    out["template_level"] = level if level in ("clean", "warning", "template") else None
    doc_id = str(e.get("pms_doc_id") or "")
    if ec._PMS_DOC_ID.fullmatch(doc_id):
        out["pms_doc_id"] = doc_id
    return out


UNIT_STATUS = {"proven": "proven", "possible": "possible"}


def shape_row(r: dict[str, Any]) -> dict[str, Any]:
    """One gated technical row as the browser may see it."""
    base = {"id": str(r.get("id")), "title": r.get("title"), "max_marks": _num(r.get("max_marks"))}
    if r.get("error"):
        return {**base, "error": True, "verdict": None, "person_decides": True, "summary": "This row could not be checked. Check again, or score it yourself.",
                "proven_marks": None, "possible_marks": None, "needs_person_marks": _num(r.get("max_marks")), "not_available_marks": None,
                "marks_calculated": False, "units": [], "evidence": [], "to_get": [], "to_confirm": [], "needs_review": [], "also_read": [],
                "person_reason": "the check failed; a person must look", "kinds_not_passed": [], "covered": False}
    evidence = [_evidence(e) for e in r.get("evidence") or [] if isinstance(e, dict)]
    units = [{"unit": ec._scrub(u.get("unit")), "client": u.get("client"), "status": UNIT_STATUS.get(str(u.get("status")), "not_counted"),
              "why": [ec._scrub(w) for w in ec._strs(u.get("why"))], "to_get": ec._scrub(u.get("to_get")) if u.get("to_get") else None,
              "evidence_ids": ec._strs(u.get("evidence_ids")), "marks": _num(u.get("marks"))}
             for u in r.get("units") or [] if isinstance(u, dict)]
    verdict = r.get("verdict") or r.get("evidence_verdict") or (UTV if r.get("covered") else None)
    plain = wording.found if r.get("kinds_not_passed") else lambda t: t
    get, points = [ec._scrub(t) for t in ec._strs(r.get("to_get"))], [ec._scrub(t) for t in ec._strs(r.get("to_confirm"))]
    if r.get("kinds_not_passed"):  # no word of the app's answer beside a kind that has not passed
        points = wording.missing(points)
        if not evidence:  # no paper on the row: the open point does not point to papers (review D3)
            points = [wording.OPEN_GAP_NO_PAPERS if t == wording.OPEN_GAP else t for t in points]
        get = wording.to_do(get, r.get("title"))
        for u in units:
            u["to_get"] = wording.to_do([u["to_get"]], u["unit"])[0] if u["to_get"] else None
            u["why"] = [t for w in u["why"] if (t := wording.found(w))]
        for e in evidence:
            e["fact"] = wording.found(e["fact"]) or None
    return {**base, "error": False, "covered": bool(r.get("covered")), "verdict": verdict,
            "person_decides": bool(r.get("person_decides")),
            "kinds_not_passed": [gate_kinds.KINDS.get(k, k) for k in ec._strs(r.get("kinds_not_passed"))],
            "summary": plain(ec._scrub(r.get("summary"))) or ((wording.SEE_PAPERS if r.get("evidence") else wording.NO_PAPERS) if r.get("summary") else ""), "basis": plain(ec._scrub(r.get("basis"))) or None if r.get("basis") else None,
            "marks_calculated": bool(r.get("marks_calculated")),
            **{k: _num(r.get(k)) for k in ("proven_marks", "possible_marks", "needs_person_marks", "not_available_marks")},
            "person_reason": plain(ec._scrub(r.get("person_reason"))) or None if r.get("person_reason") else None,
            "step": (r.get("step") or {}).get("text") if isinstance(r.get("step"), dict) else None,
            "units": units, "evidence": evidence,
            "to_get": get, "to_confirm": points,
            "needs_review": [x for n, t in enumerate(ec._strs(r.get("needs_review"))) if (x := ec._scrub(t) if n == 0 else plain(ec._scrub(t)))],
            "also_read": [{"file_name": d.get("file_name"), "page": d.get("page"), "shows": plain(d.get("shows")) or None} for d in r.get("documents_found") or []
                          if isinstance(d, dict) and d.get("use") == "also read"]}


MARK_KEYS = ("max_marks", "proven_marks", "possible_marks", "needs_person_marks", "not_available_marks")


def _totals(rows: list[dict[str, Any]], out: dict[str, Any]) -> dict[str, Any]:
    """Totals over the rows that are shown (a hidden row's marks are not added); None when the tender's marks are not reliable."""
    if out.get("marks_reliable") is False:
        return {k: None for k in MARK_KEYS}
    return {k: round(sum(float(r.get(k) or 0) for r in rows), 2) for k in MARK_KEYS}


def _heading_minimums(rows: list[dict[str, Any]], rubric_path: Path, partial: bool) -> list[dict[str, Any]]:
    """The tender's least share per heading, worked out again on the GATED rows (the run's own list used the app's answer)."""
    if partial:
        return []
    try:
        from .qualify_tq import match

        _, rubric = link.read_rubric(rubric_path)
        found = match.heading_minimums(rows, rubric.get("evaluation_method") or {})
    except Exception:  # noqa: BLE001 - a minimum that cannot be worked out is simply not shown
        logger.exception("heading minimums failed for %s", rubric_path)
        return []
    return [{k: m.get(k) for k in ("name", "min_percent", "need", "max_marks", "proven_marks", "highest_possible", "state")} for m in found]


def _empty_counts() -> dict[str, int]:
    return {"meets": 0, "partial": 0, "not_met": 0, "unverified": 0, "person": 0, "people_score": 0}


def shape_result(directory: Path, state: dict[str, Any]) -> dict[str, Any] | None:
    run_id = state.get("latest_done")
    if not run_id:
        return None
    attempt = next((a for a in state["attempts"] if a.get("run_id") == run_id), {})
    run_dir = directory / TQ_DIR / "runs" / str(run_id)
    try:
        out = json.loads((run_dir / VERDICTS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        out = {}
    if out.get("schema_version") not in SUPPORTED_SCHEMAS:
        out = {}
    out = at_reading(out)
    fresh, link_rows, new_ids = freshness(run_dir, directory / "rubric.json")
    rows_out: dict[str, Any] = {}
    shown_raw: list[dict[str, Any]] = []
    counts = _empty_counts()
    seen_ids: dict[str, int] = {}
    for r in out.get("items") or []:
        if isinstance(r, dict) and r.get("id"):
            seen_ids[str(r["id"])] = seen_ids.get(str(r["id"]), 0) + 1
    for r in out.get("items") or []:
        if not isinstance(r, dict) or not r.get("id"):
            continue
        rid = str(r["id"])
        if seen_ids[rid] > 1:  # two rows with one id cannot be told apart on screen: neither is shown or added up
            rows_out[rid] = {"link": "duplicate", "shown": False}
            continue
        status = link_rows.get(rid)
        parent = str(r.get("parent") or "")
        if parent and link_rows.get(parent) != "unchanged":  # a heading row passes its conditions to this one
            status = "changed"
        if fresh == "unknown" or status not in ("unchanged", "changed", "missing"):
            status = "changed"
        shown = status == "unchanged"
        entry: dict[str, Any] = {"link": status, "shown": shown}
        if shown:
            entry.update(shape_row(r))
            shown_raw.append(r)
            if r.get("error"):
                counts["unverified"] += 1
            elif not r.get("covered") and float(r.get("max_marks") or 0):
                counts["people_score"] += 1
            elif r.get("person_decides"):
                counts["person"] += 1
            elif r.get("covered"):
                counts[ec.VERDICT_COUNT.get(str(entry.get("verdict")), "unverified")] += 1
        rows_out[rid] = entry
    partial = any(not e["shown"] for e in rows_out.values()) or bool(new_ids)
    totals = _totals(shown_raw, out)
    return {
        "run_id": run_id, "checked_at": attempt.get("finished_at") or out.get("generated_at"), "by": attempt.get("by"),
        "freshness": fresh, "rows": rows_out, "new_ids": new_ids, "counts": counts,
        "totals": totals, "totals_complete": not partial,
        "marks_reliable": out.get("marks_reliable") is not False,
        "marks_note": ec._scrub(out.get("marks_note")) if out.get("marks_note") else None,
        "warnings": [ec._scrub(w) for w in ec._strs((out.get("totals") or {}).get("warnings"))],
        "heading_minimums": _heading_minimums(shown_raw, run_dir / SNAPSHOT, partial or out.get("marks_reliable") is False),
    }


def _running(job_id: str) -> dict[str, Any] | None:
    from datetime import datetime, timezone

    live = _ACTIVE
    if not live or live["job_id"] != job_id:
        return None
    try:
        elapsed = max(0, int((datetime.now(timezone.utc) - datetime.fromisoformat(live["started_at"])).total_seconds()))
    except (TypeError, ValueError):
        elapsed = 0
    return {"run_id": live["run_id"], "started_at": live["started_at"], "by": live["by"], "elapsed_s": elapsed}


def _status(job_id: str, directory: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    state = _reconcile(job_id, directory)
    last = state["attempts"][-1] if state["attempts"] else None
    other = busy()
    mine = _ACTIVE is not None and other is _ACTIVE and _ACTIVE["job_id"] == job_id
    return {
        "state": last.get("status", "never") if last else "never",
        "busy_other": {"title": other["title"]} if other and not mine else None,
        "running": _running(job_id),
        "last_attempt": {k: last.get(k) for k in ("run_id", "status", "started_at", "finished_at", "by", "message")} if last else None,
    }, state


# --------------------------------------------------------------------------- routes

@router.get("/jobs/{job_id}/technical-evidence")
def get_technical(job_id: str) -> dict[str, Any]:
    directory = ec._job_dir(job_id)
    status, state = _status(job_id, directory)
    return ec.with_read_warnings({**status, "result": shape_result(directory, state)}, directory, "rows")


@router.get("/jobs/{job_id}/technical-evidence/status")
def get_technical_status(job_id: str) -> dict[str, Any]:
    directory = ec._job_dir(job_id)
    return _status(job_id, directory)[0]


@router.post("/jobs/{job_id}/technical-evidence/check", status_code=202)
def start_check(job_id: str, request: Request) -> JSONResponse:
    global _ACTIVE, _THREAD
    directory = ec._job_dir(job_id)
    user = getattr(request.state, "user", None)
    by = getattr(user, "username", None) or "unknown"
    with _LOCK:
        if (other := busy()) is not None:
            raise HTTPException(409, f"Another check is running for {other['title']}. Try again when it finishes.")
        try:
            rubric = json.loads((directory / "rubric.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise HTTPException(409, ec.MSG_NO_RUBRIC) from error
        if not isinstance(rubric, dict):
            raise HTTPException(409, ec.MSG_NO_RUBRIC)
        if not active_rows(rubric):
            raise HTTPException(409, MARKS_NOT_FOUND if marks_not_found(rubric) else MSG_NO_ROWS)
        if not PMS_CHECK():
            raise HTTPException(503, ec.MSG_NO_PMS)
        state = _reconcile(job_id, directory)
        run_id = _new_run_id(directory)
        started = utc_now()
        _ACTIVE = {"job_id": job_id, "run_id": run_id, "started_at": started, "by": by, "title": ec._title(rubric), "kind": "technical"}
        state["attempts"].append({"run_id": run_id, "status": "running", "started_at": started, "finished_at": None, "by": by, "message": ""})
        ec._audit(state, by, "check_started", run_id)
        try:
            _write_state(directory, state)
            (directory / TQ_DIR / "runs" / run_id).mkdir(parents=True, exist_ok=True)
            thread = threading.Thread(target=_worker, args=(job_id, directory, run_id, by), daemon=True, name=f"technical-check-{run_id}")
            thread.start()
        except Exception:
            _ACTIVE = None
            logger.exception("Technical check %s could not start", job_id)
            raise HTTPException(500, ec.MSG_GENERIC) from None
        _THREAD = thread
        running = _running(job_id)
    return JSONResponse({"state": "running", "running": running}, status_code=202)
