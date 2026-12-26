"""No text beside a closed kind states or implies the app's answer on the Eligibility and Technical tabs (DECISIONS 13 and 27)."""
from __future__ import annotations

import ast
import copy
import itertools
import json
import os
import re
import time
from collections import Counter
from pathlib import Path

import pytest

from backend.app import evidence_check, technical_check
from backend.app.kind_gate import gate, kinds, wording

APP = Path(evidence_check.__file__).parent
# written apart from the code's own list: plain words a reader would take for an answer
ANSWER = re.compile(r"\bmeets\b|not met|don.t meet|\bfail|qualifies|qualifying|\beligible|shortfall|short (?:of|by)|\bbelow\b(?!\. Please)|insufficient|not enough|reclassified|if the tender allows|partially|\bproven\b|\d+ of \d+|satisf|complies|compliant", re.I)
# company data, on this machine only: stored runs of the live server (fa6284e)
LIVE = Path(os.environ.get("LIVE_OLD_RUNS", "/home/ubuntu/work/live_old_runs.gtvs"))
RUNS = sorted(LIVE.glob("*/evidence/runs/*/verdicts.json")) if LIVE.is_dir() else []
KEEP = ["CA certificate for FY 2022-23 to 2024-25", "get the signed copy of B4-063 Completion Certificate.pdf", "if such work exists, add its work order and completion certificate to PMS",
        "Director/HR certificate listing the qualified staff with their institutes", "the same paper dated on or before the bid date", "bidder self-declaration/affidavit required",
        "ask the authority whether one of the years is due", "complete the submission formality: Consortium Restriction", "ISO 27001 certificate whose scope covers 'software development', if held"]
JUDGED = ["a Udyam certificate showing a class the row accepts, if the bidder was reclassified", "a consortium partner registered in Kerala, if the tender allows", "work orders and completion certificates of further qualifying projects, if any",
          "a later CA certificate that reaches 10 crore; the present one is short by 2 crore", "you don't meet the turnover", "this certificate fails the condition", "VGIL qualifies with these papers", "completion certificates: not enough",
          "certificates for 1 of 3 projects", "a larger work order than the one on file", "CMMI Level 5 certificate instead of the Level 3 certificate", "an ISO certificate with a wider scope", "a second completion certificate", "a work order of higher value", "the right certificate", "something nobody has thought of yet"]


def row(verdict="Does Not Meet", **kw):
    part = {"part": "Turnover", "check_type": "turnover", "verdict": verdict, "explanation": "x", "gaps": [], "fixable": [], "actions": [], "evidence_ids": ["E1"]}
    return {"id": "PQ-1", "title": "Annual turnover", "verdict": verdict, "basis": "evidence", "check_types": ["turnover"], "explanation": "x", "gaps": [], "fixable": [], "actions": [],
            "evidence": [{"id": "E1", "file_name": "CA.pdf", "page": 1, "quote": "8 Cr", "fact": "8 crore"}], "parts": [part], **kw}


def shape(r, ok=frozenset()):
    return evidence_check._shape_criterion(gate.gate_pq_row(r, set(ok)))


def advice(s):
    """What the tab lists under 'What is missing', 'What to do' and the hint."""
    return [s.get("hint") or "", *s["gaps"], *s["fixable"], *s["actions"], *(t for p in s["parts"] for k in ("gaps", "fixable", "actions") for t in p[k])]


@pytest.mark.parametrize("text", KEEP)
@pytest.mark.parametrize("place", ["fixable", "actions"])
def test_a_plain_request_stays_where_it_stood(text, place):
    assert shape(row(**{place: [text]}))[place] == [text]


@pytest.mark.parametrize("text", JUDGED)
@pytest.mark.parametrize("verdict", ["Meets", "Partially Meets", "Does Not Meet"])
def test_a_text_that_gives_the_answer_away_becomes_a_plain_request(text, verdict):
    for r in (row(verdict, fixable=[text]), row(verdict, actions=[text])):
        s = shape(r)
        assert s["fixable"] + s["actions"] == ["a paper that shows: Annual turnover"]
    r = row(verdict)
    r["parts"][0].update(fixable=[text], actions=[text])
    s = shape(r)
    assert s["fixable"] == ["a paper that shows: Annual turnover"] and s["parts"][0]["fixable"] == s["parts"][0]["actions"] == []


