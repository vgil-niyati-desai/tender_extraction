"""One test or more for every finding of the independent review of 7f0da42 (C1 to C15), with invented cases of the reviewer and real clauses."""
import pytest

from backend.app.commercial import flags, profile
from backend.app.financial.checks import _reversed, findings
from backend.app.rubric import commercial_financial as cf, term_words as w
from test_commercial_financial_reading import Gateway, _add, _page, _status, make_settings

P = profile.load()


def _one(text, page=None, **row):
    rubric, _ = _add([{**row, "page": 1, "text": text}], [_page(1, page or text)])
    return next(x[0] for b in cf.BLOCKS if (x := rubric[b]))


def _flag(text, page=None, **row):
    return flags.flag(_one(text, page, **row), P)["flag"]


# ---------------------------------------------------------------- C1: one sentence, two rules

def test_c1_two_rules_in_one_sentence_are_two_rows():
    s = "Payment is made within 30 days of invoice and the contract may be ended by the Bank with 7 days notice."
    rubric, _ = _add([dict(topic="payment_period", page=1, text=s, number=30, unit="days"), dict(topic="termination_convenience", page=1, text=s, number=7, unit="days")], [_page(1, s)])
    assert [(r["topic"], r["number"]) for r in rubric["commercial_terms"]] == [("payment_period", 30), ("termination_convenience", 7)]
    s = "The scope covers 26 branches and 3 ATMs."
    rubric, _ = _add([dict(topic="stated_count", page=1, text=s, number=26, unit="branches"), dict(topic="stated_count", page=1, text=s, number=3, unit="ATMs")], [_page(1, s)])
    assert [r["number"] for r in rubric["price_rules"]] == [26, 3]
    s = "40% on UAT and 60% on Go-Live."
    rubric, _ = _add([dict(topic="payment_milestone", page=1, text=s, number=n, unit="%") for n in (40, 60)], [_page(1, s)])
    assert [r["number"] for r in rubric["commercial_terms"]] == [40, 60]


def test_c1_a_clause_inside_a_longer_one_of_another_topic_stays():
    long = "Performance security of 10% of the contract value. The security is held for 36 months warranty."
    rubric, _ = _add([dict(topic="performance_security", page=1, text="Performance security of 10% of the contract value.", number=10, unit="%"), dict(topic="warranty", page=1, text=long, number=36, unit="months")], [_page(1, long)])
    assert [r["topic"] for r in rubric["commercial_terms"]] == ["performance_security", "warranty"]


def test_c1_a_page_read_twice_still_gives_one_row():
    s = "Performance security of 10% of the contract value."
    rows = [dict(topic="performance_security", page=1, text=s, number=10, unit="%"), dict(topic="performance_security", page=1, text=s, number="10%", unit="%"), dict(topic="performance_security", page=1, text=s)]
    rubric, _ = _add(rows, [_page(1, s)])
    assert [r.get("number") for r in rubric["commercial_terms"]] == [10]


# ---------------------------------------------------------------- C2, C3: who may change the tender

RFP, OTHER = "Prices are inclusive of all taxes.", "Prices are exclusive of GST."
TWO = [dict(topic="tax_basis", page=1, text=RFP, who=["included"]), dict(topic="tax_basis", page=1, text=OTHER, who=["excluded"], file="x.pdf")]


def _tax(*files, rows=TWO):
    rubric, _ = _add(rows, [_page(1, RFP)], [(name, [_page(1, text, name, doc_role=role)]) for name, text, role in files])
    return [f for f in findings(rubric) if f["topic"] == "tax_basis"]


@pytest.mark.parametrize("role", ["notice", "prebid_replies", "annexure_price_form", "", "base_rfp"])
def test_c2_only_a_corrigendum_governs(role):
    got, = _tax(("x.pdf", OTHER, role))
    assert got["kind"] == "conflict" and "governs" not in got and "corrigendum" not in got["text"]


@pytest.mark.parametrize("role", ["amendment", "extension"])
def test_c2_a_corrigendum_does(role):
    got, = _tax(("x.pdf", OTHER, role))
    assert got["kind"] == "pitfall" and got["governs"] == ["PR-2"]


def test_c2_c3_a_reply_against_a_corrigendum_stays_open_an_old_notice_does_not():
    third = dict(topic="tax_basis", page=1, text=RFP, who=["included"], file="y.pdf")
    kind = lambda role: _tax(("x.pdf", OTHER, "amendment"), ("y.pdf", RFP, role), rows=[*TWO, third])[0]["kind"]  # noqa: E731
    assert (kind("notice"), kind("prebid_replies"), kind("")) == ("pitfall", "conflict", "conflict")


def test_c3_queries_are_named_in_the_prompt_and_to_the_person():
    assert "never a bidder's question" in cf.SYSTEM
    assert "authority's answer" in _tax(("x.pdf", OTHER, "prebid_replies"))[0]["text"]


# ---------------------------------------------------------------- C4: the unit beside the number

LD = dict(topic="delay_damages", number=0.5, unit="%", base="contract_value", cap_base="contract_value")


