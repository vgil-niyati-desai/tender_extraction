"""Rows that are no live bid condition: device specifications, rules for counting proof, cases that do not arise, the price evaluation."""
import pytest

from backend.app.rubric.relations import (component_spec, counting_rule, device_sheet, is_bid, mark_not_applicable, optional_claim, place_harvested, price_evaluation)
from backend.tests.test_rubric_pq_completeness import Relate, row


def new(text, sl="", cat="other", **k):
    return dict(row(None, text, "p.21", sl, cat), harvested=True, **k)


@pytest.mark.parametrize("text,spec", [
    ("Handheld device: 6 inch display, 4 GB RAM, 5000 mAh battery, IP65 rated", True), ("The tablets should have an 8 inch screen and at least 64 GB storage.", True),
    ("The biometric device shall support 1:N matching.", True), ("Each kiosk must have a thermal printer.", True), ("GPS units should have a battery backup of 8 hours.", True),
    ("The bidder should have supplied 500 devices to a municipal body.", False), ("The device manufacturer (OEM) must have a service centre in the State.", False),
    ("The bidder must own a data centre with 10 Gbps links and 20 racks.", False),
])
def test_a_device_specification_is_no_bid_condition(text, spec):
    assert (component_spec(row("PQ-1", text)) or device_sheet(row("PQ-1", text))) is spec
    rows, _ = place_harvested([], [new(text)], Relate(), None)
    assert any(map(is_bid, rows)) is not spec


@pytest.mark.parametrize("text,rule", [
    ("Only completed projects supported by a client certificate will be considered.", True), ("Work orders without a completion certificate shall not be accepted as proof.", True),
    ("Projects executed as a sub-contractor will not be counted as experience.", True), ("Purchase orders issued in the last seven years only will be taken into account. Ongoing works shall not be considered.", True),
    ("Credentials, turnover and manpower of parent or group companies shall not be considered.", False), ("The bidder must have completed three projects; only government projects will be considered.", False),
    ("Bids of debarred firms shall not be considered.", False), ("At least two projects of Rs 1 crore shall be considered as the minimum.", False),
])
def test_a_rule_for_counting_proof_goes_to_the_experience_it_is_about(text, rule):
    if text.startswith("Purchase orders"):
        text = text.replace("taken into account", "taken")
    assert counting_rule(row("PQ-1", text)) is rule
    exp = row("PQ-1", "The bidder must have completed three similar works in the last seven years.", cat="experience_similar_works", evidence_required="Work orders")
    rows, info = place_harvested([exp], [new(text)], Relate(), None)
    assert (len([r for r in rows if is_bid(r)]) == 1) is rule and info["relations"]["counting_rules"] == int(rule)
    if rule:
        assert text in rows[0]["evidence_required"] and rows[0]["evidence_required"].startswith("Work orders; ") and rows[0]["counting_rules"] == text


def test_without_an_experience_row_a_counting_rule_is_not_lost():
    rows, _ = place_harvested([], [new("Only completed projects supported by a client certificate will be considered.")], Relate(), None)
    assert len(rows) == 1


@pytest.mark.parametrize("text", [
    "In case of a joint venture, the lead partner shall meet 60 % of the turnover.", "Where the bid is submitted by a consortium, each member shall sign the agreement.",
    "If the bidder participates as a consortium, the agreement shall be enclosed.", "The members of the consortium shall be jointly and severally liable.", "The lead member shall hold at least 51 % of the shares.",
])
def test_a_clause_for_a_consortium_does_not_apply_when_the_tender_bars_it(text):
    ban = row("PQ-1", "Consortium or joint venture is not allowed.", cat="jv_consortium")
    r = {"tender_meta": {}, "pq_criteria": [dict(ban), row("PQ-2", text, cat="jv_consortium")]}
    assert mark_not_applicable(r) == 1 and r["pq_criteria"][1]["status"] == "not_applicable" and is_bid(r["pq_criteria"][0])
    r = {"tender_meta": {"consortium_jv_allowed": {"allowed": False, "conditions": "Consortium is not permitted."}}, "pq_criteria": [row("PQ-2", text, cat="jv_consortium")]}
    assert mark_not_applicable(r) == 1
    # nothing printed about it, or allowed: the row stays live
    for meta, more in (({"consortium_jv_allowed": {"allowed": False, "conditions": None}}, []), ({}, [row("PQ-3", "A consortium of up to three members is allowed.", cat="jv_consortium")])):
        r = {"tender_meta": meta, "pq_criteria": [row("PQ-2", text, cat="jv_consortium"), *more]}
        assert mark_not_applicable(r) == 0 and is_bid(r["pq_criteria"][0])


