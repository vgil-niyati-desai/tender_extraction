"""A completion letter that is still an unfilled template ('[Bank Name]') next to a real order proves the order, never
the completion: the project counts at most as Partially Meets when completed work is asked."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import assess, completion_proof
from backend.app.qualify.policy import MEETS, PARTIAL

BID = date(2026, 6, 1)
ATTRS = [{"n": 1, "text": "Implementation of core banking software", "core": True}]


def _bag(docs):
    bag, ids = EvidenceBag("PQ-T"), {}
    for dtype, fname, quote, template in docs:
        meta = {"_id": f"d-{fname}", "file_name": fname, "document_type": dtype}
        i = bag.add_quote(meta, {1: f"Page. {quote}. End"}, quote, fact=quote, supports="work", extracted_by="llm",
                          page=1, values={"project_id": "p1"})
        if template:
            next(e for e in bag.items if e["id"] == i)["template"] = {"level": "template", "signals": [
                {"page": 1, "quote": "[Bank Name]"}]}
        ids[fname] = i
    return bag, ids


def _run(text, bag, ids):
    reading = {"attributes": ATTRS, "summary": "s", "projects": [
        {"project": "CBS", "evidence_ids": list(ids.values()), "work_type": "same", "client_type": "cooperative",
         "shows": [1], "options_shown": {}, "reason": "r"}]}
    return assess(text, reading, bag, window=None, bid_date=BID, years_n=None, proof=text, alts=None)


ORDER = ("Work Order", "wo.pdf", "Work order for implementation of core banking software at the bank", False)
TEMPLATE_CC = ("Completion Certificate", "cc_format.pdf", "This is to certify that [Bank Name] has implemented the core "
               "banking software successfully", True)
REAL_CC = ("Completion Certificate", "cc.pdf", "This is to certify that the bank has implemented the core banking "
           "software successfully", False)


@pytest.mark.parametrize("text", [
    "experience of implementing core banking software; work order and completion certificate to be submitted",
    "completed CBS implementation in at least one bank, with the client's completion certificate",
    "successfully completed core banking project; copy of work order and certificate of successful completion",
])
def test_a_template_completion_letter_next_to_a_real_order_does_not_prove_completion(text):
    bag, ids = _bag([ORDER, TEMPLATE_CC])
    res = _run(text, bag, ids)
    a = res["assessments"][0]
    assert res["verdict"] == PARTIAL
    assert any("unfilled template" in c and "completed work is not" in c for c in a["caveats"])
    assert any("signed copy of cc_format.pdf" in f for f in res["fixable"])


def test_a_real_completion_certificate_still_proves_completion():
    bag, ids = _bag([ORDER, REAL_CC])
    assert _run("completed CBS implementation; completion certificate to be submitted", bag, ids)["verdict"] == MEETS


def test_completion_proof_splits_real_and_template():
    bag, ids = _bag([ORDER, TEMPLATE_CC, REAL_CC])
    by_id = {e["id"]: e for e in bag.items}
    real, template = completion_proof(list(ids.values()), by_id)
    assert real == [ids["cc.pdf"]] and template == [ids["cc_format.pdf"]]