@pytest.mark.parametrize("text,row", [
    ("LD of 0.5% of contract value per week, for a maximum of 10 weeks.", {**LD, "per": "week", "cap": 10}),
    ("LD of 0.5% of contract value per day, maximum 10% of contract value.", {**LD, "per": "week", "cap": 10}),
    ("LD of 0.5% of contract value per week, maximum 20% of contract value.", {**LD, "per": "week", "cap": 0.5}),
    ("LD up to a maximum of 0.5% of the contract value per week.", {**LD, "per": "week"}),
    ("Penalty 1% per incident, subject to a maximum of Rs. 5 lakh per month.", dict(topic="sla_penalty", number=1, unit="%", cap=5)),
    ("Performance security of Rs. 5 lakh by bank guarantee.", dict(topic="performance_security", number=5, unit="%")),
    ("Performance security valid for 5 years.", dict(topic="performance_security", number=5, unit="%")),
    ("Invoices are paid within 12 weeks.", dict(topic="payment_period", number=12, unit="days")),
    ("Notice under clause 60 is given in 7 days.", dict(topic="termination_convenience", number=60, unit="days")),
])
def test_c4_a_wrong_unit_never_reads_inside(text, row):
    got = _one(text, **row)
    assert got["unread"] and flags.flag(got, P)["flag"] != "inside"


@pytest.mark.parametrize("text,row,want", [  # clauses of real tenders
    ("The penalty will be 0.5% per day on the Work Order value beyond the agreed date of completion of work, with a maximum limit of 20%.", {**LD, "per": "day", "cap": 20}, "outside"),
    ("Penalty will be charged @0.5% of the order value of the contract for the per week delay as per project schedule subject to maximum 10% of the Procurement and Implementation cost.",
     {**LD, "per": "week", "cap": 10, "cap_base": "implementation_cost"}, "inside"),
    ("penalty of sum at the rate of 0.5% (point five percent) of the price of total cost of the project every fortnight or part thereof, subject to maximum 10% (ten percent) of the total cost of the project",
     {**LD, "per": "fortnight", "cap": 10}, "inside"),
    ("Liquidated Damages will be charged @ 0.5% of the Contract Price per week or part thereof, subject to maximum of 5% of Contract Price.", {**LD, "per": "week", "cap": 5}, "inside"),
    ("liquidated damages at the rate of one half of one per cent (0.5%) of the one-time implementation cost at Item 1 of Table A for each completed week of delay or part thereof, not in aggregate exceed ten (10) per cent of the one-time implementation cost.",
     {**LD, "per": "week", "base": "implementation_cost", "cap": 10, "cap_base": "implementation_cost"}, "inside"),
    ("MMC will charge a penalty of 0.01% of the yearly contract value per month for the respective work.", {**LD, "number": 0.01, "per": "month"}, "outside"),  # no cap
    ("Performance Bank Guarantee (PBG) amount shall be equal to five per cent (5%) of the Contract Price", dict(topic="performance_security", number=5, unit="%"), "inside"),
    ("Performance Security 5% (Five Percent) of Contract Value", dict(topic="performance_security", number=5, unit="%"), "inside"),
    ("Undisputed invoices shall be paid within thirty (30) days of receipt of a correct invoice", dict(topic="payment_period", number=30, unit="days"), "inside"),
    ("The Authority may at any time, by thirty (30) days' written notice, terminate the contract in whole or in part for its convenience.", dict(topic="termination_convenience", number=30, unit="days"), "inside"),
    ("DHAMUL may, by written notice of 60 (sixty) days sent to the System Integrator, terminate the Agreement, in whole or in part at any time for its convenience.", dict(topic="termination_convenience", number=60, unit="days"), "inside"),
    ("Bidder will have to guarantee a minimum uptime of 99.9%, calculated on a monthly basis.", dict(topic="sla_uptime", number=99.9, unit="%", per="month"), "outside"),
    ("All software components in scope will carry One (1) year warranty", dict(topic="warranty", number=1, unit="years"), "inside"),
    ("shall in no circumstances exceed a sum equal to 110% of the contract value.", dict(topic="liability", number=110, unit="%", base="contract_value", who=["capped"]), "outside"),
])
def test_c4_real_clauses_keep_their_values(text, row, want):
    got = _one(text, **row)
    assert not got["unread"], got
    assert flags.flag(got, P)["flag"] == want


def test_c4_rupees_in_lakh_become_rupees_and_a_column_heading_carries_the_sign():
    assert [_one("EMD of Rs. 5 lakh by DD.", topic="emd", number=n, unit="INR")["number"] for n in (5, 500000)] == [500000, 500000]
    assert _one("EMD Rs. 5,00,000/- by DD.", topic="emd", number="5,00,000", unit="INR")["number"] == 500000
    page = "Stage Payment (%age)\nProject Initiation kick-off 10\nGo-live 35\nWarranty Rs. 10 only"
    row = dict(topic="payment_milestone", number=10, unit="%")
    assert _one("Project Initiation kick-off 10", page, **row)["number"] == 10
    assert _one("Warranty Rs. 10 only", page, **row)["unread"] and _one("Project Initiation kick-off 10", **row)["unread"]


