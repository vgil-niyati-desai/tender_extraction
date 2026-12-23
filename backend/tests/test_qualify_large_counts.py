"""How many clients or projects a condition asks for, in figures or in words of any size."""
from datetime import date

import pytest

from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import assess, plain_numbers, project_count


@pytest.mark.parametrize("text, n", [
    ("in a minimum of two hundred (200) Co-operative Banks/Societies", 200), ("in at least fifteen (15) banks", 15),
    ("in minimum twenty five (25) banks", 25), ("twenty-five banks at least", 25), ("at least one hundred and fifty (150) clients", 150),
    ("in not less than 1,000 societies", 1000), ("one thousand two hundred societies", 1200), ("two hundred banks", 200),
    ("minimum of two (2) banks", 2), ("three similar works", 3), ("projects during 2019 and 2020", None)])
def test_the_number_asked(text, n):
    assert project_count(text)["n"] == n


def test_other_figures_stay():
    assert plain_numbers("Rs. 5,47,00,013/- in ten (10) years") == "Rs. 5,47,00,013/- in 10 years"
    assert plain_numbers("one (or two) sites") == "1 (or 2 ) sites"


def _row(text, clients, attrs):
    bag, projects = EvidenceBag("X"), []
    for n in range(clients):
        bag.items.append({"id": f"X/E{n}", "pms_doc_id": f"d{n}", "file_name": f"{n}.pdf", "document_type": "Completion Certificate", "page": 1,
                          "client": f"{chr(65 + n) * 4}town Co-operative Bank Ltd", "project_title": f"CBS {n}", "extracted_by": "llm", "quote_verified": True,
                          "fact": "f", "quote": "core banking software implemented", "values": {"project_id": f"p{n}"}})
        projects.append({"project": f"{chr(65 + n) * 4}town CBS", "evidence_ids": [f"X/E{n}"], "work_type": "same", "client_type": "cooperative", "shows": [1], "missing": [],
                         "options_shown": {}, "reason": "r"})
    return assess(text, {"attributes": attrs, "projects": projects}, bag, window=None, bid_date=date(2026, 1, 1), years_n=None, proof=None, alts=None)


CBS = [{"n": 1, "text": "Core banking software", "core": True, "options": []}]


def test_ten_banks_are_not_two_hundred():
    got = _row("Core banking software implemented in a minimum of two hundred (200) Co-operative Banks", 10, CBS)
    assert got["verdict"] == "Partially Meets" and "10 of 200" in got["explanation"]
    assert _row("Core banking software implemented in a minimum of three (3) Co-operative Banks", 4, CBS)["verdict"] == "Meets"


def test_a_number_nobody_read_never_reaches_meets(monkeypatch):
    from backend.app.qualify import experience as X
    monkeypatch.setattr(X, "project_count", lambda text: {"n": None, "options": [], "note": None})
    got = _row("Core banking software implemented in 200 Co-operative Banks", 10, CBS)
    assert got["verdict"] == "Partially Meets" and any("200 of the condition was not checked" in x for x in got["needs_review"])
