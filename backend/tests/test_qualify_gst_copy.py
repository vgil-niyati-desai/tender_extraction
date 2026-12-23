"""The GST certificate cited is a copy that existed on the bid date."""
from datetime import date
from types import SimpleNamespace

from backend.app.qualify import checks as C

DOCS = [{"id": "old", "issue_date": "2017-07-01"}, {"id": "new", "issue_date": "2026-01-28"}, {"id": "mid", "issue_date": "2024-11-08"}]


def _cited(monkeypatch, bid, docs=DOCS):
    monkeypatch.setattr(C.P, "gst_certificate", lambda text: {"gstin": "27AAACV0000A1Z1", "gstin_quote": "q"})
    ctx = SimpleNamespace(bid_date=bid, company_docs_of=lambda *t: docs, doc=lambda i: ({"_id": i}, {1: "text"}))
    return C._gst_cert(ctx)[0]


def test_the_latest_copy_issued_by_the_bid_date(monkeypatch):
    assert _cited(monkeypatch, date(2025, 2, 3))["_id"] == "mid"
    assert _cited(monkeypatch, date(2026, 5, 1))["_id"] == "new"
    assert _cited(monkeypatch, None)["_id"] == "new"


def test_only_a_later_copy_is_cited_and_marked(monkeypatch):
    got = _cited(monkeypatch, date(2016, 1, 1))
    assert got["_id"] == "old" and got["_printed_later"] == "2017-07-01"
