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

# self-check: re-fetch every cited page (GET only), confirm file/type/page/quote, facts within quotes, verdict text
.venv/bin/python -m backend.app.qualify_cli verify RUN

# is a run still valid for this (possibly re-extracted) rubric? files only: no PMS, no LLM
.venv/bin/python -m backend.app.qualify_cli check-link RUN --rubric RUBRIC.json [--json]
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
   such as "legal entity ... with minimum 5 years of experience in X" gets two check types). A requirement that IS
   a self-declaration ("I/We ... hereby confirm"), a form to fill ("separate sheets to be provided", "in the
   prescribed format") or a formality category (consortium, bid security/EMD, land border, integrity pact ...) is a
   declaration whatever its category. Net worth, audited statements/ITRs, headcount and statutory registrations
   have checks of their own. The LLM is asked only when the category maps to nothing.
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
   an explicit supersession table, validity on the bid date, surveillance audit), GST/PAN, staff counts. For
   experience criteria the LLM judge (`experience.py`) only *reads*: per project, the kind of work (same/different),
   which requirement attributes its quotes show, and which alternative it shows. Code computes the rest:
   * project status: the judge classifies each project's **work type** as `same` (the type of work or system the
     requirement names), `close` (a related but different system, e.g. an e-auction / financial-inclusion portal for
     an "institutional website" requirement) or `different`. `different` never counts; every attribute shown with
     work type `same` -> match; every core attribute shown -> close; work type `close` caps the project at close
     (Partially Meets) with the reason stated. Award-only proof where the tender asks for completion/client
     certificates -> close.
   * **alternatives** (`alternatives.py`): "A, B, or C" lists are split deterministically (LLMThing only when an
     "or" is ambiguous; the split and its source are in the output). Any one alternative satisfies the attribute.
     The label of a shown alternative must come from the quoted text: the judge gives the quoted words, a named
     option (e.g. "ERP") must itself be in the quotes, otherwise it is relabelled to the catch-all ("other
     enterprise applications") or dropped.
   * **government-sector exclusion**: the judge classifies each client (`govt`, `psu`, `govt_company`, `private`,
     `cooperative`, `educational`, `ngo`, `international`, `unknown`). When the requirement or its row carries an
     explicit exclusion ("other than Govt. sector", `applies_if`), code drops govt / PSU / government-company
     clients from the client alternatives and says so; without such an exclusion any company (PSUs included) counts.
   * **dates** (`patterns.date_facts`): the look-back window and years of experience use only dates printed on a
     page with a role label (contract period from/to, order/reference "Dated", "letter dated", the page's own "Date:"
     for award/completion documents; a testimonial's issue date is not an activity date). A date that exists only in
     a PMS record field is shown as "unverified" with a needs-review flag and never lifts the verdict; the code first
     reads the project's other documents (those named in the record's notes first) to find a quoted date.
   * **years of experience** ("minimum N years of experience in X"): measured from the EARLIEST quote-backed start
     date of a matching project (work type `same`) to the bid reference date. A `close` project can anchor at most
     Partially Meets. The span of dated work is shown next to it for transparency but does not decide.
   * verdict: any match -> Meets; any close -> Partially Meets; else Unable to Verify; years not reached by a
     matching project -> at most Partially Meets. The explanation, gaps and fixes are generated from that verdict;
     the judge's own prose is kept only in `trace`.
   * **facts** (`facts.py`): every LLM-written fact must stay within its quote (claim terms and numbers must be in
     the quote; uncertain ones get one batched LLMThing entailment/rewrite call). Unsupported facts are rewritten or
     replaced by a neutral restatement of the quote; composite quotes (fragments joined with "…") are marked.
   * other rules: net worth per FY or "as on" date (CA net-worth certificates, certificate tables), audited
     statements with UDIN and ITR acknowledgements per FY, every registration a requirement lists (GST, PAN, ITR,
     GST returns, incorporation, EPF, ESI, TAN, shop & establishment, labour licence) as a part of its own, headcount
     ("250 employees on the rolls") from the staff register vs the EPF return, CMMI level and validity, a
     certificate's scope when the requirement names one ("ISO 9001 ... in providing housekeeping services"), the
     segment a turnover must come from ("of related services"), a criterion's own reference date ("as on
     31.03.2026"), an "or undertaking" alternative as an action. A formality inside a substantive criterion is an
     action and never lowers the evidence verdict.
   * experience extras: the judge is told what the tender is for ("similar" = similar to this tender); a minimum
     contract value is checked in code against amounts quoted on the project's pages (an LoI/work order is read too
     when a value matters); "work order & go-live certificate" needs both; a judge reason that contradicts its own
     "match" is flagged for review; "with N employees on its payroll" becomes a headcount part.
   * **template check** (`template.py`): every quoted document is scanned in full for signs of an unfilled
     template. Strong signs: an issuing instruction ("(To be issued on Client's Letterhead)"), a placeholder
     ("[insert name]", "<date>", "XXXX"). Medium: an unresolved status choice ("Completed / Ongoing", "Yes / No"
     after a field label) — it counts only together with another sign, because a printed form may have been struck
     out on paper. Weak: blank fields ("Name: ____"), "strike out whichever is not applicable". The OCR reader's own
     marks ("[Signature]", "[Stamp: ...]") are not placeholders. Level `template` = a strong sign on the document's
     own pages (signs only in later pages of a long contract/order are a `warning`: likely a form reproduced in it);
     weak signs alone = `warning`. A `template` document can be cited but cannot decide a Meets by itself: a project
     resting only on it, a look-back date or a years-of-experience start only on it, are capped at Partially Meets
     with "get the signed copy of ...". Wording is always "looks like an unfilled template; signed copy not
     confirmed", never "unsigned". Triggers and pages are in `template_checks` and on each evidence item.
