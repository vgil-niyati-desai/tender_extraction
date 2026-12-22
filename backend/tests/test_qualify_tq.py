"""Draft tests for backend.app.qualify_tq (items.py pure functions, match.py pure helpers, verify.recompute).

Fixtures are literal item dicts modelled on real tq_criteria shapes; names and wording are made fictional. Nothing is
loaded from disk and nothing touches the network. Tests marked `# CODE?` fail because the code looks wrong.
"""
from __future__ import annotations

import copy

import pytest

from backend.app.qualify_tq import items as I
from backend.app.qualify_tq import match as M
from backend.app.qualify_tq.verify import recompute

CR = 1e7

# ---------------------------------------------------------------- fixtures (shapes copied from real rubrics)

TURNOVER = {
    "id": "TQ-1", "title": "Average turnover of the bidder in last 03 years from IT/ITES Business",
    "description": "Average turnover of the bidder in last 03 years from IT/ITES Business. Slabs: a) >=5 Cr to <=7 Cr = "
                   "5 marks; b) >7 Cr to <=10 Cr = 10 marks; c) >10 Cr = 15 marks.",
    "max_marks": 15.0, "evaluation_mode": "deterministic_slab",
    "slabs": [{"label": ">=5 Cr to <=7 Cr", "min": 5, "max": 7, "marks": 5},
              {"label": ">7 Cr to <=10 Cr", "min": 7, "max": 10, "marks": 10},
              {"label": ">10 Cr", "min": 10, "max": None, "marks": 15}],
    "source_quote": "Average turnover of the bidder in last 03 years from IT/ITES Business a) >=5 Cr to <=7 Cr=5 marks "
                    "b) >7 Cr to < =10Cr =10 marks c)>10 Cr =15 marks",
    "clause_text": "1\nAverage turnover of the bidder in last \n03 years from IT/ITES Business\na) >=5 Cr to <=7 Cr=5 "
                   "marks\nb) >7 Cr to < =10Cr =10 marks\nc)>10 Cr =15 marks\n15",
}

CERTS = {
    "id": "TQ-2", "title": "Certifications (ISO 9001, ISO 27001, ISO 20000-1, CMMI L3)",
    "description": "The Bidder should submit the valid certificate at the time of bidding. A) Only ISO 9001: 3 Marks; "
                   "B) ISO 27001: 3 Marks; C) ISO 20000-1: 3 Marks; D) CMMI L3 or above: 6 Marks.",
    "max_marks": 15.0, "evaluation_mode": "deterministic_slab",
    "slabs": [{"label": "ISO 9001", "min": None, "max": None, "marks": 3},
              {"label": "ISO 27001", "min": None, "max": None, "marks": 3},
              {"label": "ISO 20000-1", "min": None, "max": None, "marks": 3},
              {"label": "CMMI L3 or above", "min": None, "max": None, "marks": 6}],
    "source_quote": "The Bidder should submit the valid certificate at the time of bidding A) Only ISO 9001:3 Marks B) "
                    "ISO 27001:3 Marks C) ISO 20000-1: 3 Marks D) CMMI L3 or above:6 Marks",
    "clause_text": None,
}

COMPOUND = {
    "id": "TQ-3", "title": "Experience in Application Development",
    "description": "Experience in Application Development. The Bidder should have experience of Software development "
                   "Projects for Government/PSU in the last 5 years. a) 1 Project value of minimum 10 Cr or 2 Projects "
                   "value of minimum 05 Cr = 5 marks; b) 1 Project value of minimum 15 Cr or 2 Projects value of "
                   "minimum 7.5 Cr = 10 marks; c) 1 Project value of minimum 20 Cr or 2 Projects value of minimum 10 "
                   "Cr = 15 marks.",
    "max_marks": 15.0, "evaluation_mode": "deterministic_slab",
    "slabs": [{"label": "1 Project >= 10 Cr OR 2 Projects >= 5 Cr", "min": 5, "max": 10, "marks": 5},
              {"label": "1 Project >= 15 Cr OR 2 Projects >= 7.5 Cr", "min": 10, "max": 15, "marks": 10},
              {"label": "1 Project >= 20 Cr OR 2 Projects >= 10 Cr", "min": 15, "max": None, "marks": 15}],
    "source_quote": "Experience in Application Development. The Bidder should have experience of Software development "
                    "Projects for Government/PSU in the last 5 years. a)1 Project value of minimum 10 Cr or 2 Projects "
                    "value of minimum 05 Cr =5 marks",
    "clause_text": None,
}

TECH_RESOURCES = {
    "id": "TQ-4", "title": "Experience of Technical Resources (T.R) management in Government/PSU",
    "description": "Experience of Technical Resources (T.R) management in Government/PSU. The firm must have experience "
                   "in providing services by having at least 20 people as technical resources working on its payroll "
                   "for the past six months. a) 20 <= T.R <= 35 : 5 marks; b) 35 < T.R <= 50: 10 marks; "
                   "c) T.R > 50: 15 marks.",
    "max_marks": 15.0, "evaluation_mode": "deterministic_slab",
    "slabs": [{"label": "20 <= T.R <= 35", "min": 20, "max": 35, "marks": 5},
              {"label": "35 < T.R <= 50", "min": 35, "max": 50, "marks": 10},
              {"label": "T.R > 50", "min": 50, "max": None, "marks": 15}],
    "source_quote": "Experience of Technical Resources (T.R) management in Government/PSU. The firm must have "
                    "experience in providing services by having at least 20 people as technical resources working on "
                    "its payroll for the past sixmonths.",
    "clause_text": "a) 20 <=T.R < = 35 :5 marks\nb)35 < T.R < =50:10 marks\nc) T.R > 50:15 marks\n15",
}

