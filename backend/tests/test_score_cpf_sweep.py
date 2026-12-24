"""The reviewer's sweep (C30): for every topic of the format a perfect app scores right, one side of a contradiction alone wrong, and a wrong or silent
app wrong. All cases are invented."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmark"))
import cpf_commercial  # noqa: E402
import cpf_financial  # noqa: E402
import score_cpf as S  # noqa: E402

FILES = [{"id": "main", "path": "/x/main.pdf", "role": "rfp", "pages": 90}]
P, R = dict(unit="%"), dict(unit="INR")


def d(n, u="days"):
    return {"n": n, "unit": u}


# (topic, app topic, (key value, app fields, text) of one version, the same of the other)
CASES = [
    ("emd_amount", "emd", ({"amount": 500000}, dict(number=500000, **R), "EMD of Rs. 5,00,000."), ({"amount": 600000}, dict(number=600000, **R), "EMD of Rs. 6,00,000.")),
    ("emd_exemption", "emd_exemption", ({"who": ["MSE"]}, dict(who=["MSE"]), "MSEs are exempted from EMD."), ({"who": ["MSE", "startup"]}, dict(who=["MSE", "startup"]), "MSEs and startups are exempted from EMD.")),
    ("emd_exemption", "emd_exemption", ({"allowed": "yes"}, dict(who=["MSE"]), "MSEs are exempted from EMD."), ({"allowed": "no"}, dict(who=["none"]), "No exemption from EMD is allowed.")),
    ("tender_fee", "tender_fee", ({"amount": 5000}, dict(number=5000, **R), "Tender fee Rs. 5000."), ({"amount": 10000}, dict(number=10000, **R), "Tender fee Rs. 10000.")),
    ("tender_fee", "tender_fee", ({"amount": 5000, "gst": "included"}, dict(number=5000, who=["included"], **R), "Fee Rs. 5000 including GST."), ({"amount": 5000, "gst": "extra"}, dict(number=5000, who=["extra"], **R), "Fee Rs. 5000 plus GST.")),
    ("ps_rate", "performance_security", ({"percent": 5}, dict(number=5, **P), "Security of 5%."), ({"percent": 10}, dict(number=10, **P), "Security of 10%.")),
    ("ps_timing", "security_timing", ({"within": d(12)}, dict(number=12, unit="days"), "Within 12 days."), ({"within": d(20)}, dict(number=20, unit="days"), "Within 20 days.")),
    ("ps_validity", "security_validity", ({"period": d(12, "months")}, dict(number=12, unit="months"), "Valid 12 months."), ({"period": d(18, "months")}, dict(number=18, unit="months"), "Valid 18 months.")),
    ("retention", "retention", ({"percent": 5}, dict(number=5, **P), "5% is retained."), ({"percent": 10}, dict(number=10, **P), "10% is retained.")),
    ("payment_milestones", "payment_milestone", ({"milestones": [{"percent": 20}]}, dict(number=20, **P), "20% on go-live."), ({"milestones": [{"percent": 30}]}, dict(number=30, **P), "30% on go-live.")),
    ("payment_period", "payment_period", ({"within": d(30)}, dict(number=30, unit="days"), "Paid in 30 days."), ({"within": d(60)}, dict(number=60, unit="days"), "Paid in 60 days.")),
    ("advance_payment", "advance_payment", ({"allowed": "yes"}, dict(who=["allowed"]), "An advance is paid."), ({"allowed": "no"}, dict(who=["not_allowed"]), "No advance is paid.")),
    ("ld_rate", "delay_damages", ({"percent": 0.5, "per": "week"}, dict(number=0.5, per="week", **P), "0.5% per week."), ({"percent": 0.5, "per": "day"}, dict(number=0.5, per="day", **P), "0.5% per day.")),
    ("ld_cap", "delay_damages", ({"percent": 10}, dict(number=0.5, per="week", cap=10, **P), "0.5% per week, max 10%."), ({"percent": 5}, dict(number=0.5, per="week", cap=5, **P), "0.5% per week, max 5%.")),
    ("sla_uptime", "sla_uptime", ({"percent": 99}, dict(number=99, **P), "Uptime 99%."), ({"percent": 99.5}, dict(number=99.5, **P), "Uptime 99.5%.")),
    ("sla_penalties", "sla_penalty", ({"penalties": [{"trigger": "x", "penalty": "2 %"}]}, dict(number=2, **P), "Penalty 2%."), ({"penalties": [{"trigger": "x", "penalty": "4 %"}]}, dict(number=4, **P), "Penalty 4%.")),
    ("sla_cap", "sla_penalty", ({"percent": 10}, dict(cap=10), "Penalty max 10%."), ({"percent": 20}, dict(cap=20), "Penalty max 20%.")),
    ("warranty", "warranty", ({"period": d(1, "years")}, dict(number=1, unit="years"), "Warranty 1 year."), ({"period": d(3, "years")}, dict(number=3, unit="years"), "Warranty 3 years.")),
    ("amc_support", "support_period", ({"period": d(2, "years")}, dict(number=2, unit="years"), "AMC of 2 years."), ({"period": d(4, "years")}, dict(number=4, unit="years"), "AMC of 4 years.")),
    ("contract_period", "contract_period", ({"period": d(3, "years")}, dict(number=3, unit="years"), "Contract of 3 years."), ({"period": d(5, "years")}, dict(number=5, unit="years"), "Contract of 5 years.")),
    ("contract_extension", "extension", ({"allowed": "yes"}, {}, "The contract may be extended by not more than two years."), ({"allowed": "no"}, {}, "The contract is not extended.")),
    ("termination_convenience", "termination_convenience", ({"notice": d(30)}, dict(number=30, unit="days"), "30 days notice."), ({"notice": d(90)}, dict(number=90, unit="days"), "90 days notice.")),
    ("termination_convenience", "termination_convenience", ({"allowed": "yes"}, {}, "The Board may terminate the contract by not less than 30 days notice, without assigning a reason."), ({"allowed": "no"}, {}, "The Board may not terminate the contract without cause.")),
    ("termination_default", "termination_default", ({"notice_or_cure": d(15)}, dict(number=15, unit="days"), "Cure in 15 days."), ({"notice_or_cure": d(30)}, dict(number=30, unit="days"), "Cure in 30 days.")),
    ("ip_ownership", "ip_ownership", ({"owner": "Rivertown Board"}, dict(who=["client_all"]), "All rights go to the Rivertown Board."), ({"owner": "bidder"}, dict(who=["bidder"]), "The bidder keeps all rights.")),
    ("source_code", "source_code", ({"handover": "yes"}, dict(who=["handover"]), "Source code is handed over."), ({"handover": "no"}, dict(who=["escrow"]), "Source code goes into escrow only.")),
    ("source_code", "source_code", ({"handover": "yes"}, dict(who=["handover"]), "Source code is handed over."), ({"handover": "no"}, {}, "The source code shall not be handed over.")),
    ("data_localisation", "data_location", ({"in_india": "yes"}, {}, "Data shall not be stored outside India."), ({"in_india": "no"}, {}, "Backups may be stored outside India.")),
    ("arbitration", "arbitration", ({"appointed_by": "client"}, dict(who=["client"]), "The client appoints the arbitrator."), ({"appointed_by": "mutual"}, dict(who=["mutual"]), "Both appoint the arbitrator.")),
    ("arbitration", "arbitration", ({"provided": "yes"}, {}, "Disputes go to arbitration."), ({"provided": "no"}, {}, "Arbitration shall not be applicable.")),
    ("jurisdiction", "jurisdiction", ({"courts": "Nagpur"}, {}, "Disputes go to the courts at Nagpur."), ({"courts": "Mumbai"}, {}, "Courts at Mumbai, alone.")),
    ("insurance", "insurance", ({"required": "yes"}, {}, "The bidder holds a cyber insurance."), ({"required": "no"}, {}, "Insurance is not required.")),
    ("integrity_pact", "integrity_pact", ({"required": "yes"}, {}, "The integrity pact is to be signed."), ({"required": "no"}, {}, "No integrity pact is asked.")),
    ("local_content", "local_content", ({"required": "yes"}, {}, "Local content of 50% is needed."), ({"required": "no"}, {}, "Make in India is not applicable.")),
    ("liability_cap", "liability", ({"percent": 100}, dict(number=100, **P), "Liability 100%."), ({"percent": 50}, dict(number=50, **P), "Liability 50%.")),
    ("price_basis", "price_basis", ({"bases": ["lump sum"]}, {}, "Prices are quoted as a lump sum."), ({"bases": ["per branch"]}, {}, "Prices are quoted per branch.")),
    ("tax_basis", "tax_basis", ({"gst": "inclusive"}, dict(who=["included"]), "Inclusive of GST."), ({"gst": "exclusive"}, dict(who=["excluded"]), "Exclusive of GST.")),
    ("price_validity", "bid_validity", ({"period": d(90)}, dict(number=90, unit="days"), "Valid 90 days."), ({"period": d(180)}, dict(number=180, unit="days"), "Valid 180 days.")),
    ("price_escalation", "firm_price", ({"firm": "yes"}, {}, "Rates shall not be subject to escalation."), ({"firm": "no"}, {}, "Price escalation of 5% a year is allowed.")),
    ("evaluation_method", "award_rule", ({"method": "L1"}, dict(who=["L1"]), "Lowest price (L1) wins."), ({"method": "QCBS"}, dict(who=["QCBS"]), "QCBS decides.")),
    ("evaluation_method", "award_rule", ({"technical_weight": 70, "financial_weight": 30}, dict(number=70, who=["QCBS"], **P), "QCBS 70:30."), ({"technical_weight": 80, "financial_weight": 20}, dict(number=80, who=["QCBS"], **P), "QCBS 80:20.")),
    ("evaluation_formula", "price_formula", ({"formula": "Fmin / F"}, {}, "Score = Fmin / F x 100"), ({"formula": "F / Fmin"}, {}, "Score = 100 x F by Fmin")),
    ("evaluated_total", "evaluated_part", ({"included": "Part A"}, dict(who=["part"]), "Only Part A counts."), ({"included": "all"}, dict(who=["all"]), "All prices count.")),
    ("reverse_auction", "reverse_auction", ({"used": "yes"}, {}, "A reverse auction follows."), ({"used": "no"}, {}, "Reverse auction shall not be conducted.")),
]
IDS = [f"{t}-{'-'.join(a[0])}-{n}" for n, (t, _, a, _b) in enumerate(CASES)]
WORDS = {"evaluation_formula", "evaluated_total"}  # wording only: nothing under check


def _score(topic, app_topic, entry_value, versions, shown, flag=True, method=None):
    fin = topic in S.PRICE_RULES
    block, module = ("price_rules", cpf_financial) if fin else ("commercial_terms", cpf_commercial)
    pages = {0: 3, 1: 9}
    evidence = [{"says": t, "value": v, "evidence": [{"file": "main", "page": pages[n]}]} for n, (v, _f, t) in enumerate(versions)]
    entry = {"topic": topic, "kind": "k", "status": "stated", "value": entry_value, "check": [] if topic in WORDS else list(entry_value), "says": "", "evidence": evidence[0]["evidence"], "variants": [], "sure": True,
             "conflict": len(versions) > 1, "versions": evidence if len(versions) > 1 else []}
    rows = [{"id": f"X-{n}", "topic": app_topic, "text": versions[n][2], "file": "main.pdf", "page": pages[n], **versions[n][1]} for n in shown]
    got = {"commercial_terms": [], "price_rules": [], "price_schedule": [], block: rows, "block_status": {b: {"state": "found", "complete": True} for b in ("commercial_terms", "price_rules", "price_schedule")},
           "evaluation_method": method or {}, "findings": [{"kind": "conflict", "topic": app_topic, "rows": ["X-0", "X-1"], **({"side": "cap"} if topic in S.CAPS else {})}] if flag else []}
    return module.score({"files": FILES, "commercial_terms": [], "price_rules": [], "price_lines": [], block: [entry]}, got)["rows"][0]


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_a_contradiction_both_sides_right_one_side_wrong(case):
    topic, app_topic, a, b = case
    full = _score(topic, app_topic, a[0], [a, b], (0, 1))
    assert full["right"], full
    for shown, flag in (((0,), True), ((1,), True), ((), True), ((0, 1), False)):
        assert not _score(topic, app_topic, a[0], [a, b], shown, flag)["right"], (shown, flag)


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_an_ordinary_row_right_answer_right_other_answer_wrong(case):
    topic, app_topic, a, b = case
    for one, other in ((a, b), (b, a)):
        em = {"type": one[0].get("method") or "QCBS", "technical_weight": one[0].get("technical_weight"), "commercial_weight": one[0].get("financial_weight")}
        wrong = {"type": other[0].get("method") or "QCBS", "technical_weight": other[0].get("technical_weight"), "commercial_weight": other[0].get("financial_weight")}
        got = _score(topic, app_topic, one[0], [one], (0,), False, em)
        assert got["right"], got
        assert not _score(topic, app_topic, one[0], [one], (), False)["right"]
        if topic not in WORDS:  # the same page, but the app shows what the other version says
            assert not _score(topic, app_topic, one[0], [(one[0], other[1], other[2])], (0,), False, wrong)["right"], one


def test_the_price_form():
    for state, where in (("found", "in_document"), ("separate_file", "separate_file"), ("separate_file", "portal_form")):
        entry = {"topic": "boq_file", "kind": "k", "status": "stated", "value": {"where": where}, "check": ["where"], "evidence": [{"file": "main", "page": 3}], "conflict": False, "versions": []}
        got = {"price_rules": [{"id": "X", "topic": "separate_price_file", "text": "in a separate file", "file": "main.pdf", "page": 3}], "block_status": {"price_rules": {"state": "found"}, "price_schedule": {"state": state}}}
        say = lambda e: cpf_financial.score({"files": FILES, "price_rules": [e], "price_lines": []}, got)["rows"][0]["right"]  # noqa: E731
        assert say(entry) and not say({**entry, "value": {"where": "in_document" if where != "in_document" else "separate_file"}})


def test_every_topic_of_the_format_is_swept():
    assert {c[0] for c in CASES} | {"boq_file"} == set(S.WHERE)


def test_words():
    assert [S.norm(x) for x in ("Nagpur.", "99.5 %", "Rs. 5,000.", "U.P.", "3.", "a.5")] == ["nagpur", "99.5 %", "rs 5 000", "u p", "3", "a 5"]
