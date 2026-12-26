"""Reading what a tender asks about people (rubric/staff_rows.py), with a stand-in for the model. Every tender text is made up."""
from __future__ import annotations

import copy
import json

import pytest

from backend.app.qualify import staff
from backend.app.rubric import staff_rows as R
from backend.app.rubric.gateway import CallResult, GatewayError
from backend.app.settings import settings

TEAM = "The bidder shall have at least 100 employees on its payroll.\n1 Project Manager B.E. with 10 years of experience PMP certified\n2 Test Lead with 5 years of experience"
COUNT = {"text": "The bidder shall have at least 100 employees on its payroll.", "kind": "headcount", "when": "bid", "role": "", "count": 100, "page": 1, "proof": "HR certificate"}
MANAGER = {"text": "Project Manager B.E. with 10 years of experience PMP certified", "kind": "role", "when": "bid", "role": "Project Manager", "count": 1, "years": 10, "degree": "B.E.", "certificates": ["PMP"], "page": 1}


class Model:
    def __init__(self, base=(), changes=()):
        self.base, self.changes, self.prompts = base, changes, []

    def chat(self, *, purpose, messages, **_):
        self.prompts.append((purpose, messages[1]["content"]))
        rows = self.changes if purpose == "rubric_staff_changes" else self.base
        if rows is None:
            raise GatewayError("x", "failed")
        return CallResult(json.dumps({"rows": list(rows)}), "", "stop", {})


def page(n, text, file="rfp.pdf", **more):
    return {"file": file, "page": n, "text": text, "method": "digital", **more}


def read(base, pages=None, changes=(), amendments=()):
    model = Model(base, changes)
    return R.read(pages or [page(1, TEAM)], list(amendments), model, settings), model


def test_demands_become_rows_the_staff_check_can_judge():
    got, _ = read([COUNT, MANAGER])
    count, manager = got.rows
    assert (count["id"], count["category"], count["stage"], count["personnel"][0]["count"], count["evidence_required"]) == ("ST-1", "manpower_strength", "bid", 100, "HR certificate")
    assert manager["personnel"] == [{"role": "Project Manager", "qualification": "B.E.", "experience_years": 10, "certifications": ["PMP"]}]
    assert staff.role_row(manager) and not staff.role_row(count) and [r["id"] for r in staff.rows({"staff_requirements": got.rows})] == ["ST-1", "ST-2"]
    assert got.state is None and got.info["counts"] == {"pages": 1, "asked": 1, "rows": 2}


@pytest.mark.parametrize("change, field, left", [({"years": 12}, "experience_years", "12"), ({"degree": "MBA from a premier institute"}, "qualification", "MBA"),
                                                 ({"certificates": ["PMP", "PRINCE2"]}, "certifications", "PRINCE2"), ({"projects": "3 government projects"}, "projects", "3 government")])
def test_what_the_words_do_not_print_is_left_out_and_said(change, field, left):
    [r] = read([{**MANAGER, **change}])[0].rows
    assert r["personnel"][0].get(field) in (None, ["PMP"]) and r["needs_review"] and any(left in x and "not printed" in x for x in r["review_reasons"])


@pytest.mark.parametrize("words, number, printed", [("at least 100 employees", 100, True), ("1,000 employees", 1000, True), ("at least twenty (20) experts", 20, True), ("minimum ten people", 10, True),
                                                    ("more than 100 employees", 101, True), ("at least 100 employees", 101, False), ("at least 100 employees", 10, False), ("five years", True, False)])
def test_a_number_counts_only_as_printed(words, number, printed):
    assert R._printed(number, words) is printed


@pytest.mark.parametrize("part, words, there", [("B.E.", "B.E. or MCA", True), ("BE", "B. E. in IT", True), ("B.E.", "must be a graduate", False), ("M. Tech", "M.Tech in CS", True), ("MCA", "MBA", False)])
def test_a_degree_of_letters_is_found_with_or_without_its_dots(part, words, there):
    assert R._in(part, words) is there


def test_an_unclear_stage_is_never_a_reason_to_drop_a_demand():
    [r] = read([{**MANAGER, "when": "maybe", "kind": "person"}])[0].rows
    assert r["stage"] == "bid" and r["staff_kind"] == "role" and len(r["review_reasons"]) >= 2
    [r] = read([{**MANAGER, "when": "winner"}])[0].rows
    assert r["stage"] == "post_award" and staff.rows({"staff_requirements": [r]}) == []


def test_only_pages_with_a_word_about_people_are_asked_and_an_unreadable_one_is_named():
    pages = [page(1, TEAM), page(2, "The system shall print a trial balance."), page(3, "", method="ocr"), page(4, "")]
    got, model = read([COUNT], pages)
    assert len(model.prompts) == 1 and "trial balance" not in model.prompts[0][1]
    assert got.not_read == [{"file": "rfp.pdf", "page": 3}] and got.state == R.INCOMPLETE and got.info["counts"]["asked"] == 2
    assert all(R.asks_about_people(page(1, t)) for t in ("250 persons on its rolls. EPF return", "CVs in Form 7", "Solution Architect", "20 IT professionals", "manpower strength", "Curricula vitae"))


