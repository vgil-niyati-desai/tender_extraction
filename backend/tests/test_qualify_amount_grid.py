"""One grid for every check that compares an amount ('not less than Rs X'): turnover, net worth, net profit, working capital, the current ratio, a bank
solvency certificate and the value of past work.

    how the years count   x   how the amount is given   x   which years are on file and whether they reach it

``expected`` works out the right answer of a cell from the rules alone; it shares no code with the checks:
  - an amount nobody could read is open, whatever the papers show;
  - a year PMS does not hold refuses nobody, unless the years on file decide it already;
  - and it proves nothing, unless the years on file prove it already.
"Open" is Unable to Verify or Partially Meets. The whole row counts, not one part of it.

Another checkout: cd <checkout> && python -m pytest <this file>."""
from __future__ import annotations

from datetime import date
from itertools import product

import pytest

from backend.app.qualify import amounts, checks, own_paper, patterns
from backend.app.qualify.context import EvidenceBag
from backend.tests.test_qualify_pq_fixes import IDENTITY_DOCS, IDENTITY_PAGES, _ctx

YEARS, NEED, GOOD, LOW = ("2023-24", "2024-25", "2025-26"), 5e7, 8e7, 2e7
MIXES = list(product((GOOD, LOW, None), repeat=3))  # with all three years missing
AMOUNTS = {"given": "Rs. 5 crore", "share of an unknown estimate": "30% of the estimated cost", "in an annexure": "the amount stated in Annexure 4", "left blank": "Rs. __ crore"}
WAYS = {  # {x}: the thing, {a}: the amount
    "each year": "a {x} of at least {a} in each of the last three financial years", "any one year": "a {x} of at least {a} in any one of the last three financial years",
    "two of three": "a {x} of at least {a} in at least two of the last three financial years", "any, not said how": "a {x} of not less than {a} in any of the last three financial years",
    "average": "an average {x} of at least {a} over the last three financial years", "total": "a total {x} of at least {a} over the last three financial years",
    "latest year": "a {x} of at least {a} in the last financial year"}
CHECKS = {"turnover": checks.check_turnover, "net worth": checks.check_net_worth, "net profit": checks.check_profit, "working capital": checks.check_liquid_assets}


def expected(kind: str, way: str, amount: str, mix: tuple) -> str:
    if amount != "given" or not any(mix):
        return "open"
    good, low, missing = mix.count(GOOD), mix.count(LOW), mix.count(None)
    if way == "latest year":
        return {GOOD: "Meets", LOW: "Does Not Meet", None: "open"}[mix[-1]]
    if way in ("average", "total"):
        figure = sum(v or 0 for v in mix) / (3 if way == "average" else 1)
        if missing and not (kind == "turnover" and figure >= NEED):  # a turnover is never below zero, so it cannot sink again; the others can
            return "open"
        return "Meets" if figure >= NEED else "Does Not Meet"
    if way == "any, not said how":  # every year, or one is enough: decided only when both readings agree
        return "Meets" if good == 3 else "Does Not Meet" if low == 3 else "open"
    need = {"each year": 3, "two of three": 2, "any one year": 1}[way]
    return "Meets" if good >= need else "Does Not Meet" if good + missing < need else "open"


def whole(parts) -> str:
    got = {p["verdict"] for p in parts if not p.get("formality") or p.get("unchecked_condition")}  # an unchecked condition never lets a row read Meets (policy.finalize)
    return "Does Not Meet" if "Does Not Meet" in got else "Meets" if got == {"Meets"} else "open"


