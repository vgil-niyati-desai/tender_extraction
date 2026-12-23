# Expected answers for the scorer: format `kind_answers/1`

One JSON file: `format`, optional defaults `source` and `tuned_on` for all rows, `same_papers`, and `rows`. Example with made-up tenders: `example_answers.json`.

| Field | Needed | Meaning |
|---|---|---|
| `tender` | yes | short name, the same as in `--run TENDER=RUN_DIR` |
| `row` | yes | id of the row in the run (`PQ-3`, `TQ-1`) |
| `side` | | `eligibility` (default) or `technical` |
| `source` | yes | `unseen`, `live` (the live round) or `tuned` |
| `tuned_on` | | `true` when anybody changed the code after seeing this row: it is listed but never helps a kind to pass |
| `accepted` | yes | the right verdicts; one or several of Meets, Partially Meets, Does Not Meet, Unable to Verify. Technical rows: the one answer of DECISIONS 15, which follows the proven marks (all = Meets, a lower step = Partially Meets, none = Unable to Verify or, on a fact, Does Not Meet); for rows whose marks people give, what the papers show |
| `proof` | see below | accepted papers: a list of alternatives, each a list of file names (or PMS ids) that belong together. `[["A.pdf"], ["B.pdf", "C.pdf"]]` = A, or B with C |
| `not_proof` | | papers the answer must not rest on |
| `proof_read` | | `{"right": true, "by": "name", "why": "..."}`: a person read the proof of this run; wins over `proof` |
| `proven_marks` | | technical rows: the most marks that are really proven. More counts as a false Meets; fewer is listed, not counted as wrong |
| `kind` | | the kind in the reviewer's eyes (names in `kinds.py`); counts beside the kind the app gave the row |
| `title` | | for the reader |

- `"proof": []` means that no paper is needed (usual for Unable to Verify). **No `proof` at all counts as "proof not right"**, so nothing passes by silence.
- `same_papers` (for the whole file): groups of names under which PMS holds ONE paper, `[["ISO 9001.jpg", "6. ISO 90012015.pdf"]]`. Without it a right answer that cites
  the other copy counts as wrong proof (one cause of 30 "wrong" proofs among the 317 known rows).
- File names are compared without capitals, punctuation and ending.
- A row the run does not have counts as wrong. Several runs of a tender: every run must be right.
- The scorer refuses unclear files (unknown verdict, source or kind, two files that contradict each other) and says which row.

## Rows the app has not judged yet (unseen conditions)

A row the app never read from a tender also needs its text, so that the runner can put it to the app. Add these fields to the row, directly or inside `condition`:

| Field | Needed | Meaning |
|---|---|---|
| `requirement` | yes | the condition word for word as it stands in the tender |
| `bid_date` | yes | last day for the bid, `20/11/2026` or `2026-11-20` |
| `title`, `evidence_required`, `tender_title`, `category`, `applies_if` | | as the tender has them; `category` as the reading writes it (`turnover`, `certification` ...), leave it out when unsure |
| `company` | | without it the real company papers (the PMS copy) are used. With it: a name under `companies` |

`companies` stands beside `rows`: `{"Zen": {"papers": [{"file_name": "CA.pdf", "document_type": "CA Certificate", "issue_date": "2026-08-01", "text": "..."}], "staff": 120}}`;
`pages` (`{"1": "...", "2": "..."}`) may replace `text`. Rows of one `tender` share the bid date and the company; otherwise use another tender name.
Complete made-up files: `example_unseen.json`, for technical rows `example_unseen_tq.json` (each with its whole tender).

Several conditions of one tender can instead stand under `tenders`, beside `rows`, as the reading writes them:
`{"tenders": {"my-tender": {"tender_meta": {"title": "...", "final_submission_date": "..."}, "pq_criteria": [{"id": "PQ-1", "stage": "bid", "requirement": "...", ...}]}}}`.
The rows then need only `tender` and `row`.
