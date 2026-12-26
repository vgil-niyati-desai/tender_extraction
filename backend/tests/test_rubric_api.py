"""Default flow through the API and the CLI, with a mocked LLMThing (no live calls)."""
from __future__ import annotations

import json
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.app import rubric_api, rubric_cli
from backend.app.main import app
from backend.app.rubric import jobs, pipeline
from rubric_helpers import (TEST_KEY, Recorder, amendment_paths, bihar_like_pdf, completion, make_settings, replay,
                            scanned_pdf)


RUN1_ANSWER = json.loads(json.loads(replay("1-gemma-nothink").content)["choices"][0]["message"]["content"])
# run 1 put the start date (07.10.2026) in original_submission_date; the always-on details retry gets this answer
DETAILS_FIXED = {"tender_meta": dict(RUN1_ANSWER["tender_meta"], original_submission_date="28.10.2026"),
                 "evaluation_method": RUN1_ANSWER["evaluation_method"],
                 "corrigenda_changes": RUN1_ANSWER["corrigenda_changes"]}


@pytest.fixture()
def env(tmp_path: Path, monkeypatch):
    cfg = make_settings(tmp_path)
    for module in (jobs, rubric_api, pipeline, rubric_cli):
        monkeypatch.setattr(module, "settings", cfg, raising=False)
    return cfg


def _use(monkeypatch, recorder: Recorder, cfg):
    monkeypatch.setattr(jobs, "make_gateway", lambda on_call: recorder.gateway(cfg, on_call=on_call))


def _upload(client, tmp_path: Path, rfp: Path | None = None, extra=None):
    rfp = rfp or bihar_like_pdf(tmp_path / "Bihar-ITES-RFP.pdf")
    files = [("rfp_files", (rfp.name, rfp.read_bytes(), "application/pdf"))]
    files += [("amendment_files", (p.name, p.read_bytes(), "text/plain")) for p in amendment_paths()]
    files += extra or []
    return client.post("/api/jobs", files=files)


