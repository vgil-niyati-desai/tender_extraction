"""Only the authority changes a tender: replies in query tables, corrigendum clauses, and the dates they move."""
import datetime as dt

import pytest

from backend.app.rubric.amend import apply_changes, apply_dates
from backend.app.rubric.authority import reply_verdict, verdict
from backend.app.rubric.relations import component_spec, is_bid, mark_not_applicable, place_harvested, table_heading
from backend.tests.test_rubric_pq_completeness import Relate, row

EXPERIENCE = "The bidder must have completed three ERP related projects in the last five years."
WANTED = "The bidder must have completed three IT/ERP related projects in the last five years."


def table(reply, query=f"We request that the clause be changed to: {WANTED}", head=("S.No", "RFP clause", "Bidder's query", "Authority's reply")):
    cells = lambda tag, cs: "<tr>" + "".join(f"<{tag}>{c}</{tag}>" for c in cs) + "</tr>"  # noqa: E731
    return [("Reply.pdf", [{"file": "Reply.pdf", "page": 2, "text": "Pre-bid queries and replies\n<table>" + cells("th", head) + cells("td", ("1", "3.1 " + EXPERIENCE, query, reply)) + "</table>"}])]


def change(**k):
    return {"source_file": "Reply.pdf", "clause_ref": "3.1", "before": "ERP related", "after": "IT/ERP related", "impact": "eligibility", "page": "p.2", **k}


def applied(c, amendments):
    r = {"pq_criteria": [row("PQ-1", EXPERIENCE, sl="3.1", cat="experience_similar_works")], "corrigenda_changes": [c]}
    n = apply_changes(r, amendments)
    return n, r["pq_criteria"][0], c


@pytest.mark.parametrize("reply", [
    "As per RFP", "As per RFP terms and conditions.", "No change", "No change in the RFP clause.", "Request not accepted", "Not agreed.", "Please refer RFP", "Kindly refer clause 3.1 of the RFP document",
    "RFP conditions prevail", "Tender conditions shall prevail.", "", "-", "The clause remains the same", "Bidder to comply with the RFP", "The request cannot be considered", "Noted",
    "It is clarified that ERP includes finance and payroll modules.", "The RFP is self-explanatory", "The eligibility criteria will not be revised",
])
def test_a_query_the_authority_does_not_accept_changes_nothing(reply):
    n, r, c = applied(change(), table(reply))
    assert n == 0 and r["requirement"] == EXPERIENCE and "amended_by" not in r and "requirement_before" not in r
    assert c.get("not_a_change")


@pytest.mark.parametrize("reply", [
    "Accepted", "Agreed.", "Accepted. The clause may be read as IT/ERP related projects.", "Revised as: three IT/ERP related projects", "The clause is amended accordingly",
    "As per RFP. However the clause is revised to IT/ERP related projects.", "May be read as IT/ERP related", "The bidder must have completed three IT/ERP related projects in the last five years.",
])
def test_a_request_the_authority_accepts_reaches_the_judged_text(reply):
    n, r, _ = applied(change(), table(reply))
    assert n == 1 and "three IT/ERP related projects" in r["requirement"] and r["requirement_before"] == EXPERIENCE


def test_when_the_speaker_is_not_clear_the_text_stays_and_a_person_is_asked():
    text = f"Pre-bid queries\nBidder query: {WANTED}\nThe matter was discussed at length in the meeting with all bidders."
    n, r, c = applied(change(after=WANTED, before=EXPERIENCE), [("Reply.pdf", [{"file": "Reply.pdf", "page": 1, "text": text}])])
    assert n == 0 and r["requirement"] == EXPERIENCE and r["needs_review"] and r["amendment_text"] == WANTED and c["speaker"] == "unclear"
    n, r, _ = applied(change(), table("To be discussed"))
    assert n == 0 and r["requirement"] == EXPERIENCE and r["needs_review"]


def test_a_clarification_that_prints_new_text_is_listed_but_rewrites_nothing():
    n, r, c = applied(change(), table("It is clarified that IT/ERP related projects are meant."))
    assert n == 0 and r["requirement"] == EXPERIENCE and r["needs_review"] and "not_a_change" not in c


