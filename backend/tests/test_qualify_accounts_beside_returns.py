"""Audited accounts asked beside tax returns are a part of their own; 'regular' filing shows late returns for review."""
from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.context import Ctx
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.pipeline import evaluate
from backend.app.qualify.policy import MEETS, PARTIAL

from backend.tests.test_qualify_pq_fixes import _pms

ACK = "INDIAN INCOME TAX RETURN ACKNOWLEDGEMENT\nAssessment\nYear\n{ay}\nForm Number\nITR-6\nFiled u/s\n{how}"
TEXTS = ["Bidder should regularly file returns. Income tax returns and audited accounts for FY 2023-24 and 2024-25 to be submitted.",
         "Regular filing of ITRs is required: copies of ITRs and audited financial statements for FY 2023-24 and 2024-25.",
         "The firm must be regular in income tax returns; audited balance sheets for FY 2023-24 and 2024-25 shall be enclosed with the ITR."]


def _run(tmp_path, text, accounts=True):
    docs = [{"id": f"r{y}", "document_type": "Income Tax Return", "file_name": f"ITR {y}.pdf"} for y in (2024, 2025)]
    pages = {f"r{y}": {1: ACK.format(ay=f"{y}-{str(y + 1)[2:]}", how="139(1)-On or before due date" if y == 2024 else
                                     "139(4)-After due date")} for y in (2024, 2025)}
    if accounts:
        docs += [{"id": f"f{y}", "document_type": "Financial Statement", "file_name": f"FS {y}.pdf"} for y in (2024, 2025)]
        pages |= {f"f{y}": {1: f"Balance Sheet for the year ended 31st March {y}"} for y in (2024, 2025)}
    ctx = Ctx(_pms(tmp_path, docs, pages), QualifyLLM(enabled=False, unguarded="test of the rules alone"), date(2026, 6, 1), {})
    return evaluate(ctx, {"id": "A", "title": "Returns", "category": "tax_registration", "requirement": text})


@pytest.mark.parametrize("text", TEXTS)
def test_accounts_are_checked_beside_the_returns(tmp_path, text):
    r = _run(tmp_path, text)
    assert r["verdict"] == MEETS and [p["check_type"] for p in r["parts"] if not p.get("formality")] == ["tax_registration", "financial_documents"]
    assert any("After due date" in x for x in r["review_reasons"])


def test_must_not_be_met_without_the_accounts(tmp_path):
    assert _run(tmp_path, TEXTS[0], accounts=False)["verdict"] == PARTIAL


def test_must_not_add_accounts_to_a_plain_returns_row():
    crit = {"id": "A", "category": "tax_registration", "requirement": "Copies of income tax returns for the last three years"}
    assert C.routed_types(crit, C.classify(crit)[0]) == ["tax_registration"]
