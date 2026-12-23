"""Eligibility completeness: nothing a bidder could fail is folded away, skipped or invented. Mocked / offline only.

Every rule is tried on several wordings / layouts of the same situation and on one that must not trigger it."""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

from backend.app.rubric.fact_enrich import place_facts
from backend.app.rubric.harvest import (Clause, _combine_parts, _passage, one_row_per_list, bid_by_wording, candidates, verify_new_rows, cut_text, first_sentences, harvest, join_units, keep_with_list, left_out,
                                        needs_second_look, printed_on, states_a_rule,                                        segment, stage_answers, strip_signature, units, with_its_list)
from backend.app.rubric.relations import (asks_nothing, fee_handling, fix_polarity_titles, fold_version, harder, join_declarations, mark_who_applies, buyer_or_letter_talk, name_the_conduct, places, subject, names_a_document, general_acceptance, is_form_field, only_a_preference, only_bid_validity, pact_text, place_harvested, says_nothing_itself, spec_line, relate_rows, restates,
                                          scored_not_required)
from backend.app.rubric.repair import missing_clause_numbers, scale_groups, validation_gaps
from backend.app.rubric.validate import Page, Sources, validate


def row(rid, req, page="rfp.pdf p.5", sl="1", cat="other", **k):
    return {"id": rid, "rfp_sl_no": sl, "title": k.pop("title", req[:30]), "requirement": req, "source_quote": req, "rfp_page": page,
            "stage": "bid", "status": "active", "category": cat, **k}


class Relate:
    """Answers the relation question from {part of the asked row's text: (relation, part of the other row's text, stricter)}."""

    def __init__(self, answers=None, stage="bid"):
        self.answers, self.stage, self.calls = answers or {}, stage, []

    def chat(self, **kw):
        user = kw["messages"][1]["content"]
        self.calls.append(kw["purpose"])
        if kw["purpose"] != "rubric_relate":
            ns = re.findall(r"(?m)^R(\d+): \[clause", user)
            return SimpleNamespace(content=json.dumps({"rows": [{"n": int(n), "stage": self.stage} for n in ns]}), finish_reason="stop")
        lines = dict(re.findall(r"(?m)^(\d+)\. (\[.*)$", user.split("\n\n")[0]))
        out = []
        for n in re.findall(r"\d+", user.rsplit("ROWS ASKED:", 1)[1]):
            rel, of, stricter = next((v for k, v in self.answers.items() if k in lines[n]), ("different", None, None))
            m = next((k for k, t in lines.items() if of and of in t and int(k) < int(n)), None)
            out.append({"n": int(n), "relation": rel, "of": m, "stricter": {"new": n, "old": m}.get(stricter), "difference": "values differ"})
        return SimpleNamespace(content=json.dumps({"rows": out}), finish_reason="stop")


# M1 - a restatement may be folded, anything with its own value / standard / negation may not ---------------------------


@pytest.mark.parametrize("text", [
    "The bidder should have valid GST certificate and PAN.",
    "Whether bidder should have valid GST certificate and PAN",
    "Bidder should have valid PAN and GST certificate",
])
def test_a_restatement_is_recognised_by_code(text):
    assert restates(text, row("PQ-1", "The bidder should have valid GST certificate and PAN. Self-certified copies."))


@pytest.mark.parametrize("text,own", [
    ("The bidder shall have an average turnover of Rs 5 crore in the last three years", "The bidder shall have a turnover of Rs 5 crore in any one of the last 2 years"),
    ("Mandatory certifications: ISO 27001 and PCI DSS", "The bidder must hold valid ISO 9001 certification"),
    ("Consortium bidding is not allowed for the bidder", "The bidder must declare whether bidding individually or as a consortium, bidding allowed"),
    ("The data centre shall be Tier IV certified", "The data centre shall be Tier III certified"),
    ("More than 100 permanent employees with PF and ESI registration", "The company is not blacklisted; self-declaration of permanent employees"),
])
def test_a_different_value_standard_or_negation_is_never_a_restatement(text, own):
    assert not restates(text, row("PQ-1", own))


ENTITY = "The Main Bidder and the Consortium Partner, if any, must be a registered company in {}India, registered under the Companies Act and operating for five years"


def test_one_new_word_can_be_another_condition():
    assert not restates(ENTITY.format("Karnataka, "), row("PQ-1", ENTITY.format("")))
    assert not restates("The bidder shall have an average turnover of Rs 5 crore in three years", row("PQ-1", "The bidder shall have a turnover of Rs 5 crore in three years"))
    assert restates("Whether the main bidder has uploaded a certified copy of the GST certificate", row("PQ-1", "The bidder shall have a GST certificate"))


@pytest.mark.parametrize("a,b,want", [
    ("registered in Kerala", "registered in India", "a"), ("Consortium is not allowed", "Consortium is allowed with two members", "a"),
    ("Rs 5 crore in any one of the last three years", "Average of Rs 5 crore over the last three years", "b"),
    ("not blacklisted by the Government of Kerala", "not blacklisted by any Government", None), ("ISO 9001", "ISO 27001", None)])
def test_what_code_can_tell_about_strictness(a, b, want):
    assert harder(a, b) == want


@pytest.mark.parametrize("paper", ["Audited Financial Statement of 3 years", "Copy of the VAPT Certificate", "Work Orders and client certificates", "Not permitted."])
def test_a_line_of_a_document_list_is_no_version_of_the_condition_it_proves(paper):
    out, _ = relate_rows([row("PQ-6", "Average annual turnover of Rs 10 crore in the last three years")], [row("PQ-H2", paper, "portal.html p.1")],
                         Relate({paper[:12]: ("version", "Average annual", "old")}), None)
    assert len(out) == 1 and "variants" not in out[0] and "needs_review" not in out[0]


@pytest.mark.parametrize("old,new,rows", [
    ("The bidder must participate directly as the provider", "No consortium will be allowed for submission of bids", 2),
    ("The data centre shall comply with ISO 27001", "The data centre shall comply with SOC 1, SOC 2 and PCI DSS", 2),
    ("Turnover certificate from a CA", "The turnover must be Rs 12 crore", 2),
    ("Consortium is not allowed", "No joint venture will be allowed for this work", 1),
    ("The bidder shall be a company or a consortium subject to clause 2", "A consortium of not more than three members may participate", 2),
    ("Consortium / Joint Venture Not permitted.", "Each Bidder shall submit only one Bid. Joint Venture Bids shall not be accepted.", 2),
    ("The data centre shall comply with ISO 27001 and PCI DSS", "Data centre compliance with PCI DSS is needed", 1)])
def test_same_is_not_believed_when_the_text_adds_a_rule_standard_or_amount(old, new, rows):
    out, _ = relate_rows([row("PQ-1", old)], [row("PQ-H2", new)], Relate({new[:20]: ("same", old[:15], None)}), None)
    assert len(out) == rows


@pytest.mark.parametrize("a,b,apart", [
    ("Minimum of 4 ERP projects with one for a PSU with turnover of Rs 450 crore", "At least one project of COTS and network in the last five years", True),
    ("Similar work in the last 7 years: one work of Rs 36 crore", "Similar services over the last 3 years costing 80% of the estimate", True),
    ("Live in at least 20 banks as of 31.12.2025", "Implemented the hosted model for at least 20 banks in India", False),
    ("3 projects in the last 5 years", "2 projects in the last 5 years", False)])
def test_two_projects_to_prove_are_not_versions_of_one(a, b, apart):
    out, _ = relate_rows([row("PQ-1", a, cat="experience_similar_works")], [row("PQ-H2", b, cat="experience_similar_works")],
                         Relate({b[:20]: ("version", a[:15], "old")}), None)
    assert (len(out) == 2) is apart


@pytest.mark.parametrize("req,cat,page,spec", [
    ("Each server should have redundant hot-pluggable power supplies and fans", "spec_compliance", "3.1 Technical specification of servers", True),
    ("The storage shall support RAID 6", "other", "Storage requirements", True),
    ("Router should be IPv6 ready", "spec_compliance", "Router and SD-WAN", True),
    ("The solution must be capable of two-factor authentication", "spec_compliance", "5. Eligibility criteria", False),
    ("The bidder should offer servers of one OEM", "spec_compliance", "Technical specification", True),
    ("The storage shall be ISO 27001 compliant", "spec_compliance", "Technical specification", False),
    ("The vendor shall provision the database servers on certified hardware and mention the IOPS", "spec_compliance", "3.2 Technical Specifications for storage", True),
    ("The following licences needs to be provided with the storage", "certification", "Technical Specification - storage", True),
    ("The bidder shall have ten certified engineers", "technical_capacity", "Technical Specification - storage", False),
    ("The bidder shall provision servers", "spec_compliance", "Eligibility criteria and technical specification", False),
    ("Average turnover of Rs 5 crore", "turnover", "Annexure", False)])
def test_equipment_specification_lines_are_not_bid_conditions(req, cat, page, spec):
    assert spec_line(row("PQ-H1", req, "f.pdf p.64", cat=cat), {("f.pdf", 63): "x", ("f.pdf", 64): page}) is spec


def test_the_clauses_of_an_integrity_pact_are_not_conditions_but_signing_it_is():
    pages = {("ip.pdf", 1): "FORMAT OF PRE-CONTRACT INTEGRITY PACT", ("ip.pdf", 2): "2.2 ..."}
    assert pact_text(row("PQ-H1", "The Bidder/Contractor undertakes that it has not offered any bribe", "ip.pdf p.2"), pages)
    assert not pact_text(row("PQ-H1", "Only those Bidders who have entered into Integrity Pact shall be eligible to participate", "ip.pdf p.2"), pages)
    assert states_a_rule(row("PQ-H1", "Only those Bidders who have entered into Integrity Pact shall be eligible to participate."))
    assert states_a_rule(row("PQ-H1", "Entering into Integrity Pact is a basic qualifying requirement."))


@pytest.mark.parametrize("text,empty", [
    ("Bidder should fulfill the following Minimum Qualifying Requirement for this tender: Sr. No. Criteria", True),
    ("Bidder shall submit only the relevant credentials against the Technical Evaluation Criteria", True),
    ("The bidder must satisfy all the above eligibility criteria.", True),
    ("The use of term Lead Member in the Tender means the Lead Bidder who will be the leading party", True),
    ("The bidder must meet the following criteria: turnover of Rs 5 crore", False), ("The bidder must meet the requirements of ISO 27001", False),
    ("Similar work means at least one ERP project of Rs 2 crore", False), ("The solution must meet the Tier IV criteria", False),
    ("We hereby declare that we qualify and fulfil all the eligibility criteria mentioned in the EoI.", True)])
def test_a_pointer_or_a_definition_is_no_condition(text, empty):
    assert says_nothing_itself(row("PQ-H1", text)) is empty


