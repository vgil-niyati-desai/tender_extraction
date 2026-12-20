"""Every deterministic validator (step 4 a-g) and the normalisation, on small synthetic page sets."""
from __future__ import annotations

import copy

from backend.app.rubric.normalise import normalise, rubric_problem
from backend.app.rubric.validate import (Sources, find_text, norm, number_word_conflicts, schedule, validate,
                                         words_to_number)

P5 = ("4. Eligibility\n#\nCriteria\nRequirement\n1 \nTurnover \nMinimum average annual turnover of INR 20 Crore \n"
      "over the previous three financial years (FY 2022-23, \n2023-24, 2024-25), from IT / software / systems-\n"
      "integration services. \n \nOne (1) project of value not less than INR 6 \n")
P6 = ("#\nCriteria\nCrore, or two projects. \n2 \nCertification \nThe bidder must hold a valid ISO/IEC 27001 certificate. \n"
      "4.2 Technical\nOnly bidders scoring at least seventy (75) marks qualify. Selection is Least Cost Selection (L1).\n"
      "1 \nYears in operation \nMax Marks: 10 \n5 to 7 years = 7 marks; >7 years = 10 marks \n")
P2 = ("1.2 Important Dates\n2 \nStart date of bid submission\n07.10.2026 from 05:00 PM\n3\nLast date for submission of "
      "pre-bid queries\n13.10.2026 till 5:00 PM\n5\nTender Fee INR 10,000/- (Rupees Ten Thousand only)\n9 \n"
      "Last date (deadline) for submission of bids\n28.10.2026 till 5:00 PM\n10\nOpening of General & Technical Bids\n"
      "30.10.2026 at 5:00 PM\n")
EXT1 = ("[Date extension notice published 29-10-2026 on eProc 2.0]\nDate Schedule: Bid Submission Start Date 07-10-2026 "
        "05:30 PM Bid Submission Due Date 11-11-2026 05:00 PM Bid Open Date 13-11-2026 05:00 PM")
EXT2 = EXT1.replace("29-10-2026", "10-11-2026").replace("11-11-2026", "11-12-2026").replace("13-11-2026", "14-12-2026")


def _sources(base_methods=None):
    methods = base_methods or {}
    base = [{"file": "rfp.pdf", "page": n, "text": t, "typed": "" if n in methods else t,
             "method": methods.get(n, "digital")} for n, t in ((2, P2), (5, P5), (6, P6))]
    am = [("ext-1.txt", [{"file": "ext-1.txt", "page": 1, "text": EXT1, "typed": EXT1, "method": "digital"}]),
          ("ext-2.txt", [{"file": "ext-2.txt", "page": 1, "text": EXT2, "typed": EXT2, "method": "digital"}])]
    return Sources(base, am)


def _rubric(**over):
    r = {
        "tender_meta": {"title": "T", "original_submission_date": "28.10.2026", "final_submission_date": "11.12.2026 17:00",
                        "final_bid_open_date": "14.12.2026"},
        "evaluation_method": {"type": "L1", "min_technical_score": 75, "total_technical_marks": 10},
        "corrigenda_changes": [
            {"source_file": "ext-1.txt", "before": "28.10.2026", "after": "11-11-2026", "impact": "date"},
            {"source_file": "ext-1.txt", "before": "30.10.2026", "after": "13-11-2026", "impact": "date"},
            {"source_file": "ext-2.txt", "before": "11.11.2026", "after": "11-12-2026", "impact": "date"},
            {"source_file": "ext-2.txt", "before": "13.11.2026", "after": "14-12-2026", "impact": "date"},
        ],
        "ambiguities": [],
        "pq_criteria": [
            {"id": "PQ-1", "rfp_sl_no": "1", "rfp_page": "p.5",
             "source_quote": "Minimum average annual turnover of INR 20 Crore over the previous three financial years",
             "numeric_rule": {"min_value": 20, "unit": "INR_Cr", "years": ["2022-23", "2024-25"]}},
            {"id": "PQ-2", "rfp_sl_no": "2", "rfp_page": "p.6",
             "source_quote": "The bidder must hold a valid ISO/IEC 27001 certificate."},
        ],
        "tq_criteria": [
            {"id": "TQ-1", "rfp_sl_no": "1", "rfp_page": "p.6", "max_marks": 10, "source_quote": "Years in operation",
             "description": "5 to 7 years = 7 marks; >7 years = 10 marks",
             "slabs": [{"label": "5 to 7 years", "marks": 7}, {"label": ">7 years", "marks": 10}]},
        ],
    }
    r.update(over)
    return r


