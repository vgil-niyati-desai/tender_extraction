"""Which projects are read when more fit the search than can be read."""
from backend.app.qualify.experience import client_fits, rank_rest, title_weight

P = [{"id": "bank", "title": "Core Banking Software", "client": "Alpha Co-operative Bank Ltd"},
     {"id": "board", "title": "Integrated management platform", "client": "State Welfare Board"},
     {"id": "dept", "title": "Records portal", "client": "Department of Forests"},
     {"id": "cloud", "title": "Cloud hosting for a hydrogen portal", "client": "Beta Pvt Ltd"}]
WHY = {"bank": ["search 'a' matched Agreement x"] * 9, "board": ["search 'a' matched Completion Certificate y", "search 'b' matched Contract y"],
       "dept": ["search 'a' matched Agreement z"] * 2, "cloud": ["search 'a' matched Work Order w"]}


def test_the_kind_of_client_asked_for_comes_before_the_number_of_searches():
    assert rank_rest("API integration with Government applications", P, WHY, []) == ["board", "dept", "bank", "cloud"]
    assert rank_rest("Core systems for two banks", P, WHY, [])[0] == "bank"


def test_a_condition_that_takes_any_client_prefers_a_completion_paper_then_the_searches():
    text = "Projects for Government / Private clients"
    assert not client_fits(text, "State Welfare Board") and rank_rest(text, P, WHY, [])[:2] == ["board", "bank"]
    once = {**WHY, "board": ["search 'a' matched Completion Certificate y"]}  # one search alone is a weak sign
    assert rank_rest(text, P, once, [])[0] == "bank"


def test_rare_words_of_the_condition_in_a_title_weigh_most():
    many = P + [{"id": f"m{n}", "title": "Mobile banking portal", "client": "x"} for n in range(20)]
    w = title_weight("Experience of implementing data centre, cloud or GPU cluster", many)
    assert w["cloud"] >= 2 and w["bank"] == 0 and w["m1"] == 0
    assert title_weight("a portal", many)["m1"] < 1


def _pick(answer, enabled=True):
    from types import SimpleNamespace

    from backend.app.qualify.experience import pick_projects
    seen = []

    class _LLM:
        def json_call(self, purpose, system, user, **k):
            seen.append(user)
            return answer
    ctx = SimpleNamespace(llm=_LLM(), tender={}, doc=lambda i, **k: ({}, {1: "This is to certify that the firm delivered the cKYC module and it is live."}))
    projects = [{**p, "documents": [{"id": "d", "document_type": "Completion Certificate"}] if p["id"] == "board" else [{"id": "e", "document_type": "Agreement"}]}
                for p in P]
    return pick_projects(ctx, {"id": "X"}, "live integration with CKYC", projects, WHY), seen


def test_projects_left_out_are_added_by_what_their_own_papers_say():
    got, seen = _pick({"2": [2], "1": [3], "0": [1, 4]})
    assert [i for i, _ in got] == ["board"] and "cKYC module" in seen[0] and "only orders or contracts" in seen[0]


def test_a_project_without_a_grade_is_added_and_no_answer_adds_nothing():
    assert [i for i, _ in _pick({"2": [2], "1": [], "0": [1, 4]})[0]] == ["board", "dept"]
    assert _pick(None)[0] == []
