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
from backend.app.settings import settings  # noqa: E402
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
    ("termination_default", "delayed by any reason of FM for a period exceeding 90 days, either party may terminate.", "terminate the Contract by giving a notice of 30 days", dict(number=90, unit="days"), dict(number=30, unit="days"))])
def test_no_contradiction_between_different_things(topic, a, b, va, vb):
    found, rows = _two(topic, a, b, va, vb)
    assert len(rows) == 2 and not found, found


Y, M, D = (lambda n: dict(number=n, unit="years")), (lambda n: dict(number=n, unit="months")), (lambda n: dict(number=n, unit="days"))
PC = lambda n: dict(number=n, unit="%")  # noqa: E731


@pytest.mark.parametrize("topic,a,b,va,vb", [
    ("support_period", "The Bidder shall provide onsite support till the end of stabilization period of three (3) months post go-live.", "The Bidder shall provide remote support during the ATS period of four (4) years.", M(3), Y(4)),
    ("support_period", "Helpdesk Support From Go-Live to 6 months", "Operations & Maintenance (O&M) From Go-Live to 3 years", M(6), Y(3)),
    ("sla_uptime", "Backup Services 98.0% Monthly", "Database Services 99.5% Monthly", PC(98), PC(99.5)),
    ("sla_uptime", "99.95% calls should be resolved in given final resolution time.", "Availability of the solution 99.98%", PC(99.95), PC(99.98)),
    ("contract_period", "Development & Go Live duration for the Mobile Application will be 2 Months", "Contract shall be for a period of 5.2 years.", M(2), Y(5.2)),
    ("contract_period", "The project execution period shall be 3 months.", "The tender will be for 5 years. Hon'ble commissioner reserved the right to increase the period.", M(3), Y(5)),
    ("contract_period", "Phase I: Onsite system study. Period - 2 Months from the Work order", "Phase III: Realtime customization. Period - 3 Months from the date of hosting", M(2), M(3)),
    ("contract_period", "24 weeks implementation + 36 months O&M (42 months in total)", "Contract Duration: 24 weeks implementation followed by 36 months of O&M (42 months total).", dict(number=24, unit="weeks"), M(36)),
    ("firm_price", "The quoted prices shall be locked and fixed for a period of five (5) years.", "From the 6th year to the 10th year, any increase in price shall be as per the percentage quoted.", {}, {}),
    ("contract_period", "The Starting Date for the commencement of Services is seven (7) days after contract signing.", "The project is for a period of 36 months.", D(7), M(36)),
    ("contract_period", "Performance Bank Guarantee of 5% of the total project cost, valid for 66 months", "the contract period of 5 years from signing", M(66), Y(5)),
    ("security_timing", "3% of contract value within 7 days from the notification of the award", "In the event of any contract amendment, the agency shall, within 21 days of receipt of such amendment, furnish the amendment to the security deposit.", D(7), D(21)),
    ("extension", "The Authority may require migration to the State Data Centre on ninety (90) days' written notice.", "the Authority may extend the contract for up to six (6) months at the same rates.", D(90), M(6)),
    ("termination_default", "Where a suspension not consequent on the default of the Bidder continues for more than three (3) months, the Bidder may request to terminate.", "The Authority may terminate by written notice of thirty (30) days.", M(3), D(30)),
    ("firm_price", "Unless mutually agreed, the rates shall remain firm.", "The price quoted by Bidder should not change due to exchange rate fluctuations, inflation, increase in custom duty or excise tax.", {}, {}),
    ("firm_price", "The price shall remain firm, however, any increase in statutory levies shall be paid.", "Tenders with price variation clause are liable to be summarily rejected.", {}, {}),
    ("firm_price", "The Contract Price shall be a fixed lump-sum.", "If there is any unforeseen change in the levies or rate of levy with respect to indirect taxes, the price shall be increased.", {}, {}),
    ("ip_ownership", "All software developed specifically for the Authority shall vest in GHMC.", "The Bidder shall retain ownership of its Background IP, and shall grant to GHMC a perpetual licence.", dict(who=["client_custom"]), dict(who=["licence"])),
    ("ip_ownership", "The title in the Confidential Information shall remain with the Bank.", "All rights in the software shall remain a property of the Bidder.", dict(who=["client_all"]), dict(who=["bidder"]))])
