"""Stage C: schema v2 (C1), no gap-filling prompts (C6), and the later phases. Mocked / offline only."""
from __future__ import annotations

from backend.app.rubric.extract import SECTION_INSTRUCTIONS, SECTION_KEYS
from backend.app.rubric.normalise import normalise
from backend.app.rubric.prompt import SCHEMA_HINT
from test_rubric_validate import _rubric, _run


def test_c1_schema_v2_is_in_the_prompt_and_details_owns_contract_terms():
    for field in ('"stage"', '"category"', '"applies_to_bidder_type"', '"alternatives"', '"formula"', '"personnel"',
                  '"equipment"', '"certifications"', '"lots"', '"envelopes"', '"price_preferences"', '"jv_rules"',
                  '"contract_terms"', '"bid_security"', '"qualitative"'):
        assert field in SCHEMA_HINT, field
    assert "contract_terms" in SECTION_KEYS["details"] and "contract_terms" in SECTION_INSTRUCTIONS["details"]
    assert "only the values of this tender's package" in SECTION_INSTRUCTIONS["details"]


def test_c1_normalise_gives_v2_fields_one_form():
    r = normalise({"pq_criteria": [{"id": "PQ-1", "applies_to_bidder_type": "manufacturer / importer",
                                    "personnel": {"role": "Engineer"}, "Stage": None, "status": "Not Applicable"},
                                   {"id": "PQ-2", "stage": "Post-Award"}],
                   "contract_terms": "none"})
    a, b = r["pq_criteria"]
    assert a["stage"] == "bid" and a["status"] == "not_applicable"
    assert a["applies_to_bidder_type"] == ["manufacturer", "importer"] and a["personnel"] == [{"role": "Engineer"}]
    assert b["stage"] == "post_award" and b["status"] == "active" and r["contract_terms"] == {}


def test_c1_threshold_alternatives_are_checked_against_the_source():
    r = _rubric()
    r["pq_criteria"][0]["numeric_rule"]["alternatives"] = [{"count": 3, "pct_of_estimate": 40, "unit": "%"}]
    r, v = _run(r)
    assert any("alternative 1 pct_of_estimate = 40 not found" in w["message"] for w in v["warnings"])


def test_c6_no_prompt_asks_the_model_to_fill_a_gap():
    import backend.app.rubric.extract as ex
    import backend.app.rubric.pipeline as pl

    src = open(ex.__file__).read() + open(pl.__file__).read()
    assert "rubric_targeted_retry" not in src and "rubric_validation_retry" not in src and "repair(" not in src


# C2 / C3 ------------------------------------------------------------------------------------------------------------

import json  # noqa: E402

from backend.app.rubric.harvest import candidates, file_roles, harvest, merge_rows, segment  # noqa: E402
from rubric_helpers import Recorder, completion, make_settings  # noqa: E402

ITB = ("1.3 Eligible Bidders\n1.3.1 A Bidder shall be a registered contractor of Kerala PWD with valid registration.\n"
       "1.3.2 The bidders shall have valid GST registration.\n3.5 Bid Validity\n3.5.1 Bids shall remain valid for 60 days.\n"
       "5.1 Bid Opening\n5.1.1 Bids shall be opened on the specified date by the tender inviting authority.\n"
       "7.1 The successful Bidder shall furnish a performance guarantee of 5% within 15 days of award.\n")


def _pages():
    return [{"file": "sbd.pdf", "page": 8, "text": ITB, "typed": ITB, "method": "digital"}]


def test_c3_segmentation_and_prefilter():
    cl = segment(_pages())
    assert [c.id for c in cl] == ["1.3", "1.3.1", "1.3.2", "3.5", "3.5.1", "5.1", "5.1.1", "7.1"]
    assert cl[1].heading == "Eligible Bidders" and cl[1].pages == [8]
    ids = [c.id for c in candidates(cl)]
    assert "1.3.1" in ids and "1.3.2" in ids and "3.5" not in ids  # a bare heading is not a requirement


def test_c3_harvest_classifies_then_structures_only_the_given_clauses():
    def script(body, i):
        user = body["messages"][1]["content"]
        if body["messages"][0]["content"].startswith("You classify"):
            stages = {"1.3.1": "bid", "1.3.2": "bid", "3.5.1": "submission", "5.1.1": "none", "7.1": "post_award"}
            return completion(json.dumps({"clauses": [{"id": k, "stage": v} for k, v in stages.items()]}))
        assert "[1.3.1 | sbd.pdf p.8 | stage: bid]" in user and "7.1" not in user.split("CLAUSES:")[1]
        return completion(json.dumps({"pq_criteria": [
            {"rfp_sl_no": "1.3.1", "title": "Registered contractor", "stage": "bid", "category": "registration_class",
             "requirement": "A Bidder shall be a registered contractor of Kerala PWD with valid registration."},
            {"rfp_sl_no": "1.3.2", "title": "GST", "stage": "bid", "category": "tax_registration",
             "requirement": "The bidders shall have valid GST registration."},
            {"rfp_sl_no": "3.5.1", "title": "Bid validity 60 days", "stage": "submission",
             "requirement": "Bids shall remain valid for 60 days."}]}))

    rec = Recorder(script)
    cfg = make_settings()
    with rec.gateway(cfg) as gw:
        h = harvest(_pages(), gw, cfg)
    assert h.by_stage == {"bid": 2, "submission": 1, "none": 1, "post_award": 1}
    assert [r["rfp_sl_no"] for r in h.rows] == ["1.3.1", "1.3.2", "3.5.1"] and all(r["harvested"] for r in h.rows)
    assert h.calls == 2


