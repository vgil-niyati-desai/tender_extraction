"""When the look-back window is on the award date, the SAME award document must give both the minimum value and the
in-window date: an old award's value is never combined with a later renewal / O&M / AMC contract's date."""
from __future__ import annotations

from datetime import date

from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import assess, award_window
from backend.app.qualify.policy import MEETS, UTV

BID = date(2026, 8, 31)
WINDOW = date(2021, 4, 1)
ATTRS = [{"n": 1, "text": "Development and implementation of a software solution", "core": True},
         {"n": 2, "text": "Client: government department", "core": True},
         {"n": 3, "text": "Project value at least INR 3.20 Crores", "core": True}]


def _bag(docs):
    """docs: (pid, doc type, file, page text, value quote, date quote or None, ISO date). Each value quote is an llm
    item; each date quote is a pattern date item on the same document."""
    bag, ids = EvidenceBag("PQ-X"), {}
    for pid, dtype, fname, page, quote, dquote, dated in docs:
        meta = {"_id": f"d-{fname}", "file_name": fname, "document_type": dtype}
        ids[fname] = bag.add_quote(meta, {1: page}, quote, fact=quote, supports="value", extracted_by="llm", page=1,
                                   values={"project_id": pid})
        assert ids[fname], fname
        if dquote:
            role = "award" if dtype not in ("Completion Certificate",) else "document"
            assert bag.add_quote(meta, {1: page}, dquote, fact=dquote, supports="date", extracted_by="pattern",
                                 page=1, values={"project_id": pid, "date": dated, "role": role,
                                                 "document_type": dtype})
    return bag, ids


def _reading(evidence):
    return {"attributes": ATTRS, "summary": "s",
            "projects": [{"project": "Portal", "evidence_ids": evidence, "work_type": "same", "client_type": "govt",
                          "shows": [1, 2, 3], "options_shown": {}, "reason": "r"}]}


def _run(text, bag, ids, window=WINDOW):
    return assess(text, _reading(list(ids.values())), bag, window=window, bid_date=BID, years_n=None, proof=None,
                  alts=None)


DEV = ("Completion Certificate", "cc.pdf",
       "Certificate. The design, development and implementation of the integrated portal for the State Board. "
       "Date: 21/09/2023",
       "The design, development and implementation of the integrated portal for the State Board", None, None)
OLD_LOI = ("LOI", "loi.pdf", "Letter of Intent dated 18/02/2019. Grand Total 4,62,78,299/- 84,21,714/- 5,47,00,013/-",
           "Grand Total 4,62,78,299/- 84,21,714/- 5,47,00,013/-", "dated 18/02/2019", "2019-02-18")
RENEWAL = ("Agreement", "om.pdf",
           "Renewal agreement executed on 03/03/2025. Total O&M Charges for two year = Rs.1,13,70,516.00/- + GST",
           "Total O&M Charges for two year = Rs.1,13,70,516.00/- + GST", "executed on 03/03/2025", "2025-03-03")

REQ_A = ("software development for a government department, one project of value not less than INR 3.20 Crores in "
         "the last five years. Note: the work order should be issued between 1st April 2021 and 31st March 2026.")
REQ_B = ("Experience of one software project for a State Government client with contract value of at least "
         "Rs. 320 lakh, awarded in the last 5 financial years (date of the contract to be considered).")


def test_old_award_value_with_renewal_date_is_not_combined():
    bag, ids = _bag([("p1", *DEV), ("p1", *OLD_LOI), ("p1", *RENEWAL)])
    res = _run(REQ_A, bag, ids)
    a = res["assessments"][0]
    assert res["verdict"] == UTV and a["status"] == "related" and 3 not in a["shows"]
    why = " ".join(a["caveats"])
    assert "dated 2019-02-18" in why and "same award" in why and "₹113.71 lakh" in why
    assert a["best_amount"] == 11_370_516 and a["value_evidence_id"] == ids["om.pdf"]