def test_a_reply_in_running_text_is_read_as_the_reply_to_its_query():
    page = lambda reply: [{"page": 1, "text": f"Pre-bid queries and replies\nQuery 4: please change to IT/ERP related projects.\nReply: {reply}\nQuery 5: is EMD exempted?\nReply: Accepted"}]  # noqa: E731
    assert verdict(change(), page("As per RFP")) == "no" and verdict(change(), page("Accepted, clause revised")) == "yes"


def test_a_corrigendum_clause_and_an_existing_amended_table_are_the_authoritys_word():
    assert verdict(change(after=WANTED), [{"page": 1, "text": f"CORRIGENDUM 1\nClause 3.1 shall be read as: {WANTED}"}]) == "yes"
    t = table("<b></b>")[0][1][0]
    t["text"] = f"<table><tr><th>Clause</th><th>Existing</th><th>Amended</th></tr><tr><td>3.1</td><td>{EXPERIENCE}</td><td>{WANTED}</td></tr></table>"
    assert verdict(change(after=WANTED, before=EXPERIENCE), [t]) == "yes"
    t["text"] = t["text"].replace(f"<td>{WANTED}</td>", "<td>No change</td>")
    assert verdict(change(after=WANTED, before=EXPERIENCE), [t]) == "no"


@pytest.mark.parametrize("reply,want", [("No change", "no"), ("", "no"), ("Not accepted", "no"), ("Shall be read as 5 years", "yes"), ("Date extended to 31-08-2026", "yes"), ("will be examined", "unclear")])
def test_reply_wordings(reply, want):
    assert reply_verdict(reply) == want


# dates ---------------------------------------------------------------------------------------------------------------

D = lambda s: dt.datetime.strptime(s, "%d-%m-%Y").date()  # noqa: E731


def dates(changes, meta, base=("21-08-2026",), names=("C1.pdf", "C2.pdf")):
    r = {"tender_meta": meta, "corrigenda_changes": [{"impact": "date", "source_file": "C1.pdf", **c} for c in changes]}
    apply_dates(r, list(names), {"submission": [D(x) for x in base], "opening": []})
    return r["tender_meta"]


def test_the_final_date_is_the_last_amendments_and_the_original_is_kept():
    first = {"clause_ref": "Bid submission end date", "before": "21-08-2026", "after": "31-08-2026"}
    m = dates([first], {"original_submission_date": "21-08-2026", "final_submission_date": "21-08-2026"})
    assert (m["original_submission_date"], m["final_submission_date"]) == ("21-08-2026", "31-08-2026")
    second = {"source_file": "C2.pdf", "clause_ref": "Last date of submission", "before": "31-08-2026", "after": "07-09-2026"}
    m = dates([second, first], {"original_submission_date": "21-08-2026", "final_submission_date": "31-08-2026"})
    assert m["final_submission_date"] == "07-09-2026"


def test_an_original_date_overwritten_by_the_amended_one_is_put_back():
    c = {"clause_ref": "Bid submission end date", "before": "21-08-2026", "after": "31-08-2026"}
    m = dates([c], {"original_submission_date": "31-08-2026", "final_submission_date": "31-08-2026"})
    assert m["original_submission_date"] == "21.08.2026" and m["original_submission_date_by_model"] == "31-08-2026"


@pytest.mark.parametrize("c", [
    {"clause_ref": "Bid submission", "before": "21-08-2026", "after": "10-09-2026", "not_a_change": "query"},
    {"clause_ref": "Bid submission", "before": "21-08-2026", "after": "10-09-2026", "speaker": "unclear"},
    {"clause_ref": "Pre-bid meeting", "before": "01-08-2026", "after": "10-09-2026"},
    {"clause_ref": "Bid validity", "before": "21-08-2026", "after": "10-09-2026"},
    {"clause_ref": "Technical bid opening", "before": "22-08-2026", "after": "10-09-2026"},
])
def test_a_refused_request_or_another_date_does_not_move_the_deadline(c):
    m = dates([c], {"original_submission_date": "21-08-2026", "final_submission_date": "21-08-2026"})
    assert (m["original_submission_date"], m["final_submission_date"]) == ("21-08-2026", "21-08-2026")


