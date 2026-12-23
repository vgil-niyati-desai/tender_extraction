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
   On every path figures, names, acronyms and negations must be the page's own letter for letter, and each word must stand
   at its place; a changed letter counts as a misreading only where the page's word is no real word (`garbled.py`,
   `real_words.txt`). What is stored is always the page's text; such evidence is flagged `scan_garbled` and put up for review.
   Long documents are read where the requirement's words stand (`pages.py`), not only on the first pages.
4. **Judge**: rules for presence (state / GSTIN state code), entity type, years in business, turnover (exact FY
   window, average or each year, one certificate covering the window preferred), certificates (standard, version with
   an explicit supersession table, validity on the bid date, surveillance audit), GST/PAN, staff counts. For
   experience criteria the LLM judge (`experience.py`) only *reads*: per project, the kind of work (same/different),
   which requirement attributes its quotes show, and which alternative it shows. Code computes the rest:
   * **work done**: experience is completed work. A project shown only by award documents (LoI, work order,
     contract) is at most close, unless the tender's own proof list accepts work orders / LOIs. A project whose
     quotes show only supply, licences, hosting or maintenance is not development work (`different`) for a
     development requirement. When a minimum contract value is set, projects whose PMS record value reaches it and
     whose client fits the listed client types are also read (the record only chooses what to read).
   * project status: the judge classifies each project's **work type**, comparing at the requirement's level of
     generality (any genuine member of a broad category such as "software development" is `same`; a neighbour of a
     specific system type is `close`) as `same` (the type of work or system the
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
     page with a role label: a stated start (contract period from, "commenced on", "w.e.f."), an award (work order /
     LoI / agreement "dated", or an award document's own date) or an end; without a stated start, a completion-type
     document's own date is the date by which it proves the work was done. Dates of letters, e-mails, tenders or
     references ("Ref ... dated", "your letter dated") are `reference` dates and never place a project in time. A date that exists only in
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
     ("250 employees on the rolls", or a generic role such as "Employees") from the whole staff register vs the EPF
     return for the period the requirement asks for (else the latest, said so); a payroll proof showing fewer people
     than required gets a structured `shortfall` entry, a first line in the explanation and the gaps, and
     needs_review (its verdict mapping is unchanged); conditions on where staff studied ("Premier Institutes",
     "NIRF") are recognised as qualification conditions the register cannot answer; staff counted by the
     certificates they hold ("at least 5 certified professionals", "N staff holding <certificate> (or any OEM
     certification)") are distinct people whose register certifications field names the certificate (any
     professional certification when none is named; courses, trainings and degree papers do not count; people who
     joined after the reference date do not count; a partly returned register search is said), never a job-title
     search; Meets only when the count is reached, else Partially Meets with the count or Unable to Verify; CMMI level and validity, a
     certificate's scope when the requirement names one ("ISO 9001 ... in providing housekeeping services"), the
     segment a turnover must come from ("of related services"), a criterion's own reference date ("as on
     31.03.2026"), an "or undertaking" alternative as an action. A formality inside a substantive criterion is an
     action and never lowers the evidence verdict.
   * experience extras: the judge is told what the tender is for ("similar" = similar to this tender); a minimum
     contract value is checked in code against amounts quoted on the project's pages (an LoI/work order is read too
     when a value matters); "work order & go-live certificate" needs both; a judge reason that contradicts its own
     "match" is flagged for review; "with N employees on its payroll" becomes a headcount part. When the
     requirement says "similar work" without naming the kind of work, retrieval adds keyword terms from the tender's
     title / brief and the judge names the type-of-work attribute at the level of the scope's system or service
     category (not the tender's own client or programme words). A minimum value given only per count option ("one
     work of Rs 2 Cr OR two of Rs 1.5 Cr") also makes award documents be read to page 10 for their value. In "should
     have experience of A and must have experience of B for at least N clients", A is a condition on the set (one
     project must show it), not on every counted project.
   * quotes on scanned pages: a quote whose words appear in order on the page with only missing whitespace between
     them (OCR "oneMEITYempaneled") is verified (`substring_ocr`), whole words only, quotes of 25+ characters.
   * **look-back window and hard guards**: "last N years" counts back from the criterion's own "as on" date (else
     the bid date); "last N financial / fiscal years" starts on 1 April of the first of the last N completed FYs; an
     explicit FY list starts on 1 April of its first year. Whatever the judge read, a project whose latest
     quote-backed date is before the window start, or none of whose quoted amounts reaches a required minimum value,
     does not count (it is listed as "closest, does not count" with the reason).
   * **two judge readings**: the experience judge reads the same evidence twice (in opposite orders); the code
     assesses both and keeps the more cautious verdict. If they disagree, needs_review says so and
     `trace.judge_readings` holds both verdicts.
   * **certificate scope** (`scope.py`), one shared evaluation for every certificate check (any ISO standard, CMMI,
     STQC, CERT-In or any other named certificate through the same generic path): the required scope is taken only
     from the criterion's own wording ("for X", "in the field of X", "in providing X", "with scope covering X",
     "scope of certification shall include X", a required site, a CMMI model), quoted, and attached to the
     certificate it follows; a tender that names no scope has no scope test (nothing is inferred from its subject;
     "valid", "accredited", "in the name of the bidder" are not scope). The actual scope is the certificate's own
     scope statement (company name, address, issuer and the standard's title are not scope), quoted with page; the
     holder must be the bidder. Rules decide clear cases (every non-filler word found, at least one non-generic);
     LLMThing decides differing wording and must cite certificate words that code finds in the scope. Covered ->
     the certificate verdict stands; not covered -> Unable to Verify naming both scopes; partly (several activities,
     some covered) -> Partially Meets listing which; unclear / unreadable / no LLM -> Unable to Verify with
     needs_review; never Does Not Meet on scope. Several certificates of one type: each valid one is checked on its
     own and the best fit is used. `scope_check` in verdicts.json and report.md; `verify` re-checks both quotes.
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
               matcher_dirty, fingerprint_scheme, tender_values, excluded_criterion_fields, tender_fingerprint,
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

## Known limitations

These are known to be unreliable after the accuracy round. Each item says how it shows up, which way it errs, an
example, and what a person should check. "False Meets" items matter most: there the tool can say Meets when it should not.

### Fixed in the last fix round (kept here for the record)

* **Number of projects** is now counted in code: the number asked for ("Two ... projects", "at least one (1)
  project", "minimum 2 nos.") against DISTINCT projects that pass every per-project condition (work type `same`,
  client, value, window, completion proof, template rule). Documents, phases or PMS records of one project count
  once (same PMS project, a shared document, or the same client with largely the same title). Too few is Partially
  Meets ("1 of 2 shown", naming what counted); `close` projects never count. Count/value alternatives ("three of
  ₹A, or two of ₹B, or one of ₹C") are counted option by option; the best satisfied option decides. Marks per
  project, years, amounts, list numbers and staff counts are not counts. Earlier false Meets on the fifth tender
  (PQ-9, PQ-10: one project where two were asked) came from this.
* **Dates and periods**: two-digit tender years ("12.11.26 15:00Hrs") are 20xx. An unreadable bid date is never
  replaced silently by today: every part that needed it gets needs_review, and a look-back window that cannot be
  set is stated in the explanation. One resolver (`patterns.period`) serves turnover, net worth, profit, financial
  documents and look-back windows: "last three (financial) years as on / as at / ending <date>" gives named Indian
  financial years (as on 31.03.2026 -> 2023-24, 2024-25, 2025-26); without such a date, the last completed financial
  years before the bid date, stated as an assumption in the explanation. Audited years ("last three audited
  financial years", "audited balance sheets for the last three years"; "the last audited financial report" is one
  year) are the years that could be audited by the bid date: a year that ended less than six months before the bid
  (FY 2024-25 for a bid on 15.04.2025) counts only when PMS holds its audited statement dated (or signed) on or
  before the bid date; otherwise the window moves one year back, said in the explanation, and a turnover verdict that
  would differ with the year left out is put up for review. Wording without "audited" keeps the calendar rule.
* **Net profit** is its own check (`profit`): profit after tax per year from audited statements of profit and loss
  or a CA certificate, quoted with file and page; turnover and net worth never prove it; profit before tax is shown
  as PBT and never used as PAT; a loss year is Does Not Meet, a missing year Partially Meets naming the year;
  bracketed negatives, lakh / crore / thousand units and the year of each column are read from the table itself.

### Targeted fixes (solvency, retrieval, skipped conditions, certificate scope)

* **Solvency** is its own check (`solvency`): a bank solvency certificate among the company documents, with amount
  and date against what is asked; none in PMS -> Unable to Verify with the action "get a bank solvency certificate
  for ₹X". Net worth and turnover never prove or disprove it; text in tenders, proposals or LoIs is not a
  certificate. The LLM classifier can no longer route a criterion to a check its words do not ask for, and a Does
  Not Meet from a check type the requirement does not name is set aside (Unable to Verify, needs_review).
* **Retrieval**: a deterministic, bounded candidate set (`structured_candidates`, at most 12) from the PMS project
  records and the requirement's own conditions (work words, client type, record value against the minimum, record
  dates against the look-back window) is always read; keyword search, record-value candidates and LLM suggestions
  only add to it. Each candidate's reasons are in `trace.retrieval.candidate_reasons`. Judging is unchanged.
  "worth atleast Rs. 5Cr" (one word) is now read as a minimum value.
* **Conditions inside a criterion**: "registered ... since last N years" and GST / PAN / income-tax returns written in
  a legal-entity criterion go to the existing checks; "net worth not eroded by more than N%" is computed from the
  same net-worth figures; "or an undertaking for establishment of an office" is an action; a listing "published on
  the official ... site" is a part "not checked automatically" (Unable to Verify, needs_review), so such a
  criterion is never a plain Meets. Lists of documents to submit are not conditions.
* **Certificate scope**: more requirement wordings are read ("applicable to", "shall be for", "in respect of the
  bidder's ...", "valid for", ", for ..." after a validity clause, "shall cover", "appraisal scope shall include");
  a scope after "A or B certificate" applies to both; a CMMI "Organizational Unit" is read as its scope; the LLM is
  told that a scope naming only one stage of the asked activity is "partly". A sentence that names a certificate
  and seems to ask for a scope whose wording is still not read gives "unclear" with needs_review, never a pass.

### Still open from the fifth tender

* PQ-5 (CMMI certificate verifiable only at a non-CMMI site, while the tender requires publication on the CMMI
  site) is unchanged: registry conditions are not checked (item 3).

### Found on the unseen sixth tender (frozen run at the last fix round, not fixed)

* **PQ-7 was a false Does Not Meet.** The criterion asks for a *bank solvency certificate* of at least ₹100 Crores.
  The LLM classifier labelled it a net-worth check, and the net-worth check, finding no period in the wording,
  used a default of the last three financial years and reported FY 2023-24 and 2024-25 net worth (₹43.57 Cr,
  ₹93.19 Cr) as below ₹100 Cr. A solvency certificate is not net worth, so this Does Not Meet rests on the wrong
  measure. Check: any Does Not Meet whose part names a different measure from the requirement.
* **PQ-1 Meets checks only the entity type.** The same criterion also asks for registration "since last 07 years
  as on 31st March 2026", GST registration, an up-to-date income-tax return and PAN; those parts were not checked
  because the wording did not trigger them. Errs towards Meets. Check: every condition of a legal-entity criterion.
* **PQ-3 net worth: "should not have eroded by more than 30%" is not checked**, only "not negative". Errs towards
  Meets. The profit part is Partially Meets because the FY 2025-26 PAT figure is unreadable (item 5).
* **PQ-2 turnover segment** ("from IT/ITeS/System Integration/Education business") was not recognised as a segment
  part. It did not matter here (the total average turnover, ₹121.22 Cr, is already below ₹200 Cr, a Does Not Meet
  quoted from the CA certificate), but elsewhere it errs towards Meets.

### Limitations

1. **Distinct projects are grouped by heuristics (errs either way).** Two PMS records of one project with different
   clients recorded, or titles that share little, and no shared document, count twice (towards Meets); two different
   projects for the same client with near-identical titles count once (towards Partially Meets). Check: the
   "Count:" line and the projects it names.
2. **Attributes the judge accepts are not each proven by a quote (errs towards Meets).** The judge says which
   attributes a project shows. Code checks dates, value, client exclusions, work type and the number of projects,
   but not that a quote proves each named attribute (for example, "mobile app development" accepted for a project
   whose cited quotes speak of a portal). Check: for each Meets on similar work, open the cited quotes.
3. **Registry and publication conditions are not checked automatically (now shown, errs towards Partially Meets).** Example: a "CMMI Maturity Level 5"
   certificate whose page says it "can be verified at www.ukcertifications.org.uk/verify" was Meets, although the
   tender requires the appraisal to be published on the official CMMI website. Check: the CMMI Institute's published
   appraisal results, and who issued any certificate the tender expects from a named body.
4. **Bid dates in other formats (errs towards Unable to Verify, with needs_review).** Day-first dates with 2- or
   4-digit years and "12-Nov-2026" are read; anything else leaves the bid date empty, which is now said on every
   part that needed it. Check: `tender.bid_date` and `tender.bid_date_source` in `verdicts.json`.
5. **Profit tables the patterns cannot read (errs towards Partially Meets / Unable to Verify).** OCR-damaged
   statements (a "Profit / (loss) for the period" row whose figures came out as noise) leave that year "not shown";
   there is no LLM fallback for profit. Example: an audited FY 2025-26 statement whose PAT figure is unreadable.
   Check: the statement page for the year named as missing.
6. **Retrieval varies between runs (errs either way).** The LLM writes the search queries, so a re-run can read
   different projects (on the fifth tender a re-run on the same cache read five documents, four project records and three searches
   live that the first run had not). Check: the "Closest, does not count" list and the candidates in the trace.
7. **Judge instability on borderline projects (errs either way; now resolved to the cautious side).** The same
   evidence can be read as `same` in one run and `close` in another, and the cited projects differ between runs.
   Two readings per criterion now keep the more cautious verdict and flag disagreement. If both readings agree
   wrongly, the verdict is still wrong, and a third run can still differ. How it shows up: needs_review "two judge
   readings disagree", or different "Match:" projects across runs. Check: re-run the criterion with `--criteria` on
   the saved cache, and read the cited projects.
8. **Value is taken from any quoted amount on the project's pages (errs towards Meets).** The minimum-value check
   takes the largest rupee amount quoted for the project. It does not know whether that amount is the contract
   value, a multi-year total or another figure on the same page. Check: the amount and its label in the cited quote.
9. **Certificate scope: requirement wording not recognised (errs towards Meets).** The required scope is read only
   from known phrasings ("for X", "in the field of X", "with scope covering X", "scope ... shall include X", ...).
   Other phrasings give no scope test, so the certificate verdict stands even if the certificate covers something
   else:
   * "applicable to X";
   * "shall be for X";
   * "in respect of X";
   * "valid for supply of X";
   * a scope after a validity clause;
   * "shall cover X" for STQC.

   How it shows up: a certificate Meets with no `scope_check`. Check: read the requirement for any activity or site
   the certificate must cover.
10. **Certificate scope: the LLM may accept a narrower scope as covering (errs towards Meets).** Example:
   "Door-to-Door Collection of Household Waste" was judged to cover "Municipal Solid Waste Management Services".
   For CMMI, only the model (DEV/SVC) is checked. An "appraisal scope shall include X" condition and the appraised
   organisational unit are not. Check: compare `scope_check.required` with `scope_check.actual` for every covered
   certificate.
11. **Certificate scope: cautious misses (errs towards Unable to Verify or Partially Meets).**
    * OCR-damaged labels ("fol1owing scope") make a scope unreadable.
    * Requirement words after the scope ("..., shall be submitted") can be read as a scope element, giving partly
      covered.
    * A scope covered by a seal can be read as noise and judged not covered instead of unreadable.
    * A very general scope ("Engineering Consultancy Services") can be judged partly covered instead of unclear.

    Check: the quoted scope on the certificate page.
12. **Staff counts by category or qualification (errs towards Unable to Verify or Partially Meets).** The staff
    register has designations, not qualifications or tender categories, so such parts stay Unable to Verify. A
    payroll proof showing fewer people than required gives a `shortfall` entry and needs_review, never Does Not
    Meet.

Held-out certificate-scope cases, scored against LLMThing (the sets were written without seeing the code):
* First set (12 cases): 5/12 correct at the scope freeze, 10/12 after the corrective pass, which fixed the general
  causes of its misses.
* Second set (23 cases, scored once after the corrective pass, not tuned): 10/23 correct. The misses were 7
  requirement phrasings not recognised (item 8), 2 false "covered" (item 9) and 4 cautious misses (item 10).
13. **Cautious scope misses that remain (errs towards Unable to Verify).** On the 23-case set: an OCR-damaged scope
    label ("fol1owing scope") is unreadable; a site-only requirement ("in respect of the bidder's Data Centre at X")
    is unclear rather than not covered; a scope covered by a seal is judged not covered rather than unreadable; a
    very general scope can be judged not covered rather than unclear; two certificate layouts give no readable scope.
14. **The deterministic candidate set needs a client type the code recognises.** A requirement for government
    clients keeps only clients whose names look public (department, board, authority, corporation, university ...);
    a government client with an unusual name is found only through search or the LLM (as before). Check: the
    candidate reasons in the trace.
15. **Conditions are detected for a fixed list only** (years in existence, GST / PAN / ITR inside a legal-entity
    criterion, net-worth erosion, an office-or-undertaking alternative, an official-site listing). Other conditions
    written inside a criterion are still not split out. Check: read every condition of the requirement.
16. **Found after the targeted-fix freeze (not fixed, one pass only).**
    * *Income-tax returns inside a legal-entity criterion take the wrong period* (errs towards Partially Meets):
      "registered ... since last 07 years as on 31st March 2026 ... up-to-date Income Tax Return" makes the shared
      resolver read "last 07 years" as the ITR window, so seven years of returns are asked for. Check: the ITR part's
      years against "up-to-date".
    * *Fresh scope cases, scored once against LLMThing: 7 of 12.* Two false passes: a scope required in a separate
      sentence that names the certificate only as "The certificate" ("The certificate shall cover ...") is not read
      (no scope test, errs towards Meets); an LLP and a Private Limited company with the same name are treated as the
      same holder (errs towards Meets). Three cautious misses (a covered scope judged not covered or partly; a scope
      only "as detailed in Annexure" read as unreadable where not covered was expected).
    * *Contract value inclusive of GST.* The minimum-value check takes the largest quoted amount, which may include
      GST (a ₹5.47 Cr "Grand Total" whose value before GST is ₹4.63 Cr counted against a ₹5 Cr minimum).
    * *The judge can still move a verdict between runs when both readings agree* (a project read as `close` in one
      run and `same` in the next, both readings agreeing each time). Check: the judge reasons of any new Meets.


### Profile-test fixes (`feature/evidence-pq-fixes`)

Found on six VGIL-profile tenders (CBS, ERP, e-gov portal, DC/IaaS); general rules, no tender names in code.

1. **Misread rules.** Entity lists are split per item ('Company/LLP/Partnership/Co-operative Society'); an item the
   parser does not know makes the list unable to refute (Unable to Verify + review, never Does Not Meet). 'Valid
   ISO/CMMI certification' is any valid ISO or CMMI. Certificates named as 'certified X', 'X certified', 'X
   Certification' (up to four words) are searched by name; 'by a CERT-In empanelled agency' is an auditor, not a
   certificate. A copyright / IPR registration does not expire (holder under a former name is noted). A certificate
   edition issued after the bid date is not the one in force. 'Profit in at least N of the last M years'. 'In India'
   is met by any Indian state; 'preferably X' is a note; 'specify the nearest support centre' is a statement the
   bidder makes. Segment turnover is not proved by the MoA unless the tender names the MoA. 'N employees, including
   <roles>' is a total headcount; '(100) employees' is read.
2. **Missing checks and routing.** Liquid assets (CA certificate, else balance-sheet section sub-totals of the year
   asked; an older year is at most Partially Meets). Product ownership (copyright / IPR registration per product
   named; none -> Unable to Verify; never Does Not Meet). OEM authorisation letters (a conditional 'if applicable'
   letter is a declaration). POA / board resolution is proved only by that document. Forms of particulars and rows
   that are only the buyer's rights or counting rules are declarations. ITRs / audited statements named as a
   financial row's only proof are checked for the row's years. A template document is never cited under a Meets.
3. **Experience judging.** Proof-document clauses are removed from judge attributes and from the alternatives split;
   '20 or more' is not an alternative. A per-project scale ('20 or more branches') is never core: a project that
   shows the work but not the scale is close, with the scale named. Counts of banks / societies / clients (up to
   three digits) are counted in code. A completion-type letter that says go-live is still to come is not completed
   work. Unable to Verify names the closest project and what it lacks. Disagreeing readings keep the cautious verdict.
4. **Retrieval for counted rows.** 'At least N clients' reads up to 24 candidates (2N+4, at least 12), and a
   completion / go-live / client certificate of the same client filed under another PMS record is attached by the
   client's distinctive name words.

### Profile-test fixes, round 2 (mechanisms of `fix_regression/ERROR_LEDGER.md`)

* **Status at a date.** "Live / operational as of <date>", "as on date of bid" leave the judge's attributes; code checks
  the date: a project whose earliest quote-backed date is after the row's reference date (else the bid date) does not
  count.
* **Set conditions.** "N projects (including X)", "… along with one for a PSU …", "… of which one for …": X is not
  asked of every project. At least one deciding project must show it, otherwise the row is at most Partially Meets
  naming X.
* **Two judge readings.** The second reading answers against the first reading's attributes. The two are merged per
  project and per attribute: shown only where both readings show it, work type the more cautious one, an alternative
  only if both name it. A project only one reading lists counts for nothing. The merge never shows more than either
  reading; the single-reading verdicts are kept in the trace and their disagreement in needs_review.
  (`QUALIFY_JUDGE_MERGE=verdict` restores the older "more cautious verdict" rule, for comparison only.)
* **Manner is not an alternative.** "Directly or via an authorised service provider", "on its own or through a
  partner" are removed before alternatives are split.
* **Named proofs.** The proof of an office the row names (trade licence, rent / lease agreement, shop & establishment
  …) is a part. A proof kind the row names (certificate of incorporation, audited statements, ITR, CA / statutory
  auditor's certificate, solvency, Udyam, MoA, EPF / ESI) that PMS does not hold at all is a part, so the row
  cannot be a plain Meets on other papers.
* **Place of registration.** "A registered company in <State>", "incorporated in the State of <State>": the CIN's RoC
  state. A different state is verified non-compliance (Does Not Meet) with needs_review, because tenders often state
  the place loosely in one document.
* **Certificates in force.** A CMMI certificate dated after the bid date is not the one in force; a re-print of a
  running ISO cycle (initial registration before the bid date) is. "Valid ISO/CMMI certification" (no standard named)
  accepts any valid one, with a note. SOC 1/2/3 and PCI DSS are read as certificate names.
* **Other.** "OEM or authorised partner" is either. "In any one of the last N years" for turnover. "N permanent / full-time
  employees" with PF / ESI registration parts. Balance-sheet sub-totals must add up from their lines. Value rows read
  award documents to page 10. Co-op / bank clients are value candidates unless government clients are asked.
  Distinct clients are never merged on generic words (district, central, co-operative, bank …). Milestones still in
  progress ("under implementation", "UAT in progress", "go-live awaited") are pending, while support after go-live
  ("on-going with operations and maintenance") is not. Counted rows read up to 48 candidates.
* **Hand-over from extraction.** `variants` (other versions of the same condition) are named in the explanation with
  needs_review. A row's own needs_review is kept. Conditions held only in a row's `parts` are listed as "not
  checked" with needs_review; they are not judged and do not change the verdict.

### Company papers (`issue/company-papers`)

* **Damaged balance sheet** (`balance.py`). Where a section's sub-total and lines disagree, a reading is used only when
  the whole sheet balances with it and no other reading does. A sheet that does not balance as read is flagged, also
  when a line and its sub-total agree. Such a sheet can support Meets, never Does Not Meet; an amount inside the
  difference is Unable to Verify. Known side effect: a right sheet can be flagged when one of its lines is not read.
* **Vendor's letter "if applicable"** (`letter_if_applicable`). Not due when a work is registered to the bidder and a
  client's order or certificate calls it the kind of product the row and the tender name. Proposals and brochures are
  not used. Otherwise the row stays a declaration.
* **Enterprise class.** MSE / MSME rows are decided by the Udyam entry in force on the bid date.
* **Staff on a past date.** A later EPF return with at least the number asked, within 12 months, gives Partially Meets
  (it was Unable to Verify). It never gives Meets or Does Not Meet.
* **Foreign bidder's duty.** Shown with `basis: not_applicable` (Unable to Verify, no action) once the bidder's CIN is
  quoted. Readers of `basis` should count it apart from evidence gaps.
* **ISO lists.** Every standard is a part, with or without a year; "ISO 20000" accepts 20000-1; an "or" list needs one.
* **Prescribed in another clause.** A row that names certificates or a turnover share only by clause reads the tender's
  own rows (`Ctx.rows`). Its verdict then depends on those rows too, which `criterion_fingerprint` does not cover:
  `check-link` can call it unchanged after such a row changed.
* **Papers the row names** (`papers.py`, `proof_papers` in `verdicts.json`). Each named paper is found, not on file, or on
  file for other years only. A paper no check opened is cited. CA certificates, copyrights, trade marks and OEM letters
  are reported only when the row's own check used them, because their kind does not say what they are about. The report
  never changes a verdict or a basis.