def test_a_useful_text_stays_beside_one_that_is_left_out():
    s = shape(row(fixable=[KEEP[0], JUDGED[0]], gaps=["net worth for FY 2024-25 not in PMS", "number of projects: 1 of 3"]))
    assert s["fixable"] == [KEEP[0]] and s["gaps"] == ["net worth for FY 2024-25 not in PMS", wording.OPEN_GAP]


@pytest.mark.parametrize("gap", ["experience of more than 5 years not in PMS", "a certificate for more than 500 employees not found", "number of projects: 1 of 3", "number of projects: ₹640.50 of ₹1,000.00 lakh shown", "the row prints ₹50 Cr, the turnover shown is ₹48.20 Cr", "₹6.40 Cr / ₹10 Cr shown", "average ₹400.00 lakh < ₹500.00 lakh (FY 2023-24)"])
def test_a_gap_never_disappears(gap):
    r = row(gaps=[gap, gap])
    r["parts"][0]["gaps"] = [gap]
    s = shape(r)
    assert s["gaps"] == s["parts"][0]["gaps"] == [wording.OPEN_GAP]


@pytest.mark.parametrize("gap", ["ISO 27001 certificate does not meet the scope", "CMMI Level 3 certificate instead of Level 5", "GST registration of 2019 is too young",
                                 "certificate valid until 31.03.2025 only", "staff E3: not counted, as the role itself is not shown"])
def test_a_stub_never_says_that_a_paper_we_have_is_missing(gap):
    """Review R1 of the second deploy: only a sentence that judged by the asked figure alone keeps its shortened form."""
    assert wording.missing([gap]) == [wording.OPEN_GAP]


def test_an_open_kind_speaks_freely_and_nothing_else_of_the_row_changes():
    r = row(fixable=[JUDGED[0]], gaps=["number of projects: 1 of 3"])
    assert shape(r, {"turnover"})["fixable"] == [JUDGED[0]] and shape(r, {"turnover"})["gaps"] == ["number of projects: 1 of 3"]
    plain = row(fixable=[KEEP[0]])
    gated = gate.gate_pq_row(plain, set())
    before = copy.deepcopy(gated)
    evidence_check._shape_criterion(gated)
    assert gated == before  # the stored run is never written to


@pytest.mark.parametrize("line, shown", [("All parts found, please confirm.", None), ("Not found: ISO 27001.", None), ("Papers found; not confirmed by the second check: 'in India'. Please look at these.", None),
                                         ("Could not be checked for a technical reason, run this row again.", None), ("Open point: the turnover is short by 2 crore. Please check.", wording.OPEN_HINT), ("Not found: 1 of 3 projects.", wording.OPEN_HINT), ("Open point: number of projects: ₹640.50 of ₹1,000.00 lakh shown. Please check.", wording.OPEN_HINT)])
def test_hints(line, shown):
    assert wording.hint_line(line) == (shown or line)


def test_technical_rows():
    r = {"id": "TQ-1", "title": "Past projects", "covered": True, "verdict": "Unable to Verify", "person_decides": True, "kinds_not_passed": ["past_work"], "max_marks": 10, "to_get": [JUDGED[2]], "to_confirm": ["2 of 3 projects shown", "which project the bid uses"],
         "units": [{"unit": "ERP for A", "status": "possible", "to_get": JUDGED[3]}, {"unit": "ERP for B", "status": "possible", "to_get": "a completion certificate of ERP for B"}]}
    s = technical_check.shape_row(r)
    assert s["to_get"] == ["a paper that shows: Past projects"] and s["to_confirm"] == ["which project the bid uses", wording.OPEN_GAP_NO_PAPERS]  # no paper on the row (D3)
    with_paper = technical_check.shape_row({**r, "evidence": [{"id": "E1", "file_name": "WO.pdf", "page": 1, "quote": "work order"}]})
    assert with_paper["to_confirm"] == ["which project the bid uses", wording.OPEN_GAP]
    assert [u["to_get"] for u in s["units"]] == ["a paper that shows: ERP for A", "a completion certificate of ERP for B"]
    assert technical_check.shape_row({**r, "kinds_not_passed": [], "person_decides": False})["to_get"] == [JUDGED[2]]