STATES_ITEM = {
    "id": "TQ-5", "title": "Experience of software development of government projects in different states",
    "description": "The Bidder's experience of software development of government projects in different states. Bidder "
                   "should furnish work order/ work completion certificates. a) only in the home state or one state: "
                   "5 marks; b) Two or more states: 10 marks.",
    "max_marks": 10.0, "evaluation_mode": "deterministic_slab",
    "slabs": [{"label": "only in the home state or one state", "min": 1, "max": 1, "marks": 5},
              {"label": "Two or more states", "min": 2, "max": None, "marks": 10}],
    "source_quote": "The Bidder's experience of software development of government projects in different states. "
                    "a) only in the home state or one state: 5 marks b) Two or more states:10 marks",
    "clause_text": None,
}

TR_PROJECT = {
    "id": "TQ-6", "title": "Experience of Technical Resources (T.R) management in Government/PSU (Project based)",
    "description": "Experience of Technical Resources (T.R) management in Government/PSU. The firm must have experience "
                   "of a project providing at least 50 T.R of Category 1/Category 2 to government department/PSU. "
                   "a) T.R = 50 : 5 marks; b) 50 < T.R <= 100: 10 marks; c) T.R > 100: 15 marks.",
    "max_marks": 15.0, "evaluation_mode": "deterministic_slab",
    "slabs": [{"label": "T.R = 50", "min": 50, "max": 50, "marks": 5},
              {"label": "50 < T.R <= 100", "min": 50, "max": 100, "marks": 10},
              {"label": "T.R > 100", "min": 100, "max": None, "marks": 15}],
    "source_quote": "The firm must have experience of a project providing at least 50 T.R of Category 1/Category 2",
    "clause_text": None,
}

PRESENTATION = {
    "id": "TQ-7", "title": "Technical Presentation",
    "description": "Technical Presentation: The bidder must provide an approach and methodology that demonstrates a "
                   "clear understanding of the system requirements. a) Approach and Methodology as well as study of "
                   "the existing MIS of the department: 5 marks; b) Understanding of system Requirement: 5 marks; "
                   "c) Presentation on summary working of minimum five successful projects: 5 marks.",
    "max_marks": 15.0, "evaluation_mode": "committee_hitl",
    "slabs": [{"label": "Approach and Methodology", "min": None, "max": None, "marks": 5},
              {"label": "Understanding of system Requirement", "min": None, "max": None, "marks": 5},
              {"label": "Presentation on summary working of minimum five successful projects", "min": None,
               "max": None, "marks": 5}],
    "source_quote": "Technical Presentation: The bidder must provide an approach and methodology.",
    "clause_text": None,
}

PER_PROJECT = {
    "id": "TQ-1", "title": "Similar Assignment Experience",
    "description": "The Bidder should have successfully designed, developed, and implemented at least one (1) similar "
                   "project involving an automated plan scrutiny and approval system for any Government/"
                   "Semi-Government/Statutory Body/Urban Local Body, incorporating a digital workflow tool. (1 marks "
                   "per project) The Bidder shall furnish documentary evidence of such experience (work order & "
                   "certificate for GO-live of the project, from the client). (The project submitted under this "
                   "criterion shall be over and above project submitted for meeting MEC)",
    "max_marks": 3.0, "evaluation_mode": "deterministic_slab",
    "slabs": [{"label": "1 mark per project", "min": 1, "max": 3, "marks": 1}],
    "source_quote": "The Bidder should have successfully designed, developed, and implemented at least one (1) similar "
                    "project involving an automated plan scrutiny and approval system (1 marks per project)",
    "clause_text": None,
}

CV_ITEM = {
    "id": "TQ-2", "title": "Project Head",
    "description": "Minimum Educational Qualification: B.E./B.Tech, preferably MBA/PGDM. Minimum Experience: Eight (8) "
                   "years of experience in business analysis, project management or consulting.",
    "max_marks": 7.0, "evaluation_mode": "cv_rubric", "slabs": [],
    "source_quote": "Project Head Minimum Educational Qualification: B.E./B.Tech", "clause_text": None,
}

FEATURE_DEMO = {
    "id": "TQ-14", "title": "Configurable rules engine",
    "description": "development-control rules configurable live during the demonstration",
    "max_marks": 4.0, "evaluation_mode": "committee_hitl", "slabs": [],
    "source_quote": "Configurable rules engine — rules configurable live during the demonstration: 4 marks.",
    "clause_text": None,
}

TIMED_TEST = {
    "id": "TQ-17", "title": "Speed and accuracy of processing",
    "description": "live timed scrutiny per the test matrix in table below: 20 marks. Test Category: High-rise "
                   "Building Expected time (min): 2 min, Marks: 3.",
    "max_marks": 20.0, "evaluation_mode": "committee_hitl",
    "slabs": [{"label": "High-rise Building", "min": 2, "max": 2, "marks": 3}],
    "source_quote": "Speed and accuracy of processing — live timed scrutiny: 20 marks.", "clause_text": None,
}


def _item(**kw):
    """A fictional item: defaults overridden by kw."""
    base = {"id": "TQ-X", "title": "Fictional item", "description": "", "max_marks": 10.0,
            "evaluation_mode": "deterministic_slab", "slabs": [], "source_quote": "", "clause_text": None}
    base.update(kw)
    return base


