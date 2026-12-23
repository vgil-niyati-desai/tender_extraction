"""Evidence matching: the PQ fixes of the profile test (one positive and one negative case per fix).

PMS is an httpx.MockTransport over real fixture pages (fixtures/qualify) or small synthetic pages; LLMThing is off
or a fake. No network.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import httpx

from backend.app.qualify import checks as C
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.pms_client import ReadOnlyPMS, pages_of
from backend.app.qualify.policy import DNM, MEETS, PARTIAL, UTV
from backend.app.qualify.rules import certificate_verdict

FIX = Path(__file__).parent / "fixtures" / "qualify"
BID = date(2026, 12, 2)


def _fixture(name: str) -> dict[int, str]:
    return pages_of(json.loads((FIX / name).read_text(encoding="utf-8")))


def _pms(tmp_path: Path, docs: list[dict], pages: dict[str, dict[int, str]], staff_stats=(("VGIL", 484),)):
    """A fake read-only PMS: ``docs`` are the company documents, ``pages`` maps doc id -> {page: text}."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "cli.json"
    cfg.write_text(json.dumps({"url": "http://127.0.0.1:9/api", "token": "pms-test-token-not-real"}))

    def handler(request):
        path, q = request.url.path, dict(request.url.params)
        if path.endswith("/company"):
            return httpx.Response(200, json={"company_documents": docs})
        if path.endswith("/doc"):
            d = next((x for x in docs if x["id"] == q.get("id")), {"id": q.get("id")})
            pg = pages.get(q.get("id"), {})
            return httpx.Response(200, json={"document": {**d, "_id": d["id"]}, "pages_available": sorted(pg),
                                             "pages": {str(k): v for k, v in pg.items()}})
        if path.endswith("/staff_stats"):
            return httpx.Response(200, json={"by_company": [list(x) for x in staff_stats]})
        if path.endswith("/staff"):
            return httpx.Response(200, json={"count": 0, "staff": []})
        return httpx.Response(200, json={"results": [], "projects": []})

    return ReadOnlyPMS(tmp_path / "cache", config_path=cfg, transport=httpx.MockTransport(handler), min_interval=0)


def _ctx(tmp_path, docs, pages, bid=BID, **kw):
    return Ctx(_pms(tmp_path, docs, pages, **kw), QualifyLLM(enabled=False, unguarded="test of the rules alone"), bid, {})


IDENTITY_DOCS = [{"id": "gst", "document_type": "GST Registration Certificate", "file_name": "GST.pdf"},
                 {"id": "inc", "document_type": "Incorporation Certificate", "file_name": "Incorporation.pdf"}]
IDENTITY_PAGES = {"gst": _fixture("gst_reg06.json"), "inc": _fixture("incorporation.json")}


# ---------------------------------------------------------------- step 1 (R2): misread rules

def test_entity_list_with_slashes_allows_a_company_and_a_narrow_list_still_refutes(tmp_path):
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    wide = {"id": "A", "requirement": "The bidder must be a registered Indian legal entity (Company/LLP/Partnership/"
            "Co-operative Society) with at least 3 years of existence as on 31.03.2025."}
    assert "Company" in C._allowed_entities(wide["requirement"])
    assert C.check_legal_entity(ctx, wide, EvidenceBag("A"))["verdict"] == MEETS
    narrow = {"id": "B", "requirement": "The bidder must be a Partnership Firm or LLP registered in India."}
    assert C.check_legal_entity(ctx, narrow, EvidenceBag("B"))["verdict"] == DNM
    # an entity kind the parser does not know: the list cannot refute, so never Does Not Meet
    unknown = {"id": "C", "requirement": "The bidder must be a Body Corporate or Partnership Firm."}
    p = C.check_legal_entity(ctx, unknown, EvidenceBag("C"))
    assert p["verdict"] == UTV and "Body Corporate" in p["explanation"] and p["needs_review"]


def test_generic_iso_or_cmmi_is_any_valid_certificate_and_none_held_is_unable_to_verify(tmp_path):
    docs = [{"id": "iso", "document_type": "ISO Certificate", "category": "Certifications", "file_name": "ISO 9001.jpg",
             "certificate_number": "IN58347A"}]
    ctx = _ctx(tmp_path, docs, {"iso": _fixture("iso9001_jpg.json")})
    ctx.bid_date = date(2026, 5, 1)  # before this edition's audit date
    crit = {"id": "A", "requirement": "Either The Main Bidder or the Consortium Partner must have a valid ISO/CMMI "
            "certification", "certifications": [{"type": "ISO/CMMI", "standard": "ISO/CMMI"}]}
    p = C.check_certification(ctx, crit, EvidenceBag("A"))[0]
    assert p["verdict"] == MEETS and "9001" in p["explanation"]
    empty = _ctx(tmp_path / "e", [], {})
    q = C.check_certification(empty, crit, EvidenceBag("B"))[0]
    assert q["verdict"] == UTV and "could not be read" not in q["explanation"]


