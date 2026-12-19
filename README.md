# Standalone Tender Analysis POC

A private, local-first web application for reading a tender with LLMThing and generating:

- a Requirements Report containing bidder obligations and assessable requirements;
- a Qualification Report containing tender eligibility and qualification criteria only.

The application does not evaluate VGIL or another bidder, connect to PMS, or use Python rules to interpret tender meaning. LLMThing reads and analyses page-addressed tender content; Python validates source links, tracks page coverage, manages jobs and renders the PDFs.

## Run locally

1. Create and activate a Python virtual environment, then install the backend dependencies:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r backend\requirements.txt
   ```

2. The backend can reuse the existing local LLMThing CLI profile (`LLMTHING_PROFILE`, default `prod`) by reading its URL and token from `~\.config\llmthing\config.toml` at runtime. The token is not copied into the POC, environment files, job data or logs. It is held in memory only for calls to the inference API. This uses the profile's agent token and therefore requires its `gateway:use` scope; keep the application bound to localhost. A separate `LLMTHING_API_KEY` remains an optional override and is preferable for a dedicated application in a longer-lived deployment. `LLMTHING_CONFIG` can point to a different CLI configuration file, and `LLMTHING_BASE_URL` can override its server URL.

   The installed CLI's `llmthing chat` command accepts text only and has no vision or JSON Schema options. The POC therefore uses the LLMThing inference API with the local profile's gateway credential. The inference pair is fixed: `gemma-4-26b-a4b` is the primary reader and `lightonocr-3-4b` is the independent reviewer. The UI does not fetch a model catalogue or allow model selection. Both models receive original page images; the primary prepares both reports, and the reviewer inspects the original pages, findings and prepared report content. Report content uses the API's JSON Schema response format and typed Pydantic validation.

   The selected models' analytical accuracy has not been benchmarked. Automated tests use mocked responses and make no live model inference calls or tender uploads. Model availability and supported request parameters must be confirmed during separately authorized controlled testing.

   Processing controls are environment-configurable:

   | Variable | Default | Purpose |
   | --- | --- | --- |
   | `LLMTHING_PROFILE` | `prod` | Existing local CLI profile used when no app API key is configured |
   | `LLMTHING_CONFIG` | `~\.config\llmthing\config.toml` | CLI profile configuration path |
   | `LLMTHING_PRIMARY_MODEL` / `LLMTHING_MODEL` | `gemma-4-26b-a4b` | Fixed primary reader; conflicting overrides stop startup |
   | `LLMTHING_REVIEWER_MODEL` | `lightonocr-3-4b` | Fixed independent reviewer; conflicting overrides stop startup |
   | `LLMTHING_API_KEY` | unset | Optional app-scoped key override |
   | `LLMTHING_BASE_URL` | profile URL + `/v1` | Optional API base URL override |
   | `LLMTHING_TIMEOUT_SECONDS` | `600` | Per-request timeout |
   | `LLMTHING_MAX_WAIT_SECONDS` | `900` | Total retry window for a request |
   | `LLMTHING_MAX_RETRIES` | `3` | Bounded retries for retryable service errors |
   | `LLMTHING_MAX_CONCURRENT_REQUESTS` | `2` | Maximum concurrent model requests (1–8); also bounds page reads and reviews |
   | `LLMTHING_THINK` | `true` | Sends the documented `think` request option; does not imply improved accuracy |
   | `LLMTHING_ANALYSIS_INPUT_FRACTION` | `0.55` | Maximum fraction of model context used for an analysis input |
   | `LLMTHING_ANALYSIS_MIN_INPUT_TOKENS` | `1200` | Minimum configured analysis input budget |
   | `LLMTHING_ANALYSIS_OVERLAP_PAGES` | `1` | Adjacent pages repeated between analysis chunks |
   | `LLMTHING_REPORT_CONTEXT_FRACTION` | `0.45` | Context fraction reserved for report preparation and reviewer batching |
   | `LLMTHING_MAX_OUTPUT_TOKENS` | `6000` | Upper limit for structured model responses |
   | `TENDER_PAGE_IMAGE_MAX_SIDE` | `1800` | Initial rendered page image size |
   | `TENDER_PAGE_TILE_MAX_SIDE` | `1400` | Render size for detailed page regions |
   | `TENDER_PAGE_TILE_FALLBACK_MAX_SIDE` | `900` | Smaller region render after an image-size rejection |

   Successful tokenization and completion responses are cached in each job's private directory, keyed by the model, endpoint and complete request. Per-request retry/latency/token telemetry and per-stage durations are also saved with that job; prompts, page images and credentials are not included in the telemetry files.

   If a full-page OCR response is truncated, the page is retried as overlapping full-width bands, with further subdivision for truncated bands. Original PDF page numbers are retained. Any unresolved band or unreadable source content keeps the page and job incomplete; partial OCR output is never accepted as complete.

3. Start the API bound to localhost:

   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
   ```

4. In another terminal, install frontend dependencies and start Vite:

   ```powershell
   Set-Location frontend
   npm install
   npm run dev
   ```

   Open the localhost URL printed by Vite. Its `/api` requests proxy to the local FastAPI service.

For a single-process build, run `npm run build` in `frontend`; FastAPI serves `frontend\dist` when present. Do not bind the unauthenticated upload interface to a public network.

## Processing and evidence

Each uploaded PDF gets an isolated temporary directory and JSON status record. Both fixed models independently read every original page and analyze page-addressed chunks. Gemma then prepares substantive content for both reports, including summaries and organized sections linked to finding IDs. LightOnOCR reviews each original page, the primary findings and the actual content of both reports; it can add source-supported findings or propose complete corrections. The backend validates source references, preserves findings from both models, applies valid corrections, flags unresolved differences, tracks page/report coverage, and renders the reconciled model-prepared content with ReportLab. PDFs use a report-specific cover, source-linked finding tables, repeated table headings, page headers/footers, and a contents page for longer reports. It does not assess any bidder. Reports remain marked incomplete if required pages, analysis, report preparation, review or reconciliation is incomplete. Download endpoints are enabled only when the entire workflow and both PDF generations complete successfully.

The configured page limit is an application safety limit, not an LLMThing limit. The current defaults are 50 MiB, 300 pages and 24-hour temporary retention. Requests are processed sequentially with bounded retries to avoid exceeding the app’s unknown concurrency allowance. LLMThing may log prompts and responses for 30 days according to the installed skill documentation; confirm that is acceptable for the tenders being processed.

Source quotations are mechanically checked against the PDF text layer when available. For image-only evidence, the record and report explicitly say that visual/source verification is required; that evidence is not labelled mechanically verified. Unsupported quotations, thresholds, dates, page references, unreadable content, incomplete audits and unresolved processing errors are surfaced. An oversized page is not sent as an oversized analysis request; it remains unanalysed and the job is marked **INCOMPLETE**. A report produced from incomplete coverage is marked **INCOMPLETE** and is not downloadable. PDF rendering failures leave the job failed and both download endpoints disabled.

## Verification

```powershell
.\.venv\Scripts\python.exe -m pytest backend\tests
Set-Location frontend
npm run lint
npm run build
```

Automated tests replace the HTTP transport in-process and use mocked model responses. They do not prove model accuracy or compatibility with live inference. No live model inference or tender upload is performed by the test suite. A controlled live test requires separate explicit authorization.
