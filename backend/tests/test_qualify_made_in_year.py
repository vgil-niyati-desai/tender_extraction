"""A contract whose signing sentence the scan garbled: its clear year places it, at most Partially Meets."""
import pytest

from backend.app.qualify.experience import award_amounts, made_in_year


@pytest.mark.parametrize("text, year", [
    ('This CONTRACT (hereinafter called the "Contract") is made the 1lth day of the month of ocloher ,2024 between the parties', 2024),
    ("This Agreement is made on this 3rd day of Novernber, 2023 at Lakeside between the council and the vendor", 2023),
    ("The Agreement entered into the 7th day of the month of Jamiary 2025 between", 2025),
])
def test_the_clear_year_of_a_garbled_signing_date(text, year):
    assert [d["year"] for d in made_in_year(text)] == [year]


@pytest.mark.parametrize("text", [
    'This CONTRACT (the "Contract") is made the ____ day of the month of ________, 2025, between the parties',  # an empty form
    "This Agreement is made on this 3rd day of November, 2023 between",                                          # a readable date
    "The contract is valid until the last day of the project in 2027",
    "Payments under the contract are made within a day of the invoice of 2024",
])
def test_forms_readable_dates_and_other_years_give_nothing(text):
    assert made_in_year(text) == []


def test_programme_funding_is_no_contract_value():
    kinds = dict(award_amounts("Total Project Cost is USD 40 Million (approx. Rs. 330 Crores) which includes a loan of USD 30 Million"))
    assert set(kinds.values()) == {"excluded"}
    assert dict(award_amounts("The total project cost is Rs. 3,10,00,000 for the vendor"))[31000000.0] != "excluded"
