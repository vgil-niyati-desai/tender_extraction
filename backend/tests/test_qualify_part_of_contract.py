"""The asked work as one duty of a larger contract counts, at most as Partially Meets."""
import types

import pytest

from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import JUDGE_SYSTEM, _duties, assess, merge_readings, with_duties


def bag():
    b = EvidenceBag("X")
    b.items.append({"id": "X/E1", "pms_doc_id": "d1", "file_name": "contract.pdf", "document_type": "Contract", "page": 8, "client": "Lakeside "
                    "Water Board", "project_title": "Billing system", "extracted_by": "llm", "quote_verified": True, "fact": "duty",
                    "quote": "The vendor shall set up a leak control room that watches all pumping stations", "values": {"project_id": "p1"}})
    return b


def reading(work_type, shows=(1,)):
    return {"attributes": [{"n": 1, "text": "Leak control room set up", "core": True, "options": []}],
            "projects": [{"project": "Billing system", "evidence_ids": ["X/E1"], "work_type": work_type, "client_type": "govt",
                          "shows": list(shows), "missing": [], "options_shown": {}, "reason": "clause 8"}]}


def judged(verdict, b=None):
    return assess("The bidder should have set up a leak control room", verdict, b or bag(), window=None, bid_date=None, years_n=None,
                  proof="Copy of contract", alts=None)


@pytest.mark.parametrize("work_type, shows, expected", [
    ("same", (1,), "Partially Meets"), ("part", (1,), "Partially Meets"), ("different", (1,), "Unable to Verify"),
    ("part", (), "Unable to Verify"), ("close", (1,), "Partially Meets"),
])
def test_a_duty_of_a_larger_contract_never_meets_alone(work_type, shows, expected):
    got = judged(reading(work_type, shows))
    assert got["verdict"] == expected
    assert ("one duty of a larger contract" in got["explanation"]) is (work_type == "part" and bool(shows))


@pytest.mark.parametrize("first, second, merged", [("same", "part", "part"), ("part", "close", "close"), ("part", "different", "different")])
def test_two_readings_keep_the_more_cautious_kind(first, second, merged):
    assert merge_readings(reading(first), reading(second), bag())["projects"][0]["work_type"] == merged


# the follow-up question, asked only when no project counts
TEXT = "The bidder should have set up a leak control room"


class FakeLLM:
    judge_model = "judge"

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def json_call(self, purpose, system, user, **_):
        self.asked.append((purpose, user))
        return self.answers.pop(0)


def duty(words="shall set up a leak control room", eid="X/E1", shows=(1,)):
    return {"duties": [{"evidence_id": eid, "words": words, "shows": list(shows)}]}


def found(*answers, work_type="different"):
    ctx = types.SimpleNamespace(llm=FakeLLM(*answers), tender={})
    return _duties(ctx, {"id": "X"}, TEXT, bag(), reading(work_type, ())), ctx.llm


def test_a_duty_both_readings_find_counts_as_part():
    duties, llm = found(duty(), duty())
    assert duties == {"X/E1": {1}} and len(llm.asked) == 2
    got = judged(with_duties(reading("different", ()), duties, bag()))
    assert got["verdict"] == "Partially Meets" and "one duty of a larger contract" in got["explanation"]


@pytest.mark.parametrize("answers", [
    (duty(), {"duties": []}),                                         # only one reading finds it
    (duty("shall operate a leak control room"), duty()),              # words that are not in the quote
    (duty("control room"), duty("control room")),                     # a mention, not a statement
    (duty(eid="X/E9"), duty(eid="X/E9")),                             # an evidence id that does not exist
    (duty(shows=(7,)), duty(shows=(7,))),                             # an attribute that does not exist
    (None, None),                                                     # the model did not answer
])
def test_must_not_count_a_duty_that_is_not_quoted_twice(answers):
    assert found(*answers)[0] == {}


def test_the_question_is_not_asked_about_work_already_judged_the_same():
    duties, llm = found(work_type="same")
    assert duties == {} and llm.asked == []


def test_the_judge_itself_is_not_offered_part():
    assert "'part'" not in JUDGE_SYSTEM and "same|close|different" in JUDGE_SYSTEM
