"""Key staff check: run the staff matcher (``qualify.pipeline.run(block="staff_requirements")`` with the kind gate behind it) for one tender on
request, and show its result beside the tender's staff demands.

Everything here is a suggestion only: nothing reads or writes ``desk.json``, the team's marking or the decision. Every staff kind is closed in
``kind_gate/settings.json`` (DECISIONS 29), so every judged row reads "A person decides", with the people and papers found.

- ``GET  /api/jobs/{id}/staff``          the tender's staff demands, and the state / latest result of the check (shaped like the eligibility check)
- ``GET  /api/jobs/{id}/staff/status``   the light version for polling
- ``POST /api/jobs/{id}/staff/check``    start a check (202); one check at a time across the whole app (eligibility, technical, staff)

Storage, next to the job: ``<job_dir>/staff/state.json`` and ``<job_dir>/staff/runs/<run_id>/verdicts.json`` (pipeline.run out_dir, gated).
Runs are judged, shaped, gated again on reading and tied to the current rubric exactly as eligibility runs are (``evidence_check``).
"""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from . import evidence_check as ec
from .kind_gate.run import run_pq
from .qualify.pms_client import PMSError
from .storage import utc_now, write_json_atomic

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

STAFF_DIR = "staff"
BLOCK = "staff_requirements"
MSG_NO_ROWS = "This tender asks nothing about the bidder's people that is judged at the bid stage or earns marks."
MSG_NOT_READ = "This tender was analysed before its staff demands were read. Analyse it again to see them."
MSG_NOT_COMPLETE = "No staff demand was read; the reading was not complete. Look in the tender or analyse it again."  # never 'asks nothing' (review D1)


def reading_complete(rubric: dict[str, Any]) -> bool:
    """Was the staff block read to the end? A failed or incomplete reading with no rows is no proof that the tender asks nothing."""
    status = (rubric.get("block_status") or {}).get(BLOCK) if isinstance(rubric.get("block_status"), dict) else None
    if not isinstance(status, dict):
        return False
    return bool(status.get("complete", status.get("state") not in ("failed", "incomplete"))) and not status.get("warnings")
ROW_FIELDS = ("id", "title", "requirement", "stage", "staff_kind", "rfp_page", "evidence_required", "marks", "status")


class CheckedPMS:
    """The live read-only PMS client of a staff run, with every answer the staff rows rest on checked for completeness (review D7). An incomplete
    answer raises PMSError and is counted in ``stats["errors"]``, so the run fails (``_judge``) instead of saying "nobody could be matched" or
    "no readable CV". Every failed read is written to the server log with its command and the document id, so a broken file can be found.
    An empty list for a designation or certificate filter is a normal answer; so is a document whose pages are truly empty (a scan without text)."""

    _FILTERS = ("designation", "cert", "search", "q", "role", "skill")
    _OWN = "VGIL"  # qualify.staff.OWN: the employer as the staff register writes it

    def __init__(self, inner: Any):
        self._pms = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self._pms, name)

    def _fail(self, command: str, args: dict[str, Any], why: str) -> None:
        self._pms.stats["errors"] = int(self._pms.stats.get("errors") or 0) + 1
        logger.warning("Staff check: PMS %s %s answered incompletely: %s", command, _what(args), why)
        raise PMSError(f"PMS {command} answered incompletely: {why}")

    def get(self, command: str, **args: Any) -> Any:
        try:
            got = self._pms.get(command, **args)
        except PMSError as error:
            logger.warning("Staff check: PMS %s %s failed: %s", command, _what(args), error)
            raise
        if command == "staff":
            rows, count = (got.get("staff"), got.get("count")) if isinstance(got, dict) else (None, None)
            if not isinstance(rows, list) or isinstance(count, bool) or not isinstance(count, int):
                self._fail(command, args, "no list of staff or no count")
            if count > len(rows):
                self._fail(command, args, f"count {count}, but {len(rows)} rows came back")
            if not rows and not any(args.get(k) for k in self._FILTERS) and args.get("company") == self._OWN:  # VGIL's own unfiltered list (review D7, rule 3)
                listed = {str(c): n for c, n in (self.get("staff_stats").get("by_company") or []) if isinstance(n, (int, float))}
                if listed.get(str(args["company"]), 0) > 0:
                    self._fail(command, args, f"an empty list, but staff_stats counts {listed[str(args['company'])]} people at {args['company']}")
        elif command == "staff_stats":
            if not isinstance(got, dict) or not isinstance(got.get("by_company"), list):
                self._fail(command, args, "no by_company")
        elif command == "doc":
            if not isinstance(got, dict) or "document" not in got or not isinstance(got.get("pages"), (dict, list)):
                self._fail(command, args, "no document or no pages")
            raw, asked = _raw_pages(got), _pages(args.get("pages"))
            if not raw and got.get("pages_available"):  # PMS names pages but sent none; with no page listed at all it is a document without text: "no readable CV"
                self._fail(command, args, "no page came back, though PMS lists pages")
            cut = [n for n, text in raw.items() if str(text or "").lstrip().startswith("[cut:")]
            if [n for n in cut if n in asked] or (cut and len(cut) == len(raw)):  # a page asked for, or every page, came back only as the cut mark: nothing was read
                self._fail(command, args, f"page(s) {', '.join(cut[:5])} came back only as the cut mark")
        return got