@pytest.mark.parametrize("text,claim", [
    ("In case any bidder is seeking exemption from the turnover criteria, the supporting documents must be uploaded.", True), ("If the bidder claims MSE benefits, the Udyam certificate shall be enclosed.", True),
    ("If the bidder is a company, the certificate of incorporation shall be enclosed.", False), ("Bidders must have a turnover of Rs 5 crore; start-ups are exempted.", False),
])
def test_a_clause_only_for_who_claims_a_benefit_is_no_condition(text, claim):
    assert optional_claim(row("PQ-1", text)) is claim


@pytest.mark.parametrize("text,price", [
    ("The financial bids of the technically qualified bidders shall be opened and the lowest offer ranked L1.", True), ("Commercial evaluation: the quoted price including taxes will be compared for all bidders.", True),
    ("The work will be awarded to the bidder with the lowest quoted rate.", True), ("The bidder should have an average turnover of Rs 5 crore; price bids of others will not be opened.", False),
    ("The bidder has never withdrawn its price bid after being declared L1.", False), ("The price bids of blacklisted bidders shall not be opened.", False),
])
def test_the_price_evaluation_is_a_later_stage(text, price):
    assert price_evaluation(row("PQ-1", text)) is price
    rows, _ = place_harvested([], [new(text)], Relate(), None)
    assert (rows[0]["stage"] == "later_stage") is price


# worded after the real clauses of the third test ----------------------------------------------------------------------

def test_a_device_sheet_that_asks_to_confirm_compliance_is_still_a_sheet():
    text = "Bidders shall confirm compliance against each parameter at Form 2. Processor: 1.6 GHz octa-core. Memory: 4 GB RAM; 32 GB storage. Battery: 4000 mAh or higher. Camera: 8 MP."
    assert device_sheet(row("PQ-1", text)) and not device_sheet(row("PQ-1", "The bidder shall own test devices with 4 GB RAM and 32 GB storage."))


def test_proof_rules_go_to_every_condition_they_name():
    have = [row("PQ-1", "The bidder shall have an average annual turnover of Rs 3 crore.", cat="turnover", evidence_required="Audited accounts"), row("PQ-2", "The bidder shall have a positive net worth.", cat="net_worth"),
            row("PQ-3", "The bidder shall have executed two similar projects.", cat="experience_similar_works"), row("PQ-4", "The bidder shall have a local office.", cat="local_presence")]
    whose = new("Turnover, net worth and experience shall be reckoned in respect of the bidding entity itself.")
    instead = new("Where the audited accounts of the last year have not been finalised by the bid date, provisional accounts certified by a Chartered Accountant may be submitted with an undertaking.")
    rows, info = place_harvested(have, [whose, instead], Relate(), None)
    assert len(rows) == 4 and info["relations"]["counting_rules"] == 2
    ev = {r["id"]: r.get("evidence_required") or "" for r in rows}
    assert "bidding entity" in ev["PQ-1"] and "provisional" in ev["PQ-1"] and ev["PQ-1"].startswith("Audited accounts")
    assert "bidding entity" in ev["PQ-2"] and "provisional" in ev["PQ-2"] and "bidding entity" in ev["PQ-3"] and "provisional" not in ev["PQ-3"] and not ev["PQ-4"]


@pytest.mark.parametrize("text,stage,note", [
    ("A Bidder may be an Indian entity or a foreign entity. A foreign entity shall register as a company in India within six months of the Letter of Intent.", "post_award", True),
    ("Foreign bidders shall submit their accounts converted into Indian rupees.", "bid", True), ("Bidders from a country sharing a land border shall be registered with the competent authority.", "bid", False),
    ("Foreign firms are not eligible to bid.", "bid", False),
])
def test_what_is_asked_of_foreign_bidders_only(text, stage, note):
    r = {"tender_meta": {}, "pq_criteria": [row("PQ-1", text, cat="legal_entity")]}
    mark_not_applicable(r)
    assert r["pq_criteria"][0]["stage"] == stage and bool(r["pq_criteria"][0].get("applies_if")) is note


def test_a_ban_on_influence_inside_the_price_evaluation_is_cut_out_of_it():
    text = ("Stage 2 - Commercial evaluation (1) All qualified Bidders shall be notified of the commercial bid opening. (2) The commercial bids of only those Bidders who have qualified shall be opened. "
            "Any attempt by a Bidder to influence the evaluation may result in the rejection of its bid. (3) The total price shall be computed for each commercial bid.")
    rows, _ = place_harvested([], [new(text)], Relate(), None)
    assert [(r["stage"], "influence" in r["requirement"]) for r in rows] == [("bid", True), ("later_stage", False)]
