"""The better text beside PMS's: used where it exists, and a figure no second reading confirms never proves a Meets."""
import json

import pytest

from backend.app.qualify import second_text as T
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.policy import MEETS, UTV, enforce_part


class _PMS:
    def get(self, command, **args):
        return {"document": {"file_name": "a.pdf"}, "pages_available": [1, 2], "pages": {"1": "Net prof1t 4,6O9", "2": "page two"}}


@pytest.fixture
def side(tmp_path, monkeypatch):
    (tmp_path / "d1.json").write_text(json.dumps({"pages": {"1": "Net profit 4,609.30 and 3,211.83", "9": "not in PMS"},
                                                  "doubtful": {"1": [{"value": "4,609.30", "other": "4,609.80"}]}}))
    (tmp_path / "bad.json").write_text("{")
    monkeypatch.setenv("PQ_TEXT_DIR", str(tmp_path))


def test_the_better_page_replaces_only_its_own_page(side):
    meta, pages = Ctx(_PMS(), None, None, {}).doc("d1")
    assert pages == {1: "Net profit 4,609.30 and 3,211.83", 2: "page two"} and meta["_doubtful"][1]


def test_without_the_folder_or_with_a_broken_file_pms_text_stays(side, monkeypatch):
    assert Ctx(_PMS(), None, None, {}).doc("bad")[1][1] == "Net prof1t 4,6O9"
    monkeypatch.delenv("PQ_TEXT_DIR")
    assert Ctx(_PMS(), None, None, {}).doc("d1")[1][1] == "Net prof1t 4,6O9"


def _row(bag, ids, says):
    return enforce_part({"part": "x", "check_type": "financial", "verdict": MEETS, "explanation": says, "evidence_ids": ids}, bag.items)


def test_an_unconfirmed_figure_does_not_prove_meets(side):
    meta, pages = Ctx(_PMS(), None, None, {}).doc("d1")
    bag = EvidenceBag("R")
    a = bag.add_quote(meta, pages, "Net profit 4,609.30", page=1, fact="profit", supports="x", extracted_by="pattern")
    b = bag.add_quote(meta, pages, "3,211.83", page=1, fact="profit", supports="x", extracted_by="pattern")
    c = bag.add_quote({"_id": "d2", "file_name": "b.pdf"}, {1: "audited accounts"}, "audited accounts", page=1, fact="f", supports="x",
                      extracted_by="pattern")
    out = _row(bag, [a, c], "profit 4,609.30 lakh")
    assert out["verdict"] == UTV and "a.pdf p.1" in out["explanation"] and "4,609.80" in out["explanation"]
    assert _row(bag, [a], "in profit")["verdict"] == UTV  # its only paper
    assert _row(bag, [a, c], "audited accounts held")["verdict"] == MEETS  # beside the point
    assert _row(bag, [b], "profit 3,211.83 lakh")["verdict"] == MEETS


def test_a_doubtful_value_is_matched_as_a_whole_number():
    assert T.doubtful_in("sum 14,609.30", [{"value": "4,609.30"}]) == []
    assert T.doubtful_in("sum 4,609.30, net", [{"value": "4,609.30"}])


def _dates_of(better, own, record="2023-09-22", kind="Client Testimonial"):
    from backend.app.qualify.experience import _dates
    from backend.app.qualify.second_text import PMS_PAGES

    class _Ctx:
        def doc(self, *a, **k):
            return {"_id": "d", "file_name": "a.pdf", "document_type": kind, "document_date": record, PMS_PAGES: {1: own}}, {1: better}
    bag = EvidenceBag("R")
    _dates(_Ctx(), {"id": "d"}, {"id": "p"}, bag)
    return {(e["values"]["date"], e["values"]["role"]) for e in bag.items if e["values"].get("date")}


def test_a_date_label_the_better_text_lost_is_read_from_pms_text():
    own = "No.CTN/Sales/2023-24/\nDate: 22-09-2023\nTo whom it may concern"
    assert ("2023-09-22", "document") in _dates_of("No.CTN/Sales/2023-24/ Date: 22-09-2023 To whom it may concern", own)


@pytest.mark.parametrize("better, own", [
    ("Reg. No. : P.N.A./B.N.K. /119/98 Date 24-12-2022 To", "Reg. No.\nDate: 24-12-2022\nTo"),  # the client's registration
    ("Bank Guaranty No. 15, dated 24.12.2022", "Bank\nDated: 24.12.2022"),
    ("Office of the Board Date: 23/05/2005", "Office\nDate: 23/05/2004"),  # not the same day in both
    ("Letter No. 16 Date: 23/05/2005", "Letter No. 16\nDate: 23/05/2005")])  # 18 years off the record: a slip of the pen
def test_other_days_are_not_taken_for_the_papers_own_date(better, own):
    assert not {d for d in _dates_of(better, own) if d[1] in ("document", "award")}
