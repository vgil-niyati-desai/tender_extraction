"""What the development run of 24 December showed: passages of real development tenders that my rules misread."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmark"))
import read_terms  # noqa: E402
from backend.app.commercial import contradictions as con, flags  # noqa: E402
from backend.app.financial.checks import findings  # noqa: E402
from backend.app.rubric import commercial_financial as cf, term_words as w  # noqa: E402
from backend.app.rubric.gateway import CallResult, GatewayError  # noqa: E402
from test_commercial_financial_reading import _add, _page  # noqa: E402
from test_commercial_review import P, _one, _two  # noqa: E402


@pytest.mark.parametrize("topic,text,number,unit", [
    ("emd", "EMD: Rs. 10000/-.", 10000, "INR"), ("emd", "EMD Amount in ₹ 5,00,000", 500000, "INR"), ("emd", "ईएमड रािश/EMD Amount 9102614", 9102614, "INR"), ("tender_fee", "Process Fee Payable To 25000.00(INR)", 25000, "INR"),
    ("bid_validity", "Bid Validity(Days) 364", 364, "days"), ("bid_validity", "Bid Validity Period (in Days) 180", 180, "days"), ("bid_validity", "Bid Offer Validity (From End Date) 120 (Days)", 120, "days"),
    ("security_validity", "Duration of ePBG required (Months). 66", 66, "months"), ("contract_period", "Period of Completion/ Delivery Period (in months) 2.5", 2.5, "months")])
def test_a_figure_the_model_left_out_is_read_from_the_words(topic, text, number, unit):
    for given in ({}, {"number": number}, {"number": number, "unit": unit}):
        got = _one(text, topic=topic, **given)
        assert (got["number"], got["unit"]) == (number, unit) if given.get("unit") or not given else got["number"] == number, (given, got)


def test_two_figures_are_not_guessed():
    for topic, text in (("tender_fee", "Tender Fee in ₹ 1,000 Processing Fee in ₹ 1,300"), ("warranty", "Warranty of 1 year, extendable by 6 months"), ("performance_security", "between 5% and 10%"), ("liability", "limited to 100% of the contract value")):
        assert "number" not in _one(text, topic=topic)
    assert w.only(("%",), "5% (five percent), i.e. 5% of the value") == (5, "%")


def test_a_clause_read_whole_and_in_part_is_one_row():
    page = "CBS must deliver: ≥99.8% uptime, excluding scheduled maintenance"
    part = page.split(": ")[1]
    rows = [dict(topic="sla_uptime", page=1, text=t, number=99.8, unit="%") for t in (page, part)]
    assert [r["text"] for r in _add(rows, [_page(1, page)])[0]["commercial_terms"]] == [page]
    other = [rows[0], {**rows[1], "number": 99.9}]  # the part was read with another figure: it stays, for a person
    assert len(_add(other, [_page(1, page)])[0]["commercial_terms"]) == 2


@pytest.mark.parametrize("topic,a,b,va,vb", [
    ("sla_uptime", "Minimum uptime commitment for hosting services: 99.8% monthly.", "The total monthly downtime across systems and services must not exceed 0.2%", dict(number=99.8, unit="%"), dict(number=0.2, unit="%")),
    ("contract_period", "The agreement shall be valid for a period of five (5) years from the date of final Go-Live.", "All applications are fully deployed and made operational within four (4) months.", dict(number=5, unit="years"), dict(number=4, unit="months")),
    ("termination_default", "delayed by any reason of FM for a period exceeding 90 days, either party may terminate.", "terminate the Contract by giving a notice of 30 days", dict(number=90, unit="days"), dict(number=30, unit="days")),
    ("delay_damages", "Submission of SRS T + 15 days 0.1% of Implementation Cost per day of delay", "Go-Live T + 75 days 0.5% of Implementation Cost per week or part thereof", dict(number=0.1, unit="%", per="day"), dict(number=0.5, unit="%", per="week"))])
def test_no_contradiction_between_different_things(topic, a, b, va, vb):
    found, rows = _two(topic, a, b, va, vb)
    assert len(rows) == 2 and not found, found


def test_prices_locked_for_five_years_and_rising_after_are_one_plan():
    found, _ = _two("firm_price", "The quoted prices shall be locked and fixed for a period of five (5) years.", "From the 6th year to the 10th year, any increase in price shall be as per the percentage quoted.", {}, {})
    assert "conflict" not in [f["kind"] for f in found]


def test_real_contradictions_stay():
    found, _ = _two("contract_period", "The contract runs for 3 years.", "The contract runs for 5 years from completion.", dict(number=3, unit="years"), dict(number=5, unit="years"))
    assert [f["kind"] for f in found] == ["conflict"]


def test_cards_are_no_machines():
    rules = [dict(id="A", topic="stated_count", text="x", file="r", page=7, number=19.0, unit="atm machines"), dict(id="B", topic="stated_count", text="x", file="r", page=7, number=15667.0, unit="atm cards")]
    assert findings({"price_rules": rules}) == []


def test_the_buyers_own_papers_are_not_the_software():
    text = "All deliverables, data, and materials shared by the Bank remain the sole intellectual property of the Bank."
    assert flags.flag(_one(text, topic="ip_ownership", who=["client_all"]), P)["flag"] == "check"
    assert flags.flag(_one("The IPR of the complete IT system shall lie with the Department.", topic="ip_ownership", who=["client_all"]), P)["flag"] == "outside"


def test_marks_to_qualify_are_no_weight():
    got = _one("Only bidders scoring a minimum of 70 out of 100 marks will be eligible.", topic="award_rule", number=70)
    assert "number" not in got
    assert _one("Selection is by QCBS, Technical 80 : Financial 20.", topic="award_rule", number=80, who=["QCBS"])["number"] == 80


def test_gst_on_the_fee_is_read_from_the_words():
    assert _one("Tender Fee INR 1,000 plus applicable taxes", topic="tender_fee", number=1000, unit="INR")["who"] == ["extra"]
    assert "who" not in _one("Tender Document Fee : Rs.2500/-", topic="tender_fee")


def test_a_step_of_a_service_penalty_keeps_its_figure_without_a_period():
    got = _one("> 1 hour to 2 hours 2% of MRC", topic="sla_penalty", number=2, unit="%", per="incident", base="monthly_payment")
    assert got["number"] == 2 and "per" not in got and not got["unread"]


def test_kept_answers_can_be_replayed_and_nothing_else():
    class Inner:
        calls = []

        def chat(self, **kw):
            return CallResult('{"rows": []}', "", "stop", {}, {"response_model": "m"})

    kw = dict(purpose="p", model="m", messages=[{"role": "system", "content": "old prompt"}, {"role": "user", "content": "page 1"}])
    keep = read_terms.Keep(Inner())
    keep.chat(**kw)
    again = read_terms.Replay(json.loads(json.dumps(keep.raw)))
    assert again.chat(**{**kw, "messages": [{"role": "system", "content": "new prompt"}, kw["messages"][1]]}).content == '{"rows": []}'
    with pytest.raises(GatewayError):
        again.chat(**{**kw, "messages": [kw["messages"][0], {"role": "user", "content": "page 2"}]})


def test_every_subject_filled_from_words_is_known():
    assert set(cf._KIND) <= set(cf.TERMS) | set(cf.RULES) and con.TERMS
