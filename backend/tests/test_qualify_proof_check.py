"""The second judge (proof_check.py): code trusts nothing it says, and everything that goes wrong means the Meets does not stand."""
import sys

import pytest

from backend.app.qualify import proof_check as pc
from backend.app.qualify import proof_figures as F

NAME = "SAMPLE SOFTWARE LIMITED"
CA = f"We certify the annual turnover of {NAME}:\nFinancial Year | Turnover (Rs.)\n2023-24 | 58,00,00,000\n2024-25 | 61,00,00,000\n2025-26 | 70,00,00,000\n"
ROWS = [[1, "2023-24 | 58,00,00,000", "2023-24"], [1, "2024-25 | 61,00,00,000", "2024-25"], [1, "2025-26 | 70,00,00,000", "2025-26"]]


class Model:
    enabled, judge_model = True, "made-up"

    def __init__(self, listed, rejected=None):
        self.answers = {"proof_list": listed, "proof_reject": rejected or {"reason": "", "words": "", "reject": "no"}}
        self.asked = []

    def json_call(self, purpose, system, user, **_):
        self.asked.append((purpose, user))
        got = self.answers[purpose]
        if isinstance(got, Exception):
            raise got
        return got


def case(condition, text=CA, kind="CA Certificate", quote="2023-24 | 58,00,00,000", day="2026-08-01"):
    return {"condition": condition, "proof_asked": "", "bid_date": "2026-11-20", "tender": {}, "bidder": {"name": NAME, "pan": None, "cin": None},
            "row": {"verdict": "Meets", "explanation": "SECRET VERDICT"}, "pages": {"a.pdf": {"1": text}},
            "evidence": [{"id": "E1", "paper": "a.pdf", "type": kind, "date": day, "client": None, "project": None, "page": 1, "quote": quote, "fact": "SECRET FACT"}]}


def entry(words, proof, shown="yes", **k):
    return {"words": words, "who": "bidder", "proof": proof, "shown": shown, **k}


T = "The bidder should have an average annual turnover of Rs. {} crore in the last three financial years"


def test_shown_and_calculated_stands_and_the_first_answer_is_never_seen():
    m = Model({"asked": [entry("average annual turnover of Rs. 60 crore in the last three financial years", ROWS)]})
    got = pc.judge(case(T.format(60)), m)
    assert got["stands"] and got["model_calls"] == 2
    assert not any("SECRET" in user for _, user in m.asked)


@pytest.mark.parametrize("condition,asked", [
    (T.format(65), [entry("average annual turnover of Rs. 65 crore in the last three financial years", ROWS)]),                       # average is 63
    (T.format(60) + ", with a minimum of Rs. 60 crore in each year", [entry("average annual turnover of Rs. 60 crore in the last three financial years, with a minimum of Rs. 60 crore in each year", ROWS)]),
    (T.format(50) + " and a certificate from NASSCOM", [entry("average annual turnover of Rs. 50 crore in the last three financial years", ROWS)]),  # a demand nobody lists
    (T.format(50), [entry("average annual turnover of Rs. 50 crore in the last three financial years", [[1, "2025-26 | 99,00,00,000", "2025-26"]])]),  # not in the paper
    (T.format(50), [entry("average yearly turnover of Rs. 50 crore", ROWS)]),                                                             # not the condition's words
    (T.format(50), [entry("average annual turnover of Rs. 50 crore in the last three financial years", ROWS, shown="cannot tell")]),
])
def test_what_is_not_shown_does_not_stand(condition, asked):
    got = pc.judge(case(condition), Model({"asked": asked}))
    assert got["stands"] is False and got["not_shown"] and got["model_calls"] == 1


@pytest.mark.parametrize("answer", [None, {}, {"asked": "x"}, {"asked": [1]}, TimeoutError(), ValueError("x")])
def test_fails_closed(answer):
    got = pc.judge(case(T.format(50)), Model(answer))
    assert got["stands"] is False and got["error"] and got["not_shown"] == []  # 'run it again', never 'not shown'


@pytest.mark.parametrize("rejected", [{}, {"reject": "maybe"}, {"reject": "yes", "words": "annual turnover from exports", "reason": "x"}, {"reject": "no", "words": "average annual turnover from exports", "reason": "x"}, TimeoutError()])
def test_the_second_question_fails_closed(rejected):
    m = Model({"asked": [entry("average annual turnover of Rs. 50 crore in the last three financial years", ROWS)]})
    m.answers["proof_reject"] = rejected
    got = pc.judge(case(T.format(50)), m)
    assert got["stands"] is False and bool(got["error"]) != bool(got["not_shown"])
    assert bool(got["error"]) is (not isinstance(rejected, dict) or rejected.get("reject") not in ("yes", "no"))
    assert got["remark"]["stands"] is True