def test_no_contradiction_in_the_other_tenders(topic, a, b, va, vb):
    found, rows = _two(topic, a, b, va, vb)
    assert len(rows) == 2 and not [f for f in found if f["kind"] in ("conflict", "unclear")], found


@pytest.mark.parametrize("topic,a,b,va,vb,kind", [
    ("contract_period", "The project execution period shall be 6 months.", "The project execution period shall be 3 months.", M(6), M(3), "conflict"),
    ("contract_period", "The contract is for 5 years.", "Implementation contract for 7 years.", Y(5), Y(7), "unclear"),
    ("support_period", "Helpdesk support for 6 months", "Helpdesk support for 12 months", M(6), M(12), "conflict"), ("support_period", "AMC of 3 years", "AMC of 5 years", Y(3), Y(5), "conflict"),
    ("sla_uptime", "Backup Services 98.0% Monthly", "Backup Services 99% Monthly", PC(98), PC(99), "conflict"), ("sla_uptime", "Uptime of 99.5% monthly", "Uptime of 99.9% monthly", PC(99.5), PC(99.9), "conflict"),
    ("security_timing", "within 15 days of receipt of the LOA", "within 30 days from the receipt of Letter of Intent", D(15), D(30), "conflict"), ("extension", "extendable for 2 years", "extendable by 3 years", Y(2), Y(3), "conflict"),
    ("firm_price", "Prices shall remain firm.", "Prices may be increased by 5% every year.", {}, {}, "conflict"),
    ("ip_ownership", "The IPR of complete IT system shall lie with the Department.", "The intellectual property of the overall solution presented by the agency will remain with the agency. However, any customizations will become the property of the Department.", dict(who=["client_all"]), dict(who=["client_custom"]), "conflict"),
    ("ip_ownership", "The vendor retains ownership of the base software product.", "All customizations done specifically for IIITG shall be the property of IIITG.", dict(who=["bidder"]), dict(who=["client_custom"]), "unclear")])
def test_what_really_differs_is_still_said(topic, a, b, va, vb, kind):
    found, rows = _two(topic, a, b, va, vb)
    assert len(rows) == 2 and kind in [f["kind"] for f in found], found


W = lambda n: dict(number=n, unit="%", per="week")  # noqa: E731
ALL, CUSTOM, BIDDER, SOME = dict(who=["client_all"]), dict(who=["client_custom"]), dict(who=["bidder"]), ("conflict", "unclear")


