"""The technical marks do not add up: a wrong total, a missed row, or the tender's own contradiction."""
import copy

import pytest

from backend.app.rubric.marks import printed_totals, settle_marks
from backend.app.rubric.normalise import rubric_problem
from backend.app.rubric.repair import marks_conflict, missing_marks_hint

ROWS = [("1", "Average annual turnover of the bidder", 20), ("2", "Similar projects completed in five years", 30), ("3", "Quality certificates held", 10), ("4", "Proposed team and methodology", 25), ("5", "Presentation and demonstration", 15)]


def page(n, rows, head=True, text="", total=None):
    tr = lambda cells: "<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"  # noqa: E731
    body = (tr(("S.No", "Technical evaluation criteria", "Max. Marks")) if head else "") + "".join(tr(r) for r in rows) + (tr(("", "Total", total)) if total else "")
    return {"file": "rfp.pdf", "page": n, "text": f"{text}\n<table>{body}</table>"}


def rubric(rows, total=100):
    return {"tender_meta": {"title": "x"}, "pq_criteria": [{"id": "PQ-1"}], "evaluation_method": {"type": "QCBS", "total_technical_marks": total},
            "tq_criteria": [{"id": f"TQ-{i}", "rfp_sl_no": n, "title": t, "description": t, "max_marks": m, "rfp_page": "p.7"} for i, (n, t, m) in enumerate(rows, 1)]}


@pytest.mark.parametrize("gone", range(5))
@pytest.mark.parametrize("split", [5, 3])  # on one page, or continued on the next
def test_a_missed_row_is_read_from_the_printed_table(gone, split):
    pages = [page(7, ROWS[:split], total=100 if split == 5 else None)] + ([page(8, ROWS[split:], head=False, total=100)] if split < 5 else [])
    r = rubric([x for i, x in enumerate(ROWS) if i != gone])
    check = settle_marks(r, pages)
    new = r["tq_criteria"][-1]
    assert check["verdict"] == "rows_recovered" and (new["title"], new["max_marks"]) == (ROWS[gone][1], ROWS[gone][2]) and new["needs_review"] and new["recovered_from_table"]
    assert new["rfp_page"] == ("p.8" if split < 5 and gone >= split else "p.7") and rubric_problem(r) == "" and marks_conflict(r) == ""
    again = copy.deepcopy(r)
    assert settle_marks(again, pages) is None and again == r


def test_a_row_without_a_number_and_two_missed_rows_are_found():
    rows = ROWS[:4] + [("", "Presentation before the committee", 15)]
    r = rubric(rows[:3])
    assert settle_marks(r, [page(7, rows, total=100)])["verdict"] == "rows_recovered" and [t["max_marks"] for t in r["tq_criteria"][3:]] == [25, 15]


@pytest.mark.parametrize("lines", [
    "10.1 Technical Evaluation (80 Marks)\n10.2 Financial Evaluation (20 Marks)", "Technical score: maximum 80 marks\nFinancial score: maximum 20 marks", "The technical bid carries 80 marks.\nThe price bid carries 20 marks.",
])
def test_a_total_that_includes_the_financial_part_is_corrected(lines):
    r = rubric([("1", "Demonstration", 35), ("2", "Compliance", 25), ("3", "Experience", 20)])
    check = settle_marks(r, [{"file": "rfp.pdf", "page": 7, "text": lines}])
    assert check["verdict"] == "total_corrected" and r["evaluation_method"]["total_technical_marks"] == 80 and r["evaluation_method"]["total_technical_marks_by_model"] == 100 and rubric_problem(r) == ""


@pytest.mark.parametrize("line", ["Technical Evaluation (80 marks) ........ 36", "Bidders securing a minimum technical score of 80 marks qualify.", "Illustration: a bidder obtaining a technical score of 80 marks"])
def test_contents_pass_marks_and_examples_are_no_total(line):
    assert printed_totals([{"page": 1, "text": line}]) == ({}, {})


def test_a_contradiction_of_the_tender_is_no_missed_row():
    rows = [("A.1", "Core functions of the product", 30), ("", "Core Subtotal", 30), ("B.1", "Allied applications offered", 40), ("B.2", "Site visit by the committee", 25), ("", "Allied Subtotal", 65)]
    r = rubric([x for x in rows if "Subtotal" not in x[1]])
    check = settle_marks(r, [page(7, rows, text="scored out of 100 marks")])
    assert check["verdict"] == "tender_inconsistent" and len(r["tq_criteria"]) == 3 and rubric_problem(r) == "" and marks_conflict(r) == ""
    assert "95" in r["ambiguities"][0]["issue"] and "100" in r["ambiguities"][0]["issue"]


def test_when_the_table_does_not_explain_the_gap_nothing_is_invented():
    r = rubric(ROWS[:3])
    check = settle_marks(r, [page(7, ROWS[:3] + [("4", "Something else entirely", 5)])])
    assert check["verdict"] == "unresolved" and len(r["tq_criteria"]) == 3 and "add up to 60" in rubric_problem(r)
    hint = missing_marks_hint(check)
    assert "40 marks are not covered" in hint and "Something else entirely" in hint and "next page" in hint


def test_slabs_and_payment_milestones_are_not_taken_for_missed_rows():
    rows = [("1", "Turnover of the bidder", 20), ("1.1", "Rs 5 crore to 10 crore", 10), ("", "Above 10 crore", 20), ("2", "Similar projects completed", 80)]
    pay = [("1", "Payment on delivery", 10), ("2", "Payment on go live", 90)]
    r = rubric([("2", "Similar projects completed", 70)])
    assert settle_marks(r, [page(7, rows, total=100), page(8, pay)])["verdict"] == "unresolved"
