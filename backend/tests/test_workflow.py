from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from backend.app import api, pipeline, storage
from backend.app import llmthing
from backend.app.llmthing import LLMThingClient, LLMThingError
from backend.app.main import app
from backend.app.models import JobStatus, PageStatus
from backend.app.pdf_input import PDFInputError, inspect_pdf
from backend.app.reports import (
    ReportGenerationError,
    write_both_reports,
)
from backend.app.settings import PRIMARY_MODEL, REVIEWER_MODEL
from backend.app.validation import compare_independent_results, validate_item



@pytest.fixture(autouse=True)
def _legacy_flow_enabled():
    """These tests cover the legacy requirements/qualification flow, which is opt-in (TENDER_LEGACY_REPORTS)."""
    from backend.app import api as legacy_api
    from backend.app.main import app as legacy_app

    legacy_app.dependency_overrides[legacy_api._legacy_enabled] = lambda: None
    yield
    legacy_app.dependency_overrides.pop(legacy_api._legacy_enabled, None)

def test_interrupted_job_can_resume_without_new_upload(tmp_path, monkeypatch):
    from backend.app import main

    config = replace(storage.settings, job_root=tmp_path)
    monkeypatch.setattr(storage, "settings", config)
    monkeypatch.setattr(main, "settings", config)
    status, directory = storage.create_job("tender.pdf", 1)
    storage.persist_upload(status.job_id, make_pdf(["Submit a signed declaration."]))
    status.status = "processing"
    storage.save_status(status)
    scheduled = []

    async def mock_process(job_id):
        scheduled.append(job_id)

    monkeypatch.setattr(api, "process_job", mock_process)
    with TestClient(app) as client:
        interrupted = client.get(f"/api/legacy/jobs/{status.job_id}").json()
        assert interrupted["error_code"] == "PROCESS_RESTARTED"
        response = client.post(f"/api/legacy/jobs/{status.job_id}/resume")
        assert response.status_code == 202
        assert response.json()["status"] == "queued"
        assert client.post(f"/api/legacy/jobs/{status.job_id}/resume").status_code == 409
    assert scheduled == [status.job_id]
    history = list((directory / "resume-history").glob("*.json"))
    assert len(history) == 1
    assert storage.read_json(history[0])["previous_status"]["error_code"] == "PROCESS_RESTARTED"


def make_pdf(texts: list[str], encrypted: bool = False) -> bytes:
    document = pymupdf.open()
    for text in texts:
        page = document.new_page()
        page.insert_text((72, 72), text)
    if encrypted:
        data = document.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            owner_pw="test-owner",
            user_pw="test-user",
        )
    else:
        data = document.tobytes()
    document.close()
    return data


def test_pdf_inventory_and_validation():
    pdf = make_pdf(["Tender page one", "Tender page two"])
    document, page_count = inspect_pdf(pdf, max_pages=10)
    try:
        assert page_count == 2
        assert document.page_count == 2
    finally:
        document.close()

    with pytest.raises(PDFInputError) as invalid:
        inspect_pdf(b"not a PDF", max_pages=10)
    assert invalid.value.code == "INVALID_PDF"

    with pytest.raises(PDFInputError) as encrypted:
        inspect_pdf(make_pdf(["Confidential"], encrypted=True), max_pages=10)
    assert encrypted.value.code == "ENCRYPTED_PDF"

    with pytest.raises(PDFInputError) as over_limit:
        inspect_pdf(pdf, max_pages=1)
    assert over_limit.value.code == "PAGE_LIMIT_EXCEEDED"


def test_source_quote_threshold_and_clause_validation():
    pages = {
        1: {
            "text_layer": "3.2 Bidders must complete two projects worth INR 50 lakh.",
            "transcription": "",
            "tables": [],
            "forms_and_annexures": [],
            "clauses": [],
        }
    }
    item = {
        "source_spans": [
            {
                "page_number": 1,
                "clause_reference": "3.2",
                "quote": "Bidders must complete two projects worth INR 50 lakh.",
            }
        ],
        "threshold": "INR 50 lakh",
        "threshold_unit": None,
        "deadline": None,
    }
    assert validate_item(item, pages) == []

    item["threshold"] = "INR 75 lakh"
    issues = validate_item(item, pages)
    assert any("threshold" in issue.casefold() for issue in issues)


