"""Evidence matching, round 2 of the PQ fixes: each mechanism is tested on several differently worded requirements
(normal Indian tender phrasing) and on at least one wording it must NOT match, so a fix that only works on the
wording it was found on fails here."""
from __future__ import annotations

from datetime import date

import re

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.alternatives import split_alternatives
from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import (assess, merge_readings, parse_attributes, set_condition, status_date)
from backend.app.qualify.policy import DNM, MEETS, PARTIAL, UTV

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
                  alts=None)["verdict"] == PARTIAL  # in time, but an order does not show that the system is live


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


# ---------------------------------------------------------------- round-1 rules the council called narrow, reworded

@pytest.mark.parametrize("req", [
    "Bidder details form: Name of the Firm, Registered Office Address, Contact Person, E-mail ID, Mobile No.",
    "Furnish the following: name of the bidder, address of the firm, telephone number, email address and website",
    "Particulars of the company: Company name; Registered address; Phone No; Fax No; Name of authorised signatory",
])
def test_forms_of_particulars_are_declarations(req):
    assert C.classify({"category": "registration_class", "requirement": req})[0] == ["declaration"]


def test_a_registration_row_with_two_fields_is_still_a_registration():
    got = C.classify({"category": "tax_registration", "requirement": "Valid GST registration and PAN of the company "
                      "with registered address"})
    assert got[0] == ["tax_registration"]


@pytest.mark.parametrize("req", [
    "The Purchaser reserves the right to verify the credentials submitted. Experience of in-house projects shall not "
    "be considered.",
    "The Department may visit the client sites to verify the claims. Ongoing projects will not be counted.",
    "The Employer reserves the right to call for original documents for verification.",
])
def test_rows_that_are_only_the_buyers_rights_or_counting_rules(req):
    assert C.classify({"category": "experience_similar_works", "requirement": req})[0] == ["declaration"]


def test_a_real_condition_with_a_counting_rule_is_not_only_a_rule():
    req = ("The bidder must have completed two ERP projects for Government clients. Projects for private clients "
           "shall not be considered.")
    assert C.classify({"category": "experience_similar_works", "requirement": req})[0] == ["similar_experience"]


@pytest.mark.parametrize("req,name", [
    ("Data centre should be Uptime Institute Tier III certified", "Uptime Institute Tier III"),
    ("The DC shall have TIA-942 Rated-3 certification", "TIA-942 Rated-3"),
    ("Bidder must be CERT-In empanelled for VAPT? No: VAPT report from an auditor; valid MeitY empanelment of the CSP",
     "MeitY"),
])
def test_certificate_names_in_other_wordings(req, name):
    assert any(n.startswith(name) for n in C._named_certificates({"requirement": req}))


@pytest.mark.parametrize("req", [
    "Office in India; a branch office in Patna is desirable",
    "Service centre in India, preferably in Bhubaneswar",
    "The bidder should have an office in India (office in Mumbai will be preferred)",
])
def test_preferences_are_not_conditions(req):
    assert "India" in C._PREFERENCE.sub(" ", req) and not re.search(r"Patna|Bhubaneswar|Mumbai",
                                                                     C._PREFERENCE.sub(" ", req))


@pytest.mark.parametrize("req,n", [
    ("minimum of one hundred (100) employees, including technical, implementation, and support personnel", 100),
    ("at least 200 staff on rolls comprising developers, testers and support engineers", 200),
    ("not less than 50 employees, consisting of programmers and network engineers", 50),
])
def test_total_headcount_described_by_roles(req, n):
    assert C._TOTAL_INCLUDING.search(req) and int(C._HEADCOUNT.search(req).group(1)) == n


def test_roles_with_their_own_count_are_not_a_total():
    assert not C._TOTAL_INCLUDING.search("at least 20 IT staff of which 5 OEM-certified engineers")


@pytest.mark.parametrize("crit", [
    {"category": "legal_entity", "title": "Authorisation", "requirement": "The bidder shall submit a Power of Attorney "
     "in favour of the authorised signatory, executed on non-judicial stamp paper of appropriate value and notarised, "
     "authorising the signatory to sign and submit the bid and all documents and to attend meetings on behalf of the "
     "bidder for this tender"},
    {"category": "other", "title": "Board Resolution", "requirement": "Board resolution authorising the signatory"},
    {"category": "legal_entity", "title": "Authorised signatory", "requirement": "Copy of board resolution / power of "
     "attorney in favour of the person signing the bid"},
])
def test_poa_rows_in_other_wordings(crit):
    assert C.classify(crit)[0] == ["authorisation_document"]


# ---------------------------------------------------------------- every certificate in force; every named proof

from backend.app.qualify import patterns as P  # noqa: E402

CMMI_LATER = ("Certificate of Compliance\nCMMI Maturity Level 5\nCertificate Number: UQ - 2026091734\n"
              "Date of Certification\n17th September 2026\nCertificate Expiry 16th September 2029")
