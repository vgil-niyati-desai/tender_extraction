"""LLMThing display text (backend/app/present): number guard, display.json contract, endpoint, CLI, hook. No network."""
from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import rubric_api
from backend.app.main import app
from backend.app.present import cli, generate, guard, service
from backend.app.present.generate import ChangeBatch, MetaBatch, RowBatch, AmbBatch
from backend.app.rubric import jobs
from rubric_helpers import make_settings

JOB_ID = "11111111-2222-4333-8444-555555555555"

RUBRIC = {
    "tender_meta": {
        "title": "Request for Proposal for setting up Project Management Unit in DIPRL, Haryana",
        "authority": "Directorate of Information, Public Relations & Languages (DIPRL), Haryana",
        "emd_amount": "INR 1,00,000/-", "tender_fee": "INR 10,000 + GST 18%", "contract_duration": "12 months",
        "bid_validity_days": 180,
    },
    "pq_criteria": [
        {"id": "PQ-1", "title": "Annual Turnover",
         "requirement": "The Applicant must have a minimum annual turnover of INR 50 lakhs during FY 2022-23, "
                        "2023-24, 2024-25.",
         "numeric_rule": {"metric": "annual_turnover", "min_value": 50, "unit": "INR_Lakh",
                          "years": ["2022-23", "2023-24", "2024-25"]}},
        {"title": "Experience", "requirement": "At least eight (8) years of consultancy experience."},
    ],
    "tq_criteria": [
        {"id": "TQ-1", "title": "Project Manager", "description": "Project Manager (1 No.) with PMP.", "max_marks": 4.0},
    ],
    "corrigenda_changes": [{"clause_ref": "Data Sheet", "before": "06 Aug 2026, 3:00 PM", "after": "12 Aug 2026, 3:00 PM"}],
    "ambiguities": [{"issue": "Notice period written as twenty-one (30) days.", "quote": "twenty-one (30) days"}],
}


# ---------------------------------------------------------------- guard

def src(*values):
    return guard.Source(*values)


@pytest.mark.parametrize("text", ["₹50 lakh", "Rs 50 lakhs", "INR 50,00,000", "5000000", "₹0.5 crore", "₹5,000,000"])
def test_guard_accepts_lakh_forms_against_absolute_amount(text):
    assert guard.unsupported(text, src(5000000)) == []
    assert guard.unsupported(text, src("a fee of 50,00,000/-")) == []
    assert guard.unsupported(text, src("INR 50 lakhs")) == []


def test_guard_accepts_unit_scaled_numeric_rule_and_crore():
    rule = {"min_value": 139, "unit": "INR_Cr"}
    assert guard.check("Minimum turnover – ₹139 Cr", src(rule), 90)[0] == "Minimum turnover – ₹139 Cr"
    assert guard.check("₹139 crore", src("Rs. 139 Cr."), 32)[0] == "₹139 crore"


def test_guard_rejects_invented_numbers():
    s = src("minimum turnover of INR 50 lakhs during the last 3 years", {"max_marks": 20.0})
    assert guard.check("Turnover – ₹45 lakh", s, 90) == (None, "number_not_in_source: 45 lakh")
    assert guard.check("Turnover over 5 years", s, 90)[1] == "number_not_in_source: 5"
    assert guard.check("₹50 crore", s, 90)[1].startswith("number_not_in_source")  # wrong scale
    assert guard.check("Worth 21 marks", s, 90)[1] == "number_not_in_source: 21"
    assert guard.check("Worth 20 marks", s, 90)[0] == "Worth 20 marks"  # 20.0 == 20
    assert guard.check("three years", s, 90)[0] == "three years"
    assert guard.check("seven years", s, 90)[1] == "number_not_in_source: seven"


def test_guard_years_dates_times_percent():
    s = src({"years": ["2023-24"]}, "Proposal End Date 12.08.2026 15:00 Hrs", "40% of the contract value")
    for ok in ("FY 2023-2024", "2023–24", "12 Aug 2026", "12 Aug", "Aug 12, 2026", "3 PM", "3:00 pm", "40%",
               "40.0% of contract value", "2026"):
        assert guard.unsupported(ok, s) == [], ok
    for bad, reason in (("FY 2022-23", "year_not_in_source"), ("13 Aug 2026", "date_not_in_source"),
                        ("4 PM", "time_not_in_source"), ("45%", "number_not_in_source")):
        assert guard.check(bad, s, 90)[1].startswith(reason), bad
    assert guard.unsupported("16th December 2026, 2 PM", src("delivered upto 16th December2026 by 14:00 Hrs.")) == []
    assert guard.unsupported("17 Dec 2026", src("Venue of bid opening: 17thDecember 2026 by 15:00 Hrs.")) == []


def test_guard_catches_a_wrong_conversion_seen_in_a_real_run():
    # road tender PQ-18: numeric_rule min_value 163650000 INR (₹16.365 crore); the model wrote ₹1.64 crore
    s = src({"metric": "liquid_assets_credit", "min_value": 163650000, "unit": "INR"})
    assert guard.check("₹1.64 crore", s, 32)[1] == "number_not_in_source: 1.64 crore"
    assert guard.check("₹16,36,50,000", s, 32)[0] == "₹16,36,50,000"


