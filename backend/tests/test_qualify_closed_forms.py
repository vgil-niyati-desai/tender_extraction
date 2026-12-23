"""Closed forms (closed_forms.py): a Meets stands only when every word of the condition is read and each thing asked is in the evidence.
The company and its papers are made up."""
import pytest

from backend.app.qualify import closed_forms as c

NAME = "ZENVARA SOFTWARE LIMITED"
CA = (f"TO WHOM IT MAY CONCERN\nWe certify the annual turnover of {NAME} as under:\nFinancial Year | Turnover (Rs.)\n"
      "2023-24 | 58,00,00,000\n2024-25 | 61,00,00,000\n2025-26 | 70,00,00,000\nUDIN: 26123456ABCDEF1234")
ISO = f"This is to certify that the Management System of\n{NAME}\nconforms to ISO/IEC 27001:2022\nExpiry Date: 11/01/2028"
INC = f"Certificate of Incorporation\nCorporate Identity Number : U72200MH2008PLC123456\n{NAME}\nDate of Incorporation: 14/02/2008"


def case(condition, part, explanation, evidence, pages, proof="", bid="2026-11-20"):
    return {"condition": condition, "proof_asked": proof, "bid_date": bid, "tender": {"title": "ERP"}, "bidder": {"name": NAME, "pan": "AABCZ1234F", "cin": "U72200MH2008PLC123456"},
            "row": {"verdict": "Meets", "parts": [{"part": part, "verdict": "Meets", "explanation": explanation, "evidence": [e["id"] for e in evidence], "formality": False}]},
            "evidence": evidence, "pages": pages}


def turnover(condition, page=CA, **k):
    rows = [("2023-24", "58,00,00,000", 580000000), ("2024-25", "61,00,00,000", 610000000), ("2025-26", "70,00,00,000", 700000000)]
    ev = [{"id": f"E{i}", "paper": "CA.pdf", "type": "CA Certificate", "date": "2026-08-01", "page": 1, "quote": f"{fy} | {q}", "fact": f"turnover FY {fy}: ₹{n:,}"} for i, (fy, q, n) in enumerate(rows)]
    return c.judge(case(condition, "Average turnover", "", ev, {"CA.pdf": {"1": page}}, **k))


def iso(condition, page=ISO, **k):
    ev = [{"id": "E1", "paper": "ISO.pdf", "type": "ISO Certificate", "date": None, "page": 1, "quote": "ISO/IEC 27001:2022", "fact": "certificate to ISO/IEC 27001:2022"}]
    return c.judge(case(condition, "ISO 27001", "27001:2022 valid until 2028-01-11 (bid date 2026-11-20)", ev, {"ISO.pdf": {"1": page}}, **k))


def company(condition, part="Legal entity registered in India", **k):
    ev = [{"id": "E1", "paper": "INC.pdf", "type": "Incorporation Certificate", "date": None, "page": 1, "quote": "x", "fact": "MCA certificate of incorporation, CIN U72200MH2008PLC123456 (Public Limited Company, registered)"},
          {"id": "E2", "paper": "INC.pdf", "type": "Incorporation Certificate", "date": None, "page": 1, "quote": "x", "fact": "originally incorporated on 2008-02-14"}]
    return c.judge(case(condition, part, "", ev, {"INC.pdf": {"1": INC}}, **k))


@pytest.mark.parametrize("text", [
    "The bidder should have an average annual turnover of at least Rs. 50 crore in the last three financial years.",
    "Average annual turnover of not less than ₹60 Crore during the last three (3) audited financial years, namely FY 2023-24, FY 2024-25 and FY 2025-26.",
    "Bidder's turnover should be more than Rs. 60 Cr. in at least two of the last three financial years.",
    "Minimum cumulative turnover of Rs. 150 crore in the last three financial years.",
    "The bidder should have a turnover of Rs. 50 crore in each of the financial years 2023-24, 24-25 and 25-26. Copy of CA certificate with UDIN to be enclosed." .replace("24-25 and 25-26", "2024-25 and 2025-26")])
def test_turnover_stands(text):
    assert turnover(text)["stands"], turnover(text)["why"]


