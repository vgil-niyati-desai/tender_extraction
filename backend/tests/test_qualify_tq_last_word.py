"""One last word per technical row (stand.py). With a winner the sub-questions to PQ run without PQ's last word, so nothing may read proven before the row's own. The winner is a stand-in."""
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.app.qualify import kinds, pipeline, single
from backend.app.qualify import stand as pq_stand
from backend.app.qualify_tq import evidence as E
from backend.app.qualify_tq import match as M
from backend.app.qualify_tq import stand
from backend.tests.test_qualify_pq_fixes import IDENTITY_DOCS, IDENTITY_PAGES, _ctx
from backend.tests.test_qualify_read_test import _Lists
from backend.tests.test_qualify_tq_whole_row import HELD_ROWS, item, pq_answer, turnover_of

YES, NO, ERROR = {"stands": True, "not_shown": [], "error": None}, {"stands": False, "not_shown": ["in the State of Sikkim"], "error": None}, {"stands": False, "not_shown": [], "error": "timeout"}
GST = item("GST registration", "The bidder should have valid GST registration: 10 marks.")
SIKKIM = item("GST registration", "The bidder should have valid GST registration in the State of Sikkim: 10 marks.")


@pytest.fixture(autouse=True)
def _marks_by_rule(monkeypatch):
    """The marking scheme is read by the rules: the stand-in model knows nothing of it."""
    real = M.reading.read
    monkeypatch.setattr(M.reading, "read", lambda it, llm: real(it, SimpleNamespace(enabled=False)))


@pytest.fixture
def run(tmp_path, monkeypatch):
    """run(row, mode, the winner's answer) -> (row as it leaves, cases the winner saw, how often PQ's last word was asked, how often PQ took a sentence apart). PQ's real checks on real papers."""
    count = iter(range(99))

    def go(row, mode="replace", answer=YES, guard=lambda ctx, x: [], ctx=None):
        cases, last, split = [], [], []

        def winner(ctx, case):
            cases.append(case)
            if isinstance(answer, Exception):
                raise answer
            return answer
        with monkeypatch.context() as m:
            real_last, real_split = pq_stand.last_word, single.safeguard
            m.setattr(pq_stand, "last_word", lambda *a: last.append(1) or real_last(*a))
            m.setattr(single, "safeguard", lambda *a: split.append(1) or real_split(*a))
            m.setattr(pq_stand, "STAND", "split")                                                         # PQ's own setting plays no part here
            m.setattr(stand, "WINNER", winner), m.setattr(stand, "MODE", mode), m.setattr(stand, "GUARD", guard)
            if ctx is None:
                ctx = _ctx(tmp_path / str(next(count)), IDENTITY_DOCS, IDENTITY_PAGES)
                ctx.llm = _Lists("valid GST registration", "in the State of Sikkim")
            return M.evaluate_item(ctx, row), cases, len(last), len(split)
    return go


@pytest.mark.parametrize("mode", ["replace", "behind"])
def test_the_winner_is_asked_once_and_pqs_last_word_never(run, mode):
    row, cases, last, split = run(GST, mode)
    assert (row["verdict"], row["proven_marks"]) == ("Meets", 10.0), row["to_confirm"]
    assert (len(cases), last, split) == (1, 0, 0) and "GST registration" in cases[0]["condition"] and cases[0]["evidence"] and all(cases[0]["pages"].values())
    assert row["last_word"]["stands"] and row["pq"][0]["without_last_word"]


def test_our_own_guard_leaves_pqs_last_word_on_the_rows_free_text(run):
    row, cases, last, split = run(SIKKIM, "own")
    assert not cases and last == len(row["pq"]) == 1 and split == 1 and "without_last_word" not in row["pq"][0]
    row, cases, last, split = run(GST, "own")                                                             # the check reads every word of our own question
    assert not cases and last == split == 0 and (row["verdict"], row["proven_marks"]) == ("Meets", 10.0)


@pytest.mark.parametrize("mode", ["replace", "behind"])
def test_a_sub_question_that_wrongly_reads_meets_is_stopped_by_the_rows_last_word(run, mode):
    row, cases, last, _ = run(SIKKIM, mode, NO)
    assert row["pq"][0]["before_last_word"] == "Meets"                                                  # PQ's check alone does not see the State
    assert (row["verdict"], row["evidence_verdict"], row["proven_marks"], row["possible_marks"]) == ("Unable to Verify", "Unable to Verify", 0.0, 10.0) and (len(cases), last) == (1, 0)
    assert row["pq"][0]["verdict"] == "Unable to Verify" and all(u["status"] != "proven" for u in row["units"])
    assert row["last_word"]["not_confirmed"] == ["in the State of Sikkim"] and row["last_word"]["error"] is None and "not confirmed by the second check: 'in the State of Sikkim'" in row["summary"] and "run this row again" not in row["summary"]


