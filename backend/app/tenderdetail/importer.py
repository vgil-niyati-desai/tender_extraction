"""Import a TenderDetail notice into Tender Desk: download its files into a new rubric job and start the extraction.

Never called by the model: only ``POST /api/tender-chat/conversations/{id}/import`` (a signed-in user's click, CSRF
checked, for a TDR shown in that user's conversation) reaches ``start_import``.

- Dedupe by TDR id (``<data>/tenderdetail/imports.json``): a TDR whose job still exists is never imported again.
- Daily cap (``TENDERDETAIL_DAILY_CAP``, default 30 tenders per India day), counted when an import starts and given
  back when it fails before a job exists.
- Files the analysis reads (PDF, Word, HTML, TXT; also inside ZIPs) become the job's inputs, all "unlabelled" so
  the app's own role detection (``rubric/classify.py``) decides RFP vs amendment. Others (BOQ spreadsheets,
  drawings) are kept in the job's ``attachments/`` folder. ``source.json`` records the TDR, the notice and the files.
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import threading
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from ..auth import config as app_config
from ..pdf_input import PDFInputError, inspect_pdf
from ..rubric import jobs
from ..rubric.doc_extract import WORD_SUFFIXES
from ..storage import utc_now, write_json_atomic
from .client import TenderDetailClient, TenderDetailError
from .parse import safe_filename

logger = logging.getLogger(__name__)
SOURCE_FILE = "source.json"
IST = timezone(timedelta(hours=5, minutes=30))
_WORD_MAGIC = {".docx": b"PK\x03\x04", ".odt": b"PK\x03\x04", ".doc": b"\xd0\xcf\x11\xe0", ".rtf": b"{\\rtf"}
_LOCK = threading.Lock()
MAX_FILES = 40
MAX_ZIP_MEMBERS = 60


class ImportRefused(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 409, job_id: str | None = None):
        super().__init__(message)
        self.code, self.status, self.job_id = code, status, job_id


def _dir() -> Path:
    return app_config.data_dir() / "tenderdetail"


def cache_dir() -> Path:
    return _dir() / "cache"


def daily_cap() -> int:
    try:
        return max(0, int(os.environ.get("TENDERDETAIL_DAILY_CAP", "30")))
    except ValueError:
        return 30


def _read(name: str) -> dict[str, Any]:
    try:
        data = json.loads((_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _today() -> str:
    return datetime.now(IST).date().isoformat()


def imports_today() -> int:
    return int(_read("quota.json").get(_today(), 0))


def _bump_quota(delta: int) -> None:
    quota = _read("quota.json")
    day = _today()
    quota = {k: v for k, v in quota.items() if k >= (datetime.now(IST).date() - timedelta(days=7)).isoformat()}
    quota[day] = max(0, int(quota.get(day, 0)) + delta)
    write_json_atomic(_dir() / "quota.json", quota)


def _job_exists(job_id: str | None) -> bool:
    if not job_id:
        return False
    try:
        jobs.load(job_id)
        return True
    except (FileNotFoundError, ValueError):
        return False


def status(tdr: str) -> dict[str, Any] | None:
    """The import record for a TDR (``state``: downloading | started | failed), or None."""
    record = _read("imports.json").get(str(tdr))
    if not isinstance(record, dict):
        return None
    if record.get("state") == "started" and not _job_exists(record.get("job_id")):
        return None  # the job was removed: the TDR can be imported again
    if record.get("state") == "downloading":
        try:
            stale = datetime.now(timezone.utc) - datetime.fromisoformat(record.get("at", "")) > timedelta(minutes=30)
        except (TypeError, ValueError):
            stale = True
        if stale:  # the server restarted mid-download
            record = {**record, "state": "failed", "error": "The import was interrupted. Try again."}
    return {"tdr": str(tdr), **record}


def statuses(tdrs) -> dict[str, dict[str, Any]]:
    """{tdr: {state, job_id, progress, error}} for the TDRs that have an import record."""
    out = {}
    for tdr in {str(t) for t in tdrs} & set(_read("imports.json")):
        record = status(tdr)
        if record is not None:
            out[tdr] = {k: record.get(k) for k in ("state", "job_id", "progress", "error")}
    return out


def _save_record(tdr: str, record: dict[str, Any] | None) -> None:
    data = _read("imports.json")
    if record is None:
        data.pop(tdr, None)
    else:
        data[tdr] = record
    write_json_atomic(_dir() / "imports.json", data)


def source_info(job_id: str) -> dict[str, Any] | None:
    """Compact source of a job (for lists): {kind, tdr, imported_by, imported_at} or None for uploads."""
    try:
        data = json.loads((jobs.job_dir(job_id) / SOURCE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError, FileNotFoundError):
        return None
    if not isinstance(data, dict):
        return None
    return {k: data.get(k) for k in ("kind", "tdr", "imported_by", "imported_at", "title", "authority")}


def start_import(tdr: str, username: str, client: TenderDetailClient, *,
                 runner: Callable[[Callable[[], None]], None] | None = None,
                 process: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Reserve the TDR and run the import in the background. Raises ImportRefused (duplicate, cap, running)."""
    tdr = str(tdr).strip()
    if not re.fullmatch(r"\d{5,12}", tdr):
        raise ImportRefused("BAD_TDR", "Not a TenderDetail TDR id.", 422)
    with _LOCK:
        current = status(tdr)
        if current is not None:
            if current.get("state") == "started":
                raise ImportRefused("DUPLICATE", "This tender is already in Tender Desk.", 409, current.get("job_id"))
            if current.get("state") == "downloading":
                raise ImportRefused("IN_PROGRESS", "This tender is being imported now.", 409)
        cap = daily_cap()
        if imports_today() >= cap:
            raise ImportRefused("DAILY_CAP", f"Today's import limit ({cap} tenders) is reached. Try again tomorrow.", 429)
        _bump_quota(+1)
        record = {"state": "downloading", "by": username, "at": utc_now(), "job_id": None, "error": None,
                  "progress": "Reading the notice"}
        _save_record(tdr, record)

    def work() -> None:
        try:
            job_id = _run(tdr, username, client, record, process or jobs.process)
        except Exception as error:  # noqa: BLE001 - recorded for the user; the reservation is released
            logger.warning("TenderDetail import of %s failed: %s", tdr, error)
            with _LOCK:
                _bump_quota(-1)
                _save_record(tdr, {**record, "state": "failed", "error": str(error)[:300], "at": utc_now()})
            return
        logger.info("TenderDetail import of %s started job %s", tdr, job_id)

    (runner or _thread)(work)
    return {"tdr": tdr, **record}


