"""The extra pass for contract and price terms: what is asked, what is kept, and that nothing else of the rubric changes."""
import contextlib
import copy
import json
import re

import pytest

from backend.app.rubric import commercial_financial as cf
from backend.app.rubric.gateway import CallResult, GatewayError
from backend.app.settings import RUBRIC_STRONG_MODEL
from rubric_helpers import make_settings


def _page(n, text, file="rfp.pdf", **more):
    return {"file": file, "page": n, "text": text, "typed": text, "method": "digital", **more}


PAGES = [
    _page(1, "Contents\nPayment terms ........ 12\nPenalty ........ 13\nWarranty ........ 14\nEMD ........ 2\nIPR ........ 15\nTermination ........ 16"),
    _page(2, "The bidder shall deposit EMD of Rs. 5,00,000/- by demand draft."),
    _page(3, "The software shall list all employees of the department."),
    _page(4, "FINANCIAL BID FORMAT\nPart A\nSl. No. Item Unit Qty"),
    _page(5, "1 Core banking for branches Branch 26\n2 Training Lot 1\n3 Total (1+2)"),
    _page(6, "Liquidated damages of 0.5% of the contract value per week, subject to a maximum of 10% of the contract value."),
]


class Gateway:
    def __init__(self, rows=None, fail=(), answered_by=None):
        self.rows, self.fail, self.asked, self.calls, self.answered_by = rows or [], fail, [], [], answered_by

    def chat(self, **kw):
        user = kw["messages"][-1]["content"]
        self.asked.append(kw)
        self.calls.append({"purpose": kw["purpose"], "model": kw["model"], **({"response_model": self.answered_by} if self.answered_by else {})})
        if self.fail == "all" or any(f"p.{n}]" in user for n in self.fail):
            raise GatewayError("DOWN", "no answer")
        rows = [r for r in self.rows if f"{r.get('file', 'rfp.pdf')} p.{r['page']}]" in user and r["text"].split()[-1] in user]
        return CallResult(content=json.dumps({"rows": rows}), finish_reason="stop", **_rest(CallResult))


def _rest(cls):
    import dataclasses

    return {f.name: {} if "dict" in str(f.type) else 0 if "int" in str(f.type) or "float" in str(f.type) else "" for f in dataclasses.fields(cls)
            if f.name not in ("content", "finish_reason") and f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING}


ROWS = [
    {"topic": "emd", "page": 2, "text": "The bidder shall deposit EMD of Rs. 5,00,000/- by demand draft.", "number": 500000, "unit": "INR"},
    {"topic": "delay_damages", "page": 6, "text": "Liquidated damages of 0.5% of the contract value per week, subject to a maximum of 10% of the contract value.", "number": "0.5", "unit": "%", "per": "week",
     "base": "contract_value", "cap": 10, "cap_base": "contract_value"},
    {"topic": "price_line", "page": 5, "text": "Core banking for branches", "item_no": "1", "quantity": 26, "quantity_unit": "Branch"},
    {"topic": "price_line", "page": 5, "text": "Total (1+2)", "item_no": 3, "total_of": "1+2"},
]


def _add(rows, pages=PAGES, amendments=(), fail=(), rubric=None, answered_by=None):
    rubric, gw = rubric if rubric is not None else {}, Gateway(rows, fail, answered_by)
    cf.add(rubric, pages, list(amendments), lambda: gw, make_settings())
    return rubric, gw


def _status(rubric):
    status = rubric["block_status"]["commercial_terms"]
    assert all(rubric["block_status"][b]["complete"] == status["complete"] for b in cf.BLOCKS)
    return status


def _asked_pages(gw):
    return {(m.group(1), int(m.group(2))) for kw in gw.asked for m in re.finditer(r"=== \[(\S+) p\.(\d+)\] ===", kw["messages"][-1]["content"])}


# ---------------------------------------------------------------- nothing is skipped in silence

def test_every_page_is_asked_and_counted():
    amendment = [_page(n, "x" * 4000 + f" clause {n}", "c1.pdf") for n in range(1, 100)]  # 99 pages of corrigenda, far more than one call holds
    rubric, gw = _add(ROWS, amendments=[("c1.pdf", amendment)])
    assert _asked_pages(gw) == {(p["file"], p["page"]) for p in PAGES + amendment}
    assert _status(rubric)["complete"] and not _status(rubric)["warnings"]
    assert _status(rubric)["counts"] == {"pages": 105, "pages_asked": 105, "pages_answered": 105, "pages_blank": 0, "rows_read": 4, "rows_kept": 4}


