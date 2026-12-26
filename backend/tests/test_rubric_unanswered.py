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
from backend.app import rubric_cli
from backend.app.rubric import extract as X, qa, second
from backend.app.rubric.unanswered import LIMIT, OLD_VALUES, TOO_LONG, gap_messages, note_gap, say_gaps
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
    assert said[0] in r["tender_meta"]["extraction_warning"] and [x["message"] for x in r["extraction"]["unanswered"]] == said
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
    said = [x["message"] for x in json.loads((out / "rubric.json").read_text())["extraction"]["unanswered"]]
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
    assert issues == [m for m, _, _ in said] and rubric["validation"]["counts"]["warnings"] == 2
    assert rubric["tender_meta"]["extraction_warning"] == f"first; {said[0][0]}"  # the titles only in the list of warnings


# the review of 24 December --------------------------------------------------------------------------------------------------------


class Says:
    """A gateway that answers by a rule: text, (text, finish reason) or an error."""

    def __init__(self, rule):
        self.gaps, self.rule, self.asked = [], rule, []

    def chat(self, **k):
        self.asked.append(k)
        said = self.rule(k)
        if isinstance(said, Exception):
            raise said
        text, finish = said if isinstance(said, tuple) else (said, "stop")
        return SimpleNamespace(content=text, reasoning="", finish_reason=finish, telemetry={}, usage={})


def _file(name, pages):
    return [(name, X.Context("u", "u", name, 1, 1, 0, 1, pages=pages))]


def test_a_text_too_long_for_the_main_model_is_a_stand_in():
    gw = Says(lambda k: GatewayError("x", "This model's maximum context length is 32768 tokens", 400) if k["model"] == RUBRIC_STRONG_MODEL else json.dumps(PQ))
    assert X.Session(gw, make_settings(), 6).first_with_fallback("pq", "u")["pq_criteria"]
    assert [(g["section"], g["why"], g["stand_in"]) for g in gw.gaps] == [("pq", TOO_LONG, RUBRIC_MODEL)]
    assert "too long for the main model" in gap_messages(gw.gaps)[0][0]


def test_no_row_found_and_no_second_answer_is_a_gap():
    gw = Says(lambda k: '{"pq_criteria": []}' if k["model"] == RUBRIC_STRONG_MODEL else "no json")
    X.Session(gw, make_settings(), 6).first_with_fallback("pq", "u")
    assert [(g["section"], g["stand_in"]) for g in gw.gaps] == [("pq", "")]
    gw = Says(lambda k: '{"pq_criteria": []}')  # both looked and found none: answered
    X.Session(gw, make_settings(), 6).first_with_fallback("pq", "u")
    assert gw.gaps == []


def _table(n):
    return [{"page": 1, "cells": [f"q{i}", f"Turnover changed to Rs. {i} crore"]} for i in range(1, n + 1)]


def _numbers(k):
    return [int(line.split(".")[0]) for line in k["messages"][1]["content"].split("ROWS:")[-1].strip().splitlines()]


def test_rows_of_a_reply_table_are_counted_one_by_one():
    left_out = {3, 7}

    def first_forgets(k):
        rows = _numbers(k)
        return json.dumps({"rows": [{"n": n, "class": "no_change"} for n in rows if n not in left_out or len(rows) < 5]})

    res = qa.classify_rows("r.pdf", _table(20), Says(first_forgets), make_settings())
    assert (res.unanswered, res.calls) == (0, 2)  # asked again, answered
    res = qa.classify_rows("r.pdf", _table(20), Says(lambda k: json.dumps({"rows": [{"n": n, "class": "no_change"} for n in _numbers(k) if n not in left_out]})), make_settings())
    assert res.unanswered == 2 and "left out" in res.why
    res = qa.classify_rows("r.pdf", _table(qa.MAX_QA_CALLS * qa.ROW_BATCH + 40), Says(lambda k: json.dumps({"rows": [{"n": n, "class": "no_change"} for n in _numbers(k)]})), make_settings())
    assert res.unanswered == 40 and res.why == LIMIT


