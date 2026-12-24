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
