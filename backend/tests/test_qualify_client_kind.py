"""A requirement that names specific kinds of client (educational institutions, universities, banks, municipal
bodies, hospitals) is met only by projects for clients of those kinds: a client of another kind does not count, not
even as close, and the explanation says how many of the asked kind were shown. A small bare number after a value
word ('fees ... in at least 3') is a count, not a minimum rupee value."""
from __future__ import annotations

from datetime import date

from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import (VALUE_ATTR, asked_client_kinds, assess, client_kind_miss,
                                            value_threshold)
from backend.app.qualify.policy import MEETS, PARTIAL, UTV

BID = date(2026, 7, 16)
TEXT = ("The bidder must have implemented similar ERP solutions (fees/finance/academic management) in at least 3 "
        "Central Government educational institutions, Government Universities, or Deemed Universities in India.")
OPTIONS = ["Central Government educational institutions", "Government Universities", "Deemed Universities"]
ALTS = {"phrase": "x", "options": OPTIONS, "source": "llm"}
ATTRS = [{"n": 1, "text": "ERP solutions (fees/finance/academic management)", "core": True, "options": []},
         {"n": 2, "text": " | ".join(OPTIONS), "core": True, "options": OPTIONS}]


def _bag(*docs):
    """docs: (pid, client name, quote). One llm quote per project, on a completion certificate."""
    bag, ids = EvidenceBag("PQ-X"), {}
    for pid, client, quote in docs:
        meta = {"_id": f"d-{pid}", "file_name": f"{pid}.pdf", "document_type": "Completion Certificate",
                "client": client}
        ids[pid] = bag.add_quote(meta, {1: quote + "\nother text"}, quote, page=1, extracted_by="llm", fact=quote,
                                 supports="work", values={"project_id": pid})
        assert ids[pid]
    return bag, ids


def _reading(projects, attrs=ATTRS):
    """projects: (name, evidence id, work_type, client_type, shows, options_shown)."""
    return {"attributes": attrs, "summary": "s",
            "projects": [{"project": n, "evidence_ids": [e], "work_type": wt, "client_type": ct, "shows": sh,
                          "options_shown": os_, "reason": "r"} for n, e, wt, ct, sh, os_ in projects]}


def _assess(text, reading, bag, alts=ALTS):
    return assess(text, reading, bag, window=None, bid_date=BID, years_n=None, proof="Completion Certificates",
                  alts=alts)


# ---- the value threshold and value attributes


def test_a_small_bare_number_after_a_value_word_is_a_count_not_a_rupee_minimum():
    assert value_threshold(TEXT) is None
    assert value_threshold("project fees for finance modules in at least 5 colleges") is None


def test_real_minimum_values_are_unchanged():
    assert value_threshold("each of value not less than Rs.250 Lakhs") == 25_000_000
    assert value_threshold("project fee at least INR 2 Crores") == 20_000_000
    assert value_threshold("contract value not less than 50,00,000") == 5_000_000
    assert value_threshold("of value Rs. 2 crore or more") == 20_000_000


def test_rs_inside_a_word_is_no_rupee_sign():
    assert not VALUE_ATTR.search("Central Government educational institutions | Government Universities")
    assert not VALUE_ATTR.search("Deemed Universities; Resources")
    for t in ("Project value at least INR 3.20 Crores", "Rs. 50 lakh", "₹ 2 crore", "contract worth", "fees"):
        assert VALUE_ATTR.search(t), t


# ---- which client kinds are asked


def test_client_kind_alternatives_are_all_specific_kinds():
    kinds, n = asked_client_kinds(OPTIONS, True, ATTRS, TEXT, alt_n=2)
    assert kinds == ["educational institution"] and n == 2


def test_a_broad_kind_among_the_options_asks_no_specific_kind():
    opts = ["Government departments", "PSUs", "Universities"]
    assert asked_client_kinds(opts, True, ATTRS, "for Government departments, PSUs, or Universities", 2) == ([], None)
    opts = ["universities", "other organisations"]
    assert asked_client_kinds(opts, True, ATTRS, "universities or other organisations", 2) == ([], None)


def test_a_single_kind_attribute_is_found_only_when_it_names_the_client():
    text = "CBS implemented for at least 3 Urban Co-operative Banks"
    labelled = [{"n": 1, "text": "Type of client: Urban Co-operative Banks", "core": True, "options": []}]
    bare = [{"n": 1, "text": "at least 3 Urban Co-operative Banks", "core": True, "options": []}]
    assert asked_client_kinds([], False, labelled, text) == (["bank / financial institution"], 1)
    assert asked_client_kinds([], False, bare, text) == (["bank / financial institution"], 1)
    # not a client: integration with banks, a payment module, or a kind the requirement does not name
    work = [{"n": 1, "text": "ERP with payment gateway integration with banks", "core": True, "options": []}]
    assert asked_client_kinds([], False, work, "ERP with payment gateway integration with banks") == ([], None)
    assert asked_client_kinds([], False, bare, "CBS implemented for at least 3 clients") == ([], None)
    noncore = [{**bare[0], "core": False}]
    assert asked_client_kinds([], False, noncore, text) == ([], None)