@pytest.mark.parametrize("topic,a,b,va,vb,kinds", [
    ("sla_uptime", "The application shall have 99% uptime.", "Uptime shall be 99.5%, excluding planned downtime.", PC(99), PC(99.5), SOME),
    ("sla_uptime", "The system shall have 99% uptime.", "System uptime shall be 99.5%, failing which the security deposit is forfeited.", PC(99), PC(99.5), ("conflict",)),
    ("sla_uptime", "The system shall have 99% uptime.", "System uptime including database shall be 99.5%.", PC(99), PC(99.5), SOME),
    ("sla_uptime", "Security Services (WAF/IDS) 99.9% Monthly", "Ensure 99.5% availability of hosted applications.", PC(99.9), PC(99.5), ("unclear",)),
    ("support_period", "AMC shall be for 3 years.", "AMC including helpdesk shall be for 5 years.", Y(3), Y(5), SOME),
    ("support_period", "AMC shall be for 3 years after expiry of the warranty.", "AMC of the software shall be for 5 years.", Y(3), Y(5), SOME),
    ("delay_damages", "LD of 0.5% per week for delay in go-live.", "LD of 1% per week for delay in implementation.", W(0.5), W(1), SOME),
    ("delay_damages", "For delay in go-live LD of 0.5% per week.", "For delay in implementation LD of 1% per week.", W(0.5), W(1), SOME),
    ("contract_period", "The contract period is 3 years, extendable by 2 years.", "The contract period is 2 years.", Y(3), Y(2), ("conflict",)),
    ("contract_period", "The contract is for 3 years, extendable to 5 years.", "The contract is for 5 years.", Y(3), Y(5), SOME),
    ("contract_period", "The contract for development and hosting is 3 years.", "The contract period is 5 years.", Y(3), Y(5), SOME),
    ("contract_period", "The contract period is 12 months, in which all work is completed.", "The contract period is 18 months.", M(12), M(18), ("conflict",)),
    ("contract_period", "The contract period is 3 years and the performance guarantee covers it.", "The contract period is 5 years.", Y(3), Y(5), ("conflict",)),
    ("contract_period", "24 weeks implementation and 36 months Operations & Maintenance (42 months in total)", "The partner shall contribute over three (3) years.", dict(number=24, unit="weeks"), Y(3), SOME),
    ("extension", "The contract may be extended by 1 year.", "The contract may be extended by 2 years by written notice.", Y(1), Y(2), ("conflict",)),
    ("firm_price", "Prices are firm for the entire contract period of 5 years.", "An escalation of 5% applies from the 2nd year.", {}, {}, ("conflict",)),
    ("firm_price", "Prices are firm; conditional offers will be rejected.", "Price escalation of 5% a year is allowed.", {}, {}, ("conflict",)),
    ("firm_price", "Prices are firm.", "Escalation of 5% a year is allowed, besides any change in GST.", {}, {}, ("conflict",)),
    ("ip_ownership", "The buyer owns the entire software.", "The software remains the property of the bidder.", ALL, BIDDER, ("conflict",)),
    ("ip_ownership", "The IPR of the customised software shall vest in the buyer.", "The IPR of the customised software shall remain with the bidder.", CUSTOM, BIDDER, ("conflict",)),
    ("ip_ownership", "All software developed under this contract is owned by the buyer.", "The bidder retains the ownership of all software developed under this contract.", ALL, BIDDER, ("conflict",)),
    ("ip_ownership", "All software, source code and confidential information belong to the buyer.", "The software remains the property of the bidder.", ALL, BIDDER, ("conflict",)),
    ("ip_ownership", "The title in the Confidential Information and software shall remain with the Bank.", "All rights in the software shall remain a property of the Bidder.", ALL, BIDDER, ("conflict",))])
def test_c32_a_word_elsewhere_in_the_clause_never_hides_a_contradiction(topic, a, b, va, vb, kinds):
    for one, two in (((a, va), (b, vb)), ((b, vb), (a, va))):
        found, rows = _two(topic, one[0], two[0], one[1], two[1])
        assert len(rows) == 2 and {f["kind"] for f in found} & set(kinds), found


