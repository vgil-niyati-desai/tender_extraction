"""One test or more for every flag rule, on clauses of real tenders, and the profile behind them."""
import json
from datetime import date

import pytest

from backend.app.commercial import flags, profile as rp

P = rp.load(rp.FILE, date(2026, 12, 24))


def _flag(topic, p=P, **row):
    return flags.flag({"id": "CT-1", "topic": topic, "text": "x", "unread": False, **row}, p)


def _is(topic, **row):
    return _flag(topic, **row)["flag"]


def test_performance_security_and_retention():
    assert [_is("performance_security", number=n, unit="%") for n in (3, 5, 10)] == ["inside", "inside", "outside"]
    assert _is("performance_security", number=500000, unit="INR") == _is("performance_security") == "check"
    assert [_is("retention", number=n, unit="%") for n in (10, 40)] == ["inside", "outside"]


def test_payment():
    assert [_is("payment_period", number=n, unit=u) for n, u in ((30, "days"), (60, "days"), (2, "months"), (15, "%"))] == ["inside", "outside", "outside", "check"]
    assert _is("pay_when_paid") == "outside"


@pytest.mark.parametrize("row,want", [
    (dict(number=0.5, per="week", base="contract_value", cap=10, cap_base="contract_value"), "inside"),
    (dict(number=0.5, per="day", base="contract_value", cap=20, cap_base="contract_value"), "outside"),  # IIM Tiruchirappalli
    (dict(number=0.5, per="fortnight", base="contract_value", cap=10, cap_base="contract_value"), "inside"),
    (dict(number=0.01, per="month", base="contract_value", cap=5, cap_base="contract_value"), "inside"),
    (dict(number=0.5, per="week", base="contract_value"), "outside"),  # no cap
    (dict(number=0.5, per="week", cap=10, cap_base="contract_value"), "check"),  # of what?
    (dict(number=0.5, per="week", base="contract_value", cap=10), "check"),
    (dict(number=0.5, base="contract_value", cap=10, cap_base="contract_value"), "check"),  # per what?
    (dict(number=2, per="week", cap=10, cap_base="contract_value"), "outside"),
])
def test_delay_damages(row, want):
    assert _is("delay_damages", unit="%", **row) == want


def test_delay_damages_in_rupees_are_compared_by_a_person():
    assert _is("delay_damages", number=25000, unit="INR", per="week", cap=10, cap_base="contract_value") == "check"


def test_service_levels_and_warranty():
    assert [_is("sla_uptime", number=n, unit="%") for n in (99.5, 99.995)] == ["inside", "outside"]
    assert [_is("sla_penalty", cap=c) for c in (10, 25)] == ["inside", "outside"] and _is("sla_penalty") == "check"
    assert [_is("warranty", number=n, unit=u) for n, u in ((12, "months"), (1, "years"), (3, "years"), (90, "days"))] == ["inside", "inside", "outside", "inside"]


def test_liability():
    assert _is("liability", number=100, unit="%", base="contract_value", who=["capped"]) == "inside"
    assert _is("liability", number=150, unit="%", base="contract_value", who=["capped"]) == "outside"
    assert _is("liability", who=["unlimited"]) == "outside"
    assert _is("liability", number=100, unit="%", base="contract_value", who=["capped_with_exceptions"]) == "check"
    assert _is("liability", number=100, unit="%", base="yearly_payment", who=["capped"]) == _is("liability", number=100, unit="%", who=["capped"]) == _is("liability") == "check"


def test_termination_ownership_disputes():
    assert [_is("termination_convenience", number=n, unit=u) for n, u in ((15, "days"), (30, "days"), (3, "months"))] == ["outside", "inside", "inside"]
    assert _is("termination_convenience") == "check"
    assert [_is("ip_ownership", who=w) for w in (["client_all"], ["client_custom"], ["bidder"], [])] == ["outside", "inside", "inside", "check"]
    assert _is("ip_ownership", who=["client_custom", "client_all"]) == "outside"
    assert _is("source_code", who=["handover"]) == _is("source_code", who=["escrow"]) == "check"
    assert [_is("arbitration", who=w) for w in (["client"], ["mutual"], [])] == ["outside", "info", "info"]


def test_a_figure_the_words_do_not_show_is_never_inside():
    got = _flag("performance_security", number=3, unit="%", unread=True)
    assert got["flag"] == "check" and "copied words" in got["reasons"][-1]
    assert _flag("pay_when_paid", unread=True)["flag"] == "outside"


def test_no_rule_no_opinion():
    assert _flag("jurisdiction") == {"flag": "info", "reasons": [], "limit_confirmed": None}
    assert _is("indemnity") == _is("insurance") == "check"


def test_every_topic_with_a_rule_is_one_the_extraction_knows():
    from backend.app.rubric.commercial_financial import TERMS

    assert set(flags.RULES) <= set(TERMS) and set(flags.IMPORTANT) <= set(TERMS)


def test_silent_terms_say_whether_every_page_was_read():
    rows = [{"topic": t} for t in flags.IMPORTANT if t != "liability"]
    assert flags.silent(rows, {"state": "found", "complete": True}) == {"topics": ["a limit of liability"], "all_pages_read": True}
    for status in ({"state": "found", "complete": False}, {"state": "found"}, {"state": "failed", "complete": True}, {}):
        assert flags.silent(rows, status)["all_pages_read"] is False


# ---------------------------------------------------------------- the profile

def _profile(tmp_path, **limits):
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"schema": rp.SCHEMA, "version": "t", "limits": limits}))
    return rp.load(f, date(2026, 12, 24))


PBG = {"value": 5, "unit": "%", "label": "x"}


def test_the_defaults_load_and_none_counts_as_confirmed():
    assert not P.problems and len(P.limits) == 15 and not any(x.confirmed for x in P.limits.values())
    assert _flag("performance_security", number=3, unit="%")["limit_confirmed"] is False


def test_a_limit_is_confirmed_by_a_name_and_a_day(tmp_path):
    for by, on, want in (("V. Raja", "2026-12-24", True), ("V. Raja", None, False), ("", "2026-12-24", False), ("V. Raja", "2027-01-01", False)):
        p = _profile(tmp_path, performance_security_pct_max={**PBG, "confirmed_by": by, "confirmed_on": on})
        assert _flag("performance_security", p, number=3, unit="%")["limit_confirmed"] is want


@pytest.mark.parametrize("limit", [{**PBG, "value": None}, {**PBG, "value": "5"}, {**PBG, "value": -1}, {**PBG, "value": True}, {**PBG, "unit": ""}, {**PBG, "unit": "INR"}, {**PBG, "unit": "yes/no"},
                                   {**PBG, "value": float("nan")}, {**PBG, "confirmed_on": "soon"}, [], None])
def test_an_unusable_limit_leaves_the_term_to_a_person(tmp_path, limit):
    p = _profile(tmp_path, performance_security_pct_max=limit)
    assert [_flag("performance_security", p, number=n, unit="%")["flag"] for n in (1, 99)] == ["check", "check"]


def test_a_broken_profile_never_raises(tmp_path):
    f = tmp_path / "p.json"
    for body in (None, "", "[]", "{", '{"schema": "other", "limits": {}}', '{"schema": "risk-profile/1", "limits": []}'):
        if body is not None:
            f.write_text(body)
        p = rp.load(f)
        assert p.problems and not p.limits
        assert {_flag(t, p, number=1, unit="%", per="week", base="contract_value", cap=1, cap_base="contract_value")["flag"] for t in flags.RULES} <= {"check", "info"}
