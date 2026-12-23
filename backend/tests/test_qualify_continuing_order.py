"""A project that continues inside the look-back window (a signed O&M / maintenance / extension order of the same
project running to a later date) is not rejected because its certificate is dated before the window: when the window
is on work done or ongoing work, the continuing order's own dates place it in the window, provided the order's own
text names the project. When the window is on the award date the same award must still give date and value; a
completion window is never met by a later maintenance order."""
from __future__ import annotations

from datetime import date

from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import (_read_continuing, assess, continuation_link, continuing_orders,
                                            continuing_window)
from backend.app.qualify.policy import MEETS, UTV

BID = date(2026, 11, 23)
WINDOW = date(2023, 11, 23)
WORK_TEXT = ("The Bidder shall have executed at least one (1) web and mobile application project with a work order "
             "value above Rs. 50 Lakhs in the last three (3) years.")
AWARD_TEXT = ("The Bidder shall have at least one (1) web and mobile application project with a work order value "
              "above Rs. 50 Lakhs, the work order issued in the last three (3) years.")
DONE_TEXT = ("The Bidder shall have completed at least one (1) web and mobile application project with a work order "
             "value above Rs. 50 Lakhs in the last three (3) years.")
TITLE = "Managed Service Provider for Implementation of Integrated Welfare Board Management Portal"
LINK = ("appointed the company as Managed Service Provider for Implementation, Operation and Maintenance of the "
        "Integrated Welfare Board Management Portal")
ATTRS = [{"n": 1, "text": "Design and development of web and mobile applications", "core": True, "options": []},
         {"n": 2, "text": "Work order value above Rs. 50 Lakhs", "core": True, "options": []}]


def _bag(*, link=True, cont_dates=(("2026-07-31", "end", "till 31st July 2026"),), own_date=("2023-09-21", "Date: 21/09/2023")):
    """The original project 'p' (LoI with its value, completion certificate dated before the window) and, filed as
    another PMS record 'q', its continuing O&M order with the naming passage and its printed dates."""
    bag = EvidenceBag("PQ-X")
    loi = {"_id": "d-loi", "file_name": "loi.pdf", "document_type": "LOI"}
    cc = {"_id": "d-cc", "file_name": "cc.pdf", "document_type": "Completion Certificate"}
    om = {"_id": "d-om", "file_name": "om_contract.pdf", "document_type": "Contract"}
    loi_page = "Letter of Intent for the web portal and mobile application. Grand Total 5,47,00,013/-"
    cc_page = ("Completion certificate. web portal and mobile application developed and implemented. "
               + (own_date[1] if own_date else ""))
    om_page = f"{LINK}.\nThis Agreement shall continue {' and '.join(q for _, _, q in cont_dates)}."
    ids = {
        "value": bag.add_quote(loi, {1: loi_page}, "Grand Total 5,47,00,013/-", fact="value", supports="value",
                               extracted_by="llm", page=1, values={"project_id": "p"}),
        "work": bag.add_quote(cc, {1: cc_page}, "web portal and mobile application developed and implemented",
                              fact="work", supports="work", extracted_by="llm", page=1, values={"project_id": "p"}),
    }
    if own_date:
        bag.add_quote(cc, {1: cc_page}, own_date[1], fact="date", supports="dates", extracted_by="pattern", page=1,
                      values={"project_id": "p", "date": own_date[0], "role": "document",
                              "document_type": "Completion Certificate"})
    if link:
        assert bag.add_quote(om, {1: om_page}, LINK, fact="continuing order", supports="continuation",
                             extracted_by="pattern", page=1, values={"project_id": "q", "continues": "p", "link": True})
    for iso, role, quote in cont_dates:
        assert bag.add_quote(om, {1: om_page}, quote, fact="date", supports="dates", extracted_by="pattern", page=1,
                             values={"project_id": "q", "date": iso, "role": role, "document_type": "Contract",
                                     "continues": "p"})
    return bag, ids