CMMI_EARLY = ("Certificate of Compliance\nCMMI Maturity Level 5\nCertificate Number: UK-2023060990\n"
              "Date of initial registration 09th June 2023\nDate of this Certificate 22nd November 2024\n"
              "Certificate Expiry (subject to the company maintaining its 08th June 2026")


def test_cmmi_dates_are_read():
    f = P.cmmi_facts(CMMI_LATER)
    assert f["issued"] == date(2026, 9, 17)
    g = P.cmmi_facts(CMMI_EARLY)
    assert g["initial"] == date(2023, 6, 9) and g["valid_until"] == date(2026, 6, 8)


def _cmmi_ctx(tmp_path, pages, bid):
    import json
    import httpx
    from backend.app.qualify.context import Ctx
    from backend.app.qualify.llm import QualifyLLM
    from backend.app.qualify.pms_client import ReadOnlyPMS
    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "cli.json"
    cfg.write_text(json.dumps({"url": "http://127.0.0.1:9/api", "token": "pms-test-token-not-real"}))
    docs = [{"id": k, "document_type": "CMMI Certificate", "file_name": f"{k}.pdf"} for k in pages]

    def handler(request):
        q = dict(request.url.params)
        if request.url.path.endswith("/company"):
            return httpx.Response(200, json={"company_documents": docs})
        return httpx.Response(200, json={"document": {"file_name": q.get("id"), "_id": q.get("id")},
                                         "pages": {"1": pages.get(q.get("id"), "")}})
    pms = ReadOnlyPMS(tmp_path / "c", config_path=cfg, transport=httpx.MockTransport(handler), min_interval=0)
    return Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), bid, {})


def test_a_cmmi_certificate_dated_after_the_bid_is_not_in_force(tmp_path):
    both = _cmmi_ctx(tmp_path / "a", {"later": CMMI_LATER, "early": CMMI_EARLY}, date(2025, 10, 9))
    p = C.check_cmmi(both, 3, EvidenceBag("A"))
    assert p["verdict"] == MEETS and "2026-06-08" in p["explanation"]  # the certificate in force on the bid date
    only = _cmmi_ctx(tmp_path / "b", {"later": CMMI_LATER}, date(2025, 10, 9))
    q = C.check_cmmi(only, 3, EvidenceBag("B"))
    # changed from Partially Meets: only a certificate first issued after the bid date is in PMS, so nothing shows one
    # in force on the bid date -> Unable to Verify (missing proof), with the later certificate still quoted
    assert q["verdict"] == UTV and "after the bid date" in q["explanation"] and q["evidence_ids"]
    assert not q["noncompliance_evidence_ids"] and q["gaps"]


def test_a_named_proof_kind_absent_from_pms_is_a_part(tmp_path):
    ctx = _cmmi_ctx(tmp_path, {"x": "nothing"}, date(2026, 1, 1))  # company docs: one CMMI certificate only
    got = C.missing_proof_parts(ctx, {"evidence_required": "Trade License copy to be submitted"}, ["local_presence"])
    assert got and "trade licence" in got[0]["part"]
    alt = C.missing_proof_parts(ctx, {"evidence_required": "Audited Financial Statements or CA certificate"},
                                ["turnover"])
    assert alt and "or" in alt[0]["part"]  # neither alternative is in PMS here
    other = C.missing_proof_parts(ctx, {"evidence_required": "Trade licence / shop establishment registration"},
                                  ["local_presence"])
    assert other == []  # one named alternative is a kind we do not map: no conclusion
    decl = C.missing_proof_parts(ctx, {"evidence_required": "Trade License"}, ["declaration"])
    assert decl == []


# ---------------------------------------------------------------- wordings from new tenders (classification only)

@pytest.mark.parametrize("req", [
    "The bidder must be a Government Organization / PSU / PSE or a Public / Private Limited Company or a partnership "
    "firm incorporated in India",
    "Bidder should be a Pvt./Public Ltd. company registered in India",
    "The bidder shall be a Public / Private Limited Company registered under the Companies Act",
])
def test_public_private_slash_lists(req):
    assert C.entity_allowed("Public Limited Company", C._allowed_entities(req))
    assert not C.unrecognised_entity_tokens(req)


def test_a_rule_sentence_in_an_entity_row_is_no_unknown_entity():
    req = ("registered under the Indian Companies Act. All subsidiary / holding / associate companies in India shall "
           "be treated as one entity.")
    assert C.unrecognised_entity_tokens(req) == []


@pytest.mark.parametrize("req,n", [("The bidder must have at least 100 on its payroll as on date of submission", 100),
                                   ("minimum 250 persons on rolls", 250),
                                   ("not less than 50 technical staff on the company's payroll", 50)])
def test_headcount_on_payroll(req, n):
    got = [int(m.group(1)) for m in C._HEADCOUNT.finditer(req)] or [int(m.group(1)) for m in C._ON_PAYROLL.finditer(req)]
    assert got[0] == n


@pytest.mark.parametrize("text,n", [("at least three years’ experience in the development of Academic ERP", 3),
                                    ("minimum 5 years' relevant experience in e-governance", 5),
                                    ("10 years of experience in CBS", 10)])
