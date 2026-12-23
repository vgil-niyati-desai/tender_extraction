"""A paper the bidder writes himself is known by its role in the condition, never by a word (DECISIONS 16)."""
import pytest

from backend.app.qualify.enclosed import bidders_own_paper


@pytest.mark.parametrize("words, condition", [
    ("an undertaking on Rs. 100 stamp paper", "The bidder shall submit an undertaking on Rs. 100 stamp paper."),
    ("company profile to be enclosed", "Valid GST registration; company profile to be enclosed."),
    ("company profile", "The bidder should have GST registration. Submit company profile and covering letter on its letterhead."),
    ("covering letter on its letterhead", "The bidder should have GST registration. Submit company profile and covering letter on its letterhead."),
    ("bank account details", "The bidder must provide valid copies of PAN, GST registration, bank account details, and an organizational profile."),
    ("an organizational profile", "The bidder must provide valid copies of PAN, GST registration, bank account details, and an organizational profile."),
    ("an undertaking", "The bidder must be registered under GST and shall furnish an undertaking in the prescribed format."),
    ("duly filled in tender form", "The bidder shall submit the duly filled in tender form."),
    ("self-declaration as per Annexure B", "PAN and GST. The agency must enclose self-declaration as per Annexure B.")])
def test_a_paper_the_condition_asks_the_bidder_to_hand_in(words, condition):
    assert bidders_own_paper(words, condition)


@pytest.mark.parametrize("words, condition", [
    ("undertaking", "The client must be a State undertaking."), ("a State undertaking", "The client must be a State undertaking."), ("undertaking", "The bidder shall submit an undertaking."),
    ("Central / State Government undertaking", "Two projects for a Central / State Government undertaking."), ("Government undertaking", "The bidder shall submit a work order of a Central / State Government undertaking."),
    ("public sector undertaking", "The bidder shall submit work orders from a public sector undertaking."), ("an undertaking", "The bidder shall submit a work order from an undertaking of the State."),
    ("an undertaking", "The bidder shall submit work orders of an undertaking, bank or board."), ("an undertaking", "The bidder shall submit an undertaking. The client must be an undertaking of the State."),
    ("profile of projects", "The bidder shall submit a profile of projects."), ("company profile", "The bidder shall submit a company profile of similar projects."), ("bank", "The client must be a bank."),
    ("a bank", "The bidder shall submit the order of a bank."), ("bank details", "The bidder shall submit bank details of three clients."), ("declaration of dividend", "The bidder shall submit the declaration of dividend."),
    ("an undertaking", "The bidder shall submit an undertaking that its turnover is Rs. 50 crore."), ("undertaking that its turnover is Rs. 50 crore", "Submit an undertaking that its turnover is Rs. 50 crore."),
    ("bank account details", "The bidder must have bank account details verified by the authority."), ("company profile", "The bidder must have a strong company profile."),
    ("banker's certificate", "The bidder shall submit a banker's certificate."), ("cancelled cheque", "The bidder shall submit a cancelled cheque."), ("CA certificate on letterhead", "Submit CA certificate on letterhead."),
    ("company profile certified by a chartered accountant", "Submit company profile certified by a chartered accountant."), ("a covering letter", "The words stand nowhere in this condition."), ("", "Submit company profile.")])
def test_must_not_excuse_a_party_a_client_a_kind_of_work_or_an_unclear_role(words, condition):
    assert not bidders_own_paper(words, condition)