def test_certificate_noun_phrases_are_searched_and_auditor_names_are_not_certificates():
    tier = {"requirement": "The bidder must host CBS services from a certified Tier IV Data Centre and DR at Tier III "
            "or Higher site", "certifications": []}
    assert any(n.startswith("Tier IV") for n in C._named_certificates(tier))
    uptime = {"requirement": "shall possess a valid TIA-942 Tier III Certification or Uptime Institute Tier III "
              "Certification"}
    names = C._named_certificates(uptime)
    assert "Uptime Institute Tier III" in names and "Institute Tier III" not in names
    vapt = {"requirement": "The proposed software should have undergone VAPT conducted by a CERT-In empanelled agency. "
            "Copy of the VAPT Certificate."}
    assert not any(n.lower().startswith("cert") for n in C._named_certificates(vapt))
    assert "VAPT" in C._named_certificates(vapt)
    plain = {"requirement": "The bidder shall hold a valid STQC certificate"}
    assert C._named_certificates(plain) == ["STQC"]


def test_copyright_does_not_expire_but_other_certificates_without_a_date_stay_partial(tmp_path):
    docs = [{"id": "cr", "document_type": "Copyright Registration", "file_name": "Copyright registration E-BANKER.pdf"},
            {"id": "x", "document_type": "Other", "file_name": "Tier IV certificate.pdf"}]
    pages = {"cr": {1: "Register of Copyrights\nRegistration Number SW-1/2014\nTitle: E-BANKER Core Banking Solution\n"
                       "Name of applicant: Virtual Galaxy Info Tech Pvt. Ltd.\nCopyright Certificate"},
             "x": {1: "Tier IV certificate issued to the data centre operator"}}
    ctx = _ctx(tmp_path, docs, pages)
    ctx.identity["legal_name"] = "VIRTUAL GALAXY INFOTECH LIMITED"
    p = C.check_named_certificate(ctx, {"id": "A"}, "Copyright", [], EvidenceBag("A"))
    assert p["verdict"] == MEETS and any("earlier form of the company's name" in n for n in p["notes"])
    q = C.check_named_certificate(ctx, {"id": "B"}, "Tier IV", [], EvidenceBag("B"))
    assert q["verdict"] == PARTIAL and "validity on the bid date is not shown" in q["explanation"]


def test_profit_in_at_least_n_of_m_years_and_every_year_when_not_said():
    some = lambda t: (m := C.yearly.mode_of(t)).way == "some" and m.n  # noqa: E731
    assert some("Net Profit must be reported in at least 2 of last 3 financial years") == 2
    assert some("positive net worth in two years out of the last three") == 2
    assert not some("profit-making in all three years")
    assert not some("net profit in each of the last three financial years")


def test_place_in_india_and_preference_and_no_place_named(tmp_path):
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    india = {"id": "A", "requirement": "Bidder should have Application Development Centre in India and preferably Head "
             "/ Branch Office in Kolkata;. Trade License copy to be submitted"}
    p = C.check_local_presence(ctx, india, EvidenceBag("A"))
    assert p["verdict"] == PARTIAL and any("preference" in n for n in p["notes"])  # an address in India is no development centre
    assert "Application Development Centre" in p["explanation"]
    office = {"id": "A2", "requirement": "Bidder should have an office in India and preferably a branch in Kolkata."}
    assert C.check_local_presence(ctx, office, EvidenceBag("A2"))["verdict"] == MEETS
    state = {"id": "B", "requirement": "The bidder must have an operational support office in Kerala."}
    assert C.check_local_presence(ctx, state, EvidenceBag("B"))["verdict"] == UTV
    none = {"id": "C", "requirement": "The bidder must specify the nearest support centre, provide contact persons, and "
            "share SLA/escalation matrix for ongoing support."}
    r = C.check_local_presence(ctx, none, EvidenceBag("C"))
    assert r["verdict"] == UTV and r.get("formality") and "not in" not in r["explanation"]
    commit = {"id": "E", "requirement": "The bidder must maintain a presence in Kerala or commit to establishing a local "
              "support office within one month of Purchase Order issuance."}
    e = C.check_local_presence(ctx, commit, EvidenceBag("E"))
    assert e["verdict"] == UTV and "accepts an undertaking" in e["explanation"] and e.get("formality")
    plain = {"id": "D", "requirement": "The bidder should state its office address with contact details."}
    assert C.check_local_presence(ctx, plain, EvidenceBag("D")).get("formality")


