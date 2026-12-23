"""A project with no quote-backed date in a look-back row is read further: its own orders (PO / work order / LoI /
agreement) state their date ('Date: 12.03.2024', 'dated 05/01/2024', 'PO No. ... Dt. ...'), which is kept as a
verified quote. When no date can be read the project counts at most as possible, and only if the PMS record's date fits; else
it stays uncounted, named with 'date not shown in the documents'. An offer, quotation or reference date is never read as the order's date."""
from __future__ import annotations

import re
from datetime import date

import pytest

from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.experience import _dates, assess, check_experience, order_date_facts
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.policy import PARTIAL, UTV

BID = date(2026, 12, 18)
WINDOW = date(2021, 12, 18)
TEXT = "Bidder must have successfully executed at least one full scale ERP project in last 5 years"


# ---- reading the order's own date


def test_order_dates_next_to_the_order_number_are_read():
    cases = {"PO No. 4500012345 Dt. 05.01.2024": date(2024, 1, 5),
             "P.O. No: 123 Dtd. 05.01.2024": date(2024, 1, 5),
             "Work Order No. WO/12/2024 Dt.12-03-2024": date(2024, 3, 12),
             "LoI No. 7, dated 3rd March 2025": date(2025, 3, 3),
             "Contract No. ABC/2023/77 dated 15/06/2023": date(2023, 6, 15),
             "Order Date: 12 March 2024": date(2024, 3, 12),
             "Purchase Order Date :\n12.03.2024": date(2024, 3, 12)}
    for text, want in cases.items():
        page = "Header line\n" + text + "\nTerms follow"
        got = order_date_facts(page)
        assert [g["date"] for g in got] == [want], text
        assert got[0]["role"] == "award" and got[0]["quote"] in page  # the exact page substring


def test_offer_quotation_and_reference_dates_are_not_the_orders_date():
    for text in ("Terms as per Approved Offer No. by Offer Dated 04-02-2025",
                 "Quotation No. 55 Dt. 01.02.2024",
                 "Party Ref By Qtn On : By offer\nNAGPUR 440015\nDate.        : 04/02/2025",
                 "Delivery within 30 days from 05.01.2024",
                 "Ref: our letter dated 05.01.2024"):
        assert order_date_facts(text) == [], text


