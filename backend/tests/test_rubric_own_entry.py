"""Conditions that were read but did not end as one complete entry: cut at a repeated phrase, hidden in another row, without the value
they point at, without the sentence that announces them, or with text of a neighbour, a form or a page footer in them."""
import json
from types import SimpleNamespace

import pytest

from backend.app.rubric import extract as X
from backend.app.rubric import harvest as H
from backend.app.rubric.fact_enrich import place_facts
from backend.app.rubric.gateway import RETRYABLE, GatewayError
from backend.app.rubric.harvest import Clause, cut_text, one_row_per_list, page_furniture, strip_signature, with_its_lead, without_furniture, without_running_lines
from backend.app.rubric.marks import minimum_in_each
from backend.app.rubric.pointers import fields, follow_pointers
from backend.app.settings import settings
from backend.app.rubric.relations import bare_paper, completes, contract_representation, earns_marks, hidden_thresholds, in_eligibility_list, lift_conditions, nothing_lost, only_who_signs, relate_rows, other_subject, place_harvested, same_matter, settle, signatory_authority, split_records, subject, vanishing_thresholds, withdrawing_this_bid, years_beside_works


def row(rid, text, **k):
    return {"id": rid, "title": k.pop("title", "x"), "requirement": text, "stage": "bid", **k}


# the fact audit ---------------------------------------------------------------------------------------------------------


def test_the_audit_completes_a_condition_cut_in_its_list():
    page = "4.2 The agency shall run a data centre with: 4.2.1 two power feeds 4.2.2 a fire alarm in every hall 4.3 The agency shall own a depot."
    r = row("PQ-1", "The agency shall run a data centre with: 4.2.1 two power feeds", rfp_sl_no="4.2")
    text, proof, dropped = place_facts("4.2.2 a fire alarm in every hall", r, [r], page)
    assert (text, proof, dropped) == ("4.2.2 a fire alarm in every hall", "", [])


def test_the_audit_adds_the_definition_of_a_term_the_row_uses():
    page = ("The bidder shall have a Working Capital Surplus of Rs. 2 crore. 7.4 Working Capital Surplus shall mean current assets less current "
            "liabilities. For example, a firm with assets of 9 and liabilities of 5 has 4. The bidder shall maintain an office in the State.")
    r = row("PQ-1", "The bidder shall have a Working Capital Surplus of Rs. 2 crore.")
    text, _, dropped = place_facts("Working Capital Surplus shall mean current assets less current liabilities. For example, a firm with assets of 9 and "
                                   "liabilities of 5 has 4. The bidder shall maintain an office in the State.", r, [r], page)
    assert text.startswith("Working Capital Surplus shall mean") and "has 4." in text
    assert dropped == ["The bidder shall maintain an office in the State."]  # the next clause: a row of its own or none


def test_the_audit_puts_papers_with_the_proof_and_leaves_letter_heads_out():
    page = "Net worth shall be positive. Certificate signed by the statutory auditor. Ref. No. ________ Subject: Submission of net worth. "
    r = row("PQ-1", "Net worth shall be positive.")
    text, proof, dropped = place_facts("Certificate signed by the statutory auditor. Ref. No. ________ Subject: Submission of net worth.", r, [r], page)
    assert text == "" and proof == "Certificate signed by the statutory auditor" and len(dropped) == 1


def test_a_row_cut_by_code_gets_nothing_back():
    page = "Offers are refused in these cases: a) a contract abandoned b) a partner convicted"
    r = row("PQ-1", "Offers are refused in these cases: a contract abandoned", split_by_code=True)
    assert place_facts("b) a partner convicted", r, [r], page)[0] == ""


def test_the_audit_does_not_repeat_what_another_row_holds_as_a_version():
    page = "The firm shall have 40 engineers on its rolls. Joint bids of two or more firms are not accepted by the authority."
    a = row("PQ-1", "The firm shall have 40 engineers on its rolls.")
    b = row("PQ-2", "No joint bids", variants=[{"text": "Joint bids of two or more firms are not accepted by the authority."}])
    assert place_facts("Joint bids of two or more firms are not accepted by the authority.", a, [a, b], page)[0] == ""


# passages ---------------------------------------------------------------------------------------------------------------


CHOICES = ("4. The firm shall have finished in five years: 1. Four jobs of 30% of the tender value; or 2. Two jobs of 45% of the tender value; or "
           "3. One job of 70% of the tender value. 5. The firm shall own a depot of 10% of the tender value.")


def test_a_passage_runs_to_the_last_of_the_choices():
    got = cut_text(CHOICES, "The firm shall have finished", "of the tender value")
    assert got.endswith("One job of 70% of the tender value.")


def test_a_passage_never_runs_on_without_an_or():
    text = "Firm A shall have 3 jobs of the tender value. Firm B shall have 9 jobs of the tender value."
    assert cut_text(text, "Firm A shall have", "of the tender value") == "Firm A shall have 3 jobs of the tender value."
    assert cut_text(CHOICES, "The firm shall have finished", "of the tender value", ["Two jobs of 45%"]).endswith("30% of the tender value;")


def test_a_list_given_as_growing_pieces_is_one_row():
    text = "8.3 Licences required: 8.3.1 Trade licence 8.3.2 Labour licence 8.3.3 Fire clearance"
    c = Clause("8.3", "t.pdf", [4], text)
    rows = [{"rfp_sl_no": f"8.3.{n}", "title": t, "start": "Licences required", "end": t}
            for n, t in enumerate(("Trade licence", "Labour licence", "Fire clearance"), 1)]
    left = one_row_per_list(rows, [c])
    assert [(r["end"], r["title"], r["rfp_sl_no"]) for r in left] == [("Fire clearance", "Licences required", "8.3")]


def test_two_conditions_that_open_alike_stay_two_rows():
    text = "6.1 The firm shall have a depot. The firm shall have 30 trucks."
    c = Clause("6.1", "t.pdf", [4], text)
    rows = [{"title": "a", "start": "The firm shall have a depot", "end": "a depot"}, {"title": "b", "start": "The firm shall have 30 trucks", "end": "30 trucks"}]
    assert len(one_row_per_list(rows, [c])) == 2


def test_a_ground_gets_the_sentence_of_its_own_clause():
    clause = "7.9 Exclusion\nThe Board may disqualify a tenderer in any of these\nsituations:\n- Late delivery of the bid\n- Record of poor performance in earlier contracts"
    r = with_its_lead(row("PQ-1", "Record of poor performance in earlier contracts", clause_text=clause, stage="submission"))
    assert r["requirement"].startswith("The Board may disqualify a tenderer in any of these situations:") and r["stage"] == "bid"
    late = with_its_lead(row("PQ-2", "Late delivery of the bid", clause_text=clause, stage="submission"))
    assert late["requirement"] == "The Board may disqualify a tenderer in any of these situations: Late delivery of the bid" and late["stage"] == "submission"  # still a formality


def test_the_footer_between_two_halves_of_a_passage_is_left_out():
    pages = [{"file": "t.pdf", "page": n, "text": f"text of page {n}\nState Board | Tender for Buses\nPage {n} of 9"} for n in range(1, 10)]
    f = page_furniture(pages)["t.pdf"]
    assert without_furniture("The firm shall have run\nState Board | Tender for Buses\nPage 3 of 9\n40 buses", f) == "The firm shall have run\n40 buses"


def test_a_short_running_line_can_be_the_end_of_a_sentence():
    pages = [{"file": "t.pdf", "page": n, "text": f"Tender for Buses\nState Transport Board.\nmatter {n} a\nmatter b\nmatter c\nmatter d"} for n in range(1, 10)]
    f = page_furniture(pages)["t.pdf"]
    assert without_furniture("Experience with\nState Transport Board.\nis needed", f) == "Experience with\nState Transport Board.\nis needed"


def test_a_signature_line_with_a_department_is_a_signature():
    assert strip_signature("We have more than 40 drivers on our rolls. Authorised Signatory/Personnel branch: Name of").strip() == "We have more than 40 drivers on our rolls."
    assert strip_signature("Our meters follow the State code Place: Date: Authorised Signatory\u2019s Name and Seal").strip() == "Our meters follow the State code"


# whose experience -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["Experience in the rollout of billing software in 15 utilities", "Minimum 6 years of experience in running call centres", "Past experience of similar work"])
def test_experience_named_without_a_party_is_the_bidders(text):
    assert subject(text) == "bidder" and other_subject(text, "The offered software should be running in 15 utilities")


def test_the_products_own_record_is_not_the_bidders():
    assert subject("The offered platform should have been in use for 3 years") == "product"


# values printed elsewhere ------------------------------------------------------------------------------------------------


FIELDS = [{"file": "bid.pdf", "page": 1, "text": "Bid Validity\n90 (Days)\nMinimum Average Annual Turnover of the bidder\n820 Lakh (s)\nYears of Past Experience Required for similar service\n4 Year (s)\nYes"},
          {"file": "bid.pdf", "page": 3, "text": "terms"}]


def test_a_condition_gets_the_value_it_points_at():
    a = row("PQ-1", "The bidder must have experience of similar service for the number of years as indicated above in bid document.")
    b = row("PQ-2", "Years of Past Experience Required for similar service 4 Year (s)")
    c = row("PQ-3", "The average annual turnover of the bidder during the last three years should be as indicated above in the bid document.")
    rows, n = follow_pointers([a, b, c], FIELDS)
    assert n == 2 and [r["id"] for r in rows] == ["PQ-1", "PQ-3"]
    assert rows[0]["requirement"].endswith("4 Year (s)") and rows[1]["requirement"].endswith("820 Lakh (s)")
    assert rows[0]["parts"][-1]["rfp_page"] == "p.1"
    assert follow_pointers(rows, FIELDS)[1] == 0  # once


def test_a_pointer_without_a_certain_value_says_so_and_never_takes_another_partys():
    a = row("PQ-1", "The OEM should have a turnover as mentioned above.")  # only the bidder's turnover is printed
    out = follow_pointers([a], FIELDS)[0][0]
    assert "value not found" in out["requirement"] and out["needs_review"] and "820" not in out["requirement"]
    assert follow_pointers([out], FIELDS)[0][0]["requirement"] == out["requirement"]  # said once
    for fine in ("The bidder shall enclose the papers as listed and specified below.", "The turnover shall be Rs. 4 crore as specified above."):
        assert follow_pointers([row("PQ-2", fine)], FIELDS)[0][0].get("needs_review") is None


