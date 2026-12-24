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


@pytest.mark.parametrize("page", [
    "Application for the degree of Bachelor of Engineering (Computer)", "eligible for the degree of Bachelor of Engineering (Computer)", "has not been awarded the degree of Bachelor of Engineering (Computer)",
    "has passed the First Year examination of\nBachelor of Engineering (Computer)", "has passed the Second Year B.E. (Computer) examination", "Fee receipt\ncourse leading to the degree of Bachelor of Engineering (Computer)",
    "admitted to the degree course\nBachelor of Engineering (Computer)", "has passed the subject Maths of\nB.E. (Computer)", "student of B.E. has been awarded first prize in chess", "Scholarship award\nB.E. (Computer)",
    "Rank certificate\nawarded second rank\nB.E. (Computer)",  # and own ones:
    "will be awarded the degree of Bachelor of Engineering after payment of the fee", "Certificate of merit awarded to the toppers of B.E. (Computer)", "has passed the entrance examination for Bachelor of Engineering", "Passing Certificate of Part I\nBachelor of Engineering",
    "convocation passes for guests\nB.E. (Computer) batch", "awarded the degree of excellence, B.E. (Computer) department", "has completed the B.E. (Computer) project"])
def test_a_page_that_only_names_a_degree_confers_none(page):
    assert E.on_paper(page + "\n12.06.2010") == []


@pytest.mark.parametrize("page, degree", [
    ("has been conferred the degree of Bachelor of Engineering (Computer)", "BE"), ("PROVISIONAL CERTIFICATE\nhas passed the B.E. (Computer Engineering) examination held in May", "BE"), ("Passing Certificate\nBachelor of Engineering\nComputer Engineering", "BE"),
    ("The degree of\nBACHELOR OF ENGINEERING\n(Computer Technology)\nhas been conferred upon\nAsha Example", "BE"), ("CONVOCATION\nBACHELOR OF TECHNOLOGY\nin Information Technology", "BTECH"), ("was admitted to the degree of Master of Computer Applications", "MCA")])
def test_a_page_that_confers_a_degree_is_read_over_its_lines(page, degree):
    assert [d["degree"] for d in E.on_paper(page + "\n12.06.2010")][:1] == [degree] and "computing" in E.on_paper(page + "\n12.06.2010")[0]["fields"]