# ---------------------------------------------------------------- C5: whom the words name

@pytest.mark.parametrize("text,who,kept", [
    ("Micro and Small Enterprises are exempted from EMD.", ["MSME"], None),
    ("The payment of EMD is exempted for MSME Bidders.", ["MSE"], None),
    ("The payment of EMD is exempted for MSME Bidders.", ["MSME"], ["MSME"]),
    ("Micro and Small Enterprises (MSEs) firms as defined in the MSE Procurement Policy issued by the Department of Micro, Small and Medium Enterprises (MSME) or Start-ups as recognized by DIPP are exempted from EMD.", ["MSE", "startup"], ["MSE", "startup"]),
    ("No EMD is required from MSE/Small Scale Industry registered with NSIC under its single point registration scheme.", ["NSIC"], ["NSIC"]),
    ("No EMD is required from MSE/Small Scale Industry registered with NSIC under its single point registration scheme.", ["MSE", "NSIC"], None),
    ("The firms registered with National Small Industries Corporation (NSIC)/ Micro, Small and Medium Enterprises (MSME) are exempted from furnishing EMD.", ["NSIC", "MSME"], ["NSIC", "MSME"]),
    ("Registered MSME Units / Registered NSIC bidders will be exempted from payment of EMD & Tender Fees.", ["MSME", "NSIC"], ["MSME", "NSIC"]),
    ("MSME exemptions, if any, as per Government of Telangana orders in force.", ["MSME", "orders"], ["MSME", "orders"]),
    ("EMD Exemption Allowed No", ["none"], ["none"]), ("Such firms are exempted from EMD.", ["MSE"], None),
])
def test_c5_the_groups_come_from_the_words(text, who, kept):
    got = _one(text, topic="emd_exemption", who=who)
    assert got.get("who") == kept and got["unread"] is (kept is None)


@pytest.mark.parametrize("text,side", [
    ("Quoted prices shall be exclusive of GST.", "excluded"), ("Amount including GST and all other taxes", "included"), ("The Price Bid shall be exclusive of all taxes as applicable.", "excluded"),
    ("The Rates quoted by the Bidder should be inclusive of all charges except GST", "excluded"), ("inclusive of all taxes other than GST (which shall be paid in accordance with Clause 12.10)", "excluded"),
    ("The price quoted should be inclusive of all taxes duties etc.", "included"), ("This amount is exclusive of GST and inclusive of all other domestic taxes, duties and levies.", "excluded"),
    ("Goods and Services Tax (GST) will be paid extra by the Bank", "excluded"), ("Total Amount without Taxes", "excluded"), ("The bid price will be inclusive of all taxes and levies", "included"),
    ("GST as per rules.", None)])
def test_c5_taxes_in_or_out_come_from_the_words(text, side):
    assert w.tax_side(text) == side
    for said in ("included", "excluded"):
        assert _one(text, topic="tax_basis", who=[said])["unread"] is (said != side)


def test_c5_other_choices():
    assert _flag("All rights in the software vest in the Department.", topic="ip_ownership", who=["client_custom"]) == "check"
    assert _one("Limited to the contract value; this shall not apply to data breaches.", topic="liability", who=["capped"])["who"] == ["capped_with_exceptions"]


# ---------------------------------------------------------------- C6: another file states it too

def _security(role):
    rows = [dict(topic="performance_security", page=1, text="Performance security is 5% of contract value.", number=5, unit="%"), dict(topic="performance_security", page=1, text="Performance security is revised to 10% of contract value.", number=10, unit="%", file="c.pdf")]
    rubric, _ = _add(rows, [_page(1, rows[0]["text"])], [("c.pdf", [_page(1, rows[1]["text"], "c.pdf", doc_role=role)])])
    return rubric["commercial_terms"]


def test_c6_the_older_term_points_to_the_later_one():
    rows = _security("amendment")
    assert flags.elsewhere(rows) == {"CT-1": {"replaced": True, "rows": ["CT-2"]}} and rows[1]["file_role"] == "amendment"
    assert flags.elsewhere(_security("notice")) == {"CT-1": {"replaced": False, "rows": ["CT-2"]}}
    assert flags.elsewhere([{**r, "file": "rfp.pdf", "file_role": None} for r in rows]) == {}


# ---------------------------------------------------------------- C7: the quantity of the item's own row

def _line(page, text="Core banking licence", **row):
    return _one(text, "Price bid\n" + page, topic="price_line", **row)


def test_c7_a_figure_from_elsewhere_on_the_page_is_no_quantity():
    for page in ("1 Core banking licence\nPage 26 of 90", "1 Core banking licence\n26 | P a g e", "26 modules are described below.\nA\nB\nC\nD\n1 Core banking licence", "1\nCore banking licence\nLot\n2\nTraining\n26"):
        got = _line(page, item_no="1", quantity=26)
        assert "quantity" not in got and got["unread"] and got["item_no"] == "1", page


