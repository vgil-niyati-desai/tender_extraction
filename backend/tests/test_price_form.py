"""A line to quote stands in a table that asks for a price; and no tender is refused because it prints no marks table."""
import json

import pytest

from backend.app.rubric import commercial_financial as cf, normalise, pipeline, price_form
from backend.app.rubric.classify import TenderFile
from rubric_helpers import Recorder, completion, make_settings, replay
from test_commercial_financial_reading import _add, _page

FORM = "FINANCIAL BID\nS.\nNo.\nLine Item\nUnit\nQty\nUnit Rate\n(Rs.)\n1\nCore banking licence\nNos\n2\n2\nTraining of staff\nLot\n1"
PARTS = "SECTION 9. BILL OF QUANTITIES (BOQ)\nS.No.\nComponent\nSpecification\nQty\nRemarks\n1\nDatabase Server VM\n16 vCPU\n2\nHA pair\n2\nBackup Server VM\n8 vCPU\n1\nVeeam"


def _split(lines, *pages):
    kept, aside = price_form.split([dict(text=t, file="rfp.pdf", page=p, item_no=n) for p, n, t in lines], [_page(n, x) for n, x in pages])
    return [r["text"] for r in kept], [r["text"] for r in aside]


def test_a_technical_parts_list_is_no_price_form():
    lines = [(1, "1", "Core banking licence"), (1, "2", "Training of staff"), (2, "1", "Database Server VM"), (2, "2", "Backup Server VM")]
    assert _split(lines, (1, FORM), (2, PARTS)) == (["Core banking licence", "Training of staff"], ["Database Server VM", "Backup Server VM"])


def test_a_table_that_runs_on_is_what_it_was_on_the_page_before():
    assert _split([(1, "2", "Training of staff"), (2, "3", "Helpdesk"), (3, "4", "Hosting")], (1, FORM), (2, "3\nHelpdesk\nLot\n1"), (3, "4\nHosting\nLot\n1"))[1] == []
    assert _split([(1, "2", "Backup Server VM"), (2, "3", "Jump Server")], (1, PARTS), (2, "3\nJump Server\n1"))[0] == []


def test_the_heading_may_stand_at_the_end_of_the_page_before():
    row = "1 Core banking licence Nos 2"
    assert _split([(2, "1", "Core banking licence")], (1, "Terms\nFINANCIAL BID FORMAT\nPart A\nSl. No. Item Unit Qty"), (2, row))[1] == []
    assert _split([(2, "1", "Core banking licence")], (1, "Terms\nSl. No. Item Unit Qty"), (2, row))[0] == []


def test_two_tables_on_one_page_are_judged_apart():
    assert _split([(1, "1", "Core banking licence"), (1, "1", "Database Server VM")], (1, FORM + "\n" + PARTS)) == (["Core banking licence"], ["Database Server VM"])


def test_a_header_printed_on_every_page_says_nothing_about_the_table():
    head = "REQUEST FOR PROPOSAL, TECHNICAL AND FINANCIAL BID\n"
    pages = [(n, head + PARTS.replace("VM", f"VM{n}")) for n in range(1, 6)]
    assert _split([(3, "1", "Database Server VM3")], *pages)[0] == []


def test_a_charge_the_buyer_has_set_is_not_quoted_and_an_empty_one_is():
    fees = "Type\nCharges per day\nPenalty per day\nTemporary board up to 3 days\nS: Rs. 4,000\nA: Rs. 2,000\nSmall board up to 7 days\nS: Rs. 500"
    assert _split([(1, "", "Temporary board up to 3 days")], (1, fees)) == ([], ["Temporary board up to 3 days"])
    assert _split([(1, "", "Temporary board up to 3 days")], (1, "Type\nCharges per day\nTemporary board up to 3 days\n"))[1] == []


@pytest.mark.parametrize("page", [
    "Annexure\nSl No\nParticulars\nProduct name & version\nAmount (INR)\n1\nCore banking licence", "Rate card\nSr. No.\nItem\nUnit\n1\nCore banking licence\nNos",
    "<table><tr><th>S.No.</th><th>Item</th><th>Unit Price Per Month</th></tr><tr><td>1</td><td>Core banking licence</td><td></td></tr></table>", "| Particulars | Total Cost |\n| Core banking licence | |"])
def test_every_kind_of_price_form_stays(page):
    assert _split([(1, "1", "Core banking licence")], (1, page))[1] == []


def test_a_line_set_aside_is_no_line_to_quote_and_is_named():
    rubric = _add([dict(topic="price_line", page=1, text="Database Server VM", item_no="1", quantity="2")], [_page(1, PARTS)])[0]
    status = rubric["block_status"]["price_schedule"]
    assert rubric["price_schedule"] == [] and status["state"] == "none" and status["complete"]
    assert [(x["text"], x["page"]) for x in status["set_aside"]] == [("Database Server VM", 1)]


def test_words_that_do_not_stand_on_the_page_are_never_a_line():
    rubric = _add([dict(topic="price_line", page=1, text="Blockchain licence per staff", item_no="1")], [_page(1, FORM)])[0]
    assert rubric["price_schedule"] == [] and rubric["block_status"]["price_schedule"]["set_aside"] == []


# ---------------------------------------------------------------- no marks table

def _run(tmp_path, monkeypatch, change):
    """The whole pipeline on a recorded answer that ``change`` alters; the pass for terms is asked for real, and answers nothing."""
    (tmp_path / "rfp.txt").write_text("\n".join(f"{n}. The bidder shall deliver module {n} within {n + 3} weeks." for n in range(1, 40)))
    cfg = make_settings(tmp_path, rubric_commercial_financial=True)
    answer = json.loads(replay("1-gemma-nothink").json()["choices"][0]["message"]["content"])
    change(answer)
    seen = []
    add = cf.add
    monkeypatch.setattr(cf, "add", lambda *a, **k: seen.append(1) or add(*a, **k))

    def reply(body, _n):
        return completion('{"rows": []}' if "contract terms and price rules" in body["messages"][0]["content"] else json.dumps(answer))

    return pipeline.run_pipeline([TenderFile(tmp_path / "rfp.txt", "rfp", 0)], cfg, lambda: Recorder(reply).gateway(cfg)), seen


def test_a_qcbs_tender_without_a_marks_table_is_read_and_says_what_is_missing(monkeypatch, tmp_path):
    def none(answer):
        answer["evaluation_method"]["type"], answer["tq_criteria"] = "QCBS", []

    got, seen = _run(tmp_path, monkeypatch, none)
    assert seen and got.rubric["block_status"]["commercial_terms"]["state"] == "none" and got.rubric["pq_criteria"]
    assert got.complete is False and "no technical scoring rows" in got.rubric["validation"]["completeness_problem"]
    assert "no technical scoring rows" in got.rubric["tender_meta"]["extraction_warning"]


def test_a_lowest_price_tender_without_a_marks_table_is_whole(monkeypatch, tmp_path):
    def none(answer):
        answer["evaluation_method"].update(type="L1", total_technical_marks=None)
        answer["tq_criteria"] = []

    got, seen = _run(tmp_path, monkeypatch, none)
    assert seen and "technical" not in str(got.rubric["validation"]["completeness_problem"])


def test_only_the_missing_marks_table_is_let_through():
    assert set(normalise.FATAL_PROBLEMS) - set(normalise.REFUSED) == {"no technical scoring"}
