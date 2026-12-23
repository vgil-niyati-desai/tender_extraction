"""Two short questions to the fast model: code finds the candidates and checks the answers; without a model the rules remain."""
import types
from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify import services as SV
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


@pytest.mark.parametrize("answer, warned", [
    ({"remarks": [{"n": 1, "two_versions": True, "one_place": "office on the bid date", "other_place": "office after award"}]}, True),
    ({"remarks": [{"n": 1, "two_versions": False, "one_place": "a", "other_place": "b"}]}, False),
    ({"remarks": [{"n": 1, "two_versions": True, "one_place": "same", "other_place": "Same"}]}, False),   # no two versions given
    ({"remarks": [{"n": 4, "two_versions": True, "one_place": "a", "other_place": "b"}]}, False),         # no such remark
    (None, False),
])
def test_two_versions(answer, warned):
    v = {"verdict": "Meets", "explanation": "e"}
    C.carry_variants(ROW, v, REMARK, types.SimpleNamespace(llm=LLM(answer)))
    assert v["verdict"] == "Meets" and ("WARNING" in v["explanation"]) is warned


def test_no_question_without_a_remark_on_this_row():
    llm = LLM({"remarks": []})
    C.carry_variants(ROW, {"verdict": "Meets"}, [{"quote": "Average turnover of Rs 5 crore in three years", "issue": "x"}], types.SimpleNamespace(llm=llm))
    assert llm.asked == []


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
