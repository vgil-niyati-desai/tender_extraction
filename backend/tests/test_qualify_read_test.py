"""One sentence, several conditions (single.py): a row reads Meets only when every single condition is met by the party that must show it and
every phrase of it was read (read_test.py)."""
import re
from datetime import date

import pytest

from backend.app.qualify import pipeline as PL
from backend.app.qualify import read_test as R
from backend.app.qualify import single as S
from backend.app.qualify.context import Ctx
from backend.app.qualify.llm import QualifyLLM
from backend.tests.test_qualify_order_date import _FlowCtx, _PaperLLM
from backend.tests.test_qualify_pq_fixes import IDENTITY_DOCS, IDENTITY_PAGES, _ctx, _fixture


@pytest.fixture(autouse=True)
def _the_splitting_has_the_last_word(monkeypatch):
    """This file tests the splitting; which check the app asks last is a setting (stand.py, test_qualify_stand.py)."""
    from backend.app.qualify import stand

    monkeypatch.setattr(stand, "STAND", "split")


class _Answers:
    enabled = True
    fast_model = judge_model = "m"

    def __init__(self, *shown):
        self.shown, self.asked = list(shown), []

    def json_call(self, purpose, system, user, **k):
        self.asked.append(user)
        return {"phrases": [{"n": n, "fails": s is None, "settled_by": s} for n, s in enumerate(self.shown, 1)]}


def _said(row):
    """The words of the row that hold it, from its first line; '' when it reads Meets."""
    return row["explanation"].split("\n")[0] if row["verdict"] != "Meets" else ""


def _row(tmp_path, text, types, phrases, llm=None, docs=(), pages=None, **either):
    """The row as decided by the rules, then taken apart with a given list. A phrase is its words or (words, kind, of)."""
    ctx = _ctx(tmp_path, [*IDENTITY_DOCS, *docs], {**IDENTITY_PAGES, **(pages or {})})
    crit = {"id": "A", "title": "", "requirement": text, "_types": types}
    before = PL._judge_row(ctx, crit)
    listed = {"ok": True, "problems": [], "asked": []}
    for n, w in enumerate(phrases, 1):
        words, kind, of = w if isinstance(w, tuple) else (w, "bidder", None)
        listed["asked"].append({"n": n, "words": words, "kind": kind, "scope": "bidder", "of": of, "either": either.get(f"e{n}")})
    ctx.llm = llm or _Answers(*[None] * 20)
    return before, S.hold(ctx, crit, before, listed, PL._judge_row), ctx.llm


def test_a_phrase_no_rule_reads_holds_the_row_and_stands_in_its_first_line(tmp_path):
    text = "The bidder should have valid GST registration in the State of Sikkim."
    before, after, _ = _row(tmp_path, text, ["tax_registration"], ["GST registration", ("in the State of Sikkim", "place", 1)])
    assert before["verdict"] == "Meets" and after["verdict"] == "Unable to Verify"
    assert _said(after).startswith("Not checked: 'in the State of Sikkim'. Proven: ") and after["not_checked"] == ["in the State of Sikkim"] and after["needs_review"]
    assert not _said(_row(tmp_path / "b", "The bidder should have valid GST registration.", ["tax_registration"], ["GST registration"])[1])


def test_a_place_is_never_settled_by_words_that_do_not_name_it(tmp_path):
    text = "The bidder should have valid GST registration in the State of Sikkim."
    got = _row(tmp_path, text, ["tax_registration"], ["GST registration", ("in the State of Sikkim", "place", 1)], _Answers("registered under GST"))[1]
    assert "Sikkim" in _said(got)


@pytest.mark.parametrize("second, kind, held", [
    ("a positive net worth", "amount", True), ("an office in Maharashtra", "bidder", False), ("a harbour pilot licence", "bidder", True)])
def test_the_second_condition_of_a_sentence_goes_through_its_own_check(tmp_path, second, kind, held):
    text = f"The bidder should have valid GST registration and {second}."
    _, after, _ = _row(tmp_path, text, ["tax_registration"], ["GST registration", (second, kind, None)])
    assert (after["verdict"] != "Meets") is held and (second in _said(after)) is held


