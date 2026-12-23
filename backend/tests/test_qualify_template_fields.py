"""Field names left in a paper, however their words are joined, against what a reader copied from a stamp or an address."""
import pytest

from backend.app.qualify.template import scan


@pytest.mark.parametrize("text", [
    "[Bank / Financial Institution Name]", "[Bank/Financial Institution Name]", "[Name / Designation]", "[Name, Designation]", "[Name | Date]",
    "[Client & Project Name]", "[Customer / Client]", "[Bank or Financial Institution Name]", "[Organisation]", "<Bank / Society Name>",
    "[Name of the Bank / Institution]", "[Contract - Order Number]"])
def test_a_field_name_left_in_the_paper(text):
    assert scan({"document_type": "Client Testimonial"}, {1: f"This is to certify that {text} has used the software."})["level"] == "template"


@pytest.mark.parametrize("text", [
    "[3, Central Excise Colony, Example Square, Nagpur - 440015]", "[A. B. KUMAR | Designation]", "[Signature / Stamp]", "[Seen by one reader only]",
    "[Stamp: Example Bank, Branch Name]", "[Top of page]", "[illegible]", "[1/6]", "[sic]"])
def test_what_a_reader_copied_is_no_field_name(text):
    assert scan({"document_type": "Client Testimonial"}, {1: f"This is to certify the work. {text} General Manager"})["level"] == "clean"