@pytest.mark.parametrize("topic,a,b,va,vb", [
    ("support_period", "Support of the software is given for 3 years.", "AMC shall be for 5 years.", Y(3), Y(5)), ("support_period", "The software support period is 3 years.", "The maintenance period is 5 years.", Y(3), Y(5)),
    ("support_period", "AMC including helpdesk is given for 5 years.", "Helpdesk support is given for 3 years.", Y(5), Y(3)), ("support_period", "Provide AMC Support for 24 months after warranty period.", "Provide Onsite Technical Support for 36 Months at SPFO, Mumbai.", M(24), M(36)),
    ("sla_uptime", "The system shall be operational 99% of the time.", "The application shall have an uptime of 99.5%.", PC(99), PC(99.5)), ("delay_damages", "LD for delay in delivery is 0.5% per week.", "LD for delay of the software is 1% per week.", W(0.5), W(1)),
    ("delay_damages", "Submission of SRS T + 15 days 0.1% of Implementation Cost per day of delay", "Go-Live T + 75 days 0.5% of Implementation Cost per week or part thereof", dict(number=0.1, unit="%", per="day"), W(0.5)),
    ("payment_period", "After delivery, payment is made in 30 days.", "For the software, payment is made in 60 days.", D(30), D(60)), ("contract_period", "The contract is for 3 years.", "The software services run for 5 years.", Y(3), Y(5)),
    ("contract_period", "From the date of commencement, the contract period is 3 years.", "The contract period is 5 years.", Y(3), Y(5)), ("contract_period", "Starting from the work order, the contract runs for 3 years.", "The contract runs for 5 years.", Y(3), Y(5)),
    ("contract_period", "After the performance guarantee is given, the contract is signed for 3 years.", "The contract is signed for 5 years.", Y(3), Y(5)), ("contract_period", "After the guarantee is given, the contract is valid for 3 years.", "The contract is valid for 5 years.", Y(3), Y(5)),
    ("contract_period", "The contract shall be completed within 12 months.", "The contract period is 18 months.", M(12), M(18)), ("contract_period", "The contract for implementation services is for a period of 12 months.", "The contract is for 5 years.", M(12), Y(5)),
    ("contract_period", "The contract is for 3 years, extendable by 2 years.", "The contract is for 2 years, extendable by 3 years.", Y(3), Y(2)), ("contract_period", "The contract is for 3 years and the warranty is 1 year.", "The contract is for 1 year, not 3 years.", Y(3), Y(1)),
    ("contract_period", "6 months to build and 36 months to run.", "36 months to build and 6 months to run.", M(6), M(36)),
    ("termination_default", "Terminate for force majeure or default lasting more than 90 days.", "The contract is terminated for default by a notice of 30 days.", D(90), D(30)),
    ("firm_price", "Prices are firm for the contract, including its extension of 2 years.", "An escalation of 5% applies from the 3rd year.", {}, {}), ("firm_price", "Bidders with 3 years of experience quote; prices are firm for all 5 years.", "An escalation of 5% applies from the 4th year.", {}, {}),
    ("firm_price", "Prices are firm for 1 year and thereafter remain unchanged.", "An escalation of 5% applies from the 2nd year.", {}, {}),
    ("ip_ownership", "The buyer owns the entire software.", "The IPR shall not vest in the buyer and shall remain with the bidder.", ALL, BIDDER), ("ip_ownership", "The buyer owns the entire software.", "All software including the background IP remains with the bidder.", ALL, BIDDER)])
def test_c32_two_values_are_at_least_an_open_question(topic, a, b, va, vb):
    for one, two in (((a, va), (b, vb)), ((b, vb), (a, va))):
        found, rows = _two(topic, one[0], two[0], one[1], two[1])
        assert len(rows) == 2 and {f["kind"] for f in found} & set(SOME), found


@pytest.mark.parametrize("topic,a,b,va,vb", [
    ("contract_period", "The project shall be completed within 12 months from the LoA.", "The project shall be completed within 18 months from the LoA.", M(12), M(18)), ("contract_period", "The work shall be completed within 6 months.", "The completion period is 9 months.", M(6), M(9)),
    ("contract_period", "The contract starts on signing and ends 36 months after go-live.", "The contract is for 5 years.", M(36), Y(5)), ("contract_period", "The agreement is signed on receipt of the security deposit and is valid for 3 years.", "The agreement is valid for 5 years.", Y(3), Y(5)),
    ("support_period", "After stabilisation, support is given for 3 years.", "The AMC period is 5 years.", Y(3), Y(5)), ("firm_price", "Bids with a price escalation clause will be rejected.", "Price escalation of 5% a year is allowed.", {}, {})])