def test_no_model_no_meets():
    class Off:
        enabled = False
    assert pc.judge(case(T.format(50)), Off())["stands"] is False


@pytest.mark.parametrize("text,kind,day", [
    ("KALPATRI DATA PRIVATE LIMITED\nISO/IEC 27001:2022\nExpiry Date: 11/01/2028", "ISO Certificate", None),
    (f"{NAME}\nISO/IEC 27001:2022\nExpiry Date: 11/01/2025", "ISO Certificate", None),
    (f"{NAME}\nISO/IEC 27001:2022\nThis certificate is SUSPENDED", "ISO Certificate", None),
    (f"{NAME}\nISO/IEC 27001:2022\nExpiry Date: 11/01/2028", "ISO Certificate", "2026-12-15"),
])
def test_a_paper_that_does_not_count(text, kind, day):
    m = Model({"asked": [entry("ISO 27001 certificate", [[1, "ISO/IEC 27001:2022", ""]])]})
    assert pc.judge(case("The bidder must have ISO 27001 certificate", text, kind, "ISO/IEC 27001:2022", day), m)["stands"] is False


def test_the_year_of_an_amount_comes_from_the_page_not_from_the_judge():
    page = "Particulars\n2023-24 2024-25 2025-26\nNet Worth\n4,10,00,000\n5,20,00,000\n6,90,00,000\n"
    assert [F.table_year(page, page.index(x)) for x in ("4,10", "5,20", "6,90")] == [2023, 2024, 2025]


def test_nothing_is_written(monkeypatch):
    monkeypatch.setenv("ARENA_LOCKED", "1")
    written, on = [], [True]

    def hook(event, args):
        if on[0] and event == "open" and isinstance(args[1], str) and set(args[1]) & set("wax+"):
            written.append(args[0])
        elif on[0] and event in ("os.mkdir", "os.rename", "subprocess.Popen"):
            written.append(event)
    sys.addaudithook(hook)
    pc.judge(case(T.format(50)), Model({"asked": [entry("average annual turnover of Rs. 50 crore in the last three financial years", ROWS)]}))
    on[0] = False
    assert written == []


@pytest.mark.parametrize("day,stands", [("2022-05-05", True), ("2016-05-05", False)])
def test_a_date_beside_the_quote_counts_only_when_the_paper_states_it(day, stands):
    text = f"Work Order dated 05/05/2022\nTo {NAME}\nImplementation of ERP software"
    m = Model({"asked": [entry("4 years of experience in ERP implementation", [[1, "Implementation of ERP software", day]])]})
    assert pc.judge(case("The bidder should have 4 years of experience in ERP implementation", text, "Work Order", "Implementation of ERP software", "2022-05-05"), m)["stands"] is stands


@pytest.mark.parametrize("years,stands", [("2023-24, 2024-25 and 2025-26", True), ("2022-23, 2023-24 and 2024-25", False)])
def test_stated_average_counts_only_for_the_years_asked(years, stands):
    text = f"Turnover of {NAME}\nFY 2023-24, FY 2024-25, FY 2025-26\nAverage Turnover 63,00,00,000\n"
    words = f"average annual turnover of Rs. 60 crore in the financial years {years}"
    m = Model({"asked": [entry(words, [[1, "Average Turnover 63,00,00,000", ""]])]})
    assert pc.judge(case(f"The bidder should have an {words}", text), m)["stands"] is stands


@pytest.mark.parametrize("words,reason,stands", [("average annual turnover", "x", True), ("The bidder", "the paper is another company's", False), ("turnover", "exports are not shown", True)])
def test_a_reason_must_name_something_not_shown(words, reason, stands):
    m = Model({"asked": [entry("average annual turnover of Rs. 60 crore in the last three financial years", ROWS)]}, {"reason": reason, "words": words, "reject": "yes"})
    assert pc.judge(case(T.format(60)), m)["stands"] is stands