def _what(args: dict[str, Any]) -> str:
    """The arguments of a read for the server log: ids, filters and page numbers, never a person's name."""
    return " ".join(f"{k}={v}" for k, v in sorted(args.items()) if k in ("id", "company", "designation", "cert", "pages", "max_chars"))


def _raw_pages(data: dict[str, Any]) -> dict[str, str]:
    """{page number: text} as PMS sent it, the cut marks kept (pms_client.pages_of drops them, which is how a cut page looked like an empty one)."""
    raw = data.get("pages") or {}
    if isinstance(raw, dict):
        return {str(k): v for k, v in raw.items()}
    available = data.get("pages_available") or []
    out = {}
    for i, entry in enumerate(raw):
        if isinstance(entry, dict):
            out[str(entry.get("page") or entry.get("page_number") or i + 1)] = entry.get("text") or ""
        else:
            out[str(available[i] if i < len(available) else i + 1)] = entry
    return out


def _pages(spec: Any) -> set[str]:
    """'1-3,5' / [1, 2] / 4 -> {'1', '2', '3', '5'}; empty when no page was named."""
    out: set[str] = set()
    for piece in (spec if isinstance(spec, (list, tuple)) else str(spec or "").split(",")):
        piece = str(piece).strip()
        if "-" in piece and all(x.strip().isdigit() for x in piece.split("-", 1)):
            a, b = (int(x) for x in piece.split("-", 1))
            out |= {str(n) for n in range(a, min(b, a + 500) + 1)}
        elif piece.isdigit():
            out.add(piece)
    return out


def _run_staff(rubric_path: Path, out_dir: Path, *, tender_id: str | None = None) -> Any:
    """The live client (the app's token, not offline, no replay, never the snapshot reader), checked for complete answers."""
    from .qualify import pipeline

    pms = CheckedPMS(pipeline.ReadOnlyPMS(Path(out_dir) / "pms_cache"))  # the constructor pipeline.run itself uses, so it is configured in one place
    try:
        return run_pq(rubric_path, out_dir, tender_id=tender_id, block=BLOCK, pms=pms)
    finally:
        try:
            pms.close()
        except Exception:  # noqa: BLE001 - closing never hides the run's own result
            logger.exception("Staff check: closing the PMS client failed")


RUNNER: Callable[..., Any] = _run_staff
PMS_CHECK: Callable[[], bool] = ec.pms_configured

_ACTIVE: dict[str, Any] | None = None
_THREAD: threading.Thread | None = None
_LOCK = ec._LOCK  # one lock for every check


def _active() -> dict[str, Any] | None:
    return _ACTIVE


ec.OTHER_CHECKS.append(_active)


def busy() -> dict[str, Any] | None:
    """The check running anywhere in the app (eligibility, technical or staff)."""
    if _ACTIVE is not None:
        return _ACTIVE
    from . import technical_check  # noqa: F401 - registered in ec.OTHER_CHECKS on import

    return ec.busy()


def judged_rows(rubric: dict[str, Any]) -> list[dict[str, Any]]:
    from .qualify import staff

    return staff.rows(rubric)


# --------------------------------------------------------------------------- storage

