"""What code settles after the coverage check (cover.py): papers that only prove a checked value; words that name nothing."""
import pytest

from backend.app.qualify import cover


def _case(types=(), listed="", said="average 63 crore (2023-24: 58, 2024-25: 61, 2025-26: 70)"):
    parts = [{"part": "Average turnover, FY 2023-24", "verdict": "Meets", "explanation": said}]
    if listed:
        parts.append({"part": "Papers the row names", "verdict": "Meets", "explanation": f"on file: {listed}", "formality": True})
    return {"condition": "c", "row": {"parts": parts}, "evidence": [{"type": t} for t in types]}


@pytest.mark.parametrize("words", ["Certificate from the Chartered Accountant", "the same shall be duly certified by Chartered Accountant", "Copy of the CA certificate for 2023-24, 2024-25 and 2025-26"])
def test_the_proof_of_a_checked_value_is_settled_when_it_is_on_file(words):
    assert cover.settled(words, _case(["CA Certificate"])) and not cover.settled(words, _case(["PAN Card"]))


def test_a_paper_the_report_lists_counts_too():
    assert cover.settled("Copies of the audited financial statements", _case(listed="audited financial statements: Financial Statement 2024-2025.pdf"))


@pytest.mark.parametrize("words", [
    "submit its audited accounts for all the ten years", "audited balance sheets for 2019-20 and 2020-21", "a power of attorney attested by a notary", "certificate of the CA in the prescribed format",
    "ASME certificate for the blower technology", "ISO 14001 certificate", "in the State of Bihar", "CA firm registered with the ICAI", "bank solvency certificate"])
def test_must_not_settle_a_demand_of_its_own(words):
    assert not cover.settled(words, _case(["CA Certificate", "Financial Statement"], listed="audited financial statements: x.pdf"))


@pytest.mark.parametrize("words, nothing", [
    ("other statutory registrations", True), ("possess other statutory registrations as required by law", True), ("other registrations under the Factories Act", False), ("registration with NASSCOM", False)])
def test_words_that_name_no_registration_hold_nothing(words, nothing):
    assert bool(cover.settled(words, _case())) is nothing


def test_bare_years_of_experience_only_where_the_check_says_how_it_read_them():
    said = "incorporated 1997: 28 years; the row names no field for the years of experience: read as the company's age"
    assert cover.settled("Having 15 years experience", _case(said=said)) and not cover.settled("Having 15 years experience", _case())
    assert not cover.settled("15 years experience in port software", _case(said=said))


@pytest.mark.parametrize("words", [
    "certificate from the Chartered Accountant that the bidder is not a sick company", "CA certificate showing turnover from software development only", "certificate from the statutory auditor confirming that no loans are overdue",
    "copy of certificate of incorporation showing registration in Bihar", "CA certificate for turnover from Government clients"])
def test_a_paper_that_must_say_something_more_is_a_demand_of_its_own(words):
    assert not cover.settled(words, _case(["CA Certificate", "Financial Statement", "Incorporation Certificate"]))


def test_the_model_saying_wider_is_never_overruled():
    assert cover.settled("Copy of the CA certificate", _case(["CA Certificate"]), "no") and not cover.settled("Copy of the CA certificate", _case(["CA Certificate"]), "wider")


GST = {"words": "The bidder should have valid GST registration", "by": [1], "covered": "yes"}


@pytest.mark.parametrize("rest", ["Note: only bidders with their own office in Bihar are eligible.", "It must not be a subsidiary of a foreign company.", "It should have an office in Bihar.", "It needs 20 engineers."])
def test_a_part_of_the_condition_the_model_passes_over_stays_open(rest):
    text = f"The bidder should have valid GST registration. {rest}"
    assert cover.uncovered(text, [GST], 1)
    told = {"words": rest.rstrip("."), "by": [1], "covered": "yes"}
    assert not cover.uncovered(text, [GST, told], 1)


@pytest.mark.parametrize("text, words", [
    ("Turnover: Minimum annual turnover of ₹25 Crore (Rupees Twenty-Five Crore only).", "Minimum annual turnover of ₹25 Crore"),
    ("Bidder should have valid 1. PAN Registration 2. GST Registration.", "valid PAN Registration, GST Registration"),
    ("Legal Entity: company registered in India. Certificate to be submitted.", "company registered in India"),
    ("A company, LLP or proprietorship institution registered in India", "A company, LLP registered in India")])
