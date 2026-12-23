"""Turnover asked from Indian operations only is a part of its own: total turnover does not show it."""
import pytest

from backend.app.qualify import checks as C


@pytest.mark.parametrize("text", [
    "Average turnover of Rs 20 crore in the last three years exclusively from its Indian operations.",
    "The annual turnover should be more than Rs 5 crore solely from operations in India.",
    "Minimum turnover of Rs 10 crore from Indian operations during FY 2023-24 to 2025-26.",
])
def test_india_only_turnover_is_a_segment(text):
    assert C.turnover_segment(text) == "Indian operations"


@pytest.mark.parametrize("text", ["The bidder, an Indian company, should have a turnover of Rs 10 crore in the last three years.",
                                  "Average turnover of Rs 10 crore; the bidder must have operations in India."])
def test_must_not_read_an_indian_company_as_india_only_turnover(text):
    assert C.turnover_segment(text) != "Indian operations"
