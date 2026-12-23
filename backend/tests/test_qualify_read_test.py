"""The general guard behind all single rules: a phrase of the condition that no check read keeps the row from reading Meets."""
import re
from datetime import date

import pytest

from backend.app.qualify import pipeline as PL
from backend.app.qualify import read_test as R
from backend.app.qualify.context import Ctx
from backend.tests.test_qualify_order_date import _FlowCtx, _PaperLLM
from backend.tests.test_qualify_pq_fixes import IDENTITY_DOCS, IDENTITY_PAGES, _ctx


class _Answers:
    enabled = True
    fast_model = judge_model = "m"

    def __init__(self, *shown):
        self.shown, self.asked = list(shown), []

    def json_call(self, purpose, system, user, **k):
        self.asked.append(user)
        return {"phrases": [{"n": n, "fails": s is None, "settled_by": s} for n, s in enumerate(self.shown, 1)]}


def _row(tmp_path, text, types, phrases, llm=None, **either):
    """The row as decided by the rules, then the guard with a given list of things asked."""
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    crit = {"id": "A", "title": "", "requirement": text, "_types": types}
    before = PL._judge_row(ctx, crit)
    ctx.llm = llm or _Answers(*[None] * len(phrases))
    listed = {"ok": True, "asked": [{"n": n, "words": w, "either": either.get(f"e{n}")} for n, w in enumerate(phrases, 1)], "problems": []}
    return before, R.guard(ctx, crit, before, listed, PL._judge_row), ctx.llm


def test_a_phrase_no_rule_reads_ends_the_meets_and_is_named(tmp_path):
    text = "The bidder should have valid GST registration in the State of Sikkim."
    before, after, _ = _row(tmp_path, text, ["tax_registration"], ["GST registration", "in the State of Sikkim"])
    assert before["verdict"] == "Meets" and after["verdict"] == "Partially Meets"
    assert "'in the State of Sikkim'" in after["explanation"] and "'GST registration'" not in after["explanation"].split("asked, but not checked")[-1]
    before, after, _ = _row(tmp_path / "b", "The bidder should have valid GST registration.", ["tax_registration"], ["GST registration"])
    assert after["verdict"] == "Meets"


def test_a_phrase_the_company_passes_easily_is_read(tmp_path):
    text = "The bidder should be in existence for at least 3 years."
    before, after, llm = _row(tmp_path, text, ["years_in_business"], ["at least 3 years"])
    assert before["verdict"] == after["verdict"] == "Meets" and not llm.asked  # the reason names the years: no question needed


def test_what_the_check_states_by_itself_is_covered(tmp_path):
    text = "The bidder should be a company registered under the Companies Act."
    _, after, llm = _row(tmp_path, text, ["legal_entity"], ["registered under the Companies Act"])
    assert after["verdict"] == "Meets" and not llm.asked


def test_the_fast_model_counts_only_with_words_of_the_finding(tmp_path):
    text = "The bidder should be in existence as a going concern for at least 3 years."
    phrases = ["as a going concern", "at least 3 years"]
    assert _row(tmp_path, text, ["years_in_business"], phrases, _Answers("a going concern since long"))[1]["verdict"] == "Partially Meets"  # not in the finding
    assert _row(tmp_path / "b", text, ["years_in_business"], phrases, _Answers("incorporated 1997-09-12"))[1]["verdict"] == "Meets"


def test_one_whole_branch_of_a_choice_is_enough(tmp_path):
    text = "The bidder should have valid GST registration or a trade permit of the harbour board."
    phrases = ["GST registration", "a trade permit", "of the harbour board"]
    kw = {"e1": "a1", "e2": "a2", "e3": "a2"}
    assert _row(tmp_path, text, ["tax_registration"], phrases, **kw)[1]["verdict"] == "Meets"
    assert _row(tmp_path / "b", text, ["tax_registration"], phrases)[1]["verdict"] == "Partially Meets"


def test_a_preference_is_not_asked_and_an_incomplete_list_never_gives_a_meets(tmp_path):
    text = "The bidder should have an office in Maharashtra, preferably in Satara."
    assert _row(tmp_path, text, ["local_presence"], ["an office in Maharashtra", "preferably in Satara"])[1]["verdict"] == "Meets"
    ctx = _ctx(tmp_path / "b", IDENTITY_DOCS, IDENTITY_PAGES)
    crit = {"id": "A", "title": "", "requirement": text, "_types": ["local_presence"]}
    got = R.guard(ctx, crit, PL._judge_row(ctx, crit), {"ok": False, "asked": [], "problems": ["no answer"]}, PL._judge_row)
    assert got["verdict"] == "Partially Meets" and "could not be listed" in got["explanation"]


@pytest.mark.parametrize("extra, phrase, verdict", [
    ("", "ERP", "Meets"),  # in a condition both readings saw
    (" The rollout must have covered three islands.", "three islands", "Partially Meets")])
def test_past_work_is_not_judged_again_by_the_model(extra, phrase, verdict):
    from backend.tests.test_qualify_order_date import TEXT

    letter = "We certify that the ERP software for the plant is implemented and in use at all sites, order of 05.01.2025"
    project = {"id": "p", "title": "ERP software for the plant", "client": "Alpha Foods Pvt Ltd", "documents": [
        {"id": "wo1", "document_type": "Work Order", "file_name": "wo1.pdf"}, {"id": "cc", "document_type": "Completion Certificate", "file_name": "cc.pdf"}]}
    pages = {"wo1": {1: "WORK ORDER\nPO No. 4500012345 Dt. 05.01.2025\nIBS web based ERP software for the plant, 40 users"}, "cc": {1: letter}}
    ctx = _FlowCtx(project, pages)
    ctx.llm = _PaperLLM("asked", letter)
    calls = []
    real = ctx.llm.json_call
    ctx.llm.json_call = lambda name, *a, **k: calls.append(name) or real(name, *a, **k)
    crit = {"id": "PQ-X", "title": "", "requirement": TEXT + extra, "evidence_required": None, "search_keywords": ["ERP"], "category": "experience_similar_works"}
    before = PL._judge_row(ctx, crit)
    assert before["verdict"] == "Meets", before["explanation"]
    judged = calls.count("judge")
    listed = {"ok": True, "asked": [{"n": 1, "words": phrase, "either": None}], "problems": []}
    after = R.guard(ctx, {**crit, "_types": before["check_types"]}, before, listed, PL._judge_row)
    assert after["verdict"] == verdict and calls.count("judge") == judged


def test_a_phrase_is_cut_from_every_field():
    crit = {"id": "A", "requirement": "At least 50 trained divers, trained divers only", "title": "Trained divers", "personnel": [{"role": "trained divers", "count": 50}], "category": "divers"}
    got = R.without(crit, "trained")
    assert got["requirement"] == "At least 50 divers, divers only" and got["personnel"][0] == {"role": "divers", "count": 50} and got["category"] == "divers"
    assert R.without(crit, "at least 50")["personnel"][0]["count"] is None
