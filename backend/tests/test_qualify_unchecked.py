"""What a condition asks and no rule reads must never end in a silent Meets: years in other word orders, amounts, counts, the scope of a
money fact, the kind of staff, facilities, order dates, missing model answers, and two versions that differ in a day only."""
from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify import experience as X
from backend.app.qualify import patterns as P
from backend.app.qualify import versions as V
from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.policy import MEETS, PARTIAL, UTV
from backend.tests.test_qualify_pq_fixes import IDENTITY_DOCS, IDENTITY_PAGES, _ctx, _fixture

BID = date(2025, 10, 1)


@pytest.mark.parametrize("text, n", [
    ("The bidder must have experience in building weighbridge software for at least 5 years.", 5), ("Minimum 5 years of proven experience in rail signalling", 5),
    ("5+ years of experience in ticketing", 5), ("experience of minimum five years in canal automation", 5),
    ("The firm should have been in the printing field for at least 07 Years.", 7),
    ("shall be in the business of cloud telephony for the last three (3) years", 3),
    ("must have been engaged in the business of toll collection for a period exceeding five (5) years", 5),
    # a period for the works, the length of a contract or another fact is not years of experience
    ("Experience of three metering projects in the last five years", None), ("experience of two orders within 3 years", None),
    ("experience of one AMC contract of 5 years", None), ("The bidder should have implemented two portals", None)])
def test_years_of_experience_in_any_word_order(text, n):
    assert X.required_years(text) == n


@pytest.mark.parametrize("text, unread", [
    ("authorised partner of the maker for at least 3 years", ["3 years"]), ("Experience of three projects in the last five years", []),
    ("one project with 5 years of maintenance", []), ("should have delivered kiosks, Rs. 40 lakh in all", ["Rs. 40 lakh"]),
    ("one kiosk order; annual turnover of Rs. 40 lakh", [])])
def test_a_figure_nobody_reads_is_named(text, unread):
    assert X.unread_figures(text) == unread


@pytest.mark.parametrize("text, value", [
    ("one ERP solution valued at ₹20 Crore or more", 2e8), ("one project of Rs. 20 Crore or above", 2e8), ("a single work order of minimum Rs. 3.5 Crore", 3.5e7),
    ("access to credit facilities for the contract under consideration of not less than ₹1,92,85,200", None)])
def test_a_project_value_in_other_words(text, value):
    assert X.value_threshold(text) == value


def _judged(text, *projects, shows=(1,), kind=None, attrs=("The work asked",), unchecked=(), window=None):
    """projects: (id, client, quote, [(day, role)])."""
    b, out = EvidenceBag("X"), []
    for n, (pid, client, quote, days) in enumerate(projects):
        base = {"pms_doc_id": f"d{n}", "file_name": f"{pid}.pdf", "document_type": "Completion Certificate", "page": 1, "client": client, "project_title": pid,
                "quote_verified": True, "fact": "f"}
        b.items.append({**base, "id": f"X/E{len(b.items) + 1}", "extracted_by": "llm", "quote": quote, "values": {"project_id": pid}})
        out.append({"project": pid, "evidence_ids": [b.items[-1]["id"]], "work_type": "same", "client_type": "govt", "shows": list(shows), "missing": [], "options_shown": {},
                    "reason": "r"})
        for day, role in days:
            b.items.append({**base, "id": f"X/E{len(b.items) + 1}", "extracted_by": "pattern", "quote": f"dated {day}",
                            "values": {"project_id": pid, "date": day, "role": role, "document_type": "Completion Certificate"}})
    r = {"attributes": [{"n": i, "text": a, "core": True, "options": []} for i, a in enumerate(attrs, 1)], "projects": out}
    return X.assess(text, r, b, window=window, bid_date=BID, years_n=X.required_years(text), proof=None, alts=None, kind=kind, unchecked=unchecked)


def test_counts_of_any_kind_of_client_are_counted():
    one = ("P1", "Nadi Municipal Corporation", "water billing software implemented and completed", [("2023-02-01", "document")])
    two = ("P2", "Parvat Municipal Corporation", "water billing software implemented and completed", [("2023-03-01", "document")])
    text = "The bidder should have implemented water billing software in at least 2 (Two) Municipal Corporations"
    assert _judged(text, one)["verdict"] == PARTIAL and _judged(text, one, two)["verdict"] == MEETS