def test_the_single_conditions_keep_the_rows_own_words():
    row = "The bidder should have an average turnover of Rs. 9 Crore in the last three financial years and a net worth of Rs. 2 Crore."
    asked = [{"n": 1, "words": "average turnover of Rs. 9 Crore", "kind": "amount", "of": None, "either": None}, {"n": 2, "words": "in the last three financial years", "kind": "period", "of": 1, "either": None},
             {"n": 3, "words": "net worth of Rs. 2 Crore", "kind": "amount", "of": 3, "either": None}, {"n": 4, "words": "bidder's title only", "kind": "bidder", "of": None, "either": None}]
    got = S.conditions(row, asked)
    assert [c.types for c in got] == [["turnover"], ["net_worth"]]
    assert got[0].text == "The bidder should have an average turnover of Rs. 9 Crore in the last three financial years and a."
    assert got[1].text == "The bidder should have an in the last three financial years and a net worth of Rs. 2 Crore."  # the period of the sentence stays


def test_a_bare_amount_or_age_belongs_to_the_thing_beside_it():
    row = "Bidder must have ISO 9001 certificate at least 3 years old and an office in Pune."
    asked = [{"n": 1, "words": "ISO 9001 certificate", "kind": "standard", "of": None, "either": None}, {"n": 2, "words": "at least 3 years old", "kind": "period", "of": 2, "either": None},
             {"n": 3, "words": "office in Pune", "kind": "bidder", "of": None, "either": None}]
    assert [[e["n"] for e in c.entries] for c in S.conditions(row, asked)] == [[1, 2], [3]]


@pytest.mark.parametrize("sentence, party", [
    ("The OEM should have ISO 9001 certification.", "OEM"), ("The manufacturer of the offered pumps must have an office in India.", "manufacturer"),
    ("Each member of the consortium shall have a positive net worth.", "Each member of the consortium"), ("The sub-contractor must be registered under GST.", "sub-contractor"),
    ("The bidder or its OEM should have ISO 9001 certification.", None), ("The OEM / bidder should have an office in India.", None), ("The bidder should have a letter from the OEM.", None),
    ("The bidder's sub-contractor should hold ISO 9001 certification.", "sub-contractor")])
def test_who_must_show_it(sentence, party):
    assert S.other_party(sentence) == party


def test_the_bidders_papers_do_not_speak_for_another_party(tmp_path):
    for n, party in enumerate(("sub-contractor", "OEM")):
        before, after, _ = _row(tmp_path / str(n), f"The {party} should have valid GST registration.", ["tax_registration"], ["GST registration"])
        assert before["verdict"] != "Meets" or "whose own papers are needed" in _said(after)
        assert after["verdict"] == "Unable to Verify" and party in " ".join(p["explanation"] for p in after["parts"])
    both = "The bidder should have valid GST registration. The OEM should have valid PAN registration."
    _, after, _ = _row(tmp_path / "x", both, ["tax_registration"], ["GST registration", "PAN registration"], docs=[{"id": "pan", "document_type": "PAN Card", "file_name": "PAN.pdf"}],
                       pages={"pan": _fixture("pan_card.json")})
    assert after["verdict"] == "Unable to Verify" and "Proven: " in _said(after) and "asked of the OEM" in " ".join(p["explanation"] for p in after["parts"])


def test_the_maker_is_the_bidder_only_for_its_own_registered_product(tmp_path):
    reg = [{"id": "cr", "document_type": "Copyright Registration", "file_name": "Copyright registration.pdf"}]
    pages = {"cr": {1: "Register of Copyrights\nTitle of the work: FERRY TICKETING SOLUTION\nName of applicant: Virtual Galaxy Infotech Limited"}}
    ctx = _ctx(tmp_path, [*IDENTITY_DOCS, *reg], {**IDENTITY_PAGES, **pages})
    ctx.tender = {"title": "Supply of Ferry Ticketing Solution"}
    assert S.bidder_is_maker(ctx, "The OEM should have ISO 9001.") and not S.bidder_is_maker(ctx, "The OEM of the ticket printers should have ISO 9001.")
    other = _ctx(tmp_path / "b", [*IDENTITY_DOCS, *reg], {**IDENTITY_PAGES, **pages})
    other.tender = {"title": "Supply of harbour cranes"}
    assert not S.bidder_is_maker(other, "The OEM should have ISO 9001.")


def test_a_phrase_the_company_passes_easily_is_read(tmp_path):
    text = "The bidder should be in existence for at least 3 years."
    before, after, llm = _row(tmp_path, text, ["years_in_business"], ["in existence", ("at least 3 years", "period", 1)])
    assert not _said(after) and not llm.asked  # the reason names the years: no question needed


