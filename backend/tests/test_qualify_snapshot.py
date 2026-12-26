"""PMS snapshot + SnapshotPMS (backend/app/qualify/snapshot.py): no network, a tiny snapshot written in tmp_path."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.app.qualify import snapshot as S
from backend.app.qualify.pms_client import PMSWriteRefused, ReadOnlyPMS, pages_of


def _snap(tmp_path: Path) -> Path:
    d = tmp_path / "snap"
    (d / "docs").mkdir(parents=True)
    (d / "responses").mkdir()
    (d / "manifest.json").write_text(json.dumps({"taken_at": "now"}))
    doc = {"document": {"file_name": "wo.pdf", "document_type": "Work Order", "client_name": "ABC Bank",
                        "project_id": "P1", "document_date": "2023-04-01"},
           "pages_available": [1, 2, 3], "pages": {"1": "a" * 50, "2": "Core banking software b" + "b" * 77,
                                                   "3": "c" * 30}}
    (d / "docs" / "D1.json").write_text(json.dumps(doc))
    name = ReadOnlyPMS.cache_name("projects", {"limit": "500"})
    (d / "responses" / name).write_text(json.dumps({"response": {"projects": [{"id": "P1"}]}}))
    return d


def test_cut_doc_matches_pms_budget_rules(tmp_path):
    pms = S.SnapshotPMS(_snap(tmp_path), use_run_caches=False)
    r = pms.get("doc", id="D1", max_chars=120)
    assert [len(r["pages"][k]) for k in ("1", "2")] == [50, 70] and r["pages"]["3"] == S.CUT
    assert pages_of(r).keys() == {1, 2}  # the cut marker is not page text
    r = pms.get("doc", id="D1", pages="2-3", max_chars=7000)
    assert list(r["pages"]) == ["2", "3"] and r["pages_available"] == [1, 2, 3]
    assert pms.stats["network_calls"] == 0 and pms.stats["snapshot"] == 2


def test_stored_answer_local_search_and_miss(tmp_path):
    pms = S.SnapshotPMS(_snap(tmp_path), use_run_caches=False)
    assert pms.get("projects", limit=500)["projects"] == [{"id": "P1"}]
    res = pms.get("search", q="core banking", limit=10)
    assert res["_source"] == "snapshot_local_search" and res["results"][0]["id"] == "D1"
    with pytest.raises(S.SnapshotMiss):
        pms.get("project", id="P9")
    strict = S.SnapshotPMS(tmp_path / "snap", use_run_caches=False, search_fallback=False)
    with pytest.raises(S.SnapshotMiss):
        strict.get("search", q="core banking", limit=10)


def test_snapshot_pms_stays_read_only(tmp_path):
    pms = S.SnapshotPMS(_snap(tmp_path), use_run_caches=False)
    with pytest.raises(PMSWriteRefused):
        pms.get("report", id="x")
    with pytest.raises(PMSWriteRefused):
        pms.post("doc")
    with pytest.raises(PMSWriteRefused):
        pms.request("POST", "doc", id="D1")


def test_listing_groups_and_unlinked_proof():
    rows = [
        {"id": "a", "document_type": "Work Order", "project_id": "P1"},
        {"id": "b", "document_type": "ISO Certificate"},
        {"id": "c", "document_type": "Resume CV", "employee_id": "E1"},
        {"id": "d", "document_type": "Tender Document", "tender_id": "T1"},
        {"id": "e", "document_type": "Purchase Order", "client": "Goa Bank", "file_name": "po.pdf"},
        {"id": "f", "document_type": "Tender Document", "project_title": "REHEARSAL E2E UPLOAD TEST"},
    ]
    out = S.listing(rows, {"a"}, {"b"})
    assert [x["doc_id"] for x in out["unlinked_proof"]] == ["e"]
    assert out["groups"]["company"] == 1 and out["groups"]["tender file / proposal / test upload"] == 2


def test_run_cache_index_never_enters_sealed_folders(tmp_path, monkeypatch):
    root = tmp_path / "bake"
    ok = root / "qualify" / "run1" / "pms_cache"
    sealed = root / "holdout_sealed" / "x" / "pms_cache"
    for p in (ok, sealed):
        p.mkdir(parents=True)
        (p / "search__abc.json").write_text("{}")
    monkeypatch.setattr(S, "FORBIDDEN", (root / "holdout_sealed", root / "profile_test" / "tq_unseen"))
    idx = S.build_run_cache_index(root)
    assert idx == {"search__abc.json": str(ok / "search__abc.json")}


def test_the_staff_snapshot_answers_staff_questions_and_keeps_cvs_out_of_other_searches(tmp_path):
    base, more = _snap(tmp_path), tmp_path / "staff"
    (more / "docs").mkdir(parents=True)
    cv = "a" * 24
    (more / "docs" / f"{cv}.json").write_text(json.dumps({"document": {"file_name": "cv.pdf", "document_type": "Resume CV"}, "pages_available": [1],
                                                          "pages": {"1": "Core banking developer"}}))
    people = [{"id": "p1", "company": "VGIL", "designation": "SOFTWARE DEVELOPER", "certifications": ["PMP"]}, {"id": "p2", "company": "Fintech", "designation": None, "certifications": None}]
    (more / "staff.json").write_text(json.dumps({"staff_stats": {"by_company": [["VGIL", 1]]}, "staff": people}))
    pms = S.StaffSnapshotPMS(more, snapshot_dir=base, use_run_caches=False)
    ask = lambda **a: [p["id"] for p in pms.get("staff", **a)["staff"]]  # noqa: E731
    assert ask() == ["p1", "p2"] and ask(company="VGIL") == ["p1"] and ask(designation="DEVELOPER") == ["p1"] and ask(cert="pmp", company="Fintech") == []
    assert pms.get("staff_stats") == {"by_company": [["VGIL", 1]]} and pages_of(pms.get("doc", id=cv)) == {1: "Core banking developer"}
    assert [r["id"] for r in pms.get("search", q="core banking")["results"]] == ["D1"]
    assert [r["id"] for r in pms.get("search", q="core banking", type="Resume CV")["results"]] == [cv]
    with pytest.raises(S.SnapshotMiss):
        ask(name="x")
    with pytest.raises(PMSWriteRefused):
        pms.get("report")
