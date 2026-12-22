# Condition-ledger evidence matching (`backend/app/evidence`) — test bed

CLI only, not wired to the app. A **test bed for replacing stages** of the existing matcher (`backend/app/qualify`,
`backend/app/qualify_tq`), not a second permanent matcher: each module below has the same inputs and outputs as the
stage it would replace, so a stage that measurably helps can be moved into `qualify/` and the old code deleted.
`qualify/` and `qualify_tq/` are not changed. No marks are computed.

```bash
python -m backend.app.evidence_cli run --rubric RUBRIC.json [--criteria PQ-1,TQ-3] [--replay-pms DIR ...] [--out DIR]
python -m backend.app.evidence_cli verify RUN          # re-fetch every cited page (GET only), PQ verifier
python -m backend.app.evidence.measure --key KEY.json --root BAKEOFF --targets TARGETS.json --ours-tag TAG --out R.json
```

Output: `verdicts.json` in schema `qualify/2` (fields only added): every PQ criterion as before, plus
`conditions` (the ledger), `ledger` (judged text, rejected proposals, uncovered phrases), `retrieval_log`
(searches, candidates with reasons, projects judged with the documents read and per-condition statuses, projects
left out), `kind`; technical-scoring rows under `tq_items` with the same fields. `report.md`, `metrics.json` as in PQ.

## Stages

| Stage | Module | Replaces in `qualify/` |
|---|---|---|
| 1. Condition ledger | `ledger.py` | `checks.classify` / `routed_types` / `unchecked_parts`, `experience.parse_attributes`, `qualify_tq.match.condition_text` |
| 2. Retrieval | `projects.retrieve` | `experience.retrieve` (+ `_llm_queries`, `_llm_shortlist`) |
| 3. Document reading | `projects.proof_set` | `experience._proof_docs` |
| 4. Matching | `projects.judge_project` + refutation, `company.judge` + refutation | `experience._extract` / `_judge` / `assess` (value, window, completion) |
| 5. Verdict | `pipeline.verdict`, `aggregate_projects` | `policy.combine` for these rows (the policy guards are reused) |

1. **Ledger.** The judged text is the requirement's own sentences: lists of documents to submit, sentences that
   only name proof documents, and TQ marking clauses are removed. The LLM proposes conditions; code keeps one only
   when its `tender_words` are found in that text (normalised; "A ... B" fragments in order). The completeness check
   in code finds every requirement-bearing phrase (numbers with years, amounts, percentages, registrations,
   certificates, financial measures, listings, client types, completion words, counts, office, staff, entity,
   declarations, periods); any phrase no condition covers becomes a `not checked` condition (a declaration phrase
   becomes `declaration`; an "as on <date>" next to a condition is a qualifier, logged, not a condition).
   Project conditions exist only when a past project's kind of work (`subject` / `years_experience`) is asked.
2. **Retrieval** (each source only adds; reasons kept per candidate): record fields of all PMS projects against the
   criterion's own words and synonyms; the PQ deterministic candidate set (client type, record value, window); PMS
   full-text search with the conditions' tender words and their 2-word phrases; an LLM screen over the compact list
   of all project records asked to include borderline ones. Top 8 judged; the rest listed under `left_out`.
   Embeddings were not used: the app's LLMThing key is not allowed `qwen3-embedding-8b`.
3. **Document reading**: per project, up to two completion-type, two award-type and one later document
   (addendum/extension), pages 1-4 each.
4. **Matching**: one call per project judges every project condition separately and quotes the page; the quote is
   verified on the page (else the condition is not proven). Code then checks what the amount is (contract value
   only; bank guarantee, tax, O&M/recurring charges never count; a tax-inclusive total that reaches the minimum only
   with tax is not proven), the threshold, award versus completion, and the date against the look-back window.
   A refutation call then tries to break every proven condition; an objection counts only with a quote verified on
   the pages; a quoted objection is settled by one adjudication call (valid → not proven; invalid → stays proven
   with a review flag). Company conditions: the PQ document checks gather verified quotes and computed figures,
   then the same judge / refute / adjudicate pattern decides each condition on its own.
5. **Verdict**: Meets only when every substantive condition is proven (declarations are actions); a contradicted
   condition with verified evidence → Does Not Meet (never for staff, listing, certificate scope, office or
   experience); no core condition shown → Unable to Verify; a certificate whose required scope is not shown →
   Unable to Verify; otherwise Partially Meets; `close` work caps at Partially Meets; projects counted once against
   the number asked; government clients dropped where the criterion excludes them; years of experience from the
   earliest quote-backed start of a matching project. The PQ policy guards then apply (verified ids only, template
   documents, record-only evidence).

## Reuse: what is imported and why

| Component | Evidence it is reliable | Decision |
|---|---|---|
| PMS client (`pms_client.ReadOnlyPMS`), auth, cache, replay | GET-only tests (`test_qualify.py::test_pms_client_*`); every run since the first | reused |
| LLMThing access (`qualify.llm.QualifyLLM`, `Gateway`) | all runs | reused |
| Quote-on-page verification (`quotes.verify_quote`, `EvidenceBag`) | `verify` runs: quotes re-found on re-fetched pages | reused |
| Extraction link / fingerprints (`link.py`) | `test_qualify_link.py` | reused |
| Report and `verify` (`report.write_outputs`, `verify.verify_run`) | used by every PQ run | reused |
| Period resolver (`experience.lookback`, `patterns.period`) | fixed and tested in the last fix round | reused |
| Policy guards (`policy.finalize` / `enforce_part`) | PQ tests | reused (the combination rule is replaced) |
| PQ document checks (turnover, net worth, profit, solvency, GST/PAN/ITR, incorporation, ISO/CMMI, staff, office) | dev key: company-level rows mostly agree (see results) | reused as **evidence gatherers only**; their verdicts are inputs, each condition is judged on its own |
| Criterion classification (`checks.classify`) | dev errors: GST/PAN/7 years/erosion skipped, "Registration and Experience" sent to tax check | **replaced** by the ledger (still used to choose extra document checks) |
| Condition splitting (`routed_types`, `unchecked_parts`, fixed lists) | dev errors (skipped sub-conditions) | **replaced** |
| Project shortlisting (`experience.retrieve`) | dev error: the welfare-board system not retrieved | **replaced**; its deterministic candidate set is kept as one source |
| Document choice per project (`_proof_docs`, 2-3 documents) | dev error: amounts read from the wrong document | **replaced** by the whole proof set |
| Value reading (largest quoted amount) | dev errors: bank guarantee and O&M charge read as value | **replaced** (amount kind per quote) |
| Similar-work judge (`_judge`, `assess`) | dev errors: loose integration match, unstable | **replaced** (per-condition, refutation) |
| Fact extraction (`_extract`) | not needed: quotes are taken per condition | not used |
| Certificate scope (`scope.py`) | held-out sets 10/23, 7/12 | used inside the PQ certificate check only; not improved here |

## Known limitations

See the accuracy report of the run that froze this code (`results_*.json` in the bakeoff folder) for numbers.
* The judge and refuter are LLM calls: a wrong reading by both is not caught.
* Count/value alternatives ("one of ₹85 Cr OR two of ₹65 Cr") are checked for the option with the fewest projects
  against the first amount named only.
* Only the top 8 retrieved projects are judged; others are listed as left out.
* Company conditions depend on the PQ document checks having read the right document.
* "Listing on an official site" is never checked automatically (not checked, review).
