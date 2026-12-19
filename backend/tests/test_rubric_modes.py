"""Bake-off options: first-call thinking, sectioned mode (merge, per-section retries, ceiling 6) and gap repair.
All HTTP is mocked."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from backend.app import rubric_cli, settings as settings_module
from backend.app.rubric import pipeline
from backend.app.rubric.extract import (MAX_SECTIONED_CALLS, SECTION_INSTRUCTIONS, RubricError, build_context,
                                        build_section_contexts, extract_rubric, merge_sections)
from backend.app.rubric.normalise import normalise
from backend.app.rubric.repair import apply_section, find_gaps, numbered_runs, validation_gaps
from backend.app.rubric.validate import Page, Sources, validate
from rubric_helpers import (Recorder, amendment_paths, amendments, base_pages, bihar_like_pdf, completion,
                            make_settings, run_files)

RUN1 = json.loads(run_files("1-gemma-nothink")[0])
RUN2 = json.loads(run_files("2-gemma-think")[0])
DETAILS = {k: RUN1[k] for k in ("tender_meta", "evaluation_method", "corrigenda_changes")}
DETAILS["ambiguities"] = [{"page": "p.11", "quote": "at least seventy (75) marks", "issue": "70 vs 75"}]
PQ = {"pq_criteria": RUN1["pq_criteria"], "ambiguities": [{"page": "p.11", "quote": "At least  SEVENTY (75) marks"}]}
TQ = {"tq_criteria": RUN1["tq_criteria"], "tender_meta": {"title": "must be ignored"}}


def _section_of(body: dict) -> str:
    user = body["messages"][1]["content"]
    for section, instr in SECTION_INSTRUCTIONS.items():
        if instr in user:
            return section
    return "all"


def _sectioned(script, cfg=None):
    cfg = cfg or make_settings(rubric_mode="sectioned")
    rec = Recorder(script)
    with rec.gateway(cfg) as gw:
        try:
            ex = extract_rubric(gw, build_context(base_pages(), amendments(), cfg), cfg,
                                build_section_contexts(base_pages(), amendments(), cfg))
        except RubricError as error:
            return rec, None, error
    return rec, ex, None


def by_section(answers: dict[str, list]):
    """Answer each section's calls in order from answers[section]."""
    def script(body, _i):
        return answers[_section_of(body)].pop(0)
    return script


def test_settings_and_env_for_the_options(monkeypatch):
    s = settings_module.Settings.from_env()
    # defaults = the round-1 benchmark winner: sectioned, thinking off, no repair; tq page images on
    assert (s.rubric_first_think, s.rubric_mode, s.rubric_repair, s.rubric_tq_images) == (False, "sectioned", False, True)
    monkeypatch.setenv("RUBRIC_FIRST_THINK", "on")
    monkeypatch.setenv("RUBRIC_MODE", "single")
    monkeypatch.setenv("RUBRIC_REPAIR", "on")
    monkeypatch.setenv("RUBRIC_TQ_IMAGES", "off")
    s = settings_module.Settings.from_env()
    assert (s.rubric_first_think, s.rubric_mode, s.rubric_repair, s.rubric_tq_images) == (True, "single", True, False)
    monkeypatch.setenv("RUBRIC_MODE", "chunked")
    with pytest.raises(ValueError, match="RUBRIC_MODE"):
        settings_module.Settings.from_env()


def test_first_think_off_keeps_the_retry_policy():
    cfg = make_settings(rubric_first_think=False)
    rec = Recorder([completion("", "", "length"), completion(json.dumps(RUN1))])
    with rec.gateway(cfg) as gw:
        ex = extract_rubric(gw, build_context(base_pages(), amendments(), cfg), cfg)
    assert [(r["think"], r["max_tokens"]) for r in rec.requests] == [(False, 14000), (False, 12000)]
    assert rec.requests[0]["chat_template_kwargs"] == {"enable_thinking": False}
    assert [c["section"] for c in ex.calls] == ["all", "all"] and ex.session.ceiling == 3