def test_must_not_hold_for_the_form_of_a_sentence(text, words):
    assert not cover.uncovered(text, [{"words": words, "by": [1], "covered": "yes"}], 1)


def test_a_single_number_before_a_sentence_is_no_list():
    assert cover.uncovered("The bidder needs offices: 5. They must be open.", [{"words": "The bidder needs offices. They must be open", "by": [1], "covered": "yes"}], 1)


def _gst():
    return {"condition": "c", "row": {"parts": [{"part": "GST registration", "verdict": "Meets", "explanation": "registered under GST"}]}, "evidence": [{"type": "GST Registration Certificate"}]}


def test_nothing_asked_needs_a_reason_the_code_sees_too():
    says = lambda w: {"words": w, "by": [], "covered": "nothing asked"}  # noqa: E731
    text = "The bidder should have valid GST registration and an ISO 27001 certification, copy of the GST certificate to be attached."
    assert [w for w, _, _ in cover.uncovered(text, [GST, says("an ISO 27001 certification"), says("copy of the GST certificate to be attached")], 1, _gst())] == ["an ISO 27001 certification"]
    choice = "The bidder should have valid GST registration or an ISO 27001 certification."
    assert not cover.uncovered(choice, [GST, says("an ISO 27001 certification")], 1)


NONE = "nothing asked"


@pytest.mark.parametrize("text, demands, open_", [
    ("The bidder should have valid GST registration and an ISO 27001 or CMMI Level 5 certificate.", [("an ISO 27001", NONE), ("CMMI Level 5 certificate", NONE)], True),
    ("The bidder should have valid GST registration and an ISO 27001 or CMMI Level 5 certificate.", [("an ISO 27001", "yes"), ("CMMI Level 5 certificate", NONE)], False),
    ("The bidder should have valid GST registration and an ISO 27001 or CMMI Level 5 certificate.", [("an ISO 27001", NONE), ("CMMI Level 5 certificate", "yes")], False),
    ("The bidder should have valid GST registration and an office in Bihar or Jharkhand.", [("an office in Bihar", NONE), ("Jharkhand", NONE)], True),
    ("The bidder should have valid GST registration or PAN, and an office in Bihar.", [("PAN, and an office in Bihar", NONE)], True), ("The bidder should have valid GST registration or PAN, an office in Bihar.", [("PAN, an office in Bihar", NONE)], True),
    ("The bidder should have valid GST registration or an Udyam certificate.", [("an Udyam certificate", NONE)], False),
    ("The bidder should have valid GST registration and any two of: ISO 9001, ISO 27001, CMMI Level 5.", [("ISO 9001", "yes"), ("ISO 27001", "yes"), ("CMMI Level 5", NONE)], False),
    ("The bidder should have valid GST registration and any two of: ISO 9001, ISO 27001, CMMI Level 5.", [("ISO 9001", "yes"), ("ISO 27001", NONE), ("CMMI Level 5", NONE)], True)])
def test_a_branch_of_a_choice_only_beside_one_that_is_shown(text, demands, open_):
    rest = [{"words": w, "by": [1] if c == "yes" else [], "covered": c} for w, c in demands] + [{"words": "and any two of", "by": [1], "covered": "yes"}] * ("any two" in text)
    assert bool(cover.uncovered(text, [GST, *rest], 1)) is open_


@pytest.mark.parametrize("words, open_", [
    ("If the bidder has no office in Bihar, it must open one before bidding", True), ("In case the bidder holds no ISO 27001 certificate, it shall get one", True), ("If the bidder is a consortium, each member must have an ISO 27001 certificate", False),
    ("In case of a foreign company, registration with its own authority", False), ("The bidder shall be responsible for having 20 engineers on its rolls at the time of bid", True),
    ("If a consortium is not formed, the bidder must have an office in Bihar", True), ("If a joint venture has not been proposed, the bidder needs 20 engineers", True), ("If the consortium cannot be formed, the bidder must hold an ISO 27001 certificate", True),
    ("If the bidder is not a consortium, it must have an office in Bihar", True), ("If the bidder is not a manufacturer, it must hold an OEM authorisation", True), ("In case of bidders other than MSMEs, a turnover of Rs. 90 crore is needed", True),
    ("The bidder shall be responsible for training the staff of the Board", False)])
