# Tender Rubric Extraction

A private, local-first application that reads a tender (base RFP plus its corrigenda, addenda, pre-bid replies and
date-extension notices) and produces its **evaluation rubric**: tender details, evaluation method, every eligibility
(pre-qualification) row, every technical-scoring row with its slabs and CV sub-marks, the before/after of every
amendment, and the tender's ambiguous wording. Every row the model returns is then checked **in code** against the
tender's own page text; nothing is accepted because a model said so.

**LLMThing is the only AI backend.** There is no code path, SDK, URL or fallback for any other provider; a test
(`backend/tests/test_rubric_secrets_and_providers.py`) fails if one appears. PyMuPDF, Tesseract and ReportLab do the
non-AI work.

The approach and much of the code are ported from the Bihar iTES engine (`ites-cli/lib/rubric.py`, `doc_extract.py`,
`page_reader.py`, `llm.py`); each ported function names its source.

## Setup (Linux)

```bash
sudo apt-get install -y tesseract-ocr          # tie-break reader for disputed OCR values (5.x tested)
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.txt
(cd frontend && npm ci)
```

### Credential

Use a dedicated LLMThing **app key** scoped to the models below. Put it in
`~/.config/tender-extraction/llmthing.json` with mode `0600`:

```json
{"base_url": "https://llmthing.vanshraja.me/v1", "api_key": "llm_sk_...", "app_id": "app-..."}
```

- `LLMTHING_API_KEY` overrides the file; `LLMTHING_CONFIG_FILE` points at another file; `LLMTHING_BASE_URL`
  overrides the URL. The base URL must be an LLMThing host (or loopback); anything else is refused.
- The LLMThing CLI profile (`~/.config/llmthing/config.toml`) is **never read**: on these servers it holds an admin
  token. Setting the old `LLMTHING_PROFILE` / `LLMTHING_CONFIG` variables stops startup with an explanation.
- A key file readable by group/others is refused.
- The key is held in memory only. It is not written to job files, telemetry, cache keys or logs, and never appears in
  an error message (tests check all of these).
