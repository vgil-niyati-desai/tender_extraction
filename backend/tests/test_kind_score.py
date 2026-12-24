"""The scorer per kind (DECISIONS 13), on made-up runs only."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.app.kind_gate import gate as G
from backend.app.kind_gate import score as S

EXAMPLE = Path(S.__file__).with_name("example_answers.json")


def pq(i, verdict, *files, check="turnover"):
    return {"id": i, "verdict": verdict, "basis": "evidence", "evidence": [{"id": f"{i}/E{n}", "file_name": f} for n, f in enumerate(files)],
            "parts": [{"part": "p", "check_type": check, "verdict": verdict, "evidence_ids": [f"{i}/E{n}" for n in range(len(files))]}]}


def run(tmp_path, name, rows, items=(), gated=False):
    d = tmp_path / name
    d.mkdir()
    v = {"criteria": list(rows)}
    (d / "verdicts.json").write_text(json.dumps(G.gate_pq(v, set()) if gated else v))
    if items:
        (d / "tq_verdicts.json").write_text(json.dumps({"items": list(items), "totals": {}}))
    return d


def answers(tmp_path, rows, name="a.json", **top):
    f = tmp_path / name
    f.write_text(json.dumps({"format": S.FORMAT, "source": "unseen", **top, "rows": rows}))
    return f


def ten(tmp_path, n=10, bad=(), **top):
    """n turnover rows of tender T, expected Meets on ca.pdf; ``bad``: {row number: (verdict, file)}."""
    got = [pq(f"PQ-{k}", *dict(bad).get(k, ("Meets", "CA.pdf"))) for k in range(1, n + 1)]
    want = [{"tender": "T", "row": f"PQ-{k}", "accepted": ["Meets"], "proof": [["ca.pdf"]]} for k in range(1, n + 1)]
    return S.score(S.load_answers([answers(tmp_path, want, **top)]), {"T": [run(tmp_path, "r", got)]})["kinds"]["eligibility"]["turnover"]


def test_ten_right_rows_pass_and_nine_do_not(tmp_path):
    (tmp_path / "x").mkdir()
    assert ten(tmp_path)["passed"]
    k = ten(tmp_path / "x", 9)
    assert not k["passed"] and k["why_not"] == ["only 9 of 10 rows nobody tuned on"]


@pytest.mark.parametrize("bad, passes, counts", [
    ({1: ("Unable to Verify", "CA.pdf")}, True, (9, 9, 0, 0)),                                          # 90 % exactly
    ({1: ("Unable to Verify", "CA.pdf"), 2: ("Meets", "other.pdf")}, False, (8, 8, 1, 0)),              # right verdict, wrong paper
    ({1: ("Does Not Meet", "CA.pdf")}, False, (9, 9, 0, 1))])                                           # one false Does Not Meet blocks
def test_the_marks(tmp_path, bad, passes, counts):
    k = ten(tmp_path, bad=bad)
    c = k["counting"]
    assert k["passed"] is passes and (c["verdict_right"], c["both_right"], c["false_meets"], c["false_dnm"]) == counts


def test_eighty_nine_point_something_is_not_ninety(tmp_path):
    assert not ten(tmp_path, 19, {1: ("Unable to Verify", "x"), 2: ("Unable to Verify", "x")})["passed"]  # 17 of 19


def test_tuned_rows_never_help_but_a_false_meets_in_the_live_round_blocks(tmp_path):
    k = ten(tmp_path, 12, tuned_on=True, source="live")
    assert not k["passed"] and k["counting"]["rows"] == 0 and k["tuned"]["rows"] == 12
    fresh = [{"tender": "T", "row": f"PQ-{n}", "accepted": ["Meets"], "proof": [["CA.pdf"]]} for n in range(1, 11)]
    for source, passes in (("tuned", True), ("live", False)):
        d = tmp_path / source
        d.mkdir()
        old = {"tender": "OLD", "row": "PQ-1", "source": source, "tuned_on": True, "accepted": ["Partially Meets"], "proof": []}
        res = S.score(S.load_answers([answers(d, [*fresh, old])]), {"T": [run(d, "r", [pq(f"PQ-{n}", "Meets", "CA.pdf") for n in range(1, 11)])], "OLD": [run(d, "o", [pq("PQ-1", "Meets", "x")])]})
        assert res["kinds"]["eligibility"]["turnover"]["passed"] is passes, source


def test_every_run_of_a_row_must_be_right_and_a_missing_row_is_wrong(tmp_path):
    want = S.load_answers([answers(tmp_path, [{"tender": "T", "row": "PQ-1", "accepted": ["Partially Meets"], "proof": []},
                                              {"tender": "T", "row": "PQ-9", "kind": "staff", "accepted": ["Meets"], "proof": []}])])
    res = S.score(want, {"T": [run(tmp_path, "r1", [pq("PQ-1", "Partially Meets")]), run(tmp_path, "r2", [pq("PQ-1", "Meets")])]})
    one, nine = res["rows"]
    assert one["got"] == ["Partially Meets", "Meets"] and one["false_meets"] and not one["verdict_right"]
    assert nine["got"] == ["not judged"] * 2 and nine["kinds"] == ["staff"] and not nine["verdict_right"]


def test_the_apps_own_answer_is_scored_also_behind_the_gate(tmp_path):
    want = S.load_answers([answers(tmp_path, [{"tender": "T", "row": "PQ-1", "accepted": ["Meets"], "proof": [["ca.pdf"]]}])])
    res = S.score(want, {"T": [run(tmp_path, "r", [pq("PQ-1", "Meets", "CA.pdf")], gated=True)]})
    assert res["rows"][0]["got"] == ["Meets"] and res["rows"][0]["proof_right"]


@pytest.mark.parametrize("extra, right", [
    ({"proof": [["b.pdf"], ["CA.pdf", "accounts.pdf"]]}, True), ({"proof": [["CA.pdf", "c.pdf"]]}, False), ({"proof": []}, True), ({}, False),
    ({"proof": [["CA.pdf"]], "not_proof": ["Accounts.PDF"]}, False), ({"proof_read": {"right": True}}, True), ({"proof": [["CA.pdf"]], "proof_read": {"right": False}}, False),
    ({"proof": [["Turnover copy.jpg"]], "same_papers": [["turnover copy", "CA.pdf"]]}, True), ({"proof": [], "not_proof": ["Turnover copy.jpg"], "same_papers": [["turnover copy", "CA.pdf"]]}, False)])
def test_proof(extra, right):
    want = {"tender": "T", "row": "PQ-1", "source": "unseen", "tuned_on": False, "accepted": ["Meets"], **extra}
    assert S.score_row("eligibility", want, [pq("PQ-1", "Meets", "ca.pdf", "accounts.pdf")])["proof_right"] is right


def test_the_reviewers_kind_counts_beside_the_apps(tmp_path):
    want = {"tender": "T", "row": "PQ-1", "source": "unseen", "tuned_on": False, "kind": "solvency_credit", "accepted": ["Meets"], "proof": []}
    assert S.score_row("eligibility", want, [pq("PQ-1", "Meets", check="declaration")])["kinds"] == ["solvency_credit", "declarations"]


def test_technical_rows_are_scored_apart_and_too_many_proven_marks_are_a_false_meets(tmp_path):
    item = {"id": "TQ-1", "type": "experience", "covered": True, "evidence_verdict": "Partially Meets", "verdict": "Partially Meets", "proven_marks": 8.0, "max_marks": 10,
            "units": [{"evidence_ids": ["E1"]}], "evidence": [{"id": "E1", "file_name": "a.pdf"}], "pq": []}
    for most, false in ((10, False), (5, True)):
        want = {"tender": "T", "row": "TQ-1", "source": "unseen", "tuned_on": False, "accepted": ["Partially Meets"], "proof": [["a.pdf"]], "proven_marks": most}
        got = S.score_row("technical", want, [item])
        assert got["false_meets"] is false and got["verdict_right"] is not false and got["kinds"] == ["past_work"]


@pytest.mark.parametrize("row", [{"accepted": ["Yes"]}, {"accepted": []}, {"accepted": ["Meets"], "source": "guess"}, {"accepted": ["Meets"], "proof": ["a.pdf"]},
                                 {"accepted": ["Meets"], "kind": "new"}, {"accepted": ["Meets"], "side": "x"}])
def test_unclear_answers_are_refused(tmp_path, row):
    with pytest.raises(S.AnswerError):
        S.load_answers([answers(tmp_path, [{"tender": "T", "row": "PQ-1", **row}])])


def test_two_files_a_row_called_tuned_once_is_tuned_and_a_contradiction_is_refused(tmp_path):
    r = {"tender": "T", "row": "PQ-1", "accepted": ["Meets"]}
    got = S.load_answers([answers(tmp_path, [r]), answers(tmp_path, [{**r, "source": "tuned"}], "b.json")])
    assert got["eligibility", "T", "PQ-1"]["tuned_on"]
    with pytest.raises(S.AnswerError):
        S.load_answers([answers(tmp_path, [r]), answers(tmp_path, [{**r, "accepted": ["Unable to Verify"]}], "c.json")])


def test_the_command_writes_a_report_and_only_a_proposal(tmp_path, capsys):
    rows = [pq("PQ-1", "Meets", "CA turnover certificate.pdf"), pq("PQ-2", "Meets", "Work order Beta Town.pdf", check="similar_experience")]
    before = S.Path(S.__file__).with_name("settings.json").read_text()
    code = S.main(["--answers", str(EXAMPLE), "--run", f"example-water-board={run(tmp_path, 'r', rows)}", "--out", str(tmp_path / "out")])
    text = (tmp_path / "out" / "KINDS.md").read_text()
    assert code == 0 and "FALSE MEETS" in text and "Fewer than 10 rows that count" in text
    assert "not passed" in json.dumps(json.loads((tmp_path / "out" / "settings.proposed.json").read_text())) and S.Path(S.__file__).with_name("settings.json").read_text() == before
    assert S.main(["--answers", str(tmp_path / "none.json"), "--out", str(tmp_path / "o2")]) == 2


# ---------------------------------------------------------------- DECISIONS 15: a row with marks has one answer, and it follows the proven marks

def tq(verdict, proven, possible=0.0, evidence=None, **kw):
    return {"id": "TQ-1", "type": "experience", "covered": True, "marks_calculated": True, "max_marks": 10.0, "proven_marks": proven, "possible_marks": possible, "verdict": verdict,
            "evidence_verdict": evidence or verdict, "units": [{"evidence_ids": ["E1"]}], "evidence": [{"id": "E1", "file_name": "a.pdf"}], "pq": [], **kw}


@pytest.mark.parametrize("name, row, accepted, marks, right, false_meets, says", [
    ("full marks", tq("Meets", 10.0), "Meets", 10, True, False, ""),
    ("a lower step", tq("Partially Meets", 5.0), "Partially Meets", 5, True, False, ""),
    ("a lower step, the papers alone would say Meets", tq("Partially Meets", 5.0, evidence="Meets"), "Partially Meets", 5, True, False, ""),
    ("nothing proven", tq("Unable to Verify", 0.0, 10.0, evidence="Partially Meets"), "Unable to Verify", 0, True, False, ""),
    ("no step can be reached, on a fact", tq("Does Not Meet", 0.0), "Does Not Meet", 0, True, False, ""),
    ("Meets where a lower step is right", tq("Meets", 10.0), "Partially Meets", 5, False, True, "10 marks proven, at most 5 are"),
    ("Partially Meets on possible marks only", tq("Partially Meets", 0.0, 10.0), "Partially Meets", 5, False, False, "mean Unable to Verify or Does Not Meet"),
    ("Meets without the marks for it", tq("Meets", 5.0), "Meets", 10, False, False, "mean Partially Meets"),
    ("right word, too many marks", tq("Partially Meets", 8.0), "Partially Meets", 5, False, True, "8 marks proven, at most 5 are"),
    ("right word, fewer marks", tq("Partially Meets", 2.0), "Partially Meets", 5, True, False, "only 2 of 5 marks proven"),
    ("marks given by people, nothing proven", tq("Unable to Verify", 0.0, marks_calculated=False), "Unable to Verify", 0, True, False, ""),
    ("marks given by people, nothing proven, yet Partially Meets", tq("Partially Meets", 0.0, marks_calculated=False), "Partially Meets", None, False, False, "mean Unable to Verify or Does Not Meet"),
    ("no marks for this tender, yet Meets", tq("Meets", None, None, marks_calculated=False, max_marks=None), "Meets", None, False, False, "mean Unable to Verify or Does Not Meet")])
def test_the_answer_of_a_technical_row_follows_its_proven_marks(name, row, accepted, marks, right, false_meets, says):
    want = {"tender": "T", "row": "TQ-1", "source": "unseen", "tuned_on": False, "accepted": [accepted], "proof": [["a.pdf"]], "proven_marks": marks}
    got = S.score_row("technical", want, [row])
    assert (got["verdict_right"], got["false_meets"]) == (right, false_meets), name
    assert says in "; ".join(got["why"]) and got["fewer_marks"] is (name == "right word, fewer marks")


def test_the_share_of_too_careful_rows_stands_in_the_table_of_its_kind(tmp_path):
    d = tmp_path / "r"
    d.mkdir()
    (d / "tq_verdicts.json").write_text(json.dumps({"items": [{**tq("Partially Meets", 2.0 if n < 3 else 5.0), "id": f"TQ-{n}"} for n in range(1, 11)], "totals": {}}))
    want = [{"tender": "T", "row": f"TQ-{n}", "side": "technical", "accepted": ["Partially Meets"], "proven_marks": 5, "proof": [["a.pdf"]]} for n in range(1, 11)]
    res = S.score(S.load_answers([answers(tmp_path, want)]), {"T": [d]})
    past = res["kinds"]["technical"]["past_work"]
    assert past["passed"] and past["counting"]["too_careful"] == 2
    line = next(x for x in S.report(res).split("## Technical rows")[1].splitlines() if x.startswith("| Past work"))
    assert "2 of 10 (20 %); live round no rows" in line and "Too careful" not in S.report(res).split("## Technical rows")[0]


def test_a_failed_row_is_not_judged_and_a_row_people_score_is_unable_to_verify():
    want = {"tender": "T", "row": "TQ-1", "source": "unseen", "tuned_on": False, "accepted": ["Unable to Verify"], "proof": [], "kind": "staff"}
    assert S.score_row("technical", want, [{"id": "TQ-1", "type": "error", "error": "x", "verdict": None}])["got"] == ["not judged"]
    person = S.score_row("technical", want, [{"id": "TQ-1", "type": "person", "covered": False, "verdict": None, "max_marks": 5.0}])
    assert person["got"] == ["Unable to Verify"] and person["verdict_right"] and "staff" in person["kinds"]


def test_the_report_counts_every_answer_names_the_false_ones_and_opens_nothing(tmp_path):
    d = tmp_path / "r"
    d.mkdir()
    row = lambda i, v, f: {"id": i, "verdict": v, "basis": "evidence", "parts": [{"part": "Turnover", "check_type": "turnover", "verdict": v, "evidence_ids": ["E1"]}], "evidence": [{"id": "E1", "file_name": f}]}  # noqa: E731
    (d / "verdicts.json").write_text(json.dumps({"criteria": [row("PQ-1", "Meets", "a.pdf"), row("PQ-2", "Meets", "wrong.pdf"), row("PQ-3", "Meets", "a.pdf"), row("PQ-4", "Unable to Verify", "a.pdf")]}))
    want = [{"tender": "T", "row": f"PQ-{n}", "accepted": [a], "proof": [["a.pdf"]]} for n, a in ((1, "Meets"), (2, "Meets"), (3, "Partially Meets"), (4, "Unable to Verify"))]
    res = S.score(S.load_answers([answers(tmp_path, want)]), {"T": [d]})
    text = S.report(res)
    line = next(x for x in text.split("rows nobody tuned on\n")[1].splitlines() if x.startswith("| Turnover"))
    assert line == "| Turnover | 1 of 3 (1) | never given | 1 of 1 (1) | never given | 0 |"
    assert "- FALSE MEETS: T PQ-3 (Turnover; unseen), expected Partially Meets" in text and "- FALSE MEETS, PENDING READER: T PQ-2 (Turnover; unseen), expected Meets" in text and text.count("- FALSE") == 2
    assert "opens nothing" in text and "PASSED" not in text
    assert "| All parts found, please confirm | 3 | 2 | 0 | 0 | 0 | 0 |" in text and "| An open point, please check | 1 | 0 | 0 | 0 | 0 | 0 |" in text  # PQ-3 looks complete and is not: that is what the hint is worth


@pytest.mark.parametrize("name, want, papers, right, false, pending", [
    ("the key's papers", {"proof": [["a.pdf"]]}, ["a.pdf"], True, False, False),
    ("a person read them as no proof, though Meets is the true answer", {"proof": [["a.pdf"]], "proof_read": {"right": False, "why": "another line of work"}}, ["b.pdf"], False, True, False),
    ("the reader wins over the key", {"proof": [["a.pdf"]], "proof_read": {"right": False}}, ["a.pdf"], False, True, False),
    ("another valid paper that the reader accepts", {"proof": [["a.pdf"]], "proof_read": {"right": True}}, ["b.pdf"], True, False, False),
    ("another paper nobody has read", {"proof": [["a.pdf"]]}, ["b.pdf"], False, True, True),
    ("only a part of the proof", {"proof": [["a.pdf", "c.pdf"]]}, ["a.pdf"], False, True, True),
    ("a paper the key names as no proof", {"proof": [["a.pdf"]], "not_proof": ["b.pdf"]}, ["a.pdf", "b.pdf"], False, True, False),
    ("the key names no proof at all", {"proof": None}, ["a.pdf"], False, True, True)])
@pytest.mark.parametrize("side", ["eligibility", "technical"])
def test_a_meets_must_stand_on_the_papers_it_shows(side, name, want, papers, right, false, pending):
    ev = [{"id": f"E{n}", "file_name": f} for n, f in enumerate(papers)]
    row = {"id": "PQ-5", "verdict": "Meets", "parts": [], "evidence": ev} if side == "eligibility" else tq("Meets", 10.0, units=[], evidence=None, **{}) | {"evidence": ev, "evidence_verdict": "Meets"}
    r = S.score_row(side, {"tender": "T", "row": "PQ-5", "source": "live", "tuned_on": True, "accepted": ["Meets"], **want}, [row])
    assert (r["verdict_right"], r["proof_right"], r["false_meets"], r["pending_reader"]) == (right, right, false, pending), name
    kind = S.decide(r["kinds"][0], [r])
    assert any("false Meets, pending reader" in w for w in kind["why_not"]) is pending and any(w.endswith("false Meets") for w in kind["why_not"]) is (false and not pending)


def test_wrong_papers_under_another_answer_are_no_false_meets():
    row = {"id": "PQ-5", "verdict": "Partially Meets", "parts": [], "evidence": [{"id": "E1", "file_name": "b.pdf"}]}
    r = S.score_row("eligibility", {"tender": "T", "row": "PQ-5", "source": "live", "tuned_on": True, "accepted": ["Partially Meets"], "proof": [["a.pdf"]]}, [row])
    assert r["verdict_right"] and not r["proof_right"] and not r["false_meets"] and not r["pending_reader"]