def test_what_the_check_states_by_itself_is_covered(tmp_path):
    text = "The bidder should be a company registered under the Companies Act."
    _, after, llm = _row(tmp_path, text, ["legal_entity"], ["registered under the Companies Act"])
    assert not _said(after) and not llm.asked


def test_the_model_counts_only_with_words_of_the_finding(tmp_path):
    text = "The bidder should be in existence as a going concern for at least 3 years."
    phrases = ["in existence", ("as a going concern", "limit", 1), ("at least 3 years", "period", 1)]
    assert "going concern" in _said(_row(tmp_path, text, ["years_in_business"], phrases, _Answers("a going concern since long"))[1])  # not in the finding
    assert not _said(_row(tmp_path / "b", text, ["years_in_business"], phrases, _Answers("incorporated 1997-09-12"))[1])


@pytest.mark.parametrize("phrase, words, ok", [
    ("turnover of Rs. 65 crore", "average \u20b96,300.00 lakh", False), ("at least Rs. 60 crore", "average \u20b96,300.00 lakh", True), ("at least 10 years", "18.8 years", True),
    ("not more than 10 years old", "18.8 years", False), ("2 times the value of the bid", "average \u20b96,300.00 lakh", False), ("30% of the turnover", "average 63", False), ("30% of the turnover", "30 % of it: 12 crore", True), ("obtained on or before 01.04.2024", "issued 2025-01-12", False), ("as on 31.03.2026", "as on 2026-03-31", True),
    ("under the Companies Act, 1956 or 2013", "registered under the Companies Act", True), ("as on March 2024", "incorporated 1997", True)])
def test_a_figure_is_settled_only_by_a_figure_that_reaches_it(phrase, words, ok):
    assert R._figures_settled(phrase, words) is ok


def test_one_whole_branch_of_a_choice_is_enough(tmp_path):
    text = "The bidder should have valid GST registration or a trade permit of the harbour board."
    phrases = ["GST registration", "a trade permit", "of the harbour board"]
    kw = {"e1": "a1", "e2": "a2", "e3": "a2"}
    assert not _said(_row(tmp_path, text, ["tax_registration"], phrases, **kw)[1])
    assert "trade permit" in _said(_row(tmp_path / "b", text, ["tax_registration"], phrases)[1])


def test_a_preference_and_the_bid_day_are_not_asked_and_an_incomplete_list_holds_the_row(tmp_path):
    text = "The bidder should have an office in Maharashtra as on the last date of bid submission, preferably in Satara."
    asked = ["an office in Maharashtra", ("as on the last date of bid submission", "period", 1), ("preferably in Satara", "place", 1)]
    assert not _said(_row(tmp_path, text, ["local_presence"], asked)[1])
    ctx = _ctx(tmp_path / "b", IDENTITY_DOCS, IDENTITY_PAGES)
    crit = {"id": "A", "title": "", "requirement": text, "_types": ["local_presence"]}
    got = S.hold(ctx, crit, PL._judge_row(ctx, crit), {"ok": False, "asked": [], "problems": ["words of the row in no phrase: Satara"]}, PL._judge_row)
    assert got["verdict"] == "Unable to Verify" and "could not be taken apart" in _said(got)


@pytest.mark.parametrize("extra, phrase, remark", [
    ("", "ERP", ""),  # in a condition both readings saw
    (" The rollout must have covered the island of Moro.", "the island of Moro", "The check could not be done (no answer), run this row again: 'the island of Moro'.")])
def test_past_work_is_not_judged_again_by_the_model(extra, phrase, remark):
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
    listed = {"ok": True, "asked": [{"n": 1, "words": phrase, "kind": "work", "of": None, "either": None}], "problems": []}
    after = S.hold(ctx, {**crit, "_types": before["check_types"]}, before, listed, PL._judge_row)
    assert _said(after).startswith(remark) and bool(_said(after)) is bool(remark) and calls.count("judge") == judged


def test_a_phrase_is_cut_from_every_field():
    crit = {"id": "A", "requirement": "At least 50 trained divers, trained divers only", "title": "Trained divers", "personnel": [{"role": "trained divers", "count": 50}], "category": "divers"}
    got = R.without(crit, "trained")
    assert got["requirement"] == "At least 50 divers, divers only" and got["personnel"][0] == {"role": "divers", "count": 50} and got["category"] == "divers"
    assert R.without(crit, "at least 50")["personnel"][0]["count"] is None


