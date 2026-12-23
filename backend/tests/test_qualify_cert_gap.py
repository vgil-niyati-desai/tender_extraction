"""Certificate lapsed across the bid date, and the issuer a tender names (rules.certificate_gap, checks.check_cmmi /
check_certification, patterns.required_issuer / certificate_issuer). Reworded, invented certificates only."""
from __future__ import annotations

import json
from datetime import date

import httpx
import pytest

from backend.app.qualify import checks as C
from backend.app.qualify import patterns as P
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.pms_client import ReadOnlyPMS
from backend.app.qualify.policy import DNM, MEETS, PARTIAL, UTV
from backend.app.qualify.rules import certificate_gap, certificate_verdict

BID = date(2025, 3, 14)

# CMMI appraisal certificates from a private certification body (not the CMMI Institute)
CMMI_OLD = ("Statement of Conformity\nORION ASSURANCE SERVICES LTD\nThis confirms that\nACME SOFTWORKS PVT LTD\n"
            "meets CMMI Maturity Level 3\nCertificate Number: OR-1188\nDate of initial registration 02nd March 2021\n"
            "Date of this Certificate 02nd March 2022\nValid Until 01st February 2025\n"
            "This certificate is the property of Orion Assurance Services Limited\n")
CMMI_NEW = ("Statement of Conformity\nThis confirms that\nACME SOFTWORKS PVT LTD\nmeets CMMI Maturity Level 3\n"
            "Certificate Number: OR-2290\nDate of Certification\n20th May 2025\nCertificate Expiry 19th May 2028\n"
            "Verify at www.orionassure.example/verify\n")
CMMI_INFORCE = ("Appraisal Results\nCMMI Institute\nACME SOFTWORKS PVT LTD\nachieved CMMI Maturity Level 3\n"
                "Lead Appraiser: R. Mehta\nDate of initial registration 10th January 2024\n"
                "Date of this Certificate 10th January 2024\nValid Until 09th January 2027\n")
CMMI_REPRINT = ("Appraisal Results\nCMMI Institute\nACME SOFTWORKS PVT LTD\nachieved CMMI Maturity Level 3\n"
                "Date of initial registration 10th January 2024\nDate of this Certificate 15th June 2025\n"
                "Valid Until 09th January 2027\n")
CMMI_NO_ISSUER = ("ACME SOFTWORKS PVT LTD\nCMMI Maturity Level 3\nDate of initial registration 10th January 2024\n"
                  "Valid Until 09th January 2027\n")


def _ctx(tmp_path, pages, bid=BID, kind="CMMI Certificate"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "cli.json"
    cfg.write_text(json.dumps({"url": "http://127.0.0.1:9/api", "token": "pms-test-token-not-real"}))
    docs = [{"id": k, "document_type": kind, "category": "Certifications", "file_name": f"{k} 9001.pdf",
             "certificate_number": k} for k in pages]

    def handler(request):
        q = dict(request.url.params)
        if request.url.path.endswith("/company"):
            return httpx.Response(200, json={"company_documents": docs})
        return httpx.Response(200, json={"document": {"file_name": f"{q.get('id')}.pdf", "_id": q.get("id")},
                                         "pages_available": [1], "pages": {"1": pages.get(q.get("id"), "")}})
    pms = ReadOnlyPMS(tmp_path / "c", config_path=cfg, transport=httpx.MockTransport(handler), min_interval=0)
    return Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), bid, {})


# ---------------------------------------------------------------- (b) complete sequence -> Does Not Meet

def test_cmmi_lapsed_before_the_bid_and_renewed_after_it_is_unproven_with_both_dates_quoted(tmp_path):
    ctx = _ctx(tmp_path, {"old": CMMI_OLD, "new": CMMI_NEW})
    bag = EvidenceBag("R")
    p = C.check_cmmi(ctx, 3, bag)
    assert p["verdict"] == UTV and "may be missing from PMS" in p["explanation"]  # rule 14: never a refusal
    assert "2025-02-01" in p["explanation"] and "2025-05-20" in p["explanation"]
    assert "01st February 2025" in p["explanation"] and "20th May 2025" in p["explanation"]
    quotes = {e["quote"] for e in bag.items if e["id"] in p["evidence_ids"]}
    assert {"01st February 2025", "20th May 2025"} <= quotes
    assert any("extension" in r for r in p["needs_review"])


