"""A dated proof made after the bid date cannot show a condition on the bid date: an income-tax return whose
acknowledgement prints a filing date after the bid is not counted (Partially Meets / Unable to Verify, never Meets),
and a CA certificate dated on or before the bid is preferred to a later one."""
from __future__ import annotations

from datetime import date

from backend.app.qualify import checks as C
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.policy import DNM, MEETS, PARTIAL, UTV

from backend.tests.test_qualify_pq_fixes import _pms

BID = date(2025, 10, 3)


def _ack(ay: str, filed: str) -> str:
    return (f"Acknowledgement Number:1234567890\nDate of filing : {filed}\nINDIAN INCOME TAX RETURN ACKNOWLEDGEMENT\n"
            f"Assessment\nYear\n{ay}\nPAN\nAAAAA0000A\nForm Number\nITR-6")


def _itr_ctx(tmp_path, acks):
    docs = [{"id": f"itr{i}", "document_type": "Income Tax Return", "file_name": f"ITR {ay}.pdf"}
            for i, (ay, _) in enumerate(acks)]
    pages = {f"itr{i}": {1: _ack(ay, filed)} for i, (ay, filed) in enumerate(acks)}
    return Ctx(_pms(tmp_path, docs, pages), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})


CRIT = {"id": "A", "requirement": "Income Tax Return Certificate for F.Y. 2022-23, 2023-24, 2024-25."}


def test_filing_date_is_read_from_the_acknowledgement():
    assert C.itr_filing_date(_ack("2025-26", "30-Dec-2025"))[0] == date(2025, 12, 30)
    assert C.itr_filing_date("Date of filing: 16/05/2024")[0] == date(2024, 5, 16)
    assert C.itr_filing_date("Assessment Year 2024-25") is None


def test_return_filed_after_the_bid_date_gives_partially_meets(tmp_path):
    ctx = _itr_ctx(tmp_path, [("2023-24", "16-May-2024"), ("2024-25", "30-Dec-2024"), ("2025-26", "30-Dec-2025")])
    p = C._itr_part(ctx, CRIT, EvidenceBag("A"))
    assert p["verdict"] == PARTIAL
    assert "2024-25 return filed on 2025-12-30, after the bid date 2025-10-03" in p["explanation"]


def test_only_late_returns_are_unable_to_verify_never_does_not_meet(tmp_path):
    ctx = _itr_ctx(tmp_path, [("2025-26", "30-Dec-2025")])
    crit = {"id": "A", "requirement": "Income Tax Return for F.Y. 2024-25."}
    p = C._itr_part(ctx, crit, EvidenceBag("A"))
    assert p["verdict"] == UTV and p["verdict"] != DNM and "after the bid date" in p["explanation"]


def test_must_not_change_returns_filed_on_or_before_the_bid_date(tmp_path):
    ctx = _itr_ctx(tmp_path, [("2023-24", "16-May-2024"), ("2024-25", "30-Dec-2024"), ("2025-26", "03-Oct-2025")])
    assert C._itr_part(ctx, CRIT, EvidenceBag("A"))["verdict"] == MEETS


def test_must_not_change_an_acknowledgement_with_no_filing_date(tmp_path):
    docs = [{"id": f"i{ay}", "document_type": "Income Tax Return", "file_name": "ITR.pdf"}
            for ay in ("2023-24", "2024-25", "2025-26")]
    pages = {f"i{ay}": {1: f"Assessment Year {ay}"} for ay in ("2023-24", "2024-25", "2025-26")}
    ctx = Ctx(_pms(tmp_path, docs, pages), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    assert C._itr_part(ctx, CRIT, EvidenceBag("A"))["verdict"] == MEETS


def test_a_return_filed_on_time_is_preferred_to_a_later_revised_one(tmp_path):
    ctx = _itr_ctx(tmp_path, [("2023-24", "16-May-2024"), ("2024-25", "30-Dec-2024"), ("2025-26", "30-Dec-2025"),
                              ("2025-26", "30-Sep-2025")])
    assert C._itr_part(ctx, CRIT, EvidenceBag("A"))["verdict"] == MEETS


def test_ca_certificate_dated_before_the_bid_is_preferred(tmp_path, monkeypatch):
    early = {"id": "early", "document_type": "CA Certificate", "file_name": "CA early.pdf", "issue_date": "2025-07-01"}
    late = {"id": "late", "document_type": "CA Certificate", "file_name": "CA late.pdf", "issue_date": "2026-05-13"}
    page = lambda k: {1: k + "\n" + "\n".join(f"{k} {fy}" for fy in ("2022-23", "2023-24", "2024-25"))}  # noqa: E731
    pages = {"early": page("early"), "late": page("late")}
    table = {"early": [{"fy": fy, "amount": 3e8, "quote": f"early {fy}"} for fy in ("2022-23", "2023-24", "2024-25")],
             "late": [{"fy": fy, "amount": 3e8, "quote": f"late {fy}"} for fy in ("2022-23", "2023-24", "2024-25")]}
    monkeypatch.setattr(C.P, "turnover_table", lambda text: table.get(text.split("\n")[0], []))
    crit = {"id": "A", "requirement": "Average annual turnover of INR 25 Crore for F.Y. 2022-23, 2023-24, 2024-25."}
    ctx = Ctx(_pms(tmp_path, [early, late], pages), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    p = C.check_turnover(ctx, crit, EvidenceBag("A"))[0]
    assert p["verdict"] == MEETS and "CA early.pdf" in p["explanation"]
    # with only the later certificate the figures are shown, but a paper dated after the bid proves no Meets: it is named with its date
    ctx2 = Ctx(_pms(tmp_path / "b", [late], {"late": page("late")}), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    p2 = C.check_turnover(ctx2, crit, EvidenceBag("B"))[0]
    assert p2["verdict"] == PARTIAL and "CA late.pdf (dated 2026-05-13)" in p2["explanation"]