def test_c7_a_table_read_cell_by_cell_keeps_its_quantity():
    for page in ("Sl\nItem\nQty\nUnit\n1\nCore banking licence\n26\nBranch\n2\nTraining\n5\nDay", "1 Core banking licence 26 Branch\n2 Training 5 Day", "1\nCore banking\nlicence\n26\nBranch"):
        got = _line(page, item_no="1", quantity=26, quantity_unit="Branch")
        assert (got["item_no"], got["quantity"], got["quantity_unit"]) == ("1", "26", "Branch") and "unread" not in got, page


# ---------------------------------------------------------------- C8, C9, C10

def test_c8_rows_that_are_no_objects_are_counted():
    gw = Gateway(["x"])
    gw.chat = lambda **kw: gw.calls.append({"purpose": kw["purpose"], "model": "m", "response_model": "m"}) or cf_answer('{"rows": ["LD 1% per week", null, 5]}')
    rubric = {}
    cf.add(rubric, [_page(1, "LD 1% per week")], [], lambda: gw, make_settings())
    assert not _status(rubric)["complete"] and _status(rubric)["counts"]["rows_read"] - _status(rubric)["counts"]["rows_kept"] == 3


def cf_answer(content):
    from backend.app.rubric.gateway import CallResult

    return CallResult(content, "", "stop", {})


def test_c9_a_reprint_of_the_rfp_is_compared_and_its_changed_clause_shown():
    same, old, new = "Bids are opened at noon by the committee.", "The performance security is 5% of the contract value.", "The performance security is 10% of the contract value."
    row = lambda text, page, file: dict(topic="performance_security", page=page, file=file, text=text, number=5 if text == old else 10, unit="%")  # noqa: E731
    pages = [_page(1, same), _page(2, old + " " + same)]
    reprint = [_page(1, same, "r.pdf"), _page(2, new + " " + same, "r.pdf")]
    rubric, gw = {}, Gateway([row(old, 2, "rfp.pdf"), row(new, 2, "r.pdf"), dict(topic="payment_period", page=2, file="r.pdf", text=same)])
    cf.add(rubric, pages, [], lambda: gw, make_settings(), [], [("r.pdf", reprint)])
    assert [(r["file"], r["number"], r.get("file_role")) for r in rubric["commercial_terms"]] == [("rfp.pdf", 5, None), ("r.pdf", 10, "reprint")]  # nothing twice, nothing governs
    assert flags.elsewhere(rubric["commercial_terms"])["CT-1"]["replaced"] is False
    assert _status(rubric)["counts"]["pages_asked"] == 3  # the page that is word for word the RFP's is not asked again


def test_c9_the_pipeline_hands_the_reprint_over(monkeypatch, tmp_path):
    from backend.app.rubric import pipeline
    from backend.app.rubric.classify import TenderFile

    text = "\n".join(f"{n}. The bidder shall deliver module {n} within {n + 3} weeks and train the staff of office {n}." for n in range(1, 40))
    files = []
    for name, body, label in (("rfp.txt", text, "rfp"), ("again.txt", text.replace("module 7 within 10 weeks", "module 7 within 99 weeks"), "amendment")):
        (tmp_path / name).write_text(body)
        files.append(TenderFile(tmp_path / name, label, len(files)))
    seen = {}

    class Stop(Exception):
        pass

    def add(rubric, base, amendments, gateway, cfg, unread, reissued):
        seen.update(unread=unread, reissued=[n for n, _ in reissued], amendments=amendments)
        raise Stop

    monkeypatch.setattr(pipeline.commercial_financial, "add", add)
    from rubric_helpers import Recorder, replay

    cfg = make_settings(tmp_path, rubric_commercial_financial=True)
    with pytest.raises(Stop):
        pipeline.run_pipeline(files, cfg, lambda: Recorder(lambda *_: replay("1-gemma-nothink")).gateway(cfg))
    assert seen == {"unread": [], "reissued": ["again.txt"], "amendments": []}


def test_c10_words_that_stop_inside_a_sentence_are_marked():
    page = "LD of 0.5% of the contract value per week shall be levied, subject to a maximum of 10% of the contract value. Next clause."
    row = {**LD, "per": "week"}
    cut = _one("LD of 0.5% of the contract value per week shall be levied", page, **row)
    got = flags.flag(cut, P)
    assert cut["cut"] and got["flag"] == "check" and "goes on" in got["reasons"][-1] and not any("no cap" in x for x in got["reasons"])
    assert "cut" not in _one("LD of 0.5% of the contract value per week shall be levied, subject to a maximum of 10% of the contract value.", page, **row, cap=10)
    assert "cut" not in _one("Performance security 5%", "Performance security 5%\nEMD Rs 10", topic="performance_security", number=5, unit="%")
    assert "1200 characters" in cf.SYSTEM


# ---------------------------------------------------------------- C11, C12 (C13: frontend; C14, C15: beside the older tests)

