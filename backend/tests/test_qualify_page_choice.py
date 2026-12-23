"""The pages read in a long document are those that hold the requirement's words, not only the first four."""
import pytest

from backend.app.qualify import pages as PG
from backend.app.qualify.experience import _read_for

FILL = "General terms. Each party keeps the other informed. Notices are sent by post to the registered address. "


def book(n, **special):
    return {i: special.get(f"p{i}", FILL * 3) for i in range(1, n + 1)}


@pytest.mark.parametrize("requirement, keywords, page_text", [
    ("The bidder should have run a network operations centre (NOC) for a bank", ["network operations centre"],
     "The vendor shall set up a Network Operations Centre and watch all links day and night."),
    ("Experience of laboratory information systems for hospitals", [], "Module 7: laboratory information system with sample tracking."),
    ("The bidder shall have run an e-auction platform for a statutory body", [], "The eAuction platform is operated by the vendor."),
    ("Experience in disaster recovery hosting", ["disaster recovery"], "Annexure: thedisasterrecovery site is hosted by the vendor."),
])
def test_the_page_that_names_the_work_is_read(requirement, keywords, page_text):
    chosen = PG.choose({"search_keywords": keywords}, requirement, book(40, p31=page_text))
    assert 31 in chosen and {1, 2, 3} <= set(chosen) and len(chosen) <= PG.FIRST + PG.BEST


def test_price_pages_are_added_only_for_a_minimum_value():
    pages = book(40, p27="The contract price is: Rs. 2,75,00,000/- exclusive of taxes.")
    crit, text = {}, "Experience of laboratory systems"
    assert 27 in PG.choose(crit, text, pages, value=True)
    assert 27 not in PG.choose(crit, text, pages)


def test_words_of_every_tender_or_a_page_without_the_words_choose_nothing():
    pages = book(40, p20="The successful bidder shall submit completion certificates of similar projects for each client.")
    assert PG.choose({}, "The bidder should have completed similar projects for clients", pages) == [1, 2, 3]


class Pms:
    """A 30-page document whose answers stop at page 12 when the whole text is asked."""
    def __init__(self, last):
        self.last, self.asked = last, []

    def doc(self, doc_id, pages=None, max_chars=12000):
        self.asked.append(pages)
        lo, hi = (int(x) for x in pages.split("-")) if pages else (1, 12)
        text = book(self.last, p26="The vendor operates the ferry ticketing system.")
        return {"_pages_available": list(range(1, self.last + 1))}, {n: text[n] for n in text if lo <= n <= hi}


def test_a_long_document_is_read_to_its_end_and_a_short_one_only_once():
    long, short = Pms(30), Pms(3)
    _, got = _read_for(long, {}, "Experience of ferry ticketing", {"id": "d", "document_type": "Contract"})
    assert 26 in got and long.asked == ["1-4", None, "13-30"]
    _, got = _read_for(short, {}, "Experience of ferry ticketing", {"id": "d", "document_type": "Contract"})
    assert sorted(got) == [1, 2, 3] and short.asked == ["1-4"]