def test_whose_rule_a_sentence_is(words, open_):
    text = f"The bidder should have valid GST registration. {words}."
    assert bool(cover.uncovered(text, [GST, {"words": words, "by": [], "covered": NONE}], 1)) is open_


def _pages(name, kind, text, bidder="Alpha Systems Limited"):
    return {**_case(), "evidence": [{"paper": name, "type": kind}], "pages": {name: {"1": text}}, "bidder": {"name": bidder}}


def test_a_ca_certificate_with_udin_needs_the_number_on_the_page():
    ask = "CA certificate with UDIN"
    assert cover.settled(ask, _pages("a.pdf", "CA Certificate", "UDIN: 24150960BKHAAX4389")) and not cover.settled(ask, _pages("a.pdf", "CA Certificate", "Chartered Accountant, seal"))


def test_the_same_name_on_every_paper_is_read_from_the_pages():
    ask = "The names appearing on all these documents and tender documents should be the same or linked."
    assert cover.settled(ask, _pages("pan.pdf", "PAN Card", "ALPHA SYSTEMS PRIVATE LIMITED")) and not cover.settled(ask, _pages("pan.pdf", "PAN Card", "BETA TRADERS"))
    assert not cover.settled(ask, _pages("pan.pdf", "PAN Card", "ALPHA SYSTEMS LIMITED", bidder=None))


@pytest.mark.parametrize("words, open_", [
    ("details of its office in Bihar on the company letterhead", True), ("a statement that it has no overdue loans on the company's letterhead", True), ("declaration on the company's letterhead that no case is pending", True), ("a letter of the OEM on company letterhead", True),
    ("CA certificate on the firm's letterhead showing 5 orders", True)])
def test_a_letterhead_settles_nothing(words, open_):
    assert bool(cover.settled(words, _case())) is not open_


def _accounts(*years):
    case = _case(["Financial Statement"])
    case["row"]["parts"].append({"part": f"Audited balance sheet and P&L for FY {', '.join(years)}", "verdict": "Meets", "explanation": "audited statements"})
    return case


@pytest.mark.parametrize("said", ["no", "wider"])
@pytest.mark.parametrize("words, years, settled", [
    ("Audited balance sheet of last three FY 2024-25, 2023-24 is to be submitted", ("2022-23", "2023-24", "2024-25"), True), ("Audited balance sheets of last three years", ("2022-23", "2023-24", "2024-25"), True),
    ("Audited balance sheets of last three years", ("2024-25",), False), ("Audited balance sheets of the last two years", ("2024-25",), False), ("Audited balance sheets 2023-24 and 2024-25", ("2024-25",), False),
    ("Audited balance sheets of all the ten years", ("2022-23", "2023-24", "2024-25"), False), ("the schedules and other Financial Statements", ("2024-25",), True)])
def test_accounts_are_counted_year_by_year(said, words, years, settled):
    assert bool(cover.settled(words, _accounts(*years), said)) is settled


@pytest.mark.parametrize("words", ["audited balance sheets showing a profit", "audited accounts of the parent company", "certificate of the Statutory Auditor"])
def test_wider_stays_open_for_anything_but_the_accounts(words):
    assert not cover.settled(words, _accounts("2022-23", "2023-24", "2024-25"), "wider")


def test_revenue_from_operations_only_where_a_check_compared_the_sums():
    ask = "Only revenue from operations shall be considered"
    page = "Turnover including other income 70 crore. Revenue from operations 40 crore."
    case = _pages("ca.pdf", "CA Certificate", page)
    assert not cover.settled(ask, case)
    case["row"]["parts"][0]["explanation"] += "; " + cover.operating_revenue.SHOWN
    assert cover.settled(ask, case)


def test_a_purpose_is_dropped_only_when_the_model_names_it_and_it_is_somebody_elses():
    office = {"words": "The bidder should have a working office at Agra", "by": [1], "covered": "yes"}
    said = lambda w: cover.uncovered(f"The bidder should have a working office at Agra {w}.", [office, {"words": w, "by": [], "covered": "nothing asked"}], 1)  # noqa: E731
    assert not said("so that the Board can reach its staff")
    assert said("so as to have an office in Bihar with ten engineers") and said("so that the bidder has an office in Bihar")
    assert cover.uncovered("The bidder should have a working office at Agra so as to serve Bihar with ten engineers.", [office], 1)