# the other findings ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,head", [
    ("3. PRE-QUALIFICATION (PQ) / ELIGIBILITY CRITERIA The bidder shall meet the following. SNo. Basic Requirement Specific Requirements Documents Required Legal Entity. 10.00 Crores.", True),
    ("S.No. Eligibility Criteria Documents Required", True),
    ("Sl. No. Criteria Documents Required 1 The bidder should have an average turnover of Rs 5 crore. CA certificate", False),
    ("The bidder shall submit the documents required as proof of the eligibility criteria.", False),
])
def test_a_table_head_is_no_condition(text, head):
    assert table_heading(row("PQ-1", text)) is head
    rows, info = place_harvested([], [dict(row(None, text), harvested=True)], Relate(), None)
    assert bool(rows) is not head and info["table_headings"] == int(head)


@pytest.mark.parametrize("text,spec", [
    ("The database should be certified at EAL4", True), ("All servers must have redundant power supplies.", True),
    ("The bidder should be certified at CMMI Level 5", False), ("The proposed data centre should be certified as Tier III", False),
    ("The proposed software should have undergone a security audit by an empanelled agency", False), ("The firewall OEM should be in the leaders quadrant", False),
])
def test_a_property_of_a_component_is_no_bidder_condition(text, spec):
    assert component_spec(row("PQ-1", text)) is spec


def test_a_condition_for_a_case_the_tender_rules_out_is_not_applicable():
    ban = row("PQ-1", "Consortium or joint venture is not permitted.", cat="jv_consortium")
    jv = row("PQ-2", "Joint ventures, where permitted, shall submit the agreement signed by all members.", cat="jv_consortium")
    goods = row("PQ-3", "In case of procurement of goods, the bidder must be the manufacturer or its authorised dealer.", cat="oem_authorization")
    services = {"title": "Selection of agency for development and maintenance of an e-governance portal"}
    r = {"tender_meta": services, "pq_criteria": [dict(ban), dict(jv), dict(goods)]}
    assert mark_not_applicable(r) == 2 and [x["status"] for x in r["pq_criteria"]] == ["active", "not_applicable", "not_applicable"]
    assert "PQ-1" in r["pq_criteria"][1]["applies_if"]
    # the tender does not decide it: the rows stay live and say when they apply
    r = {"tender_meta": {"title": "Supply of goods and services"}, "pq_criteria": [dict(jv), dict(goods)]}
    assert mark_not_applicable(r) == 0 and all(is_bid(x) and x["applies_if"] for x in r["pq_criteria"])


def test_sub_contracted_experience_is_a_counting_rule_and_stays_with_its_condition():
    from backend.app.rubric.separate import separate_rows
    text = "The bidder must have completed three similar projects in five years. Subcontracted projects will not be considered. Projects executed as a joint venture shall not be counted as experience."
    assert separate_rows([row("PQ-1", text, sl="Intro")])[1] == 0
    out, _ = separate_rows([row("PQ-1", "The bidder must have completed three similar projects. Sub-contracting is not permitted.", sl="Intro")])
    assert [r["title"] for r in out] == ["Experience", "No sub-contracting"]


@pytest.mark.parametrize("stage", ["bid", "submission"])
def test_no_link_with_the_consultant_who_prepared_the_bid_keeps_its_row(stage):
    coi = row("PQ-1", "The bidder shall not have a conflict of interest with the authority.", cat="conflict_of_interest")
    text = "The bidder must not be associated, directly or indirectly, with the consultant who prepared the design and specifications of this bid."
    rows, _ = place_harvested([coi], [dict(row(None, text, "p.7", "4.4", "conflict_of_interest"), harvested=True, stage=stage)],
                              Relate({"The bidder must not": ("same", "conflict of interest with", "same")}), None)
    assert any("consultant" in r["requirement"] and is_bid(r) for r in rows)