def test_values_beside_their_label_are_fields():
    page = [{"file": "n.pdf", "page": 1, "text": "Tender Cost: Rs. 9.00 Crore\nShare of Local Material Required | 45%\nYears of Experience Required for Similar Works | 6 Year(s)\nThe work shall end in 9 months"}]
    assert [(f["kind"], f["value"]) for f in fields(page)] == [("money", "Rs. 9.00 Crore"), ("%", "45%"), ("year", "6 Year(s)")]
    out, n = follow_pointers([row("PQ-1", "The firm shall use local material of the percentage as given above.")], page)
    assert n == 1 and out[0]["requirement"].endswith("45%")


# a pass mark for every head ----------------------------------------------------------------------------------------------


def test_a_pass_mark_in_each_head_reaches_the_category_minimums():
    tq = [{"id": f"TQ-{n}", "rfp_sl_no": s, "title": s} for n, s in enumerate(("I. 1", "A", "B-1", "B-2"))][1:]
    r = {"evaluation_method": {}, "tq_criteria": tq}
    got = minimum_in_each(r, [{"page": 8, "text": "Bidders must score at least 55% marks in\neach of the evaluation criteria."}])
    assert [(g["criterion_ids"], g["min_percent"]) for g in got] == [(["TQ-1"], 55.0), (["TQ-2", "TQ-3"], 55.0)]
    r = {"evaluation_method": {}, "tq_criteria": tq}
    assert minimum_in_each(r, [{"page": 8, "text": "Bidders must score at least 55% marks overall. Minimum 40% share in each project."}]) == []


# the server fails --------------------------------------------------------------------------------------------------------


def test_a_server_that_fails_does_not_end_the_run(monkeypatch):
    assert 520 in RETRYABLE
    calls = []

    def call(self, purpose, section, think, max_tokens, user, images=None, detail=None, model_override=None):
        calls.append(purpose)
        if len(calls) == 1:
            raise GatewayError("http_520", "LLMThing returned HTTP 520.", 520)
        return {"pq_criteria": [{"id": "PQ-1"}]}
    monkeypatch.setattr(X.Session, "call", call)
    cfg = type("C", (), {"rubric_first_think": False, "rubric_max_tokens": 1, "rubric_retry_max_tokens": 1})()
    assert X.Session(None, cfg, 6).first_with_fallback("pq", "text")["pq_criteria"] and len(calls) == 2


def test_a_text_too_long_for_the_strong_model_goes_to_the_other():
    asked = []

    class GW:
        def chat(self, **k):
            asked.append(k["model"])
            if len(asked) == 1:
                raise GatewayError("http_400", "This model's maximum context length is 32768 tokens", 400)
            return type("R", (), {"content": "{}", "reasoning": "", "finish_reason": "stop", "telemetry": {}})()
    X.Session(GW(), None, 6).call("rubric_extract", "pq", False, 10, "text")
    assert asked == [X.RUBRIC_STRONG_MODEL, X.RUBRIC_MODEL]


# stages that changed from run to run --------------------------------------------------------------------------------------


def test_what_the_draft_contract_makes_the_winner_say_is_no_bid_condition():
    text = ("12. Warranties. The Operator represents and warrants to the Board that: (a) it has the means to run the depots under this Agreement; (b) it is "
            "skilled in running depots; (c) this Agreement binds it. This Agreement is governed by the laws of India.")
    pages = {("t.pdf", 70): text, ("t.pdf", 9): "The bidder shall be skilled in running depots."}
    r = row("PQ-H1", "it is skilled in running depots;", rfp_page="t.pdf p.70", source_file="t.pdf")
    assert contract_representation(r, pages)
    assert not contract_representation(dict(r, rfp_page="t.pdf p.9"), pages)
    assert not contract_representation(dict(r, requirement="The bidder is skilled in running depots."), pages)


def test_a_conduct_rule_inside_a_formality_becomes_a_condition():
    r = row("PQ-H1", "Disputes shall go to the courts of the State. Any fraudulent practice shall lead to disqualification of the bidder.", stage="submission", harvested=True)
    a, b = lift_conditions([r])
    assert a["stage"] == "submission" and a["requirement"] == "Disputes shall go to the courts of the State."
    assert b["stage"] == "bid" and b["requirement"].startswith("Any fraudulent practice")
    alone = row("PQ-H2", "Disputes shall go to the courts of the State. The bid shall be typed.", stage="submission", harvested=True)
    assert lift_conditions([alone]) == [alone]


def test_two_lists_of_certificates_are_two_conditions():
    a = row("PQ-H1", "Licences to hold: ISO 22301 and SOC 2", category="certification")
    b = row("PQ-2", "The firm must hold ISO 9001 or CMMI.", category="certification")
    assert settle(a, b, "version", False, "")[0] == "different"
    c = row("PQ-H3", "The firm must hold a valid ISO 9001 or CMMI certificate issued before 2024.", category="certification")
    assert settle(c, b, "version", True, "")[0] == "version"


def test_a_promise_of_secrecy_does_not_hide_the_declared_fact():
    r = row("PQ-H1", "We shall keep all information confidential. We also confirm that we have not been blacklisted by any State body.", harvested=True)
    assert [x["requirement"] for x in lift_conditions([r])] == ["We also confirm that we have not been blacklisted by any State body."]


@pytest.mark.parametrize("a,b,one", [
    ("The operator must be licensed by the clearing house and give a leased line to it", "The software should be linked to the clearing house in 4 depots at least", False),
    ("The bidder must name its closest help desk, with contact persons and response times", "The bidder must open a local office in Goa within a month of the order", False),
    ("We declare that no Government body has debarred us", "The firm should not be blacklisted by a State or by a public undertaking on the day of the bid", True),
    ("Average yearly turnover of 4 crore in the last three years", "Turnover certificate: at least 5 crore a year for 2 years", True),
    ("The software must be running in two banks of class A", "The software must be running in three banks with 9 branches and in two banks of class A", True)])
def test_what_can_be_a_version_of_what(a, b, one):
    assert same_matter(a, b) is one


def test_a_footer_is_also_left_out_of_a_text_on_one_line():
    f = {"state board | tender for the supply of forty city buses", "page # of #", "bus depot."}
    t = "The firm shall have run State Board | Tender for the supply of forty city buses Page 3 of 9 40 buses from a bus depot."
    assert without_running_lines(t, f) == "The firm shall have run 40 buses from a bus depot."
    assert without_running_lines("The firm shall 12 | P a g e own a depot", set()) == "The firm shall own a depot"
    assert without_running_lines("See page 3 of the annexure", f) == "See page 3 of the annexure"


def test_a_paper_that_does_not_say_what_it_declares_is_a_formality():
    assert bare_paper(row("PQ-H1", "Tenderer shall furnish an affidavit on stamp paper in the prescribed format"))
    assert not bare_paper(row("PQ-H1", "Tenderer shall furnish an affidavit of non-blacklisting in the prescribed format"))
    assert not bare_paper(row("PQ-H1", "Tenderer shall furnish an affidavit that no case is pending, as per Annexure 4"))


def test_the_stage_of_a_row_does_not_depend_on_its_neighbours():
    asked = []

    class GW:
        def chat(self, **k):
            asked.append(k["messages"][-1]["content"].split("ROWS:")[-1])
            return type("R", (), {"content": '{"bid": ["R1"]}', "reasoning": "", "finish_reason": "stop", "telemetry": {}, "usage": {}})()
    rows = [row(f"PQ-H{n}", f"The firm shall own {n} trucks.", harvested=True) for n in (3, 4)]
    H.verify_new_rows(rows, GW(), settings)
    assert len(asked) == 2 and all(t.count("The firm shall own") == 1 for t in asked)


# a row never runs over the next numbered row ------------------------------------------------------------------------------

TABLE = """Minimum Criteria
Particulars
Proof
{p} 1
Legal Status
The agency shall be a company registered in India for five years.
Registration certificate
{p} 2
Past Work
The agency shall have built two web portals for a State body, each
worth Rs. 1 crore, in the last five years, and one of them shall still be in
use on the day of the bid.
Work order and completion letter
{p} 3
Staff Strength
The agency shall have 40 engineers on its rolls.
Letter of the head of personnel
{p} 4
Quality Papers
The agency shall hold ISO 9001 and ISO 27001.
Copies of the valid papers"""
FIRST_HALF = "The agency shall have built two web portals for a State body, each\nworth Rs. 1 crore, in the last five years"


@pytest.mark.parametrize("p", ["PQ", "EC-", "Cr."])
def test_a_passage_with_a_misquoted_end_stops_at_the_next_row(p):
    got = cut_text(TABLE.format(p=p), "The agency shall have built two web portals", "words that are not printed")
    assert got.endswith("Work order and completion letter") and "Staff Strength" not in got


def test_a_passage_quoted_over_two_rows_stops_at_the_next_row():
    got = cut_text(TABLE.format(p="PQ"), "The agency shall have built two web portals", "Letter of the head of personnel")
    assert got.endswith("Work order and completion letter")


def test_what_is_left_of_a_row_is_its_whole_sentence_without_the_next_rows_name():
    text = TABLE.format(p="PQ")
    gaps = H.left_out(text, ["The agency shall be a company registered in India for five years.", FIRST_HALF,
                             "The agency shall have 40 engineers on its rolls.", "The agency shall hold ISO 9001 and ISO 27001."], "Minimum Criteria")
    assert len(gaps) == 1 and gaps[0].startswith("The agency shall have built two web portals") and "in\nuse on the day of the bid." in gaps[0]
    assert "Staff Strength" not in gaps[0] and "Copies of the valid papers" not in gaps[0]


def test_a_sentence_read_to_its_end_completes_the_row_instead_of_adding_one():
    whole = " ".join(TABLE.format(p="PQ").split("Past Work\n")[1].split("\nWork order")[0].split())
    out, stats = relate_rows([row("PQ-4", " ".join(FIRST_HALF.split()))], [row("PQ-H9", whole)], None, None)
    assert [r["id"] for r in out] == ["PQ-4"] and out[0]["requirement"] == whole and stats["completed"] == 1
    assert not completes("The agency shall have 40 engineers on its rolls. The agency shall own a depot.", "The agency shall have 40 engineers on its rolls.")


def test_standards_and_lists_of_forms_are_no_rows_of_a_table():
    assert H.row_marks("The firm shall hold:\nISO 9001\nISO 27001\nSOC 1\nSOC 2\nSOC 3\nForm 1 letter\nForm 2 bid\nForm 3 price") == []
    assert len(H.row_marks(TABLE.format(p="TQ"))) == 4