def _proj(name, *, states=(), clean=0.0, anyv=None, why=None, ids=("E1",)):
    return {"project": name, "why": list(why or ["both judge readings match"]), "value_without_tax": clean,
            "value_any": clean if anyv is None else anyv, "states": list(states), "evidence_ids": list(ids)}


# ---------------------------------------------------------------- item_type

@pytest.mark.parametrize("item,expected", [
    (TURNOVER, I.FINANCIAL), (CERTS, I.CERTIFICATION), (COMPOUND, I.EXPERIENCE), (STATES_ITEM, I.EXPERIENCE),
    (PER_PROJECT, I.EXPERIENCE),
])
def test_item_type_covered(item, expected):
    assert I.item_type(item)[0] == expected


@pytest.mark.parametrize("item,expected", [
    (CV_ITEM, I.NOT_COVERED),                # CV / key personnel
    (TECH_RESOURCES, I.NOT_COVERED),         # technical resources on payroll
    (TR_PROJECT, I.NOT_COVERED),             # project providing N technical resources
    (PRESENTATION, I.BUYER),                 # presentation / approach
    (FEATURE_DEMO, I.BUYER),                 # live demo of a feature
    (TIMED_TEST, I.BUYER),                   # committee test
    (_item(title="Approach & Methodology", description="Approach and methodology for the assignment: 10 marks",
           evaluation_mode="document_llm"), I.BUYER),
    (_item(title="Demo of the proposed solution", description="Live demo of the solution: 10 marks",
           evaluation_mode="document_llm"), I.BUYER),
    (_item(title="Key Personnel", description="CVs of the proposed team: team lead and two business analysts",
           evaluation_mode="document_llm"), I.NOT_COVERED),
    (_item(title="Manpower strength", description="Number of IT professionals on the payroll of the bidder",
           evaluation_mode="document_llm"), I.NOT_COVERED),
    (_item(title="Net worth", description="Positive net worth in each of the last three financial years"),
     I.NOT_COVERED),
    (_item(title="Mobile app feature", description="Offline capture with sync"), I.NOT_COVERED),
])
def test_item_type_uncovered_never_covered(item, expected):
    kind, why = I.item_type(item)
    assert kind == expected
    assert kind not in (I.EXPERIENCE, I.FINANCIAL, I.CERTIFICATION)
    assert why


def test_cv_rubric_wins_even_if_text_mentions_projects():
    it = _item(title="Team Lead", evaluation_mode="cv_rubric",
               description="Should have led at least 3 similar projects executed for government clients")
    assert I.item_type(it)[0] == I.NOT_COVERED


# ---------------------------------------------------------------- slab parsing: values (turnover)

def test_turnover_bounds_read_from_labels():
    s = I.parse_scheme(TURNOVER, I.FINANCIAL)
    assert s["readable"] and s["kind"] == "value" and s["flags"] == []
    b = s["bands"]
    assert (b[0]["lo"], b[0]["lo_inc"], b[0]["hi"], b[0]["hi_inc"]) == (5 * CR, True, 7 * CR, True)
    assert (b[1]["lo"], b[1]["lo_inc"], b[1]["hi"], b[1]["hi_inc"]) == (7 * CR, False, 10 * CR, True)
    assert (b[2]["lo"], b[2]["lo_inc"], b[2]["hi"]) == (10 * CR, False, None)


@pytest.mark.parametrize("value_cr,marks", [
    (4.99, 0), (5, 5), (6.5, 5), (7, 5), (7.0001, 10), (10, 10), (10.0001, 15), (250, 15),
])
def test_turnover_boundaries(value_cr, marks):
    s = I.parse_scheme(TURNOVER, I.FINANCIAL)
    got, label = I.band_marks(s, value_cr * CR)
    assert got == marks
    assert (label is None) == (marks == 0)


def test_band_marks_none_value_gives_nothing():
    s = I.parse_scheme(TURNOVER, I.FINANCIAL)
    assert I.band_marks(s, None) == (0.0, None)


def _turnover(slabs, desc, maxm=15.0):
    return _item(title="Average annual turnover", description=desc, slabs=slabs, max_marks=maxm)


def test_gap_between_slabs_flagged_and_scores_zero():
    it = _turnover([{"label": ">=5 Cr to <=6 Cr", "min": 5, "max": 6, "marks": 5},
                    {"label": ">7 Cr to <=10 Cr", "min": 7, "max": 10, "marks": 10}],
                   "Average turnover. a) >=5 Cr to <=6 Cr = 5 marks; b) >7 Cr to <=10 Cr = 10 marks.")
    s = I.parse_scheme(it, I.FINANCIAL)
    assert any("gap" in f for f in s["flags"])
    assert I.band_marks(s, 6.5 * CR)[0] == 0
    assert I.band_marks(s, 7 * CR)[0] == 0  # 7 is excluded by '>7'
    assert I.band_marks(s, 6 * CR)[0] == 5


def test_overlapping_slabs_use_lower_marks():
    it = _turnover([{"label": ">=5 Cr to <=8 Cr", "min": 5, "max": 8, "marks": 5},
                    {"label": ">=7 Cr to <=10 Cr", "min": 7, "max": 10, "marks": 10}],
                   "Average turnover. a) >=5 Cr to <=8 Cr = 5 marks; b) >=7 Cr to <=10 Cr = 10 marks.")
    s = I.parse_scheme(it, I.FINANCIAL)
    assert any("overlap" in f for f in s["flags"])
    assert I.band_marks(s, 7.5 * CR)[0] == 5
    assert I.band_marks(s, 9 * CR)[0] == 10


