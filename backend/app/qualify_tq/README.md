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
1. **Three readings of the row** (`reading.py`): the rules (`scheme.py` for the marking scheme, `items.py` for what earns the
   marks) and two LLMThing models read the same row. Models copy figures as printed; code converts them and refuses a reading that
   uses a number the row does not print or leaves out a printed mark. Two readings must give the same MARKS over a set of test
   values; otherwise the marks go to a person. A difference exactly at a printed limit takes the lower marks. The row type is
   decided the same way (when all differ, the larger model's). `reading` in the output shows every reading.
2. **Kinds of scheme**: bands, base plus increments, per unit, compound (count-and-value options), named things, all or nothing,
   proportional, person (no printed rule that gives a number).
3. **Evidence** (`evidence.py`): the row, without its marking words, becomes an eligibility criterion and goes through
   `qualify.pipeline.evaluate`. A project PQ calls `match` is proven; `close` (award only, a date missing, related work) is
   possible and names the paper to get. While any other condition of the row is open or unchecked, nothing is proven.
4. **Marks** (`match.py`), in code. `verify.py` recomputes them separately and re-reads every quote.

## Rules of its own (not in PQ)
* A list that must be complete ("all modules", "with all") is given to PQ as alternatives, so each thing needs its own quoted
  words; one missing thing means no marks, and it is named.
* A minimum or slab reached only with tax included is possible, not proven.
* A CMMI level on any certification body's certificate counts, the issuer named for the reader; when the tender asks for the CMMI
  Institute, PARS or an appraisal report, it does not.
* Work of the right kind is possible when its papers leave at most two SIDE conditions unsaid (scale, the client's size, the previous
  vendor, the date), and names them. The work or thing asked, the kind of client and its place are never merely unsaid.
* Proven needs a completion or go-live paper that names the asked thing, with its words quoted; what only the order names is possible.
* A list ("all", "each of the following") is asked in the row's own words, the things in the place of "all" (`lists.py`); partly
  proven is Partially Meets.
* A limited company whose work a municipal body or university uses is not itself that body: possible.
* An ownership paper answers only a row that asks who owns the software; web based, in use and fit for this tender are asked apart.
* A completion letter that is still an unfilled template proves nothing, also next to a real order.
* A certificate the row does not name is possible, not proven, also when its list is open ("e.g.", "etc."): only the buyer can say.
* Projects of different clients are never one project, however alike their titles.
* The firm's age never proves years in a kind of work.
* A row that counts something PMS checks do not count (users, modules without a list, audit reports, offices) runs its
  evidence check, and the marks go to a person.
* A heading row without marks passes its conditions to the rows numbered under it.

## Measured on wordings nobody had tuned for
70 fictional rows, 208 arithmetic checks: rules alone 126 right and 13 too high; two of three agreeing gives far fewer wrong marks
and sends the rest to a person. `backend/tests/data/tq_wordings*.json` are now development sets.

## Known limits
* `--no-llm` leaves the rules alone, which are unreliable on unknown wordings: for diagnosis only.
* The rows' marks are taken as extracted: a shared maximum split over sub-rows, or a section scaled to another total, is not
  corrected. When the rows and the total differ, the extraction's `evaluation_method.marks_check` says why (wrong total, rows
  recovered, contradiction in the tender, unclear); rubrics without it only get the difference stated.
* Order values come from amounts quoted in award documents.
