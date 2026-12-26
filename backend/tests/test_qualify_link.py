"""Extraction link (backend/app/qualify/link.py): the run's extraction block, criterion fingerprints and check-link.

No network: PMS goes through an httpx.MockTransport that answers every read with an empty JSON object, LLMThing is
switched off.
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import httpx
import pytest

from backend.app import qualify_cli
from backend.app.qualify import link, pipeline
from backend.app.qualify.pms_client import ReadOnlyPMS
from backend.app.qualify.report import compare, render_report
from backend.app.qualify.verify import verify_run

JOB = "61b57776-3304-40aa-a24b-9470c86a5a5f"


def _rubric() -> dict:
    return {
        "tender_meta": {"title": "Smart city platform", "authority": "Example Authority", "reference_no": "R-1",
                        "executive_brief": "Build and run a city data platform.",
                        "original_submission_date": "01-12-2026", "final_submission_date": "15-12-2026 15:00"},
        "pq_criteria": [
            {"id": "PQ-1", "title": "Integrity pact", "requirement": "The bidder shall submit a signed integrity pact.",
             "category": "integrity_pact", "stage": "bid", "status": "active", "rfp_page": "rfp.pdf p.10",
             "confidence": 0.9, "evidence_status": "found", "source_spans": [[1, 2]]},
            {"id": "PQ-2", "title": "Self declaration", "requirement": "I/We hereby confirm we are not blacklisted.",
             "category": "declaration", "stage": "bid", "status": "active", "rfp_page": "rfp.pdf p.11"},
            {"id": "PQ-3", "title": "Consortium", "requirement": "Consortium of up to two members is allowed.",
             "category": "consortium", "stage": "bid", "status": "active", "rfp_page": "rfp.pdf p.12"},
            {"id": "PQ-9", "title": "Post-award item", "requirement": "Performance security after award.",
             "category": "performance_security", "stage": "post", "status": "active"},
        ],
    }


def _write(path: Path, rubric: dict, **dump) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rubric, **(dump or {"indent": 1})), encoding="utf-8")
    return path


def _pms(tmp_path: Path) -> ReadOnlyPMS:
    cfg = tmp_path / "cli.json"
    cfg.write_text(json.dumps({"url": "http://127.0.0.1:9/api", "token": "pms-test-token-not-real"}))
    return ReadOnlyPMS(tmp_path / "pms_cache", config_path=cfg, min_interval=0,
                       transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))


def _run(tmp_path: Path, rubric_path: Path, **kw) -> Path:
    out = tmp_path / "run"
    pipeline.run(rubric_path, out, use_llm=False, pms=_pms(tmp_path), **kw)
    return out


@pytest.fixture
def judged(tmp_path):
    rubric_path = _write(tmp_path / "x" / "rubric.json", _rubric())
    return _run(tmp_path, rubric_path), rubric_path


def _status(res: dict) -> dict[str, str]:
    return {r["id"]: r["status"] for r in res["criteria"]}


def test_run_records_the_extraction_block(judged):
    run, rubric_path = judged
    v = json.loads((run / "verdicts.json").read_text())
    e = v["extraction"]
    assert v["schema_version"] == "qualify/2"
    assert e["rubric_sha256"] == link.hashlib.sha256(rubric_path.read_bytes()).hexdigest()
    assert e["tender_id"] is None and e["tender_id_source"] is None
    assert e["fingerprint_scheme"] == link.FINGERPRINT_SCHEME
    assert set(e) >= {"matcher_commit", "matcher_dirty", "tender_fingerprint", "criteria_filter"}
    assert [c["id"] for c in v["criteria"]] == ["PQ-1", "PQ-2", "PQ-3"]
    assert all(re.fullmatch(r"[0-9a-f]{64}", c["criterion_fingerprint"]) for c in v["criteria"])
    report = (run / "report.md").read_text()
    assert f"rubric sha256 `{e['rubric_sha256'][:12]}`" in report and "tender id not known" in report


def test_same_file_is_current(judged, capsys):
    run, rubric_path = judged
    res = link.check_link(run, rubric_path)
    assert res["status"] == "current" and set(_status(res).values()) == {"unchanged"}
    assert qualify_cli.main(["check-link", str(run), "--rubric", str(rubric_path)]) == 0
    assert "status=current" in capsys.readouterr().out


def test_whitespace_and_key_order_change_is_equivalent_not_current(judged, tmp_path):
    run, _ = judged
    r = _rubric()
    r["pq_criteria"] = [dict(reversed(list(c.items()))) for c in r["pq_criteria"]]
    r = dict(reversed(list(r.items())))
    other = _write(tmp_path / "y" / "rubric.json", r, indent=4, separators=(" ,", " : "))
    res = link.check_link(run, other)
    assert res["rubric_sha256"] != res["run_rubric_sha256"]
    assert res["status"] == "equivalent" and set(_status(res).values()) == {"unchanged"}
    assert qualify_cli.main(["check-link", str(run), "--rubric", str(other)]) == 0


def test_excluded_bookkeeping_field_change_is_equivalent(judged, tmp_path):
    run, _ = judged
    r = _rubric()
    r["pq_criteria"][0]["evidence_status"] = "missing"
    r["pq_criteria"][0]["source_spans"] = [[7, 9]]
    r["confidence_summary"] = {"x": 1}  # top-level field the matcher never reads
    assert link.check_link(run, _write(tmp_path / "y" / "rubric.json", r))["status"] == "equivalent"


def test_one_requirement_edited(judged, tmp_path):
    run, _ = judged
    r = _rubric()
    r["pq_criteria"][1]["requirement"] += " Also not debarred."
    other = _write(tmp_path / "y" / "rubric.json", r)
    res = link.check_link(run, other)
    assert res["status"] == "outdated"
    assert _status(res) == {"PQ-1": "unchanged", "PQ-2": "changed", "PQ-3": "unchanged"}
    assert qualify_cli.main(["check-link", str(run), "--rubric", str(other)]) == 1


def test_included_field_not_read_today_still_counts(judged, tmp_path):
    """confidence is not excluded: fields outside EXCLUDED_CRITERION_FIELDS are fingerprinted even if unread."""
    run, _ = judged
    r = _rubric()
    r["pq_criteria"][0]["confidence"] = 0.2
    assert _status(link.check_link(run, _write(tmp_path / "y" / "rubric.json", r)))["PQ-1"] == "changed"


def test_ids_swapped_between_two_criteria_are_never_current(judged, tmp_path):
    run, _ = judged
    r = _rubric()
    a, b = r["pq_criteria"][0], r["pq_criteria"][1]
    a["id"], b["id"] = "PQ-2", "PQ-1"
    res = link.check_link(run, _write(tmp_path / "y" / "rubric.json", r))
    assert res["status"] == "outdated"
    rows = {x["id"]: x for x in res["criteria"]}
    assert rows["PQ-1"]["status"] == rows["PQ-2"]["status"] == "changed"
    assert "PQ-2" in rows["PQ-1"]["note"] and "PQ-1" in rows["PQ-2"]["note"]
    assert rows["PQ-3"]["status"] == "unchanged"


def test_criterion_added_and_removed(judged, tmp_path):
    run, _ = judged
    r = _rubric()
    r["pq_criteria"] = [c for c in r["pq_criteria"] if c["id"] != "PQ-3"]
    r["pq_criteria"].append({"id": "PQ-4", "title": "New", "requirement": "Valid GST registration.",
                             "category": "tax_registration", "stage": "bid", "status": "active"})
    r["pq_criteria"].append({"id": "PQ-5", "title": "Post", "requirement": "x", "stage": "post"})
    res = link.check_link(run, _write(tmp_path / "y" / "rubric.json", r))
    assert res["status"] == "outdated"
    assert _status(res) == {"PQ-1": "unchanged", "PQ-2": "unchanged", "PQ-3": "missing", "PQ-4": "new"}


def test_renumbered_criterion_is_missing_with_a_pointer(judged, tmp_path):
    run, _ = judged
    r = _rubric()
    r["pq_criteria"][2]["id"] = "PQ-3A"
    rows = {x["id"]: x for x in link.check_link(run, _write(tmp_path / "y" / "rubric.json", r))["criteria"]}
    assert rows["PQ-3"]["status"] == "missing" and "PQ-3A" in rows["PQ-3"]["note"]
    assert rows["PQ-3A"]["status"] == "new"


def test_bid_date_changed_outdates_every_criterion(judged, tmp_path):
    run, _ = judged
    r = _rubric()
    r["tender_meta"]["final_submission_date"] = "22-12-2026 15:00"
    res = link.check_link(run, _write(tmp_path / "y" / "rubric.json", r))
    assert res["status"] == "outdated" and res["tender_changed"]
    assert res["tender_fields_changed"] == ["final_submission_date"]
    assert set(_status(res).values()) == {"changed"}
    assert all(r["note"].startswith("content unchanged; tender field(s) changed: final_submission_date")
               for r in res["criteria"])


def test_report_only_tender_fields_do_not_outdate(judged, tmp_path):
    run, _ = judged
    r = _rubric()
    r["tender_meta"]["authority"] = "Renamed Authority"
    assert link.check_link(run, _write(tmp_path / "y" / "rubric.json", r))["status"] == "equivalent"


def test_criteria_filter_marks_unjudged_rows(tmp_path):
    rubric_path = _write(tmp_path / "x" / "rubric.json", _rubric())
    run = _run(tmp_path, rubric_path, only=["PQ-2"])
    res = link.check_link(run, rubric_path)
    assert res["status"] == "current"
    assert _status(res) == {"PQ-2": "unchanged", "PQ-1": "not_judged", "PQ-3": "not_judged"}


def test_old_run_without_block_is_unknown_and_still_readable(judged, tmp_path, capsys):
    run, rubric_path = judged
    v = json.loads((run / "verdicts.json").read_text())
    old = tmp_path / "old"
    old.mkdir()
    v_old = copy.deepcopy(v)
    v_old["schema_version"] = "qualify/1"
    v_old.pop("extraction")
    for c in v_old["criteria"]:
        c.pop("criterion_fingerprint")
    (old / "verdicts.json").write_text(json.dumps(v_old))
    (old / "metrics.json").write_text((run / "metrics.json").read_text())
    res = link.check_link(old, rubric_path)
    assert res["status"] == "unknown"
    assert qualify_cli.main(["check-link", str(old), "--rubric", str(rubric_path)]) == 2
    assert "status=unknown" in capsys.readouterr().out
    md, data = compare(old, run)  # compare reads old and new runs
    assert len(data["rows"]) == 3
    assert "Extraction: not recorded" in render_report(v_old, json.loads((run / "metrics.json").read_text()))
    res = verify_run(old, pms=_pms(tmp_path))  # verify reads old runs (no evidence here, so no PMS reads)
    assert res["problems"] == []


def test_job_id_from_flag(tmp_path):
    rubric_path = _write(tmp_path / "x" / "rubric.json", _rubric())
    v = json.loads((_run(tmp_path, rubric_path, tender_id=JOB) / "verdicts.json").read_text())
    assert (v["extraction"]["tender_id"], v["extraction"]["tender_id_source"]) == (JOB, "flag")


def test_job_id_from_app_path_layout(tmp_path):
    rubric_path = _write(tmp_path / "data" / "jobs" / "rubric" / JOB / "rubric.json", _rubric())
    run = _run(tmp_path, rubric_path)
    v = json.loads((run / "verdicts.json").read_text())
    assert (v["extraction"]["tender_id"], v["extraction"]["tender_id_source"]) == (JOB, "path")
    assert f"tender id {JOB}" in (run / "report.md").read_text()


def test_job_id_never_guessed(tmp_path):
    for p in (tmp_path / "bench" / JOB / "rubric.json",                     # uuid folder, not the app layout
              tmp_path / "jobs" / "rubric" / "not-a-uuid" / "rubric.json",
              tmp_path / "jobs" / "rubric" / JOB / "rubric_v2.json"):
        assert link.resolve_tender_id(p, None) == (None, None), p
    assert link.resolve_tender_id(tmp_path / "jobs" / "rubric" / JOB / "rubric.json", JOB) == (JOB, "flag")
    with pytest.raises(ValueError, match="does not match"):
        link.resolve_tender_id(tmp_path / "jobs" / "rubric" / JOB / "rubric.json",
                               "00000000-0000-0000-0000-000000000000")


def test_canonical_json_ignores_key_order_and_whitespace():
    a = {"b": [1, {"y": 2, "x": "ä"}], "a": None}
    b = json.loads(json.dumps({"a": None, "b": [1, {"x": "ä", "y": 2}]}, indent=7))
    assert link.canonical(a) == link.canonical(b)
    assert link.criterion_fingerprint(a) == link.criterion_fingerprint(b)
    assert link.criterion_fingerprint({**a, "harvested": True}) == link.criterion_fingerprint(a)
    assert link.criterion_fingerprint({**a, "b": [1]}) != link.criterion_fingerprint(a)


def test_excluded_fields_are_not_read():
    """A field may be left out of the fingerprint only while no matcher code mentions it."""
    pkg = Path(link.__file__).parent
    for src in sorted(pkg.glob("*.py")):
        if src.name == "link.py":
            continue
        text = src.read_text(encoding="utf-8")
        for field in link.EXCLUDED_CRITERION_FIELDS:
            assert f'"{field}"' not in text and f"'{field}'" not in text, f"{src.name} reads {field}"


def test_tender_fields_cover_what_the_matcher_reads():
    """Every tender_meta field the verdict code reads is fingerprinted (report-only labels excepted)."""
    pkg = Path(link.__file__).parent
    code = "".join(p.read_text(encoding="utf-8") for p in pkg.glob("*.py") if p.name not in ("link.py", "report.py", "snapshot.py"))  # snapshot.py: fields of PMS papers, no verdict
    read = set(re.findall(r"\bmeta\.get\(\"(\w+)\"\)", code)) | set(re.findall(r"\bt\.get\(\"(\w+)\"\)", code))
    read -= {"file_name", "document_type", "_id", "id", "document_date", "issue_date", "project_title",
             "client_name", "client", "employee_id"}  # PMS document metadata, not tender_meta
    assert read - {"authority", "reference_no"} <= set(link.TENDER_FIELDS)