def test_a_passage_cites_the_page_it_is_printed_on():
    pages = {("f.pdf", 7): "Functional list a b c", ("f.pdf", 8): "Router should have a 20 Mbps\nlicense and must be", ("f.pdf", 9): "delivered with full support for the IPv6 protocol."}
    assert printed_on("Router should have a 20 Mbps license", "f.pdf", [7, 8, 9], pages) == [8]
    assert printed_on("Router should have a 20 Mbps license and must be delivered with full support for the IPv6 protocol", "f.pdf", [7, 8, 9], pages) == [8, 9]
    assert printed_on("nothing like that is printed", "f.pdf", [7, 8, 9], pages) == []


@pytest.mark.parametrize("text,nothing", [
    ("Experience of the System Integrator and local presence. Others - RELEVANT DOCUMENT", True), ("Copy of the registration certificate", True),
    ("Capabilities of Vendor", True), ("Valid GST registration", False), ("PAN and GSTIN", False), ("ISO 9001 certificate", False),
    ("Experience of 20 banks", False), ("Office in Kerala", False), ("Experience in atleast two cities", False)])
def test_a_topic_without_a_demand_is_no_condition(text, nothing):
    assert asks_nothing(row("PQ-H1", text)) is nothing


def test_the_facts_declared_in_one_letter_are_one_row_that_lists_them_all():
    def dec(i, t, page="rfp.pdf p.35", **k):
        return dict(row(f"PQ-H{i}", t, page, f"6.4.{i}"), harvested=True, **k)
    rows = [row("PQ-1", "The bidder must not be blacklisted"), dec(1, "We have not been convicted of any offence under the Prevention of Corruption Act."),
            dec(2, "I/We certify that no investigation by a regulatory authority is pending against us.", "rfp.pdf p.36"),
            dec(3, "We have more than 100 employees on our rolls."), dec(4, "We certify that the data centre complies with SOC 1."),
            dec(5, "We have not been declared bankrupt in the last three years.", "other.pdf p.36"),
            dec(6, "The bidder shall have an office in the city.")]
    out, joined = join_declarations(rows)
    assert joined == 1 and [r["id"] for r in out] == ["PQ-1", "PQ-H1", "PQ-H3", "PQ-H4", "PQ-H5", "PQ-H6"]
    assert "convicted" in out[1]["requirement"] and "no investigation" in out[1]["requirement"] and out[1]["parts"][0]["rfp_page"] == "rfp.pdf p.36"


def test_ligature_characters_are_read_as_their_letters():
    from backend.app.rubric.doc_extract import fix_glyphs

    assert fix_glyphs("disquali\u03d0ication of Corpora\u019fon, a\u01a9ached \ufb01le, o\ufb03ce") == "disqualification of Corporation, attached file, office"
    assert fix_glyphs("\u03d0 = 45\u00b0 and \u019f") == "\u03d0 = 45\u00b0 and \u019f" and fix_glyphs("") == "" and fix_glyphs(None) is None


@pytest.mark.parametrize("req,who", [
    ("The Consortium shall nominate one member as the Lead Member through a Power of Attorney.", ["consortium"]),
    ("All members of the Consortium shall be jointly and severally liable.", ["consortium"]),
    ("Lead Member shall execute not less than 51% of the work.", ["consortium"]),
    ("In case of a joint venture, each partner shall have GST registration.", ["consortium"]),
    ("The CSP should be MeitY empanelled for data centre and DR.", ["cloud_service_provider"]),
    ("The OEM shall not be under any declaration of blacklisting.", ["oem"]), ("Firewall OEM should have an office in India.", ["oem"]),
    ("Consortium is not allowed.", None), ("The bidder shall be an authorised partner of the OEM.", None),
    ("Bidder should have MeitY empanelment or tie up with a Cloud Service Provider.", None)])
def test_a_row_that_binds_only_one_kind_of_party_says_so(req, who):
    r = {"pq_criteria": [{"requirement": req}, {"requirement": req, "applies_to_bidder_type": ["startup"]}]}
    mark_who_applies(r)
    assert r["pq_criteria"][0].get("applies_to_bidder_type") == who and r["pq_criteria"][1]["applies_to_bidder_type"] == ["startup"]


OWN = "The Bidder should have implementation experience of the e-Office solution in at least one bank"
RECORD = "The proposed e-Office solution should have been implemented in at least one bank"


@pytest.mark.parametrize("answer", ["same", "version", "different"])
def test_the_bidders_own_experience_and_the_products_record_stay_two_rows(answer):
    a, b = (row(i, t, cat="experience_similar_works") for i, t in (("PQ-9", RECORD), ("PQ-H10", OWN)))
    out, _ = relate_rows([a], [b], Relate({"implementation experience": (answer, "proposed e-Office", "old")}), None)
    assert len(out) == 2
    again = row("PQ-H11", "The bidder must have implementation experience of the e-Office solution in at least one bank", cat="experience_similar_works")
    assert len(relate_rows([dict(b, id="PQ-10")], [again], Relate(), None)[0]) == 1  # the same subject: one row


@pytest.mark.parametrize("text,who", [
    (OWN, "bidder"), (RECORD, "product"), ("Proposed COTS ERP should have been implemented in 10 units", "product"),
    ("The OEM must have an office in India", "oem"), ("Minimum 5 projects", None), ("The firm shall have live ERP projects", "bidder")])
def test_whose_condition_a_sentence_states(text, who):
    assert subject(text) == who


def test_every_rule_of_a_note_is_a_clause_of_its_own():
    table = "\n".join(f"{i}. The bidder shall hold certificate {i}, valid on the bid date and issued by the competent authority of the State." for i in range(1, 10))
    note = "Note: Consortium is not allowed. If OEM is participating in the bid process, then the bids from its authorized partners shall be rejected."
    us = units(Clause("5", "f", [33], f"{table}\n{note}"))
    a, b = (next(u for u in us if k in u.text) for k in ("Consortium", "authorized partners"))
    assert a is not b and a.alone and b.alone
    for u in us:
        u.stage = "bid"
    assert [u.text for u in join_units(us)][-2:] == [a.text, b.text]
    r = row("PQ-H1", "If OEM is participating in the bid process, then the bids from its authorized partners shall be rejected.")
    out, _ = relate_rows([row("PQ-2", "The bidder should be the OEM or its authorized partner")], [r], Relate({"participating": ("same", "should be the OEM", None)}), None)
    assert len(out) == 2 and states_a_rule(r)


@pytest.mark.parametrize("text,talk", [
    ("The Bank reserves the right to reject any or all bids without assigning any reason.", True),
    ("The authority may at its sole discretion ask for a presentation.", True),
    ("We undertake that, if our bid is accepted, we will strictly observe the laws against fraud and corruption.", True),
    ("We hereby confirm that we have submitted the EMD of the requisite amount.", True),
    ("The Bank reserves the right to reject any bid if a material misrepresentation is made.", False),
    ("We certify that we are not blacklisted; this offer is made in good faith.", False),
    ("The bidder must have an office in the city; the authority reserves the right to visit it.", False),
    ("This is to certify that we undertake total responsibility for the defect free operation of the project.", False)])
def test_the_buyers_rights_and_covering_letter_phrases_are_no_conditions(text, talk):
    assert buyer_or_letter_talk(row("PQ-H1", text)) is talk


def test_misconduct_is_titled_by_the_conduct():
    r = row("PQ-H1", "The client may reject any tender if a material misrepresentation is made.", title="Right to reject any or all Tenders")
    name_the_conduct(r)
    assert r["title"] == "No misrepresentation of facts"
    r = row("PQ-H1", "Bids received late shall be rejected.", title="Rejection of late bids")
    name_the_conduct(r)
    assert r["title"] == "Rejection of late bids"


@pytest.mark.parametrize("line,heading", [
    ("Annexure - IV", True), ("ANNEXURE-A (Undertaking)", True), ("Appendix IA", True), ("Form 7: Turnover", True), ("Form10", True), ("Section VII Eligibility", True),
    ("Schedule B", True), ("partners shall be rejected.", False), ("Partner, if any, should have valid", False), ("annexures thereof.", False),
    ("formats and as prescribed in the document", False), ("Form Of Contract", False), ("SCHEDULE OF TENDER", False), ("Partial submissions are rejected", False),
    ("section of the bid shall be signed", False)])
def test_a_heading_has_a_label_and_running_text_is_no_heading(line, heading):
    ids = [c.id for c in segment([{"file": "f.pdf", "page": 1, "text": f"1.1 The bidder shall sign the bid and its\n{line}\nwith the seal of the firm."}])]
    assert (len(ids) == 2) is heading, ids


def test_a_long_clause_is_never_cut_inside_a_word():
    text = "4.1 Conditions\n" + "\n".join(f"Sentence {i} of the clause about registration and consortium matters of the bidder." for i in range(1, 160))
    parts = [c.text for c in segment([{"file": "f.pdf", "page": 1, "text": text}])]
    assert len(parts) > 2 and all(p.strip().endswith(".") for p in parts) and re.sub(r"\s", "", "".join(parts)) == re.sub(r"\s", "", text)


@pytest.mark.parametrize("text,found", [
    ("a company registered in Kerala", {"kerala"}), ("an office within the State of Bihar", {"bihar"}), ("offices in Tamil Nadu or in Goa", {"tamil nadu", "goa"}),
    ("Head Office of the Bank situated at Panbazar, Guwahati, Assam", set()), ("not blacklisted by the Government of Karnataka", set())])
def test_a_state_in_an_address_is_no_limit(text, found):
    assert places(text) == found


def test_a_clause_that_only_asks_for_papers_never_governs():
    table = [row("PQ-5", "The Bidder should have a valid GSTIN and PAN.", cat="tax_registration")]
    papers = row("PQ-H9", "The Bidder shall submit documentary proof of any claim, proof of incorporation, PAN Card and GST registration.", cat="tax_registration")
    out, _ = relate_rows(table, [papers], Relate({"documentary proof": ("version", "valid GSTIN", "new")}), None)
    assert len(out) == 1 and out[0]["requirement"].startswith("The Bidder should have") and "variants" not in out[0]


def test_a_state_limit_called_the_same_by_the_model_is_still_a_version_and_governs():
    out, _ = relate_rows([row("PQ-1", ENTITY.format(""), cat="legal_entity")], [row("PQ-H2", ENTITY.format("Karnataka, "), "portal.html p.1", cat="legal_entity")],
                         Relate({"Karnataka": ("same", "registered company in India", None)}), None)
    assert len(out) == 1 and "Karnataka" in out[0]["requirement"] and len(out[0]["variants"]) == 2


@pytest.mark.parametrize("text,handling", [
    ("It shall be the responsibility of the Bidder to ensure credit of Tender Processing Fee and EMD into the bank accounts", True),
    ("EMD will be returned without interest to unsuccessful bidders", True), ("EMD payments shall be made as one single transaction", True),
    ("EMD of Rs 4,00,000 by e-payment", False), ("The bidder must have a positive bank account balance certificate", False)])
def test_how_a_fee_is_handled_is_no_condition(text, handling):
    assert fee_handling(row("PQ-H1", text)) is handling


