import { useEffect, useMemo, useState } from 'react'
import Shell from './Shell.jsx'
import TenderChat from './TenderChat.jsx'
import { buildView, shortTitle } from './lib/adapter.js'
import { deadlineState, placePoints } from './lib/bid.js'
import { effectiveStage, formatTimestamp, PIPELINE_STAGES, stageBadge } from './lib/desk.js'
import { fetchDisplay, tenderShort } from './lib/display.js'
import { amountHint, str } from './lib/format.js'
import { buildAppNav, isClosed, jobDeadline, rememberShortTitle } from './lib/nav.js'
import { go, href } from './lib/router.js'
import { Card, Chip, Empty, Icon, Lead } from './components/ui.jsx'

const API = '/api'

function FileField({ id, label, hint, accept, files, onChange, multiple = true }) {
  return (
    <div className="file-field">
      <label htmlFor={id}><strong>{label}</strong><small>{hint}</small></label>
      <input id={id} type="file" multiple={multiple} accept={accept} onChange={(e) => onChange([...(e.target.files || [])])} />
      {files.length > 0 && <ul className="file-list">{files.map((f) => <li key={f.name}>{f.name}</li>)}</ul>}
    </div>
  )
}

async function errorText(response, fallback) {
  const body = await response.json().catch(() => ({}))
  const detail = typeof body.detail === 'string' ? body.detail : body.detail?.message
  return detail || fallback
}