def test_years_of_experience_wordings(text, n):
    from backend.app.qualify.experience import required_years
    assert required_years(text) == n


def test_month_first_reference_dates():
    assert status_date("executed similar works in the last three years as on June 30, 2026") == date(2026, 6, 30)
    assert P.as_on_date("in existence for not less than five years as of June 30, 2026")[0] == date(2026, 6, 30)


def test_along_with_a_component_is_not_a_set_condition():
    assert set_condition("its own managed Cyber SOC along with a DR site located in a different seismic zone") is None
    assert set_condition("4 ERP projects along with one for a PSU") == "a PSU"


# ---------------------------------------------------------------- round 3 (batch 1): a stated fact with no check

@pytest.mark.parametrize("req", [
    "The service provider should have a physically verifiable registered office in India. The service provider "
    "should have valid Income Tax Returns for last 5 years.",
    "Bidder must have an office in Pune and must have filed ITRs for the last three assessment years.",
    "The firm should have a branch in the State and should have submitted income-tax returns for the preceding "
    "three years.",
    "Agency having its support centre in Kolkata and having filed Income Tax Returns for FY 2022-23 to 2024-25.",
])
def test_an_itr_condition_inside_another_row_is_a_part_of_its_own(req):
    assert "tax_registration" in C.routed_types({"requirement": req}, ["local_presence"])


def test_itr_named_only_in_a_document_list_is_not_routed():
    crit = {"requirement": "The bidder should have an office in Bhopal. Documents to be submitted: GST certificate, "
                           "income tax returns, PAN."}
    assert C.routed_types(crit, ["local_presence"]) == ["local_presence"]
    # financial rows keep their own proof routing
    assert "tax_registration" not in C.routed_types({"requirement": "should have filed ITRs with turnover of Rs 5 "
                                                                    "crore"}, ["turnover"])


@pytest.mark.parametrize("req", [
    "The Bidder should have its own managed Cyber SOC along with a DR site located in a different seismic zone "
    "within India.",
    "The bidder must operate its own Security Operations Centre located in India.",
    "The bidder should own a Tier III data centre located within India with a DR site in another city.",
    "The OEM should have a manufacturing unit located in India.",
])
def test_where_a_facility_is_located_is_not_an_office_check(req):
    assert not C.type_matches("local_presence", {"requirement": req})


def test_an_office_row_that_also_names_a_facility_stays_a_presence_check():
    assert C.type_matches("local_presence", {"requirement": "The bidder should have a registered office in India and "
                                                           "own or manage a SOC within India."})
    assert C.type_matches("local_presence", {"requirement": "The bidder should be located in Maharashtra."})


class _Docs:
    def __init__(self, project_types, company_types=()):
        self._p = [{"documents": [{"document_type": t} for t in project_types]}]
        self._c = [{"document_type": t} for t in company_types]

    def projects(self):
        return self._p

    def company_docs(self):
        return self._c


_HELD = _Docs(["Work Order", "Purchase Order", "Completion Certificate", "Client Testimonial", "Agreement"])


@pytest.mark.parametrize("text", [
    "Bidder should submit copy related to software development work (i) Work order (mandatory) & Any two documents "
    "out of the following: (ii) Payment receipts (iii) Proof of release of performance security after completion of "
    "the contract (iv) Proof of settlement/release of final payment against the contract (v) Certificate for "
    "successful completion of work/Performance report by the client.",
    "Work order along with any two of the following: TDS certificates, release of performance bank guarantee, "
    "completion certificate.",
    "Copy of PO and any 2 (two) proofs out of: invoices raised, PBG release letter, client satisfactory report.",
    "Any three documents from the following: work order; final payment certificate; completion certificate; "
    "release of security deposit.",
])
def test_any_n_proofs_needs_n_kinds_held_in_pms(text):
    got = C.any_n_proof_parts(_HELD, {"requirement": text})
    assert got and got[0]["verdict"] == "Partially Meets" and "proofs of execution" in got[0]["part"]


def test_any_n_proofs_are_counted_for_one_and_the_same_work():
    text = "Work order and any two of: payment receipts, completion certificate, release of performance security."
    docs = _Docs([])
    ask = lambda *projects, company=(): (setattr(docs, "_p", [{"title": f"P{n}", "documents": [{"document_type": t} for t in ts]} for n, ts in  # noqa: E731
                                                             enumerate(projects)]), setattr(docs, "_c", [{"document_type": t} for t in company]),
                                         C.any_n_proof_parts(docs, {"requirement": text}))[-1]
    assert ask(["Work Order", "Completion Certificate", "Payment Receipt"]) == []
    # spread over two works, or only somewhere in the company's papers
    assert ask(["Work Order", "Completion Certificate"], ["Work Order", "Payment Receipt"])[0]["verdict"] == "Partially Meets"
    assert ask(["Work Order", "Completion Certificate"], company=["Bank Guarantee", "Invoice"])[0]["verdict"] == "Partially Meets"
    # a guarantee in force is not its release; the order asked beside them must be there; none held at all
    assert ask(["Work Order", "Completion Certificate", "Bank Guarantee"])[0]["verdict"] == "Partially Meets"
    assert ask(["Work Order", "Completion Certificate", "Release of Bank Guarantee"]) == []
    assert ask(["Completion Certificate", "Payment Receipt"])[0]["verdict"] == ask(["Work Order"])[0]["verdict"] == UTV


