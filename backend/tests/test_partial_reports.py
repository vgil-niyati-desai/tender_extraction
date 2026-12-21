import pytest
from dataclasses import replace
from types import SimpleNamespace

import pymupdf
from fastapi.testclient import TestClient

from backend.app import storage
from backend.app.main import app
from backend.app.pipeline import _publish_partial_reports



@pytest.fixture(autouse=True)
def _legacy_flow_enabled():
    """These tests cover the legacy requirements/qualification flow, which is opt-in (TENDER_LEGACY_REPORTS)."""
    from backend.app import api as legacy_api
    from backend.app.main import app as legacy_app

    legacy_app.dependency_overrides[legacy_api._legacy_enabled] = lambda: None
    yield
    legacy_app.dependency_overrides.pop(legacy_api._legacy_enabled, None)

def test_partial_download_preserves_analysis_and_marks_gaps(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "settings", replace(storage.settings, job_root=tmp_path))
    status, directory = storage.create_job("tender.pdf", 3)
    status.status = "processing"
    status.pages[0].primary_analyzed = True
    status.pages[0].primary_read_state = "readable"
    status.pages[1].state = "unreadable"
    status.pages[1].issue_messages = ["Unreadable table"]
    record = {
        "id": "RP0001", "title": "Provide accounts", "obligation": "Submit audited accounts",
        "source_spans": [{"page_number": 1, "quote": "Submit audited accounts", "source_kind": "text"}],
        "validation_issues": [],
    }
    chunk = {
        "report_type": "requirements", "chunk_id": "requirements-0001",
        "pages_covered": [1], "executive_summary": "Bidders must submit audited accounts.",
        "sections": [{"section_id": "s1", "heading": "Financial documents",
                      "narrative": "Audited accounts are required.", "pages_covered": [1],
                      "finding_ids": ["RP0001"]}],
        "record_ids_accounted_for": ["RP0001"],
    }
    prepared = {"requirements": [chunk], "qualification": []}
    _publish_partial_reports(directory, status, prepared, [record], [], [])
    assert status.partial_reports == ["requirements"]
    with TestClient(app) as client:
        response = client.get(f"/api/legacy/jobs/{status.job_id}/reports/requirements")
        assert response.status_code == 200
        assert "partial-" in response.headers["content-disposition"]
        assert client.get(f"/api/legacy/jobs/{status.job_id}/reports/qualification").status_code == 409
    with pymupdf.open(stream=response.content, filetype="pdf") as pdf:
        text = "\n".join(page.get_text() for page in pdf)
    assert "PARTIAL" in text
    assert "Audited accounts" in text
    assert "Page 1" in text
    assert "Unreadable table" in text
    assert "independent review pending" in text.lower()
    assert "Pages without validated report content" in text

    review = SimpleNamespace(report_type="requirements", chunk_id="requirements-0001",
                             page_number=1, verdict="supported")
    _publish_partial_reports(directory, status, prepared, [record], [], [], [review],
                             [{"primary_record_id": "RP0001", "page_number": 1,
                               "verdict": "supported", "validation_issues": []}])
    with pymupdf.open(directory / "partial" / "requirements-report.pdf") as pdf:
        text = "\n".join(page.get_text() for page in pdf)
    assert "Independently supported" in text


def test_invalid_findings_are_not_published(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "settings", replace(storage.settings, job_root=tmp_path))
    status, directory = storage.create_job("tender.pdf", 1)
    status.pages[0].primary_analyzed = True
    status.pages[0].primary_read_state = "readable"
    _publish_partial_reports(
        directory, status,
        {"requirements": [{"chunk_id": "c1", "pages_covered": [1],
                           "record_ids_accounted_for": ["R1"]}]},
        [{"id": "R1", "validation_issues": ["Source mismatch"], "source_spans": []}], [], [],
    )
    assert not status.reports_available
    assert not (directory / "partial" / "requirements-report.pdf").exists()
