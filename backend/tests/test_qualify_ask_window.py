"""A look-back period in a form the rules do not read: the model copies the words, code reads number and dates from them."""
import types
from datetime import date

import pytest

from backend.app.qualify.experience import ask_window

BID = date(2026, 4, 9)


def ask(text, answer, enabled=True):
    asked = []
    llm = types.SimpleNamespace(enabled=enabled, json_call=lambda *a, **k: asked.append(1) or answer)
    per = ask_window(types.SimpleNamespace(llm=llm, bid_date=BID), {"id": "A"}, text)
    return per and per["start"], len(asked)


T = "Works completed during the period of seven years ending on the last date for bids shall be considered."
A = {"limit": True, "words": "during the period of seven years ending on the last date for bids", "years": 7}


@pytest.mark.parametrize("text, answer, start", [
    (T, A, date(2019, 4, 9)),
    ("In the last 3 (three) completed FYs the bidder must have executed two orders.",
     {"limit": True, "words": "In the last 3 (three) completed FYs", "years": 3}, date(2023, 4, 1)),
    ("Works executed since 01.07.2020 will be counted.", {"limit": True, "words": "executed since 01.07.2020", "since": "01.07.2020"}, date(2020, 7, 1)),
    ("Two works done in the four years preceding 15.01.2026 are needed.",
     {"limit": True, "words": "in the four years preceding 15.01.2026", "years": 4, "counted_back_from": "15.01.2026"}, date(2022, 1, 15)),
])
def test_the_period_is_read_from_the_copied_words(text, answer, start):
    assert ask(text, answer) == (start, 1)


@pytest.mark.parametrize("answer", [None, {"limit": False}, {**A, "words": "within the last five years"}, {**A, "years": 5}, {**A, "words": ""}])
def test_must_not_invent_a_period(answer):
    assert ask(T, answer)[0] is None


def test_no_question_for_years_of_experience_or_without_a_model():
    assert ask("The bidder should have 7 years of experience in software.", A) == (None, 0)
    assert ask("The bidder should have done two works.", A) == (None, 0)
    assert ask(T, A, enabled=False) == (None, 0)
