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
    lines = [(1, "1", "Core banking licence"), (1, "2", "Training of staff"), (3, "1", "Database Server VM"), (3, "2", "Backup Server VM")]
    assert _split(lines, (1, FORM), (2, "Terms of payment"), (3, PARTS)) == (["Core banking licence", "Training of staff"], ["Database Server VM", "Backup Server VM"])


def test_a_table_that_runs_on_is_what_it_was_on_the_page_before():
    assert _split([(1, "2", "Training of staff"), (2, "3", "Helpdesk"), (3, "4", "Hosting")], (1, FORM), (2, "3\nHelpdesk\nLot\n1"), (3, "4\nHosting\nLot\n1"))[1] == []
    assert _split([(1, "2", "Backup Server VM"), (2, "3", "Jump Server")], (1, PARTS), (2, "3\nJump Server\n1"))[0] == []


def test_a_header_printed_on_every_page_says_nothing_about_the_table():
    head = "REQUEST FOR PROPOSAL, TECHNICAL AND FINANCIAL BID\n"
    pages = [(n, head + (PARTS.replace("VM", f"VM{n}") if n < 4 else "The bidder reads this.")) for n in range(1, 9)]
    assert _split([(3, "1", "Database Server VM3")], *pages)[0] == []


def test_the_title_and_heading_of_a_long_price_file_count_on_every_page():
    pages = [(n, f"PRICE SCHEDULE\nS.No.\nItem\nQty\nRate (Rs.)\n{n}\nModule number {n} licence\n1") for n in range(1, 7)]
    kept, aside = price_form.split([dict(text=f"Module number {n} licence", file="rfp.pdf", page=n, item_no=str(n)) for n in range(1, 7)], [_page(n, x) for n, x in pages])
    assert len(kept) == 6 and not aside and not any(r.get("no_price_column") for r in kept)


ROWS = "1\nCore banking licence\nNos\n2\n2\nTraining of staff\nLot\n1"
TWO = [(1, "1", "Core banking licence"), (1, "2", "Training of staff")]


@pytest.mark.parametrize("above", [
    "BILL OF QUANTITIES\nS.No.\nItem\nUnit\nQty\nTotal (in figures)", "S.No.\nItem\nUnit\nMonthly fee", "S.No.\nItem\nUnit\nQty\nTotal value (excl. GST)", "S.No.\nItem\nQty\nBasic\nGST %\nTotal", "S.No.\nItem\nDiscount offered in %",
    "Format for submission of the price bid to be given on the letterhead of the bidder\nS.No.\nItem\nUnit\nQty", "PRICE BID\n" + "\n".join(f"Note {n}: the bidder shall fill every row" for n in range(8)) + "\nS.No.\nItem\nUnit\nQty",
    "QUOTATION\nS.No.\nItem\nUnit\nQty", "वित्तीय बोली\nक्र.सं.\nमद\nमात्रा\nदर\nराशि", "Part B\nS.No.\nItem\nYear 1\nYear 2\nYear 3", "Annexure D: Financial Bid Format\nItem\nDescription\nAmount (INR)", "S.No.\nComponent\nSpecification\nQty\nUnit Rate"])
def test_c38_every_wording_of_a_price_form_keeps_its_lines(above):
    kept, aside = price_form.split([dict(text=t, file="rfp.pdf", page=p, item_no=n) for p, n, t in TWO], [_page(1, above + "\n" + ROWS)])
    assert len(kept) == 2 and not aside and not any(r.get("no_price_column") for r in kept)


def test_c38_page_breaks_lose_no_line():
    head = "PRICE BID\nS.No.\nItem\nRate (Rs.)\n"
    assert _split([(1, "7", "Annual maintenance of the core banking application")], (1, head + "7\nAnnual maintenance of the"), (2, "core banking application\nYear"))[1] == []
    assert _split([(1, "1", "Core banking licence"), (3, "9", "Helpdesk")], (1, head + "1\nCore banking licence"), (2, "notes to the table"), (3, "9\nHelpdesk\nLot"))[1] == []
    assert _split([(1, "1", "Core banking licence"), (2, "1", "Annual support")], (1, head + "1\nCore banking licence"), (2, "Part B: recurring\n1\nAnnual support\nYear"))[1] == []


def test_c38_an_empty_column_to_quote_beats_a_printed_ceiling_and_a_set_fee_is_no_line():
    ceiling = "S.No.\nItem\nCeiling rate\nQuoted rate\n5\nMan-month of a developer\nRs. 1,50,000"
    assert _split([(2, "5", "Man-month of a developer")], (1, "PRICE BID"), (2, ceiling))[1] == _split([(2, "5", "Man-month of a developer")], (1, "Terms"), (2, ceiling))[1] == []
    fees = "Type\nTime limit\nCharges per day\nTemporary board\nUp to 3 days;\n1, 2 or 3\nS: Rs. 4,000\nA: Rs. 2,000\nSmall board\nS: Rs. 500"
    assert _split([(1, "", "Temporary board")], (1, fees)) == ([], ["Temporary board"])


