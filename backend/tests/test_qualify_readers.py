"""The shared readers (amounts, periods, dates, yearly tables) and the gate for company papers, on a made-up company."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
import readers_company as K

from backend.app.qualify import amounts as A
from backend.app.qualify import choices as CH
from backend.app.qualify import experience as X
from backend.app.qualify import own_paper as O
from backend.app.qualify import patterns as PT
from backend.app.qualify import periods as R
from backend.app.qualify import places as PL
from backend.app.qualify import single as SG
from backend.app.qualify import tables as T
from backend.app.qualify.dates import parse_date, parse_end

PHRASES = json.loads((Path(__file__).parent / "fixtures" / "reader_phrases.json").read_text())["phrases"]
SHORT = {"Meets": "M", "Partially Meets": "P", "Unable to Verify": "U", "Does Not Meet": "D"}
CR = 1e7


def verdict(text, category="turnover", pms=None, **k):
    if category == "project":
        return K.run_exp(text, k.pop("projects", [K.P1, K.P2]), K.A("Implementation of ERP software"), **k)
    return K.judge_row(K.row(text, category, **k), pms)


@pytest.mark.parametrize("c", PHRASES, ids=lambda c: c["text"][:70])
def test_tender_phrase(c):
    v = verdict(c["text"], c["cat"], K.PMS(K.COMPANY + [BRANCH]) if c["set"] in ("dev4", "held4", "dev5") else None)
    assert SHORT[v["verdict"]] in c["ok"], v["explanation"]


# ---------------------------------------------------------------- amounts

@pytest.mark.parametrize("text, value", [
    ("INR 50 million", 5 * CR), ("Rs. 0.5 billion", 50 * CR), ("Rs.4,00,000/-", 4e5), ("(Rs. in lakhs) 500", 5 * CR), ("Rupees Two Crore Fifty Lakh only", 2.5 * CR), ("Rs. Five (5) Crores", 5 * CR), ("Rs. Twenty Five (25.00) Lakhs", 25e5), ("₹55 Cr.", 55 * CR),
    ("Rupees Thirty-Six Crore Forty-One Lakh Four Thousand", 364104000.0), ("50,00,000/-", 5e6), ("NRs. 2,10,00,000", None), ("USD 5 million", None), ("turnover of 50 million", None)])
def test_one_amount(text, value):
    assert [a.inr for a in A.read_amounts(text)] == [value]


def test_an_amount_belongs_to_the_nearest_thing():
    t = "net worth of Rs. 20 crore and an average annual turnover of Rs. 80 crore. The estimated cost is Rs. 12 crore."
    assert [(a.about, a.inr / CR) for a in A.read_amounts(t)] == [("net_worth", 20), ("turnover", 80), ("estimate", 12)]
    assert A.asked(t, "turnover").values[0].inr == 80 * CR and A.asked(t, "net_worth").values[0].inr == 20 * CR


def test_counts_of_things_are_no_money():
    assert A.read_amounts("serving 5 lakh consumers and 2 million transactions in FY 2024-25") == []


def test_the_text_wins_over_the_extracted_figure_and_an_unread_amount_is_never_zero():
    assert A.asked("average annual turnover of Rs. 100 crore", "turnover", {"metric": "avg_turnover", "min_value": 100, "unit": "INR"}).values[0].inr == 100 * CR
    v = verdict("The bidder must have a net worth of USD 3 million as per the last audited balance sheet.", "net_worth")
    assert v["verdict"] != "Meets" and "USD 3 million" in v["explanation"] and "positive" not in v["parts"][0]["part"]


@pytest.mark.parametrize("text, share", [("80% of the estimated cost", .8), ("60 percent of the tender value", .6), ("1.5 times the estimated cost", 1.5), ("at least equal to the estimated cost of the work", 1.0)])
def test_a_share_of_the_estimate(text, share):
    assert A.shares(text)[0]["share"] == share and not A.shares(text)[0]["known"]
    assert A.shares(A.with_estimate(text, 1e7))[0]["known"]


# ---------------------------------------------------------------- periods and dates

@pytest.mark.parametrize("text, fys", [
    ("in each of the financial years 2024-25, 23-24 and 22-23", ["2022-23", "2023-24", "2024-25"]), ("three financial years ending March 2025", ["2022-23", "2023-24", "2024-25"]),
    ("last three financial years ending on 31st March'2025", ["2022-23", "2023-24", "2024-25"]), ("three financial years prior to 2025-26", ["2022-23", "2023-24", "2024-25"]),
    ("assessment years 2024-25 and 2025-26", ["2023-24", "2024-25"]), ("FY 2021-22 and FY 2024-25", ["2021-22", "2024-25"]), ("FY 2022-23 to FY 2024-25", ["2022-23", "2023-24", "2024-25"]),
    ("the previous three financial years from 2022-23, 2023-24, and 2024-25", ["2022-23", "2023-24", "2024-25"]), ("in the last financial year", ["2025-26"])])
def test_financial_years(text, fys):
    assert R.read(text, K.BID, financial=True)["fys"] == fys


@pytest.mark.parametrize("text, start, end", [
    ("completed between 01.04.2024 and 31.03.2025", date(2024, 4, 1), date(2025, 3, 31)), ("within the last 12 months", date(2025, 11, 20), None), ("in last 02 yrs", date(2024, 11, 20), None),
    ("after FY 2024-25", date(2025, 4, 1), None), ("in the past decade", date(2016, 11, 20), None), ("from April 2021 to March 2024", date(2021, 4, 1), date(2024, 3, 31))])
def test_windows(text, start, end):
    p = R.read(text, K.BID)
    assert (p["start"], p["end"]) == (start, end)


@pytest.mark.parametrize("text", ["last five financial years excluding FY 2020-21", "last 3 financial years (FY 2024-25)"])
def test_a_period_that_cannot_be_placed_says_so(text):
    p = R.read(text, K.BID, financial=True)
    assert p["problem"] and not p["fys"]


@pytest.mark.parametrize("text", ["the contract shall be awarded within six months from the last date of submission of the bids", "company registered since 01.04.2010 with 5 projects"])
def test_no_window(text):
    assert X.lookback(text, K.BID) is None


@pytest.mark.parametrize("text, day", [("11-Jan-2028", date(2028, 1, 11)), ("January 11, 2028", date(2028, 1, 11)), ("31st March'2025", date(2025, 3, 31)), ("31.03.2026", date(2026, 3, 31))])
def test_dates(text, day):
    assert parse_date(text) == day
    assert parse_end("March 2025") == date(2025, 3, 31)


# ---------------------------------------------------------------- tables

@pytest.mark.parametrize("page, thing, crores", [
    ("Turnover (Rs. in Lakhs)\nFY | Turnover | Net Profit | Net Worth\n2023-24 | 5,800.00 | 410.00 | 2,200.00\n2024-25 | 6,100.00 | 520.00 | 2,500.00\n", "net_worth", [22, 25]),
    ("(Amount in Rs. Crore)\nFY 2023-24 | FY 2024-25\nTotal Assets | 80.00 | 90.00\nRevenue from Operations | 58.00 | 61.00\n", "turnover", [58, 61]),
    ("Statement of Profit and Loss (Rs. in Lakhs)\n31st March 2025 | 31st March 2024\nRevenue from operations | 2.20 | 6,100.00 | 5,800.00\n", "turnover", [61, 58]),  # 2.20 is the note
    ("Annual turnover:\nYear ended 31.03.2024 | 58,00,00,000\nYear ended 31.03.2025 | 61,00,00,000\n", "turnover", [58, 61]),
    ("achieved the following turnover\nYear | Currency | Rate | INR\n2023-24 | INR | - | 58,00,00,000/-\n", "turnover", [58]),
    ("Total assets\n2023-24 | 58,00,00,000\n", "turnover", []), ("Turnover (USD)\n2023-24 | 5,800,000\n", "turnover", []), ("Works executed\n2023-24 | 58,00,00,000\n", "turnover", [])])
def test_yearly_table(page, thing, crores):
    assert [round(r["amount"] / CR, 4) for r in T.yearly(page, thing)] == crores


# ---------------------------------------------------------------- whose paper, in force, dated

BIDDER = {"names": ["ZENVARA SOFTWARE LIMITED", "Zenvara Computers Private Limited"], "pan": "AABCZ1234F", "cin": "U72200MH2008PLC123456"}


@pytest.mark.parametrize("state, page", [
    ("own", "turnover of M/s Zenvara\nSoftware Pvt. Ltd. as under"), ("own", "ZENVARA SOFTVVARE LIMITED\nISO 27001"), ("own", "ZEN:VARA SOFTWARE LTD"), ("own", "Issued to Zenvara Computers Pvt Ltd"),
    ("own", "GSTIN 27AABCZ1234F1Z5, the rest is blurred"), ("other", "We certify the turnover of ZENVARA INFRA PROJECTS PRIVATE LIMITED"), ("other", "ZENVARA SOFTECH LIMITED\nCMMI Level 5"),
    ("other", "Net worth certificate of Mr. S. Rao, Director of Zenvara Software Limited"), ("other", "Turnover of Kalpatri Infotech Limited, a subsidiary of Zenvara Software Limited"),
    ("other", "Assessment Year 2024-25\nName: S RAO  PAN AAAPR1111K"), ("doubt", "CMMI Level 5 certificate, name smudged"), ("doubt", "Quality Certification Bureau Private Limited\nISO 9001"),
    ("own", "ZENVARA SOFTWARE LIMITED\nThis certificate may be suspended or withdrawn if the audits are not passed."), ("own", "ZENVARA SOFTWARE LIMITED\nThis certificate has not been suspended"),
    ("dead", "ZENVARA SOFTWARE LIMITED\nThis certificate has been withdrawn with effect from 01/02/2026"), ("own", "ZENVARA SOFTWARE LIMITED\nregistration is cancelled with effect from 01/02/2027")])
def test_gate(state, page):
    assert O.look(page, BIDDER, K.BID)[0] == state


def swap(*new):
    ids = {d["id"] for d in new}
    return K.PMS([d for d in K.COMPANY if d["id"] not in ids] + list(new))


TURNOVER = "The bidder should have an average annual turnover of at least Rs. 50 crore in the last three financial years."
ROWS = "2023-24 | 58,00,00,000\n2024-25 | 61,00,00,000\n2025-26 | 70,00,00,000\n"


def ca(body, day="2026-08-01"):
    return K.D("ca", "CA Certificate", "CA Certificate.pdf", body, issue_date=day)


@pytest.mark.parametrize("paper, said", [
    (ca("We certify the annual turnover of ZENVARA INFRA PROJECTS PRIVATE LIMITED:\nYear | Turnover\n" + ROWS), "ZENVARA INFRA PROJECTS"),
    (ca(f"Consolidated group turnover of {K.NAME} and its subsidiaries:\nYear | Turnover\n" + ROWS), "no turnover figures"),
    (ca(f"Total assets of {K.NAME}:\nYear | Total Assets\n" + ROWS), "no turnover figures"),
    (ca(f"Turnover of {K.NAME}\nYear | Turnover\n" + ROWS, "2027-01-05"), "dated 2027-01-05")])
def test_a_paper_that_does_not_prove_turnover(paper, said):
    v = verdict(TURNOVER, pms=swap(paper))
    assert v["verdict"] in ("Unable to Verify", "Partially Meets") and said in v["explanation"]


def test_a_paper_with_no_readable_name_counts_with_a_remark():
    v = verdict(TURNOVER, pms=swap(ca("Annual turnover as under:\nYear | Turnover\n" + ROWS)))
    assert v["verdict"] == "Meets" and any("no name can be read" in r for r in v["review_reasons"])


def test_a_provisional_year_is_no_audited_figure():
    v = verdict("Average annual audited turnover of at least Rs. 50 crore in the last three financial years. Provisional figures shall not be accepted.",
                pms=swap(ca(f"Turnover of {K.NAME}\nYear | Turnover\n{ROWS}* 2025-26 is provisional and un-audited\n")))
    assert v["verdict"] == "Partially Meets"


def test_suspended_certificate_and_other_holder():
    asked = "The bidder must have a valid ISO 27001:2022 certificate."
    gone = verdict(asked, "certification", swap(K.iso("27001", "2022", scope="Design of software. This certificate is SUSPENDED with effect from 01/06/2026")))
    assert gone["verdict"] == "Unable to Verify" and "SUSPENDED" in gone["explanation"] and "may be missing from PMS" in gone["explanation"]
    other = verdict(asked, "certification", swap(K.iso("27001", "2022", holder="KALPATRI DATA CENTRES PRIVATE LIMITED")))
    assert other["verdict"] == "Unable to Verify" and "KALPATRI" in other["explanation"]


@pytest.mark.parametrize("dated, ok", [("04/05/2026", True), ("04/05/2019", False), ("04/02/2027", False)])
def test_solvency_date(dated, ok):
    v = verdict("Bank solvency certificate of at least Rs. 10 crore.", "financial",
                swap(K.D("solv", "Solvency Certificate", "Bank solvency.pdf", f"State Union Bank\n{K.NAME}\nSolvency certificate of Rs. 15,00,00,000 dated {dated}")))
    assert v["verdict"] == ("Meets" if ok else "Unable to Verify") and (ok or dated in v["explanation"])


def test_power_of_attorney_run_out_or_for_another_tender():
    asked = "The bidder must submit a power of attorney in favour of the authorised signatory signing the bid."
    for text in ("Mr A is authorised to sign the bid, valid till 31/12/2019", "Mr A is authorised to sign the bid for the Gujarat Water Board tender only"):
        v = verdict(asked, "authorisation", swap(K.D("br", "Power of Attorney", "POA.pdf", f"POWER OF ATTORNEY\n{K.NAME}\n{text}")))
        assert v["verdict"] == "Unable to Verify", v["explanation"]


# ---------------------------------------------------------------- past projects

def test_the_paper_of_another_contractor_is_possible_not_proven():
    p = K.project("p1", "ERP for Water Department", K.P1["client"], "Supply and implementation of ERP software", None)
    p["documents"] = [K.D("p1cc", "Completion Certificate", "p1 completion.pdf", f"{K.P1['client']}\nDate: 20/06/2025\nThis is to certify that KALPATRI INFOTECH PRIVATE LIMITED has successfully implemented "
                          "and completed the ERP software", document_date="2025-06-20", _facts=["has successfully implemented and completed the ERP software"])]
    v = verdict("The bidder should have completed at least one ERP project in the last five years.", "project", projects=[p])
    assert v["verdict"] != "Meets" and "KALPATRI" in v["explanation"]


def test_value_asked_without_gst():
    p = K.project("p1", "ERP for Water Department", K.P1["client"], "Supply and implementation of ERP software. Total order value including 18% GST Rs. 2,10,00,000",
                  "has successfully implemented and completed the ERP software")
    ask = "The bidder should have completed one ERP project with order value of at least Rs. 2 crore{} in the last five years."
    assert verdict(ask.format(""), "project", projects=[p])["verdict"] == "Meets"
    assert verdict(ask.format(" excluding GST"), "project", projects=[p])["verdict"] != "Meets"


def test_an_order_is_placed_by_its_own_date():
    v = verdict("The bidder should have received a work order for ERP implementation in the preceding 24 months.", "project", projects=[K.P1], kind="orders", evidence="Copy of work order")
    assert v["verdict"] != "Meets"


# ---------------------------------------------------------------- nothing about time or money is dropped

@pytest.mark.parametrize("text, category, named", [
    ("The bidder should have been holding ISO 27001 certification continuously for the last three years.", "certification", "3 years"),
    ("The bidder should have ISO 9001:2015 certification obtained on or before 01.04.2024.", "certification", "01.04.2024"),
    ("The bidder should have an office in Maharashtra for at least the last five years.", "local_presence", "5 years"),
    ("The bidder should be a company registered under the Companies Act with a paid-up capital of at least Rs. 50 crore.", "legal_entity", "Rs. 50 crore"),
    ("The bidder should have an average annual turnover of Rs. 50 crore in the last three financial years with year on year growth of at least 20%.", "turnover", "20%")])
def test_unread_time_and_money_is_named(text, category, named):
    v = verdict(text, category)
    assert v["verdict"] == "Unable to Verify" and any(named in str(p.get("unchecked_condition")) for p in v["parts"])


def test_the_company_must_not_be_older():
    v = verdict("The bidder must be a company registered under the Companies Act and incorporated not more than 10 years before the bid date.", "legal_entity")
    assert v["verdict"] == "Does Not Meet"


def test_a_company_paper_that_pms_cannot_deliver_breaks_nothing():
    from backend.app.qualify.pms_client import PMSError

    class Patchy(K.PMS):
        def get(self, cmd, **a):
            if cmd == "doc" and a["id"] in ("gst", "pan"):
                raise PMSError("offline: no cached PMS response")
            return super().get(cmd, **a)
    assert verdict(TURNOVER, pms=Patchy())["verdict"] == "Meets"
    assert K.run_exp("The bidder should have completed at least one ERP project in the last five years.", [K.P1], K.A("Implementation of ERP software"))["verdict"] == "Meets"


def test_a_second_amount_is_not_shown_by_the_contract_value():
    text = "The bidder should have completed one ERP implementation of minimum order value Rs. 2 crore in the last five years, with minimum Rs. 1.5 crore towards software development."
    attrs = K.A("Implementation of ERP software", "Minimum Rs. 1.5 crore towards software development")
    assert K.run_exp(text, [K.P1], attrs, per_project={"*": {"shows": [1]}})["verdict"] != "Meets"


def test_a_duty_after_the_award_is_no_condition_at_the_bid():
    assert R.limits("should establish an office in Maharashtra within 3 months from the date of empanelment") == []
    assert R.limits("the certificate must have been obtained within 6 months of the bid submission date") == ["6 months"]


# ---------------------------------------------------------------- places and choices of certificates

BRANCH = K.D("gstka", "GST Registration Certificate", "GST Karnataka.pdf", f"Form GST REG-06\nRegistration Certificate\nRegistration Number : 29AABCZ1234F1Z1\nLegal Name {K.NAME}\n"
             "Constitution of Business Public Limited Company\nAddress of Principal Place of Business Building No.: 12\nRoad/Street: MG Road\nCity/Town/Village: Bengaluru\nDistrict: Bengaluru Urban\n"
             "State: Karnataka\nPIN Code: 560001\nDate of Validity From 01/07/2019 To Not Applicable\nType of Registration Regular\n", issue_date="2024-03-01")


@pytest.mark.parametrize("text, names, every, registered", [
    ("an office in the State of Maharashtra", ["Maharashtra"], False, False), ("an office in Mumbai, Maharashtra", ["Mumbai"], False, False), ("an office in Mumbai or Poona", ["Mumbai", "Pune"], False, False),
    ("offices in Pune and Bangalore", ["Pune", "Bengaluru"], True, False), ("an office in Nagpur district of Maharashtra", ["Nagpur"], False, False),
    ("the registered office of the bidder should be in Bengaluru", ["Bengaluru"], False, True), ("a registered office or branch office in Mumbai", ["Mumbai"], False, False),
    ("Office in Andhra Pradesh, or undertaking to establish a project office in Vijayawada within 30 days", ["Andhra Pradesh"], False, False), ("an office anywhere in India", [], False, False)])
def test_places_asked(text, names, every, registered):
    a = PL.asked(text)
    assert ([p.name for p in a.places], a.every, a.registered) == (names, every, registered)


def test_a_road_or_a_society_is_no_place_and_a_town_lies_in_its_district_and_state():
    assert [p.name for p in PL.named("12, Mumbai Road, near The Nagpur Divisional Society, Pune 411045")] == ["Pune"]
    a = PL._address("principal", "City/Town/Village: Butibori\nDistrict: Nagpur\nState: Maharashtra", {}, {}, 1)
    assert (a.towns, a.districts, a.states) == ({"Butibori"}, {"Nagpur"}, {"Maharashtra"})


@pytest.mark.parametrize("text, ok", [
    ("The bidder should have an office in Bengaluru.", True), ("The registered office of the bidder should be in Bengaluru.", False), ("The bidder should have its registered office in Karnataka.", False),
    ("The bidder should have its registered office in the State of Maharashtra.", True), ("The bidder should have offices in Pune and Bengaluru.", True), ("The bidder should have offices in Pune and Mumbai.", False)])
def test_a_branch_is_an_office_there_but_never_the_registered_office(text, ok):
    v = verdict(text, "local_presence", K.PMS(K.COMPANY + [BRANCH]))
    assert (v["verdict"] == "Meets") is ok, v["explanation"]


@pytest.mark.parametrize("text, need", [
    ("any two of the following certifications: ISO 9001:2015, ISO 14001:2015, ISO 27001:2022.", 2), ("Minimum 3 (three) out of the following 5: ISO 9001, ISO 27001, ISO 20000, ISO 22301, CMMI Level 3 or above", 3),
    ("ISO 14001:2015 or CMMI Level 3", 1), ("ISO 9001 and either ISO 14001 or ISO 27001", 1), ("CMMI Level 3 or above and ISO 9001", None), ("ISO 9001, ISO 27001 and ISO 14001", None)])
def test_how_many_certificates_are_needed(text, need):
    got = CH.choice(text)
    assert (got and got[0]) == need


# ---------------------------------------------------------------- rule 14 (DECISIONS.md)

ISO = "The bidder must have a valid ISO 27001:2022 certificate."


@pytest.mark.parametrize("paper, want, said", [
    (K.iso("27001", "2022", issued="12/01/2022", exp="11/01/2025"), "Unable to Verify", "expired on 2025-01-11, before the bid date 2026-11-20; a renewal may be missing from PMS"),
    (K.iso("27001", "2022", scope="Design of software. This certificate is SUSPENDED with effect from 01/06/2026"), "Unable to Verify", "a renewal may be missing from PMS"),
    (K.iso("27001", "2022", issued="12/01/2027", exp="11/01/2030"), "Unable to Verify", "2027-01-12")])
def test_expired_suspended_or_later_certificates_are_missing_proof(paper, want, said):
    v = verdict(ISO, "certification", swap(paper))
    assert v["verdict"] == want and said in v["explanation"] and v["needs_review"] | ("2027" in said)


def test_a_register_entry_printed_after_the_bid_still_proves_the_registration():
    late = K.D("epfr", "PF Registration", "PF code.pdf", f"{K.NAME}\nDate of coverage: 01/04/2010\nProvident Fund code MHBAN0012345000", certificate_number="MHBAN0012345000", issue_date="2026-12-05")
    v = verdict("The bidder must have EPF registration.", "tax_registration", swap(late))
    assert v["verdict"] == "Meets" and "registered since 2010-04-01" in v["explanation"] and "after the bid date" in json.dumps(v["parts"])


# ---------------------------------------------------------------- the paper that existed on the bid date comes first

SHEET = (f"{K.NAME}\nBALANCE SHEET AS ON 31ST MARCH 2026\n(Amt in '000)\nPARTICULARS            Note No.        31-03-2026      31-03-2025\nEQUITY AND LIABILITIES :\n1 SHAREHOLDERS' FUNDS\n"
         "Share Capital      2.1      50,000      50,000\nReserves and surplus     2.2     2,40,000     2,00,000\nDated : 20/08/2026\n")
PNL = (f"{K.NAME}\nSTATEMENT OF PROFIT AND LOSS\n| PARTICULARS | Note No. | (Fig in ₹) 31st March 2026 | (Fig in ₹) 31st March 2025 |\n| I. Revenue from operations | 2.20 | 70,00,00,000 | 61,00,00,000 |\n"
       "Nagpur, the dated 9th of April 2026\n")


def test_statements_with_wide_columns_are_read():
    assert [(r["fy"], r["amount"] / CR) for r in T.yearly(SHEET, "net_worth")] == [("2025-26", 29.0), ("2024-25", 25.0)]
    assert [(r["fy"], r["amount"] / CR) for r in T.yearly(PNL, "turnover")] == [("2025-26", 70.0), ("2024-25", 61.0)]
    assert O.paper_day({}, {1: PNL}) == date(2026, 4, 9) and O.paper_day({}, {1: SHEET}) == date(2026, 8, 20)


def test_an_audited_statement_of_the_bid_date_beats_a_certificate_dated_after_it():
    late = K.D("canw", "CA Certificate", "CA Net Worth late.pdf", K.CA_NW["_pages"][1], issue_date="2027-02-01")
    sheet = K.D("fs2026", "Financial Statement", "Financial Statement 2025-2026.pdf", {1: SHEET, 2: PNL})
    v = verdict("The bidder should have a net worth of at least Rs. 24 crore in each of the last two financial years.", "net_worth", swap(late, sheet))
    assert v["verdict"] == "Meets" and "added up as share capital" in v["explanation"] and "Financial Statement 2025-2026.pdf" in {e["file_name"] for e in v["evidence"]}
    low = verdict("The bidder should have a net worth of at least Rs. 27 crore in each of the last two financial years.", "net_worth", swap(late, sheet))
    assert low["verdict"] == "Unable to Verify"  # never refused on a sum of two lines


def test_the_turnover_of_the_oem_is_no_net_worth():
    v = verdict("The bidder should have a positive net worth and the OEM should have a turnover of Rs. 100 crore in the last three financial years.", "net_worth")
    assert v["verdict"] != "Does Not Meet"


# ---------------------------------------------------------------- together with the safeguard (single.py)

class _Guarded:
    """The model of a real run: it settles nothing by itself, so only what the checks read can hold a Meets."""
    enabled, judge_model, fast_model = True, "made-up", "made-up"

    def json_call(self, purpose, system, user, **k):
        return {"phrases": [{"n": n, "fails": True, "settled_by": None} for n in range(1, 30)]}


@pytest.mark.parametrize("text, types, phrases, want", [
    ("The bidder should have an average turnover of Rs. 60 crore in the last three financial years and a net worth of Rs. 25 crore as on 31.03.2026.", ["turnover"],
     [("average turnover of Rs. 60 crore", "amount", None), ("in the last three financial years", "period", 1), ("net worth of Rs. 25 crore", "amount", None), ("as on 31.03.2026", "period", 3)], "Meets"),
    ("The bidder should have an average turnover of Rs. 60 crore in the last three financial years and a net worth of Rs. 35 crore as on 31.03.2026.", ["turnover"],
     [("average turnover of Rs. 60 crore", "amount", None), ("in the last three financial years", "period", 1), ("net worth of Rs. 35 crore", "amount", None), ("as on 31.03.2026", "period", 3)], "Does Not Meet"),
    ("The bidder should have an office in Pune and a valid ISO 9001 certificate.", ["local_presence"], [("office in Pune", "bidder", None), ("valid ISO 9001 certificate", "standard", None)], "Meets"),
    ("The bidder should have an office in Mumbai and a valid ISO 9001 certificate.", ["certification"], [("office in Mumbai", "bidder", None), ("valid ISO 9001 certificate", "standard", None)], "Unable to Verify")])
def test_two_conditions_of_one_sentence_are_each_read(text, types, phrases, want):
    ctx = K.Ctx(K.PMS(), _Guarded(), K.BID, {"title": "ERP"})
    K.pipeline.checks.id_crosscheck(ctx)
    crit = {"id": "A", "title": "", "requirement": text, "_types": types, "stage": "bid"}
    ctx.rows = [crit]
    listed = {"ok": True, "problems": [], "asked": [{"n": n, "words": w, "kind": kind, "scope": "bidder", "of": of, "either": None} for n, (w, kind, of) in enumerate(phrases, 1)]}
    before = K.pipeline._judge_row(ctx, crit)
    assert before["verdict"] == "Meets", before["explanation"]  # the row's own check says so; the second condition is not lost and does not block it
    after = SG.hold(ctx, crit, before, listed, K.pipeline._judge_row)
    assert after["verdict"] == want, after["explanation"]


# ---------------------------------------------------------------- which date of a certificate is which

def _days(text):
    return {k: v["date"].isoformat() for k, v in PT.labelled_dates(text).items()}


@pytest.mark.parametrize("text, want", [
    # label and date in pairs, on one line and one below the other: a surveillance date is neither issue nor expiry
    ("Issue Date : 19-March-2026 1st Surveillance Due : 18-February-2027 2nd Surveillance Due: 18-February-2028 Expiry Date : 18-March-2029",
     {"issued": "2026-03-19", "surveillance": "2027-02-18", "expiry": "2029-03-18"}),
    ("Registration Date :\n25 July 2024\nIssue Date\n05 November 2025\nSurveillance Audit Date:\n24 July 2026\nRecertification Due :\n24 July 2027",
     {"initial": "2024-07-25", "issued": "2025-11-05", "surveillance": "2026-07-24", "surveillance_or_expiry": "2026-07-24", "recertification_due": "2027-07-24"}),
    # a row of labels with its row of dates below or above it
    ("Date of initial registration    Date of this Certificate    Surv. audit on or before / Certificate expiry    Recertification Due\n26 October 2024    01 November 2025    25 October 2026    25 October 2027",
     {"initial": "2024-10-26", "issued": "2025-11-01", "surveillance_or_expiry": "2026-10-25", "recertification_due": "2027-10-25"}),
    ("26 October 2024\n31 October 2026\n25 October 2027\n25 October 2027\nDate of initial registration\nDate of this Certificate\nSurv. audit on or before / Certificate expiry\nRecertification Due",
     {"initial": "2024-10-26", "issued": "2026-10-31", "surveillance_or_expiry": "2027-10-25", "recertification_due": "2027-10-25"}),
    ("Date of Certification\n1st Surveillance Audit Due\n2nd Surveillance Audit Due\n17th September 2026\n16th September 2027\n16th September 2028\nCertificate Expiry (subject to the company maintaining its\n16th September 2029",
     {"issued": "2026-09-17", "surveillance": "2027-09-16", "expiry": "2029-09-16"}),
    # a date the scan spoiled is nobody's: no label takes its neighbour's
    ("Issue Date\n+ 19-March-2026\n1st Surveillance Due : 18-February-2027\nExpiry Date\n:18-Maceh 2008", {"issued": "2026-03-19", "surveillance": "2027-02-18", "surveillance_or_expiry": "2027-02-18"}),
    ("Issue Date : 19-Mxrch-2026\nSurveillance Due : 18-February-2027\nExpiry Date : 18-March-2029", {"surveillance": "2027-02-18", "expiry": "2029-03-18"}),
    ("Date of initial registration | Date of this Certificate | Recertification Due\n26 October 2024 | 25 October 2027", {}),
    ("Issue Date : 19-March-2026\nExpiry Date : 18-March-2008", {"issued": "2026-03-19"}),
    ("Date of this Certificate 01 March 2026\nDate of initial registration\nDate of this Certificate\nRecertification Due\n01 March 2020\n01 March 2021\n28 February 2023",
     {"initial": "2020-03-01", "issued": "2021-03-01", "recertification_due": "2023-02-28"}),
    ("Valid from 01/04/2025 to 31/03/2028", {"issued": "2025-04-01", "expiry": "2028-03-31"}),
    ("This Certificate remains valid subject to satisfactory surveillance audits.\nIssued on 12 March 2025", {"issued": "2025-03-12"})])
def test_every_date_belongs_to_its_own_label(text, want):
    assert _days(text) == want


@pytest.mark.parametrize("bid, want", [("2026-03-11", "Unable to Verify"), ("2026-11-20", "Meets"), ("2028-01-10", "Meets"), ("2029-04-01", "Unable to Verify")])
def test_a_certificate_is_in_force_from_its_issue_to_its_expiry(bid, want):
    page = (f"This is to certify that {K.NAME}\nhas been found in compliance with ISO 45001:2018\nIssue Date : 19-March-2026 1st Surveillance Due : 18-February-2027 "
            "2nd Surveillance Due: 18-February-2028 Expiry Date : 18-March-2029")
    paper = K.D("iso45001", "ISO Certificate", "ISO 45001-2018.pdf", page, category="Certifications")
    v = K.judge_row(K.row("The bidder must have a valid ISO 45001:2018 certificate.", "certification"), swap(paper), bid=date.fromisoformat(bid))
    assert v["verdict"] == want, v["explanation"]


@pytest.mark.parametrize("text, values", [
    ("Rs. 2 to 5 Crore", [2, 5]), ("5to15 Crores", [5, 15]), ("Rs. 5 - 10 Crore: 5 marks", [5, 10]), ("between Rs. 10 and 20 crore", [10, 20]), ("two to five crore", [2, 5]), ("Rs. 2.5 to 5 Cr.", [2.5, 5]),
    ("Rs. 50 Lakhs to 1 Crore", [.5, 1]), (">5Crores, 5to15 Crores", [5, 5, 15]), ("2 to 5 projects of Rs. 3 crore", [3]), ("for FY 2023-24 Rs. 5 crore", [5]), ("two projects and five crore", [5]), ("5 to 10 lakh users", [])])
def test_the_unit_of_a_range_belongs_to_both_ends(text, values):
    assert [a.inr / CR for a in A.read_amounts(text, twice=True)] == values and not A.asked(text, "value").open


THREE = "The bidder should have atleast any three valid quality certification from the following: ISO 9001, ISO 20000, ISO 27001, CMMI 3"


@pytest.mark.parametrize("missing, want", [((), "Meets"), (("iso20000-1",), "Meets"), (("cmmi",), "Meets"), (("iso20000-1", "cmmi"), "Partially Meets")])
def test_a_cmmi_level_without_the_word_counts_in_a_choice(missing, want):
    v = verdict(THREE, "certification", K.PMS([d for d in K.COMPANY if d["id"] not in missing]))
    assert v["verdict"] == want, v["explanation"]


@pytest.mark.parametrize("text, level", [("CMMI 3", 3), ("CMMI-DEV 5", 5), ("CMMI Level 4", 4), ("CMMI 2.0", None), ("CMMI certified", None)])
def test_cmmi_level(text, level):
    from backend.app.qualify.checks import _required_cmmi
    assert _required_cmmi({"requirement": f"The bidder must hold {text}"}) == level
