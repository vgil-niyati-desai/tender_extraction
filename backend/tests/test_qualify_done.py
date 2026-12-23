"""DECISIONS 2 and 10: what the client's papers and the order prove about the ASKED work."""
from datetime import date
from types import SimpleNamespace

import pytest

from backend.app.qualify import done as D
from backend.app.qualify import experience as X
from backend.app.qualify.context import EvidenceBag

LETTER = "This is to certify that Example Ltd has successfully implemented the core banking solution in all 12 branches as per work order CB/12 dated 04.05.2023."
SWITCH = "This is to confirm that Example Ltd has successfully completed the implementation of an EFT Payments Switch integrated with our core banking platform."


class _LLM:
    enabled = True

    def __init__(self, **answers):
        self.answers, self.asked = answers, []

    def json_call(self, purpose, system, user, **k):
        self.asked.append((purpose, system, user))
        return self.answers.get(purpose)


def _ask(state, words, text=LETTER, **contract):
    llm = _LLM(client_papers={"projects": [{"n": 1, "state": state, "words": words}]})
    p = {"key": "p", "title": "Core Banking Solution", "number": "CB/12", "date": "2023-05-04", "scope": "CBS", "papers": [("a.pdf", text)], **contract}
    return D.ask_papers(llm, "core banking", [p])["p"]["state"]


def test_the_models_reading_counts_only_with_the_papers_own_words():
    assert _ask("asked", "has successfully implemented the core banking solution") == "asked"
    assert _ask("asked", "has successfully implemented the ERP system") == "unclear"
    assert _ask("part", "implementation of an EFT Payments Switch", SWITCH) == "part" and _ask("maybe", "x") == "unclear"
    assert D.ask_papers(_LLM(), "x", [{"key": "p", "papers": [("a", LETTER)]}])["p"]["state"] == "unclear"  # no answer


def test_a_paper_that_names_the_contract_must_name_this_one():
    text = "The work under agreement {} was completed to our satisfaction."
    good = {"title": "Portal for the Board", "number": "AG/77/2022", "date": "2022-03-01"}
    assert _ask("contract", "was completed to our satisfaction", text.format("AG/77/2022"), **good) == "contract"
    bare = "The other job was completed to our satisfaction."
    assert _ask("contract", "was completed to our satisfaction", bare, **good) == "unclear"


@pytest.mark.parametrize("kind, state, began, ok", [
    ("orders", None, False, True), ("completed", "asked", False, True), ("completed", "contract", False, True), ("completed", "began", False, False),
    ("build", "began", False, True), ("service", "began", False, True), ("service", None, True, True), ("service", None, False, False), ("build", None, True, False),
    ("completed", "part", False, False), ("build", "pending", False, False), ("build", "nothing", False, False), ("completed", "unclear", False, False)])
def test_what_is_enough_for_each_kind_of_condition(kind, state, began, ok):
    assert D.proven(kind, state, began) is ok


@pytest.mark.parametrize("text, got, kind", [
    ("Orders for upkeep must have been obtained from one body", {"kind": "service", "words": "upkeep", "order_is_enough": False}, "orders"),
    ("Bidder shall be holding one signed contract for cleaning", {}, "orders"),
    ("Experience of implementing a control project", {"kind": "completed", "words": "implementing a control project"}, "build"),
    ("should have completed one portal", {"kind": "completed", "words": "have completed one portal"}, "completed"),
    ("Experience of hosting. Copies of work orders to be attached", {"kind": "service", "words": "Experience of hosting", "order_is_enough": True,
                                                                  "order_words": "work orders"}, "service"),
    ("Experience of hosting. Works in hand will be counted", {"kind": "service", "words": "Experience of hosting", "order_is_enough": True,
                                                            "order_words": "Works in hand will be counted"}, "orders"),
    ("should have received orders and completed them", {"kind": "completed", "words": "completed them"}, "completed")])
def test_the_kind_of_condition(text, got, kind):
    assert D.ask_kind(_LLM(condition_kind=got), text) == kind


BID, SIGNED = date(2026, 8, 3), date(2025, 11, 13)


@pytest.mark.parametrize("text, got, began, said", [
    ("Maintenance from 01.04.2026 for 3 years", {"begins": "date", "words": "Maintenance from 01.04.2026"}, True, "2026-04-01"),
    ("Maintenance from 01.10.2026 for 3 years", {"begins": "date", "words": "Maintenance from 01.10.2026"}, False, "after the bid date"),
    ("Hosting for 3 years from the date of this order", {"begins": "order", "words": "from the date of this order"}, True, "2025-11-13"),
    ("Go live within 9 months from signing. Hosting starts after go live", {"begins": "after", "words": "Hosting starts after go live"}, False, "2026-08-13"),
    ("Hosting for 3 years", {"begins": "date", "words": "from 01.01.2020"}, False, "no paper shows"), ("Hosting", None, False, "no paper shows")])
def test_when_a_service_begins_by_its_order(text, got, began, said):
    r = D.service_start(_LLM(service_start=got), text, SIGNED, BID, pages={1: text})
    assert r["began"] is began and said in r["why"]


def _shown(papers, kind="completed", answer=None):
    """_shown_done for one project whose cited papers are given as [(doc id, type, text)]."""
    bag = EvidenceBag("X")
    for n, (i, t, text) in enumerate(papers):
        bag.items.append({"id": f"X/E{n}", "pms_doc_id": i, "file_name": f"{i}.pdf", "document_type": t, "quote": text[:60], "extracted_by": "llm", "client": "B", "page": 1,
                          "values": {"project_id": "p"}})
    text = {i: x for i, _, x in papers}
    ctx = SimpleNamespace(llm=_LLM(client_papers=answer), template_scan=lambda i: {"level": "clean"},
                          doc=lambda i, **k: ({"_id": i, "file_name": f"{i}.pdf", "document_type": "Completion Certificate"}, {1: text[i]} if text[i] else {}))
    res = {"assessments": [{"project_id": "p", "project": "CBS", "status": "match", "caveats": [], "evidence_ids": [e["id"] for e in bag.items]}],
           "attributes": [{"n": 1, "text": "Core banking", "core": True}], "ties": []}
    return X._shown_done(ctx, {"id": "X", "requirement": "completed core banking"}, res, kind, [], {}, bag, BID), ctx.llm


def test_the_paper_the_judge_cited_is_asked_about_although_it_lies_in_another_pms_project():
    got, llm = _shown([("wo", "Work Order", "CBS order"), ("sw", "Completion Certificate", SWITCH)],
                      answer={"projects": [{"n": 1, "state": "part", "words": "implementation of an EFT Payments Switch"}]})
    assert SWITCH[:40] in llm.asked[0][2] and got["p"]["ok"] is False and "names other work" in got["p"]["why"]


def test_what_could_not_be_asked_is_not_proven():
    got, _ = _shown([("cc", "Completion Certificate", "")])
    assert got["p"]["ok"] is False and "could not be read" in got["p"]["why"]
    got, _ = _shown([("cc", "Completion Certificate", LETTER)], answer=None)
    assert got["p"]["ok"] is False


def test_a_short_genuine_letter_counts_and_its_sentence_is_cited():
    got, _ = _shown([("cc", "Completion Certificate", LETTER)], answer={"projects": [{"n": 1, "state": "asked", "words": "has successfully implemented the core banking solution"}]})
    assert got["p"]["ok"] and len(got["p"]["evidence_ids"]) == 1
