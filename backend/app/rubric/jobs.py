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

from ..settings import settings
from ..storage import read_json, utc_now, write_json_atomic
from .classify import TenderFile
from .extract import RubricError
from .gateway import Gateway, GatewayError
from .pipeline import run_pipeline

logger = logging.getLogger(__name__)
ALLOWED_SUFFIXES = {".pdf", ".html", ".htm", ".txt", ".docx", ".doc", ".odt", ".rtf"}  # Word types: C7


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

        info = {f.name: f for f in job.files}

        def sync_files() -> None:  # classification happens inside the pipeline; show it even if a later step fails
            for f in files:
                info[f.name].role, info[f.name].classified_by = f.role, f.classified_by
                if f.published:
                    info[f.name].published = f.published.isoformat()
                info[f.name].published_basis = f.published_basis

        def on_stage(stage: str) -> None:
            sync_files()
            job.stage = stage
            save(job)

        def on_page(rec: dict) -> None:
            job.pages_done += 1
            if rec.get("method") != "digital":
                job.pages_image_read += 1
            if rec.get("method") == "read_failed" or rec.get("pictures_failed"):
                job.pages_failed += 1
            save(job)

        result = run_pipeline(files, settings, gateway, directory / "page-cache", on_stage, on_page)
        sync_files()
        for dup, original in result.duplicates.items():
            info[dup].duplicate_of = original
        job.issues = result.issues
        job.context_mode = result.context.mode
        write_json_atomic(directory / "model-answer.json", result.raw)
        write_json_atomic(directory / "rubric.json", result.rubric)
        on_stage("writing_report")
        from .report import write_rubric_report

        with result.metrics.stage("report_build"):
            write_rubric_report(directory / "rubric-report.pdf", result.rubric, job.model_dump(mode="json"),
                                result.complete)
        write_json_atomic(directory / "metrics.json", result.metrics_summary(list(calls)))
        validation = result.rubric["validation"]
        job.status = "complete" if result.complete and not result.block_gaps else "incomplete"  # a rubric that is whole, beside a block (staff, terms) that is not
        job.stage = job.status
        job.report_available = result.complete
        job.completeness_problem = validation["completeness_problem"] or "; ".join(result.block_gaps) or None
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
