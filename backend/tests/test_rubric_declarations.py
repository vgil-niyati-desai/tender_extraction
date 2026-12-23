"""Declarations about the bidder's record, the signatory's authority as an eligibility item, and rows that are no bid condition."""
import pytest

from backend.app.rubric.harvest import Clause, bid_by_wording, candidates
from backend.app.rubric.relations import earns_marks, garbled, hosting_spec, is_bid, place_harvested, relate_rows, signatory_authority
from backend.tests.test_rubric_pq_completeness import Relate, row

RECORD = [
    "The bidder must not have shown poor performance in any contract awarded during the last five years.",
    "The bidder should not have abandoned any work awarded to it, nor should any of its contracts have been terminated for default.",
    "We confirm that none of our contracts was terminated by a client before completion.",
    "The agency shall have a clean record without any contract rescinded or left incomplete.",
    "The firm has not been penalised for non-performance or delay in any government project.",
    "The bidder has never withdrawn its bid after being declared L1.",
    "The bidder should not have backed out after emerging as the lowest bidder in any tender in the last three years.",
    "We have not refused to accept a work order or sign a contract after having been found L-1.",
    "The firm must not have withdrawn its offer after opening of price bids.",
]


def new(text, stage="bid", sl="", cat="other", **k):
    return dict(row(None, text, "p.6", sl, cat), harvested=True, stage=stage, **k)


@pytest.mark.parametrize("text", RECORD)
def test_a_declaration_about_the_record_is_a_bid_condition(text):
    assert bid_by_wording(text) and candidates([Clause("4", "f.pdf", [1], text)])
    rows, _ = place_harvested([], [new(text)], Relate(stage="submission"), None)  # whatever the stage check says
    assert len(rows) == 1 and is_bid(rows[0])


@pytest.mark.parametrize("text", RECORD)
def test_it_is_not_folded_into_non_blacklisting(text):
    out, _ = relate_rows([row("PQ-1", "The bidder must not be blacklisted by any government department.", cat="blacklisting_debarment")],
                         [row("PQ-H1", text, "p.6", "9")], Relate({text[:20]: ("same", "must not be blacklisted", "same")}), None)
    kinds = ("performance", "abandon", "terminated", "rescinded", "withdrawn", "backed out")
    assert len(out) == 2 or not any(k in text for k in kinds)


@pytest.mark.parametrize("text", [
    "The contractor shall not abandon the work during the contract period.",
    "The authority may terminate the contract if the service provider does not perform.",
    "A bid once submitted shall not be withdrawn during its validity.",
    "Has the applicant been penalised for poor performance and not completed a contract? Yes/No",
    "No bidder shall withdraw the bid after the deadline.",
])
def test_terms_of_the_contract_and_of_the_bid_are_no_declaration(text):
    from backend.app.rubric.harvest import clean_record
    assert not clean_record(text)


SIGN = ["The person signing the bid must be duly authorised by the bidder through a power of attorney or board resolution.",
        "Authorisation of the signatory: Board resolution / Power of attorney in favour of the person signing the tender.",
        "The bid should be signed by an authorised signatory holding a valid power of attorney.",
        "The bidder should submit a letter of authorisation for the signatory of the bid."]


@pytest.mark.parametrize("text", SIGN)
@pytest.mark.parametrize("stage", ["bid", "submission"])
@pytest.mark.parametrize("verdict", ["submission", "none"])
def test_the_signatorys_authority_is_a_condition_in_an_eligibility_list_only(text, stage, verdict):
    assert signatory_authority(row("PQ-1", text))
    items = [row("PQ-1", "The bidder should be a registered company.", sl="4.1"), row("PQ-2", "Turnover of Rs 5 crore in three years.", sl="4.2", cat="turnover")]
    rows, _ = place_harvested(items, [new(text, stage, "4.3")], Relate(stage=verdict), None)
    assert any(text in r["requirement"] and is_bid(r) for r in rows)
    rows, _ = place_harvested([], [new(text, stage, "", section_heading="Eligibility criteria")], Relate(stage=verdict), None)
    assert any(text in r["requirement"] and is_bid(r) for r in rows)
    rows, _ = place_harvested(items, [new(text, "submission", "12.7")], Relate(stage="submission"), None)  # how the bid is signed
    assert not any(text in r["requirement"] and is_bid(r) for r in rows)


def test_a_signatory_who_only_attests_papers_is_no_condition():
    assert not signatory_authority(row("PQ-1", "All supporting documents must be attested by the authorised signatory."))
    assert not signatory_authority(row("PQ-1", "Every page of the bid shall be signed and stamped."))


