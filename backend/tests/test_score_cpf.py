"""The scorer for keys of the form cpf_key/1. All cases are invented; a wrong output must lose points."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmark"))
import score_cpf as S  # noqa: E402


def _e(topic, kind, value=None, check=(), page=1, **more):
    status = "stated" if value is not None else "not_stated"
    return {"topic": topic, "kind": kind, "status": status, "value": value or {}, "check": list(check), "says": "x", "evidence": [{"file": "main", "page": page, "quote": "q"}] if value is not None else [],
            "variants": [], "conflict": False, "sure": True, **more}


def _v(percent, *pages, **value):
    return {"says": "x", "value": {"percent": percent, **value}, "evidence": [{"file": "main", "page": p, "quote": "q"} for p in pages]}


def _r(topic, page=1, **more):
    return {"topic": topic, "text": "words", "file": "River RFP.pdf", "page": page, **more}


KEY = {"format": "cpf_key/1", "tenders": {"k01": {
    "files": [{"id": "main", "path": "/x/River RFP.pdf"}],
    "commercial_terms": [
        _e("emd_amount", "bid_money", {"amount": 50000}, ["amount"]), _e("tender_fee", "bid_money", {"amount": 0, "gst": None}, ["amount"], 2),
        _e("ld_rate", "delay_damages", {"percent": [{"percent": 0.4, "what": "first 3 weeks"}, {"percent": 0.9, "what": "later"}], "per": "week"}, ["percent", "per"], 3), _e("ld_cap", "delay_damages", {"percent": 8}, ["percent"], 3),
        _e("contract_period", "support_term", {"period": [{"n": 4, "unit": "months", "what": "build"}, {"n": 2, "unit": "years", "what": "support"}]}, ["period"], 4),
        _e("payment_milestones", "payment", {"milestones": [{"milestone": "a", "percent": 30}, {"milestone": "b", "percent": 30}, {"milestone": "c", "percent": 40}, {"milestone": "balance"}]}, ["milestones"], 5),
        _e("sla_uptime", "sla", {"percent": 99.5}, ["percent"], 6, conflict=True, versions=[_v(99.5, 6), _v(99.9, 7)]),
        _e("retention", "payment"), _e("insurance", "bid_papers")],
    "price_rules": [_e("tax_basis", "tax_basis", {"gst": "exclusive"}, ["gst"], 8), _e("evaluation_method", "evaluation", {"method": "QCBS", "technical_weight": 70, "financial_weight": 30}, ["method", "technical_weight", "financial_weight"], 9),
                    _e("boq_file", "price_lines", {"where": "in_document"}, ["where"], 10)],
    "price_lines": [{"kind": "line", "line_no": "1", "description": "Meter reading app, support", "unit": "per meter per month", "quantity": 1200, "source": {"file": "main", "page": 10}, "open_cells": []},
                    {"kind": "line", "line_no": "2", "description": "Training of staff", "unit": None, "quantity": 5, "source": {"file": "main", "page": 10}, "open_cells": ["quantity"]},
                    {"kind": "total", "line_no": "3", "description": "Total of all prices", "source": {"file": "main", "page": 10}}, {"kind": "optional", "line_no": "4", "description": "Extra work on request", "source": {"file": "main", "page": 10}}]}}}
B = ("commercial_terms", "price_rules", "price_schedule")
APP = {"commercial_terms": [
    _r("emd", number=50000.0, unit="INR"), _r("tender_fee", 2), _r("delay_damages", 3, number=0.4, unit="%", per="week", cap=8.0), _r("delay_damages", 3, number=0.9, unit="%", per="week"),
    _r("contract_period", 4, number=4, unit="months"), _r("contract_period", 4, number=2, unit="years"), *[_r("payment_milestone", 5, number=n, unit="%") for n in (30, 30, 40)], _r("sla_uptime", 6, number=99.5, unit="%", id="U1"), _r("sla_uptime", 7, number=99.9, unit="%", id="U2")],
    "findings": [{"kind": "conflict", "topic": "sla_uptime", "rows": ["U1", "U2"], "side": "rate"}],
    "price_rules": [_r("tax_basis", 8, who=["excluded"]), _r("award_rule", 9, who=["QCBS"], number=70)], "evaluation_method": {"type": "QCBS", "technical_weight": 0.7, "commercial_weight": 0.3},
    "price_schedule": [{"text": "Meter reading app, support", "item_no": "1", "quantity": "1,200", "quantity_unit": "per meter per month", "file": "River RFP.pdf", "page": 10}, {"text": "Training of staff", "item_no": "2", "quantity": "7", "file": "River RFP.pdf", "page": 10},
                       {"text": "Total of all prices", "item_no": "3", "file": "River RFP.pdf", "page": 10}, {"text": "Extra work on request", "item_no": "4", "file": "River RFP.pdf", "page": 10}],
    "block_status": {b: {"state": "found", "complete": True} for b in B}}


def _score(change=None, key=None):
    app = copy.deepcopy(APP)
    if change:
        change(app)
    return S.score(key or KEY, {"k01": app})


def _drop(app, topic):
    for b in B[:2]:
        app[b] = [r for r in app[b] if r["topic"] != topic]


def test_a_right_output_gets_everything():
    got = _score()
    assert not got["misses"], got["misses"]
    t = got["total"]
    assert t["rows"] == t["all"] == t["value"] == t["page"] == 12 and t["stated"] == t["stated_all"] == 10 and not t["invented"] and not t["stray"]
    x = got["lines"]
    assert (x["lines"], x["found"], x["page"], x["all_cells"], x["invented"]) == (2, 2, 2, 2, 0) and x["quantity_asked"] == 1  # the open cell is not scored
    assert (got["lists"]["milestones_found"], got["lists"]["milestones_asked"]) == (3, 3) and got["state"] == {"k01": "complete"}


@pytest.mark.parametrize("change,topic,lost", [
    (lambda a: a["commercial_terms"][0].update(number=5000), "emd_amount", "value"), (lambda a: a["commercial_terms"][0].update(unit="%"), "emd_amount", "value"), (lambda a: a["commercial_terms"][0].update(page=2), "emd_amount", "page"),
    (lambda a: _drop(a, "emd"), "emd_amount", "answered"), (lambda a: a["commercial_terms"][1].update(number=100, unit="INR"), "tender_fee", "value"),
    (lambda a: a["commercial_terms"].pop(3), "ld_rate", "value"), (lambda a: a["commercial_terms"][2].update(per="day") or a["commercial_terms"][3].update(per="day"), "ld_rate", "value"),
    (lambda a: a["commercial_terms"][2].update(cap=10), "ld_cap", "value"), (lambda a: a["commercial_terms"][2].pop("cap"), "ld_cap", "answered"),
    (lambda a: a["commercial_terms"].pop(5), "contract_period", "value"), (lambda a: a["commercial_terms"][5].update(unit="months"), "contract_period", "value"), (lambda a: a["commercial_terms"].pop(6), "payment_milestones", "value"),
    (lambda a: a["commercial_terms"].append(_r("retention", number=5, unit="%")), "retention", "answered"), (lambda a: a["price_rules"][0].update(who=["included"]), "tax_basis", "value"),
    (lambda a: a["evaluation_method"].update(technical_weight=0.8), "evaluation_method", "value"), (lambda a: a["evaluation_method"].update(type="L1"), "evaluation_method", "value"),
    (lambda a: a["block_status"]["price_schedule"].update(state="separate_file"), "boq_file", "value")])
def test_every_kind_of_fault_costs(change, topic, lost):
    got = _score(change)
    assert got["topics"][topic][lost] == 0 and got["topics"][topic]["all"] == 0 and got["total"]["all"] < 12


@pytest.mark.parametrize("change,ok,why", [
    (lambda a: None, 1, "right"),
    (lambda a: a["commercial_terms"].pop(), 0, "one side only (1 of 2"), (lambda a: a["commercial_terms"].pop(-2), 0, "one side only (1 of 2"),
    (lambda a: a["findings"].clear(), 0, "both shown, not flagged"), (lambda a: a["findings"][0].update(kind="unclear"), 0, "both shown, not flagged"), (lambda a: a["findings"][0].update(kind="pitfall"), 0, "not flagged"),
    (lambda a: a["findings"][0].update(rows=["U1", "other"]), 0, "not flagged"), (lambda a: a["findings"][0].update(side="cap"), 0, "not flagged"),
    (lambda a: a["commercial_terms"][-1].update(page=8), 0, "1 of 2 with a page"), (lambda a: [r.update(page=6) for r in a["commercial_terms"][-2:]], 0, "1 of 2 with a page"),
    (lambda a: a["commercial_terms"][-1].update(number=98), 0, "one side only"), (lambda a: _drop(a, "sla_uptime"), 0, "nothing shown")])
def test_a_contradiction_needs_both_sides_their_pages_and_the_flag(change, ok, why):
    import cpf_commercial

    app = copy.deepcopy(APP)
    change(app)
    got = S.score(KEY, {"k01": copy.deepcopy(app)})
    row = next(r for r in cpf_commercial.score(KEY["tenders"]["k01"], app)["rows"] if r["id"] == "sla_uptime")
    assert (got["topics"]["sla_uptime"]["all"], got["conflicts"]["rows"], got["conflicts"]["right"], row["right"]) == (ok, 1, ok, bool(ok))
    assert why in row["why"] and f"contradicts itself: right {ok}/1" in S.table(got)


def _clash(versions, rows, flag=None, value=None, topic="sla_uptime", check=("percent",)):
    key = {"format": "cpf_key/1", "tenders": {"k01": {"files": KEY["tenders"]["k01"]["files"], "commercial_terms": [_e(topic, "sla", value or {}, check, 1, conflict=True, versions=versions)]}}}
    app = {"commercial_terms": rows, "block_status": {"commercial_terms": {"state": "found"}}, "findings": [{"kind": "conflict", "rows": flag if flag is not None else [r["id"] for r in rows]}]}
    return S.score(key, {"k01": app})["conflicts"]


def test_three_versions_need_all_three():
    versions, rows = [_v(99, 2), _v(99.5, 3, 30), _v(99.9, 4)], [_r("sla_uptime", p, number=n, unit="%", id=f"R{p}") for n, p in ((99, 2), (99.5, 30), (99.9, 4))]
    assert _clash(versions, rows)["right"] == 1
    assert _clash(versions, rows[:2])["right"] == _clash(versions, rows, ["R2", "R30"])["right"] == 0 and _clash(versions, rows, ["R2", "R30"])["not_flagged"] == 1


def test_the_versions_count_and_not_the_main_value_beside_them():
    versions, rows = [_v(99.5, 3), _v(99.9, 4)], [_r("sla_uptime", 3, number=99.5, unit="%", id="A"), _r("sla_uptime", 4, number=99.9, unit="%", id="B")]
    assert _clash(versions, rows, value={"percent": 97})["right"] == 1
    assert _clash(versions, [_r("sla_uptime", 1, number=97, unit="%", id="M"), rows[0]], value={"percent": 97})["right"] == 0


def test_two_versions_on_one_page_or_in_words_alone_need_a_row_each():
    same_page = [_v(99.5, 3), _v(99.9, 3)]
    assert _clash(same_page, [_r("sla_uptime", 3, number=n, unit="%", id=str(n)) for n in (99.5, 99.9)])["right"] == 1
    words = [{"says": s, "value": {"courts": "Rivertown"}, "evidence": [{"file": "main", "page": p}]} for s, p in (("Only there.", 5), ("There or elsewhere.", 6))]
    one, two = _r("jurisdiction", 5, id="J1", text="courts of Rivertown only"), _r("jurisdiction", 6, id="J2", text="courts of Rivertown or elsewhere")
    ask = lambda rows, flag=None, v=words: _clash(v, rows, flag, topic="jurisdiction", check=())["right"]  # noqa: E731
    assert (ask([one, two]), ask([one, two], []), ask([one])) == (1, 0, 0)
    assert ask([one], v=[{**w, "evidence": [{"file": "main", "page": 5}]} for w in words]) == 0  # one row cannot be two versions


def test_a_contradiction_without_versions_is_no_usable_key():
    with pytest.raises(ValueError, match="without its versions"):
        _clash([], [])


def test_a_false_contradiction_is_counted():
    got = _score(lambda a: a["commercial_terms"][0].update(id="E1") or a["findings"].append({"kind": "conflict", "rows": ["E1", "E2"], "side": "amount"}))
    assert got["topics"]["emd_amount"]["false_conflict"] == 1 and got["topics"]["emd_amount"]["all"] == 1 and got["total"]["false_conflict"] == 1


def test_a_method_stated_in_two_ways_needs_two_rows():
    key = copy.deepcopy(KEY)
    key["tenders"]["k01"]["price_rules"][1].update(conflict=True, versions=[{"says": "x", "value": {"method": m}, "evidence": [{"file": "main", "page": p}]} for m, p in (("QCBS", 9), ("L1", 11))])
    key["tenders"]["k01"]["price_rules"][1]["check"] = ["method"]
    assert _score(key=key)["topics"]["evaluation_method"]["all"] == 0
    both = lambda a: [a["price_rules"][1].update(id="A1"), a["price_rules"].append(_r("award_rule", 11, who=["L1"], id="A2")), a["findings"].append({"kind": "conflict", "rows": ["A1", "A2"]})]  # noqa: E731
    assert _score(both, key)["topics"]["evaluation_method"]["all"] == 1


def test_a_right_value_beside_a_wrong_one_is_seen():
    got = _score(lambda a: a["commercial_terms"].append(_r("emd", number=777, unit="INR")))
    assert got["topics"]["emd_amount"]["all"] == 1 and got["total"]["stray"] == 1 and got["misses"]


def test_what_overrules_or_was_overruled():
    key = copy.deepcopy(KEY)
    key["tenders"]["k01"]["commercial_terms"][0]["variants"] = [{"value": {"amount": 70000}, "evidence": [{"file": "main", "page": 3}], "governs": False}]
    assert _score(lambda a: a["commercial_terms"][0].update(number=70000), key)["topics"]["emd_amount"]["value"] == 0  # the overruled figure is no right answer


def test_unsure_rows_stand_apart_and_a_missing_output_scores_nothing():
    key = copy.deepcopy(KEY)
    key["tenders"]["k01"]["commercial_terms"][0]["sure"] = False
    got = _score(key=key)
    assert got["total"]["rows"] == 11 and got["unsure"]["all"] == 1
    gone = S.score(KEY, {"k01": None})
    assert gone["total"]["all"] == 0 and gone["total"]["rows"] == 12 and gone["lines"]["found"] == 0 and gone["state"] == {"k01": "no output"}
    assert _score(lambda a: a["block_status"]["price_rules"].update(complete=False))["state"] == {"k01": "not complete"}


def test_lines_lose_for_wrong_cells_misses_and_inventions():
    assert _score(lambda a: a["price_schedule"][0].update(quantity="120"))["lines"]["all_cells"] == 1
    assert _score(lambda a: a["price_schedule"][0].update(quantity_unit="month"))["lines"]["unit_right"] == 0
    gone = _score(lambda a: a["price_schedule"].pop(0))["lines"]
    assert (gone["found"], gone["invented"]) == (1, 0)
    assert _score(lambda a: a["price_schedule"].append({"text": "Helicopter hire", "file": "River RFP.pdf", "page": 10}))["lines"]["invented"] == 1


def test_a_file_that_is_not_there():
    key = {"format": "cpf_key/1", "tenders": {"k01": {"files": [], "commercial_terms": [_e("sla_uptime", "sla", status="separate_file")], "price_rules": [_e("boq_file", "price_lines", {"where": "separate_file"}, ["where"])]}}}
    say = lambda state, rows=(): S.score(key, {"k01": {"commercial_terms": list(rows), "block_status": {"price_schedule": {"state": state}, "commercial_terms": {"state": "none"}, "price_rules": {"state": "found"}}}})["topics"]  # noqa: E731
    assert say("separate_file")["boq_file"]["value"] == 1 and say("found")["boq_file"]["value"] == say("none")["boq_file"]["value"] == 0
    assert say("none")["sla_uptime"]["all"] == 1 and say("none", [_r("sla_uptime", number=99, unit="%")])["sla_uptime"]["invented"] == 1


def test_the_sealed_run_prints_counts_only(tmp_path, monkeypatch, capsys):
    import json

    (tmp_path / "k.json").write_text(json.dumps(KEY))
    (tmp_path / "k01").mkdir()
    (tmp_path / "k01" / "rubric.json").write_text(json.dumps({**APP, "commercial_terms": []}))
    args = ["x", "--key", str(tmp_path / "k.json"), "--runs", str(tmp_path), "--json", str(tmp_path / "out.json")]
    monkeypatch.setattr(sys, "argv", args)
    S.main()
    said = capsys.readouterr().out + (tmp_path / "out.json").read_text()
    assert "TOTAL" in said and "misses" not in said and "50000" not in said and "Meter" not in said
    monkeypatch.setattr(sys, "argv", [*args, "--show"])
    S.main()
    assert '"topic": "emd_amount"' in capsys.readouterr().out


def test_another_form_or_an_unknown_topic_is_refused():
    with pytest.raises(ValueError):
        S.score({"format": "other", "tenders": {}}, {})
    key = {"format": "cpf_key/1", "tenders": {"k01": {"files": [], "commercial_terms": [_e("weather", "x")]}}}
    with pytest.raises(ValueError):
        S.score(key, {"k01": {}})


def test_every_topic_of_the_format_is_known():
    asked = set("emd_amount emd_exemption tender_fee ps_rate ps_timing ps_validity retention payment_milestones payment_period advance_payment ld_rate ld_cap sla_uptime sla_penalties sla_cap warranty amc_support contract_period "
                "contract_extension termination_convenience termination_default ip_ownership source_code data_localisation arbitration jurisdiction insurance integrity_pact local_content liability_cap price_basis tax_basis price_validity "
                "price_escalation evaluation_method evaluation_formula evaluated_total reverse_auction boq_file".split())
    assert set(S.WHERE) == asked


def test_every_topic_looks_at_its_own_block():
    """The app's block for a topic is where the app keeps the rows the scorer maps to it (review C26)."""
    from backend.app.rubric.commercial_financial import RULES, TERMS

    for topic, names in S.WHERE.items():
        assert all(n in (RULES if topic in S.PRICE_RULES else TERMS) for n in names), topic
    assert len(set(S.WHERE) - S.PRICE_RULES) == 30


