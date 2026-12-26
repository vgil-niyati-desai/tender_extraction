"""Traps in the price rules, on passages of real development tenders."""
from backend.app.financial.checks import findings


def _r(n, topic, text="x", **more):
    return {"id": f"PR-{n}", "topic": topic, "text": text, "file": "rfp.pdf", "page": n, **more}


def _l(n, text, **more):
    return {"id": f"PL-{n}", "text": text, "file": "rfp.pdf", "page": n, **more}


def _of(rules=(), lines=(), **rubric):
    return [(f["kind"], f["topic"]) for f in findings({"price_rules": list(rules), "price_schedule": list(lines), **rubric})]


def test_tax_in_and_out():
    both = [_r(19, "tax_basis", who=["excluded"]), _r(39, "tax_basis", who=["included"])]
    got, = findings({"price_rules": both})
    assert got["kind"] == "conflict" and got["rows"] == ["PR-19", "PR-39"] and "Ask the authority" in got["text"]
    assert _of([both[0], _r(40, "tax_basis", who=["excluded"])]) == _of([both[0], _r(40, "tax_basis")]) == _of([_r(1, "tax_basis", who=["included", "excluded"])]) == []


def test_the_latest_corrigendum_governs():
    rows = [_r(1, "tax_basis", who=["included"]), _r(2, "tax_basis", who=["excluded"], amendment=1)]
    got, = findings({"price_rules": rows})
    assert got["kind"] == "pitfall" and got["governs"] == ["PR-2"] and "taxes extra" in got["text"].split("latest one says")[1]
    assert _of([*rows, _r(3, "tax_basis", who=["included"], amendment=2)]) == [("pitfall", "tax_basis")]
    assert _of([rows[1], _r(3, "tax_basis", who=["included"], amendment=1)]) == [("conflict", "tax_basis")]  # the same corrigendum says both


def test_validity():
    assert _of([_r(6, "bid_validity", number=90, unit="days"), _r(39, "bid_validity", number=1, unit="years")]) == [("conflict", "bid_validity")]
    assert _of([_r(6, "bid_validity", number=180, unit="days"), _r(7, "bid_validity", number=6, unit="months")]) == _of([_r(6, "bid_validity", number=90, unit="days"), _r(7, "bid_validity")]) == []


def test_who_wins():
    l1, qcbs = _r(21, "award_rule", who=["L1"]), _r(25, "award_rule", who=["QCBS"], number=60)
    assert _of([l1, qcbs]) == [("conflict", "award_rule")]
    assert _of([l1], evaluation_method={"type": "QCBS"}) == [("conflict", "award_rule")]
    assert _of([qcbs], evaluation_method={"type": "QCBS"}) == _of([l1], evaluation_method={"type": "EMPANELMENT"}) == _of([l1]) == []
    assert _of([qcbs, _r(26, "award_rule", who=["QCBS"], number=70)]) == [("conflict", "award_rule")]


def test_formula_that_rewards_the_dearer_bid():
    assert _of([_r(10, "price_formula", "Fn = (30 x Fb/Fmin)")]) == [("conflict", "price_formula")]
    for right in ("SF= [Fmin / Fb] * 100", "Sf = 100 x Fm/ F", "FS = Fmin X 100 / F", "TCS = 0.4*C1/C + 0.6*T/T1", "20 x (Lowest Evaluated Bid Price / Evaluated Bid Price of the Bidder)",
                  "CS = Xt * (T/Thigh)*100 + Xf * (Clow/C)*100", "lowest_quote / bidder_quote * 100"):
        assert _of([_r(1, "price_formula", right)]) == [], right


def test_counts_of_the_same_thing():
    assert _of([_r(6, "stated_count", number=26, unit="branches"), _r(12, "stated_count", number=23, unit="branches")]) == [("pitfall", "stated_count")]
    assert _of([_r(6, "stated_count", number=26, unit="branches")], [_l(1, "Core banking", quantity="27", quantity_unit="Branches+HO")]) == [("pitfall", "stated_count")]
    assert _of([_r(6, "stated_count", number=26, unit="branches")], [_l(1, "Core banking", quantity="1", quantity_unit="per branch")]) == []
    assert _of([_r(6, "stated_count", number=500, unit="users"), _r(7, "stated_count", number=20, unit="users")]) == []


def test_lines_and_totals():
    assert _of(lines=[_l(1, "Total One Time Cost", item_no="19", total_of="1+18+19")]) == [("conflict", "total")]
    assert _of(lines=[_l(1, "Total", item_no="20", total_of="1+18+19"), _l(2, "Total", item_no="3"), _l(3, "Total", item_no="D", total_of="A+B+C")]) == []
    assert _of(lines=[_l(1, "Annual hosting", quantity="24"), _l(2, "Annual hosting", quantity="36")]) == [("conflict", "quantity")]
    assert _of(lines=[_l(1, "Annual hosting", quantity="24", section="A"), _l(2, "Annual hosting", quantity="36", section="B")]) == []


def test_pitfalls_and_missing_form():
    assert _of([_r(1, t) for t in ("evaluated_part", "blank_price", "price_limit", "price_envelope", "reverse_auction")]) == [
        ("pitfall", t) for t in ("evaluated_part", "blank_price", "price_limit", "price_envelope", "reverse_auction")]
    for state in ("separate_file", "failed", "none"):
        assert _of(block_status={"price_schedule": {"state": state}}) == [("missing", "price_form")]
    assert _of(lines=[_l(1, "Core banking")], block_status={"price_schedule": {"state": "found"}}) == [] == _of()


def test_nothing_unusual_in_the_rows_raises():
    assert findings({"price_rules": [None, {}, {"id": "PR-1", "topic": "price_formula", "text": ""}], "price_schedule": None, "block_status": None, "evaluation_method": None}) == []
