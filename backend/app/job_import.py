"""Import an existing rubric.json (e.g. a benchmark output) as a viewable rubric job.

Nothing here calls a model or re-runs extraction: the rubric is stored exactly as given, a PDF report is copied (or
built with the same ReportLab report the pipeline uses), and the tender's source files - when supplied - are kept as
the job's inputs so the analysis view can show the cited pages. An imported job is marked with ``import.json`` and
cannot be resumed (there is no extraction to resume).

Command line::

    python -m backend.app.job_import BENCH_DIR [--sources SOURCES_DIR] [--label TEXT]

BENCH_DIR holds rubric.json and, optionally, rubric-report.pdf and metrics.json.
"""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Any

import pymupdf

from .rubric import jobs
from .rubric.commercial_financial import gaps_of
from .storage import utc_now, write_json_atomic

logger = logging.getLogger(__name__)
IMPORT_MARKER = "import.json"
RUBRIC_KEYS = ("tender_meta", "pq_criteria", "tq_criteria", "corrigenda_changes", "evaluation_method")


class ImportError_(ValueError):
    """The file is not a rubric this app can show."""


def check_rubric(rubric: Any) -> dict:
    if not isinstance(rubric, dict):
        raise ImportError_("rubric.json must hold a JSON object.")
    if not any(k in rubric for k in RUBRIC_KEYS):
        raise ImportError_("rubric.json has none of tender_meta, pq_criteria, tq_criteria, corrigenda_changes or "
                           "evaluation_method; it does not look like a rubric.")
    return rubric


def is_imported(job_id: str) -> bool:
    try:
        return (jobs.job_dir(job_id) / IMPORT_MARKER).is_file()
    except FileNotFoundError:
        return False


def import_info(job_id: str) -> dict | None:
    try:
        path = jobs.job_dir(job_id) / IMPORT_MARKER
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (FileNotFoundError, ValueError, OSError):
        return None


def _pages(name: str, data: bytes) -> int:
    if name.lower().endswith(".pdf"):
        try:
            with pymupdf.open(stream=data, filetype="pdf") as doc:
                return len(doc)
        except Exception:  # noqa: BLE001 - a damaged source still imports; it just is not viewable
            return 0
    return 1


def _label(name: str, rubric: dict) -> str:
    meta = rubric.get("tender_meta") if isinstance(rubric.get("tender_meta"), dict) else {}
    roles = ((rubric.get("extraction") or {}).get("file_roles") or {}) if isinstance(rubric.get("extraction"), dict) else {}
    base = {str(n) for n in meta.get("base_rfp_files") or []}
    amend = {str(n) for n in meta.get("corrigendum_files") or []} | {str(n) for n in roles}
    if name in base:
        return "rfp"
    if name in amend:
        return "amendment"
    return "unlabelled"


def import_rubric(rubric: Any, *, sources: list[tuple[str, bytes]] | None = None, report_pdf: bytes | None = None,
                  metrics: Any = None, label: str = "") -> jobs.RubricJob:
    """Store the rubric as a finished job and return its status."""
    rubric = check_rubric(rubric)
    sources = [(n, d) for n, d in sources or [] if Path(n).suffix.lower() in jobs.ALLOWED_SUFFIXES]
    uploads = [(name, data, _label(name, rubric)) for name, data in sources]
    job = jobs.create(uploads, [_pages(n, d) for n, d, _ in uploads])
    directory = jobs.job_dir(job.job_id)
    write_json_atomic(directory / "rubric.json", rubric)
    if isinstance(metrics, dict):
        write_json_atomic(directory / "metrics.json", metrics)

    validation = rubric.get("validation") if isinstance(rubric.get("validation"), dict) else {}
    extraction = rubric.get("extraction") if isinstance(rubric.get("extraction"), dict) else {}
    problem = validation.get("completeness_problem")
    complete = not problem and validation.get("status", "complete") == "complete"
    roles = extraction.get("file_roles") or {}
    for f in job.files:
        f.role = "rfp" if f.label == "rfp" else ("amendment" if f.label == "amendment" else "")
        if f.name in roles and roles[f.name] not in ("rfp",):
            f.role = "amendment"
        f.classified_by = "imported with the rubric"
    job.context_mode = extraction.get("context_mode")
    job.extraction_calls = len(extraction.get("calls") or [])
    gaps = gaps_of(rubric)
    job.issues.extend(gaps)
    staff = (rubric.get("block_status") or {}).get("staff_requirements") if isinstance(rubric.get("block_status"), dict) else None
    staff_gaps = list(dict.fromkeys(staff.get("warnings") or ["Staff requirements: not complete"])) if isinstance(staff, dict) and not staff.get("complete", True) else []
    gaps = [*gaps, *staff_gaps]  # as jobs.py: the staff gaps make the job incomplete; only the terms' gaps are also issues
    job.completeness_problem = problem or "; ".join(gaps) or None
    job.warnings_count = int((validation.get("counts") or {}).get("warnings") or len(validation.get("warnings") or []))
    job.rows_needing_review = list(validation.get("rows_needing_review") or [])
    job.status = job.stage = "complete" if complete and not gaps else "incomplete"

    report_path = directory / "rubric-report.pdf"
    if report_pdf and report_pdf.startswith(b"%PDF"):
        report_path.write_bytes(report_pdf)
    else:
        try:
            from .rubric.report import write_rubric_report  # noqa: PLC0415 - ReportLab is only needed here

            write_rubric_report(report_path, rubric, job.model_dump(mode="json"), complete)
        except Exception as error:  # noqa: BLE001 - the on-screen view still works without the PDF
            logger.warning("report for imported rubric could not be built: %s", error)
            job.issues.append("The PDF report could not be built for this imported rubric.")
    job.report_available = complete and report_path.is_file()
    write_json_atomic(directory / IMPORT_MARKER, {"imported_at": utc_now(), "label": label[:200],
                                                  "sources": [n for n, _ in sources]})
    jobs.save(job)
    return job


def import_directory(bench_dir: Path, sources_dir: Path | None = None, label: str = "") -> jobs.RubricJob:
    rubric = json.loads((bench_dir / "rubric.json").read_text(encoding="utf-8"))
    report = bench_dir / "rubric-report.pdf"
    metrics_path = bench_dir / "metrics.json"
    sources: list[tuple[str, bytes]] = []
    if sources_dir is not None:
        for p in sorted(sources_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in jobs.ALLOWED_SUFFIXES:
                sources.append((p.name, p.read_bytes()))
    metrics = json.loads(metrics_path.read_text(encoding="utf-8")) if metrics_path.is_file() else None
    return import_rubric(rubric, sources=sources, report_pdf=report.read_bytes() if report.is_file() else None,
                         metrics=metrics, label=label or bench_dir.name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import a rubric.json output as a viewable job (no model calls).")
    parser.add_argument("bench_dir", type=Path, help="directory with rubric.json (+ rubric-report.pdf, metrics.json)")
    parser.add_argument("--sources", type=Path, default=None, help="directory with the tender's source files")
    parser.add_argument("--label", default="", help="label shown in the jobs list (default: the directory name)")
    args = parser.parse_args(argv)
    try:
        job = import_directory(args.bench_dir, args.sources, args.label)
    except (OSError, ValueError) as error:
        print(f"import failed: {error}")
        return 1
    print(f"{job.job_id} {job.status} {args.label or args.bench_dir.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