# found in the fresh runs -------------------------------------------------------------------------------------------------


def test_years_of_experience_are_not_the_works_done_in_years():
    years = "The tenderer must have experience for number of years as shown above of the same type of service. Years of Experience Required: 4 Year (s)"
    works = "The tenderer should have finished in the last four years: a) One (01) similar work of value not less than Rs. 9 crore or b) two works of 5 crore each"
    a, b = row("PQ-H1", years, category="experience_similar_works"), row("PQ-2", works, category="experience_similar_works")
    assert years_beside_works(years, works) and settle(a, b, "same", False, "")[0] == "different"
    assert not years_beside_works("Minimum 6 years of experience in running depots", "At least six years experience of depots")


def test_a_share_is_read_with_what_it_is_a_share_of():
    text = "The firm shall have done one work of 60% (sixty percent) of the tender\nvalue. The firm shall own a depot."
    assert cut_text(text, "The firm shall have done", "60% (sixty percent)").endswith("of the tender\nvalue.")
    assert cut_text("Turnover of Rs. 9 crore (nine)\nAuditor's certificate.", "Turnover of", "crore (nine)") == "Turnover of Rs. 9 crore (nine)"


def test_an_abbreviation_does_not_end_the_declared_fact():
    r = row("PQ-H1", "We shall keep the papers confidential. We confirm that we have not been blacklisted by any Govt. Department or by any bank.", harvested=True)
    assert [x["requirement"] for x in lift_conditions([r])] == ["We confirm that we have not been blacklisted by any Govt. Department or by any bank."]


# grounds whose sentence stands in the enclosing clause ---------------------------------------------------------------------


GROUNDS = """9 REFUSAL OF OFFERS
Apart from other terms, offers may be rejected on the following grounds:
9.1 General
i.
Offers sent by fax
ii.
Offers without power of attorney or other proof of the authority of the signatory
iii.
Record of poor performance, such as works abandoned, in the last four years
9.2 Price
i.
Offers with prices in the technical part
10 PAYMENT
10.1 Bills are paid in a month."""


def test_a_part_of_a_clause_knows_the_sentence_that_announces_it():
    c = {x.id: x for x in H.segment([{"file": "t.pdf", "page": 4, "text": GROUNDS}])}
    assert c["9.1"].announced == "Apart from other terms, offers may be rejected on the following grounds:" == c["9.2"].announced or c["9.1"].announced.endswith("on the following grounds:")
    assert c["10.1"].announced == ""


def test_grounds_under_the_enclosing_clause_become_conditions():
    said = "offers may be rejected on the following grounds:"
    whole = row("PQ-H1", "9.1 General i. Offers sent by fax ii. Offers without power of attorney or other proof of the authority of the signatory "
                         "iii. Record of poor performance, such as works abandoned, in the last four years", stage="submission", _announced=said, harvested=True)
    out = H.split_grounds([with_its_lead(whole)])
    assert [(r["title"], r["stage"]) for r in out] == [("Authority of the signatory", "submission"), ("x", "submission"), ("No record of poor performance or abandoned work", "bid")]
    assert all(r["requirement"].startswith(said) for r in out)
    one = with_its_lead(row("PQ-H2", "Record of poor performance, such as works abandoned, in the last four years", stage="submission", _announced=said))
    assert one["stage"] == "bid" and one["requirement"].startswith(said)
    fax = with_its_lead(row("PQ-H3", "Offers sent by fax", stage="submission", _announced=said))
    assert fax["stage"] == "submission" and fax["requirement"] == "Offers sent by fax"


def test_a_footer_with_the_number_behind_is_left_out():
    assert without_running_lines("The firm shall own P a g e | 49 a depot", set()) == "The firm shall own a depot"


def test_a_ground_is_named_after_what_it_asks():
    r = row("PQ-H1", "Offers are rejected in the following cases: a) firms that have tendered separately under different names, with action including blacklisting "
                     "b) firms declared ineligible by a Government for corrupt practices or that have been blacklisted")
    assert [x["title"] for x in H.split_grounds([r])] == ["One bid per bidder", "Not blacklisted, insolvent or convicted"]


@pytest.mark.parametrize("text,rule", [
    ("We confirm that our billing product has the tax rules of the State built in", True),
    ("I certify that the offered software supports three languages and prints in all of them", True),
    ("We confirm that we have submitted all papers", False), ("We confirm that our company is submitting the bid with all terms and conditions accepted", False)])
def test_a_signed_fact_about_the_product_is_a_condition(text, rule):
    assert H.states_a_rule(row("PQ-H1", text)) is rule


# found with the independent cases and the hidden-test tenders ----------------------------------------------------------------


JOINED = """Code Topic Demand Proof
QR 1
Legal Status
The agency shall be a company for five years.
Registration paper. QR 2
Past Work
The agency shall have built one of these:
Two portals worth not less than
Rs. 4 crore
QR 4
Staff
The agency shall have 40 engineers on its rolls
as on the day of the bid."""


def test_row_numbers_in_the_middle_of_a_line_and_missing_ones_are_borders():
    assert [JOINED[a:a + 4] for a in H.row_marks(JOINED)] == ["QR 1", "QR 2", "QR 4"]
    assert cut_text(JOINED, "Two portals worth", "worth not less than").endswith("Rs. 4 crore")
    piece = JOINED[JOINED.index("Two portals"):]  # a piece of the table with one number only
    assert H.within_its_row(piece, piece, {"QR"}).endswith("Rs. 4 crore")
    assert H.row_marks("not withdrawn after being L1\nor refused as L2\nand so on", {"QR"}) == []
    assert H.own_share(JOINED, {"rfp_sl_no": "QR 4", "title": "Staff"}).startswith("QR 4")


def test_two_grounds_in_one_sentence_are_two_conditions():
    r = row("PQ-H1", "The Board may reject the offer if the firm has a record of poor performance in 3 contracts; or has engaged in bid rigging.")
    a, b = H.split_sentence_of_grounds([r])
    assert "3 contracts" in a["requirement"] and "rigging" not in a["requirement"]
    assert b["requirement"] == "The Board may reject the offer if the firm has engaged in bid rigging."
    one = row("PQ-H2", "The Board may reject the offer if the firm has abandoned a work; or has left a contract incomplete.")
    assert H.split_sentence_of_grounds([one]) == [one]


def test_the_sentence_before_a_list_is_read_without_the_cells_before_it():
    clause = "3.1 | Refusal | The Board may disqualify a firm in case of:\n(i) Prior default in a contract of the State;\n(ii) Forged certificates."
    for item in ("Prior default in a contract of the State;", "Forged certificates."):
        got = with_its_lead(row("PQ-H1", item, clause_text=clause, stage="submission"))
        assert got["requirement"].startswith("The Board may disqualify a firm in case of: ") and got["stage"] == "bid"


def test_backing_out_of_an_earlier_tender_is_a_condition_of_its_own():
    r = row("PQ-H1", "We confirm that our firm has not been blacklisted by any bank. We declare that we have never withdrawn a bid after being declared L1.", harvested=True)
    a, b = H.split_backed_out([r])
    assert "L1" not in a["requirement"] and "L1" in b["requirement"] and b["stage"] == "bid"


def test_withdrawing_the_present_bid_is_a_formality():
    assert withdrawing_this_bid(row("PQ-H1", "No firm may withdraw or modify its offer after the deadline; else the deposit of Rs. 2 lakh is forfeited."))
    assert not withdrawing_this_bid(row("PQ-H1", "We have never withdrawn any bid after being L1 during its validity."))


def test_who_signs_is_a_condition_in_the_eligibility_list_only():
    items = [row(f"PQ-{n}", t, rfp_sl_no=str(n)) for n, t in enumerate(("The firm shall own a depot.", "The firm shall have 9 trucks.", "A letter must certify that the person who signed the bid is an authorised signatory.", "The firm shall not be blacklisted."), 1)]
    assert signatory_authority(items[2]) and in_eligibility_list(items[2], items)
    far = dict(items[2], rfp_page="p.50")
    assert not in_eligibility_list(far, [dict(r, rfp_page="p.8") for r in items if r is not items[2]] + [far])


# the first reading follows the same rules -----------------------------------------------------------------------------------


PAGE = [{"file": "t.pdf", "page": 3, "text": """Section 6.2 Grounds for Refusal
Whatever else is said, the offer of any firm shall be rejected in the following eventualities:
(c) Tried to influence the committee by canvassing or gifts.
(d) Submitted forged completion certificates.
8 Letters
* We confirm that our firm has not been blacklisted by any bank.
* We declare that we have never withdrawn a bid after being declared L1."""}]


def test_a_ground_read_in_the_first_pass_gets_its_sentence():
    rows = [row("PQ-1", "Tried to influence the committee by canvassing or gifts."), row("PQ-2", "Submitted forged completion certificates."), row("PQ-3", "The firm shall own 4 trucks.")]
    out = H.finish_first_pass(rows, PAGE)
    assert [r["id"] for r in out] == ["PQ-1", "PQ-2", "PQ-3"] and out[2] == rows[2]
    assert all("shall be rejected in the following eventualities:" in r["requirement"] for r in out[:2]) and all("clause_text" not in r for r in out)


def test_two_facts_of_a_letter_read_in_the_first_pass_are_two_rows():
    both = row("PQ-1", "We confirm that our firm has not been blacklisted by any bank. * We declare that we have never withdrawn a bid after being declared L1.")
    out = H.finish_first_pass([both], PAGE)
    assert len(out) == 2 and out[0]["id"] == "PQ-1" and "id" not in out[1] and "L1" in out[1]["requirement"] and "L1" not in out[0]["requirement"]


def test_a_bid_without_authority_is_a_formality_unless_the_eligibility_list_asks_for_it():
    assert only_who_signs(row("PQ-1", "Offers lacking a board resolution or letter of authority for the authorised signatory."))
    assert not only_who_signs(row("PQ-1", "The members shall name the lead member by a power of attorney of their signatories.", category="jv_consortium"))


def test_a_lead_that_begins_on_the_numbered_line_is_read_whole():
    clause = "4.7 The Board may refuse a firm at any time in case\nof:\n(i) Prior default in a contract of the State;"
    assert with_its_lead(row("PQ-H1", "Prior default in a contract of the State;", clause_text=clause))["requirement"].startswith("The Board may refuse a firm at any time in case of: Prior")
    headed = "4 REFUSAL\nThe Board may refuse a firm on these grounds:\n(i) Prior default in a contract of the State;"
    assert "REFUSAL" not in with_its_lead(row("PQ-H1", "Prior default in a contract of the State;", clause_text=headed))["requirement"]