def test_reworded_window_amc_inside_below_value_fails():
    wo = ("Work Order", "wo.pdf", "Work order no. 12 dated 10.01.2018. Total order value Rs. 4.1 crore",
          "Total order value Rs. 4.1 crore", "dated 10.01.2018", "2018-01-10")
    amc = ("Contract", "amc.pdf", "Annual maintenance contract signed 05.06.2022, contract value Rs. 45 lakh",
           "contract value Rs. 45 lakh", "signed 05.06.2022", "2022-06-05")
    bag, ids = _bag([("p2", *DEV), ("p2", *wo), ("p2", *amc)])
    res = _run(REQ_B, bag, ids)
    a = res["assessments"][0]
    assert res["verdict"] == UTV and a["status"] == "related"
    assert "same award" in " ".join(a["caveats"])


def test_passing_award_without_own_date_is_not_meets():
    # the passing award carries no date of its own; only the renewal is dated inside the window: never Meets
    undated = ("LOI", "loi.pdf", "Letter of Intent. Grand Total 4,62,78,299/- 84,21,714/- 5,47,00,013/-",
               "Grand Total 4,62,78,299/- 84,21,714/- 5,47,00,013/-", None, None)
    bag, ids = _bag([("p1", *DEV), ("p1", *undated), ("p1", *RENEWAL)])
    res = _run(REQ_A, bag, ids)
    assert res["verdict"] != MEETS
    assert "no quote-backed award date of its own" in " ".join(res["assessments"][0]["caveats"])


def test_one_award_in_window_with_value_still_meets():
    new_loi = ("LOI", "loi.pdf", "Letter of Intent dated 15/07/2022. Total contract value Rs. 5.2 crore",
               "Total contract value Rs. 5.2 crore", "dated 15/07/2022", "2022-07-15")
    bag, ids = _bag([("p1", *DEV), ("p1", *new_loi), ("p1", *RENEWAL)])
    res = _run(REQ_A, bag, ids)
    a = res["assessments"][0]
    assert res["verdict"] == MEETS and a["best_amount"] == 5.2e7
    assert a["value_evidence_id"] == ids["loi.pdf"]
    assert a["date_evidence_ids"] and bag.items[[e["id"] for e in bag.items].index(a["date_evidence_ids"][0])][
        "pms_doc_id"] == "d-loi.pdf"


def test_no_window_value_from_award_as_before():
    bag, ids = _bag([("p1", *DEV), ("p1", *OLD_LOI), ("p1", *RENEWAL)])
    res = _run("software development for a government department, one project of value not less than INR 3.20 "
               "Crores", bag, ids, window=None)
    a = res["assessments"][0]
    assert res["verdict"] == MEETS and a["best_amount"] == 54_700_013 and a["value_evidence_id"] == ids["loi.pdf"]


def test_award_window_phrasings():
    assert award_window(REQ_A) and award_window(REQ_B)
    assert award_window("projects awarded in the last 3 years")
    assert not award_window("completed projects in the last 7 years of value at least Rs 2 crore")


def test_issuer_clause_is_not_an_award_window():
    # 'work order issued by <issuer>' says who may issue, not when: the window stays on completed / ongoing work
    assert not award_window("development (completed/ongoing) of software for a State Government having a project "
                            "fee at least INR 2 Crores in the last 5 Years. Work Order issued by Scheduled Banks.")


# ---------------------------------------------------------------- banks as allowed clients when the tender lists them

import pytest  # noqa: E402
from backend.app.qualify.experience import value_candidates  # noqa: E402

_PROJECTS = [{"id": "govt", "client": "Directorate of Marketing, Government of Maharashtra", "contract_value": "40000000"},
             {"id": "bank", "client": "The Goa State Co-operative Bank Ltd", "contract_value": "50000000"},
             {"id": "pvt", "client": "Sneha Foods Pvt Ltd", "contract_value": "45000000"}]


@pytest.mark.parametrize("text, want", [
    ("work orders received directly from Central/State Government/Semi Government/PSU/BFSI sector of value at least "
     "Rs 3.2 crore", {"govt", "bank"}),
    ("projects for Government departments, PSUs or Banks / Financial Institutions, each of value not less than Rs 3 crore",
     {"govt", "bank"}),
    ("software projects for Govt. or other than Govt. clients of value at least Rs 3 crore", {"govt", "bank", "pvt"}),
])
def test_bank_orders_are_candidates_when_banks_are_allowed(text, want):
    assert set(value_candidates(text, _PROJECTS)) == want


def test_only_government_listed_keeps_banks_out():
    got = set(value_candidates("projects for State / Central Government departments of value at least Rs 3 crore",
                               _PROJECTS))
    assert "bank" not in got and "govt" in got