def test_a_change_the_details_call_found_is_kept_while_the_table_is_unread():
    page = {"page": 1, "text": "<table>" + "".join(f"<tr><td>{i}</td><td>Turnover reduced to Rs. {i} crore</td></tr>" for i in range(1, 9)) + "</table>"}
    found = [{"source_file": "r.pdf", "after": "Turnover of Rs. 3 crore", "impact": "eligibility"}]
    gw = Says(lambda k: GatewayError("http_500", "HTTP 500", 500))
    changes, covered = X.run_amendment_section(X.Session(gw, make_settings(), 12), _file("r.pdf", [page]), {})
    assert covered == set() and X.merge_changes(found, changes, covered) == found
    assert {(g["purpose"], g["count"]) for g in gw.gaps} == {("rubric_extract", 1), ("rubric_qa_rows", 8)}
    # the rows fail but the whole text is read: the corrigendum is known, no alarm
    gw = Says(lambda k: "no json" if k["purpose"] == "rubric_qa_rows" else json.dumps({"corrigenda_changes": [{"after": "Turnover of Rs. 2 crore", "page": "p.1"}]}))
    _, covered = X.run_amendment_section(X.Session(gw, make_settings(), 12), _file("r.pdf", [page]), {})
    assert covered == set() and gw.gaps == []
    # 'no changes' in the whole text is weak against eight unread rows
    gw = Says(lambda k: "no json" if k["purpose"] == "rubric_qa_rows" else '{"corrigenda_changes": []}')
    changes, covered = X.run_amendment_section(X.Session(gw, make_settings(), 12), _file("r.pdf", [page]), {})
    assert X.merge_changes(found, changes, covered) == found and [(g["purpose"], g["count"]) for g in gw.gaps] == [("rubric_qa_rows", 8)]


def test_an_answer_that_says_nothing_about_the_file_is_none():
    gw = Says(lambda k: "{}")
    _, covered = X.run_amendment_section(X.Session(gw, make_settings(), 12), _file("r.pdf", [{"page": 1, "text": "x"}]), {})
    assert covered == set() and [g["section"] for g in gw.gaps] == ["amendments"] and len(gw.asked) == 2
    gw = Says(lambda k: '{"corrigenda_changes": []}')
    _, covered = X.run_amendment_section(X.Session(gw, make_settings(), 12), _file("r.pdf", [{"page": 1, "text": "x"}]), {})
    assert covered == {"r.pdf"} and gw.gaps == []


@pytest.mark.parametrize("said", [{"class": "maybe"}, {"class": "amendment", "after": ""}, {}])
def test_only_a_real_class_answers_a_row(said):
    res = qa.classify_rows("r.pdf", _table(10), Says(lambda k: json.dumps({"rows": [{"n": n, **said} for n in _numbers(k)]})), make_settings())
    assert res.unanswered == 10 and res.changes == []


def test_a_long_corrigendum_is_read_only_when_all_its_parts_are():
    pages = [{"file": "c.pdf", "page": n, "text": f"The turnover is amended to Rs. {n} crore. " * 20, "method": "digital", "doc_role": "amendment"} for n in range(1, 100)]
    parts = X.amendment_contexts([("c.pdf", pages)], make_settings(rubric_mode="sectioned"))
    assert sum(len(c.pages) for _, c in parts) == 99  # no page is cut off before anybody can say so
    gw = Says(lambda k: '{"corrigenda_changes": []}')
    _, covered = X.run_amendment_section(X.Session(gw, make_settings(), 12), parts, {})
    assert covered == set() and [(g["count"], g["why"]) for g in gw.gaps] == [(len(parts) - X.MAX_AMENDMENT_CALLS, LIMIT)]


def test_an_unread_corrigendum_leaves_the_rubric_incomplete_also_after_a_revalidation(tmp_path, monkeypatch):
    from backend.app.rubric import pipeline

    monkeypatch.setattr(pipeline, "amendment_contexts", lambda am, cfg: [(am[0][0], X.Context("CORRIGENDUM ALONE", "u", am[0][0], 1, 1, 0, 1, pages=am[0][1]))])
    whole = _down()
    script = lambda body, i: httpx.Response(500) if "CORRIGENDUM ALONE" in str(body["messages"][1]["content"]) else whole(body, i)  # noqa: E731
    code, _, out = _cli(tmp_path, monkeypatch, script, "--mode", "sectioned", "--first-think", "off")

    def check(code):
        r = json.loads((out / "rubric.json").read_text())
        assert code == 2 and r["validation"]["status"] == "incomplete" and OLD_VALUES in r["validation"]["completeness_problem"]
        assert r["tender_meta"]["extraction_warning"].count(OLD_VALUES) == 1
        assert sum(OLD_VALUES in w["message"] for w in r["validation"]["warnings"]) == 1
    check(code)
    check(rubric_cli.revalidate(out))


def test_a_second_opinion_that_is_cut_off_is_noted(monkeypatch):
    items = [SimpleNamespace(label="a", claim="c", evidence="e", key=str(n)) for n in range(3)]
    monkeypatch.setattr(second, "items_for", lambda r, s: (items, 0))
    gw = Says(lambda k: ("{", "length"))
    second.second_opinion({}, None, gw, make_settings())
    assert [(g["count"], g["why"]) for g in gw.gaps] == [(3, "the answer was cut off")]


def test_a_failed_question_is_not_blamed_on_the_limit(monkeypatch):
    monkeypatch.setattr(H, "_call", lambda gw, cfg, purpose, *a, **k: {"bid": ["C1", "C2"]} if "classify" in purpose else None)
    gw = _gw()
    H.harvest([PAGE], gw, make_settings())
    assert [g["why"] for g in gw.gaps if g["purpose"] == "rubric_harvest_extract"] == [""]