def test_c11_one_year_is_365_days():
    say = lambda *v: [f["kind"] for f in findings({"price_rules": [dict(id=f"PR-{n}", topic="bid_validity", text="t", file="a", page=1, number=x, unit=u) for n, (x, u) in enumerate(v)]})]  # noqa: E731
    assert say((1, "years"), (365, "days"), (12, "months")) == say((6, "months"), (180, "days")) == []
    assert say((120, "days"), (180, "days")) == say((90, "days"), (3.5, "months")) == ["conflict"]


@pytest.mark.parametrize("text,wrong", [
    ("Financial Score = (Bid price of bidder under consideration / L1 price) x 100", True), ("Normalized Commercial Bid Score = {adjusted commercial bid for the bidder / lowest adjusted commercial bid} x 100", True),
    ("Fn = (30 x Fb/Fmin)", True), ("Financial score = (Quoted price / Lowest quoted price) x 100", True), ("Sn = (Fb/Fm) x 100", True),
    ("Sf = 100 x Fm / F, in which Fm is the lowest price and F the price of the bid", False), ("NFS = 100 x (LFB / FB)", False), ("Financial Score = 20 x (Lowest Evaluated Bid Price / Evaluated Bid Price of the Bidder)", False),
    ("CS = [ Xt.* (T/Thigh)*100 + Xf. *(Clow/C)*100)]", False), ("TCS = 0.4*C1/C + 0.6*T/T1", False), ("Tt = (0.7) x Ts + (0.3) x (Tf / Tb x100)", False), ("Fmin X 100 / F", False), ("The H1/L1 bidder is invited", False),
    ("Financial Score of a Bidder = {( Financial Bid of L1 / Financial Bid of the Bidder )×100} %", False), ("Technical score / L1 price x 100", False)])
def test_c12_formulas(text, wrong):
    assert _reversed(text) is wrong


# ---------------------------------------------------------------- details of the shared key's form (FORMAT_CPF.md)

def test_guarantee_fee_and_evaluated_prices():
    text = "The Performance Guarantee shall be submitted within 15 days of the award."
    got = _one(text, topic="security_timing", number=15, unit="days")
    assert (got["number"], got["unit"], flags.flag(got, P)["flag"]) == (15, "days", "info")
    assert _one("Tender fee Rs. 5,000/- + GST", topic="tender_fee", number=5000, unit="INR", who=["extra"])["who"] == ["extra"]
    assert _one("INR 23,600/- including GST", topic="tender_fee", number=23600, unit="INR", who=["extra"])["unread"]
    assert not _one("Tender fee Rs. 1000/-", topic="tender_fee", number=1000, unit="INR")["unread"]
    said = lambda who, text: [f["topic"] for f in findings({"price_rules": [{**_one(text, topic="evaluated_part", who=[who]), "id": "PR-1"}]})]  # noqa: E731
    assert said("part", "Section A Cost will be considered for QCBS evaluation only.") == ["evaluated_part"] and said("all", "Total of A & B shall be considered in Financial Evaluations") == []


# ================================================================ the re-check of eba79f1 (C16 to C25)

def test_c16_a_row_that_lost_its_figure_never_vanishes():
    t = "Invoices are paid within 30 days, and within 12 weeks for the last milestone."
    rubric, _ = _add([dict(topic="payment_period", page=1, text=t, number=30, unit="days"), dict(topic="payment_period", page=1, text=t, number=12, unit="days")], [_page(1, t)])
    assert {(r.get("number"), r["unread"], flags.flag(r, P)["flag"]) for r in rubric["commercial_terms"]} == {(30, False, "inside"), (None, True, "check")}
    again = [dict(topic="payment_period", page=1, text=t, number=30, unit="days"), dict(topic="payment_period", page=1, text=t, number="30", unit="weeks")]  # the same figure, its unit misread
    assert [r["unread"] for r in _add(again, [_page(1, t)])[0]["commercial_terms"]] == [False]


@pytest.mark.parametrize("page,no,kept", [
    ("1 Core banking licence\n2 HRMS licence 26 Nos\n3 Training 1 Lot", "1", False), ("1\nCore banking licence\n2 HRMS licence 26 Nos", "1", False), ("1.09 Core banking licence\n1.10 HRMS 26", "1.09", False),
    ("a) Core banking licence\nb) HRMS 26 Nos", "a", False), ("Core banking licence\nHRMS licence\n26\nTraining\n1", None, False), ("HRMS licence\n26\nCore banking licence\n5", None, False),
    ("1 Core banking licence\n26\n2 HRMS licence", "1", True), ("1\nCore banking licence\nBranch\n26\n2\nHRMS", "1", True), ("Core banking licence\n26\nHRMS licence", None, True), ("Core banking licence 26 Nos\nHRMS 5", None, True),
    ("25 Core banking licence\n26\nNos\n26 HRMS", "25", True)])
def test_c17_the_next_items_quantity_is_not_this_ones(page, no, kept):
    got = _line(page, quantity=26, **({"item_no": no} if no else {}))
    assert ("quantity" in got) is kept and got.get("unread", False) is not kept, got


