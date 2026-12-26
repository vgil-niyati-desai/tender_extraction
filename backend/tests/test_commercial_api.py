"""The commercial route, and the EMD exemption through the eligibility matcher's own class check."""
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from backend.app import commercial_api, evidence_check
from backend.app.commercial.exemption import judge
from backend.app.main import app
from backend.app.qualify.context import Ctx
from backend.app.qualify.pms_client import PMSError

CERT = "UDYAM REGISTRATION NUMBER UDYAM-MH-20-0000001 NAME OF ENTERPRISE VIRTUAL GALAXY INFOTECH LIMITED 1 2025-26 Medium 01/04/2025 2 2024-25 Micro 26/04/2024"


class PMS:
    def __init__(self, *_, fail=False):
        self.fail = fail

    def get(self, command, **args):
        if self.fail:
            raise PMSError("no answer")
        doc = {"id": "u", "document_type": "Udyam Registration Certificate", "file_name": "udyam.pdf"}
        return {"company_documents": [doc]} if command == "company" else {"document": doc, "pages": {"1": CERT}, "pages_available": [1]}

    def close(self):
        pass


def _judge(who, bid, ok=frozenset({"registration"}), pms=None):
    return judge({"id": "CT-1", "topic": "emd_exemption", "text": "x", "who": who}, Ctx(pms or PMS(), None, bid, {}), set(ok))


Y25, Y24, Y26 = date(2025, 8, 1), date(2024, 8, 1), date(2026, 8, 1)


def test_the_class_of_the_day_decides():
    assert _judge(["MSE"], Y24)["verdict"] == "Meets"
    refused = _judge(["MSE"], Y25)
    assert refused["verdict"] == "Does Not Meet" and "paid" in refused["if_not"]


def test_medium_is_never_exempt_on_its_own():
    for ok in ({"registration"}, set()):  # an open gate must not turn it into an exemption either
        for who in (["MSME"], ["MSME", "MSE"], ["MSME", "NSIC"]):
            for bid in (Y25, Y26):
                got = _judge(who, bid, ok)
                assert got["verdict"] == "Unable to Verify" and got["person_decides"], (ok, who, bid)
                assert got["evidence"][0]["quote"] == "2025-26 Medium 01/04/2025"
                if ok:  # the kind is open: the plain warning stays
                    assert "ask the buyer" in got["needs_review"][0], (who, bid)
                else:  # closed (review D6): the class found and the classes named, no answer
                    assert got["explanation"].startswith("VGIL's Udyam certificate: Medium") and "Keep the EMD or fee ready until a person has decided." in got["explanation"]
                    assert not any("ask the buyer" in r or "Not exempt" in r for r in got["needs_review"])
        for bid in (Y25, Y26):
            got = _judge(["MSE"], bid, ok)
            assert got["verdict"] != "Meets"
            if ok:
                assert "Not exempt by size" in got["needs_review"][0] and "pay the EMD" in got["needs_review"][0]
            else:
                assert got["explanation"] == "VGIL's Udyam certificate: Medium for 2025-26. The tender names: Micro and Small. Keep the EMD or fee ready until a person has decided."
                assert not any("Not exempt" in r or "Micro or Small" in r for r in got["needs_review"]) and "asks for" not in got["explanation"]
    assert _judge(["MSE"], Y25)["verdict"] == "Does Not Meet"


def test_micro_is_exempt_under_both_words():
    for who in (["MSE"], ["MSME"]):
        got = _judge(who, Y24)
        assert got["verdict"] == "Meets" and got["needs_review"] == []


def test_a_certificate_of_an_earlier_year_decides_nothing():
    assert [_judge([w], Y26)["verdict"] for w in ("MSME", "MSE")] == ["Unable to Verify"] * 2 and _judge(["MSE"], Y26)["evidence"]
    assert any("2026-27" in t for t in _judge(["MSME"], Y26)["needs_review"]) and not any("last class" in t for t in _judge(["MSE"], Y25)["needs_review"])