def test_llmthing_request_uses_schema_and_reports_auth_failure():
    captured: dict[str, object] = {}

    def reject_request(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["authorization"] = request.headers.get("authorization")
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            401,
            json={"error": {"code": "invalid_api_key", "message": "Test-only rejection."}},
        )

    class ExampleResponse(BaseModel):
        value: str

    config = replace(
        llmthing.settings,
        llm_base_url="https://llmthing.test/v1",
        llm_api_key="test-only-not-a-real-key",
        llm_model="test-model",
    )

    async def exercise_request():
        client = LLMThingClient(config, transport=httpx.MockTransport(reject_request))
        try:
            with pytest.raises(LLMThingError) as failure:
                await client.chat_json(
                    "test_schema",
                    ExampleResponse,
                    [{"role": "user", "content": "test prompt"}],
                    max_tokens=50,
                )
            assert failure.value.code == "invalid_api_key"
        finally:
            await client.close()

    asyncio.run(exercise_request())
    assert captured["path"] == "/v1/chat/completions"
    assert captured["authorization"] == "Bearer test-only-not-a-real-key"
    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["model"] == "test-model"
    assert payload["think"] is True
    assert payload["response_format"]["type"] == "json_schema"
    assert payload["response_format"]["json_schema"]["name"] == "test_schema"


def test_independent_comparison_preserves_separate_obligations():
    primary = [
        {
            "id": "RP0001",
            "category": "experience",
            "obligation": "Complete two similar projects.",
            "source_spans": [{"page_number": 4, "quote": "Complete two similar projects."}],
        },
        {
            "id": "RP0002",
            "category": "document",
            "obligation": "Submit completion certificates.",
            "source_spans": [{"page_number": 4, "quote": "Complete two similar projects."}],
        },
    ]
    independent = [
        {
            "id": "RA0001",
            "category": "experience",
            "obligation": "Complete two similar projects.",
            "source_spans": [{"page_number": 4, "quote": "Complete two similar projects."}],
        }
    ]
    additions, issues = compare_independent_results(primary, independent, "requirement")
    assert additions == []
    assert primary[0]["independently_confirmed"] is True
    assert primary[1]["independent_review_status"] == "not_matched"
    assert issues


