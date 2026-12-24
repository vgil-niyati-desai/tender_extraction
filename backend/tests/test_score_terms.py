"""The scorer's part for contract terms and price lines: a wrong output must lose points."""
import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmark"))
from score_v2 import score_terms  # noqa: E402

LD = "Liquidated damages of 0.5% per week, at most 10% of the contract value"
KEY = {"commercial_terms": [{"topic": "delay_damages", "quote": LD, "page": 6, "number": 0.5, "unit": "%", "per": "week", "cap": 10}, {"topic": "ip_ownership", "quote": "All rights vest in the Department", "pages": [8, 9], "who": ["client_all"]}],
       "price_rules": [{"topic": "tax_basis", "quote": "prices are exclusive of GST", "page": 19, "who": "excluded"}],
       "price_schedule": [{"item": "Core banking software", "item_no": "1", "quantity": 26, "unit": "Branch", "page": 5}], "not_stated": ["insurance"]}
OUT = {"commercial_terms": [{"topic": "delay_damages", "text": LD, "page": 6, "number": 0.5, "unit": "%", "per": "week", "cap": 10.0}, {"topic": "ip_ownership", "text": "All rights vest in the Department", "page": 9, "who": ["client_all"]}],
       "price_rules": [{"topic": "tax_basis", "text": "prices are exclusive of GST", "page": 19, "who": ["excluded"]}],
       "price_schedule": [{"text": "Core banking software", "item_no": "1", "quantity": "26", "quantity_unit": "Branch", "page": 5}],
       "block_status": {b: {"complete": True} for b in ("commercial_terms", "price_rules", "price_schedule")}}


def _total(change=None):
    out = copy.deepcopy(OUT)
    if change:
        change(out)
    return score_terms(KEY, out)


def test_a_right_output_gets_everything():
    got = _total()
    assert got["total"] == {"asked": 4, "found": 4, "values": 4, "page": 4, "invented": 0} and not got["failures"] and not got["not_complete"]


def test_every_kind_of_fault_costs():
    assert _total(lambda o: o["commercial_terms"][0].update(number=5))["total"]["values"] == 3
    assert _total(lambda o: o["commercial_terms"][0].pop("cap"))["total"]["values"] == 3
    assert _total(lambda o: o["commercial_terms"][1].update(who=["client_custom"]))["total"]["values"] == 3
    assert _total(lambda o: o["price_schedule"][0].update(quantity="27"))["total"]["values"] == 3
    assert _total(lambda o: o["price_rules"][0].update(page=20))["total"]["page"] == 3
    assert _total(lambda o: o["price_rules"].clear())["total"]["found"] == 3
    assert _total(lambda o: o["commercial_terms"].append({"topic": "insurance", "text": "x", "page": 1}))["total"]["invented"] == 1
    assert _total(lambda o: o["block_status"]["price_rules"].update(complete=False))["not_complete"] == ["price_rules"]


def test_one_row_answers_one_entry():
    key = {"commercial_terms": [KEY["commercial_terms"][0]] * 2}
    assert score_terms(key, OUT)["total"]["found"] == 1


def test_a_key_without_these_fields_is_scored_as_before():
    assert score_terms({"pq_criteria": []}, OUT) is None
