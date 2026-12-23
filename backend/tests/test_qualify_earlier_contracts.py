"""Several contracts for one client: the contract inside the date window (or on or before the bid date) is read and
used, not the latest; a later order never hides earlier contracts the tender accepts. Reworded positives plus cases
that must not change."""
from __future__ import annotations

from datetime import date

from backend.app.qualify import experience as X
from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import assess
from backend.app.qualify.policy import MEETS, UTV

BID = date(2024, 6, 30)


def _p(pid, client, title, *docs):
    return {"id": pid, "client": client, "title": title,
            "documents": [{"id": f"{pid}-{i}", "document_type": t, "document_date": d, "file_name": f"{pid}-{i}.pdf"}
                          for i, (t, d) in enumerate(docs)]}


LATER = _p("late", "Kilo State Co-operative Bank Ltd, Town", "Security operations centre",
           ("Purchase Order", "2025-02-10"))
EARLIER = _p("early", "The Kilo State Co-operative Bank Ltd, Town", "Core banking with SOC and DR services",
             ("Contract", "2022-03-01"), ("Completion Certificate", "2023-11-20"))
OTHER_SAME_TOWN = _p("town", "Kilo Urban Co-op. Bank Ltd, Town", "Core banking with SOC", ("Contract", "2021-05-05"))
UNRELATED = _p("lima", "Lima Peoples Co-op Bank Ltd", "Mobile app", ("Work Order", "2020-01-01"))


def test_a_later_order_brings_in_the_same_clients_earlier_contract():
    got = X.earlier_contracts([LATER, EARLIER, OTHER_SAME_TOWN, UNRELATED], [LATER], None, BID, ["SOC"])
    assert [q["id"] for q, _ in got] == ["early"]
    assert "earlier contract of the same client" in got[0][1]


def test_an_order_older_than_the_look_back_brings_in_the_in_window_renewal():
    old = _p("old", "Mike Co-operative Bank Ltd", "Core banking", ("Work Order", "2014-03-28"))
    renewal = _p("ren", "Mike Co-operative Bank Ltd", "Core banking renewal", ("Agreement", "2021-02-18"))
    got = X.earlier_contracts([old, renewal], [old], date(2019, 6, 30), BID, ["core banking"])
    assert [q["id"] for q, _ in got] == ["ren"]


def test_no_sibling_when_the_project_already_has_a_contract_in_range():
    in_range = _p("ok", "Kilo State Co-operative Bank Ltd, Town", "SOC", ("Purchase Order", "2023-01-10"))
    assert X.earlier_contracts([in_range, EARLIER], [in_range], None, BID, ["SOC"]) == []


def test_no_sibling_without_a_reference_date_or_window_or_from_another_client():
    assert X.earlier_contracts([LATER, EARLIER], [LATER], None, None) == []
    # a client of the same town is another client; its contract is never brought in
    assert X.earlier_contracts([LATER, OTHER_SAME_TOWN], [LATER], None, BID, ["SOC"]) == []
    # the same client's other record dated only after the bid date too: nothing to add
    later2 = _p("late2", "Kilo State Co-operative Bank Ltd", "eKYC", ("Purchase Order", "2025-03-01"))
    assert X.earlier_contracts([LATER, later2], [LATER], None, BID) == []


class _PMS:
    def __init__(self, detail):
        self.detail = detail

    def get(self, cmd, **kw):
        return self.detail


class _Ctx:
    def __init__(self, detail):
        self.pms = _PMS(detail)


def test_proof_documents_prefer_the_contract_dated_before_the_bid():
    detail = _p("x", "Kilo", "CBS", ("Contract", "2025-01-15"), ("Contract", "2022-02-02"),
                ("Completion Certificate", "2025-04-01"), ("Completion Certificate", "2023-09-01"))
    _, docs = X._proof_docs(_Ctx(detail), {"id": "x"}, window=None, cutoff=BID)
    assert [d["document_date"] for d in docs] == ["2023-09-01", "2022-02-02"]


def test_proof_documents_prefer_the_contract_inside_the_window_over_an_older_one():
    detail = _p("x", "Kilo", "CBS", ("Agreement", "2014-03-28"), ("Agreement", "2021-03-01"))
    _, docs = X._proof_docs(_Ctx(detail), {"id": "x"}, window=date(2019, 6, 30), cutoff=BID)
    assert [d["document_date"] for d in docs] == ["2021-03-01"]


def test_proof_documents_without_a_range_keep_the_old_order():
    detail = _p("x", "Kilo", "CBS", ("Contract", "2025-01-15"), ("Contract", "2022-02-02"),
                ("Completion Certificate", "2025-04-01"))
    _, docs = X._proof_docs(_Ctx(detail), {"id": "x"})
    assert [d["document_date"] for d in docs] == ["2025-04-01", "2022-02-02"]


# ---------------------------------------------------------------- assess: dates of every cited contract

TEXT = "The bidder should have implemented a security operations centre for a BFSI client in India."
PROOF = "Copy of contract document or experience letter from the client"


def _bag():
    bag = EvidenceBag("PQ-S")
    ids = {}
    for pid, doc, dtype, quote, when in [
            ("late", "po25", "Purchase Order", "Order placed for implementation of the security operations centre",
             "2025-02-10"),
            ("late", "po25b", "Purchase Order", "Security operations centre to run 24x7 for the bank", None),
            ("early", "ct22", "Contract", "Scope of work: security operations centre for the bank", "2022-03-01")]:
        meta = {"_id": doc, "file_name": f"{doc}.pdf", "document_type": dtype}
        ids[doc] = bag.add_quote(meta, {1: quote}, quote, fact="SOC", supports="work", extracted_by="llm", page=1,
                                 values={"project_id": pid})
        if when:
            line = f"Date: {when}"
            bag.add_quote(meta, {1: quote + "\n" + line}, line, fact=f"award date {when}", supports="dates",
                          extracted_by="pattern", page=1,
                          values={"project_id": pid, "date": when, "role": "document", "document_type": dtype})
    return bag, ids


def _reading(ids):
    return {"attributes": [{"n": 1, "text": "Implemented security operations centre", "core": True}], "summary": "",
            "projects": [{"project": "SOC | Kilo State Co-operative Bank", "evidence_ids": ids, "work_type": "same",
                          "shows": [1], "missing": [], "options_shown": {}, "reason": "r", "client_type": "bfsi"}]}


def test_an_earlier_contract_cited_with_a_later_order_places_the_work_before_the_bid():
    bag, ids = _bag()
    r = assess(TEXT, _reading([ids["po25"], ids["po25b"], ids["ct22"]]), bag, window=None, bid_date=BID,
               years_n=None, proof=PROOF, alts=None)
    # possible, never proven: the date is the earlier contract's, and an order or contract shows no completion
    assert r["verdict"] == "Partially Meets" and "2022-03-01" in [d for d, _ in r["assessments"][0]["dates"]]


def test_only_a_later_order_still_does_not_count():
    # must not change: every quote-backed date of the cited work is after the bid date
    bag, ids = _bag()
    r = assess(TEXT, _reading([ids["po25"], ids["po25b"]]), bag, window=None, bid_date=BID, years_n=None,
               proof=PROOF, alts=None)
    assert r["verdict"] == UTV and "after 2024-06-30" in r["explanation"]