def test_segment_turnover_needs_a_segment_certificate_unless_the_tender_names_the_moa(tmp_path):
    ctx = _ctx(tmp_path, [{"id": "moa", "document_type": "Memorandum of Association", "file_name": "MoA.pdf"}],
               {"moa": {1: "MEMORANDUM OF ASSOCIATION\n1. To carry on the business of software development and "
                           "IT services"}})
    p = C._turnover_segment(ctx, "Software Development/ implementation & related services", EvidenceBag("A"),
                            "turnover from Software Development. Audited Financial Statements or Statutory Auditors "
                            "Certificate stating Turn Over from Software Development")
    assert p["verdict"] == UTV and "no document in PMS separates" in p["explanation"]
    q = C._turnover_segment(ctx, "IT/ITeS services", EvidenceBag("B"),
                            "turnover from IT/ITeS services; copy of Memorandum of Association showing the object")
    assert q["verdict"] == MEETS


def test_headcount_including_roles_is_a_total_and_bracketed_numbers_are_read(tmp_path):
    docs = [{"id": "apr", "document_type": "PF Return (ECR)", "issue_date": "2026-05-06",
             "file_name": "EPF ECR return, wage month Apr 2026 (103 members).pdf"}]
    ctx = _ctx(tmp_path, docs, {})
    crit = {"id": "A", "requirement": "The bidder company should have a minimum of one hundred (100) employees, "
            "including technical, implementation, and support personnel, on its payroll at the time of bidding.",
            "personnel": [{"role": "technical, implementation and support personnel", "count": 100}]}
    p = C.check_personnel(ctx, crit, EvidenceBag("A"))[0]
    assert p["part"].startswith("At least 100 employees") and p["verdict"] == MEETS
    low = {"id": "B", "requirement": "minimum of five hundred (500) employees, including developers and testers"}
    q = C.check_personnel(ctx, low, EvidenceBag("B"))[0]
    assert q["verdict"] != MEETS and q["shortfall"]["required"] == 500


def test_a_certificate_edition_issued_after_the_bid_date_is_not_the_one_in_force():
    def held(issued, until, num="X"):
        return {"family": "9001", "version": "2015", "valid_until": until, "issued": issued, "certificate_number": num}
    bid = date(2026, 7, 22)
    both = [held(date(2025, 11, 1), date(2027, 10, 25)), held(date(2026, 10, 31), date(2027, 10, 25))]
    res = certificate_verdict("9001", "2015", both, bid)
    assert res["verdict"] == MEETS and res["chosen"]["issued"] == date(2025, 11, 1)
    only_later = certificate_verdict("9001", "2015", both[1:], bid)
    # changed from Partially Meets: a certificate first issued after the bid date, with no initial registration on or
    # before it, proves nothing about the bid date. Missing proof is Unable to Verify (not a partial match, and not
    # Does Not Meet, which needs quoted non-compliance).
    assert only_later["verdict"] == UTV and "after the bid date" in only_later["explanation"]
    assert only_later["chosen"] is not None and only_later["noncompliance"] == []


# ---------------------------------------------------------------- step 2 (R5): missing checks and routing

BALANCE_SHEET = ("VIRTUAL GALAXY INFOTECH LIMITED\nBalance Sheet as on 31st March 2025\n\n(Fig in ₹ in Lakhs)\n\n"
                 "| PARTICULARS | Note No. | 31st March 2025 | 31st March 2024 |\n"
                 "| 3 | **NON-CURRENT LIABILITIES** | | |\n| | Long-Term Borrowings | 2.03 | 3,222.97 | 3,415.25 |\n"
                 "| | Sub-total | | 3,375.68 | 4,176.71 |\n| 4 | **CURRENT LIABILITIES** | | |\n"
                 "| | Short-Term Borrowings | 2.06 | 749.58 | 448.71 |\n| | Trade Payable | 2.07 | 431.69 | 1,074.20 |\n"
                 "| | Other Current Liabilities | 2.08 | 358.75 | 865.10 |\n"
                 "| | Short-Term Provisions | 2.09 | 1,583.75 | 626.05 |\n| | Sub-total | | 3,123.77 | 3,014.06 |\n"
                 "| 1 | **NON-CURRENT ASSETS** | | |\n| | Other Non Current Assets | 2.14 | 338.67 | 261.21 |\n"
                 "| | Sub-total | | 338.67 | 261.21 |\n| 2 | **CURRENT ASSETS** | | |\n"
                 "| | Trade Receivables | 2.16 | 3,620.44 | 3,709.50 |\n"
                 "| | Other Current Assets | 2.19 | 308.81 | 274.44 |\n| | Sub-total | | 3,929.25 | 3,983.94 |\n")