def test_the_present_quote_not_withdrawn_is_no_condition_of_its_own():
    r = row("PQ-1", "We declare that we are not blacklisted by any State. We have not withdrawn our quote after its submission.")
    assert H.split_backed_out([r]) == [r]


def test_the_decided_place_of_who_signs_is_not_undone_later():
    from backend.app.rubric.pipeline import _fix_core_bid_stages

    rows = [row("PQ-1", "Offers lacking a board resolution or letter of authority for the authorised signatory.", stage="submission", category="legal_entity"),
            row("PQ-2", "The firm shall submit its registration certificate.", stage="submission", category="legal_entity")]
    _fix_core_bid_stages({"pq_criteria": rows})
    assert [r["stage"] for r in rows] == ["submission", "bid"]


def test_grounds_joined_by_semicolons_are_taken_apart():
    r = row("PQ-H1", "The Board may disqualify a firm under the following circumstances: Record of poor performance in the last 3 years; Firm is debarred by a State.")
    a, b = H.split_grounds([r])
    assert "debarred" not in a["requirement"] and "3 years" in a["requirement"] and "3 years" not in b["requirement"]


def test_grounds_the_reader_skips_twice_are_still_rows(monkeypatch):
    monkeypatch.setattr(H, "_call", lambda gw, cfg, purpose, *a, **k: {"bid": ["C1", "C2", "C3", "C4"]} if "classify" in purpose or "second" in purpose else {"pq_criteria": []})
    got = [r["requirement"] for r in H.harvest([dict(PAGE[0], doc_role="rfp")], None, settings).rows]
    for ground in ("Tried to influence the committee", "Submitted forged completion certificates"):
        assert any(ground in q and "shall be rejected in the following eventualities:" in q for q in got), got


# what one reading must find without the other -------------------------------------------------------------------------------


def ids(text):
    return [c.id for c in H.segment([{"file": "t.pdf", "page": 1, "text": text}])]


def test_a_clause_number_with_a_colon():
    assert ids("OFFICE OF THE ENGINEER, Phone 12\nClause 4.2: The firm shall own a depot.\nFor queries write to room 9.")[1] == "Clause 4.2"
    assert "5" not in ids("The firm shall have:\n5: staff")


def test_choices_joined_by_or_stay_with_their_sentence():
    text = "4.1 In the last 4 years the firm must have finished:\na) Three depots of Rs. 1 crore each; OR\nb) Two depots of Rs. 2 crore each; OR\nc) One depot of Rs. 3 crore.\n4.2 The firm shall own 4 trucks."
    assert ids(text) == ["4.1", "4.2"]
    assert "4.1(a)" in ids(text.replace("; OR", ";"))  # items that all hold are clauses of their own


def test_what_stands_between_conditions_is_shown_to_the_model():
    text = "7.1 The firm shall own 4 trucks for the work.\n7.2 A fleet of 30 drivers for not less than 2 years.\n7.3 The firm shall own a depot in the State."
    got = [c.id for c in H.candidates(H.segment([{"file": "t.pdf", "page": 1, "text": text.replace("not less than 2 years", "2 years")}]))]
    assert got == ["7.1", "7.2", "7.3"]
    alone = "7.2 A fleet of 30 drivers for 2 years."
    assert H.candidates(H.segment([{"file": "t.pdf", "page": 1, "text": alone}])) == []


def test_no_case_against_the_directors_is_a_declared_fact():
    assert H._DECLARED_FACT.search("That no criminal cases are pending against the directors of the firm")


def test_the_products_and_the_bidders_record_are_two_conditions():
    r = row("PQ-H1", "The offered billing software should be running in 12 utilities. Minimum 6 years of experience in installing such software in 12 utilities.")
    a, b = split_records([r])
    assert a["requirement"] == "The offered billing software should be running in 12 utilities." and "6 years" in b["requirement"] and "id" not in b
    one = row("PQ-H2", "The firm shall have installed billing software in 12 utilities. The firm shall have 6 years of experience.")
    assert split_records([one]) == [one]


def test_a_passage_never_ends_inside_a_bracket():
    text = "Tender Cost: Rs. 9 Crore\nAverage Yearly Turnover (Last 3 Years): Rs. 4.50 Crore\nThe firm (or its parent) shall own a depot. More."
    assert cut_text(text, "Average Yearly Turnover", "Turnover (Last 3") == "Average Yearly Turnover (Last 3 Years): Rs. 4.50 Crore"
    assert cut_text(text, "The firm (or its", "shall own a depot") == "The firm (or its parent) shall own a depot."


def test_the_audit_keeps_the_currency_with_the_amount():
    r = row("PQ-1", "The firm shall have a yearly turnover of")
    page = "The firm shall have a yearly turnover of Rs. 4.50 Crore in the last year."
    assert place_facts("Rs. 4.50 Crore", r, [r], page)[0] == "Rs. 4.50 Crore"


def test_steps_with_points_are_scored_and_no_condition():
    assert earns_marks(row("PQ-H1", "Work for State bodies. >=2 to <5 projects 03; >=5 to <10 projects 06; >=10 projects 10"))
    assert earns_marks(row("PQ-H2", "Work for State bodies as per Form 7.", rfp_sl_no="TQ 2"))
    for asked in ("The firm shall have more than 40 engineers and 3 depots.", "Turnover above Rs. 5 crore in 3 years and net worth above 2 crore.", "3 works above 40%, or 2 works above 50%, of the cost."):
        assert not earns_marks(row("PQ-H3", asked))


@pytest.mark.parametrize("loser,governing,lost", [
    ("The host must run at least 4 different data halls in at least 2 flood zones.", "The host shall keep the data halls in different flood zones of the State.", 2),
    ("Turnover of at least Rs. 5 crore in the last 3 years.", "Turnover of not less than Rs. 9 crore in the last 3 years.", 0),
    ("A firm with profit in at least two of the last three years.", "A firm with profit in all three audited years.", 0),
    ("The firm shall have minimum 60 engineers on its rolls.", "The firm shall have 90 engineers, 10 of them certified.", 0),
    ("The firm shall have done at least 3 ports.", "The firm shall have done ports for the State.", 1)])
def test_a_text_never_hides_a_threshold_it_has_no_value_for(loser, governing, lost):
    assert len(hidden_thresholds(loser, governing)) == lost
    a, b = row("PQ-H1", governing, category="technical_capacity"), row("PQ-2", loser, category="technical_capacity")
    if lost:
        assert settle(a, b, "version", True, "")[0] == "different"


def test_related_firms_bidding_apart_is_a_rule():
    assert H.states_a_rule(row("PQ-H1", "Several bidders have sent offers under different names of firms with one address."))


@pytest.mark.parametrize("text,stage", [
    ("If a module is changed, the software house/bidder has to provide undertaking that the change is made with authorised tools.", "bid"),
    ("The successful bidder shall submit an undertaking that the staff is insured.", "post_award"),
    ("The bidder shall give a certificate that the site is cleared within 10 days of award.", "post_award")])
def test_an_undertaking_given_with_the_bid_is_judged_whatever_it_promises(text, stage):
    class GW:
        def chat(self, **k):
            return type("R", (), {"content": '{"post_award": ["R1"]}', "reasoning": "", "finish_reason": "stop", "telemetry": {}, "usage": {}})()
    out, _ = H.verify_new_rows([row("PQ-H1", text, harvested=True)], GW(), settings)
    assert out[0]["stage"] == stage


# bare names of a list -------------------------------------------------------------------------------------------------------


LIST = "7.4 Mandatory licences required:\n7.4.1 ISO/IEC 27001:2022\n7.4.2 PCI DSS (latest version)"


def test_a_bare_item_gets_the_sentence_that_asks_for_it():
    got = H.with_list_lead(row("PQ-H1", "ISO/IEC 27001:2022", clause_text=LIST))
    assert got["requirement"] == "Mandatory licences required: ISO/IEC 27001:2022"
    said = row("PQ-H2", "The firm shall hold ISO 9001.", clause_text="7.4 Mandatory licences required:\nThe firm shall hold ISO 9001.")
    assert H.with_list_lead(said) == said


def test_a_bare_choice_gets_the_whole_list():
    text = "7.5 The firm shall hold any one of the following certificates:\na) ISO 9001\nb) CMMI level 3"
    got = H.with_list_lead(row("PQ-H1", "ISO 9001", clause_text=text))["requirement"]
    assert "any one of the following" in got and "CMMI level 3" in got


@pytest.mark.parametrize("relation", ["same", "version"])
def test_a_mandatory_certificate_is_never_hidden_behind_a_choice(relation):
    must = row("PQ-H1", "Mandatory licences required: ISO/IEC 27001:2022", category="certification")
    choice = row("PQ-2", "The firm must hold ISO 9001 / ISO 27001 / CMMI or an equivalent certificate.", category="certification")
    assert settle(must, choice, relation, False, "")[0] == "different"
    again = row("PQ-H3", "The firm must hold ISO 9001 / ISO 27001 / CMMI level 3 or an equivalent certificate valid on the day of the bid.", category="certification")
    assert settle(again, choice, relation, True, "")[0] == relation


# what the reader leaves out of a clause it was given ----------------------------------------------------------------------


def test_a_passage_never_ends_before_the_verb():
    text = "The firm shall not call the committee. Any try to sway the committee shall lead to\nrejection of the offer. The firm shall own a depot."
    assert cut_text(text, "The firm shall not call", "try to sway the committee").endswith("shall lead to\nrejection of the offer.")
    assert cut_text(text, "The firm shall not call", "call the committee") == "The firm shall not call the committee."


@pytest.mark.parametrize("said,kept", [
    ("Turnover of parent companies shall not be considered.", True),
    ("The experience of the members shall be aggregated.", True),
    ("The lead member shall do not less than 55% of the work.", True),
    ("The papers shall be signed.", False)])
def test_a_rule_of_an_eligibility_clause_is_not_lost_when_it_is_skipped_twice(said, kept):
    assert H.eligibility_rule(said, "5 Eligibility of the firm") is kept
    assert not H.eligibility_rule(said, "9 Payment")


@pytest.mark.parametrize("text", ["Credentials of a parent or sister company shall not be considered.", "A member of a consortium may join only one lead bidder."])
def test_whose_record_counts_is_a_rule(text):
    assert H.states_a_rule(row("PQ-H1", text))


# alternatives read apart ----------------------------------------------------------------------------------------------------