def test_any_n_proofs_is_silent_when_pms_holds_enough_kinds_or_one_is_asked():
    text = ("Work order and any two of: payment receipts, completion certificate, release of performance security.")
    rich = _Docs(["Work Order", "Completion Certificate", "Payment Receipt"])
    assert C.any_n_proof_parts(rich, {"requirement": text}) == []
    one = "Any one of the following: completion certificate, payment receipt, performance report."
    assert C.any_n_proof_parts(_HELD, {"requirement": one}) == []
    # 'any two projects of' is a count of projects, not of proof documents
    assert C.any_n_proof_parts(_HELD, {"requirement": "Experience in any two of the following: CBS, ATM switch, "
                                                      "mobile banking."}) == []


# ---------------------------------------------------------------- round 3 (batch 1): '% of the estimated cost'

@pytest.mark.parametrize("text,lakh", [
    ("Average Annual Turnover should be at least 100% of the estimated cost of the tender", "24 lakh"),
    ("one similar work of value not less than 80 % of the estimated cost", "19.20 lakh"),
    ("Annual turnover of 30% (thirty percent) of the tender value in each of the last 3 years", "7.20 lakh"),
    ("three similar completed works each costing not less than 40% of the estimated cost of the work", "9.60 lakh"),
])
def test_a_share_of_the_estimate_is_put_in_rupees(text, lakh):
    got = C.P.with_estimate(text, C.P.estimate_inr("Rs. 24,00,000/-"))
    assert f"(= Rs {lakh})" in got


def test_no_estimate_or_no_percentage_leaves_the_text_alone():
    text = "Average annual turnover of at least 100% of the estimated cost"
    assert C.P.with_estimate(text, C.P.estimate_inr("Not disclosed")) == text
    plain = "Average annual turnover of Rs 5 crore; 20% of the workforce must be certified"
    assert C.P.with_estimate(plain, 2400000.0) == plain
    assert C.P.estimate_inr("INR 3.5 Crore") == 35000000.0 and C.P.estimate_inr("12") is None


@pytest.mark.parametrize("req", [
    "The bidder must be a Public / Private Limited Company incorporated in India and operating in India for at least "
    "5 years as on date of the RFP.",
    "Registered company under the Companies Act, in business for not less than three years.",
    "A firm registered in India for a minimum of 7 years as on the bid due date.",
    "An LLP or company registered in India and existing for more than 10 years.",
])
def test_years_with_a_qualifier_inside_an_entity_row_get_their_own_part(req):
    assert "years_in_business" in C.routed_types({"requirement": req}, ["legal_entity"])


def test_an_entity_row_with_no_years_gets_no_years_part():
    req = "The bidder should be a company registered in India under the Companies Act 2013 with a valid GST number."
    assert "years_in_business" not in C.routed_types({"requirement": req}, ["legal_entity"])


# ---------------------------------------------------------------- whose condition: a third party's is never decided
#                                                                   from the bidder's own documents

@pytest.mark.parametrize("crit, holder", [
    ({"title": "Cloud Offering & Turnover", "applies_to_bidder_type": ["csp"],
      "requirement": "Offering cloud IaaS/PaaS for more than 5 years with average annual cloud turnover of Rs 500 Cr"},
     "CSP"),
    ({"title": "Empanelment", "requirement": "The Cloud Service Provider (CSP) must be MeitY empanelled for GCC."},
     "Cloud Service Provider"),
    ({"title": "OEM: Turnover", "requirement": "Average annual turnover of Rs 100 crore in the last 3 years."}, "OEM"),
    ({"title": "Quality", "requirement": "The proposed OEM should have ISO 9001 and ISO 27001 certificates."}, "OEM"),
    ({"title": "Sub-contractor experience", "applies_to_bidder_type": ["sub_contractor"],
      "requirement": "At least 2 similar works of Rs 50 lakh."}, "sub contractor"),
])
def test_third_party_conditions_are_recognised(crit, holder):
    assert C.condition_holder(crit) == holder


@pytest.mark.parametrize("crit", [
    {"title": "OEM Status", "requirement": "The bidder must be an OEM (Original Equipment Manufacturer) for the CBS."},
    {"title": "OEM or Authorized Partner", "requirement": "The Bidder should be the OEM or authorized partner."},
    {"title": "Turnover", "applies_to_bidder_type": ["manufacturer"], "requirement": "Turnover of Rs 5 crore."},
    {"title": "Turnover", "applies_to_bidder_type": ["all"], "requirement": "Turnover of Rs 5 crore."},
    {"title": "OEM authorisation", "requirement": "MAF from the OEM to be submitted by the bidder."},
])
def test_bidder_conditions_are_not_third_party(crit):
    assert C.condition_holder(crit) is None


