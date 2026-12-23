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


class _Says:
    enabled = True

    def __init__(self, state, words):
        self.got = {"projects": [{"n": 1, "state": state, "words": words}]}

    def json_call(self, *a, **k):
        return self.got


def _asked(state, words, asked, text=None, **contract):
    return D.ask_papers(_Says(state, words), asked, [{"key": 1, "title": "Digital agreement", "number": "", "date": "", "scope": "", **contract,
                                                      "papers": [("letter.pdf", text or words)]}], kind="completed")[1]["state"]


@pytest.mark.parametrize("words, asked, contract, state", [
    # the contract is not named, but the sentence calls the finished work by the asked name
    ("The above company delivered our online ticketing platform, which went live on 14 November 2022.", "Online ticketing solution for a transport body", {}, "contract"),
    ("The above company delivered our mobile platform, which went live on 14 November 2022.", "Online ticketing solution for a transport body", {}, "unclear"),
    ("The company shall deliver our online ticketing platform next year.", "Online ticketing solution for a transport body", {}, "unclear"),
    # the order carries a reference number that the paper repeats
    ("All 900 tents received in good order. Order MLP/TN/40 is closed.", "Camp equipment for a fair", {"scope": "SUPPLY ORDER MLP/TN/40 tents 900 nos."}, "contract"),
    ("All 900 tents received in good order. Order MLP/TN/41 is closed.", "Camp equipment for a fair", {"scope": "SUPPLY ORDER MLP/TN/40 tents 900 nos."}, "unclear"),
    # a finished training is not the finished contract, unless training is what is asked
    ("It is certified that the firm conducted five days' training on HRMS for 45 officials.", "Implementation of an HRMS", {"title": "HRMS training for officials"}, "part"),
    ("It is certified that the firm conducted five days' training on HRMS for 45 officials.", "Training of officials on HRMS", {"title": "HRMS training for officials"}, "contract"),
    ("Supply, installation and training under the HRMS project were completed.", "Implementation of an HRMS", {"title": "HRMS project supply"}, "contract"),
])
def test_when_a_paper_about_the_contract_counts(words, asked, contract, state):
    assert _asked("contract", words, asked, **contract) == state


def test_how_long_something_lasts_after_go_live_is_no_plan_for_go_live():
    d = date(2025, 11, 13)
    assert not D.planned_go_live({1: "Stabilisation support after Go-Live for 3 months."}, d)
    assert not D.planned_go_live({1: "Go-live support for a period of 3 months."}, d)
    assert not D.planned_go_live({1: "Post Go Live Support 24 Months, 6.25% per quarter"}, d)
    row = "Acceptance testing | T + 5 Months | 5% | Bug fixes and Go live, sign off | T + 6 Months | 5% | Manuals | T + 8 Months"  # its own time follows the task
    assert [x[0].isoformat() for x in D.planned_go_live({1: row}, d)] == ["2026-05-13"]
    assert [x[0].isoformat() for x in D.planned_go_live({1: "T + 5 months: Go-live of the portal"}, d)] == ["2026-04-13"]
    assert [x[0].isoformat() for x in D.planned_go_live({1: "Go-live within 9 months from signing."}, d)] == ["2026-08-13"]
