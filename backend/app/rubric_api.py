"""Default API: tender evaluation-rubric jobs."""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from .pdf_input import PDFInputError, inspect_pdf
from .rubric.doc_extract import WORD_SUFFIXES

_WORD_MAGIC = {".docx": b"PK\x03\x04", ".odt": b"PK\x03\x04", ".doc": b"\xd0\xcf\x11\xe0", ".rtf": b"{\\rtf"}
from .present import service as present
from .rubric import jobs
from .settings import OCR_CHECK_MODEL, OCR_MAIN_MODEL, RUBRIC_MODEL, settings

router = APIRouter(prefix="/api")
CHUNK = 1024 * 1024
process_job = jobs.process


def process_and_present(job_id: str) -> None:
    """Run the extraction, then write LLMThing display text (display.json) for its rubric; that step never fails the job."""
    process_job(job_id)
    present.after_extraction(job_id)


async def _read_limited(upload: UploadFile, budget: list[int]) -> bytes:
    data = bytearray()
    while chunk := await upload.read(CHUNK):
        data.extend(chunk)
        budget[0] += len(chunk)
        if len(data) > settings.max_upload_bytes or budget[0] > settings.max_upload_bytes * 4:
            raise HTTPException(413, f"Upload exceeds the {settings.max_upload_bytes // (1024 * 1024)} MiB limit.")
    return bytes(data)


@router.get("/config")
async def config() -> dict:
    return {
        "flow": "rubric",
        "extraction_model": RUBRIC_MODEL,
        "ocr_models": [OCR_MAIN_MODEL, OCR_CHECK_MODEL],
        "legacy_reports_enabled": settings.legacy_reports_enabled,
        "max_upload_mib": settings.max_upload_bytes // (1024 * 1024),
        "max_pages": settings.max_pages,
    }


@router.post("/jobs", response_model=jobs.RubricJob, status_code=202)
async def create_job(
    background_tasks: BackgroundTasks,
    rfp_files: list[UploadFile] = File(default=[]),
    amendment_files: list[UploadFile] = File(default=[]),
    files: list[UploadFile] = File(default=[]),
) -> jobs.RubricJob:
    labelled = [(f, "rfp") for f in rfp_files] + [(f, "amendment") for f in amendment_files] + [(f, "unlabelled") for f in files]
    labelled = [(f, label) for f, label in labelled if f.filename]
    if not labelled:
        raise HTTPException(422, "Upload at least one RFP PDF.")
    if not any(label in ("rfp", "unlabelled") for _, label in labelled):
        raise HTTPException(422, "Upload the base RFP PDF as well as the amendments.")
    budget = [0]
    uploads, counts = [], []
    try:
        for f, label in labelled:
            name = f.filename or "file"
            suffix = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
            if suffix not in jobs.ALLOWED_SUFFIXES:
                raise HTTPException(415, f"{name}: upload PDF, Word (.docx / .doc / .odt / .rtf), HTML or TXT files.")
            if label == "rfp" and suffix not in {".pdf"} | WORD_SUFFIXES:
                raise HTTPException(415, f"{name}: the base RFP must be a PDF or a Word file.")
            data = await _read_limited(f, budget)
            if suffix == ".pdf":
                try:
                    document, pages = inspect_pdf(data, settings.max_pages)
                    document.close()
                except PDFInputError as error:
                    raise HTTPException(422, {"code": error.code, "message": f"{name}: {error}"}) from error
            elif suffix in WORD_SUFFIXES:  # C7: converted to PDF when the job runs; the content must match the type
                if not data.startswith(_WORD_MAGIC[suffix]):
                    raise HTTPException(415, f"{name}: not a {suffix} file.")
                pages = 1  # known only after conversion
            else:
                if b"\x00" in data[:4096]:
                    raise HTTPException(415, f"{name}: not a text or HTML file.")
                pages = max(1, data.count(b"\f") + 1)
            uploads.append((name, data, label))
            counts.append(pages)
    finally:
        for f, _ in labelled:
            await f.close()
    if sum(counts) > settings.max_pages:
        raise HTTPException(422, f"The files have {sum(counts)} pages; at most {settings.max_pages} are accepted.")
    jobs.cleanup_expired()
    job = jobs.create(uploads, counts)
    background_tasks.add_task(process_and_present, job.job_id)
    return job


def _job(job_id: str) -> jobs.RubricJob:
    try:
        return jobs.load(job_id)
    except (FileNotFoundError, ValueError) as error:
        raise HTTPException(404, "Job not found.") from error


@router.get("/jobs/{job_id}", response_model=jobs.RubricJob)
async def get_job(job_id: str) -> jobs.RubricJob:
    return _job(job_id)


@router.get("/jobs/{job_id}/rubric")
async def view_rubric(job_id: str) -> JSONResponse:
    """The rubric for the on-screen view (also when INCOMPLETE, clearly marked)."""
    job = _job(job_id)
    try:
        rubric = jobs.read_rubric(job_id)
    except FileNotFoundError as error:
        raise HTTPException(404, "The rubric is not ready.") from error
    return JSONResponse({"job": job.model_dump(mode="json"), "rubric": rubric})


def _require_complete(job: jobs.RubricJob) -> None:
    if job.status != "complete" or not job.report_available:
        raise HTTPException(409, "Downloads are blocked until the rubric is complete (no unresolved completeness failure).")


@router.get("/jobs/{job_id}/display")
async def view_display(job_id: str) -> JSONResponse:
    """LLMThing-written display text (display.json); ``stale: true`` when rubric.json changed since it was written."""
    _job(job_id)
    try:
        return JSONResponse(present.read_display(job_id))
    except (FileNotFoundError, ValueError) as error:
        raise HTTPException(404, "No display text for this job.") from error


@router.get("/jobs/{job_id}/rubric.json")
async def download_rubric(job_id: str) -> FileResponse:
    job = _job(job_id)
    _require_complete(job)
    return FileResponse(jobs.job_dir(job_id) / "rubric.json", media_type="application/json", filename="rubric.json")


@router.get("/jobs/{job_id}/report.pdf")
async def download_report(job_id: str) -> FileResponse:
    job = _job(job_id)
    _require_complete(job)
    path = jobs.job_dir(job_id) / "rubric-report.pdf"
    if not path.is_file():
        raise HTTPException(404, "Report file is missing.")
    return FileResponse(path, media_type="application/pdf", filename="rubric-report.pdf")


@router.post("/jobs/{job_id}/resume", response_model=jobs.RubricJob, status_code=202)
async def resume(job_id: str, background_tasks: BackgroundTasks) -> jobs.RubricJob:
    job = _job(job_id)
    if (jobs.job_dir(job_id) / "import.json").is_file():
        raise HTTPException(409, "This rubric was imported; there is no extraction to resume. Upload the tender files to run one.")
    if job.status not in ("failed", "incomplete"):
        raise HTTPException(409, "Only failed or incomplete jobs can be resumed.")
    job.status, job.stage = "queued", "queued"
    jobs.save(job)
    background_tasks.add_task(process_and_present, job_id)
    return job
