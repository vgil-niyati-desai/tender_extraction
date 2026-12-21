import { useEffect, useMemo, useState } from 'react'
import Shell from './Shell.jsx'
import { shortTitle } from './lib/adapter.js'
import { effectiveStage, formatTimestamp, PIPELINE_STAGES, stageBadge } from './lib/desk.js'
import { amountHint, countdown, dateKey } from './lib/format.js'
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

function NewAnalysis() {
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
      go(['jobs', (await r.json()).job_id])
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Card title="Analyse a tender" sub="Upload RFP and amendments">
      <form style={{ display: 'grid', gap: 12 }} onSubmit={submit}>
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

function ImportRubric() {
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
      go(['jobs', (await r.json()).job_id])
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Card title="Open an existing analysis" sub="Load a saved rubric.json">
      <form style={{ display: 'grid', gap: 12 }} onSubmit={submit}>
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

function TenderRow({ job, isDiscarded = false }) {
  const badge = stageBadge(job.desk)
  const cd = job.deadline ? countdown(job.deadline) : null
  const c = job.desk?.criteria || {}
  const checked = (c.meets || 0) + (c.not_met || 0) + (c.need_doc || 0)
  const blockers = (c.not_met || 0) + (c.need_doc || 0)
  const bidTotal = job.bid_stage_total || 0
  const emdHint = job.emd ? amountHint(job.emd) : ''
  const estHint = job.estimated_value ? amountHint(job.estimated_value) : ''
  const titleText = job.title ? shortTitle(job.title, 96) : (job.files?.map((f) => f.name).join(', ') || 'Tender')

  return (
    <article className="tender-card" onClick={() => go(['jobs', job.job_id])}>
      <div className="tc-main">
        <div className="tc-top">
          <Chip tone={badge.tone}>{badge.label}</Chip>
          {job.method && <Chip tone="info">{job.method}</Chip>}
          {job.status === 'incomplete' && <Chip tone="bad" icon="alert">Incomplete</Chip>}
          {job.status === 'failed' && <Chip tone="bad" icon="alert">Failed</Chip>}
          {job.status === 'processing' && <Chip tone="info">Processing</Chip>}
          {job.counts?.changes > 0 && <Chip tone="amend" icon="history">{job.counts.changes} changes</Chip>}
          {job.counts?.review > 0 && <Chip tone="warn" icon="flag">{job.counts.review} to review</Chip>}
        </div>
        <a
          className="tc-title"
          href={href(['jobs', job.job_id])}
          onClick={(e) => e.stopPropagation()}
          title={job.title || titleText}
        >
          {titleText}
        </a>
        <div className="tc-sub">
          {[job.authority, job.reference_no && `Ref. ${job.reference_no}`].filter(Boolean).join(' · ') || 'Authority not extracted'}
        </div>
        <div className="tc-facts">
          {job.deadline && (
            <span>Deadline: <strong className="num">{job.deadline}</strong></span>
          )}
          {job.emd && (
            <span>EMD: <strong className="num">{job.emd}</strong>{emdHint && <span className="muted"> ({emdHint})</span>}</span>
          )}
          {job.estimated_value && (
            <span>Est. value: <strong className="num">{job.estimated_value}</strong>{estHint && <span className="muted"> ({estHint})</span>}</span>
          )}
          {bidTotal > 0 && (
            <span>
              Eligibility: <strong className="num">{checked}/{bidTotal}</strong> checked
              {blockers > 0 && <span className="tone-text-bad"> · {blockers} blocker{blockers === 1 ? '' : 's'}</span>}
            </span>
          )}
        </div>
        {isDiscarded && job.desk?.decision?.reason && (
          <div className="tc-reason">
            <strong>No-bid reason:</strong> {job.desk.decision.reason}
            {job.desk.decision.by && (
              <span className="small"> — {job.desk.decision.by}{job.desk.decision.at ? `, ${formatTimestamp(job.desk.decision.at)}` : ''}</span>
            )}
          </div>
        )}
      </div>
      <div className="tc-side">
        {cd ? (
          <Chip tone={cd.tone} icon="clock">{cd.text}</Chip>
        ) : (
          <span className="small muted">{job.deadline ? 'Deadline noted' : 'No deadline'}</span>
        )}
        <a
          className="btn small"
          href={href(['jobs', job.job_id, isDiscarded ? 'decision' : 'overview'])}
          onClick={(e) => e.stopPropagation()}
        >
          {isDiscarded ? 'Review / Reopen' : 'Open'} <Icon name="arrow" size={13} />
        </a>
      </div>
    </article>
  )
}

export default function Home({ view = 'pipeline', stageQuery = 'all', config, onLegacy }) {
  const [jobs, setJobs] = useState(null)
  const [query, setQuery] = useState('')
  const [methodFilter, setMethodFilter] = useState('all')
  const [stageFilter, setStageFilter] = useState(stageQuery || 'all')

  useEffect(() => { setStageFilter(stageQuery || 'all') }, [stageQuery])
  useEffect(() => {
    fetch(`${API}/jobs`).then((r) => (r.ok ? r.json() : [])).then(setJobs).catch(() => setJobs([]))
  }, [])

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
    // Sort active tenders: upcoming deadlines soonest first, then undated/past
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

  const groups = [
    {
      label: 'Pipeline',
      items: [
        { key: 'pipeline', label: 'Active pipeline', short: 'Pipeline', icon: 'layers', href: '#/', active: view === 'pipeline', badge: activeJobs.length },
        {
          key: 'discarded', label: 'Discarded', short: 'Discarded', icon: 'xCircle', href: '#/discarded',
          active: view === 'discarded', badge: discardedJobs.length, badgeTone: discardedJobs.length > 0 ? 'bad' : 'muted',
        },
        { key: 'new', label: 'Add / import tender', short: 'Add', icon: 'plus', href: '#/new', active: view === 'new' },
      ],
    },
  ]

  const pageTitle = view === 'discarded'
    ? 'Discarded tenders'
    : view === 'new'
      ? 'Analyse or import a tender'
      : 'Tender pipeline'

  const headerRight = (
    <>
      {view !== 'new' && (
        <a className="btn primary small" href="#/new"><Icon name="plus" size={14} />Add tender</a>
      )}
      {config?.legacy_reports_enabled && (
        <button type="button" className="btn ghost small" onClick={onLegacy}>Legacy reports</button>
      )}
    </>
  )

  return (
    <Shell groups={groups} eyebrow="VGIL Bid Desk" title={pageTitle} headerRight={headerRight}>
      {view === 'new' ? (
        <div className="section">
          <Lead>Upload a new RFP package to extract eligibility, technical scoring and amendments, or open a saved rubric.</Lead>
          <div className="two-col">
            <NewAnalysis />
            <ImportRubric />
          </div>
        </div>
      ) : (
        <div className="section">
          <Lead>
            {view === 'discarded'
              ? 'Tenders marked No-bid, with the recorded reason for discarding each one. Open any tender to review or reopen it to screening.'
              : 'Track tenders from New through Screening, Bid / No-bid, Preparing, Submitted, and Result, sorted by upcoming submission deadline.'}
          </Lead>

          {view === 'pipeline' && (
            <div className="pipeline-strip" role="tablist" aria-label="Pipeline stages">
              <button
                type="button"
                role="tab"
                aria-selected={stageFilter === 'all'}
                className={`pipe-stage-btn ${stageFilter === 'all' ? 'active' : ''}`}
                onClick={() => setStageFilter('all')}
              >
                All active <span className="count">{activeJobs.length}</span>
              </button>
              {PIPELINE_STAGES.map((s) => (
                <button
                  key={s.key}
                  type="button"
                  role="tab"
                  aria-selected={stageFilter === s.key}
                  className={`pipe-stage-btn ${stageFilter === s.key ? 'active' : ''}`}
                  onClick={() => setStageFilter(s.key)}
                >
                  {s.label} <span className="count">{stageCounts[s.key] || 0}</span>
                </button>
              ))}
            </div>
          )}

          <div className="unified-toolbar">
            <label className="search-box">
              <Icon name="search" size={14} />
              <input
                type="search"
                placeholder={view === 'discarded' ? 'Search title, authority, or discard reason…' : 'Search title, authority, or reference…'}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </label>
            {methods.length > 1 && (
              <select
                className="select-box"
                aria-label="Filter by evaluation method"
                value={methodFilter}
                onChange={(e) => setMethodFilter(e.target.value)}
              >
                <option value="all">All methods</option>
                {methods.map((m) => <option key={m} value={m}>{m}</option>)}
              </select>
            )}
            <span className="spacer" />
            <span className="small muted num">
              {jobs === null ? 'Loading…' : `${filtered.length} ${filtered.length === 1 ? 'tender' : 'tenders'}`}
            </span>
          </div>

          {jobs === null ? (
            <div className="card"><div className="card-body"><p className="muted">Loading tenders…</p></div></div>
          ) : filtered.length === 0 ? (
            <Empty icon={view === 'discarded' ? 'checkCircle' : 'layers'}>
              {view === 'discarded'
                ? 'No discarded tenders yet. Tenders marked No-bid appear here with their reason.'
                : query || stageFilter !== 'all' || methodFilter !== 'all'
                  ? 'No tenders match these filters.'
                  : 'No tenders yet. Click “Add tender” to upload an RFP or open a saved analysis.'}
            </Empty>
          ) : (
            <div className="tender-list">
              {filtered.map((j) => <TenderRow key={j.job_id} job={j} isDiscarded={view === 'discarded'} />)}
            </div>
          )}
        </div>
      )}
    </Shell>
  )
}