@pytest.mark.parametrize("mode", ["replace", "behind"])
@pytest.mark.parametrize("answer", [ERROR, TimeoutError("late"), None, [], {}, {"stands": True}, {"stands": False, "not_shown": [], "error": None}, {"stands": True, "not_shown": ["x"], "error": None}, {"stands": "yes", "not_shown": [], "error": None}],
                         ids=["error", "timeout", "none", "a list", "empty", "no words", "a no without words", "a yes with words", "a word for yes"])
def test_an_error_stays_an_error_and_is_never_not_shown(run, mode, answer):
    row, cases, _, _ = run(GST, mode, answer)
    assert (row["verdict"], row["proven_marks"], row["possible_marks"], len(cases)) == ("Unable to Verify", 0.0, 10.0, 1)
    assert row["last_word"]["error"] and row["last_word"]["not_confirmed"] == [] and "a technical error, no missing paper" in row["person_reason"]
    assert row["summary"].count("run this row again") == 1 and "not confirmed" not in row["summary"] and "Nothing found" not in row["summary"]


@pytest.mark.parametrize("mode", ["replace", "behind"])
def test_when_a_sub_question_got_no_answer_the_row_is_an_error_and_the_winner_is_not_asked(run, monkeypatch, mode):
    answer = pq_answer("tax_registration", "met")

    def half(ctx, crit):
        ctx.llm.errors.append({"purpose": "certificate_read"})
        return answer(ctx, None, crit["requirement"], None)
    monkeypatch.setattr(pipeline, "_judge_row", half)
    ctx = SimpleNamespace(llm=SimpleNamespace(enabled=True, errors=[], json_call=lambda *a, **k: None), tender={}, bid_date=None, identity={}, ambiguities=[], doc=lambda *a, **k: ({}, {1: "x"}))
    row, cases, last, _ = run(GST, mode, YES, ctx=ctx)
    assert (row["verdict"], row["proven_marks"], row["possible_marks"]) == ("Unable to Verify", 0.0, 10.0) and (len(cases), last) == (0, 0)
    assert row["last_word"]["error"] and "run this row again" in row["summary"] and all(u["status"] != "proven" for u in row["units"])


@pytest.mark.parametrize("answer", [PermissionError("x"), KeyError("x")])
def test_a_sub_question_that_crashes_never_ends_in_a_meets(run, monkeypatch, answer):
    def crash(ctx, crit):
        raise answer
    monkeypatch.setattr(pipeline, "_judge_row", crash)
    with pytest.raises(type(answer)):                                                                     # as today: the row fails loudly, the caller marks it as not run
        run(GST, "replace", YES)


def test_a_row_with_nothing_to_prove_costs_no_question(run):
    row, cases, last, _ = run(item("ISO certificate", "Valid ISO 27001 certificate: 10 marks."))
    assert row["proven_marks"] == 0.0 and not cases and last == 0 and row["last_word"] is None


def test_the_winners_reason_and_its_calls_reach_the_row(run):
    row, _, _, _ = run(SIKKIM, "replace", {**NO, "why": ["the certificate names no State"], "model_calls": 2})
    assert "'in the State of Sikkim' (the certificate names no State)" in row["summary"] and row["last_word"]["model_calls"] == 2
    row, _, _, _ = run(SIKKIM, "replace", {**NO, "why": ["one", "two"]})                                   # reasons that do not fit the words are not guessed
    assert "not confirmed by the second check: 'in the State of Sikkim'." in row["summary"]


def _not_found(*words):
    return {"stands": False, "not_shown": list(words), "error": None}


@pytest.mark.parametrize("words, text", [
    ("a company profile", "The bidder should have valid GST registration and submit a company profile: 10 marks."),
    ("an undertaking on letterhead", "The bidder should have valid GST registration: 10 marks. Submit an undertaking on letterhead.")])
def test_a_paper_the_bidder_writes_himself_never_holds_a_row(run, words, text):
    row, cases, _, _ = run(item("GST registration", text), "replace", _not_found(words))
    assert words in cases[0]["condition"] and row["verdict"] == "Meets" and f"to enclose with the bid: {words}" in row["notes"]