def matcher_texts():
    """Every text the matcher's code can write as a gap, a fix, an action or 'to get', with X for what is filled in."""
    found, names = set(), {"gaps", "fixable", "actions", "to_get", "each_gaps", "template_gaps"}

    def collect(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.add(node.value)
        elif isinstance(node, ast.JoinedStr):
            found.add("".join(v.value if isinstance(v, ast.Constant) else "X" for v in node.values))
        else:
            for child in ast.iter_child_nodes(node):
                collect(child)
    for path in [*(APP / "qualify").glob("*.py"), *(APP / "qualify_tq").glob("*.py")]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.keyword) and node.arg in names:
                collect(node.value)
            elif isinstance(node, ast.Dict):
                for k, v in zip(node.keys, node.values):
                    if isinstance(k, ast.Constant) and k.value in names:
                        collect(v)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("append", "extend") and any(n in ast.unparse(node.func.value) for n in names):
                for a in node.args:
                    collect(a)
            elif isinstance(node, ast.Assign) and any(n in ast.unparse(t) for t in node.targets for n in names):
                collect(node.value)
    return sorted(t for t in found if len(t.split()) >= 2)


def test_nothing_the_matcher_can_write_comes_through_as_an_answer():
    texts, kept = matcher_texts(), 0
    assert len(texts) > 200
    for text in texts:
        for place in ("fixable", "actions", "gaps"):
            s = shape(row(**{place: [text]}))
            assert not any(ANSWER.search(t) for t in advice(s)), text
            kept += text in s[place]
    assert kept > 200  # and it does not wash everything away


@pytest.mark.skipif(not RUNS, reason="the stored live runs are on the build machine only")
@pytest.mark.parametrize("path", RUNS, ids=lambda p: p.parts[-5][:8])
@pytest.mark.parametrize("stored", ["as fa6284e stored it", "as 52f36a3 stores it"])
def test_real_stored_runs(path, stored, monkeypatch, tmp_path):
    settings = tmp_path / "gate.json"
    settings.write_text(json.dumps({"show_hints": True, "kinds": {k: {"eligibility": "x", "technical": "x"} for k in kinds.KINDS}}))
    monkeypatch.setenv("KIND_GATE_SETTINGS", str(settings))
    data = json.loads(path.read_text(encoding="utf-8"))
    bytes_before = path.read_bytes()
    if stored == "as 52f36a3 stores it":
        data = gate.gate_pq(data)
    rows = [(c, evidence_check._shape_criterion(c, "kind_gate" not in data)) for c in gate.at_reading(data)["criteria"]]
    assert len(rows) >= 13
    for c, s in rows:
        said = [t for k in ("fixable", "actions") for t in c.get(k) or []]
        assert not any(ANSWER.search(t) for t in advice(s)), c["id"]
        assert bool(said) == bool(s["fixable"] + s["actions"]), c["id"]  # what to do never disappears
        assert s["evidence"] or not c.get("evidence")
    assert path.read_bytes() == bytes_before


# ---------------------------------------------------------------- what was found: the figure, never the comparison

COMPARED = re.compile(r">=|<=|≥|≤|\b(?:above|below|minimum|required|asked|allowed|shortfall|reaches|enough|meets)\b|\bagainst\s+(?:₹\s*)?\d", re.I)


