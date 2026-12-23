"""Evidence matching, mechanism C (experience rows judged too low). Each rule is tested on several differently
worded requirements and on at least one wording it must NOT change."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify import experience as X
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.experience import assess, min_value, set_condition
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.policy import MEETS, PARTIAL, UTV
from backend.app.qualify.quotes import verify_quote

BID = date(2026, 3, 11)


# ---------------------------------------------------------------- an uncounted experience clause is a set condition

@pytest.mark.parametrize("text,want", [
    ("The agency/firm should have experience of working on cross platforms and must have experience of developing "
     "and designing website/software/IT/mobile app based application for at least 2 government/Private clients "
     "during last 5 years.", "working on cross platforms"),
    ("The bidder should have experience in GIGW-compliant design and shall have experience of developing web "
     "portals for at least three Government clients in the last 3 years.", "GIGW-compliant design"),
    ("Bidder must have experience of developing websites for at least 2 clients in the last five years and should "
     "also have experience in Android and iOS app development.", "Android and iOS app development"),
    ("The firm should possess experience in cloud hosting and must have experience of executing 3 similar projects.",
     "cloud hosting"),
])
def test_uncounted_experience_clause_is_a_set_condition(text, want):
    assert set_condition(text) == want


@pytest.mark.parametrize("text", [
    # both clauses counted: each is a per-project condition, not a set condition
    "The bidder should have experience of developing websites for at least 2 clients and must have experience of "
    "hosting them for at least 2 clients.",
    # neither clause counted
    "The bidder must have experience of website development and should have an office in Raipur.",
    # one clause only
    "The bidder should have experience of developing mobile apps for at least 2 government clients.",
    "implemented ERP including finance, HR and payroll modules for a Government body",
])
def test_no_set_condition_without_a_counted_and_an_uncounted_clause(text):
    assert set_condition(text) is None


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


def test_uncounted_clause_needs_one_project_not_every_counted_one():
    text = ("The agency should have experience of working on cross platforms and must have experience of developing "
            "web/mobile applications for at least 2 government/Private clients during last 5 years.")
    bag, ids = _bag([("a", "Completion Certificate", "Developed the web portal for the Alpha Board", "2024-01-10"),
                     ("b", "Completion Certificate", "Developed the mobile app for the Bravo Nigam", "2025-01-10")])
    attrs = [{"n": 1, "text": "Experience of working on cross platforms", "core": True},
             {"n": 2, "text": "Developing web/mobile applications", "core": True}]

    def run(shows_a, shows_b):
        proj = [{"project": "Alpha Board portal", "evidence_ids": [ids["a"]], "work_type": "same", "shows": shows_a,
                 "options_shown": {}, "reason": "r", "client_type": "govt"},
                {"project": "Bravo Nigam app", "evidence_ids": [ids["b"]], "work_type": "same", "shows": shows_b,
                 "options_shown": {}, "reason": "r", "client_type": "govt_company"}]
        return assess(text, {"attributes": attrs, "projects": proj, "summary": ""}, bag, window=date(2021, 3, 11),
                      bid_date=BID, years_n=None, proof="Completion certificate/work order", alts=None)

    # neither shows the uncounted clause: the counted work is shown, the clause is not -> Partially Meets (was UTV)
    r = run([2], [2])
    assert r["verdict"] == PARTIAL and "cross platforms" in r["explanation"]
    # one project shows it -> Meets
    assert run([1, 2], [2])["verdict"] == MEETS
    # the counted work itself not shown -> still Unable to Verify (never upward without a quote)
    assert run([1], [])["verdict"] == UTV


# ---------------------------------------------------------------- 'similar work' undefined: the tender's scope

@pytest.mark.parametrize("text,terms", [
    ("Copy of work orders showing that the firm has executed similar work(s) in the last three years",
     ["similar work", "estimated cost"]),
    ("Three similar completed works each costing not less than 40% of the estimated cost", []),
    ("Experience of similar nature of jobs during the last 5 years", ["80%", "work order"]),
    ("The bidder shall have completed at least two such assignments", ["completion certificate"]),
])
def test_similar_without_a_kind_of_work_is_undefined(text, terms):
    assert X.similar_undefined(text, terms)


@pytest.mark.parametrize("text,terms", [
    ("executed similar works of ERP implementation in the last three years", X.keyword_terms({}, "ERP implementation")),
    ("executed similar works in the last three years", ["Academic ERP"]),
    ("experience in website development for 2 clients", []),  # no 'similar': judged on its own words
])
def test_similar_with_a_kind_of_work_or_no_similar_is_not_undefined(text, terms):
    assert not X.similar_undefined(text, terms)


@pytest.mark.parametrize("title,want", [
    ("Tender for engagement of an agency to develop a comprehensive Academic ERP System", "ERP"),
    ("Design, development and maintenance of the official website of the Municipal Council", "website"),
    ("RFP for implementation of an online examination system for the University", "examination"),
])
def test_scope_terms_come_from_the_tender(title, want):
    assert want in X.scope_terms({"title": title})


def test_no_scope_terms_for_a_title_without_a_work_word():
    assert X.scope_terms({"title": "Tender notice No. 12 of 2026"}) == []


class _PMS:
    def __init__(self, projects):
        self._projects, self.calls = projects, []

    def get(self, cmd, **kw):
        self.calls.append((cmd, kw))
        return {"projects": self._projects} if cmd == "projects" else {"results": []}


def _projects():
    return [{"id": "p1", "title": "ERP system (job work)", "client": "Alpha Sahakari Karkhana", "documents":
             [{"document_type": "Purchase Order", "file_name": "PO.pdf"}], "start_date": "2024-07-06",
             "contract_value": 4000000},
            {"id": "p2", "title": "Mobile banking app", "client": "Bravo Bank", "documents":
             [{"document_type": "Work Order", "file_name": "WO.pdf"}], "start_date": "2024-01-01"}]


def test_retrieval_for_undefined_similar_uses_the_tender_scope():
    pms = _PMS(_projects())
    ctx = Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {"title": "Develop a comprehensive Academic ERP System"})
    text = "Copy of work orders showing that the firm has executed similar work(s) in the last three years"
    got = X.retrieve(ctx, {"id": "R", "search_keywords": ["similar work", "estimated cost"]}, text, date(2023, 3, 11))
    assert "ERP" in got["queries"] and "p1" in got["structured"]


def test_retrieval_keeps_the_requirements_own_work_words():
    pms = _PMS(_projects())
    ctx = Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {"title": "Develop a comprehensive Academic ERP System"})
    text = "executed similar works of mobile banking app development in the last three years"
    got = X.retrieve(ctx, {"id": "R", "search_keywords": ["mobile banking app"]}, text, date(2023, 3, 11))
    assert "ERP" not in got["queries"] and got["structured"] == ["p2"]


def test_judge_context_names_the_level_of_generality():
    ctx = Ctx(None, QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {"title": "Academic ERP System"})
    got = X._tender_context(ctx, "has executed similar work(s)")
    assert "system or service category" in got and "another client or sector is 'same'" in got


# ---------------------------------------------------------------- a minimum value given only per count option

@pytest.mark.parametrize("text,want", [
    ("One work of minimum value of Rs. 2.0 Crores; OR Two works of minimum value of Rs. 1.5 Crores; OR Three works "
     "of minimum value of Rs. 1.0 Crores", 1e7),
    ("At least one similar work of 80% of the estimated cost (= Rs 19.20 lakh) OR At least two similar works of 60% "
     "of the estimated cost (= Rs 14.40 lakh) each OR At least three similar works of 40% of the estimated cost "
     "(= Rs 9.60 lakh) each", 9.6e5),
    ("three similar completed works each of value not less than Rs 40 lakh, or two of Rs 50 lakh, or one of Rs 80 "
     "lakh", 4e6),
    ("one project of value not less than Rs. 250 Lakhs", 2.5e7),
])
def test_min_value_includes_count_options(text, want):
    assert min_value(text) == pytest.approx(want)


def test_no_min_value_without_an_amount():
    assert min_value("At least three similar works of 40% of the estimated cost each") is None


# ---------------------------------------------------------------- OCR pages with words run together

@pytest.mark.parametrize("page,quote", [
    ("Hosting o/ ihe overall solution, the system integrator needs to select oneMEITYempaneled cloud",
     "the system integrator needs to select one MEITY empaneled cloud"),
    ("Assignment Title: development, cloud hosting, operation and maintenance of comprehensive web solutionsfor "
     "Project Unit", "maintenance of comprehensive web solutions for Project Unit"),
    ("The Contract price is:Rs. 3,53,00,000/- exclusives of GST.", "The Contract price is: Rs. 3,53,00,000/- exclusives of GST"),
])
def test_ocr_run_together_words_verify(page, quote):
    got = verify_quote(quote, {1: page})
    assert got["verified"] and got["page"] == 1


def test_a_missing_word_is_not_ocr_spacing():
    page = "the system integrator needs to select oneMEITYempaneled cloud"
    assert not verify_quote("the system integrator needs to select one MEITY certified empaneled cloud", {1: page})[
        "verified"]


def test_ocr_spacing_match_does_not_start_inside_a_longer_word():
    page = "the bank appointed someoneMEITY empaneled to host the core banking application"
    assert not verify_quote("one MEITY empaneled to host the core banking application", {1: page})["verified"]


def test_scope_terms_never_name_the_tenders_client():
    got = X.scope_terms({"title": "Blockchain platform for the Tribal Research and Training Institute"})
    assert not {"university", "college", "institute"} & {t.lower() for t in got}


def test_a_single_option_attribute_can_be_the_set_condition():
    # the judge often lists the attribute itself as its only "option": that is no alternative
    text = ("The agency should have experience of working on cross platforms and must have experience of developing "
            "web/mobile applications for at least 2 government/Private clients during last 5 years.")
    bag, ids = _bag([("a", "Completion Certificate", "Developed the web portal for the Alpha Board", "2024-01-10"),
                     ("b", "Completion Certificate", "Developed the mobile app for the Bravo Nigam", "2025-01-10")])
    attrs = [{"n": 1, "text": "Developing web/mobile applications", "core": True, "options": []},
             {"n": 2, "text": "Cross platforms", "core": True, "options": ["cross platforms"]}]
    proj = [{"project": "Alpha Board portal", "evidence_ids": [ids["a"]], "work_type": "same", "shows": [1],
             "options_shown": {}, "reason": "r", "client_type": "govt"},
            {"project": "Bravo Nigam app", "evidence_ids": [ids["b"]], "work_type": "same", "shows": [1],
             "options_shown": {}, "reason": "r", "client_type": "govt_company"}]
    r = assess(text, {"attributes": attrs, "projects": proj, "summary": ""}, bag, window=date(2021, 3, 11),
               bid_date=BID, years_n=None, proof="Completion certificate/work order", alts=None)
    assert r["verdict"] == PARTIAL  # was Unable to Verify: every project had to show 'cross platforms'
    # an attribute with real alternatives is never taken as the set condition
    attrs2 = [attrs[0], {"n": 2, "text": "Cross platforms", "core": True, "options": ["Android", "iOS"]}]
    r2 = assess(text, {"attributes": attrs2, "projects": proj, "summary": ""}, bag, window=date(2021, 3, 11),
                bid_date=BID, years_n=None, proof="Completion certificate/work order", alts=None)
    assert r2["verdict"] == UTV
