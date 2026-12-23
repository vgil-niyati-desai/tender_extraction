"""Papers the PMS record dates after the bid could not be submitted with it: they never carry a project."""
from datetime import date

import pytest

from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import assess

BID = date(2026, 3, 17)


def verdict(*papers, dates=()):
    """papers: (document type, record date); dates: (paper number, page date, role)."""
    b = EvidenceBag("X")
    for n, (kind, when) in enumerate(papers, 1):
        b.items.append({"id": f"X/E{n}", "pms_doc_id": f"d{n}", "file_name": f"paper{n}.pdf", "document_type": kind, "document_date": when,
                        "page": 1, "client": "Lakeside Water Board", "project_title": "Billing", "extracted_by": "llm", "quote_verified": True,
                        "fact": "f", "quote": "The vendor implemented the billing system of the water board", "values": {"project_id": "p"}})
    for n, (paper, when, role) in enumerate(dates, 50):
        kind = papers[paper - 1][0]
        b.items.append({**b.items[paper - 1], "id": f"X/E{n}", "extracted_by": "pattern", "quote": f"dated {when}",
                        "values": {"project_id": "p", "date": when, "role": role, "document_type": kind}})
    r = {"attributes": [{"n": 1, "text": "Billing system implemented", "core": True, "options": []}],
         "projects": [{"project": "Billing", "evidence_ids": [f"X/E{n}" for n in range(1, len(papers) + 1)], "work_type": "same",
                       "client_type": "govt", "shows": [1], "missing": [], "options_shown": {}, "reason": "r"}]}
    return assess("The bidder should have implemented a billing system", r, b, window=None, bid_date=BID, years_n=None, proof=None, alts=None)


CC, WO = "Completion Certificate", "Work Order"


@pytest.mark.parametrize("papers, dates, expected", [
    ([(CC, "2025-06-01")], [], "Meets"),
    ([(CC, None)], [], "Meets"),                                                   # no record date: nothing to hold against it
    ([(WO, "2026-05-26")], [], "Unable to Verify"),
    ([(WO, "2026-05-26")], [(1, "2025-11-11", "document")], "Unable to Verify"),   # the page date is another paper's, or misread
    ([(CC, "2026-06-10")], [], "Unable to Verify"),
    ([(CC, "2026-06-10")], [(1, "2025-02-01", "end")], "Partially Meets"),         # a later letter that states an earlier fact
    ([(WO, "2025-01-05"), (CC, "2026-06-10")], [], "Partially Meets"),             # award in time, completion shown only later
])
def test_papers_dated_after_the_bid(papers, dates, expected):
    r = verdict(*papers, dates=dates)
    assert r["verdict"] == expected
    if expected != "Meets":
        assert "dated after 2026-03-17" in r["explanation"]