def test_third_party_parts_never_decide_from_own_documents():
    dnm = C.part("Turnover", "turnover", "Does Not Meet", "average Rs 121 crore < Rs 500 crore", ["E1"],
                 noncompliance=["E1"])
    meets = C.part("Certificate", "certification", MEETS, "ISO 9001 valid", ["E2"])
    auth = C.part("Authorisation", "oem_authorisation", MEETS, "MAF on file", ["E3"])
    got = C.third_party_parts({}, [dnm, meets, auth], "CSP")
    assert [p["verdict"] for p in got] == [UTV, UTV, MEETS]
    assert got[0]["noncompliance_evidence_ids"] == [] and "condition on the CSP" in got[0]["explanation"]
    oem = C.third_party_parts({}, [dict(meets), dict(dnm)], "OEM")
    assert [p["verdict"] for p in oem] == [MEETS, UTV] and oem[0]["needs_review"]


# ---------------------------------------------------------------- B: certificate in force on the bid date

def _iso(issued, initial=None, until=date(2028, 1, 1), fam="9001", ver="2015"):
    return {"family": fam, "version": ver, "valid_until": until, "issued": issued, "initial": initial,
            "certificate_number": "N1"}


@pytest.mark.parametrize("held", [
    [_iso(date(2026, 9, 1))],                                   # first issued after the bid date, no initial date
    [_iso(date(2026, 9, 1), initial=date(2026, 8, 20))],        # its cycle began after the bid date
    [_iso(date(2026, 9, 1), fam="27001", ver="2022")],          # another standard, same rule
    # (changed: the earlier one lapsed before the bid date + the later one = the complete sequence -> Does Not Meet,
    # see test_qualify_cert_gap.py)
])
def test_a_certificate_first_issued_after_the_bid_date_is_unable_to_verify(held):
    from backend.app.qualify.rules import certificate_verdict
    res = certificate_verdict(held[0]["family"], held[0]["version"], held, date(2026, 8, 3))
    assert res["verdict"] == UTV and "after the bid date" in res["explanation"] and res["noncompliance"] == []


@pytest.mark.parametrize("held", [
    [_iso(date(2026, 8, 3))],                                   # issued on the bid date itself
    [_iso(date(2026, 9, 1)), _iso(date(2025, 2, 1))],           # the edition in force on the bid date is also held
])
def test_a_certificate_in_force_on_the_bid_date_still_meets(held):
    from backend.app.qualify.rules import certificate_verdict
    assert certificate_verdict("9001", "2015", held, date(2026, 8, 3))["verdict"] == MEETS


def test_a_copy_issued_after_the_bid_proves_no_meets_even_of_a_running_cycle():  # rule 14
    from backend.app.qualify.rules import certificate_verdict
    res = certificate_verdict("9001", "2015", [_iso(date(2026, 9, 1), initial=date(2024, 5, 1))], date(2026, 8, 3))
    assert res["verdict"] == PARTIAL and "dated 2026-09-01, after the bid date" in res["explanation"]


def test_a_lapsed_cmmi_and_a_later_one_show_the_lapse_on_the_bid_date(tmp_path):
    # PMS holds the complete sequence (old expiry and new date both quoted, nothing in between): named, never a refusal (rule 14)
    ctx = _cmmi_ctx(tmp_path, {"later": CMMI_LATER, "early": CMMI_EARLY}, date(2026, 8, 3))
    p = C.check_cmmi(ctx, 3, EvidenceBag("A"))
    assert p["verdict"] == UTV and len(p["evidence_ids"]) >= 2 and p["needs_review"] and "may be missing from PMS" in p["explanation"]
    # only the later one: missing proof, as before
    ctx = _cmmi_ctx(tmp_path / "b", {"later": CMMI_LATER}, date(2026, 8, 3))
    p = C.check_cmmi(ctx, 3, EvidenceBag("A"))
    assert p["verdict"] == UTV and not p["noncompliance_evidence_ids"]


# ---------------------------------------------------------------- B: applicability is not certificate scope

@pytest.mark.parametrize("text", [
    "The Bidder shall possess CMMI Development Level 3 or above (or equivalent) if software development is included "
    "in the scope.",
    "The bidder should have CMMI Level 3 certification, in case application development forms part of the scope of "
    "work.",
    "CMMI ML3 or higher (where software development is part of the scope of work) shall be submitted.",
    "Bidder must hold ISO 27001 certificate if hosting is within the scope of this contract.",
    "The bidder must have a valid CMMI Level 5 certificate wherever the scope of work includes custom software "
    "development.",
    "The bidder must possess CMMI level 3 when development is covered under the scope.",
])
def test_an_applicability_clause_is_not_a_certificate_scope(text):
    from backend.app.qualify import scope as S
    assert S.applicability_clauses(text) and S.unrecognised_scope(text) is None and S.required_scopes(text) == []


