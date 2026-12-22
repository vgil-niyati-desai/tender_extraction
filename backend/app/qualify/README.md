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
     "NIRF") are recognised as qualification conditions the register cannot answer, CMMI level and validity, a
     certificate's scope when the requirement names one ("ISO 9001 ... in providing housekeeping services"), the
     segment a turnover must come from ("of related services"), a criterion's own reference date ("as on
     31.03.2026"), an "or undertaking" alternative as an action. A formality inside a substantive criterion is an
     action and never lowers the evidence verdict.
   * experience extras: the judge is told what the tender is for ("similar" = similar to this tender); a minimum
     contract value is checked in code against amounts quoted on the project's pages (an LoI/work order is read too
     when a value matters); "work order & go-live certificate" needs both; a judge reason that contradicts its own
     "match" is flagged for review; "with N employees on its payroll" becomes a headcount part.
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
    seconds, error?
  }]
}
```

`metrics.json`: `mode`, `total_seconds`, `needs_review`, `consistency_forced`, `fact_check`, `considered_not_used`, `stages_seconds` (identity, classify, retrieve, retrieve+rules, extract,
judge), `per_criterion_seconds`, `llm` (calls, by_purpose, by_model, tokens, seconds, errors), `pms` (network_calls,
cache_hits, replayed, errors, seconds, by_command), `evidence_items`, `rejected_quotes`.

## `--no-llm` (diagnostic)

A thin switch, not a second implementation: `QualifyLLM(enabled=False)` makes every model call return nothing. The
same retrieval (minus LLM queries and shortlist), rules, policy, schema and report run. Experience criteria are then
Unable to Verify (similarity is not decided by patterns). Use it with `--replay-pms <hybrid run>/pms_cache` and
`compare` to see what LLMThing changes.

## Known limitations

These are known to be unreliable after the accuracy round. Each item says how it shows up, which way it errs, an
example, and what a person should check. "False Meets" items matter most: there the tool can say Meets when it should not.

### False Meets seen on the unseen fifth tender (frozen run, not fixed)

* **PQ-9 was a false Meets.** The tender asks for **two** government software development projects, each worth at
  least Rs. 5 Cr, in the last 5 years. The verdict was Meets on **one** project (the MLWB system).
* **PQ-10 was a false Meets.** The tender asks for **at least 2** live mobile application projects for State
  Government / PSU. The verdict was Meets on **one** project (the same MLWB system). Its cited quotes describe a
  portal, not a mobile app.

### Limitations

1. **Number of projects is not checked (errs towards Meets).** "Two projects" or "at least 2 projects" is met by
   one matching project; no code counts the matches against the number asked. How it shows up: the explanation
   names a single "Match:" project for a criterion that asks for two or more (PQ-9 and PQ-10 above). Check: count
   the matching projects against the number in the requirement.
2. **Attributes the judge accepts are not each proven by a quote (errs towards Meets).** The judge says which
   attributes a project shows. Code checks dates, value, client exclusions and work type, but not that a quote
   proves each named attribute. Example: "mobile app development" was accepted for a project whose cited quotes
   speak of a portal (PQ-10 above). Check: for each Meets on similar work, open the cited quotes and confirm each
   attribute.
3. **Registry and publication conditions are not checked (errs towards Meets).** Example: PQ-5 on the fifth tender
   was Meets on a "CMMI Maturity Level 5" certificate whose page says it "can be verified at
   www.ukcertifications.org.uk/verify". The tender requires the appraisal to be published on the official CMMI
   website. The tool does not look up registries, and it does not treat a certificate from a non-CMMI body as
   suspect. Check: look up the appraisal on the CMMI Institute's published appraisal results, and check who issued
   any certificate the tender expects from a named body.
4. **Two-digit years in the bid date are not parsed (errs towards Unable to Verify, and can skip the look-back
   check).** The fifth tender's final submission date "12.11.26 15:00Hrs" was not read, so the bid date was empty.
   Effects:
   * certificate validity was checked against the run date (2026-12-22) instead of 2026-11-12;
   * "last N financial years" windows that count from the bid date could not be set;
   * the experience look-back window ("in the last 5 years", PQ-9) was not applied at all, because there was no
     reference date.

   Verdicts it could affect there: PQ-5 (validity; the outcome is the same because the certificate is valid to
   2029), PQ-6 and PQ-8 (FY window), and PQ-9 and PQ-10 (look-back window, with old projects not excluded).
   Check: the bid date and its source in `verdicts.json` (`tender.bid_date`, `tender.bid_date_source`). If it is
   empty, the windows were not applied.
5. **Turnover, profit and net-worth wording (errs towards Unable to Verify).** On the fifth tender, PQ-6, PQ-7 and
   PQ-8 were Unable to Verify although PMS has the figures:
   * "last three years as on 31.03.2026" is not read as a year window (only "last N financial years" and explicit
     FYs are);
   * "net profit in each of the last three financial years" is treated as a turnover check with a ₹0 minimum;
   * the missing bid date (item 4) also blocked the FY window.

   Check: the audited statements for the years the tender means.
6. **Judge instability on borderline projects (errs either way; now resolved to the cautious side).** The same
   evidence can be read as `same` in one run and `close` in another, and the cited projects differ between runs.
   Two readings per criterion now keep the more cautious verdict and flag disagreement. If both readings agree
   wrongly, the verdict is still wrong, and a third run can still differ. How it shows up: needs_review "two judge
   readings disagree", or different "Match:" projects across runs. Check: re-run the criterion with `--criteria` on
   the saved cache, and read the cited projects.
7. **Value is taken from any quoted amount on the project's pages (errs towards Meets).** The minimum-value check
   takes the largest rupee amount quoted for the project. It does not know whether that amount is the contract
   value, a multi-year total or another figure on the same page. Check: the amount and its label in the cited quote.
8. **Certificate scope: requirement wording not recognised (errs towards Meets).** The required scope is read only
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
9. **Certificate scope: the LLM may accept a narrower scope as covering (errs towards Meets).** Example:
   "Door-to-Door Collection of Household Waste" was judged to cover "Municipal Solid Waste Management Services".
   For CMMI, only the model (DEV/SVC) is checked. An "appraisal scope shall include X" condition and the appraised
   organisational unit are not. Check: compare `scope_check.required` with `scope_check.actual` for every covered
   certificate.
10. **Certificate scope: cautious misses (errs towards Unable to Verify or Partially Meets).**
    * OCR-damaged labels ("fol1owing scope") make a scope unreadable.
    * Requirement words after the scope ("..., shall be submitted") can be read as a scope element, giving partly
      covered.
    * A scope covered by a seal can be read as noise and judged not covered instead of unreadable.
    * A very general scope ("Engineering Consultancy Services") can be judged partly covered instead of unclear.

    Check: the quoted scope on the certificate page.
11. **Staff counts by category or qualification (errs towards Unable to Verify or Partially Meets).** The staff
    register has designations, not qualifications or tender categories, so such parts stay Unable to Verify. A
    payroll proof showing fewer people than required gives a `shortfall` entry and needs_review, never Does Not
    Meet.

Held-out certificate-scope cases, scored against LLMThing (the sets were written without seeing the code):
* First set (12 cases): 5/12 correct at the scope freeze, 10/12 after the corrective pass, which fixed the general
  causes of its misses.
* Second set (23 cases, scored once after the corrective pass, not tuned): 10/23 correct. The misses were 7
  requirement phrasings not recognised (item 8), 2 false "covered" (item 9) and 4 cautious misses (item 10).