def test_a_long_page_and_a_long_table_reach_the_model_whole():
    lines = [f"{n} Module number {n} Lot 1" for n in range(1, 801)]
    rows = [{"topic": "price_line", "page": 1, "text": f"Module number {n}", "item_no": n, "quantity": 1} for n in range(1, 801)]
    rubric, gw = _add(rows, [_page(1, "\n".join(lines))])
    sent = "\n".join(kw["messages"][-1]["content"] for kw in gw.asked)
    assert all(x in sent for x in lines)
    assert [int(x["item_no"]) for x in rubric["price_schedule"]] == list(range(1, 801)) and _status(rubric)["complete"]


def test_an_answer_cut_off_by_its_length_is_asked_again_in_halves_or_said():
    lines = "\n".join(f"{n} Module number {n} Lot 1" for n in range(1, 401))

    class Short(Gateway):  # answers only what is short enough
        def chat(self, **kw):
            res = super().chat(**kw)
            return res if len(kw["messages"][-1]["content"]) < self.room else CallResult(**{**res.__dict__, "finish_reason": "length"})

    rows = [{"topic": "price_line", "page": 1, "text": "Module number 7", "item_no": 7}]
    for room, complete in ((len(lines) * 0.7, True), (50, False)):
        gw, rubric = Short(rows), {}
        gw.room = room
        gaps = cf.add(rubric, [_page(1, lines)], [], lambda: gw, make_settings())
        assert _status(rubric)["complete"] is complete and bool(gaps) is not complete
    assert "no answer for 1 of 1 pages: rfp.pdf p.1" in gaps[0] and _status(rubric)["state"] == "failed"


def test_a_stand_in_model_is_named():
    rubric, _ = _add(ROWS, answered_by="gemma-4-26b-a4b")
    assert not _status(rubric)["complete"] and "gemma-4-26b-a4b" in _status(rubric)["warnings"][0]
    for name in (None, RUBRIC_STRONG_MODEL, f"vendor/{RUBRIC_STRONG_MODEL}-awq"):
        assert _status(_add(ROWS, answered_by=name)[0])["complete"], name


def test_left_out_rows_pages_and_files_are_said():
    for bad, word in (({**ROWS[0], "text": "Everybody has to bring gold and silver bars instead of a demand draft."}, "do not stand on the page"), ({**ROWS[0], "topic": "weather"}, "no known subject")):
        rubric, _ = _add([bad, ROWS[1]])
        assert not _status(rubric)["complete"] and word in _status(rubric)["warnings"][0]
        assert _status(rubric)["counts"]["rows_read"] - _status(rubric)["counts"]["rows_kept"] == 1
    rubric, _ = _add(ROWS, [*PAGES, _page(7, "", method="read_failed"), _page(8, "")])
    assert _status(rubric)["warnings"] == ["1 of 8 pages could not be read from the scan: rfp.pdf p.7"] and "p.8" not in _status(rubric)["warnings"][0]
    assert (_status(rubric)["counts"]["pages_blank"], _status(rubric)["counts"]["pages_asked"]) == (1, 6)  # an empty page is counted, not a fault
    half_read = _page(7, "EMD of Rs 1", method="read_failed")  # some text came out of the scan: asked, and still no page to rely on
    rubric, gw = _add(ROWS, [*PAGES, half_read])
    assert ("rfp.pdf", 7) in _asked_pages(gw) and "from the scan: rfp.pdf p.7" in _status(rubric)["warnings"][0]
    rubric = {}
    gaps = cf.add(rubric, PAGES, [], lambda: Gateway(ROWS), make_settings(), ["c2.docx"])
    assert "files not read: c2.docx" in gaps[0] and not _status(rubric)["complete"]


def test_a_tender_without_text_is_no_empty_answer():
    rubric, gw = _add([], [_page(1, ""), _page(2, " ")])
    assert _status(rubric)["state"] == "failed" and _status(rubric)["warnings"] and not gw.asked


# ---------------------------------------------------------------- what is kept


def test_rows_get_their_block_their_place_and_checked_values():
    rubric, gw = _add(ROWS)
    assert [(r["id"], r["topic"], r["page"]) for r in rubric["commercial_terms"]] == [("CT-1", "emd", 2), ("CT-2", "delay_damages", 6)]
    emd, ld = rubric["commercial_terms"]
    assert (emd["number"], emd["unit"], emd["unread"]) == (500000, "INR", False)
    assert (ld["number"], ld["per"], ld["base"], ld["cap"]) == (0.5, "week", "contract_value", 10)
    assert [(x["item_no"], x.get("quantity"), x.get("total_of")) for x in rubric["price_schedule"]] == [("1", "26", None), ("3", None, "1+2")]
    assert {s["state"] for s in rubric["block_status"].values()} == {"found", "none"} and rubric["price_rules"] == []
    assert {kw["purpose"] for kw in gw.asked} == {"commercial_financial"}