@pytest.mark.parametrize("text, shown", [
    ("average ₹12,122.13 lakh >= ₹500.00 lakh (2023-24: ₹6,146.39 lakh, 2024-25: ₹12,014.35 lakh); one CA certificate covers the exact window", "average ₹12,122.13 lakh (2023-24: ₹6,146.39 lakh, 2024-25: ₹12,014.35 lakh); one CA certificate"),
    ("incorporated 1997-09-12: 29.3 years on the reference date (bid date) 2027-01-11 (>= 3)", "incorporated 1997-09-12: 29.3 years on the reference date (bid date) 2027-01-11"),
    ("Public Limited Company, registered under the Companies Act (allowed: Company)", "Public Limited Company, registered under the Companies Act"),
    ("office found in Maharashtra, not in the required area", "office found in Maharashtra"),
    ("total net profit after tax ₹12.30 Cr, ₹5.00 Cr asked: FY 2024-25", "total net profit after tax ₹12.30 Cr: FY 2024-25"),
    ("payroll proof shows 102 against 250 required (tender p.8)", "payroll proof shows 102"),
    ("CMMI level 5 (>= 3), valid until 2029-09-16", "CMMI level 5, valid until 2029-09-16"),
    ("net worth 6 Cr is below 10 Cr", "net worth 6 Cr"), ("average 12 Cr against 10 Cr", "average 12 Cr"), ("102 members against 484 people on the PMS staff register", "102 members"),
    ("no year reaches ₹500 lakh (2023-24: ₹400 lakh)", ""), ("net worth not above the minimum in FY 2023-24; one certificate dated 2026-08-07", "one certificate dated 2026-08-07"),
    # review of 5737959, W2: the tender's figure must never stand in the place of ours
    ("average Rs. 12,122 lakh >= Rs. 500 lakh", "average Rs. 12,122 lakh"), ("audited balance sheet shows profit of ₹3.1 Cr against ₹2.9 Cr in FY 2023-24", "audited balance sheet shows profit of ₹3.1 Cr"),
    ("Turnover for FY 2023-24 is Rs. 61.46 crore. Turnover for FY 2024-25 is Rs. 120.14 crore.", "Turnover for FY 2023-24 is Rs. 61.46 crore. Turnover for FY 2024-25 is Rs. 120.14 crore."),
    # W3: comparisons without a figure
    ("office found in Nagpur, not in Tamil Nadu", "office found in Nagpur"), ("the registered office is at '12 MG Road, Nagpur', not in Tamil Nadu", "the registered office is at '12 MG Road, Nagpur'"),
    ("the GST certificate gives Nagpur, not Chennai", "the GST certificate gives Nagpur"), ("registered in Maharashtra (CIN state code MH), not in Kerala", "registered in Maharashtra (CIN state code MH)"),
    ("Public Limited Company is not among the permitted entity types (LLP, Trust)", "Public Limited Company"), ("ISO 27001 certificate expired on 2026-02-01, before the bid date 2027-01-11", "ISO 27001 certificate expired on 2026-02-01"),
    ("CMMI level 5 certificate in PMS is dated 2027-02-01, after the bid date 2027-01-11", "CMMI level 5 certificate in PMS is dated 2027-02-01"), ("latest quote-backed date 2015-03-01 is before the look-back start 2020-01-11", "latest quote-backed date 2015-03-01"),
    # other wordings
    ("₹121 Cr, limit ₹5 Cr", "₹121 Cr"), ("₹121 Cr (tender asks ₹5 Cr)", "₹121 Cr"), ("₹6 Cr higher than ₹5 Cr", "₹6 Cr"), ("₹6 Cr>₹5 Cr", "₹6 Cr"), ("average ₹121 Cr => ₹5 Cr", "average ₹121 Cr"), ("turnover ₹3 Cr = 60% of ₹5 Cr", "turnover ₹3 Cr"),
    ("Total value: ₹1,240.50 lakh over 3 project(s) that count, ₹1,000.00 lakh asked.", "Total value: ₹1,240.50 lakh over 3 project(s)."), ("net worth ₹8,412.55 lakh, ₹1,000.00 lakh asked", "net worth ₹8,412.55 lakh"),
    ("Turnover of ₹12,122.13 lakh accepted by the auditor", ""), ("EMD ₹1,00,000 asked", ""), ("₹12,122.13 lakh over FY 2023-24 to 2025-26", "₹12,122.13 lakh over FY 2023-24 to 2025-26"),
    ("turnover USD 3.1 million against USD 2.9 million", "turnover USD 3.1 million"), ("12.5 Cr.; 7.5 Cr. required", "12.5 Cr"), ("₹6 Cr compared with ₹5 Cr", "₹6 Cr"), ("₹3 Cr for a requirement of ₹5 Cr", "₹3 Cr"), ("₹3 Cr out of ₹5 Cr", "₹3 Cr"), ("₹3 Cr / ₹5 Cr", "₹3 Cr"),
    ("number of projects: ₹640.50 of ₹1,000.00 lakh shown", "number of projects: ₹640.50"), ("the row prints ₹50 Cr, the turnover shown is ₹48.20 Cr", ""), ("Rs 9 Cr. Required: Rs 9.5 Cr.", "Rs 9 Cr."),
    ("the PMS staff register records degrees but not the institute", ""),
    ("3/5 projects", ""), ("CMMI Level 3 instead of Level 5", "CMMI Level 3"), ("all three years are profitable, so the condition holds", ""), ("₹121 Cr, ₹116 Cr over the limit", "₹121 Cr"), ("3 projects, 2 needed", "3 projects"),
    # facts of a paper that only sound like a comparison
    ("page 3 of 12 shows ₹61.46 Cr", "page 3 of 12 shows ₹61.46 Cr"), ("work order for the Required Services module, ₹2 Cr", "work order for the Required Services module, ₹2 Cr"), ("Minimum Wages registration no. 123", "Minimum Wages registration no. 123"),
    ("work order of ₹4.2 Cr for Dept. of IT, completed 2023", "work order of ₹4.2 Cr for Dept. of IT, completed 2023"), ("'Valid until' = 2027-05-12", "'Valid until' = 2027-05-12"),
    ("registered under GST, GSTIN 27AAACV5098G1Z1, valid from 01/07/2017", "registered under GST, GSTIN 27AAACV5098G1Z1, valid from 01/07/2017"),
])
def test_only_the_figure_found_stays(text, shown):
    assert wording.found(text) == shown