5. **Policy** (`policy.py`, enforced in code): Does Not Meet only with verified evidence that shows non-compliance;
   no evidence -> Unable to Verify; declaration items -> Unable to Verify, `basis: declaration`, action "bidder
   self-declaration/affidavit required". Parts combine as: any DNM -> DNM; all Meets -> Meets; any Meets/Partial ->
   Partially Meets; else Unable to Verify. Guards: a Meets whose own text says "not proven / lacks / missing / no
   evidence" is forced to Partially Meets (`consistency: forced`, needs review); a Meets may not rest on unverified
   inputs or only on PMS record fields (the staff register for personnel is the one exception), nor only on documents
   that look like unfilled templates.
6. **ID cross-check**: GSTIN and CIN as printed on every company document read are compared with the issuing
   authority's certificate (GST REG-06, MCA certificate), and the GSTIN must embed the PAN. Mismatches (e.g. OCR'd
   letterheads) are flagged, never silently picked.

The bid date (`tender_meta.final_submission_date`, DD/MM/YYYY) is the reference for validity and look-back windows.

## `verdicts.json` (schema `qualify/2`)

```text
{
  schema_version: "qualify/2",                                 # qualify/1 runs have no extraction block
  mode: "hybrid" | "rules_only",
  generated_at, tender: {title, authority, reference_no, rubric, bid_date, bid_date_source},
  extraction: {rubric_sha256, rubric_path, tender_id, tender_id_source: "flag"|"path"|null, matcher_commit,
               matcher_dirty, fingerprint_scheme, tender_fields, excluded_criterion_fields, tender_fingerprint,
               criteria_filter},                                # see "Extraction link" below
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
    needs_review: bool, review_reasons: [str],
    parts: [{part, check_type, verdict, explanation, evidence_ids (= evidence USED), decided_by, gaps, fixable,
             noncompliance_evidence_ids, notes, policy_notes?, needs_review: [str], consistency: ok|forced,
             # experience parts also: attributes [{n, text, core, options}], alternatives {phrase, options, source},
             # duration {required_years, proven_years, from, to, evidence_ids}, assessments [{project, status,
             # kind, shows, missing, alternatives_shown, caveats, dates, evidence_ids, judge_reason}]
            }],
    evidence: [{id, pms_doc_id, file_name, document_type, document_date, project_title, client, page, quote,
                quote_verified, composite, verification: {method: substring|snap|structured_record, coverage,
                claimed_page?}, fact, fact_check?: {status: supported|rewritten|replaced, method, original_fact?},
                supports_part, extracted_by: "pattern" | "llm" | "pms_record", values, source?}],   # used only
    considered_not_used: [{...evidence fields or document fields, reason}],
    gaps: [str], fixable: [str], actions: [str], flags: [str], pms_findings: [str],
    trace: {retrieval: {queries, alternatives, candidates, fact_check, date_documents_fetched},
            rejected_quotes: [...], parts: [{part, judge_summary, judge_raw}]},
    seconds, error?, criterion_fingerprint
  }]
}
```