def test_reports_render_incomplete_status_and_traceable_evidence(tmp_path: Path):
    status = JobStatus(
        job_id="7ea1d48a-f2c8-4fc6-96b8-3d990f7d8f20",
        status="incomplete",
        stage="incomplete",
        original_filename="tender.pdf",
        created_at="2026-12-18T00:00:00+00:00",
        updated_at="2026-12-18T00:00:00+00:00",
        page_count=1,
        pages=[
            PageStatus(
                page_number=1,
                state="partially_readable",
                issue_count=1,
                issue_messages=["A table footer could not be read."],
            )
        ],
        issues=["Page 1: a table footer could not be read."],
    )
    requirement = {
        "id": "RP0001",
        "title": "Project experience",
        "obligation": "Complete two similar projects.",
        "category": "experience",
        "mandatory_status": "mandatory",
        "threshold": "two similar projects",
        "source_spans": [
            {
                "page_number": 1,
                "clause_reference": "3.2",
                "quote": "The bidder must complete two similar projects for ₹50 lakh.",
                "source_kind": "text",
            }
        ],
        "validation_issues": [],
        "independently_confirmed": True,
    }
    paths = write_both_reports(
        tmp_path,
        {"title": "Tender for works", "reference_number": "RFP-42"},
        status.model_dump(mode="json"),
        [requirement],
        [],
        [],
        status.issues,
        {
            "requirements": [
                {
                    "report_type": "requirements",
                    "chunk_id": "requirements-0001",
                    "pages_covered": [1],
                    "executive_summary": "The tender imposes project-experience requirements.",
                    "sections": [
                        {
                            "section_id": "experience",
                            "heading": "Experience",
                            "narrative": "Bidders must complete two similar projects.",
                            "pages_covered": [1],
                            "finding_ids": ["RP0001"],
                        }
                    ],
                    "record_ids_accounted_for": ["RP0001"],
                    "unresolved_questions": [],
                }
            ],
            "qualification": [
                {
                    "report_type": "qualification",
                    "chunk_id": "qualification-0001",
                    "pages_covered": [1],
                    "executive_summary": "No qualification criteria were identified in this incomplete mock.",
                    "sections": [
                        {
                            "section_id": "qualification",
                            "heading": "Qualification criteria",
                            "narrative": "The source page yielded no criteria in this test fixture.",
                            "pages_covered": [1],
                            "finding_ids": [],
                        }
                    ],
                    "record_ids_accounted_for": [],
                    "unresolved_questions": [],
                }
            ],
        },
    )
    for key in ("requirements", "qualification"):
        pdf_path = tmp_path / paths[key]
        assert pdf_path.read_bytes().startswith(b"%PDF-")
        rendered = pymupdf.open(pdf_path)
        try:
            text = "\n".join(page.get_text() for page in rendered)
        finally:
            rendered.close()
        assert "INCOMPLETE" in text
        assert "Page 1" in text
        assert "RFP-42" in text
        if key == "requirements":
            assert "₹50 lakh" in text
            assert "Bidders must complete two similar projects." in text


def test_upload_enforces_configured_file_size(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        api,
        "settings",
        replace(api.settings, max_upload_bytes=100),
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/legacy/jobs",
            files={"file": ("sample.pdf", make_pdf(["A tender page."]), "application/pdf")},
        )
    assert response.status_code == 413


def test_model_catalogue_endpoint_returns_capabilities_from_mocked_client(
    monkeypatch: pytest.MonkeyPatch,
):
    class CatalogueClient:
        async def models(self):
            return [
                {
                    "id": "vision-model",
                    "llmthing": {
                        "status": "ready",
                        "capabilities": ["completion", "vision"],
                        "context_length": 32768,
                    },
                }
            ]

        async def close(self):
            return None

    monkeypatch.setattr(api, "LLMThingClient", CatalogueClient)
    with TestClient(app) as client:
        response = client.get("/api/legacy/models")

    assert response.status_code == 200
    assert response.json()["models"] == [
        {
            "id": "vision-model",
            "aliases": [],
            "status": "ready",
            "capabilities": ["completion", "vision"],
            "context_length": 32768,
            "vision": True,
            "completion": True,
        }
    ]


def test_upload_rejects_unselected_model_pair():
    with TestClient(app) as client:
        response = client.post(
            "/api/legacy/jobs",
            files={"file": ("sample.pdf", make_pdf(["Tender page."]), "application/pdf")},
            data={"primary_model": "other-model", "reviewer_model": REVIEWER_MODEL},
        )
    assert response.status_code == 422
    assert PRIMARY_MODEL in response.json()["detail"]


