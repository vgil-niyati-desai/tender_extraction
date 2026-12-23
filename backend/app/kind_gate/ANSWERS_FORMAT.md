# Expected answers for the scorer: format `kind_answers/1`

One JSON file: `format`, optional defaults `source` and `tuned_on` for all rows, `same_papers`, and `rows`. Example with made-up tenders: `example_answers.json`.

| Field | Needed | Meaning |
|---|---|---|
| `tender` | yes | short name, the same as in `--run TENDER=RUN_DIR` |
| `row` | yes | id of the row in the run (`PQ-3`, `TQ-1`) |
| `side` | | `eligibility` (default) or `technical` |
| `source` | yes | `unseen`, `live` (the live round) or `tuned` |
| `tuned_on` | | `true` when anybody changed the code after seeing this row: it is listed but never helps a kind to pass |
| `accepted` | yes | the right verdicts; one or several of Meets, Partially Meets, Does Not Meet, Unable to Verify. Technical rows: the evidence answer |
| `proof` | see below | accepted papers: a list of alternatives, each a list of file names (or PMS ids) that belong together. `[["A.pdf"], ["B.pdf", "C.pdf"]]` = A, or B with C |
| `not_proof` | | papers the answer must not rest on |
| `proof_read` | | `{"right": true, "by": "name", "why": "..."}`: a person read the proof of this run; wins over `proof` |
| `proven_marks` | | technical rows: the most marks that are really proven. More counts as a false Meets |
| `kind` | | the kind in the reviewer's eyes (names in `kinds.py`); counts beside the kind the app gave the row |
| `title` | | for the reader |

- `"proof": []` means that no paper is needed (usual for Unable to Verify). **No `proof` at all counts as "proof not right"**, so nothing passes by silence.
- `same_papers` (for the whole file): groups of names under which PMS holds ONE paper, `[["ISO 9001.jpg", "6. ISO 90012015.pdf"]]`. Without it a right answer that cites
  the other copy counts as wrong proof (one cause of 30 "wrong" proofs among the 317 known rows).
- File names are compared without capitals, punctuation and ending.
- A row the run does not have counts as wrong. Several runs of a tender: every run must be right.
- The scorer refuses unclear files (unknown verdict, source or kind, two files that contradict each other) and says which row.