@pytest.mark.parametrize("page,kept", [
    ("1 Core banking licence\n2 HRMS licence 26 Nos", False), ("1) Core banking licence\n2) HRMS licence 26 Nos", False), ("1.09 Core banking licence\n1.10 HRMS 26", False), ("a) Core banking licence\nb) HRMS 26 Nos", False),
    ("Core banking licence\n2 HRMS licence 26 Nos", False), ("1\nCore banking licence\n2 HRMS licence 26 Nos", False),
    ("1 Core banking licence 26 Nos\n2 HRMS licence 5 Nos", True), ("1 Core banking licence\n26\nNos\n2 HRMS licence 5", True), ("1 Core banking licence\n26 Nos\n2 HRMS licence 5", True), ("Core banking licence\n26 Branches", True)])
def test_c27_without_a_number_from_the_model_the_next_row_is_still_another_row(page, kept):
    got = _line(page, quantity=26)
    assert ("quantity" in got) is kept and got.get("unread", False) is not kept, got


def test_c18_a_cut_before_a_figure_or_a_capital():
    page = "LD of 0.5% of the contract value per week subject to a maximum of\n20% of the contract value. Payment within 30 days by the Bank after audit."
    row = {**LD, "per": "week"}
    got = _one("LD of 0.5% of the contract value per week subject to a maximum of", page, **row)
    assert got["cut"] and not any("no cap" in x for x in flags.flag(got, P)["reasons"])
    for text, cut in (("Payment within 30 days by the", True), ("Payment within 30 days", True), ("Payment within 30 days by the Bank after audit", False)):
        assert w.cut_short(text, page) is cut, text
    for page, cut in (("Guarantee 5% Rs. 10 lakh at least", True), ("Guarantee 5% 10 at least", True), ("Guarantee 5%\n10 Uptime", False), ("Guarantee 5%\nUptime 99%", False), ("Guarantee 5% | 10", False), ("Guarantee 5%", False)):
        assert w.cut_short("Guarantee 5%", page) is cut, page


@pytest.mark.parametrize("text,side", [
    ("Quoted rates shall be inclusive of all taxes and GST and no extra payment will be made.", "included"), ("The price is inclusive of GST. No additional amount will be paid.", "included"),
    ("Rates include GST; nothing extra is payable.", "included"), ("Prices are inclusive of all taxes without any extra charge.", "included"), ("GST will be paid extra", "excluded"), ("GST shall be paid separately at actuals.", "excluded"), ("Rs. 5,000/- + GST", "excluded")])
def test_c19_no_extra_is_not_extra(text, side):
    assert w.tax_side(text) == side


def test_c20_what_a_reprint_leaves_out_is_said():
    old = [_page(1, "Bids are opened at noon by the committee in the hall."), _page(2, "The contractor is paid within thirty days of the invoice. The penalty is capped at ten per cent of the value.")]
    new = [_page(1, "Bids are opened at noon by the committee in the hall.", "r.pdf"), _page(2, "The contractor is paid within thirty days of the invoice.", "r.pdf")]
    said = lambda reissued: cf.add({}, old, [], lambda: Gateway([]), make_settings(), [], reissued)  # noqa: E731
    got, = said([("r.pdf", new)])
    assert "leaves out or changes text of 1 pages: rfp.pdf p.2" in got and "not judged" in got
    assert said([("r.pdf", [dict(p, file="r.pdf") for p in old])]) == [] and said([("extract.pdf", new[:1])]) == []


def test_c21_c22():
    assert w.exempted("MSEs are exempted from EMD. No exemption is given to Medium enterprises.") == {"MSE"}
    assert w.exempted("EMD exemption shall not be allowed. MSE bidders pay as well.") == w.exempted("No exemption is given.") == {"none"}
    assert w.amount(10, "%", "0.5% per week. Overall LD: 10%", cap=True) == 10 and w.amount(0.5, "%", "0.5% per week. Overall LD: 10%", cap=False) == 0.5


def test_c24_the_shared_reader_is_called_with_field_names():
    assert isinstance(cf.DISTINCT, tuple) and set(cf.DISTINCT) <= set(cf.FIELDS)


# ================================================================ C28: the tender contradicts itself in a contract term

from backend.app.commercial import contradictions as con  # noqa: E402


def _two(topic, a, b, va, vb, pages=(1, 9), file2="rfp.pdf", role=None):
    base = [_page(pages[0], a if pages[0] != pages[1] or role else f"{a} {b}")]
    am = [(file2, [_page(pages[1], b, file2, doc_role=role)])] if role else []
    if not role and pages[0] != pages[1]:
        base.append(_page(pages[1], b))
    rubric, _ = _add([dict(topic=topic, page=pages[0], text=a, **va), dict(topic=topic, page=pages[1], text=b, file=file2, **vb)], base, am)
    view = flags.view(rubric, P)
    found = [f for f in [*view["term_findings"], *view["findings"]] if f["topic"] == topic and f["kind"] != "pitfall" or f.get("governs")]
    return found, [*view["terms"], *view["price_rules"]]


C = dict(base="contract_value")


