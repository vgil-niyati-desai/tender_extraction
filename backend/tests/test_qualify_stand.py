"""One place and one setting decide whether a Meets stands (stand.py). The winner here is a stand-in."""
import re
from pathlib import Path

import pytest

from backend.app.qualify import pipeline as PL
from backend.app.qualify import single, stand
from backend.app.qualify.llm import QualifyLLM
from backend.tests.test_qualify_pq_fixes import IDENTITY_DOCS, IDENTITY_PAGES, _ctx
from backend.tests.test_qualify_read_test import _Lists

GST = {"id": "A", "title": "", "requirement": "The bidder should have valid GST registration.", "category": "tax_registration"}
SIKKIM = {**GST, "requirement": "The bidder should have valid GST registration in the State of Sikkim."}
YES, NO = {"stands": True, "not_shown": [], "error": None}, {"stands": False, "not_shown": ["in the State of Sikkim"], "error": None}


@pytest.fixture
def run(tmp_path, monkeypatch):
    """run(mode, answer of the winner, list of the splitting, row) -> (row as it leaves, cases the winner saw, questions of the splitting)."""
    count = iter(range(99))

    def go(mode, answer=YES, phrases=("valid GST registration",), row=GST, llm=None):
        cases, asked = [], []

        def winner(ctx, case):
            cases.append(case)
            if isinstance(answer, Exception):
                raise answer
            return answer
        model = llm or _Lists(*phrases)
        real = model.json_call
        monkeypatch.setattr(model, "json_call", lambda purpose, *a, **k: asked.append(purpose) or real(purpose, *a, **k))
        monkeypatch.setattr(stand, "STAND", mode)
        monkeypatch.setattr(stand, "WINNER", winner)
        ctx = _ctx(tmp_path / str(next(count)), IDENTITY_DOCS, IDENTITY_PAGES)
        ctx.llm = model
        return PL.evaluate(ctx, row), cases, asked
    return go


def test_split_asks_only_the_splitting(run):
    got, cases, asked = run("split", answer=NO)
    assert got["verdict"] == "Meets" and not cases and "asked_list" in asked
    held = run("split", phrases=("valid GST registration", "in the State of Sikkim"), row=SIKKIM)[0]
    assert held["verdict"] == "Unable to Verify" and held["not_checked"] == ["in the State of Sikkim"]


def test_winner_asks_only_the_winner(run):
    got, cases, asked = run("winner", phrases=())  # the splitting would refuse: it gets no list
    assert got["verdict"] == "Meets" and len(cases) == 1 and not asked
    held = run("winner", answer=NO, row=SIKKIM)[0]
    assert held["verdict"] == "Unable to Verify" and held["not_confirmed"] == ["in the State of Sikkim"] and held["needs_review"]
    assert held["explanation"].startswith("Not confirmed by the second check: 'in the State of Sikkim'. Proven: ") and not held["not_checked"] and not held["not_done"]


def test_both_must_let_it_stand(run):
    assert run("both")[0]["verdict"] == "Meets"
    assert run("both", answer=NO, row=GST)[0]["verdict"] == "Unable to Verify"  # the winner refuses
    held, cases, _ = run("both", phrases=("valid GST registration", "in the State of Sikkim"), row=SIKKIM)  # the splitting refuses: the winner is not asked any more
    assert held["verdict"] == "Unable to Verify" and not cases


@pytest.mark.parametrize("mode", ["winner", "both"])
@pytest.mark.parametrize("answer", [
    None, True, "yes", {}, {"stands": "yes", "not_shown": []}, {"stands": True}, {"stands": True, "not_shown": ["a word"]}, {"stands": False, "not_shown": []}, {"stands": None, "not_shown": []},
    {"stands": True, "not_shown": [], "error": "no answer"}, TimeoutError("late"), RuntimeError("broken")], ids=str)
def test_must_not_let_a_meets_through_without_a_clear_answer(run, mode, answer):
    got = run(mode, answer=answer)[0]
    assert got["verdict"] == "Unable to Verify" and got["not_done"] and not got["not_checked"] and not got["not_confirmed"]
    assert got["explanation"].startswith("The check could not be done (no answer), run this row again")


@pytest.mark.parametrize("mode", ["split", "winner", "both", "neither"])
def test_no_model_and_no_known_setting_let_nothing_through(run, mode):
    got = run(mode, llm=QualifyLLM(enabled=False))[0]
    assert got["verdict"] == "Unable to Verify" and got["not_done"]


def test_a_mode_without_a_winner_lets_nothing_through(run, monkeypatch, tmp_path):
    monkeypatch.setattr(stand, "STAND", "winner")
    monkeypatch.setattr(stand, "WINNER", None)
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    ctx.llm = _Lists("valid GST registration")
    got = PL.evaluate(ctx, GST)
    assert got["verdict"] == "Unable to Verify" and "no second check is set" in got["explanation"]


def test_the_second_judge_has_the_last_word():
    """Decided on 23 Dec 2026; the splitting is not asked."""
    from backend.app.qualify import proof_check

    assert stand.STAND == "winner" and stand.WINNER is proof_check.winner


class _Judge:
    """The model of the run as the second judge asks it."""
    enabled, judge_model, fast_model = True, "m", "m"

    def __init__(self, listed, reject="no", words=""):
        self.listed, self.reject, self.words, self.asked = listed, reject, words, []

    def json_call(self, purpose, system, user, **k):
        self.asked.append((purpose, user))
        return self.listed if purpose == "proof_list" else {"reason": "x", "words": self.words, "reject": self.reject}


def _real(tmp_path, llm, row=GST):
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    ctx.llm = llm
    return PL.evaluate(ctx, row)


