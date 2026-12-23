"""'The signatory should be authorised by the Board': answered by the board resolution / power of attorney on file."""
import pytest

from backend.app.qualify import checks as C


@pytest.mark.parametrize("text", [
    "The person signing the bid must be authorised by the Board of Directors of the bidder.",
    "Authorised signatory: the signatory of the proposal shall be duly authorized by the partners / directors.",
    "Signing the tender on behalf of the firm requires a signatory authorised by the competent authority of the firm.",
])
def test_signatory_authority_is_answered_by_the_authorisation_document(text):
    assert C.classify({"id": "A", "title": "Signatory", "category": "legal_entity", "requirement": text})[0] == ["authorisation_document"]


@pytest.mark.parametrize("crit", [
    {"category": "blacklisting_debarment", "requirement": "Self-declaration on letterhead signed by the authorised signatory."},
    {"category": "turnover", "requirement": "Average turnover of at least Rs 5 crore, certificate signed by the authorised signatory."},
])
def test_must_not_take_a_paper_signed_by_the_signatory_for_the_condition(crit):
    assert "authorisation_document" not in C.classify({"id": "A", "title": "Row", **crit})[0]
