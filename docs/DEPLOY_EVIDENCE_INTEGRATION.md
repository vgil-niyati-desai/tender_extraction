# Deploying PQ + technical evidence matching to the New Pi (plan, not yet run)

Branch `feature/evidence-integration` (from tag `round1-frozen`, the measured matcher and reading). Live today: `feature/evidence-ui`
(76b49a4, then fa6284e). Deploy mechanics: `docs/DEPLOY_NEWPI.md`. **Do not run before the go after the measurement.**

## What changes for the users

- **Eligibility:** suggestions now pass through the kind gate. Stored runs are gated again when shown (`at_reading`). A run made before the
  gate existed counts as never measured, so **every existing suggestion on the live server will read "A person decides"** (with its papers)
  until a kind is opened. No Meets / Does Not Meet appears for a closed kind. Hints are on (Vansh, 24 Dec 2026): a row of a NEW check
  carries one of the four hints beside "A person decides"; a row of an OLD run (no `kind_gate` mark, i.e. stored by fa6284e) carries only
  "Checked by an earlier version of the app. Check again for an up-to-date result." Declarations and rows that errored carry no hint.
- **Technical:** new "Suggested marks from company documents" block, a "Suggested" column (proven, then "+N possible") and, per opened row,
  marks (proven / possible / for a person to score / not found), what was found with the papers ("View document", same button as Eligibility)
  and what to enclose. "Our score" (the team's marking) is never written by the app.
- **Both:** extraction warnings stored on the job are shown on top; while there is one, each suggestion says "The tender may not have been read
  completely".
- New API: `GET/POST /api/jobs/{id}/technical-evidence[/status|/check]`. Storage: `<job>/technical/` (new, additive). Eligibility and
  technical checks share one rule: one check at a time across the whole app.

## The gate setting (the one config file)

`backend/app/kind_gate/settings.json`: per kind `"eligibility"` / `"technical"`: only `"passed"` opens it. All closed now (measurement 2: no kind
passed). `"show_hints": true` (the hint beside "A person decides"; Vansh, 24 Dec 2026). To open kinds after the measurement: edit this file on the branch, commit, deploy. The
deploy script replaces `app/backend/` with `--delete`, so a change made only on the New Pi would be lost: change it in git. (`KIND_GATE_SETTINGS`
can point elsewhere, but is not set on the New Pi.)

## One server worker

The rule "one check at a time" (and the run threads) live in one Python process. `deploy/newpi/bin/run.sh` starts uvicorn without
`--workers`, so there is one; keep it so. With several workers two checks could run at once and a restart reconcile could mark another
worker's live run as interrupted.

## Needs from Vansh / coordinator

1. The go after the measurement, and the list of kinds that passed (if any) for `settings.json`.
2. Permission to **push** `feature/evidence-integration` to `origin` (GitHub). Nothing is pushed yet. The deploy runs on ani-oracle, which has
   `ssh newpi`; this machine (Utho) has no `newpi` host and no New Pi login, and none is put here.
3. No new login or key is needed: the technical check uses the same PMS config (`~/.config/pms/cli.json`) and LLMThing key
   (`~/.config/tender-extraction/llmthing.json`) on the New Pi that the live eligibility check already uses. Step 2 below only confirms they
   exist without reading them.
4. The GPU free before anyone presses "Check documents" on the Technical tab (it calls LLMThing). Deploying itself calls no model.

## Steps (on ani-oracle, in the checkout used for earlier deploys)

0. Load check (ani-oracle hosts the demos): `uptime; free -g` — CPU < 70 %, ≥ 8 GB free, no other build running, at most 2 workers.
1. Code:
   ```bash
   git fetch origin feature/evidence-integration
   git switch --detach <commit given in the report>
   git status --porcelain            # must be empty (the script marks a dirty tree)
   ```
2. Preconditions on the New Pi (read only):
   ```bash
   ssh newpi '~/apps/tender-analysis/bin/tactl status; cat ~/apps/tender-analysis/app/DEPLOYED_REVISION'
   ssh newpi 'test -s ~/.config/pms/cli.json && echo pms-config-present; test -s ~/.config/tender-extraction/llmthing.json && echo llm-key-present'
   ssh newpi 'grep -lE "\"status\": \"(queued|processing)\"" ~/apps/tender-analysis/data/jobs/rubric/*/status.json; \
              grep -l "\"status\": \"running\"" ~/apps/tender-analysis/data/jobs/rubric/*/evidence/state.json' || true
   ```
   Nothing may be listed by the last command (no extraction, no evidence check running).
3. Rollback copies (data and code):
   ```bash
   ssh newpi '~/apps/tender-analysis/bin/tactl backup && ls -1t ~/apps/tender-analysis/backups/data-*.tar.zst | head -1'
   ssh newpi 'cd ~/apps/tender-analysis && S=$(date +%Y%m%d-%H%M%S) && tar -cf - app bin tender-analysis.env | zstd -q -T2 -o backups/app-before-evidence-integration-$S.tar.zst && ls -la backups/app-before-evidence-integration-$S.tar.zst'
   ```
   Write both file names down. (`tactl backup` rotates only `data-*`, so the `app-*` copy stays.)
4. Build and deploy, capped (requirements and package.json are unchanged since fa6284e, so no dependency install):
   ```bash
   (cd frontend && { [ -d node_modules ] || npm ci; } && systemd-run --user --scope -p MemoryMax=8G -p CPUQuota=200% npm run build)
   SKIP_BUILD=1 scripts/deploy_newpi.sh
   ```
5. Check:
   ```bash
   ssh newpi '~/apps/tender-analysis/bin/tactl status; cat ~/apps/tender-analysis/app/DEPLOYED_REVISION; tail -20 ~/apps/tender-analysis/logs/app.log'
   ssh -N -L 18990:127.0.0.1:18280 newpi     # then http://127.0.0.1:18990
   ```
   Open one tender: Eligibility shows earlier suggestions as "A person decides" with papers and the line "Checked by an earlier version
   of the app. Check again for an up-to-date result." (never "All parts found" on an old run); Technical shows "Not checked yet" and the
   "Check documents" button; tabs on one row; "View document" opens PMS. After a NEW eligibility check (GPU free): its rows show a hint
   such as "All parts found, please confirm." or "Not found: …", and still no Meets / Does Not Meet. Only when the GPU is free: one technical check on one tender, then
   confirm no row shows Meets or proven marks.

## Rollback

- Code, preferred: in the same checkout `git switch --detach fa6284e && SKIP_BUILD=0 scripts/deploy_newpi.sh` (the live version before).
- Code, from the copy: `ssh newpi '~/apps/tender-analysis/bin/tactl stop && cd ~/apps/tender-analysis && mv app app.failed && zstd -dc backups/app-before-evidence-integration-<S>.tar.zst | tar -xf - && bin/tactl start'`.
- Data: normally not needed (`technical/` folders are new and ignored by the old code; eligibility `state.json` format is unchanged). If it is:
  restore `data-*.tar.zst` as in `DEPLOY_NEWPI.md` ("Restore a backup").

## Follow-up (coordinator, 24 Dec)

For this deploy the cleanup of closed technical rows stays in the integration layer (`technical_check.close_rows`: verdict words out of all free
text, "not available" marks to a person), reviewed and tested there; `kind_gate/gate.py` stays as measured. When the new categories are integrated,
move that cleanup into the gate itself, so every category gets it in one place, and keep the tests of `test_technical_check.py` for it.

## Reading fixes later

`feature/pq-extraction-delivery2` (48c9c70, 92f1f9d, ad0faa3) touches only `backend/app/rubric/`, its tests and `README.md`; this branch
touches none of them. The cleared reading commit is 2b87366: see the trial merge noted in the report. Their new warnings go to the job's `issues`,
`validation.warnings` and `tender_meta.extraction_warning`, which the new warning box already reads.
