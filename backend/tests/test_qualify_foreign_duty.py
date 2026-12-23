"""A duty placed only on a foreign bidder is not applicable to a bidder incorporated in India: never Meets."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.pipeline import evaluate
from backend.app.qualify.policy import MEETS, UTV

from backend.tests.test_qualify_pq_fixes import _pms

INC = "Certificate of Incorporation\nCorporate Identity Number: U72900MH1998PTC123456\nEXAMPLE PRIVATE LIMITED"


def _ctx(tmp_path, held=True):
    docs = [{"id": "i", "document_type": "Incorporation Certificate", "file_name": "Incorporation.pdf"}] if held else []
    return Ctx(_pms(tmp_path, docs, {"i": {1: INC}} if held else {}), QualifyLLM(enabled=False, unguarded="test of the rules alone"), date(2026, 9, 1), {})


def _row(text):
    return {"id": "A", "title": "Registration in India", "category": "legal_entity", "requirement": text,
            "evidence_required": "Proof of registration under the Companies Act 2013"}


@pytest.mark.parametrize("text", [
    "Foreign bidders must open an office in India and register under the Companies Act, 2013 before signing the contract.",
    "Indian and overseas firms may take part. An overseas company shall incorporate a subsidiary in India within 90 days.",
    "In case of a foreign company, the bidder shall obtain GST registration in India.",
    "A company incorporated outside India shall be registered in India within three months of the award.",
])
def test_foreign_duty_is_not_applicable_to_an_indian_company(tmp_path, text):
    r = evaluate(_ctx(tmp_path), _row(text))
    assert (r["verdict"], r["basis"]) == (UTV, "not_applicable") and not r["actions"] and not r["needs_review"]
    assert r["evidence"] and "not applicable" in r["explanation"]


@pytest.mark.parametrize("text", [
    "The bidder shall be a company registered under the Companies Act, 2013.",
    "Foreign bidders shall register in India. Every bidder shall be a company registered under the Companies Act, 2013.",
    "The bidder shall be an Indian company; foreign companies are not eligible.",
])
def test_must_not_set_aside_a_condition_on_an_indian_bidder(tmp_path, text):
    r = evaluate(_ctx(tmp_path), _row(text))
    assert r["basis"] != "not_applicable" and r["verdict"] == MEETS


def test_must_not_assume_the_bidder_is_indian_without_its_certificate(tmp_path):
    assert C.not_applicable_parts(_ctx(tmp_path, held=False), _row("A foreign entity shall register in India."),
                                  EvidenceBag("A")) is None