def _run(r, sources=None):
    r = normalise(r)
    return r, validate(r, sources or _sources())


def _msgs(v, check=None):
    return [w["message"] for w in v["warnings"] if check is None or w["check"] == check]


def test_clean_rubric_passes_with_no_evidence_or_date_warnings():
    r, v = _run(_rubric())
    assert v["status"] == "complete"
    assert [w for w in v["warnings"] if w["check"] not in ("ambiguity",)] == []
    assert {x["id"]: x["evidence_status"] for x in v["rows"]} == {
        "PQ-1": "found_on_cited_page", "PQ-2": "found_on_cited_page", "TQ-1": "found_on_cited_page"}


def test_a_wrong_page_is_corrected_from_where_the_text_is():
    r = _rubric()
    r["pq_criteria"][1]["rfp_page"] = "p.5"
    r, v = _run(r)
    pq2 = r["pq_criteria"][1]
    assert pq2["rfp_page"] == "p.6" and pq2["page_cited_by_model"] == "p.5"
    assert any("PQ-2: model cited p.5, but the text is on p.6" in m for m in _msgs(v, "evidence_page"))
    assert pq2["verification_status"] == "mechanically_verified"


def test_text_split_over_a_page_break_with_bullets_and_line_break_hyphens():
    q = "systems-integration services. One (1) project of value not less than INR 6 Crore, or two projects."
    locs = find_text(q, _sources().base)
    assert [[p.page for p in loc] for loc in locs] == [[5, 6]]
    assert norm("e- governance  apps") == "e-governance apps"


def test_text_not_found_is_flagged_for_review_never_accepted():
    r = _rubric()
    r["pq_criteria"][0]["source_quote"] = "Minimum average annual turnover of INR 25 Crore over the last five years"
    r["pq_criteria"][0]["requirement"] = "Turnover of 25 crore"
    r, v = _run(r)
    row = next(x for x in v["rows"] if x["id"] == "PQ-1")
    assert row["evidence_status"] == "not_found_in_source" and row["verification_status"] == "source_mismatch"
    assert r["pq_criteria"][0]["needs_review"] is True and "PQ-1" in v["rows_needing_review"]


def test_ocr_page_evidence_needs_visual_verification():
    r, v = _run(_rubric(), _sources({5: "read2"}))
    row = next(x for x in v["rows"] if x["id"] == "PQ-1")
    assert row["verification_status"] == "visual_source_verification_required"


def test_number_matching_skips_year_ranges_dates_and_decimals():
    from backend.app.rubric.validate import number_in

    assert not number_in(25, norm("fy 2024-25 and 28.10.2026 and 7.5 marks"))
    assert not number_in(28, norm("28.10.2026")) and not number_in(7, norm("7.5 marks"))
    assert number_in(7.5, norm("7.5 marks")) and number_in(1500000, norm("inr 15,00,000/-")) and number_in(20, norm("20 crore"))


def test_numbers_not_in_the_source_are_warned():
    r = _rubric()
    r["tq_criteria"][0]["slabs"][1]["marks"] = 9
    r["pq_criteria"][0]["numeric_rule"]["min_value"] = 25
    r["pq_criteria"][0]["numeric_rule"]["years"] = ["2021-22", "2024-25"]
    r["tq_criteria"][0]["max_marks"] = 10
    r, v = _run(r)
    msgs = _msgs(v, "value_not_in_source")
    assert "TQ-1: slab 2 marks = 9 not found in the row's source text" in msgs
    assert "PQ-1: numeric_rule.min_value = 25 not found in the row's source text" in msgs
    assert "PQ-1: year 2021-22 not found in the row's source text" in msgs
    assert not any("year 2024-25" in m for m in msgs)


def test_completeness_check_groups_split_rows_and_blocks_on_wrong_totals():
    r = _rubric()
    r["evaluation_method"]["total_technical_marks"] = 10
    r["tq_criteria"] = [dict(r["tq_criteria"][0], id="TQ-1a", max_marks=6), dict(r["tq_criteria"][0], id="TQ-1b", max_marks=4)]
    assert rubric_problem(normalise(copy.deepcopy(r))) == ""
    r["tq_criteria"][1]["max_marks"] = 3
    r, v = _run(r)
    assert v["status"] == "incomplete" and v["completeness_problem"] == "technical rows add up to 9 but the tender's total is 10"
    assert any(w["severity"] == "blocking" for w in v["warnings"])
    assert rubric_problem({"tender_meta": {"title": "x"}, "pq_criteria": []}) == "no eligibility criteria found"
    assert rubric_problem({"tender_meta": {"t": 1}, "pq_criteria": [{}], "evaluation_method": {"type": "QCBS"}}) == \
        "QCBS tender but no technical scoring rows"