def test_sectioned_mode_makes_three_focused_calls_and_merges_only_each_sections_keys():
    rec, ex, err = _sectioned(by_section({"details": [completion(json.dumps(DETAILS))],
                                          "pq": [completion(json.dumps(PQ))], "tq": [completion(json.dumps(TQ))]}))
    assert err is None and len(rec.requests) == 3
    assert [_section_of(b) for b in rec.requests] == ["details", "pq", "tq"]
    assert [c["section"] for c in ex.calls] == ["details", "pq", "tq"]
    assert all(r["think"] is True and r["max_tokens"] == 14000 for r in rec.requests)
    r = ex.rubric
    assert r["tender_meta"]["title"] != "must be ignored"  # the tq call's stray tender_meta is not merged
    assert len(r["pq_criteria"]) == 10 and len(r["tq_criteria"]) == 7
    assert len(r["ambiguities"]) == 1  # pooled across sections, same quote once
    assert ex.problem == "" and ex.session.ceiling == MAX_SECTIONED_CALLS
    assert set(ex.raw_first) == {"tender_meta", "evaluation_method", "corrigenda_changes", "ambiguities",
                                 "pq_criteria", "tq_criteria"}


def test_merge_sections_ignores_failed_sections():
    merged = merge_sections({"details": None, "pq": PQ, "tq": None})
    assert set(merged) == {"pq_criteria", "ambiguities"}


def test_sectioned_fallback_is_per_section():
    rec, ex, err = _sectioned(by_section({
        "details": [completion("", "thinking\n" * 5, "length"), completion(json.dumps(DETAILS))],
        "pq": [completion(json.dumps(PQ))], "tq": [completion(json.dumps(TQ))]}))
    assert err is None and len(rec.requests) == 4
    assert [(c["section"], c["purpose"], c["think"]) for c in ex.calls] == [
        ("details", "rubric_extract", True), ("details", "rubric_retry_thinking_off", False),
        ("pq", "rubric_extract", True), ("tq", "rubric_extract", True)]


def test_sectioned_targeted_retry_names_the_gap_once_per_section():
    short = {"tq_criteria": RUN1["tq_criteria"][:3]}  # 45 of 100 marks
    rec, ex, err = _sectioned(by_section({"details": [completion(json.dumps(DETAILS))],
                                          "pq": [completion(json.dumps(PQ))],
                                          "tq": [completion(json.dumps(short)), completion(json.dumps(short))]}))
    assert err is None and len(rec.requests) == 4
    retry = rec.requests[3]
    assert _section_of(retry) == "tq" and retry["think"] is False and retry["max_tokens"] == 12000
    assert "YOUR PREVIOUS EXTRACTION WAS INCOMPLETE: technical rows add up to 45 but the tender's total is 100" in \
        retry["messages"][1]["content"]
    assert ex.rubric["tender_meta"]["extraction_warning"] == "technical rows add up to 45 but the tender's total is 100"


def test_sectioned_hard_ceiling_of_twelve_calls():
    # no amendment files: the per-section bounds (first + fallback + targeted retry) stop at 9 calls
    rec, ex, err = _sectioned(lambda body, i: completion("", "", "length"))
    assert MAX_SECTIONED_CALLS == 12
    assert len(rec.requests) == 9 and isinstance(err, RubricError) and "after 9 extraction call(s)" in str(err)
    # the session itself refuses call 13 whatever the caller does
    from backend.app.rubric.extract import Session

    cfg = make_settings(rubric_mode="sectioned")
    rec2 = Recorder(lambda body, i: completion("{}"))
    with rec2.gateway(cfg) as gw:
        session = Session(gw, cfg, MAX_SECTIONED_CALLS)
        for _ in range(12):
            session.call("rubric_extract", "details", False, 100, "x")
        with pytest.raises(RubricError, match="ceiling"):
            session.call("rubric_extract", "details", False, 100, "x")
    assert len(rec2.requests) == 12