class _Docs(Ctx):
    def __init__(self, docs):
        super().__init__(None, QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
        self._fake = docs

    def doc(self, doc_id, pages=None, max_chars=12000):
        dtype, pgs = self._fake[doc_id]
        return {"_id": doc_id, "file_name": f"{doc_id}.pdf", "document_type": dtype}, pgs


def test_an_orders_own_date_is_kept_as_a_verified_award_date():
    ctx = _Docs({"po": ("Purchase Order", {1: "PURCHASE ORDER\nPO No. 4500012345 Dt. 05.01.2024\nERP software"}),
                 "cc": ("Completion Certificate", {1: "Certificate\nPO No. 4500012345 Dt. 05.01.2024 completed"})})
    bag = EvidenceBag("PQ-X")
    _dates(ctx, {"id": "po"}, {"id": "p"}, bag)
    got = [(e["values"]["date"], e["values"]["role"], e["quote"]) for e in bag.items]
    assert got == [("2024-01-05", "award", "PO No. 4500012345 Dt. 05.01.2024")]
    assert bag.items[0]["quote_verified"]
    # the reader is for award documents; a certificate's dates come from the general labels only
    bag2 = EvidenceBag("PQ-X")
    _dates(ctx, {"id": "cc"}, {"id": "p"}, bag2)
    assert bag2.items == []


def test_a_date_the_general_labels_already_read_is_not_doubled():
    ctx = _Docs({"wo": ("Work Order", {1: "WORK ORDER\nWork Order No. 12 dated 05.01.2024\nERP"})})
    bag = EvidenceBag("PQ-X")
    _dates(ctx, {"id": "wo"}, {"id": "p"}, bag)
    assert [(e["values"]["date"], e["values"]["role"]) for e in bag.items] == [("2024-01-05", "award")]


# ---- assess: an undated project


def _undated_bag(order_page=None):
    bag = EvidenceBag("PQ-X")
    meta = {"_id": "wo1", "file_name": "wo1.pdf", "document_type": "Work Order"}
    page = "WORK ORDER\nIBS web based ERP software for the plant, 40 users\nTotal Order Value Rs 14,16,000"
    eid = bag.add_quote(meta, {1: page}, "IBS web based ERP software for the plant, 40 users", fact="ERP",
                        supports="work", extracted_by="llm", page=1, values={"project_id": "p"})
    if order_page:
        meta2 = {"_id": "wo2", "file_name": "wo2.pdf", "document_type": "Work Order"}
        for d in order_date_facts(order_page):
            bag.add_quote(meta2, {1: order_page}, d["quote"], fact="award date", supports="dates",
                          extracted_by="pattern", page=1,
                          values={"project_id": "p", "date": d["date"].isoformat(), "role": d["role"],
                                  "document_type": "Work Order"})
    return bag, eid


def _reading(eid):
    return {"attributes": [{"n": 1, "text": "Full scale ERP project", "core": True}], "summary": "s",
            "projects": [{"project": "Plant ERP", "evidence_ids": [eid], "work_type": "same", "client_type": "private",
                          "shows": [1], "options_shown": {}, "reason": "r"}]}


def _assess(bag, eid, reading=None):
    return assess(TEXT, reading or _reading(eid), bag, window=WINDOW, bid_date=BID, years_n=None, proof="Copy of the work order",
                  alts=None)


def test_an_undated_project_stays_uncounted_and_is_named():
    bag, eid = _undated_bag()
    r = _assess(bag, eid)
    assert r["verdict"] == UTV
    a = r["assessments"][0]
    assert a["status"] == "related" and a["undated_status"] == "close"  # an order shows the award only
    assert "date not shown in the documents" in r["explanation"]


def test_the_orders_own_date_places_it_in_the_window():
    bag, eid = _undated_bag("WORK ORDER\nPO No. 4500012345 Dt. 05.01.2025\nTerms")
    r = _assess(bag, eid)
    assert r["verdict"] == PARTIAL and r["assessments"][0]["undated_status"] is None  # in time; an order is no completion
    assert "date not shown" not in r["explanation"] and "award is shown, completed work is not" in r["explanation"]


def test_an_order_dated_before_the_window_still_does_not_count():
    bag, eid = _undated_bag("WORK ORDER\nPO No. 4500012345 Dt. 05.01.2019\nTerms")
    r = _assess(bag, eid)
    assert r["verdict"] == UTV and "before the look-back start" in r["explanation"]
    assert r["assessments"][0]["undated_status"] is None  # dated (outside): not a project to read further


def test_the_missing_date_is_named_among_the_projects_not_counted():
    bag, eid = _undated_bag()
    meta = {"_id": "x", "file_name": "x.pdf", "document_type": "Completion Certificate"}
    page = "Certificate\nERP software implemented at the mill\nDate: 10/10/2016"
    eid2 = bag.add_quote(meta, {1: page}, "ERP software implemented at the mill", fact="ERP", supports="work",
                         extracted_by="llm", page=1, values={"project_id": "q"})
    bag.add_quote(meta, {1: page}, "Date: 10/10/2016", fact="d", supports="dates", extracted_by="pattern", page=1,
                  values={"project_id": "q", "date": "2016-10-10", "role": "document",
                          "document_type": "Completion Certificate"})
    reading = _reading(eid)
    # the dated (outside the window) project first: it is the 'closest', the undated one is among the others
    reading["projects"].insert(0, {"project": "Mill ERP", "evidence_ids": [eid2], "work_type": "same",
                                   "client_type": "private", "shows": [1], "options_shown": {}, "reason": "r"})
    r = _assess(bag, eid, reading)
    assert r["verdict"] == UTV
    others = r["explanation"].split("Other projects read, not counted:")[1]
    assert "Plant ERP (date not shown in the documents" in others


# ---- the whole flow: the date refetch reads the project's other order


class _PMS:
    def __init__(self, project):
        self.project = project

    def get(self, command, **args):
        if command == "project":
            return self.project
        return {"results": []}


class _LLM:
    enabled = True
    judge_model = "judge"

    def json_call(self, name, system, user, **kw):
        if name == "extract":
            if "wo1.pdf" in user:
                return {"relevant": True, "facts": [{"fact": "ERP for the plant", "page": 1, "aspect": "work",
                                                     "quote": "IBS web based ERP software for the plant, 40 users"}]}
            return {"facts": []}
        if name == "judge":
            ids = re.findall(r"\[(PQ-X/E\d+)\]", user)
            return {"attributes": [{"n": 1, "text": "Full scale ERP project", "core": True}], "summary": "s",
                    "projects": [{"project": "Plant ERP", "evidence_ids": ids, "work_type": "same",
                                  "client_type": "private", "shows": [1], "options_shown": {}, "reason": "r"}]}
        return {}


class _FlowCtx(Ctx):
    def __init__(self, project, pages):
        super().__init__(_PMS(project), _LLM(), BID, {"title": "ERP"})
        self._project, self._pages = project, pages

    def projects(self):
        return [self._project]

    def doc(self, doc_id, pages=None, max_chars=12000):
        d = next(x for x in self._project["documents"] if x["id"] == doc_id)
        return {"_id": doc_id, "file_name": d["file_name"], "document_type": d["document_type"]}, self._pages[doc_id]


def _flow(second_copy_page):
    project = {"id": "p", "title": "ERP software for the plant", "client": "Alpha Foods Pvt Ltd",
               "start_date": "2025-01-05", "documents": [
                   {"id": "wo1", "document_type": "Work Order", "document_date": "2025-01-01", "file_name": "wo1.pdf"},
                   {"id": "wo2", "document_type": "Work Order", "document_date": "2025-01-05", "file_name": "wo2.pdf"}]}
    pages = {"wo1": {1: "WORK ORDER\nIBS web based ERP software for the plant, 40 users\nOffer Dated 04-12-2024"},
             "wo2": {1: second_copy_page}}
    crit = {"id": "PQ-X", "requirement": TEXT, "evidence_required": "Copy of the work order", "check_types": ["similar_experience"],
            "search_keywords": ["ERP"]}
    parts, info = check_experience(_FlowCtx(project, pages), crit, EvidenceBag("PQ-X"), "similar_experience")
    return parts[0], info


def test_the_date_refetch_reads_an_undated_projects_other_order():
    part, info = _flow("WORK ORDER (signed copy)\nPO No. 4500012345 Dt. 05.01.2025\nERP software")
    assert info["date_documents_fetched"] == 1
    assert part["verdict"] == PARTIAL  # an order is no completion
    assert part["assessments"][0]["dates"] == [("2025-01-05", "award")]


class _PaperLLM(_LLM):
    def __init__(self, state, words):
        self.answer = {"projects": [{"n": 1, "state": state, "words": words}]}

    def json_call(self, name, system, user, **kw):
        if name == "client_papers":
            return self.answer
        if name == "extract" and "cc.pdf" in user:
            return {"facts": [{"fact": "certificate", "page": 1, "aspect": "completion", "quote": user.split("=== Page 1 ===")[1].strip().splitlines()[0]}]}
        return super().json_call(name, system, user, **kw)


@pytest.mark.parametrize("letter, state, verdict", [
    ("We certify that the ERP software for the plant is implemented and in use at all sites", "asked", "Meets"),
    ("We certify that the weighbridge software for the gate is implemented and in use at all sites", "part", PARTIAL)])
def test_a_project_whose_date_is_found_later_is_asked_about_its_completion_paper_too(letter, state, verdict):
    project = {"id": "p", "title": "ERP software for the plant", "client": "Alpha Foods Pvt Ltd", "documents": [
        {"id": "wo1", "document_type": "Work Order", "file_name": "wo1.pdf"}, {"id": "cc", "document_type": "Completion Certificate", "file_name": "cc.pdf"},
        {"id": "wo2", "document_type": "Work Order", "file_name": "wo2.pdf"}]}
    pages = {"wo1": {1: "WORK ORDER\nIBS web based ERP software for the plant, 40 users"}, "cc": {1: letter},
             "wo2": {1: "WORK ORDER (signed copy)\nPO No. 4500012345 Dt. 05.01.2025\nERP software"}}
    ctx = _FlowCtx(project, pages)
    ctx.llm = _PaperLLM(state, letter)
    crit = {"id": "PQ-X", "requirement": TEXT, "evidence_required": None, "check_types": ["similar_experience"], "search_keywords": ["ERP"]}
    parts, info = check_experience(ctx, crit, EvidenceBag("PQ-X"), "similar_experience")
    assert info["date_documents_fetched"] == 1, "the date must come from the paper that was read later"
    assert parts[0]["verdict"] == verdict, parts[0]["explanation"]


def test_without_a_readable_date_its_papers_are_read_and_it_is_at_most_possible():
    part, info = _flow("WORK ORDER (signed copy)\nERP software\nOffer Dated 04-12-2024")
    assert info["date_documents_fetched"] == 1
    assert part["verdict"] == "Partially Meets" and "no date can be read on its papers" in part["explanation"]
    assert any("(unverified)" in x for x in part["needs_review"])


# ---- a date that ends a sentence, and a contract whose papers show no date at all


def test_a_date_followed_by_a_full_stop_is_read():
    from backend.app.qualify.patterns import date_facts
    for text in ("Work Order dated 12/03/2023. The work", "Date: 05.06.2015. The Board", "Agreement dated 07-02-2024."):
        assert len(date_facts(text)) == 1, text
    assert date_facts("Contract dated 12.03.2023.14") == []  # a longer number is no date


def _dated_by_record(record, page="WORK ORDER\nTerms", reading=None):
    bag, eid = _undated_bag(page)
    pid = bag.items[0]["values"]["project_id"]
    return assess(TEXT, reading or _reading(eid), bag, window=WINDOW, bid_date=BID, years_n=None, proof="Copy of the work order",
                  alts=None, pms_dates={pid: record})


def test_an_undated_contract_is_possible_when_the_record_date_fits_and_says_so():
    r = _dated_by_record("2025-02-01")
    assert r["verdict"] == "Partially Meets" and "no date can be read on its papers" in r["explanation"]
    assert any("2025-02-01 (unverified)" in x for x in r["needs_review"])
    assert r["assessments"][0]["undated_status"] == "close"  # its other papers are still read for a date


def test_must_not_count_an_undated_contract_otherwise():
    assert _dated_by_record("2019-02-01")["verdict"] == UTV          # the record is before the look-back
    assert _dated_by_record("2027-02-01")["verdict"] == UTV          # after the bid date
    assert _dated_by_record(None)["verdict"] == UTV
    # a readable date outside the window decides, whatever the record says
    assert _dated_by_record("2025-02-01", "WORK ORDER\nPO No. 4500012345 Dt. 05.01.2019.\nTerms")["verdict"] == UTV