def test_c32_plain_wording(topic, a, b, va, vb):
    for one, two in (((a, va), (b, vb)), ((b, vb), (a, va))):
        found, rows = _two(topic, one[0], two[0], one[1], two[1])
        assert len(rows) == 2 and {f["kind"] for f in found} & set(SOME), found


@pytest.mark.parametrize("topic,a,b,va,vb", [
    ("contract_period", "24 weeks to build and 36 months to run.", "36 months to run after 24 weeks to build.", dict(number=24, unit="weeks"), M(36)), ("firm_price", "Prices are firm for five (5) years.", "An increase of 5% applies after the 5th year.", {}, {}),
    ("firm_price", "The Contract Price shall be a fixed lump-sum.", "If there is any change in the levies payable by the bidder, i.e. service tax or any other tax, which increases the cost, the remuneration shall be increased accordingly.", {}, {}),
    ("ip_ownership", "All source code and any other intellectual property created or customised by the System Integrator shall vest exclusively in the buyer.", "Reports prepared by the service provider shall remain the property of the buyer.", ALL, ALL)])
def test_c32_who_made_it_or_a_tax_that_changes_is_no_contradiction(topic, a, b, va, vb):
    assert not _two(topic, a, b, va, vb)[0]


def test_c32_a_denied_right_is_not_kept():
    found, _ = _two("ip_ownership", "The buyer owns the entire software.", "No right in the software remains with the bidder; the buyer owns it.", ALL, ALL)
    assert not found


@pytest.mark.parametrize("topic,text", [
    ("warranty", "Defects reported under the warranty are rectified within 7 days."), ("payment_period", "Invoices are to be submitted within 7 days of the month end."), ("retention", "The remaining 90% is paid on acceptance and the balance is retained."),
    ("performance_security", "The successful bidder gives a performance guarantee; 5% interest applies for late submission."), ("termination_convenience", "The buyer may terminate at will if work has not started in 60 days.")])
def test_c33_a_figure_a_rule_took_from_a_sentence_is_for_a_person(topic, text):
    row = _one(text, topic=topic)
    got = flags.flag(row, P)
    assert row["by_code"] and row["unread"] and got["flag"] == "check" and "please confirm" in " ".join(got["reasons"])


@pytest.mark.parametrize("topic,text", [("warranty", "Defect rectification time: 7 days"), ("warranty", "Warranty defect rectification: 7 days"), ("payment_period", "Invoice submission 7 days"), ("performance_security", "Late submission interest: 5%"),
                                        ("performance_security", "Performance security late interest: 5%"), ("termination_convenience", "Cure period 60 days")])
def test_c33_a_form_line_under_another_label_is_for_a_person(topic, text):
    row = _one(text, topic=topic)
    assert row["by_code"] and flags.flag(row, P)["flag"] == "check"


def test_c33_a_form_line_is_no_guess_and_a_guess_is_no_conflict():
    row = _one("Warranty (in months) 12", topic="warranty")
    assert row["number"] == 12 and "by_code" not in row and not row["unread"]
    found, _ = _two("warranty", "The warranty is 3 years.", "Defects reported under the warranty are rectified within 7 days.", Y(3), {})
    assert [f["kind"] for f in found] == ["unclear"]


def test_empty_lines_are_not_sent_and_nothing_else_is_lost():
    class Seen:
        calls = []

        def chat(self, **kw):
            seen.append(kw["messages"][-1]["content"])
            return CallResult('{"rows": [{"topic": "em", "text": "2.6. EMD : Rs. 50,000/-", "page": 1, "number": 50000, "unit": "INR"}]}', "", "stop", {}, {"response_model": "m"})

    seen, page = [], _page(1, "2.6. EMD \n \n \u00a0\n\t\n : Rs. 50,000/-\nnext  line\n\nlast")
    rubric = {}
    cf.add(rubric, [page], [], Seen, settings)
    assert "2.6. EMD\n : Rs. 50,000/-\nnext  line\nlast" in seen[0] and page["text"].count("\n") == 7
    assert [(r["topic"], r["number"]) for r in rubric["commercial_terms"]] == [("emd", 50000)]


