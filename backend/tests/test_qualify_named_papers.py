"""Every company paper a row names is reported found / not found, and one on file that no check opened is cited."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify import papers as N
from backend.app.qualify.context import Ctx
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.pipeline import evaluate
from backend.app.qualify.policy import MEETS, PARTIAL

from backend.tests.test_qualify_pq_fixes import _pms

INC = "Certificate of Incorporation\nCorporate Identity Number: U72900MH1998PTC123456\nEXAMPLE PRIVATE LIMITED"
ALL = {"i": ("Incorporation Certificate", INC), "m": ("Memorandum of Association", "MEMORANDUM OF ASSOCIATION\n1. To carry on software business"),
       "a": ("Articles of Association", "ARTICLES OF ASSOCIATION OF EXAMPLE"), "s": ("Shop and Establishment Registration",
             "Form G - Shops and Establishments Act\nNature of business: software")}


def _run(tmp_path, requirement, proof, held="imas", category="legal_entity"):
    docs = [{"id": k, "document_type": ALL[k][0], "file_name": f"{ALL[k][0]}.pdf"} for k in held]
    ctx = Ctx(_pms(tmp_path, docs, {k: {1: ALL[k][1]} for k in held}), QualifyLLM(enabled=False, unguarded="test of the rules alone"), date(2026, 4, 1), {})
    return evaluate(ctx, {"id": "A", "title": "Entity", "category": category, "requirement": requirement,
                          "evidence_required": proof})


def _status(r):
    return {x["kind"]: x["status"] for x in r["proof_papers"]}


@pytest.mark.parametrize("proof", ["Certificate of Incorporation; Memorandum and Articles of Association",
                                   "Copies of the incorporation certificate, MoA and AoA",
                                   "Attach certificate of incorporation with Memorandum of Association & Articles of Association."])
def test_named_papers_no_check_opened_are_cited(tmp_path, proof):
    r = _run(tmp_path, "The bidder shall be a company registered under the Companies Act, 2013.", proof)
    assert r["verdict"] == MEETS
    assert {"Memorandum of Association", "Articles of Association"} <= {e["document_type"] for e in r["evidence"]}
    assert set(_status(r).values()) == {"found"} and len(_status(r)) == 3


def test_a_paper_not_on_file_is_named_with_the_nearest_one_held(tmp_path):
    r = _run(tmp_path, "The bidder shall be a company registered under the Companies Act, 2013.", "Copy of trade licence")
    line = next(x for x in r["proof_papers"] if x["kind"] == "trade licence")
    assert line["status"] == "not on file" and "Shop and Establishment" in line["nearest"]


def test_must_not_change_the_verdict_of_the_rows_own_check(tmp_path):
    req = "The bidder shall be a company registered under the Companies Act, 2013."
    with_all = _run(tmp_path / "1", req, "Certificate of Incorporation; Articles of Association")
    without = _run(tmp_path / "2", req, "Certificate of Incorporation; Articles of Association", held="i")
    assert with_all["verdict"] == without["verdict"] == MEETS
    assert _status(without)["Articles of Association"] == "not on file" and "Articles of Association" in without["fixable"]


def test_must_not_report_an_unused_alternative_as_a_gap():
    named = {x["kind"]: x["optional"] for x in N.named_papers({"requirement": "", "evidence_required":
             "Certificate of Incorporation or Memorandum of Association and Articles of Association"})}
    assert all(named.values())


def test_must_not_call_a_certificate_of_another_subject_on_file(tmp_path):
    docs = [{"id": "c", "document_type": "CA Certificate", "file_name": "Turnover certificate.pdf"}]
    ctx = Ctx(_pms(tmp_path, docs, {"c": {1: "CA certificate of turnover"}}), QualifyLLM(enabled=False, unguarded="test of the rules alone"), date(2026, 4, 1), {})
    r = evaluate(ctx, {"id": "A", "title": "Liquid assets", "category": "bid_capacity", "requirement": "The bidder should have liquid "
                       "assets of not less than Rs 50 lakh.", "evidence_required": "CA certificate of liquid assets"})
    assert not r["evidence"] and r["basis"] == "no_evidence"
    assert _status(r)["CA / auditor's certificate"].startswith("papers of this kind")


def test_must_not_repeat_a_paper_a_check_already_names_missing(tmp_path):
    r = _run(tmp_path, "Copies of GST registration and GST returns", "GST returns", category="tax_registration", held="i")
    assert _status(r)["GST returns"] == "not on file" and not any(p["part"] == "Papers the row names" and "GST returns" in
                                                                  p["explanation"] for p in r["parts"])