function NewAnalysis({ onCreated }) {
  const [rfp, setRfp] = useState([])
  const [amend, setAmend] = useState([])
  const [other, setOther] = useState([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const submit = async (e) => {
    e.preventDefault()
    if (!rfp.length && !other.length) { setError('Choose the base RFP file.'); return }
    setBusy(true)
    setError('')
    const form = new FormData()
    rfp.forEach((f) => form.append('rfp_files', f))
    amend.forEach((f) => form.append('amendment_files', f))
    other.forEach((f) => form.append('files', f))
    try {
      const r = await fetch(`${API}/jobs`, { method: 'POST', body: form })
      if (!r.ok) throw new Error(await errorText(r, 'The upload failed.'))
      const created = await r.json()
      onCreated?.()
      go(['jobs', created.job_id])
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Card title="Analyse a tender" sub="Upload RFP and amendments">
      <form className="intake-form" onSubmit={submit}>
        <p className="small muted">Upload the base RFP and any corrigenda, addenda, or pre-bid replies. Every requirement is extracted and checked against the tender pages.</p>
        <FileField id="rfp" label="Base RFP" hint="PDF or Word" accept=".pdf,.docx,.doc,.odt,.rtf" files={rfp} onChange={setRfp} />
        <FileField id="amend" label="Amendments" hint="Corrigenda, addenda, pre-bid replies, extension notices" accept=".pdf,.html,.htm,.txt,.docx,.doc,.odt,.rtf" files={amend} onChange={setAmend} />
        <FileField id="other" label="Unsorted files (optional)" hint="Sorted automatically by filename and first page" accept=".pdf,.html,.htm,.txt,.docx,.doc,.odt,.rtf" files={other} onChange={setOther} />
        {error && <p className="banner bad" role="alert">{error}</p>}
        <div className="form-foot">
          <span className="small muted">Processed locally on VGIL infrastructure.</span>
          <button className="btn primary" type="submit" disabled={busy}>{busy ? 'Uploading…' : 'Extract and analyse'}</button>
        </div>
      </form>
    </Card>
  )
}

function ImportRubric({ onCreated }) {
  const [rubric, setRubric] = useState([])
  const [sources, setSources] = useState([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const submit = async (e) => {
    e.preventDefault()
    if (!rubric.length) { setError('Choose a rubric.json file.'); return }
    setBusy(true)
    setError('')
    const form = new FormData()
    form.append('rubric', rubric[0])
    sources.forEach((f) => form.append('sources', f))
    try {
      const r = await fetch(`${API}/jobs/import`, { method: 'POST', body: form })
      if (!r.ok) throw new Error(await errorText(r, 'The rubric could not be imported.'))
      const created = await r.json()
      onCreated?.()
      go(['jobs', created.job_id])
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Card title="Open an existing analysis" sub="Load a saved rubric.json">
      <form className="intake-form" onSubmit={submit}>
        <p className="small muted">Open a previously extracted rubric.json file alongside its source PDFs to review it in Tender Desk without re-running extraction.</p>
        <FileField id="rubric" label="rubric.json" hint="Structured analysis output" accept=".json,application/json" files={rubric} onChange={setRubric} multiple={false} />
        <FileField id="sources" label="Source tender files (optional)" hint="Attach the RFP and amendments to open cited pages" accept=".pdf,.html,.htm,.txt,.docx,.doc,.odt,.rtf" files={sources} onChange={setSources} />
        {error && <p className="banner bad" role="alert">{error}</p>}
        <div className="form-foot">
          <span />
          <button className="btn" type="submit" disabled={busy}>{busy ? 'Importing…' : 'Open analysis'}</button>
        </div>
      </form>
    </Card>
  )
}

function Fact({ label, children }) {
  return (
    <div className="tc-fact">
      <span className="tc-fact-label">{label}</span>
      <span className="tc-fact-value">{children}</span>
    </div>
  )
}

const RATE_TYPES = { item_rate: 'item rate', lump_sum: 'lump sum', rate_contract: 'rate contract', percentage_rate: 'percentage rate' }

// Rubrics fetched for the home cards, kept for the session (keyed by job id + last update) so going back to the
// pipeline does not refetch. Each entry: { key, view, display } or { key, failed: true, display }.
// display = LLMThing display text (short title / authority), null when absent (404) → full text is shown.
const viewCache = new Map()
const cacheKey = (j) => `${j.job_id}:${j.updated_at || ''}:${j.status}`

/** Everything a home card and the filters need, from the rubric's view model when it has arrived, else the job summary. */
function triage(job, entry) {
  const view = entry?.view || null
  const dl = view ? deadlineState(view.meta) : jobDeadline(job)
  const meta = view?.meta || {}
  const rate = RATE_TYPES[str(meta.contract_rate_type)] || ''
  const method = view?.overview.methodLine || job.method || ''
  const location = view ? (view.overview.location || '') : ''
  const fullTitle = job.title || (job.files?.map((f) => f.name).join(', ') || 'Tender')
  const short = tenderShort(entry?.display, fullTitle, job.authority)
  const workType = view ? view.overview.keywords.slice(0, 2).join(', ') : ''
  return {
    view,
    fullTitle,
    shortTitle: short.title,
    shortAuthority: short.authority,
    loading: !entry,
    failed: Boolean(entry?.failed),
    dl,
    closed: isClosed(dl, job.desk),
    value: str(meta.estimated_value) || job.estimated_value || '',
    method: [method, rate].filter(Boolean).join(', '),
    location,
    workType,
    points: view ? placePoints(view).all.length : null,
  }
}

function TenderCard({ job, info, isDiscarded = false }) {
  const badge = stageBadge(job.desk)
  const { dl } = info
  const titleText = info.shortTitle
  const authority = info.shortAuthority
  const decision = job.desk?.decision
  const openHref = href(['jobs', job.job_id, isDiscarded ? 'decision' : 'overview'])
  const notMet = job.desk?.criteria?.not_met || 0
  const valueHint = info.value ? amountHint(info.value) : ''
  const metaLine = [info.location, info.method, info.workType].filter(Boolean)
  const status = isDiscarded
    ? { label: 'No-bid', tone: 'bad', title: 'Marked No-bid' }
    : info.closed
      ? { label: 'Closed', tone: 'muted', title: `Submission deadline has passed. Desk stage stays “${badge.label}”.` }
      : { ...badge, title: 'Bid stage' }

  return (
    <article className={`tender-card ${isDiscarded ? 'is-discarded' : ''} ${info.closed && !isDiscarded ? 'is-closed' : ''}`} onClick={() => go(['jobs', job.job_id])}>
      <div className="tc-main">
        <div className="tc-head">
          <div className="tc-authority" title={job.authority || ''}>{authority || 'Authority not stated'}</div>
          <Chip tone={status.tone} title={status.title}>{status.label}</Chip>
        </div>
        <a className="tc-title" href={openHref} onClick={(e) => e.stopPropagation()} title={info.fullTitle}>
          {shortTitle(titleText, 160)}
        </a>
        {metaLine.length > 0 && <p className="tc-meta" title={metaLine.join(' · ')}>{metaLine.join(' · ')}</p>}
        {job.status === 'failed' && <p className="tc-meta tone-text-bad">Processing failed.</p>}
        {job.status === 'processing' && <p className="tc-meta">Still processing.</p>}

        {isDiscarded && (
          <div className="tc-reason">
            <span className="tc-reason-label">Why we are not bidding</span>
            <p>{decision?.reason || 'No reason recorded.'}</p>
            {(decision?.by || decision?.at) && (
              <span className="tc-reason-by">
                {[decision.by, decision.at && formatTimestamp(decision.at)].filter(Boolean).join(' · ')}
              </span>
            )}
          </div>
        )}
      </div>
      <div className="tc-facts">
        <Fact label="Deadline">
          {dl.value ? <span className="num tc-clamp">{dl.value}</span> : <span className="muted">Not stated</span>}
          {dl.known && <span className={`tc-countdown tone-text-${dl.tone}`}>{dl.text}</span>}
        </Fact>
        <Fact label="Est. value">
          {info.value
            ? <span className="num tc-clamp" title={`Estimated value: ${info.value}`}>{info.value}{valueHint && <span className="muted"> ({valueHint})</span>}</span>
            : <span className="muted" title="Estimated value not stated in the tender">Not stated</span>}
        </Fact>
        <Fact label="EMD">
          {job.emd ? <span className="num tc-clamp" title={job.emd}>{job.emd}</span> : <span className="muted">Not stated</span>}
        </Fact>
      </div>
      <div className="tc-foot">
        <span className="tc-foot-left">
          {info.points !== null && (
            <span className={info.points > 0 ? 'tc-points' : 'tc-points muted'}>
              {info.points > 0 ? `${info.points} ${info.points === 1 ? 'point' : 'points'} to check` : 'No points to check'}
            </span>
          )}
          {notMet > 0 && <span className="tone-text-bad">{notMet} not met</span>}
          <span className="tc-ref mono" title={job.reference_no ? `Reference: ${job.reference_no}` : ''}>{job.reference_no || ''}</span>
        </span>
        <a className="action-link tc-open" href={openHref} onClick={(e) => e.stopPropagation()}>
          {isDiscarded ? 'Review' : 'Open'} <Icon name="arrow" size={14} />
        </a>
      </div>
    </article>
  )
}

const WINDOWS = [
  { key: 'all', label: 'Any date' },
  { key: '7', label: 'Next 7 days', days: 7 },
  { key: '30', label: 'Next 30 days', days: 30 },
]

export default function Home({ view = 'pipeline', stageQuery = 'all', jobs: jobsProp = null, onRefreshJobs, config, onLegacy }) {
  const [localJobs, setLocalJobs] = useState(null)
  const [query, setQuery] = useState('')
  const [methodFilter, setMethodFilter] = useState('all')
  const [stageFilter, setStageFilter] = useState(stageQuery || 'all')

  useEffect(() => { setStageFilter(stageQuery || 'all') }, [stageQuery])
  useEffect(() => {
    if (onRefreshJobs) onRefreshJobs()
    else fetch(`${API}/jobs`).then((r) => (r.ok ? r.json() : [])).then(setLocalJobs).catch(() => setLocalJobs([]))
  }, [onRefreshJobs])

  const jobs = onRefreshJobs ? jobsProp : localJobs
  const [windowFilter, setWindowFilter] = useState('all')

  // Each tender's rubric → view model, fetched in parallel; cards render first from the job summary and
  // fill in as each arrives. A failed fetch leaves that card on its summary data.
  const [entries, setEntries] = useState(() => Object.fromEntries([...viewCache.entries()].map(([id, e]) => [id, e])))
  useEffect(() => {
    if (!jobs || view === 'new') return undefined
    let alive = true
    for (const j of jobs) {
      if (!['complete', 'incomplete'].includes(j.status)) continue
      const key = cacheKey(j)
      const cached = viewCache.get(j.job_id)
      let pending = cached?.key === key ? cached.promise : null
      if (!pending) {
        // display text is fetched alongside; 404 / error resolves to null and the card keeps the full text
        const displayP = fetchDisplay(j.job_id)
        pending = fetch(`${API}/jobs/${j.job_id}/rubric`)
          .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
          .then((data) => ({ key, view: buildView(data.rubric, data.job || j) }))
          .catch(() => ({ key, failed: true }))
          .then(async (entry) => {
            const display = await displayP
            rememberShortTitle(j.job_id, tenderShort(display, '', '').title)
            return { ...entry, display }
          })
        viewCache.set(j.job_id, { key, promise: pending })
      }
      pending.then((entry) => {
        viewCache.set(j.job_id, { ...entry, promise: pending })
        if (alive) setEntries((prev) => (prev[j.job_id] === entry ? prev : { ...prev, [j.job_id]: entry }))
      })
    }
    return () => { alive = false }
  }, [jobs, view])

  const { infoById, activeJobs, closedJobs, discardedJobs, stageCounts, methods } = useMemo(() => {
    const list = jobs || []
    const info = {}
    const active = []
    const closed = []
    const discarded = []
    const counts = Object.fromEntries(PIPELINE_STAGES.map((s) => [s.key, 0]))
    const methodSet = new Set()
    for (const j of list) {
      const e = entries[j.job_id]
      const ready = e && e.key === cacheKey(j) && (e.view || e.failed) ? e : null
      info[j.job_id] = triage(j, ready || (['complete', 'incomplete'].includes(j.status) ? null : { failed: true }))
      if (j.method) methodSet.add(j.method)
      const st = effectiveStage(j.desk)
      if (st === 'discarded') discarded.push(j)
      else if (info[j.job_id].closed) closed.push(j)
      else {
        active.push(j)
        counts[st] = (counts[st] || 0) + 1
      }
    }
    const days = (j) => info[j.job_id].dl.days
    active.sort((a, b) => (days(a) ?? 9e9) - (days(b) ?? 9e9))
    closed.sort((a, b) => (days(b) ?? -9e9) - (days(a) ?? -9e9))
    return { infoById: info, activeJobs: active, closedJobs: closed, discardedJobs: discarded, stageCounts: counts, methods: [...methodSet].sort() }
  }, [jobs, entries])

  const filtered = useMemo(() => {
    const pool = view === 'discarded' ? discardedJobs : stageFilter === 'closed' ? closedJobs : activeJobs
    const q = query.trim().toLowerCase()
    const win = WINDOWS.find((w) => w.key === windowFilter)
    return pool.filter((j) => {
      const info = infoById[j.job_id]
      if (view === 'pipeline' && !['all', 'closed'].includes(stageFilter) && effectiveStage(j.desk) !== stageFilter) return false
      if (methodFilter !== 'all' && j.method !== methodFilter) return false
      if (win?.days && view === 'pipeline' && stageFilter !== 'closed' && !(info.dl.known && info.dl.days >= 0 && info.dl.days <= win.days)) return false
      if (!q) return true
      return `${j.title || ''} ${info.shortTitle} ${j.authority || ''} ${info.shortAuthority} ${j.reference_no || ''} ${info.location} ${j.desk?.decision?.reason || ''}`.toLowerCase().includes(q)
    })
  }, [view, activeJobs, closedJobs, discardedJobs, infoById, stageFilter, methodFilter, windowFilter, query])

  // short titles from display text, once they arrive, for the tender list in the rail
  const railTitles = useMemo(() => new Map(Object.entries(entries)
    .map(([id, e]) => [id, tenderShort(e?.display, '', '').title]).filter(([, t]) => t)), [entries])
  const groups = useMemo(() => buildAppNav(jobs, { activeView: view, shortTitles: railTitles }), [jobs, view, railTitles])

  const pageTitle = view === 'discarded'
    ? 'Discarded tenders'
    : view === 'new'
      ? 'Add or import a tender'
      : 'Tender pipeline'

  const headerRight = (
    <>
      {config?.legacy_reports_enabled && (
        <button type="button" className="btn ghost small" onClick={onLegacy}>Legacy reports</button>
      )}
      {view !== 'new' && (
        <a className="btn primary" href="#/new"><Icon name="plus" size={15} />Add tender</a>
      )}
    </>
  )

  const stats = [
    { key: 'all', label: 'All active', count: activeJobs.length },
    ...PIPELINE_STAGES.map((s) => ({ key: s.key, label: s.label, count: stageCounts[s.key] || 0 })),
    { key: 'closed', label: 'Closed', count: closedJobs.length, title: 'Submission deadline passed before a bid went in. Not counted as active.' },
  ]
  const filtersOn = query || methodFilter !== 'all' || windowFilter !== 'all'

  return (
    <Shell groups={groups} eyebrow={view === 'discarded' ? 'Pipeline · No-bid' : view === 'new' ? 'Pipeline' : 'VGIL bid desk'} title={pageTitle} headerRight={headerRight}>
      {view === 'new' ? (
        <div className="section home-page">
          <Lead>Find a tender on TenderDetail and import it: its files are downloaded and the analysis starts on its own. You can also upload the files yourself.</Lead>
          <TenderChat onImported={onRefreshJobs} />
          <details className="intake-secondary">
            <summary><Icon name="chevron" size={14} />Upload files instead</summary>
            <p className="intake-secondary-note">For a tender that isn't on TenderDetail, or files you already have.</p>
            <div className="two-col intake-grid">
              <NewAnalysis onCreated={onRefreshJobs} />
              <ImportRubric onCreated={onRefreshJobs} />
            </div>
          </details>
        </div>
      ) : (
        <div className="section home-page">
          <Lead>
            {view === 'discarded'
              ? 'Tenders VGIL decided not to bid for, each with the reason recorded at the time. Open one to review it or move it back to screening.'
              : stageFilter === 'closed'
                ? 'Tenders whose submission deadline passed before a bid went in. Their bid stage is kept as it was.'
                : 'Every open tender VGIL is looking at, soonest submission deadline first.'}
          </Lead>

          {view === 'pipeline' && (
            <div className="stat-strip" role="tablist" aria-label="Pipeline stages">
              {stats.map((st) => (
                <button
                  key={st.key}
                  type="button"
                  role="tab"
                  aria-selected={stageFilter === st.key}
                  className={`stat-cell ${stageFilter === st.key ? 'active' : ''} ${st.count === 0 ? 'is-zero' : ''} ${st.key === 'closed' ? 'is-closed' : ''}`}
                  title={st.title}
                  onClick={() => setStageFilter(st.key)}
                >
                  <span className="stat-num num">{jobs === null ? '–' : st.count}</span>
                  <span className="stat-label">{st.label}</span>
                </button>
              ))}
            </div>
          )}

          <div className="home-toolbar">
            <label className="search-box">
              <Icon name="search" size={15} />
              <input
                type="search"
                placeholder={view === 'discarded' ? 'Search title, authority or reason' : 'Search title, authority, place or reference'}
                aria-label="Search tenders"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </label>
            {view === 'pipeline' && stageFilter !== 'closed' && (
              <div className="pill-row" role="group" aria-label="Filter by submission deadline">
                {WINDOWS.map((w) => (
                  <button key={w.key} type="button" className={`pill-toggle ${windowFilter === w.key ? 'on' : ''}`} aria-pressed={windowFilter === w.key} onClick={() => setWindowFilter(w.key)}>{w.label}</button>
                ))}
              </div>
            )}
            {methods.length > 1 && (
              <div className="pill-row" role="group" aria-label="Filter by evaluation method">
                <button type="button" className={`pill-toggle ${methodFilter === 'all' ? 'on' : ''}`} aria-pressed={methodFilter === 'all'} onClick={() => setMethodFilter('all')}>All methods</button>
                {methods.map((m) => (
                  <button key={m} type="button" className={`pill-toggle ${methodFilter === m ? 'on' : ''}`} aria-pressed={methodFilter === m} onClick={() => setMethodFilter(m)}>{m}</button>
                ))}
              </div>
            )}
          </div>

          <div className="result-count num">
            {jobs === null ? 'Loading…' : `${filtered.length} ${filtered.length === 1 ? 'tender' : 'tenders'}`}
            {view === 'pipeline' && stageFilter !== 'all' && jobs !== null && (
              <> in {stats.find((st) => st.key === stageFilter)?.label} · <button type="button" className="action-link" onClick={() => setStageFilter('all')}>Show all</button></>
            )}
          </div>

          {jobs === null ? (
            <div className="card"><div className="card-body"><p className="muted">Loading tenders…</p></div></div>
          ) : filtered.length === 0 ? (
            <Empty icon={view === 'discarded' ? 'checkCircle' : 'layers'}>
              {view === 'discarded'
                ? (query || methodFilter !== 'all' ? 'No discarded tenders match this search.' : 'No discarded tenders. A tender marked No-bid moves here with its reason.')
                : filtersOn || stageFilter !== 'all'
                  ? 'No tenders match these filters.'
                  : 'No tenders yet. Use Add tender to upload an RFP or open a saved analysis.'}
            </Empty>
          ) : (
            <div className="tender-grid">
              {filtered.map((j) => <TenderCard key={j.job_id} job={j} info={infoById[j.job_id]} isDiscarded={view === 'discarded'} />)}
            </div>
          )}
        </div>
      )}
    </Shell>
  )
}