class _Lists(_Answers):
    """A model that also takes the row apart: every word of it in the given phrases."""

    def __init__(self, *phrases, fail=None):
        super().__init__(*[None] * 20)
        self.phrases, self.fail = phrases, fail

    def json_call(self, purpose, system, user, **k):
        if purpose != "asked_list":
            return super().json_call(purpose, system, user, **k)
        if self.fail:
            raise self.fail
        return {"asked": [{"words": w, "kind": "bidder", "scope": "bidder", "of": None, "either": None} for w in self.phrases], "not_asked": []} if self.phrases else None


GST = {"id": "A", "title": "", "requirement": "The bidder should have valid GST registration.", "category": "tax_registration"}


def _evaluated(tmp_path, llm):
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    ctx.llm = llm
    return PL.evaluate(ctx, GST)


@pytest.mark.parametrize("llm", [_Lists(), _Lists(fail=TimeoutError("late")), QualifyLLM(enabled=False)], ids=["no list", "an error", "no model"])
def test_must_not_read_meets_when_the_safeguard_cannot_run(tmp_path, llm):
    got = _evaluated(tmp_path, llm)
    assert got["verdict"] == "Unable to Verify" and got["needs_review"] and got["not_done"] and not got["not_checked"]
    assert _said(got).startswith("The check could not be done") and "Proven: " in _said(got)


def test_a_meets_stands_when_every_word_was_read(tmp_path):
    assert _evaluated(tmp_path, _Lists("valid GST registration"))["verdict"] == "Meets"
    assert _evaluated(tmp_path / "b", QualifyLLM(enabled=False, unguarded="test of the rules alone"))["unguarded"]  # only when the run says why


def test_the_command_line_and_the_app_never_switch_the_safeguard_off():
    from pathlib import Path

    app = Path(PL.__file__).parents[1]
    assert not [p.name for p in app.rglob("*.py") if re.search(r"unguarded\s*=\s*[\"'][^\"']", p.read_text())]


def test_may_this_meets_stand(tmp_path):
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    before = PL._judge_row(ctx, GST)
    ctx.llm = _Lists("valid GST registration")
    assert PL.meets_stands(ctx, GST, before, before["evidence"])["stands"] is True
    row = {**GST, "requirement": "The bidder should have valid GST registration in the State of Sikkim."}
    ctx.llm = _Lists("valid GST registration", "in the State of Sikkim")
    got = PL.meets_stands(ctx, row, before)
    assert got["stands"] is False and got["unread"] == ["in the State of Sikkim"]


def test_partly_met_stays_for_what_was_looked_for_and_is_not_shown():
    met = {"part": "GST", "verdict": "Meets", "explanation": "x"}
    lacking = {"part": "ISO 22301", "verdict": "Unable to Verify", "explanation": "no certificate found"}
    assert S._hold({"verdict": "Meets", "parts": [met]}, [], [{**lacking, "asked_words": "ISO 22301"}], None)["verdict"] == "Partially Meets"
    assert S._hold({"verdict": "Meets", "parts": [met]}, ["in Sikkim"], [], None)["verdict"] == "Unable to Verify"
    assert S._hold({"verdict": "Meets", "parts": [met]}, [], [{**lacking, "asked_of": "OEM"}], None)["verdict"] == "Unable to Verify"


def test_the_legal_forms_of_a_row_are_a_choice(tmp_path):
    """A list that does not mark the forms as branches must not turn 'or a partnership firm' into Does Not Meet."""
    text = "The bidder must be a public limited company or a partnership firm."
    before, after, _ = _row(tmp_path, text, ["legal_entity"], ["a public limited company", "a partnership firm"], _Answers("Public Limited Company", "Public Limited Company"))
    assert before["verdict"] == "Meets" and after["verdict"] == "Meets", _said(after)


def test_a_bracket_belongs_to_the_branch_before_it():
    row = "The bidder shall be a partnership or a joint venture (subject to clause 9)."
    asked = [{"n": 1, "words": "a partnership", "kind": "bidder", "of": None, "either": "a1"}, {"n": 2, "words": "a joint venture", "kind": "bidder", "of": None, "either": "a2"},
             {"n": 3, "words": "(subject to clause 9)", "kind": "limit", "of": None, "either": None}]
    got = S.conditions(row, asked)
    assert len(got) == 1 and [e["either"] for e in got[0].entries] == ["a1", "a2", "a2"]