def test_iso_lapsed_before_the_bid_and_renewed_after_it_is_unproven(tmp_path):
    table = "Date of initial registration\n{a}\nDate of this Certificate\n{b}\nRecertification Due\n{c}\n"
    old = ("CERTIFICATE\nACME SOFTWORKS PVT LTD\nconforms to ISO 9001:2015\nCertificate No : Q-7781\n" +
           table.format(a="05 April 2021", b="05 April 2021", c="04 April 2024"))
    new = ("CERTIFICATE\nACME SOFTWORKS PVT LTD\nconforms to ISO 9001:2015\nCertificate No : Q-9902\n" +
           table.format(a="12 August 2024", b="12 August 2024", c="11 August 2027"))
    ctx = _ctx(tmp_path, {"old": {1: old}[1], "new": new}, bid=date(2024, 6, 30), kind="ISO Certificate")
    crit = {"id": "R", "requirement": "valid ISO 9001:2015 certificate as on the last date of submission",
            "certifications": [{"type": "ISO", "standard": "ISO 9001:2015"}]}
    bag = EvidenceBag("R")
    p = C.check_certification(ctx, crit, bag)[0]
    assert p["verdict"] == UTV and p["needs_review"]
    assert "2024-04-04" in p["explanation"] and "2024-08-12" in p["explanation"]
    quotes = {e["quote"] for e in bag.items if e["id"] in p["evidence_ids"]}
    assert {"04 April 2024", "12 August 2024"} <= quotes


def test_certificate_gap_rule():
    def h(until, issued, initial=None):
        return {"family": "27001", "version": "2022", "valid_until": until, "issued": issued, "initial": initial,
                "certificate_number": "N"}
    bid = date(2026, 8, 3)
    lapsed, nxt = h(date(2026, 6, 1), date(2023, 6, 2)), h(date(2029, 9, 1), date(2026, 9, 2))
    assert certificate_gap([lapsed, nxt], bid) == (lapsed, nxt)
    res = certificate_verdict("27001", "2022", [lapsed, nxt], bid)
    assert res["verdict"] == UTV and res["lapse"] == (lapsed, nxt) and not res["noncompliance"]
    # something in between (a certificate in force, or one with unknown dates): not a verified gap
    assert certificate_gap([lapsed, nxt, h(date(2027, 1, 1), date(2025, 1, 1))], bid) is None
    assert certificate_gap([lapsed, nxt, h(None, None)], bid) is None
    # the new one is a reprint of a cycle running on the bid date: no gap, but whether the audit was passed in time is not shown
    reprint = h(date(2029, 9, 1), date(2026, 9, 2), initial=date(2024, 1, 5))
    assert certificate_gap([lapsed, reprint], bid) is None
    assert certificate_verdict("27001", "2022", [lapsed, reprint], bid)["verdict"] == PARTIAL


# ---------------------------------------------------------------- (c) only one of the two -> Unable to Verify

@pytest.mark.parametrize("pages", [{"new": CMMI_NEW}])
def test_cmmi_only_the_later_certificate_is_unable_to_verify(tmp_path, pages):
    p = C.check_cmmi(_ctx(tmp_path, pages), 3, EvidenceBag("R"))
    assert p["verdict"] == UTV and not p["noncompliance_evidence_ids"] and "after the bid date" in p["explanation"]


def test_cmmi_only_the_lapsed_certificate_is_missing_proof(tmp_path):
    p = C.check_cmmi(_ctx(tmp_path, {"old": CMMI_OLD}), 3, EvidenceBag("R"))
    assert p["verdict"] == UTV and "expired on" in p["explanation"] and "may be missing from PMS" in p["explanation"]


# ---------------------------------------------------------------- negatives: in force on the bid date still Meets

