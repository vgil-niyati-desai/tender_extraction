"""Two readings of the judge that disagree on the kind of work: possible with the reason, never dropped, never counted."""
from datetime import date

from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import assess, merge_readings

ATTRS = [{"n": 1, "text": "Water billing software", "core": True, "options": []}]


def _run(*kinds, attrs=ATTRS, sees=None, text="The bidder should have implemented water billing software"):
    """kinds: per project (work type of reading 1, of reading 2)."""
    bag, one, two = EvidenceBag("X"), [], []
    for n, (a, b) in enumerate(kinds, 1):
        bag.items.append({"id": f"X/E{n}", "pms_doc_id": f"d{n}", "file_name": f"{n}.pdf", "document_type": "Completion Certificate", "page": 1,
                          "client": f"{'Alpha Beta Gamma Delta'.split()[n - 1]} Town Council", "project_title": f"Project {n}", "extracted_by": "llm",
                          "quote_verified": True, "fact": "f", "quote": "water billing software implemented", "values": {"project_id": f"p{n}"}})
        for out, kind in ((one, a), (two, b)):
            out.append({"project": f"Project {n}", "evidence_ids": [f"X/E{n}"], "work_type": kind, "client_type": "govt",
                        "shows": ([1] if kind != "different" else []) if sees is None else sees[0 if out is one else 1], "missing": [], "options_shown": {}, "reason": f"reads as {kind}"})
    merged = merge_readings({"attributes": attrs, "projects": one}, {"attributes": attrs, "projects": two}, bag)
    return assess(text, merged, bag, window=None, bid_date=date(2026, 1, 1), years_n=None, proof="Completion certificate", alts=None)


def test_a_disputed_project_alone_is_possible_with_both_reasons_whichever_reading_says_same():
    for pair in (("same", "different"), ("different", "same")):
        got = _run(pair)
        assert got["verdict"] == "Partially Meets" and [a["status"] for a in got["assessments"]] == ["close"]
        assert "reads as same" in got["explanation"] and "reads as different" in got["explanation"]
        assert any("two readings disagree" in x for x in got["needs_review"])


def test_a_disputed_project_is_never_counted():
    three = "The bidder should have implemented water billing software in at least 3 projects"
    assert _run(("same", "same"), ("same", "same"), ("same", "different"), text=three)["verdict"] == "Partially Meets"
    assert _run(("same", "same"), ("same", "same"), ("same", "same"), text=three)["verdict"] == "Meets"


def test_agreement_is_unchanged():
    assert _run(("same", "same"))["verdict"] == "Meets"
    assert _run(("same", "same"), ("same", "different"))["verdict"] == "Meets"
    assert _run(("different", "different"))["verdict"] == "Unable to Verify"


def test_every_doubt_short_of_two_agreeing_readings_is_possible():
    for pair in (("close", "different"), ("different", "close")):
        got = _run(pair)
        assert got["verdict"] == "Partially Meets" and "a related work" in got["explanation"]


def test_an_asked_part_only_one_reading_sees_is_possible_and_one_neither_sees_is_not():
    two = [{"n": 1, "text": "Billing software", "core": True, "options": []}, {"n": 2, "text": "Mobile meter reading", "core": True, "options": []}]
    got = _run(("same", "same"), attrs=two, sees=([1, 2], [1]))
    assert got["verdict"] == "Partially Meets" and "only one sees: Mobile meter reading" in got["explanation"]
    assert _run(("same", "same"), attrs=two, sees=([1], [1]))["verdict"] == "Unable to Verify"


def test_a_dispute_about_a_paper_to_attach_is_no_doubt_about_the_work():
    paper = [{"n": 1, "text": "Proof of implementation: renewal PO copy or OEM credential", "core": True, "options": []}]
    assert _run(("same", "same"), attrs=paper, sees=([1], []))["verdict"] == "Unable to Verify"


def test_a_project_one_reading_leaves_out_is_possible():
    from backend.app.qualify.experience import merge_readings as merge
    bag = EvidenceBag("X")
    bag.items.append({"id": "X/E1", "pms_doc_id": "d", "file_name": "1.pdf", "document_type": "Completion Certificate", "client": "Alpha Town Council", "page": 1,
                      "project_title": "P", "extracted_by": "llm", "quote_verified": True, "fact": "f", "quote": "billing software implemented", "values": {"project_id": "p"}})
    p = {"project": "P", "evidence_ids": ["X/E1"], "work_type": "same", "client_type": "govt", "shows": [1], "options_shown": {}, "reason": "r"}
    for a, b in (([p], []), ([], [p])):
        got = assess("The bidder should have implemented billing software", merge({"attributes": ATTRS, "projects": a}, {"projects": b}, bag), bag, window=None,
                     bid_date=date(2026, 1, 1), years_n=None, proof=None, alts=None)
        assert got["verdict"] == "Partially Meets" and "only one of the two readings lists it" in got["explanation"]


def test_the_kind_of_bank_in_the_clients_own_name_is_a_fact_not_a_doubt():
    from backend.app.qualify.experience import other_kind_of_bank as other
    urban = "live in Urban Co-operative Banks"
    assert other(urban, ["The Alpha District Central Co-operative Bank Ltd"]) and other(urban, ["Beta State Co-operative Bank Ltd"])
    assert not other(urban, ["Gamma Urban Co-operative Bank Ltd"]) and not other(urban, ["Delta Sahakari Bank Ltd"])
    assert not other("live in Co-operative Banks", ["The Alpha District Central Co-operative Bank Ltd"])


def test_a_turnover_of_the_client_that_no_paper_states_leaves_the_project_possible():
    two = [{"n": 1, "text": "Billing software", "core": True, "options": []}, {"n": 2, "text": "Client turnover minimum Rs. 20 cr.", "core": True, "options": []}]
    got = _run(("same", "same"), attrs=two, sees=([1], [1]))
    assert got["verdict"] == "Partially Meets" and "not stated: Client turnover" in got["explanation"]
    assert _run(("same", "same"), attrs=two, sees=([], []))["verdict"] == "Unable to Verify"  # the work itself is not shown


def test_a_list_label_both_readings_name_but_no_quote_prints_is_possible():
    from backend.app.qualify.experience import validate_options
    entry, options, quotes = [{"option": "Processing", "quoted_as": "Soya Unit"}], ["Manufacturing", "Processing", "Chemical industry"], ["ERP for the Soya Unit"]
    assert not validate_options(entry, options, quotes, False) and validate_options(entry, options, quotes, False, loose=True)
    assert not validate_options([{"option": "Processing", "quoted_as": "not on the page"}], options, quotes, False, loose=True)