def test_report_download_requires_ready_job_and_serves_pdf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    test_settings = replace(storage.settings, job_root=tmp_path)
    monkeypatch.setattr(storage, "settings", test_settings)
    status, directory = storage.create_job("sample.pdf", 1)
    assert {
        run.role: run.model_id for run in status.model_runs
    } == {
        "primary_reader": PRIMARY_MODEL,
        "independent_reviewer": REVIEWER_MODEL,
    }
    requirement = {
        "id": "RP0001",
        "title": "Submit signed forms",
        "obligation": "Submit the signed declaration.",
        "category": "document",
        "mandatory_status": "mandatory",
        "source_spans": [
            {
                "page_number": 1,
                "clause_reference": "4.1",
                "quote": "The bidder must submit the signed declaration.",
                "source_kind": "text",
            }
        ],
    }
    qualification = {
        "id": "QP0001",
        "criterion": "Meet minimum turnover",
        "category": "financial",
        "mandatory_status": "mandatory",
        "threshold": "INR 50 lakh",
        "source_spans": [
            {
                "page_number": 1,
                "clause_reference": "5.2",
                "quote": "Average turnover must be at least INR 50 lakh.",
                "source_kind": "table",
                "locator": "Eligibility table, row 2",
            }
        ],
    }
    prepared = {
        "requirements": [
            {
                "report_type": "requirements",
                "chunk_id": "requirements-0001",
                "pages_covered": [1],
                "executive_summary": "The tender requires a signed declaration.",
                "sections": [
                    {
                        "section_id": "submission",
                        "heading": "Submission obligations",
                        "narrative": "The bidder must submit the signed declaration.",
                        "pages_covered": [1],
                        "finding_ids": ["RP0001"],
                    }
                ],
                "record_ids_accounted_for": ["RP0001"],
            }
        ],
        "qualification": [
            {
                "report_type": "qualification",
                "chunk_id": "qualification-0001",
                "pages_covered": [1],
                "executive_summary": "The tender sets a minimum turnover threshold.",
                "sections": [
                    {
                        "section_id": "financial",
                        "heading": "Financial eligibility",
                        "narrative": "Bidders must meet the specified turnover threshold.",
                        "pages_covered": [1],
                        "finding_ids": ["QP0001"],
                    }
                ],
                "record_ids_accounted_for": ["QP0001"],
            }
        ],
    }
    status.status = "complete"
    write_both_reports(
        directory,
        {"title": "Public works tender", "reference_number": "RFP-42"},
        status.model_dump(mode="json"),
        [requirement],
        [qualification],
        [],
        [],
        prepared,
    )
    status.reports_available = True
    storage.save_status(status)

    with TestClient(app) as client:
        requirements_response = client.get(
            f"/api/legacy/jobs/{status.job_id}/reports/requirements"
        )
        qualification_response = client.get(
            f"/api/legacy/jobs/{status.job_id}/reports/qualification"
        )
    for response, filename, expected_text, excluded_text, locator_text in (
        (
            requirements_response,
            "requirements-report.pdf",
            "Submit the signed declaration",
            "minimum turnover threshold",
            "Clause/section 4.1",
        ),
        (
            qualification_response,
            "qualification-report.pdf",
            "INR 50 lakh",
            "Submission obligations",
            "Eligibility table, row 2",
        ),
    ):
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/pdf"
        assert filename in response.headers["content-disposition"]
        pdf = pymupdf.open(stream=response.content, filetype="pdf")
        try:
            text = "\n".join(page.get_text() for page in pdf)
        finally:
            pdf.close()
        assert expected_text in text
        assert excluded_text not in text
        assert locator_text in text
        assert "PDF page 1" in text
        assert "<br/>" not in text
        assert "<i>" not in text


@pytest.mark.parametrize("job_status", ["incomplete", "failed"])
def test_incomplete_or_failed_jobs_cannot_download_reports(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    job_status: str,
):
    monkeypatch.setattr(
        storage,
        "settings",
        replace(storage.settings, job_root=tmp_path),
    )
    status, directory = storage.create_job("sample.pdf", 1)
    status.status = job_status
    status.reports_available = True
    (directory / "requirements-report.pdf").write_bytes(b"%PDF-private-test")
    storage.save_status(status)

    with TestClient(app) as client:
        response = client.get(
            f"/api/legacy/jobs/{status.job_id}/reports/requirements"
        )

    assert response.status_code == 409
    assert "validated report content" in response.json()["detail"]


def test_complete_job_with_missing_pdf_returns_clear_not_found(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        storage,
        "settings",
        replace(storage.settings, job_root=tmp_path),
    )
    status, _ = storage.create_job("sample.pdf", 1)
    status.status = "complete"
    status.reports_available = True
    storage.save_status(status)

    with TestClient(app) as client:
        response = client.get(
            f"/api/legacy/jobs/{status.job_id}/reports/qualification"
        )

    assert response.status_code == 404
    assert response.json()["detail"] == "Report file is missing."


