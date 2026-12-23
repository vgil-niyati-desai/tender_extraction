"""The first product of 'The bidder must offer an in-house developed A and in-house B' is not lost."""
import pytest

from backend.app.qualify import checks as C


@pytest.mark.parametrize("text, first", [
    ("The bidder must offer an in-house developed Loan Origination System (LOS) and in-house Collection System", "Loan Origination"),
    ("The vendor shall provide its in-house built Payroll Package and in-house Attendance Package.", "Payroll"),
    ("Bidder should have an in-house developed Treasury Platform and in-house Risk Platform", "Treasury"),
])
def test_both_products_of_the_list_are_read(text, first):
    items = C._product_items(text)
    assert len(items) == 2 and first in items[0], items


def test_must_not_change_a_numbered_oem_list():
    assert C._product_items("The bidder must be an OEM for:. 5.15.1 CBS 5.15.2 Switching solution (ATM, POS, UPI) 5.15.3 FRM") == \
        ["CBS", "Switching solution", "FRM"]


def test_must_not_invent_a_product_from_a_plain_developer_row():
    assert C._product_items("Only the Original Software Developer may bid") == ["Only the Original Software Developer"]