@pytest.mark.parametrize("text,scores", [
    ("Office in the district with full-time technical staff. Document required: GST certificate. 5 Marks", True),
    ("More than 100 employees: 10 marks; more than 200 employees: 15 marks", True), ("ISO 27001 certification - Maximum marks 5", True),
    ("The bidder must have an average turnover of Rs 5 crore.", False), ("The bidder shall have three access points per floor in one installed site.", False),
])
def test_a_row_that_says_what_it_scores_is_no_bid_condition(text, scores):
    assert earns_marks(row("PQ-1", text)) is scores
    rows, _ = place_harvested([], [new(text)], Relate(), None)
    assert any(map(is_bid, rows)) is not scores


@pytest.mark.parametrize("text,bad", [
    (".pdf HR certificate .pdf Copy of the ISO certificate .pdf client list", True),
    ("Sr Sr Particulars Particulars Details Details Remarks 1 2 3 Yes", True), ("1 2 3 4 a b c Turnover 5 6 7 Entity 8 9", True),
    ("Average annual turnover of Rs 5 crore in the last 3 financial years", False), ("Minimum 5 projects in 3 years for 2 clients", False),
    ("The bidder should have ISO 9001, ISO 27001 and CMMI Level 3 certificates.", False),
    ("Three similar works of 40 % or two of 50 % or one of 80 % of the estimated cost", False),
])
def test_cells_run_together_are_no_condition(text, bad):
    assert garbled(row("PQ-1", text)) is bad


@pytest.mark.parametrize("text,spec", [
    ("The application shall be hosted on a cloud with auto-scaling and 99.5% uptime.", True), ("The hosting environment should provide 16 GB RAM and 8 vCPU per server.", True),
    ("The portal must be hosted in a data centre in India.", True), ("The bidder should own a Tier III data centre in India.", False),
    ("The bidder should have hosted three applications on a government cloud.", False), ("The cloud service provider should be empanelled by the ministry.", False),
])
def test_how_the_system_is_hosted_is_a_specification_outside_the_eligibility_list(text, spec):
    assert hosting_spec(row("PQ-1", text, sl="7.4"), []) is spec
    items = [row("PQ-1", "The bidder should be a registered company.", sl="5.10"), row("PQ-2", "Turnover of Rs 5 crore.", sl="5.12")]
    assert not hosting_spec(row("PQ-3", text, sl="5.11"), items)  # an item of the eligibility list


@pytest.mark.parametrize("own,cat,rule,rule_cat", [
    ("The bidder shall be a company registered under the Companies Act.", "legal_entity", "The bidder may bid as a single entity or as a consortium of not more than three members, including the lead member.", "jv_consortium"),
    ("The bidder shall possess a valid ISO 9001 certificate.", "certification", "The quality certifications shall be held by the Lead Member; an Other Member may supplement them.", "certification"),
])
def test_a_rule_for_a_consortium_is_no_version_of_the_bidders_own_condition(own, cat, rule, rule_cat):
    for first, second in (((own, cat), (rule, rule_cat)), ((rule, rule_cat), (own, cat))):
        out, _ = relate_rows([row("PQ-1", first[0], cat=first[1])], [row("PQ-H1", second[0], "p.8", "2.2", second[1])], Relate({second[0][:24]: ("version", first[0][10:40], "new")}), None)
        assert [r["requirement"] for r in out] == [first[0], second[0]] and not any(r.get("variants") for r in out)


def test_two_versions_of_one_consortium_rule_are_still_one_row():
    out, _ = relate_rows([row("PQ-1", "The bidder must declare whether it bids as a consortium; the lead partner is then responsible.", cat="jv_consortium")],
                         [row("PQ-H1", "Consortium bidding is strictly not allowed.", "p.8", "5.2", "jv_consortium")], Relate({"Consortium bidding": ("version", "must declare", "new")}), None)
    assert len(out) == 1 and len(out[0]["variants"]) == 2


def test_who_may_bid_with_partners_is_titled_and_filed_as_such():
    from backend.app.rubric.separate import separate_rows
    out, _ = separate_rows([row("PQ-1", "The Bidder may participate either as a Single Entity or as a Consortium of not more than three members. Subcontracting of the Contract is not permitted.", sl="2.2")])
    assert [(r["title"], r["category"]) for r in out] == [("Single entity or consortium", "jv_consortium"), ("No sub-contracting", "jv_consortium")]