def test_section_contexts_use_full_text_when_it_fits_else_section_key_pages():
    cfg = make_settings()
    ctxs = build_section_contexts(base_pages(), amendments(), cfg)
    for section, ctx in ctxs.items():
        assert ctx.mode == "full_text" and ctx.user.endswith(SECTION_INSTRUCTIONS[section])
        assert "[Bihar-ITES-RFP.pdf p.13]" in ctx.user and "eProc-extension-2" in ctx.user
    filler = "General conditions of contract and scope of work for the supplier. " * 70
    pages = []
    for n in range(1, 206):
        text = {30: "1.2 Important dates. Last date for bid submission 11.12.2026. Earnest money INR 5 lakh. "
                    "Method of selection: least cost.",
                60: "4.1 Eligibility criteria\n1\nTurnover of INR 10 crore",
                90: "4.2 Technical evaluation criteria\n1\nExperience Max marks: 10\nKey personnel CVs"}.get(n, filler)
        pages.append({"file": "big.pdf", "page": n, "text": text, "typed": text, "method": "digital"})
    ctxs = build_section_contexts(pages, amendments(), cfg)
    assert all(c.mode == "key_pages" and c.rfp_pages_sent < 205 for c in ctxs.values())
    assert "[big.pdf p.30]" in ctxs["details"].user and "[big.pdf p.60]" in ctxs["pq"].user
    assert "[big.pdf p.61]" in ctxs["pq"].user  # continuation page after the table header
    assert "[big.pdf p.90]" in ctxs["tq"].user and "[big.pdf p.91]" in ctxs["tq"].user
    assert "Date Schedule" in ctxs["details"].user  # amendments in full


# ------------------------------------------------------------------ gap repair


def _validated(r: dict) -> dict:
    r = normalise(json.loads(json.dumps(r)))
    r["validation"] = validate(r, Sources(base_pages(), amendments()))
    return r


def test_numbered_runs_and_gaps_found_from_the_source():
    pages = [Page("f.pdf", 1, "#\n1\nA\n2\nB\n3\nC\nx\n5\n1\nTQ\n2\n", "", "digital", "rfp")]
    assert numbered_runs(pages) == [3, 2]
    gaps = find_gaps(_validated(RUN1), Sources(base_pages(), amendments()))
    assert set(gaps) == {"details", "tq"}  # missing opening-date changes; CV sub-marks; row counts are fine
    assert any("bid opening date 30.10.2026 -> 13.11.2026" in g for g in gaps["details"])
    assert "sub-criteria" in gaps["tq"][0] and "p.12-13" in gaps["tq"][0]
    gaps2 = find_gaps(_validated(RUN2), Sources(base_pages(), amendments()))
    assert "tq" not in gaps2  # run 2 split the CV table into roles with their sub-marks
    dropped = json.loads(json.dumps(RUN1))
    dropped["pq_criteria"] = dropped["pq_criteria"][:8]
    gaps3 = validation_gaps(_validated(dropped), Sources(base_pages(), amendments()))
    assert any("numbered clause(s) 9, 10 that the rubric does not include" in g for g in gaps3["pq"])


def test_apply_section_replaces_only_that_sections_keys():
    out = apply_section(RUN1, "tq", {"tq_criteria": RUN2["tq_criteria"], "pq_criteria": [], "ambiguities": [{"quote": "x"}]})
    assert out["tq_criteria"] == RUN2["tq_criteria"] and out["pq_criteria"] == RUN1["pq_criteria"]
    assert {"quote": "x"} in out["ambiguities"]


def _cli(tmp_path, monkeypatch, script, *flags):
    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg = make_settings(tmp_path)
    monkeypatch.setattr(rubric_cli, "settings", cfg)
    rec = Recorder(script)
    pdf = bihar_like_pdf(tmp_path / "Bihar-ITES-RFP.pdf")
    out = tmp_path / "out"
    args = ["--rfp", str(pdf)] + sum((["--amendment", str(p)] for p in amendment_paths()), []) + ["--out", str(out), *flags]
    code = rubric_cli.main(args, gateway_factory=lambda cb: rec.gateway(cfg, on_call=cb))
    return code, rec, out


FIXED_CHANGES = DETAILS["corrigenda_changes"] + [
    {"source_file": "eProc-extension-1_published-29-10-2026.txt", "before": "30.10.2026", "after": "13-11-2026",
     "impact": "date"},
    {"source_file": "eProc-extension-2_published-10-11-2026.txt", "before": "13.11.2026", "after": "14-12-2026",
     "impact": "date"}]