def test_report_generation_rejects_missing_or_inconsistent_model_content(
    tmp_path: Path,
):
    status = {
        "status": "complete",
        "original_filename": "tender.pdf",
        "page_count": 1,
        "pages": [],
    }
    with pytest.raises(ReportGenerationError, match="content is missing"):
        write_both_reports(
            tmp_path,
            {},
            status,
            [],
            [],
            [],
            [],
            {"requirements": [], "qualification": []},
        )

    invalid_chunk = {
        "report_type": "requirements",
        "chunk_id": "requirements-0001",
        "pages_covered": [1],
        "executive_summary": "Summary.",
        "sections": [
            {
                "section_id": "submission",
                "heading": "Submission",
                "narrative": "Submit the form.",
                "pages_covered": [1],
                "finding_ids": ["missing-id"],
            }
        ],
        "record_ids_accounted_for": ["missing-id"],
    }
    with pytest.raises(ReportGenerationError, match="missing reconciled findings"):
        write_both_reports(
            tmp_path,
            {},
            status,
            [],
            [],
            [],
            [],
            {"requirements": [invalid_chunk], "qualification": [invalid_chunk]},
        )


def test_unsupported_reconciled_finding_is_visibly_unresolved(tmp_path: Path):
    requirement = {
        "id": "RP-UNRESOLVED",
        "title": "Provide the disputed certificate",
        "obligation": "Provide the disputed certificate.",
        "category": "certification",
        "mandatory_status": "unclear",
        "reviewer_verdict": "unsupported",
        "reviewer_explanation": "The cited clause is informational, not a bidder obligation.",
        "source_spans": [
            {
                "page_number": 9,
                "clause_reference": "6.1",
                "quote": "The bidder should provide the certificate.",
                "source_kind": "text",
            }
        ],
    }
    status = {
        "status": "incomplete",
        "original_filename": "tender.pdf",
        "page_count": 2,
        "pages": [],
    }
    prepared = {
        "requirements": [
            {
                "report_type": "requirements",
                "chunk_id": "requirements-0001",
                "pages_covered": [1, 2],
                "executive_summary": "One disputed bidder obligation requires further review.",
                "sections": [
                    {
                        "section_id": "disputed",
                        "heading": "Disputed requirement",
                        "narrative": "The reviewer disputes whether the clause imposes an obligation.",
                        "pages_covered": [2],
                        "finding_ids": ["RP-UNRESOLVED"],
                    }
                ],
                "record_ids_accounted_for": ["RP-UNRESOLVED"],
            }
        ],
        "qualification": [
            {
                "report_type": "qualification",
                "chunk_id": "qualification-0001",
                "pages_covered": [1, 2],
                "executive_summary": "No qualification findings in this fixture.",
                "sections": [
                    {
                        "section_id": "criteria",
                        "heading": "Qualification criteria",
                        "narrative": "No criteria are supplied for this fixture.",
                        "pages_covered": [1, 2],
                        "finding_ids": [],
                    }
                ],
                "record_ids_accounted_for": [],
            }
        ],
    }

    paths = write_both_reports(
        tmp_path,
        {},
        status,
        [requirement],
        [],
        [],
        ["Reviewer marked the requirement unsupported; resolution is required."],
        prepared,
    )
    pdf = pymupdf.open(tmp_path / paths["requirements"])
    try:
        text = "\n".join(page.get_text() for page in pdf)
    finally:
        pdf.close()

    assert "Unresolved finding 1" in text
    assert "unsupported" in text
    assert "informational, not a bidder obligation" in " ".join(text.split())
    assert "Reviewer marked the requirement unsupported" in text
    assert "outside the original tender page inventory" in " ".join(text.split())