LIQUID_REQ = ("The bidder should have Liquid Assets and/or evidence of access to or availability of credit facilities of "
              "not less than ₹1,92,85,200. For the purpose of arriving at Liquid Assets, Current Assets less Current "
              "Liabilities shall be considered.")


def test_classification_routes_new_check_types():
    cases = {
        "liquid_assets": {"category": "bid_capacity", "requirement": LIQUID_REQ},
        "product_ownership": {"category": "oem_authorization", "requirement": "The bidder must be the Original "
                              "Equipment Manufacturer (OEM) of a web-based Core Banking Software (CBS) solution."},
        "oem_authorisation": {"category": "oem_authorization", "requirement": "The bidder has to be the OEM authorized "
                              "implementation partner for at least 3 years till 2025-26 and ongoing."},
        "authorisation_document": {"category": "legal_entity", "title": "Power of Attorney/Board of resolution",
                                   "requirement": "The Main Bidder should submit Power of Attorney or Board resolution "
                                   "for authorized signatory."},
    }
    for want, crit in cases.items():
        assert C.classify(crit)[0][0] == want, want
    npci = {"category": "experience_similar_works", "requirement": "The CBS should be integrated with NPCI services "
            "either directly or via an authorized service provider in at least 5 Urban Co-operative Banks."}
    assert C.classify(npci)[0] == ["similar_experience"]  # an authorised service provider here is not an OEM letter
    assert C._named_certificates({"requirement": "The bidder must have valid Cyber Security Insurance covering "
                                                 "data breach risks"}) == ["Cyber Security Insurance"]
    assert C._product_items("The bidder must be an OEM for:. 5.15.1 CBS 5.15.2 Switching solution (ATM, POS, UPI) "
                            "5.15.3 FRM") == ["CBS", "Switching solution", "FRM"]
    assert "cbs" in C._key_words("E-BANKER Core Banking Solution")
    cond = {"category": "oem_authorization", "requirement": "Bidder should provide applicable ERP Product Vendor's "
            "Authorization Letter, if applicable. Bidder should be an Authorized representative of the ERP vendor."}
    assert C.classify(cond)[0] == ["letter_if_applicable"]  # a declaration unless the bidder owns such a product
    form = {"category": "registration_class", "requirement": "Details of Main Bidder: 1. Name of the company 2. Title of "
            "the Project 3. Official address 4. Phone No. and Fax No. 7. Web Site Address"}
    assert C.classify(form)[0] == ["declaration"]
    rights = {"category": "experience_similar_works", "requirement": "The buyer's representatives reserve the right to "
              "contact the clients for whom orders are uploaded. Projects of ERP upgrade shall not be considered."}
    assert C.classify(rights)[0] == ["declaration"]
    # a real experience requirement with the same counting rule is still an experience row
    real = {"category": "experience_similar_works", "requirement": "The bidder should have implemented at least 2 ERP "
            "projects in the last 10 years. Projects of ERP upgrade shall not be considered."}
    assert C.classify(real)[0] == ["similar_experience"]


