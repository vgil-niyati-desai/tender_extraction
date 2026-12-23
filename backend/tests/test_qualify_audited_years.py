"""'Last three audited financial years' are the years that could be audited by the bid date: a year that ended less
than three months before the bid counts only when PMS holds its audited statement dated on or before the bid date.
Wording without 'audited' keeps the calendar rule (the last years completed before the bid)."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify import patterns as P
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.policy import DNM, MEETS
from backend.tests.test_qualify_pq_fixes import _pms

BID = date(2025, 4, 15)
AUDITED3 = "A bidder should have a minimum average annual turnover of at least Rs 25 crore in last three audited financial years."
CA = {"id": "ca", "document_type": "CA Certificate", "file_name": "CA turnover certificate.pdf", "issue_date": "2025-04-01"}
CA_PAGE = {"ca": {1: "CERTIFICATE OF TURNOVER\nFinancial Year | Turnover (Rs.)\n2020-21 | 50,00,00,000\n"
                    "2021-22 | 42,62,35,000\n2022-23 | 58,48,40,000\n2023-24 | 61,46,39,000\n2024-25 | 120,14,35,000\n"}}


def _statement(fy_end: int, issued=None, signed=None):
    d = {"id": f"fs{fy_end}", "document_type": "Financial Statement", "file_name": f"Financial Statement "
         f"{fy_end - 1}-{fy_end}.pdf", "issue_date": issued,
         "key_lines": [f"Profit and Loss for the year ended 31st March {fy_end}"]}
    if signed:
        d["dates_found"] = [{"date": signed, "page": 1, "context": f"FOR AND ON BEHALF OF Dated : {signed}"}]
    return d


def _ctx(tmp_path, docs=(), pages=None, bid=BID):
    return Ctx(_pms(tmp_path, list(docs), pages or {}), QualifyLLM(enabled=False, unguarded="test of the rules alone"), bid, {})


# ---------------------------------------------------------------- positives

@pytest.mark.parametrize("text", [
    AUDITED3,
    "Audited balance sheet and profit and loss account for the last three financial years • Earnings per share for "
    "the last three financial years",
    "Audited Balance Sheet of last three years",
])
def test_a_year_ended_two_weeks_before_the_bid_is_not_yet_audited(text):
    per = P.period(text, BID, financial=True)
    assert per["fys"] == ["2021-22", "2022-23", "2023-24"]
    assert per["not_yet_audited"] == "2024-25" and "could not yet be audited" in per["how"]


def test_an_audited_statement_dated_by_the_bid_keeps_the_just_ended_year():
    per = P.period(AUDITED3, BID, financial=True, audited_fys={"2024-25"})
    assert per["fys"] == ["2022-23", "2023-24", "2024-25"] and per["not_yet_audited"] is None
    assert "counts because its audited statement dated on or before the bid date is in PMS" in per["how"]


@pytest.mark.parametrize("bid, fys", [
    (date(2025, 4, 15), ["2021-22", "2022-23", "2023-24"]),  # two weeks after the year end: not auditable
    (date(2025, 6, 29), ["2021-22", "2022-23", "2023-24"]),
    (date(2025, 6, 30), ["2022-23", "2023-24", "2024-25"]),  # three months after 31 March: auditable
    (date(2025, 12, 1), ["2022-23", "2023-24", "2024-25"]),
])
def test_three_months_after_the_year_end_the_year_is_auditable(bid, fys):
    assert P.period(AUDITED3, bid, financial=True)["fys"] == fys


@pytest.mark.parametrize("bid, assumed", [(date(2024, 9, 12), True), (date(2024, 7, 1), True),
                                          (date(2024, 9, 30), False), (date(2024, 6, 1), False)])
def test_a_bid_three_to_six_months_after_the_year_end_assumes_the_audit(bid, assumed):
    assert P.audit_assumed(2024, bid) is assumed


@pytest.mark.parametrize("bid, fys", [(BID, ["2023-24"]), (date(2025, 12, 1), ["2024-25"])])
def test_the_last_audited_financial_report_is_the_latest_audited_year(bid, fys):
    per = P.period("The bidder should have a positive net worth as per the last audited financial report.", bid,
                   financial=True)
    assert per["fys"] == fys and per["n"] == 1


@pytest.mark.parametrize("docs, fys", [
    ([_statement(2025, issued="2025-04-10")], ["2022-23", "2023-24", "2024-25"]),  # dated before the bid
    ([_statement(2025, signed="10/04/2025")], ["2022-23", "2023-24", "2024-25"]),  # signed before the bid
    ([_statement(2025, issued="2025-06-12")], ["2021-22", "2022-23", "2023-24"]),  # audited after the bid
    ([_statement(2025)], ["2021-22", "2022-23", "2023-24"]),                       # undated
    ([_statement(2025, issued="2025-03-31")], ["2021-22", "2022-23", "2023-24"]),  # the year-end, not an audit date
])
def test_the_pms_statement_date_decides_the_just_ended_year(tmp_path, docs, fys):
    assert C.fy_period(_ctx(tmp_path, docs), AUDITED3)["fys"] == fys


def test_turnover_uses_the_audited_years_and_says_why(tmp_path):
    p = C.check_turnover(_ctx(tmp_path, [CA], CA_PAGE), {"id": "A", "requirement": AUDITED3}, EvidenceBag("A"))[0]
    assert p["verdict"] == MEETS and "FY 2021-22, 2022-23, 2023-24" in p["part"]
    assert "FY 2024-25 ended 31.03.2025, less than three months before the bid" in p["explanation"]


def test_the_year_left_out_is_shown_for_review_when_it_would_change_the_verdict(tmp_path):
    req = "A bidder should have a minimum average annual turnover of at least Rs 70 crore in last three audited financial years."
    p = C.check_turnover(_ctx(tmp_path, [CA], CA_PAGE), {"id": "A", "requirement": req}, EvidenceBag("A"))[0]
    assert p["verdict"] == DNM and "FY 2021-22, 2022-23, 2023-24" in p["part"]
    assert any("if FY 2024-25 was audited by the bid date" in r and "Meets" in r for r in p["needs_review"])


def test_net_worth_and_financial_documents_take_the_same_years(tmp_path):
    ctx = _ctx(tmp_path)
    nw = C.check_net_worth(ctx, {"id": "N", "requirement": "Positive net worth as per the last audited financial "
                                 "report."}, EvidenceBag("N"))[0]
    assert nw["part"].startswith("Net worth positive for FY 2023-24 ")
    fd = C.check_financial_documents(ctx, {"id": "F", "requirement": "Audited balance sheet and profit and loss "
                                           "account for the last three financial years."}, EvidenceBag("F"))[0]
    assert "FY 2021-22, 2022-23, 2023-24" in fd["part"]


# ---------------------------------------------------------------- must not change

@pytest.mark.parametrize("text, fys", [
    ("Average annual turnover of Rs 25 Cr in the last three financial years.", ["2022-23", "2023-24", "2024-25"]),
    ("Turnover of Rs 5 Cr in the last three financial years. Audited balance sheets to be enclosed.",
     ["2022-23", "2023-24", "2024-25"]),  # 'audited' in another sentence
    ("Turnover in the last three audited financial years as on 31.03.2025.", ["2022-23", "2023-24", "2024-25"]),
    ("Audited accounts for 2021-22, 2022-23 and 2023-24.", ["2021-22", "2022-23", "2023-24"]),
])
def test_wording_without_audited_years_from_the_bid_date_is_unchanged(text, fys):
    per = P.period(text, BID, financial=True)
    assert per["fys"] == fys and per["not_yet_audited"] is None


def test_a_non_financial_look_back_is_unchanged():
    per = P.period("experience of audited projects in the last 5 years", BID)
    assert per["fys"] == [] and per["start"] == date(2020, 4, 15)


def test_turnover_without_audited_keeps_the_calendar_years(tmp_path):
    req = "Average annual turnover of at least Rs 25 crore in the last three financial years."
    p = C.check_turnover(_ctx(tmp_path, [CA], CA_PAGE), {"id": "A", "requirement": req}, EvidenceBag("A"))[0]
    assert p["verdict"] == MEETS and "FY 2022-23, 2023-24, 2024-25" in p["part"] and not p.get("needs_review")


def test_net_worth_with_no_period_and_no_audited_keeps_three_calendar_years(tmp_path):
    nw = C.check_net_worth(_ctx(tmp_path), {"id": "N", "requirement": "The bidder should have positive net worth."},
                           EvidenceBag("N"))[0]
    assert nw["part"].startswith("Net worth positive for FY 2022-23, 2023-24, 2024-25 ")
