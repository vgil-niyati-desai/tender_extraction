"""Fix round 1, points of the independent review: an office that may also be a branch, 'any of the years', the position over several years, a second sentence."""
from datetime import date

import pytest

from backend.app.qualify import checks, stand
from backend.app.qualify import pipeline as PL
from backend.app.qualify.yearly import mode_of
from backend.tests.test_qualify_pq_fixes import IDENTITY_DOCS, IDENTITY_PAGES, _ctx


@pytest.fixture(autouse=True)
def _the_last_word_agrees(monkeypatch):
    monkeypatch.setattr(stand, "STAND", "winner")
    monkeypatch.setattr(stand, "WINNER", lambda ctx, case: {"stands": True, "not_shown": [], "error": None})


@pytest.mark.parametrize("text, verdict", [
    ("The bidder should have its principal place of business in Bihar.", "Does Not Meet"),
    ("The bidder should have its principal place of business or a branch office in Bihar.", "Unable to Verify"),
    ("The bidder should have its principal place of business or a project office in Bihar, or open one after award.", "Unable to Verify")])
def test_the_gst_address_refuses_only_when_no_other_office_would_do(tmp_path, text, verdict):
    assert PL.evaluate(_ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES), {"id": "A", "title": "", "requirement": text, "category": "local_presence"})["verdict"] == verdict


@pytest.mark.parametrize("text, way", [
    ("Turnover of not less than Rs. 5 crore in any one of the last three financial years.", "some"), ("Turnover of at least Rs. 5 crore in any of the last three years.", "some"),
    ("Turnover of not less than Rs. 5 crore in any of the last three years.", "open"),
    ("Net worth must not have been below Rs 30 crore at the end of any of the last three years.", "each"), ("The bidder should not have incurred a loss in any of the last three years.", "each")])
def test_any_of_the_years(text, way):
    assert mode_of(text).way == way


class _Bag:
    def add_quote(self, *a, **k):
        return "e"


def _positions(values):
    return {fy: (fy, {"id": fy, "file_name": fy + ".pdf"}, {1: "x"}, 1, {"quote": "x", "fy": fy}, ("ca", [a]), ("cl", [b]), 1e5, "lakh", None, 0.0, "x") for fy, (a, b) in values.items()}


@pytest.mark.parametrize("ask, verdict", [
    ("an average working capital of Rs. 1 crore over the last three financial years", "Meets"), ("an average working capital of Rs. 3 crore over the last three financial years", "Does Not Meet"),
    ("working capital of not less than Rs. 1 crore in any one of the last three financial years", "Meets"), ("working capital of not less than Rs. 1 crore in any of the last three financial years", "Unable to Verify"),
    ("working capital of Rs. 1 crore in each of the last three financial years", "Does Not Meet")])
def test_working_capital_over_several_years(tmp_path, monkeypatch, ask, verdict):
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    ctx.bid_date = date(2026, 6, 1)
    monkeypatch.setattr(checks, "_positions", lambda c: _positions({"2023-24": (300, 250), "2024-25": (500, 300), "2025-26": (600, 200)}))
    parts = checks.check_liquid_assets(ctx, {"id": "A", "requirement": f"The bidder should have {ask}."}, _Bag())
    assert [p["verdict"] for p in parts] == [verdict], parts


def test_a_letter_that_is_not_needed_does_not_answer_the_next_sentence(tmp_path):
    text = "If the bidder is supported by another company, a letter of authorisation is needed. The bidder must hold a valid ISO 27001 certificate."
    assert PL.evaluate(_ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES), {"id": "A", "title": "", "requirement": text, "category": ""})["verdict"] != "Meets"