def test_shared_boundary_both_inclusive_uses_lower_marks():
    it = _turnover([{"label": ">=5 Cr to <=7 Cr", "min": 5, "max": 7, "marks": 5},
                    {"label": ">=7 Cr to <=10 Cr", "min": 7, "max": 10, "marks": 10}],
                   "Average turnover. a) >=5 Cr to <=7 Cr = 5 marks; b) >=7 Cr to <=10 Cr = 10 marks.")
    s = I.parse_scheme(it, I.FINANCIAL)
    assert any("both include" in f for f in s["flags"])
    assert I.band_marks(s, 7 * CR)[0] == 5


def test_open_ended_top_slab():
    s = I.parse_scheme(TURNOVER, I.FINANCIAL)
    assert s["bands"][-1]["hi"] is None
    assert I.band_marks(s, 1e12)[0] == 15


def test_slab_above_max_marks_is_capped():
    it = _turnover([{"label": ">=5 Cr to <=10 Cr", "min": 5, "max": 10, "marks": 10},
                    {"label": ">10 Cr", "min": 10, "max": None, "marks": 20}],
                   "Average turnover. a) >=5 Cr to <=10 Cr = 10 marks; b) >10 Cr = 20 marks.", maxm=15.0)
    s = I.parse_scheme(it, I.FINANCIAL)
    assert s["readable"]
    assert any("capped" in f for f in s["flags"])
    assert I.band_marks(s, 50 * CR)[0] == 15


def test_turnover_slabs_in_lakhs_scaled_to_rupees():
    # CODE? parse_scheme scales value slabs only when 'Cr' appears; lakh slabs stay as raw numbers (300, 500), so a
    # turnover of Rs 4 Cr (400 lakh) lands in '> 500 Lakhs' and gets the top marks.
    it = _turnover([{"label": ">=300 Lakhs to <=500 Lakhs", "min": 300, "max": 500, "marks": 5},
                    {"label": ">500 Lakhs", "min": 500, "max": None, "marks": 10}],
                   "Average annual turnover. a) >=300 Lakhs to <=500 Lakhs = 5 marks; b) >500 Lakhs = 10 marks.",
                   maxm=10.0)
    s = I.parse_scheme(it, I.FINANCIAL)
    assert I.band_marks(s, 4 * CR)[0] == 5
    assert I.band_marks(s, 2 * CR)[0] == 0


# ---------------------------------------------------------------- slab parsing: readability

def test_marks_not_in_text_unreadable():
    it = copy.deepcopy(TURNOVER)
    it["slabs"][2]["marks"] = 12  # 12 is printed nowhere in the item
    s = I.parse_scheme(it, I.FINANCIAL)
    assert s["readable"] is False
    assert s["bands"] == []
    assert any("not in the item's text" in f for f in s["flags"])


def test_marks_missing_unreadable():
    it = copy.deepcopy(TURNOVER)
    it["slabs"][0]["marks"] = None
    s = I.parse_scheme(it, I.FINANCIAL)
    assert s["readable"] is False and s["bands"] == []


def test_no_slabs_unreadable():
    s = I.parse_scheme(_item(title="Similar projects", description="Similar projects executed"), I.EXPERIENCE)
    assert s["readable"] is False and s["flags"] == ["no marking scheme read for this item"]


def test_marks_number_present_only_as_other_figure_unreadable():
    # CODE? the 'marks printed in the text' guard accepts any occurrence of the number, so a slab with a misread
    # 5 marks passes because the text says 'last 5 years' (the item's marks are 4 and 8).
    it = _item(title="Similar projects",
               description="Similar projects executed in the last 5 years. a) 1 project = 4 marks; b) 2 or more "
                           "projects = 8 marks.",
               max_marks=8.0,
               slabs=[{"label": "1 project", "min": 1, "max": 1, "marks": 5},
                      {"label": "2 or more projects", "min": 2, "max": None, "marks": 8}])
    s = I.parse_scheme(it, I.EXPERIENCE)
    assert s["readable"] is False


def test_unreadable_scheme_recomputes_to_zero():
    it = copy.deepcopy(COMPOUND)
    it["slabs"][0]["marks"] = 6
    s = I.parse_scheme(it, I.EXPERIENCE)
    assert s["readable"] is False
    row = {"max_marks": 15.0, "scheme": s, "units": [{"status": "proven", "value_without_tax": 50 * CR}]}
    assert recompute(row) == 0.0


# ---------------------------------------------------------------- slab parsing: counts with operators in labels

def test_tr_inequality_labels():
    s = I.parse_scheme(TECH_RESOURCES, I.EXPERIENCE)
    assert s["readable"] and s["kind"] == "count" and s["flags"] == []
    b = s["bands"]
    assert (b[0]["lo"], b[0]["lo_inc"], b[0]["hi"], b[0]["hi_inc"]) == (20, True, 35, True)
    assert (b[1]["lo"], b[1]["lo_inc"], b[1]["hi"], b[1]["hi_inc"]) == (35, False, 50, True)
    assert (b[2]["lo"], b[2]["lo_inc"], b[2]["hi"]) == (50, False, None)


@pytest.mark.parametrize("n,marks", [(0, 0), (19, 0), (20, 5), (35, 5), (36, 10), (50, 10), (51, 15), (500, 15)])
def test_tr_counts(n, marks):
    s = I.parse_scheme(TECH_RESOURCES, I.EXPERIENCE)
    assert I.count_marks(s, n)[0] == marks


