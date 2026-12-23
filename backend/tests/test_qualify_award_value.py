"""A minimum project value is judged against the project's largest quote-backed award amount: a later, smaller
renewal / O&M / AMC contract of the same project never stands in for the original award, and nothing is resolved
upward without a verbatim quote."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import VALUE_JUDGE_NOTE, assess, award_amounts, project_value, value_threshold
from backend.app.qualify.policy import MEETS, PARTIAL, UTV

BID = date(2026, 12, 2)
ATTRS = [{"n": 1, "text": "Development and implementation of a software solution", "core": True},
         {"n": 2, "text": "Client: government department", "core": True},
         {"n": 3, "text": "Project value at least INR 2 Crores", "core": True}]


@pytest.mark.parametrize("text, want", [
    ("similar work for a government agency having a project fee at least INR 2 Crores in the last 5 years", 2e7),
    ("one project with an order value of not less than Rs. 200 Lakhs", 2e7),
    ("contract price minimum ₹2 crore for a state department", 2e7),
    ("each assignment of value Rs. 2 Cr or more", 2e7),
    ("project fees of at least INR 2,00,00,000/- for a PSU", 2e7),
    ("software work worth Rs.150 lakh and above", 1.5e7),
])
def test_minimum_value_phrasings(text, want):
    assert value_threshold(text) == want


@pytest.mark.parametrize("text", [
    "experience of 5 years in software development for government clients",
    "the bidder shall pay a tender fee of Rs. 5,000 and EMD",  # no 'at least' / 'or more': not a minimum value
])
def test_no_minimum_value(text):
    assert value_threshold(text) is None


def _bag(docs):
    """docs: (pid, doc type, file, page text, quote). Every quote is verified against its page."""
    bag, ids = EvidenceBag("PQ-X"), {}
    for pid, dtype, fname, page, quote in docs:
        meta = {"_id": f"d-{fname}", "file_name": fname, "document_type": dtype}
        ids[fname] = bag.add_quote(meta, {1: page}, quote, fact=quote, supports="value", extracted_by="llm", page=1,
                                   values={"project_id": pid})
        assert ids[fname], fname
    return bag, ids


DEV = ("Completion Certificate", "cc.pdf",
       "This certifies the design, development and implementation of the integrated portal for the State Board",
       "the design, development and implementation of the integrated portal for the State Board")
AWARD = ("LOI", "loi.pdf", "Letter of Intent. Grand Total 4,62,78,299/- 84,21,714/- 5,47,00,013/- as per rates",
         "Grand Total 4,62,78,299/- 84,21,714/- 5,47,00,013/-")
RENEWAL = ("Agreement", "om.pdf", "Operation and maintenance. Total O&M Charges for two year = Rs.1,13,70,516.00/- + GST",
           "Total O&M Charges for two year = Rs.1,13,70,516.00/- + GST")


def _reading(*groups):
    return {"attributes": ATTRS, "summary": "s",
            "projects": [{"project": n, "evidence_ids": e, "work_type": "same", "client_type": "govt",
                          "shows": shows, "options_shown": {}, "reason": "r"} for n, e, shows in groups]}


def _run(text, reading, bag):
    return assess(text, reading, bag, window=None, bid_date=BID, years_n=None, proof=None, alts=None)


REQ = "development of a software solution for a government department having a project fee at least INR 2 Crores"


def test_renewal_cited_award_uncited_uses_award():
    # the judge cites the completion certificate and the smaller O&M contract, and reads the O&M figure as the value
    bag, ids = _bag([("p1", *DEV), ("p1", *AWARD), ("p1", *RENEWAL)])
    res = _run(REQ, _reading(("Portal", [ids["cc.pdf"], ids["om.pdf"]], [1, 2])), bag)
    a = res["assessments"][0]
    # a later O&M contract is an award of its own, not a conflict: the original award counts in full
    assert res["verdict"] == MEETS and 3 in a["shows"] and a["best_amount"] == 54_700_013
    assert a["value_evidence_id"] == ids["loi.pdf"] and ids["loi.pdf"] in res["evidence_ids"]


def test_award_and_renewal_both_cited_largest_wins():
    bag, ids = _bag([("p1", *DEV), ("p1", *AWARD), ("p1", *RENEWAL)])
    res = _run(REQ.replace("project fee at least INR 2 Crores", "order value not less than Rs. 200 lakhs"),
               _reading(("Portal", [ids["cc.pdf"], ids["om.pdf"], ids["loi.pdf"]], [1, 2])), bag)
    assert res["verdict"] == MEETS and res["assessments"][0]["best_amount"] == 54_700_013


def test_award_alone_passes_without_a_conflict():
    bag, ids = _bag([("p1", *DEV), ("p1", *AWARD)])
    res = _run(REQ, _reading(("Portal", [ids["cc.pdf"]], [1, 2])), bag)
    assert res["verdict"] == MEETS and res["assessments"][0]["best_amount"] == 54_700_013


def test_work_order_reworded_award_and_amc():
    wo = ("Work Order", "wo.pdf", "Work order. Total order value Rs. 2.4 crore inclusive of all taxes",
          "Total order value Rs. 2.4 crore inclusive of all taxes")
    amc = ("Contract", "amc.pdf", "Annual maintenance contract value Rs. 30 lakh per annum", "value Rs. 30 lakh per annum")
    bag, ids = _bag([("p2", *DEV), ("p2", *wo), ("p2", *amc)])
    res = _run("software development for a government department, contract value of Rs. 2 Cr or more",
               _reading(("System", [ids["cc.pdf"], ids["amc.pdf"]], [1, 2])), bag)
    assert res["verdict"] == MEETS and res["assessments"][0]["best_amount"] == 2.4e7  # the AMC is its own award


def test_only_award_below_threshold_stays_failing():
    # must NOT change: the project's only award is genuinely below the minimum
    small = ("LOI", "loi.pdf", "Letter of Intent. Total contract value Rs. 1.5 crore", "Total contract value Rs. 1.5 crore")
    bag, ids = _bag([("p1", *DEV), ("p1", *small), ("p1", *RENEWAL)])
    res = _run(REQ, _reading(("Portal", [ids["cc.pdf"], ids["loi.pdf"]], [1, 2, 3])), bag)
    a = res["assessments"][0]
    assert res["verdict"] == UTV and a["status"] == "related" and 3 not in a["shows"]
    assert "no quoted amount reaches ₹200 lakh" in " ".join(a["caveats"])


def test_no_quoted_amount_never_resolves_upward():
    # the judge claims the value attribute but no quote of the project states an amount: not shown
    bag, ids = _bag([("p1", *DEV)])
    res = _run(REQ, _reading(("Portal", [ids["cc.pdf"]], [1, 2, 3])), bag)
    assert res["verdict"] == UTV and 3 not in res["assessments"][0]["shows"]


def test_another_projects_award_is_not_borrowed():
    # an award amount filed under a different PMS project is not this project's value
    bag, ids = _bag([("p1", *DEV), ("p9", *AWARD), ("p1", *RENEWAL)])
    res = _run(REQ, _reading(("Portal", [ids["cc.pdf"], ids["om.pdf"]], [1, 2])), bag)
    assert res["verdict"] == UTV and res["assessments"][0]["best_amount"] == 11_370_516


def test_renewal_as_its_own_project_still_fails_alone():
    # the renewal contract judged as its own project keeps its own (smaller) value
    bag, ids = _bag([("p1", *DEV), ("p1", *AWARD), ("p2", *RENEWAL)])
    res = _run(REQ, _reading(("Portal", [ids["cc.pdf"]], [1, 2]), ("O&M", [ids["om.pdf"]], [1, 2, 3])), bag)
    by = {a["project"]: a for a in res["assessments"]}
    assert by["Portal"]["status"] == "match" and by["O&M"]["status"] == "related"
    assert res["verdict"] == MEETS


def test_project_value_and_prompt():
    bag, ids = _bag([("p1", *DEV), ("p1", *AWARD), ("p1", *RENEWAL)])
    assert project_value(bag.items, [ids["om.pdf"]], "p1") == (54_700_013, ids["loi.pdf"])
    assert project_value(bag.items, [ids["om.pdf"]], None) == (11_370_516, ids["om.pdf"])
    assert "renewal" in VALUE_JUDGE_NOTE and "never replaces" in VALUE_JUDGE_NOTE


def test_under_consideration_is_not_a_value():
    assert value_threshold("credit limit sanctioned for the specific contract under consideration) of not less than "
                           "₹1,92,85,200") is None


class _LLM:
    judge_model = "m"

    def __init__(self):
        self.sent = []

    def json_call(self, kind, system, user, **kw):
        self.sent.append(user)
        return {}


class _Ctx:
    tender = {}

    def __init__(self):
        self.llm = _LLM()


def test_judge_message_carries_value_note_only_for_value_rows():
    from backend.app.qualify.experience import _judge
    bag, ids = _bag([("p1", *DEV)])
    ctx = _Ctx()
    _judge(ctx, {"id": "PQ-X"}, REQ, bag, [ids["cc.pdf"]], {"options": ["State Government", "PSU"]})
    _judge(ctx, {"id": "PQ-X"}, "software development for a government department", bag, [ids["cc.pdf"]], None)
    assert "MINIMUM VALUE" in ctx.llm.sent[0] and "ALTERNATIVES" in ctx.llm.sent[0]
    assert "MINIMUM VALUE" not in ctx.llm.sent[1]


# ---------------------------------------------------------------- an amount counts only as the award's own value

@pytest.mark.parametrize("quote", [
    "EMD of Rs. 4,00,000/- and performance guarantee of Rs. 2.5 crore to be furnished",
    "The successful bidder shall submit a Performance Bank Guarantee of Rs. 3 crore",
    "Estimated project cost Rs. 12 crore",
    "the bidder having an average annual turnover of Rs. 50 crore is awarded",
    "GST amount Rs. 2.2 crore",
    "liquidated damages up to Rs. 2.5 crore",
    "total consortium contract value of Rs. 40 crore, of which the lead member share is not stated",
])
def test_named_non_award_amounts_never_count(quote):
    assert all(kind == "excluded" for _, kind in award_amounts(quote))


@pytest.mark.parametrize("quote, value", [
    ("awarded the contract for a sum of Rs. 2.4 crore", 2.4e7),
    ("Total contract value: INR 3,10,00,000/- inclusive of GST", 3.1e7),
    ("Order value Rs. 250 lakhs (excluding taxes)", 2.5e7),
    ("Total fee payable Rs. 2,05,00,000/-", 2.05e7),
])
def test_stated_award_values_count(quote, value):
    assert (value, "value") in award_amounts(quote)


def test_uncited_award_quote_needs_value_words_and_emd_never_counts():
    emd = ("LOI", "loi.pdf", "Letter of Intent. EMD of Rs. 3 crore to be converted to security deposit",
           "EMD of Rs. 3 crore to be converted to security deposit")
    bag, ids = _bag([("p1", *DEV), ("p1", *emd)])
    res = _run(REQ, _reading(("Portal", [ids["cc.pdf"]], [1, 2, 3])), bag)
    assert res["verdict"] == UTV and res["assessments"][0]["best_amount"] == 0
    # cited by the judge, the EMD still is not the project's value
    res2 = _run(REQ, _reading(("Portal", [ids["cc.pdf"], ids["loi.pdf"]], [1, 2, 3])), bag)
    assert res2["verdict"] == UTV
    bare = ("LOI", "loi.pdf", "Letter of Intent. Reference amount 3,00,00,000/- noted", "Reference amount 3,00,00,000/-")
    bag3, ids3 = _bag([("p1", *DEV), ("p1", *bare)])
    res3 = _run(REQ, _reading(("Portal", [ids3["cc.pdf"]], [1, 2])), bag3)
    assert res3["verdict"] == UTV  # an uncited amount whose words do not call it the award's value is not used


# ---------------------------------------------------------------- two values: same award, separate award, cannot tell

def test_two_values_of_the_same_award_cap_at_partial():
    revised = ("Addendum", "loi_amendment.pdf", "Amendment to the Letter of Intent. Revised total contract value "
               "Rs. 1.8 crore", "Revised total contract value Rs. 1.8 crore")
    bag, ids = _bag([("p1", *DEV), ("p1", *AWARD), ("p1", *revised)])
    res = _run(REQ, _reading(("Portal", [ids["cc.pdf"], ids["loi_amendment.pdf"]], [1, 2])), bag)
    a = res["assessments"][0]
    assert res["verdict"] == PARTIAL and any("the same award:" in c for c in a["caveats"])


def test_two_values_that_cannot_be_told_apart_cap_at_partial():
    other = ("Contract", "contract.pdf", "Contract agreement. Contract value Rs. 1.2 crore", "Contract value Rs. 1.2 crore")
    bag, ids = _bag([("p1", *DEV), ("p1", *AWARD), ("p1", *other)])
    res = _run(REQ, _reading(("Portal", [ids["cc.pdf"], ids["contract.pdf"]], [1, 2])), bag)
    a = res["assessments"][0]
    assert res["verdict"] == PARTIAL and any("cannot tell" in c for c in a["caveats"])


# ---------------------------------------------------------------- look-back without a date; this tender's own award

def _dated_bag(docs):
    bag, ids = EvidenceBag("PQ-D"), {}
    for pid, dtype, fname, page, quote in docs:
        meta = {"_id": f"d-{fname}", "file_name": fname, "document_type": dtype}
        ids[fname] = bag.add_quote(meta, {1: page}, quote, fact=quote, supports="work", extracted_by="llm", page=1,
                                   values={"project_id": pid})
    return bag, ids


SOFT = ("Completion Certificate", "cc.pdf", "Certified: design and development of the web portal for the Board",
        "design and development of the web portal for the Board")


@pytest.mark.parametrize("text", [
    "web portal development for a government department in the last 5 years",
    "similar work completed during the last three financial years for a State department",
])
def test_no_quote_backed_date_never_counts_in_a_look_back_row(text):
    bag, ids = _dated_bag([("p1", *SOFT)])
    reading = {"attributes": [{"n": 1, "text": "web portal development", "core": True}], "summary": "s",
               "projects": [{"project": "Portal", "evidence_ids": [ids["cc.pdf"]], "work_type": "same",
                             "client_type": "govt", "shows": [1], "options_shown": {}, "reason": "r"}]}
    r = assess(text, reading, bag, window=date(2021, 4, 1), bid_date=BID, years_n=None, proof=None, alts=None)
    assert r["verdict"] == UTV
    assert "date not shown in the documents" in " ".join(r["assessments"][0]["caveats"])


@pytest.mark.parametrize("text", [
    "web portal development for a government department",  # no look-back window: the date is not needed
    "experience of web portal development for any government client",
])
def test_no_date_needed_without_a_look_back_window(text):
    bag, ids = _dated_bag([("p1", *SOFT)])
    reading = {"attributes": [{"n": 1, "text": "web portal development", "core": True}], "summary": "s",
               "projects": [{"project": "Portal", "evidence_ids": [ids["cc.pdf"]], "work_type": "same",
                             "client_type": "govt", "shows": [1], "options_shown": {}, "reason": "r"}]}
    assert assess(text, reading, bag, window=None, bid_date=BID, years_n=None, proof=None, alts=None)["verdict"] == MEETS


@pytest.mark.parametrize("ref, fname", [
    ("IN-PCMU-SMART-488279-CS-QCBS", "Contract_2026-02-10_REF-IN-PCMU-SMART-488279-CS-QCBS.pdf"),
    ("RFP/IT/2025/0457 dated 12.03.2025", "Work order RFP-IT-2025-0457 dated 12.03.2025.pdf"),
])
def test_the_award_of_this_tender_never_counts_for_it(ref, fname):
    bag, ids = _dated_bag([("p1", "Contract", fname, "Contract for web solutions. Total contract value Rs. 3.5 crore",
                            "Total contract value Rs. 3.5 crore")])
    reading = {"attributes": [{"n": 1, "text": "web solutions", "core": True}], "summary": "s",
               "projects": [{"project": "Web solutions", "evidence_ids": [ids[fname]], "work_type": "same",
                             "client_type": "govt", "shows": [1], "options_shown": {}, "reason": "r"}]}
    r = assess("web solutions for a government department", reading, bag, window=None, bid_date=BID, years_n=None,
               proof=None, alts=None, own_ref=ref)
    assert r["verdict"] == UTV and "award of this tender itself" in " ".join(r["assessments"][0]["caveats"])


@pytest.mark.parametrize("ref", [
    "IN-PCMU-SMART-501122-CS-QCBS",  # another tender of the same programme: a genuine past award
    "RFP/12",                         # too short to be distinctive: never used
])
def test_another_tenders_award_still_counts(ref):
    fname = "Contract_2024_REF-IN-PCMU-SMART-488279-CS-QCBS.pdf"
    bag, ids = _dated_bag([("p1", "Contract", fname, "Contract for web solutions. Total contract value Rs. 3.5 crore",
                            "Total contract value Rs. 3.5 crore")])
    reading = {"attributes": [{"n": 1, "text": "web solutions", "core": True}], "summary": "s",
               "projects": [{"project": "Web solutions", "evidence_ids": [ids[fname]], "work_type": "same",
                             "client_type": "govt", "shows": [1], "options_shown": {}, "reason": "r"}]}
    r = assess("web solutions for a government department", reading, bag, window=None, bid_date=BID, years_n=None,
               proof=None, alts=None, own_ref=ref)
    base = assess("web solutions for a government department", reading, bag, window=None, bid_date=BID, years_n=None,
                  proof=None, alts=None)
    assert r["verdict"] == base["verdict"] != UTV  # award-only: Partially Meets, exactly as without the reference
    assert "award of this tender itself" not in " ".join(r["assessments"][0]["caveats"])


@pytest.mark.parametrize("quote, kinds", [
    ("4 | [Payment already made to M/s -- |Rs. 2,28,09,556/- the vendor against above said work order", {"paid"}),
    ("an amount paid of Rs. 1,20,00,000/- till date", {"paid"}),
    ("Rs. 75,00,000/- has been released. Contract value Rs. 3,10,00,000/-", {None, "value"}),
    ("Contract value Rs. 3,10,00,000/- of which payment received Rs. 2,00,00,000/-", {"value", "paid"}),
    ("The total cost of Rs. 2,05,00,000/- will be paid in three instalments", {"value"}),
    ("Order value to be paid Rs. 2,05,00,000/-", {"value"}),
])
def test_money_paid_is_not_the_value_of_the_order(quote, kinds):
    assert {k for _, k in award_amounts(quote)} == kinds


def test_only_the_money_paid_is_known_at_most_partially_meets():
    from datetime import date

    from backend.app.qualify.context import EvidenceBag
    from backend.app.qualify.experience import assess

    def run(*quotes):
        bag, ids = EvidenceBag("X"), []
        for n, (kind, q) in enumerate(quotes, 1):
            bag.items.append({"id": f"X/E{n}", "pms_doc_id": f"d{n}", "file_name": f"{n}.pdf", "document_type": kind, "page": 1, "client": "Lake Board",
                              "project_title": "Lake ERP", "extracted_by": "llm", "quote_verified": True, "fact": "f", "quote": q, "values": {"project_id": "p"}})
            ids.append(f"X/E{n}")
        r = {"attributes": [{"n": 1, "text": "ERP software developed", "core": True, "options": []}], "projects": [{
            "project": "Lake ERP", "evidence_ids": ids, "work_type": "same", "client_type": "govt", "shows": [1], "missing": [], "options_shown": {}, "reason": "r"}]}
        return assess("The bidder should have completed one ERP software project of value not less than Rs 2 crore", r, bag, window=None,
                      bid_date=date(2026, 1, 1), years_n=None, proof="Completion certificate", alts=None)
    paid = ("Completion Certificate", "ERP software work completed. Payment already made Rs. 2,28,09,556/-")
    got = run(paid)
    assert got["verdict"] == "Partially Meets" and "amount paid" in got["explanation"]
    assert run(paid, ("Work Order", "ERP software, total order value Rs. 3,10,00,000/-"))["verdict"] == "Meets"
    assert run(("Completion Certificate", "ERP software work completed. Payment already made Rs. 1,28,09,556/-"))["verdict"] == "Unable to Verify"