@pytest.mark.parametrize("words, text", [
    ("undertaking", "The bidder should have valid GST registration as a State undertaking: 10 marks."), ("a State undertaking", "The bidder should have valid GST registration as a State undertaking: 10 marks."),
    ("an undertaking", "The bidder should have valid GST registration and be an undertaking of the State: 10 marks."),
    ("an undertaking", "The bidder should have valid GST registration for an undertaking of the State: 10 marks. The bidder shall submit an undertaking."),  # not certain which of the two is meant
    ("a covering letter", "The bidder should have valid GST registration: 10 marks.")])                                                       # words the condition does not hold
def test_a_client_or_a_party_is_never_taken_for_a_paper_of_the_bidder(run, words, text):
    row, _, _, _ = run(item("GST registration", text), "replace", _not_found(words))
    assert (row["verdict"], row["proven_marks"]) == ("Unable to Verify", 0.0) and row["last_word"]["not_confirmed"] == [words] and not row["last_word"]["enclose"]


def test_beside_a_paper_of_his_own_everything_else_still_holds_the_row(run):
    text = "The bidder should have valid GST registration in the State of Sikkim: 10 marks. Submit an undertaking on letterhead."
    row, _, _, _ = run(item("GST registration", text), "replace", _not_found("an undertaking on letterhead", "in the State of Sikkim"))
    assert row["verdict"] == "Unable to Verify" and row["last_word"]["not_confirmed"] == ["in the State of Sikkim"] and row["last_word"]["enclose"] == ["an undertaking on letterhead"]


def test_there_is_one_rule_for_both_sides():
    from backend.app.qualify import enclosed
    assert stand.bidders_own_paper is enclosed.bidders_own_paper is pq_stand.bidders_own_paper


def test_pqs_checks_before_its_last_word_are_the_same_ones(tmp_path):
    """evidence.before_last_word repeats pipeline._evaluate without its last step: when PQ changes that function this test says so."""
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)                                                   # 'unguarded': there PQ's last word passes the row on unchanged
    crit = {"id": "A", "title": "", "requirement": "The bidder should have valid GST registration.", "category": "tax_registration"}
    plain = lambda v: {k: x for k, x in v.items() if k not in ("seconds", "trace", "unguarded", "without_last_word")}  # noqa: E731
    assert plain(E.before_last_word(ctx, dict(crit))) == plain(pipeline.evaluate(ctx, dict(crit)))
    source = (Path(pipeline.__file__).read_text().split("def _evaluate(")[1].split("\ndef ")[0], Path(kinds.__file__).name)
    assert re.findall(r"\b(?:versions|single|stand|unread|papers)\.\w+", source[0].split('"""')[-1]) == ["versions.judge_versions", "stand.last_word", "single.could_not_run"]


# ---------------------------------------------------------------- the two locks


def _kinds(monkeypatch, mode, m=None):
    """A row of every kind whose sub-question reads Meets without PQ's last word."""
    from datetime import date
    out = []
    monkeypatch.setattr(stand, "MODE", mode)
    monkeypatch.setattr(E, "turnover", turnover_of(9))
    monkeypatch.setattr(E.C, "fy_period", lambda ctx, t, d=None: E.R.read(t, ctx.bid_date, financial=True))
    ctx = SimpleNamespace(llm=SimpleNamespace(enabled=False, unguarded="test of the rules alone"), tender={}, bid_date=date(2026, 6, 1), identity={"incorporated": date(2000, 1, 1)}, ambiguities=[], doc=lambda *a, **k: ({}, {1: "x"}))
    for kind, title, text in [*HELD_ROWS, ("years_in_business", "Age of the company", "The company should be in existence for at least 5 years: 10 marks."),
                              ("turnover", "Average annual turnover", "Average annual turnover of at least 5 crore in the last three financial years: 10 marks.")]:
        answer = pq_answer(kind, "met")
        monkeypatch.setattr(pipeline, "_judge_row", lambda c, crit, answer=answer: answer(c, None, crit["requirement"], None))
        out.append((title, M.evaluate_item(ctx, item(title, text, evidence_required="copyright registration" if kind == "product_ownership" else None))))
    return out