@pytest.fixture
def row(tmp_path, monkeypatch):
    """row(kind, condition, mix) -> the answer of the whole row on the figures of the three years."""
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    ctx.bid_date = date(2026, 11, 20)
    paper = {"id": "d", "document_type": "CA Certificate", "file_name": "a.pdf"}
    monkeypatch.setattr(checks, "audited_by_bid", lambda c: set(YEARS))
    monkeypatch.setattr(checks, "_fy_docs", lambda c, types: [(paper, paper, {1: "t"})])
    monkeypatch.setattr(ctx, "company_docs_of", lambda *types: [paper])
    monkeypatch.setattr(ctx, "company_docs", lambda *a: [paper])
    monkeypatch.setattr(ctx, "doc", lambda *a, **k: (paper, {1: "t"}))
    monkeypatch.setattr(own_paper, "dated_after", lambda *a: False)
    monkeypatch.setattr(own_paper, "paper_day", lambda *a: None)

    class Bag:
        items = [{"extracted_by": "pattern"}]

        def add_quote(self, *a, **k):
            return "A/E1"

    def run(kind, condition, mix, second=()):
        """``second``: the figures of another paper for the same years, read after the first."""
        held = {y: v for y, v in zip(YEARS, mix) if v is not None}
        facts = [{"fy": y, "amount": v, "quote": "q", "header_quote": "h", "kind": "PAT", "printed": "x", "unit": "r"} for y, v in held.items()]
        more = [{**facts[0], "fy": y, "amount": v} for y, v in zip(YEARS, second) if v is not None]
        papers = [(paper, paper, {1: "t"}), *([({**paper, "id": "e", "file_name": "b.pdf"}, {**paper, "file_name": "b.pdf"}, {1: "u"})] if more else [])]
        monkeypatch.setattr(checks, "_fy_docs", lambda c, types: papers)
        monkeypatch.setattr(ctx, "company_docs_of", lambda *types: [d for d, _, _ in papers])
        monkeypatch.setattr(ctx, "doc", lambda i, *a, **k: next((m, p) for d, m, p in papers if d["id"] == i))
        for reader in ("turnover_table", "net_worth_facts", "profit_facts"):
            monkeypatch.setattr(patterns, reader, lambda t: more if t == "u" else facts)
        sheet = {y: (v / 1e5 + 100, 100.0) if kind != "current ratio" else (200.0 if v == GOOD else 100.0, 100.0) for y, v in held.items()}
        sheets = checks._Positions({y: (y, paper, {1: "x"}, 1, {"quote": "x", "fy": y}, ("ca", [a]), ("cl", [b]), 1e5, "lakh", None, 0.0, "x") for y, (a, b) in sheet.items()})
        sheets.others = {m["fy"]: [(m["amount"] / 1e5 + 100, 100.0, 1e5)] for m in more}
        monkeypatch.setattr(checks, "_positions", lambda c: sheets)
        return whole(CHECKS.get(kind, checks.check_liquid_assets)(ctx, {"id": "A", "requirement": f"The bidder should have {condition}."}, Bag()))
    return run


@pytest.mark.parametrize("amount", AMOUNTS)
@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("kind", CHECKS)
def test_amounts_over_years(row, kind, way, amount):
    condition = WAYS[way].format(x=kind, a=AMOUNTS[amount])
    got = {mix: row(kind, condition, mix) for mix in MIXES}
    wrong = {mix: f"{v}, expected {expected(kind, way, amount, mix)}" for mix, v in got.items() if v != expected(kind, way, amount, mix)}
    assert not wrong, condition


@pytest.mark.parametrize("amount, words", [("given", "1.5"), ("in an annexure", "the ratio stated in Annexure 4"), ("left blank", "____")])
@pytest.mark.parametrize("way", [w for w in WAYS if w not in ("average", "total")])
def test_the_current_ratio_over_years(row, way, amount, words):
    condition = WAYS[way].format(x="current ratio", a=words)
    wrong = {mix: v for mix in MIXES if (v := row("current ratio", condition, mix)) != expected("current ratio", way, amount, mix)}
    assert not wrong, condition


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("kind", CHECKS)
def test_a_share_of_an_estimate_that_is_stated_never_takes_the_estimate_for_the_amount(row, kind, way):
    """30% of Rs 10 crore is Rs 3 crore: the good year reaches it, the low one does not. Not worked out is allowed, a wrong answer is not."""
    condition = WAYS[way].format(x=kind, a="30% of the estimated cost of Rs. 10 crore")
    for mix in MIXES:
        got, good, low = row(kind, condition, mix), mix.count(GOOD), mix.count(LOW)
        assert got != "Does Not Meet" or low and (way != "any one year" or not good), (condition, mix)
        assert got != "Meets" or good, (condition, mix)


@pytest.mark.parametrize("way, mix, answer", [
    ("each year", (GOOD, -LOW, GOOD), "Does Not Meet"), ("any one year", (GOOD, -LOW, GOOD), "open"), ("any one year", (-LOW, -LOW, -LOW), "Does Not Meet"), ("two of three", (-LOW, -LOW, None), "Does Not Meet"),
    ("two of three", (-LOW, None, GOOD), "open"), ("average", (-LOW, GOOD, GOOD), "open")])
