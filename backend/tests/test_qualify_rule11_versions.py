"""DECISIONS 11: a condition the tender states in two versions."""
from types import SimpleNamespace

import pytest

from backend.app.qualify import versions as V
from backend.app.qualify.policy import DNM, MEETS, PARTIAL, UTV

OWN, OTHER = "registered company in India", "registered company in Karnataka, India"


def _judge(monkeypatch, own, other, other_text=OTHER):
    monkeypatch.setattr(V.checks, "linked_remarks", lambda crit, amb: ["r"])
    monkeypatch.setattr(V.checks, "ask_two_versions", lambda ctx, crit, remarks: ["p.25 says India, the notice says Karnataka"])
    monkeypatch.setattr(V, "other_condition", lambda ctx, crit, issue: other_text)

    def judge(crit):
        v = other if crit["requirement"] == OTHER else own
        return {"verdict": v, "explanation": f"judged {crit['requirement']}", "parts": [{"part": crit["requirement"], "verdict": v}], "check_types": ["legal_entity"]}
    ctx = SimpleNamespace(llm=SimpleNamespace(enabled=True), ambiguities=[])
    return V.judge_versions(ctx, {"id": "X", "requirement": OWN}, judge)


@pytest.mark.parametrize("own, other, result", [
    (MEETS, PARTIAL, PARTIAL), (PARTIAL, MEETS, PARTIAL), (MEETS, MEETS, MEETS), (MEETS, UTV, UTV), (PARTIAL, UTV, UTV), (DNM, DNM, DNM), (UTV, DNM, DNM),
    (MEETS, DNM, UTV), (DNM, MEETS, UTV), (PARTIAL, DNM, UTV), (DNM, PARTIAL, UTV)])
def test_the_lower_answer_but_never_a_no_on_a_version_that_may_not_be_valid(monkeypatch, own, other, result):
    got = _judge(monkeypatch, own, other)
    assert got["verdict"] == result and own in got["explanation"] and other in got["explanation"] and V.ASK_AUTHORITY in got["actions"]
    if result == UTV and DNM in (own, other):
        fails = OTHER if other == DNM else OWN
        assert f"version '{fails}' applies, the bidder does not qualify" in got["explanation"]


def test_a_version_that_cannot_be_stated_leaves_the_row_open(monkeypatch):
    assert _judge(monkeypatch, MEETS, MEETS, other_text=None)["verdict"] == UTV


@pytest.mark.parametrize("own, remark, want", [
    ("live in at least 3 Urban Co-operative Banks, each having 20 or more branches", "Annexure II requires 3 banks, while Section 5.5 requires 20 banks",
     "live in at least 20 Urban Co-operative Banks, each having 20 or more branches"),
    ("a project fee of at least INR 2 Crores", "p.4 says INR 2 Crores, the table INR 1 Crore", "a project fee of at least INR 1 Crores"),
    ("at least two projects", "the cover says 27 May, section 1 says 1 July", None),
    ("turnover of Rs. 5 crore in 3 years", "the form says 3 years, the notice 5 years and Rs. 10 crore, the clause Rs. 5 crore", None)])
def test_one_figure_that_differs_gives_the_other_version(own, remark, want):
    assert V.by_figure(own, remark) == want