def test_a_real_scope_is_still_read_or_flagged_next_to_an_applicability_clause():
    from backend.app.qualify import scope as S
    got = S.required_scopes("ISO 27001 certificate for data centre services if hosting is included in the scope.")
    assert [(r["scope"], r["quote"]) for r in got] == [("data centre services", "for data centre services")]
    assert S.required_scopes("CMMI Level 3 certificate whose scope shall include software development.")[0]["scope"] \
        == "software development"
    assert S.applicability_clauses("ISO 27001 certificate with scope covering data centre operations.") == []
    # a scope asked in wording the reader cannot parse stays 'unclear', never a silent pass
    assert S.unrecognised_scope("ISO 9001 certificate, the scope of which shall include software development.")


def test_cmmi_with_an_applicability_clause_meets_with_a_note(tmp_path):
    ctx = _cmmi_ctx(tmp_path, {"later": CMMI_LATER}, date(2026, 11, 3))
    crit = {"id": "A", "requirement": "The Bidder shall possess CMMI Level 3 or above if software development is "
            "included in the scope."}
    parts = C.check_certification(ctx, crit, EvidenceBag("A"))
    assert [p["verdict"] for p in parts] == [MEETS] and not parts[0].get("needs_review")
    assert any("applies only" in n for n in parts[0]["notes"])


# ---------------------------------------------------------------- B: registry listings are visible unchecked parts

@pytest.mark.parametrize("crit", [
    {"requirement": "Bidder should be compliant with CMMI Level 3.",
     "evidence_required": "CMMI Level 3 Certificate (verified from CMMI Institute)"},
    {"requirement": "The Bidder shall possess CMMI Level 3 or above.", "evidence_required": "A valid CMMI Level 3 "
     "status officially verified through the CMMI Published Appraisal Results System (PARS) database."},
    {"requirement": "The bidder must be CMMI ML3 appraised and the appraisal must be listed on PARS."},
    {"requirement": "CMMI Level 5 certification; the appraisal should appear on the CMMI Institute website."},
    {"requirement": "Valid CMMI level 3 certificate.",
     "evidence_required": "Copy of certificate and printout from CMMI Institute's portal"},
    {"requirement": "ISO 27001 certificate verifiable on IAF CertSearch."},
])
def test_a_registry_listing_is_a_visible_unchecked_part(crit):
    got = C.unchecked_parts(crit, ["certification"])
    assert len(got) == 1 and got[0]["verdict"] == UTV and got[0]["needs_review"] and got[0]["unchecked_condition"]


@pytest.mark.parametrize("crit", [
    {"requirement": "The bidder must have a valid CMMI Level 3 certificate. Copy of the certificate to be uploaded."},
    {"requirement": "CMMI Level 3 certificate issued by a CMMI Institute certified lead appraiser.",
     "evidence_required": "Copy of CMMI certificate"},
    {"requirement": "ISO 9001:2015 certificate.",
     "evidence_required": "The certificate shall be uploaded on the e-procurement portal."},
])
def test_a_plain_certificate_row_has_no_registry_part(crit):
    assert C.unchecked_parts(crit, ["certification"]) == []
    other = C.unchecked_parts({**crit, "requirement": crit["requirement"] + " Listed on PARS."}, ["turnover"])
    assert not [p for p in other if not p["part"].startswith("Condition not checked: ")]  # a certificate the row's check does not read is said, no registry part


def test_must_not_hide_the_only_sentence_when_no_check_reads_it():
    got = C.uncovered_condition_parts({"requirement": "The bidder must have a valid CMMI Level 3 certificate."}, ["turnover"])
    assert len(got) == 1 and got[0]["unchecked_condition"]


# ---------------------------------------------------------------- registered office demanded in a named place

@pytest.mark.parametrize("req, places", [
    ("Vendor must have a Registered Office in Mumbai / Navi Mumbai / Thane.", ["Mumbai", "Navi Mumbai", "Thane"]),
    ("The bidder's registered office should be located in Bengaluru.", ["Bengaluru"]),
    ("Registered office must be situated in the State of Kerala.", ["Kerala"]),
    ("The firm shall have its registered office within Pune or Pimpri-Chinchwad municipal limits.",
     ["Pune", "Pimpri-Chinchwad"]),
    ("Bidder should have registered office in India and should be managing CSOC setup within India", ["India"]),
])
def test_registered_office_places_are_read(req, places):
    m = C._REG_OFFICE_PLACES.search(req)
    assert m and not C._REG_OFFICE_OR.search(req) and ([p.name for p in C.places.asked(req).places] or ["India"]) == places


@pytest.mark.parametrize("req", [
    "The bidder should have a registered office or branch office in Mumbai.",
    "Branch office / registered office in Hyderabad.",
    "The bidder should have an office in Mumbai.",  # any office: a registered office elsewhere proves nothing
])
def test_other_offices_are_not_the_registered_office_rule(req):
    m = C._REG_OFFICE_PLACES.search(req)
    assert not m or C._REG_OFFICE_OR.search(req)