def test_l1_weights_formula_and_normalisation_are_cleared_and_noted():
    r = _rubric()
    r["evaluation_method"].update(technical_weight=1.0, commercial_weight=0.0, normalize_technical=True,
                                  commercial_formula="lowest_quote / bidder_quote * 100")
    r, v = _run(r)
    em = r["evaluation_method"]
    assert (em["technical_weight"], em["commercial_weight"], em["commercial_formula"], em["normalize_technical"]) == (None,) * 4
    assert em["cleared_by_validation"]["technical_weight"] == 1.0
    assert any("cleared weights" in m for m in _msgs(v, "method"))


def test_qcbs_weights_normalised_and_method_checked_against_the_tender():
    em = normalise({"evaluation_method": {"type": "QCBS", "technical_weight": 70, "commercial_weight": 30}})["evaluation_method"]
    assert (em["technical_weight"], em["commercial_weight"], em["normalize_technical"]) == (0.7, 0.3, True)
    em = normalise({"evaluation_method": {"type": "QCBS"}})["evaluation_method"]
    assert em["technical_weight"] is None  # no weights stated: none invented
    r = _rubric()
    r["evaluation_method"] = {"type": "QCBS", "technical_weight": 0.7, "commercial_weight": 0.3, "total_technical_marks": 10}
    r, v = _run(r)
    assert any("QCBS is not stated" in m for m in _msgs(v, "method"))


def test_amendment_chain_missing_steps_and_wrong_before_are_flagged():
    r = _rubric()
    r["corrigenda_changes"] = [c for c in r["corrigenda_changes"] if "13-11" not in c["after"]]
    r["corrigenda_changes"][-1]["before"] = "30.10.2026"  # skips the 13.11 step
    r, v = _run(r)
    assert "missing change entry: bid opening date 30.10.2026 -> 13.11.2026 set by ext-1.txt" in _msgs(v, "amendment_missing_change")
    assert any("'before' should be 13.11.2026" in m for m in _msgs(v, "amendment_change"))
    assert v["key_dates"]["opening"] == [{"source": "base RFP", "date": "30.10.2026"},
                                         {"source": "ext-1.txt", "date": "13.11.2026"},
                                         {"source": "ext-2.txt", "date": "14.12.2026"}]


def test_change_values_must_be_in_the_documents_and_invented_changes_are_flagged():
    r = _rubric()
    r["corrigenda_changes"].append({"source_file": "ext-2.txt", "before": "INR 20 Crore", "after": "INR 15 Crore turnover",
                                    "impact": "eligibility"})
    r["corrigenda_changes"].append({"source_file": "ext-9.pdf", "before": "x", "after": "y", "impact": "date"})
    r["corrigenda_changes"][0]["after"] = "12-11-2026"
    r, v = _run(r)
    msgs = _msgs(v, "amendment_change")
    assert any("'after' value is not in ext-1.txt" in m for m in msgs)
    assert any("eligibility change that ext-2.txt does not actually contain" in m for m in msgs)
    assert any("cites a file that is not an uploaded amendment" in m for m in msgs)


def test_final_dates_must_match_the_latest_amendment():
    r = _rubric()
    r["tender_meta"]["final_submission_date"] = "11.11.2026"
    r, v = _run(r)
    # exact evidence (ext-2's labelled schedule AND its recorded change give 11.12.2026; extensions only move dates
    # later): the final date is corrected, the model's value kept and the correction reported
    assert r["tender_meta"]["final_submission_date"] == "11-12-2026"
    assert r["tender_meta"]["final_submission_date_by_model"] == "11.11.2026"
    assert v["corrections"]["final_date_from_amendment"] == 1
    assert any("final_submission_date set to '11-12-2026': the latest amendment setting it (ext-2.txt) gives 11.12.2026"
               in m for m in _msgs(v, "final_dates"))
    # without a recorded change carrying the date there is no exact evidence: warned about, never rewritten
    r = _rubric()
    r["tender_meta"]["final_submission_date"] = "11.11.2026"
    r["corrigenda_changes"] = [c for c in r["corrigenda_changes"] if c["after"] != "11-12-2026"]
    r, v = _run(r)
    assert r["tender_meta"]["final_submission_date"] == "11.11.2026"
    assert any("final_submission_date is '11.11.2026', but the latest amendment setting it (ext-2.txt) gives 11.12.2026"
               in m for m in _msgs(v, "final_dates"))