def test_c3_merge_keeps_table_rows_and_adds_only_new_requirements():
    table = [{"id": "PQ-1", "rfp_sl_no": "2", "requirement": "The bidders shall have valid GST registration and PAN.",
              "rfp_page": "p.8"}]
    harvested = [{"rfp_sl_no": "1.3.2", "requirement": "The bidders shall have valid GST registration.",
                  "category": "tax_registration", "rfp_page": "p.8"},
                 {"rfp_sl_no": "1.3.1", "requirement": "A Bidder shall be a registered contractor of Kerala PWD.",
                  "rfp_page": "p.8", "stage": "bid"}]
    rows, dup = merge_rows(table, harvested)
    assert dup == 1 and len(rows) == 2 and rows[0]["category"] == "tax_registration"
    assert rows[1]["id"] == "PQ-H2" and rows[1]["rfp_sl_no"] == "1.3.1"


def test_c2_file_roles_from_one_question():
    rec = Recorder([completion(json.dumps({"files": [{"name": "corr.pdf", "role": "amendment"},
                                                     {"name": "nit.html", "role": "notice"},
                                                     {"name": "x.pdf", "role": "something-else"}]}))])
    cfg = make_settings()
    files = [(n, [{"text": "text of " + n}]) for n in ("corr.pdf", "nit.html", "x.pdf")]
    with rec.gateway(cfg) as gw:
        roles = file_roles(files, ["rfp.pdf"], gw, cfg)
    assert roles == {"corr.pdf": "amendment", "nit.html": "notice"} and len(rec.requests) == 1


# ---- C4: pre-bid reply / corrigendum tables row by row ----

def test_c4_table_rows_from_ocr_html():
    from backend.app.rubric.qa import table_rows

    page = {"page": 3, "text": "<table><tr><th>Clause</th><th>Query</th><th>Reply</th></tr>"
                               "<tr><td>5.2</td><td>Reduce turnover</td><td>No change</td></tr>"
                               "<tr><td></td><td>only one cell</td><td></td></tr></table>"}
    rows = table_rows([page])
    assert [r["cells"] for r in rows] == [["Clause", "Query", "Reply"], ["5.2", "Reduce turnover", "No change"]]
    assert rows[0]["page"] == 3


def test_c4_only_amendment_rows_become_changes():
    from types import SimpleNamespace

    from backend.app.rubric.qa import classify_rows

    sent = []

    class GW:
        def chat(self, **kw):
            sent.append(kw)
            return SimpleNamespace(finish_reason="stop", content=json.dumps({"rows": [
                {"n": 1, "class": "no_change"},
                {"n": 2, "class": "clarification"},
                {"n": 3, "class": "amendment", "clause_ref": "5.3", "before": "Rs 10 crore", "after": "Rs 8 crore",
                 "impact": "eligibility"}]}))

    rows = [{"page": 1, "cells": ["Clause", "Query", "Reply"]}] + [
        {"page": 2, "cells": [f"5.{i}", "q", "r"]} for i in (1, 2, 3)]
    res = classify_rows("Prebid.pdf", rows, GW(), None)
    assert res.calls == 1 and res.rows == 4
    assert res.by_class == {"no_change": 1, "clarification": 1, "amendment": 1}
    assert res.changes == [{"source_file": "Prebid.pdf", "clause_ref": "5.3", "before": "Rs 10 crore",
                            "after": "Rs 8 crore", "impact": "eligibility", "page": "p.2", "extracted_by": "qa_rows"}]
    assert "HEADER: Clause | Query | Reply" in sent[0]["messages"][1]["content"]


def test_c4_apply_changes_only_to_one_named_row():
    from backend.app.rubric.qa import apply_changes

    long_after = "The bidder shall have an average annual turnover of Rs 8 crore in the last three financial years."
    rubric = {"pq_criteria": [{"rfp_sl_no": "5.3", "requirement": "Turnover Rs 10 crore"},
                              {"rfp_sl_no": "5.4", "requirement": "Experience"},
                              {"rfp_sl_no": "6.1", "requirement": "A"}, {"rfp_sl_no": "6.1", "requirement": "B"}],
              "corrigenda_changes": [
                  {"clause_ref": "Clause 5.3", "after": long_after, "impact": "eligibility", "source_file": "C1.pdf"},
                  {"clause_ref": "5.4", "after": "5 years", "impact": "eligibility", "source_file": "C1.pdf"},
                  {"clause_ref": "6.1", "after": long_after, "impact": "eligibility", "source_file": "C1.pdf"},
                  {"clause_ref": "5.4", "after": long_after, "impact": "date", "source_file": "C1.pdf"}]}
    assert apply_changes(rubric) == 2
    r53, r54, a, b = rubric["pq_criteria"]
    assert r53["requirement"] == long_after and r53["requirement_before"] == "Turnover Rs 10 crore"
    assert r53["amended_by"] == "C1.pdf"
    assert r54["requirement"] == "Experience" and r54["amendment_text"] == "5 years" and "amended_by" not in r54
    assert "amendment_text" not in a and "amendment_text" not in b  # ambiguous target: left alone