@pytest.mark.parametrize("kind", ["net worth", "net profit"])
def test_a_loss_fails_an_unread_amount_only_where_no_other_year_can_help(row, kind, way, mix, answer):
    assert row(kind, WAYS[way].format(x=kind, a=AMOUNTS["share of an unknown estimate"]), mix) == answer


# ------------------------------------------------------------------ one paper instead of years
SOLVENCY = {  # (what the certificate says, its day): the answer when the amount asked is given
    ("Rs. 8 crore", "01.10.2026"): "Meets", ("Rs. 2 crore", "01.10.2026"): "Does Not Meet", ("Rs. 8 crore", "01.10.2024"): "open", ("Rs. 2 crore", "01.10.2024"): "open", ("Rs. 8 crore", "05.12.2026"): "open",
    ("Rs. 2 crore", "05.12.2026"): "open", ("a sum not stated", "01.10.2026"): "open", None: "open"}


@pytest.mark.parametrize("amount", AMOUNTS)
@pytest.mark.parametrize("held", SOLVENCY, ids=str)
def test_a_solvency_certificate(tmp_path, monkeypatch, held, amount):
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    ctx.bid_date = date(2026, 11, 20)
    paper = {"id": "s", "document_type": "Bank Solvency Certificate", "file_name": "s.pdf"}
    monkeypatch.setattr(ctx, "company_docs", lambda *a: [paper] if held else [])
    monkeypatch.setattr(ctx, "own", lambda docs: docs)
    monkeypatch.setattr(ctx, "doc", lambda *a, **k: (paper, {1: f"Alpha Bank. Solvency certificate for {held[0]}. Dated {held[1]}."}))
    text = f"The bidder should submit a bank solvency certificate of at least {AMOUNTS[amount]}."
    assert whole(checks.check_solvency(ctx, {"id": "A", "requirement": text}, EvidenceBag("A"))) == (SOLVENCY[held] if amount == "given" else "open")


@pytest.mark.parametrize("amount", AMOUNTS)
@pytest.mark.parametrize("held", ["Rs. 8 crore", "Rs. 2 crore", None])
def test_the_value_of_past_work(held, amount):
    """The judge claims that everything is shown: the amount is code's, and no order value refuses the bidder."""
    from backend.app.qualify.experience import assess
    text = f"The bidder should have completed one software implementation project of value not less than {AMOUNTS[amount]}."
    page = f"Completion Certificate. Implementation of the software for the Alpha Board{f', order value {held}' if held else ''}, completed on 01.02.2025."
    bag = EvidenceBag("A")
    e = bag.add_quote({"_id": "d", "file_name": "c.pdf", "document_type": "Completion Certificate"}, {1: page}, page, fact="completed", supports="work", extracted_by="llm", page=1, values={"project_id": "p"})
    reading = {"attributes": [{"n": 1, "text": "completed software implementation project", "core": True}, {"n": 2, "text": f"value not less than {AMOUNTS[amount]}", "core": True}], "summary": "s",
               "projects": [{"project": "Board", "evidence_ids": [e], "work_type": "same", "client_type": "govt", "shows": [1, 2], "options_shown": {}, "reason": "r"}]}
    got = assess(text, reading, bag, window=None, bid_date=date(2026, 11, 20), years_n=None, proof=None, alts=None)["verdict"]
    assert (got == "Meets") is (amount == "given" and held == "Rs. 8 crore") and got != "Does Not Meet", got


@pytest.mark.parametrize("text, thing, is_open", [
    ("Net worth of Rs. [\u25cf] crore in each year", "net_worth", True), ("Net worth not less than its paid-up capital", "net_worth", True), ("Minimum net worth as specified in the bid data sheet", "net_worth", True),
    ("Net profit of at least the figure given in the NIT", "profit", True), ("Positive working capital of at least Rs. .... crore", "credit", True), ("Turnover not less than the amount in Annexure 2", "turnover", True),
    ("Positive net worth in at least two of the last three financial years", "net_worth", False), ("The net worth should not be less than zero", "net_worth", False), ("Net profit in at least one of the years", "profit", False),
    ("Net worth positive as per the audited balance sheet", "net_worth", False), ("The net worth should be positive. The turnover should be not less than the amount in Annexure 2.", "net_worth", False), ("Net worth of at least Rs. 5 crore", "net_worth", False)])
def test_a_least_amount_without_a_figure_is_open(text, thing, is_open):
    assert bool(amounts.asked(text, thing).open) is is_open