@pytest.mark.parametrize("topic,a,b,va,vb", [
    ("performance_security", "Performance security is 5% of the contract value.", "Performance security is 10% of the contract value as per tender document.", dict(number=5, unit="%", **C), dict(number=10, unit="%", **C)),
    ("payment_period", "Invoices are paid within 30 days.", "Invoices are paid within 60 days.", dict(number=30, unit="days"), dict(number=60, unit="days")),
    ("warranty", "The warranty is 1 year.", "The warranty is 3 years.", dict(number=1, unit="years"), dict(number=3, unit="years")),
    ("retention", "10% of each bill is held back.", "5% of each bill is held back.", dict(number=10, unit="%"), dict(number=5, unit="%")),
    ("delay_damages", "LD of 0.5% of the contract value per week.", "LD of 1% of the contract value per week.", dict(number=0.5, unit="%", per="week", **C), dict(number=1, unit="%", per="week", **C)),
    ("delay_damages", "LD of 0.5% per week, maximum 5% of the contract value.", "LD of 0.5% per week, maximum 10% of the contract value.", dict(number=0.5, unit="%", per="week", cap=5, cap_base="contract_value"), dict(number=0.5, unit="%", per="week", cap=10, cap_base="contract_value")),
    ("sla_uptime", "Minimum uptime commitment for hosting services: 99.8% monthly.", "Maintain a minimum uptime of 99.95% on a monthly basis for all services.", dict(number=99.8, unit="%"), dict(number=99.95, unit="%")),  # Nilambur p.14, p.29
    ("liability", "Liability is limited to 100% of the contract value.", "Liability is limited to 150% of the contract value.", dict(number=100, unit="%", who=["capped"], **C), dict(number=150, unit="%", who=["capped"], **C)),
    ("termination_convenience", "The Bank may end the contract with 30 days notice.", "The Bank may end the contract with 90 days notice.", dict(number=30, unit="days"), dict(number=90, unit="days")),
    ("tender_fee", "Tender fee Rs. 5000/- including GST.", "Tender fee Rs. 5000/- plus GST.", dict(number=5000, unit="INR", who=["included"]), dict(number=5000, unit="INR", who=["extra"])),
    ("extension", "The contract may be extended by mutual consent.", "The contract shall not be extended.", {}, {}),
    ("termination_default", "The contract ends if a breach is not cured within 15 days.", "The contract ends if a breach is not cured within 30 days.", dict(number=15, unit="days"), dict(number=30, unit="days")),
    ("emd", "EMD of Rs. 5,00,000/-", "EMD of Rs. 2,00,000/-", dict(number=500000, unit="INR"), dict(number=200000, unit="INR")), ("tender_fee", "Tender fee Rs. 1000/-", "Tender fee Rs. 5000/-", dict(number=1000, unit="INR"), dict(number=5000, unit="INR")),
    ("contract_period", "The contract runs for 3 years.", "The contract runs for 5 years.", dict(number=3, unit="years"), dict(number=5, unit="years")), ("support_period", "AMC for 3 years.", "AMC for 4 years.", dict(number=3, unit="years"), dict(number=4, unit="years")),
    ("emd_exemption", "The payment of EMD is exempted for MSME Bidders.", "Micro and Small Enterprises (MSEs) or Start-ups are exempted from EMD.", dict(who=["MSME"]), dict(who=["MSE", "startup"])),  # IIM Tiruchirappalli p.1, p.20
    ("ip_ownership", "The IPR of complete IT system shall lie with the Department.", "Only customizations made for the Department belong to the Department, the bidder keeps the product.", dict(who=["client_all"]), dict(who=["client_custom"])),
    ("advance_payment", "No advance payment will be released.", "20% is paid as advance after the order.", dict(who=["not_allowed"]), dict(who=["allowed"])),
    ("arbitration", "A sole arbitrator named by the Corporation decides.", "The arbitrator is named by both parties.", dict(who=["client"]), dict(who=["mutual"])),
    ("firm_price", "Prices are firm for the contract.", "Price escalation of 5% a year is allowed.", {}, {}), ("blank_price", "An empty field is taken as zero cost.", "Bids with empty fields are rejected.", {}, {}),
    ("evaluated_part", "All quoted prices are added up.", "Only Section A is considered for evaluation.", dict(who=["all"]), dict(who=["part"]))])
def test_c28_two_versions_are_flagged_and_marked_on_both_rows(topic, a, b, va, vb):
    found, rows = _two(topic, a, b, va, vb)
    assert [f["kind"] for f in found] == ["conflict"] and "two things" in found[0]["text"], (found, rows)
    assert len(rows) == 2 and all(r["against"] == {"kind": "conflict", "rows": [x["id"] for x in rows if x is not r]} for r in rows)
    assert not any(r.get("flag") == "inside" for r in rows)


