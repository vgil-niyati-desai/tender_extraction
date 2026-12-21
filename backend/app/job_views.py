"""Read-only views for the tender-analysis UI, plus importing an existing rubric.json as a job.

Additive to ``rubric_api``: nothing here changes how a job is processed.

- ``GET  /api/jobs``                                  jobs, newest first, with the tender title and counts
- ``POST /api/jobs/import``                           store a rubric.json (+ optional report PDF and source files)
- ``GET  /api/jobs/{id}/files``                       the job's source files and whether their pages can be shown
- ``GET  /api/jobs/{id}/files/{name}``                one source file, inline (PDF; text files as plain text)
- ``GET  /api/jobs/{id}/files/{name}/pages/{n}.png``  one page as an image, optionally with ``q`` highlighted
- ``GET  /api/jobs/{id}/metrics``                     the job's metrics.json, when it has one
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pymupdf
from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from . import bid_desk, job_import
from .tenderdetail.importer import source_info
from .rubric import jobs
from .rubric.doc_extract import WORD_SUFFIXES
from .settings import settings

router = APIRouter(prefix="/api")
CHUNK = 1024 * 1024
MAX_QUERY = 1200
MAX_NEEDLES = 40


def _job(job_id: str) -> jobs.RubricJob:
    try:
        return jobs.load(job_id)
    except (FileNotFoundError, ValueError) as error:
        raise HTTPException(404, "Job not found.") from error


def _count(value) -> int:
    return len(value) if isinstance(value, list) else 0


def _summary(job: jobs.RubricJob) -> dict:
    out = {
        "job_id": job.job_id, "status": job.status, "stage": job.stage, "created_at": job.created_at,
        "updated_at": job.updated_at, "files": [{"name": f.name, "role": f.role or f.label} for f in job.files],
        "report_available": job.report_available, "imported": False, "label": "", "title": None,
        "authority": None, "reference_no": None, "method": None, "counts": None,
        "deadline": None, "original_deadline": None, "estimated_value": None, "emd": None, "bid_stage_total": 0,
        "desk": bid_desk.summary(job.job_id),
        "source": source_info(job.job_id),  # {kind: tenderdetail, tdr, ...} for imported tenders, else None
    }
    if out["source"]:  # until the rubric says otherwise, show the notice's title and authority
        out["title"], out["authority"] = out["source"].get("title"), out["source"].get("authority")
    info = job_import.import_info(job.job_id)
    if info is not None:
        out["imported"], out["label"] = True, info.get("label") or ""
    try:
        rubric = jobs.read_rubric(job.job_id)
    except (FileNotFoundError, ValueError, OSError):
        return out
    meta = rubric.get("tender_meta") if isinstance(rubric.get("tender_meta"), dict) else {}
    method = rubric.get("evaluation_method") if isinstance(rubric.get("evaluation_method"), dict) else {}
    conf = rubric.get("confidence_summary") if isinstance(rubric.get("confidence_summary"), dict) else {}
    out.update(title=meta.get("title") or out["title"], authority=meta.get("authority") or out["authority"],
               reference_no=meta.get("reference_no"),
               method=method.get("type"))
    pq = [r for r in rubric.get("pq_criteria") or [] if isinstance(r, dict)]
    out.update(deadline=meta.get("final_submission_date"), original_deadline=meta.get("original_submission_date"),
               estimated_value=meta.get("estimated_value") if isinstance(meta.get("estimated_value"), str) else None,
               emd=meta.get("emd_amount") if isinstance(meta.get("emd_amount"), str) else None,
               bid_stage_total=sum(1 for r in pq if (r.get("stage") or "bid") == "bid" and (r.get("status") or "active") == "active"))
    out["counts"] = {
        "pq": _count(rubric.get("pq_criteria")), "tq": _count(rubric.get("tq_criteria")),
        "changes": _count(rubric.get("corrigenda_changes")),
        "review": _count(conf.get("review_items")),
    }
    return out


@router.get("/jobs")
async def list_jobs() -> list[dict]:
    root = jobs.root()
    found = []
    if root.exists():
        for d in root.iterdir():
            try:
                found.append(jobs.load(d.name))
            except (FileNotFoundError, ValueError):
                continue
    found.sort(key=lambda j: j.created_at, reverse=True)
    return [_summary(j) for j in found]


async def _read(upload: UploadFile, budget: list[int]) -> bytes:
    data = bytearray()
    while chunk := await upload.read(CHUNK):
        data.extend(chunk)
        budget[0] += len(chunk)
        if len(data) > settings.max_upload_bytes or budget[0] > settings.max_upload_bytes * 4:
            raise HTTPException(413, f"Upload exceeds the {settings.max_upload_bytes // (1024 * 1024)} MiB limit.")
    return bytes(data)


@router.post("/jobs/import", response_model=jobs.RubricJob, status_code=201)
async def import_job(
    rubric: UploadFile = File(...),
    report: UploadFile | None = File(default=None),
    sources: list[UploadFile] = File(default=[]),
) -> jobs.RubricJob:
    budget = [0]
    try:
        raw = await _read(rubric, budget)
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError) as error:
            raise HTTPException(422, "rubric: not a JSON file.") from error
        report_pdf = None
        if report is not None and report.filename:
            report_pdf = await _read(report, budget)
            if not report_pdf.startswith(b"%PDF"):
                raise HTTPException(415, "report: not a PDF file.")
        files = []
        for f in sources:
            if not f.filename:
                continue
            if Path(f.filename).suffix.lower() not in jobs.ALLOWED_SUFFIXES:
                raise HTTPException(415, f"{f.filename}: upload PDF, Word, HTML or TXT source files.")
            files.append((f.filename, await _read(f, budget)))
    finally:
        for f in [rubric, report, *sources]:
            if f is not None:
                await f.close()
    try:
        return job_import.import_rubric(data, sources=files, report_pdf=report_pdf, label=rubric.filename or "")
    except job_import.ImportError_ as error:
        raise HTTPException(422, str(error)) from error


def _inputs(job_id: str) -> dict[str, Path]:
    directory = jobs.job_dir(job_id) / "inputs"
    if not directory.is_dir():
        return {}
    return {p.name: p for p in directory.iterdir() if p.is_file() and p.name != "manifest.json"}


def _resolve(job_id: str, name: str) -> Path:
    """The stored input the rubric cites as ``name`` (only names from the job's own inputs are ever opened)."""
    files = _inputs(job_id)
    if name in files:
        return files[name]
    folded = {k.casefold(): v for k, v in files.items()}
    safe = jobs._safe_name(name)  # uploads are stored under this name
    for candidate in (name.casefold(), safe.casefold()):
        if candidate in folded:
            return folded[candidate]
    raise HTTPException(404, "File not found in this job.")


def _pdf_for(path: Path) -> Path | None:
    """The PDF whose pages the rubric cites: the file itself, or for a Word file its converted PDF."""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return path
    if suffix in WORD_SUFFIXES:
        sibling = path.with_name(f"{path.stem}_converted.pdf")
        if sibling.is_file():
            return sibling
        try:
            from .rubric.doc_extract import convert_to_pdf  # noqa: PLC0415

            return convert_to_pdf(path)
        except Exception:  # noqa: BLE001 - LibreOffice missing or failed: the page cannot be shown
            return None
    return None


def _page_count(path: Path) -> int:
    try:
        with pymupdf.open(str(path)) as doc:
            return len(doc)
    except Exception:  # noqa: BLE001
        return 0


@router.get("/jobs/{job_id}/files")
async def list_files(job_id: str) -> dict:
    job = _job(job_id)
    roles = {f.name: (f.role or f.label) for f in job.files}
    out = []
    for name, path in sorted(_inputs(job_id).items()):
        suffix = path.suffix.lower()
        pdf = path if suffix == ".pdf" else (path.with_name(f"{path.stem}_converted.pdf") if suffix in WORD_SUFFIXES else None)
        viewable = bool(pdf and pdf.is_file()) or suffix in WORD_SUFFIXES
        out.append({"name": name, "role": roles.get(name, ""), "kind": suffix.lstrip("."), "size": path.stat().st_size,
                    "pages": _page_count(pdf) if pdf is not None and pdf.is_file() else None,
                    "page_images": viewable, "text": suffix in (".txt", ".html", ".htm")})
    return {"job_id": job_id, "imported": job_import.is_imported(job_id), "files": out}


@router.get("/jobs/{job_id}/files/{name}")
async def get_file(job_id: str, name: str):
    _job(job_id)
    path = _resolve(job_id, name)
    suffix = path.suffix.lower()
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"}
    if suffix in (".txt", ".html", ".htm"):  # never served as HTML: shown as its text
        return Response(path.read_bytes(), media_type="text/plain; charset=utf-8", headers=headers)
    pdf = _pdf_for(path)
    if pdf is None:
        raise HTTPException(415, "This file cannot be shown in the browser.")
    return FileResponse(pdf, media_type="application/pdf", headers={
        **headers, "Content-Disposition": f'inline; filename="{Path(name).stem}.pdf"'})


def needles(q: str) -> list[str]:
    """Search strings for a quote: its printed lines, and long lines in runs of eight words (a quote that wraps on
    the page is found line by line)."""
    out: list[str] = []
    for line in re.split(r"[\r\n]+", q[:MAX_QUERY]):
        words = line.split()
        if not words:
            continue
        if len(words) <= 10:
            text = " ".join(words)
            if len(text) >= 6:
                out.append(text)
        else:
            for i in range(0, len(words), 8):
                chunk = " ".join(words[i:i + 8])
                if len(chunk) >= 6:
                    out.append(chunk)
    return out[:MAX_NEEDLES]


@router.get("/jobs/{job_id}/files/{name}/pages/{page}.png")
async def page_image(job_id: str, name: str, page: int, q: str = Query(default="", max_length=MAX_QUERY),
                     dpi: int = Query(default=110, ge=50, le=200)) -> Response:
    _job(job_id)
    pdf = _pdf_for(_resolve(job_id, name))
    if pdf is None:
        raise HTTPException(415, "Pages of this file cannot be shown as images.")
    with pymupdf.open(str(pdf)) as doc:
        if not 1 <= page <= len(doc):
            raise HTTPException(404, f"Page {page} is outside this file (1-{len(doc)}).")
        pg = doc[page - 1]
        hits = 0
        for needle in needles(q):
            for rect in pg.search_for(needle):
                pg.draw_rect(rect, color=None, fill=(1.0, 0.8, 0.1), fill_opacity=0.35, overlay=True)
                hits += 1
        png = pg.get_pixmap(dpi=dpi).tobytes("png")
        count = len(doc)
    return Response(png, media_type="image/png", headers={
        "X-Highlight-Hits": str(hits), "X-Page-Count": str(count), "Cache-Control": "private, max-age=3600",
        "Access-Control-Expose-Headers": "X-Highlight-Hits, X-Page-Count"})


@router.get("/jobs/{job_id}/metrics")
async def get_metrics(job_id: str) -> JSONResponse:
    _job(job_id)
    path = jobs.job_dir(job_id) / "metrics.json"
    if not path.is_file():
        raise HTTPException(404, "This job has no metrics.")
    return JSONResponse(json.loads(path.read_text(encoding="utf-8")))