def test_cmmi_in_force_on_the_bid_date_meets_even_with_a_lapsed_older_one(tmp_path):
    p = C.check_cmmi(_ctx(tmp_path, {"old": CMMI_OLD, "cur": CMMI_INFORCE}), 3, EvidenceBag("R"))
    assert p["verdict"] == MEETS


def test_cmmi_reprint_whose_initial_appraisal_is_before_the_bid_date_is_partly_shown(tmp_path):
    p = C.check_cmmi(_ctx(tmp_path, {"old": CMMI_OLD, "rep": CMMI_REPRINT}), 3, EvidenceBag("R"))
    assert p["verdict"] == PARTIAL and "after the bid date" in p["explanation"]  # rule 14: the copy itself is dated after the bid


# ---------------------------------------------------------------- (d) the issuer the tender names

@pytest.mark.parametrize("text,kind", [
    ("Bidder shall hold CMMI Maturity Level 3 (from CMMI Institute), valid on the bid date.", "cmmi_institute"),
    ("CMMI ML5 appraisal issued by a CMMI Institute certified lead appraiser.", "cmmi_institute"),
    ("ISO 27001 certificate issued by a BIS / NABCB accredited body.", "accreditation"),
    ("ISO 9001:2015 certificate from a certification body accredited by NABCB.", "accreditation"),
])
def test_required_issuer_is_read(text, kind):
    assert P.required_issuer(text)["kind"] == kind


@pytest.mark.parametrize("text", ["Valid CMMI Level 3 certificate.",
                                  "ISO 9001 from a NABCB accredited body or any IAF member accredited body."])
def test_no_named_issuer(text):
    assert P.required_issuer(text) is None


def _cmmi_crit(level=3):
    return {"id": "R", "requirement": f"The Bidder must have CMMI Level {level} (from CMMI Institute), valid as on the "
            "last date of bid submission."}


def test_cmmi_from_a_named_issuer_meets_when_the_certificate_names_it(tmp_path):
    parts = C.check_certification(_ctx(tmp_path, {"cur": CMMI_INFORCE}), _cmmi_crit(), EvidenceBag("R"))
    assert [p["verdict"] for p in parts] == [MEETS] and any("CMMI Institute" in n for n in parts[0]["notes"])


def test_cmmi_from_another_issuer_is_unable_to_verify_and_flagged(tmp_path):
    other = CMMI_INFORCE.replace("CMMI Institute\n", "").replace("Lead Appraiser: R. Mehta\n", "") + \
        "This certificate is the property of Orion Assurance Services Limited\n"
    bag = EvidenceBag("R")
    p = C.check_certification(_ctx(tmp_path, {"cur": other}), _cmmi_crit(), bag)[0]
    assert p["verdict"] == UTV and "Orion Assurance Services Limited" in p["explanation"]
    assert p["needs_review"] and any(e["quote"].endswith("Orion Assurance Services Limited") for e in bag.items)


def test_cmmi_issuer_unreadable_is_unable_to_verify_with_a_note(tmp_path):
    p = C.check_certification(_ctx(tmp_path, {"cur": CMMI_NO_ISSUER}), _cmmi_crit(), EvidenceBag("R"))[0]
    assert p["verdict"] == UTV and "no issuer could be read" in p["explanation"] and not p.get("needs_review")


def test_a_lapse_stays_unproven_and_notes_the_issuer(tmp_path):
    p = C.check_certification(_ctx(tmp_path, {"old": CMMI_OLD, "new": CMMI_NEW}), _cmmi_crit(), EvidenceBag("R"))[0]
    assert p["verdict"] == UTV and "CMMI Institute" in p["explanation"] + " ".join(p["notes"])


def test_cmmi_without_a_named_issuer_is_unchanged(tmp_path):
    other = CMMI_INFORCE.replace("CMMI Institute\n", "").replace("Lead Appraiser: R. Mehta\n", "")
    crit = {"id": "R", "requirement": "The Bidder must have a valid CMMI Level 3 certificate."}
    assert C.check_certification(_ctx(tmp_path, {"cur": other}), crit, EvidenceBag("R"))[0]["verdict"] == MEETS