def test_guard_rejects_empty_and_over_long():
    s = src("x")
    assert guard.check("", s, 10) == (None, "empty")
    assert guard.check("  ", s, 10, allow_empty=True) == ("", None)
    assert guard.check("a" * 11, s, 10)[1] == "too_long: 11 chars"
    assert guard.check("one two three", s, 100, max_words=2)[1] == "too_long: 3 words"
    assert guard.check(None, s, 10) == (None, "empty")


def test_amended_row_original_text_cannot_supply_figures():
    row = {"id": "PQ-3", "title": "Turnover", "requirement": "Minimum turnover of INR 20 crore.",
           "amended_by": "Corrigendum.pdf", "requirement_before": "Minimum turnover of INR 50 crore."}
    _, source = generate.pq_item(row, "PQ-3")
    assert guard.unsupported("₹20 crore", source) == []
    assert [t.text for t in guard.unsupported("₹50 crore", source)] == ["50 crore"]


# ---------------------------------------------------------------- contract with a fake LLM

class FakeLLM:
    """Answers each batch from the request payload; ``bad`` keys get an invented number, ``fail`` sections raise."""

    def __init__(self, fail: set[str] = frozenset()):
        self.fail = fail
        self.calls: list[str] = []

    async def __call__(self, name, schema, messages, max_tokens):
        self.calls.append(name)
        if name in self.fail:
            raise RuntimeError("boom")
        payload = json.loads(messages[-1]["content"])
        if schema is MetaBatch:
            return MetaBatch.model_validate({
                "tender": {"title_short": "Project Management Unit for DIPRL", "authority_short": "DIPRL, Haryana"},
                "facts": [{"key": f["key"], "value_short": {"emd_amount": "₹1 lakh"}.get(f["key"], "₹10,000 + 18% GST")}
                          for f in payload["facts"]]})
        if schema is RowBatch:
            items = []
            for r in payload["rows"]:
                if r["key"] == "PQ-1":
                    items.append({"key": "PQ-1", "headline": "Annual turnover – ₹50 lakh", "value_short": "₹50 lakh",
                                  "summary": "Turnover of at least ₹45 lakh in each of FY 2022-23 to 2024-25."})
                elif r["key"] == "TQ-1":
                    items.append({"key": "TQ-1", "headline": "Project Manager (1) – 4 marks.", "value_short": "4 marks",
                                  "summary": "Marks for a Project Manager with PMP."})
                # "#1" deliberately missing from the answer
            return RowBatch.model_validate({"items": items})
        if schema is ChangeBatch:
            return ChangeBatch.model_validate({"items": [
                {"key": i["key"], "what_changed": "Bid deadline moved from 6 Aug to 12 Aug 2026."}
                for i in payload["items"]]})
        return AmbBatch.model_validate({"items": [
            {"key": i["key"], "one_liner": "Notice period: twenty-one or 30 days"} for i in payload["items"]]})


def test_contract_shape_and_fallbacks():
    fake = FakeLLM()
    d = asyncio.run(generate.generate_display(RUBRIC, fake, job_id=JOB_ID, model="m", source_hash="h"))
    assert {"version", "job_id", "model", "generated_at", "source_hash", "tender", "pq", "tq", "changes",
            "ambiguities", "facts", "fallback", "stats"} <= set(d)
    assert d["version"] == 1 and d["job_id"] == JOB_ID and d["model"] == "m" and d["source_hash"] == "h"
    assert d["tender"] == {"title_short": "Project Management Unit for DIPRL", "authority_short": "DIPRL, Haryana"}
    assert set(d["pq"]) == {"PQ-1", "#1"} and set(d["tq"]) == {"TQ-1"}
    assert d["pq"]["PQ-1"] == {"headline": "Annual turnover – ₹50 lakh", "value_short": "₹50 lakh", "summary": None}
    assert d["tq"]["TQ-1"]["headline"] == "Project Manager (1) – 4 marks"  # trailing full stop tidied
    assert d["pq"]["#1"] == {"headline": None, "value_short": None, "summary": None}
    assert d["changes"] == {"0": {"what_changed": "Bid deadline moved from 6 Aug to 12 Aug 2026"}}
    assert d["ambiguities"]["0"]["one_liner"] == "Notice period: twenty-one or 30 days"
    assert d["facts"]["emd_amount"] == {"value_short": "₹1 lakh"}
    assert "contract_duration" not in d["facts"]  # short and clean: no short form needed
    reasons = {(f["section"], f["key"], f["field"]): f["reason"] for f in d["fallback"]}
    assert reasons[("pq", "PQ-1", "summary")] == "number_not_in_source: 45 lakh"
    assert reasons[("pq", "#1", "headline")] == "missing_in_output"
    s = d["stats"]
    assert s["fallback"] == len(d["fallback"]) == 4 and s["generated"] + s["fallback"] == s["fields"]


