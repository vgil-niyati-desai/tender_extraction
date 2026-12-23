"""Certificates / a turnover share named only by the clause that lists them are read from the tender's own rows."""
from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.pipeline import evaluate
from backend.app.qualify.policy import MEETS, PARTIAL, UTV

from backend.tests.test_qualify_iso_lists import _page
from backend.tests.test_qualify_pq_fixes import _pms

ROWS = [{"id": "Q1", "category": "certification", "requirement": "Valid ISO 9001:2015 certificate"},
        {"id": "Q2", "category": "certification", "requirement": "Valid ISO/IEC 27001:2022 certificate"},
        {"id": "Q3", "category": "turnover", "requirement": "Average annual turnover of Rs 40 crore in FY 2023-24, 2024-25 and 2025-26",
         "numeric_rule": {"min_value": 40, "unit": "INR_Cr"}}]


def _ctx(tmp_path, held=("ISO 9001:2015", "ISO/IEC 27001:2022")):
    docs = [{"id": f"c{i}", "document_type": "ISO Certificate", "category": "Certifications", "file_name": f"{h.replace('/', '')}.pdf"}
            for i, h in enumerate(held)]
    ctx = Ctx(_pms(tmp_path, docs, {f"c{i}": {1: _page(h)} for i, h in enumerate(held)}), QualifyLLM(enabled=False, unguarded="test of the rules alone"),
              date(2026, 6, 1), {})
    ctx.rows = ROWS
    return ctx


@pytest.mark.parametrize("text", ["The quality and security certifications prescribed in Clause 4.1 shall be held by the lead member.",
                                  "The lead partner must itself hold the certificates listed in Section 3.",
                                  "Certificates specified under Annexure II are to be in the name of the prime bidder."])
def test_certificates_of_the_named_clause_are_checked(tmp_path, text):
    parts = C.check_certification(_ctx(tmp_path), {"id": "Q9", "requirement": text}, EvidenceBag("Q9"))
    assert [p["verdict"] for p in parts] == [MEETS, MEETS] and "as asked in Q1" in parts[0]["part"]


def test_must_not_pass_a_certificate_that_is_not_held(tmp_path):
    parts = C.check_certification(_ctx(tmp_path, held=("ISO 9001:2015",)), {"id": "Q9", "requirement":
                                  "The certifications prescribed in Clause 4.1 shall be held by the lead."}, EvidenceBag("Q9"))
    assert [p["verdict"] for p in parts] == [MEETS, UTV]


def test_must_not_meet_the_row_on_the_turnover_share_alone(tmp_path):
    ctx = _ctx(tmp_path)
    ctx.company_docs_of = lambda *t: []
    crit = {"id": "Q9", "category": "turnover", "requirement": "The lead shall meet not less than 60% of the average annual turnover "
            "requirement and 60% of each experience requirement."}
    parts = C.check_turnover(ctx, crit, EvidenceBag("Q9"))
    assert "2,400 lakh" in parts[0]["part"] and parts[-1]["unchecked_condition"]
