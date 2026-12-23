"""Rows about a service the bidder delivers: each named service by its own words, hosting only at the tier stated."""
from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify import services as SV
from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.pms_client import PMSError
from backend.app.qualify.policy import PARTIAL, UTV


class PMS:
    """Every search returns every paper; ``doc`` returns its one page."""

    def __init__(self, *papers):
        self.papers = [{"id": f"d{i}", "file_name": f"paper{i}.pdf", "document_type": t, "client": "Lakeside Board",
                        "document_date": d, "text": x} for i, (t, d, x) in enumerate(papers)]

    def get(self, command, **a):
        if command == "search":
            return {"results": [{**{k: v for k, v in p.items() if k != "text"}, "matches": [{"page": 1, "text": p["text"][:160]}]}
                                for p in self.papers if a.get("type") in (None, p["document_type"])]}
        if command == "doc":
            p = next(p for p in self.papers if p["id"] == a["id"])
            return {"document": {"_id": p["id"], **{k: v for k, v in p.items() if k not in ("id", "text")}},
                    "pages": [{"page": 1, "text": p["text"]}], "pages_available": [1]}
        raise PMSError(command)


def run(req, *papers, bid=date(2026, 3, 17)):
    from backend.app.qualify.context import Ctx
    from backend.app.qualify.llm import QualifyLLM
    crit = {"id": "A", "title": "Support", "requirement": req, "category": "technical_capacity", "check_types": ["other"]}
    bag = EvidenceBag("A")
    return C.no_check_parts(Ctx(PMS(*papers), QualifyLLM(enabled=False, unguarded="test of the rules alone"), bid, {}), crit, bag)[0], bag


BOTH = "The bidder should have the capability to provide onsite and ongoing support."
ONSITE = ("Work Order", "2024-05-02", "Two onsite engineers shall be posted at the head office for the pumping system.")
ONGOING = ("Completion Certificate", "2025-02-01", "The vendor implemented the billing system and continues to support it in our board.")


def test_each_service_needs_its_own_words():
    parts, bag = run(BOTH, ONSITE, ONGOING)
    assert [p["verdict"] for p in parts] == [PARTIAL, PARTIAL]
    quotes = {p["part"].split(": ")[1]: [e["quote"] for e in bag.items if e["id"] in p["evidence_ids"]] for p in parts}
    assert all("onsite" in q.lower() for q in quotes["onsite support"]) and "continues to support" in quotes["ongoing support"][0]
    assert "client's own confirmation" in parts[1]["explanation"] and "not that it was carried out" in parts[0]["explanation"]


@pytest.mark.parametrize("paper", [
    ("Work Order", "2024-05-02", "Onsite training of branch staff before go-live; support is billed apart."),
    ("Work Order", "2026-06-05", "Two onsite engineers shall be posted at the head office."),            # after the bid date
    ("Work Order", "2024-05-02", "The price does not include any onsite support."),
    ("Contract", "2024-05-02", "Role Played: Analyst. Activities Performed: onsite support for a client in another city."),
])
def test_must_not_show_onsite_support(paper):
    parts, _ = run(BOTH, paper, ONGOING)
    assert [p["verdict"] for p in parts] == [UTV, PARTIAL]


@pytest.mark.parametrize("phrase", [
    "provide onsite as well as ongoing support", "show (a) on site support and (b) continuous support, for the pumps",
    "Onsite & Ongoing Support", "continuing and on-site maintenance support"])
def test_services_named_together_in_other_words(phrase):
    assert {n for n, *_ in SV.named_services(phrase)} == {"onsite support", "ongoing support"}


@pytest.mark.parametrize("phrase", ["onsite training; the ongoing project", "onsite support", "licences and onsite support", "design and development"])
def test_other_phrases_stay_one_subject(phrase):
    assert SV.named_services(phrase) == []


HOST = "The bidder must host the billing service from a certified Tier IV Data Centre and DR at Tier III or higher site, both in India."


def test_a_client_paper_that_states_the_tier_is_partial_proof():
    parts, bag = run(HOST, ("Agreement", "2025-10-10", "Up time: DC (North Park) - Tier-IV - 99.9% SLA, DR (South Park) - Tier-III - 99.9% SLA"))
    assert [p["verdict"] for p in parts] == [PARTIAL] and "not shown" not in parts[0]["explanation"]
    assert any("certificate" in x for x in parts[0]["fixable"])


def test_the_condition_may_be_written_in_the_passive():
    req = "The billing service must be hosted by the bidder from a Tier IV Data Centre and the DR site must also be Tier IV."
    assert run(req, ("Agreement", "2025-10-10", "DC on Tier IV Data Center at North Park"))[0][0]["verdict"] == PARTIAL
    assert run(req, ("Agreement", "2025-10-10", "Hosted in a Tier III / Tier IV data centre"))[0][0]["verdict"] == UTV