def test_liquid_assets_from_balance_sheet_subtotals_and_unreadable_sheet(tmp_path):
    docs = [{"id": "fs", "document_type": "Financial Statement", "file_name": "Financial Statement 2024-2025.pdf"}]
    ctx = _ctx(tmp_path, docs, {"fs": {1: BALANCE_SHEET}}, bid=date(2025, 12, 1))
    p = C.check_liquid_assets(ctx, {"id": "A", "requirement": LIQUID_REQ}, EvidenceBag("A"))[0]
    assert p["verdict"] == MEETS and "805.48" in p["explanation"].replace(",", "")
    later = _ctx(tmp_path / "l", docs, {"fs": {1: BALANCE_SHEET}}, bid=date(2027, 1, 11))
    q = C.check_liquid_assets(later, {"id": "B", "requirement": LIQUID_REQ}, EvidenceBag("B"))[0]
    assert q["verdict"] == PARTIAL and "2025-26" in q["explanation"]  # an older year is not the year asked
    bad = _ctx(tmp_path / "b", docs, {"fs": {1: "Balance Sheet as on 31st March 2026\nCURRENT ASSETS garbled"}})
    r = C.check_liquid_assets(bad, {"id": "C", "requirement": LIQUID_REQ}, EvidenceBag("C"))[0]
    assert r["verdict"] == UTV


def test_product_ownership_needs_a_registration_for_each_product(tmp_path):
    docs = [{"id": "cr", "document_type": "Copyright Registration", "file_name": "Copyright registration E-BANKER.pdf"}]
    pages = {"cr": {1: "Register of Copyrights\nTitle of the work: E-BANKER Core Banking Solution\n"
                       "Name of applicant: Virtual Galaxy Infotech Limited"}}
    ctx = _ctx(tmp_path, docs, pages)
    ctx.identity["legal_name"] = "VIRTUAL GALAXY INFOTECH LIMITED"
    one = {"id": "A", "requirement": "The bidder must be the OEM of a web-based Core Banking Software (CBS) solution."}
    assert C.check_product_ownership(ctx, one, EvidenceBag("A"))[0]["verdict"] == MEETS
    many = {"id": "B", "requirement": "The bidder must be an OEM for: 5.15.1 Core Banking 5.15.2 Switching solution "
            "(ATM, POS) 5.15.3 Fraud Risk Management"}
    verdicts = [p["verdict"] for p in C.check_product_ownership(ctx, many, EvidenceBag("B"))]
    assert MEETS in verdicts and UTV in verdicts and DNM not in verdicts


def test_power_of_attorney_is_proved_only_by_that_document(tmp_path):
    crit = {"id": "A", "requirement": "The Main Bidder should submit Power of Attorney or Board resolution for "
            "authorized signatory."}
    none = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)  # GST / incorporation only
    assert C.check_authorisation_document(none, crit, EvidenceBag("A"))[0]["verdict"] == UTV
    docs = IDENTITY_DOCS + [{"id": "br", "document_type": "Board Resolution", "file_name": "Board resolution.pdf"}]
    pages = {**IDENTITY_PAGES, "br": {1: "CERTIFIED TRUE COPY\nRESOLVED THAT Mr. A, Director, be and is hereby "
                                         "authorised to sign tender documents"}}
    has = _ctx(tmp_path / "h", docs, pages)
    p = C.check_authorisation_document(has, crit, EvidenceBag("B"))[0]
    assert p["verdict"] == MEETS and p["evidence_ids"]


def test_financial_rows_check_the_proof_documents_they_name_unless_a_certificate_is_an_alternative():
    named = {"requirement": "Minimum of Rs.5 Crores in any one of the last three years: FY2025-26, FY2024-25, "
             "FY2023-24. IT R and P&L statement from the statutory auditor", "category": "turnover"}
    assert "financial_documents" in C.routed_types(named, ["turnover"])
    alt = {"requirement": "average turnover of Rs 2 Crores. Copies of audited Financial Statements of last three "
           "financial years or Statutory Auditors Certificate stating Turn Over", "category": "turnover"}
    assert "financial_documents" not in C.routed_types(alt, ["turnover"])


def test_a_template_is_never_cited_under_a_meets_but_other_documents_keep_it():
    from backend.app.qualify.policy import enforce_part

    ev = [{"id": "E1", "quote_verified": True, "extracted_by": "llm", "file_name": "letter.pdf",
           "template": {"level": "template"}},
          {"id": "E2", "quote_verified": True, "extracted_by": "llm", "file_name": "completion.pdf"}]
    p = enforce_part({"part": "x", "check_type": "similar_experience", "verdict": MEETS, "explanation": "ok",
                      "evidence_ids": ["E1", "E2"]}, ev)
    assert p["verdict"] == MEETS and p["evidence_ids"] == ["E2"]
    only = enforce_part({"part": "y", "check_type": "similar_experience", "verdict": MEETS, "explanation": "ok",
                         "evidence_ids": ["E1"]}, ev)
    assert only["verdict"] == PARTIAL  # resting only on a template stays capped


