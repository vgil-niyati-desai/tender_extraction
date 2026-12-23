"""A row that asks for a Micro / Small enterprise is decided by the class on the Udyam certificate on the bid date."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.pipeline import evaluate
from backend.app.qualify.policy import DNM, MEETS, UTV

from backend.tests.test_qualify_pq_fixes import _pms

PAGE = ("UDYAM REGISTRATION CERTIFICATE\nUDYAM REGISTRATION NUMBER\nUDYAM-GJ-01-0012345\nTYPE OF ENTERPRISE *\nSNo.\n"
        "Classification Year\nEnterprise Type\nClassification Date\n1\n2025-26\nMedium\n01/04/2025\n2\n2024-25\nSmall\n"
        "26/04/2024\n3\n2023-24\nMicro\n09/05/2023\nMAJOR ACTIVITY\nSERVICES")


def _run(tmp_path, requirement, bid=date(2026, 2, 1), pages=PAGE, held=True):
    docs = [{"id": "u", "document_type": "Udyam Registration Certificate", "file_name": "Udyam.pdf"}] if held else []
    ctx = Ctx(_pms(tmp_path, docs, {"u": {1: pages}} if held else {}), QualifyLLM(enabled=False, unguarded="test of the rules alone"), bid, {})
    crit = {"id": "A", "requirement": requirement, "evidence_required": "Udyam Registration Certificate",
            "category": "registration_class"}
    return C.check_tax_registration(ctx, crit, EvidenceBag("A"))[0]


@pytest.mark.parametrize("text", ["Bidder must be a Micro or Small Enterprise", "Only MSEs are eligible",
                                  "The agency should be registered as a Micro & Small Enterprise (MSE)"])
def test_medium_class_does_not_meet_a_micro_small_row(tmp_path, text):
    p = _run(tmp_path, text)
    assert p["verdict"] == DNM and p["noncompliance_evidence_ids"] and "Medium for 2025-26" in p["explanation"]
    assert p["needs_review"]


def test_the_class_decides_the_whole_row(tmp_path):
    docs = [{"id": "u", "document_type": "Udyam Registration Certificate", "file_name": "Udyam.pdf"}]
    ctx = Ctx(_pms(tmp_path, docs, {"u": {1: PAGE}}), QualifyLLM(enabled=False, unguarded="test of the rules alone"), date(2026, 2, 1), {})
    r = evaluate(ctx, {"id": "A", "title": "MSE status", "requirement": "Micro and Small Enterprises (MSE)",
                       "evidence_required": "Udyam certificate", "category": "registration_class"})
    assert r["verdict"] == DNM


def test_class_on_the_bid_date_is_used_not_the_latest_printed(tmp_path):
    p = _run(tmp_path, "Only MSEs are eligible", bid=date(2024, 9, 1))
    assert p["verdict"] == MEETS and "Small for 2024-25" in p["explanation"]


def test_msme_row_accepts_medium(tmp_path):
    assert _run(tmp_path, "The bidder shall be a registered MSME")["verdict"] == MEETS


def test_must_not_decide_without_the_certificate_or_its_class(tmp_path):
    assert _run(tmp_path / "a", "Only MSEs are eligible", held=False)["verdict"] == UTV
    assert _run(tmp_path / "b", "Only MSEs are eligible", pages="UDYAM REGISTRATION CERTIFICATE")["verdict"] == UTV


def test_must_not_add_a_class_part_to_other_registrations(tmp_path):
    ctx = Ctx(_pms(tmp_path, [], {}), QualifyLLM(enabled=False, unguarded="test of the rules alone"), date(2026, 2, 1), {})
    crit = {"id": "A", "requirement": "Copy of PAN card", "evidence_required": "PAN; MSME certificate, if any"}
    assert not any("Enterprise class" in p["part"] for p in C.check_tax_registration(ctx, crit, EvidenceBag("A")))
