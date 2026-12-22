"""Evidence matching, round 2 of the PQ fixes: each mechanism is tested on several differently worded requirements
(normal Indian tender phrasing) and on at least one wording it must NOT match, so a fix that only works on the
wording it was found on fails here."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.alternatives import split_alternatives
from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import (assess, merge_readings, parse_attributes, set_condition, status_date)
from backend.app.qualify.policy import MEETS, PARTIAL, UTV

BID = date(2026, 3, 11)


# ---------------------------------------------------------------- G4: manner-only alternatives are no condition

@pytest.mark.parametrize("text", [
    "The CBS should be integrated with NPCI services either directly or via an authorized service provider in at "
    "least 5 Urban Co-operative Banks.",
    "The bidder should have implemented UPI for 3 banks, directly or through a sponsor bank.",
    "Experience of supplying the software either on its own or through a partner to two State departments.",
    "The bidder shall have executed the work directly or as a sub-contractor for any PSU.",
])
def test_manner_alternatives_are_not_conditions(text):
    got = split_alternatives(text)
    assert got is None or not got.get("options")


def test_real_alternatives_of_client_or_work_stay():
    got = split_alternatives("Experience of website development for universities, colleges, or government departments")
    assert got and len(got["options"]) == 3


# ---------------------------------------------------------------- G1: a status asked at a date is checked in code

@pytest.mark.parametrize("attr,left", [
    ("Live as of 31.12.2025", None),
    ("ASP Model live in Urban Co-operative Banks as of 31.12.2025", "ASP Model live in Urban Co-operative Banks"),
    ("Operational as on date of bid submission", None),
    ("Software implemented by 31st March 2025 in a District Co-operative Bank", "Software implemented in a District Co-operative Bank"),
    ("CBS running till 30-06-2026", "CBS"),
])
def test_status_dates_leave_the_attributes(attr, left):
    got = parse_attributes([{"n": 1, "text": attr, "core": True}])
    assert (got[0]["text"] if got else None) == left


def test_a_plain_attribute_with_a_year_is_kept():
    got = parse_attributes([{"n": 1, "text": "Implemented for a State Government department in 2023", "core": True}])
    assert got and got[0]["text"].endswith("2023")


@pytest.mark.parametrize("text,want", [
    ("must be live in a minimum of 20 UCBs as of 31.12.2025", date(2025, 12, 31)),
    ("operational in 5 banks as on 31st March 2026", date(2026, 3, 31)),
    ("implemented by 30-09-2025 in two departments", date(2025, 9, 30)),
])
def test_status_date(text, want):
    assert status_date(text) == want


def test_no_status_date_in_a_look_back_phrase():
    assert status_date("in the last five financial years") is None


def _bag(rows):
    bag, ids = EvidenceBag("X"), {}
    for pid, doc_type, quote, dated in rows:
        meta = {"_id": f"d-{pid}", "file_name": f"{pid}.pdf", "document_type": doc_type}
        page = f"{quote}\nDated- {dated[8:10]}.{dated[5:7]}.{dated[0:4]}"
        ids[pid] = bag.add_quote(meta, {1: page}, quote, page=1, extracted_by="llm", fact=quote, supports="w",
                                 values={"project_id": pid})
        bag.add_quote(meta, {1: page}, f"Dated- {dated[8:10]}.{dated[5:7]}.{dated[0:4]}", page=1, extracted_by="pattern",
                      fact="award date", supports="dates",
                      values={"project_id": pid, "date": dated, "role": "award", "document_type": doc_type})
    return bag, ids


def test_work_dated_after_the_reference_date_does_not_count():
    text = "The proposed ASP Model must be live in at least one Urban Co-operative Bank as of 31.12.2025"
    bag, ids = _bag([("early", "Work Order", "Work order for CBS on ASP model for the Urban Bank", "2023-05-02"),
                     ("late", "Work Order", "Work order for CBS on ASP mode for the Merchants Bank", "2026-11-23")])
    attrs = [{"n": 1, "text": "CBS on ASP model", "core": True}]
    reading = {"attributes": attrs, "summary": "", "projects": [
        {"project": "Late Merchants Bank", "evidence_ids": [ids["late"]], "work_type": "same", "shows": [1],
         "options_shown": {}, "reason": "r", "client_type": "cooperative"}]}
    r = assess(text, reading, bag, window=None, bid_date=BID, years_n=None, proof="Purchase Orders", alts=None)
    assert r["verdict"] == UTV and "after 2025-12-31" in str(r["assessments"][0]["caveats"])
    reading["projects"][0].update(project="Early Urban Bank", evidence_ids=[ids["early"]])
    assert assess(text, reading, bag, window=None, bid_date=BID, years_n=None, proof="Purchase Orders",
                  alts=None)["verdict"] == MEETS


# ---------------------------------------------------------------- G2: 'including one ...' is a condition on the set

@pytest.mark.parametrize("text,want", [
    ("at least Two full scale ERP Projects (including cloud-based ERP implementation) in last 5 years",
     "cloud-based ERP implementation"),
    ("Minimum of 4 ERP projects implemented, along with one for a PSU or govt. dairy organisation like KMF",
     "a PSU or govt. dairy organisation like KMF"),
    ("3 similar projects including one for a State Government department", "a State Government department"),
    ("two projects of which one for a Central PSU", "a Central PSU"),
    ("three similar works including at least one (1) project for a Municipal Corporation", "a Municipal Corporation"),
])
def test_set_condition(text, want):
    assert set_condition(text) == want


def test_including_inside_a_scope_list_is_not_a_set_condition():
    assert set_condition("implemented ERP including finance, HR and payroll modules for a Government body") is None


def test_set_condition_caps_at_partially_meets_when_no_project_shows_it():
    text = "at least Two ERP Projects (including cloud-based ERP implementation) in last 5 years"
    bag, ids = _bag([("a", "Completion Certificate", "Completed ERP implementation for the Alpha Sugar factory",
                      "2023-01-10"),
                     ("b", "Completion Certificate", "Completed ERP implementation for the Bravo Steel plant",
                      "2024-01-10")])
    attrs = [{"n": 1, "text": "Full scale ERP project", "core": True},
             {"n": 2, "text": "Cloud-based ERP implementation", "core": True}]
    proj = [{"project": n, "evidence_ids": [ids[k]], "work_type": "same", "shows": [1], "options_shown": {},
             "reason": "r", "client_type": "private"} for k, n in (("a", "Alpha Sugar"), ("b", "Bravo Steel"))]
    r = assess(text, {"attributes": attrs, "projects": proj, "summary": ""}, bag, window=None, bid_date=BID,
               years_n=None, proof=None, alts=None)
    assert r["verdict"] == PARTIAL and "cloud-based ERP implementation" in r["explanation"]
    proj[1]["shows"] = [1, 2]
    assert assess(text, {"attributes": attrs, "projects": proj, "summary": ""}, bag, window=None, bid_date=BID,
                  years_n=None, proof=None, alts=None)["verdict"] == MEETS


# ---------------------------------------------------------------- G3: two readings merged per project, never upward

def test_merge_keeps_only_what_both_readings_show():
    bag, ids = _bag([("a", "Completion Certificate", "Completed CBS for the Alpha bank", "2023-01-10")])
    first = {"attributes": [{"n": 1, "text": "CBS", "core": True}, {"n": 2, "text": "approval system", "core": True}],
             "projects": [{"project": "Alpha", "evidence_ids": [ids["a"]], "work_type": "same", "shows": [1, 2]}]}
    second = {"attributes": first["attributes"],
              "projects": [{"project": "Alpha bank", "evidence_ids": [ids["a"]], "work_type": "close", "shows": [1]}]}
    m = merge_readings(first, second, bag)
    assert m["projects"][0]["shows"] == [1] and m["projects"][0]["work_type"] == "close"
    alone = merge_readings(first, {"attributes": first["attributes"], "projects": []}, bag)
    assert alone["projects"][0]["shows"] == [] and alone["projects"][0]["work_type"] == "different"


# ---------------------------------------------------------------- G5: the named proof of an office

@pytest.mark.parametrize("text", ["Trade License copy to be submitted", "Copy of rent agreement / lease deed of the "
                                  "office", "Shop & Establishment certificate of the local office",
                                  "Latest property tax receipt or electricity bill of the office premises"])
def test_named_office_proofs_are_read(text):
    assert C._PRESENCE_PROOF.search(text)


def test_an_office_requirement_without_a_named_proof_has_none():
    assert not C._PRESENCE_PROOF.search("The bidder should have an office in Kerala. Proof of office address.")


# ---------------------------------------------------------------- G6: place of registration

@pytest.mark.parametrize("text,want", [
    ("must be a registered company in Karnataka, India, registered under the Companies Act", "Karnataka"),
    ("The bidder should be incorporated in the State of Kerala", "Kerala"),
    ("should have its registered office in Goa", "Goa"),
    ("firm registered in Tamil Nadu under the Partnership Act", "Tamil Nadu"),
])
def test_registration_state(text, want):
    assert C.registration_state(text) == want


@pytest.mark.parametrize("text", ["must be a registered company in India", "registered in Maharashtra or any other "
                                  "state of India", "should have an office in Karnataka"])
def test_no_registration_state(text):
    assert C.registration_state(text) is None


# ---------------------------------------------------------------- new row kinds

@pytest.mark.parametrize("text,names", [
    ("DC and DRC shall comply with SOC 1/2/3 and PCI DSS (latest version)", {"SOC 1/2/3", "PCI DSS"}),
    ("Copy of SOC 2 Type II report of the data centre", {"SOC 2 Type II"}),
    ("The bidder must hold a valid PCI-DSS certification", {"PCI-DSS"}),
])
def test_soc_and_pci_names(text, names):
    assert names <= set(C._named_certificates({"requirement": text}))


@pytest.mark.parametrize("text,n", [
    ("More than 100 permanent employees with PF and ESI registration as on 31-03-2026", 100),
    ("minimum 50 full-time technical employees on its rolls", 50),
    ("at least 250 employees on payroll", 250),
])
def test_headcount_with_qualifiers(text, n):
    assert int(C._HEADCOUNT.search(text).group(1)) == n


def test_pf_esi_registration_inside_a_headcount_row_is_a_part():
    req = {"requirement": "More than 100 permanent employees with PF and ESI registration as on 31-03-2026"}
    assert C.routed_types(req, ["personnel"]) == ["personnel", "tax_registration"]
    assert C.routed_types({"requirement": "at least 100 employees on payroll"}, ["personnel"]) == ["personnel"]


# ---------------------------------------------------------------- council points that held

from backend.app.qualify.experience import PENDING  # noqa: E402
from backend.app.qualify.rules import turnover_verdict  # noqa: E402


@pytest.mark.parametrize("quote", ["The project is currently ongoing and under implementation",
                                   "VGIPL will perform Go Live of the CBS software after the upgrade",
                                   "UAT is in progress and go-live is awaited",
                                   "implementation is in progress at the head office",
                                   "data migration is pending from the bank's side"])
def test_work_still_in_progress_is_pending(quote):
    assert PENDING.search(quote)


@pytest.mark.parametrize("quote", ["The project is on-going with operations and maintenance support for CBS",
                                   "has successfully implemented the CBS and the support is ongoing",
                                   "went live on 11 July 2023 across all branches"])
def test_ongoing_support_after_go_live_is_not_pending(quote):
    assert not PENDING.search(quote)


def _cert(values):
    return [{"name": "CA", "issued": None, "values": values, "ev": {k: f"E{i}" for i, k in enumerate(values)}}]


def test_turnover_in_any_one_of_the_last_years():
    w = ["2023-24", "2024-25", "2025-26"]
    vals = {"2023-24": 3e7, "2024-25": 6e7, "2025-26": 4e7}
    assert turnover_verdict(w, 5e7, False, _cert(vals), any_year=True)["verdict"] == MEETS
    assert turnover_verdict(w, 5e7, False, _cert(vals))["verdict"] == "Does Not Meet"  # each year
    assert turnover_verdict(w, 7e7, False, _cert(vals), any_year=True)["verdict"] == "Does Not Meet"
