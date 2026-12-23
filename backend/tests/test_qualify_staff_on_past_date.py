"""Staff on a past bid date with only later EPF returns on file: a later return that lists enough members supports the
count (Partially Meets), never proves or refutes it."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.policy import MEETS, PARTIAL, UTV

from backend.tests.test_qualify_pq_fixes import _pms


def _run(tmp_path, text, bid, members=120, month="Mar 2026", register=300):
    docs = [{"id": "e", "document_type": "PF Return (ECR)", "issue_date": "2026-04-14",
             "file_name": f"EPF ECR return, wage month {month} ({members} members).pdf"}]
    pms = _pms(tmp_path, docs, {})
    real = pms.get
    pms.get = lambda cmd, **a: {"by_company": [["VGIL", register]]} if cmd == "staff_stats" else real(cmd, **a)
    ctx = Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), bid, {})
    return C.check_personnel(ctx, {"id": "A", "requirement": text}, EvidenceBag("A"))[0]


@pytest.mark.parametrize("text, bid", [
    ("The agency must have 80 employees on its payroll on the bid due date.", date(2025, 11, 20)),
    ("Minimum 100 technically qualified staff on the rolls of the firm on the date of submission.", date(2025, 8, 5)),
    ("At least 60 IT professionals on the payroll of the company as on the last date of bid submission.", date(2026, 2, 10)),
])
def test_later_return_with_enough_members_is_partial(tmp_path, text, bid):
    p = _run(tmp_path, text, bid)
    assert p["verdict"] == PARTIAL and "after the bid date" in p["explanation"] and p["needs_review"] and p["fixable"]


def test_return_on_or_before_the_date_still_proves_it(tmp_path):
    assert _run(tmp_path, "The agency must have 80 employees on its payroll.", date(2026, 5, 1))["verdict"] == MEETS


def test_must_not_support_a_count_the_later_return_does_not_reach(tmp_path):
    assert _run(tmp_path, "The agency must have 200 employees on its payroll.", date(2025, 11, 20))["verdict"] == UTV


def test_must_not_use_a_return_from_more_than_a_year_later(tmp_path):
    assert _run(tmp_path, "The agency must have 80 employees on its payroll.", date(2024, 9, 12))["verdict"] == UTV


@pytest.mark.parametrize("text, bid, missing", [
    ("The agency must have 80 employees on its payroll on the bid due date.", date(2025, 11, 20), "Oct 2025"),
    ("The agency must have 80 employees on its payroll on the bid due date.", date(2026, 1, 4), "Dec 2025"),
    ("At least 80 employees on the payroll; EPF ECR challan for January 2026 to be enclosed.", date(2026, 2, 10), "Jan 2026"),
])
def test_flag_says_the_return_is_later_and_names_the_missing_month(tmp_path, text, bid, missing):
    p = _run(tmp_path, text, bid)
    flag = p["needs_review"][0]
    assert p["verdict"] == PARTIAL and "Mar 2026" in flag and "is later than" in flag
    assert f"wage month {missing} is missing" in flag and missing in p["fixable"][0]