def test_registered_address_needs_a_place_in_the_quote():
    text = ("having its registered address at 3, Central Excise Colony,\nBehind Eye Bank, Ring Road, Nagpur - 440015,"
            " Maharashtra")
    m = C._REG_ADDRESS.search(text)
    assert m and "440015" in m.group(0)
    assert C._REG_ADDRESS.search("registered office at Plot 3, Ring Road") is None  # no PIN: no conclusion


# ---------------------------------------------------------------- product ownership: the registered work, not boilerplate

@pytest.mark.parametrize("item", ["the proposed E-Office solution", "Office automation suite", "proposed work-flow system",
                                  "a registered computer programme"])
def test_registration_boilerplate_never_names_the_product(item):
    reg = C._key_words("Copyright Office, Government of India. Registrar of Copyrights. Title of the work: IBS - "
                       "Integrated Business Suite") - C._REGISTRATION_BOILERPLATE
    words = C._key_words(item) - C._REGISTRATION_BOILERPLATE
    assert not (words and len(words & reg) >= min(2, len(words)))


def test_a_named_product_still_matches_its_registration():
    reg = C._key_words("Title of the work: E-BANKER Core Banking Solution") - C._REGISTRATION_BOILERPLATE
    words = C._key_words("the proposed Core Banking Solution") - C._REGISTRATION_BOILERPLATE
    assert len(words & reg) >= min(2, len(words))


class _RegCtx:
    def __init__(self, text):
        self.text = text

    def company_docs_of(self, *types):
        return [{"id": "ca", "document_type": "CA Certificate", "file_name": "ca.pdf"}]

    def doc(self, doc_id, pages=None, max_chars=12000):
        return {"_id": "ca", "file_name": "ca.pdf", "document_type": "CA Certificate"}, {1: self.text}


_ADDR = ("certify that the company, having registered address at 3, Central Excise Colony,\nBehind Eye Bank, Ring Road, "
         "Nagpur – 440015,\nMaharashtra, India.\nOn the basis of")


@pytest.mark.parametrize("req, verdict", [
    ("The service provider should have a physically verifiable registered office in India.", MEETS),
    ("The bidder must have its registered office in Maharashtra.", MEETS),
    ("Registered office should be located in Nagpur.", MEETS),
    ("Vendor must have a Registered Office in Mumbai / Navi Mumbai / Thane.", "Does Not Meet"),
    ("The bidder's registered office must be in the State of Karnataka.", "Does Not Meet"),
])
def test_registered_office_place_against_the_quoted_address(req, verdict):
    p = C.check_registered_office_place(_RegCtx(_ADDR), {"requirement": req}, EvidenceBag("R"))
    assert p and p["verdict"] == verdict
    if verdict != MEETS:
        assert p["noncompliance_evidence_ids"] and p["needs_review"]


# ---------------------------------------------------------------- routing: entity registration, company age

@pytest.mark.parametrize("cat, req, want", [
    ("registration_class", "The interested Agency should be registered as a Firm/Company under the Govt. Registration "
     "Act or Gumasta.", ["legal_entity"]),
    ("tax_registration", "Bidder should be a firm registered under the Shops and Establishments Act or a company "
     "incorporated under the Companies Act.", ["legal_entity"]),
    ("legal_entity", "The bidder should have minimum of 2 years of establishment.", ["legal_entity", "years_in_business"]),
    ("legal_entity", "The bidder must be a company registered under the Indian Companies Act, 1956. Having 15 years "
     "experience.", ["legal_entity", "years_in_business"]),
    ("legal_entity", "Registered company in existence for 5 years.", ["legal_entity", "years_in_business"]),
])
def test_entity_registration_and_company_age_routing(cat, req, want):
    crit = {"requirement": req, "category": cat, "title": ""}
    assert C.routed_types(crit, C.classify(crit)[0]) == want


@pytest.mark.parametrize("cat, req, want", [
    ("tax_registration", "Valid GST registration and PAN.", ["tax_registration"]),
    ("legal_entity", "Registered company with 10 years experience in software development.",
     ["legal_entity", "similar_experience"]),
])
def test_routing_that_must_not_change(cat, req, want):
    crit = {"requirement": req, "category": cat, "title": ""}
    assert C.routed_types(crit, C.classify(crit)[0]) == want


@pytest.mark.parametrize("text, part", [
    ("Self-attested PAN, GST, Bank Account document (cancelled cheque or bank letter), Company Profile", True),
    ("PAN card, GST certificate and a cancelled cheque", True),
    ("GST Registration Certificate, PAN, and Bank account details", False),  # details are filled in, not proof
])
def test_bank_proof_document_vs_details(text, part):
    assert bool(C._BANK_PROOF.search(text)) is part