def test_a_signed_undertaking_the_extraction_skips_is_kept_with_what_it_certifies():
    filler = "\n".join(f"4.{i} The bidder shall hold licence number {i} issued by the State for this trade and category of work." for i in range(1, 80))
    form = ("Form 16 - Undertaking on Service Levels\nTo\nThe Managing Director\nDear Sir,\nWe as System Integrator do hereby undertake that we shall monitor and "
            "comply with the service levels stated in the tender.\nYours faithfully,\nName:")

    class GW:
        def chat(self, **kw):
            user = kw["messages"][1]["content"]
            if kw["purpose"] == "rubric_harvest_classify":
                return SimpleNamespace(content=json.dumps({"bid": [f"C{k}" for k in range(1, 29)]}), finish_reason="stop")
            rows = [{"rfp_sl_no": i, "title": "Licence", "start": "The bidder shall hold licence number " + i[2:], "end": "category of work", "stage": "bid"}
                    for i in re.findall(r"(?m)^\[(4\.\d+) \|", user)]
            return SimpleNamespace(content=json.dumps({"pq_criteria": rows}), finish_reason="stop")

    h = harvest([{"file": "f.pdf", "page": 1, "text": filler}, {"file": "f.pdf", "page": 2, "text": form}], GW(), None)
    [r] = [r for r in h.rows if "service levels" in r["requirement"]]
    assert h.certificates == 1 and h.from_text == 0 and r["stage"] == "bid" and r["rfp_page"] == "p.2" and "Undertaking" in r["title"]
    assert r["requirement"].startswith("We as System Integrator") and "faithfully" not in r["requirement"]


def test_two_forms_with_the_same_wording_give_a_row_each_with_their_own_list():
    def form(n, what, items):
        return (f"Annexure-{n}\n(Undertaking for {what} Certification)\nTo,\nThe Manager\nWe, M/s ______, hereby undertake and certify that the proposed data centre "
                "holds the following valid certifications, enclosed herewith.\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(items, 1)) + "\nYours faithfully,\nName:")

    class GW:
        def chat(self, **kw):
            if kw["purpose"] == "rubric_harvest_classify":
                return SimpleNamespace(content=json.dumps({"bid": [f"C{k}" for k in range(1, 9)]}), finish_reason="stop")
            return SimpleNamespace(content=json.dumps({"pq_criteria": []}), finish_reason="stop")

    h = harvest([{"file": "f.pdf", "page": 1, "text": form("A", "ISO", ["ISO 27001", "ISO 20000"])},
                 {"file": "f.pdf", "page": 2, "text": form("B", "SOC", ["SOC 1", "PCI DSS"])}], GW(), None)
    a, b = sorted(h.rows, key=lambda r: r["rfp_page"])
    assert "ISO 27001" in a["requirement"] and "ISO 20000" in a["requirement"] and "SOC" not in a["requirement"]
    assert "SOC 1" in b["requirement"] and "PCI DSS" in b["requirement"] and b["rfp_page"] == "p.2"
    assert a["requirement"].startswith("We, M/s")


@pytest.mark.parametrize("heading,text,taken", [
    ("Undertaking on Support", "Annexure C\nUndertaking on Support\nWe hereby undertake that spares are available for seven years from supply.", True),
    ("", "Form 7 - Declaration of Local Office\nTo the Director\nI/We declare that our office in the district is open on all working days.", True),
    ("Cover Letter", "Form 1 - Bid Letter and Declaration\nWe declare that we have read the tender and offer to supply the goods described in it.", False),
    ("Undertaking for MSE benefits", "Form 5\nUndertaking for MSE benefits\nWe hereby undertake and confirm that we claim the benefits given to small enterprises.", False),
    ("Undertaking of MSE status", "Form 5\nUndertaking of MSE status\nWe hereby undertake that the goods are made in our own registered small enterprise.", True),
    ("Proof", "4.2 Proof\nThe bidder shall submit a certificate from its auditor stating the turnover of the last three years.", False),
    ("", "6. We hereby submit this undertaking and certify that the link between both sites is kept up all year.", False),
    ("Bank guarantee", "Form 9 - Bank Guarantee Certificate\nWe hereby undertake that the guarantor pays the amount on first demand of the buyer.", False),
])
def test_only_a_titled_form_the_bidder_signs_is_taken_whole(heading, text, taken):
    from backend.app.rubric.harvest import Clause, is_certificate
    assert is_certificate(Clause("X", "f.pdf", [1], text, heading, "bid", 1)) is taken


def test_a_misread_opening_is_only_accepted_in_the_clause_the_row_names():
    from backend.app.rubric.harvest import Clause, _passage
    a = Clause("5.9", "f.pdf", [1], "5.9 The bidder should be a profit-making entity in each of the last three years.", "", "bid", 1)
    b = Clause("5.18", "f.pdf", [2], "5.18 The bidder should be a registered vendor of the drill equipment for the last three years.", "", "bid", 2)
    text, c = _passage({"rfp_sl_no": "5.18", "start": "The bidder should be a registered vendor", "end": "last three years"}, [a, b])
    assert c is b and "registered vendor" in text
    # misread first words: the clause it names is taken, not the neighbour that happens to be as close
    text, c = _passage({"rfp_sl_no": "5.18", "start": "The bidder should be a registred vendor", "end": "last three years"}, [a, b])
    assert c is b
    # nothing like it in the named clause and one word off in another: no passage
    text, c = _passage({"rfp_sl_no": "5.18", "start": "The bidder should be a profit-earning entity in", "end": "last three years"}, [a, b])
    assert c is not a


@pytest.mark.parametrize("text,at,want", [
    ("We hereby undertake that all services shall be hosted in India.", "all services", "We hereby"),
    ("The firm must be solvent. The bidder confirms that all services are its own.", "all services", "The bidder"),
    ("a) first item\nb) the bidder must own the plant", "the bidder", "the bidder"),
    ("Scope. All services are listed.", "All services", "All services"),
])
def test_a_passage_starting_in_mid_sentence_begins_at_its_sentence(text, at, want):
    from backend.app.rubric.harvest import sentence_start
    assert text[sentence_start(text, text.index(at)):].startswith(want)


def test_rows_with_the_same_serial_number_in_two_files_are_not_folded():
    table = [row("PQ-4", "Bidder should have positive net worth for the last 3 years", sl="4", cat="net_worth")]
    new = [row("", "Bidder must be a registered company in the State, operating for five years", "portal.html p.1", "4", "legal_entity")]
    out, stats = relate_rows(table, new, Relate(), None)
    assert len(out) == 2 and "parts" not in out[0] and stats["different"] == 1


def test_another_version_makes_one_row_with_the_stricter_text_governing_and_both_quoted():
    table = [row("PQ-1", "Bidder must be a company registered in India", numeric_rule={"min_value": 5})]
    new = [row("PQ-H2", "Bidder must be a company registered in Karnataka, India", "portal.html p.1", "2", source_file="portal.html")]
    out, _ = relate_rows(table, new, Relate({"Karnataka": ("version", "registered in India", "new")}), None)
    assert len(out) == 1 and out[0]["id"] == "PQ-1" and out[0]["needs_review"] is True
    assert "Karnataka" in out[0]["requirement"] and "numeric_rule" not in out[0]  # no value of the version that lost
    a, b = out[0]["variants"]
    assert (a["governs"], b["governs"]) == (True, False) and a["file"] == "portal.html" and a["page"] == "p.1"
    assert b["text"].endswith("registered in India") and a["quote"] and b["quote"] and a["difference"]


def test_a_looser_version_does_not_change_the_requirement():
    table = [row("PQ-2", "Turnover of Rs 25 crore and profit in all three years")]
    out, _ = relate_rows(table, [row("PQ-H3", "Turnover of Rs 25 crore and profit in at least 2 of 3 years", sl="5.9")],
                         Relate({"at least 2": ("version", "all three", "old")}), None)
    assert out[0]["requirement"].endswith("all three years") and [v["governs"] for v in out[0]["variants"]] == [True, False]


@pytest.mark.parametrize("old,new,rows", [
    ("Source code review within the past 12 months", "The provider must give CERT-In empanelled VAPT and code review certificates", 2),  # recency would be lost
    ("Turnover of Rs 5 crore", "Bidder must be profitable with audited turnover statements", 2),
    ("Turnover of Rs 5 crore in any one year of the last 3 years", "Average turnover of Rs 5 crore in the last 3 years", 1),
    ("A registered company in India operating for five years", "A registered company in Karnataka operating for five years", 1),
    ("Consortium is allowed", "Consortium bidding is strictly not allowed", 1)])
def test_a_governing_version_never_hides_a_threshold_of_the_other(old, new, rows):
    out, _ = relate_rows([row("PQ-1", old)], [row("PQ-H2", new)], Relate({new[:25]: ("version", old[:20], "new")}), None)
    assert len(out) == rows


def test_two_new_rows_can_be_versions_of_each_other_and_an_unanswered_row_stays():
    new = [row("PQ-H1", "Bidder shall have done 4 ERP projects", "check.docx p.1"),
           row("PQ-H2", "Bidder shall have done 2 ERP projects", "portal.html p.1")]
    out, _ = relate_rows([], new, Relate({"2 ERP": ("version", "4 ERP", "old")}), None)
    assert len(out) == 1 and "4 ERP" in out[0]["requirement"] and len(out[0]["variants"]) == 2

    class Broken:
        def chat(self, **_k):
            return SimpleNamespace(content="not json", finish_reason="stop")

    out, stats = relate_rows([], new, Broken(), None)
    assert len(out) == 2 and stats["unanswered"] == 1  # a failed (asked again in halves) question never loses a condition


def test_place_harvested_keeps_a_bid_condition_out_of_a_submission_form_and_keeps_ids_unique():
    table = [row("PQ-1", "Bidder must not be blacklisted", cat="blacklisting_debarment")]
    harvested = [dict(row(None, "Self declaration on the letter head of the company", "rfp.pdf p.99", "Form 5"), stage="submission", harvested=True),
                 dict(row(None, "The company has more than 100 permanent employees with PF and ESI", "rfp.pdf p.100", "Form 6"), harvested=True)]
    out, info = place_harvested(table, harvested, Relate(), None)
    hr = next(r for r in out if "100 permanent" in r["requirement"])
    assert hr["stage"] == "bid" and hr["id"].startswith("PQ-H") and len({r["id"] for r in out}) == len(out)
    assert info["relations"]["different"] == 1


def test_emd_details_join_the_one_emd_row_but_another_amount_does_not():
    table = [row("PQ-9", "EMD of Rs. 4,00,000", cat="bid_security")]
    mode = dict(row(None, "EMD shall be paid through the portal in one transaction", cat="bid_security"), harvested=True)
    out, _ = place_harvested(table, [mode], Relate(), None)
    assert len(out) == 1
    other = dict(row(None, "EMD of Rs. 9,00,000 for Lot 2", cat="bid_security"), harvested=True)
    assert len(place_harvested(table, [other], Relate(), None)[0]) == 2


def test_rows_of_one_table_are_not_joined_because_they_share_a_category():
    rows = [dict(row("a", "3 banks with 20 branches", sl=s, cat="experience_similar_works"), clause_text="whole table") for s in ("5", "6")]
    assert len(_combine_parts(rows)) == 2
    same = [dict(row("a", t, sl="5", cat="experience_similar_works"), clause_text="whole table") for t in ("part one", "part two")]
    assert len(_combine_parts(same)) == 1  # parts of ONE numbered item are one row


# M2 / M3 - what the model is asked -------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "5.6 The CBS offered must be browser-based and follow a 3-tier architecture.",
    "5.20 The solution must be capable of two-factor authentication.",
    "4.2 The proposed Data Centre shall be Tier IV certified.",
    "7. Credentials of the parent company shall not be considered.",
    "(c) The software should have been live in at least three banks.",
])
def test_a_condition_about_the_product_is_a_candidate(text):
    assert candidates([Clause("x", "f.pdf", [1], text)])