ALTERNATIVES = ("6. Earlier Work: The firm must have finished similar jobs in the last four years: -\n1. Three jobs of 30% (thirty) of the value; or\n"
                "2. Two jobs of 45% (forty-five) of the value; or\n3. One job of 70% (seventy) of the value.\n")


def read(*parts):
    return [{"rfp_sl_no": "6", "title": f"Jobs Option {n}", "start": a, "end": b} for n, (a, b) in enumerate(parts, 1)]


def test_alternatives_returned_apart_are_one_condition_with_their_sentence():
    c = Clause("6", "t.pdf", [4], ALTERNATIVES)
    one, = H.one_row_per_choice(read(("Three jobs of 30%", "30% (thirty)"), ("Two jobs of 45%", "45% (forty-five)"), ("One job of 70%", "70% (seventy)")), [c])
    assert one["whole_choice"].startswith("The firm must have finished") or "last four years" in one["whole_choice"]
    assert one["whole_choice"].count("; or") == 2 and one["whole_choice"].rstrip(".").endswith("70% (seventy) of the value") and one["title"] == "Jobs"


def test_items_that_all_hold_stay_apart():
    c = Clause("6", "t.pdf", [4], ALTERNATIVES.replace("; or", ";"))
    rows = read(("Three jobs of 30%", "30% (thirty)"), ("Two jobs of 45%", "45% (forty-five)"), ("One job of 70%", "70% (seventy)"))
    assert len(H.one_row_per_choice(rows, [c])) == 3


def test_same_is_not_believed_when_a_threshold_would_vanish():
    a = row("PQ-H1", "Engineers of the group: not less than 55% of the team from the lead firm.", category="personnel")
    b = row("PQ-2", "The firm shall have minimum 12 engineers in its team.", category="personnel")
    assert settle(a, b, "same", False, "")[0] == "different"


def test_the_same_number_for_another_thing_does_not_keep_a_threshold():
    share = "Crew: not less than 55% of the drivers from the lead firm."
    into = "The firm shall have minimum 12 drivers."
    assert vanishing_thresholds(share, into, "The lead firm shall do not less than 55% of the building work.")
    assert not vanishing_thresholds(share, into, "Of all drivers, 55% of the drivers come from the lead firm.")


# the last look ----------------------------------------------------------------------------------------------------------------


def test_what_was_folded_step_by_step_and_is_judged_nowhere_comes_back():
    share = "7 Crew (minimum 12 drivers): not less than 55% of the drivers from the lead firm."
    counted = "The experience of the members shall be aggregated to see whether the firm qualifies."
    rows = [row("PQ-1", "The firm shall have minimum 12 drivers.", rfp_page="p.3", parts=[{"title": "Crew", "requirement": share, "rfp_page": "p.4"}]),
            row("PQ-2", "The lead firm shall do not less than 55% of the building work.", parts=[{"title": "Sum", "requirement": counted}, {"title": "x", "requirement": "The lead firm shall do not less than 55% of the building work."}]),
            row("PQ-3", "No consortium is allowed.", parts=[{"title": "y", "requirement": "Bids of a joint venture or consortium shall not be accepted here."}])]
    out, log = nothing_lost(rows)
    assert [r["requirement"] for r in out[3:]] == [share, counted] and out[3]["rfp_page"] == "p.4" and out[3]["stage"] == "bid"
    assert len({r["id"] for r in out}) == 5 and len(log) == 2
    assert nothing_lost(out)[1] == []  # nothing twice


# found in the new fresh readings ----------------------------------------------------------------------------------------------


def test_a_passage_that_ends_with_a_colon_takes_its_numbered_list_along():
    text = "7.3 The firm must be certified by the clearing house and must give a line for:\n7.3.1 the house\n7.3.2 all direct members\n7.3.3 the switches (minimum dedicated 9 mbps)"
    got = H.with_its_list("The firm must be certified by the clearing house and must give a line for:", text)
    assert got.endswith("(minimum dedicated 9 mbps)")
    assert H.with_its_list("The firm must be certified by the clearing house and must give a line for:", text, ["the house"]) == got  # a row of two words is no row of its own


def test_who_may_not_bid_is_kept_when_the_reader_skips_the_clause(monkeypatch):
    monkeypatch.setattr(H, "_call", lambda gw, cfg, purpose, *a, **k: {"bid": ["C1", "C2"]} if "classify" in purpose or "second" in purpose else {"pq_criteria": []})
    page = {"file": "t.pdf", "page": 2, "doc_role": "rfp", "text": "4.4 Eligibility\na) The offer is open to all firms. Staff of the Board and their relatives are not eligible to participate in the tender. "
            "Firms involved in corrupt practices shall not be eligible."}
    got = " ".join(r["requirement"] for r in H.harvest([page], None, settings).rows)
    assert "relatives are not eligible" in got and "corrupt practices" in got
    assert not H._WHO_MAY_NOT.search("Such firms shall not be eligible for a refund of the fee.")


def test_a_signed_commitment_is_put_to_the_stage_check():
    assert H.signed_commitment(row("PQ-H1", "We, M/s ____, hereby undertake and certify that all repairs shall be done by the bidder or its authorised workshop."))
    assert not H.signed_commitment(row("PQ-H1", "We confirm that we have read and understood the terms and conditions."))


@pytest.mark.parametrize("answer", ["none", "submission"])
def test_a_text_the_stage_check_answers_none_to_stays_as_a_formality(answer):
    class Says:
        def chat(self, **k):
            text = json.dumps({answer: ["R1"]}) if "verify" in k.get("purpose", "") else '{"rows": []}'
            return SimpleNamespace(content=text, reasoning="", finish_reason="stop", telemetry={}, usage={})

    texts = ["We, M/s ____, hereby undertake and certify that all spare parts shall be supplied by us or by our authorised workshop.",
             "Offers that do not meet every one of the qualifying points will be set aside without further notice.",
             "The office will open the covers in the presence of those who attend."]
    pages = [{"file": "t.pdf", "page": n, "doc_role": "rfp", "text": t} for n, t in enumerate(texts, 1)]
    found = [row(f"PQ-H{n}", t, rfp_page=f"p.{n}", source_file="t.pdf", harvested=True) for n, t in enumerate(texts, 1)]
    rows, _ = place_harvested([], found, Says(), settings, [], pages)
    rows, _ = nothing_lost(rows)
    rows.sort(key=lambda r: r["rfp_page"])
    assert [(r["requirement"], r["rfp_page"]) for r in rows] == [(t, f"p.{n}") for n, t in enumerate(texts, 1)]  # words and page
    assert rows[0]["stage"] == ("submission" if answer == "none" else "bid")  # called a formality, a commitment in writing is still judged
    assert (rows[0].get("stage_check") == "none") == (answer == "none")


def test_two_grounds_of_one_clause_both_stay_when_the_check_answers_none(monkeypatch):
    from backend.app.rubric import harvest

    monkeypatch.setattr(harvest, "verify_new_rows", lambda rows, gw, cfg: ([dict(r, stage="submission", stage_check="none") for r in rows], {}))
    texts = ["Offers of bidders not complying with the general terms and conditions stated in the tender documents.",
             "Offers of bidders not complying with the technical terms and conditions stated in the tender documents.",
             "Offers of bidders not complying with the technical terms and conditions stated in the tender documents."]
    found = [row(f"PQ-H{n}", t, rfp_page="p.4", rfp_sl_no="4.2(b)", category="other", harvested=True) for n, t in enumerate(texts, 1)]
    rows, _ = place_harvested([], found, None, settings, [], [{"file": "t.pdf", "page": 4, "doc_role": "rfp", "text": " ".join(texts[:2])}])
    assert sorted(r["requirement"] for r in rows) == sorted(texts[:2])  # like texts are not the same text; a repeat is
    assert len({r["id"] for r in rows}) == 2


def test_a_text_kept_only_for_the_reader_takes_no_fact_from_a_judged_row():
    page = "4.2 The agency shall run a data centre with: 4.2.1 two power feeds 4.2.2 a fire alarm in every hall 4.3 The agency shall own a depot."
    r = row("PQ-1", "The agency shall run a data centre with: 4.2.1 two power feeds", rfp_sl_no="4.2")
    kept = row("PQ-H2", "4.2.2 a fire alarm in every hall", stage_check="none")
    assert place_facts("4.2.2 a fire alarm in every hall", r, [r, kept], page)[0] == "4.2.2 a fire alarm in every hall"


def test_a_text_of_the_notice_answered_none_is_not_removed_by_the_validation():
    from backend.app.rubric.validate import Sources, validate

    words = "Bids without the payment receipt of the portal charge will be put aside on the opening day."
    notice = {"file": "notice.html", "page": 1, "doc_role": "notice", "text": words}
    base = {"file": "t.pdf", "page": 1, "doc_role": "rfp", "text": "The bidder shall have an office in the State."}
    keep = dict(source_quote=words, rfp_page="notice.html p.1", source_file="notice.html", stage="submission", harvested=True)
    rubric = {"tender_meta": {}, "evaluation_method": {}, "tq_criteria": [], "pq_criteria": [
        row("PQ-1", base["text"], source_quote=base["text"], rfp_page="p.1"),
        dict(row("PQ-H2", words), **keep, stage_check="none"), dict(row("PQ-H3", words), **keep)]}
    report = validate(rubric, Sources([base], [("notice.html", [notice])]))
    assert [r["id"] for r in rubric["pq_criteria"]] == ["PQ-1", "PQ-H2"]
    assert [d["id"] for d in report["dropped_rows"]] == ["PQ-H3"]  # another formality of a notice: removed as before, and reported


# conditions the reader gave no row for, though the clause was sorted as a bid condition (third fresh round) ----------------------


def _read(monkeypatch, text, heading_rows=()):
    monkeypatch.setattr(H, "_call", lambda gw, cfg, purpose, *a, **k: {"bid": [f"C{n}" for n in range(1, 40)]} if "classify" in purpose or "second" in purpose else {"pq_criteria": list(heading_rows)})
    return H.harvest([{"file": "t.pdf", "page": 2, "doc_role": "rfp", "text": text}], None, settings).rows


NOTICE = "Notice Details\nNotice Number:\nTN/77\nType of Call:\nOpen\nScope:\nSUPPLY AND UPKEEP OF PUMPS WITH TRAINING OF THE STAFF AT ALL DEPOTS OF THE BOARD AND DELIVERY OF SPARE PARTS\nCalls:\n1\nLots allowed:\nNo\nPublished:\n11-02-2031\n"