@pytest.mark.parametrize("mode", ["replace", "behind"])
def test_the_rows_last_word_cannot_be_skipped(monkeypatch, mode):
    monkeypatch.setattr(stand, "GUARD", lambda ctx, x: [])
    monkeypatch.setattr(stand, "WINNER", lambda ctx, case: YES)
    assert [t for t, r in _kinds(monkeypatch, mode) if r["verdict"] != "Meets"] == []                      # each of them does read Meets when the winner says yes
    for how in ("no", "no reason", "nothing", "left out", "no winner"):
        with monkeypatch.context() as m:
            if how == "no":
                m.setattr(stand, "WINNER", lambda ctx, case: NO)
            if how == "no reason":
                m.setattr(stand, "last_word", lambda ctx, row: {"stands": False})
            if how == "nothing":                                                                           # neither yes nor no
                m.setattr(stand, "last_word", lambda ctx, row: {})
            if how == "left out":                                                                          # somebody takes the call away
                m.setattr(M, "_may_stand", lambda *a, **k: None)
            if how == "no winner":
                m.setattr(stand, "WINNER", None)
            rows = _kinds(m, mode)
        assert [t for t, r in rows if "Meets" in (r["verdict"], r["evidence_verdict"]) or r["proven_marks"] or any(u["status"] == "proven" for u in r["units"])
                or any(v["verdict"] == "Meets" for v in r["pq"])] == [], how
        assert [t for t, r in rows if r["possible_marks"] != 10.0] == [], how                              # and the marks are not gone


@pytest.mark.parametrize("kept", [True, False])                                                             # not every answer of PQ is kept on the row
def test_a_row_that_fails_anyway_calls_nothing_proven_that_nobody_checked(monkeypatch, kept):
    seen = []
    monkeypatch.setattr(stand, "MODE", "replace"), monkeypatch.setattr(stand, "WINNER", lambda ctx, case: seen.append(1) or YES)

    def check(ctx, it, s):
        r = M.Result()
        r.units = [{"unit": "A", "client": "A", "status": "proven", "evidence_ids": [], "_evidence": [], "why": [], "to_get": None}]
        if kept:
            r.take({**pq_answer("tax_registration", "met")(ctx, it, "x", None), "without_last_word": True})
        r.proven_marks, r.possible_total, r.evidence_verdict = 0.0, 0.0, "Does Not Meet"
        return r
    monkeypatch.setitem(M.CHECKS, M.I.REGISTRATION, check)
    ctx = SimpleNamespace(llm=SimpleNamespace(enabled=True, errors=[], json_call=lambda *a, **k: None), tender={}, bid_date=None, identity={}, ambiguities=[])
    row = M.evaluate_item(ctx, GST)
    assert row["verdict"] == "Does Not Meet" and not seen and row["units"][0]["status"] == "possible" and all(v["verdict"] == "Unable to Verify" for v in row["pq"])


@pytest.mark.parametrize("mode", ["replace", "behind"])
def test_the_answer_itself_is_locked_too(monkeypatch, mode):
    monkeypatch.setattr(stand, "GUARD", lambda ctx, x: []), monkeypatch.setattr(stand, "WINNER", lambda ctx, case: NO), monkeypatch.setattr(M, "_lower", lambda *a: None)  # somebody breaks the lowering
    assert [t for t, r in _kinds(monkeypatch, mode) if "Meets" in (r["verdict"], r["evidence_verdict"])] == []


def test_a_sub_question_whose_check_could_not_run_is_possible_not_proven(monkeypatch):
    seen = []
    monkeypatch.setattr(stand, "MODE", "replace"), monkeypatch.setattr(stand, "WINNER", lambda ctx, case: seen.append(1) or YES)

    def unseen(ctx, crit):  # the cited paper could not be looked at for unfilled fields
        v = pq_answer("tax_registration", "met")(ctx, None, crit["requirement"], None)
        return {**v, "evidence": [{**e, "template": {"level": "unknown"}} for e in v["evidence"]]}
    monkeypatch.setattr(pipeline, "_judge_row", unseen)
    ctx = SimpleNamespace(llm=SimpleNamespace(enabled=True, errors=[], json_call=lambda *a, **k: None), tender={}, bid_date=None, identity={}, ambiguities=[], doc=lambda *a, **k: ({}, {1: "x"}))
    row = M.evaluate_item(ctx, GST)
    assert (row["verdict"], row["proven_marks"], row["possible_marks"]) == ("Unable to Verify", 0.0, 10.0) and not seen and "run the row again" in row["summary"]