NEW = "The bidder must have at least 80 employees on its payroll."


def amend(change):
    return dict(changes=[{**COUNT, "text": NEW, "count": 80, "file": "c1.pdf", **change}], amendments=[("c1.pdf", [page(1, NEW, "c1.pdf")])])


def test_a_corrigendum_takes_the_place_of_the_demand_it_changes():
    got, _ = read([COUNT, MANAGER], **amend({"change": "replace", "old": COUNT["text"]}))
    first = got.rows[0]
    assert len(got.rows) == 2 and first["personnel"][0]["count"] == 80 and first["requirement_before"] == COUNT["text"] and first["amended_by"] == "c1.pdf" and first["id"] == "ST-1"
    got, _ = read([COUNT, MANAGER], **amend({"change": "delete"}))
    assert got.rows[0]["status"] == "deleted" and len(staff.rows({"staff_requirements": got.rows})) == 1


def test_a_change_that_fits_two_demands_or_none_is_a_row_of_its_own_for_a_person():
    two = "The bidder shall have at least 50 employees in Pune on its payroll."
    pages = [page(1, TEAM + "\n" + two)]
    got, _ = read([COUNT, {**COUNT, "text": two, "count": 50}], pages, **amend({"change": "replace"}))
    assert len(got.rows) == 3 and "which one could not be told" in got.rows[2]["review_reasons"][-1] and all(r["status"] == "active" for r in got.rows)
    got, _ = read([MANAGER], **amend({"change": "delete"}))
    assert len(got.rows) == 2 and got.rows[1]["stage"] == "submission" and got.rows[0]["status"] == "active"
    got, _ = read([COUNT], **amend({"change": "add"}))
    assert len(got.rows) == 2 and "adds" in got.rows[1]["review_reasons"][-1]


def test_the_block_leaves_the_rubric_alone_names_its_gaps_and_finds_its_marks_row():
    rubric = {"pq_criteria": [{"id": "PQ-1"}], "tq_criteria": [{"id": "TQ-1", "rfp_page": "p.1", "title": "Manpower", "description": COUNT["text"]}, {"id": "TQ-2", "rfp_page": "p.11", "title": "x", "description": COUNT["text"]}]}
    before = copy.deepcopy(rubric)
    assert R.add(rubric, [page(1, TEAM)], [], lambda: Model([{**COUNT, "when": "scored", "marks": 10}]), settings) == []
    assert {k: rubric[k] for k in before} == before and rubric["staff_requirements"][0]["scored_by"] == "TQ-1" and rubric["staff_requirements"][0]["max_marks"] == 10
    assert rubric["block_status"]["staff_requirements"]["complete"] is True
    gaps = R.add(copy.deepcopy(before), [page(1, TEAM)], [], lambda: Model(None), settings)
    assert gaps == ["Staff requirements: no answer for rfp.pdf p.1"]
    assert "left out" in R.add(copy.deepcopy(before), [page(1, TEAM)], [], lambda: Model([{**COUNT, "text": "At least 900 people"}]), settings)[0]


def test_a_whole_job_gives_the_same_rubric_with_and_without_the_staff_step(tmp_path):
    from rubric_helpers import Recorder, base_pages, completion, make_settings, replay
    from backend.app.rubric.classify import TenderFile
    from backend.app.rubric.pipeline import run_pipeline

    rfp = tmp_path / "rfp.txt"
    rfp.write_text("\n".join(p["text"] for p in base_pages()) + "\n" + TEAM)
    asked = []

    def script(body, _n):
        if "about the PEOPLE of the bidder" in body["messages"][0]["content"]:
            asked.append(1)
            return completion(json.dumps({"rows": [COUNT]}))
        return replay("1-gemma-nothink")

    out = {}
    for on in (False, True):
        cfg = make_settings(tmp_path / str(on), rubric_staff=on)
        out[on] = run_pipeline([TenderFile(rfp, "rfp", 0)], cfg, lambda cfg=cfg: Recorder(script).gateway(cfg))
    assert asked and out[True].rubric["staff_requirements"][0]["personnel"][0]["count"] == 100 and out[True].block_gaps == []

    def tender(rubric):  # without the new block and without the times and calls of the run
        return json.dumps({k: {n: x for n, x in v.items() if n != "timings"} if isinstance(v, dict) else v for k, v in rubric.items()
                           if k not in ("staff_requirements", "block_status", "extraction")}, sort_keys=True, default=str)

    assert tender(out[True].rubric) == tender(out[False].rubric)