@pytest.mark.parametrize("rest", ["from software", "from exports only", "and not be blacklisted", "without interruption", "and be profitable", ", not as a consortium member", ". Consortium is not allowed", "for five years", "and be empanelled with NICSI"])
def test_one_word_left_out_is_enough_to_hold(rest):
    assert cover.uncovered(f"The bidder should have valid GST registration {rest}.", [GST], 1, _gst())


@pytest.mark.parametrize("words", ["an office in Bihar", "submit proof of an office in Bihar", "submit an ISO 27001 certificate", "must not be blacklisted", "in the State of Sikkim", "be empanelled with NICSI", "GST and company registration certificate", "for five years"])
def test_nothing_asked_is_not_believed_for_a_thing_a_place_a_number_or_a_negation(words):
    assert cover.uncovered(f"The bidder should have valid GST registration and {words}.", [GST, {"words": words, "by": [], "covered": "nothing asked"}], 1, _gst())


def test_a_not_said_about_one_thing_says_nothing_about_another():
    turnover = {"words": "turnover of not less than Rs. 5 crore", "by": [1], "covered": "yes"}
    assert not cover.uncovered("The bidder should have a turnover of not less than Rs. 5 crore.", [turnover], 1)
    assert cover.uncovered("The bidder should have a turnover of not less than Rs. 5 crore and not be blacklisted.", [turnover, {"words": "blacklisted", "by": [1], "covered": "yes"}], 1)


@pytest.mark.parametrize("words, idle", [("the partnership deed", True), ("A partnership firm registered under the Indian Partnership Act, 1932", True), ("a partnership firm with ISO 9001", False), ("a partnership firm having an office in Goa", False)])
def test_the_papers_of_another_legal_form(words, idle):
    case = {"condition": "c", "row": {"parts": [{"part": "Legal entity registered in India", "verdict": "Meets", "explanation": "Public Limited Company, registered under the Companies Act (allowed: Partnership Firm, Company)"}]}}
    got = cover.uncovered(f"The bidder should be registered. Further: {words}.", [{"words": "The bidder should be registered. Further", "by": [1], "covered": "yes"}, {"words": words, "by": [], "covered": "nothing asked"}], 1, case)
    assert bool(got) is not idle


def test_a_paper_of_the_bidders_own_is_listed_not_lost():
    class Says:
        judge_model = "m"

        def json_call(self, *a, **k):
            return {"demands": [{"words": "registered under GST", "by": [1], "covered": "yes"}, {"words": words, "by": [], "covered": "nothing asked"}]}

    for words, stands in (("copy of the GST registration certificate and bank account details to be submitted", True), ("copy of the ISO 27001 certificate and bank account details to be submitted", False)):
        got = cover.judge({**_gst(), "condition": f"The bidder should be registered under GST; {words}."}, Says())
        assert got["stands"] is stands and got["enclose"] == ["bank account details"], got


@pytest.mark.parametrize("words, kind, settled", [
    ("A certified copy of the Board resolution", "Board Resolution", True), ("copy of the power of attorney", "Board Resolution", False), ("a notarised power of attorney", "Power of Attorney", False),
    ("Board resolution naming a director in Goa", "Board Resolution", False)])
def test_the_authority_to_sign_is_the_very_paper_asked(words, kind, settled):
    case = {"condition": "c", "row": {"parts": [{"part": "Power of attorney / board resolution for the authorised signatory", "verdict": "Meets", "explanation": "in PMS"}]}, "evidence": [{"type": kind}]}
    assert bool(cover.settled(words, case)) is settled and (not settled or cover.settled(words, case, "wider"))


@pytest.mark.parametrize("words", ["certified copy of the certificate of the statutory auditor", "copy of the GST registration certificate in Sikkim", "copy of the ISO 27001 certificate", "the board resolution naming two directors"])
def test_the_look_of_a_copy_excuses_nothing_else(words):
    assert not cover.settled(words, {**_gst(), "evidence": [{"type": t} for t in ("GST Registration Certificate", "CA Certificate", "Board Resolution")]}, "wider")