def test_long_model_content_and_source_quotes_are_not_clipped(
    tmp_path: Path,
):
    long_start = "BEGIN-LONG-SPECIFICATION"
    long_end = "END-LONG-SPECIFICATION"
    long_text = long_start + (" detailed tender condition" * 1800) + long_end
    requirement = {
        "id": "RP-LONG",
        "title": "Detailed technical specification",
        "obligation": long_text,
        "category": "technical",
        "mandatory_status": "mandatory",
        "source_spans": [
            {
                "page_number": 1,
                "clause_reference": "7.4",
                "quote": long_text,
                "source_kind": "table",
                "locator": "Schedule A, technical specifications",
            },
            *[
                {
                    "page_number": 1,
                    "clause_reference": "7.4",
                    "quote": f"Additional source quotation {index}.",
                    "source_kind": "table",
                    "locator": f"Schedule A, table row {index}",
                }
                for index in range(1, 50)
            ],
        ],
    }
    status = {
        "status": "complete",
        "original_filename": "long-tender.pdf",
        "page_count": 1,
        "pages": [],
    }
    prepared = {
        "requirements": [
            {
                "report_type": "requirements",
                "chunk_id": "requirements-0001",
                "pages_covered": [1],
                "executive_summary": "A detailed technical specification applies.",
                "sections": [
                    {
                        "section_id": "technical",
                        "heading": "Technical requirements",
                        "narrative": long_text,
                        "pages_covered": [1],
                        "finding_ids": ["RP-LONG"],
                    },
                    {
                        "section_id": "schedule",
                        "heading": "Schedule conditions",
                        "narrative": "The tender schedule is part of the source analysis.",
                        "pages_covered": [1],
                        "finding_ids": [],
                    },
                    {
                        "section_id": "submission",
                        "heading": "Submission information",
                        "narrative": "Submission clauses remain linked to their source.",
                        "pages_covered": [1],
                        "finding_ids": [],
                    }
                ],
                "record_ids_accounted_for": ["RP-LONG"],
            }
        ],
        "qualification": [
            {
                "report_type": "qualification",
                "chunk_id": "qualification-0001",
                "pages_covered": [1],
                "executive_summary": "No qualification findings in this fixture.",
                "sections": [
                    {
                        "section_id": "qualification",
                        "heading": "Qualification findings",
                        "narrative": "This fixture has no qualification criteria.",
                        "pages_covered": [1],
                        "finding_ids": [],
                    }
                ],
                "record_ids_accounted_for": [],
            }
        ],
    }

    paths = write_both_reports(
        tmp_path,
        {},
        status,
        [requirement],
        [],
        [],
        [],
        prepared,
    )

    pdf = pymupdf.open(tmp_path / paths["requirements"])
    try:
        page_texts = [page.get_text() for page in pdf]
        text = "\n".join(page_texts)
        assert pdf.page_count >= 3
    finally:
        pdf.close()
    assert long_start in text
    assert long_end in text
    assert "Schedule A, technical specifications" in " ".join(text.split())
    assert "Contents" in text
    assert "Schedule conditions" in text
    assert sum("Finding detail" in page_text for page_text in page_texts) > 1
    assert "<br/>" not in text
    assert "<i>" not in text


def test_upload_creates_inventory_and_fails_explicitly_without_app_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    test_settings = replace(storage.settings, job_root=tmp_path)
    monkeypatch.setattr(storage, "settings", test_settings)
    monkeypatch.setattr(api, "settings", test_settings)

    class NoCredentialClient:
        def __init__(self, model_name=None, **kwargs):
            raise LLMThingError(
                "LLMTHING_NOT_CONFIGURED",
                "Configure an LLMThing credential before processing a tender.",
            )

    monkeypatch.setattr(pipeline, "LLMThingClient", NoCredentialClient)

    with TestClient(app) as client:
        response = client.post(
            "/api/legacy/jobs",
            files={"file": ("sample.pdf", make_pdf(["Bidder must submit a certificate."]), "application/pdf")},
            data={
                "primary_model": PRIMARY_MODEL,
                "reviewer_model": REVIEWER_MODEL,
            },
        )
        assert response.status_code == 202
        created = response.json()
        status = client.get(f"/api/legacy/jobs/{created['job_id']}").json()
        assert status["page_count"] == 1
        assert status["status"] == "failed"
        assert status["error_code"] == "LLMTHING_NOT_CONFIGURED"
        assert status["reports_available"] is False


