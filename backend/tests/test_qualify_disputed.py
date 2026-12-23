"""Two readings of the judge that disagree on the kind of work: possible with the reason, never dropped, never counted."""
from datetime import date

from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import assess, merge_readings

ATTRS = [{"n": 1, "text": "Water billing software", "core": True, "options": []}]


def _run(*kinds, text="The bidder should have implemented water billing software"):
    """kinds: per project (work type of reading 1, of reading 2)."""
    bag, one, two = EvidenceBag("X"), [], []
    for n, (a, b) in enumerate(kinds, 1):
        bag.items.append({"id": f"X/E{n}", "pms_doc_id": f"d{n}", "file_name": f"{n}.pdf", "document_type": "Completion Certificate", "page": 1,
                          "client": f"{'Alpha Beta Gamma Delta'.split()[n - 1]} Town Council", "project_title": f"Project {n}", "extracted_by": "llm",
                          "quote_verified": True, "fact": "f", "quote": "water billing software implemented", "values": {"project_id": f"p{n}"}})
        for out, kind in ((one, a), (two, b)):
            out.append({"project": f"Project {n}", "evidence_ids": [f"X/E{n}"], "work_type": kind, "client_type": "govt",
                        "shows": [1] if kind != "different" else [], "missing": [], "options_shown": {}, "reason": f"reads as {kind}"})
    merged = merge_readings({"attributes": ATTRS, "projects": one}, {"attributes": ATTRS, "projects": two}, bag)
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
    assert _run(("close", "different"))["verdict"] == "Unable to Verify"