# ---------------------------------------------------------------- step 3 (R1): experience judging

from backend.app.qualify.alternatives import split_alternatives  # noqa: E402
from backend.app.qualify.experience import assess, parse_attributes  # noqa: E402

EXP_BID = date(2026, 3, 11)


def _bag(*projects):
    """projects: (pid, doc_type, quote). One LLM-extracted quote per project."""
    bag, ids = EvidenceBag("PQ-X"), {}
    for pid, doc_type, quote in projects:
        meta = {"_id": f"d-{pid}", "file_name": f"{pid}.pdf", "document_type": doc_type}
        ids[pid] = bag.add_quote(meta, {1: quote + "\nanything else"}, quote, page=1, extracted_by="llm",
                                 fact=quote, supports="work", values={"project_id": pid})
    return bag, ids


def _read(projects, attrs):
    return {"attributes": attrs, "summary": "s",
            "projects": [{"project": name, "evidence_ids": [eid], "work_type": "same", "shows": shows,
                          "options_shown": {}, "reason": "r", "client_type": "cooperative"}
                         for name, eid, shows in projects]}


def test_proof_lists_are_not_attributes_and_per_project_scale_is_not_core():
    got = parse_attributes([
        {"n": 1, "text": "ASP model live at Urban Co-operative Banks; Client list with Purchase Orders or Go-Live "
         "Certificates", "core": True},
        {"n": 2, "text": "Bank has 20 or more branches", "core": True}])
    assert got[0]["text"] == "ASP model live at Urban Co-operative Banks" and got[0]["core"]
    assert got[1]["core"] is False


def test_or_more_and_proof_lists_are_not_alternatives():
    t = ("The bidder should have successfully implemented CBS in ASP model for at least 3 Urban Co-operative Banks, "
         "each having 20 or more branches. Work Orders / Client Certificates")
    assert split_alternatives(t) is None
    t2 = ("cloud-based CBS installations for a minimum of fifty (50) Co-operative Banks/Societies in Kerala. Client "
          "references, Work Orders, or a self-declaration along with a client list confirming cloud installations.")
    assert split_alternatives(t2) is None
    keep = split_alternatives("websites for educational institutes, colleges, or companies")
    assert keep and keep["options"] == ["educational institutes", "colleges", "companies"]


def test_a_project_missing_only_the_scale_is_close_and_the_count_is_enforced_in_code():
    text = ("implemented CBS in ASP model for at least 3 Urban Co-operative Banks, each having 20 or more branches. "
            "Work Orders / Client Certificates")
    bag, ids = _bag(("a", "Work Order", "Work order for E-Banker Core Banking Software on ASP Model for the bank"),
                    ("b", "Work Order", "Agreement for Core Banking Solution on ASP basis for the Urban Co-op Bank"))
    attrs = [{"n": 1, "text": "Implementation of CBS in ASP model", "core": True},
             {"n": 2, "text": "Client is an Urban Co-operative Bank", "core": True},
             {"n": 3, "text": "Bank has 20 or more branches", "core": True},
             {"n": 4, "text": "at least 3 Urban Co-operative Banks", "core": True}]
    r = assess(text, _read([("A bank", ids["a"], [1, 2]), ("B bank", ids["b"], [1, 2])], attrs), bag, window=None,
               bid_date=EXP_BID, years_n=None, proof="Work Orders / Client Certificates", alts=None)
    assert r["verdict"] == PARTIAL and "20 or more branches" in r["explanation"]
    # every condition shown but only 2 of the 3 banks: still Partially Meets, by the count in code
    for e in bag.items:
        e["document_type"] = "Completion Certificate"
    r2 = assess(text, _read([("Alpha Urban Bank", ids["a"], [1, 2, 3]), ("Bravo Merchants Bank", ids["b"], [1, 2, 3])], attrs), bag,
                window=None, bid_date=EXP_BID, years_n=None, proof="Work Orders / Client Certificates", alts=None)
    assert r2["verdict"] == PARTIAL and r2["project_count"]["shortfall"] == "2 of 3 shown"
    for e in bag.items:
        e["document_type"] = "Work Order"
    # a project that shows no core work does not become close
    r3 = assess(text, _read([("A bank", ids["a"], [2])], attrs), bag, window=None, bid_date=EXP_BID, years_n=None,
                proof="Work Orders / Client Certificates", alts=None)
    assert r3["verdict"] == UTV