def test_upload_rejects_non_pdf_extension():
    with TestClient(app) as client:
        response = client.post(
            "/api/legacy/jobs",
            files={"file": ("tender.txt", b"not a PDF", "text/plain")},
        )
    assert response.status_code == 415

def test_interpretation_paraphrase_supported_by_quote_but_quote_must_be_verbatim():
    page_text = (
        "Item: Managed access switch. "
        "The 3 qualifying contracts must each meet the INR 20,00,000 minimum. "
        "Critical incidents must be acknowledged within 2 hours and a workaround or "
        "restoration plan must be provided within 8 hours. "
        "Bid submission deadline: 12 January 2027, 15:00 IST."
    )
    pages = {1: {"text_layer": page_text, "text_layer_present": True}}
    quote = (
        "The 3 qualifying contracts must each meet the INR 20,00,000 minimum. "
        "Critical incidents must be acknowledged within 2 hours and a workaround or "
        "restoration plan must be provided within 8 hours. "
        "Bid submission deadline: 12 January 2027, 15:00 IST."
    )
    item = {
        "clause_reference": "Item: Managed access switch",
        "threshold": "INR 20,00,000 per contract",
        "threshold_unit": "2 hours (acknowledgment); 8 hours (workaround/restoration plan)",
        "deadline": "12 January 2027, 15:00 IST",
        "source_spans": [
            {"page_number": 1, "clause_reference": "Item: Managed access switch",
             "quote": quote, "source_kind": "text"}
        ],
    }
    assert validate_item(item, pages) == []

    wrong_number = {**item, "threshold": "INR 25,00,000 per contract"}
    issues = validate_item(wrong_number, pages)
    assert any("threshold" in issue.casefold() for issue in issues)

    paraphrase = {**item, "threshold": None, "threshold_unit": None, "deadline": None,
                  "source_spans": [{**item["source_spans"][0],
                      "quote": "The contracts each require at least INR 20,00,000."}]}
    issues = validate_item(paraphrase, pages)
    assert any("quotation could not be matched" in issue for issue in issues)

    unsupported_deadline = {**item, "threshold": None, "threshold_unit": None,
                            "source_spans": [{**item["source_spans"][0],
                                "quote": "Bids must be submitted electronically."}]}
    issues = validate_item(unsupported_deadline, pages)
    assert any("deadline" in issue.casefold() for issue in issues)


def test_placeholder_clause_reference_and_unit_synonyms_are_handled():
    quote = (
        "For delay attributable to the bidder, liquidated damages will be charged at "
        "0.5% of the value of the delayed portion for each completed week of delay, "
        "subject to a maximum of 10% of the total contract price."
    )
    pages = {3: {"text_layer": quote, "text_layer_present": True}}
    item = {
        "threshold_unit": "0.5% of the value of the delayed portion per completed week; "
                          "max 10% of total contract price",
        "source_spans": [{
            "page_number": 3, "clause_reference": "N/A", "quote": quote,
            "source_kind": "text",
        }],
    }
    assert validate_item(item, pages) == []

    percentage_unit = {
        "threshold": "subject to a maximum of 10% of the total contract price",
        "threshold_unit": "percentage of total contract price",
        "source_spans": item["source_spans"],
    }
    assert validate_item(percentage_unit, pages) == []

    unsupported_unit = {**percentage_unit, "threshold_unit": "interest rate of 12 percent per annum"}
    issues = validate_item(unsupported_unit, pages)
    assert any("threshold unit" in issue.casefold() for issue in issues)

    bad_reference = {**item, "source_spans": [{**item["source_spans"][0], "clause_reference": "Q99"}]}
    issues = validate_item(bad_reference, pages)
    assert any("clause reference" in issue.casefold() for issue in issues)