# ------------------------------------------------------------------ several demands, 'total' as a mere word, papers that disagree
WIDE = [m for m in product((9e7, 4e7, 2e7, -1e7, None), repeat=3) if any(v is not None for v in m)]
PAIRS = {
    "a minimum in each year": ("an average {x} of at least Rs. 5 crore over the last three financial years, with a minimum of Rs. 3 crore in each year", 3, 3e7),
    "said twice": ("an average {x} of at least Rs. 5 crore over the last three financial years and a {x} of at least Rs. 3 crore in each of these years", 3, 3e7),
    "positive in each year": ("an average {x} of at least Rs. 5 crore over the last three financial years and a positive {x} in each of the years", 3, 0.0),
    "a total and a minimum": ("a total {x} of at least Rs. 5 crore over the last three financial years and a {x} of at least Rs. 3 crore in each of these years", 1, 3e7),
    "a total and positive": ("a total {x} of at least Rs. 5 crore over the last three financial years and a positive {x} in each of the years", 1, 0.0)}


@pytest.mark.parametrize("pair", PAIRS)
@pytest.mark.parametrize("kind", CHECKS)
def test_both_demands_must_hold(row, kind, pair):
    words, share, least = PAIRS[pair]
    condition = words.format(x=kind)
    for mix in WIDE:
        known = [v for v in mix if v is not None]
        if kind == "turnover" and (min(known) < 0 or not least and None in mix):
            continue  # there is no such turnover, and every turnover is positive
        each = [v >= least if least else v > 0 for v in known]
        both = len(known) == 3 and sum(known) / share >= NEED and all(each)
        one_fails = not all(each) or len(known) == 3 and sum(known) / share < NEED
        got = row(kind, condition, mix)
        assert got == "Meets" if both else got != "Meets", (condition, mix, got)
        assert got != "Does Not Meet" or one_fails, (condition, mix, got)
        assert got == "Does Not Meet" or not (len(known) == 3 and one_fails), (condition, mix, got)  # everything is known: a plain answer


@pytest.mark.parametrize("words", ["the total {x} of the bidder is at least Rs. 5 crore", "a total {x} of at least Rs. 5 crore as on 31.03.2026", "an aggregate {x} of at least Rs. 5 crore"])
@pytest.mark.parametrize("kind", CHECKS)
def test_total_without_years_adds_up_nothing(row, kind, words):
    ask = lambda v: row(kind, words.format(x=kind), (v, v, v))  # noqa: E731
    if kind == "turnover":  # no year is named: the check sets none, as for every turnover
        assert {ask(GOOD), ask(LOW), ask(1e7)} == {"open"}
        return
    assert ask(GOOD) == "Meets" and ask(1e7) == "Does Not Meet"  # the same in every reading
    assert ask(LOW) == ("open" if kind == "net profit" else "Does Not Meet")  # 6 crore only when added up: possible for a profit, never for a net worth or a working capital


@pytest.mark.parametrize("figure, verdict", [(GOOD, "Meets"), (LOW, "Unable to Verify"), (1e7, "Does Not Meet")])
def test_total_turnover_without_years_on_years_set_elsewhere(figure, verdict):
    from backend.app.qualify import yearly
    text = "The total turnover of the bidder should be at least Rs. 5 crore."
    paper = {"name": "a", "issued": None, "values": dict.fromkeys(YEARS, figure), "ev": dict.fromkeys(YEARS, "e"), "doc_type": "CA Certificate"}
    assert yearly.verdict(text, list(YEARS), amounts.asked(text, "turnover"), [paper])["verdict"] == verdict


@pytest.mark.parametrize("words", ["a total {x} of at least Rs. 5 crore during the last three financial years", "a total {x} of at least Rs. 5 crore in FY 2023-24, 2024-25 and 2025-26", "a cumulative {x} of at least Rs. 5 crore over the last three years"])
@pytest.mark.parametrize("kind", CHECKS)
def test_total_over_years_adds_them_up(row, kind, words):
    assert row(kind, words.format(x=kind), (LOW, LOW, LOW)) == "Meets" and row(kind, words.format(x=kind), (1e7, 1e7, 1e7)) == "Does Not Meet"


