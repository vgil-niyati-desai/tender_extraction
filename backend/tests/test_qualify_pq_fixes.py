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
    return Ctx(_pms(tmp_path, docs, pages, **kw), QualifyLLM(enabled=False), bid, {})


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
    assert C._years_needed("Net Profit must be reported in at least 2 of last 3 financial years", 3) == 2
    assert C._years_needed("positive net worth in two years out of the last three", 3) == 2
    assert C._years_needed("profit-making in all three years", 3) is None
    assert C._years_needed("net profit in each of the last three financial years", 3) is None


def test_place_in_india_and_preference_and_no_place_named(tmp_path):
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    india = {"id": "A", "requirement": "Bidder should have Application Development Centre in India and preferably Head "
             "/ Branch Office in Kolkata;. Trade License copy to be submitted"}
    p = C.check_local_presence(ctx, india, EvidenceBag("A"))
    assert p["verdict"] == MEETS and any("preference" in n for n in p["notes"])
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
    assert only_later["verdict"] == PARTIAL and "after the bid date" in only_later["explanation"]


# ---------------------------------------------------------------- step 2 (R5): missing checks and routing

BALANCE_SHEET = ("VIRTUAL GALAXY INFOTECH LIMITED\nBalance Sheet as on 31st March 2025\n\n(Fig in ₹ in Lakhs)\n\n"
                 "| PARTICULARS | Note No. | 31st March 2025 | 31st March 2024 |\n"
                 "| 3 | **NON-CURRENT LIABILITIES** | | |\n| | Long-Term Borrowings | 2.03 | 3,222.97 | 3,415.25 |\n"
                 "| | Sub-total | | 3,375.68 | 4,176.71 |\n| 4 | **CURRENT LIABILITIES** | | |\n"
                 "| | Trade Payable | 2.07 | 431.69 | 1,074.20 |\n| | Sub-total | | 3,123.77 | 3,014.06 |\n"
                 "| 1 | **NON-CURRENT ASSETS** | | |\n| | Other Non Current Assets | 2.14 | 338.67 | 261.21 |\n"
                 "| | Sub-total | | 338.67 | 261.21 |\n| 2 | **CURRENT ASSETS** | | |\n"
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
    cond = {"category": "oem_authorization", "requirement": "Bidder should provide applicable ERP Product Vendor's "
            "Authorization Letter, if applicable. Bidder should be an Authorized representative of the ERP vendor."}
    assert C.classify(cond)[0] == ["declaration"]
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
