"""Read-only UI views and rubric import (no model calls anywhere)."""
from __future__ import annotations

import json
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.app import job_import, job_views, rubric_api
from backend.app.main import app
from backend.app.rubric import jobs
from rubric_helpers import make_settings

QUOTE = "The Applicant must have a minimum annual turnover of INR 20 crore"


def _rubric(**over) -> dict:
    rubric = {
        "tender_meta": {"title": "PMU for DIPRL", "authority": "DIPRL", "reference_no": "RFP-1",
                        "base_rfp_files": ["RFP.pdf"], "corrigendum_files": ["Corrigendum.pdf"],
                        "final_submission_date": "12 Aug 2026, 3:00 PM", "original_submission_date": "06 Aug 2026",
                        "estimated_value": "Rs. 59,81,70,489", "emd_amount": "INR 1,00,000/-"},
        "evaluation_method": {"type": "QCBS", "total_technical_marks": 100},
        "corrigenda_changes": [{"source_file": "Corrigendum.pdf", "clause_ref": "3.1", "before": "INR 50 crore",
                                "after": "INR 20 crore", "impact": "eligibility"}],
        "pq_criteria": [{"id": "PQ-1", "rfp_sl_no": "iii", "title": "Turnover", "requirement": QUOTE,
                         "rfp_page": "p.2", "source_quote": QUOTE, "stage": "bid", "category": "turnover"},
                        {"id": "PQ-H2", "title": "Forms", "requirement": "Submit forms", "stage": "submission"},
                        {"id": "PQ-3", "title": "Old", "requirement": "x", "stage": "bid", "status": "deleted"}],
        "tq_criteria": [{"id": "TQ-1", "rfp_sl_no": "A", "title": "AAT", "max_marks": 10.0, "slabs": []}],
        "confidence_summary": {"review_items": [{"section": "eligibility", "item": "PQ-1", "reasons": ["x"]}]},
        "validation": {"status": "complete", "completeness_problem": None, "counts": {"warnings": 2},
                       "rows_needing_review": [], "warnings": []},
        "extraction": {"context_mode": "full_text", "calls": [{"purpose": "rubric_extract"}],
                       "file_roles": {"Corrigendum.pdf": "amendment"}},
    }
    rubric.update(over)
    return rubric


def _pdf(path: Path, pages: list[str]) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        doc.new_page().insert_text((72, 100), text, fontsize=10)
    doc.save(str(path))
    doc.close()
    return path.read_bytes()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    cfg = make_settings(tmp_path)
    for module in (jobs, rubric_api, job_views):
        monkeypatch.setattr(module, "settings", cfg, raising=False)
    with TestClient(app) as c:
        yield c


def _import(client, tmp_path: Path, rubric: dict | None = None, with_sources: bool = True):
    files = [("rubric", ("rubric.json", json.dumps(rubric or _rubric()).encode(), "application/json"))]
    if with_sources:
        files.append(("sources", ("RFP.pdf", _pdf(tmp_path / "RFP.pdf", ["Cover page", QUOTE + " during FY."]),
                                  "application/pdf")))
        files.append(("sources", ("notice.html", b"<p>Extension notice</p><script>x()</script>", "text/html")))
    return client.post("/api/jobs/import", files=files)


def test_import_lists_views_and_builds_report(client, tmp_path):
    created = _import(client, tmp_path)
    assert created.status_code == 201, created.text
    job = created.json()
    assert job["status"] == "complete" and job["report_available"] and job["extraction_calls"] == 1
    assert {f["name"]: f["role"] for f in job["files"]} == {"RFP.pdf": "rfp", "notice.html": ""}
    listed = client.get("/api/jobs").json()
    assert listed[0]["job_id"] == job["job_id"] and listed[0]["imported"] is True
    assert listed[0]["title"] == "PMU for DIPRL" and listed[0]["method"] == "QCBS"
    assert listed[0]["counts"] == {"pq": 3, "tq": 1, "changes": 1, "review": 1}
    assert listed[0]["bid_stage_total"] == 1  # active bid-stage rows only
    assert (listed[0]["deadline"], listed[0]["original_deadline"]) == ("12 Aug 2026, 3:00 PM", "06 Aug 2026")
    assert (listed[0]["estimated_value"], listed[0]["emd"]) == ("Rs. 59,81,70,489", "INR 1,00,000/-")
    view = client.get(f"/api/jobs/{job['job_id']}/rubric").json()
    assert view["rubric"]["pq_criteria"][0]["id"] == "PQ-1"  # stored exactly as given
    pdf = client.get(f"/api/jobs/{job['job_id']}/report.pdf")  # built with the pipeline's own report
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert client.get(f"/api/jobs/{job['job_id']}/rubric.json").json()["tender_meta"]["title"] == "PMU for DIPRL"


