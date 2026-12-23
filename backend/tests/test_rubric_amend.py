"""A corrigendum deletes, changes or merely mentions an eligibility clause: what becomes of its row."""
import copy

import pytest

from backend.app.rubric.amend import apply_changes, is_deletion, labels_of
from backend.app.rubric.harvest import bid_by_wording
from backend.app.rubric.relations import is_bid, relate_rows
from backend.tests.test_rubric_pq_completeness import Relate, row

TURNOVER = "The bidder should have an average annual turnover of Rs 75 crore in the last three financial years."
OFFICE = "The bidder should have a service office in the district with at least five engineers."
CERTS = "The bidder shall hold: (a) ISO 9001 certificate; (b) CMMI Level 5 certificate; (c) ISO 27001 certificate."


def rubric(change, *extra):
    return {"pq_criteria": [row("PQ-1", TURNOVER, sl="3.1", cat="turnover"), row("PQ-2", OFFICE, sl="3.2", cat="local_presence"),
                            row("PQ-3", CERTS, sl="3.3", cat="certification"), *extra],
            "corrigenda_changes": [{"source_file": "C1.pdf", "impact": "eligibility", "page": "p.2", **c} for c in ([change] if isinstance(change, dict) else change)]}


def pages(text):
    return [("C1.pdf", [{"file": "C1.pdf", "page": 1, "text": "Corrigendum 1"}, {"file": "C1.pdf", "page": 2, "text": text}])]


@pytest.mark.parametrize("change,printed", [
    ({"clause_ref": "3.2", "before": "", "after": "Deleted"}, "Clause 3.2  Existing: service office  Amended: Deleted"),
    ({"clause_ref": "Eligibility table", "before": OFFICE, "after": "This criterion has been deleted."}, OFFICE + " This criterion has been deleted."),
    ({"clause_ref": "Clause 3.2, Page No: 14", "before": None, "after": "Clause 3.2 stands deleted"}, "2. Clause 3.2 stands deleted."),
    ({"clause_ref": "General", "before": "", "after": f'The condition "{OFFICE}" is hereby withdrawn'}, f'The condition "{OFFICE}" is hereby withdrawn.'),
    ({"clause_ref": "3.2", "before": "service office", "after": "omitted", "impact": "other"}, None),
])
def test_a_deleted_clause_stays_visible_and_is_no_live_condition(change, printed):
    r = rubric(change)
    n = apply_changes(r, pages(printed) if printed else pages("3.2 is omitted"))
    a, office, c = r["pq_criteria"]
    if change.get("impact") == "other":  # a bare 'other' change naming no eligibility text: not acted on
        assert n == 0 and is_bid(office)
        return
    assert n == 1 and office["status"] == "deleted" and not is_bid(office) and is_bid(a) and is_bid(c)
    assert office["requirement"] == OFFICE and office["deleted_by"]["file"] == "C1.pdf" and office["deleted_by"]["page"] == "p.2"
    assert any(w in office["deleted_by"]["quote"].lower() for w in ("deleted", "withdrawn"))
    again = copy.deepcopy(r)
    apply_changes(again, pages(printed))
    assert again["pq_criteria"] == r["pq_criteria"]  # a saved rubric validated again stays as it is


@pytest.mark.parametrize("change,printed,left,gone", [
    ({"clause_ref": "3.3(b)", "before": "", "after": "Deleted"}, "Clause 3.3(b): Deleted", ["ISO 9001", "ISO 27001"], "CMMI"),
    ({"clause_ref": "3.3", "before": "(b) CMMI Level 5 certificate", "after": "stands deleted"}, "3.3 (b) CMMI Level 5 certificate stands deleted", ["ISO 9001", "ISO 27001"], "CMMI"),
    ({"clause_ref": "3.2", "before": OFFICE, "after": 'The words "with at least five engineers" are deleted'},
     OFFICE + ' The words "with at least five engineers" are deleted', ["service office in the district"], "engineers"),
])
def test_deleting_a_part_takes_only_that_part_out(change, printed, left, gone):
    r = rubric(change)
    assert apply_changes(r, pages(printed)) == 1
    t = next(x for x in r["pq_criteria"] if x.get("deleted_text"))
    assert is_bid(t) and "deleted_by" not in t and gone not in t["requirement"] and gone in t["requirement_before"]
    assert all(x in t["requirement"] for x in left) and t["deleted_text"][0]["page"] == "p.2"
    assert sum(is_bid(x) for x in r["pq_criteria"]) == 3