def test_the_total_of_a_contract_does_not_show_the_value_of_one_component():
    text = "one engagement of a value of not less than Rs. 10 Lakhs for the drone survey component"
    whole = ("P1", "Bhumi Board", "land records work with drone survey completed; total contract value Rs. 5,00,00,000", [("2024-02-01", "document")])
    own = ("P1", "Bhumi Board", "land records completed; drone survey: Rs. 25,00,000", [("2024-02-01", "document")])
    a = ("Drone survey", "Value of the drone survey at least Rs. 10 Lakhs")
    r = _judged(text, whole, attrs=a, shows=(1, 2))
    assert r["verdict"] == PARTIAL and "whole contract" in r["explanation"] and _judged(text, own, attrs=a, shows=(1, 2))["verdict"] == MEETS


def test_an_order_received_in_a_period_is_placed_by_its_own_date():
    text = "The bidder should have received at least one order for ticketing software during the past 7 years"
    old = ("P1", "Bus Corporation", "ticketing software order", [("2014-01-01", "award"), ("2020-12-14", "document")])
    new = ("P2", "Ferry Board", "ticketing software order", [("2021-03-01", "award")])
    w = date(2018, 10, 1)
    r = _judged(text, old, kind="orders", window=w)
    assert r["verdict"] == UTV and "before the period" in r["explanation"]
    assert _judged(text, new, kind="orders", window=w)["verdict"] == MEETS
    undated = ("P3", "Rail Board", "ticketing software order", [("2021-03-01", "document")])
    r = _judged(text, undated, kind="orders", window=w)
    assert r["verdict"] == PARTIAL and "date of its order is not shown" in r["explanation"]


def test_what_was_not_checked_lowers_a_meets_and_is_named():
    p = ("P1", "Bus Corporation", "ticketing software implemented and completed", [("2023-02-01", "document")])
    r = _judged("should have implemented ticketing software", p, unchecked=("the second reading",))
    assert r["verdict"] == PARTIAL and "Not checked: the second reading" in r["explanation"] and "not checked: the second reading" in r["needs_review"]
    assert _judged("should have implemented ticketing software", p)["verdict"] == MEETS


@pytest.mark.parametrize("text, scope", [
    ("average annual turnover of Rs. 5.00 Crores in the last three years, namely FY 2022-23, FY 2023-24 and FY 2024-25, from Printing Services, including design", "Printing Services"),
    ("Profit-making for any 2 out of 3 financial years (2022-23, 2023-24 & 2024-25) from the India operations. PAT counts", "Indian operations"),
    ("turnover of Rs. 25 Crore in toll collection in the last three years", "toll collection"), ("average annual cloud turnover of Rs. 5 Crore", "cloud"),
    ("average annual turnover of Rs. 25 Crore in the last three financial years from 2022-23 to 2024-25", None), ("turnover from all sources of Rs. 5 Crore", None),
    ("turnover of Rs. 5 Crore. Certificate from Practicing Chartered Accountant", None), ("be profit-making in all three years", None),
    ("turnover of Rs. 25 Crore in each of the last three years", None)])
def test_where_the_money_must_come_from(text, scope):
    assert C.money_scope(text) == scope


@pytest.mark.parametrize("text, field", [
    ("shall be in the business of toll collection, for the last three (3) years", "toll collection"), ("in existence (in the printing sector) for at least 5 years", "printing"),
    ("at least 10 years of experience in rail signalling.", "rail signalling"),
    ("in operation for at least three (3) years in Dredging and Survey Services, including ports, as on the last date", "Dredging and Survey Services"),
    ("in operation for at least 5 years in India", None), ("minimum of 2 years of establishment", None), ("for a period of 5 years as on the date of issue", None),
    ("should be in business for last 10 years as on March 2024", None), ("operating in India for at least 5 years", None), ("in existence for not less than five years", None)])
def test_the_line_of_work_years_are_asked_in(text, field):
    assert C.field_of_years(text) == field