def test_full_job_produces_validated_rubric_report_and_telemetry(env, tmp_path, monkeypatch):
    rec = Recorder([replay("3-gemma-think-repeat"), replay("1-gemma-nothink"), completion(json.dumps(DETAILS_FIXED))])
    _use(monkeypatch, rec, env)
    with TestClient(app) as client:
        created = _upload(client, tmp_path)
        assert created.status_code == 202, created.text
        job_id = created.json()["job_id"]
        job = client.get(f"/api/jobs/{job_id}").json()
        assert job["status"] == "complete", job
        # loop -> thinking-off answer; no gap retry (C6)
        assert job["extraction_calls"] == 2 and job["ocr_calls"] == 0  # all pages typed: no image reads
        assert job["tokens"]["total_tokens"] == 27002 + 11773
        roles = {f["name"]: f["role"] for f in job["files"]}
        assert roles["Bihar-ITES-RFP.pdf"] == "rfp" and sum(r == "amendment" for r in roles.values()) == 2
        view = client.get(f"/api/jobs/{job_id}/rubric").json()["rubric"]
        assert view["validation"]["status"] == "complete"
        assert [c["outcome"] for c in view["extraction"]["calls"]] == ["reasoning_loop", "ok"]
        assert "details" in view["validation"]["gaps"]  # run 1's start-date-as-deadline is flagged, not re-asked
        assert view["evaluation_method"]["technical_weight"] is None
        pdf = client.get(f"/api/jobs/{job_id}/report.pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
        with pymupdf.open(stream=pdf.content, filetype="pdf") as doc:
            text = "\n".join(p.get_text() for p in doc)
        for heading in ("Eligibility (pre-qualification) criteria", "Technical score sheet", "Amendments: before and after",
                        "Ambiguities", "Validation warnings"):
            assert heading in text
        assert "seventy (75)" in text
        assert client.get(f"/api/jobs/{job_id}/rubric.json").status_code == 200
    directory = jobs.job_dir(job_id)
    telemetry = json.loads((directory / "telemetry.json").read_text())
    assert [c["finish_reason"] for c in telemetry["calls"]] == ["length", "stop"]
    assert [c["usage"]["completion_tokens"] for c in telemetry["calls"]] == [20000, 4769]
    # the key is held in memory only: no job file contains it
    for path in directory.rglob("*"):
        if path.is_file():
            assert TEST_KEY.encode() not in path.read_bytes(), path.name


def test_incomplete_rubric_is_marked_and_downloads_are_blocked(env, tmp_path, monkeypatch):
    content = json.loads(replay("1-gemma-nothink").content)["choices"][0]["message"]["content"]
    short = json.loads(content)
    short["tq_criteria"] = short["tq_criteria"][:3]  # 45 of 100 marks
    rec = Recorder([completion(json.dumps(short))] * 3)
    _use(monkeypatch, rec, env)
    with TestClient(app) as client:
        job_id = _upload(client, tmp_path).json()["job_id"]
        job = client.get(f"/api/jobs/{job_id}").json()
        assert job["status"] == "incomplete" and job["report_available"] is False
        assert job["completeness_problem"] == "technical rows add up to 45 but the tender's total is 100"
        assert len(rec.requests) == 1  # C6: the gap is flagged, not re-asked
        assert client.get(f"/api/jobs/{job_id}/report.pdf").status_code == 409
        assert client.get(f"/api/jobs/{job_id}/rubric.json").status_code == 409
        view = client.get(f"/api/jobs/{job_id}/rubric").json()["rubric"]
        assert view["tender_meta"]["extraction_warning"] == job["completeness_problem"]
    with pymupdf.open(jobs.job_dir(job_id) / "rubric-report.pdf") as doc:
        assert "INCOMPLETE" in doc[0].get_text()


def test_unreadable_tables_fail_the_job_with_a_clear_error(env, tmp_path, monkeypatch):
    rec = Recorder([completion(json.dumps({"tender_meta": {"title": "x"}, "pq_criteria": []}))] * 2)
    _use(monkeypatch, rec, env)
    with TestClient(app) as client:
        job_id = _upload(client, tmp_path).json()["job_id"]
        job = client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "failed" and job["error_code"] == "RUBRIC_NOT_READ"
    assert "no eligibility criteria found" in job["error"]
    assert {f["role"] for f in job["files"]} == {"rfp", "amendment"}  # classification shown even on failure


def test_scanned_amendment_goes_through_both_readers_and_unread_pages_are_warned(env, tmp_path, monkeypatch):
    scan = scanned_pdf(tmp_path / "corrigendum-scan.pdf", ["Corrigendum", "Last date 11.12.2026"])

    def script(body, _i):
        if body["model"] == "gemma-4-26b-a4b":
            return replay("1-gemma-nothink")
        return completion("", finish="stop", model=body["model"])  # both readers return nothing

    rec = Recorder(script)
    _use(monkeypatch, rec, env)
    monkeypatch.setattr("backend.app.rubric.page_reader.tesseract_text", lambda *_a: "")
    with TestClient(app) as client:
        job_id = _upload(client, tmp_path, extra=[("amendment_files", (scan.name, scan.read_bytes(), "application/pdf"))]).json()["job_id"]
        job = client.get(f"/api/jobs/{job_id}").json()
        view = client.get(f"/api/jobs/{job_id}/rubric").json()["rubric"]
    assert job["ocr_calls"] >= 2 and job["pages_failed"] == 1
    assert any("amendment pages could not be read: corrigendum-scan.pdf page(s) 1" in i for i in job["issues"])
    assert "amendment pages could not be read" in view["tender_meta"]["extraction_warning"]
    models = {r["model"] for r in rec.requests}
    assert {"lightonocr-3-4b", "xiaomi-ocr-0"} <= models and "webworld-8b" not in models


def test_an_unread_picture_on_an_amendment_page_is_warned_like_an_unread_page(env, tmp_path, monkeypatch):
    from backend.app.rubric import page_reader

    scan = scanned_pdf(tmp_path / "corrigendum-scan.pdf", ["Corrigendum", "Last date 11.12.2026"])
    said = "Corrigendum: the last date for bids is moved to 11.12.2026 for all bidders of this tender. ![stamp](x.png)"
    box = (0.1, 0.5, 0.9, 0.9)
    monkeypatch.setattr(page_reader, "figure_boxes", lambda *_a, **_k: [box])
    monkeypatch.setattr(page_reader, "_both", lambda gw, p, i, clip, timings=None: ("Fee 4500", page_reader.FAILED) if clip == box else (said, said))
    rec = Recorder(lambda body, _i: replay("1-gemma-nothink"))
    _use(monkeypatch, rec, env)
    with TestClient(app) as client:
        job_id = _upload(client, tmp_path, extra=[("amendment_files", (scan.name, scan.read_bytes(), "application/pdf"))]).json()["job_id"]
        job = client.get(f"/api/jobs/{job_id}").json()
        view = client.get(f"/api/jobs/{job_id}/rubric").json()["rubric"]
    assert job["pages_failed"] == 1 and any("a picture is missing: corrigendum-scan.pdf page(s) 1" in i for i in job["issues"])
    assert "a picture is missing" in view["tender_meta"]["extraction_warning"]


def test_upload_validation(env, tmp_path):
    with TestClient(app) as client:
        assert client.post("/api/jobs").status_code == 422
        only_amend = [("amendment_files", ("n.txt", b"Last date 11.12.2026", "text/plain"))]
        assert client.post("/api/jobs", files=only_amend).status_code == 422
        txt_rfp = [("rfp_files", ("rfp.txt", b"text", "text/plain"))]
        assert client.post("/api/jobs", files=txt_rfp).status_code == 415
        bad = [("rfp_files", ("rfp.pdf", b"not a pdf", "application/pdf"))]
        assert client.post("/api/jobs", files=bad).status_code == 422
        exe = [("rfp_files", ("a.pdf", bihar_like_pdf(tmp_path / "a.pdf").read_bytes(), "application/pdf")),
               ("amendment_files", ("x.exe", b"MZ", "application/octet-stream"))]
        assert client.post("/api/jobs", files=exe).status_code == 415
        # C7: a Word base RFP is accepted (converted when the job runs) only when its content is that type
        fake_docx = [("rfp_files", ("rfp.docx", b"plain text pretending", "application/octet-stream"))]
        assert client.post("/api/jobs", files=fake_docx).status_code == 415
        cfg = client.get("/api/config").json()
        assert cfg["legacy_reports_enabled"] is False and cfg["extraction_model"] == "gemma-4-26b-a4b"
        assert TEST_KEY not in json.dumps(cfg)


def test_legacy_flow_is_off_by_default():
    with TestClient(app) as client:
        response = client.post("/api/legacy/jobs", files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")})
        assert response.status_code == 404 and "TENDER_LEGACY_REPORTS" in response.json()["detail"]
        assert client.get("/api/legacy/models").status_code == 404


def test_cli_writes_raw_validated_pages_and_telemetry(env, tmp_path):
    rec = Recorder([replay("2-gemma-think")])
    pdf = bihar_like_pdf(tmp_path / "Bihar-ITES-RFP.pdf")
    out = tmp_path / "out"
    args = ["--rfp", str(pdf)] + sum((["--amendment", str(p)] for p in amendment_paths()), []) + ["--out", str(out)]
    code = rubric_cli.main(args, gateway_factory=lambda cb: rec.gateway(env, on_call=cb))
    assert code == 0
    raw = json.loads((out / "rubric_raw.json").read_text())
    validated = json.loads((out / "rubric.json").read_text())
    assert raw["evaluation_method"]["technical_weight"] == 1.0  # raw = the model's answer as given
    assert validated["evaluation_method"]["technical_weight"] is None and "validation" in validated
    pages = json.loads((out / "pages.json").read_text())
    assert len(pages) == 13 + 2 and {p["method"] for p in pages} == {"digital"}
    tel = json.loads((out / "telemetry.json").read_text())
    assert tel["extraction_calls"] == 1 and tel["calls"][0]["think"] is True
    assert tel["calls"][0]["finish_reason"] == "stop" and tel["calls"][0]["seconds"] is not None
    assert tel["token_totals"]["reasoning_tokens"] == 3314
    for path in out.rglob("*"):
        if path.is_file():
            assert TEST_KEY.encode() not in path.read_bytes()


def test_cli_revalidate_reruns_validation_without_any_call(env, tmp_path):
    rec = Recorder([replay("1-gemma-nothink"), completion(json.dumps(DETAILS_FIXED))])
    pdf = bihar_like_pdf(tmp_path / "Bihar-ITES-RFP.pdf")
    out = tmp_path / "out"
    args = ["--rfp", str(pdf)] + sum((["--amendment", str(p)] for p in amendment_paths()), []) + ["--out", str(out)]
    assert rubric_cli.main(args, gateway_factory=lambda cb: rec.gateway(env, on_call=cb)) == 0
    first = json.loads((out / "rubric.json").read_text())
    (out / "rubric.json").write_text(json.dumps(dict(first, validation={**first["validation"], "warnings": []})))
    calls_before = len(rec.requests)
    assert rubric_cli.main(["--revalidate", str(out)]) == 0
    again = json.loads((out / "rubric.json").read_text())
    assert len(rec.requests) == calls_before  # no model call
    assert again["validation"]["counts"] == first["validation"]["counts"]
    assert [w["message"] for w in again["validation"]["warnings"]] == [w["message"] for w in first["validation"]["warnings"]]
    assert again["extraction"]["calls"] == first["extraction"]["calls"]


def test_cli_pages_only_reads_pages_without_extraction(env, tmp_path, monkeypatch):
    scan = scanned_pdf(tmp_path / "notice.pdf", ["e-Tender Notice", "Last date 28.10.2026"])

    def script(body, _i):
        assert body["model"] in ("lightonocr-3-4b", "xiaomi-ocr-0")  # never the extraction model
        return completion("e-Tender Notice\nLast date 28.10.2026", model=body["model"])

    rec = Recorder(script)
    out = tmp_path / "pages"
    code = rubric_cli.main(["--pages-only", "--amendment", str(scan), "--out", str(out)],
                           gateway_factory=lambda cb: rec.gateway(env, on_call=cb))
    assert code == 0
    pages = json.loads((out / "pages.json").read_text())
    assert pages[0]["method"] == "read2" and "28.10.2026" in pages[0]["text"] and pages[0]["unconfirmed"] == []
    tel = json.loads((out / "telemetry.json").read_text())
    assert tel["extraction_calls"] == 0 and tel["ocr_calls"] == 2
    assert not (out / "rubric.json").exists()
