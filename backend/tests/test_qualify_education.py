"""Degrees as the PMS staff record writes them, and as tenders ask for them (DECISIONS 22). The entries are of the forms found there; no person is named."""
from __future__ import annotations

import pytest

from backend.app.qualify import education as E


@pytest.mark.parametrize("entry, degrees, fields", [
    ("BE", ["BE"], set()), ("BE(IT)", ["BE"], {"computing"}), ("BE(ME)", ["BE"], {"mechanical"}), ("BE(ETC)", ["BE"], {"electronics"}), ("BE.CIVIL ENGINEER", ["BE"], {"civil"}),
    ("BSC(CS)MCA", ["BSC", "MCA"], {"computing"}), ("SSC.HSC.BE", ["BE"], set()), ("POLY(IT)BE(IT)", ["BE"], {"computing"}), ("DISTANCE M.B.A.", ["MBA"], set()),
    ("B. TECH. COMPUTER SCIENCE AND ENGINEERING (CYBER SECURITY)", ["BTECH"], {"computing"}), ("BACHELOR OF ENGINEERING, INFORMATION TECHNOLOGY", ["BE"], {"computing"}),
    ("BACHELOR OF COMPUTER ENGINEERING", ["BE"], {"computing"}), ("MASTERS OF COMPUTER APPLICATION", ["MCA"], {"computing"}), ("MSC(CONPUTER SCIENCE)", ["MSC"], {"computing"}),
    ("B.SC. (PCM)", ["BSC"], set()), ("MBA(FINANCE & MARKETING)", ["MBA"], {"finance", "marketing"}),
    ("MCA PURSUING", [], set()), ("PURSUING(B.COM)", [], set()), ("TY B.COM", [], set()), ("BA Final", [], set()), ("DIPLOMA IN COMPUTER ENGINEERING", [], set()),
    ("HSC (COMPUTER SCIENCE)", [], set()), ("ITI", [], set()), ("CCNA", [], set()), ("BE(IT) ATKT", [], set()), ("BE(IT) BACKLOG", [], set()), ("BE(IT) RUNNING", [], set()), ("BE(IT) FAILED", [], set()),
    ("BE(IT) 2ND YR", [], set()), ("BE(IT) DROPOUT", [], set()), ("B.E. STUDYING", [], set()), ("CERTIFICATE COURSE IN BSC NURSING", [], set())])
def test_an_entry_is_read_as_it_stands(entry, degrees, fields):
    got = E.recorded({"education": [entry]})
    assert [d["degree"] for d in got] == degrees and set().union(*(d["fields"] for d in got)) == fields


def test_a_degree_of_the_year_of_the_bid_may_not_have_been_held():
    person = {"education": ["B.Tech (CSE), 2026"]}
    assert E.recorded(person, 2026) == [] and E.recorded(person, 2027)


@pytest.mark.parametrize("said, wants", [("Copies of degree certificates", True), ("educational certificates of the staff", True), ("Copy of degree", True), ("proof of educational qualification", True),
                                         ("HR certificate", False), ("CVs of the key personnel", False), ("undertaking and list of on-roll employees", False), ("CMMI certificate", False)])
def test_when_a_tender_wants_the_degree_certificates(said, wants):
    assert E.wants_papers({"evidence_required": said}) is wants


def test_a_preferred_degree_is_not_asked_and_the_one_before_it_is():
    [ask] = E.asked("B.E. (Computer Science), MBA preferred")
    assert "BE" in ask["degrees"] and "MBA" not in ask["degrees"] and ask["fields"] == {"computing"}
    assert E.asked("degree, diploma or certificate course in graphic designing") == [] and E.asked(None) == []
