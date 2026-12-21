# Evidence matching (`backend/app/qualify`)

CLI only (no API routes, no UI). It checks a tender's bid-stage eligibility criteria (`pq_criteria` with
`stage: bid` from the extraction pipeline's `rubric.json`) against the company's documents in PMS. For each
criterion it returns **Meets / Partially Meets / Does Not Meet / Unable to Verify**, with verified document
citations, gaps and fixes.

```bash
# hybrid (the default and production mode): deterministic rules first, LLMThing where needed
.venv/bin/python -m backend.app.qualify_cli run --rubric BENCH/rubric.json [--criteria PQ-3,PQ-6] [--out DIR]

# DIAGNOSTIC ONLY: the same pipeline with zero LLMThing calls, replaying the PMS data of an earlier run
.venv/bin/python -m backend.app.qualify_cli run --rubric BENCH/rubric.json --no-llm \
    --replay-pms RUN_A/pms_cache --out RUN_B

# side-by-side table of two runs (verdicts, decided_by, evidence, time, calls)
.venv/bin/python -m backend.app.qualify_cli compare RUN_A RUN_B
```

Default run folder: `~/apps/tender-extraction-bakeoff/qualify/<tender>/<timestamp>-<mode>/` with
`verdicts.json`, `report.md`, `metrics.json` and `pms_cache/` (every raw PMS read response, one file per request).

## Hard boundaries

* **PMS is read only.** `pms_client.ReadOnlyPMS` builds nothing but `GET /agent/<cmd>` for the read commands
  (`overview company projects project search doc staff staff_stats person page_tags tenders tender library whoami`).
  Write commands (`research-add`, `rfp-upload`, `report`, `decide`), unknown commands, other methods and odd argument
  names raise `PMSWriteRefused` before any network access (tests: `test_qualify.py::test_pms_client_*`). The token
  comes from `~/.config/pms/cli.json` (or `PMS_URL`/`PMS_TOKEN`) and is never logged or cached. Requests are spaced
  (<= 100/min, PMS allows 120/min) and cached per run.
* **LLMThing only** (the rubric pipeline's `Gateway`, unchanged): `gemma-4-26b-a4b` for query expansion, project
  shortlist, fact extraction and the rare classification fallback; `qwen3.8-27b` for the experience judgement.
* The extraction pipeline (`backend/app/rubric/*`) and the UI are not changed; `quotes.py` reuses
  `rubric.evidence.snap_quote` for quote verification.

## Pipeline

1. **Classify** each criterion by its rubric `category` (deterministic table; keywords for declarations; a criterion
   such as "legal entity ... with minimum 5 years of experience in X" gets two check types). The LLM is asked only
   when the category maps to nothing.
2. **Retrieve** per check type: `company full=1` documents (GST, PAN, incorporation, CA certificates, financial
   statements, ISO/CMMI, MoA, EPF returns), `staff` / `staff_stats`, and for experience: `projects` (all), `search`
   (deterministic keywords + synonyms, plus up to 4 LLM queries), an LLM shortlist over the project list, and
   `project` to pick each project's strongest own proof (Completion Certificate > Client Testimonial > Work Order >
   Contract/Agreement > LoI/PO). Tender documents, proposals, submitted bids and CVs are excluded.
3. **Extract**: deterministic patterns (CA turnover tables in row and column layouts, ISO standard/version/
   certificate number/date table, GST REG-06 fields, PAN, CIN, incorporation date incl. dates in words, state names).
   The LLM extracts facts only where patterns cannot (experience documents; CA certificates the patterns could not
   read). **Every quote is verified against the page text** (normalised substring, else the pipeline's snap-to-source
   alignment at >= 90% token coverage); unverified quotes are dropped and listed under `rejected_quotes`.
4. **Judge**: rules for presence (state / GSTIN state code), entity type, years in business, turnover (exact FY
   window, average or each year, one certificate covering the window preferred), certificates (standard, version with
   an explicit supersession table, validity on the bid date, surveillance audit), GST/PAN, staff counts. The LLM judge
   is used only for similarity/experience criteria; it returns per-part `covered / partial / not_shown` with evidence
   ids, and code turns that into verdicts, then applies proof-type (award vs completion) and look-back rules.
5. **Policy** (`policy.py`, enforced in code): Does Not Meet only with verified evidence that shows non-compliance;
   no evidence -> Unable to Verify; declaration items -> Unable to Verify, `basis: declaration`, action "bidder
   self-declaration/affidavit required". Parts combine as: any DNM -> DNM; all Meets -> Meets; any Meets/Partial ->
   Partially Meets; else Unable to Verify.
6. **ID cross-check**: GSTIN and CIN as printed on every company document read are compared with the issuing
   authority's certificate (GST REG-06, MCA certificate), and the GSTIN must embed the PAN. Mismatches (e.g. OCR'd
   letterheads) are flagged, never silently picked.

The bid date (`tender_meta.final_submission_date`, DD/MM/YYYY) is the reference for validity and look-back windows.

## `verdicts.json` (schema `qualify/1`)

```text
{
  schema_version: "qualify/1",
  mode: "hybrid" | "rules_only",
  generated_at, tender: {title, authority, reference_no, rubric, bid_date, bid_date_source},
  company: {gstin, pan, cin, cin_current?, incorporated},      # canonical IDs from issuing-authority documents
  id_crosscheck: [str],                                         # ID mismatches found on company documents
  summary: {<verdict>: count},
  criteria: [{
    id, title, requirement, evidence_required, rfp_page, category,
    check_types: [legal_entity|years_in_business|turnover|certification|tax_registration|local_presence|
                  personnel|similar_experience|compliance_experience|declaration|other],
    classified_by: "rule" | "llm" | "default",
    verdict: "Meets" | "Partially Meets" | "Does Not Meet" | "Unable to Verify",
    basis: "evidence" | "no_evidence" | "declaration",
    decided_by: "rule" | "llm" | "rule+llm" | "none",
    confidence: "high" | "medium" | "low",
    explanation,
    parts: [{part, check_type, verdict, explanation, evidence_ids, decided_by, gaps, fixable,
             noncompliance_evidence_ids, notes, policy_notes?}],
    evidence: [{id, pms_doc_id, file_name, document_type, document_date, project_title, client, page, quote,
                quote_verified, verification: {method: substring|snap|structured_record, coverage, claimed_page?},
                fact, supports_part, extracted_by: "pattern" | "llm" | "pms_record", values, source?}],
    gaps: [str], fixable: [str], actions: [str], flags: [str], pms_findings: [str],
    retrieval: {queries, candidates: [{project_id, project, client, pms_doc_id, file_name, document_type,
                                       document_date, why}]},
    rejected_quotes: [{pms_doc_id, file_name, claimed_page, quote, fact, extracted_by, reason}],
    seconds, error?
  }]
}
```

`metrics.json`: `mode`, `total_seconds`, `stages_seconds` (identity, classify, retrieve, retrieve+rules, extract,
judge), `per_criterion_seconds`, `llm` (calls, by_purpose, by_model, tokens, seconds, errors), `pms` (network_calls,
cache_hits, replayed, errors, seconds, by_command), `evidence_items`, `rejected_quotes`.

## `--no-llm` (diagnostic)

A thin switch, not a second implementation: `QualifyLLM(enabled=False)` makes every model call return nothing. The
same retrieval (minus LLM queries and shortlist), rules, policy, schema and report run. Experience criteria are then
Unable to Verify (similarity is not decided by patterns). Use it with `--replay-pms <hybrid run>/pms_cache` and
`compare` to see what LLMThing changes.