@pytest.mark.parametrize("n,marks", [(49, 0), (50, 5), (51, 10), (100, 10), (101, 15)])
def test_equals_label_then_exclusive(n, marks):
    s = I.parse_scheme(TR_PROJECT, I.EXPERIENCE)
    assert s["flags"] == []
    assert I.count_marks(s, n)[0] == marks


def test_states_scheme_one_then_two_or_more_no_gap():
    s = I.parse_scheme(STATES_ITEM, I.EXPERIENCE)
    assert s["readable"] and s["unit"] == "states" and s["flags"] == []
    assert [I.count_marks(s, n)[0] for n in (0, 1, 2, 5)] == [0, 5, 10, 10]


# ---------------------------------------------------------------- per-unit marks

def test_per_project_one_mark_max_three():
    s = I.parse_scheme(PER_PROJECT, I.EXPERIENCE)
    assert s["readable"] and s["kind"] == "per_unit"
    assert s["bands"][0]["per_unit"] == 1 and s["bands"][0]["cap"] == 3
    assert [I.count_marks(s, n)[0] for n in (0, 1, 2, 3, 7)] == [0, 1, 2, 3, 3]
    assert I.count_marks(s, 0)[1] is None


def test_ten_marks_each_project_max_two():
    it = _item(title="Similar work experience", max_marks=20.0,
               description="Experience of similar projects for State/Central Government. 10 Marks of each project for "
                           "a maximum of 2 project.",
               slabs=[{"label": "10 marks per project", "min": 1, "max": 2, "marks": 10}])
    s = I.parse_scheme(it, I.EXPERIENCE)
    assert s["readable"] and s["kind"] == "per_unit"
    assert s["bands"][0]["cap"] == 2
    assert [I.count_marks(s, n)[0] for n in (0, 1, 2, 3)] == [0, 10, 20, 20]


def test_per_unit_capped_at_max_marks():
    it = _item(title="Similar projects", max_marks=15.0,
               description="Similar projects executed. 5 marks per project for a maximum of 4 projects.",
               slabs=[{"label": "5 marks per project", "min": 1, "max": 4, "marks": 5}])
    s = I.parse_scheme(it, I.EXPERIENCE)
    assert I.count_marks(s, 4)[0] == 15


def test_per_unit_cap_from_max_marks_when_no_cap_printed():
    it = _item(title="Similar projects", max_marks=6.0,
               description="Similar projects executed. 2 marks per project.",
               slabs=[{"label": "2 marks per project", "marks": 2}])
    s = I.parse_scheme(it, I.EXPERIENCE)
    assert s["bands"][0]["cap"] == 3
    assert I.count_marks(s, 5)[0] == 6


def test_per_unit_slab_disagreeing_with_arithmetic_unreadable():
    it = _item(title="Similar projects", max_marks=10.0,
               description="Similar projects executed. 2 marks per project; 2 projects = 5 marks.",
               slabs=[{"label": "2 projects", "min": 2, "max": 2, "marks": 5}])
    s = I.parse_scheme(it, I.EXPERIENCE)
    assert s["readable"] is False
    assert any("disagrees" in f for f in s["flags"])


def test_per_state_marks_count_states_not_projects():
    # CODE? '5 marks per state' is parsed as per_unit with unit 'state' (singular); score_experience only checks
    # unit == 'states', so it counts projects: two proven projects in ONE state get 10 marks instead of 5.
    it = _item(title="Experience in different states", max_marks=15.0,
               description="Government projects executed in different states. 5 marks per state for a maximum of 3 "
                           "states.",
               slabs=[{"label": "5 marks per state", "min": 1, "max": 3, "marks": 5}])
    s = I.parse_scheme(it, I.EXPERIENCE)
    ev = {"proven": [_proj("Alpha portal", states=["Kerala"]), _proj("Beta portal", states=["Kerala"])],
          "possible": []}
    pm, _, _, _ = M.score_experience(s, ev)
    assert pm == 5


# ---------------------------------------------------------------- compound slabs

def test_compound_parsed():
    s = I.parse_scheme(COMPOUND, I.EXPERIENCE)
    assert s["readable"] and s["kind"] == "compound"
    assert s["bands"][0]["options"] == [{"n": 1, "value": 10 * CR}, {"n": 2, "value": 5 * CR}]
    assert s["bands"][1]["options"] == [{"n": 1, "value": 15 * CR}, {"n": 2, "value": 7.5 * CR}]


@pytest.mark.parametrize("values_cr,marks", [
    ([], 0),
    ([9.99], 0),
    ([10], 5),
    ([4.99, 4.99], 0),
    ([5, 4.99], 0),
    ([5, 5], 5),
    ([10, 1], 5),
    ([14.99], 5),
    ([15], 10),
    ([7.5, 7.49], 5),
    ([7.5, 7.5], 10),
    ([19.99, 9.99], 10),
    ([20], 15),
    ([10, 10], 15),
])
def test_compound_marks_thresholds(values_cr, marks):
    s = I.parse_scheme(COMPOUND, I.EXPERIENCE)
    assert I.compound_marks(s, [v * CR for v in values_cr])[0] == marks


def test_compound_option_not_in_text_unreadable():
    it = copy.deepcopy(COMPOUND)
    it["slabs"][0]["label"] = "1 Project >= 12 Cr OR 2 Projects >= 5 Cr"
    s = I.parse_scheme(it, I.EXPERIENCE)
    assert s["readable"] is False