def test_a_letter_saying_go_live_is_still_to_come_is_not_completed_work():
    bag, ids = _bag(("p", "Client Testimonial", "Once the Data Centre upgradation is completed by Bank, VGIPL will "
                                                "perform Go Live of the CBS software along with all the allied modules"),
                    ("q", "Completion Certificate", "has successfully implemented the Core Banking Software across all "
                                                    "branches of the bank"))
    attrs = [{"n": 1, "text": "Core banking software implementation for co-operative banks", "core": True}]
    pend = assess("CBS for co-operative banks", _read([("P bank", ids["p"], [1])], attrs), bag, window=None,
                  bid_date=EXP_BID, years_n=None, proof="Go-live certificates", alts=None)
    assert pend["verdict"] == PARTIAL and any("still pending" in c for c in pend["assessments"][0]["caveats"])
    done = assess("CBS for co-operative banks", _read([("Q bank", ids["q"], [1])], attrs), bag, window=None,
                  bid_date=EXP_BID, years_n=None, proof="Go-live certificates", alts=None)
    assert done["verdict"] == MEETS


def test_unable_to_verify_names_the_closest_project_and_never_denies_work_that_was_shown():
    text = "CBS live in at least two Urban Co-operative Banks classified as RBI Level 3"
    bag, ids = _bag(("a", "Completion Certificate", "implemented Core Banking Software for the Urban Co-op Bank"))
    attrs = [{"n": 1, "text": "CBS implementation and running live", "core": True},
             {"n": 2, "text": "RBI Level 3 classification", "core": True}]
    r = assess(text, _read([("A bank", ids["a"], [1])], attrs), bag, window=None, bid_date=EXP_BID, years_n=None,
               proof=None, alts=None)
    assert r["verdict"] == UTV
    assert r["explanation"].startswith("No project counts. Closest: A bank shows CBS implementation and running live")
    assert "RBI Level 3 classification" in r["explanation"] and "No past work in PMS shows CBS" not in r["explanation"]
    none = assess(text, {"attributes": attrs, "projects": [], "summary": ""}, bag, window=None, bid_date=EXP_BID,
                  years_n=None, proof=None, alts=None)
    assert none["explanation"].startswith("No past work in PMS shows")


# ---------------------------------------------------------------- step 4 (R4): retrieval for counted rows

def test_counted_rows_read_more_candidates_and_others_keep_the_usual_bound():
    from backend.app.qualify.experience import DET_CANDIDATES, MAX_COUNT_CANDIDATES, count_bound

    assert count_bound("Go-live certificates from at least ten (10) clients") == 24
    assert count_bound("live in a minimum of 20 Urban Co-operative Banks") == min(MAX_COUNT_CANDIDATES, 44)
    assert count_bound("at least 3 Urban Co-operative Banks") == max(DET_CANDIDATES, 10)
    assert count_bound("experience of software development for a Government client") is None
    assert count_bound("at least one (1) similar project") is None


def test_unlinked_completion_certificate_is_attached_by_the_clients_name(tmp_path):
    from backend.app.qualify import experience as X

    cfg = tmp_path / "cli.json"
    cfg.write_text(json.dumps({"url": "http://127.0.0.1:9/api", "token": "pms-test-token-not-real"}))
    results = [{"id": "cc1", "document_type": "Completion Certificate", "client": "The Bhandara District Central "
                "Co-operative Bank Ltd, Bhandara", "file_name": "Completion Certificate - Bhandara DCCB.pdf",
                "project_id": "other"},
               {"id": "cc2", "document_type": "Completion Certificate", "client": "The Gondia District Central "
                "Co-operative Bank Ltd", "file_name": "Completion Certificate - Gondia.pdf", "project_id": "x"},
               {"id": "bid", "document_type": "Submitted Bid", "client": "Bhandara", "file_name": "bid.pdf"}]

    def handler(request):
        q = dict(request.url.params).get("q", "")
        return httpx.Response(200, json={"results": [r for r in results if q.split()[0] in r["client"].lower()]})

    pms = ReadOnlyPMS(tmp_path / "c", config_path=cfg, transport=httpx.MockTransport(handler), min_interval=0)
    ctx = Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    projects = [{"id": "p1", "client": "The Bhandara District Central Co-operative Bank Ltd"},
                {"id": "p2", "client": "Jalna Merchants Bank"}]
    targets = [({"id": "po1", "document_type": "Purchase Order"}, projects[0])]
    got = X._unlinked_completion(ctx, projects, targets)
    assert [(d["id"], p["id"]) for d, p in got] == [("cc1", "p1")]  # Gondia's and the bid are not attached
    done = [({"id": "cc9", "document_type": "Completion Certificate"}, projects[0])]
    assert X._unlinked_completion(ctx, projects[:1], done) == []  # a project with its own completion proof