def test_the_second_judge_is_put_in_and_without_a_model_nothing_stands(monkeypatch):
    from backend.app.qualify import proof_check
    source = Path(stand.__file__).read_text()
    assert stand.WINNER is proof_check.winner and re.search(r'^MODE = "own"', source, re.M)                  # chosen on the 60 technical cases, 24 Dec
    for mode in ("replace", "behind"):
        monkeypatch.setattr(stand, "GUARD", lambda ctx, x: [])
        assert [t for t, r in _kinds(monkeypatch, mode) if "Meets" in (r["verdict"], r["evidence_verdict"]) or r["proven_marks"]] == []


# ---------------------------------------------------------------- with our own guard: whose words are in the question


@pytest.mark.parametrize("kind, title, text, asks", [
    ("certification", "Quality certification", "Valid ISO 27001 certificate: 10 marks.", 0), ("years_in_business", "Age of the company", "The company should be in existence for at least 5 years: 10 marks.", 0),
    ("net_worth", "Net worth", "Positive net worth in the last financial year: 10 marks.", 0), ("personnel", "Employees on payroll", "At least 50 employees on its payroll: 10 marks.", 0),
    ("similar_experience", "Dairy projects", "One completed dairy project: 10 marks, else nil.", 0),
    ("tax_registration", "GST registration", "GST registration certificate: 10 marks.", 0), ("tax_registration", "GST registration", "GST registration of the head office: 10 marks.", 1), ("local_presence", "Office", "The bidder should have its office in Nagpur: 10 marks.", 1)])
def test_only_the_rows_free_text_needs_pqs_last_word(monkeypatch, kind, title, text, asks):
    from datetime import date
    asked = []
    monkeypatch.setattr(stand, "MODE", "own")
    monkeypatch.setattr(E.C, "fy_period", lambda ctx, t, d=None: E.R.read(t, ctx.bid_date, financial=True))
    monkeypatch.setattr(pq_stand, "last_word", lambda ctx, crit, v, judge: asked.append(crit["requirement"]) or v)
    monkeypatch.setattr(pipeline, "_judge_row", lambda c, crit: pq_answer(kind, "met")(c, None, crit["requirement"], None))
    ctx = SimpleNamespace(llm=SimpleNamespace(enabled=False, unguarded="test of the rules alone"), tender={}, bid_date=date(2026, 6, 1), identity={"incorporated": date(2000, 1, 1)}, ambiguities=[], doc=lambda *a, **k: ({}, {1: "x"}))
    M.evaluate_item(ctx, item(title, text))
    assert len(asked) == asks, asked


def test_an_unread_word_of_the_rows_free_text_is_still_held_with_our_own_guard(run):
    row, _, last, split = run(SIKKIM, "own")
    assert last == 1 and split == 1 and row["proven_marks"] == 0.0 and row["verdict"] == "Unable to Verify" and "in the State of Sikkim" in row["summary"]


@pytest.mark.parametrize("label, plain", [("ISO 27001", True), ("ISO/IEC 27001:2022", True), ("ISO 27001 or ISO 20000", True), ("CMM Lev. 3 & up", True), ("ISO 9001 certificate", True), ("CMMI Level 3 or above", True),
                                          ("ISO 9001 certificate for the Pune office", False), ("ISO 27001 issued by a NABCB body", False), ("ISO 9001 since 2015", False), ("BIS licence for the lights offered", False), ("Accreditation of the hospital", False)])
def test_a_certificate_with_other_words_beside_its_name_is_no_fixed_wording(label, plain):
    assert E.only_a_name(label) is plain


def test_money_in_a_question_that_no_check_reads_is_held_without_pqs_last_word(monkeypatch):
    monkeypatch.setattr(pipeline, "_judge_row", lambda c, crit: pq_answer("similar_experience", "met")(c, None, crit["requirement"], None))
    ctx = SimpleNamespace(llm=SimpleNamespace(enabled=True, errors=[], json_call=lambda *a, **k: None), tender={}, bid_date=None, identity={}, ambiguities=[])
    v = E.before_last_word(ctx, {"id": "T", "title": "", "requirement": "One completed dairy project and an average annual turnover of Rs. 100 crore", "category": "experience_similar_works"})
    assert v["verdict"] == "Unable to Verify" and "100 crore" in str(E.open_conditions(v, E._EXP)) and E.held_back(v)
    v = E.before_last_word(ctx, {"id": "T", "title": "", "requirement": "One completed dairy project", "category": "experience_similar_works"})
    assert v["verdict"] == "Meets"