@pytest.mark.parametrize("change", [{"proof_asked": None}, {"tender": None}, {"tender": {"title": None, "estimated_value": None}}, {"bidder": {"name": NAME, "pan": None, "cin": None}}, {"row": None}])
def test_empty_fields_do_not_disturb(change):
    m = Model({"asked": [entry("average annual turnover of Rs. 60 crore in the last three financial years", ROWS)]})
    assert pc.judge({**case(T.format(60)), **change}, m)["stands"] is True


@pytest.mark.parametrize("change", [{"bid_date": None}, {"evidence": None}, {"evidence": []}, {"pages": None}, {"condition": None}, {"bidder": None}])
def test_missing_essentials_never_stand_by_accident(change):
    m = Model({"asked": [entry("average annual turnover of Rs. 65 crore in the last three financial years", ROWS)]})
    assert pc.judge({**case(T.format(65)), **change}, m)["stands"] is False


@pytest.mark.parametrize("field", ["type", "date", "client", "project", "page", "fact", "read_by"])
def test_an_empty_field_of_the_evidence(field):
    c = case(T.format(60))
    c["evidence"][0][field] = None
    m = Model({"asked": [entry("average annual turnover of Rs. 60 crore in the last three financial years", ROWS)]})
    assert pc.judge(c, m)["stands"] is True


def paper(text, kind="CA Certificate"):
    return pc.Paper({"n": 1, "type": kind, "text": text, "date": None}, {}, {"name": NAME})


def test_pieces_of_a_page_are_a_quote_unless_a_not_is_left_out():
    assert paper("Registration Certificate\nForm GST REG-06\nRegistration Number : 27AAA\nLegal Name SAMPLE").quote("Registration Certificate Registration Number : 27AAA Legal Name")
    assert paper("The firm has completed the work order and has not been paid for the ERP project in Pune").quote("The firm has completed the ERP project in Pune") is None


def test_only_the_year_of_a_row_is_quoted():
    m = Model({"asked": [entry("average annual turnover of Rs. 60 crore in the last three financial years", [[1, y, ""] for y in ("2023-24", "2024-25", "2025-26")])]})
    assert pc.judge(case(T.format(60)), m)["stands"] is True
    m.answers["proof_list"] = {"asked": [entry("average annual turnover of Rs. 65 crore in the last three financial years", [[1, y, ""] for y in ("2023-24", "2024-25", "2025-26")])]}
    assert pc.judge(case(T.format(65)), m)["stands"] is False


def test_the_age_of_the_company_is_not_years_in_a_line_of_work():
    text = f"Certificate of Incorporation\n{NAME}\nDate of Incorporation: 14/02/2008"
    words = "10 years of experience in software development"
    m = Model({"asked": [entry(words, [[1, "Date of Incorporation: 14/02/2008", ""]])]})
    assert pc.judge(case(f"The bidder should have {words}", text, "Incorporation Certificate", "14/02/2008", None), m)["stands"] is False
    m = Model({"asked": [entry("in existence for 10 years", [[1, "Date of Incorporation: 14/02/2008", ""]])]})
    assert pc.judge(case("The bidder should be in existence for 10 years", text, "Incorporation Certificate", "14/02/2008", None), m)["stands"] is True


@pytest.mark.parametrize("words,stands", [("In case of MSME the turnover is not considered", True), ("The bidder should have an office in Patna", False)])
def test_a_rule_of_counting_is_believed_only_when_it_is_one(words, stands):
    m = Model({"asked": [entry("average annual turnover of Rs. 60 crore in the last three financial years", ROWS), entry(words, [], shown="rule")]})
    assert pc.judge(case(T.format(60) + ". " + words), m)["stands"] is stands


def test_years_the_judge_did_not_copy_are_read_from_the_paper_itself():
    m = Model({"asked": [entry("average annual turnover of Rs. 60 crore in the last three financial years", ROWS[:1])]})
    assert pc.judge(case(T.format(60)), m)["stands"] is True
    m.answers["proof_list"] = {"asked": [entry("average annual turnover of Rs. 65 crore in the last three financial years", ROWS[:1])]}
    assert pc.judge(case(T.format(65)), m)["stands"] is False
    m.answers["proof_list"] = {"asked": [entry("average annual turnover of Rs. 60 crore in the last three financial years", ROWS[:1])]}
    assert pc.judge(case(T.format(60), CA.replace("2024-25 | 61,00,00,000", "2024-25 | not yet audited")), m)["stands"] is False


