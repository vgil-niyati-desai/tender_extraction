import { useEffect, useState } from 'react'
import { go, href } from './lib/router.js'
import { Chip, Empty, Icon } from './components/ui.jsx'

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
    <form className="card upload-card" onSubmit={submit}>
      <h2><Icon name="upload" size={18} />Analyse a tender</h2>
      <p className="small muted">Upload the RFP and its amendments. Every requirement is extracted and checked word for word against the tender pages.</p>
      <FileField id="rfp" label="Base RFP" hint="PDF or Word" accept=".pdf,.docx,.doc,.odt,.rtf" files={rfp} onChange={setRfp} />
      <FileField id="amend" label="Amendments" hint="Corrigenda, addenda, pre-bid replies, extension notices · PDF, Word, HTML or TXT" accept=".pdf,.html,.htm,.txt,.docx,.doc,.odt,.rtf" files={amend} onChange={setAmend} />
      <FileField id="other" label="Unsorted files (optional)" hint="Sorted automatically by name and first page" accept=".pdf,.html,.htm,.txt,.docx,.doc,.odt,.rtf" files={other} onChange={setOther} />
      {error && <p className="error-banner" role="alert">{error}</p>}
      <div className="form-foot">
        <span className="small muted">Processed on this machine and the private LLMThing server only.</span>
        <button className="btn primary" type="submit" disabled={busy}>{busy ? 'Uploading…' : 'Extract and analyse'}</button>
      </div>
    </form>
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
    <form className="card upload-card" onSubmit={submit}>
      <h2><Icon name="file" size={18} />Open an existing rubric</h2>
      <p className="small muted">View a rubric.json produced earlier (for example by the command line or a benchmark run). No extraction is run.</p>
      <FileField id="rubric" label="rubric.json" hint="Output of the extraction" accept=".json,application/json" files={rubric} onChange={setRubric} multiple={false} />
      <FileField id="sources" label="Tender files (optional)" hint="Attach the RFP and amendments to open cited pages" accept=".pdf,.html,.htm,.txt,.docx,.doc,.odt,.rtf" files={sources} onChange={setSources} />
      {error && <p className="error-banner" role="alert">{error}</p>}
      <div className="form-foot"><span /><button className="btn" type="submit" disabled={busy}>{busy ? 'Importing…' : 'Open rubric'}</button></div>
    </form>
  )
}

const STATUS_TONE = { complete: 'ok', incomplete: 'danger', failed: 'danger', processing: 'accent', queued: 'neutral' }

function JobsList() {
  const [jobs, setJobs] = useState(null)
  const [query, setQuery] = useState('')
  useEffect(() => {
    fetch(`${API}/jobs`).then((r) => (r.ok ? r.json() : [])).then(setJobs).catch(() => setJobs([]))
  }, [])
  if (jobs === null) return <div className="card"><p className="muted">Loading tenders…</p></div>
  const q = query.trim().toLowerCase()
  const shown = jobs.filter((j) => !q || `${j.title} ${j.authority} ${j.reference_no} ${j.label}`.toLowerCase().includes(q))
  return (
    <section className="card jobs-card">
      <div className="jobs-head">
        <h2><Icon name="list" size={18} />Tenders</h2>
        {jobs.length > 3 && (
          <label className="search small-search"><Icon name="search" size={14} /><input type="search" placeholder="Filter" value={query} onChange={(e) => setQuery(e.target.value)} /></label>
        )}
      </div>
      {shown.length === 0 ? <Empty>No tenders yet. Upload a tender or open an existing rubric.</Empty> : (
        <div className="table-wrap"><table className="grid jobs">
          <thead><tr><th>Tender</th><th>Method</th><th className="r">Eligibility</th><th className="r">Technical</th><th className="r">Changes</th><th className="r">Review</th><th>Status</th></tr></thead>
          <tbody>{shown.map((j) => (
            <tr key={j.job_id} className="clickable" onClick={() => go(['jobs', j.job_id])}>
              <td><a href={href(['jobs', j.job_id])} onClick={(e) => e.stopPropagation()} className="job-title">{j.title || j.files.map((f) => f.name).join(', ') || 'Tender'}</a>
                <div className="small muted">{[j.authority, j.reference_no].filter(Boolean).join(' · ')}{j.imported && <> · imported {j.label}</>}</div></td>
              <td>{j.method || '—'}</td>
              <td className="r num">{j.counts?.pq ?? '—'}</td><td className="r num">{j.counts?.tq ?? '—'}</td>
              <td className="r num">{j.counts?.changes ?? '—'}</td><td className="r num">{j.counts?.review ?? '—'}</td>
              <td><Chip tone={STATUS_TONE[j.status] || 'neutral'}>{j.status}</Chip></td>
            </tr>
          ))}</tbody>
        </table></div>
      )}
    </section>
  )
}

export default function Home({ config, onLegacy }) {
  return (
    <div className="home">
      <div className="home-intro">
        <h1>Tender analysis</h1>
        <p className="muted">Eligibility, technical scoring, amendments and screening requirements extracted from a tender, each checked against the tender's own pages.</p>
        {config?.legacy_reports_enabled && <button type="button" className="btn ghost small" onClick={onLegacy}>Legacy reports</button>}
      </div>
      <JobsList />
      <div className="two-col">
        <NewAnalysis />
        <ImportRubric />
      </div>
    </div>
  )
}
