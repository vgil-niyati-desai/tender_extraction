"""Every ISO standard of a list is checked (dated or not, numbered or hyphenated); 'ISO 20000' is met by 20000-1."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.pipeline import evaluate
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.policy import MEETS, UTV

from backend.tests.test_qualify_pq_fixes import _pms

BID = date(2026, 6, 1)


def _page(std: str) -> str:
    return (f"This is to certify that the management system of EXAMPLE LIMITED conforms to {std}\nCertificate No: AB12345\n"
            "Date of initial registration\nDate of this Certificate\nRecertification Due\n"
            "10 January 2025\n12 January 2026\n9 January 2028\n")


def _parts(tmp_path, requirement, held=("ISO 9001:2015", "ISO/IEC 27001:2022", "ISO/IEC 20000-1:2018")):
    docs = [{"id": f"c{i}", "document_type": "ISO Certificate", "category": "Certifications", "file_name": f"{h.replace('/', '')}.pdf"}
            for i, h in enumerate(held)]
    ctx = Ctx(_pms(tmp_path, docs, {f"c{i}": {1: _page(h)} for i, h in enumerate(held)}), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    crit = {"id": "A", "requirement": requirement, "check_types": ["certification"]}
    return {p["part"]: p["verdict"] for p in C.check_certification(ctx, crit, EvidenceBag("A"))}


@pytest.mark.parametrize("text, n", [
    ("Certificates in force on the bid date: (a) ISO 9001 (b) ISO 27001 (c) ISO 20000", 3),
    ("The agency must hold ISO 9001, ISO/IEC 27001 and ISO 20000 certificates", 3),
    ("The agency must hold ISO-9001 & ISO-27001", 2),
    ("The firm shall be certified to ISO 9001:2015 and ISO 27001", 2),
])
def test_every_standard_of_the_list_is_a_part(tmp_path, text, n):
    got = _parts(tmp_path, text)
    assert len(got) == n and set(got.values()) == {MEETS}, got


def test_a_missing_standard_of_the_list_is_shown(tmp_path):
    got = _parts(tmp_path, "Certificates required: 1. ISO 9001 2. ISO-22301", held=("ISO 9001:2015",))
    assert got == {"ISO 9001": MEETS, "ISO-22301": UTV}


def test_any_one_of_an_or_list_is_enough(tmp_path):
    got = _parts(tmp_path, "The firm must hold ISO 22301 or ISO 9001 certification")
    assert list(got.values()) == [MEETS]


def test_must_not_read_or_equivalent_as_a_choice_between_the_named_ones(tmp_path):
    """An equivalent may stand in for each named certificate; whether one of them is enough is not said, so all are asked."""
    got = _parts(tmp_path, "The firm must hold ISO 22301 / ISO 9001 or equivalent certification")
    assert got == {"ISO 22301": UTV, "ISO 9001": MEETS}


def test_must_not_accept_another_part_of_the_standard(tmp_path):
    assert set(_parts(tmp_path, "Valid ISO/IEC 20000-2 certificate").values()) == {UTV}


def test_must_not_read_a_slash_list_without_or_as_alternatives():
    assert not C.iso_alternatives("ISO 9001 / ISO 27001 certificates to be enclosed")
    assert not C.iso_alternatives("ISO 9001:2015 or latest and ISO 27001")


@pytest.mark.parametrize("text, said", [
    ("The bidder must hold ISO 9001 / ISO 22301 certification.", True), ("The bidder must hold ISO 9001, ISO 22301 or equivalent certification.", True),
    ("The bidder must hold ISO 9001 and ISO 22301 certification.", False), ("The bidder must hold ISO 9001 or ISO 22301 certification.", False)])
def test_an_unclear_list_goes_to_a_person_with_the_question(tmp_path, text, said):
    """All named certificates stay asked; the row says that one may be enough and which one is held."""
    docs = [{"id": "c", "document_type": "ISO Certificate", "category": "Certifications", "file_name": "ISO 9001.pdf"}]
    ctx = Ctx(_pms(tmp_path, docs, {"c": {1: _page("ISO 9001:2015")}}), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    row = evaluate(ctx, {"id": "A", "title": "", "requirement": text, "category": "certification"})
    assert (row["verdict"] == MEETS) is (" or ISO" in text)
    assert any("may mean any one of these certificates; ISO 9001 is held, please confirm" in x for x in row["review_reasons"]) is said
