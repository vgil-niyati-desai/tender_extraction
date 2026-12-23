"""A claim word of a summary must be the quote's own word or a scan misreading of it, never a look-alike real word."""
import pytest

from backend.app.qualify.facts import check_fact


@pytest.mark.parametrize("fact, quote", [
    ("The vendor hosts the application", "The total cost of the application is payable in two parts"),
    ("The vendor operates the system", "The cooperative society bought the system from the vendor"),
    ("The vendor operates the system", "The co-operative society bought the system from the vendor"),
    ("The agency operated the ferry ticket system", "The agency supplied the ferry ticket system and co-operated with the staff"),
    ("The firm completed the survey", "The firm shall take up the survey; it is to be completed by March 2025"),
    ("Hosting of the portal is included", "Testing of the portal is included in the price"),
])
def test_must_not_take_a_real_word_for_another(fact, quote):
    assert check_fact(fact, quote)["status"] == "unsupported"


@pytest.mark.parametrize("fact, quote", [
    ("Development of the web portal", "Developmcnt of the web ponal for the Board"),
    ("Maintenance of the system for five years", "Maintenancc of the system for five years"),
    ("The vendor hosts the application", "The vendor shall host the application at its site"),
    ("The client is a Co-operative Bank", "THE LAKESIDE COOPERATIVE BANK LTD"),
    ("The firm completed the survey", "The survey to be completed by March was completed in February"),
    ("The work includes migration of data", "has successfully migrated the data of all branches"),
])
def test_a_misread_word_still_counts(fact, quote):
    assert check_fact(fact, quote)["missing_terms"] == []