@pytest.mark.parametrize("req, routed", [
    ("We hereby undertake that the proposed DC and DRC comply with the following ISO certifications and documentary "
     "evidence for said compliance are enclosed herewith. 1. ISO 27001:2022 2. ISO/IEC 20000: 2018", True),
    ("Undertaking that the bidder holds ISO 9001; copies of the certificates attached.", True),
    ("Undertaking that the system will be ISO 27001 compliant after go-live.", False),  # no certificate enclosed
])
def test_an_undertaking_that_encloses_certificates_gets_them_checked(req, routed):
    assert ("certification" in C.routed_types({"requirement": req}, ["declaration"])) is routed


@pytest.mark.parametrize("req, utv", [
    ("We hereby undertake that the proposed Data Centre (DC) and Disaster Recovery Centre (DRC) comply with ISO "
     "27001:2022 and documentary evidence is enclosed.", True),
    ("The offered data centre shall hold a valid ISO 27001 certificate.", True),
    ("The proposed SOC must be ISO 27001 certified.", True),
    ("The bidder should hold a valid ISO 27001:2022 certificate.", False),
])
def test_certificate_asked_of_a_proposed_facility_is_not_the_bidders(req, utv):
    meets = C.part("ISO 27001:2022", "certification", MEETS, "27001:2022 valid", ["E1"])
    got = C.facility_certificate_parts({"requirement": req}, [meets])
    assert (got[0]["verdict"] == UTV) is utv


# ---------------------------------------------------------------- deleted by a corrigendum

@pytest.mark.parametrize("crit, changes", [
    ({"requirement": "Experience with Govt of Bihar in last 5 years. Completion certification from the client"},
     [{"before": "9. Experience with Govt. of Bihar in last 5 years.", "after": "Deleted.", "page": "p.6"}]),
    ({"requirement": "The bidder should have an office in Patna within 50 km of the project site."},
     [{"before": "The bidder should have an office in Patna within 50 km of the project site.",
       "after": "This clause stands deleted.", "page": "p.2"}]),
    ({"requirement": "Minimum 3 projects in Assam in the last 3 years.", "status": "deleted"}, []),
])
def test_a_row_deleted_by_corrigendum_is_recognised(crit, changes):
    assert C.deleted_by_corrigendum(crit, changes)


@pytest.mark.parametrize("crit, changes", [
    ({"requirement": "Experience with Govt of Bihar in last 5 years."},
     [{"before": "Integration with SIPB Portal Govt. of Bihar, eproc 2.0, Call Centre CRM",
       "after": "BIADA will help to access to the required APIs.", "page": "p.10"}]),  # an amendment, not a deletion
    ({"requirement": "Average annual turnover of Rs 10 crore in the last 3 years."},
     [{"before": "Experience with Govt. of Bihar in last 5 years.", "after": "Deleted.", "page": "p.6"}]),
])
def test_other_rows_and_amendments_are_not_deleted(crit, changes):
    assert C.deleted_by_corrigendum(crit, changes) is None


# ---------------------------------------------------------------- the latest amended submission date is the bid date

@pytest.mark.parametrize("changes, want", [
    ([{"clause_ref": "NIB End date of Bid submission", "after": "21.08.2026 at 03:00 PM"},
      {"clause_ref": "NIB End date of Bid submission", "after": "31.08.2026 at 03:00 PM"},
      {"clause_ref": "NIB Date/Time/Place of Technical Bid Opening", "after": "05.09.2026 at 03:30 PM"}], date(2026, 8, 31)),
    ([{"clause_ref": "Last date of submission of bids", "after": "15/09/2026 17:00"}], date(2026, 9, 15)),
])
def test_a_corrigendum_extension_moves_the_bid_date(changes, want):
    assert C.P.amended_bid_date(date(2026, 8, 21), changes) == want


@pytest.mark.parametrize("changes", [
    [{"clause_ref": "Pre-bid meeting date", "after": "30.09.2026"}],
    [{"clause_ref": "Date of technical bid opening", "after": "30.09.2026"}],
    [{"clause_ref": "Last date of submission", "after": "10.08.2026"}],  # never earlier than tender_meta
])
def test_other_dates_never_move_the_bid_date(changes):
    assert C.P.amended_bid_date(date(2026, 8, 21), changes) == date(2026, 8, 21)


@pytest.mark.parametrize("req", [
    "Average annual turnover of at least Rs. 40 Crore from IT/ITeS/Application Development and Implementation Work in "
    "the last three (3) Financial years (FY 2021-22, FY 2022-23 and FY 2023-24).",
    "Average Annual Turnover of the bidder from IT/ ITeS projects in application software development in India",
    "Minimum annual turnover of Rs 5 crore from software development services during the last 3 years.",
    "The bidder should have an average turnover of INR 10 Cr from e-Governance projects over the last three years.",
])
def test_a_turnover_segment_is_read_wherever_it_stands(req):
    seg = C.turnover_segment(req)
    assert seg and C._SOFTWARE_SEGMENT.search(seg)


@pytest.mark.parametrize("req", [
    "Average annual turnover of Rs 40 crore in the last three financial years.",
    "Annual turnover of at least Rs 10 crore from FY 2021-22 to FY 2023-24.",
])
def test_a_plain_turnover_has_no_segment(req):
    assert C.turnover_segment(req) is None
