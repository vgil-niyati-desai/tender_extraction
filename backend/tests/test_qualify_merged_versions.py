"""Rows merged from several places of the tender, things asked only if available, and a model that gives no answer."""
import pytest

from backend.app.qualify import checks as C
from backend.app.qualify import done as D
from backend.app.qualify import versions as V
from backend.app.qualify.context import Ctx
from backend.app.qualify.llm import QualifyLLM

HERE = "The bidder must be a company registered in Goa, India and operating for the last five years."
THERE = "The bidder must be a company registered in India and operating for the last five years."


def _judged(answers, requirement=HERE, variants=(HERE, THERE)):
    ctx = Ctx(None, QualifyLLM(enabled=False), None, {})
    crit = {"id": "A", "requirement": requirement, "variants": [{"text": t, "difference": "Goa here, India there"} for t in variants]}
    judge = lambda c: {"verdict": answers[c["requirement"]], "parts": [{"part": "x", "verdict": answers[c["requirement"]], "explanation": answers[c["requirement"]]}]}  # noqa: E731
    return V.judge_versions(ctx, crit, judge)


def test_nobody_is_refused_on_one_of_two_versions():
    got = _judged({HERE: "Does Not Meet", THERE: "Meets"})
    assert got["verdict"] == "Unable to Verify" and "does not qualify" in got["explanation"] and got["actions"] == [V.ASK_AUTHORITY]


def test_the_lower_answer_of_two_merged_versions_is_used():
    assert _judged({HERE: "Partially Meets", THERE: "Meets"})["verdict"] == "Partially Meets"
    assert _judged({HERE: "Meets", THERE: "Partially Meets"})["verdict"] == "Partially Meets"
    assert _judged({HERE: "Does Not Meet", THERE: "Does Not Meet"})["verdict"] == "Does Not Meet"


@pytest.mark.parametrize("other", ["We hereby undertake that we have more than ------- pilots on our roll in Goa, India for five years.", "No joint venture is allowed.", HERE])
def test_must_not_take_a_form_or_another_matter_for_a_version(other):
    assert _judged({HERE: "Meets"}, variants=(HERE, other))["verdict"] == "Meets"


@pytest.mark.parametrize("crit, verdict", [
    ({"requirement": "Documents: CMMI Certificate (if available)"}, "Unable to Verify"), ({"requirement": "CMMI Certificate", "applies_if": "optional: asked for only if available"}, "Unable to Verify"),
    ({"requirement": "CMMI Certificate. Client testimonials (if available)"}, "Does Not Meet"), ({"requirement": "The bidder must hold a CMMI Certificate"}, "Does Not Meet")])
def test_what_is_asked_only_if_available_never_refuses(crit, verdict):
    parts = [{"part": "CMMI level 3 or above", "verdict": "Does Not Meet", "explanation": "expired", "noncompliance_evidence_ids": ["e"]}]
    C.only_if_available(crit, parts)
    assert parts[0]["verdict"] == verdict


def test_no_answer_is_said_as_such():
    class Silent:
        enabled = True

        def json_call(self, *a, **k):
            return None

    got = D.ask_papers(Silent(), "ferry ticketing", [{"key": "p", "title": "t", "papers": [("letter.pdf", "work completed")]}])["p"]
    assert not D.proven("completed", got["state"]) and "could not be checked" in D.reason(got) and "does not name" not in D.reason(got)
