"""A list of documents to be submitted: a paper that proves a qualification is a bid condition, the rest is paperwork."""
import pytest

from backend.app.rubric.documents import listed_documents, proves, use_listed_documents
from backend.app.rubric.relations import is_bid
from backend.tests.test_rubric_pq_completeness import row

PAPERS = ["Copy of GST registration certificate", "PAN card of the firm", "Certificate of incorporation or partnership deed", "Work orders and completion certificates of similar projects",
          "Audited balance sheets for the last three years", "ISO 9001 certificate, if available", "Covering letter on letterhead", "Tender fee receipt", "Format A duly filled and signed", "Index of the documents"]
KEPT = ["GST registration", "PAN", "Registration of the bidder", "Experience", "Audited accounts and turnover", "ISO9001 certificate"]
LEADS = ["The following mandatory documents shall be submitted with the technical bid:", "MANDATORY DOCUMENTS TO BE SUBMITTED", "List of documents to be uploaded -",
         "The bidder has to enclose the below mentioned documents in cover 1.", "Documents required for eligibility"]


def page(lead, items, style):
    marks = {"1.": lambda i: f"{i}. ", "(a)": lambda i: f"({'abcdefghijkl'[i - 1]}) ", "5.1": lambda i: f"5.{i} ", "bullet": lambda i: "\u2022 ", "wingding": lambda i: "\uf0a7 ",
             "alone": lambda i: f"{'abcdefghijkl'[i - 1]}\n", "row": lambda i: f"{i} ", "number alone": lambda i: f"{i}\n"}[style]
    body = "\n".join(marks(i) + t for i, t in enumerate(items, 1))
    return [{"file": "rfp.pdf", "page": 7, "text": f"4.2 The bid shall reach the office in time.\n{lead}\n{body}\n9.1 The bids will be opened on the due date."}]


@pytest.mark.parametrize("style", ["1.", "(a)", "5.1", "bullet", "wingding", "alone", "row", "number alone"])
@pytest.mark.parametrize("lead", LEADS)
def test_every_layout_gives_the_papers_that_prove_a_qualification(lead, style):
    pages = page(lead, PAPERS, style)
    rows, stats = use_listed_documents([], pages)
    assert [r["title"] for r in rows] == KEPT and stats["added"] == 6
    assert all(is_bid(r) and r["rfp_page"] == "p.7" and r["source_quote"] in " ".join(pages[0]["text"].split()) for r in rows)
    assert [bool(r.get("applies_if")) for r in rows] == [False] * 5 + [True] and "optional" in rows[-1]["applies_if"]
    assert len({r["id"] for r in rows}) == 6


def test_a_list_printed_in_one_line():
    text = "Documents to be submitted: (i) GST certificate (ii) PAN card (iii) Income tax returns of three years (iv) EMD receipt (v) Bid form"
    rows, _ = use_listed_documents([], [{"file": "rfp.pdf", "page": 1, "text": text}])
    assert [r["title"] for r in rows] == ["GST registration", "PAN", "Income-tax returns"]


def test_a_condition_with_a_row_gets_the_paper_as_proof_and_no_second_row():
    have = [row("PQ-1", "The bidder must have an average turnover of Rs 5 crore.", cat="turnover", evidence_required="CA certificate"),
            row("PQ-2", "The bidder must have completed three similar projects.", cat="experience_similar_works"),
            row("PQ-3", "The bidder must be registered under GST and hold a PAN.", cat="tax_registration", evidence_required="Copies of GST and PAN"),
            row("PQ-4", "The bidder must be a company registered in India.", cat="legal_entity")]
    rows, stats = use_listed_documents(have, page(LEADS[0], PAPERS, "1."))
    assert [r["title"] for r in rows[4:]] == ["ISO9001 certificate"] and stats["added"] == 1
    assert rows[0]["evidence_required"] == "CA certificate; Audited balance sheets for the last three years (p.7)"
    assert "Work orders and completion certificates" in rows[1]["evidence_required"] and rows[2]["evidence_required"] == "Copies of GST and PAN"
    again, stats = use_listed_documents(rows, page(LEADS[0], PAPERS, "1."))
    assert stats["added"] == stats["attached"] == 0 and len(again) == 5


def test_an_item_filed_as_paperwork_is_promoted_instead_of_doubled():
    filed = dict(row("PQ-H9", "Copy of GST registration certificate"), stage="submission", harvested=True)
    rows, stats = use_listed_documents([filed], page(LEADS[0], PAPERS[:1] + PAPERS[6:], "1."))
    assert stats == {"listed": 1, "attached": 0, "promoted": 1, "added": 0} and is_bid(rows[0]) and rows[0]["category"] == "tax_registration" and len(rows) == 1


@pytest.mark.parametrize("lead", ["Vendors should upload the following documents during the registration process:", "The successful bidder shall submit the following documents before the agreement:",
                                  "The following documents shall be attached to the invoice for payment:", "To claim exemption from EMD the following documents are required:",
                                  "The financial bid shall contain the following documents:", "Documents required for the award of marks:"])
def test_a_list_for_another_purpose_is_left_alone(lead):
    assert use_listed_documents([], page(lead, PAPERS, "1."))[0] == []


@pytest.mark.parametrize("text", [
    "3 DOCUMENTS TO BE SUBMITTED ........ 12\n4 GST AND TAXES ........ 13\n5 WORK ORDERS ........ 14", "The Bank will provide the following to the vendor:\n1. Work orders\n2. Audited balance sheets",
    "The bidder confirms the required documents in support thereof.\n1. Work orders are listed.\n2. GST is paid.",
])
def test_contents_pages_and_passing_mentions_are_no_list(text):
    assert use_listed_documents([], [{"file": "rfp.pdf", "page": 1, "text": text}])[0] == []


@pytest.mark.parametrize("paper,kinds", [
    ("GST registration certificate", ["gst"]), ("Firm registration, PAN and GST", ["gst", "pan", "entity"]), ("Udyam certificate for claiming EMD exemption", []), ("Power of attorney of the signatory", []),
    ("Bid form with GST number", []), ("Undertaking accepting all the terms and conditions", []), ("Self-declaration of not being blacklisted", ["blacklisting"]), ("Manufacturer's authorisation form", ["oem"]),
    ("HR certificate stating the number of employees", ["staff"]), ("CVs of the project team", []), ("Bank details and cancelled cheque", []), ("Projects done as sub-contractor will not be considered as experience", []),
])
def test_what_a_paper_proves(paper, kinds):
    assert sorted(proves(paper)) == sorted(kinds)


def test_a_list_goes_on_after_a_page_break():
    text = page(LEADS[0], PAPERS, "1.")[0]["text"].split("5. Audited")
    pages = [{"file": "rfp.pdf", "page": 7, "text": text[0] + "\nSignature of the Bidder with seal\nPage 7 of 40"}, {"file": "rfp.pdf", "page": 8, "text": "5. Audited" + text[1]}]
    assert [i.page for i in listed_documents(pages)] == [7] * 4 + [8] * 6


def test_a_condition_known_as_another_version_is_not_added_again():
    text = "The bidder must hold a valid ISO 9001 or CMMI certificate."
    have = row("PQ-1", "The bidder must hold ISO 27001:2022 and PCI DSS.", cat="certification", variants=[{"text": "The bidder must hold ISO 27001:2022 and PCI DSS.", "governs": True}, {"text": text, "governs": False}])
    pages = [{"file": "a.pdf", "page": 1, "text": f"Documents to be submitted\n1. {text}\n2. Copy of the tender document"}]
    assert use_listed_documents([have], pages)[1]["added"] == 0