TABLE = "S.No.\nItem\nUnit\nRate (Rs.)\n5\nTraining of staff\nLot\n6\nHelpdesk\nMonth"


@pytest.mark.parametrize("below", ["Note: EMD of Rs. 50,000 is to be paid.", "Penalty Rs. 1,000 per day", "(example: Rs. 1,000)", "Notes\nRs. 50,000", "The tender fee is Rs. 5,000."])
def test_c38_an_amount_beside_the_table_takes_no_line(below):
    lines = [(3, "5", "Training of staff"), (3, "6", "Helpdesk")]
    assert _split(lines, (3, TABLE + "\n" + below))[1] == []
    assert _split([(1, "1", "Core banking licence"), *lines], (1, FORM), (2, "3\nHosting"), (3, TABLE + "\n" + below))[1] == []
    assert _split([(1, "1", "Core banking licence"), (2, "3", "Helpdesk")], (1, FORM), (2, "3\nHelpdesk\nRs. 5,000"))[1] == []  # runs on from a price form


def test_c38_an_estimate_beside_empty_rates_takes_no_line_and_one_set_row_not_the_others():
    page = "S.No.\nRole\nEstimated rate\nRate in figures\nRate in words\n1\nProject manager\nRs. 90,000\n2\nTester\nRs. 50,000"
    assert _split([(1, "1", "Project manager"), (1, "2", "Tester")], (1, page))[1] == []
    page = "S.No.\nItem\nRate (Rs.)\n1\nStamp paper\nRs. 500\n2\nTraining of staff\n3\nHelpdesk"
    assert _split([(1, "1", "Stamp paper"), (1, "2", "Training of staff"), (1, "3", "Helpdesk")], (1, page)) == (["Training of staff", "Helpdesk"], ["Stamp paper"])


@pytest.mark.parametrize("head,row", [("Component\nQty\nMonthly rental", "2"), ("Deliverable\nConsideration", ""), ("Component\nQty\nSubscription", "2"), ("Deliverable\nRemuneration", ""), ("Component\nQty\nHire sum", "2"), ("Component\nQty\nबोलीदाता", "2")])
def test_c38_a_money_word_or_an_unknown_empty_column_keeps_the_table(head, row):
    page = f"S.No.\n{head}\n1\nCore banking licence\n{row}\n2\nTraining of staff\n{row}"
    assert _split(TWO, (1, page))[1] == []


@pytest.mark.parametrize("head", ["Component\nRemarks (cost borne by bidder)", "Criteria\nMarks", "Milestone\n% of project cost", "Particulars\nOrder amount", "Component\nSpecification\nQty\nRemarks", "Event\nPenalty"])
def test_c38_a_table_of_another_kind_is_set_aside(head):
    assert _split([(1, "1", "Core banking licence")], (1, f"S.No.\n{head}\n1\nCore banking licence"))[0] == []


def test_c38_when_nothing_proves_either_the_line_stays_and_says_so():
    for page, title in ((ROWS, ""), ("S.No.\nItem\nUnit\nQty\n" + ROWS, ""), (PARTS.replace("Database Server VM", "Core banking licence"), "Price bid")):  # a parts list right under a price title
        kept, aside = price_form.split([dict(text="Core banking licence", file="rfp.pdf", page=2, item_no="1")], [_page(1, title), _page(2, page)])
        assert not aside and kept[0]["no_price_column"] is True, page


def test_c38_when_only_lines_of_other_tables_are_left_the_block_is_not_complete():
    rubric, _ = _add([dict(topic="price_line", page=1, text="Database Server VM", item_no="1", quantity="2")], [_page(1, PARTS)])
    status = rubric["block_status"]["price_schedule"]
    assert rubric["price_schedule"] == [] and not status["complete"] and "no price form was found" in status["warnings"][-1] and "p.1" in status["warnings"][-1]
    assert [(x["text"], x["page"]) for x in status["set_aside"]] == [("Database Server VM", 1)]
    assert rubric["block_status"]["commercial_terms"]["complete"] and any("no price form was found" in g for g in cf.gaps_of(rubric))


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


def test_c39_the_printed_report_says_the_marks_table_was_not_found(monkeypatch, tmp_path):
    import pymupdf

    from backend.app.rubric.report import write_rubric_report

    def words(method):
        got, _ = _run(tmp_path, monkeypatch, lambda a: a.update(tq_criteria=[], evaluation_method={**a["evaluation_method"], **method}))
        write_rubric_report(tmp_path / "r.pdf", got.rubric, {}, got.complete)
        with pymupdf.open(tmp_path / "r.pdf") as pdf:
            return " ".join(" ".join(p.get_text() for p in pdf).split())

    assert "The marks table was not found. Look for it in the tender." in words({"type": "QCBS"})
    assert "marks table was not found" not in words({"type": "L1", "total_technical_marks": None, "technical_weight": None, "min_technical_score": None})