_NUMBER = re.compile(r"\d(?:[\d,]*\d)?(?:\.\d+)?")
_LIMITS = re.compile(r"(?:>=|<=|=>|≥|≤|>|<|\bagainst|\bthan|\binstead\s+of|\blimit|\basks|\bat\s+least)\s*(?:₹|Rs\.?)?\s*(\d(?:[\d,]*\d)?(?:\.\d+)?)")


def assert_figures(text):
    """Every figure that stays is a whole figure of the text, at most as often as there, and never the one that followed the comparison."""
    before, after = Counter(_NUMBER.findall(text)), Counter(_NUMBER.findall(wording.found(text)))
    assert not after - before, (text, wording.found(text))
    assert not after - (before - Counter(_LIMITS.findall(text))), (text, wording.found(text))


@pytest.mark.parametrize("sign", [">=", "<=", "=>", "≥", ">", "<", "against", "is higher than", "is below", "vs", "instead of", ", limit", "versus the"])
@pytest.mark.parametrize("ours, limit", [("₹3.1 Cr", "₹2.9 Cr"), ("Rs. 12,122.13 lakh", "Rs. 500.00 lakh"), ("Rs 61.46 crore", "Rs 12.5 crore"), ("INR 4,20,000", "INR 9,99,999"), ("29.3 years", "7.5 years"), ("412 employees", "250 employees")])
def test_the_figure_that_stays_is_ours_whatever_the_comparison(sign, ours, limit):
    for text in (f"average {ours} {sign} {limit}", f"average {ours} {sign} {limit} in FY 2023-24.", f"Shown by M/s. Rao & Co. {ours} {sign} {limit}; order no. 77"):
        got = wording.found(text)
        assert ours in got and _NUMBER.search(limit).group() not in _NUMBER.findall(got), (text, got)


def matcher_sentences(figures):
    """Every sentence the matcher builds, with figures in the places of the variables."""
    for path in sorted((APP / "qualify").glob("*.py")) + sorted((APP / "qualify_tq").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.JoinedStr):
                n = itertools.count()
                yield "".join(v.value if isinstance(v, ast.Constant) else figures[next(n) % len(figures)] for v in node.values)


@pytest.mark.parametrize("figures", [["11,101.11", "22,202.22", "33,303.33", "44,404.44", "55,505.55"], ["\u20b91,240.50 lakh", "\u20b91,000.00 lakh", "\u20b98,412.55 lakh"], ["Rs. 1,00,000", "Rs. 2,50,000"], ["12.5", "7.5", "3.25"]])
def test_no_sentence_of_the_matcher_shows_a_piece_of_a_figure(figures):
    texts = list(matcher_sentences(figures))
    assert len(texts) > 800
    for t in texts:
        before, after = Counter(_NUMBER.findall(t)), Counter(_NUMBER.findall(wording.found(t)))
        assert not after - before, (t, wording.found(t))


_TWO_FIGURES = re.compile(r"\u20b9[\d,.]+\d(?: lakh)?\s*(?:of|/|out of|>=|<=|\u2265|\u2264|<|>|against|vs)\s*(?:the\s+)?\u20b9[\d,.]+\d")


def test_no_gap_step_or_hint_of_the_matcher_holds_an_amount_beside_the_limit():
    texts = list(matcher_sentences(["\u20b9640.50 lakh", "\u20b91,000.00 lakh", "\u20b98,412.55 lakh"]))
    for t in (t for t in texts if "(?P<" not in t):  # a pattern of the code is no sentence
        for got in (*wording.missing([t]), *wording.to_do([t], "x"), wording.hint_line(f"Open point: {t}. Please check."), wording.found(t)):
            assert not _TWO_FIGURES.search(got) and "the row prints" not in got, (t, got)


def test_a_long_text_is_quick():
    started = time.monotonic()
    for t in ("Rs. " * 4000, "a, " * 6000, "((" * 3000, "\u20b91," * 4000, "3 of 5 " * 3000):
        wording.found(t)
    assert time.monotonic() - started < 2