@pytest.mark.parametrize("text", [
    "The DC shall be hosted in a certified Tier 3 / Tier 4 Data Center and the DR in a Tier-II site",   # either one will do
    "The DC infrastructure is hosted in a Tier-III data centre; backups are kept at the head office",
    "The board intends to host its data centre on a Tier IV compliant data centre at a later date",
    "Ticket priorities: Tier 4 calls are answered within one day",
])
def test_must_not_show_hosting_at_tier_iv(text):
    assert [p["verdict"] for p in run(HOST, ("Agreement", "2025-10-10", text))[0]] == [UTV]


def test_one_site_shown_names_the_other_as_missing():
    parts, _ = run(HOST, ("Agreement", "2025-10-10", "DC on Tier IV Data Center at North Park on co-location basis"))
    assert parts[0]["verdict"] == PARTIAL and "DR not shown" in parts[0]["explanation"]


@pytest.mark.parametrize("req", [
    "The proposed Data Centre (DC) should conform to a minimum Tier III standard and shall possess a valid Tier III certification.",
    "The bidder should have at least 3 different Tier 3 rated data centres, empanelled and audited.",
    "The data-centre shall be at least a certified Tier III data-centre providing 99.982% availability.",
])
def test_must_not_apply_to_an_offered_site_or_centres_of_its_own(req):
    from backend.app.qualify.context import Ctx
    from backend.app.qualify.llm import QualifyLLM
    pms = PMS(("Agreement", "2025-10-10", "DC on Tier IV Data Center at North Park"))
    ctx = Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), date(2026, 3, 11), {})
    assert SV.graded_hosting_parts(ctx, {"id": "A", "requirement": req}, EvidenceBag("A")) == []


@pytest.mark.parametrize("req, names", [
    ("The bidder must host from a certified Tier IV Data Centre. Valid Tier IV certification documents", ["Tier IV"]),
    ("The site must hold a Tier III Certification", ["Tier III"]),
])
def test_the_place_is_no_part_of_the_certificates_name(req, names):
    assert C._named_certificates({"requirement": req}) == names


# ---- a client's paper names another company behind a product the row wants to be the bidder's own
OWN = "The bidder must offer an in-house developed billing system and in-house Gateway. Third-party products will not be accepted."
LETTER = ("Completion Certificate", "2025-05-26", "Gateway implementation by Lakeside Systems Ltd. (Gateway Solution Provider - Northwind Pvt Ltd). Completed.")


def warned(req, *papers):
    from backend.app.qualify.context import Ctx
    from backend.app.qualify.llm import QualifyLLM
    ctx = Ctx(PMS(*papers), QualifyLLM(enabled=False, unguarded="test of the rules alone"), date(2026, 3, 11), {})
    ctx.identity["legal_name"] = "LAKESIDE SYSTEMS LIMITED"
    return SV.other_provider_parts(ctx, {"id": "A", "requirement": req}, EvidenceBag("A"))


@pytest.mark.parametrize("req", [
    OWN, "The bidder must be the OEM for: 1.1 Billing 1.2 Gateway solution (card, web) 1.3 Reports",
    "Billing and gateway (both must be from one single company; no partner solutions allowed)"])
def test_another_provider_is_shown_as_a_warning_and_decides_nothing(req):
    parts = warned(req, LETTER, LETTER)
    assert [p["verdict"] for p in parts] == [UTV] and parts[0]["evidence_ids"]
    assert "WARNING: 2 client papers name Northwind Pvt Ltd as the provider of the gateway" in parts[0]["needs_review"][0]


@pytest.mark.parametrize("text", [
    "Item | Qty | OEM\nGateway unit | 4 | Northwind Pvt Ltd\nAll working.",
    "Name of OEM of the gateway: Northwind Private Limited",
    "Card Gateway Vendor - Northwind Ltd. The service is good."])
def test_the_label_in_other_layouts(text):
    assert "Northwind" in warned(OWN, ("Work Order", "2025-05-26", text))[0]["explanation"]


@pytest.mark.parametrize("req, paper", [
    (OWN, ("Work Order", "2025-05-26", "Item | Qty | OEM\nPrinter | 4 | Northwind Pvt Ltd\nGateway test done by Eastgate Pvt Ltd")),
    ("The bidder must be the OEM of a billing system. It should integrate with the payment gateway of the board.", LETTER),
    ("The bidder should have implemented a gateway for three boards.", LETTER),                       # own product not asked
    (OWN, ("Completion Certificate", "2025-05-26", "Gateway Solution Provider - Lakeside Systems Pvt Ltd")),   # the bidder itself
    (OWN, ("Work Order", "2025-05-26", "Printer Solution Provider - Northwind Pvt Ltd")),               # another product
    (OWN, ("Work Order", "2025-05-26", "services to our Gateway through Northwind Pvt Ltd")),           # no clear statement
    (OWN, ("Technical Proposal", "2025-05-26", LETTER[2])),
])
def test_must_not_warn(req, paper):
    assert warned(req, paper) == []
