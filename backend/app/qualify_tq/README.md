# Technical-scoring evidence matching (`backend/app/qualify_tq`)

CLI only. Suggests marks for the company-strength items of a tender's technical evaluation (`tq_criteria`): firm
experience, turnover, certifications. PMS is read with GET only; LLMThing is the only model. Nothing in
`backend/app/qualify` (the PQ matcher) is changed: this package imports it.

```bash
python -m backend.app.qualify_tq_cli run --rubric <rubric.json> [--items TQ-1,TQ-3] [--replay-pms <pms_cache>] [--no-llm]
python -m backend.app.qualify_tq_cli verify <run dir>     # quotes re-read from PMS, facts within quotes, marks recomputed
```
Outputs in the run folder: `tq_verdicts.json` (schema `qualify_tq/1`), `tq_report.md`, `tq_verify.json`, `pms_cache/`.

## Per item
1. **Type** (`items.item_type`): `firm_experience`, `financial` (turnover), `certification`; or `not_covered_yet`
   (key people / CVs, staff or technical-resource counts, other financial figures, unclear items) or `judged_by_buyer`
   (approach, methodology, presentation, demonstration, committee-scored features). The last two get no verdict and
   no marks, only the reason.
2. **Evidence** (`match.py`), the PQ way: retrieval, verified quotes with file and page, facts within quotes,
   template check.
   * Experience: the item's conditions WITHOUT its marking clauses go to the PQ experience check (deterministic
     candidate set plus LLM suggestions, extraction, two judge readings, assessment in code: work type, client type,
     look-back window, completion proof, template rule, minimum value). The assessment is redone for EACH reading; a
     project is *proven* only when both readings match it, *possible* when one does. `close` work never counts.
     Projects are counted once (PQ `distinct_projects`). Values: per amount, from its own words; an amount next to a
     total, GST or tax words, or in a quote about taxes that does not say it excludes them, is only *possibly*
     tax-inclusive, so a threshold passed only that way is possible, not proven. "Over and above the project
     submitted for eligibility": one counted project moves to possible (which one is used for eligibility is not
     known). States are read from the client and the cited quotes; a project with no named state earns no proven state.
   * Certificates: the PQ certificate check per certificate the slabs name (type, version, validity on the bid date,
     holder, scope where stated); an "official listing" condition is not checked automatically, so it is not proven.
   * Turnover: the PQ turnover check over the item's own financial years; a segment ("from IT/ITES business") is
     proven only when the turnover document itself states it (the PQ check also accepts the MoA's main object, which
     shows what the company may do, not where its turnover came from: wrapped here, PQ unchanged).
3. **Marks** (`items.py`), computed in code from the slabs, separately from the evidence step and only from what the
   evidence step marked proven / possible: counts of projects or states, marks per unit with a cap, compound slabs
   ("1 project >= 10 Cr OR 2 projects >= 5 Cr"), value bands (inclusive / exclusive bounds read from the labels; a
   value in a gap scores 0; overlapping slabs use the lower marks), marks per certificate (capped). Every slab's marks
   must be printed in the item's own text, and compound options must appear there too; otherwise the scheme is "not
   read": no marks, the tender's wording shown, flagged. Never above `max_marks`. Totals are over covered items only.
4. **Suggested verdict**: Meets = proven reaches full marks; Partially Meets = some proven marks; Does Not Meet only
   when a quoted turnover falls below the lowest slab; otherwise Unable to Verify. Proven experience marks always carry
   needs_review.

## Reused from PQ (unchanged)
PMS client, `Ctx`, `EvidenceBag`, quote and fact checks, template check, period resolver (`checks.fy_period`),
`check_turnover`, `check_certification`, `unchecked_parts`, `check_experience` (retrieval, extraction, judge),
`assess`, `distinct_projects`, `govt_exclusion`, `lookback`, `required_years`, `quoted_amounts` regexes.

## Known limitations
* **Values come from quoted amounts, not a declared contract value** (errs either way, mostly cautious): the largest
  amount in a non-tax quote is taken as the project value; a component amount can stand in for the whole.
* **The judge decides kind of work and client type** (as in PQ); the two readings guard against one-off readings but
  not against both readings being wrong.
* **Turnover only** among financial figures; net worth / profit slabs are "not covered yet".
* **Staff and technical-resource counts** are not covered (they need payroll per category of qualification).
* **Unusual slab shapes** (marks for sub-criteria inside one item, ranges written only in prose) are "not read":
  no marks, the tender wording is shown.

### Found at and after the freeze (frozen code `7f77b9a`; not fixed)
* **A CMMI "Certificate of Compliance" from a certification body counts like a CMMI appraisal** (errs towards
  Meets). The PQ certificate check reads the level and validity; it does not check who issued it. Example: 6 marks
  for "CMMI L3 or above" proven on such a certificate. Check: the CMMI Institute's published appraisal results.
* **The judge can accept integration work that is not what the item asks** (errs towards Meets). Example: an item for
  "API integration with existing Government applications" proven by APIs to a private bank and weighing scales on a
  government project; a repeat run read it differently (one reading disagreed), so the 15 marks moved to possible.
  Proven experience marks always carry needs_review for this reason.
* **Corrigenda are not applied**: the slabs come from the extracted rubric; if a corrigendum changed them (e.g. "Two
  or more projects in <the buyer's state>" instead of "two or more states"), the marks follow the superseded wording.
  Check: the tender's corrigenda for every scored item.
* **"two (02) mark per experience/project" is not read** (the per-unit and marks-in-text patterns expect "2 marks");
  such items get no marks (flagged "not read").
* **Slabs in years of experience are read as counts of projects** ("20+ years – 5 marks"): no marks were given in the
  case seen (no project counts reached the slab), but the reading is wrong. Check: any item whose slabs are years.
* **A turnover segment such as "from India Operations" is treated like an industry segment**: when the certificate
  does not state it, the marks are possible, not proven (cautious; correct when the company also earns abroad).
* **`verify` recompute ignores the segment rule**: it reports "proven 0 but recomputed N" for turnover items whose
  marks were moved to possible because the segment is not stated. The run's own result (possible) is the intended one.