def test_a_condition_among_the_fields_of_a_notice_is_a_row_when_the_reader_gives_none(monkeypatch):
    rows = _read(monkeypatch, NOTICE + "General Conditions Condition 1:\nBidders shall not be under a declaration of ineligibility for bribery issued by the State\nCondition 2:\n"
                                       "It shall be the duty of the Bidder to see that the fee is credited in time.")
    assert "Bidders shall not be under a declaration of ineligibility for bribery issued by the State" in [r["requirement"] for r in rows if r["stage"] == "bid"]


def test_own_conditions_leaves_marks_questions_and_the_contract_out():
    said = H.own_conditions("7 It should run at night.\n8 The OEM shall not be under any declaration of blacklisting in force on the last date.\n9 OEM must have a service office in the State.\n10 All parts are new.")
    assert said == ["The OEM shall not be under any declaration of blacklisting in force on the last date.", "OEM must have a service office in the State."]
    assert H.own_conditions("Years of work required: The bidder must have experience for the number of years given above, of similar supplies to any State body.")
    assert H.own_conditions("\uf0b7 The bidder must have a valid trade licence of the State.\n\uf0b7 The bidder must have an office in the State for five years.") == \
        ["The bidder must have a valid trade licence of the State.", "The bidder must have an office in the State for five years."]
    for other in ("The bidder should have experience of 5 depots: 5 Marks", "Whether the bidder should have a valid GST registration, copy enclosed",
                  "The successful bidder shall have an office in the State within 30 days.", "The bidder should have the following certifications valid on the bid date:",
                  "The turnover certificate. >25 to <50 crore 05 >=50 crore 10 The bidder should have experience of two depots."):
        assert H.own_conditions(other) == [], other


def test_a_project_that_must_be_the_lead_members_own_is_not_hidden_in_a_part():
    share = "4 Depot work (2 depots) Not less than 60% of the requirement, and the depot of a public body shall be a project that must be of the lead member"
    rows = [row("PQ-1", "The lead member shall meet not less than 60% of the turnover and of each requirement.", rfp_page="p.3", parts=[{"title": "Depots", "requirement": share, "rfp_page": "p.4"}])]
    out, log = nothing_lost(rows)
    assert [r["requirement"] for r in out[1:]] == [share] and len(log) == 1


def test_the_makers_own_record_is_a_condition_beside_the_bidders():
    bidder = row("PQ-1", "The bidder shall not be under any declaration of blacklisting or debarment by any public body on the last date.")
    maker = row("PQ-H2", "The OEM shall not be under any declaration of blacklisting or debarment by any public body on the last date.")
    assert settle(maker, bidder, "same", False, "")[0] == "different" and settle(maker, bidder, "version", False, "party")[0] == "different"
    again = row("PQ-H3", "The bidder must not be under a declaration of debarment by any public body on the last date.")
    assert settle(again, bidder, "same", False, "")[0] == "same"

    class Says:
        def chat(self, **k):
            text = json.dumps({"submission": ["R1"]}) if "verify" in k.get("purpose", "") else '{"rows": []}'
            return SimpleNamespace(content=text, reasoning="", finish_reason="stop", telemetry={}, usage={})

    page = {"file": "t.pdf", "page": 9, "doc_role": "rfp", "text": f"Technical Specification\n62 The pump shall run at 40 bar.\n63 {maker['requirement']}\n64 The casing shall be of steel."}
    rows, _ = place_harvested([], [dict(maker, harvested=True, category="other", rfp_page="p.9", source_file="t.pdf", section_heading="Technical Specification")], Says(), settings, [], [page])
    assert [r["stage"] for r in rows] == ["bid"]
    sheet = "61 " + "The pump shall run at 40 bar with a casing of steel and a gauge on each side. " * 6 + maker["requirement"]
    rows, _ = place_harvested([], [dict(maker, requirement=sheet, harvested=True, category="other", rfp_page="p.9", source_file="t.pdf", section_heading="Technical Specification")], Says(), settings, [], [dict(page, text=sheet)])
    assert [r["stage"] for r in rows] == ["submission"]  # a page of specifications is not judged for one sentence in it


# held-out cases of 24 December -------------------------------------------------------------------------------------------------


def test_choices_printed_as_clauses_of_their_own_are_one_condition():
    from backend.app.rubric.relations import join_choices

    page = {"file": "t.pdf", "page": 1, "text": "Clause 5 Work done before (last 6 years)\n1. Three depots each costing not less than 30% of the\nestimate;\nor\n--- Page 7 of 40 | Depot Board ---\n"
            "2. Two depots each costing not less than 45% of the estimate;\nor\n3. One depot costing not less than 70% of the estimate."}
    texts = ["Three depots each costing not less than 30% of the estimate;", "Two depots each costing not less than 45% of the estimate;", "One depot costing not less than 70% of the estimate."]
    rows = [row(f"PQ-{n}", t, category="experience_similar_works", rfp_page="p.1") for n, t in enumerate(texts, 1)]
    out = join_choices([dict(r) for r in rows], [page])
    assert len(out) == 1 and out[0]["requirement"] == ("Clause 5 Work done before (last 6 years) Three depots each costing not less than 30% of the estimate; or "
                                                       "Two depots each costing not less than 45% of the estimate; or One depot costing not less than 70% of the estimate")
    assert [p["title"] for p in out[0]["parts"]] == ["Choice 1", "Choice 2", "Choice 3"]
    assert len(join_choices([dict(r) for r in rows], [dict(page, text=page["text"].replace("\nor\n", "\nand\n"))])) == 3
    grounds = [row("PQ-1", "The bidder was barred by a public body in the last 5 years", category="blacklisting_debarment"), row("PQ-2", "The bidder left 2 contracts unfinished in the past", category="blacklisting_debarment")]
    assert len(join_choices(grounds, [{"file": "t.pdf", "page": 1, "text": f"1. {grounds[0]['requirement']}; or\n2. {grounds[1]['requirement']}."}])) == 2


def test_a_stipulated_amount_is_a_pointer_too():
    page = {"file": "t.pdf", "page": 1, "text": "Fee: INR 500\nMinimum Solvency Certificate Value: INR 60 Lakhs\nThe firm shall hold a solvency certificate of a value at least equal to the amount stipulated above in the summary sheet."}
    need = row("PQ-1", "The firm shall hold a solvency certificate of a value at least equal to the amount stipulated above in the summary sheet.")
    assert follow_pointers([need], [page])[0][0]["requirement"].endswith("Minimum Solvency Certificate Value: INR 60 Lakhs")
    silent = follow_pointers([need], [dict(page, text="Fee: INR 500")])[0][0]
    assert "not found" in silent["requirement"] and silent["needs_review"]


def test_a_joined_choice_keeps_what_it_carried_and_binds_nobody_else():
    from backend.app.rubric.relations import join_choices

    a, b = "The turnover of the firm shall be Rs. 5 crore in three years", "The net worth of the firm shall be Rs. 2 crore on the last date"
    rows = [row("PQ-1", a, category="turnover", rfp_page="p.4", numeric_rule={"metric": "turnover", "min_value": 5}, source_quote=a, clause_text=a),
            row("PQ-2", b, category="net_worth", rfp_page="p.5", clause_text=b, source_quote=b, parts=[{"title": "Proof year", "requirement": "The last 2 balance sheets shall show a profit of Rs. 1 crore"}])]
    pages = [{"file": "t.pdf", "page": 4, "text": f"1. {a};\nor"}, {"file": "t.pdf", "page": 5, "text": f"--- Page 5 of 9 ---\n2. {b}."}]
    out = join_choices([dict(r) for r in rows], pages)
    assert len(out) == 1
    r = out[0]
    assert r["requirement"] == f"{a}; or {b} (The last 2 balance sheets shall show a profit of Rs. 1 crore)"  # asked of the second choice only
    assert "numeric_rule" not in r and r["parts"][0]["numeric_rule"] == {"metric": "turnover", "min_value": 5}
    assert r["rfp_page"] == "p.4-5" and [p["rfp_page"] for p in r["parts"][:2]] == ["p.4", "p.5"]
    assert a in r["clause_text"] and b in r["clause_text"] and a in r["source_quote"] and b in r["source_quote"]


@pytest.mark.parametrize("before, head", [
    ("4. The firm shall have a depot in the State and shall have run it\nwithout a break for the last ten years up to the bid date\n", ""),
    ("4. The firm shall own land.\nThe firm shall have finished in the last six years\nany one of the following:\n", "The firm shall have finished in the last six years any one of the following: "),
    ("Fee: Rs. 500\n4.2 Work done in the last six years\n", "4.2 Work done in the last six years "),
    ("Water Board of the State\n", "")])
def test_only_a_heading_by_itself_goes_before_the_choices(before, head):
    from backend.app.rubric.relations import join_choices

    a, b = "Three depots each costing not less than 30% of the estimate", "Two depots each costing not less than 45% of the estimate"
    rows = [row("PQ-1", a, category="experience_similar_works"), row("PQ-2", b, category="experience_similar_works")]
    out = join_choices(rows, [{"file": "t.pdf", "page": 1, "text": f"{before}1. {a}; or\n2. {b}."}])
    assert [r["requirement"] for r in out] == [f"{head}{a}; or {b}"]


def test_choices_a_table_row_already_prints_are_not_listed_again():
    text = "Water Board of the State - Check Sheet\nWork Done (Last 6 Years): Finished depots of the\nBoard, one of these:\n(A) 3 depots each costing not less than 30% of the estimate; or\n(B) 2 depots each costing not less than 45% of the estimate."
    whole = " ".join(text.split("\n", 1)[1].split())
    found = [row(f"PQ-H{n}", t, category="experience_similar_works", harvested=True, rfp_page="p.1") for n, t in
             enumerate(("3 depots each costing not less than 30% of the estimate", "2 depots each costing not less than 45% of the estimate"), 1)]
    rows, _ = place_harvested([row("PQ-1", whole, category="experience_similar_works", rfp_page="p.1")], found, None, settings, [], [{"file": "t.pdf", "page": 1, "doc_role": "rfp", "text": text}])
    assert [r["requirement"] for r in rows] == [whole] and not any("_choices" in r for r in rows)


