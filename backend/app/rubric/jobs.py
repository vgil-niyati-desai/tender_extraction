"""Rubric jobs: storage, status and the default processing flow.

classify uploads -> read pages (text first; image pages through the two OCR readers) -> one rubric extraction
(max 3 calls) -> deterministic validation -> rubric.json + PDF report. Each job lives in its own directory under
``<job_root>/rubric/<uuid>``. Job files never contain the LLMThing key; telemetry holds per-call metadata only.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from ..settings import OCR_CHECK_MODEL, OCR_MAIN_MODEL, RUBRIC_MODEL, settings
from ..storage import read_json, utc_now, write_json_atomic
from . import doc_extract
from .classify import TenderFile, classify, order_amendments
from .extract import RubricError, build_context, extract_rubric
from .gateway import Gateway, GatewayError
from .validate import Sources, validate

logger = logging.getLogger(__name__)
ALLOWED_SUFFIXES = {".pdf", ".html", ".htm", ".txt"}


class FileInfo(BaseModel):
    name: str
    label: str
    role: str = ""
    classified_by: str = ""
    kind: str = ""
    pages: int = 0
    published: str | None = None
    published_basis: str = ""
    duplicate_of: str | None = None


class RubricJob(BaseModel):
    job_id: str
    flow: Literal["rubric"] = "rubric"
    status: Literal["queued", "processing", "complete", "incomplete", "failed"]
    stage: str
    created_at: str
    updated_at: str
    files: list[FileInfo] = Field(default_factory=list)
    pages_total: int = 0
    pages_done: int = 0
    pages_image_read: int = 0
    pages_failed: int = 0
    extraction_calls: int = 0
    ocr_calls: int = 0
    tokens: dict[str, int] = Field(default_factory=dict)
    context_mode: str | None = None
    warnings_count: int = 0
    rows_needing_review: list[str] = Field(default_factory=list)
    completeness_problem: str | None = None
    report_available: bool = False
    issues: list[str] = Field(default_factory=list)
    error_code: str | None = None
    error: str | None = None


def root() -> Path:
    return (settings.job_root / "rubric").resolve()


def job_dir(job_id: str) -> Path:
    try:
        normalized = str(UUID(job_id))
    except ValueError as error:
        raise FileNotFoundError("Job not found.") from error
    directory = (root() / normalized).resolve()
    if directory.parent != root():
        raise FileNotFoundError("Job not found.")
    return directory


def load(job_id: str) -> RubricJob:
    path = job_dir(job_id) / "status.json"
    if not path.is_file():
        raise FileNotFoundError("Job not found.")
    return RubricJob.model_validate(read_json(path))


_SAVE_LOCK = threading.Lock()


def save(job: RubricJob) -> None:
    job.updated_at = utc_now()
    with _SAVE_LOCK:
        write_json_atomic(job_dir(job.job_id) / "status.json", job.model_dump(mode="json"))


def _safe_name(name: str) -> str:
    base = Path(name or "file").name
    base = re.sub(r"[^A-Za-z0-9._()\- ]+", "_", base).strip(" .") or "file"
    return base[:120]


def create(uploads: list[tuple[str, bytes, str]], page_counts: list[int]) -> RubricJob:
    """uploads: (filename, data, label) with label rfp | amendment | unlabelled."""
    root().mkdir(parents=True, exist_ok=True)
    job_id = str(uuid4())
    directory = job_dir(job_id)
    (directory / "inputs").mkdir(parents=True)
    manifest, infos, used = [], [], set()
    for i, ((name, data, label), pages) in enumerate(zip(uploads, page_counts)):
        safe = _safe_name(name)
        stored = safe
        n = 2
        while stored.lower() in used:
            stem, dot, suf = safe.rpartition(".")
            stored = f"{stem or safe} ({n}){dot}{suf}" if dot else f"{safe} ({n})"
            n += 1
        used.add(stored.lower())
        (directory / "inputs" / stored).write_bytes(data)
        manifest.append({"name": stored, "label": label, "upload_index": i})
        infos.append(FileInfo(name=stored, label=label, kind=Path(stored).suffix.lower().lstrip("."), pages=pages))
    write_json_atomic(directory / "inputs" / "manifest.json", manifest)
    now = utc_now()
    job = RubricJob(job_id=job_id, status="queued", stage="queued", created_at=now, updated_at=now, files=infos,
                    pages_total=sum(page_counts))
    save(job)
    return job


def make_gateway(on_call: Callable[[dict[str, Any]], None]) -> Gateway:
    return Gateway(settings, on_call=on_call)


def _brief(r: dict, key_dates: dict) -> dict:
    """Plain key details for the screen (deterministic; the iTES brief used an extra model call)."""
    tm, em = r.get("tender_meta") or {}, r.get("evaluation_method") or {}
    method = em.get("type") or "Not stated"
    if method == "L1":
        label = "Lowest price (L1)"
    elif method == "QCBS" and em.get("technical_weight") is not None:
        label = f"QCBS {round(em['technical_weight'] * 100):g}:{round(em['commercial_weight'] * 100):g}"
    elif method == "EMPANELMENT":
        label = "Empanelment / RFQ"
    else:
        label = str(method)
    chain = key_dates.get("submission") or []
    note = " -> ".join(f"{c['date']} ({c['source']})" for c in chain) if len(chain) > 1 else ""
    return {
        "summary": tm.get("executive_brief") or "",
        "submission_deadline": tm.get("final_submission_date") or "Not stated",
        "deadline_history": note,
        "bid_opening": tm.get("final_bid_open_date") or "Not stated",
        "tender_fee": tm.get("tender_fee") or "Not stated",
        "processing_fee": tm.get("tender_processing_fee") or "Not stated",
        "emd": tm.get("emd_amount") or "Not stated",
        "method": label,
        "pass_mark": em.get("min_technical_score"),
        "bid_validity_days": tm.get("bid_validity_days"),
    }


def process(job_id: str) -> None:
    try:
        _process(job_id)
    except Exception as error:  # noqa: BLE001 - every failure ends as a failed job with a message
        logger.exception("rubric job failed")
        try:
            job = load(job_id)
            job.status, job.stage = "failed", "failed"
            job.error_code = job.error_code or type(error).__name__
            job.error = job.error or "Processing failed unexpectedly."
            save(job)
        except Exception:  # noqa: BLE001
            pass


def _process(job_id: str) -> None:
    job = load(job_id)
    directory = job_dir(job_id)
    job.status, job.stage = "processing", "classifying"
    job.issues, job.error, job.error_code, job.report_available = [], None, None, False
    job.pages_done = job.pages_image_read = job.pages_failed = 0
    save(job)
    telemetry_path = directory / "telemetry.json"
    calls: list[dict[str, Any]] = []
    started = time.time()

    telemetry_lock = threading.Lock()

    def on_call(entry: dict[str, Any]) -> None:  # OCR calls arrive from several threads
        with telemetry_lock:
            calls.append(entry)
            write_json_atomic(telemetry_path, {"job_id": job_id, "started_at": started, "calls": list(calls)})

    gw_holder: dict[str, Gateway] = {}

    def gateway() -> Gateway:
        if "gw" not in gw_holder:
            gw_holder["gw"] = make_gateway(on_call)
        return gw_holder["gw"]

    try:
        manifest = read_json(directory / "inputs" / "manifest.json")
        files = [TenderFile(directory / "inputs" / m["name"], m["label"], m["upload_index"]) for m in manifest]
        base, amend = classify(files)
        info = {f.name: f for f in job.files}
        for f in files:
            info[f.name].role, info[f.name].classified_by = f.role, f.classified_by
        if not base:
            raise RubricError("No base RFP document was uploaded.")

        job.stage = "reading_pages"
        save(job)
        cache = doc_extract.PageCache(directory / "page-cache")
        workers = max(1, settings.llm_max_concurrent_requests // 2)

        def on_page(rec: dict) -> None:
            job.pages_done += 1
            if rec.get("method") not in ("digital",):
                job.pages_image_read += 1
            if rec.get("method") == "read_failed":
                job.pages_failed += 1
            save(job)

        base_pages: list[dict] = []
        for f in base:
            base_pages.extend(doc_extract.read_document(f.path, cache, gateway, workers, on_page))
        amend_docs: list[tuple[TenderFile, list[dict]]] = []
        seen: dict[str, str] = {}
        for f in amend:
            pages = doc_extract.read_document(f.path, cache, gateway, workers, on_page)
            unread = [p["page"] for p in pages if p.get("method") == "read_failed" or not (p.get("text") or "").strip()]
            if unread:
                job.issues.append(f"amendment pages could not be read: {f.name} page(s) {', '.join(map(str, unread[:8]))}")
            sig = doc_extract.text_signature(pages)
            full = "".join(p.get("text") or "" for p in pages)
            if sig in seen:
                info[f.name].duplicate_of = seen[sig]
                job.issues.append(f"{f.name} has the same text as {seen[sig]}; the duplicate was not used")
                continue
            if len(full.strip()) < 40:
                job.issues.append(f"{f.name} has no readable text; it was not used")
                continue
            seen[sig] = f.name
            amend_docs.append((f, pages))
        failed_base = [f"{p['file']} p.{p['page']}" for p in base_pages if p.get("method") == "read_failed"]
        if failed_base:
            job.issues.append(f"RFP pages could not be read from the image: {', '.join(failed_base[:12])}")
        ordered = order_amendments([f for f, _ in amend_docs], {f.name: "\n".join(p["text"] for p in pg) for f, pg in amend_docs})
        pages_by = {f.name: pg for f, pg in amend_docs}
        amendments = [(f.name, pages_by[f.name]) for f in ordered]
        amendment_order = [{"file": f.name, "published": f.published.isoformat() if f.published else None,
                            "basis": f.published_basis} for f in ordered]
        for f in ordered:
            info[f.name].published = f.published.isoformat() if f.published else None
            info[f.name].published_basis = f.published_basis
        save(job)

        job.stage = "extracting_rubric"
        ctx = build_context(base_pages, amendments, settings)
        job.context_mode = ctx.mode
        save(job)
        ex = extract_rubric(gateway(), ctx, settings)
        write_json_atomic(directory / "model-answer.json", ex.raw_first or {})

        job.stage = "validating"
        save(job)
        rubric = ex.rubric
        rubric["tender_meta"]["base_rfp_files"] = [f.name for f in base]
        rubric["tender_meta"]["corrigendum_files"] = [f.name for f, _ in amend_docs]
        sources = Sources(base_pages, amendments)
        validation = validate(rubric, sources, amendment_order)
        for issue in job.issues:
            validation["warnings"].append({"check": "reading", "row": None, "severity": "warning", "message": issue})
        if any("amendment pages could not be read" in i for i in job.issues):
            prev = rubric["tender_meta"].get("extraction_warning")
            w = "; ".join(i for i in job.issues if "amendment pages could not be read" in i)
            rubric["tender_meta"]["extraction_warning"] = f"{prev}; {w}" if prev else w
        validation["counts"]["warnings"] = len(validation["warnings"])
        rubric["validation"] = validation
        rubric["tender_meta"]["brief"] = _brief(rubric, validation["key_dates"])
        rubric["extraction"] = {
            "model": RUBRIC_MODEL, "ocr_models": [OCR_MAIN_MODEL, OCR_CHECK_MODEL],
            "context_mode": ctx.mode, "estimated_input_tokens": ctx.estimated_input_tokens,
            "input_budget_tokens": ctx.budget_tokens, "rfp_pages": ctx.rfp_pages, "rfp_pages_sent": ctx.rfp_pages_sent,
            "calls": ex.calls,
            "pages": [{"file": p["file"], "page": p["page"], "method": p.get("method"),
                       "unconfirmed": p.get("unconfirmed", []), "notes": p.get("notes", [])}
                      for p in base_pages + [pg for _, pgs in amendments for pg in pgs] if p.get("method") != "digital"],
        }
        write_json_atomic(directory / "rubric.json", rubric)

        job.stage = "writing_report"
        save(job)
        complete = validation["status"] == "complete"
        from .report import write_rubric_report

        write_rubric_report(directory / "rubric-report.pdf", rubric, job.model_dump(mode="json"), complete)
        job.status = "complete" if complete else "incomplete"
        job.stage = job.status
        job.report_available = complete
        job.completeness_problem = validation["completeness_problem"]
        job.warnings_count = validation["counts"]["warnings"]
        job.rows_needing_review = validation["rows_needing_review"]
    except RubricError as error:
        job.status, job.stage, job.error_code, job.error = "failed", "failed", "RUBRIC_NOT_READ", str(error)
    except GatewayError as error:
        job.status, job.stage, job.error_code, job.error = "failed", "failed", error.code, str(error)
    finally:
        if "gw" in gw_holder:
            gw_holder["gw"].close()
        job.extraction_calls = sum(1 for c in calls if str(c.get("purpose", "")).startswith("rubric_"))
        job.ocr_calls = sum(1 for c in calls if str(c.get("purpose", "")).startswith("ocr_"))
        tokens: dict[str, int] = {}
        for c in calls:
            for k, v in (c.get("usage") or {}).items():
                tokens[k] = tokens.get(k, 0) + int(v)
        job.tokens = tokens
        save(job)


def recover_interrupted() -> None:
    if not root().exists():
        return
    for d in root().iterdir():
        try:
            job = load(d.name)
        except (FileNotFoundError, ValueError):
            continue
        if job.status in ("queued", "processing"):
            job.status, job.stage, job.error_code = "failed", "failed", "PROCESS_RESTARTED"
            job.error = "The local server restarted before processing finished. The job can be resumed."
            save(job)


def cleanup_expired() -> int:
    if not root().exists():
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(hours=settings.job_ttl_hours)
    removed = 0
    for d in root().iterdir():
        try:
            UUID(d.name)
            modified = datetime.fromtimestamp(d.stat().st_mtime, timezone.utc)
        except (ValueError, OSError):
            continue
        if d.is_dir() and d.resolve().parent == root() and modified < cutoff:
            shutil.rmtree(d)
            removed += 1
    return removed


def read_rubric(job_id: str) -> dict:
    return json.loads((job_dir(job_id) / "rubric.json").read_text(encoding="utf-8"))