def test_the_age_of_the_company_does_not_show_years_in_a_line_of_work(tmp_path):
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    p = C.field_years_part(ctx, {"id": "A", "requirement": "in the business of toll collection for the last three years"}, EvidenceBag("A"))
    assert p["verdict"] == UTV and "not checked" in p["explanation"]
    assert C.field_years_part(ctx, {"id": "A", "requirement": "in business for the last three years"}, EvidenceBag("A")) is None


@pytest.mark.parametrize("text, kind", [
    ("at least 50 technically qualified employees on payroll", "technically qualified employees"), ("minimum 200 IT Professionals", "IT Professionals"),
    ("at least 100 permanent employees on its rolls", None), ("minimum 100 employees, including technical and support personnel, on its payroll", None)])
def test_the_kind_of_staff_asked(text, kind):
    assert (C.staff_kind(text) or "").lower() == (kind or "").lower()


@pytest.mark.parametrize("text, verdict", [
    ("The bidder should have an office in Maharashtra.", MEETS), ("The bidder should have its own data centre in India.", PARTIAL),
    ("The bidder should have offices in at least 5 States in India.", PARTIAL), ("The bidder should have an office in Maharashtra and an office in Gujarat.", PARTIAL),
    ("The bidder should have an office in Maharashtra or Gujarat.", MEETS), ("The bidder should have a support centre in Maharashtra.", PARTIAL)])
def test_a_registered_address_shows_an_office_and_nothing_more(tmp_path, text, verdict):
    assert C.check_local_presence(_ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES), {"id": "A", "requirement": text}, EvidenceBag("A"))["verdict"] == verdict


def test_certificate_lists_levels_and_amounts():
    fams = lambda t: [f for f, _, _ in C._required_certs({"requirement": t})]  # noqa: E731
    assert fams("ISO 9001:2015, 27001:2022 and 22301:2019 certificates") == ["9001", "27001", "22301"]
    assert fams("ISO 9001:2015 valid in 2024 and 2025") == ["9001"]
    assert C.iso_alternatives("ISO 9001:2015 and ISO 22301 or ISO 14001 certificates") == {"22301", "14001"}
    assert C._required_cmmi({"requirement": "CMMI Level V certification"}) == 5 and C._required_cmmi({"requirement": "CMMI Level III or above"}) == 3
    assert P.required_amount_inr("net worth of at least Rs. 100,00,00,000/-", None) == 1e9 and P.required_amount_inr("net worth of 100 Cr. as on 31.03.2025", None) == 1e9
    assert P.required_amount_inr("positive net worth in the last 3 years", None) is None


def test_two_versions_that_differ_in_a_day_are_judged_on_each_day():
    own = "in operation for at least 5 years as of the date of issue of this RFP."
    issue = "The cover (p.1) states 'Date: 27th May 2026', but Section 1.1 (p.6) states 'Date of Issue 01.07.2026'."
    assert V.by_date(own, issue) == ["in operation for at least 5 years as on 27.05.2026.", "in operation for at least 5 years as on 01.07.2026."]
    assert V.by_date("valid on 27.05.2026", issue) == ["valid on 01.07.2026"]
    assert V.by_date("five banks", issue) == [] and V.by_date(own, "p.1 says 3 banks, p.6 says 20 banks") == []


def test_an_unanswered_question_about_the_period_is_no_answer():
    class _LLM:
        enabled = True

        def json_call(self, *a, **k):
            return None
    ctx = type("C", (), {"llm": _LLM(), "bid_date": BID})()
    per = X.ask_window(ctx, {"id": "A"}, "work executed after 1 April 2021")
    assert per["start"] is None and "gave no answer" in per["problem"]


def test_years_behind_a_bracket_are_asked_of_the_company_and_of_its_line_of_work():
    text = "The Bidder must be in existence (in the printing sector) for a period of at least 5 years and must be a registered company"
    assert "years_in_business" in C.routed_types({"requirement": text}, ["legal_entity"]) and C.field_of_years(text) == "printing"
    assert "years_in_business" not in C.routed_types({"requirement": "must be a registered company (2 copies)"}, ["legal_entity"])