def _reading(ids):
    return {"attributes": ATTRS, "summary": "s",
            "projects": [{"project": "Welfare portal", "evidence_ids": [ids["value"], ids["work"]], "work_type": "same",
                          "client_type": "govt", "shows": [1, 2], "options_shown": {}, "reason": "r"}]}


def _assess(text, bag, ids):
    return assess(text, _reading(ids), bag, window=WINDOW, bid_date=BID, years_n=None,
                  proof="work order together with a completion certificate", alts=None)


# ---- the window kind


def test_a_window_on_work_done_allows_a_continuing_order():
    assert continuing_window(WORK_TEXT)
    assert continuing_window("experience of implementing ERP in the last 5 years")


def test_award_and_completion_windows_do_not():
    assert not continuing_window(AWARD_TEXT)
    assert not continuing_window("contracts awarded during the last five years")
    assert not continuing_window(DONE_TEXT)
    assert not continuing_window("projects successfully completed during the last 7 years")
    assert not continuing_window("in the last 3 financial years, completed projects of Rs 1 crore")
    # a proof document named after the window is no completion window
    assert continuing_window("executed in the last three years, with work order and completion certificate")


# ---- verdicts


def test_a_continuing_order_inside_the_window_places_the_project():
    bag, ids = _bag()
    r = _assess(WORK_TEXT, bag, ids)
    assert r["verdict"] == MEETS
    a = r["assessments"][0]
    assert a["status"] == "match" and any(c.startswith("continuing order") for c in a["caveats"])
    assert "2026-07-31" in r["explanation"] and "om_contract.pdf" in r["explanation"]
    link_id = next(e["id"] for e in bag.items if (e.get("values") or {}).get("link"))
    assert link_id in r["evidence_ids"]  # the passage naming the project is cited with the date


def test_an_order_begun_before_the_bid_and_running_past_it_is_ongoing_work():
    bag, ids = _bag(cont_dates=(("2022-04-01", "start", "with effect from 01.04.2022"),
                                ("2027-03-31", "end", "up to 31.03.2027")))
    assert _assess(WORK_TEXT, bag, ids)["verdict"] == MEETS


def test_a_project_with_no_own_date_is_placed_by_its_continuing_order():
    bag, ids = _bag(own_date=None)
    assert _assess(WORK_TEXT, bag, ids)["verdict"] == MEETS


def test_the_award_window_keeps_the_same_award_rule():
    bag, ids = _bag()
    r = _assess(AWARD_TEXT, bag, ids)
    assert r["verdict"] == UTV
    assert not any(c.startswith("continuing order") for c in r["assessments"][0]["caveats"])


def test_a_completion_window_is_not_met_by_a_maintenance_order():
    bag, ids = _bag()
    assert _assess(DONE_TEXT, bag, ids)["verdict"] == UTV


def test_without_a_passage_naming_the_project_nothing_is_joined():
    bag, ids = _bag(link=False)
    r = _assess(WORK_TEXT, bag, ids)
    assert r["verdict"] == UTV and "before the look-back start" in r["explanation"]


def test_a_continuing_order_that_starts_after_the_bid_date_does_not_count():
    bag, ids = _bag(cont_dates=(("2027-01-01", "start", "with effect from 01.01.2027"),
                                ("2028-12-31", "end", "up to 31.12.2028")))
    assert _assess(WORK_TEXT, bag, ids)["verdict"] == UTV


def test_a_continuing_order_ended_before_the_window_does_not_count():
    bag, ids = _bag(cont_dates=(("2022-06-30", "end", "till 30.06.2022"),))
    assert _assess(WORK_TEXT, bag, ids)["verdict"] == UTV


def test_a_project_already_inside_the_window_is_unchanged():
    bag, ids = _bag(link=False, cont_dates=(), own_date=("2024-09-21", "Date: 21/09/2024"))
    r = _assess(WORK_TEXT, bag, ids)
    assert r["verdict"] == MEETS and not any(c.startswith("continuing order") for c in r["assessments"][0]["caveats"])


# ---- retrieval


