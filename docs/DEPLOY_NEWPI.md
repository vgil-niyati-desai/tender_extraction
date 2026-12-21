# Tender Analysis on the New Pi

The New Pi (Tailscale `100.75.9.99`, user `vgipl`, `ssh newpi` from ani-oracle) is the dedicated
machine for this app. It is also **production for PMS, KRCL, World Bank and cloudflared**
(`newpi-*` system services). Do not touch those, do not use sudo, and keep everything for this app under
`~/apps/tender-analysis/`.

## Layout

| Path on the New Pi | What |
|---|---|
| `~/apps/tender-analysis/app/` | `backend/` + built `frontend/dist` (synced by the deploy script) |
| `~/apps/tender-analysis/data/jobs/` | jobs, imported rubrics, uploads (`inputs/`), bid-desk `desk.json` (`TENDER_JOB_ROOT`) |
| `~/apps/tender-analysis/venv/` | Python 3.12 venv (uv-managed interpreter in `tools/python`) |
| `~/apps/tender-analysis/tools/` | `bin/` (uv, micromamba, `tesseract`, `soffice` links), `ocr/` (conda-forge Tesseract 5.5 + tessdata incl. eng/hin), `lo-root/` (LibreOffice 26.2 from the official TDF debs) |
| `~/apps/tender-analysis/bin/` | `run.sh` (foreground launcher), `tactl` (start/stop/status/watchdog/backup) |
| `~/apps/tender-analysis/tender-analysis.env` | runtime env (job root, port, PATH, TESSDATA_PREFIX); no secrets |
| `~/apps/tender-analysis/backups/` | nightly `data-*.tar.zst`, newest 7 kept |
| `~/apps/tender-analysis/logs/` | `app.log` (detached mode), `watchdog.log`, `backup.log` |
| `~/.config/tender-extraction/llmthing.json` | LLMThing app key (mode 600) |
| `~/.config/systemd/user/tender-analysis.service` | systemd user unit |

The app listens on **127.0.0.1:18280** only.

## Deploy

From a checkout on ani-oracle (needs node for the frontend build, and `ssh newpi`):

```bash
scripts/deploy_newpi.sh              # build frontend, rsync backend + dist, deps if requirements changed, restart
SKIP_BUILD=1 scripts/deploy_newpi.sh # reuse frontend/dist
FORCE=1 scripts/deploy_newpi.sh      # restart even if a job is queued/processing (it would be interrupted)
```

The script never touches `data/`, `tools/` or the credential. It writes `app/DEPLOYED_REVISION`.

## Running, and the lingering caveat

User lingering is **off** for `vgipl` (`loginctl show-user vgipl -p Linger`). Without it the systemd user
manager, and every user unit, stops when the last SSH session closes, which would kill the app and any
running extraction. So `tactl` picks the mode:

- **Linger off (now):** the app runs detached, started by cron: `@reboot` plus a once-a-minute
  `tactl watchdog` that starts it if the port is not listening. The process lives in `cron.service`'s
  cgroup, not in an SSH session. The user unit is installed and enabled but skips itself
  (`ExecCondition`, not a failure).
- **Linger on:** after `sudo loginctl enable-linger vgipl` (needs sudo), run `~/apps/tender-analysis/bin/tactl restart`
  and the app moves onto `tender-analysis.service` (Restart=on-failure, CPUWeight 50, MemoryMax 8G).

```bash
ssh newpi ~/apps/tender-analysis/bin/tactl status     # mode, port, health, revision
ssh newpi ~/apps/tender-analysis/bin/tactl restart
ssh newpi ~/apps/tender-analysis/bin/tactl stop       # stays stopped (watchdog idle) until `tactl start`
ssh newpi ~/apps/tender-analysis/bin/tactl backup     # ad-hoc backup
ssh newpi tail -f ~/apps/tender-analysis/logs/app.log
```

## Looking at it

```bash
ssh -N -L 18990:127.0.0.1:18280 newpi   # then open http://127.0.0.1:18990
```

## Tools (one-time, already done; no sudo)

- **Tesseract:** `micromamba create -p tools/ocr -c conda-forge tesseract` (conda-forge ships tessdata incl.
  `eng`, `hin`, `osd`; byte-identical to Ubuntu's `tesseract-ocr-eng/-hin`). `tools/bin/tesseract` links to it.
- **LibreOffice:** not on conda-forge. The official `LibreOffice_<ver>_Linux_x86-64_deb.tar.gz` from
  download.documentfoundation.org, each `.deb` unpacked with `dpkg-deb -x` into `tools/lo-root`;
  `tools/bin/soffice` links to `lo-root/opt/libreoffice*/program/soffice`.
- **Python:** `tools/bin/uv python install --no-bin 3.12` then `uv venv --python 3.12 venv`.
- The machine has no `curl`; use `wget` or Python for HTTP checks.

## Restore a backup

```bash
ssh newpi
~/apps/tender-analysis/bin/tactl stop
cd ~/apps/tender-analysis && mv data data.old && zstd -dc backups/data-YYYYMMDD-HHMMSS.tar.zst | tar -xf -
~/apps/tender-analysis/bin/tactl start
```