def test_a_clause_without_an_obligation_is_not_a_candidate():
    assert not candidates([Clause("x", "f.pdf", [1], "2. The bank has 26 branches in the district and one head office.")])


NOTE = "Credentials, turnover and manpower of parent or group companies shall not be considered."


@pytest.mark.parametrize("filler", [
    "\n".join(f"{i}\nCriterion {i}: valid certificate number {i} shall be submitted by the bidder with the bid documents." for i in range(1, 14)),
    " ".join(f"Tender field {i}: value {i} as shown on the portal page." for i in range(1, 40)),
    "\n".join(f"The scope item {i} covers integration with system {i}" for i in range(1, 40)),
])
def test_a_condition_far_down_a_long_clause_is_in_its_own_unit(filler):
    c = Clause("4", "f.pdf", [37, 38], f"{filler}\n{NOTE}", group_id=3)
    us = units(c)
    assert len(us) > 1 and all(len(u.text) <= 900 for u in us) and any(NOTE in u.text for u in us)
    assert re.sub(r"\s+", "", "".join(u.text for u in us)) == re.sub(r"\s+", "", c.text)  # nothing is cut off
    assert {(u.id, u.group_id) for u in us} == {("4", 3)}


def test_a_short_clause_is_one_unit_and_neighbouring_units_of_one_stage_are_read_together():
    assert units(Clause("1", "f", [1], "The bidder shall have GST.")) == [Clause("1", "f", [1], "The bidder shall have GST.")]
    a, b, c = (Clause("4", "f", [1], t, stage=s, group_id=1) for t, s in (("one", "bid"), ("two", "bid"), ("three", "submission")))
    assert [(x.text, x.stage) for x in join_units([a, b, c])] == [("one\ntwo", "bid"), ("three", "submission")]


@pytest.mark.parametrize("text,parts", [
    ("5.15 The bidder must be an OEM for:\n5.15.1 CBS\n5.15.2 Switch\n5.16 The bidder must support 2FA.", {"5.15": "5.15.2 Switch", "5.16": "2FA"}),
    ("5.12 Mandatory certifications required:\n5.12.1 ISO 27001\n5.12.2 PCI DSS\n5.13 The bidder must have insurance.", {"5.12": "PCI DSS", "5.13": "insurance"}),
    ("6. The bidder must have completed similar services:-\n1. Three works of 40% of the cost; or\n2. Two works of 50% of the cost; or\n"
     "3. One work of 80% of the cost.\n7. The bidder must have GST.", {"6": "One work of 80%", "7": "GST"}),
])
def test_the_parts_of_a_list_stay_with_the_sentence_that_introduces_them(text, parts):
    got = {c.id: c.text for c in segment([{"file": "f.pdf", "page": 1, "text": text}])}
    assert set(got) == set(parts) and all(v in got[k] for k, v in parts.items())


def test_a_short_announced_list_stays_with_its_form_and_a_numbered_section_does_not():
    form = ("Annexure-A (Undertaking)\nWe certify that the data centre complies with the following ISO certifications and evidence is enclosed herewith.\n"
            "1.  ISO 27001:2022\n2.  ISO/IEC 27017:2015\n3.  ISO 20000\n\nAuthorized Signatory")
    [c] = segment([{"file": "f.pdf", "page": 1, "text": form}])
    assert "ISO 20000" in c.text
    rules = "Annexure-B\nBidders shall note the following.\n1. The bidder shall sign every page.\n2. The bidder shall upload the bid."
    assert [c.id for c in segment([{"file": "f.pdf", "page": 1, "text": rules}])] == ["Annexure-B", "1", "2"]


def test_a_numbered_section_and_a_value_at_a_line_start_are_told_apart():
    got = [c.id for c in segment([{"file": "f.pdf", "page": 1, "text":
           "1. Experience required for similar service\n7 Year (s)\nPast experience required Yes\n2. Years of Past Experience: the bidder must "
           "have experience\n3.1 Scope\n3.1.1 The bidder shall do X\n3.1.2 The bidder shall do Y"}])]
    assert got == ["1", "2", "3.1", "3.1.1", "3.1.2"]


CLAUSE = ("The bidder must have experience of providing similar services to any Central / State Govt.\nOrganisation. Copies of the "
          "contracts shall be uploaded with the bid (all pages).")


def test_a_passage_is_cut_verbatim_between_its_first_and_last_words():
    assert cut_text(CLAUSE, "The bidder must have experience of", "Central / State Govt. Organisation") == CLAUSE.split(" Copies")[0]
    assert cut_text(CLAUSE, "the BIDDER must have expereince of", "bid (all pages)") == CLAUSE  # one misread word, brackets kept
    assert cut_text(CLAUSE, "Copies of the contracts", "words that are not there") == CLAUSE[CLAUSE.index("Copies"):]  # to the end
    assert cut_text(CLAUSE, "The tenderer needs an aircraft", "all pages") is None  # invented start: no passage
    assert first_sentences(CLAUSE, 120).endswith("Organisation.") and first_sentences("a b c") == "a b c"


def test_rows_that_open_with_the_same_words_are_cut_apart():
    table = ("2 The bidder should have a minimum of ten years of experience in banking software. 3 The bidder must be the OEM. "
             "6 The bidder should have a minimum average turnover of Rs 10 crore. 7 Net worth positive.")
    assert cut_text(table, "The bidder should have a minimum", "turnover of Rs 10 crore") == "The bidder should have a minimum average turnover of Rs 10 crore."
    assert cut_text(table, "The bidder should have a minimum", "experience in banking software").endswith("banking software.")


@pytest.mark.parametrize("text,rule", [
    ("No consortium formed between two or more parties will be allowed for submission of bids.", True),
    ("Joint Venture bids shall not be accepted.", True),
    ("The SI has to provide undertaking that such customization is done with OEM authorized tools.", True),
    ("The firm shall give a certificate that the data centre is owned by it and located in India.", True),
    ("The bidder shall give an undertaking that the information furnished is true and correct.", False),
    ("Affidavit that the bidder has read and understood the terms and conditions of the tender.", False),
    ("Bids shall be uploaded in PDF format, signed on every page.", False)])
def test_a_rule_is_not_moved_to_submission(text, rule):
    assert states_a_rule(row("PQ-H1", text)) is rule


@pytest.mark.parametrize("text,general", [
    ("Unconditional acceptance of all RFB terms.", True), ("The bidder shall accept all the terms and conditions of the tender", True),
    ("Submit No Deviation Certificate as per format", True), ("The bidder shall comply with ISO 27001", False),
    ("Agree to payment terms and hold a turnover of Rs 5 crore", False)])
def test_a_general_acceptance_of_terms_is_a_formality(text, general):
    assert general_acceptance(row("PQ-12", text)) is general


@pytest.mark.parametrize("lead,items,tail", [
    ("We certify that the data centre complies with the following certifications and evidence is enclosed herewith.", "1.  ISO 27001:2022 \n2.  SOC 2 \n3.  PCI DSS", " \n \n\nAuthorized Signatory \nName:"),
    ("The bidder shall have experience in the areas listed below:", "(a) cloud hosting\n(b) data migration for banks and\nsocieties\n(c) training", "\nNote: one project each."),
    ("The firm must possess the certificates as under", "\u2022 ISO 9001\n\u2022 CMMI Level 3", ""),
])
def test_a_passage_that_announces_a_list_carries_the_list(lead, items, tail):
    got = with_its_list(lead, f"Form 1\n{lead}\n{items}{tail}")
    assert got.endswith(items.splitlines()[-1].strip()) and all(i.strip() in got for i in items.splitlines()) and "Signatory" not in got and "Note" not in got


def test_one_announced_list_is_one_row_however_the_model_splits_it():
    lead = "We certify that the data centre complies with the following certifications."
    c = Clause("Annexure-A", "f", [1], f"Annexure-A\n{lead}\n1. ISO 27001:2022\n2. ISO 27017:2015\n3. ISO 27018:2019\n4. ISO 20000\n\nAuthorized Signatory", stage="bid")
    rows = [{"title": t, "start": "We certify that the data centre", "end": e} for t, e in (("A", "1. ISO 27001:2022"), ("B", "2. ISO 27017:2015"), ("C", "3. ISO 27018:2019"))]
    rows.append({"title": "D", "start": "ISO 20000", "end": "ISO 20000"})
    out = one_row_per_list(rows, [c])
    assert len(out) == 1
    text, src = _passage(out[0], [c])
    assert all(x in with_its_list(text, src.text) for x in ("27001", "27017", "27018", "ISO 20000"))
    table = Clause("4", "f", [1], "The bidder must meet the following:\n1. The bidder must have GST.\n2. The bidder must have PAN.")
    apart = [{"start": "The bidder must have GST", "end": "have GST"}, {"start": "The bidder must have PAN", "end": "have PAN"}]
    assert one_row_per_list(apart, [table]) == apart


def test_no_list_is_added_where_none_belongs():
    plain = "The bidder must have GST registration."
    assert with_its_list(plain, plain + "\n1. Scope\n2. Terms") == plain  # announces nothing
    lead = "The bidder shall meet the following:"
    assert with_its_list(lead, lead + "\nThe office is in the city.") == lead  # no list follows
    assert with_its_list(lead, lead + "\n1. Turnover of Rs 5 crore\n2. GST", ["Turnover of Rs 5 crore"]) == lead  # its items are rows of their own


def test_of_two_clauses_with_the_same_opening_the_one_with_the_end_words_is_meant():
    from backend.app.rubric.harvest import _passage  # noqa: F811

    a = Clause("1", "f", [1], "Years of Past Experience required for same service\nYes")
    b = Clause("2", "f", [4], "2. Years of Past Experience required: The bidder must have experience of services to any PSU.")
    text, src = _passage({"rfp_sl_no": "1", "start": "Years of Past Experience required", "end": "services to any PSU"}, [a, b])
    assert src is b and text.endswith("any PSU.")


def test_what_the_rows_left_out_of_a_clause_is_found():
    taken = CLAUSE[CLAUSE.index("Copies"):]
    assert left_out(CLAUSE, [taken]) == [CLAUSE[:CLAUSE.index("Copies")].strip()]
    assert left_out(CLAUSE, [CLAUSE]) == [] and left_out(taken + " See the annexed table for a list of all of the forms.", [taken]) == []


@pytest.mark.parametrize("tail", ["\nDate: ........ Place: ........ (Name & Signature)", "\nYours faithfully,\nName:", " Authorized Signatory\nName:",
                                  "\n(Signature of the Authorised Signatory)", "\nFor and on behalf of M/s ____"])