@pytest.mark.parametrize("way", [w for w in WAYS if w != "latest year"])
@pytest.mark.parametrize("kind", CHECKS)
def test_papers_that_disagree_decide_only_what_both_would_decide(row, kind, way):
    condition = WAYS[way].format(x=kind, a="Rs. 5 crore")
    for mix in MIXES:
        if mix[0] is None:
            continue
        other = (LOW if mix[0] == GOOD else GOOD, None, None)
        one, two = expected(kind, way, "given", mix), expected(kind, way, "given", (other[0], *mix[1:]))
        for first, second in ((mix, other), ((other[0], *mix[1:]), (mix[0], None, None))):  # whichever is read first
            got = row(kind, condition, first, second)
            assert got == one if one == two else got == "open", (condition, first, second, got)
        assert row(kind, condition, mix, (mix[0] * 1.001, None, None)) == one, (condition, mix)  # rounded, no contradiction


# ------------------------------------------------------------------ a first demand with every second one, lots and 'or'
FIRST = {"average": "an average {x} of at least Rs. 5 crore over the last three financial years", "total": "a total {x} of at least Rs. 5 crore over the last three financial years",
         "each year": "a {x} of at least Rs. 5 crore in each of the last three financial years"}
SECOND = {"in the last financial year": "latest year", "in the latest audited year": "latest year", "as on 31.03.2026": "latest year", "in FY 2025-26": "latest year", "in any one of these years": "any one year",
          "in at least two of these years": "two of three", "in each of these years": "each year"}


THREE = [m for m in product((9e7, 4e7, 1e7, None), repeat=3) if any(v is not None for v in m)]


def answer(kind: str, way: str, need: float, mix: tuple) -> str:
    """The right answer of one demand, by trying what the missing years could be."""
    test = {"latest year": lambda m: m[-1] >= need, "any one year": lambda m: max(m) >= need, "two of three": lambda m: sum(v >= need for v in m) >= 2, "each year": lambda m: min(m) >= need,
            "average": lambda m: sum(m) / 3 >= need, "total": lambda m: sum(m) >= need}[way]
    could = {test(m) for m in product(*[(v,) if v is not None else (0.0 if kind == "turnover" else -1e12, 1e12) for v in mix])}
    return "open" if len(could) == 2 else "Meets" if could == {True} else "Does Not Meet"


@pytest.mark.parametrize("named_again", [True, False], ids=["the figure is named again", "not named again"])
@pytest.mark.parametrize("need", ["3", "8"])
@pytest.mark.parametrize("second", SECOND)
@pytest.mark.parametrize("first", FIRST)
@pytest.mark.parametrize("kind", CHECKS)
def test_two_demands_each_counted_in_its_own_way(row, kind, first, second, need, named_again):
    condition = f"{FIRST[first].format(x=kind)} and {f'a {kind} of ' if named_again else ''}at least Rs. {need} crore {second}"
    for mix in THREE:
        each = {answer(kind, first, 5e7, mix), answer(kind, SECOND[second], float(need) * 1e7, mix)}
        both = "Does Not Meet" if "Does Not Meet" in each else "open" if "open" in each else "Meets"
        got = row(kind, condition, mix)
        assert got in (both, "open"), (condition, mix, got, both)  # not worked out is allowed, a wrong answer is not
        if kind == "turnover" and second in ("in the last financial year", "in any one of these years", "in each of these years") and SECOND[second] != first and None not in mix:
            assert got == both, (condition, mix, got, both)


@pytest.mark.parametrize("words, one, other", [
    ("an average {x} of at least Rs. 5 crore for Lot 1 or Rs. 10 crore for Lot 2 over the last three financial years", ("average", 5e7), ("average", 1e8)),
    ("an average {x} over the last three financial years of at least Rs. 5 crore for Lot 1 and Rs. 10 crore for Lot 2", ("average", 5e7), ("average", 1e8)),
    ("a {x} of at least Rs. 5 crore in each of the last three financial years or an average {x} of at least Rs. 8 crore over these years", ("each year", 5e7), ("average", 8e7)),
    ("a {x} of at least Rs. 8 crore in the last financial year or an average {x} of at least Rs. 5 crore over the last three financial years", ("latest year", 8e7), ("average", 5e7))])
@pytest.mark.parametrize("kind", CHECKS)
def test_lots_and_alternatives_are_decided_only_when_all_agree(row, kind, words, one, other):
    condition = words.format(x=kind)
    for mix in product((1.2e8, 6e7, 3e7, None), repeat=3):
        if any(v is not None for v in mix):
            each, got = {answer(kind, *one, mix), answer(kind, *other, mix)}, row(kind, condition, mix)
            assert got == "open" or each == {got}, (condition, mix, got, each)
