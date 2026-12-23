"""Quotes from badly scanned pages: accepted only as the page's own words, never with a doubtful figure, name or 'not'."""
import pytest

from backend.app.qualify import garbled
from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.facts import check_fact
from backend.app.qualify.pipeline import scan_notes
from backend.app.qualify.quotes import verify_quote

PAGE = ("Section 4. Running o/ ihe complete platfonn, the vendor needs to choose oneSTQCempaneled provider for 36 months.\n"
        "The vendor shall maintian the citizen poital for Northfield Water Board, order no. NWB/114/2023 of Rs. 4,20,000/-.\n"
        "The vendor shall not sublet the operaton of the citizen poital to any other agencv.\n"
        "Delivered to Eastlake Distriet Council the complete billing softwaie with training.\n")


def check(quote, page=1, pages=None):
    return verify_quote(quote, pages or {1: PAGE, 2: "Annexure. " + "General terms of supply apply to each party. " * 8},
                        "f.pdf", page, allow_garbled=True)


@pytest.mark.parametrize("quote, own_words", [
    ("Running of the complete platform, the vendor needs to choose one STQC empaneled provider for 36 months",
     "Running o/ ihe complete platfonn"),
    ("The vendor shall maintain the citizen portal for Northfield Water Board, order no. NWB/114/2023 of Rs. 4,20,000/-",
     "maintian the citizen poital"),
    ("maintain the citizen portal for Northfield Water Board, order no. NWB/114/2023 of Rs.4,20,000", "citizen poital"),
    ("The vendor shall not sublet the operation of the citizen portal to any other agency", "not sublet the operaton"),
])
def test_garbled_words_are_accepted_as_the_pages_own_text(quote, own_words):
    got = check(quote)
    assert got["verified"] and got["method"] == "scan_garbled" and got["page"] == 1
    assert own_words in got["text"] and got["text"] in PAGE


@pytest.mark.parametrize("quote", [
    "The vendor shall maintain the citizen portal for Northfield Water Board, order no. NWB/114/2023 of Rs. 4,70,000/-",
    "The vendor shall maintain the citizen portal for Northfield Water Board, order no. NWB/174/2023 of Rs. 4,20,000/-",
    "The vendor shall maintain the citizen portal for Southgate Water Board, order no. NWB/114/2023 of Rs. 4,20,000/-",
    "The vendor shall sublet the operation of the citizen portal to any other agency",
    "Running of the complete platform, the vendor need not choose one STQC empaneled provider for 36 months",
    "The vendor completed the citizen portal and runs it for the water board since the first year",
])
def test_changed_figure_name_negation_or_invented_sentence_is_refused(quote):
    assert not check(quote)["verified"]


def test_only_the_named_page_counts():
    assert not check("Running of the complete platform, the vendor needs to choose one STQC empaneled provider", page=2)["verified"]
    assert not verify_quote("Running of the complete platform, the vendor needs to choose one STQC empaneled provider",
                            {1: PAGE}, "f.pdf", 1)["verified"]  # off unless asked for


def test_a_misread_negation_is_never_passed_over():
    page = "The agency shall nol operate the call centie for the municipal corporation during the period."
    got = check("The agency shall operate the call centre for the municipal corporation during the period", pages={1: page})
    assert not got["verified"]


def test_a_garbled_name_is_named_as_unreadable():
    got = check("Delivered to Eastlake District Council the complete billing software with training")
    assert not got["verified"] and got["unreadable"] == "District"


@pytest.mark.parametrize("quote", [
    "The contractor shall operate the help desk of the municipal corporation in both shifts for the full period of 24 months",
    "The contractor shall not operate the help desk of the municipal corporation in both shifts for the full period of 36 months",
    "The contractor shall not operate the help desk of the Cantonment corporation in both shifts for the full period of 24 months",
])
def test_the_rule_holds_for_clean_pages_too(quote):
    page = "The contractor shall not operate the help desk of the municipal corporation in both shifts for the full period of 24 months"
    assert verify_quote(page, {1: page}, "f.pdf", 1)["verified"]
    assert not verify_quote(quote, {1: page}, "f.pdf", 1)["verified"]


def test_an_order_number_label_is_no_negation():
    page = "With reference to your quotation, Work Order No. 45/2023 is placed for supply and installation of the billing software"
    got = verify_quote("With reference to your quotation, Work Order 45/2023 is placed for supply and installation of the billing "
                       "software", {1: page}, "f.pdf", 1)
    assert got["verified"]


def test_a_figure_from_the_next_column_is_not_taken_into_the_quote():
    page = "Supply and commissioning of data centie Rs. 18,21,850/- hardware, networking and connectivity in rental mode"
    assert garbled.match("Supply and commissioning of data centre hardware, networking and connectivity in rental mode",
                         page) is None