def test_what_a_udyam_certificate_cannot_show():
    for who in (["NSIC"], ["startup"], ["orders"], ["MSME", "orders"], [], ["none", "MSE"]):
        got = _judge(who, Y24)
        assert got["verdict"] == "Unable to Verify" and got["person_decides"], who
    assert _judge(["MSE", "startup"], Y25)["verdict"] == "Unable to Verify"  # not by size, but another way is open
    assert _judge(["none"], Y24)["verdict"] is None


def test_a_closed_kind_gives_no_verdict_but_shows_the_paper():
    for bid in (Y24, Y25):
        got = _judge(["MSE"], bid, ok=frozenset())
        assert got["verdict"] == "Unable to Verify" and got["person_decides"] and got["evidence"]
        assert "Meets" not in got["explanation"] and "Does Not Meet" not in got["explanation"]


RUBRIC = {
    "tender_meta": {"final_submission_date": "01-08-2025"}, "evaluation_method": {"type": "QCBS"},
    "commercial_terms": [{"id": "CT-1", "topic": "performance_security", "text": "PBG of 10%", "file": "r.pdf", "page": 3, "number": 10, "unit": "%", "unread": False},
                         {"id": "CT-2", "topic": "emd_exemption", "text": "MSEs are exempted", "file": "r.pdf", "page": 4, "who": ["MSE"], "unread": False}],
    "price_schedule": [], "price_rules": [{"id": "PR-1", "topic": "award_rule", "text": "lowest rate wins", "file": "r.pdf", "page": 5, "who": ["L1"], "unread": False}],
    "block_status": {b: {"state": "found", "not_read": []} for b in ("commercial_terms", "price_schedule", "price_rules")},
}


@pytest.fixture
def job(tmp_path, monkeypatch):
    (tmp_path / "status.json").write_text("{}")
    (tmp_path / "rubric.json").write_text(json.dumps(RUBRIC))
    monkeypatch.setattr(evidence_check, "_job_dir", lambda _id: tmp_path)
    monkeypatch.setattr(evidence_check, "pms_configured", lambda: True)
    monkeypatch.setattr(commercial_api, "PMS", PMS)
    return tmp_path


def test_the_page_gets_flags_and_traps(job):
    before = (job / "rubric.json").read_bytes()
    got = TestClient(app).get("/api/jobs/x/commercial").json()
    assert got["read"] and got["terms"][0]["flag"] == "outside" and got["terms"][0]["limit_confirmed"] is False
    assert [f["topic"] for f in got["findings"]] == ["award_rule"] and got["profile"]["unconfirmed"] == 15
    assert got["exemption"] is None and got["can_check_exemption"] and got["silent"]["topics"]
    assert (job / "rubric.json").read_bytes() == before


def test_an_exemption_answer_is_kept_until_the_tender_changes(job):
    client = TestClient(app)
    got = client.post("/api/jobs/x/commercial/exemption").json()
    assert got["by"] == "A. Evaluator" and got["answers"][0]["id"] == "CT-2"
    assert client.get("/api/jobs/x/commercial").json()["exemption"] == got
    changed = {**RUBRIC, "tender_meta": {"final_submission_date": "01-08-2024"}}
    (job / "rubric.json").write_text(json.dumps(changed))
    assert client.get("/api/jobs/x/commercial").json()["exemption"] is None


def test_pms_that_does_not_answer_keeps_nothing(job, monkeypatch):
    monkeypatch.setattr(commercial_api, "PMS", lambda *_: PMS(fail=True))
    assert TestClient(app).post("/api/jobs/x/commercial/exemption").status_code == 502
    assert not (job / commercial_api.SAVED).exists()
    monkeypatch.setattr(evidence_check, "pms_configured", lambda: False)
    assert TestClient(app).post("/api/jobs/x/commercial/exemption").status_code == 503


def test_a_tender_read_before_these_blocks_existed(job):
    (job / "rubric.json").write_text(json.dumps({"pq_criteria": []}))
    got = TestClient(app).get("/api/jobs/x/commercial").json()
    assert got["read"] is False and got["terms"] == got["price_lines"] == got["findings"] == []
    assert TestClient(app).post("/api/jobs/x/commercial/exemption").status_code == 409


@pytest.mark.real_auth
def test_sign_in_is_needed(job):
    assert TestClient(app).get("/api/jobs/x/commercial").status_code == 401
