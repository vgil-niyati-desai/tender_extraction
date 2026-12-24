"""A question the model never answers, or the small model answers in place of the main one, is said openly. All HTTP is mocked."""
from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import httpx
import pytest

from backend.app.rubric import harvest as H
from backend.app.rubric.fact_enrich import enrich_missing_facts
from backend.app.rubric.gateway import Gateway, GatewayError
from backend.app.rubric.relations import ask_relations
from backend.app.rubric.unanswered import gap_messages, note_gap, say_gaps
from backend.app.settings import RUBRIC_MODEL, RUBRIC_STRONG_MODEL
from rubric_helpers import Recorder, completion, make_settings
from test_rubric_modes import DETAILS, PQ, TQ, _cli, _section_of

CRASH = httpx.Response(500, json={"error": {"message": "EngineCore died"}})


def _ask(gw: Gateway):
    return gw.chat(purpose="p", model="m", max_tokens=5, messages=[{"role": "user", "content": "x"}])


@pytest.mark.parametrize("status", [500, 502, 504, 520, 599])
def test_a_crashed_model_is_asked_again_after_a_pause(status):
    waits: list[float] = []
    rec = Recorder([httpx.Response(status), httpx.Response(status), completion("ok")])
    with Gateway(make_settings(llm_max_retries=3, llm_max_wait_seconds=900), transport=httpx.MockTransport(rec), sleep=waits.append) as gw:
        assert _ask(gw).content == "ok" and gw.calls[0]["http_attempts"] == 3
    assert waits == [5.0, 20.0]  # its process has to come back first


def test_a_model_that_stays_down_ends_in_an_error_and_a_wrong_request_is_not_repeated():
    rec = Recorder(lambda body, i: CRASH)
    with Gateway(make_settings(llm_max_retries=3, llm_max_wait_seconds=900), transport=httpx.MockTransport(rec), sleep=lambda s: None) as gw:
        with pytest.raises(GatewayError):
            _ask(gw)
    assert len(rec.requests) == 4
    rec = Recorder(lambda body, i: httpx.Response(400, json={"error": {"message": "bad"}}))
    with rec.gateway() as gw, pytest.raises(GatewayError):
        _ask(gw)
    assert len(rec.requests) == 1


def _down(*sections):
    """The main model is down for these parts; everything else is answered."""
    answers = {"details": DETAILS, "pq": PQ, "tq": TQ}

    def script(body, _i):
        s = _section_of(body)
        return httpx.Response(500) if s in sections and body["model"] == RUBRIC_STRONG_MODEL else completion(json.dumps(answers[s]), model=body["model"])
    return script


def test_the_small_model_in_place_of_the_main_one_is_a_warning_in_the_rubric_and_the_log(tmp_path, monkeypatch, caplog):
    with caplog.at_level(logging.WARNING):
        code, rec, out = _cli(tmp_path, monkeypatch, _down("tq"), "--mode", "sectioned", "--first-think", "off")
    r = json.loads((out / "rubric.json").read_text())
    said = [w["message"] for w in r["validation"]["warnings"] if w["message"].startswith("MODEL")]
    assert len(said) == 1 and "technical criteria" in said[0] and RUBRIC_MODEL in said[0] and "HTTP 500" in said[0]
    assert said[0] in r["tender_meta"]["extraction_warning"] and r["extraction"]["unanswered"] == said
    assert any("STAND-IN" in m for m in caplog.messages) and r["tq_criteria"]
    import pymupdf

    with pymupdf.open(out / "rubric-report.pdf") as doc:
        assert "MODEL STAND-IN" in " ".join("".join(p.get_text() for p in doc).split())


def test_the_small_model_finding_rows_the_main_one_did_not_is_said_as_such(tmp_path, monkeypatch):
    def script(body, _i):
        s = _section_of(body)
        found = {"pq_criteria": []} if s == "pq" and body["model"] == RUBRIC_STRONG_MODEL else {"details": DETAILS, "pq": PQ, "tq": TQ}[s]
        return completion(json.dumps(found), model=body["model"])

    _, _, out = _cli(tmp_path, monkeypatch, script, "--mode", "sectioned", "--first-think", "off")
    said = json.loads((out / "rubric.json").read_text())["extraction"]["unanswered"]
    assert len(said) == 1 and "eligibility table" in said[0] and "found nothing there" in said[0] and "no usable answer" not in said[0]