@pytest.mark.parametrize("text,fact", [
    ("5. We have paid all taxes and statutory dues up to the last financial year.", True), ("The firm has duly filed its GST returns for three years.", True),
    ("The authority has paid the tax on the last invoice.", False),
])
def test_taxes_paid_is_a_declared_fact(text, fact):
    from backend.app.rubric.harvest import bid_by_wording, left_out
    assert bid_by_wording(text) is fact
    assert not fact or left_out("1. We are not blacklisted.\n" + text, ["1. We are not blacklisted."])


def test_a_declared_fact_the_reader_skips_twice_still_gets_its_row():
    import json
    from types import SimpleNamespace

    from backend.app.rubric.harvest import harvest

    form = ("7. Self declaration by the bidder. We hereby declare that we have not been blacklisted by any government department in India. "
            "We have paid all taxes and statutory dues up to the last financial year. ") + "The declaration is made for the purpose of this tender only. " * 45

    class GW:
        def chat(self, **kw):
            user = kw["messages"][1]["content"]
            if kw["purpose"] == "rubric_harvest_classify":
                return SimpleNamespace(content=json.dumps({"bid": [f"C{k}" for k in range(1, 20)]}), finish_reason="stop")
            rows = [{"rfp_sl_no": "7", "title": "Non-blacklisting", "start": "We hereby declare that we have", "end": "any government department in India", "stage": "bid"}] if "blacklisted" in user else []
            return SimpleNamespace(content=json.dumps({"pq_criteria": rows}), finish_reason="stop")

    h = harvest([{"file": "f.pdf", "page": 1, "text": form}], GW(), None)
    assert any("paid all taxes" in r["requirement"] for r in h.rows)


HEAD = ["Sr No", "Section", "Details", "Clarification Required", "Remarks by Committee"]


@pytest.mark.parametrize("cells,want", [
    (["7", "3.1", EXPERIENCE, "We request you to allow IT/ERP related projects", "Accepted", "", ""], "yes"),  # spare empty columns
    (["7", "3.1", EXPERIENCE, "We request you to allow IT/ERP related projects", "", "", ""], "no"),  # nothing after the query
    (["7", "3.1", EXPERIENCE, "We request you to allow IT/ERP related projects", "Kindly refer the RFP document", ""], "no"),
    (["7", "", "3.1", EXPERIENCE, "We request you to allow IT/ERP related projects", "", "As per RFP"], "no"),
    (["7", "3.1", EXPERIENCE, "We request you to allow IT/ERP related projects", "Revised"], "yes"),
])
@pytest.mark.parametrize("header", [HEAD, None])
def test_the_reply_is_found_whatever_empty_columns_the_table_has(cells, want, header):
    from backend.app.rubric.authority import row_verdict
    assert row_verdict(cells, header, "ERP related", "IT/ERP related") == want


def test_the_original_date_is_found_in_the_amendment_when_the_uploaded_rfp_is_the_revised_one():
    c = {"clause_ref": "Submission deadline", "before": None, "after": "06-10-2025, 5:00 PM"}
    r = {"tender_meta": {"original_submission_date": "06-10-2025", "final_submission_date": "06-10-2025"}, "corrigenda_changes": [{"impact": "date", "source_file": "C1.pdf", **c}]}
    apply_dates(r, ["C1.pdf", "C2.pdf"], {"submission": []}, {"submission": [D("25-09-2025"), D("06-10-2025")]})
    assert r["tender_meta"]["original_submission_date"] == "25.09.2025" and r["tender_meta"]["final_submission_date"] == "06-10-2025"
    # two older dates: which one it was is not decided
    r["tender_meta"]["original_submission_date"] = "06-10-2025"
    apply_dates(r, ["C1.pdf"], {"submission": []}, {"submission": [D("25-09-2025"), D("20-09-2025")]})
    assert r["tender_meta"]["original_submission_date"] == "06-10-2025"


def test_new_text_in_a_long_reply_is_not_refused_for_an_as_per_in_passing():
    reply = "It is clarified that the selected bidder shall provide a performance guarantee equivalent to 3% of the contract value, as per the terms of the RFP."
    assert reply_verdict(reply, "", "equivalent to 3% of the contract value") == "unclear"
    assert reply_verdict("As per the terms of the RFP the bidder shall submit all the documents listed there and no other papers.", "ERP related", "IT/ERP related") == "no"