def test_repair_asks_once_per_gapped_section_and_revalidates(tmp_path, monkeypatch):
    def script(body, i):
        if i == 0:
            return completion(json.dumps(RUN1))  # single mode, first call
        section = _section_of(body)
        assert "A CHECK OF YOUR PREVIOUS ANSWER AGAINST THE TENDER TEXT FOUND THIS GAP" in body["messages"][1]["content"]
        assert body["think"] is False
        if section == "tq":
            return completion(json.dumps({"tq_criteria": RUN2["tq_criteria"]}))
        return completion(json.dumps(dict(DETAILS, corrigenda_changes=FIXED_CHANGES)))

    code, rec, out = _cli(tmp_path, monkeypatch, script, "--repair", "on")
    assert code == 0 and len(rec.requests) == 3  # 1 extraction + 2 repairs = the single-mode ceiling
    assert [_section_of(b) for b in rec.requests[1:]] == ["tq", "details"]
    r = json.loads((out / "rubric.json").read_text())
    assert [x["outcome"] for x in r["extraction"]["repairs"]] == ["accepted", "accepted"]
    assert len([c for c in r["tq_criteria"] if c["rfp_sl_no"] == "6"]) == 4  # CV roles with their sub-marks
    assert not any(w["check"] == "amendment_missing_change" for w in r["validation"]["warnings"])
    tel = json.loads((out / "telemetry.json").read_text())
    assert [(c["purpose"], c["section"]) for c in tel["calls"]] == [
        ("rubric_extract", "all"), ("rubric_repair", "tq"), ("rubric_repair", "details")]
    raw = json.loads((out / "rubric_raw.json").read_text())
    assert len(raw["tq_criteria"]) == len(RUN2["tq_criteria"])  # the answers as used, before validation


def test_repair_that_breaks_completeness_is_rejected_and_ceiling_respected(tmp_path, monkeypatch):
    def script(body, i):
        if i == 0:
            return completion(json.dumps(RUN1))
        if _section_of(body) == "tq":
            return completion(json.dumps({"tq_criteria": RUN1["tq_criteria"][:2]}))  # 25 of 100
        return completion("not json")

    code, rec, out = _cli(tmp_path, monkeypatch, script, "--repair", "on")
    r = json.loads((out / "rubric.json").read_text())
    outcomes = [x["outcome"] for x in r["extraction"]["repairs"]]
    assert outcomes[0].startswith("rejected: the new answer fails the completeness check")
    assert outcomes[1] == "rejected: no usable answer for this section"
    assert len(r["tq_criteria"]) == 7 and code == 0


def test_no_repair_call_without_a_gap_or_without_budget(tmp_path, monkeypatch):
    clean = json.loads(json.dumps(RUN2))
    clean["corrigenda_changes"] = FIXED_CHANGES
    code, rec, out = _cli(tmp_path, monkeypatch, lambda body, i: completion(json.dumps(clean)), "--repair", "on")
    assert len(rec.requests) == 1 and json.loads((out / "rubric.json").read_text())["extraction"]["repairs"] == []
    # 3 calls used by extraction (cut off, thinking-off answer incomplete, targeted retry): repair is skipped
    short = dict(RUN1, tq_criteria=RUN1["tq_criteria"][:6])
    answers = [completion("", "", "length"), completion(json.dumps(short)), completion(json.dumps(short))]
    code, rec, out = _cli(tmp_path / "b", monkeypatch, lambda body, i: answers[i], "--repair", "on")
    r = json.loads((out / "rubric.json").read_text())
    assert len(rec.requests) == 3 and all(x["outcome"].startswith("skipped") for x in r["extraction"]["repairs"])


def test_cli_flags_select_the_mode(tmp_path, monkeypatch):
    fixed = dict(DETAILS, tender_meta=dict(DETAILS["tender_meta"], original_submission_date="28.10.2026"))
    answers = {"details": [completion(json.dumps(DETAILS)), completion(json.dumps(fixed))],
               "pq": [completion(json.dumps(PQ))], "tq": [completion(json.dumps({"tq_criteria": RUN2["tq_criteria"]}))]}
    code, rec, out = _cli(tmp_path, monkeypatch, by_section(answers), "--mode", "sectioned", "--first-think", "off")
    # 3 section calls + the always-on details retry (run 1's original deadline is the start date)
    assert code == 0 and len(rec.requests) == 4 and all(r["think"] is False for r in rec.requests)
    r = json.loads((out / "rubric.json").read_text())
    assert r["extraction"]["mode"] == "sectioned" and r["extraction"]["first_think"] is False
    assert r["extraction"]["call_ceiling"] == 12 and set(r["extraction"]["sections"]) == {"details", "pq", "tq"}
    assert replace(make_settings(), rubric_mode="single").rubric_mode == "single"
    assert pipeline.run_pipeline  # the web job and the CLI share the pipeline