@pytest.mark.parametrize("change", [
    {"clause_ref": "3.2", "before": "", "after": "For clause 3.2 the address of the office may be given in the format of Annexure 6 of the tender document."},
    {"clause_ref": "3.2", "before": "Please delete clause 3.2", "after": "Clause 3.2 is not deleted"},
    {"clause_ref": "3.2", "before": "", "after": "The request to delete this clause is not accepted"},
])
def test_a_corrigendum_that_only_mentions_the_clause_changes_nothing_in_it(change):
    r = rubric(change)
    apply_changes(r, pages("Clause 3.2: " + change["after"]))
    assert [x["requirement"] for x in r["pq_criteria"]] == [TURNOVER, OFFICE, CERTS] and all(map(is_bid, r["pq_criteria"]))


def test_a_deletion_that_is_not_printed_in_the_corrigendum_is_not_applied():
    r = rubric({"clause_ref": "3.2", "before": "", "after": "Deleted"})
    assert apply_changes(r, pages("3.2 The office may be in a neighbouring district.")) == 0
    assert is_bid(r["pq_criteria"][1]) and r["pq_criteria"][1]["needs_review"]


@pytest.mark.parametrize("before,after,want", [
    ("Rs 75 crore", "Rs 40 crore", "turnover of Rs 40 crore in the last three"),
    ("average annual turnover of Rs 75 crore", "average annual turnover of Rs 40 crore from IT services in any of the years", "Rs 40 crore from IT services in any of the years in the last three"),
    (TURNOVER, "The bidder should have an average annual turnover of Rs 40 crore in the last five financial years.", "Rs 40 crore in the last five"),
    ("Annual turnover: 75 Cr", "40 Cr", "75 Cr -> 40 Cr]"),
])
def test_a_changed_value_reaches_the_judged_text(before, after, want):
    r = rubric({"clause_ref": "3.1", "before": before, "after": after})
    r["pq_criteria"][0]["numeric_rule"] = {"min_value": 750000000}
    assert apply_changes(r, pages(after)) == 1
    t = r["pq_criteria"][0]
    assert want in t["requirement"] and t["requirement_before"] == TURNOVER and t["amended_by"] == "C1.pdf" and "numeric_rule" not in t


def test_the_old_value_is_no_version_that_could_govern_an_amended_row():
    new = TURNOVER.replace("75", "40")
    old_row, new_row = row("PQ-1", new, sl="3.1", cat="turnover"), row("PQ-H9", TURNOVER, "rfp.pdf p.9", "3.1", "turnover")
    rows, _ = relate_rows([old_row], [new_row], Relate({"Rs 75": ("version", "Rs 40", "new")}), None)
    assert "75" in rows[0]["requirement"]  # the stricter text governs until the corrigendum is applied
    r = {"pq_criteria": rows, "corrigenda_changes": [{"source_file": "C1.pdf", "clause_ref": "3.1", "before": TURNOVER, "after": new, "impact": "eligibility"}]}
    apply_changes(r, pages(new))
    assert "40" in r["pq_criteria"][0]["requirement"] and "75" not in r["pq_criteria"][0]["requirement"] and "variants" not in r["pq_criteria"][0]


def test_the_old_clause_read_again_from_the_rfp_becomes_one_row_with_the_amended_one():
    new = TURNOVER.replace("75", "40")
    r = {"pq_criteria": [row("PQ-1", new, sl="3.1", cat="turnover"), dict(row("PQ-H7", TURNOVER, sl="3.1", cat="turnover"), harvested=True)],
         "corrigenda_changes": [{"source_file": "C1.pdf", "clause_ref": "3.1", "before": TURNOVER, "after": new, "impact": "eligibility"}]}
    apply_changes(r, pages(new))
    assert [x["id"] for x in r["pq_criteria"]] == ["PQ-1"] and "75" not in r["pq_criteria"][0]["requirement"]


