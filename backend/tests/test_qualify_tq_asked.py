"""The checklist of what a row asks: code keeps every asked word, whatever the model answers. No model is called."""
import pytest

from backend.app.qualify_tq import asked as A

@pytest.fixture(autouse=True)
def _own_guard(monkeypatch):
    """These tests are about the rows, not about who has the last word: our own guard, whatever the setting in the code."""
    from backend.app.qualify_tq import stand as last
    monkeypatch.setattr(last, "MODE", "own"), monkeypatch.setattr(last, "WINNER", None)


ROW = "The bidder should have been awarded three contracts for hospital laundry services during the past 5 years. Copies of letter of award to be enclosed."


class Says:
    """Gives the prepared answers one after the other and keeps the questions."""
    judge_model = "judge"

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def json_call(self, purpose, system, user, **kw):
        self.asked.append(user)
        return self.answers.pop(0) if self.answers else None


def entry(words, kind="work", **kw):
    return {"words": words, "kind": kind, "scope": "all projects", "of": None, "either": None, **kw}


FULL = [entry("awarded", "state"), entry("three", "count"), entry("contracts"), entry("for hospital laundry services", "limit", of=3), entry("during the past 5 years", "period")]
REST = [{"words": "Contracts awarded", "why": "heading"}, {"words": "Copies of letter of award to be enclosed", "why": "papers"}]


def test_a_complete_list_is_accepted_at_once():
    llm = Says({"asked": FULL, "not_asked": REST})
    got = A.checklist(llm, "Contracts awarded", ROW)
    assert got["ok"] and got["tries"] == 1 and [a["n"] for a in got["asked"]] == [1, 2, 3, 4, 5] and got["asked"][3]["of"] == 3


def test_a_word_of_the_sentence_is_not_excused_by_the_heading_and_is_asked_for_again():
    llm = Says({"asked": FULL[1:], "not_asked": REST}, {"asked": FULL, "not_asked": REST})
    got = A.checklist(llm, "Contracts awarded", ROW)
    assert got["ok"] and got["tries"] == 2 and "awarded" in llm.asked[1].rsplit("Wrong with it", 1)[1]


def test_a_number_alone_stays_an_entry_and_empty_words_do_not():
    got = A.checklist(Says({"asked": [entry("three", "count"), entry("Tax portals"), entry("is necessary", "limit")], "not_asked": []}), "", "three Tax portals is necessary")
    assert got["ok"] and [a["words"] for a in got["asked"]] == ["three", "Tax portals"]


def test_the_plural_in_brackets_is_no_word_without_a_place():
    text = "The bidder(s) should have completed Tax portals for Municipal Corporation(s)"
    got = A.checklist(Says({"asked": [entry("completed", "state"), entry("Tax portals"), entry("for Municipal Corporation", "client")], "not_asked": []}), "", text)
    assert got["ok"] and got["tries"] == 1


def test_a_list_that_stays_incomplete_or_no_answer_is_not_ok():
    short = {"asked": FULL[1:], "not_asked": REST}
    assert A.checklist(Says(short, short, short), "Contracts awarded", ROW)["ok"] is False
    assert A.checklist(Says(), "Contracts awarded", ROW)["ok"] is False


def test_words_the_row_does_not_have_are_refused():
    got = A.checklist(Says(*[{"asked": FULL + [entry("in Kerala", "place")], "not_asked": REST}] * 3), "Contracts awarded", ROW)
    assert not got["ok"] and "in Kerala" in " ".join(got["problems"])


@pytest.mark.parametrize("phrase, why, back", [
    ("Only work in the State of Goa counts", "explanation", True), ("At least 12 welders", "heading", True), ("Roll out in dairy unions / milk federations", "heading", True),
    ("Technical Capability and Legal Status", "heading", False), ("The System Integrator should have", "explanation", False), ("(Rupees Five Crores only)", "explanation", False), ("Go-live certificates from at least ten (10) clients", "papers", True),
    ("Balance sheets of the last three years", "papers", False), ("See the format in Annexure", "explanation", False)])
def test_a_phrase_of_weight_filed_as_not_asked_comes_back(phrase, why, back):
    got = A.checklist(Says({"asked": [entry("Tax portal")], "not_asked": [{"words": phrase, "why": why}]}), "", "Tax portal. " + phrase)
    assert got["ok"] and ([a["words"] for a in got["asked"] if a["kind"] == "unclear"] == [phrase]) is back


def test_branches_keep_their_marks_and_a_single_branch_is_no_choice():
    text = "One work of 80 lakh or two works of 50 lakh in India"
    asked = [entry("One work", "count", either="b1"), entry("of 80 lakh", "amount", either="b1"), entry("two works", "count", either="b2"), entry("of 50 lakh", "amount", either="b2"), entry("in India", "place", either="c1")]
    got = A.checklist(Says({"asked": asked, "not_asked": []}), "", text)
    assert [a["either"] for a in got["asked"]] == ["b1", "b1", "b2", "b2", None]


@pytest.mark.parametrize("condition, others, why", [
    (">=3 satisfactory audits", ["Data migration"], "counting"), ("At least 20 banks", ["Urban co-operative banks"], "counting"),
    ("At least 20 urban banks", ["Core banking"], None),                      # 'urban' stands in no other condition
    ("Proof: list with year and phone number", ["Data migration"], "paperwork"),
    ("Client is a bank", ["Data migration"], None), ("Data migration", [], None), (">=3 satisfactory audits", [], None)])
def test_only_what_is_no_condition_of_one_project_is_taken_out(condition, others, why):
    row = "Data migration for urban banks, satisfactory audits. A list with year and phone number shall be enclosed."
    got = {"ok": True, "asked": [], "not_asked": [{"words": "A list with year and phone number shall be enclosed", "why": "papers"}]}
    assert A.not_asked_of_a_project(condition, others, row, got) == why


@pytest.mark.parametrize("asked, marks, back", [
    ("ERP experience", "10 Marks per project under a single work order", True), ("ERP experience", "5 marks for each completed project for a municipal body", True),
    ("ERP experience", "2 marks per project of Rs 2 crore or more", True), ("ERP experience", "2 marks per project in the last 5 years", True),
    ("Past experience", "Count only those projects which are live: 5 marks each", True), ("web portals", "3 universities: 10 marks; 1 university: 4 marks", True),
    ("web portals for universities", "3 universities: 10 marks; 1 university: 4 marks", False), ("ERP projects", "1-2 projects: 5 marks; 3 or more projects: 10 marks", False),
    ("ERP projects", "5 marks per project (Max 4 Projects)", False), ("ERP projects", "Full marks if complied, otherwise zero", False), ("ERP projects", "maximum score as 25 marks", False),
    ("ERP projects", "Marks: 10 (ten) for compliance, partial marks not admissible", False), ("Years in business", "5 to 10 yrs = 5 marks; > 10 yrs = 10 marks", False)])
def test_a_condition_filed_under_marks_is_asked_and_plain_marking_is_not(asked, marks, back):
    got = A.checklist(Says({"asked": [entry(asked)], "not_asked": [{"words": marks, "why": "marks"}]}), "", f"{asked}. {marks}")
    assert got["ok"] and ([a["words"] for a in got["asked"] if a["kind"] == "unclear"] == [marks]) is back