- Every request sends a `User-Agent` header (the gateway sits behind Cloudflare, which rejects Python's default).

Models used (fixed in `backend/app/settings.py`): `gemma-4-26b-a4b` (rubric extraction), `lightonocr-3-4b` (main page
reader), `xiaomi-ocr-0` (check page reader).

## Run

```bash
# web app (binds to localhost only; the upload interface has no authentication)
.venv/bin/python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
(cd frontend && npm run dev)        # or: npm run build, then FastAPI serves frontend/dist

# command line, no web app
.venv/bin/python -m backend.app.rubric_cli --rfp RFP.pdf [--rfp PART2.pdf] \
    --amendment Corrigendum-1.pdf --amendment notice.html [--file unsorted.pdf] --out out/
```

The CLI writes `rubric_raw.json` (the model's answer before normalisation and validation), `rubric.json` (after),
`pages.json` (every page's text and how it was read), `telemetry.json` (every LLMThing call: purpose, model, thinking,
max_tokens, finish_reason, token usage, seconds) and `rubric-report.pdf`. Exit code 0 = complete, 2 = incomplete,
1 = failed. Its page cache (`out/page-cache`) means a rerun does not repeat image reading.

- `--revalidate OUT_DIR` re-runs normalisation and validation on `rubric_raw.json` + `pages.json` with **no**
  LLMThing call (after a validator change).
- `--pages-only` only reads the pages (image reading where needed) and writes `pages.json` + `telemetry.json`.

### Extraction options

Defaults since benchmark round 1 (8 small real tenders + Bihar, hand-built keys): **sectioned, first call thinking
off, repair off, tq page images on** (sectioned 86.7% vs single 84.4% validated; repair gave no gain). The
"How the pipeline works" section below describes the single-mode call policy, which sectioned mode applies per
section.

| CLI flag | Setting | Default | What it does |
| --- | --- | --- | --- |
| `--first-think on\|off` | `RUBRIC_FIRST_THINK` | `off` | thinking on the first extraction call; the retry policy is unchanged |
| `--mode single\|sectioned` | `RUBRIC_MODE` | `sectioned` | `single`: one iTES call, max 3 calls. `sectioned`: three focused calls on the same input asking for parts of the same schema with the same rules: (a) tender_meta + evaluation_method + corrigenda_changes + ambiguities (amendments in full, the RFP's dates / fees / selection-method / evaluation pages), (b) pq_criteria (eligibility pages), (c) tq_criteria incl. key-personnel / CV sub-tables (technical-evaluation pages). Pages are chosen with the same key-page scoring (table header + continuation pages); the whole RFP is sent when it fits. The answers are merged and go through the same normalisation and validation. Per section one thinking-off retry (cut off / not JSON) and one targeted retry (completeness gap); max 6 calls |
| `--repair on\|off` | `RUBRIC_REPAIR` | `off` | after validation, ONE focused follow-up call per section whose gap the source shows (an amendment date change not recorded; a key-personnel table with many marked sub-criteria but none in the rubric; fewer rows than the table numbers), naming the gap; then validation again. Counts within the ceiling; a repaired section is kept only if completeness does not get worse; code never fills values |

| - | `RUBRIC_TQ_IMAGES` | `on` | the tq section also gets up to 4 page images (the gateway limit per prompt) (~1600 px, same tq page scoring) of the technical tables; the image is authoritative for which mark belongs to which row / slab (text layers sometimes put a marks column one line off) |

Always on, within the ceiling: after validation, ONE targeted retry of a section whose problem the source shows -
details when the original submission date is not on a deadline line (e.g. the publication date was taken); pq when
rows' text is found neither in the RFP nor in any amendment (truncated clause, amendment applied to the wrong clause),
or when numbered clauses on the table pages (1, 2 ... / 3.1, 3.2 ... / (1), (2) ...) are missing from the rubric (same
for tq). Validation also: drops corrigenda entries that restate the tender's own details (no 'before', before ==
after, or a 'before' not in the RFP with an 'after' the RFP already says) into warnings; nulls a tender_meta date /
amount / number that appears in no uploaded page; finds an amended row's text in the amendment and cites that page;
`original_bid_open_date` is asked for, and otherwise derived from the model's own opening-date change chain (or equals
the final date when no amendment changes it).

Round 3 additions (deterministic unless stated):
- **Snap to source**: every row's quote (or requirement text when the quote is empty) is aligned to the page text
  (default and reading-order text layers; base RFP, then amendments) by order-free token alignment; at >= 90% of its
  words it becomes `source_spans` (at most 4 exact page substrings with file + page), the row's pages come from them,
  and the model's quote is kept as `quote_by_model`. Below that the row stays `not_found_in_source`.
- **Clause expansion**: `clause_text` is the verbatim text from the row's clause number to the next number of the
  same level (across page breaks, tables included). A printed "Max Marks: N" there sets `max_marks`; a slab above it
  becomes an ambiguity; per-unit rules become `marks_per_unit` / `unit` / `cap`; exact-duplicate slabs are dropped.
- **Amendments section** (sectioned mode, model): up to 2 amendment files that are over 2 pages or table-like
  (query / reply / amended clause) get their own call first, on that file's text alone; their changes go into
  `corrigenda_changes` and are given to the details / pq / tq calls to apply. Ceiling 8 calls.
- **Details**: `tender_fee` (document cost), `processing_fee` (e-procurement / portal fee), `other_fees`, and the
  bid/no-bid fields `estimated_value`, `contract_duration`, `work_location`, `pre_bid_meeting`, `submission_mode`,
  `consortium_jv_allowed`, `mse_startup_relaxations`, `performance_security`, `scope_summary`, `domain_keywords`
  (null when not stated). `field_sources` lists every document stating a field; code takes the base RFP's value, else
  the latest amendment's, else a notice's, and records disagreements as ambiguities. Values with numbers must appear
  on some page; text fields need their evidence quote on some page; otherwise null. Pages about EMD / fees / validity
  are always in the details call. With no extension in any amendment or change, the original deadline is the final
  one; an opening date before the submission deadline is nulled.
- **Round 4 policy**: validation corrects with exact source evidence, flags, or nulls only an invented date or money
  amount (no form of it - any date format incl. two-digit years, digits without separators, lakh / crore - on any
  uploaded page). Text and structured fields are never nulled: they keep an evidence status in
  `validation.meta_evidence`. A corrigendum / pre-bid reply entry is never dropped for an empty or unfound 'before';
  only before == after, replies without new text ("as per RFP", "no change", "refer Corrigendum-N" ...) and notice
  entries that restate the RFP are dropped, each with its reason. Unnumbered rows whose text is in no document are
  dropped and logged. Amended rows cite "<amendment file> p.N". Every long or table-like amendment file is read by the
  amendments section, in 15-page chunks, up to 6 calls (sectioned ceiling 12).
- **Round 5**: a change is a change only if before and after differ in meaning (dates ignoring time / format, amounts
  ignoring separators / currency / GST wording, text ignoring added qualifiers); a 'before' of "not stated" with a value
  the RFP or a notice already states is a fill (the value goes into tender_meta when that field is empty). Files that
  repeat the base RFP (>= 80% of their 5-word shingles) are ignored. A notice (no amendment wording: corrigendum,
  addendum, amendment, extension, revised, modified, pre-bid, clarification ...) is a source of tender details only:
  it creates no changes and no criteria, and gets no amendments call. A technical parent row whose sub-rows add up to
  its marks becomes a header (`is_group`, `group_max`, `max_marks: 0`); sub-rows that do not add up are flagged.
- **Confidence gating**: every PQ / TQ row and change has `confidence: {status: verified|review, reasons}`; tender_meta
  and evaluation_method fields are in `field_confidence`; `confidence_summary` has counts per section, the top reasons
  and the review list (also in the PDF, the UI and metrics.json). Decided by code from evidence only: exact spans,
  the row's numbers in its clause (tolerant of format: dates, digits, lakh / crore, number words), the printed max and
  total, no unconfirmed OCR value, the change's new text in its amendment and applied to the row, meta values matching
  the documents' printed schedule or found by meaning next to their label, no conflicting document. Reason codes:
  no_exact_span, unconfirmed_ocr, no_clause_number, clause_not_located, number_not_in_clause, printed_max_mismatch,
  total_mismatch, group_mismatch, amendment_file_unknown, amendment_text_not_found, change_not_applied, conflict,
  schedule_mismatch, inferred_no_evidence, method_not_in_text.
- **metrics.json** (CLI out dir and job dir): seconds per stage, per file, per OCR page (each reader, Tesseract,
  pictures), per model call (section, purpose, tokens in/out, images, outcome), per validation step, normalise and
  report build; counts of pages, OCR pages, rows and every correction by type, plus retries fired.

Telemetry records each call's `purpose` and `section` (`all`, `details`, `pq`, `tq`); `rubric.json` →
`extraction` records the mode, the ceiling, each section's context, the gaps found and each repair's outcome.

## How the pipeline works

1. **Upload.** Base RFP PDFs and amendments (PDF, HTML or TXT) arrive in separate fields; files that arrive
   unlabelled are sorted with iTES's name and first-page heuristics. HTML becomes text by stripping tags. Amendments
   with the same text (whitespace ignored) are dropped as duplicates (iTES). Amendments are ordered by the
   publication date printed in their text or file name, else by upload order; the basis is recorded.
2. **Page reading, text first** (iTES `doc_extract`). Each PDF page's typed text comes from PyMuPDF. Only a page
   whose typed text is thin, or whose embedded picture carries content the text does not, is read from the image:
   - by **two readers** with thinking off: `lightonocr-3-4b` (main) and `xiaomi-ocr-0` (check);
   - every amount, date or ID (any token with 4+ digits) that only one reader saw is marked `⟨?⟩` (UNCONF);
     Tesseract then breaks ties on disputed values;
   - a page where the readers agree on almost nothing gets an "unclear page" note; pictures inside typed pages
     are read separately;
   - a repetition loop or refusal is read once more; output that is cut off (`finish_reason: length`) is read again
     as two overlapping bands, then four (from the POC); a page that stays cut off is a failed read, never partial
     text.
   Pages are cached per job; failed pages are never cached, so they are retried on resume. Unread amendment pages
   are reported as warnings.
3. **Rubric extraction** on `gemma-4-26b-a4b`: iTES's system prompt and schema verbatim, plus five additions, each
   justified by a bake-off error (see `backend/app/rubric/prompt.py`): `tender_processing_fee` / `other_fees`; a
   top-level `ambiguities` list with page and exact quote; a per-row `source_quote`; null weights / formula /
   normalisation for L1 and RFQ tenders; every changed submission **and** opening date as its own before/after
   entry per amendment. The whole RFP text is sent when it fits (the POC's input budget: `min(context x 0.55,
   context - output - 256)` tokens at a conservative 3 characters per token); otherwise iTES's key-page selection
   (anchor pages for eligibility / technical / evaluation tables plus up to four continuation pages each).
   - Call 1: thinking ON, temperature 0, `max_tokens` 14000, JSON output.
   - If that answer is cut off, empty, not JSON, or its reasoning is a repetition loop: **one** retry with thinking
     OFF (`max_tokens` 12000).
   - Then the completeness check (iTES `_rubric_problem`); if it fails, **one** targeted retry naming the gap.
   - Hard ceiling: **3 extraction calls per tender**. Then `RubricError` (no tender details, no eligibility rows,
     no technical rows for a QCBS tender, or no usable answer) or the result kept with `extraction_warning`.
4. **Deterministic validation** (`backend/app/rubric/validate.py`; no model checks itself):
   - *Evidence*: each row's `source_quote` (or requirement/description) must be found word for word in the page
     texts (whitespace, bullets incl. private-use glyphs, PDF line-break hyphens normalised; a row may run over a
     page break). The row's page is set from where the text was found; a different model citation is kept as
     `page_cited_by_model` with a warning. For a paraphrased row, the page is located from phrases of it that are
     printed word for word, and the row stays flagged. Text not found: `evidence_status: not_found_in_source`,
     `needs_review: true`. Statuses `mechanically_verified` (typed text), `visual_source_verification_required`
     (OCR page) and `source_mismatch` come from the POC.
   - *Numbers*: thresholds, `numeric_rule` values and years, `max_marks`, slab marks and bounds must appear in the
     row's source text or the table it sits in; otherwise a warning.
   - *Completeness*: tender details present, eligibility rows present, technical rows add up to the stated total
     (rows grouped by `rfp_sl_no`, so a criterion split into parts is fine), QCBS has technical rows.
   - *Method*: L1 / RFQ get null weights, formula and normalisation (what the model gave is kept under
     `cleared_by_validation`); the stated method must match the tender's own wording.
   - *Amendments*: each change's "before" must be in the base text (or an earlier amendment) and its "after" in the
     cited amendment; the submission / opening dates each amendment prints are read from its text and every step
     must have an entry with the right "before"; the final dates must equal the latest amendment's; a non-date
     change the amendment does not contain is flagged.
   - *Contradictions*: a number in words that disagrees with its digits ("seventy (75)", or an amount in figures vs
     "Rupees ... only") is added to `ambiguities` even if the model missed it; model text that rewrites such
     wording ("seventy-five (75)") is a warning.
   - *Key dates*: the original submission date must sit on a last-date / deadline / due-date line of the RFP.
   Dates and values are never rewritten by code (only page references are corrected); every finding is a warning.
5. **Output**: `rubric.json` (tender_meta, evaluation_method, corrigenda_changes, ambiguities, pq_criteria,
   tq_criteria, `validation` with per-row evidence status and every warning, `extraction` with every call's tokens
   and finish_reason) and a ReportLab PDF (cover, tender details, eligibility table, technical score sheet with
   slabs and CV sub-marks, amendments before/after with the date chain, ambiguities, validation warnings, page
   references). An unresolved completeness failure marks the job **INCOMPLETE** and blocks both downloads.

   Optional row fields added for eligibility completeness (absent on most rows; old readers can ignore them):
   - `pq_criteria[].variants`: the tender states ONE requirement in different versions (tender text / checklist / portal page).
     `[{"text", "page", "file", "quote", "clause", "governs": true|false, "difference"}]`, exactly one with `governs: true`, listed
     first. The row's `requirement` / `source_quote` / `rfp_page` are the governing (stricter) version, `needs_review` is true and
     `review_reasons` says why. Every quote is checked against its page; a version that is not printed is removed.
   - `pq_criteria[].applies_to_bidder_type` (existing field) is filled when a row binds only one kind of party: `consortium`,
     `cloud_service_provider`, `oem`; empty or `all` = every bidder. A rule against consortia binds every bidder.
   - A paragraph of running text that states several bidder conditions gives one row for each (`separate.py`), each quoting its own
     words; `extraction.harvest.separated` counts the rows added. A numbered table item stays one row, except for a prohibition in it.
   - `pq_criteria[].deleted_by` `{"file", "page", "quote"}`: a corrigendum deletes this clause. The row stays in the list with
     `status: "deleted"` and its `stage` unchanged; a live bid condition is stage `bid` AND status `active`. The deletion must be printed in
     the corrigendum. `deleted_text` (a list of the same objects) = only a part was taken out of the `requirement`.
   - An amended row's `requirement` states the new value; `requirement_before`, `amended_by` and `amendment_text` keep the change. A
     change that could not be placed leaves the text alone and sets `needs_review` with a reason (`amend.py`).
   - Only the authority changes a tender (`authority.py`): a bidder's query answered "As per RFP", "no change", "not accepted" ... is
     dropped from `corrigenda_changes`; when the speaker is unclear the change stays listed with `speaker: "unclear"`, the row keeps its
     text and gets `amendment_text`, `needs_review` and a reason. Final dates follow the last accepted amendment, the original is kept.
   - `status: "not_applicable"` with `applies_if`: a condition for a case the tender itself rules out.
   - Listed documents (`documents.py`): a paper that proves a registration or qualification is added to `evidence_required` of the bid row it
     proves, or becomes a bid row; "if available" sets `applies_if: "optional: ..."` on a live row. `extraction.harvest.documents` counts both.
   - `counting_rules` of an experience row also holds the tender's rule on which projects or papers count (repeated in `evidence_required`).
   - The EMD / bid security is a row of its own at stage `submission`: a formality, never a judged bid condition.
   - `pq_criteria[].parts` holds only restatements for display: nothing in it needs a verdict of its own.
   - The fact audit (`fact_enrich.py`) only completes a row from its own clause; papers it names go to `evidence_required`. What it named but
     did not add (another clause, letterhead ...) is listed in `extraction.fact_enrich.left_off`.
   - `extraction.harvest.restored`: texts that were folded into other rows step by step and whose threshold or rule was then judged nowhere;
     they are rows again (`nothing_lost`). `consolidated` and `other_gate` list what the clean-up steps merged and relabelled.
   - `extraction.unanswered`: `[{message, affects_conditions, corrigendum_unread}]`: questions the model never answered (after the retries and
     the step's own second try) and parts the smaller model read in place of the main one, one entry per step. While a corrigendum is unread
     `validation.status` is `incomplete` (CLI exit code 2), because values may be the old ones. The same sentences are in `validation.warnings`, the job's `issues` and the
     server log; when conditions, stages or marks can be affected also in `tender_meta.extraction_warning`. HTTP 5xx is retried after 5, 20 and 60 s.
   - `stage_check: "none"` on a row (optional): the stage check called the text nobody's condition. The row is never dropped: it stays a
     `submission` row (a formality, not judged) with its words and page, is folded into nothing and changes no judged row.
   - When the value a condition points at is not found with certainty, its `requirement` ends with "[value not found in the tender documents: ...]"
     and the row has `needs_review` with a reason.
   - A condition that points at a field of the bid details ("as indicated above") carries that field's label and value at the end of its
     `requirement`; the part "Value printed in the bid details" names the page (`pointers.py`).
   - `evaluation_method.category_minimums` entries filled by code ("minimum 70% in each of the parameters") also have `page` and `quote`.
   - `evaluation_method.marks_check` (`marks.py`, only when the technical rows and the total differ): `verdict` = `total_corrected` (the total was
     technical + financial; the model's value is in `total_technical_marks_by_model`), `rows_recovered` (rows with `recovered_from_table: true`, to be
     reviewed), `tender_inconsistent` (every printed row is there: listed under `ambiguities`, the rubric is complete) or `unresolved` (incomplete).
   - `evaluation_method.marks_reliable`: `false` = nothing may be scored on the technical marks, `marks_note` says why in plain words (the rows
     do not add up to the total, the tender contradicts itself, or it prints more than one scoring table); `true` = they fit; `null` = nothing to compare. The rows of an
     unreliable table also have `needs_review`. `tq_criteria[].max_marks_from_steps`: the marks were read as 0 and taken from the row's highest step.
   - `tq_criteria[].raw_max_marks` and `marks_scale` (`{"raw_total", "scaled_to", "factor"}`): a section scored out of A and scaled to
     B; `max_marks` is the scaled value, slabs keep the printed marks.

### The previous flow (opt-in)

The POC's requirements report + qualification report flow (gemma primary reader with a lightonocr "reviewer") is no
longer the default. Its code and tests are kept and still pass, behind `TENDER_LEGACY_REPORTS=true` (routes under
`/api/legacy`, a "Legacy reports" link in the UI). In the default flow `lightonocr-3-4b` only reads page images; it
never reviews clauses.

## Analysis screens

The web app opens on a list of analysed tenders. Each tender has eight sections in a side navigation (a tab strip on
tablets), each with counts and markers for amended values (violet) and items to review (amber):

| Section | What it shows |
| --- | --- |
| Overview | reference, authority, estimated value, submission deadline and bid opening (amended values marked), EMD, fee, method, duration, location; how bids are evaluated (weights, minimum score, formula, envelopes, stages); documents analysed; verification by section |
| Key dates & fees | every date with its original and current value and a timeline; EMD, tender / processing / other fees, bid validity, performance security as printed (with a lakh / crore reading aid); bid security, relaxations, submission and JV rules |
| Eligibility | bid-stage requirements grouped by category (financial, experience, personnel, certifications, legal, integrity, bid security, JV ...), with threshold, evidence to submit, stage, source and check; search, category, review and amended filters; rows expand to the full requirement, original vs amended text, parts, rules, personnel / equipment / certification lists, the verbatim quote, file + page and the clause text |
| Technical evaluation | criteria -> sub-criteria -> slabs as a tree; marks roll up, the total is compared with the stated total, and a criterion whose sub-criteria do not add up is flagged; key personnel with the qualification rows that name them and their CV marks |
| Amendments | the documents in order (base RFP, A1, A2 ...); per item, original -> each amendment -> current, old values struck through; a by-document view of every change |
| Other conditions | submission, price-bid, later-stage and post-award requirements; contract terms; other evaluation rules |
| Review items | items code could not verify (with reasons and links to the row), ambiguities in the tender, possible gaps, validation notes, corrections |
| Reports & downloads | the PDF report (preview / download), rubric.json, CSV exports, a print view with every section, and how the analysis was produced |

Every source reference opens the cited page of the tender (rendered on the server, with the quoted text highlighted)
when the tender files are part of the job. The view model is built in the browser by `frontend/src/lib/adapter.js`
from `rubric.json` as it is; missing or partial fields are shown as "Not stated", and fields the screens do not lay out
are listed under the row so nothing extracted is hidden. The parent / sub-criterion tree is read from the serials
(`3(a)` under `3`, `III.1.a` under `III.1`), the same way the pipeline groups technical rows; amendment histories join
changes by what they set (dates), the row they change, or their wording (a chain, or two documents stating the same
change).

Read-only endpoints for the screens (`backend/app/job_views.py`, additive): `GET /api/jobs` (list), `GET
/api/jobs/{id}/files`, `GET /api/jobs/{id}/files/{name}` (PDF inline; text files as plain text),
`GET /api/jobs/{id}/files/{name}/pages/{n}.png?q=` (one page, `q` highlighted), `GET /api/jobs/{id}/metrics`.

### Opening an existing rubric.json

A rubric produced earlier (CLI or benchmark run) can be opened without running any extraction, from the home page
("Open an existing rubric") or `POST /api/jobs/import` (`rubric`, optional `report`, optional `sources`), or:

```bash
.venv/bin/python -m backend.app.job_import BENCH_DIR --sources SOURCES_DIR [--label TEXT]
```

The rubric is stored as given; the PDF report is copied or built with the pipeline's own report; an imported job cannot
be resumed. Jobs (including imported ones) are removed after `TENDER_JOB_TTL_HOURS` (default 24).

### Frontend checks

```bash
(cd frontend && npm test)                       # adapter tests + completeness check on the example tender
RUBRIC_FILES=out/rubric.json:other/rubric.json npm --prefix frontend run check:completeness
```

The completeness check renders every section and counts rendered eligibility rows, technical rows and amendment changes
(both in the history and by document) against `rubric.json`; it fails if any is missing.

## Evidence matching against PMS (CLI only)

`backend/app/qualify` checks a rubric's bid-stage eligibility criteria against the company's documents in PMS
(read only: GET of read commands, nothing else) and writes Meets / Partially Meets / Does Not Meet / Unable to
Verify verdicts with verified document citations. Missing evidence is never turned into Does Not Meet. Hybrid
(deterministic rules first, LLMThing for experience similarity and fact extraction) is the default; `--no-llm` is a
diagnostic comparison mode only. Details, schema and design: [backend/app/qualify/README.md](backend/app/qualify/README.md).

```bash
.venv/bin/python -m backend.app.qualify_cli run --rubric BENCH/rubric.json [--criteria PQ-3,PQ-6] [--out DIR]
.venv/bin/python -m backend.app.qualify_cli run --rubric BENCH/rubric.json --no-llm --replay-pms RUN/pms_cache
.venv/bin/python -m backend.app.qualify_cli compare RUN_A RUN_B
```

## Bake-off (model choice)

One identical prompt (the exact iTES rubric prompt on real Bihar iTES RFP text, pp. 7, 8, 10-13, plus the two real
eProc date-extension notices), scored by an independent script against an answer key built by hand from the tender
**before** any call (74 checks; the models never grade themselves).

| Run | Model | Thinking | Score | Time | Output tokens | Main errors |
| --- | --- | --- | --- | --- | --- | --- |
| 2 | gemma-4-26b-a4b | on | **68/74** | 65 s | 8,923 (3,314 thinking) | opening chain skips the 13.11 step; TQ-1/2 cited p.12 (p.11); invented QCBS weights/formula; saw "seventy (75)" in thinking but did not flag it; processing fee missing |
| 1 | gemma-4-26b-a4b | off | 62/74 | 35 s | 4,769 | original deadline 07.10.2026 (start date; correct 28.10.2026); opening-date changes missing; PQ-6..10 cited p.10 (p.11); no CV sub-marks; invented QCBS weights 1.0/0.0 + formula for an L1 tender; rewrote "seventy (75)" as "seventy-five (75)"; processing fee missing |
| 3 | gemma-4-26b-a4b | on (repeat of 2, temp 0) | **0/74** | 154 s | 20,000 (all thinking) | thinking loop ("Final check on TQ-6..." ~90 times); empty answer |
| - | webworld-8b | - | 48/74 | - | - | copied the schema's example values (pass mark 60, weights 0.7/0.3, pages p.16/p.21) |

Configuration chosen from this: extraction on gemma-4-26b-a4b with thinking on, temperature 0, 14000 tokens, JSON;
one thinking-off retry when the answer is cut off / empty / looping; the deterministic checks above aimed at exactly
the errors seen. webworld-8b is not used anywhere.

## Limits and risks

- **One extraction model.** Accuracy has been measured on one tender (Bihar iTES); see the PR for the live
  end-to-end scores. Do not read them as a general accuracy figure.
- **Thinking-mode loops.** gemma's thinking-on call failed in 4 of 6 attempts so far (bake-off run 3; the live
  full-RFP call; the details and pq calls of the sectioned smoke run on pp. 7-13), each time spending ~14,000 tokens
  thinking with no answer; it answered in 2 (bake-off run 2; the sectioned smoke run's tq call). The thinking-off
  retry handles it, at ~2-3 minutes and ~22-42k tokens per wasted call. `--first-think off` exists to measure the
  alternative.
- **Page numbers.** Page references are PDF page indexes (1 = first page of the file). Models often cite the page
  number printed in the header instead; where the two differ the validator corrects the reference and warns.
- **webworld-8b** scored 48/74 and is not used.
- Paraphrased rows (most technical rows) cannot be verified word for word and are flagged for review; their page is
  corrected only when phrases of the row are printed on another page.
- Slab bounds the model invents to encode "more than" (7.01, 99, 999) are reported as "not in source" warnings.
- The date parser reads labelled schedule dates (last date / due date / deadline / opening); unusual wording may be
  missed, in which case no date warning is raised.
- OCR quality depends on the scan; values only one reader saw stay marked `⟨?⟩` and pages that cannot be read are
  listed, never guessed. The two-reader check covers amounts, dates and IDs (tokens with 4+ digits) only: a misread
  word is not caught (the live check read the Hindi "दृढ़ संकल्प" as "दूध संकल्प").
- The OCR models load on demand: the first page after a cold start can take minutes, and one live call returned
  HTTP 200 without a completion after ~300 s. Such responses are retried within the normal budget and failed pages
  are never cached, so a resume reads them again.
- LLMThing may log prompts and responses (30 days per its documentation); confirm that is acceptable for the tenders.
- Do not bind the unauthenticated web app to a public interface.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `LLMTHING_API_KEY` | unset | App key override (else the key file) |
| `LLMTHING_CONFIG_FILE` | `~/.config/tender-extraction/llmthing.json` | App key file |
| `LLMTHING_BASE_URL` | from the key file | LLMThing URL override |
| `TENDER_RUBRIC_CONTEXT_TOKENS` | `131072` | gemma context used for the input budget |
| `TENDER_RUBRIC_MAX_TOKENS` / `TENDER_RUBRIC_RETRY_MAX_TOKENS` | `14000` / `12000` | output limits of call 1 / retries |
| `LLMTHING_ANALYSIS_INPUT_FRACTION` | `0.55` | share of the context the input may use |
| `LLMTHING_MAX_CONCURRENT_REQUESTS` | `2` | OCR page workers (two readers per page) |
| `RUBRIC_MAX_INFLIGHT` | `3` | cap on this process's in-flight LLMThing requests (all gateways share it). A refusal because the app is at its LLMThing concurrency limit is waited out with jitter (Retry-After honoured) within `LLMTHING_MAX_WAIT_SECONDS`; it never counts as an attempt or toward the call ceiling, and telemetry records `concurrency_waits` / `concurrency_wait_seconds` |
| `LLMTHING_TIMEOUT_SECONDS` / `LLMTHING_MAX_WAIT_SECONDS` / `LLMTHING_MAX_RETRIES` | `600` / `900` / `3` | per request; 429/502/503/504 honour Retry-After |
| `TENDER_LEGACY_REPORTS` | `false` | enable the previous requirements/qualification flow |
| `TENDER_JOB_ROOT`, `TENDER_MAX_UPLOAD_BYTES`, `TENDER_MAX_PAGES`, `TENDER_JOB_TTL_HOURS` | temp dir, 50 MiB, 300, 24 | jobs |

## Verification

```bash
.venv/bin/python -m pytest backend/tests
(cd frontend && npm run lint && npm run build)
```

The tests make no live calls: LLMThing is replaced by an in-process mock transport. The replay tests serve the real
saved bake-off answers (`backend/tests/fixtures/bihar_bakeoff`, a public tender; no bid data) and check that the
validators correct what the bake-off found wrong.
