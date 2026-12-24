"""The shared reader of long lists, with a stand-in for the model. Every tender text is made up."""
from __future__ import annotations

import copy
import json
import re
import threading

import pytest

from backend.app.rubric import list_reader as L
from backend.app.rubric.gateway import CallResult, GatewayError
from backend.app.settings import settings


class Model:
    """Answers each chunk with ``answer(prompt)``; a string is sent back as it is, None is a failed call."""

    def __init__(self, answer):
        self.answer, self.prompts, self.lock = answer, [], threading.Lock()

    def chat(self, *, messages, **_):
        text = messages[1]["content"]
        with self.lock:
            self.prompts.append(text)
        got = self.answer(text)
        if got is None:
            raise GatewayError("x", "failed")
        return CallResult(got if isinstance(got, str) else json.dumps({"rows": got}), "", "stop", {})


def page(n, text, file="rfp.pdf", **more):
    return {"file": file, "page": n, "text": text, "method": "digital", **more}


def numbered(prompt):
    """What an honest model gives: every numbered line, with its page."""
    out, at = [], None
    for line in prompt.split("\n"):
        if m := re.match(r"=== \[.* p\.(\d+)\] ===", line):
            at = int(m.group(1))
        elif m := re.match(r"(\d+)\s+(\S.*)", line):
            out.append({"number": m.group(1), "text": m.group(2), "page": at, "extra": "x"})
    return out


def read(pages, answer, **kw):
    return L.read_rows(pages, Model(answer), settings, purpose="test", system="s", fields=("number",), **kw)


def lines(first, last):
    return "\n".join(f"{n} Function number {n} of the list" for n in range(first, last + 1))


def test_a_long_list_comes_back_whole_in_order_and_once_although_chunks_share_a_page():
    pages = [page(n, lines(20 * n - 19, 20 * n)) for n in range(1, 9)]
    model = Model(numbered)
    got = L.read_rows(pages, model, settings, purpose="t", system="s", fields=("number",), size=1500)
    assert len(model.prompts) > 2 and sum(p.count("p.2]") for p in model.prompts) == 2  # page 2 closes one chunk and opens the next
    assert [r["number"] for r in got.rows] == [str(n) for n in range(1, 161)]
    assert got.rows[25] == {"number": "26", "text": "Function number 26 of the list", "file": "rfp.pdf", "page": 2}
    assert (got.not_read, got.dropped) == ([], 0)


def test_words_that_are_not_on_the_page_are_dropped_and_the_pages_own_words_are_kept():
    text = "1 Locker\nModule\n2 CKYC\n3 Any day report of the last 90 days for all branches of the bank"
    got = read([page(1, text)], lambda p: [{"text": "locker module", "page": 9}, {"text": "KYC", "page": 1}, {"text": "Treasury", "page": 1}, {"text": ""}, "x",
                                           {"text": "Any day report of the last 30 days for all branches of the bank", "page": 1}])
    assert [(r["text"], r["page"]) for r in got.rows] == [("Locker Module", 1), ("Any day report of the last 90 days for all branches of the bank", 1)]
    assert got.dropped == 4  # 'KYC' is a part of CKYC, Treasury is invented, one is empty, 'x' is no sentence of the page


def test_a_word_broken_over_the_line_is_read_whole():
    got = read([page(1, "Head Office Mod-\nule and Branch")], lambda p: [{"text": "Head Office Module", "page": 1}])
    assert [r["text"] for r in got.rows] == ["Head Office Module"]


def test_the_same_words_count_as_often_as_they_are_printed():
    two = page(1, "DEPOSITS\n1 Exceptional Reports\nLOANS\n1 Exceptional Reports")
    got = read([two, page(2, "1 Exceptional Reports")], lambda p: [{"text": "Exceptional Reports", "page": n} for n in (1, 1, 1, 1, 2)])
    assert [r["page"] for r in got.rows] == [1, 1, 2]


def test_a_row_over_the_page_break_is_kept_whole_not_twice():
    whole = "The system shall print a statement of all accounts of one customer at any branch"
    a, b = page(1, "1 The system shall print a statement of all accounts"), page(2, "of one customer at any branch\n2 Locker module")
    got = read([a, b], lambda p: [{"text": "The system shall print a statement of all accounts", "page": 1}, {"text": whole, "page": 1}, {"text": "Locker module", "page": 2}])
    assert [(r["text"], r["page"]) for r in got.rows] == [(whole, 1), ("Locker module", 2)]