def test_compound_option_value_must_not_match_inside_larger_number():
    # CODE? the option-in-text check has no digit boundary before the value: label '2 Projects >= 5 Cr' is accepted
    # because the text says '2 Projects of minimum 15 Cr' ('...1' + '5 Cr').
    it = _item(title="Similar experience", max_marks=10.0,
               description="Software projects. a) 1 Project value of minimum 30 Cr or 2 Projects value of minimum "
                           "15 Cr = 10 marks.",
               slabs=[{"label": "1 Project >= 30 Cr OR 2 Projects >= 5 Cr", "marks": 10}])
    s = I.parse_scheme(it, I.EXPERIENCE)
    assert s["readable"] is False


def test_compound_capped_at_max_marks():
    it = copy.deepcopy(COMPOUND)
    it["max_marks"] = 12.0
    s = I.parse_scheme(it, I.EXPERIENCE)
    assert I.compound_marks(s, [25 * CR])[0] == 12


# ---------------------------------------------------------------- score_experience

def test_score_compound_tax_only_threshold_not_proven():
    s = I.parse_scheme(COMPOUND, I.EXPERIENCE)
    ev = {"proven": [_proj("Gamma MIS", clean=9.5 * CR, anyv=10.03 * CR)], "possible": []}
    pm, possible, confirm, _ = M.score_experience(s, ev)
    assert pm == 0
    assert possible == 5
    assert any("with tax" in c for c in confirm)
    assert I.verdict(15, pm, possible) == I.UTV


def test_score_compound_at_threshold_without_tax():
    s = I.parse_scheme(COMPOUND, I.EXPERIENCE)
    ev = {"proven": [_proj("Delta MIS", clean=10 * CR)], "possible": []}
    pm, possible, confirm, basis = M.score_experience(s, ev)
    assert (pm, possible, confirm) == (5, 0, [])
    assert basis


def test_score_compound_possible_does_not_count_one_project_twice():
    # CODE? for possible marks the proven project's clean and tax-inclusive values are both put in the value list, so
    # one project (7.6 Cr clean, 8 Cr with tax) plus a 1 Cr project is read as '2 Projects >= 7.5 Cr' (10 marks).
    # No real pair reaches any band, so possible should be 0.
    s = I.parse_scheme(COMPOUND, I.EXPERIENCE)
    ev = {"proven": [_proj("Epsilon MIS", clean=7.6 * CR, anyv=8 * CR), _proj("Zeta app", clean=1 * CR)],
          "possible": []}
    pm, possible, _, _ = M.score_experience(s, ev)
    assert pm == 0
    assert possible == 0


def test_score_compound_possible_projects_not_proven():
    s = I.parse_scheme(COMPOUND, I.EXPERIENCE)
    ev = {"proven": [], "possible": [_proj("Eta portal", clean=25 * CR,
                                           why=["base", "the two judge readings disagree"])]}
    pm, possible, confirm, _ = M.score_experience(s, ev)
    assert pm == 0 and possible == 15
    assert confirm == ["Eta portal: the two judge readings disagree"]
    assert I.verdict(15, pm, possible) == I.UTV


def test_score_states_project_without_state_not_proven():
    s = I.parse_scheme(STATES_ITEM, I.EXPERIENCE)
    ev = {"proven": [_proj("Theta portal", states=["Kerala"]), _proj("Iota portal", states=[])], "possible": []}
    pm, possible, confirm, basis = M.score_experience(s, ev)
    assert pm == 5
    assert possible == 5
    assert any("Iota portal" in c and "state is not named" in c for c in confirm)
    assert "Kerala" in basis


def test_score_states_no_named_state_gives_zero_proven():
    s = I.parse_scheme(STATES_ITEM, I.EXPERIENCE)
    ev = {"proven": [_proj("Kappa portal"), _proj("Lambda portal")], "possible": []}
    pm, possible, _, _ = M.score_experience(s, ev)
    assert pm == 0
    assert possible == 10
    assert I.verdict(10, pm, possible) == I.UTV


def test_score_states_same_state_twice_is_one_state():
    s = I.parse_scheme(STATES_ITEM, I.EXPERIENCE)
    ev = {"proven": [_proj("Mu portal", states=["Goa"]), _proj("Nu portal", states=["Goa"])], "possible": []}
    pm, possible, _, _ = M.score_experience(s, ev)
    assert (pm, possible) == (5, 0)
    assert I.verdict(10, pm, possible) == I.PARTIAL


def test_score_states_two_states_full_marks():
    s = I.parse_scheme(STATES_ITEM, I.EXPERIENCE)
    ev = {"proven": [_proj("Xi portal", states=["Goa"]), _proj("Omicron portal", states=["Assam"])], "possible": []}
    pm, possible, _, _ = M.score_experience(s, ev)
    assert (pm, possible) == (10, 0)
    assert I.verdict(10, pm, possible) == I.MEETS


def test_score_per_project_proven_and_possible():
    s = I.parse_scheme(PER_PROJECT, I.EXPERIENCE)
    ev = {"proven": [_proj("Pi app")], "possible": [_proj("Rho app", why=["base", "readings disagree"])]}
    pm, possible, confirm, _ = M.score_experience(s, ev)
    assert (pm, possible) == (1, 1)
    assert confirm == ["Rho app: readings disagree"]
    ev = {"proven": [_proj(f"P{i}") for i in range(3)], "possible": [_proj("Q1"), _proj("Q2")]}
    pm, possible, _, _ = M.score_experience(s, ev)
    assert (pm, possible) == (3, 0)


