"""The requirement split: every asked thing carries mode (any | all), scope (project | bidder) and check (judge |
code); a requirement may hold several option lists, each tied to its own attribute.

Covered: (1) the interface fields and their defaults; (2) things JOINED by 'and' are each asked, and with
scope=bidder each may be shown by a different project, while one-project wordings keep the one-project reading;
(3) 'N years of professional practice (or equivalent experience)' is code-checked, its 'or' is no work alternative,
and the 'particularly in A, B, C and D' list is its own mode=all list; plus a frozen replay of two saved rows."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from backend.app.qualify import experience as X
from backend.app.qualify.alternatives import joined_lists, requirement_lists, split_alternatives
from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import assess, code_checked_attributes, parse_attributes, required_years
from backend.app.qualify.policy import MEETS, PARTIAL, UTV

BID = date(2026, 3, 11)
FIXTURE = Path(__file__).parent / "fixtures" / "qualify" / "frozen_requirement_split.json"


def _bag(rows):
    """rows: (project id, document type, [quotes], 'YYYY-MM-DD')."""
    bag, ids = EvidenceBag("X"), {}
    for pid, doc_type, quotes, dated in rows:
        meta = {"_id": f"d-{pid}", "file_name": f"{pid}.pdf", "document_type": doc_type}
        stamp = f"Dated- {dated[8:10]}.{dated[5:7]}.{dated[0:4]}"
        page = "\n".join(quotes + [stamp])
        ids[pid] = [bag.add_quote(meta, {1: page}, q, page=1, extracted_by="llm", fact=q, supports="w",
                                  values={"project_id": pid}) for q in quotes]
        bag.add_quote(meta, {1: page}, stamp, page=1, extracted_by="pattern", fact="date", supports="dates",
                      values={"project_id": pid, "date": dated, "role": "award", "document_type": doc_type})
    return bag, ids


def _project(name, ids, shows, options_shown=None, work_type="same", client_type="govt"):
    return {"project": name, "evidence_ids": ids, "work_type": work_type, "client_type": client_type,
            "shows": shows, "missing": [], "options_shown": options_shown or {}, "reason": "ok"}


def _assess(text, attrs, projects, bag, alts=None, years_n=None, proof=None):
    return assess(text, {"attributes": attrs, "projects": projects}, bag, window=None, bid_date=BID,
                  years_n=years_n, proof=proof, alts=alts)


# ---------------------------------------------------------------- 1. the interface fields

def test_every_attribute_carries_mode_scope_check_with_todays_defaults():
    attrs = parse_attributes([{"n": 1, "text": "Core banking software", "core": True},
                              {"n": 2, "text": "Client type", "core": True, "options": ["bank", "society"]}])
    assert [(a["mode"], a["scope"], a["check"]) for a in attrs] == [("any", "project", "judge")] * 2


@pytest.mark.parametrize("text", [
    "Minimum 5 years of professional practice or equivalent experience",
    "5 years' professional practice",
    "At least ten (10) years of practice in software development",
    "Professional practice of not less than 7 years",
])
def test_years_of_professional_practice_is_code_checked_never_a_project_attribute(text):
    raw = [{"n": 1, "text": "Web portal development", "core": True}, {"n": 2, "text": text, "core": True}]
    assert [a["n"] for a in parse_attributes(raw)] == [1]
    got = code_checked_attributes(raw)
    assert [(a["n"], a["scope"], a["check"]) for a in got] == [(2, "bidder", "code")]


@pytest.mark.parametrize("text", [
    "Adherence to industry best practices in software engineering",
    "Medical practice management software for hospitals",
    "Implementation of a legal practice portal",
])
def test_practice_without_years_stays_an_attribute(text):
    assert [a["text"] for a in parse_attributes([{"n": 1, "text": text, "core": True}])] == [text]
    assert code_checked_attributes([{"n": 1, "text": text}]) == []


@pytest.mark.parametrize("text,years", [
    ("with a minimum of 5 years of professional practice or equivalent experience", 5),
    ("The consultant shall have 10 years' professional practice.", 10),
    ("Minimum eight (8) years of experience in software development", 8),   # unchanged wording
    ("three years of relevant experience in ERP", 3),                         # unchanged wording
    ("practice management software for 5 hospitals", None),
])
def test_required_years_reads_professional_practice(text, years):
    assert required_years(text) == years


# ---------------------------------------------------------------- 3(b). the wrong 'or' list and the 'and' list

TG_TEXT = ("The agency shall have similar works experience in development of software projects particularly in online "
           "registrations, web portal design, Chatbot and WhatsApp bot applications to the Government / Semi Government "
           "/ PSUs with a minimum of 5 years of professional practice or equivalent experience.")
WRONG_OR = {"phrase": "5 years of professional practice or equivalent experience",
            "options": ["5 years of professional practice", "equivalent experience"], "source": "llm"}


class _NoLLM:
    enabled = True

    def json_call(self, *a, **k):
        raise AssertionError("the years 'or' is no alternative: the LLM must not be asked to split it")


class _LLMReturns:
    enabled = True

    def __init__(self, res):
        self.res = res

    def json_call(self, *a, **k):
        return self.res


@pytest.mark.parametrize("text", [
    TG_TEXT,
    "Experience in portal development for State Government bodies, having at least 5 years of experience or "
    "equivalent practice.",
    "The firm must have web development experience with minimum 3 years professional practice or equivalent "
    "industry experience.",
])
def test_years_or_phrase_is_no_alternative_of_the_work(text):
    assert split_alternatives(text, _NoLLM()) is None


def test_a_code_checked_or_list_from_the_llm_is_dropped():
    llm = _LLMReturns({"phrase": "a practice of 5 years or equivalent experience",
                       "options": ["practice of 5 years", "equivalent experience"]})
    assert split_alternatives("Web portals for government with a practice of 5 years or equivalent experience",
                              llm) is None


def test_a_real_or_list_is_still_split():  # must not change
    got = split_alternatives("websites for autonomous educational institutes, colleges, or companies in five years")
    assert got["options"] == ["autonomous educational institutes", "colleges", "companies in five years"]
    assert requirement_lists("websites", got)[0]["options"] == got["options"]


def test_the_and_list_is_its_own_list_and_the_wrong_or_list_is_not_kept():
    lists = requirement_lists(TG_TEXT, WRONG_OR)
    assert [(x["mode"], x["scope"], x["options"]) for x in lists] == [
        ("all", "bidder", ["online registrations", "web portal design", "Chatbot", "WhatsApp bot applications"])]


@pytest.mark.parametrize("text,items", [
    ("Experience in Data Migration and Regulatory Reporting.", ["Data Migration", "Regulatory Reporting"]),
    ("The bidder should have experience in data migration, RBI regulatory returns and ATM switch integration.",
     ["data migration", "RBI regulatory returns", "ATM switch integration"]),
    ("Bidder must possess expertise in GIS mapping and drone surveys.", ["GIS mapping", "drone surveys"]),
    ("Bidder must have experience with GIS mapping and drone surveys.", ["GIS mapping", "drone surveys"]),
    ("The agency should have experience particularly in e-procurement and e-auction platforms for State bodies.",
     ["e-procurement", "e-auction platforms"]),
])
def test_things_joined_by_and_are_each_asked_of_the_bidder(text, items):
    got = joined_lists(text)
    assert [(x["mode"], x["scope"], x["options"]) for x in got] == [("all", "bidder", items)]


@pytest.mark.parametrize("text,items", [
    ("involving design, development and implementation of workflow-based which involves any of the functionality "
     "application / approval/licensing/inspection/affiliation systems.",
     ["functionality application", "approval", "licensing", "inspection", "affiliation systems"]),
    ("Experience of payroll systems with any of Payroll / HR modules.", ["Payroll", "HR modules"]),
    ("Implemented a land records system covering mutation / registration / survey / map digitisation.",
     ["mutation", "registration", "survey", "map digitisation"]),
    ("Experience in development of portals like Aadhaar seeding, e-KYC and DigiLocker.",
     ["Aadhaar seeding", "e-KYC", "DigiLocker"]),
])
def test_slash_lists_any_of_and_examples_are_mode_any(text, items):
    got = [x for x in joined_lists(text) if x["options"] == items]
    assert got and got[0]["mode"] == "any"


@pytest.mark.parametrize("text", [
    "experience in design, development and implementation of ERP",
    "The bidder should have experience in developing and implementing ERP solutions for at least 5 years.",
    "The bidder must have experience in cloud deployment and management.",
    "Experience in providing services to Government and PSUs.",
    "Bidder should have experience of hosting/O&M of cloud-enabled applications on MeitY empanelled cloud.",
    "The Bidder shall have 20 or more branches and 5 or more ATMs.",
])
def test_activities_clients_and_two_part_slashes_are_no_list(text):
    assert joined_lists(text) == []


# ---------------------------------------------------------------- 2. one-project wordings keep scope=project

# real wordings of saved rubrics (development tenders): their 'and' / '&' binds the work of ONE project
ONE_PROJECT_REAL = [
    "Similar Projects: At least one project in the last five financial years for any Central/State Government, PSU, "
    "University or Statutory Body, each of value not less than Rs. 250 Lakhs, involving design, development and "
    "implementation of workflow-based which involves any of the functionality application / approval/licensing/"
    "inspection/affiliation systems.",
    "The bidder should have a minimum of ten (10) years of experience in the development, implementation, and "
    "maintenance of Core Banking Software (CBS) solutions for Cooperative Banks/Societies in India.",
    "The bidder firm should have similar experience in development and implementation (completed/Ongoing) of "
    "IT/ITES/Software Solution for State Government/Central Government /Public Sector Undertaking (PSU) or their "
    "agencies having a project fee at least INR 2 Crores in the last 5 Years.",
    "The bidder should have prior experience of the Implementation & management of CSOC for at least Three (3) "
    "State/District Co-operative Banks in India in the last 5 years.",
    "Experience in Mobile App Based Add-on integrated with COTS ERP (enclose WDC from the concerned client/company).",
    "The bidder should have successfully implemented and maintained cloud-based CBS installations for a minimum of "
    "fifty (50) Co-operative Banks/Societies in Kerala.",
    "Bidder must have successfully executed at least Two full scale ERP Projects (including cloud-based ERP "
    "implementation) in last 5 years having 20+ users",
]
# the forms named in the interface, reworded
ONE_PROJECT_FORMS = [
    ("Experience of a project comprising core banking and ATM switch.", ["core banking", "ATM switch"]),
    ("The bidder should have executed a similar project including mobile banking and UPI integration.",
     ["mobile banking", "UPI integration"]),
    ("At least one project of core banking with ATM switch and UPI.", ["ATM switch", "UPI"]),
    ("Implementation of CBS along with ATM switch and mobile banking.", ["ATM switch", "mobile banking"]),
    ("implemented ERP including finance, HR and payroll modules for a Government body",
     ["finance", "HR", "payroll modules"]),
]


@pytest.mark.parametrize("text", ONE_PROJECT_REAL)
def test_real_one_project_wordings_get_no_bidder_list(text):
    assert not [x for x in joined_lists(text) if x["scope"] == "bidder"]


@pytest.mark.parametrize("text", ONE_PROJECT_REAL)
def test_real_one_project_wordings_keep_every_attribute_in_one_project(text):
    # the judge read two attributes; each project shows one: no project shows the work asked, as before
    bag, ids = _bag([("p1", "Completion Certificate", ["first part of the work done"], "2024-05-01"),
                     ("p2", "Completion Certificate", ["second part of the work done"], "2024-06-01")])
    attrs = [{"n": 1, "text": "Development", "core": True}, {"n": 2, "text": "Implementation and maintenance",
                                                             "core": True}]
    res = _assess(text, attrs, [_project("P1", ids["p1"], [1]), _project("P2", ids["p2"], [2])], bag)
    assert res["verdict"] == UTV
    assert all(a["scope"] == "project" for a in res["attributes"])


@pytest.mark.parametrize("text,items", ONE_PROJECT_FORMS)
def test_one_project_forms_are_scope_project(text, items):
    got = [x for x in joined_lists(text) if x["options"] == items]
    assert got and got[0]["scope"] == "project" and got[0]["mode"] == "all"


@pytest.mark.parametrize("text,items", ONE_PROJECT_FORMS[:4])
def test_one_project_list_must_be_shown_by_one_project(text, items):
    bag, ids = _bag([("p1", "Completion Certificate", [f"implemented {items[0]} for the bank"], "2024-05-01"),
                     ("p2", "Completion Certificate", [f"implemented {items[1]} for the bank"], "2024-06-01"),
                     ("p3", "Completion Certificate", [f"implemented {items[0]} and {items[1]} for the bank"],
                      "2024-07-01")])
    attrs = [{"n": 1, "text": "Banking system with " + " and ".join(items), "core": True, "options": items}]
    one = lambda i: {"option": items[i], "quoted_as": items[i]}  # noqa: E731
    split = [_project("P1", ids["p1"], [1], {"1": [one(0)]}), _project("P2", ids["p2"], [1], {"1": [one(1)]})]
    res = _assess(text, attrs, split, bag)
    assert res["verdict"] == UTV  # each project shows one part: the project asked is not shown
    assert "each one is asked of the same project" in " ".join(c for a in res["assessments"] for c in a["caveats"])
    both = split + [_project("P3", ids["p3"], [1], {"1": [one(0), one(1)]})]
    assert _assess(text, attrs, both, bag)["verdict"] == MEETS


# ---------------------------------------------------------------- 2. mode=all across projects (scope=bidder)

AB_TEXTS = ["Experience in Data Migration and Regulatory Reporting.",
            "Bidder must possess expertise in data migration and regulatory reporting to RBI."]


def _ab(text, p1_doc="Completion Certificate", p2_doc="Completion Certificate", p2_shows=(2,)):
    bag, ids = _bag([("p1", p1_doc, ["legacy data migration to the new CBS completed"], "2024-05-01"),
                     ("p2", p2_doc, ["RBI returns and regulatory reports generated from CBS"], "2024-06-01")])
    attrs = [{"n": 1, "text": "Data Migration", "core": True}, {"n": 2, "text": "Regulatory Reporting", "core": True}]
    return _assess(text, attrs, [_project("Bank A CBS", ids["p1"], [1]),
                                 _project("Bank B CBS", ids["p2"], list(p2_shows))], bag)


@pytest.mark.parametrize("text", AB_TEXTS)
def test_each_fact_may_be_shown_by_a_different_project(text):
    res = _ab(text)
    assert res["verdict"] == MEETS
    assert [(a["n"], a["scope"]) for a in res["attributes"]] == [(1, "bidder"), (2, "bidder")]


@pytest.mark.parametrize("text", AB_TEXTS)
def test_a_fact_resting_on_award_papers_only_is_partially_meets(text):
    res = _ab(text, p2_doc="Work Order")
    assert res["verdict"] == PARTIAL
    assert any("shown only by a close project" in g and "regulatory reporting" in g.lower() for g in res["gaps"])


@pytest.mark.parametrize("text", AB_TEXTS)
def test_a_fact_no_project_shows_is_named_and_holds_partially_meets(text):
    res = _ab(text, p2_shows=())
    assert res["verdict"] == PARTIAL
    assert any(g.lower().startswith("not shown by any project: regulatory reporting") for g in res["gaps"])


def test_nothing_shown_stays_unable_to_verify():
    bag, ids = _bag([("p1", "Completion Certificate", ["an HR payroll system"], "2024-05-01")])
    attrs = [{"n": 1, "text": "Data Migration", "core": True}, {"n": 2, "text": "Regulatory Reporting", "core": True}]
    res = _assess(AB_TEXTS[0], attrs, [_project("Payroll", ids["p1"], [])], bag)
    assert res["verdict"] == UTV and "Regulatory Reporting" in res["explanation"]


def test_the_same_facts_asked_of_one_project_keep_the_one_project_reading():
    res = _ab("The bidder should have executed one project comprising data migration and regulatory reporting.")
    assert res["verdict"] == UTV


def test_an_attribute_that_holds_both_facts_is_left_to_the_judge():  # one attribute 'A and B': no split possible
    bag, ids = _bag([("p1", "Completion Certificate", ["legacy data migration to the new CBS completed"],
                      "2024-05-01")])
    attrs = [{"n": 1, "text": "Data Migration and Regulatory Reporting", "core": True}]
    res = _assess(AB_TEXTS[0], attrs, [_project("Bank A", ids["p1"], [])], bag)
    assert res["verdict"] == UTV and res["attributes"][0]["scope"] == "project"


# ---------------------------------------------------------------- 3. both split faults together

TG_ATTRS = [{"n": 1, "text": "Development of software projects (web portal, online registration, chatbot, or "
                             "WhatsApp bot)", "core": True,
             "options": ["Web portal design/development", "Online registration system", "Chatbot application",
                         "WhatsApp bot application"]},
            {"n": 2, "text": "Client type: Government / Semi Government / PSUs", "core": True, "options": []},
            {"n": 3, "text": "Minimum 5 years of professional practice or equivalent experience", "core": True,
             "options": ["5 years of professional practice", "equivalent experience"]}]


def _tg(shown_by_p2):
    bag, ids = _bag([("p1", "Completion Certificate", ["design and development of web portal",
                                                       "online registration system for workers"], "2019-05-01"),
                     ("p2", "Completion Certificate", ["chatbot application built", "WhatsApp bot application live"],
                      "2020-06-01")])
    opt = lambda o, q: {"option": o, "quoted_as": q}  # noqa: E731
    p1 = _project("Board portal", ids["p1"], [1, 2], {"1": [opt("Web portal design/development", "web portal"),
                                                            opt("Online registration system",
                                                                "online registration system")]})
    p2 = _project("Helpdesk bots", ids["p2"], [1, 2], {"1": [opt(o, q) for o, q in shown_by_p2]})
    return _assess(TG_TEXT, json.loads(json.dumps(TG_ATTRS)), [p1, p2], bag, alts=WRONG_OR,
                   years_n=required_years(TG_TEXT))


def test_chatbot_and_whatsapp_unproven_is_partially_meets_never_meets():
    res = _tg([])
    assert res["verdict"] == PARTIAL
    assert any("not shown by any project" in g and "Chatbot" in g and "WhatsApp" in g for g in res["gaps"])
    assert [a["n"] for a in res["code_checked"]] == [3]


def test_one_bot_unproven_is_still_partially_meets():
    res = _tg([("Chatbot application", "chatbot application")])
    assert res["verdict"] == PARTIAL and any("WhatsApp" in g for g in res["gaps"])


def test_all_four_shown_across_projects_meets():
    res = _tg([("Chatbot application", "chatbot application"), ("WhatsApp bot application", "WhatsApp bot application")])
    assert res["verdict"] == MEETS
    lst = res["requirement_lists"][0]
    assert (lst["mode"], lst["scope"], lst["tie"], lst["attribute"]) == ("all", "bidder", "options", 1)


# ---------------------------------------------------------------- 1. several option lists, each on its own attribute

def test_client_list_and_work_list_each_on_their_own_attribute():
    text = ("At least one project for any Central/State Government, PSU, University or Statutory Body, in the last five "
            "financial years, involving any of the functionality application / approval / licensing / "
            "inspection / affiliation systems.")
    alts = split_alternatives(text)
    assert alts["options"][-3:] == ["PSU", "University", "Statutory Body"]
    bag, ids = _bag([("p1", "Completion Certificate", ["licensing system for the Directorate of Marketing, "
                                                       "State Government"], "2024-05-01"),
                     ("p2", "Completion Certificate", ["payroll system for the State Government"], "2024-06-01")])
    attrs = [{"n": 1, "text": "Workflow system", "core": True,
              "options": ["approval system", "licensing system", "inspection system", "affiliation system"]},
             {"n": 2, "text": "Client type", "core": True,
              "options": ["Central/State Government", "PSU", "University", "Statutory Body"]}]
    client = {"option": "Central/State Government", "quoted_as": "State Government"}
    p1 = _project("Licensing", ids["p1"], [1, 2], {"1": [{"option": "licensing system", "quoted_as": "licensing "
                                                                                                       "system"}],
                                                   "2": [client]})
    p2 = _project("Payroll", ids["p2"], [1, 2], {"2": [client]})
    res = _assess(text, attrs, [p1, p2], bag, alts=alts)
    ties = {x["source"]: (x["tie"], x["attribute"]) for x in res["requirement_lists"]}
    assert ties == {"rule": ("options", 2), "rule_slash": ("options", 1)}
    assert {a["project"]: a["status"] for a in res["assessments"]} == {"Licensing": "match", "Payroll": "related"}
    assert res["verdict"] == MEETS


def test_a_single_or_list_still_goes_to_the_first_attribute_with_options():  # must not change
    alts = {"phrase": "ERP, LMS or HRMS", "options": ["ERP", "LMS", "HRMS"], "source": "rule"}
    attrs = [{"n": 1, "text": "Software", "core": True, "options": ["enterprise software"]},
             {"n": 2, "text": "Client", "core": True}]
    bag, ids = _bag([("p1", "Completion Certificate", ["ERP for the university"], "2024-05-01")])
    res = _assess("ERP, LMS or HRMS for a university", attrs,
                  [_project("ERP", ids["p1"], [1, 2], {"1": [{"option": "ERP", "quoted_as": "ERP"}]})], bag, alts=alts)
    assert res["assessments"][0]["alternatives_shown"] == ["ERP"] and res["verdict"] == MEETS


# ---------------------------------------------------------------- frozen replay of two saved rows

@pytest.mark.parametrize("key", ["and_list_on_work_attribute", "and_list_as_two_attributes"])
def test_frozen_replay_of_saved_readings(key):
    row = json.loads(FIXTURE.read_text())[key]
    bag = EvidenceBag("R")
    bag.items = row["evidence"]
    bid = date.fromisoformat(row["bid_date"])
    text = row["text"]
    r1, r2 = row["readings"]
    reading = X.merge_readings(r1, r2, bag)
    res = assess(text, reading, bag, window=None, bid_date=bid, years_n=required_years(text),
                 proof=row["evidence_required"], alts=row["alternatives"])
    assert row["saved_verdict"] == UTV  # the code before this change
    assert res["verdict"] == row["sheet"] == PARTIAL
    gaps = " ".join(res["gaps"])
    if key == "and_list_on_work_attribute":  # chatbot and WhatsApp bot asked by name, not proven
        assert "Chatbot" in gaps and "WhatsApp" in gaps
        assert [a["check"] for a in res["code_checked"]] == ["code"]
    else:  # data migration shown, regulatory reporting by no project
        assert "not shown by any project: Regulatory Reporting" in gaps


def test_an_ampersand_joins_the_words_of_one_item():
    from backend.app.qualify.alternatives import joined_lists
    got = joined_lists("ERP covering all major modules of Finance / PPC/ Production / QA & QC / Proc. & Inv. / Sales & Dist. (enclose copy).")
    assert got[0]["options"] == ["Finance", "PPC", "Production", "QA & QC", "Proc. & Inv", "Sales & Dist"]
    text = "at least five modules out of the listed modules: Financial Accounting and Control, Production Planning, Inventory, Sales"
    assert not any("Control" in x["options"] for x in joined_lists(text))
