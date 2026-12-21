import { useEffect, useMemo, useState } from 'react'
import Shell from './Shell.jsx'
import { shortTitle } from './lib/adapter.js'
import { effectiveStage, formatTimestamp, PIPELINE_STAGES, stageBadge } from './lib/desk.js'
import { amountHint, countdown, dateKey } from './lib/format.js'
import { buildAppNav } from './lib/nav.js'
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

function TenderCard({ job, isDiscarded = false }) {
  const badge = stageBadge(job.desk)
  const cd = job.deadline ? countdown(job.deadline) : null
  const c = job.desk?.criteria || {}
  const checked = (c.meets || 0) + (c.not_met || 0) + (c.need_doc || 0)
  const blockers = (c.not_met || 0) + (c.need_doc || 0)
  const bidTotal = job.bid_stage_total || 0
  const estHint = job.estimated_value ? amountHint(job.estimated_value) : ''
  const titleText = job.title ? shortTitle(job.title, 140) : (job.files?.map((f) => f.name).join(', ') || 'Tender')
  const decision = job.desk?.decision
  const openHref = href(['jobs', job.job_id, isDiscarded ? 'decision' : 'overview'])

  const facts = [
    job.estimated_value && `Est. value ${job.estimated_value}${estHint ? ` (${estHint})` : ''}`,
    bidTotal > 0 && `Eligibility ${checked}/${bidTotal} checked${blockers > 0 ? ` · ${blockers} blocker${blockers === 1 ? '' : 's'}` : ''}`,
    job.counts?.changes > 0 && `${job.counts.changes} ${job.counts.changes === 1 ? 'amendment' : 'amendments'}`,
    job.counts?.review > 0 && `${job.counts.review} ${job.counts.review === 1 ? 'point' : 'points'} to check`,
  ].filter(Boolean)

  return (
    <article className={`tender-card ${isDiscarded ? 'is-discarded' : ''}`} onClick={() => go(['jobs', job.job_id])}>
      <div className="tc-main">
        <div className="tc-head">
          <div className="tc-authority" title={job.authority || ''}>{job.authority || 'Authority not stated'}</div>
          {job.method && <Chip tone="muted">{job.method}</Chip>}
        </div>
        <a
          className="tc-title"
          href={openHref}
          onClick={(e) => e.stopPropagation()}
          title={job.title || titleText}
        >
          {titleText}
        </a>
        {(facts.length > 0 || job.status === 'failed' || job.status === 'processing') && (
          <p className="tc-summary" title={facts.join(' · ')}>
            {job.status === 'failed' && <span className="tone-text-bad">Processing failed. </span>}
            {job.status === 'processing' && <span>Still processing. </span>}
            {facts.join(' · ')}
          </p>
        )}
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
          {job.deadline ? <span className="num">{job.deadline}</span> : <span className="muted">Not stated</span>}
          {cd && <span className={`tc-countdown tone-text-${cd.tone}`}>{cd.text}</span>}
        </Fact>
        <Fact label="EMD">
          {job.emd ? <span className="num tc-clamp">{job.emd}</span> : <span className="muted">Not stated</span>}
        </Fact>
        <Fact label="Stage"><Chip tone={badge.tone}>{badge.label}</Chip></Fact>
      </div>
      <div className="tc-foot">
        <span className="tc-ref mono" title={job.reference_no || ''}>{job.reference_no || 'No reference'}</span>
        <a className="tc-open" href={openHref} onClick={(e) => e.stopPropagation()}>
          {isDiscarded ? 'Review' : 'Open'} <Icon name="arrow" size={14} />
        </a>
      </div>
    </article>
  )
}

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

  const { activeJobs, discardedJobs, stageCounts, methods } = useMemo(() => {
    const list = jobs || []
    const active = []
    const discarded = []
    const counts = Object.fromEntries(PIPELINE_STAGES.map((s) => [s.key, 0]))
    const methodSet = new Set()
    for (const j of list) {
      if (j.method) methodSet.add(j.method)
      const st = effectiveStage(j.desk)
      if (st === 'discarded') discarded.push(j)
      else {
        active.push(j)
        counts[st] = (counts[st] || 0) + 1
      }
    }
    const sortKey = (j) => {
      const k = dateKey(String(j.deadline || ''))
      if (k === null) return 9e12
      const cd = countdown(j.deadline)
      return cd && cd.days < 0 ? 5e12 - cd.days : k
    }
    active.sort((a, b) => sortKey(a) - sortKey(b))
    return { activeJobs: active, discardedJobs: discarded, stageCounts: counts, methods: [...methodSet].sort() }
  }, [jobs])

  const filtered = useMemo(() => {
    const pool = view === 'discarded' ? discardedJobs : activeJobs
    const q = query.trim().toLowerCase()
    return pool.filter((j) => {
      if (view === 'pipeline' && stageFilter !== 'all' && effectiveStage(j.desk) !== stageFilter) return false
      if (methodFilter !== 'all' && j.method !== methodFilter) return false
      if (!q) return true
      return `${j.title || ''} ${j.authority || ''} ${j.reference_no || ''} ${j.desk?.decision?.reason || ''}`.toLowerCase().includes(q)
    })
  }, [view, activeJobs, discardedJobs, stageFilter, methodFilter, query])

  const groups = useMemo(() => buildAppNav(jobs, { activeView: view }), [jobs, view])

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
  ]

  return (
    <Shell groups={groups} eyebrow={view === 'discarded' ? 'Pipeline · No-bid' : view === 'new' ? 'Pipeline' : 'VGIL bid desk'} title={pageTitle} headerRight={headerRight}>
      {view === 'new' ? (
        <div className="section home-page">
          <Lead>Upload a new tender to have its eligibility, technical scoring and amendments read out, or open an analysis saved earlier.</Lead>
          <div className="two-col intake-grid">
            <NewAnalysis onCreated={onRefreshJobs} />
            <ImportRubric onCreated={onRefreshJobs} />
          </div>
        </div>
      ) : (
        <div className="section home-page">
          <Lead>
            {view === 'discarded'
              ? 'Tenders VGIL decided not to bid for, each with the reason recorded at the time. Open one to review it or move it back to screening.'
              : 'Every tender VGIL is looking at, from first read to result. Soonest submission deadline first.'}
          </Lead>

          {view === 'pipeline' && (
            <div className="stat-strip" role="tablist" aria-label="Pipeline stages">
              {stats.map((st) => (
                <button
                  key={st.key}
                  type="button"
                  role="tab"
                  aria-selected={stageFilter === st.key}
                  className={`stat-cell ${stageFilter === st.key ? 'active' : ''} ${st.count === 0 ? 'is-zero' : ''}`}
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
                placeholder={view === 'discarded' ? 'Search by title, authority or reason' : 'Search by title, authority or reference'}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </label>
            {methods.length > 1 && (
              <div className="pill-row" role="group" aria-label="Filter by evaluation method">
                <button type="button" className={`pill-toggle ${methodFilter === 'all' ? 'on' : ''}`} onClick={() => setMethodFilter('all')}>All</button>
                {methods.map((m) => (
                  <button key={m} type="button" className={`pill-toggle ${methodFilter === m ? 'on' : ''}`} onClick={() => setMethodFilter(m)}>{m}</button>
                ))}
              </div>
            )}
          </div>

          <div className="result-count num">
            {jobs === null ? 'Loading…' : `${filtered.length} ${filtered.length === 1 ? 'tender' : 'tenders'}`}
            {view === 'pipeline' && stageFilter !== 'all' && jobs !== null && (
              <> in {stats.find((st) => st.key === stageFilter)?.label} · <button type="button" className="link-btn" onClick={() => setStageFilter('all')}>Show all</button></>
            )}
          </div>

          {jobs === null ? (
            <div className="card"><div className="card-body"><p className="muted">Loading tenders…</p></div></div>
          ) : filtered.length === 0 ? (
            <Empty icon={view === 'discarded' ? 'checkCircle' : 'layers'}>
              {view === 'discarded'
                ? (query || methodFilter !== 'all' ? 'No discarded tenders match this search.' : 'No discarded tenders. A tender marked No-bid moves here with its reason.')
                : query || stageFilter !== 'all' || methodFilter !== 'all'
                  ? 'No tenders match these filters.'
                  : 'No tenders yet. Use Add tender to upload an RFP or open a saved analysis.'}
            </Empty>
          ) : (
            <div className="tender-grid">
              {filtered.map((j) => <TenderCard key={j.job_id} job={j} isDiscarded={view === 'discarded'} />)}
            </div>
          )}
        </div>
      )}
    </Shell>
  )
}
