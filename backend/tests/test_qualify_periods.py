"""The period of a contract: both ends, never the validity of a guarantee or the day the company changed its name."""
from datetime import date

import pytest

from backend.app.qualify.patterns import date_facts

A, B = date(2024, 8, 1), date(2026, 7, 31)


def roles(text):
    return {(f["role"], f["date"]) for f in date_facts(text)}


@pytest.mark.parametrize("text", [
    "The contract runs from 1st August 2024 till 31st July 2026.", "Period of services: from 01/08/2024 to 31/07/2026",
    "This Agreement shall come into effect on 1st August 2024 and shall continue for Two (02) years till 31st July 2026",
    "| Contract Period | From 01/08/2024 to 31/07/2026 |", "for 24 months from the date 01/08/2024 up to date 31/07/2026",
    "with effect from 01.08.2024 until 31.07.2026",
    "This Agreement shall be valid for two years, commencing from 1st August 2024 and shall remain in force until 31st July 2026"])
def test_both_ends_of_a_period(text):
    assert {("start", A), ("end", B)} <= roles(text)


@pytest.mark.parametrize("text", [
    "Bank Guarantee No. 15 dated 16.05.2025 valid from 01/08/2024 to 31/07/2026", "B.G. Validity | Upto 31/07/2026",
    "The insurance policy is valid until 31/07/2026"])
def test_the_validity_of_a_guarantee_is_not_the_work(text):
    assert not {r for r in roles(text) if r[0] in ("start", "end")}


def test_the_day_the_company_changed_its_name():
    assert not roles("Example Limited (formerly known as Example Pvt. Ltd.) effective from 1st August 2024")
