"""A record of poor performance, abandoned or terminated work - in the wordings tenders really use, through the whole path, with the
model answering badly (nothing found, stage none, 'the same as the blacklisting row')."""
import json
import re
from types import SimpleNamespace

import pytest

from backend.app.rubric.harvest import harvest, refused_for_record
from backend.app.rubric.relations import is_bid, place_harvested
from backend.tests.test_rubric_pq_completeness import row

LIST = ("4.7 Even though the bidders meet the above qualifying criteria, they are subject to be disqualified if they have:\n(a) made misleading or false representations in the "
        "forms, statements and attachments submitted in proof of the qualification requirements; and/or\n(b) record of poor performance such as abandoning the works, not properly "
        "completing the contract, inordinate delays in completion, litigation history, or financial failures etc.")
CLAUSES = [
    LIST,
    "12. Bidders who have a record of poor performance, or who have abandoned a work or left it incomplete in any institute, shall not be considered for evaluation.",
    "9. The Institute reserves the right to reject the bid of any firm whose past performance was found unsatisfactory or whose contract was terminated by any client.",
    "8. Agencies whose contracts were rescinded or terminated for unsatisfactory service in the last five years are not eligible to participate.",
    "7. The bidder should not have shown poor performance or abandoned any work awarded by a Government institution in the past.",
    "8 The firm must have a satisfactory track record; no work abandoned or contract terminated during the last three years. Self-declaration on letter head",
]
TABLE_ROW = "The bidders or OEM should not be blacklisted or disqualified for poor performance by any department of the Government in the past."


class BadModel:
    def __init__(self, stage):
        self.stage = stage

    def chat(self, **kw):
        user, purpose = kw["messages"][1]["content"], kw["purpose"]
        if purpose == "rubric_harvest_classify":
            ans = {self.stage: [f"C{i}" for i in range(1, 9)]}
        elif purpose == "rubric_relate":
            ans = {"rows": [{"n": int(x), "relation": "same", "of": 1} for x in re.findall(r"\d+", user.rsplit("ROWS ASKED:", 1)[1])]}
        elif purpose == "rubric_harvest_verify":
            ans = {"none": [f"R{i}" for i in range(1, 9)]}
        else:  # one row for the first item of the list, nothing else
            ans = {"pq_criteria": [{"rfp_sl_no": "4.7", "title": "Misleading statements", "start": "made misleading or false representations",
                                    "end": "proof of the qualification requirements", "stage": "bid"}] if "misleading" in user else []}
        return SimpleNamespace(content=json.dumps(ans), finish_reason="stop")


@pytest.mark.parametrize("text", CLAUSES)
@pytest.mark.parametrize("stage", ["none", "bid", "submission"])
def test_the_clause_reaches_the_rubric_as_a_bid_row(text, stage):
    gw = BadModel(stage)
    h = harvest([{"file": "f.pdf", "page": 1, "text": "1. The tender document can be downloaded from the portal free of cost.\n" + text}], gw, None)
    rows, _ = place_harvested([row("PQ-9", TABLE_ROW, cat="blacklisting_debarment")], h.rows, gw, None)
    mine = [r for r in rows if is_bid(r) and r["id"] != "PQ-9" and re.search(r"(?i)abandon|rescind|terminated", r["requirement"])]
    assert len(mine) == 1
    assert re.search(r"(?i)disqualif|not be considered|reject|not eligible|should not|no work abandoned", mine[0]["requirement"])  # never the bare item
    assert not any(k.startswith("_") for r in rows for k in r)


@pytest.mark.parametrize("text", [
    "If the contractor abandons the work, the contract shall be terminated and the security deposit forfeited.",
    "The successful bidder shall be disqualified from future tenders if it abandons the work under this contract.",
    "The bid shall be rejected if the documents are incomplete or not signed.",
    "The Authority may abandon the bidding process and reject all bids without giving a reason.",
    "Has the firm ever abandoned a work or been disqualified? Yes / No",
    "Payment shall not be considered until the work has been completed properly.",
])
def test_terms_of_the_contract_and_incomplete_papers_are_not_about_the_record(text):
    assert not refused_for_record(text)