`metrics.json`: `mode`, `total_seconds`, `needs_review`, `consistency_forced`, `fact_check`, `considered_not_used`, `stages_seconds` (identity, classify, retrieve, retrieve+rules, extract,
judge), `per_criterion_seconds`, `llm` (calls, by_purpose, by_model, tokens, seconds, errors), `pms` (network_calls,
cache_hits, replayed, errors, seconds, by_command), `evidence_items`, `rejected_quotes`.

## Extraction link (`link.py`, `check-link`)

Criterion ids (PQ-1, PQ-H16) can change when a tender is re-extracted, so every run records which extraction it
judged, in `verdicts.json` → `extraction` (and one line in `report.md`):

* `rubric_sha256`: SHA-256 of the exact `rubric.json` bytes that were parsed (the file is read once; the same bytes
  are hashed and parsed).
* `tender_id`: the app's tender/job id. From `run --tender-id <id>`, or from the path only when the rubric sits in
  the app's `jobs/rubric/<uuid>/rubric.json` layout; otherwise null. Never guessed; a flag that contradicts the
  path's id stops the run.
* `matcher_commit` / `matcher_dirty`: git commit of the matcher code (null when git is unavailable).
* `tender_fingerprint` and, on each judged criterion, `criterion_fingerprint`: SHA-256 of canonical JSON (sorted
  keys, no whitespace, UTF-8), so key order and layout never matter.

**What is fingerprinted.** Fields the matcher code reads (checked by grep at `e3060a0`):

* criterion row: `id` (the match key; compared separately, not inside the fingerprint), `title`, `requirement`,
  `evidence_required`, `rfp_page`, `category`, `numeric_rule`, `certifications`, `personnel`, `search_keywords`,
  `applies_if`, `clause_text` (government-exclusion phrase), `stage` and `status` (which rows are judged),
  `check_types` (if present). The fingerprint covers the **whole row** minus `id` and
  `EXCLUDED_CRITERION_FIELDS`, so fields read later (e.g. by new verdict rules) are already covered.
* excluded (extraction bookkeeping that no matcher code mentions; a test fails if one starts being read):
  `evidence_status`, `verification_status`, `source_spans`, `harvested`, `quote_by_model`, `page_cited_by_model`,
  `context_window`. `confidence` and `needs_review` stay in, since those names are also verdict output keys and the
  guard test could not tell a read apart.
* tender level (`TENDER_FIELDS`): `tender_meta.final_submission_date` and `original_submission_date` (the bid date
  for validity and look-back), `title` and `executive_brief` (the experience judge's tender context). `authority`
  and `reference_no` only label the report and are left out. Any other rubric section is not read.

To extend: when the matcher starts reading another `tender_meta` field, add it to `TENDER_FIELDS`; to fingerprint an
excluded criterion field, remove it from `EXCLUDED_CRITERION_FIELDS`. Bump `FINGERPRINT_SCHEME` either way (older
runs then report `unknown` against a different rubric instead of a false match).

**`check-link RUN --rubric RUBRIC.json`** compares a run with a rubric file (read only) and prints:

* `current`: same SHA-256; every verdict applies (exit 0);
* `equivalent`: different bytes, but the tender fingerprint and every judged criterion's id + fingerprint are
  identical (re-formatted file, or only excluded/unread fields changed) (exit 0);
* `outdated` (exit 1), with per criterion `unchanged`, `changed` (same id, different content; or tender-level fields
  changed, which outdates every criterion), `missing` (judged id no longer a bid-stage active row; a pointer when the
  same content now has another id), `new` (bid-stage row not judged) or `not_judged` (outside the run's
  `--criteria` filter, informational);
* `unknown` (exit 2): a run without the extraction block (qualify/1), or a different fingerprint scheme.

The same id with different content is never `unchanged`; the same content under another id is never `unchanged`
either. `compare` and `verify` read qualify/1 and qualify/2 runs alike.

## `--no-llm` (diagnostic)

A thin switch, not a second implementation: `QualifyLLM(enabled=False)` makes every model call return nothing. The
same retrieval (minus LLM queries and shortlist), rules, policy, schema and report run. Experience criteria are then
Unable to Verify (similarity is not decided by patterns). Use it with `--replay-pms <hybrid run>/pms_cache` and
`compare` to see what LLMThing changes.