@pytest.mark.parametrize("value,text,want", [
    ("0.5", "at 0.5% per week", 0.5), (5, "at 0.5% per week", None), (5, "15 % of the value", None), ("5,00,000", "Rs.5,00,000/-", 500000), (500000, "Rs 5,00,0001", None),
    ("10%", "maximum of 10 %.", 10), (10, "10.5 %", None), ("ten", "ten percent", None), (True, "1 year", None), (3, "clause 6.3 applies", None), (12, "12 months.", 12)])
def test_a_figure_counts_only_when_the_words_show_it(value, text, want):
    assert cf.figure(value, text) == want


def test_an_invented_figure_is_dropped_and_said():
    row, = _add([{**ROWS[1], "number": 1, "cap": 20}])[0]["commercial_terms"]
    assert "number" not in row and "cap" not in row and row["unread"] is True


def test_choices_outside_the_list_are_left_out():
    row = cf.term({"topic": "ip_ownership", "text": "IPR vests in the Department", "file": "a", "page": 1, "who": ["client_all", "me"], "unit": "bananas", "base": "x"})
    assert row["who"] == ["client_all"] and "unit" not in row and "base" not in row
    assert cf.term({"topic": "stated_count", "text": "across 23 branches", "file": "a", "page": 1, "number": 23, "unit": "Branches"})["unit"] == "branches"


def test_amendments_are_read_and_numbered_in_order():
    a1, a2 = [_page(1, "EMD is revised to Rs 2,00,000", "c1.pdf")], [_page(1, "EMD is revised to Rs 1,00,000", "c2.pdf")]
    rows = [{"topic": "emd", "page": 1, "file": "c1.pdf", "text": "EMD is revised to Rs 2,00,000", "number": 200000}, {"topic": "emd", "page": 1, "file": "c2.pdf", "text": "EMD is revised to Rs 1,00,000", "number": 100000}]
    rubric, _ = _add(rows, PAGES[1:2], [("c1.pdf", a1), ("c2.pdf", a2)])
    assert [(r["file"], r["amendment"], r["number"]) for r in rubric["commercial_terms"]] == [("c1.pdf", 1, 200000), ("c2.pdf", 2, 100000)]


def test_nothing_else_of_the_rubric_changes():
    before = {"pq_criteria": [{"id": "PQ-1"}], "contract_terms": {"warranty": 1}, "tender_meta": {"emd_amount": "5"}, "block_status": {"staff_requirements": {"state": "found"}}}
    pages = copy.deepcopy(PAGES)
    rubric, _ = _add(ROWS, pages, rubric=copy.deepcopy(before))
    assert {k: rubric[k] for k in ("pq_criteria", "contract_terms", "tender_meta")} == {k: before[k] for k in ("pq_criteria", "contract_terms", "tender_meta")}
    assert rubric["block_status"]["staff_requirements"] == {"state": "found"} and pages == PAGES


def test_pages_without_an_answer_are_named_and_a_dead_service_is_no_empty_tender():
    rubric, _ = _add(ROWS, fail=(6,))
    assert {x["page"] for x in _status(rubric)["not_read"]} == {6} and "rfp.pdf p.6" in _status(rubric)["warnings"][0]
    assert _status(rubric)["state"] == "found" and not _status(rubric)["complete"] and _status(rubric)["counts"]["pages_answered"] == 5
    rubric, _ = _add(ROWS, fail="all")
    assert {s["state"] for s in rubric["block_status"].values()} == {"failed"}

    def broken():
        raise RuntimeError("no gateway")

    rubric = {"pq_criteria": [1]}
    assert cf.add(rubric, PAGES, [], broken, make_settings()) == ["Contract and price terms: the step failed"]
    assert rubric["pq_criteria"] == [1] and rubric["commercial_terms"] == [] and _status(rubric)["state"] == "failed"


def test_a_price_form_in_another_file_is_said():
    text = "The Commercial Bill of Material has been attached in a separate file."
    rubric, _ = _add([{"topic": "separate_price_file", "page": 2, "text": text}], [_page(2, text)])
    assert rubric["block_status"]["price_schedule"]["state"] == "separate_file"


# ---------------------------------------------------------------- a gap reaches the job