def test_a_certificate_list_the_rows_own_words_do_not_name_is_not_judged():
    vapt = {"requirement": "The CBS solution must have undergone recent VAPT and source code review. Reports / "
            "Certificates from CERT-In empanelled agency",
            "certifications": [{"type": "Quality/Security", "standard": "ISO 9001 / ISO 27001 / CMMI Level or equivalent"}]}
    assert C._required_certs(vapt) == []
    own = {"requirement": "Valid ISO 9001 / ISO 27001 / CMMI Level or equivalent certification",
           "certifications": [{"type": "Quality/Security", "standard": "ISO 9001 / ISO 27001 / CMMI Level or equivalent"}]}
    assert "9001" in {f for f, _, _ in C._required_certs(own)}
    nw = {"category": "net_worth", "requirement": "positive net worth in two of the last three years. Current Assets "
          "less Current Liabilities is not net worth."}
    assert C.classify(nw)[0][0] == "net_worth"


# ---------------------------------------------------------------- corrections after the frozen regression

def test_a_reprint_of_a_running_certification_cycle_was_in_force_on_the_bid_date():
    bid = date(2025, 10, 9)
    reprint = {"family": "27001", "version": "2022", "valid_until": date(2027, 10, 25), "issued": date(2026, 8, 18),
               "initial": date(2024, 10, 26), "certificate_number": "X"}
    assert certificate_verdict("27001", "2022", [reprint], bid)["verdict"] == PARTIAL  # in force, but this copy is dated after the bid (rule 14)
    new_cycle = {**reprint, "initial": date(2026, 1, 5)}
    # a cycle that began after the bid date: no certificate in force on the bid date is shown -> Unable to Verify
    assert certificate_verdict("27001", "2022", [new_cycle], bid)["verdict"] == UTV


def test_the_llm_classifier_cannot_choose_the_rule_only_check_types():
    assert "authorisation_document" not in C.LLM_TYPES and "liquid_assets" not in C.LLM_TYPES
    assert "similar_experience" in C.LLM_TYPES


def test_a_copyright_clause_is_proof_of_ownership_not_a_product():
    items = C._product_items("The Bidder should have solely developed Core Banking Solution (CBS) software and must "
                             "have relevant Copyright / intellectual property rights (IPR) on its name")
    assert len(items) == 1 and "Core Banking" in items[0]


def test_a_sentence_that_only_lists_proof_documents_has_no_alternatives():
    assert split_alternatives("Go-live certificates from at least ten clients Work Orders or Go-live Certificates") \
        is None


def test_a_balance_sheet_sub_total_that_does_not_add_up_is_not_read(tmp_path):
    damaged = BALANCE_SHEET.replace("| | Sub-total | | 3,929.25 |", "| | Sub-total | | 1,929.25 |")
    docs = [{"id": "fs", "document_type": "Financial Statement", "file_name": "Financial Statement 2024-2025.pdf"}]
    ctx = _ctx(tmp_path, docs, {"fs": {1: damaged}}, bid=date(2025, 12, 1))
    p = C.check_liquid_assets(ctx, {"id": "A", "requirement": LIQUID_REQ}, EvidenceBag("A"))[0]
    assert p["verdict"] == UTV  # never a Does Not Meet from an OCR-damaged sub-total


def test_oem_or_authorised_partner_is_either(tmp_path):
    crit = {"category": "oem_authorization", "requirement": "The bidder should be the OEM or an authorised partner of "
            "the OEM for the proposed Core Banking Solution."}
    assert C.classify(crit)[0] == ["own_or_oem"]
    docs = [{"id": "cr", "document_type": "Copyright Registration", "file_name": "Copyright E-BANKER.pdf"}]
    ctx = _ctx(tmp_path, docs, {"cr": {1: "Title of the work: E-BANKER Core Banking Solution"}})
    got = C.check_own_or_oem(ctx, {"id": "A", **crit}, EvidenceBag("A"))
    assert got[0]["verdict"] == MEETS and "either alternative" in got[0]["notes"][-1]
    only = {"category": "oem_authorization", "requirement": "The bidder must be the OEM of the proposed software."}
    assert C.classify(only)[0] == ["product_ownership"]