def test_a_failed_chunk_is_asked_in_halves_and_what_stays_unread_is_named():
    pages = [page(n, f"{n} Function number {n} of the list") for n in range(1, 5)]
    got = read(pages, lambda p: None if "p.3]" in p else numbered(p))
    assert [r["page"] for r in got.rows] == [1, 2, 4] and got.not_read == [{"file": "rfp.pdf", "page": 3}]
    for bad in ("no json", '{"answer": []}', "[]"):
        assert read(pages[:1], lambda p, bad=bad: bad).not_read == [{"file": "rfp.pdf", "page": 1}]
    empty = read(pages[:1], lambda p: [])
    assert (empty.rows, empty.not_read) == ([], [])  # an answer without rows is an answer


def test_one_dense_page_that_does_not_fit_is_read_in_pieces():
    got = read([page(1, lines(1, 80))], lambda p: None if len(p) > 2000 else numbered(p))
    assert [r["number"] for r in got.rows] == [str(n) for n in range(1, 81)] and got.not_read == []
    never = read([page(1, lines(1, 80))], lambda p: None)
    assert never.rows == [] and never.not_read == [{"file": "rfp.pdf", "page": 1}]


def test_pages_that_could_not_be_read_are_named_blank_typed_pages_are_not():
    got = read([page(1, ""), page(2, "", method="ocr"), page(3, "", method="read_failed"), page(4, "1 Locker module")], numbered)
    assert got.not_read == [{"file": "rfp.pdf", "page": 2}, {"file": "rfp.pdf", "page": 3}] and len(got.rows) == 1


def test_files_are_never_mixed_in_a_chunk():
    assert [[p["file"] for p in c] for c in L.chunks([page(1, "a"), page(1, "b", "c.pdf"), page(2, "c", "c.pdf")])] == [["rfp.pdf"], ["c.pdf", "c.pdf"]]


def test_a_later_amendment_governs_and_the_first_text_stays():
    row = {"id": "ST-1", "requirement": "150 employees", "file": "rfp.pdf", "page": 4}
    now = L.amended(L.amended(row, {"requirement": "120 employees", "file": "c1.pdf", "page": 1}), {"requirement": "100 employees", "file": "c2.pdf", "page": 1})
    assert (now["requirement"], now["requirement_before"], now["source_before"], now["amended_by"]) == \
        ("100 employees", "150 employees", {"file": "rfp.pdf", "page": 4}, "c2.pdf")


def test_extra_blocks_never_change_the_rubric_and_one_failing_leaves_the_rest(caplog):
    rubric = {"pq_criteria": [{"id": "PQ-1"}], "tq_criteria": []}
    before, pages = copy.deepcopy(rubric), [page(1, "a")]
    L.add_blocks(rubric, pages, [], lambda: None, settings)
    assert rubric == before  # no reader yet: not even a status

    def breaks(pages, amendments, gw, cfg):
        pages.clear()
        raise ValueError("Asha Example")

    readers = {"staff_requirements": breaks, "functional_requirements": lambda p, a, g, c: L.Reading(rows=[{"id": "FR-1"}] * len(p), info={"scheme": "Y/N"}),
               "conflicts": lambda p, a, g, c: L.Reading(), "price_schedule": lambda p, a, g, c: L.Reading(state=L.SEPARATE_FILE)}
    L.add_blocks(rubric, pages, [], lambda: None, settings, readers)
    assert {k: v["state"] for k, v in rubric["block_status"].items()} == {"staff_requirements": "failed", "functional_requirements": "found", "conflicts": "none",
                                                                          "price_schedule": "separate_file"}
    assert {k: rubric[k] for k in before} == before and "staff_requirements" not in rubric and rubric["functional_requirements"] == [{"id": "FR-1"}]
    assert rubric["block_status"]["functional_requirements"]["scheme"] == "Y/N" and "Asha" not in caplog.text and "ValueError" in caplog.text
    with pytest.raises(ValueError):
        L.add_blocks(rubric, pages, [], lambda: None, settings, {"pq_criteria": breaks})


def test_a_word_printed_twice_on_a_page_two_chunks_share_is_not_a_second_row():
    pages = [page(1, "x" * 700), page(2, "AML\n4 AML\n5 Kiosk interface"), page(3, "y" * 700)]
    got = read(pages, numbered, size=800)
    assert [r["text"] for r in got.rows] == ["AML", "Kiosk interface"]


def test_one_sentence_with_two_topics_is_two_rows_when_asked_for():
    text = "Penalty of 1 % a week, at most 10 % of the order value"
    rows = [{"text": text, "page": 1, "number": "penalty"}, {"text": text, "page": 1, "number": "cap"}, {"text": text, "page": 1, "number": "cap"}]
    assert [r["number"] for r in read([page(1, text)], lambda p: rows, distinct=lambda r: (r.get("number"),)).rows] == ["cap", "penalty"]
    assert len(read([page(1, text)], lambda p: rows).rows) == 1