def test_a_signature_block_is_not_part_of_what_a_form_certifies(tail):
    body = "We certify that the data centre complies with SOC 1 and PCI DSS."
    assert strip_signature(body + tail) == body and strip_signature(body) == body


def test_a_bid_clause_without_a_row_is_read_once_more_and_every_row_is_verbatim():
    text = "\n".join(f"4.{i} The bidder shall hold licence number {i} issued by the State for this trade and category of work." for i in range(1, 80))
    seen = []

    class GW:
        def chat(self, **kw):
            user = kw["messages"][1]["content"]
            if kw["purpose"] == "rubric_harvest_classify":
                n = len(re.findall(r"(?m)^C\d+: ", user))
                return SimpleNamespace(content=json.dumps({"bid": list(range(1, n))}), finish_reason="stop")  # the last number is skipped
            ids = re.findall(r"(?m)^\[(4\.\d+) \|", user)
            seen.append(ids)
            rows = [{"rfp_sl_no": i, "title": "Licence", "start": "The bidder shall hold licence number " + i[2:], "end": "category of work", "stage": "bid"}
                    for i in ids if i != "4.2" or len(ids) <= 5]
            return SimpleNamespace(content=json.dumps({"pq_criteria": rows}), finish_reason="stop")

    h = harvest([{"file": "f.pdf", "page": 1, "text": text}], GW(), None)
    assert sorted(int(r["rfp_sl_no"][2:]) for r in h.rows if r["rfp_sl_no"] == "4.2") == [2] and ["4.2"] in seen
    assert all(r["requirement"] in text for r in h.rows)


def test_a_clause_no_answer_covers_is_not_lost():
    text = "4.1 The bidder must have a turnover of Rs 5 crore.\n4.2 The office is open from ten to five and must be entered by the main gate."

    class GW:
        def chat(self, **kw):
            if kw["purpose"] == "rubric_harvest_classify":
                return SimpleNamespace(content='{"bid": []}', finish_reason="stop")
            assert "[4.1 |" in kw["messages"][1]["content"] and "[4.2 |" not in kw["messages"][1]["content"]
            return SimpleNamespace(content=json.dumps({"pq_criteria": [{"rfp_sl_no": "4.1", "title": "Turnover", "start": "The bidder must have a turnover",
                                                                       "end": "Rs 5 crore", "stage": "bid"}]}), finish_reason="stop")

    h = harvest([{"file": "f.pdf", "page": 1, "text": text}], GW(), None)
    assert h.unanswered == 2 and [r["requirement"] for r in h.rows] == ["The bidder must have a turnover of Rs 5 crore."]


def test_submission_rules_are_only_named_and_keep_their_own_text():
    text = "\n".join(f"3.{i} The bidder shall sign page {i} of the bid with a digital signature and upload it on the portal, "
                     f"in the format given for the purpose in the tender document." for i in range(1, 61))

    class GW:
        def chat(self, **kw):
            user = kw["messages"][1]["content"]
            if kw["purpose"] == "rubric_harvest_classify":
                return SimpleNamespace(content=json.dumps({"submission": list(range(1, 29))}), finish_reason="stop")
            assert kw["purpose"] == "rubric_harvest_name"  # no extraction question for rules nobody judges
            n = len(re.findall(r"(?m)^\d+\. ", user))
            return SimpleNamespace(content=json.dumps({"titles": {str(k): "Digital signature" for k in range(1, n)}}), finish_reason="stop")

    h = harvest([{"file": "f.pdf", "page": 1, "text": text}], GW(), None)
    assert len(h.rows) == 57 and all(r["stage"] == "submission" and r["requirement"] in text.replace("\n", " ") for r in h.rows)


def test_stage_answers_in_both_forms():
    assert stage_answers({"bid": [1, "3"], "none": [2, 3, 99]}, 3) == {1: "bid", 2: "none", 3: "bid"}
    ids = ["5.1", "5.2", "2", "2", "4.5(a)"]  # tags, and the clause's own number when it names one clause only
    assert stage_answers({"bid": ["C1", "5.2", "4.5(A)"], "none": ["C3", "2"]}, 5, ids) == {1: "bid", 2: "bid", 5: "bid", 3: "none"}
    assert stage_answers({"clauses": [{"n": 1, "stage": "post_award"}, {"n": "x", "stage": "bid"}]}, 2) == {1: "post_award"}


@pytest.mark.parametrize("text,stage,again", [
    ("No consortium formed between two or more parties shall be allowed to bid.", "post_award", True),
    ("The bidder has to provide an undertaking that OEM tools are used for customisation.", "none", True),
    ("Only those bidders who have signed the pact shall be eligible to participate.", "submission", True),
    ("The company must not be under liquidation or insolvency proceedings.", "none", True),
    ("The bidder must have valid GST registration.", "bid", False),
    ("The contractor shall complete the installation within 30 days of the order.", "post_award", False),
    ("Bids shall be uploaded in PDF format before the deadline.", "submission", False)])
def test_only_bid_wording_that_went_elsewhere_gets_a_second_look(text, stage, again):
    assert needs_second_look(Clause("1", "f", [1], text, stage=stage)) is again


# M9 - scoring criteria are not bid conditions --------------------------------------------------------------------------

TQ = [{"id": "TQ-1", "title": "ERP projects", "description": "Successfully implemented at least 2 ERP projects in the dairy industry in the last ten years"}]


@pytest.mark.parametrize("page_text", ["Technical Evaluation. Maximum Points 20", "Annexure-5 Technical Score Matrix Table", "S.No Criteria Max. Marks"])
def test_a_row_read_from_the_scoring_table_is_not_a_bid_condition(page_text):
    r = row("PQ-H1", "Bidder should have successfully implemented at least 2 ERP projects in the dairy industry in the last ten years", "f.pdf p.27")
    assert scored_not_required(r, TQ, {("f.pdf", 27): page_text})


def test_a_row_printed_on_the_page_of_the_scoring_row_it_repeats():
    tq = [dict(TQ[0], rfp_page="p.29")]
    text = "The bidder should have successfully implemented at least 2 ERP projects in the dairy industry"
    assert scored_not_required(row("PQ-H1", text, "p.29"), tq, {("f.pdf", 29): "Pre-qualification and evaluation"})
    assert scored_not_required(row("PQ-H1", text, "p.30"), tq, {("f.pdf", 30): "Pre-qualification and evaluation"})  # cited one page off
    assert not scored_not_required(row("PQ-H1", text, "p.24"), tq, {("f.pdf", 24): "Pre-qualification criteria"})


def test_what_the_bidder_declares_in_a_sample_letter_is_read():
    letter = ("Letter comprising the Technical Bid\nTo be filled in by the Bidder\n9. I/We further certify that no investigation by a regulatory authority is "
              "pending against us.\n10. I/We understand that you may cancel the process at any time.\n")
    pages = [{"file": "f.pdf", "page": 1, "text": "1.1 The office is open.\n1.2 The town has two rivers."}, {"file": "f.pdf", "page": 2, "text": letter}]

    class GW:
        def chat(self, **kw):
            user = kw["messages"][1]["content"]
            if kw["purpose"] == "rubric_harvest_classify":
                return SimpleNamespace(content='{"submission": ["C1"]}', finish_reason="stop")
            assert "cancel the process" not in user.split("CLAUSES:")[1]
            return SimpleNamespace(content=json.dumps({"pq_criteria": [{"rfp_sl_no": "9", "title": "", "start": "I/We further certify that no investigation",
                                                                       "end": "pending against us", "stage": "bid"}]}), finish_reason="stop")

    h = harvest(pages, GW(), None)
    assert [(r["stage"], r["rfp_page"], bool(r["title"])) for r in h.rows] == [("bid", "p.2", True)]


def test_the_form_that_repeats_the_scoring_table_in_other_words():
    r = row("PQ-H1", "Implemented ERP projects in the dairy industry. Enclose the completion certificate from the concerned client", "f.pdf p.60")
    assert scored_not_required(r, TQ, {("f.pdf", 60): "Annexure-5 Technical Score Matrix Table"})
    assert not scored_not_required(r, TQ, {("f.pdf", 60): "Eligibility criteria and Technical Score Matrix Table"})  # mixed page: stricter


def test_a_parameter_of_a_score_sheet_is_not_a_condition_but_a_demand_there_may_be():
    page = {("f.pdf", 60): "Annexure-5 Technical Score Matrix Table"}
    assert scored_not_required(row("PQ-H1", "Office set up in the city having a software team, full details with evidence", "f.pdf p.60"), TQ, page)
    assert not scored_not_required(row("PQ-H1", "The bidder must not be blacklisted by any State Government", "f.pdf p.60"), TQ, page)


def test_later_clean_up_steps_keep_a_rule_at_the_bid_stage():
    from backend.app.rubric.consolidate import consolidate_bid_rows, filter_other_noise

    rows = [row(f"PQ-H{i}", t, harvested=True) for i, t in enumerate(
        ["No consortium shall be allowed.", "Language of the bid is English", "GST", "PAN", "ITR", "EPF"], 1)]

    class GW:
        def chat(self, **kw):
            ids = [f"PQ-H{i}" for i in (1, 2)]
            return SimpleNamespace(content=json.dumps({"rows": [{"id": i, "stage": "submission"} for i in ids], "merges": [],
                                                       "retag": [{"id": i, "stage": "submission"} for i in ids]}), finish_reason="stop")

    for step in (filter_other_noise, consolidate_bid_rows):
        out, _ = step(rows, GW(), None)
        assert [r["stage"] for r in out[:2]] == ["bid", "submission"]


def test_the_same_words_on_an_eligibility_page_stay_a_bid_condition():
    r = row("PQ-H1", "Bidder should have successfully implemented at least 2 ERP projects in the dairy industry in the last ten years", "f.pdf p.25")
    assert not scored_not_required(r, TQ, {("f.pdf", 25): "Pre-qualification criteria", ("f.pdf", 27): "Maximum Points"})


@pytest.mark.parametrize("text,is_name", [
    ("Annexure 4 Undertaking from the Bidder .pdf", True), ("Form 9 Undertaking on Total Responsibility", True),
    ("Appendix-C: Eligibility Criteria 584.45", True), ("Format 3 - Curriculum Vitae of Key Personnel", True),
    ("Annexure-A (Undertaking for ISO 27001 Certification)", False), ("Form 6: the company has more than 100 employees", False),
    ("Form10 duly signed by authorized signatory", True), ("e) Undertaking on Service Level Compliance", True),
    ("b) Manufacturers'/Producers\u2019 Authorization Form.", True), ("Declaration on Source Code and Intellectual Property Rights", True),
    ("Form 2 and 3 with documents; Form 7 duly signed; Form 9 for not being blacklisted", True),
    ("Undertaking that the bidder is not blacklisted", False), ("Valid GST registration", False)])
def test_the_name_of_a_document_is_not_a_condition(text, is_name):
    assert names_a_document(row("PQ-H1", text)) is is_name


