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


# ------------------------------------------------------------------ kinds left after the full run
from backend.app.qualify import operating_revenue, rules, versions  # noqa: E402


def test_an_edition_that_was_replaced_is_named_as_such():
    held = [{"family": "9001", "version": "2015", "valid_until": date(2027, 1, 1), "issued": date(2024, 1, 1)}]
    assert "replaced 9001:2008" in rules.certificate_verdict("9001", "2008", held, date(2026, 5, 1))["explanation"]
    assert "replaced" not in rules.certificate_verdict("9001", "2015", held, date(2026, 5, 1))["explanation"]


@pytest.mark.parametrize("line, unit, same", [("Revenue from operations 17 6,146.39 5,848.40", "Rs. in Lakhs", True), ("Total income 17 6,146.39 5,848.40", "Rs. in Lakhs", False), ("Revenue from operations 17 6,020.10 5,848.40", "Rs. in Lakhs", False)])
def test_turnover_without_other_income_is_shown_by_the_accounts(line, unit, same):
    page = {4: f"Statement of Profit and Loss for the year ended 31st March 2024 ({unit})\n{line}\nOther income 40.00 30.00"}
    assert bool(operating_revenue.same_as_accounts([({}, {"file_name": "a.pdf"}, page)], {"2023-24": 614639455.0}, _Bag())) is same


@pytest.mark.parametrize("text, years", [
    ("The firm must submit its audited accounts for all the ten years.", 10), ("Audited balance sheets for each of the 5 years shall be furnished.", 5), ("Audited balance sheet of last three FY 2023-24, 2022-23 is to be submitted.", 3)])
def test_the_number_of_years_of_accounts(tmp_path, text, years):
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    ctx.bid_date = date(2026, 6, 1)
    part = checks.check_financial_documents(ctx, {"id": "A", "requirement": text}, _Bag())[0]
    assert str(part).count("20") >= years and len(set(__import__("re").findall(r"20\d\d-\d\d", part["gaps"][0]))) == years


def test_a_certificate_of_incorporation_as_the_other_branch_lets_a_company_in():
    a = "A. The Bidder should be Proprietorship firm duly registered either under the Shops Act, 1958 or any other Act OR B. Copy of Certificates of incorporation."
    assert "Company" in checks._allowed_entities(a) and "Company" not in checks._allowed_entities("The bidder should be a proprietorship firm registered under the Shops Act, 1958.")


def test_the_cut_off_beginning_of_a_text_is_no_other_version():
    own = "The bidder should be a proprietorship firm duly registered under the Shops Act, 1958 or any other Act, or a company with a certificate of incorporation."
    row = lambda text: {"id": "A", "requirement": own, "variants": [{"text": text}]}  # noqa: E731
    assert not versions.stated_versions(row(own[:95])) and versions.stated_versions(row(own.replace("1958", "1948").replace("company", "society")))


def test_the_company_number_is_known_before_the_first_row(tmp_path):
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    checks.id_crosscheck(ctx)
    before = dict(ctx.identity)
    checks.check_legal_entity(ctx, {"id": "A", "requirement": "The bidder should be a company registered in India."}, _Bag())
    assert before.get("incorporated") and {k: ctx.identity.get(k) for k in ("cin", "incorporated")} == {k: before.get(k) for k in ("cin", "incorporated")}


@pytest.mark.parametrize("text, own", [("The audited balance sheet is to be submitted with summary as cover page on company's letterhead.", True), ("The bidder should have run a hospital with summary as cover page on company's letterhead.", False)])
def test_a_bare_cover_page_is_a_paper_of_the_bidders_own(text, own):
    from backend.app.qualify.enclosed import bidders_own_paper
    assert bidders_own_paper("with summary as cover page on company\u2019s letterhead", text) is own


