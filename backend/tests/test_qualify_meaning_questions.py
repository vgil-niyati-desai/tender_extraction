"""Two short questions to the fast model: code finds the candidates and checks the answers; without a model the rules remain."""
import types
from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify import services as SV
from backend.app.qualify import versions as V
from backend.app.qualify.context import Ctx, EvidenceBag

from backend.tests.test_qualify_services import LETTER, PMS


class LLM:
    def __init__(self, answer, enabled=True):
        self.answer, self.enabled, self.asked = answer, enabled, []

    def json_call(self, purpose, system, user, **_):
        self.asked.append(purpose)
        return self.answer


ROW = {"id": "A", "requirement": "The bidder must have a local office in the district on the bid date."}
REMARK = [{"quote": "Local office in the district is mandatory on the bid date", "issue": "Condition 14 lets the bidder open the office after award."}]


class Two:
    """Answers the two questions of versions.py."""
    enabled = True

    def __init__(self, remarks, other=None):
        self.remarks, self.other, self.asked = remarks, other, []

    def json_call(self, purpose, system, user, **_):
        self.asked.append(purpose)
        return self.remarks if purpose == "two_versions" else {"other_condition": self.other}


YES = {"remarks": [{"n": 1, "two_versions": True, "one_place": "office on the bid date", "other_place": "office after award"}]}
OTHER = "The bidder must open the local office in the district after award."


def versions(remarks, other=None, own="Meets", second="Unable to Verify", seen=True, ambiguities=REMARK):
    """own / second: what the checks answer for the row's text and for the other version; seen: they notice the difference."""
    def judge(c):
        mine = c["requirement"] == ROW["requirement"]
        v = own if mine or not seen else second
        return {"verdict": v, "basis": "evidence", "requirement": c["requirement"], "explanation": "e", "check_types": ["local_presence"],
                "parts": [{"part": "Office" if mine or not seen else "Office after award", "verdict": v, "explanation": "x"}], "review_reasons": ["r"], "actions": []}
    llm = Two(remarks, other)
    return V.judge_versions(types.SimpleNamespace(llm=llm, ambiguities=ambiguities), ROW, judge), llm.asked


@pytest.mark.parametrize("own, second, expected", [
    ("Meets", "Does Not Meet", "Unable to Verify"), ("Meets", "Unable to Verify", "Unable to Verify"), ("Meets", "Meets", "Meets"),
    ("Partially Meets", "Meets", "Partially Meets"), ("Does Not Meet", "Meets", "Unable to Verify"),
])
def test_the_stricter_version_governs(own, second, expected):
    v, _ = versions(YES, OTHER, own, second)
    assert v["verdict"] == expected and v["requirement"] == ROW["requirement"] and v["needs_review"]
    assert own in v["explanation"] and "after award" in v["explanation"] and V.ASK_AUTHORITY in v["actions"]


@pytest.mark.parametrize("other, seen", [
    (None, True),                                                               # the other version is not known
    ("The bidder must have a local office in Lakeside City on the bid date.", True),   # a word the remark does not have
    (OTHER, False),                                                             # the checks do not see the difference
])
def test_an_uncertain_other_version_is_never_a_meets(other, seen):
    for own in ("Meets", "Partially Meets"):
        assert versions(YES, other, own, seen=seen)[0]["verdict"] == "Unable to Verify"
    assert versions(YES, other, "Does Not Meet", seen=seen)[0]["verdict"] == "Does Not Meet"


@pytest.mark.parametrize("answer", [
    {"remarks": [{"n": 1, "two_versions": False, "one_place": "a", "other_place": "b"}]},
    {"remarks": [{"n": 1, "two_versions": True, "one_place": "same", "other_place": "Same"}]},
    {"remarks": [{"n": 4, "two_versions": True, "one_place": "a", "other_place": "b"}]}, None])
def test_one_version_leaves_the_row_as_it_is(answer):
    v, asked = versions(answer, OTHER)
    assert v["verdict"] == "Meets" and "WARNING" not in v["explanation"] and asked == ["two_versions"]


def test_no_question_without_a_remark_on_this_row():
    assert versions(YES, OTHER, ambiguities=[{"quote": "Average turnover of Rs 5 crore in three years", "issue": "x"}])[1] == []


def provider(req, answer, enabled=True, types_=("other",)):
    ctx = Ctx(PMS(LETTER), LLM(answer, enabled), date(2026, 3, 11), {})
    ctx.identity["legal_name"] = "LAKESIDE SYSTEMS LIMITED"
    return SV.other_provider_parts(ctx, {"id": "A", "requirement": req, "check_types": list(types_)}, EvidenceBag("A")), ctx.llm.asked


SOLE = "Gateway: the bidder must be its sole developer."


def test_a_demand_in_other_words_is_read_by_the_model():
    parts, asked = provider(SOLE, {"own_product_only": True, "words": "the bidder must be its sole developer"})
    assert len(parts) == 1 and "Northwind" in parts[0]["explanation"] and asked == ["own_product"]


@pytest.mark.parametrize("req, answer, enabled, types_", [
    (SOLE, {"own_product_only": True, "words": "words that are not in the row"}, True, ("other",)),
    (SOLE, {"own_product_only": False, "words": ""}, True, ("other",)),
    (SOLE, None, True, ("other",)),
    (SOLE, {"own_product_only": True, "words": "the bidder must be its sole developer"}, False, ("other",)),
    (SOLE, {"own_product_only": True, "words": "the bidder must be its sole developer"}, True, ("similar_experience",)),
])
def test_must_not_warn(req, answer, enabled, types_):
    assert provider(req, answer, enabled, types_)[0] == []


def test_the_demand_may_follow_the_sentence_that_names_the_product():
    req = "The gateway is offered by the bidder as sole developer. Products taken from partners are not eligible."
    assert len(provider(req, {"own_product_only": True, "words": "Products taken from partners are not eligible"})[0]) == 1


def test_the_demand_must_be_about_the_product_the_paper_names():
    req = "The billing software must be built and owned by the bidder. It is interfaced with the gateway of the board."
    assert provider(req, {"own_product_only": True, "words": "must be built and owned by the bidder"})[0] == []


@pytest.mark.parametrize("quote, issue", [
    ("Local office in the district is mandatory on the bid date", "The security deposit is Rs 2 lakh in the notice and Rs 3 lakh in the form."),
    ("Local office in the district is mandatory on the bid date", "The marks table gives 5 marks for an office opened after award."),
])
def test_remarks_on_another_matter_or_on_marks_are_not_linked(quote, issue):
    assert C.linked_remarks(ROW, [{"quote": quote, "issue": issue}]) == []


def test_the_model_is_not_asked_when_no_paper_names_the_product():
    assert provider("Printer: the bidder must be its sole developer.", {"own_product_only": True, "words": "x"}) == ([], [])
