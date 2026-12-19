from __future__ import annotations

import json
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from .models import JobStatus, ModelRunStatus, PageStatus
from .settings import settings


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def job_directory(job_id: str) -> Path:
    try:
        normalized = str(UUID(job_id))
    except ValueError as error:
        raise FileNotFoundError("Job not found.") from error
    directory = (settings.job_root / normalized).resolve()
    if directory.parent != settings.job_root.resolve():
        raise FileNotFoundError("Job not found.")
    return directory


def status_path(job_id: str) -> Path:
    return job_directory(job_id) / "status.json"


def write_json_atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{uuid4().hex[:8]}.tmp")
    try:
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        # Windows can temporarily deny replacement while a reader has the
        # previous status file open. Keep the original until replacement succeeds.
        for attempt in range(5):
            try:
                temp.replace(path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02 * (attempt + 1))
    finally:
        temp.unlink(missing_ok=True)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def create_job(
    filename: str,
    page_count: int,
    primary_model: str | None = None,
    reviewer_model: str | None = None,
) -> tuple[JobStatus, Path]:
    if primary_model not in (None, settings.llm_model):
        raise ValueError(f"The primary model is fixed to {settings.llm_model}.")
    if reviewer_model not in (None, settings.llm_reviewer_model):
        raise ValueError(f"The reviewer model is fixed to {settings.llm_reviewer_model}.")
    settings.job_root.mkdir(parents=True, exist_ok=True)
    job_id = str(uuid4())
    directory = job_directory(job_id)
    (directory / "pages").mkdir(parents=True)
    now = utc_now()
    status = JobStatus(
        job_id=job_id,
        status="queued",
        stage="queued",
        original_filename=Path(filename).name,
        created_at=now,
        updated_at=now,
        page_count=page_count,
        pages=[PageStatus(page_number=n, state="pending") for n in range(1, page_count + 1)],
        model_runs=[
            ModelRunStatus(
                role="primary_reader",
                model_id=settings.llm_model,
            ),
            ModelRunStatus(
                role="independent_reviewer",
                model_id=settings.llm_reviewer_model,
            ),
        ],
    )
    write_json_atomic(directory / "status.json", status.model_dump(mode="json"))
    return status, directory


def load_status(job_id: str) -> JobStatus:
    path = status_path(job_id)
    if not path.is_file():
        raise FileNotFoundError("Job not found.")
    return JobStatus.model_validate(read_json(path))


def save_status(status: JobStatus) -> None:
    status.updated_at = utc_now()
    write_json_atomic(status_path(status.job_id), status.model_dump(mode="json"))


def persist_record(job_id: str, relative_name: str, value: Any) -> Path:
    directory = job_directory(job_id)
    target = (directory / relative_name).resolve()
    if directory not in target.parents:
        raise ValueError("Invalid job record path.")
    write_json_atomic(target, value)
    return target


def persist_upload(job_id: str, data: bytes) -> Path:
    target = job_directory(job_id) / "source.pdf"
    target.write_bytes(data)
    # The inventory exists as soon as the upload is stored, even if processing
    # cannot start or a model is unavailable.
    from .pdf_input import inspect_pdf
    from .finding_ledger import create_source_inventory
    document, _ = inspect_pdf(data, settings.max_pages)
    try:
        create_source_inventory(document, data, target.parent)
    finally:
        document.close()
    return target


def list_job_files(job_id: str) -> list[Path]:
    directory = job_directory(job_id)
    if not directory.is_dir():
        raise FileNotFoundError("Job not found.")
    return sorted(path for path in directory.rglob("*") if path.is_file())


def cleanup_expired_jobs() -> int:
    root = settings.job_root.resolve()
    if not root.exists():
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(hours=settings.job_ttl_hours)
    removed = 0
    for candidate in root.iterdir():
        if not candidate.is_dir():
            continue
        try:
            UUID(candidate.name)
            resolved = candidate.resolve()
            modified = datetime.fromtimestamp(candidate.stat().st_mtime, timezone.utc)
        except (ValueError, OSError):
            continue
        if resolved.parent != root or modified >= cutoff:
            continue
        shutil.rmtree(resolved)
        removed += 1
    return removed