@pytest.mark.parametrize("crore,missing,stands", [(60, "average is less than Rs. 60 crore", True), (65, "average is less than Rs. 65 crore", False), (60, "turnover of the group, not of the bidder", False)])
def test_only_a_sum_of_the_judge_is_overruled_by_the_calculation(crore, missing, stands):
    m = Model({"asked": [entry(f"average annual turnover of Rs. {crore} crore in the last three financial years", ROWS, shown="no", missing=missing)]})
    assert pc.judge(case(T.format(crore)), m)["stands"] is stands


def test_the_remark_says_what_list_and_code_alone_would_have_said():
    asked = {"asked": [entry("average annual turnover of Rs. 60 crore in the last three financial years", ROWS)]}
    got = pc.judge(case(T.format(60)), Model(asked, {"reject": "yes", "words": "The bidder", "reason": "another company's paper"}))
    assert got["stands"] is False and got["remark"] == {"stands": True, "model_calls": 1}
    got = pc.judge(case(T.format(65)), Model({"asked": [entry("average annual turnover of Rs. 65 crore in the last three financial years", ROWS)]}))
    assert got["stands"] is False and got["remark"] == {"stands": False, "model_calls": 1}


@pytest.mark.parametrize("answer", [None, TimeoutError(), {"asked": []}])
def test_the_remark_is_always_true_or_false(answer):
    assert pc.judge(case(T.format(50)), Model(answer))["remark"]["stands"] is False
    assert pc.judge({}, Model(answer))["remark"]["stands"] is False


def test_repeated_questions_are_counted():
    class Counting(Model):
        calls: list = []

        def json_call(self, purpose, system, user, **_):
            self.calls = self.calls + ([1, 1] if purpose == "proof_list" else [1])
            return super().json_call(purpose, system, user)
    got = pc.judge(case(T.format(60)), Counting({"asked": [entry("average annual turnover of Rs. 60 crore in the last three financial years", ROWS)]}))
    assert got["model_calls"] == 3 and got["remark"]["model_calls"] == 2


@pytest.mark.parametrize("names,kind", [
    (["Work Order", "Work Done Certificate", "Execution Order", "PO copy", "Letter of Intent", "Service Agreement", "Project Completion Certificate", "Experience letter"], "work"),
    (["Certificate of Incorporation", "COI", "GST Certificate", "Form GST REG-06", "PAN Card Copy", "e-PAN", "MOA"], "founding"),
    (["ISO Quality Certificate", "CMMI appraisal letter", "Bank Solvency Certificate"], "assessed"),
    (["Audited Accounts", "Balance sheet and P&L", "Annual Financial Statements"], "accounts"),
    (["CA Certificate", "Chartered Accountant Certificate", "Auditor's certificate of turnover"], "auditor"),
])
def test_what_a_paper_is_by_its_usual_names(names, kind):
    from backend.app.qualify import proof_text as X
    assert {n: X.kind(n, "") for n in names} == {n: kind for n in names}


def test_stopped_and_not_shown_never_come_together():
    good, bad = [entry("average annual turnover of Rs. 60 crore in the last three financial years", ROWS)], [entry("average annual turnover of Rs. 65 crore in the last three financial years", ROWS)]
    got = pc.judge(case(T.format(60)), Model({"asked": good}))
    assert got["stands"] is True and got["not_shown"] == [] and got["error"] is None
    got = pc.judge(case(T.format(65)), Model({"asked": bad}))
    assert got["stands"] is False and got["not_shown"] and got["error"] is None
    assert pc.judge({**case(T.format(60)), "bid_date": "soon"}, Model({"asked": good}))["error"]


def test_the_matcher_calls_it_with_its_own_model():
    class Run:
        llm = Model({"asked": [entry("average annual turnover of Rs. 60 crore in the last three financial years", ROWS)]})
    assert pc.winner(Run, case(T.format(60)))["stands"] is True and Run.llm.asked


@pytest.mark.parametrize("rest, stands", [("", True), (" as lead member of a consortium", False), (" in joint venture", False), (" as a partner firm", False), (" at a minimum", True)])
def test_the_part_in_which_the_work_was_done_is_a_condition(rest, stands):
    quote = "has successfully completed the dairy management software project"
    page = f"Completion Certificate. This is to certify that {NAME} {quote} for the Alpha Milk Federation on 12.03.2025. Sd/- Managing Director"
    asked = [entry("completed one dairy management software project", [[1, quote]])]
    assert pc.judge(case(f"The bidder should have completed one dairy management software project{rest}.", page, "Completion Certificate", quote), Model({"asked": asked}))["stands"] is stands