def _project(pid, title, client, start, end, status="Completed", docs=()):
    return {"id": pid, "title": title, "client": client, "start_date": start, "end_date": end, "status": status,
            "documents": [{"id": f"{pid}-{i}", "document_type": t, "document_date": d, "file_name": f"{pid}-{i}.pdf"}
                          for i, (t, d) in enumerate(docs)]}


ORIG = _project("p", TITLE, "Welfare Board (WB)", "2019-03-09", "2023-09-21",
                docs=(("LOI", "2019"), ("Completion Certificate", "2023-09-21")))
OM = _project("q", "Operation & Maintenance of Integrated Welfare Board Management Portal (Agreement 2025)",
              "Welfare Board (WB)", "2024-08-01", "2026-07-31", "Ongoing", docs=(("Contract", "2025-03-03"),))


def test_continuing_orders_finds_the_same_projects_later_order():
    got = continuing_orders([ORIG, OM], [ORIG], WINDOW, BID)
    assert [(p["id"], q["id"]) for p, q, _ in got] == [("p", "q")]


def test_continuing_orders_needs_the_same_client_a_continuation_title_and_shared_words():
    other_client = {**OM, "id": "r", "client": "Another Board"}
    new_work = {**OM, "id": "s", "title": "Implementation of Integrated Welfare Board Management Portal Phase"}
    unrelated = {**OM, "id": "t", "title": "Annual Maintenance of Payroll Software"}
    old = {**OM, "id": "u", "start_date": "2021-01-01", "end_date": "2022-12-31", "status": "Completed",
           "documents": [{"id": "u-0", "document_type": "Contract", "document_date": "2021-01-01", "file_name": "u.pdf"}]}
    assert continuing_orders([ORIG, other_client, new_work, unrelated, old], [ORIG], WINDOW, BID) == []
    inside = {**ORIG, "end_date": "2024-02-01",
              "documents": [{"id": "p-1", "document_type": "Completion Certificate", "document_date": "2024-02-01",
                             "file_name": "cc.pdf"}]}
    assert continuing_orders([inside, OM], [inside], WINDOW, BID) == []
    assert continuing_orders([ORIG, OM], [ORIG], None, BID) == []


def test_continuation_link_needs_the_project_named_on_the_page():
    assert continuation_link({1: "Preamble.\n" + LINK + "\nTerms."}, TITLE, "Welfare Board (WB)")
    assert continuation_link({1: "Operation and Maintenance services for the Board's payroll system."}, TITLE,
                             "Welfare Board (WB)") is None


class _PMS:
    def __init__(self, projects):
        self.by = {p["id"]: p for p in projects}

    def get(self, command, **args):
        assert command == "project"
        return self.by[args["id"]]


class _Ctx:
    def __init__(self, projects, pages):
        self.pms, self._projects, self._pages = _PMS(projects), projects, pages

    def projects(self):
        return self._projects

    def doc(self, doc_id, pages=None, max_chars=12000):
        return {"_id": doc_id, "file_name": f"{doc_id}.pdf", "document_type": "Contract"}, self._pages[doc_id]


def test_read_continuing_keeps_the_naming_passage_and_the_printed_dates():
    page = (f"WHEREAS the Board has {LINK}.\nThis Agreement shall come into effect on 1st August 2024 and shall "
            "continue till 31st July 2026.")
    bag = EvidenceBag("PQ-X")
    got = _read_continuing(_Ctx([ORIG, OM], {"q-0": {1: page}}), [ORIG], WINDOW, BID, bag)
    assert [g["continuing_record"] for g in got] == ["q"]
    assert any((e["values"] or {}).get("link") and e["values"]["continues"] == "p" for e in bag.items)
    assert any((e["values"] or {}).get("date") == "2026-07-31" and e["values"]["continues"] == "p" for e in bag.items)


def test_read_continuing_keeps_nothing_when_the_order_does_not_name_the_project():
    bag = EvidenceBag("PQ-X")
    page = "Operation and Maintenance of the payroll software till 31st July 2026."
    assert _read_continuing(_Ctx([ORIG, OM], {"q-0": {1: page}}), [ORIG], WINDOW, BID, bag) == []
    assert bag.items == []