@pytest.mark.parametrize("words, lead", [("belong to any one of the below categories", True), ("the following criteria", True), ("belong to the ferry category", False), ("any one of the ports", False)])
def test_what_only_announces_a_list_is_no_condition(words, lead):
    assert bool(S._LEAD.fullmatch(words)) is lead


def test_one_condition_alone_does_not_answer_for_the_other_sentences(tmp_path):
    """The rest of the row is not 'unchecked' in the check of one condition."""
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    text = "The bidder should have an office in Maharashtra. The harbour pilot must be licensed by the port."
    row = {"id": "A", "title": "", "requirement": text}
    assert PL._judge_row(ctx, {**row, "_types": ["local_presence"]})["verdict"] == "Unable to Verify"
    assert PL._judge_row(ctx, {**row, "_only": ["local_presence"]})["verdict"] == "Meets"


def test_a_new_subject_inside_a_sentence_is_seen():
    row = "The bidder should have GST registration and the OEM must hold ISO 9001 certification, and the bidder should have an office in Pune."
    asked = [{"n": n, "words": w, "kind": "bidder", "of": None, "either": None} for n, w in enumerate(("GST registration", "ISO 9001 certification", "an office in Pune"), 1)]
    assert [S.other_party(c.sentence) for c in S.conditions(row, asked)] == [None, "OEM", None]


def test_certificate_and_certification_are_one_word():
    assert R._content("certifications") == R._content("certificates")


@pytest.mark.parametrize("words", ["in operation", "operating", "operational"])
def test_in_operation_is_read_as_the_age_and_says_so(tmp_path, words):
    text = f"The bidder should be {words} for at least 3 years."
    _, after, _ = _row(tmp_path, text, ["years_in_business"], [words, ("for at least 3 years", "period", 1)])
    assert not _said(after) and f"'{words}' is read as the age of the company" in after["explanation"]


def test_the_name_of_a_part_is_no_sign_that_its_words_were_read():
    """'At least 50 employees of whom 20 are certified ethical hackers': the check names its part so and counts the 50 only."""
    row = "The bidder should have at least 50 employees of whom 20 are certified ethical hackers."
    whole = {"verdict": "Meets", "requirement": row, "parts": [{"part": "At least 50 employees of whom 20 are certified ethical hacker", "verdict": "Meets", "explanation": "484 on the register"}]}
    shorter = {"verdict": "Meets", "requirement": "The bidder should have at least 50 employees.", "parts": [{"part": "At least 50 employees", "verdict": "Meets", "explanation": "484 on the register"}]}
    assert R._same(R._signature(whole, row), R._signature(shorter, row), "of whom 20 are certified ethical hackers")


def test_the_fixed_words_of_a_check_are_no_sign_either():
    """The check's own label ('before the bid date') must not differ only because 'bid' stood in the phrase that was taken out."""
    row = "Turnover of Rs. 50 crore or 2 times the value of the bid."
    whole = {"verdict": "Meets", "parts": [{"part": "Turnover (years before the bid date)", "verdict": "Meets", "explanation": "63 crore"}]}
    assert R._signature({**whole, "requirement": row}, row) == R._signature({**whole, "requirement": "Turnover of Rs. 50 crore."}, row)


def test_whichever_is_higher_is_no_choice():
    row = "Turnover of Rs. 50 crore or 2 times the value of the bid, whichever is higher."
    asked = [{"n": n, "words": w, "kind": "amount", "of": 1, "either": e} for n, (w, e) in enumerate((("Turnover", None), ("Rs. 50 crore", "a1"), ("2 times the value of the bid", "a2"), ("whichever is higher", None)), 1)]
    assert not any(e["either"] for c in S.conditions(row, asked) for e in c.entries)
    lower = [{**a, "words": a["words"].replace("higher", "lower")} for a in asked]
    assert any(e["either"] for c in S.conditions(row.replace("higher", "lower"), lower) for e in c.entries)


def test_a_word_inside_a_read_phrase_is_asked_by_itself(tmp_path):
    text = "The bidder should be a listed public limited company."
    before, after, llm = _row(tmp_path, text, ["legal_entity"], ["a listed public limited company"])
    assert before["verdict"] == "Meets" and "listed" in _said(after) and any("listed" in x for x in llm.asked)


