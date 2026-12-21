"""Replay the REAL saved bake-off answers (gemma-4-26b-a4b on Bihar iTES RFP pp.7,8,10-13 + two eProc notices).

Fixtures: backend/tests/fixtures/bihar_bakeoff (content.txt / reasoning.txt of each run, the page texts, and the two
extension notices rebuilt with build_amendments.py). No live call: the saved answers are served by a mock transport.
"""
from __future__ import annotations

import json

from backend.app.rubric.extract import build_context, extract_rubric
from backend.app.rubric.normalise import normalise
from backend.app.rubric.validate import Sources, validate
from rubric_helpers import Recorder, amendments, base_pages, make_settings, replay, run_files


def _validated(run: str):
    content, _ = run_files(run)
    r = normalise(json.loads(content))
    v = validate(r, Sources(base_pages(), amendments()))
    return r, v


def _msgs(v, check):
    return [w["message"] for w in v["warnings"] if w["check"] == check]


def test_run1_pages_method_ambiguity_deadline_and_opening_changes():
    r, v = _validated("1-gemma-nothink")
    pq = {c["id"]: c for c in r["pq_criteria"]}
    for i in range(6, 11):  # PQ-6..10 were cited on p.10; the text is on p.11
        row = pq[f"PQ-{i}"]
        assert row["rfp_page"] == "p.11" and row["page_cited_by_model"] == "p.10"
        assert any(m.startswith(f"PQ-{i}: model cited p.10, but the text is on p.11") for m in _msgs(v, "evidence_page"))
    for i in range(1, 5):
        assert pq[f"PQ-{i}"]["rfp_page"] == "p.10" and "page_cited_by_model" not in pq[f"PQ-{i}"]
    em = r["evaluation_method"]  # invented QCBS weights / formula for an L1 tender are cleared
    assert em["type"] == "L1"
    assert (em["technical_weight"], em["commercial_weight"], em["commercial_formula"], em["normalize_technical"]) == (None,) * 4
    assert em["cleared_by_validation"] == {"technical_weight": 1.0, "commercial_weight": 0.0,
                                           "commercial_formula": "lowest_quote / bidder_quote * 100",
                                           "normalize_technical": True}
    added = [a for a in r["ambiguities"] if a.get("origin") == "validation"]
    assert len(added) == 1 and added[0]["page"] == "p.11" and "seventy (75)" in added[0]["quote"]
    assert any("'seventy-five (75)' does not appear in the tender" in m for m in _msgs(v, "rewritten_wording"))
    assert any("'07.10.2026' is not on a last-date / deadline line" in m and "28.10.2026" in m for m in _msgs(v, "key_dates"))
    missing = _msgs(v, "amendment_missing_change")
    assert "missing change entry: bid opening date 30.10.2026 -> 13.11.2026 set by eProc-extension-1_published-29-10-2026.txt" in missing
    assert "missing change entry: bid opening date 13.11.2026 -> 14.12.2026 set by eProc-extension-2_published-10-11-2026.txt" in missing
    assert not any("submission deadline" in m for m in missing)  # both submission steps were recorded
    assert v["status"] == "complete"  # 100 marks over 7 rows; nothing blocking


def test_run2_technical_pages_corrected_and_opening_chain_gap_flagged():
    r, v = _validated("2-gemma-think")
    tq = {c["id"]: c for c in r["tq_criteria"]}
    for rid in ("TQ-1", "TQ-2"):  # cited p.12; their marking is printed on p.11
        assert tq[rid]["rfp_page"] == "p.11" and tq[rid]["page_cited_by_model"] == "p.12"
        assert any(m.startswith(f"{rid}: model cited p.12") and "page corrected" in m for m in _msgs(v, "evidence_page"))
        # the descriptions are paraphrases, so the rows stay flagged for review even though the page is now right
        assert tq[rid]["evidence_status"] == "not_found_in_source" and tq[rid]["needs_review"] is True
    assert any("missing change entry: bid opening date 30.10.2026 -> 13.11.2026" in m
               for m in _msgs(v, "amendment_missing_change"))
    assert any("'before' should be 13.11.2026" in m for m in _msgs(v, "amendment_change"))
    em = r["evaluation_method"]
    assert em["technical_weight"] is None and em["commercial_formula"] is None
    assert any(a.get("origin") == "validation" and "seventy (75)" in a["quote"] for a in r["ambiguities"])


def test_run3_thinking_loop_triggers_exactly_one_thinking_off_retry():
    # call 1 replays run 3 (thinking loop, 20,000 tokens, empty answer); call 2 replays run 1 (thinking off)
    rec = Recorder([replay("3-gemma-think-repeat"), replay("1-gemma-nothink")])
    cfg = make_settings()
    calls = []
    with rec.gateway(cfg, on_call=calls.append) as gw:
        ex = extract_rubric(gw, build_context(base_pages(), amendments(), cfg), cfg)
    assert len(rec.requests) == 2
    assert [r["think"] for r in rec.requests] == [True, False]
    assert [r["max_tokens"] for r in rec.requests] == [14000, 12000]
    assert ex.calls[0]["outcome"] == "reasoning_loop" and ex.calls[0]["finish_reason"] == "length"
    assert ex.calls[0]["usage"]["reasoning_tokens"] == 19999
    assert ex.calls[1]["outcome"] == "ok" and ex.calls[1]["purpose"] == "rubric_retry_thinking_off"
    assert ex.problem == ""  # run 1's answer is complete (7 rows, 100 marks): no targeted retry
    assert [c["usage"]["total_tokens"] for c in calls] == [27002, 11773]  # every call's tokens are in telemetry


def test_run2_replayed_through_the_extractor_needs_one_call():
    rec = Recorder([replay("2-gemma-think")])
    cfg = make_settings()
    with rec.gateway(cfg) as gw:
        ex = extract_rubric(gw, build_context(base_pages(), amendments(), cfg), cfg)
    assert len(rec.requests) == 1 and ex.calls[0]["usage"]["reasoning_tokens"] == 3314