def test_a_later_corrigendum_can_restore_a_deleted_clause():
    r = rubric([{"clause_ref": "3.2", "before": OFFICE, "after": "Deleted"},
                {"source_file": "C2.pdf", "clause_ref": "3.2", "before": OFFICE, "after": OFFICE.replace("five", "two")}])
    apply_changes(r, pages("3.2 Deleted") + [("C2.pdf", [{"file": "C2.pdf", "page": 1, "text": OFFICE.replace("five", "two")}])])
    t = r["pq_criteria"][1]
    assert is_bid(t) and "two engineers" in t["requirement"] and "deleted_by" not in t


def test_references_and_deletion_words():
    assert labels_of("Section III, Page No: 23, Sub-section 6") == {"6"} and labels_of("Clause 4.2 (b) / Page 30-31") == {"4.2(b)"}
    assert is_deletion("Deleted") and is_deletion("Clause 4 stands deleted.") and is_deletion("This requirement is no longer applicable")
    assert not is_deletion("Clause 4 is deleted and replaced by: turnover of Rs 5 crore") and not is_deletion("Kindly delete the clause")


@pytest.mark.parametrize("text,bid", [
    ("A Bid shall be rejected by the Employer if it is determined at any stage that the respective bidders and/or any of its personnel, or its agents, or its sub-contractors, "
     "manufacturers, sub-consultants, service providers, suppliers and/or their employees has engaged in corrupt, fraudulent or coercive practices in competing for the work.", True),
    ("4.6 Prohibited practices. The Authority may reject a Proposal without being liable in any manner whatsoever to the Applicant or to any member of its group, whether before or after the opening, "
     "if it finds that the Applicant has, directly or indirectly or through an agent, consultant or adviser, indulged in any undesirable practice or restrictive practice.", True),
    ("Bidders and their officers, employees and advisers shall not indulge in any fraudulent practice during the selection.", True),
    ("Corrupt practice means the offering or giving of anything of value to influence an official.", False),
    ("The contractor shall train the staff of the buyer in the detection of fraud.", False),
])
def test_a_conduct_clause_is_a_bid_condition_however_many_parties_it_lists(text, bid):
    assert bid_by_wording(text) is bid


def test_a_conduct_rule_is_not_folded_into_conflict_of_interest():
    coi = row("PQ-1", "A bidder shall not have a conflict of interest with the authority.", sl="4.5", cat="conflict_of_interest")
    conduct = row("PQ-H1", "Bids of bidders engaged in corrupt or fraudulent practices shall be rejected.", "p.9", "4.6", "conflict_of_interest")
    out, _ = relate_rows([coi], [conduct], Relate({"corrupt or": ("same", "conflict of interest with", "same")}), None)
    assert len(out) == 2


def test_the_report_says_which_corrigendum_deleted_the_row():
    from backend.app.rubric.report import _evidence
    r = dict(row("PQ-2", OFFICE), status="deleted", evidence_status="found_on_cited_page", deleted_by={"file": "C1.pdf", "page": "p.2", "quote": "3.2 Deleted"})
    assert _evidence(r).startswith("DELETED by C1.pdf p.2: 3.2 Deleted")


def test_the_matcher_reads_active_rows_only():
    from backend.app.qualify.pipeline import load_criteria
    r = rubric({"clause_ref": "3.2", "before": "", "after": "Deleted"})
    apply_changes(r, pages("Clause 3.2 Deleted"))
    assert [x["id"] for x in load_criteria(r)] == ["PQ-1", "PQ-3"]


@pytest.mark.parametrize("text,own_row", [
    ("Any proposal shall be rejected if the bidder has engaged in corrupt, fraudulent or coercive practices.", True),
    ("The bidder shall sign the declaration on conflict of interest on its letterhead.", False),
])
def test_a_conduct_rule_labelled_submission_is_not_merged_into_conflict_of_interest(text, own_row):
    from backend.app.rubric.relations import place_harvested
    coi = row("PQ-1", "A bidder shall not have a conflict of interest with the authority.", sl="4.5", cat="conflict_of_interest")
    new = dict(row(None, text, "p.9", "4.6", "conflict_of_interest"), harvested=True, stage="submission")
    rows, _ = place_harvested([coi], [new], Relate(), None)
    assert any(text[:30] in r["requirement"] and is_bid(r) for r in rows) is own_row
