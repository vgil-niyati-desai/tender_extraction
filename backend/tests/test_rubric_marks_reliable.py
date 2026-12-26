"""Technical marks that do not add up: repaired from the row's own steps when everything then fits, else said to be unreliable."""
from types import SimpleNamespace

from backend.app.rubric.marks import marks_from_steps, say_if_reliable, scoring_tables
from backend.app.rubric.relations import scored_not_required
from backend.app.rubric.repair import marks_conflict


def tq(sl, marks, steps=(), **k):
    return {"id": f"TQ-{sl}", "rfp_sl_no": sl, "title": f"item {sl}", "max_marks": marks, "slabs": [{"label": str(n), "marks": m} for n, m in enumerate(steps)], **k}


def rubric(*rows, total=100):
    return {"evaluation_method": {"total_technical_marks": total}, "tq_criteria": list(rows)}


SOURCES = SimpleNamespace(base=[SimpleNamespace(text="Part 2 score = marks obtained / 100 * 60")])


def test_a_heading_with_steps_of_its_own_is_a_row():
    r = rubric(tq("1.1", 30.0), tq("1.2", 0.0, (2, 6), is_group=True), tq("1.2(b)", 4.0), tq("2.1", 55.0), tq("2.2", 45.0))
    assert marks_conflict(r)
    assert marks_from_steps(r, SOURCES) == 1 and not marks_conflict(r)
    row = r["tq_criteria"][1]
    assert row["max_marks"] == 6 and row["max_marks_from_steps"] and "is_group" not in row
    assert r["tq_criteria"][3]["max_marks"] == 33 and r["tq_criteria"][3]["raw_max_marks"] == 55


def test_steps_are_not_used_when_the_total_still_does_not_fit_or_fitted_before():
    r = rubric(tq("1", 30.0), tq("2", 0.0, (2, 5)), tq("3", 20.0))
    assert marks_from_steps(r, SOURCES) == 0 and r["tq_criteria"][1]["max_marks"] == 0
    fits = rubric(tq("1", 100.0), tq("2", 0.0, (5,)))
    assert marks_from_steps(fits, SOURCES) == 0


def test_the_steps_of_a_part_are_not_counted_twice():
    r = rubric(tq("1", 95.0), tq("2", 0.0, (2, 5), is_group=True), tq("2(a)", 3.0, (2, 5)))
    assert marks_from_steps(r, SOURCES) == 0


SCHEME = "Stage A (30% weight in the score) capability Stage B (70% weight in the score) talk"


def test_two_scoring_tables_are_said_and_nothing_is_scored():
    two = [{"file": "t.pdf", "page": n, "text": SCHEME if n in (4, 15) else "text"} for n in range(1, 20)]
    assert scoring_tables(two) == ["p.4", "p.15"]
    assert scoring_tables([p for p in two if p["page"] != 15]) == []
    r = rubric(tq("1", 100.0))  # even when one table alone fits the total
    assert say_if_reliable(r, two) is False and "p.4, p.15" in r["evaluation_method"]["marks_note"] and r["tq_criteria"][0]["needs_review"]


def test_marks_that_do_not_add_up_are_not_reliable_until_they_do():
    r = rubric(tq("1", 80.0))
    assert say_if_reliable(r, []) is False and "80" in r["evaluation_method"]["marks_note"]
    r["tq_criteria"].append(tq("2", 20.0))
    assert say_if_reliable(r, []) is True and "marks_note" not in r["evaluation_method"] and not r["tq_criteria"][0]["needs_review"]
    assert say_if_reliable({"evaluation_method": {}, "tq_criteria": []}, []) is None
    r["tq_criteria"].pop()
    r["evaluation_method"]["marks_check"] = {"verdict": "tender_inconsistent", "rows_sum": 80, "stated_total": 100}  # every printed row is there
    assert say_if_reliable(r, []) is False
    assert "contradicts itself" in r["evaluation_method"]["marks_note"] and "80" in r["evaluation_method"]["marks_note"]


def test_a_scored_item_with_its_paper_is_no_condition():
    scored = [{"id": "TQ-4", "rfp_sl_no": "4", "title": "Depot in the State", "description": "Shown by a depot in Goa, Panaji or Margao with qualified drivers", "rfp_page": "p.29"}]
    asked = {"id": "PQ-H1", "rfp_sl_no": "4", "requirement": "Shown by a depot in Goa, Panaji or Margao with qualified drivers. Paper needed: lease deed or tax receipt", "rfp_page": "p.29"}
    pages = {("", 29): "Marks 5"}
    assert scored_not_required(asked, scored, pages)


def test_the_text_of_a_scored_row_holds_all_its_printed_steps():
    from backend.app.rubric.marks import whole_scored_text

    page = {"file": "t.pdf", "page": 4, "text": "7.\nTurnover of the firm in the last three years as per the audited\naccounts.\nRs. 3 to 6 Crore\n \n5\n \n10\n> Rs. 6 Crore\n \n10\n8.\nDemonstration of the pumps on the site of the Board\n5"}
    cut = "7. Turnover of the firm in the last three years as per the audited accounts. Rs. 3 to 6 Crore 5"
    steps = [{"label": "Rs. 3 to 6 Crore", "marks": 5}, {"label": "> Rs. 6 Crore", "marks": 10}]
    r = {"tq_criteria": [{"id": "TQ-7", "rfp_page": "p.4", "clause_text": cut, "slabs": steps},
                         {"id": "TQ-8", "rfp_page": "p.4", "clause_text": "8. Demonstration of the pumps on the site of the Board 5", "slabs": []}]}
    assert whole_scored_text(r, [page]) == 1
    text = " ".join(r["tq_criteria"][0]["clause_text"].split())
    assert text.endswith("> Rs. 6 Crore 10") and "Demonstration" not in text
    other = {"tq_criteria": [{"id": "TQ-7", "rfp_page": "p.4", "clause_text": cut, "slabs": [steps[0], {"label": "more than six crore", "marks": 10}]}]}
    assert whole_scored_text(other, [page]) == 0 and other["tq_criteria"][0]["clause_text"] == cut  # not printed like that: as before


def test_a_scored_row_ends_where_the_next_printed_number_begins():
    from backend.app.rubric.marks import whole_scored_text

    page = {"file": "t.pdf", "page": 4, "text": "7. Turnover of the firm in three years\n3 to 6 crore 5\n8. Staff of the firm\n10 to 20: 5\n9. Net worth of the firm\nabove 6 crore 10"}
    cut = "7. Turnover of the firm in three years 3 to 6 crore 5"
    r = {"tq_criteria": [{"id": "TQ-7", "rfp_page": "p.4", "clause_text": cut, "slabs": [{"label": "3 to 6 crore", "marks": 5}, {"label": "above 6 crore", "marks": 10}]}]}
    assert whole_scored_text(r, [page]) == 0 and r["tq_criteria"][0]["clause_text"] == cut  # rows 8 and 9 are not in the rubric
