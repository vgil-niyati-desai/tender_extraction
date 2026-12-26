"""Evidence check: run the evidence matcher (``qualify.pipeline``) for one tender on request, and show its result.

Everything here is a suggestion only: no check reads or writes ``desk.json``, the team's marking or the decision.
Contract: EVIDENCE_API.md (v1).

- ``GET  /api/jobs/{id}/evidence``          state, last attempt and the latest successful result (shaped)
- ``GET  /api/jobs/{id}/evidence/status``   the light version for polling
- ``POST /api/jobs/{id}/evidence/check``    start a check (202); one at a time across the whole app

Storage, next to the job::

    <job_dir>/evidence/state.json                 attempts + latest_done + audit (atomic writes)
    <job_dir>/evidence/runs/<run_id>/verdicts.json ...   pipeline.run out_dir; every run is kept

A check runs in a daemon thread. After a restart an attempt still marked ``running`` with no live thread is reported
and saved as ``interrupted``. Failures keep ``latest_done`` (the previous result stays visible); the real exception
is logged on the server only, the browser gets plain words.
"""
from __future__ import annotations

import json
import re
import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from .kind_gate import wording
from .kind_gate.gate import at_reading, hint
from .kind_gate.kinds import KINDS as GATE_KINDS, hints_on
from .kind_gate.run import run_pq
from .llmthing import LLMThingError
from .read_warnings import READ_NOTE, extraction_warnings
from .qualify import link, pipeline, pms_client
from .rubric import jobs
from .rubric.gateway import GatewayError
from .storage import utc_now, write_json_atomic

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

EVIDENCE_DIR = "evidence"
STATE_FILE = "state.json"
VERDICTS = "verdicts.json"
SUPPORTED_SCHEMAS = ("qualify/2",)

MSG_PMS = "Company documents could not be reached. The previous result is kept."
MSG_LLM = "The checking service is not available right now. The previous result is kept."
MSG_GENERIC = "The check could not finish. The previous result is kept."
MSG_PMS_PARTIAL = "Some company documents could not be read. Check again. The previous result is kept."
MSG_LLM_PARTIAL = "The checking service did not answer for some requirements. Check again. The previous result is kept."
# The engine's marks for a PMS read that failed inside one criterion (pipeline.evaluate): never a real "no proof".
PMS_FAILED_GAP = "PMS read failed"
_PMS_DOC_ID = re.compile(r"[0-9a-f]{24}")
SIMILAR_WORK_TYPES = {"similar_experience", "compliance_experience"}  # easy to misjudge: always flagged for a person
PMS_FAILED_PREFIX = "PMS data not available"
_PMS_RAW = re.compile(r"PMS data not available:[^;\n]*", re.I)


def _pms_failed(c: dict[str, Any]) -> bool:
    for p in c.get("parts") or []:
        if not isinstance(p, dict):
            continue
        if PMS_FAILED_GAP in _strs(p.get("gaps")) or str(p.get("explanation") or "").startswith(PMS_FAILED_PREFIX):
            return True
    return PMS_FAILED_GAP in _strs(c.get("gaps")) or PMS_FAILED_PREFIX in str(c.get("explanation") or "")


def _scrub(text: Any) -> str:
    """Engine prose may carry a raw PMS error; it never reaches the browser."""
    return _PMS_RAW.sub("company documents could not be read", str(text or ""))
MSG_INTERRUPTED = "The check stopped when the app restarted. Check again."
MSG_NO_PMS = "Company documents are not connected on this server."
MSG_NO_RUBRIC = "The rubric of this job is not ready."
MSG_NO_CRITERIA = "This tender has no bid-stage eligibility criteria to check."

VERDICT_COUNT = {"Meets": "meets", "Partially Meets": "partial", "Does Not Meet": "not_met",
                 "Unable to Verify": "unverified"}
ERROR_EXPLANATION = "The checking engine could not evaluate this criterion."


def _run_pipeline(rubric_path: Path, out_dir: Path, job_id: str) -> Any:
    """The matcher call; tests replace ``RUNNER`` with a fake that writes a verdicts.json."""
    return RUNNER(rubric_path, out_dir, tender_id=job_id)


RUNNER: Callable[..., Any] = run_pq  # the matcher with the kind gate behind it (DECISIONS 13)