def test_a_reading_with_every_answer_has_no_such_warning(tmp_path, monkeypatch):
    _, _, out = _cli(tmp_path, monkeypatch, _down(), "--mode", "sectioned", "--first-think", "off")
    r = json.loads((out / "rubric.json").read_text())
    assert r["extraction"]["unanswered"] == [] and "MODEL" not in str(r["tender_meta"].get("extraction_warning"))


PAGE = {"file": "t.pdf", "page": 2, "doc_role": "rfp", "text": "3.1 The bidder must have an average turnover of Rs. 4 crore in the last three years.\n3.2 The bidder must have a service depot in the State."}


def _gw():
    return SimpleNamespace(gaps=[])


def test_a_question_answered_the_second_time_is_no_gap_and_one_never_answered_is(monkeypatch):
    def reading(fail_first_only):
        seen = []

        def call(gw, cfg, purpose, *a, **k):
            if "classify" in purpose:
                return {"bid": ["C1", "C2"]}
            seen.append(purpose)
            return None if len(seen) == 1 or not fail_first_only else {"pq_criteria": []}
        monkeypatch.setattr(H, "_call", call)
        gw = _gw()
        H.harvest([PAGE], gw, make_settings())
        return [g for g in gw.gaps if g["purpose"] == "rubric_harvest_extract"]

    assert reading(True) == []
    assert [g["count"] for g in reading(False)] == [2]


def test_every_step_after_the_reading_says_what_stayed_open(monkeypatch):
    class Down:
        def __init__(self):
            self.gaps = []

        def chat(self, **k):
            raise GatewayError("http_500", "LLMThing returned HTTP 500.", 500)

    rows = [{"id": f"PQ-H{n}", "title": "x", "requirement": t, "stage": "bid", "harvested": True, "rfp_page": "p.2"}
            for n, t in enumerate(("The bidder must have an average turnover of Rs. 4 crore.", "The bidder must have a service depot in the State."), 1)]
    gw = Down()
    out, _ = H.verify_new_rows([dict(r) for r in rows], gw, make_settings())
    assert len(out) == 2 and gw.gaps == [{"purpose": "rubric_harvest_verify", "count": 2, "section": "", "why": "", "stand_in": ""}]
    gw = Down()
    ask_relations(rows, [1], gw)
    assert [(g["purpose"], g["count"]) for g in gw.gaps] == [("rubric_relate", 1)]
    gw = Down()
    enrich_missing_facts([dict(r) for r in rows], [PAGE], gw, make_settings())
    assert sum(g["count"] for g in gw.gaps) == 2 and "HTTP 500" in gw.gaps[0]["why"]


def test_gaps_of_one_step_are_one_sentence_and_a_title_does_not_alarm_the_reader():
    gw = _gw()
    for _ in range(3):
        note_gap(gw, "rubric_harvest_verify", 1, why="the model server failed (HTTP 500)")
    note_gap(gw, "rubric_harvest_name", 7)
    note_gap(gw, "rubric_relate", 0)
    note_gap(object(), "rubric_relate", 4)  # a stand-in without a list: nothing happens
    said = gap_messages(gw.gaps)
    assert len(said) == 2 and "3 item(s)" in said[0][0] and said[0][1] and not said[1][1]
    rubric, issues = {"tender_meta": {"extraction_warning": "first"}, "validation": {"warnings": [], "counts": {"warnings": 0}}}, []
    say_gaps(rubric, gw.gaps, issues)
    assert issues == [m for m, _ in said] and rubric["validation"]["counts"]["warnings"] == 2
    assert rubric["tender_meta"]["extraction_warning"] == f"first; {said[0][0]}"  # the titles only in the list of warnings