@pytest.mark.parametrize("topic,a,b,va,vb", [
    ("warranty", "Warranty of the hardware: 3 years.", "Warranty of the software: 1 year.", dict(number=3, unit="years"), dict(number=1, unit="years")), ("warranty", "The warranty is 12 months.", "The warranty is 1 year.", dict(number=12, unit="months"), dict(number=1, unit="years")),
    ("delay_damages", "LD of 0.7% of the contract value per week.", "LD of 0.1% of the contract value per day.", dict(number=0.7, unit="%", per="week", **C), dict(number=0.1, unit="%", per="day", **C)),
    ("delay_damages", "LD of 0.5% of the contract value per week.", "LD of 1% of the implementation cost per week.", dict(number=0.5, unit="%", per="week", **C), dict(number=1, unit="%", per="week", base="implementation_cost")),
    ("performance_security", "Performance security is 5% of the contract value.", "Performance security is 3% of the estimated value.", dict(number=5, unit="%", **C), dict(number=3, unit="%", base="estimated_value")),
    ("contract_period", "Implementation takes 6 months.", "Operation and maintenance runs for 5 years.", dict(number=6, unit="months"), dict(number=5, unit="years")),
    ("payment_milestone", "40% on UAT.", "60% on go-live.", dict(number=40, unit="%"), dict(number=60, unit="%")), ("sla_penalty", "Penalty 1% below 99%.", "Penalty 2% below 98%.", dict(number=1, unit="%"), dict(number=2, unit="%")),
    ("liability", "Liability is limited to 100% of the contract value; this shall not apply to fraud.", "Liability for data breach is unlimited.", dict(number=100, unit="%", who=["capped"], **C), dict(who=["unlimited"])),
    ("tender_fee", "Tender fee Rs. 23600/-", "Processing fee on the portal Rs. 500/-", dict(number=23600, unit="INR"), dict(number=500, unit="INR")),
    ("firm_price", "Prices are firm; any increase in statutory levies shall be paid.", "Rates shall remain firm and shall not be subject to escalation.", {}, {}), ("firm_price", "Prices are firm for five years, then may increase as quoted.", "Prices are firm.", {}, {})])
def test_c28_no_false_alarm_where_the_words_tell_them_apart(topic, a, b, va, vb):
    found, rows = _two(topic, a, b, va, vb)
    assert len(rows) == 2 and not [f for f in found if f["kind"] == "conflict"], found
    if topic != "tender_fee":
        assert not found and not any(r["against"] for r in rows)


def test_c28_where_it_is_open_both_are_shown_as_open():
    for a, b, pages in (("The warranty is 1 year.", "The warranty of the hardware is 3 years.", (1, 9)), ("The warranty is 1 year.", "The warranty of the hardware is 3 years.", (4, 4))):
        found, rows = _two("warranty", a, b, dict(number=1, unit="years"), dict(number=3, unit="years"), pages)
        assert [f["kind"] for f in found] == ["unclear"] and "Check whether both apply" in found[0]["text"] and "contradict" not in found[0]["text"]
        assert {r["against"]["kind"] for r in rows} == {"unclear"}
    s = "LD of 0.5% per week for the first three weeks and 1% per week thereafter."
    found, _ = _two("delay_damages", s, s, dict(number=0.5, unit="%", per="week"), dict(number=1, unit="%", per="week"), (4, 4))
    assert found == []  # one sentence, two steps


def test_c28_a_clash_on_one_page_and_three_versions():
    found, rows = _two("sla_uptime", "Availability of applications is at least 99.995%.", "Measured availability of the solution is 99.98%.", dict(number=99.995, unit="%"), dict(number=99.98, unit="%"), (4, 4))
    assert [f["kind"] for f in found] == ["unclear"]  # 'applications' names a part, 'solution' does not
    found, _ = _two("warranty", "The warranty is 1 year.", "The warranty is 3 years.", dict(number=1, unit="years"), dict(number=3, unit="years"), (4, 4))
    assert [f["kind"] for f in found] == ["conflict"]
    texts = [f"Invoices are paid within {n} days." for n in (30, 45, 60)]
    rubric, _ = _add([dict(topic="payment_period", page=n, text=t, number=x, unit="days") for n, (t, x) in enumerate(zip(texts, (30, 45, 60)), 1)], [_page(n, t) for n, t in enumerate(texts, 1)])
    got, = con.compare(rubric["commercial_terms"])
    assert got["kind"] == "conflict" and len(got["rows"]) == 3 and "says 3 things" in got["text"]


def test_c28_a_later_corrigendum_governs():
    say = lambda role: _two("performance_security", "Performance security is 5% of the contract value.", "Performance security is 10% of the contract value.", dict(number=5, unit="%"), dict(number=10, unit="%"), (1, 1), "c.pdf", role)[0]  # noqa: E731
    assert [f["kind"] for f in say("amendment")] == ["pitfall"] and say("amendment")[0]["governs"] == ["CT-2"] and [f["kind"] for f in say("prebid_replies")] == ["conflict"]


def test_c28_every_compared_subject_is_known_and_no_list_is_compared():
    assert {t for t, *_ in con.TERMS} <= set(cf.TERMS) and {t for t, *_ in con.RULES} <= set(cf.RULES) and set(con._TELLS) <= set(cf.TERMS) | set(cf.RULES)
    assert "payment_milestone" not in {t for t, *_ in con.TERMS} and [side for t, side, *_ in con.TERMS if t == "sla_penalty"] == ["cap"]