def pms_configured() -> bool:
    """True when the PMS URL and token are set (``~/.config/pms/cli.json`` or ``PMS_URL``/``PMS_TOKEN``)."""
    try:
        url, token = pms_client._load_config(pms_client.CONFIG)
    except Exception:  # noqa: BLE001 - any config problem means "not connected"
        return False
    return bool(url and token)


PMS_CHECK: Callable[[], bool] = pms_configured
# The hint beside "A person decides" (kind_gate.gate.hint): off unless the gate's settings say "show_hints": true. Vansh decides.
HINTS: Callable[[], bool] = hints_on
# A run stored before the gate existed (fa6284e on the live server) has no last check behind its "Meets": its rows never get the
# hint of a new run ("All parts found, please confirm." would claim a confirmation nobody made), only this line.
OLD_RUN_HINT = "Checked by an earlier version of the app. Check again for an up-to-date result."

# The one check running in this process (app-wide): {job_id, run_id, started_at, by, title}, else None.
_ACTIVE: dict[str, Any] | None = None
_THREAD: threading.Thread | None = None
_LOCK = threading.RLock()  # guards _ACTIVE and every state.json read-modify-write
_LINK_CACHE: dict[tuple, dict[str, Any]] = {}
# Other checks that share the one-at-a-time rule and _LOCK (technical_check registers itself): each gives its running
# check ({job_id, run_id, title, ...}) or None.
OTHER_CHECKS: list[Callable[[], dict[str, Any] | None]] = []


def busy() -> dict[str, Any] | None:
    """The check running anywhere in the app (eligibility or another kind), else None."""
    if _ACTIVE is not None:
        return _ACTIVE
    return next((a for other in OTHER_CHECKS if (a := other()) is not None), None)

_LINK_LOCK = threading.Lock()


# --------------------------------------------------------------------------- storage

def _job_dir(job_id: str) -> Path:
    try:
        directory = jobs.job_dir(job_id)
    except FileNotFoundError as error:
        raise HTTPException(404, "Job not found.") from error
    if not (directory / "status.json").is_file():
        raise HTTPException(404, "Job not found.")
    return directory


def default_state() -> dict[str, Any]:
    return {"attempts": [], "latest_done": None, "audit": []}


def read_state(directory: Path) -> dict[str, Any]:
    path = directory / EVIDENCE_DIR / STATE_FILE
    state = default_state()
    if not path.is_file():
        return state
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return state
    if isinstance(data, dict):
        state.update({k: v for k, v in data.items() if k in state})
    if not isinstance(state["attempts"], list):
        state["attempts"] = []
    if not isinstance(state["audit"], list):
        state["audit"] = []
    return state


def _write_state(directory: Path, state: dict[str, Any]) -> None:
    write_json_atomic(directory / EVIDENCE_DIR / STATE_FILE, state)


def _audit(state: dict[str, Any], by: str, action: str, run_id: str, note: str = "") -> None:
    state["audit"].append({"at": utc_now(), "by": by, "action": action, "run_id": run_id, "note": note})


def _new_run_id(directory: Path) -> str:
    now = datetime.now(timezone.utc)
    runs = directory / EVIDENCE_DIR / "runs"
    for step in range(120):  # one check at a time, so a clash means two checks within the same second
        run_id = (now + timedelta(seconds=step)).strftime("%Y%m%d-%H%M%S")
        if not (runs / run_id).exists():
            return run_id
    raise HTTPException(409, "A check was started a moment ago. Try again.")


def _title(rubric: dict[str, Any] | None) -> str:
    meta = (rubric or {}).get("tender_meta") or {}
    return str(meta.get("title") or "another tender").strip() or "another tender"


def _reconcile(job_id: str, directory: Path) -> dict[str, Any]:
    """Read state.json; an attempt marked running that is not the live in-process check becomes interrupted (saved)."""
    with _LOCK:
        state = read_state(directory)
        live = _ACTIVE if _ACTIVE and _ACTIVE["job_id"] == job_id else None
        changed = False
        for attempt in state["attempts"]:
            if attempt.get("status") == "running" and (live is None or live["run_id"] != attempt.get("run_id")):
                attempt.update(status="interrupted", finished_at=utc_now(), message=MSG_INTERRUPTED)
                if attempt.get("run_id"):
                    drop_unshown(directory / EVIDENCE_DIR / "runs" / str(attempt["run_id"]))
                _audit(state, attempt.get("by") or "system", "check_interrupted", attempt.get("run_id") or "",
                       "the app restarted while the check was running")
                changed = True
        if changed:
            _write_state(directory, state)
        return state