@pytest.mark.parametrize("title,req,formality", [
    ("Bid Validity", "Should be valid for 90 days from the date of opening of Bids", True),
    ("Offer Validity Period", "All offers shall remain valid for 180 days from submission", True),
    ("Validity of Tender", "The tender shall remain valid for 12 months", True),
    ("EMD Validity", "EMD shall be valid for 45 days beyond the bid validity", False),
    ("Validity of ISO certificate", "ISO 9001 certificate valid on the bid due date", False)])
def test_bid_validity_is_a_formality_but_the_validity_of_a_certificate_is_not(title, req, formality):
    assert only_bid_validity(row("PQ-1", req, title=title)) is formality


@pytest.mark.parametrize("text,field", [
    ("PAN No. of the Agency GST No. of the Agency", True), ("Registration number of the firm. (as per Shops and Establishments Act.). Photocopies to be attached.", True),
    ("9 Details of Registration of Firm (Provide Ref e.g. Roc Ref#)", True), ("Name and address of the bidder", True),
    ("Has the Applicant been blacklisted by any Government Yes/No Department in the last five years", True),
    ("(iv) Is the firm under litigation?", True), ("Whether Service Tax Certificate is enclosed", True), ("Curriculum Vitae (CV) of Key Personnel 1. Proposed Position:", True),
    ("Whether Main Bidder must be a registered company in Karnataka Yes : No", False),
    ("GST registration number of the firm must be valid on the bid date", False), ("Number of employees of the company at least 100", False),
    ("Valid PAN and GST registration", False)])
def test_a_blank_of_a_particulars_form_is_no_condition(text, field):
    assert is_form_field(row("PQ-H1", text)) is field


@pytest.mark.parametrize("text,pref", [
    ("Preference will be given to ERP developers who have worked with an IIM.", True), ("Firms with an office in the city will be preferred.", True),
    ("Purchase preference shall be given to MSEs. If L-1 is not an MSE, the MSE may match the price.", True), ("CMMI level 5 is desirable.", True),
    ("The bidders who have developed such a system will get preference in the technical evaluation.", True),
    ("The bidder should have a development centre in India and preferably an office in Kolkata", False),
    ("The bidder must have ISO 9001. Preference will be given to CMMI level 5 firms.", False),
    ("The bidder should have experience in one of these areas: (i) AI (ii) Cloud (iii) Digital projects Preference may be given to bidders with an innovation hub.", False)])
def test_an_optional_preference_is_no_condition(text, pref):
    assert only_a_preference(row("PQ-1", text)) is pref


@pytest.mark.parametrize("note", ["Joint Ventures/ Consortiums are not allowed.", "Consortium is not permitted.", "Sub-letting experience will not be considered."])
def test_a_short_note_under_a_long_table_is_a_unit_of_its_own(note):
    table = "\n".join(f"{i}. The bidder shall hold certificate {i}, valid on the bid date and issued by the competent authority of the State." for i in range(1, 12))
    assert any(u.text.strip().endswith(note) and len(u.text) < 120 for u in units(Clause("4", "f", [3], f"{table}\nNote: {note}")))


@pytest.mark.parametrize("text,bid", [
    ("10. I/We further certify that no investigation by a regulatory authority is pending against us.", True),
    ("I/We hereby declare that we have not been convicted by a Court of Law for any offence.", True),
    ("We certify that in the last three years we have neither failed to perform on any contract nor been expelled.", True),
    ("Any attempt to influence the authority by personal canvassing will disqualify the tenderer.", True),
    ("Any bidder found to have engaged in fraudulent or corrupt practices shall be liable for rejection of the bid.", True),
    ("I/We hereby irrevocably waive any right to challenge any decision of the Authority.", False),
    ("I/We agree to keep this offer open for 120 days.", False),
    ("The Bank Guarantee shall be returned after the contract is completed.", False)])
def test_declared_facts_and_disqualifying_conduct_are_bid_conditions(text, bid):
    assert bid_by_wording(text) is bid and (not bid or bool(candidates([Clause("1", "f", [1], text)])))


@pytest.mark.parametrize("text,rule", [
    ("The Bidder shall submit only one Proposal.", True), ("Each firm may submit only one bid, either alone or as a partner.", True),
    ("If a bidder submits more than one bid all of them shall be rejected.", True),
    ("Consortium/Joint Venture (JV) of not more than three (3) members, including the Lead Member.", True),
    ("A consortium should not consist of more than two firms.", True),
    ("No Applicant or its Associate shall submit more than one Application for the Consultancy.", True), ("The bid shall be one PDF file of at most 20 MB.", False),
    ("The consortium agreement shall be on stamp paper of Rs 100.", False)])
def test_one_bid_per_bidder_and_the_size_of_a_consortium_are_rules(text, rule):
    assert states_a_rule(row("PQ-H1", text)) is rule


def test_a_demand_under_an_eligibility_heading_is_not_moved_behind_the_bid():
    text = "The bidder should have experience in one or more of the following areas: AI, cloud"
    for clause, stage in (("B. Technical Eligibility\n" + text, "bid"), ("Technical evaluation\n" + text, "later_stage")):
        r = row("PQ-H1", text, harvested=True, clause_text=clause)

        class GW:
            def chat(self, **_kw):
                return SimpleNamespace(content='{"later_stage": ["R1"]}', finish_reason="stop")

        [out], _ = verify_new_rows([r], GW(), None)
        assert out["stage"] == stage


def test_a_misquoted_end_never_runs_into_the_next_row():
    table = ("2. The Bidder should have a turnover of Rs. 15 Crore during 2024-25\nCopies of statements\n3. The Bidder should have completed "
             "5 ERP projects.\n4. CMMI Level 5 certificate.")
    assert cut_text(table, "The Bidder should have a turnover", "words nobody printed", ["The Bidder should have completed 5"]).endswith("Copies of statements")
    assert cut_text(table, "The Bidder should have a turnover", "words nobody printed").endswith("Copies of statements")  # the next numbered item
    assert cut_text(table, "The Bidder should have a turnover", "CMMI Level 5 certificate", ["The Bidder should have completed 5"]).endswith("Copies of statements")


def test_an_item_of_an_eligibility_list_stays_with_its_list():
    def items(stages, parent="5"):
        return [dict(row(f"PQ-H{i}", "x", "rfp.pdf p.35", f"{parent}.{i}"), verified_stage=s) for i, s in enumerate(stages, 1)]
    a = items(["bid", "bid", "later_stage", "bid", "post_award", "bid", "submission", "bid", "bid"])
    keep_with_list(a)
    assert [r["verified_stage"] for r in a] == ["bid"] * 6 + ["submission"] + ["bid"] * 2
    for mixed in (["bid", "post_award", "post_award", "bid"], ["bid", "bid", "later_stage"]):  # no bid list, or too short
        b = items(mixed, "8.1")
        keep_with_list(b)
        assert [r["verified_stage"] for r in b] == mixed


# M10 - facts of another row never leak in ------------------------------------------------------------------------------


def test_fact_audit_adds_only_printed_facts_of_the_row_itself():
    a, b = row("PQ-4", "Minimum 250 employees"), row("PQ-12", NOTE)
    page = f"Minimum 250 employees. Certificate from the Head of HR. {NOTE} EPFO challan for March."
    assert place_facts(f"Certificate from the Head of HR. {NOTE}", a, [a, b], page) == ("", "Certificate from the Head of HR", [NOTE])
    assert place_facts("Minimum 250 employees.", a, [a, b], page) == ("", "", [])  # already there
    assert place_facts("Must hold ISO 9001.", a, [a, b], page) == ("", "", [])  # not printed
    assert place_facts("EPFO challan for March.", a, [a, b], page) == ("", "EPFO challan for March", [])


# M11 - gap check -------------------------------------------------------------------------------------------------------


def _pg(n, text, file="f.pdf"):
    return Page(file, n, text, text, "digital", "rfp")


def test_gap_check_reports_every_list_the_rows_come_from():
    pages = [_pg(35, "\n".join(f"5.{i} The bidder must meet condition {i}" for i in range(1, 9)))]
    rows = [{"rfp_sl_no": f"5.{i}"} for i in (1, 3, 4, 5, 7)]
    assert missing_clause_numbers(rows, pages) == ["5.2", "5.6", "5.8"]
    assert missing_clause_numbers(rows + [{"rfp_sl_no": "1", "variants": [{"clause": "5.2"}], "parts": [{"rfp_sl_no": "5.6"}]}], pages) == ["5.8"]


def test_gap_check_ignores_an_unrelated_numbered_list_and_a_skipped_number():
    general = [_pg(3, "\n".join(f"{i}. General instruction {i}" for i in range(1, 16)))]
    assert missing_clause_numbers([{"rfp_sl_no": "1"}, {"rfp_sl_no": "2"}], general) == []
    skipped = [_pg(5, "1.\nEntity\n2.\nGST\n3.\nTurnover\n4.\nNet worth\n6.\nBlacklist\n7.\nOffice")]
    assert missing_clause_numbers([{"rfp_sl_no": s} for s in "123467"], skipped) == []  # 5 is not printed
    assert missing_clause_numbers([{"rfp_sl_no": s} for s in ("1", "2", "3", "4", "7(a)")], skipped) == ["6"]


def test_gap_check_does_not_span_from_the_table_to_a_far_annexure():
    base = [{"file": "f.pdf", "page": n, "text": t} for n, t in
            [(5, "1. GST\n2. PAN\n3. Turnover"), (40, "\n".join(f"{i}. Contract term {i}" for i in range(1, 30))), (90, "Form 7 Undertaking")]]
    src = Sources(base, [])
    pq = [{"id": f"PQ-{i}", "rfp_sl_no": s, "rfp_page": p} for i, (s, p) in enumerate([("1", "p.5"), ("2", "p.5"), ("3", "p.5"), ("7", "p.90")])]
    assert "pq" not in validation_gaps({"pq_criteria": pq, "tq_criteria": []}, src)
    assert "3" in validation_gaps({"pq_criteria": pq[:2] + pq[3:], "tq_criteria": []}, src)["pq"][0]


# M12 - scaled scoring sections ------------------------------------------------------------------------------------------


def _scored(rule):
    tq = [("1", 20), ("2", 10), ("4.1", 30), ("4.2", 30), ("4.3", 40)]
    r = {"tender_meta": {"extraction_warning": "technical rows add up to 130 but the tender's total is 100"},
         "evaluation_method": {"total_technical_marks": 100},
         "tq_criteria": [{"id": f"TQ-{i}", "rfp_sl_no": s, "max_marks": m} for i, (s, m) in enumerate(tq)]}
    return r, scale_groups(r, Sources([{"file": "f.pdf", "page": 28, "text": rule}], []))


@pytest.mark.parametrize("rule", [
    "The points scored (Ps) out of 100 shall be computed as Ps=calculated Ps/100 * 70)",
    "Presentation marks = marks obtained x 70/100",
    "Presentation will be evaluated out of 100 marks and the marks shall be scaled to 70.",
    "marks scored out of 100 will be proportionately reduced to a maximum of 70",
])
def test_a_scaled_section_counts_with_its_weight(rule):
    r, n = _scored(rule)
    assert n == 3 and sum(t["max_marks"] for t in r["tq_criteria"]) == pytest.approx(100)
    assert r["tq_criteria"][2]["raw_max_marks"] == 30 and r["tq_criteria"][2]["max_marks"] == 21
    assert r["tq_criteria"][2]["marks_scale"] == {"raw_total": 100, "scaled_to": 70, "factor": 0.7}
    assert r["tender_meta"]["extraction_warning"] is None and scale_groups(r, Sources([], [])) == 0  # once only