def test_a_subject_the_model_cut_off_is_known_only_when_the_words_speak_of_it():
    assert cf._topic("em", "2.6. EMD : Rs. 50,000/-") == cf._topic("em", "Earnest Money of Rs 5 lakh") == "emd" and cf._topic("Bid Validity") == "bid_validity"
    assert [cf._topic(x, "Security price bid EMD") for x in ("security_", "price_", "p", "", None, "banana")] == ["security_", "price_", "p", "", "", "banana"]
    text = 'The bidder Should have an annual average turnover of at least INR 40 Crores from IT/ITES services'
    rubric = _add([dict(topic="em", page=1, text=text)], [_page(1, text)])[0]
    assert not rubric["commercial_terms"] and "no known subject" in " ".join(rubric["block_status"]["commercial_terms"]["warnings"])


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


def test_a_copy_that_differs_only_in_spaces_is_found_on_the_page():
    page = "4 Uptime\n<95% & >=90% (5% of the Quarterly\nPayment)\nthe new environment— including hosting"
    row = dict(topic="sla_penalty", page=1, text="<95%&>=90%(5%of the Quarterly Payment)", number=5, unit="%", base="quarterly_payment")
    rubric = _add([row], [_page(1, page)])[0]
    assert [(r["text"], r["number"]) for r in rubric["commercial_terms"]] == [("<95% & >=90% (5% of the Quarterly Payment)", 5)] and rubric["block_status"]["commercial_terms"]["dropped"] == 0
    assert cf._respaced("the new environment—including hosting", page) == "the new environment— including hosting"


def test_other_words_or_a_part_of_a_number_are_never_made_to_fit():
    page = "a deposit of 115 % (5 % of the value) is paid"
    for text in ("5%(5%of the value)", "15%(5%ofthevalue)", "a deposit of 5%(5% of the value)", "5% (5"):
        assert cf._respaced(text, page) == text
    rubric = _add([dict(topic="retention", page=1, text="15%(5%of the value)", number=15, unit="%")], [_page(1, page)])[0]
    assert not rubric["commercial_terms"] and rubric["block_status"]["commercial_terms"]["dropped"] == 1


def test_c37_a_cut_name_is_known_by_the_other_words_for_its_subject():
    assert [cf._topic(*x) for x in (("ip", "All IPR vests in the buyer"), ("termination_conv", "The buyer may terminate"), ("delay_dam", "LD of 0.5% per week"), ("ip", "a turnover of 40 crore"))] == ["ip_ownership", "termination_convenience", "delay_damages", "ip"]


def _look(text, rows=()):
    status = _add(list(rows), [_page(1, text)])[0]["block_status"]
    assert all(status[b]["complete"] for b in cf.BLOCKS)  # a hint is no gap
    return [x["topic"] for b in cf.BLOCKS for x in status[b]["look"]]


@pytest.mark.parametrize("topic,text", [
    ("warranty", "Including warranty Period of 1 year starts from the date of Go- Live."), ("ip_ownership", "The intellectual property (IP) of the overall solution will remain with the agency."), ("bid_validity", "The bid shall be valid for 90 days."),
    ("liability", "The liability for its obligations shall not exceed the contract value."), ("performance_security", "Performance Bank Guarantee for 5% of the value"), ("sla_uptime", "The system has 99.5% uptime")])
def test_c36_a_page_that_speaks_of_a_subject_and_gave_no_row_is_named(topic, text):
    assert _look(text) == [topic]
    assert _look(text, [dict(topic=topic, page=1, text=text)]) == []


def test_c36_no_hint_without_a_figure_or_a_choice():
    for text in ("The warranty terms are given below.", "liability under applicable laws, including but not limited to the IT Act", "Module for warranty of assets", "The liability of Bank under this guarantee shall be limited to Rs 5"):
        assert _look(text) == [], text