def _thread(fn: Callable[[], None]) -> None:
    threading.Thread(target=fn, name="tenderdetail-import", daemon=True).start()


def _progress(tdr: str, record: dict[str, Any], text: str) -> None:
    record["progress"] = text
    with _LOCK:
        _save_record(tdr, record)


def _kind(name: str, data: bytes) -> str:
    """pdf | word | text | zip | other."""
    suffix = Path(name).suffix.lower()
    if data.startswith(b"%PDF-"):
        return "pdf"
    if suffix in WORD_SUFFIXES and data.startswith(_WORD_MAGIC[suffix]):
        return "word"
    if data.startswith(b"PK\x03\x04") and suffix not in {".xlsx", ".xlsm", ".docx", ".odt", ".ods", ".pptx"}:
        return "zip"
    if suffix in {".txt", ".html", ".htm"} and b"\x00" not in data[:4096]:
        return "text"
    return "other"


def _unzip(name: str, data: bytes, limit: int) -> list[tuple[str, bytes]]:
    out: list[tuple[str, bytes]] = []
    total = 0
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist()[:MAX_ZIP_MEMBERS]:
            if info.is_dir() or info.file_size > limit:
                continue
            total += info.file_size
            if total > limit * 2:
                break
            with archive.open(info) as member:
                content = member.read(limit + 1)
            if len(content) <= limit:
                out.append((safe_filename(info.filename), content))
    return out