def test_a_clients_dated_paper_shows_the_years_and_a_doubtful_scan_is_passed_over(monkeypatch):
    texts = {"a": "WORK ORDER\nDevelopment of booking software, sheet 753\nDate: 05.02.2016", "b": "WORK ORDER\nDevelopment of ferry software\nDate: 07.03.2015"}

    class _C:
        bid_date = BID

        def projects(self):
            return [{"client": "Ferry Board", "documents": [{"id": i, "document_type": "Work Order", "document_date": d} for i, d in (("a", "2016-02-05"), ("b", "2015-03-07"))]}]

        def doc(self, i, pages=None, max_chars=0):
            return {"_id": i, "file_name": f"{i}.pdf", "document_type": "Work Order"}, {1: texts[i]}

        def template_scan(self, i):
            return {"level": "clean"}
    bag = EvidenceBag("A")
    real = bag.add_quote

    def add(meta, *a, **k):
        got = real(meta, *a, **k)
        if meta["_id"] == "a":
            next(e for e in bag.items if e["id"] == got)["doubtful"] = [{"value": "753", "other": "758"}]
        return got
    monkeypatch.setattr(bag, "add_quote", add)
    p = C.field_years_part(_C(), {"id": "A", "requirement": "in the business of software development for the last five years"}, bag)
    assert p["verdict"] == MEETS and "b.pdf" in p["explanation"]


def _attrs(*texts):
    return [{"n": n, "text": t, "core": True} for n, t in enumerate(texts, 1)]


@pytest.mark.parametrize("line, kept", [
    ("Work orders from Harbour Trust boards", True), ("With a warranty period of three years", True), ("Work order management module", True),
    ("Finished within the original time frame without penalty", True), ("Minimum 5 years of experience in ferry ticketing", False), ("Copy of work order", False),
    ("Implementation completed within the last 2 years", False)])
def test_code_takes_over_only_a_condition_it_checks_wholly(line, kept):
    got = X.parse_attributes(_attrs("Ferry ticketing software", line))
    assert [a["n"] for a in got] == ([1, 2] if kept else [1])


@pytest.mark.parametrize("line, shows, verdict", [
    ("At least two projects for Harbour Trust boards", (1,), PARTIAL), ("At least two projects for Harbour Trust boards", (1, 2), MEETS), ("Minimum of two projects", (1,), MEETS)])
def test_the_count_is_codes_and_for_whom_is_the_judges(line, shows, verdict):
    p = [(f"P{n}", f"Client {n}", "ferry ticketing software implemented and completed", [("2023-02-01", "document")]) for n in (1, 2)]
    text = "should have completed at least two ferry ticketing projects for Harbour Trust boards"
    assert _judged(text, *p, attrs=("Ferry ticketing software", line), shows=shows)["verdict"] == verdict


@pytest.mark.parametrize("line, shows, verdict", [
    ("Online fee collection module", (1,), UTV), ("Another project of Rs. 5 crore", (1,), UTV), ("Project value of at least Rs. 1 crore", (1,), MEETS)])
def test_a_large_contract_shows_no_other_condition(line, shows, verdict):
    p = ("P1", "Harbour Trust", "ferry ticketing software implemented and completed, order value Rs. 2,10,00,000", [("2023-02-01", "document")])
    text = "one ferry ticketing project of value not less than Rs. 1 crore"
    assert _judged(text, p, attrs=("Ferry ticketing software", line), shows=shows)["verdict"] == verdict


@pytest.mark.parametrize("role, title, holds", [
    ("Information Security Expert", "SECURITY GUARD", False), ("Information Security Expert", "INFORMATION SECURITY ANALYST", True), ("Java Developer", "PHP DEVELOPER TRAINEE", False),
    ("Java Developer", "SR. JAVA DEVELOPER", True), ("Software Developer", "DEVELOPER", True), ("IT professionals / software developers", "SOFTWARE DEVELOPER", True),
    ("Development Lead - Finance module", "DEVELOPER", True), ("Database Administrator", "DBA", True), ("QA Engineer", "SOFTWARE TESTER", True)])
def test_a_designation_must_say_the_whole_role(role, title, holds):
    assert C._holds_role(role, title) is holds


def test_a_product_name_stands_together():
    assert not C._named_together({"contract", "management"}, "Title of the work: CONTRACT LABOUR MANAGEMENT SOFTWARE")
    assert C._named_together({"core", "banking"}, "Title of the work: E-BANKER CORE BANKING SOLUTION")