def test_source_files_and_highlighted_page(client, tmp_path):
    job_id = _import(client, tmp_path).json()["job_id"]
    files = client.get(f"/api/jobs/{job_id}/files").json()
    by_name = {f["name"]: f for f in files["files"]}
    assert files["imported"] and by_name["RFP.pdf"]["pages"] == 2 and by_name["RFP.pdf"]["page_images"]
    assert by_name["notice.html"]["text"] and not by_name["notice.html"]["page_images"]
    pdf = client.get(f"/api/jobs/{job_id}/files/RFP.pdf")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["content-disposition"].startswith("inline")
    html = client.get(f"/api/jobs/{job_id}/files/notice.html")  # shown as text, never rendered as HTML
    assert html.headers["content-type"].startswith("text/plain") and html.headers["x-content-type-options"] == "nosniff"
    page = client.get(f"/api/jobs/{job_id}/files/RFP.pdf/pages/2.png", params={"q": QUOTE})
    assert page.status_code == 200 and page.content.startswith(b"\x89PNG")
    assert int(page.headers["x-highlight-hits"]) >= 1 and page.headers["x-page-count"] == "2"
    plain = client.get(f"/api/jobs/{job_id}/files/rfp.pdf/pages/1.png")  # cited names match case-insensitively
    assert plain.status_code == 200 and plain.headers["x-highlight-hits"] == "0"
    assert client.get(f"/api/jobs/{job_id}/files/RFP.pdf/pages/3.png").status_code == 404
    assert client.get(f"/api/jobs/{job_id}/files/notice.html/pages/1.png").status_code == 415


def test_only_the_jobs_own_inputs_are_served(client, tmp_path):
    job_id = _import(client, tmp_path).json()["job_id"]
    for name in ("manifest.json", "..%2Fstatus.json", "..%2F..%2Fstatus.json", "rubric.json", "missing.pdf"):
        assert client.get(f"/api/jobs/{job_id}/files/{name}").status_code == 404, name
    assert client.get("/api/jobs/not-a-uuid/files").status_code == 404
    assert client.get("/api/jobs/00000000-0000-0000-0000-000000000000/files/RFP.pdf").status_code == 404


def test_imported_job_cannot_be_resumed_and_partial_rubric_imports(client, tmp_path):
    job_id = _import(client, tmp_path).json()["job_id"]
    assert client.post(f"/api/jobs/{job_id}/resume").status_code == 409
    partial = {"tender_meta": {"title": None}, "pq_criteria": [],
               "validation": {"status": "incomplete", "completeness_problem": "no eligibility rows"}}
    created = _import(client, tmp_path, partial, with_sources=False)
    assert created.status_code == 201
    job = created.json()
    assert job["status"] == "incomplete" and not job["report_available"]
    assert client.get(f"/api/jobs/{job['job_id']}/report.pdf").status_code == 409  # same rule as extracted jobs
    assert client.get(f"/api/jobs/{job['job_id']}/files").json()["files"] == []
    assert client.get(f"/api/jobs/{job['job_id']}/metrics").status_code == 404
    summary = next(j for j in client.get("/api/jobs").json() if j["job_id"] == job["job_id"])
    assert summary["counts"] == {"pq": 0, "tq": 0, "changes": 0, "review": 0}


def test_import_rejects_files_that_are_not_rubrics(client):
    def post(body: bytes, name="rubric.json"):
        return client.post("/api/jobs/import", files=[("rubric", (name, body, "application/json"))])
    assert post(b"not json").status_code == 422
    assert post(b"[1, 2]").status_code == 422
    assert post(b'{"hello": 1}').status_code == 422
    bad_report = client.post("/api/jobs/import", files=[("rubric", ("r.json", json.dumps(_rubric()).encode(), "a/j")),
                                                        ("report", ("r.pdf", b"not a pdf", "application/pdf"))])
    assert bad_report.status_code == 415
    bad_source = client.post("/api/jobs/import", files=[("rubric", ("r.json", json.dumps(_rubric()).encode(), "a/j")),
                                                        ("sources", ("x.exe", b"MZ", "application/octet-stream"))])
    assert bad_source.status_code == 415


def test_cli_imports_a_bench_directory(client, tmp_path):
    bench = tmp_path / "bench" / "t1"
    bench.mkdir(parents=True)
    (bench / "rubric.json").write_text(json.dumps(_rubric()))
    (bench / "metrics.json").write_text(json.dumps({"total_seconds": 12.5}))
    sources = tmp_path / "sources"
    sources.mkdir()
    _pdf(sources / "RFP.pdf", ["x", QUOTE])
    (sources / "SOURCE.md").write_text("notes")  # not a tender file: skipped
    assert job_import.main([str(bench), "--sources", str(sources)]) == 0
    job = client.get("/api/jobs").json()[0]
    assert job["label"] == "t1" and [f["name"] for f in job["files"]] == ["RFP.pdf"]
    assert client.get(f"/api/jobs/{job['job_id']}/metrics").json() == {"total_seconds": 12.5}
    assert job_import.main([str(tmp_path / "missing")]) == 1


def test_needles_split_long_quotes_by_line_and_words():
    assert job_views.needles("tiny\nCover page\nThe Applicant shall be a Company") == ["Cover page", "The Applicant shall be a Company"]
    long = " ".join(f"w{i}" for i in range(20))
    assert job_views.needles(long) == [" ".join(f"w{i}" for i in range(0, 8)), " ".join(f"w{i}" for i in range(8, 16)),
                                       " ".join(f"w{i}" for i in range(16, 20))]
    assert job_views.needles("") == []
