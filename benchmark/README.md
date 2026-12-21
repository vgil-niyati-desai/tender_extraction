# Rubric benchmark

Hand-built answer keys for 13 real public government tenders and the scripts that run the pipeline on them and score
its output. No tender PDFs, model outputs or credentials are kept here: `sources/` and `bench/` are gitignored.

## How the keys were built

- An agent read each tender's documents (RFP, corrigenda, addenda, pre-bid replies, notices) and wrote the key by hand,
  following `KEY_GUIDE.md`. No pipeline output or model API was used. Every fact carries file, page and an exact quote.
  `bihar-ites` was written by hand before any model call (the original bake-off key, converted to this format).
- The six large packs (bihar-ites, mahapreit-stp, ndcc-cbs, smart-488279, smart-488281, trti-blockchain) were then
  checked by a second, independent agent; the result is in each key's `verified_by` / `verification_log`.
- All keys pass the mechanical check: `keycheck.py` finds every quote on its cited page (typed pages in three text
  readings; HTML/TXT tag-stripped) and checks that technical marks add up. Quotes from scanned pages are marked
  `scanned: true` and are not text-checkable.
- `KEY_GUIDE.md` is the brief the key builders worked from (its paths are those of the original workspace).

## Getting the source files

Put each tender's files in `sources/<tender_id>/` (or point `BENCH_SOURCES` elsewhere). The file names must match the
key's `files` list.

- Small tenders: `source_notes/<tender_id>.md` gives the title, authority, portal, NIT / tender id and the
  TenderDetail TDR id(s) of every document used.
- Large packs: the tender folders of the iTES demo (`ites-cli/runs/<tender>/tender/` in the bihar-ites repository);
  the key's `meta.reference_no` identifies the tender on its portal. For `bihar-ites`, use `Bihar-ITES-RFP.pdf` and
  the two extension notices built by `backend/tests/fixtures/bihar_bakeoff/build_amendments.py`.

## Running

```bash
# one round on every tender (or --only t1,t2 / --set small|large), pipeline flags after --
python3 -I benchmark/bench.py --round r3 -- --mode sectioned --first-think off
benchmark/rescore.sh r3                         # re-score saved runs, no model calls
python3 -I benchmark/score_v2.py --key benchmark/keys/<t>.json --rubric <run>/rubric.json --sources benchmark/sources/<t>
python3 -I benchmark/keycheck.py benchmark/keys/*.json
python3 -I benchmark/tamper_test.py benchmark/bench/r3   # scorer sanity check on deliberately corrupted outputs
```

Paths come from the environment or the matching `bench.py` options: `BENCH_APP` (pipeline checkout; default this
repository - a frozen copy keeps rounds comparable), `BENCH_PYTHON` (interpreter with `backend/requirements.txt`;
default the current one), `BENCH_SOURCES` (default `benchmark/sources`), `BENCH_OUT` (default `benchmark/bench`).
`bench.py` passes the base RFP as `--rfp` and every other tender file as `--amendment` (the pipeline must sort out
duplicates and notices itself); BOQ sheets and superseded / excluded files listed in the key are not uploaded. It
scores both `rubric_raw.json` (model answer) and `rubric.json` (after validation). The LLMThing key is read by the
pipeline as usual and is never passed to or stored by the benchmark.

## Scoring rules (`score_v2.py`)

- **Headline accuracy** = passed / total checks over: tender details (dates, fees, EMD, validity, reference), evaluation
  method (type, pass mark, total, weights only where the tender has them), rubric amendments (every changed date or
  criterion recorded; invented changes penalised), eligibility rows (present, facts, numbers, page, evidence quote on
  the page) and technical rows (present, marks, page, slabs, parts, CV roles and sub-marks, total; rows the tender does
  not have are penalised).
- **Ambiguities** are reported separately (judgement calls; keys list many), not in the headline.
- Goods-specification / BOQ amendments are not in the headline.
- Rows a key marks optional are not required; slabs the scorer can derive from a row's own wording are not required.
- The model never grades itself; valid JSON earns nothing on its own.
- `tamper_test.py` re-scores real outputs after corrupting them (numbers +1; half the rows dropped; all corruptions):
  round 2 fell to 24-76%, 60-74% and 11-48% respectively, so the scorer does detect wrong output.
