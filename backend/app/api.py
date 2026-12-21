from __future__ import annotations

from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from .llmthing import LLMThingClient, LLMThingError
from .models import JobStatus
from .pdf_input import PDFInputError, inspect_pdf
from .pipeline import process_job
from .settings import settings
from .storage import (
    cleanup_expired_jobs,
    create_job,
    job_directory,
    load_status,
    persist_record,
    persist_upload,
    save_status,
    utc_now,
)

"""Legacy flow (requirements + qualification reports with a gemma primary and a lightonocr reviewer).

Off by default since the rubric pipeline became the default flow; enable with TENDER_LEGACY_REPORTS=true.
"""


def _legacy_enabled() -> None:
    if not settings.legacy_reports_enabled:
        raise HTTPException(
            status_code=404,
            detail="The legacy requirements/qualification flow is disabled (set TENDER_LEGACY_REPORTS=true).",
        )


router = APIRouter(prefix="/api/legacy", dependencies=[Depends(_legacy_enabled)])
CHUNK_SIZE = 1024 * 1024


async def _read_limited(upload: UploadFile) -> bytes:
    data = bytearray()
    while True:
        chunk = await upload.read(CHUNK_SIZE)
        if not chunk:
            break
        data.extend(chunk)
        if len(data) > settings.max_upload_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"PDF exceeds the {settings.max_upload_bytes // (1024 * 1024)} MiB upload limit.",
            )
    return bytes(data)


@router.post("/jobs", response_model=JobStatus, status_code=202)
async def create_job_endpoint(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    primary_model: str | None = Form(None),
    reviewer_model: str | None = Form(None),
) -> JobStatus:
    try:
        filename = file.filename or "tender.pdf"
        if not filename.lower().endswith(".pdf"):
            raise HTTPException(status_code=415, detail="Upload a PDF file.")
        data = await _read_limited(file)
        if len(data) > settings.max_upload_bytes:
            raise HTTPException(status_code=413, detail="PDF exceeds the configured upload limit.")
        try:
            document, page_count = inspect_pdf(data, settings.max_pages)
        except PDFInputError as error:
            raise HTTPException(
                status_code=422,
                detail={"code": error.code, "message": str(error)},
            ) from error
        document.close()

        selected_primary_model = settings.llm_model
        selected_reviewer_model = settings.llm_reviewer_model
        if primary_model and primary_model.strip() != selected_primary_model:
            raise HTTPException(
                status_code=422,
                detail=f"The primary model is fixed to {selected_primary_model}.",
            )
        if reviewer_model and reviewer_model.strip() != selected_reviewer_model:
            raise HTTPException(
                status_code=422,
                detail=f"The reviewer model is fixed to {selected_reviewer_model}.",
            )

        cleanup_expired_jobs()
        status, _ = create_job(
            filename,
            page_count,
            selected_primary_model,
            selected_reviewer_model,
        )
        try:
            persist_upload(status.job_id, data)
        except OSError as error:
            raise HTTPException(
                status_code=500, detail="Could not store the uploaded PDF."
            ) from error
        background_tasks.add_task(process_job, status.job_id)
        return status
    finally:
        await file.close()


@router.get("/models")
async def list_llmthing_models() -> dict[str, list[dict[str, object]]]:
    client: LLMThingClient | None = None
    try:
        client = LLMThingClient()
        models = await client.models()
    except LLMThingError as error:
        raise HTTPException(
            status_code=502,
            detail={"code": error.code, "message": str(error)},
        ) from error
    finally:
        if client is not None:
            await client.close()

    available = []
    for model in models:
        model_id = model.get("id")
        metadata = model.get("llmthing")
        capabilities = metadata.get("capabilities") if isinstance(metadata, dict) else None
        if not isinstance(model_id, str) or not isinstance(capabilities, list):
            continue
        available.append(
            {
                "id": model_id,
                "aliases": metadata.get("aliases", []),
                "status": metadata.get("status", model.get("status", "unknown")),
                "capabilities": capabilities,
                "context_length": metadata.get(
                    "context_length", model.get("context_length")
                ),
                "vision": "vision" in capabilities,
                "completion": "completion" in capabilities,
            }
        )
    return {"models": available}


@router.get("/jobs/{job_id}", response_model=JobStatus)
async def get_job_status(job_id: str) -> JobStatus:
    try:
        return load_status(job_id)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="Job not found.") from error
    except ValueError as error:
        raise HTTPException(status_code=404, detail="Job status is invalid.") from error


@router.post("/jobs/{job_id}/resume", response_model=JobStatus, status_code=202)
async def resume_job(job_id: str, background_tasks: BackgroundTasks) -> JobStatus:
    try:
        status = load_status(job_id)
    except (FileNotFoundError, ValueError) as error:
        raise HTTPException(status_code=404, detail="Job not found.") from error
    if status.status not in {"failed", "incomplete"}:
        raise HTTPException(status_code=409, detail="Only failed or incomplete jobs can be resumed.")
    if not (job_directory(job_id) / "source.pdf").is_file():
        raise HTTPException(status_code=409, detail="The original PDF is missing.")
    # Preserve the previous outcome before scheduling a replay of the same job.
    persist_record(job_id, f"resume-history/{uuid4().hex}.json", {
        "requested_at": utc_now(), "previous_status": status.model_dump(mode="json"),
    })
    status.status = "queued"
    status.stage = "queued"
    status.error_code = None
    status.reports_available = False
    status.partial_reports = []
    status.issues = []
    save_status(status)
    background_tasks.add_task(process_job, job_id)
    return status


@router.get("/jobs/{job_id}/reports/{report_type}")
async def download_report(
    job_id: str,
    report_type: Literal["requirements", "qualification"],
) -> FileResponse:
    try:
        status = load_status(job_id)
        directory = job_directory(job_id)
    except (FileNotFoundError, ValueError) as error:
        raise HTTPException(status_code=404, detail="Job not found.") from error
    partial = report_type in status.partial_reports
    if not status.reports_available or (status.status != "complete" and not partial):
        raise HTTPException(
            status_code=409,
            detail="Reports are unavailable until validated report content has been generated.",
        )
    filename = (
        "requirements-report.pdf"
        if report_type == "requirements"
        else "qualification-report.pdf"
    )
    path = directory / "partial" / filename if partial else directory / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Report file is missing.")
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=f"partial-{filename}" if partial else filename,
    )