def test_the_real_second_judge_is_asked_and_never_told_our_answer(tmp_path):
    llm = _Judge(None)
    got = _real(tmp_path, llm)
    assert got["verdict"] == "Unable to Verify" and got["not_done"] and not got["not_confirmed"] and got["last_word"]["error"]  # no answer: run again
    assert [p for p, _ in llm.asked] == ["proof_list"] and "Meets" not in llm.asked[0][1] and "Condition: The bidder should have valid GST registration." in llm.asked[0][1]


def test_what_the_real_second_judge_does_not_find_is_named(tmp_path):
    asked = [{"words": "valid GST registration", "who": "bidder", "proof": [], "missing": "the registration", "shown": "no"}]
    got = _real(tmp_path, _Judge({"asked": asked}))
    assert got["verdict"] == "Unable to Verify" and got["not_confirmed"] and not got["not_done"] and "GST" in " ".join(got["not_confirmed"])


@pytest.mark.parametrize("requirement, category", [
    (GST["requirement"], "tax_registration"), ("The bidder should be a company registered under the Companies Act.", "legal_entity"), ("The bidder should be in existence for at least 3 years.", "years_in_business"),
    ("The bidder should have an office in Maharashtra.", "local_presence")])
def test_no_row_reads_meets_without_passing_the_last_word(tmp_path, monkeypatch, requirement, category):
    """The rules alone say Meets; with the place shut nothing gets through, whatever kind of condition it is."""
    passed = []
    monkeypatch.setattr(stand, "last_word", lambda ctx, crit, verdict, judge: passed.append(verdict["verdict"]) or {**verdict, "verdict": "Unable to Verify"})
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    got = PL.evaluate(ctx, {"id": "A", "title": "", "requirement": requirement, "category": category})
    assert passed == ["Meets"] and got["verdict"] == "Unable to Verify"


def test_only_one_place_lets_a_meets_through():
    source = Path(PL.__file__).read_text()
    assert source.count("stand.last_word(") == 1 and source.count("evaluate(ctx, crit)") == 2  # evaluate() itself and the run
    others = [p.name for p in Path(PL.__file__).parent.glob("*.py") if p.name not in ("stand.py", "single.py", "pipeline.py") and re.search(r"\bsafeguard\(|\blast_word\(", p.read_text())]
    assert not others


def test_the_winner_sees_the_row_in_the_arenas_format(run):
    _, cases, _ = run("winner", row={**GST, "evidence_required": "Copy of the certificate"})
    case = cases[0]
    assert set(case) == {"id", "condition", "proof_asked", "bid_date", "tender", "bidder", "row", "evidence", "pages"} and case["condition"] == GST["requirement"] and case["proof_asked"] == "Copy of the certificate"
    assert set(case["evidence"][0]) == {"id", "paper", "type", "date", "client", "project", "page", "quote", "read_by", "fact"} and case["evidence"][0]["read_by"] in ("rule", "model", "record")
    assert all(case["pages"][e["paper"]][str(e["page"])] for e in case["evidence"] if e["page"] is not None) and case["row"]["parts"][0]["evidence"]


def test_a_missing_page_text_is_a_failed_check_not_an_empty_page(run, monkeypatch):
    real = stand.as_case

    def without_pages(ctx, crit, verdict):
        monkeypatch.setattr(ctx, "doc", lambda *a, **k: ({}, {}))
        return real(ctx, crit, verdict)
    monkeypatch.setattr(stand, "as_case", without_pages)
    got = run("winner")[0]
    assert got["verdict"] == "Unable to Verify" and got["not_done"]


def test_papers_the_bidder_encloses_stay_outside_the_switch(run):
    row = {**GST, "requirement": "The bidder should have valid GST registration in Sikkim. Submit company profile."}
    got = run("winner", answer={"stands": False, "not_shown": ["company profile"], "error": None}, row=row)[0]
    assert got["verdict"] == "Meets" and "to enclose with the bid: company profile" in got["actions"]
    assert run("winner", answer={"stands": False, "not_shown": ["company profile", "in Sikkim"], "error": None}, row=row)[0]["not_confirmed"] == ["in Sikkim"]


@pytest.mark.parametrize("client", ["State undertaking", "public sector undertaking", "Central / State Government undertaking"])
def test_must_not_take_a_client_for_a_paper_the_bidder_writes(run, client):
    row = {**GST, "requirement": f"The bidder should have valid GST registration and be a {client}."}
    for words in ("undertaking", client, f"a {client}"):
        got = run("winner", answer={"stands": False, "not_shown": [words], "error": None}, row=row)[0]
        assert got["verdict"] == "Unable to Verify" and got["not_confirmed"] == [words]


def test_what_was_looked_for_and_not_found_stays_partly_met(run):
    row = {**GST, "requirement": "The bidder should have valid GST registration and an office in Mumbai."}
    assert run("both", phrases=("valid GST registration", "an office in Mumbai"), row=row)[0]["verdict"] == "Partially Meets"


def test_the_person_reads_not_confirmed_with_the_reason_never_missing(run):
    answer = {"stands": False, "not_shown": ["in the State of Sikkim", "valid"], "why": ["the State stands on no paper", "no date could be placed"], "error": None}
    got = run("winner", answer=answer, row=SIKKIM)[0]
    part = next(p for p in got["parts"] if p["part"] == "Not confirmed by the second check")
    assert "'in the State of Sikkim': the State stands on no paper" in part["explanation"] and "'valid': no date could be placed" in part["explanation"]
    assert not re.search(r"missing|not met|not shown", got["explanation"].split("\n")[0] + part["explanation"], re.I)