def test_c34_a_neighbouring_clause_does_not_turn_a_right_answer_wrong():
    ok = lambda topic, key, want, *texts: S.value_ok(topic, key, want, [{"text": t} for t in texts], {})  # noqa: E731
    gst, limit = "Any increase in GST is borne by the buyer.", "The contract may be extended by 2 years, but no extension beyond that is allowed."
    assert ok("price_escalation", "firm", "yes", "Prices are firm.", gst) and not ok("price_escalation", "firm", "no", "Prices are firm.", gst)
    assert not ok("price_escalation", "firm", "yes", gst) and not ok("price_escalation", "firm", "no", gst)
    assert ok("price_escalation", "firm", "no", "Prices rise by an escalation of 5% a year.") and not ok("price_escalation", "firm", "yes", "Prices are firm.", "Escalation of 5% a year is allowed.")
    assert ok("contract_extension", "allowed", "yes", limit) and not ok("contract_extension", "allowed", "no", limit)
    after = "No extension after the contract period is allowed."
    assert ok("contract_extension", "allowed", "no", after) and not ok("contract_extension", "allowed", "yes", after)
    assert ok("contract_extension", "allowed", "no", "No extension of the contract is allowed.") and not ok("contract_extension", "allowed", "yes", "No extension of the contract is allowed.")


def test_where_the_price_form_stands_is_right_on_one_of_its_pages():
    form = {"block_status": {"price_schedule": {"state": "found"}}, "price_schedule": [{"text": "Core banking", "page": 57}]}
    ok = lambda want, got=form, rows=(): S.value_ok("boq_file", "pages", want, list(rows), got)  # noqa: E731
    assert ok([57, 58]) and ok(57) and ok(["57"]) and ok([{"file": "main", "page": 57}])
    assert not ok([5]) and not ok([58]) and not ok([]) and not ok([57], {})
    assert ok([12], {}, [{"text": "The price form is a separate file", "page": 12}])