def test_failed_batch_falls_back_with_llm_error():
    d = asyncio.run(generate.generate_display(RUBRIC, FakeLLM(fail={"display_pq"}), job_id=JOB_ID, model="m",
                                              source_hash="h"))
    assert d["pq"]["PQ-1"] == {"headline": None, "value_short": None, "summary": None}
    assert {f["reason"] for f in d["fallback"] if f["section"] == "pq"} == {"llm_error"}
    assert d["tq"]["TQ-1"]["value_short"] == "4 marks"


def test_rows_are_batched():
    rubric = dict(RUBRIC, pq_criteria=[{"id": f"PQ-{i}", "title": f"Row {i}", "requirement": "x"} for i in range(30)])
    fake = FakeLLM()
    asyncio.run(generate.generate_display(rubric, fake, job_id=JOB_ID, model="m", source_hash="h", batch_rows=12))
    assert fake.calls.count("display_pq") == 3


def test_present_client_turns_thinking_off_with_a_fixed_seed():
    client = generate.PresentClient(make_settings(), model_name="qwen3.8-27b")
    try:
        payload = client._completion_payload("display_pq", RowBatch, [], 100)
    finally:
        asyncio.run(client.close())
    assert payload["think"] is False and payload["chat_template_kwargs"] == {"enable_thinking": False}
    assert payload["temperature"] == 0 and payload["seed"] == generate.SEED
    assert payload["response_format"]["type"] == "json_schema"


# ---------------------------------------------------------------- endpoint, CLI, hook

@pytest.fixture()
def job(tmp_path: Path, monkeypatch):
    cfg = make_settings(tmp_path)
    monkeypatch.setattr(jobs, "settings", cfg)
    monkeypatch.setattr(rubric_api, "settings", cfg)
    d = jobs.root() / JOB_ID
    d.mkdir(parents=True)
    now = "2026-12-21T00:00:00+00:00"
    jobs.save(jobs.RubricJob(job_id=JOB_ID, status="complete", stage="complete", created_at=now, updated_at=now))
    (d / "rubric.json").write_text(json.dumps(RUBRIC), encoding="utf-8")
    return d


def test_display_endpoint_200_404_and_stale(job):
    client = TestClient(app)
    assert client.get(f"/api/jobs/{JOB_ID}/display").status_code == 404  # not generated yet
    assert client.get("/api/jobs/99999999-2222-4333-8444-555555555555/display").status_code == 404  # unknown job
    assert client.get("/api/jobs/not-a-uuid/display").status_code == 404
    asyncio.run(service.generate_for_job(JOB_ID, chat=FakeLLM()))
    r = client.get(f"/api/jobs/{JOB_ID}/display")
    assert r.status_code == 200
    body = r.json()
    assert body["stale"] is False and body["version"] == 1
    assert body["source_hash"] == hashlib.sha256((job / "rubric.json").read_bytes()).hexdigest()
    (job / "rubric.json").write_text(json.dumps(dict(RUBRIC, ambiguities=[])), encoding="utf-8")
    assert client.get(f"/api/jobs/{JOB_ID}/display").json()["stale"] is True


def test_cli_skips_current_display_unless_forced(job, capsys, tmp_path):
    fake = FakeLLM()
    assert cli.main(["--job", JOB_ID], chat=fake) == 0
    first = capsys.readouterr().out
    assert "fields" in first and "generated" in first and "fallback 4" in first
    calls = len(fake.calls)
    assert cli.main(["--all"], chat=fake) == 0
    assert "skipped" in capsys.readouterr().out and len(fake.calls) == calls
    assert cli.main(["--job", JOB_ID, "--force"], chat=fake) == 0
    assert len(fake.calls) > calls
    (job / "rubric.json").write_text(json.dumps(dict(RUBRIC, ambiguities=[])), encoding="utf-8")
    assert cli.main(["--job", JOB_ID], chat=fake) == 0
    assert "skipped" not in capsys.readouterr().out
    out = tmp_path / "samples"
    assert cli.main(["--job", JOB_ID, "--out", str(out)], chat=fake) == 0
    assert (out / f"{JOB_ID}.display.json").is_file()


def test_hook_runs_after_extraction_and_never_fails_the_job(job, monkeypatch):
    seen = []
    monkeypatch.setattr(rubric_api, "process_job", lambda job_id: seen.append(("process", job_id)))
    monkeypatch.setenv("TENDER_DISPLAY_AUTO", "on")

    async def fake_generate(job_id, **kwargs):
        seen.append(("present", job_id))
        raise RuntimeError("LLMThing down")

    monkeypatch.setattr(service, "generate_for_job", fake_generate)
    rubric_api.process_and_present(JOB_ID)  # must not raise
    assert seen == [("process", JOB_ID), ("present", JOB_ID)]
    assert jobs.load(JOB_ID).status == "complete"


def test_hook_is_off_under_pytest_by_default(job, monkeypatch):
    monkeypatch.delenv("TENDER_DISPLAY_AUTO", raising=False)
    assert service.auto_enabled() is False
    monkeypatch.setenv("TENDER_DISPLAY_AUTO", "off")
    assert service.auto_enabled() is False