def read_state(directory: Path) -> dict[str, Any]:
    state = ec.default_state()
    try:
        data = json.loads((directory / STAFF_DIR / ec.STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return state
    if isinstance(data, dict):
        state.update({k: v for k, v in data.items() if k in state})
    for key in ("attempts", "audit"):
        if not isinstance(state[key], list):
            state[key] = []
    return state


def _write_state(directory: Path, state: dict[str, Any]) -> None:
    write_json_atomic(directory / STAFF_DIR / ec.STATE_FILE, state)


def _new_run_id(directory: Path) -> str:
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    for step in range(120):
        run_id = (now + timedelta(seconds=step)).strftime("%Y%m%d-%H%M%S")
        if not (directory / STAFF_DIR / "runs" / run_id).exists():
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
                    ec.drop_unshown(directory / STAFF_DIR / "runs" / str(attempt["run_id"]))
                ec._audit(state, attempt.get("by") or "system", "check_interrupted", attempt.get("run_id") or "", "the app restarted while the check was running")
                changed = True
        if changed:
            _write_state(directory, state)
        return state


# --------------------------------------------------------------------------- the background run

def _judge(out_dir: Path) -> tuple[str, str, str]:
    """As an eligibility run, and stricter about PMS: the staff rows read live PMS (staff, staff_stats, person, doc) through the app's own
    token, and ANY read that stayed unanswered after the client's retries fails the run, so the previous result stays and the screen says
    why. Some staff steps (whose people count, the marks) run outside the per-check PMS guard; without this a failed read there would only
    turn one row into an error while the run reads "done"."""
    status, message, note = ec._judge_output(out_dir)
    if status != "done":
        return status, message, note
    try:
        verdicts = json.loads((out_dir / ec.VERDICTS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "failed", ec.MSG_GENERIC, "verdicts.json unreadable"
    try:
        pms = (json.loads((out_dir / "metrics.json").read_text(encoding="utf-8")) or {}).get("pms") or {}
    except (OSError, ValueError, AttributeError):
        pms = {}
    pms_rows = [c for c in verdicts.get("criteria") or [] if isinstance(c, dict) and str(c.get("error") or "").startswith("PMSError")]
    if (isinstance(pms, dict) and pms.get("errors")) or pms_rows:
        no_read = isinstance(pms, dict) and not (pms.get("network_calls") or pms.get("cache_hits") or pms.get("replayed"))
        return "failed", ec.MSG_PMS if no_read else ec.MSG_PMS_PARTIAL, f"PMS reads failed ({(pms or {}).get('errors') or 0}; rows {len(pms_rows)})"
    if "kind_gate" not in verdicts or (verdicts.get("extraction") or {}).get("block") != BLOCK:
        return "failed", ec.MSG_GENERIC, "the run was not written through the kind gate for the staff block"
    return status, message, note


def _worker(job_id: str, directory: Path, run_id: str, by: str) -> None:
    global _ACTIVE
    out_dir = directory / STAFF_DIR / "runs" / run_id
    status, message, note = "failed", ec.MSG_GENERIC, ""
    try:
        RUNNER(directory / "rubric.json", out_dir, tender_id=job_id)
        status, message, note = _judge(out_dir)
        if status != "done":
            logger.warning("Staff check %s/%s failed: %s", job_id, run_id, note)
    except BaseException as error:  # noqa: BLE001 - every failure is recorded; details stay in the server log
        logger.exception("Staff check %s/%s failed", job_id, run_id)
        status, message, note = "failed", ec._classify(error), type(error).__name__
    finally:
        if status != "done":
            try:
                ec.drop_unshown(out_dir)
            except OSError:
                logger.exception("Staff check %s/%s: unshown files could not be removed", job_id, run_id)
        with _LOCK:
            try:
                if (directory / "status.json").is_file():
                    state = read_state(directory)
                    for attempt in state["attempts"]:
                        if attempt.get("run_id") == run_id:
                            attempt.update(status=status, finished_at=utc_now(), message=message)
                    if status == "done":
                        state["latest_done"] = run_id
                    ec._audit(state, by, "check_done" if status == "done" else "check_failed", run_id, note)
                    _write_state(directory, state)
            except Exception:  # noqa: BLE001
                logger.exception("Staff check %s/%s: state.json could not be written", job_id, run_id)
            finally:
                if _ACTIVE and _ACTIVE["run_id"] == run_id and _ACTIVE["job_id"] == job_id:
                    _ACTIVE = None


def wait_idle(timeout: float = 10.0) -> bool:
    thread = _THREAD
    if thread is not None:
        thread.join(timeout)
    return _ACTIVE is None


# --------------------------------------------------------------------------- shaping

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


def _rubric(directory: Path) -> dict[str, Any]:
    try:
        data = json.loads((directory / "rubric.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def demands(rubric: dict[str, Any]) -> dict[str, Any]:
    """The tender's staff demands as read (every stage), whether they were read at all, and what the reading missed."""
    status = (rubric.get("block_status") or {}).get(BLOCK) if isinstance(rubric.get("block_status"), dict) else None
    judged = {r.get("id") for r in judged_rows(rubric)} if rubric else set()
    rows = [{**{k: r.get(k) for k in ROW_FIELDS}, "judged": r.get("id") in judged,
             "roles": [str(p.get("role")) for p in r.get("personnel") or [] if isinstance(p, dict) and p.get("role")]}
            for r in rubric.get(BLOCK) or [] if isinstance(r, dict) and r.get("id") and (r.get("status") or "active") == "active"]
    return {"read": isinstance(status, dict), "reading": {**{k: (status or {}).get(k) for k in ("state", "not_read", "dropped", "warnings")}, "complete": reading_complete(rubric)}
            if isinstance(status, dict) else None, "rows": rows}


# --------------------------------------------------------------------------- routes

@router.get("/jobs/{job_id}/staff")
def get_staff(job_id: str) -> dict[str, Any]:
    directory = ec._job_dir(job_id)
    status, state = _status(job_id, directory)
    body = ec.with_read_warnings({**status, "result": ec.shape_result(directory, state, sub=STAFF_DIR)}, directory, "criteria")
    return {**body, "demands": demands(_rubric(directory))}


@router.get("/jobs/{job_id}/staff/status")
def get_staff_status(job_id: str) -> dict[str, Any]:
    return _status(job_id, ec._job_dir(job_id))[0]


@router.post("/jobs/{job_id}/staff/check", status_code=202)
def start_check(job_id: str, request: Request) -> JSONResponse:
    global _ACTIVE, _THREAD
    directory = ec._job_dir(job_id)
    user = getattr(request.state, "user", None)
    by = getattr(user, "username", None) or "unknown"
    with _LOCK:
        if (other := busy()) is not None:
            raise HTTPException(409, f"Another check is running for {other['title']}. Try again when it finishes.")
        rubric = _rubric(directory)
        if not rubric:
            raise HTTPException(409, ec.MSG_NO_RUBRIC)
        if not isinstance((rubric.get("block_status") or {}).get(BLOCK), dict) and not rubric.get(BLOCK):
            raise HTTPException(409, MSG_NOT_READ)
        if not judged_rows(rubric):
            raise HTTPException(409, MSG_NO_ROWS if reading_complete(rubric) else MSG_NOT_COMPLETE)
        if not PMS_CHECK():
            raise HTTPException(503, ec.MSG_NO_PMS)
        state = _reconcile(job_id, directory)
        run_id = _new_run_id(directory)
        started = utc_now()
        _ACTIVE = {"job_id": job_id, "run_id": run_id, "started_at": started, "by": by, "title": ec._title(rubric), "kind": "staff"}
        state["attempts"].append({"run_id": run_id, "status": "running", "started_at": started, "finished_at": None, "by": by, "message": ""})
        ec._audit(state, by, "check_started", run_id)
        try:
            _write_state(directory, state)
            (directory / STAFF_DIR / "runs" / run_id).mkdir(parents=True, exist_ok=True)
            thread = threading.Thread(target=_worker, args=(job_id, directory, run_id, by), daemon=True, name=f"staff-check-{run_id}")
            thread.start()
        except Exception:
            _ACTIVE = None
            logger.exception("Staff check %s could not start", job_id)
            raise HTTPException(500, ec.MSG_GENERIC) from None
        _THREAD = thread
        running = _running(job_id)
    return JSONResponse({"state": "running", "running": running}, status_code=202)