@pytest.mark.parametrize("text, verdict, acts", [
    ("The bidder must hold a valid ISO 9001:2015 certificate, which should remain valid during the entire contract period of five years.", "Partially Meets", True),
    ("The bidder must hold a valid ISO 9001:2015 certificate, which should remain valid throughout the contract period.", "Meets", True), ("The bidder must hold a valid ISO 9001:2015 certificate.", "Meets", False)])
def test_a_certificate_that_must_last_through_the_contract(tmp_path, monkeypatch, text, verdict, acts):
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    ctx.bid_date = date(2026, 11, 20)
    held = {"family": "9001", "version": "2015", "valid_until": date(2028, 1, 11), "issued": date(2025, 1, 12), "meta": {"file_name": "iso.pdf"}, "pages": {1: "x"}, "page": 1}
    monkeypatch.setattr(checks, "_held_iso", lambda c, f: [held])
    monkeypatch.setattr(checks, "_cert_evidence", lambda h, bag, label: ["e"])
    part = checks.check_certification(ctx, {"id": "A", "requirement": text}, _Bag())[0]
    assert part["verdict"] == verdict and bool(part.get("actions")) is acts, part


# ------------------------------------------------------------------ years PMS does not hold: missing evidence never refuses, and never proves
_WAYS = [("not less than", "in any of", 0), ("at least", "in any of", 1), ("at least", "in any one of", 1), ("at least", "in at least two of", 2), ("at least", "in each of", 3)]


@pytest.mark.parametrize("how, which, need", _WAYS)
@pytest.mark.parametrize("kind", ["turnover", "net worth", "net profit", "working capital"])
def test_every_mix_of_good_low_and_missing_years(tmp_path, monkeypatch, kind, how, which, need):
    """need 0: the text does not say whether one year is enough, so all must be good to meet it and all low to fail it."""
    from itertools import product

    from backend.app.qualify import amounts, own_paper, patterns, yearly
    years, good, low = ("2023-24", "2024-25", "2025-26"), 8e7, 2e7
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    ctx.bid_date = date(2026, 11, 20)
    text = f"The bidder should have a {kind} of {how} Rs. 5 crore {which} the last three financial years."
    monkeypatch.setattr(checks, "audited_by_bid", lambda c: set(years))
    monkeypatch.setattr(checks, "_fy_docs", lambda c, types: [({"id": "d", "document_type": "CA Certificate"}, {"file_name": "a.pdf"}, {1: "t"})])
    monkeypatch.setattr(own_paper, "dated_after", lambda *a: False)
    for mix in product((good, low, None), repeat=3):
        held = {y: v for y, v in zip(years, mix) if v}
        if not held:
            continue
        facts = [{"fy": y, "amount": v, "quote": "q", "header_quote": "h", "kind": "PAT", "printed": "x", "unit": "r"} for y, v in held.items()]
        monkeypatch.setattr(patterns, "net_worth_facts", lambda t: facts)
        monkeypatch.setattr(patterns, "profit_facts", lambda t: facts)
        monkeypatch.setattr(checks, "_positions", lambda c: _positions({y: (v / 1e5 + 100, 100.0) for y, v in held.items()}))
        row = {"id": "A", "requirement": text}
        if kind == "turnover":
            paper = {"name": "a", "issued": None, "values": held, "ev": dict.fromkeys(held, "e"), "doc_type": "CA Certificate"}
            got = yearly.verdict(text, list(years), amounts.asked(text, "turnover", None), [paper])["verdict"]
        else:
            got = {"net worth": checks.check_net_worth, "net profit": checks.check_profit, "working capital": checks.check_liquid_assets}[kind](ctx, row, _Bag())[0]["verdict"]
        n_good, n_missing = mix.count(good), mix.count(None)
        meets, fails = (n_good == 3, mix.count(low) == 3) if not need else (n_good >= need, n_good + n_missing < need)
        assert (got == "Meets") is meets and (got != "Does Not Meet" or fails), (text, mix, got)
        assert got == "Does Not Meet" or not fails or n_missing, (text, mix, got)  # every year is known and too low: a plain refusal