def test_what_one_choice_asks_is_judged_in_the_table_row_that_prints_the_choices():
    a, b = "Three depots each costing not less than 30% of the estimate", "Two depots each costing not less than 45% of the estimate"
    asks = "One of the two depots shall be for a State Government"
    page = {"file": "t.pdf", "page": 1, "doc_role": "rfp", "text": f"5. Work done before:\n1. {a}; or\n2. {b}."}
    table = [row("PQ-1", f"5. Work done before: 1. {a}; or 2. {b}.", category="experience_similar_works", rfp_page="p.1")]
    found = [row("PQ-H1", a, category="experience_similar_works", harvested=True, rfp_page="p.1"),
             row("PQ-H2", b, category="experience_similar_works", harvested=True, rfp_page="p.1", parts=[{"title": "Client", "requirement": asks}])]
    rows, _ = place_harvested(table, found, None, settings, [], [page])
    rows, _ = nothing_lost(rows)
    assert [r["requirement"] for r in rows] == [f"5. Work done before: 1. {a}; or 2. {b} ({asks})."]


def test_a_choice_the_reader_gave_no_row_for_does_not_split_the_others():
    from backend.app.rubric.relations import join_choices

    a, b, c = "Three depots each costing not less than 30% of the estimate", "Two depots each costing not less than 45% of the estimate", "One depot costing not less than 70% of the estimate"
    ends = [row("PQ-1", a, category="experience_similar_works"), row("PQ-3", c, category="experience_similar_works")]
    page = {"file": "t.pdf", "page": 1, "text": f"1. {a}; or\n2. {b}; or\n3. {c}."}
    out = join_choices([dict(r) for r in ends], [page])
    assert [r["requirement"] for r in out] == [f"{a}; or {b}; or {c}"]
    other = row("PQ-2", b, category="other")  # there is a row for it, under another heading: it goes in, it is not asked beside them
    assert len(join_choices([dict(r) for r in (ends[0], other, ends[1])], [page])) == 1
    assert len(join_choices([dict(r) for r in ends], [dict(page, text=page["text"].replace("; or\n3", "; and\n3"))])) == 2
    assert len(join_choices([dict(r) for r in ends], [dict(page, text=f"1. {a}; or as follows. The bid is valid for 90 days. Fee 500; or\n3. {c}.")])) == 2


def test_a_sentence_is_not_cut_where_another_row_begins_almost_alike():
    text = "9.3 Any attempt by a firm to sway the Board in its choice shall result in the refusal of the offer, and is noted for later calls."
    whole = "Any attempt by a firm to sway the Board in its choice shall result in the refusal of the offer, and is noted for later calls."
    assert H.cut_text(text, "Any attempt by a firm", "noted for later calls", ["The duration of the offer"]) == whole  # one word off, in mid-sentence
    listed = "The firm must own a depot in the State. The duratoin of the offer is 90 days."
    assert H.cut_text(listed, "The firm must own a", "words nobody printed", ["The duration of the offer"]) == "The firm must own a depot in the State."  # a misprint at the start of a sentence
    table = "Turnover of 25 lakh in three years The firm should be in profit for two of the years"
    assert H.cut_text(table, "Turnover of 25 lakh in", "words nobody printed", ["The firm must be in profit"]) == "Turnover of 25 lakh in three years"  # cells of a table on one line


def test_a_ground_for_refusal_the_reader_skips_is_noticed_without_must_or_shall(monkeypatch):
    rule = "Any attempt by a firm to influence the Board in its evaluation may result in the rejection of its bid."
    text = f"6.1 The firm must have a turnover of Rs. 4 crore in each of the last three years.\nAn offer is complete when it has all the sheets of the list. {rule}"
    assert any(rule in r for r in H.left_out(text, ["The firm must have a turnover of Rs. 4 crore in each of the last three years."]))
    monkeypatch.setattr(H, "_call", lambda gw, cfg, purpose, *a, **k: {"bid": ["C1", "C2"]} if "classify" in purpose or "second" in purpose else
                        {"pq_criteria": [{"rfp_sl_no": "6.1", "title": "Turnover", "start": "The firm must have a", "end": "the last three years", "stage": "bid", "category": "turnover"}]})
    rows = H.harvest([{"file": "t.pdf", "page": 2, "doc_role": "rfp", "text": text}], None, settings).rows
    assert any(r["requirement"].endswith(rule) and r["stage"] == "bid" for r in rows)


@pytest.mark.parametrize("text", [
    "The firm shall:\n\u2022 {a}\n\u2022 {b}", "The firm shall:\n- {a}\n- {b}", "The firm shall:\no {a}\no {b}", "The firm shall:\n(a) {a};\n(b) {b}.", "The firm shall: a) {a}; b) {b}.",
    "The firm shall {a}; {b}.", "The firm shall {a}; and {b}.", "The firm shall\n{a}\n{b}", "The firm shall\ni. {a}\nii. {b}", "1 | {a} | 2 | {b} |", "Law: {a}\nMoney: {b}", "The firm must\n{a}\nThe firm must\n{b}",
    "The firm shall {a}, {b}, and own a lab.", "The firm shall {a} and {b}.", "4.2.1 {a}\n4.2.2 {b}", "4.2.1. {a}\n4.2.2. {b}", "vii) {a}\nviii) {b}", "[1] {a}\n[2] {b}", "1\t{a}\t2\t{b}", "1   {a}      2   {b}",
    "{a}\n\n{b}", "1\n{a}\n2\n{b}", "Sr. No. 1 {a} Sr. No. 2 {b}", "{a} Firm must {b}", "<td>{a}</td><td>{b}</td>", "-{a}\n-{b}", "\uf0b7 {a}\n\uf0b7 {b}", "\u25a0 {a}\n\u25a0 {b}", "Law - {a} Money - {b}", "{a} / {b}",
    "{a};{b}", "(a) {a} and\n(b) {b}", "(a) {a} or\n(b) {b}", "{a} and\n{b}", "\u201c{a}\u201d \u201c{b}\u201d", "Two demands: {a}. Also: {b}"])
def test_items_that_begin_with_a_small_letter_stay_apart(text):
    a, b = "be a company registered in the State since 2011", "have a turnover of Rs 4 crore in each year"
    said = text.format(a=a, b=b)
    for end in ("words nobody printed at all", "crore in each year"):  # the end misquoted, or found only in the next row
        got = H.cut_text(said, "be a company registered in", end, ["has a turnover of Rs 4 crore"])
        assert got.startswith(a) and "turnover" not in got, got


def test_a_sentence_that_runs_on_over_the_line_is_no_new_item():
    text = "One firm is the lead and each of\nthe members of the group must meet the list of clause 4."
    assert H.cut_text(text, "One firm is the lead", "the list of clause 4", ["the member of the group"]) == text
    text = "The offer holds a copy of\nTender Sheet signed on all pages and the fee."
    assert H.cut_text(text, "The offer holds a copy", "pages and the fee", ["Tender Sheets signed on all"]) == text
    text = "Fees are paid as per\nThe firm should own a depot in the State"
    assert "depot" not in H.cut_text(text, "Fees are paid as per", "words nobody printed", ["The firm must own a depot"])


def test_another_word_is_no_misreading():
    for listed in ("4.2.1 A depot in the State 4.2.2 a yearly turnover of INR 4 crore in all", "Sr. No. 1 A depot in the State Sr. No. 2 a yearly turnover of INR 4 crore in all"):
        assert "turnover" not in H.cut_text(listed, "A depot in the State", "words nobody printed", ["the yearly turnover of INR 4 crore"]), listed  # behind its number
    assert H._same_words("the duration of the offer".split(), "the duratoin of the offer".split()) and H._same_words("has a depot".split(), "have a depot".split())
    for want, found in (("the validity of the bid", "the rejection of the bid"), ("validation of the bid", "rejection of the bid"), ("turnover of 25 crore", "turnover of 35 crore")):
        assert not H._same_words(want.split(), found.split())
    text = "The firm must submit an Earnest Money Deposit of INR 5,000 before the last day."
    assert H.cut_text(text, "The firm must submit", "before the last day", ["The Earnest Money Deposit of"]) == text
    text = "The firm knows and agrees that the Board may ask for proof of each fact."
    assert H.cut_text(text, "The firm knows and", "proof of each fact", ["all the Board may ask for"]) == text


# an item whose duty stands only in the introduction of its list ----------------------------------------------------------------------

DUTIES = "6.1 The firm shall:\n(a) be a company registered in the State since 2011;\n(b) have a turnover of Rs 4 crore in each year;\n(c) have an office in the State of Goa for three years;\n(d) own a data hall in the State."


def _items(monkeypatch, answer, text=DUTIES, second=None):
    asked = []

    def call(gw, cfg, purpose, system, user, *a, **k):
        if "classify" in purpose or "second" in purpose:
            asked.append(user)
            return {"bid": [f"C{n}" for n in range(1, 12)]}
        return {"pq_criteria": [dict(r) for r in answer]} if "extract" in purpose else {}
    monkeypatch.setattr(H, "_call", call)
    rows = H.harvest([{"file": "t.pdf", "page": 2, "doc_role": "rfp", "text": text}], None, settings).rows
    return [" ".join(r["requirement"].split()) for r in rows if r["stage"] == "bid"], " ".join(asked)


def test_an_item_whose_shall_stands_in_the_introduction_is_asked_about(monkeypatch):
    rows, asked = _items(monkeypatch, [{"rfp_sl_no": "6.1(c)", "title": "Office", "start": "have an office in the", "end": "for three years", "stage": "bid", "category": "local_presence"}])
    assert "have an office in the State of Goa" in asked and "own a data hall in the State" in asked
    assert any("have an office in the State of Goa for three years" in r for r in rows)


def test_an_item_the_reader_gives_no_row_for_still_gets_one_with_its_introduction(monkeypatch):
    rows, _ = _items(monkeypatch, [])
    for item in ("(c) have an office in the State of Goa for three years", "(d) own a data hall in the State"):
        assert any(r.startswith("6.1 The firm shall: " + item) for r in rows), rows
    one_clause = "The firm must meet the following:\n\u2022 have a turnover of Rs 4 crore in each year\n\u2022 have an office in the State of Goa for three years\n"
    rows, _ = _items(monkeypatch, [{"rfp_sl_no": "1", "title": "Turnover", "start": "have a turnover of Rs", "end": "crore in each year", "stage": "bid", "category": "turnover"}], one_clause)
    assert any("have an office in the State of Goa for three years" in r for r in rows), rows