def test_client_kind_miss_needs_a_client_name_of_another_kind():
    kinds = ["educational institution"]
    assert client_kind_miss(kinds, ["State Agricultural Marketing Board"], "govt")
    assert client_kind_miss(kinds, ["Alpha University"], "govt") is None
    assert client_kind_miss(kinds, ["Government Medical College, Beta"], "govt") is None
    assert client_kind_miss(kinds, ["IIITX"], "educational") is None  # the judge's type of the asked kind
    assert client_kind_miss(kinds, [""], "govt") is None              # no client name: cannot tell
    assert client_kind_miss(kinds, ["Gamma Board"], "unknown", option_quoted=True) is None
    assert client_kind_miss(["bank / financial institution"], ["Delta Sahakari Bank Ltd"], "cooperative") is None
    assert client_kind_miss(["municipal body"], ["Greater Epsilon Municipal Corporation"], "govt") is None
    assert client_kind_miss(["municipal body"], ["State Electricity Board"], "govt")


# ---- verdicts


def test_a_board_client_does_not_count_for_educational_institutions_even_when_the_work_is_close():
    bag, ids = _bag(("b", "State Agricultural Marketing Board", "design, development and implementation of web based "
                                                               "ERP software for the Board"))
    r = _assess(TEXT, _reading([("Board ERP", ids["b"], "close", "govt", [1], {})]), bag)
    assert r["verdict"] == UTV
    a = r["assessments"][0]
    assert a["status"] == "related" and 2 not in a["shows"]
    assert any("another kind of client" in c for c in a["caveats"])
    assert "0 of 3 Central Government educational institutions | Government Universities | Deemed Universities shown" \
        in r["explanation"]


def test_a_client_option_the_judge_claims_for_a_board_is_dropped():
    bag, ids = _bag(("b", "State Agricultural Marketing Board", "ERP software implemented; reports shared with the "
                                                               "Government Universities of the State"))
    claimed = {"2": [{"option": "Government Universities", "quoted_as": "Government Universities"}]}
    r = _assess(TEXT, _reading([("Board ERP", ids["b"], "same", "govt", [1, 2], claimed)]), bag)
    assert r["verdict"] == UTV and r["assessments"][0]["alternatives_shown"] == []


def test_a_university_client_with_a_quoted_option_still_counts():
    bag, ids = _bag(("u1", "Alpha University", "ERP for fees, finance and academic management implemented at Alpha "
                                               "University, a Government University"),
                    ("u2", "Beta University", "ERP for fees, finance and academic management implemented at Beta "
                                              "University, a Government University"),
                    ("u3", "Gamma Deemed University", "ERP for fees and academic management implemented at Gamma, a "
                                                      "Deemed University"))
    opt = {"2": [{"option": "Government Universities", "quoted_as": "Government University"}]}
    opt3 = {"2": [{"option": "Deemed Universities", "quoted_as": "Deemed University"}]}
    r = _assess(TEXT, _reading([("U1", ids["u1"], "same", "educational", [1, 2], opt),
                                ("U2", ids["u2"], "same", "govt", [1, 2], opt),
                                ("U3", ids["u3"], "same", "educational", [1, 2], opt3)]), bag)
    assert r["verdict"] == MEETS
    assert all(a["status"] == "match" for a in r["assessments"])


def test_broad_client_options_are_unchanged():
    text = "ERP implemented for Government departments, PSUs, or Universities"
    opts = ["Government departments", "PSUs", "Universities"]
    attrs = [{"n": 1, "text": "ERP implementation", "core": True, "options": []},
             {"n": 2, "text": " | ".join(opts), "core": True, "options": opts}]
    bag, ids = _bag(("b", "State Agricultural Marketing Board", "ERP implemented for the Government department of "
                                                               "agricultural marketing"))
    opt = {"2": [{"option": "Government departments", "quoted_as": "Government department"}]}
    r = _assess(text, _reading([("Board ERP", ids["b"], "same", "govt", [1, 2], opt)], attrs), bag,
                alts={"phrase": "x", "options": opts, "source": "rule"})
    assert r["verdict"] == MEETS


def test_a_single_kind_attribute_lowers_a_project_for_another_kind_of_client():
    text = "Core banking software implemented for at least 1 Urban Co-operative Bank"
    attrs = [{"n": 1, "text": "Core banking software implementation", "core": True, "options": []},
             {"n": 2, "text": "Type of client: Urban Co-operative Bank", "core": True, "options": []}]
    bag, ids = _bag(("e", "State Electricity Board", "core banking style accounting software implemented"),
                    ("k", "Kappa Urban Co-operative Bank Ltd", "core banking software implemented in all branches"))
    r = _assess(text, _reading([("Board", ids["e"], "same", "govt", [1, 2], {})], attrs), bag, alts=None)
    assert r["verdict"] == UTV and "another kind of client" in r["explanation"]
    ok = _assess(text, _reading([("Bank", ids["k"], "same", "cooperative", [1, 2], {})], attrs), bag, alts=None)
    assert ok["verdict"] == MEETS


def test_without_client_names_the_judges_reading_stands():
    text = "CBS implemented for at least 1 Urban Co-operative Bank"
    attrs = [{"n": 1, "text": "CBS implementation", "core": True, "options": []},
             {"n": 2, "text": "Client is an Urban Co-operative Bank", "core": True, "options": []}]
    bag, ids = _bag(("x", "", "CBS implemented for the Urban Co-op Bank"))
    r = _assess(text, _reading([("X", ids["x"], "same", "govt", [1, 2], {})], attrs), bag, alts=None)
    assert r["verdict"] == MEETS


def test_close_work_for_the_asked_kind_stays_partially_meets():
    bag, ids = _bag(("u", "Alpha University", "student portal implemented at Alpha University, a Government "
                                              "University"))
    opt = {"2": [{"option": "Government Universities", "quoted_as": "Government University"}]}
    r = _assess(TEXT.replace("at least 3", "at least 1"),
                _reading([("Portal", ids["u"], "close", "educational", [1, 2], opt)]), bag)
    assert r["verdict"] == PARTIAL