@pytest.mark.parametrize("text", ["Technical score St = 100 x T / Tm", "The minimum technical score is 70 out of 100.", "Score = marks/100 * 60"])
def test_marks_are_not_scaled_without_a_rule_that_explains_the_total(text):
    r, n = _scored(text)
    assert n == 0 and r["tq_criteria"][2]["max_marks"] == 30


# M13 - titles ------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("title,req,want", [
    ("Consortium Allowed", "Consortium bidding is strictly not allowed.", "Consortium Not Allowed"),
    ("Joint Venture permitted", "No joint venture or consortium shall participate.", "Joint Venture Not permitted"),
    ("Sub-contracting Allowed", "The bidder shall not subcontract the work.", "Sub-contracting Not Allowed"),
    ("Consortium Allowed", "A consortium of up to three members is allowed.", "Consortium Allowed"),
    ("Consortium Not Allowed", "Consortium is not permitted.", "Consortium Not Allowed"),
])
def test_a_title_never_says_the_opposite_of_its_rule(title, req, want):
    r = {"pq_criteria": [{"title": title, "requirement": req}]}
    fix_polarity_titles(r)
    assert r["pq_criteria"][0]["title"] == want


# M7 / M8 - validation of portal conditions and of versions ----------------------------------------------------------------

BASE = [{"file": "rfp.pdf", "page": 25, "text": "1. The bidder must be a registered company in India for the last five years.\n2. Valid GST."}]
PORTAL = [("portal.html", [{"file": "portal.html", "page": 1, "doc_role": "notice", "text":
           "Condition 1: Bidders shall not be under a declaration of ineligibility for corrupt practices.\n2 The bidder must be a "
           "registered company in Karnataka, India for the last five years."}])]


def _validated(rows):
    r = {"tender_meta": {}, "evaluation_method": {"type": "L1"}, "corrigenda_changes": [], "ambiguities": [], "pq_criteria": rows, "tq_criteria": []}
    v = validate(r, Sources(BASE, PORTAL))
    return r, v


def test_a_condition_printed_only_on_the_portal_page_is_kept_when_it_was_read_there():
    q = "Bidders shall not be under a declaration of ineligibility for corrupt practices."
    r, v = _validated([row("PQ-1", "The bidder must be a registered company in India for the last five years.", "p.25"),
                       row("PQ-H2", q, "portal.html p.25", harvested=True, clause_text=f"{q} The bidder must be a registered company in India for the last five years."), row("PQ-3", q, "portal.html p.1"),
                       row("PQ-H4", "Portal condition nobody printed anywhere at all", "portal.html p.1", "", harvested=True)])
    assert [x["id"] for x in r["pq_criteria"]] == ["PQ-1", "PQ-H2"]
    kept = r["pq_criteria"][1]  # its quote stays the portal's own words, whatever stands on page 1 of the tender document
    assert kept["rfp_page"] == "portal.html p.1" and kept["source_quote"] == q


def test_versions_are_kept_only_with_a_quote_that_is_really_printed():
    good, bad = (row("PQ-1", "The bidder must be a registered company in India for the last five years.", "p.25") for _ in "ab")
    fold_version(good, row("PQ-H2", "The bidder must be a registered company in Karnataka, India for the last five years.", "portal.html p.1"),
                 True, "India / in Karnataka")
    fold_version(bad, row("PQ-H3", "The bidder shall own an aircraft hangar in Mysuru since 1990 or earlier", "portal.html p.1"), False, "x")
    r, v = _validated([good, dict(bad, id="PQ-5")])
    kept, dropped = r["pq_criteria"]
    assert [(x["file"], x["page"], x["governs"]) for x in kept["variants"]] == [("portal.html", "p.1", True), ("rfp.pdf", "p.25", False)]
    assert kept["needs_review"] and "Karnataka" in kept["requirement"]
    assert "variants" not in dropped and any(w["check"] == "variant_removed" for w in v["warnings"])


def test_a_numbered_table_and_its_note_are_all_asked():
    text = "4. Eligibility Criteria\n" + "\n".join(f"{i}\nCriterion {i}: the bidder shall hold certificate {i} valid on the bid date and "
                                                   f"submit a self attested copy of it with the technical bid." for i in range(1, 13)) + "\n" + NOTE
    cl = segment([{"file": "f.pdf", "page": 37, "text": text}])
    us = [u for c in candidates(cl) for u in units(c)]
    assert any(NOTE in u.text for u in us)


def test_a_fact_only_two_repeating_rows_hold_is_not_lost_with_both():
    table = [row("PQ-1", "The bidder must hold a valid ISO 27001 certificate")]
    new = [row("PQ-H1", "The hosting site holds ISO 27001 and PCI DSS certificates", "p.8", "A"),
           row("PQ-H2", "The hosting site shall have ISO 27001 as well as PCI DSS certificates", "p.9", "B")]
    out, _ = relate_rows(table, new, Relate({"hosting site": ("same", "must hold", "same")}), None)
    assert any("PCI DSS" in r["requirement"] for r in out)


@pytest.mark.parametrize("label,value,found", [
    ("NDA/Pre Qualification", "Experience in the supply of water meters to at least 5 municipalities", True),
    ("NDA / Pre-Qualification", "Registered contractor of class A with a turnover of Rs 3 crore", True),
    ("NDA/Pre Qualification", "Please refer Tender documents.", False),
    ("NDA/Pre Qualification", "As per the eligibility conditions of the NIT", False),
    ("NDA/Pre Qualification", "NA", False),
    ("Pre-Qualification", "Criteria and the documents asked from every bidder", False),  # a table heading, not the portal's field
])
def test_the_portals_own_prequalification_field_is_a_condition_when_filled_in(label, value, found):
    class GW:
        def chat(self, **kw):
            return SimpleNamespace(content=json.dumps({"none": [f"C{k}" for k in range(1, 30)], "pq_criteria": []}), finish_reason="stop")

    page = f"Tender Fee in Rs\n1,000\nEMD Amount in Rs\n5,00,000\nWork Item Details\nTitle\nSupply of goods\n{label}\n{value}\nIndependent External Monitor/Remarks\nNA\nContract Type\nTender"
    h = harvest([{"file": "portal.html", "page": 1, "text": page}], GW(), None)
    assert [r["requirement"] for r in h.rows if r["stage"] == "bid"] == ([value] if found else [])
    clauses = "\n".join(c.text for c in segment([{"file": "portal.html", "page": 1, "text": page}]))
    assert "Contract Type" in clauses and "Tender Fee" in clauses  # nothing around it is lost


@pytest.mark.parametrize("letter,others,formality", [
    ("Sir/Madam, having examined the tender, we, the undersigned, offer to supply the pumps. We confirm that we have not been blacklisted or debarred.",
     ["The bidder must not be blacklisted or debarred by any government body"], True),
    ("Dear Sir, we offer to build the hall as per the drawings and confirm our price is firm.", [], True),
    ("Dear Sir, we offer to supply the pumps. We confirm that no director has been convicted.", ["The bidder must not be blacklisted"], False),
    ("The bidder must offer to train ten operators and must not be blacklisted.", ["The bidder must not be blacklisted"], False),
])
def test_the_bid_letter_is_a_formality_only_when_its_facts_have_rows(letter, others, formality):
    from backend.app.rubric.relations import whole_bid_letter
    assert whole_bid_letter(row("PQ-H9", letter), [row(f"PQ-{i}", t) for i, t in enumerate(others)]) is formality


@pytest.mark.parametrize("text,rows", [
    ("Note: Consortium is not allowed. If the OEM is participating in the bid process, then the bids from its authorized partners shall be rejected.", 2),
    ("Each bidder shall submit only one bid. Where the parent company also bids, the bid of the subsidiary shall not be considered.", 2),
    ("If the OEM is participating, then the bids from its authorized dealers shall be rejected.", 1),
    ("Joint venture is not permitted. The bidder shall be solely responsible for the work.", 1),
])
def test_two_rules_about_two_things_are_two_rows(text, rows):
    from backend.app.rubric.harvest import split_rules
    out = split_rules([row("", text)])
    assert len(out) == rows and " ".join(r["requirement"] for r in out) == text
    assert all(r["source_quote"] in text for r in out) or rows == 1


def test_a_split_rule_is_not_folded_back_into_the_consortium_row():
    new = [row("PQ-H1", "Consortium is not allowed.", "p.3", "Note"),
           row("PQ-H2", "If the OEM is participating, then the bids from its authorized partners shall be rejected.", "p.3", "Note")]
    out, _ = relate_rows([row("PQ-1", "Consortium or joint venture is not allowed")], new,
                         Relate({"If the OEM": ("same", "Consortium or", "same"), "Consortium is": ("same", "Consortium or", "same")}), None)
    assert any("authorized partners" in r["requirement"] for r in out)


def test_a_form_is_named_by_its_first_line_with_a_word():
    from backend.app.rubric.harvest import named_line
    assert named_line("9.5\nManufacturer's Authorization Form\nTo") == "Manufacturer's Authorization Form"
    assert named_line("Annexure 3\nX") == "Annexure 3" and named_line("12") == "12"


@pytest.mark.parametrize("text,declared", [
    ("4. No legal or regulatory action is pending against us that may affect the supply.", True),
    ("(c) No insolvency proceedings have been initiated against the bidder in the last three years.", True),
    ("There is no criminal case or enquiry pending against our firm or its directors.", True),
    ("No payment is pending against the invoices of the last quarter.", False),
    ("No action of the buyer shall be a ground for a claim against the authority.", False),
])
def test_a_clean_record_stated_the_other_way_round_is_a_declared_fact(text, declared):
    from backend.app.rubric.harvest import Clause, bid_by_wording, candidates
    assert bid_by_wording(text) is declared
    assert not declared or candidates([Clause("4", "f.pdf", [1], text)])


@pytest.mark.parametrize("text,kept", [
    ("No legal or regulatory action is pending against us", True),
    ("None of our directors has been convicted of any offence", True),
    ("We have not been blacklisted by any Government body", False),
])
def test_another_fact_about_the_past_is_not_folded_into_blacklisting(text, kept):
    out, _ = relate_rows([row("PQ-1", "The bidder must not be blacklisted or debarred by any Government department")],
                         [row("PQ-H1", text, "a.pdf p.1", "4")], Relate({text[:12]: ("same", "must not be", "same")}), None)
    assert (len(out) == 2) is kept


# A paragraph that states several conditions is one row for each ------------------------------------------------------


