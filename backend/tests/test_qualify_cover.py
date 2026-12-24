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


def test_nothing_asked_needs_a_reason_the_code_sees_too():
    says = lambda w: {"words": w, "by": [], "covered": "nothing asked"}  # noqa: E731
    text = "The bidder should have valid GST registration and an ISO 27001 certification, copy of the GST certificate to be attached."
    assert [w for w, _, _ in cover.uncovered(text, [GST, says("an ISO 27001 certification"), says("copy of the GST certificate to be attached")], 1)] == ["an ISO 27001 certification"]
    choice = "The bidder should have valid GST registration or an ISO 27001 certification."
    assert not cover.uncovered(choice, [GST, says("an ISO 27001 certification")], 1)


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
    ("with summary as cover page on company's letterhead", False), ("declaration on the company's letterhead that no case is pending", True), ("a letter of the OEM on company letterhead", True),
    ("CA certificate on the firm's letterhead showing 5 orders", True)])
def test_what_the_bidder_writes_himself(words, open_):
    assert bool(cover.settled(words, _case())) is not open_


@pytest.mark.parametrize("words, holds", [
    ("Audited balance sheet of last three FY 2024-25, 2023-24 is to be submitted", False), ("the schedules and other Financial Statements", False), ("Audited balance sheets for FY 2019-20", True),
    ("audited balance sheets showing a profit", True), ("audited accounts of the parent company", True), ("certificate of the Statutory Auditor", True)])
def test_wider_is_overruled_for_the_accounts_alone(words, holds):
    assert bool(cover.settled(words, _case(["Financial Statement"]), "wider")) is not holds


def test_what_a_condition_is_for_is_no_demand():
    text = "The bidder should have a working office at Agra so that the Board can reach its staff."
    office = {"words": "The bidder should have a working office at Agra", "by": [1], "covered": "yes"}
    assert not cover.uncovered(text, [office], 1) and not cover.uncovered(text, [office, {"words": "so that the Board can reach its staff", "by": [], "covered": "nothing asked"}], 1)