def test_the_line_and_the_parts_of_a_closed_row_hold_the_figure_and_not_the_limit():
    r = row("Meets", review_reasons=["payroll proof shows 102 against 250 required"])
    r["parts"][0].update(part="Average turnover >= ₹500 lakh, FY 2023-24", explanation="average ₹12,122.13 lakh >= ₹500.00 lakh")
    r["evidence"][0]["fact"] = "average 12,122 lakh, above the minimum"
    s = shape(r)
    assert s["explanation"].endswith("What was found: Average turnover, FY 2023-24: average ₹12,122.13 lakh") and s["explanation"].startswith("A person decides")
    assert s["parts"][0]["explanation"] == "average ₹12,122.13 lakh" and s["evidence"][0]["fact"] == "average 12,122 lakh" and s["evidence"][0]["quote"] == "8 Cr"
    assert "250" not in " ".join(s["review_reasons"])
    assert ">=" in shape(r, {"turnover"})["parts"][0]["explanation"]  # an open kind


def test_a_row_of_which_nothing_is_left_points_to_the_papers():
    r = row()
    r["parts"][0]["explanation"] = "no year reaches the minimum"
    s = shape(r)
    assert s["explanation"].endswith("What was found: see the papers found.") and s["parts"][0]["explanation"] == wording.SEE_PAPERS


def test_technical_rows_hold_no_comparison():
    r = {"id": "TQ-1", "title": "Turnover", "covered": True, "verdict": "Unable to Verify", "person_decides": True, "kinds_not_passed": ["turnover"], "max_marks": 10, "summary": "average ₹12 Cr >= ₹5 Cr", "basis": "12 years (>= 5)",
         "needs_review": ["A person decides: the app may not yet decide this kind of condition.", "3 of 5 projects shown"], "units": [{"unit": "A", "status": "possible", "why": ["value ₹3 Cr is below ₹5 Cr", "order of 2024"]}], "evidence": [{"id": "E", "fact": "₹12 Cr, above the minimum"}]}
    s = technical_check.shape_row(r)
    assert (s["summary"], s["basis"], s["units"][0]["why"], s["evidence"][0]["fact"]) == ("average ₹12 Cr", "12 years", ["value ₹3 Cr", "order of 2024"], "₹12 Cr") and len(s["needs_review"]) == 1
    assert technical_check.shape_row({**r, "kinds_not_passed": [], "person_decides": False})["summary"] == "average ₹12 Cr >= ₹5 Cr"


def test_no_explanation_the_matcher_can_write_keeps_a_comparison():
    texts = set()
    for name in ("rules.py", "checks.py", "experience.py", "services.py", "own_paper.py"):
        for node in ast.walk(ast.parse((APP / "qualify" / name).read_text(encoding="utf-8"))):
            if isinstance(node, ast.JoinedStr):
                texts.add("".join(v.value if isinstance(v, ast.Constant) else "12" for v in node.values))
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and 3 <= len(node.value.split()) <= 60:
                texts.add(node.value)
    assert len(texts) > 500
    for t in texts:
        got = wording.found(t)
        assert not COMPARED.search(got), t
        assert_figures(t)


@pytest.mark.skipif(not RUNS, reason="the stored live runs are on the build machine only")
@pytest.mark.parametrize("path", RUNS, ids=lambda p: p.parts[-5][:8])
def test_real_stored_runs_show_figures_and_no_comparison(path):
    rows = {c["id"]: evidence_check._shape_criterion(c, True) for c in gate.at_reading(json.loads(path.read_text(encoding="utf-8")))["criteria"]}
    for cid, s in rows.items():
        if s["basis"] == "declaration":
            continue
        line = s["explanation"].split("What was found:", 1)[-1]
        for p in s["parts"]:  # the name of a part is the tender's own condition
            line = line.replace(str(p["part"]), "")
        texts = [line, *(p["explanation"] for p in s["parts"]), *(e["fact"] or "" for e in s["evidence"])]
        assert not any(COMPARED.search(t) for t in texts), (cid, texts)
    for c in json.loads(path.read_text(encoding="utf-8"))["criteria"]:
        for t in [*(p.get("explanation") for p in c.get("parts") or []), *(e.get("fact") for e in c.get("evidence") or [])]:
            assert_figures(str(t or ""))
    assert "₹12,122.13 lakh" in rows["PQ-5"]["explanation"] and "500.00" not in rows["PQ-5"]["explanation"]
    assert "29.3 years" in rows["PQ-1"]["explanation"] and "Maharashtra" in " ".join(s["explanation"] for s in rows.values()) or "PQ-H32" not in rows
