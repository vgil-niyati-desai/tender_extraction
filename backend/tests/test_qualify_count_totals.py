"""A total across clients ('at least N banks / clients', 'N branches in all') is added up over distinct proven clients
across projects; N is never required of one project. Reworded positives plus wordings that must not change."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify import experience as X
from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import assess
from backend.app.qualify.policy import MEETS, PARTIAL

BID = date(2025, 6, 30)


# ---------------------------------------------------------------- the number is read as a count

@pytest.mark.parametrize("text,want", [
    ("The bidder must have deployed the solution in at least 40 Co-op. Banks across India.", [40]),
    ("The software shall be a proven product with minimum 12+ satisfied district co-operative banks.", [12]),
    ("Experience of supplying the platform to not less than 25 Pvt. Ltd. clients", [25]),
    ("live in at least 6 Urban Co-op. Societies", [6]),
])
def test_client_total_with_plus_or_abbreviation_is_a_count(text, want):
    assert X.required_counts(text) == want
    assert X.counts_clients(text)


@pytest.mark.parametrize("text,want", [
    ("Two government software development projects in the last five years", [2]),
    ("The application must run in banks having at least 60+ branches of a single bank", []),  # per-project scale
    ("Orders of Rs. 5 Cr. projects each", []),                                                # an amount
    ("CMMI Level 3 and ISO 27001 certified", []),
])
def test_wordings_that_are_not_client_totals_do_not_change(text, want):
    assert X.required_counts(text) == want
    assert not X.counts_clients(text)


@pytest.mark.parametrize("text", ["Scale: at least 40 Co-op. Banks", "Minimum 12+ satisfied clients",
                                  "Minimum scale: 7 banks"])
def test_a_judge_attribute_that_states_the_total_is_a_count_attribute(text):
    assert X._is_count_attr(text)


# ---------------------------------------------------------------- branch totals

@pytest.mark.parametrize("text,want", [
    ("implemented for co-operative banks having more than 300+ branches collectively from all clients", 300),
    ("CBS live at a total of 150 branches", 150),
    ("deployed across 250 branches in all", 250),
    ("rolled out at 1,200 branches put together across the bidder's bank clients", 1200),
])
def test_branch_total_is_read(text, want):
    assert X.branch_total(text) == want


@pytest.mark.parametrize("text", ["at least 50+ branches of a single bank", "a bank with 80 branches",
                                  "two projects in the last 5 years"])
def test_per_project_branch_scale_is_not_a_total(text):
    assert X.branch_total(text) is None


def test_quoted_branches_takes_the_largest_count_of_one_project():
    assert X.quoted_branches(["CBS for HO + 93 branches of the bank", "Phase 1 covered 20 branches"]) == 93
    assert X.quoted_branches(["purchase order for core banking software"]) == 0


# ---------------------------------------------------------------- assess: clients added up across projects

def _bag(entries):
    """entries: (pid, doc, client, quote). One llm evidence item per entry."""
    bag, ids = EvidenceBag("PQ-T"), {}
    for pid, doc, client, quote in entries:
        meta = {"_id": doc, "file_name": f"{doc}.pdf", "document_type": "Completion Certificate",
                "client_name": client}
        ids[doc] = bag.add_quote(meta, {1: quote}, quote, fact="work done", supports="work", extracted_by="llm",
                                 page=1, values={"project_id": pid})
    for item in bag.items:  # the client named on the document, as PMS gives it
        item["client"] = next(c for _, d, c, _ in entries if f"{d}.pdf" == item["file_name"])
    return bag, ids


def _reading(attrs, projects):
    return {"attributes": attrs, "summary": "", "projects": [
        {"project": name, "evidence_ids": [eid], "work_type": "same", "shows": shows, "missing": [],
         "options_shown": {}, "reason": "r", "client_type": "cooperative"} for name, eid, shows in projects]}


CLIENTS = [("p1", "d1", "Alpha Nagari Sahakari Bank Ltd", "Core banking software implemented at Alpha Nagari Bank"),
           ("p2", "d2", "Bravo Urban Co-operative Bank Ltd", "Core banking software implemented at Bravo Urban Bank"),
           ("p3", "d3", "Charlie Peoples Co-op Bank Ltd", "Core banking software implemented at Charlie Bank"),
           # a second, later contract of the first client: the same client counts once
           ("p4", "d4", "Alpha Nagari Sahakari Bank Ltd", "Core banking renewal with DR site at Alpha Nagari Bank")]
TEXT = "The bidder should have implemented its core banking software in at least 4 Co-op. Banks in India."


def test_fewer_clients_than_asked_is_partially_meets_with_the_count_named():
    bag, ids = _bag(CLIENTS)
    attrs = [{"n": 1, "text": "Implemented core banking software", "core": True},
             {"n": 2, "text": "Scale: at least 4 Co-op. Banks", "core": True}]
    reading = _reading(attrs, [("Alpha CBS", ids["d1"], [1]), ("Bravo CBS", ids["d2"], [1]),
                               ("Charlie CBS", ids["d3"], [1]), ("Alpha renewal", ids["d4"], [1])])
    r = assess(TEXT, reading, bag, window=None, bid_date=BID, years_n=None, proof=None, alts=None)
    assert r["verdict"] == PARTIAL
    assert "3 of 4 clients shown" in r["explanation"] and "No project counts" not in r["explanation"]
    assert [a["text"] for a in r["attributes"]] == ["Implemented core banking software"]  # total is not per project


def test_enough_distinct_clients_across_projects_meets():
    extra = CLIENTS + [("p5", "d5", "Delta District Central Co-op Bank Ltd",
                        "Core banking software implemented at Delta District Bank")]
    bag, ids = _bag(extra)
    attrs = [{"n": 1, "text": "Implemented core banking software", "core": True},
             {"n": 2, "text": "Minimum scale: 4 banks", "core": True, "options": ["4 or more banks"]}]
    reading = _reading(attrs, [(n, ids[d], [1]) for n, d in [("Alpha", "d1"), ("Bravo", "d2"), ("Charlie", "d3"),
                                                              ("Alpha renewal", "d4"), ("Delta", "d5")]])
    r = assess(TEXT, reading, bag, window=None, bid_date=BID, years_n=None, proof=None, alts=None)
    assert r["verdict"] == MEETS and "4 distinct clients shown, 4 required" in r["explanation"]


def test_two_clients_of_one_town_are_two_clients():
    # 'Alpha Urban' and 'Alpha District Central' share the town word only: two clients, not one
    assert X.client_identity("Alpha Urban Co-op. Bank Ltd, Alpha") != \
        X.client_identity("The Alpha District Central Co-operative Bank Ltd, Alpha")
    assert X.client_identity("The Golf State Co-operative Bank Ltd, Town") == \
        X.client_identity("Golf State Co-operative Bank Ltd, Town")


def test_project_count_still_counts_projects_not_clients():
    # 'two projects': two projects of one client are two projects (must not change)
    text = "The bidder should have completed two core banking software projects."
    bag, ids = _bag([CLIENTS[0], CLIENTS[3]])
    attrs = [{"n": 1, "text": "Implemented core banking software", "core": True}]
    reading = _reading(attrs, [("Alpha CBS", ids["d1"], [1]), ("Alpha renewal", ids["d4"], [1])])
    r = assess(text, reading, bag, window=None, bid_date=BID, years_n=None, proof=None, alts=None)
    assert r["verdict"] == MEETS and "2 distinct projects shown, 2 required" in r["explanation"]


# ---------------------------------------------------------------- assess: branches added up across clients

BRANCH_TEXT = ("The solution must be implemented in co-operative banks having more than 200+ branches collectively "
               "from all bank clients.")
BRANCH_ATTRS = [{"n": 1, "text": "Core banking software", "core": True},
                {"n": 2, "text": "More than 200+ branches collectively from all clients", "core": True}]


def test_branches_of_distinct_clients_add_up_to_the_total():
    bag, ids = _bag([("p1", "d1", "Echo District Central Co-op Bank Ltd", "CBS rolled out at HO and 120 branches"),
                     ("p2", "d2", "Foxtrot Urban Co-op Bank Ltd", "CBS implemented in all 95 branches of the bank")])
    reading = _reading(BRANCH_ATTRS, [("Echo", ids["d1"], [1]), ("Foxtrot", ids["d2"], [1])])
    r = assess(BRANCH_TEXT, reading, bag, window=None, bid_date=BID, years_n=None, proof=None, alts=None)
    assert r["verdict"] == MEETS and "Branches: 215 quoted across 2 distinct clients" in r["explanation"]


def test_too_few_branches_in_all_is_partially_meets_naming_the_sum():
    bag, ids = _bag([("p1", "d1", "Echo District Central Co-op Bank Ltd", "CBS rolled out at HO and 120 branches")])
    reading = _reading(BRANCH_ATTRS, [("Echo", ids["d1"], [1])])
    r = assess(BRANCH_TEXT, reading, bag, window=None, bid_date=BID, years_n=None, proof=None, alts=None)
    assert r["verdict"] == PARTIAL and "120 of 200 shown across distinct clients" in r["explanation"]
    assert "No project counts" not in r["explanation"]


def test_per_project_branch_scale_stays_a_per_project_condition():
    # must not change: '50+ branches of a single bank' is asked of each project (a project below it is close)
    text = "Implemented in co-operative banks having at least 50+ branches of a single bank."
    bag, ids = _bag([("p1", "d1", "Golf Co-op Bank Ltd", "CBS implemented in the 30 branches of the bank")])
    attrs = [{"n": 1, "text": "Core banking software", "core": True},
             {"n": 2, "text": "At least 50+ branches of a single bank", "core": True}]
    r = assess(text, _reading(attrs, [("Golf", ids["d1"], [1])]), bag, window=None, bid_date=BID, years_n=None,
               proof=None, alts=None)
    assert r["verdict"] == PARTIAL and "Branches:" not in r["explanation"]