@pytest.mark.parametrize("phrase, rest", [("Original Equipment Manufacturer (OEM) of ferries", "of ferries"), ("Port Service Provider (OEM)", "Port Service Provider (OEM)"), ("a listed company", "a listed company")])
def test_a_term_with_its_short_form_is_one_word(phrase, rest):
    assert S._spelt_out(phrase).split() == rest.split()


def test_a_rule_reads_only_where_it_reaches_the_meets_itself():
    """The rules find no staff register: that they name another role without the phrase is no sign that anybody was counted."""
    judge = lambda c, crit: {"verdict": "Unable to Verify", "parts": [{"part": "x", "verdict": "Unable to Verify", "explanation": f"nothing for {crit['requirement']}"}]}  # noqa: E731
    met = lambda c, crit: {"verdict": "Meets", "parts": [{"part": "x", "verdict": "Meets", "explanation": f"5 found for {len(crit['requirement'])}"}]}  # noqa: E731
    crit = {"id": "A", "requirement": "5 harbour pilots on the rolls", "_types": ["personnel"]}
    ctx = Ctx(None, QualifyLLM(enabled=False), date(2026, 6, 1), {})
    assert R.read_by_rules(ctx, crit, judge, ["harbour pilots"]) == {} and R.read_by_rules(ctx, crit, met, ["harbour pilots"])


FILL = " The harbour master keeps a register of every ferry that calls at the port during the monsoon and the dry season." * 15


class _PerPiece(_Answers):
    """Lists every piece as one phrase per sentence, and refuses the pieces that hold ``bad``."""

    def __init__(self, bad="nothing"):
        super().__init__(*[None] * 50)
        self.bad, self.lists = bad, []

    def json_call(self, purpose, system, user, **k):
        if purpose != "asked_list":
            return super().json_call(purpose, system, user, **k)
        text = user.split("Text: ", 1)[1].split("\n\nYour last answer")[0]
        self.lists.append(text)
        return {"asked": [{"words": "not printed there" if self.bad in text else text, "kind": "bidder"}], "not_asked": []}


def test_a_long_row_is_split_by_code_before_it_is_listed():
    ctx = Ctx(None, _PerPiece(), date(2026, 6, 1), {})
    row = "The bidder should have valid GST registration." + FILL
    got = S.take_apart(ctx, row)
    assert got["path"] == "pieces" and got["ok"] and len(got["asked"]) > 1 and all(len(x) <= S.PIECE for x in ctx.llm.lists)
    assert [a["n"] for a in got["asked"]] == list(range(1, len(got["asked"]) + 1))


def test_must_not_pass_over_a_piece_without_a_list(tmp_path):
    text = "The bidder should have valid GST registration." + FILL + " The bidder must hold a harbour pilot licence."
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    ctx.llm = _PerPiece("pilot licence")
    listed = S.take_apart(ctx, text)
    assert len(listed["unlisted"]) == 1
    crit = {"id": "A", "title": "", "requirement": text, "_types": ["tax_registration"]}
    got = S.hold(ctx, crit, {"verdict": "Meets", "check_types": ["tax_registration"], "parts": [{"part": "GST", "verdict": "Meets", "explanation": "x"}]}, listed, PL._judge_row)
    assert got["verdict"] == "Unable to Verify" and any("could not be taken apart" in x for x in got["not_checked"])


def test_a_refused_list_falls_back_to_the_clauses_of_the_code():
    ctx = Ctx(None, _PerPiece("GST"), date(2026, 6, 1), {})
    got = S.take_apart(ctx, "The bidder should have valid GST registration, an office in Pune and a turnover of Rs. 1,00,00,000.")
    assert got["path"] == "code" and [a["words"] for a in got["asked"]] == ["The bidder should have valid GST registration", "an office in Pune", "a turnover of Rs. 1,00,00,000"]
    assert not S.take_apart(Ctx(None, _Lists(), date(2026, 6, 1), {}), "The bidder should have valid GST registration.")["ok"]  # no answer: closed


@pytest.mark.parametrize("sentence, only", [
    ("The bidder shall submit an undertaking that it has not been blacklisted by any authority.", True), ("The bidder shall submit an undertaking that its turnover is Rs. 50 crore.", False),
    ("The bidder should have an office in Pune.", False)])
def test_only_a_plain_declaration_needs_no_list(sentence, only):
    assert S._only_declared(sentence) is only


