# Which kinds of condition the app may decide (DECISIONS 13)

A row with a kind that has not passed reads **Unable to Verify**, marked **"A person decides"**, with the documents found, what each one shows and what is
missing. Technical marks of such a kind are possible, never proven. At the start no kind has passed.

| File | What it does |
|---|---|
| `kinds.py` | the kinds in plain words; to which kind every check of both matchers belongs |
| `settings.json` | the list to change: `"passed"` or anything else (= not passed), for eligibility and technical rows apart. `KIND_GATE_SETTINGS` names another file |
| `gate.py` | the gate on a finished verdict; `app_view` gives the app's own answer back |
| `run.py` | the two matchers with the gate behind them: used by the app and both command lines |
| `score.py` | the measurement per kind |

## The kinds and what belongs to them

| Kind | Checks of the eligibility matcher | Types of technical rows |
|---|---|---|
| Turnover | turnover | turnover |
| Net worth, profit and audited accounts | net_worth, profit; financial_documents when it stands alone | other_financial |
| Solvency, liquid assets and credit | solvency, liquid_assets | |
| Certificates | certification | certification |
| Registration, legal form and tax | tax_registration, legal_entity | registration |
| Age of the company | years_in_business | years, when no line of work is named |
| Years in a line of work | the part "Years in the line of work"; past work that is counted in years (then also past work) | years, when a line of work is named |
| Past work and similar projects | similar_experience, compliance_experience | experience |
| Staff | personnel | headcount |
| Office and place | local_presence | presence |
| Own product, OEM and maker's authorisation | product_ownership, own_or_oem, oem_authorisation, letter_if_applicable | ownership |
| Declarations, undertakings, signing authority | declaration, authorisation_document | |
| Conditions no check covers | other, deleted: **can never pass** | |
| Kind not known | everything else: **can never pass** | |

- The weakest part counts: every kind of the row must have passed. Undertakings beside real conditions and the plain list of papers change no verdict and add no kind.
- A part no check decided (words nobody read) has the kind the matcher wrote on it (`kind`, qualify/kinds.py); `other` can never pass.
- Audited accounts asked beside a figure belong to that figure.
- Technical rows that people score (`person`) are not touched. A technical row also has the kinds it asked the eligibility matcher for.

## What a gated row keeps

`verdict` is what is shown. For measuring only: `app_verdict` (technical: also `app_evidence_verdict`), `app` (every changed field as it was), and for the
whole run `app_summary` / `app_totals`. New for the reader: `person_decides`, `gate_kinds` (the matcher's own `kinds` stay untouched), `kinds_not_passed`, `documents_found` (file, page, what it shows).
Texts lose every clause that names the app's verdict. `pipeline.run` and `match.run` themselves are unchanged, so scripts that call them still measure the app itself.
A stored run is never opened later: a kind must have passed when the run was made and still count as passed when it is shown.

## The measurement

    python -m backend.app.kind_gate.score --answers answers.json --run TENDER=RUN_DIR [--run TENDER=SECOND_RUN] --out DIR

**The hint** (`gate.hint`, off): beside "A person decides" a closed eligibility row can say "All parts found, please confirm." / "Papers found; not confirmed by the second check: ...
Please look at these." / "Not found: ..." (only what the app looked for and names) / "Could not be checked for a technical reason, run this row again."; "Open point: ... Please check." (neither found nor known to be missing).
`KINDS.md` shows how many rows of each group are really met.
`"show_hints": true` in `settings.json` switches it on for the result page (`result_page --hints` for one page). It never names a verdict and opens nothing. Technical rows carry none.

No model, no PMS. Writes `KINDS.md`, `kinds.json` and `settings.proposed.json` (a proposal; `settings.json` is changed by hand after Vansh's word).
The format of the answers: `ANSWERS_FORMAT.md`, a made-up example: `example_answers.json`.