# --------------------------------------------------------------------------- the background run

def _classify(error: BaseException) -> str:
    if isinstance(error, pms_client.PMSError):
        return MSG_PMS
    if isinstance(error, (LLMThingError, GatewayError)):
        return MSG_LLM
    return MSG_GENERIC


def _judge_output(out_dir: Path) -> tuple[str, str, str]:
    """(status, message, note) for a run that returned: done, or failed when nothing usable came out of it."""
    try:
        verdicts = json.loads((out_dir / VERDICTS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "failed", MSG_GENERIC, "verdicts.json missing or unreadable"
    criteria = [c for c in verdicts.get("criteria") or [] if isinstance(c, dict)]
    if criteria and all(c.get("error") for c in criteria):
        pms_only = all(str(c.get("error")).startswith(("PMSError", "PMSWriteRefused")) for c in criteria)
        return "failed", MSG_PMS if pms_only else MSG_GENERIC, "every criterion errored"
    if any(_pms_failed(c) for c in criteria):  # those parts would read "no proof found yet", which is untrue
        return "failed", MSG_PMS_PARTIAL, "a PMS read failed inside a criterion"
    try:
        metrics = json.loads((out_dir / "metrics.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        metrics = {}
    metrics = metrics if isinstance(metrics, dict) else {}
    pms = metrics.get("pms") if isinstance(metrics.get("pms"), dict) else {}
    llm = metrics.get("llm") if isinstance(metrics.get("llm"), dict) else {}
    if llm.get("errors"):  # qualify/llm.py records every failed LLMThing call (gateway error or unusable JSON)
        return "failed", MSG_LLM_PARTIAL, f"{len(llm['errors'])} LLMThing call(s) failed"
    if pms.get("errors") and not (pms.get("network_calls") or pms.get("cache_hits") or pms.get("replayed")):
        return "failed", MSG_PMS, "no PMS read succeeded"
    return "done", "", ""


def drop_unshown(run_dir: Path) -> None:
    """A run that did not end 'done' keeps no report.md, and no verdicts.json the gate did not write: pipeline.run writes the
    app's own answer first and run_pq overwrites it with the gated one, so a stop in between would leave it on disk."""
    (run_dir / "report.md").unlink(missing_ok=True)
    try:
        gated = "kind_gate" in json.loads((run_dir / VERDICTS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        gated = False
    if not gated:
        (run_dir / VERDICTS).unlink(missing_ok=True)


def _worker(job_id: str, directory: Path, run_id: str, by: str) -> None:
    global _ACTIVE
    out_dir = directory / EVIDENCE_DIR / "runs" / run_id
    status, message, note = "failed", MSG_GENERIC, ""
    try:
        _run_pipeline(directory / "rubric.json", out_dir, job_id)
        status, message, note = _judge_output(out_dir)
        if status == "failed":
            logger.warning("Evidence check %s/%s failed: %s", job_id, run_id, note)
    except BaseException as error:  # noqa: BLE001 - every failure is recorded; details stay in the server log
        logger.exception("Evidence check %s/%s failed", job_id, run_id)
        status, message, note = "failed", _classify(error), type(error).__name__
    finally:
        if status != "done":
            try:
                drop_unshown(out_dir)
            except OSError:
                logger.exception("Evidence check %s/%s: unshown files could not be removed", job_id, run_id)
        with _LOCK:
            try:
                state = read_state(directory)
                for attempt in state["attempts"]:
                    if attempt.get("run_id") == run_id:
                        attempt.update(status=status, finished_at=utc_now(), message=message)
                if status == "done":
                    state["latest_done"] = run_id
                _audit(state, by, "check_done" if status == "done" else "check_failed", run_id, note)
                _write_state(directory, state)
            except Exception:  # noqa: BLE001
                logger.exception("Evidence check %s/%s: state.json could not be written", job_id, run_id)
            finally:
                if _ACTIVE and _ACTIVE["run_id"] == run_id and _ACTIVE["job_id"] == job_id:
                    _ACTIVE = None


def wait_idle(timeout: float = 10.0) -> bool:
    """Wait for the running check to finish (tests and scripts); True when nothing is running."""
    thread = _THREAD
    if thread is not None:
        thread.join(timeout)
    return _ACTIVE is None


# --------------------------------------------------------------------------- shaping

# The tender fields each OLD link scheme fingerprinted. Only TENDER_FIELDS grew between them; criterion_fingerprint and
# EXCLUDED_CRITERION_FIELDS are the same in all three. The runs on the live server were written by fa6284e with scheme /1.
_BASE_FIELDS = ("final_submission_date", "original_submission_date", "title", "executive_brief")
OLD_SCHEME_FIELDS = {"qualify-link/1": _BASE_FIELDS, "qualify-link/2": (*_BASE_FIELDS, "estimated_value")}


def link_old_scheme(run_dir: Path, rubric_path: Path) -> dict[str, Any] | None:
    """check_link for a run of an older KNOWN scheme, compared on the tender fields that scheme stored (a field it never
    recorded cannot be a change; one it recorded that differs is). None: not an older known scheme, check_link decides.
    Without this, every row of an old check reads "Tender changed, check again", whether or not the rubric bytes changed."""
    from .qualify.pipeline import load_criteria

    v = json.loads((run_dir / VERDICTS).read_text(encoding="utf-8"))
    ext = v.get("extraction") or {}
    fields = OLD_SCHEME_FIELDS.get(str(ext.get("fingerprint_scheme")))
    if not fields or not ext.get("rubric_sha256"):
        return None
    raw, rubric = link.read_rubric(rubric_path)
    meta = rubric.get("tender_meta") or {}
    new_sha = link._sha(raw)
    tender_changed = link._sha(link.canonical({k: meta.get(k) for k in fields})) != ext.get("tender_fingerprint")
    old_vals = ext.get("tender_values") if isinstance(ext.get("tender_values"), dict) else {}
    tender_diff = [k for k in fields if k in old_vals and old_vals.get(k) != meta.get(k)] if tender_changed else []
    judged = {c["id"]: c.get("criterion_fingerprint") for c in v.get("criteria") or [] if isinstance(c, dict) and c.get("id")}
    by_id: dict[str, list[str]] = {}
    for row in load_criteria(rubric):
        by_id.setdefault(row["id"], []).append(link.criterion_fingerprint(row))
    rows = []
    for cid, fp in judged.items():
        got = by_id.get(cid)
        if not got:
            rows.append({"id": cid, "status": "missing", "note": ""})
        elif len(got) > 1 or not fp or got[0] != fp:
            rows.append({"id": cid, "status": "changed", "note": "content changed"})
        elif tender_changed:
            rows.append({"id": cid, "status": "changed", "note": "tender field(s) changed: " + (", ".join(tender_diff) or "see tender_fingerprint")})
        else:
            rows.append({"id": cid, "status": "unchanged", "note": f"compared on the fields of {ext.get('fingerprint_scheme')}"})
    flt = ext.get("criteria_filter")
    rows += [{"id": cid, "status": "not_judged" if flt is not None and cid not in flt else "new", "note": ""} for cid in by_id if cid not in judged]
    status = "current" if ext["rubric_sha256"] == new_sha else \
        "equivalent" if not tender_changed and all(r["status"] in ("unchanged", "not_judged") for r in rows) else "outdated"
    return {"run": str(run_dir), "rubric": str(rubric_path), "rubric_sha256": new_sha, "run_rubric_sha256": ext["rubric_sha256"],
            "schema_version": v.get("schema_version"), "scheme": ext.get("fingerprint_scheme"), "status": status,
            "tender_changed": tender_changed, "tender_fields_changed": tender_diff, "criteria": rows}


def _link(run_dir: Path, rubric_path: Path) -> dict[str, Any]:
    """check_link, cached per (run, verdicts mtime, rubric mtime/size)."""
    try:
        vs, rs = (run_dir / VERDICTS).stat(), rubric_path.stat()
        key = (str(run_dir), vs.st_mtime_ns, vs.st_size, str(rubric_path), rs.st_mtime_ns, rs.st_size)
    except OSError:
        key = None
    if key is not None:
        with _LINK_LOCK:
            hit = _LINK_CACHE.get(key)
        if hit is not None:
            return hit
    try:
        res = link_old_scheme(run_dir, rubric_path) or link.check_link(run_dir, rubric_path)
    except Exception:  # noqa: BLE001 - an unreadable run or rubric: nothing can be tied, so nothing is shown
        logger.exception("check_link failed for %s", run_dir)
        res = {"status": "unknown", "criteria": []}
    if key is not None:
        with _LINK_LOCK:
            if len(_LINK_CACHE) > 256:
                _LINK_CACHE.clear()
            _LINK_CACHE[key] = res
    return res


def _strs(value: Any) -> list[str]:
    return [str(x) for x in value if x is not None] if isinstance(value, list) else []


def _hint_of(c: dict[str, Any], old_run: bool) -> str:
    if not HINTS() or c.get("basis") == "declaration" or c.get("error"):
        return ""
    if old_run:
        return OLD_RUN_HINT
    return wording.hint_line(hint(c)[1])


def _without_answer(out: dict[str, Any], title: Any) -> dict[str, Any]:
    """A shaped row of a kind that has not passed: what is missing and what to do hold no word of the app's answer (kind_gate.wording)."""
    todo = [*out["fixable"], *out["actions"], *(t for p in out["parts"] for k in ("fixable", "actions") for t in p[k])]
    keep = set(wording.to_do(todo, title))
    for row in (out, *out["parts"]):
        row.update(gaps=wording.missing(row["gaps"]), fixable=[t for t in row["fixable"] if t in keep], actions=[t for t in row["actions"] if t in keep])
    if todo and not keep & set(todo):
        out["fixable"] = sorted(keep)  # the one plain request
    if out["basis"] != "declaration":
        out["explanation"] = wording.found_line(out["explanation"], out["parts"])
    for p in out["parts"]:
        p.update(explanation=wording.found(p["explanation"]) or wording.SEE_PAPERS if p["explanation"] else p["explanation"], needs_review=[t for r in p["needs_review"] if (t := wording.found(r))])
    first, *rest = out["review_reasons"] or [""]  # the first one is the gate's own sentence
    out["review_reasons"] = [r for r in (first, *(wording.found(x) for x in rest)) if r]
    for e in out["evidence"]:
        e["fact"] = wording.found(e["fact"]) or None
    for d in out.get("also_read") or []:
        d["shows"] = wording.found(d["shows"]) or None
    if not out["evidence"]:  # no paper on the row (nobody matched, no readable CV): nothing may point to papers (review D3)
        see = wording.SEE_PAPERS[0].lower() + wording.SEE_PAPERS[1:]
        out["explanation"] = str(out["explanation"] or "").replace(f"What was found: {see}", "What was found: nothing that shows it.")
        for row in (out, *out["parts"]):
            row["gaps"] = [wording.OPEN_GAP_NO_PAPERS if g == wording.OPEN_GAP else g for g in row["gaps"]]
        for p in out["parts"]:
            if p["explanation"] == wording.SEE_PAPERS:
                p["explanation"] = wording.NO_PAPERS
        if out.get("hint") == wording.OPEN_HINT:
            out["hint"] = wording.OPEN_HINT_NO_PAPERS
    return out


def _shape_criterion(c: dict[str, Any], old_run: bool = False) -> dict[str, Any]:
    if c.get("error"):  # the raw exception lives in explanation/parts: never sent
        return {"verdict": c.get("verdict") or "Unable to Verify", "basis": c.get("basis") or "no_evidence",
                "needs_review": True, "review_reasons": [], "explanation": ERROR_EXPLANATION, "parts": [],
                "evidence": [], "gaps": [], "fixable": [], "actions": [], "error": True}
    parts = [{"part": p.get("part"), "verdict": p.get("verdict"), "explanation": _scrub(p.get("explanation")),
              "gaps": [_scrub(g) for g in _strs(p.get("gaps"))], "fixable": _strs(p.get("fixable")),
              "needs_review": [_scrub(r) for r in _strs(p.get("needs_review"))], "evidence_ids": _strs(p.get("evidence_ids")),
              "actions": [_scrub(a) for a in _strs(p.get("actions"))],
              "unchecked_condition": str(p["unchecked_condition"]) if p.get("unchecked_condition") else None}
             for p in c.get("parts") or [] if isinstance(p, dict)]
    evidence = []
    for e in c.get("evidence") or []:
        if not isinstance(e, dict):
            continue
        template = e.get("template") if isinstance(e.get("template"), dict) else {}
        level = template.get("level")
        evidence.append({k: e.get(k) for k in ("id", "file_name", "document_type", "document_date", "project_title",
                                               "client", "page", "quote", "fact")}
                        | {"template_level": level if level in ("clean", "warning", "template") else None})
        doc_id = str(e.get("pms_doc_id") or "")
        if _PMS_DOC_ID.fullmatch(doc_id):  # only a real PMS document id; the browser opens it with the person's own PMS sign-in
            evidence[-1]["pms_doc_id"] = doc_id
    out = {"verdict": c.get("verdict"), "basis": c.get("basis"), "needs_review": bool(c.get("needs_review")),
            "review_reasons": [_scrub(r) for r in _strs(c.get("review_reasons"))], "explanation": _scrub(c.get("explanation")),
            "parts": parts, "evidence": evidence, "gaps": _strs(c.get("gaps")), "fixable": _strs(c.get("fixable")),
            "actions": _strs(c.get("actions")), "error": False, "not_checked": [_scrub(w) for w in _strs(c.get("not_checked"))],
            **({"person_decides": True, "kinds_not_passed": [GATE_KINDS.get(k, k) for k in _strs(c.get("kinds_not_passed"))],
                **({"hint": h} if (h := _hint_of(c, old_run)) else {}), "also_read": [{k: d.get(k) for k in ("file_name", "page", "shows")} for d in c.get("documents_found") or []
                                                         if d.get("use") == "also read"]} if c.get("person_decides") else {}),
            "not_done": [_scrub(w) for w in _strs(c.get("not_done"))],  # a technical fault: the row is to be run again
            "similar_work": bool((set(_strs(c.get("check_types"))) | {str(p.get("check_type")) for p in c.get("parts") or []
                                                                   if isinstance(p, dict)}) & SIMILAR_WORK_TYPES)}
    return _without_answer(out, c.get("title")) if c.get("person_decides") and c.get("kinds_not_passed") else out


def _empty_counts() -> dict[str, int]:
    return {"meets": 0, "partial": 0, "not_met": 0, "unverified": 0, "declaration": 0}


def shape_result(directory: Path, state: dict[str, Any], sub: str = EVIDENCE_DIR) -> dict[str, Any] | None:
    """The latest successful run, gated and tied to the current rubric. ``sub``: the folder of the check (staff_check uses "staff")."""
    run_id = state.get("latest_done")
    if not run_id:
        return None
    attempt = next((a for a in state["attempts"] if a.get("run_id") == run_id), {})
    run_dir = directory / sub / "runs" / str(run_id)
    try:
        verdicts = json.loads((run_dir / VERDICTS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        verdicts = {}
    old_run = bool(verdicts.get("criteria")) and "kind_gate" not in verdicts  # made before the gate: never measured, nothing confirmed
    verdicts = at_reading(verdicts)
    out = {"run_id": run_id, "checked_at": attempt.get("finished_at") or verdicts.get("generated_at"),
           "by": attempt.get("by"), "freshness": "unknown", "counts": _empty_counts(), "criteria": {}, "new_ids": []}
    judged = [c for c in verdicts.get("criteria") or [] if isinstance(c, dict) and c.get("id")]
    if verdicts.get("schema_version") not in SUPPORTED_SCHEMAS or not verdicts.get("extraction"):
        res = {"status": "unknown", "criteria": []}
    else:
        res = _link(run_dir, directory / "rubric.json")
    freshness = res.get("status") if res.get("status") in ("current", "equivalent", "outdated") else "unknown"
    out["freshness"] = freshness
    rows = {r.get("id"): r.get("status") for r in res.get("criteria") or [] if isinstance(r, dict)}
    for c in judged:
        cid = str(c["id"])
        status = rows.get(cid)
        if freshness == "unknown" or status not in ("unchanged", "changed", "missing"):
            status = "changed"  # cannot be tied to the current extraction: treated like changed, never shown
        shown = status == "unchanged" and freshness != "unknown"
        entry: dict[str, Any] = {"link": status, "shown": shown}
        if shown:
            entry.update(_shape_criterion(c, old_run))
            bucket = "declaration" if c.get("basis") == "declaration" else "person" if c.get("person_decides") else VERDICT_COUNT.get(c.get("verdict"))
            if bucket:
                out["counts"][bucket] = out["counts"].get(bucket, 0) + 1
        out["criteria"][cid] = entry
    for cid, status in rows.items():
        if status == "not_judged" and cid not in out["criteria"]:
            out["criteria"][str(cid)] = {"link": "not_judged", "shown": False}
    out["new_ids"] = [str(cid) for cid, status in rows.items() if status == "new"]
    return out


def _running(state: dict[str, Any], job_id: str) -> dict[str, Any] | None:
    live = _ACTIVE
    if not live or live["job_id"] != job_id:
        return None
    started = live["started_at"]
    try:
        elapsed = max(0, int((datetime.now(timezone.utc) - datetime.fromisoformat(started)).total_seconds()))
    except (TypeError, ValueError):
        elapsed = 0
    return {"run_id": live["run_id"], "started_at": started, "by": live["by"], "elapsed_s": elapsed}


def _status(job_id: str, directory: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    state = _reconcile(job_id, directory)
    last = state["attempts"][-1] if state["attempts"] else None
    live = _ACTIVE
    other = busy()
    return {
        "state": last.get("status", "never") if last else "never",
        "busy_other": {"title": other["title"]} if other and (other is not live or other["job_id"] != job_id) else None,
        "running": _running(state, job_id),
        "last_attempt": {k: last.get(k) for k in ("run_id", "status", "started_at", "finished_at", "by", "message")}
        if last else None,
    }, state


# --------------------------------------------------------------------------- routes
# Plain ``def`` routes: FastAPI runs them in its thread pool, so file reads and check_link never block the loop.

@router.get("/jobs/{job_id}/evidence")
def get_evidence(job_id: str) -> dict[str, Any]:
    directory = _job_dir(job_id)
    status, state = _status(job_id, directory)
    return with_read_warnings({**status, "result": shape_result(directory, state)}, directory, "criteria")


def with_read_warnings(body: dict[str, Any], directory: Path, rows_key: str) -> dict[str, Any]:
    """The job's extraction warnings on top; with any, every shown suggestion says the tender may not have been read completely."""
    warnings = extraction_warnings(directory)
    body["extraction_warnings"] = warnings
    result = body.get("result")
    if warnings and isinstance(result, dict):
        for entry in (result.get(rows_key) or {}).values():
            if isinstance(entry, dict) and entry.get("shown"):
                entry["read_note"] = READ_NOTE
    return body


@router.get("/jobs/{job_id}/evidence/status")
def get_evidence_status(job_id: str) -> dict[str, Any]:
    directory = _job_dir(job_id)
    return _status(job_id, directory)[0]


@router.post("/jobs/{job_id}/evidence/check", status_code=202)
def start_check(job_id: str, request: Request) -> JSONResponse:
    global _ACTIVE, _THREAD
    directory = _job_dir(job_id)
    user = getattr(request.state, "user", None)
    by = getattr(user, "username", None) or "unknown"
    with _LOCK:
        if (other := busy()) is not None:
            raise HTTPException(409, f"Another check is running for {other['title']}. Try again when it finishes.")
        try:
            rubric = json.loads((directory / "rubric.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise HTTPException(409, MSG_NO_RUBRIC) from error
        if not isinstance(rubric, dict):
            raise HTTPException(409, MSG_NO_RUBRIC)
        if not pipeline.load_criteria(rubric):
            raise HTTPException(409, MSG_NO_CRITERIA)
        if not PMS_CHECK():
            raise HTTPException(503, MSG_NO_PMS)
        state = _reconcile(job_id, directory)
        run_id = _new_run_id(directory)
        started = utc_now()
        _ACTIVE = {"job_id": job_id, "run_id": run_id, "started_at": started, "by": by, "title": _title(rubric)}
        state["attempts"].append({"run_id": run_id, "status": "running", "started_at": started, "finished_at": None,
                                  "by": by, "message": ""})
        _audit(state, by, "check_started", run_id)
        try:
            _write_state(directory, state)
            (directory / EVIDENCE_DIR / "runs" / run_id).mkdir(parents=True, exist_ok=True)
            thread = threading.Thread(target=_worker, args=(job_id, directory, run_id, by), daemon=True,
                                      name=f"evidence-check-{run_id}")
            thread.start()
        except Exception:
            _ACTIVE = None
            logger.exception("Evidence check %s could not start", job_id)
            raise HTTPException(500, MSG_GENERIC) from None
        _THREAD = thread
        running = _running(state, job_id)
    return JSONResponse({"state": "running", "running": running}, status_code=202)