def test_what_was_looked_for_and_not_found_is_not_shown(tmp_path):
    """The office search finds another town: the row is partly met. A licence no check reads stays not checked."""
    text = "The bidder should have valid GST registration and {}."
    looked = _row(tmp_path, text.format("an office in Mumbai"), ["tax_registration"], ["GST registration", "an office in Mumbai"])[1]
    assert looked["verdict"] == "Partially Meets" and _said(looked).startswith("Not shown: 'an office in Mumbai'") and not looked["not_checked"]
    unread = _row(tmp_path / "b", text.format("a harbour pilot licence"), ["tax_registration"], ["GST registration", "a harbour pilot licence"])[1]
    assert unread["verdict"] == "Unable to Verify" and unread["not_checked"] == ["a harbour pilot licence"]


@pytest.mark.parametrize("part, looked", [
    ({"gaps": ["ISO 22301 certificate not found in PMS"], "decided_by": "rule"}, True), ({"gaps": [], "decided_by": "rule"}, False),
    ({"gaps": ["PMS read failed"], "decided_by": "none"}, False), ({"gaps": ["not checked: x"], "decided_by": "none", "unchecked_condition": "x", "formality": True}, False)])
def test_must_not_call_a_check_that_could_not_run_a_search(part, looked):
    assert bool(S._looked_for({"parts": [{"part": "x", "verdict": "Unable to Verify", **part}]})) is looked


class _Silent(_Answers):
    def json_call(self, purpose, system, user, **k):
        return None


def test_a_question_without_an_answer_is_a_technical_fault_not_an_unread_word(tmp_path):
    text = "The bidder should have valid GST registration in the State of Sikkim."
    phrases = ["GST registration", ("in the State of Sikkim", "place", 1)]
    silent = _row(tmp_path, text, ["tax_registration"], phrases, _Silent())[1]
    assert silent["not_done"] == ["in the State of Sikkim"] and not silent["not_checked"] and silent["verdict"] == "Unable to Verify"
    assert _said(silent).startswith("The check could not be done (no answer), run this row again: 'in the State of Sikkim'") and "Not checked" not in _said(silent)
    answered = _row(tmp_path / "b", text, ["tax_registration"], phrases)[1]
    assert answered["not_checked"] == ["in the State of Sikkim"] and not answered["not_done"]


def test_a_phrase_the_model_left_out_got_no_answer(tmp_path):
    text = "The bidder should have valid GST registration in the State of Sikkim for the harbour of Rangpo."
    got = _row(tmp_path, text, ["tax_registration"], ["GST registration", "in the State of Sikkim", "for the harbour of Rangpo"], _Answers(None))[1]
    assert len(got["not_checked"]) == 1 and len(got["not_done"]) == 1  # one answer for two questions


def test_a_paper_the_bidder_writes_is_listed_and_does_not_hold_the_row(tmp_path):
    text = "The bidder should have valid GST registration. Submit company profile and covering letter on its letterhead."
    got = _row(tmp_path, text, ["tax_registration"], ["GST registration", "company profile", "covering letter on its letterhead"])[1]
    assert got["verdict"] == "Meets", _said(got)  # the profile is listed by the check already: once is enough
    assert sorted(a for a in got["actions"] if a.startswith("to enclose")) == ["to enclose with the bid: company / organisational profile", "to enclose with the bid: covering letter on its letterhead"]


@pytest.mark.parametrize("words, own", [
    ("organizational profile", True), ("bank account details", True), ("duly filled in tender form", True), ("undertaking on letter head", True), ("self-declaration as per Annexure B", True),
    ("banker's certificate", False), ("cancelled cheque", False), ("bank solvency certificate", False), ("undertaking that its turnover is Rs. 50 crore", False), ("CA certificate on letterhead", False),
    ("client's letter", False), ("company profile certified by a chartered accountant", False)])
def test_must_not_take_a_paper_somebody_else_issues_for_the_bidders_own(words, own):
    assert bool(S._SELF_WRITTEN.fullmatch(words)) is own


def test_the_first_line_reaches_the_screen(tmp_path):
    from backend.app.evidence_check import _shape_criterion

    after = _row(tmp_path, "The bidder should have valid GST registration in the State of Sikkim.", ["tax_registration"], ["GST registration", ("in the State of Sikkim", "place", 1)])[1]
    shaped = _shape_criterion(after)
    assert shaped["not_checked"] == ["in the State of Sikkim"] and shaped["verdict"] == "Unable to Verify"
    assert _shape_criterion({"verdict": "Meets"})["not_checked"] == []
