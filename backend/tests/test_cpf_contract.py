"""benchmark/cpf_commercial.py and cpf_financial.py keep the runner's contract. All cases are invented; no model is asked."""
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmark"))
import cpf_commercial  # noqa: E402
import cpf_financial  # noqa: E402
import cpf_terms  # noqa: E402
from test_score_cpf import APP, KEY  # noqa: E402

T = KEY["tenders"]["k01"]
C, F = [e["topic"] for e in T["commercial_terms"]], [e["topic"] for e in T["price_rules"]] + ["line 0", "line 1"]


def test_every_id_once_and_a_right_output_is_right():
    for module, ids in ((cpf_commercial, C), (cpf_financial, F)):
        got = module.score(T, copy.deepcopy(APP))
        assert [r["id"] for r in got["rows"]] == ids and all(r["right"] is True for r in got["rows"]), got
        assert got["invented"] == 0
        json.dumps(got)


def test_an_app_that_read_nothing_gets_nothing():
    for module, ids in ((cpf_commercial, C), (cpf_financial, F)):
        for nothing in ({}, None, {"block_status": {b: {"state": "failed"} for b in ("commercial_terms", "price_rules", "price_schedule")}}):
            got = module.score(T, nothing)
            assert [r["id"] for r in got["rows"]] == ids and not any(r["right"] for r in got["rows"]) and got["invented"] == 0


def test_lines_and_inventions():
    app = copy.deepcopy(APP)
    app["price_schedule"][0].update(quantity="7")
    app["price_schedule"].append({"text": "Helicopter hire", "file": "River RFP.pdf", "page": 10})
    app["commercial_terms"].append({"topic": "insurance", "text": "x", "file": "River RFP.pdf", "page": 1})
    got = {r["id"]: r for r in cpf_financial.score(T, app)["rows"]}
    assert (got["line 0"]["right"], got["line 0"]["why"], got["line 1"]["right"]) == (False, "quantity is not right", True)
    assert cpf_financial.score(T, app)["invented"] == 1 and cpf_commercial.score(T, app)["invented"] == 1
    app["price_schedule"][0].update(quantity="1200", page=11)
    assert [r for r in cpf_financial.score(T, app)["rows"] if r["id"] == "line 0"][0]["why"] == "another page"


def test_a_key_line_keeps_its_place_among_totals():
    key = copy.deepcopy(T)
    key["price_lines"].insert(0, {"kind": "total", "description": "Total A", "source": {"file": "main", "page": 10}})
    assert [r["id"] for r in cpf_financial.score(key, APP)["rows"]][-2:] == ["line 1", "line 2"]


def _pdf(path):
    import pymupdf

    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "EMD of Rs. 5,00,000/- by demand draft.")
        doc.save(path)
    return [{"id": "main", "path": str(path), "sha256": "x", "pages": 1, "role": "rfp"}]


def _pipeline(monkeypatch, gaps):
    from types import SimpleNamespace

    from backend.app.rubric import gateway, pipeline

    seen = {}

    def run(files, cfg, make, cache):
        seen.update(files=[(f.name, f.label) for f in files], on=cfg.rubric_commercial_financial, gateway=type(make()).__name__)
        return SimpleNamespace(rubric={**APP, "pq_criteria": ["not for this category"]}, block_gaps=gaps, pages_dump=lambda: [])

    class Gateway:
        def __init__(self, _cfg):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

    monkeypatch.setattr(gateway, "Gateway", Gateway)
    monkeypatch.setattr(pipeline, "run_pipeline", run)
    return seen


def test_read_runs_the_apps_own_pipeline_in_this_process(monkeypatch, tmp_path):
    seen = _pipeline(monkeypatch, ["Contract and price terms: 1 of 9 pages could not be read from the scan: a p.1"])
    files = [*_pdf(tmp_path / "r.pdf"), {"id": "a1", "path": str(tmp_path / "c.pdf"), "role": "amendment"}]
    got = cpf_commercial.read(files, tmp_path / "out")
    assert seen == {"files": [("r.pdf", "rfp"), ("c.pdf", "amendment")], "on": True, "gateway": "Gateway"}
    assert set(got) == {*cpf_terms.SHOWN, "findings"} and json.dumps(got) and (tmp_path / "out" / "rubric.json").is_file()


@pytest.mark.parametrize("gap", ["no answer for 1 of 9 pages: r.pdf p.1", "another model answered in place of x: y", "the step failed", "files not read: c.docx", "2 answers do not say which model gave them"])
def test_a_question_without_a_proper_answer_stops_the_reading(monkeypatch, tmp_path, gap):
    _pipeline(monkeypatch, [f"Contract and price terms: {gap}"])
    with pytest.raises(RuntimeError, match=gap[:12]):
        cpf_financial.read(_pdf(tmp_path / "r.pdf"), tmp_path / "out")