def test_original_deadline_must_be_on_a_deadline_line():
    r = _rubric()
    r["tender_meta"]["original_submission_date"] = "07.10.2026"
    r, v = _run(r)
    assert any("'07.10.2026' is not on a last-date / deadline line of the RFP (it appears as: start); "
               "the RFP's deadline line gives 28.10.2026" in m for m in _msgs(v, "key_dates"))
    assert schedule(P2) == {"start": [__import__("datetime").date(2026, 10, 7)],
                            "prebid": [__import__("datetime").date(2026, 10, 13)],
                            "submission": [__import__("datetime").date(2026, 10, 28)],
                            "opening": [__import__("datetime").date(2026, 10, 30)]}


def test_number_words_disagreeing_with_digits_become_ambiguities():
    assert words_to_number("seventy") == 70 and words_to_number("one hundred and twenty-five") == 125
    assert words_to_number("fifteen lakh") == 1_500_000
    conflicts = number_word_conflicts(P6)
    assert len(conflicts) == 1 and conflicts[0][0] == "seventy (75)"
    assert number_word_conflicts("five (5) years and INR 10,000/- (Rupees Ten Thousand only)") == []
    assert number_word_conflicts("INR 15,00,000/- (Rupees Fifteen Thousand only)")
    r, v = _run(_rubric())
    added = [a for a in r["ambiguities"] if a["origin"] == "validation"]
    assert len(added) == 1 and added[0]["page"] == "p.6" and "seventy (75)" in added[0]["quote"]


def test_model_ambiguity_is_confirmed_not_duplicated_and_rewritten_wording_is_warned():
    r = _rubric(ambiguities=[{"page": "p.6", "quote": "at least seventy (75) marks", "issue": "70 vs 75"}])
    r["evaluation_method"]["summary_rule"] = "Bidders scoring at least seventy-five (75) marks qualify"
    r, v = _run(r)
    assert len(r["ambiguities"]) == 1 and r["ambiguities"][0]["confirmed_by_validation"] is True
    assert any("'seventy-five (75)' does not appear in the tender" in m for m in _msgs(v, "rewritten_wording"))


def test_normalise_renames_duplicate_ids_and_records_notes():
    r = normalise({"tender_meta": {}, "pq_criteria": [{"id": "PQ-1"}, {"id": "PQ-1"}], "tq_criteria": [{"max_marks": "5 marks"}]})
    assert [c["id"] for c in r["pq_criteria"]] == ["PQ-1", "PQ-2"] and r["tq_criteria"][0]["max_marks"] == 5.0
    assert any("renamed" in n for n in r["normalisation_notes"])


def test_relaxed_match_ignores_only_punctuation_between_words():
    from backend.app.rubric.validate import relax

    src = _sources().base
    # the model joined the table cells with '. ' and '; ' - same words, same order: found (second tier)
    assert find_text("Years in operation. Max Marks: 10. 5 to 7 years = 7 marks; >7 years = 10 marks", src) == []
    assert [[p.page for p in loc] for loc in find_text(
        "Years in operation. Max Marks: 10. 5 to 7 years = 7 marks; >7 years = 10 marks", src, relaxed=True)] == [[6]]
    # punctuation inside a token is kept and different words are not matched
    assert relax("2.5 marks; FY 2022-23, BE/B.Tech.") == "2.5 marks fy 2022-23 be/b.tech"
    assert find_text("Max Marks: 1.0 5 to 7 years = 7 marks", src, relaxed=True) == []
    assert find_text("Years in operation. Max Marks: 12. 5 to 7 years = 7 marks", src, relaxed=True) == []
    r = _rubric()
    r["tq_criteria"][0]["source_quote"] = "Years in operation. Max Marks: 10. 5 to 7 years = 7 marks; >7 years = 10 marks"
    r, v = _run(r)
    row = next(x for x in v["rows"] if x["id"] == "TQ-1")
    assert row["evidence_status"] == "found_on_cited_page" and row["match"] == "words_ignoring_punctuation"