def test_what_the_winner_or_the_office_does_under_an_introduction_is_no_duty_of_the_bidder():
    assert H.under_duty("6.1 The bidder shall:", "(c) have an office in the State of Goa") and H.under_duty("Every tenderer must meet the following conditions -", "own a depot in the State")
    assert H.under_duty("6.1 Eligibility: the firm must", "(c) own a depot in the State")  # no colon at the end
    for lead in ("Each member of the consortium shall", "The participating firm is expected to:", "Bidders are to:", "It is mandatory for the bidder to:", "The service provider must:", "The contractor must:"):
        assert H.under_duty(lead, "(c) have an office in the State of Goa"), lead
    assert not H.under_duty("The bidder shall:", "Page 12 of 90")
    for lead in ("The bidder's bank shall:", "The complaint of a bidder must:", "On being selected, the bidder shall:", "The agency appointed for the audit shall:"):
        assert not H.under_duty(lead, "(c) have an office in the State of Goa"), lead
    for lead in ("6.1 Interested firms should:", "The lead member of the consortium must:", "Qualification requirements. The company shall", "Only such bidders are eligible who:", "The Bidder/OEM must:"):
        assert H.under_duty(lead, "(c) have an office in the State of Goa"), lead
    for lead in ("The vendor shall during the warranty:", "The bidder shall, within 30 days of the award:", "The successful bidder shall:", "The Board shall:", "The bidder may:", "Documents to be attached:", "The bidder shall have an office. The list of the Board:",
                 "13.4 The score of the bidders for the bid shall be worked out as under:"):
        assert not H.under_duty(lead, "(c) have an office in the State of Goa"), lead


FORBIDDEN = ("have an office in the premises of the Board", "own shares in the adviser of the Board", "employ staff of the Board at present")


@pytest.mark.parametrize("text", ["6.1 The firm shall not:\n(a) {0};\n(b) {1};\n(c) {2}.", "6.1 The firm shall not:\n\u2022 {0}\n\u2022 {1}\n\u2022 {2}", "6.1 No firm shall:\n(a) {0};\n(b) {1};\n(c) {2}.",
                                  "6.1 The firm must never:\n- {0}\n- {1}\n- {2}", "6.1 The firm shall not: a) {0}; b) {1}; c) {2}."])
@pytest.mark.parametrize("read", [True, False])
def test_under_an_introduction_that_forbids_no_row_asks_for_what_is_forbidden(monkeypatch, text, read):
    answer = [{"rfp_sl_no": "6.1", "title": t[:14], "start": " ".join(t.split()[:5]), "end": " ".join(t.split()[-3:]), "stage": "bid", "category": "other"} for t in FORBIDDEN] if read else []
    rows, _ = _items(monkeypatch, answer, text.format(*FORBIDDEN))
    for item in FORBIDDEN:
        saying = [r for r in rows if item in r]
        assert saying and all(r.lower().find("not") >= 0 or "never" in r.lower() or "no firm" in r.lower() for r in saying), rows


def test_a_forbidding_introduction_is_said_once_and_only_where_it_belongs():
    def led(req, lead, clause=""):
        return H.with_its_lead({"requirement": req, "stage": "bid", "title": "x", "_lead": lead, "clause_text": clause or req})["requirement"]

    assert led("(a) have an office of the Board", "6.1 The firm shall not:") == "The firm shall not: (a) have an office of the Board"
    for whole in ("The firm shall not: (a) have an office of the Board", "The firm must have an office in the State"):
        assert led(whole, "6.1 The firm shall not:") == whole  # says it itself, or is a sentence of its own
    assert led("(f) not be blacklisted", "6.1 The firm shall:") == "(f) not be blacklisted"
    both = "The firm shall not:\n- have an office of the Board\nThe firm shall:\n- own a depot in the State"
    assert led("own a depot in the State", "", both) == "own a depot in the State"  # the nearest introduction counts
    assert led("have an office of the Board", "", both).startswith("The firm shall not:")


@pytest.mark.parametrize("over", ["The firm shall ensure that it does not:", "Firms are prohibited from the following:", "The firm shall refrain from:", "The firm shall avoid:", "Neither the firm nor its partners shall:",
                                  "Under no circumstances shall the firm:", "The following is not allowed for a firm:", "The firm is not permitted to:", "A firm may not:", "The firm must be free of the following:",
                                  "The firm is barred from:", "Firms which do any of the following shall be rejected:", "The firm shall desist from:", "The firm must stay clear of:"])
@pytest.mark.parametrize("layout", ["6.1 {}\n(a) {};\n(b) {}.", "6.1 {}\n\u2022 {}\n\u2022 {}"])
def test_an_introduction_that_is_not_known_to_ask_plainly_stays_with_its_item(monkeypatch, over, layout):
    answer = [{"rfp_sl_no": "6.1", "title": t[:14], "start": " ".join(t.split()[:5]), "end": " ".join(t.split()[-3:]), "stage": "bid", "category": "other"} for t in FORBIDDEN[:2]]
    rows, _ = _items(monkeypatch, answer, layout.format(over, *FORBIDDEN[:2]))
    assert all(" ".join(over.rstrip(":").split()[-2:]).lower() in r.lower() for r in rows if any(i in r for i in FORBIDDEN[:2])), rows


def test_which_introductions_ask_plainly():
    for said in ("6.1 The bidder shall:", "The bidder must have the following:", "Bidders should meet the following eligibility criteria:", "The bidder is required to submit the following documents:", "Eligibility criteria:", "Tender No:",
                 "The bidder shall comply with all the conditions given below:"):
        assert H.asks_plainly(said), said
    for said in ("The bidder shall not:", "The bidder shall ensure that it does not:", "The bidder must be free of the following:", "Grounds for rejection:", "The bidder shall meet any one of the following:", "Bidders who have:"):
        assert not H.asks_plainly(said), said


def test_an_introduction_does_not_reach_over_the_end_of_its_list():
    def led(req, clause):
        return H.with_its_lead({"requirement": req, "stage": "bid", "title": "x", "_lead": "", "clause_text": clause})["requirement"]

    clause = "The Board may refuse a firm if it has:\n(a) sent a late offer;\n(b) left a sheet out.\nThe offer is opened in public. The Board will read the sums aloud.\nPositive net worth in two years."
    assert led("left a sheet out", clause).startswith("The Board may refuse a firm if it has:")
    assert led("Positive net worth in two years", clause) == "Positive net worth in two years"
    assert led("We confirm that we own a depot", "Subject:\nWe confirm that we own a depot") == "We confirm that we own a depot"


ABOUT_A_FIRM = ("be a firm whose director is an employee of the Board", "work for a company that will compete for this tender", "hold shares in an agency which must audit the Board", "bids that must be signed are sent unsigned")


@pytest.mark.parametrize("over", ["The firm shall not:", "The firm shall refrain from:"])
@pytest.mark.parametrize("layout", ["6.1 {}\n(a) {};\n(b) {};\n(c) {};\n(d) {}.", "6.1 {}\n\u2022 {}\n\u2022 {}\n\u2022 {}\n\u2022 {}"])
def test_an_item_that_only_speaks_of_a_firm_is_no_sentence_of_its_own(monkeypatch, over, layout):
    answer = [{"rfp_sl_no": "6.1", "title": t[:14], "start": " ".join(t.split()[:5]), "end": " ".join(t.split()[-3:]), "stage": "bid", "category": "other"} for t in ABOUT_A_FIRM]
    rows, _ = _items(monkeypatch, answer, layout.format(over, *ABOUT_A_FIRM))
    for item in ABOUT_A_FIRM:
        assert any(item in r for r in rows) and all(over.rstrip(":").split()[-1] in r for r in rows if item in r), rows


def test_a_sentence_with_its_own_subject_needs_no_introduction():
    for said in ("The bidder shall have an office in the State", "Interested firms must own a depot", "Turnover of the firm should be Rs. 4 crore", "Any effort by a bidder to influence the Board may lead to rejection",
                 "Only those bidders, who meet every point of the list, shall be called", "We confirm that we own a depot", "Must have run a depot for a year",
                 "Bidders are required to study the sites", "The bidder is expected to name its partners", "Joint ventures are not allowed", "If any information is found false, then the Board shall reject the bid"):
        assert H.introduction_needed({"requirement": said, "clause_text": ""}, "The firm shall not:", said) == "", said


def test_an_introduction_is_no_item_of_itself(monkeypatch):
    over = "9.2 Pumping Stations\nThe bidder shall establish a set of pumping stations comprising:"
    assert not H.under_duty(" ".join(over.split()), "9.2 Pumping Stations") and not H.under_duty(" ".join(over.split()), over)
    answer = [{"rfp_sl_no": "9.2", "title": "Pumps", "start": "two pumps of 40 bar", "end": "with a gauge each", "stage": "bid", "category": "other"},
              {"rfp_sl_no": "9.2", "title": "Hall", "start": "one hall for the staff", "end": "of the main station", "stage": "bid", "category": "other"}]
    rows, _ = _items(monkeypatch, answer, over + "\n(i) two pumps of 40 bar with a gauge each;\n(ii) one hall for the staff of the main station.")
    assert not any(r.count("Pumping Stations") > 1 or r.rstrip(" :").endswith("Pumping Stations") for r in rows), rows


def test_rows_of_other_lists_get_no_introduction():
    def led(req, clause):
        return H.with_its_lead({"requirement": req, "stage": "bid", "title": "x", "_lead": "", "clause_text": clause})["requirement"]

    kinds = "The firm shall be one of the following:\na) a company\nb) a partnership\n"
    for req in ("In support of Sr. No. 1.1 (b), firm has to furnish its deed", "Bid validity is 180 days", "Rs. 1180/- shall be submitted online with the bid", "The form as per section 9.1 shall be filled in"):
        assert led(req, kinds + req) == req
    parts = "The set-up will be paid in two parts:\n1. half at the start\n2. half at the end\n"
    assert led("Performance deposit 5% of the value", parts + "Performance deposit 5% of the value") == "Performance deposit 5% of the value"  # unclear, no item of the list
    assert led("sent a late offer", "The Board may refuse a firm if it has:\nleft a sheet out\nsent a late offer").startswith("The Board may refuse")  # it may forbid: always


@pytest.mark.parametrize("item", ["bid for another firm in this tender", "bid as a member of two groups", "bid jointly with a barred firm", "at any time, directly or through others, meet the staff who are to judge the bid",
                                  "in support of its bid, any contact with the staff which is not in writing", "contact with the staff of the Board"])
def test_what_may_be_forbidden_never_stands_alone(item):
    for req in (item, f"(b) {item}"):
        said = H.with_its_lead({"requirement": req, "stage": "bid", "title": "x", "_lead": "The firm shall not:", "clause_text": f"The firm shall not:\nown a boat\n{req}"})["requirement"]
        assert said == f"The firm shall not: {req}"
