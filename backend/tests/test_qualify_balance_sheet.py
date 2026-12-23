"""A damaged figure on a scanned balance sheet: read from the section's own lines only when the sheet balances with it."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.balance import balance_sheet
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.policy import MEETS, PARTIAL, UTV

from backend.tests.test_qualify_pq_fixes import _pms

BID = date(2026, 9, 10)
CRIT = {"id": "A", "requirement": "The tenderer must possess liquid assets of not less than Rs. 2.00 Crore. Current Assets "
        "less Current Liabilities shall be taken.", "evidence_required": "Audited financial statements"}


def sheet(ca="900.00", stock="100.00", cl="300.00", cash="500.00", year="2026") -> str:
    """Equity 1,000 + long-term 200 + current liabilities 300 = fixed assets 600 + current assets 900."""
    return f"""EXAMPLE LIMITED
Balance Sheet for the Year Ended 31st March {year}
Fig in Rs. in Lakhs
SHAREHOLDERS' FUNDS
Share Capital
2.01
400.00
400.00
Reserves and Surplus
2.02
600.00
450.00
Sub-total
1,000.00
850.00
NON-CURRENT LIABILITIES
Long-Term Borrowings
2.03
200.00
150.00
Sub-total
200.00
150.00
CURRENT LIABILITIES
Trade Payables
2.04
120.00
80.00
Other Current Liabilities
2.05
180.00
170.00
Sub-total
{cl}
250.00
TOTAL EQUITY AND LIABILITIES
1,500.00
1,250.00
NON-CURRENT ASSETS
Tangible Assets
2.06
600.00
500.00
Sub-total
600.00
500.00
CURRENT ASSETS
Inventories
2.07
{stock}
50.00
Trade Receivables
2.08
300.00
300.00
Cash and Bank Balances
2.09
{cash}
400.00
Sub-total
{ca}
750.00
TOTAL ASSETS
1,500.00
1,250.00
"""


def _run(tmp_path, text):
    docs = [{"id": "fs", "document_type": "Financial Statement", "file_name": "Audited statements.pdf"}]
    ctx = Ctx(_pms(tmp_path, docs, {"fs": {1: text}}), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    return C.check_liquid_assets(ctx, CRIT, EvidenceBag("A"))[0]


@pytest.mark.parametrize("printed", ["400.00", "[9O0.00", "90.00", "[__"])
def test_damaged_current_assets_total_is_read_from_its_lines(tmp_path, printed):
    p = _run(tmp_path, sheet(ca=printed))
    assert p["verdict"] == MEETS, p["explanation"]
    assert "600.00 lakh" in p["explanation"] and "balances only with that figure" in p["explanation"]
    assert any("damaged in the scan" in r for r in p["needs_review"])


def test_damaged_line_leaves_the_printed_total_confirmed_by_the_balance():
    got = balance_sheet(sheet(cash="B00.00"))
    assert got["current_assets"]["value"] == 900 and got["current_assets"]["how"] == "printed, confirmed by the balance"


def test_undamaged_sheet_is_used_as_printed(tmp_path):
    p = _run(tmp_path, sheet())
    assert p["verdict"] == MEETS and "damaged" not in p["explanation"] and not p.get("needs_review")


def test_must_not_read_a_sheet_that_does_not_balance(tmp_path):
    # both the total and one of its lines are damaged: neither reading balances, so no figure is used
    assert balance_sheet(sheet(ca="400.00", stock="700.00")) is None
    assert _run(tmp_path, sheet(ca="400.00", stock="700.00"))["verdict"] == UTV


def test_must_not_pass_an_older_year_as_the_year_asked(tmp_path):
    p = _run(tmp_path, sheet(ca="400.00", year="2025"))
    assert p["verdict"] == PARTIAL and "2025-26" in p["explanation"]


def test_must_not_refute_the_condition_from_a_damaged_sheet(tmp_path):
    docs = [{"id": "fs", "document_type": "Financial Statement", "file_name": "Audited statements.pdf"}]
    ctx = Ctx(_pms(tmp_path, docs, {"fs": {1: sheet(ca="400.00")}}), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    crit = {**CRIT, "requirement": CRIT["requirement"].replace("2.00 Crore", "9.00 Crore")}
    assert C.check_liquid_assets(ctx, crit, EvidenceBag("A"))[0]["verdict"] == UTV


def test_a_figure_misread_in_line_and_total_alike_is_flagged(tmp_path):
    p = _run(tmp_path, sheet(ca="1,000.00", stock="200.00"))  # both 100 too high: they agree, the sheet does not
    assert p["verdict"] == MEETS and "100.00 off balance" in p["explanation"] and p["needs_review"]


def test_must_not_meet_an_amount_inside_the_difference(tmp_path):
    docs = [{"id": "fs", "document_type": "Financial Statement", "file_name": "Audited statements.pdf"}]
    ctx = Ctx(_pms(tmp_path, docs, {"fs": {1: sheet(ca="1,000.00", stock="200.00")}}), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    crit = {**CRIT, "requirement": CRIT["requirement"].replace("2.00 Crore", "6.50 Crore")}
    assert C.check_liquid_assets(ctx, crit, EvidenceBag("A"))[0]["verdict"] == UTV