@pytest.mark.parametrize("text,titles", [
    ("The Bank invites expressions of interest from reputed software companies having a proven core banking product running in at least ten banks. The applicant should be an individual entity owning a Tier-1 solution. Consortium, joint venture and sub-contracting are not permitted.",
     ["Experience", "Bidder's legal status", "No consortium, joint venture or sub-contracting"]),
    ("This hospital intends to buy an information system. Vendors must have a hospital product already live at five or more hospitals; the vendor shall be a single legal entity which owns the platform it offers; no joint venture or sub-contracting of any kind will be entertained.",
     ["Experience", "Bidder's legal status", "No joint venture or sub-contracting"]),
    ("The bidder should have implemented a proven billing system in three utilities, should be an independent company with its own enterprise-class software, and consortium or JV bids shall not be accepted.",
     ["Experience", "Bidder's legal status", "No consortium or joint venture"]),
    ("Only firms who have completed two metering projects are eligible to apply. The firm must have an average turnover of Rs 5 crore in the last three years. Bidders shall not form a consortium or sub-contract any part of the work.",
     ["Experience", "Turnover", "No consortium or sub-contracting"]),
    ("The agency shall hold a valid ISO 27001 certificate. In addition, the agency must have a local office in the district with at least 5 engineers. The agency should not have been blacklisted by any government body. An agency can submit only one bid.",
     ["Certifications", "Local office", "Non-blacklisting", "One bid per bidder"]),
    ("Reputed vendors with proven software used by banks are invited to respond. Vendors have to be individual entities offering their own Tier 1 software and cannot be part of a consortium, a joint venture or a sub-contracting arrangement.",
     ["Experience", "Bidder's legal status", "No consortium, joint venture or sub-contracting"]),
    ("EOIs are invited from companies whose school management product is in use in at least 20 schools, who are individual entities with a top tier product of their own. Bids by consortiums, joint ventures or through sub-contractors will be rejected.",
     ["Experience", "Bidder's legal status", "No consortium, joint venture or sub-contracting"]),
])
def test_a_paragraph_with_several_conditions_gives_a_row_for_each(text, titles):
    from backend.app.rubric.separate import separate_rows
    out, cut = separate_rows([row("PQ-1", text, sl="Introduction", title="Eligibility", evidence_required="Work orders")])
    assert [r["title"] for r in out] == titles and cut == len(titles) - 1
    assert all(r["source_quote"] in text for r in out)  # every row quotes printed words
    assert out[0]["id"] == "PQ-1" and all("id" not in r for r in out[1:])


@pytest.mark.parametrize("text", [
    "The bidder must have implemented a payroll system for at least three government clients in the last five years. Each such project should have covered not less than 500 employees. Copies of work orders and completion certificates shall be submitted as proof. Projects executed for sister concerns shall not be considered.",
    "The bidder should be a company registered under the Companies Act. For this purpose, a partnership firm registered in India will also be considered. The certificate of incorporation must be enclosed, and the company should have been in existence for five years.",
    "Consortium, joint venture and sub-contracting are not permitted.",
    "The bidder shall not have a conflict of interest. A bidder has one if it: (a) shares a director with another bidder; (b) participates in more than one bid; or (c) employs staff of the buyer.",
    "The bidder must have an average turnover of Rs 25 crore over three years and must be a profit-making company in two of them.",
    "The bidder should be a registered company. In case of a consortium, the lead member should be a registered company and hold 51 % of the shares.",
])
def test_one_condition_with_its_proof_limits_or_list_stays_one_row(text):
    from backend.app.rubric.separate import separate_rows
    r = row("PQ-1", text, sl="Introduction")
    assert separate_rows([r]) == ([r], 0)


def test_a_numbered_table_item_stays_whole_except_for_a_prohibition():
    from backend.app.rubric.separate import separate_rows
    table = [row("PQ-7", "The bidder should be a cloud provider.", sl="1.7"),
             row("PQ-8", "The bidder should own a data centre in India. The data centre shall be ISO 27001 certified.", sl="1.8"),
             row("PQ-9", "The bidder should be a registered company in India. Joint venture shall not be allowed.", sl="1.9")]
    out, cut = separate_rows(table)
    assert cut == 1 and out[:2] == table[:2] and [r["title"] for r in out[2:]][1] == "No joint venture"


def test_the_title_of_a_ban_names_only_what_is_barred_and_values_go_with_their_condition():
    from backend.app.rubric.separate import separate_rows
    text = "The bidder must have completed 3 similar projects. A consortium of three members is allowed. Sub-contracting is not permitted. The bidder must have a turnover of Rs 5 crore."
    out, _ = separate_rows([row("PQ-1", text, sl="2", numeric_rule={"min_value": 5})])
    by = {r["title"]: r for r in out}
    assert "No sub-contracting" in by and not any("consortium" in t.lower() for t in by)
    assert "numeric_rule" in by["Turnover"] and "numeric_rule" not in by["Experience"]


def test_separated_conditions_reach_the_rubric_as_rows_of_their_own():
    from backend.app.rubric.relations import place_harvested
    text = "Vendors must have a billing product live at five utilities. The vendor shall be a single legal entity. Consortium or sub-contracting is not permitted."
    for table, harvested in (([row("PQ-1", text, sl="Intro")], []), ([], [dict(row(None, text, sl="Intro"), harvested=True)])):
        rows, info = place_harvested(table, harvested, Relate(), None)
        assert len(rows) == 3 and info["separated"] == 2 and len({r["id"] for r in rows}) == 3


@pytest.mark.parametrize("text,end,want", [
    ("A consortium of three members may bid. Sub-contracting of any part of the work is not\npermitted. The MoU shall be enclosed.", "part of the work is not", "is not\npermitted."),
    ("Bids of firms debarred on the date of opening shall\nbe rejected; others are evaluated.", "on the date of opening shall", "be rejected;"),
    ("The bidder must own two cranes. The cranes must be insured.", "must own two cranes", "two cranes."),
    ("Bids are filed on the site of the State www.tenders.gov.in. Late bids are ignored.", "of the State www.tenders.gov.in", "gov.in."),
])
def test_a_passage_never_ends_in_the_middle_of_its_sentence(text, end, want):
    from backend.app.rubric.harvest import cut_text
    assert cut_text(text, " ".join(text.split()[:5]), end).endswith(want)


@pytest.mark.parametrize("req,cat,kept", [
    ("Technical team of 10 professionals: not less than 51% of the proposed team", "manpower_strength", True),
    ("The lead member shall execute at least 51% of the implementation", "jv_consortium", False),
])
def test_a_share_of_something_else_is_not_the_same_condition(req, cat, kept):
    into = row("PQ-1", "The lead member shall execute not less than 51% of the core implementation responsibilities", cat="jv_consortium")
    out, _ = relate_rows([into], [row("PQ-H1", req, "p.9", "14", cat)], Relate({req[:20]: ("same", "core implementation", "same")}), None)
    assert (len(out) == 2) is kept


@pytest.mark.parametrize("req,kept", [
    ("The quality certifications of clause 4 shall be held by the Lead Member; an Other Member may supplement them.", True),
    ("Each member of the consortium shall meet the criteria on registration and blacklisting individually.", True),
    ("The bidder and the consortium partner, if any, should hold a valid ISO 9001 certificate.", False),
])
def test_how_consortium_members_share_a_condition_is_a_row_of_its_own(req, kept):
    out, _ = relate_rows([row("PQ-9", "The Bidder shall possess a valid ISO 9001 certificate.", cat="certification")],
                         [row("PQ-H1", req, "p.8", "2(vi)", "certification")], Relate({req[:22]: ("same", "shall possess", "same")}), None)
    assert (len(out) == 2) is kept


def test_a_members_rule_repeated_in_a_table_is_still_folded():
    first = row("PQ-H1", "The Lead Member shall individually meet not less than 75% of the turnover requirement.", cat="jv_consortium")
    again = row("PQ-H2", "Average annual turnover: Lead Member not less than 75%", "p.26", "D-3", "jv_consortium")
    out, _ = relate_rows([first], [again], Relate({"Average annual": ("same", "individually meet", "same")}), None)
    assert len(out) == 1


# Branches of a choice are ONE condition ------------------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "The Bidder should be A. Proprietorship firm registered under the Shops Act with a valid certificate. OR an entity registered under the Companies Act, 2013. The company should be incorporated in India OR C. partnership firm registered under the Partnership Act OR B. Copy of certificate of incorporation",
    "The Bidder should be A. Proprietorship firm (certified copy of registration certificate) registered under relevant Act OR B. An entity registered under the Companies Act 1956/2013 OR C. A partnership firm registered under the Indian Partnership Act 1932. B. Copy of certificate of incorporation. C. Registered partnership deed.",
    "The applicant must be any of the following: (a) a company incorporated in India; (b) a registered society holding a valid ISO 9001 certificate; (c) an LLP registered under the LLP Act.",
    "The vendor shall either be a company registered in India. Or the vendor shall be a firm certified by the State. Or the vendor shall be a cooperative society.",
    "Bidder should be one of these:\n1. Proprietorship firm. The firm should have a certified trade licence.\n2. Company. The company should be incorporated under the Companies Act.\n3. LLP registered in India.",
    "The bidder should be a proprietorship firm, should hold a certified registration, or the bidder should be a company registered under the Companies Act, or the bidder should be a partnership firm.",
    "The Bidder should have a turnover of Rs 5 crore in the last three years OR the bidder should have positive net worth of Rs 2 crore. Certificate of the auditor to be submitted.",
    "Legal entity: the bidder must be ONE OF THE FOLLOWING - A) Sole proprietorship holding a certified trade licence. The certificate must be valid on the bid date. B) Private or public limited company. The company must be in existence for three years. C) Registered society.",
    "The Agency shall be a company incorporated in India\nOR\nThe Agency shall be a partnership firm with a certified deed\nOR\nThe Agency shall be a proprietorship firm registered under the relevant Act\nCopy of incorporation certificate / partnership deed / registration certificate",
])
def test_branches_of_a_choice_are_one_row_whatever_the_layout(text):
    from backend.app.rubric.separate import separate_rows
    r = row("PQ-1", text, sl="1")
    assert separate_rows([r]) == ([r], 0)
    assert separate_rows([dict(r, harvested=True)])[1] == 0


def test_conditions_beside_a_choice_are_still_rows_of_their_own():
    from backend.app.rubric.separate import separate_rows
    out, cut = separate_rows([row("PQ-1", "The bidder should be A. a proprietorship firm with a certified licence OR B. a company registered under the Companies Act. The bidder must have an average turnover of Rs 3 crore in three years. Consortium is not permitted.", sl="Intro")])
    assert cut == 2 and [r["title"] for r in out] == ["Bidder's legal status", "Turnover", "No consortium"]
    assert "proprietorship" in out[0]["requirement"] and "Companies Act" in out[0]["requirement"]


def test_three_prohibitions_in_one_paragraph_stay_three_rows():
    from backend.app.rubric.separate import separate_rows
    text = "Each bidder shall submit only one bid. Consortium or joint venture is not permitted. The bidder must not have been blacklisted by any government department."
    out, _ = separate_rows([row("PQ-1", text, sl="4")])
    assert [r["title"] for r in out] == ["One bid per bidder", "No consortium or joint venture", "Non-blacklisting"]