@pytest.mark.parametrize("text", [
    "The bidder should have an average annual turnover of Rs. 65 crore in the last three financial years.",
    "The bidder should have a minimum turnover of Rs. 25 crore in each of the last three financial years with an average annual turnover of Rs. 65 crore.",
    "The average annual turnover of the bidder in the last three financial years should not exceed Rs. 50 crore.",
    "The bidder should have an average annual turnover of Rs. 50 crore in the last three financial years and a net worth of at least Rs. 40 crore as on 31.03.2026.",
    "The bidder should have an average annual turnover of Rs. 50 crore from ERP services in the last three financial years.",
    "The bidder should have an average annual turnover of Rs. 50 crore in the last three financial years with year on year growth of at least 20%.",
    "The bidder should have an annual turnover of at least Rs. 50 crore in each of the last three financial years ending March 2025.",
    "The bidder should have an average annual turnover of USD 5 million in the last three financial years.",
    "The bidder should have an average annual turnover of Rs. 50 crore in the last three financial years. Certificate from a CA for FY 2019-20."])
def test_turnover_falls(text):
    assert not turnover(text)["stands"]


@pytest.mark.parametrize("page", [CA.replace(NAME, "KALPATRI DATA CENTRES PRIVATE LIMITED"), CA.replace("annual turnover", "total assets").replace("Turnover", "Total Assets"),
                                  CA + "\n2025-26 is provisional and un-audited", CA.replace("the annual turnover of", "the consolidated group turnover of"), CA.replace("(Rs.)", "(USD)"), ""])
def test_the_paper_must_carry_it(page):
    assert not turnover("The bidder should have an average annual turnover of at least Rs. 50 crore in the last three financial years.", page)["stands"]


def test_certificates():
    assert iso("The bidder must hold a valid ISO 27001:2022 certificate on the last date of bid submission.")["stands"]
    assert iso("The bidder should have any one of the following valid certificates: ISO 9001 or ISO 27001.")["stands"]
    for text in ("The bidder must hold ISO 27001 and ISO 14001 certificates.", "The bidder should have ISO 27001 certification valid for at least two years from the bid submission date.",
                 "The bidder should have had ISO 27001 certification for the last five years.", "The bidder must have ISO 27001 certificates and the certificates should be at least 3 years old.",
                 "The bidder must have ISO 27001 certification and be empanelled with MeitY.", "The bidder's Bengaluru centre should be ISO 27001 certified."):
        assert not iso(text)["stands"], text
    assert not iso("The bidder must hold a valid ISO 27001:2022 certificate.", ISO + "\nThis certificate is SUSPENDED with effect from 01/06/2026")["stands"]


def test_legal_form_and_age():
    assert company("The bidder should be a company registered in India under the Companies Act, 1956 or the Companies Act, 2013.")["stands"]
    assert company("The bidder should have been in existence for at least 10 years as on the bid submission date.", "Years in business")["stands"]
    for text in ("The bidder should be a listed public limited company registered in India under the Companies Act.", "The bidder should be a private limited company registered under the Companies Act, 2013.",
                 "The bidder should be a company registered under the Companies Act and registered with NASSCOM.", "The bidder should be a company registered in India and should have executed three ERP projects.",
                 "The bidder should have been in existence for at least twenty five (25) years.", "The bidder should be a company incorporated not more than 10 years before the bid date.",
                 "The bidder should have been in the business of software development for at least 5 years."):
        assert not company(text)["stands"], text


def test_words_left_over_are_named_and_nothing_fails_open():
    got = turnover("The bidder should have an average annual turnover of Rs. 50 crore in the last three financial years, excluding trading income.")
    assert not got["stands"] and not got["understood"] and "excluding trading income" in got["not_shown"][0]
    assert not c.judge({"condition": "", "row": {"verdict": "Meets"}})["stands"]
    assert not c.judge({"condition": "The bidder must have a valid GST registration.", "row": {"verdict": "Meets", "parts": []}})["stands"]
    assert not c.judge(case("The bidder should be ISO 27001 certified.", "ISO 27001", "27001:2022 valid until 2028-01-11", [], {}, bid=None))["stands"]


def test_every_filler_has_a_reason():
    assert all(len(reason) > 20 for _, reason in c.FILLER)


@pytest.mark.parametrize("phrase", ["in Bihar", "excluding 2025-26", "from government clients", "unless exempted", "per lot", "of the group", "and SOC 2", "not"])
def test_a_restricting_phrase_anywhere_ends_the_meets(phrase):
    words = "The bidder should have an average annual turnover of at least Rs. 50 crore in the last three financial years.".split()
    assert not [i for i in range(len(words) + 1) if turnover(" ".join([*words[:i], phrase, *words[i:]]))["stands"]]