def _run(tdr: str, username: str, client: TenderDetailClient, record: dict[str, Any],
         process: Callable[[str], None]) -> str:
    cfg = jobs.settings
    notice = client.notice(tdr)
    documents = notice.get("documents") or []
    if not documents:
        raise TenderDetailError("TD_NO_FILES", "The notice lists no documents to download.")
    files: list[tuple[str, bytes, str]] = []  # name, data, origin
    for i, doc in enumerate(documents[:MAX_FILES], 1):
        _progress(tdr, record, f"Downloading file {i} of {min(len(documents), MAX_FILES)}")
        try:
            data = client.download(doc["url"], cfg.max_upload_bytes)
        except TenderDetailError as error:
            files.append((doc["filename"], b"", f"failed: {error}"))
            continue
        if _kind(doc["filename"], data) == "zip":
            try:
                members = _unzip(doc["filename"], data, cfg.max_upload_bytes)
            except zipfile.BadZipFile:
                members = []
            files.extend((m_name, m_data, f"from {doc['filename']}") for m_name, m_data in members)
            if not members:
                files.append((doc["filename"], data, "archive"))
        else:
            files.append((doc["filename"], data, doc.get("description") or ""))

    uploads: list[tuple[str, bytes, str]] = []
    counts: list[int] = []
    kept: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    attachments: list[tuple[str, bytes]] = []
    pages_total = 0
    for name, data, origin in files:
        if not data:
            skipped.append({"name": name, "reason": origin})
            continue
        kind = _kind(name, data)
        pages = 0
        if kind == "pdf":
            if not name.lower().endswith(".pdf"):
                name = f"{name}.pdf"
            try:
                document, pages = inspect_pdf(data, cfg.max_pages)
                document.close()
            except PDFInputError as error:
                skipped.append({"name": name, "reason": str(error)})
                attachments.append((name, data))
                continue
        elif kind == "word":
            pages = 1
        elif kind == "text":
            pages = max(1, data.count(b"\f") + 1)
        else:
            skipped.append({"name": name, "reason": "kept as an attachment (not a file type the analysis reads)"})
            attachments.append((name, data))
            continue
        if pages_total + pages > cfg.max_pages:
            skipped.append({"name": name, "reason": f"over the {cfg.max_pages}-page limit of one analysis"})
            attachments.append((name, data))
            continue
        pages_total += pages
        uploads.append((name, data, "unlabelled"))
        counts.append(pages)
        kept.append({"name": name, "pages": pages, "bytes": len(data), "origin": origin})
    if not uploads:
        raise TenderDetailError("TD_NO_READABLE_FILES",
                                "None of the notice's files is a PDF or Word document the analysis can read.")

    _progress(tdr, record, "Starting the analysis")
    job = jobs.create(uploads, counts)
    directory = jobs.job_dir(job.job_id)
    if attachments:
        (directory / "attachments").mkdir(exist_ok=True)
        for name, data in attachments:
            (directory / "attachments" / safe_filename(name)).write_bytes(data)
    card = notice.get("card") or {}
    write_json_atomic(directory / SOURCE_FILE, {
        "kind": "tenderdetail", "tdr": tdr, "imported_by": username, "imported_at": utc_now(),
        "title": notice.get("title") or card.get("title"), "authority": notice.get("authority") or card.get("authority"),
        "notice": {k: notice.get(k) for k in ("tender_no", "tender_id", "city", "state", "value", "emd", "doc_fee",
                                               "publish_date", "deadline", "opening_date", "category", "source_url")},
        "files": kept, "skipped": skipped,
    })
    with _LOCK:
        record.update(state="started", job_id=job.job_id, progress="Analysis started", at=utc_now(),
                      files=len(kept), skipped=len(skipped))
        _save_record(tdr, record)
    process(job.job_id)
    return job.job_id