def test_evidence_is_flagged_and_unreadable_pages_are_named():
    bag, meta = EvidenceBag("X"), {"_id": "d1", "file_name": "f.pdf"}
    eid = bag.add_quote(meta, {1: PAGE}, "Running of the complete platform, the vendor needs to choose one STQC empaneled provider",
                        fact="platform run", supports="", extracted_by="llm", page=1, values={"project_id": "p1"})
    assert bag.items[0]["scan_garbled"] and "o/ ihe" in bag.items[0]["quote"]
    assert bag.add_quote(meta, {1: PAGE}, "Delivered to Eastlake District Council the complete billing software with training",
                         fact="billing", supports="", extracted_by="llm", page=1, values={"project_id": "p2"}) is None
    part = {"verdict": "Unable to Verify", "evidence_ids": [eid], "assessments": [{"project_id": "p2", "status": "related"}]}
    scan_notes([part], bag)
    assert part["needs_review"] == ["scan garbled, read the page itself: f.pdf p.1",
                                    "scan not readable here: f.pdf p.1 ('District')"]
    assert part["verdict"] == "Unable to Verify"


@pytest.mark.parametrize("fact, quote, status", [
    ("The agency operates the call centre", "The agency shall not operate the call centre", "unsupported"),
    ("The agency does not operate the call centre", "The agency shall operate the call centre", "unsupported"),
    ("The agency does not operate the call centre", "The agency shall not operate the call centre", "supported"),
    ("The agency was selected to operate the call centre", "The agency is selected to operate the call centre on non rental mode "
     "without extra cost", "supported"),
    ("The price is Rs. 5,00,000 excluding GST", "The contract price is Rs. 5,00,000 exclusives of GST", "supported"),
    ("The agency provides an exclusive help desk network", "Providing Exclusive Help Desk Network at the head office", "supported"),
    ("The agency operates the call centre", "No of seats 40: the agency shall operate the call centre", "supported"),
    ("The agency operates the call centre", "Work Order No. 12/2023: the agency shall operate the call centre", "supported"),
])
def test_a_summary_may_not_say_the_opposite_of_its_quote(fact, quote, status):
    assert check_fact(fact, quote)["status"] == status


@pytest.mark.parametrize("quote, taken", [
    ("operate the help desk of the harbour office during public holidays", False),            # 'shall not' cut off before it
    ("The agency for agreed repairs will be charged a penalty for the hours lost.", False),   # two passages glued at the 'not'
    ("shall not operate the help desk of the harbour office during public holidays", True),
    ("maintain the ferry ticketing portal of the harbour office", True),                      # the 'not' is another sentence's
])
def test_a_quote_cut_at_a_negation_is_refused(quote, taken):
    page = ("In other cases the vendor will be charged a penalty for the hours lost. The agency for agreed repairs will not be charged a "
            "penalty for the hours lost: see annexure. The agency shall not operate the help desk of the harbour office during public "
            "holidays. Overtime is not paid. Maintain the ferry ticketing portal of the harbour office.")
    assert verify_quote(quote, {1: page}, "f.pdf", 1, allow_garbled=True)["verified"] is taken


@pytest.mark.parametrize("quote, page, taken", [
    ("The vendor provides hosting services for the ferry portal", "The vendor provides testing services for the ferry portal", False),
    ("The vendor provides hosting services for the ferry portal", "The vendor provides hosling services for the ferry portal", True),
    ("licence renewal module for the ferry office with online forms", "licence removal module for the ferry office with online forms", False),
    ("We are released to certify that the vendor runs the ferry portal", "We are pleased to certify that the vendor runs the ferry portal",
     False),
    ("supply of a port system for the ferry office and its staff", "supply of a report system for the ferry office and its staff", False),
    ("application for the ferry office and all its landing places", "applications z . for the ferry office and all its landing places", True),
])
def test_a_real_word_is_never_a_misreading_of_another(quote, page, taken):
    assert verify_quote(quote, {1: page}, "f.pdf", 1, allow_garbled=True)["verified"] is taken


@pytest.mark.parametrize("quote, page", [
    ("Interface for ticket sales with mobile payment", "| Interface for ticket sales with mobile payment No 1 25,000/- 4,500/- |"),
    ("as per the specifications stated in the sanctioned quotation", "as per the specifications stated in the sanctioned quotation No. "
     "THE VENDOR/PM/7 of last year"),
    ("The tenure of this agreement is five years from the start date", "The tenure of this agreement is five years from the start date "
     "unless terminated sooner"),
])
def test_a_number_label_or_a_later_condition_beside_a_quote_is_no_cut(quote, page):
    assert verify_quote(quote, {1: page}, "f.pdf", 1, allow_garbled=True)["verified"]