def test_score_nothing_found():
    s = I.parse_scheme(PER_PROJECT, I.EXPERIENCE)
    assert M.score_experience(s, {"proven": [], "possible": []}) == (0.0, 0.0, [], None)


# ---------------------------------------------------------------- project_value (tax)

def test_project_value_grand_total_not_clean():
    clean, anyv = M.project_value(["Contract value: Rs. 10,62,00,000/- (Grand Total including GST)"])
    assert clean == 0 and anyv == pytest.approx(10.62 * CR)


def test_project_value_inclusive_of_taxes_not_clean():
    clean, anyv = M.project_value(["Order value INR 5.5 crore inclusive of all taxes"])
    assert clean == 0 and anyv == pytest.approx(5.5 * CR)


@pytest.mark.parametrize("quote", [
    "Work order value Rs. 9,00,00,000/- exclusive of GST",
    "Total Rs. 9.00 Crore + GST",
    "Work order value: Rs. 9,00,00,000/-",  # neutral
])
def test_project_value_exclusive_and_neutral_are_clean(quote):
    clean, anyv = M.project_value([quote])
    assert clean == pytest.approx(9 * CR) and anyv == pytest.approx(9 * CR)


def test_project_value_takes_largest_clean_across_quotes():
    clean, anyv = M.project_value(["Work order value: Rs. 9,00,00,000/-",
                                   "Grand Total Rs. 10,62,00,000 including GST"])
    assert clean == pytest.approx(9 * CR) and anyv == pytest.approx(10.62 * CR)


def test_project_value_no_amounts():
    assert M.project_value(["Completion certificate issued on 12.03.2024", ""]) == (0.0, 0.0)


def test_project_value_breakdown_with_grand_total_not_clean():
    # CODE? '+ GST' marks the quote as exclusive, and then the LARGEST amount in it (the tax-inclusive grand total)
    # is taken as the clean value: 10.62 Cr instead of 9 Cr.
    clean, anyv = M.project_value(["Base Rs. 9,00,00,000 + GST @18% Rs. 1,62,00,000 = Grand Total Rs. 10,62,00,000"])
    assert clean == pytest.approx(9 * CR)
    assert anyv == pytest.approx(10.62 * CR)


def test_project_value_excluding_other_charges_still_inclusive():
    # CODE? 'excluding' alone matches the exclusive pattern, so a grand total that includes GST but excludes freight
    # is taken as the clean value.
    clean, _ = M.project_value(["Grand Total Rs. 10,62,00,000 including GST (excluding freight)"])
    assert clean == 0


# ---------------------------------------------------------------- condition_text

def test_condition_text_drops_marking_clauses_and_adds_minimum():
    t = M.condition_text(COMPOUND, 5 * CR)
    assert "marks" not in t.lower()
    assert "Software development Projects for Government/PSU" in t
    assert t.endswith("Each project of value not less than Rs. 5 crore.")


def test_condition_text_no_minimum_when_value_already_stated():
    it = _item(description="Similar projects each of value not less than Rs. 2 crore. a) 1 project = 5 marks; "
                           "b) 2 or more projects = 10 marks.")
    t = M.condition_text(it, 2 * CR)
    assert "marks" not in t.lower()
    assert "Each project of value" not in t


def test_condition_text_per_project_clause_removed_reuse_clause_kept():
    t = M.condition_text(PER_PROJECT)
    assert "marks" not in t.lower()
    assert "over and above" in t
    assert "crore" not in t


def test_condition_text_falls_back_to_title():
    assert M.condition_text({"title": "Similar projects"}) == "Similar projects"


# ---------------------------------------------------------------- verdict

@pytest.mark.parametrize("args,expected", [
    ((15, 15, 0), I.MEETS),
    ((15, 15.0000000001, 0), I.MEETS),
    ((15, 14.99, 0), I.PARTIAL),
    ((15, 10, 5), I.PARTIAL),       # proven + possible reach the maximum, proven alone does not
    ((15, 0, 15), I.UTV),           # everything possible, nothing proven
    ((15, 0, 0), I.UTV),
    ((15, 0, 0, True), I.DNM),      # below the lowest slab and nothing possible
    ((15, 0, 5, True), I.UTV),      # below the lowest slab, but something possible
    ((15, 5, 0, True), I.PARTIAL),
    ((0, 0, 0), I.UTV),             # no maximum: never Meets
])
def test_verdict(args, expected):
    assert I.verdict(*args) == expected


# ---------------------------------------------------------------- verify.recompute

def _row(item, kind, units, **kw):
    s = I.parse_scheme(item, kind)
    row = {"max_marks": float(item["max_marks"]), "units": units, "to_confirm": [], "notes": [],
           "scheme": {k: s[k] for k in ("kind", "bands", "flags", "readable", "unit", "wording")}}
    row.update(kw)
    return row


def test_recompute_compound_uses_clean_value_and_proven_only():
    units = [{"status": "proven", "value_without_tax": 9.5 * CR, "value_any": 10.03 * CR},
             {"status": "possible", "value_without_tax": 30 * CR, "value_any": 30 * CR}]
    assert recompute(_row(COMPOUND, I.EXPERIENCE, units)) == 0
    units[0]["value_without_tax"] = 10 * CR
    assert recompute(_row(COMPOUND, I.EXPERIENCE, units)) == 5


