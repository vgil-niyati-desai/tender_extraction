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