def test_a_gap_makes_the_job_incomplete_and_leaves_the_rubric_whole(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from backend.app.rubric import jobs

    rubric = {"validation": {"completeness_problem": None, "counts": {"warnings": 0}, "rows_needing_review": []}}
    metrics = SimpleNamespace(stage=lambda *_: contextlib.nullcontext(), metrics_summary=dict)
    for gaps, status in (([], "complete"), (["Contract and price terms: no answer for 1 of 9 pages: a.pdf p.3"], "incomplete")):
        monkeypatch.setattr(jobs, "run_pipeline", lambda *a, **k: SimpleNamespace(
            rubric=rubric, raw={}, complete=True, block_gaps=gaps, issues=list(gaps), duplicates={}, context=SimpleNamespace(mode="full"), metrics=metrics, metrics_summary=lambda *_: {}))
        monkeypatch.setattr("backend.app.rubric.report.write_rubric_report", lambda *a, **k: None)
        job = jobs.create([("a.pdf", b"%PDF-1.4", "rfp")], [1])
        jobs.process(job.job_id)
        job = jobs.load(job.job_id)
        assert (job.status, job.stage, job.report_available, job.issues) == (status, status, True, gaps)
        assert (job.completeness_problem or "") == "".join(gaps)


def test_stored_gaps_are_read_again():
    rubric, _ = _add(ROWS, fail=(6,))
    assert cf.gaps_of(json.loads(json.dumps(rubric))) and not cf.gaps_of(_add(ROWS)[0]) and not cf.gaps_of({}) and not cf.gaps_of({"block_status": None})


# ---------------------------------------------------------------- the whole way, through the real gateway

def _job(monkeypatch, tmp_path, on, answer):
    from fastapi.testclient import TestClient

    from backend.app.main import app
    from backend.app.rubric import jobs
    from backend.app import rubric_api
    from backend.app.rubric import pipeline
    from rubric_helpers import Recorder, completion, replay
    from test_rubric_api import DETAILS_FIXED, _upload, _use

    cfg = make_settings(tmp_path / str(on), rubric_commercial_financial=on)
    for module in (jobs, rubric_api, pipeline):
        monkeypatch.setattr(module, "settings", cfg, raising=False)
    old = iter([replay("3-gemma-think-repeat"), replay("1-gemma-nothink"), completion(json.dumps(DETAILS_FIXED))])
    rec = Recorder(lambda body, _n: answer(body) if "contract terms and price rules" in json.dumps(body["messages"][0]) else next(old))
    _use(monkeypatch, rec, cfg)
    with TestClient(app) as client:
        job_id = _upload(client, tmp_path).json()["job_id"]
        job = client.get(f"/api/jobs/{job_id}").json()
        page = client.get(f"/api/jobs/{job_id}/commercial").json() if on else None
        return job, json.loads((jobs.job_dir(job_id) / "rubric.json").read_text()), page


def _without(rubric):
    """The rubric without the new blocks and without stopwatch readings."""
    def plain(v):
        if isinstance(v, dict):
            return {k: plain(x) for k, x in v.items() if "seconds" not in k and "timing" not in k}
        return [plain(x) for x in v] if isinstance(v, list) else v

    return json.dumps(plain({k: v for k, v in rubric.items() if k not in (*cf.BLOCKS, "block_status")}), sort_keys=True)


def test_the_finished_rubric_is_the_same_with_and_without_the_pass(monkeypatch, tmp_path):
    from rubric_helpers import completion

    empty = lambda body: completion('{"rows": []}', model=body["model"])  # noqa: E731
    job_off, off, _ = _job(monkeypatch, tmp_path, False, empty)
    job_on, on, page = _job(monkeypatch, tmp_path, True, empty)
    assert _without(on) == _without(off) and set(cf.BLOCKS) <= set(on) and not set(cf.BLOCKS) & set(off)
    assert job_off["status"] == job_on["status"] == "complete" and page["read"] and not page["terms"]


@pytest.mark.parametrize("fault,said", [("silent", "no answer for"), ("stand_in", "another model answered"), ("cut", "no answer for")])
def test_a_fault_of_the_model_reaches_job_and_page(monkeypatch, tmp_path, fault, said):
    from rubric_helpers import completion

    def answer(body):
        if fault == "silent":
            return completion("", model=body["model"])
        return completion('{"rows": []}', finish="length" if fault == "cut" else "stop", model="gemma-4-26b-a4b" if fault == "stand_in" else body["model"])

    job, rubric, page = _job(monkeypatch, tmp_path, True, answer)
    assert job["status"] == "incomplete" and any(said in x for x in job["issues"]) and said in job["completeness_problem"]
    assert job["report_available"] and rubric["validation"]["status"] == "complete"  # the eligibility side is whole and stays usable
    assert not page["status"]["commercial_terms"]["complete"] and said in page["status"]["commercial_terms"]["warnings"][0]