GROUNDS = ("3.16 Disqualification\nThe Institute reserves the right to disqualify bidders in the following circumstances:\n\uf0b7 Submission of incomplete or non-responsive proposals\n"
           "\uf0b7 Failure to meet eligibility criteria\n\uf0b7 Evidence of collusion among bidders\n\uf0b7 Previous history of poor performance or contract defaults\n\uf0b7 Being blacklisted by any government institution")


@pytest.mark.parametrize("stage", ["submission", "bid", "none"])
@pytest.mark.parametrize("text", [GROUNDS, GROUNDS.replace("\uf0b7 ", "\u2022 "), "3.16 Bids will be rejected on the following grounds:\n(a) Incomplete papers\n(b) Unsatisfactory performance in earlier contracts\n(c) Fraudulent practice"])
def test_a_list_of_grounds_gives_every_fact_about_the_bidder_a_row(text, stage):
    """The reader gives the whole list as one row and calls it a formality: it used to disappear in the blacklisting row."""
    class Whole(BadModel):
        def chat(self, **kw):
            if kw["purpose"] != "rubric_harvest_extract":
                return super().chat(**kw)
            words = text.replace("\uf0b7", " ").replace("\u2022", " ").split()
            row_ = {"rfp_sl_no": "3.16", "title": "Disqualification grounds", "start": " ".join(words[1:12]), "end": " ".join(words[-4:]), "stage": "submission", "category": "blacklisting_debarment"}
            return SimpleNamespace(content=json.dumps({"pq_criteria": [row_]}), finish_reason="stop")

    gw = Whole(stage)
    h = harvest([{"file": "f.pdf", "page": 1, "text": text}], gw, None)
    rows, _ = place_harvested([row("PQ-9", "The bidder must not be blacklisted by any government institution.", cat="blacklisting_debarment")], h.rows, gw, None)
    bid = [r for r in rows if is_bid(r) and r["id"] != "PQ-9"]
    assert sum(bool(re.search(r"(?i)poor performance|unsatisfactory performance", r["requirement"])) for r in bid) == 1
    assert sum(bool(re.search(r"(?i)collusion|fraudulent", r["requirement"])) for r in bid) == 1
    assert not any(re.search(r"(?i)incomplete", r["requirement"]) for r in bid) and all(re.search(r"(?i)disqualify|rejected", r["requirement"]) for r in bid)


def test_a_ban_on_influence_the_reader_skips_gets_the_sentence_alone():
    text = ("9.2 A responsive bid is one which conforms to the terms of the tender. Any attempt by a Bidder to influence the bid evaluation process may result in the rejection of its bid. "
            "Arithmetical errors are corrected.")
    gw = BadModel("bid")
    h = harvest([{"file": "f.pdf", "page": 1, "text": text}], gw, None)
    rows, _ = place_harvested([], h.rows, gw, None)
    assert [r["requirement"] for r in rows if is_bid(r)] == ["Any attempt by a Bidder to influence the bid evaluation process may result in the rejection of its bid."]


@pytest.mark.parametrize("text", [
    "The Bidder shall meet all the mandatory compliance requirements. Failure to meet them will result in disqualification of the Bidder.",
    "We hereby declare that in case the contract is awarded to us, we shall submit the performance bank guarantee in the prescribed form.",
    "Curricula vitae of the key personnel shall be attached.",
])
def test_pointers_and_promises_for_later_are_no_condition(text):
    rows, _ = place_harvested([], [dict(row(None, text, "p.4"), harvested=True)], BadModel("bid"), None)
    assert not any(map(is_bid, rows))


@pytest.mark.parametrize("title,want", [("NATIONAL INSTITUTE OF EXAMPLE STUDIES", "No canvassing or influence"), ("Integrity and ethical conduct", "Integrity and ethical conduct"), ("Right to reject", "No canvassing or influence")])
def test_a_conduct_row_is_titled_by_the_conduct_not_by_the_head_of_its_page(title, want):
    text = "Any attempt by a Bidder to influence the evaluation of bids may result in the rejection of its bid."
    rows, _ = place_harvested([], [dict(row(None, text, "p.4", title=title), harvested=True)], BadModel("bid"), None)
    assert [r["title"] for r in rows if is_bid(r)] == [want]
