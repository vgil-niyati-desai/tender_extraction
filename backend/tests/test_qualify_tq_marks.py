"""The arithmetic of technical marks (scheme.py, reading.py): printed scoring rules at, just below and just above every printed limit.

data/tq_marks_rules.json: [value, certain marks, highest possible marks], or [value, "open"] when the marks cannot be known. No PMS, no
LLM, no network. A model's answer is written here by hand."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.app.qualify_tq import reading as R
from backend.app.qualify_tq import scheme as S
from backend.app.qualify_tq import verify as V

@pytest.fixture(autouse=True)
def _own_guard(monkeypatch):
    """These tests are about the rows, not about who has the last word: our own guard, whatever the setting in the code."""
    from backend.app.qualify_tq import stand as last
    monkeypatch.setattr(last, "MODE", "own"), monkeypatch.setattr(last, "WINNER", None)


RULES = json.loads((Path(__file__).parent / "data" / "tq_marks_rules.json").read_text(encoding="utf-8"))
CR = 1e7


def row(text, max_marks=10, title="Similar projects", **kw):
    return {"id": "x", "title": title, "description": text, "max_marks": max_marks, "slabs": [], **kw}


def marks(text, value, max_marks=10, title="Similar projects", **kw):
    low, high, why = S.marks_range(S.read(row(text, max_marks, title, **kw)), value)
    assert low == high or why
    return low if low == high else (low, high)


@pytest.mark.parametrize("rule", RULES, ids=[r["id"] for r in RULES])
def test_printed_rules_at_every_limit(rule):
    s = S.read(row(rule["text"], rule["max_marks"], rule["title"], bases=rule["bases"]))
    for value, *want in rule["cases"]:
        low, high, why = S.marks_range(s, value)
        if want == ["open"]:
            assert low == 0 and high > 0 and why, value
            continue
        assert (low, high) == pytest.approx(tuple(want)), value
        assert S.marks_for(s, value) == low
        assert min(s["max_marks"], V._for_number(s, value)) == pytest.approx(low)  # verify.py works the marks out on its own
        assert low == high or why


# ---------------------------------------------------------------- strict limits


@pytest.mark.parametrize("text, title, value, want", [
    ("Bidder with more than five projects: 10 marks", "Projects", 5, 0), ("Bidder with more than five projects: 10 marks", "Projects", 6, 10),
    ("Experience exceeding 5 years: 10 marks", "Experience", 5, 0), ("Experience exceeding 5 years: 10 marks", "Experience", 5.1, 10),
    ("Turnover above Rs. 5 crore: 10 marks", "Turnover", 5 * CR, 0), ("Not less than 5 projects: 10 marks", "Projects", 5, 10),
    ("Bidder must have completed three (03) similar projects - 10 marks", "Projects", 2, 0), ("5 projects - 10 marks", "Projects", 1, 0),
    ("Turnover of more than Rs.10 crore each year in the last three financial years: 10 marks", "Turnover", 10 * CR, 0)])
def test_one_condition_keeps_its_limit(text, title, value, want):
    assert marks(text, value, title=title) == want


@pytest.mark.parametrize("text, title", [
    ("> 25 persons : 6 marks\n> 15 to 25 persons : 4 marks\n> 5 to 15 persons : 2 marks", "Engineers"), ("Net worth more than Rs. 2 crore: 10 marks", "Net worth"),
    ("Net worth above Rs. 2 crore: 5 marks; above Rs. 5 crore: 10 marks", "Net worth"), ("More than 200 employees: 10 marks", "Manpower")])
def test_a_slab_is_earned_at_the_start_a_check_asks_for(text, title):  # match.by_threshold asks for each slab's start in turn
    s = S.read(row(text, title=title))
    if s["kind"] == "bands":
        assert [S.marks_for(s, b["lo"]) for b in s["bands"]] == [b["marks"] for b in s["bands"]]
    else:
        assert S.marks_for(s, S.top_need(s)) == s["max_marks"] and S.marks_for(s, S.top_need(s) - 1) == 0


# ---------------------------------------------------------------- shares of an amount


SHARE = "One work costing not less than 80% of the estimated cost: 10 marks"


def test_a_percentage_is_never_an_amount():
    s = S.read(row(SHARE))
    assert not s["readable"] and "estimated cost" in s["person_reason"]
    assert [marks(SHARE, v, bases={"estimated cost": 10 * CR}) for v in (80, 7.99 * CR, 8 * CR)] == [0, 0, 10]
    assert marks(f"Estimated cost: Rs. 10 crore. {SHARE}", 8 * CR) == 10
    assert not S.read(row(SHARE, bases={"annual turnover": 10 * CR}))["readable"]  # another amount is no base


def test_a_share_of_people_or_of_the_marks_is_no_share_of_an_amount():
    s = S.read(row("At least 50% of the staff should be engineers: 5 marks", 5, "Manpower"))
    assert s["measure"] == "percent" and S.marks_for(s, 49) == 0 and S.marks_for(s, 50) == 5
    text = "10 or more similar works: Full marks; 5 to 9: 60% marks; below 5: nil"
    assert [marks(text, n) for n in (4, 5, 9, 10)] == [0, 6, 6, 10]


# ---------------------------------------------------------------- where a rate starts and stops


@pytest.mark.parametrize("text, values, want", [
    ("1 mark for each year over and above the minimum of 5 years, maximum 5 marks", (5, 6, 10, 11), [0, 1, 5, 5]),
    ("Two marks for each project, over and above the three projects submitted for eligibility. Maximum 10 marks", (3, 4, 8, 9), [0, 2, 10, 10]),
    ("5 marks for each project of value above Rs. 2 crore, maximum 10 marks", (1, 2, 3), [5, 10, 10]),
    ("2 marks per project (not over 6 marks)", (1, 3, 4), [2, 6, 6])])
def test_a_rate_starts_where_the_row_says(text, values, want):
    assert [marks(text, v, want[-1]) for v in values] == want


def test_a_start_that_is_not_printed_leaves_the_marks_open():
    s = S.read(row("1 mark for each project over and above the minimum eligibility, maximum 5 marks", 5))
    assert not s["readable"] and "minimum" in s["person_reason"]


def test_several_rates_and_deductions_are_open():
    for text in ("Projects of Rs. 1 crore to Rs. 2 crore: 2 marks each; above Rs. 2 crore: 4 marks each. Maximum 20 marks",
                 "3 marks for each ISO certificate; minus 1 mark for each expired certificate", "Up to 5 marks for each project"):
        s = S.read(row(text, 20))
        assert not s["readable"] and s["person_reason"], text


def test_a_slab_that_takes_marks_away_never_adds_them():
    s = S.read(row("No penalty in the last 3 years: 5 marks; penalty imposed: minus 5 marks", 5))
    assert all(b["marks"] <= 0 for b in s["bands"] if "imposed" in b["label"]) or not s["readable"] or s.get("full") == 5


@pytest.mark.parametrize("text", ["The highest turnover will get 10 marks and others proportionately", "Marks = (own projects / highest number of projects) x 10",
                                  "Score = (years of experience / 20) x 10"])
def test_relative_marks_and_formulas_are_open(text):
    s = S.read(row(text))
    assert not s["readable"] and S.marks_range(s, 7)[:2] == (0, 10) and s["person_reason"]


# ---------------------------------------------------------------- what a number counts


def test_a_number_of_projects_does_not_take_the_unit_of_their_value():
    text = "3 projects of Rs. 8 Crore each - 5 marks; 5 projects of Rs. 8 Crore each - 10 marks"
    assert [marks(text, n) for n in (2, 3, 4, 5)] == [0, 5, 5, 10]


def test_financial_years_and_dates_are_no_limits():
    text = "Turnover for the 3 financial years (2022-23, 2023-24 & 2024-25). 150 Cr- 200 Cr- 7 Marks. More than 200 Cr= 10 Marks."
    assert [marks(text, v * CR, title="Turnover") for v in (149, 150, 200, 201)] == [0, 7, 7, 10]
    assert [q["value"] for q in S.quantities("as on 31.03.2025, 31st March 2025 and in the last three years: 5 marks")] == [5]


def test_an_amount_without_a_unit_is_open():
    s = S.read(row("Average turnover: 5 to 10 - 5 marks; above 10 - 10 marks", title="Turnover"))
    assert not s["readable"] and "unit" in s["person_reason"]


def test_a_slab_that_asks_for_more_than_the_number_is_not_certain():
    text = "3 projects - 2 marks; 5 or more projects, including at least one of value not less than Rs. 20 Crore - 5 marks"
    assert [marks(text, n, 5) for n in (2, 3, 5)] == [0, 2, (2, 5)]


def test_alternatives_and_values_need_their_number_of_orders():
    s = S.read(row("One work order of Rs. 2 Crores; OR Two work orders of Rs. 1.5 Crores; OR Three work orders of Rs. 1 Crore = 5 marks; "
                   "Single work order of Rs. 5 Crores and above = 10 marks"))
    assert [S.compound_marks(s, v)[0] for v in ([1 * CR], [1 * CR] * 3, [2 * CR], [5 * CR])] == [0, 5, 5, 10]
    s = S.read(row("At least 2 clients with turnover above Rs. 500 crore - 10 marks; at least 2 clients with turnover above Rs. 300 crore - 5 marks"))
    assert [S.compound_marks(s, v)[0] for v in ([600 * CR], [600 * CR, 301 * CR], [600 * CR] * 2)] == [0, 5, 10]


def test_things_that_add_up_to_the_row_are_no_scale():
    s = S.read(row("Project Manager (>=10 yrs): 4; AI Lead (>=6 yrs): 3; Mobile Lead (>=5 yrs): 3", title="Proposed team"))
    assert s["kind"] == "named" and not s["alternatives"]


def test_a_printed_mark_that_no_reading_uses_leaves_the_row_open():
    s = S.read(row("The bidder should have live sites. Sites are graded, 4 marks being usual and 10 marks the most.", title="Live sites"))
    assert not s["readable"]


# ---------------------------------------------------------------- two places, two figures


def test_marks_that_differ_between_two_places():
    said, quote = "1 project: 5 marks; 2 or more projects: 10 marks", "1 project: 6 marks; 2 or more projects: 10 marks"
    assert marks(said, 1, source_quote=quote) == (5, 6)  # evenly split
    column = [{"label": "1 project", "marks": 6}, {"label": "2 or more projects", "marks": 10}]
    s = S.read({**row(said, source_quote=quote), "slabs": column})  # the quote and the marks column agree
    assert S.marks_range(s, 1)[:2] == (6, 6) and any("different marks" in f for f in s["flags"])
    s = S.read({**row(said), "slabs": column})  # one text against the column
    assert S.marks_range(s, 1)[:2] == (5, 6) and S.marks_range(s, 2)[:2] == (10, 10)


def test_a_marks_column_that_disagrees_with_the_rate_is_a_range():
    s = S.read({**row("5 marks per project, maximum 10 marks. 2 projects: see 8 in the marks column"), "slabs": [{"label": "1 project", "marks": 4}, {"label": "2 projects", "marks": 8}]})
    assert S.marks_range(s, 1)[:2] == (4, 5) and S.marks_range(s, 2)[:2] == (8, 10)


def test_a_limit_printed_in_the_text_below_the_rows_maximum():
    s = S.read(row("5 marks per project, maximum 10 marks", 15))
    assert S.marks_for(s, 3) == 10 and s["unprinted"] == 5
    s = S.read(row("5 marks for each project with a maximum score of 25 marks", 20))
    assert S.marks_for(s, 5) == 20 and any("25" in f for f in s["flags"])


# ---------------------------------------------------------------- a model's reading obeys the same rules


def as_read(text, raw, title="Similar projects", max_marks=10, **kw):
    it = row(text, max_marks, title, **kw)
    llm = SimpleNamespace(enabled=True, fast_model="f", judge_model="j", json_call=lambda *a, **k: raw)
    return R.to_scheme(raw, it), R.read(it, llm)[0]


def test_a_models_bare_number_keeps_the_printed_limit():
    raw = {"earns": "experience", "kind": "all_or_nothing", "counts": "projects", "target": "5"}
    for s in as_read("Bidder with more than 5 projects: 10 marks", raw):
        assert [S.marks_for(s, n) for n in (5, 6)] == [0, 10]
    raw = {**raw, "earns": "years", "counts": "years"}
    for s in as_read("More than 5 years of experience: 10 marks", raw, "Experience"):
        assert [S.marks_for(s, n) for n in (5, 5.1)] == [0, 10]


def test_a_models_share_is_no_amount():
    raw = {"earns": "experience", "kind": "all_or_nothing", "counts": "rupees", "target": "80%"}
    for s in as_read(SHARE, raw):
        assert not s["readable"] and "estimated cost" in s["person_reason"]
    for s in as_read(SHARE, raw, bases={"estimated cost": 10 * CR}):
        assert [S.marks_for(s, v) for v in (7 * CR, 8 * CR)] == [0, 10]


def test_a_models_rate_starts_where_the_row_says():
    raw = {"earns": "years", "kind": "per_unit", "counts": "years", "marks_per_step": 1, "units_per_step": 1}
    for s in as_read("1 mark for each year over and above the minimum of 5 years, maximum 5 marks", raw, "Experience", 5):
        assert [S.marks_for(s, n) for n in (5, 6, 10)] == [0, 1, 5]
    raw = {"earns": "turnover", "kind": "per_unit", "counts": "rupees", "marks_per_step": 1, "units_per_step": "5 crore"}
    for s in as_read("1 mark for every Rs. 5 crore of turnover or part thereof, maximum 10 marks", raw, "Turnover"):
        assert [S.marks_for(s, v * CR) for v in (4, 5, 6)] == [1, 1, 2]


def test_a_model_that_overlooks_a_further_condition_does_not_make_it_certain():
    raw = {"earns": "experience", "kind": "bands", "counts": "projects", "bands": [{"from": 3, "to": 3, "marks": 2}, {"from": 5, "to": None, "marks": 5}]}
    _, s = as_read("3 projects - 2 marks; 5 or more projects, including one of value not less than Rs. 20 Crore - 5 marks", raw, max_marks=5)
    assert S.marks_range(s, 5)[:2] == (2, 5)
