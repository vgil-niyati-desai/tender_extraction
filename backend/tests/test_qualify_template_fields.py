"""Any bracketed field name left in a letter marks it unfilled ('[Bank Name]', '[Bank/ Financial Institution Name]',
'<Client Name>', '[PO No.]', '[Date]'), never the scanner's own marks ('[Signature]', '[Stamp: ...]', '[Seal]',
'[illegible]'). A blank where a name or date belongs marks a client letter unfilled, but not an award paper's
acceptance block left for the vendor."""
from __future__ import annotations

import pytest

from backend.app.qualify import template as T

CC = {"document_type": "Completion Certificate"}


@pytest.mark.parametrize("text", [
    "has successfully completed the implementation and integration of IMPS Switch services for [Bank Name].",
    "Yours faithfully, For [Bank/ Financial Institution Name] Authorized Signatory",
    "This is to certify that <Client Name> has engaged the company.",
    "against work order [PO No.] dated [Date] for the amount of [Amount in Rs]",
    "the project at [Name of the Branch] was completed",
    "Name of the Bank: ____________ Date: ____________",
])
def test_unfilled_fields_mark_a_letter(text):
    assert T.scan(CC, {1: text})["level"] == "template"


@pytest.mark.parametrize("text", [
    "[Signature] [Stamp: Bank seal] Chief Executive Officer",
    "[illegible] [Seal] Authorized Signatory",
    "Design / Development / Implementation completed as per clause [1] and Annexure [A]",
    "Signature: ____________",  # a signature line is filled by hand, not a sign of an unfilled form
])
def test_scanner_marks_and_ordinary_text_are_clean(text):
    assert T.scan(CC, {1: text})["level"] != "template"


def test_an_award_papers_acceptance_block_is_not_an_unfilled_paper():
    page = ("I, ............, being the ............ of the company ACCEPT / DO NOT ACCEPT the award. "
            "SIGNATURE: __________________ DATE: __________________ WITNESS FULL NAMES: __________________")
    assert T.scan({"document_type": "LOI"}, {1: "Letter of award for the system.", 2: page})["level"] != "template"