def test_recompute_per_unit_capped():
    units = [{"status": "proven"}] * 5 + [{"status": "possible"}] * 2
    assert recompute(_row(PER_PROJECT, I.EXPERIENCE, units)) == 3
    assert recompute(_row(PER_PROJECT, I.EXPERIENCE, [{"status": "possible"}])) == 0


def test_recompute_states_ignores_projects_without_state():
    units = [{"status": "proven", "states": ["Goa"]}, {"status": "proven", "states": []},
             {"status": "possible", "states": ["Assam"]}]
    assert recompute(_row(STATES_ITEM, I.EXPERIENCE, units)) == 5
    assert recompute(_row(STATES_ITEM, I.EXPERIENCE, [{"status": "proven", "states": []}])) == 0


def test_recompute_matches_score_experience_for_states():
    s = I.parse_scheme(STATES_ITEM, I.EXPERIENCE)
    ev = {"proven": [_proj("A", states=["Goa"]), _proj("B", states=[]), _proj("C", states=["Assam"])],
          "possible": []}
    pm, _, _, _ = M.score_experience(s, ev)
    units = [dict(e, status="proven") for e in ev["proven"]]
    assert recompute(_row(STATES_ITEM, I.EXPERIENCE, units)) == pm == 10


def test_recompute_count_of_projects():
    it = _item(title="Similar projects", max_marks=10.0,
               description="Similar projects executed. a) 1 project = 5 marks; b) 2 or more projects = 10 marks.",
               slabs=[{"label": "1 project", "min": 1, "max": 1, "marks": 5},
                      {"label": "2 or more projects", "min": 2, "max": None, "marks": 10}])
    assert recompute(_row(it, I.EXPERIENCE, [{"status": "proven"}, {"status": "possible"}])) == 5
    assert recompute(_row(it, I.EXPERIENCE, [{"status": "possible"}] * 3)) == 0
    assert recompute(_row(it, I.EXPERIENCE, [{"status": "proven"}] * 2)) == 10


def test_recompute_turnover_average_and_minimum():
    units = [{"turnover_inr": 6 * CR}, {"turnover_inr": 8 * CR}, {"turnover_inr": 10 * CR}]
    assert recompute(_row(TURNOVER, I.FINANCIAL, units, notes=["average of the three years"])) == 10
    assert recompute(_row(TURNOVER, I.FINANCIAL, units)) == 5  # each year must reach the slab: lowest year


def test_recompute_turnover_missing_year_gives_zero():
    units = [{"turnover_inr": 12 * CR}]
    row = _row(TURNOVER, I.FINANCIAL, units, to_confirm=["turnover for FY 2023-24 is not in PMS"])
    assert recompute(row) == 0
    assert recompute(_row(TURNOVER, I.FINANCIAL, [])) == 0


def test_recompute_certificates_capped_proven_only():
    units = [{"status": "proven", "marks": 3}, {"status": "proven", "marks": 6}, {"status": "possible", "marks": 3}]
    assert recompute(_row(CERTS, I.CERTIFICATION, units)) == 9
    many = [{"status": "proven", "marks": 6}] * 4
    assert recompute(_row(CERTS, I.CERTIFICATION, many)) == 15


def test_certificate_scheme_readable():
    s = I.parse_scheme(CERTS, I.CERTIFICATION)
    assert s["readable"] and s["kind"] == "certificates" and s["flags"] == []
    assert [b["marks"] for b in s["bands"]] == [3, 3, 3, 6]


# ---------------------------------------------------------------- guards added after the first development runs

def test_state_counting_items_do_not_ask_the_judge_for_different_states():
    from backend.app.qualify_tq.match import condition_text
    item = {"description": "The Bidder's experience of software development of government projects in different "
                           "states. Bidder should furnish work order/ work completion certificates. a) only in one "
                           "state: 5 marks b) Two or more states: 10 marks"}
    text = condition_text(item, None, True)
    assert "different states" not in text and "software development of government projects" in text
    assert "different states" in condition_text(item, None, False)


def test_reuse_rule_moves_one_project_to_possible_and_never_adds():
    from backend.app.qualify_tq.match import apply_reuse_rule
    desc = "1 mark per project. The project submitted under this criterion shall be over and above project submitted for eligibility"
    proven = [{"project": "A", "why": ["ok"], "value_without_tax": 5e7}, {"project": "B", "why": ["ok"], "value_without_tax": 2e7}]
    possible = []
    notes = apply_reuse_rule(desc, proven, possible)
    assert [e["project"] for e in proven] == ["A"] and [e["project"] for e in possible] == ["B"] and notes
    one, poss = [{"project": "A", "why": ["ok"], "value_without_tax": 5e7}], []
    apply_reuse_rule(desc, one, poss)
    assert one == [] and poss[0]["status"] == "possible"  # a single project may be the eligibility one: not proven
    keep = [{"project": "A", "why": ["ok"], "value_without_tax": 5e7}]
    assert apply_reuse_rule("1 mark per project", keep, []) == [] and len(keep) == 1


def test_uncovered_items_never_get_marks_or_verdicts_in_a_run_row():
    from backend.app.qualify_tq import items as I
    for item in ({"title": "Proposed Team", "evaluation_mode": "cv_rubric", "max_marks": 15},
                 {"title": "Technical Presentation", "evaluation_mode": "committee_hitl", "max_marks": 20},
                 {"title": "Experience of Technical Resources management", "description": "at least 20 people as "
                  "technical resources working on its payroll", "max_marks": 15, "slabs": []}):
        kind, _ = I.item_type(item)
        assert kind in (I.NOT_COVERED, I.BUYER)
