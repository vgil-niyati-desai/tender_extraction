# Technical scoring (`backend/app/qualify_tq`)

CLI only. Reads a tender's technical marking table (`tq_criteria`) and says which marks the company's own documents in
PMS can prove. PMS is read with GET only; LLMThing is the only model. `backend/app/qualify` (the PQ matcher) is imported,
never changed or copied.

```bash
python -m backend.app.qualify_tq_cli run --rubric <rubric.json> [--items TQ-1,TQ-3] [--replay-pms <pms_cache>] [--no-llm] [--offline]
python -m backend.app.qualify_tq_cli verify <run dir>
```
Output: `tq_verdicts.json` (schema `qualify_tq/2`), `tq_report.md`, `tq_verify.json`, `pms_cache/`.

## What a row says
Its maximum is split into four figures that always add up to it:

| Figure | Meaning |
|---|---|
| proven | evidence passes every condition of the row |
| possible | more marks if the papers named in `to_get` are found, or the buyer accepts what is named there |
| needs a person | the tender leaves the marks to people (demo, presentation, CVs, product features, site visit), or prints no rule that gives a number |
| not available | a check ran and PMS shows nothing that would earn them |

`evidence_verdict` is given for every covered row, also when `marks_calculated` is false.

## Steps
1. **Marking scheme** (`scheme.py`), from the row's printed words; the extracted slabs are used only when the words give no
   complete scheme, and only if their marks are printed in the row. Kinds: bands, base plus increments, per unit, compound
   (count-and-value options), named things, all or nothing, proportional, person.
2. **Row type** (`items.py`), from what the scheme counts, then the accepted proof, then the condition's words. When only
   weak words speak (`sure: false`) LLMThing is asked with the whole row.
3. **Evidence** (`evidence.py`): the row, without its marking words, becomes an eligibility criterion and goes through
   `qualify.pipeline.evaluate`. A project PQ calls `match` is proven; `close` (award only, a date missing, related work) is
   possible and names the paper to get. While any other condition of the row is open or unchecked, nothing is proven.
4. **Marks** (`match.py`), in code. `verify.py` recomputes them separately and re-reads every quote.

## Rules of its own (not in PQ)
* A list that must be complete ("all modules", "with all") is given to PQ as alternatives, so each thing needs its own quoted
  words; one missing thing means no marks, and it is named.
* A minimum or slab reached only with tax included is possible, not proven.
* A CMMI level shown only by a certification body's certificate is possible: it is not a CMMI Institute appraisal.
* Work of the right kind whose papers leave at most two conditions unsaid is possible and names them; a condition the papers
  contradict means it does not count (LLMThing decides which; no answer means contradicted).
* A completion letter that is still an unfilled template proves nothing, also next to a real order.
* The firm's age never proves years in a kind of work.
* A row that counts something PMS checks do not count (users, modules without a list, audit reports, offices) runs its
  evidence check, and the marks go to a person.
* A heading row without marks passes its conditions to the rows numbered under it.

## Known limits
* The rows' marks are taken as extracted: a shared maximum split over sub-rows, or a section scaled to another total, is not
  corrected. When the rows and the total differ, the extraction's `evaluation_method.marks_check` says why (wrong total, rows
  recovered, contradiction in the tender, unclear); rubrics without it only get the difference stated.
* An unnamed certificate counts when the row's list is open ("e.g.", "etc.").
* Order values come from amounts quoted in award documents.
