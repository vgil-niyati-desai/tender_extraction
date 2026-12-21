import { useEffect, useState } from 'react'
import Analysis from './Analysis.jsx'
import { Chip, Icon } from './components/ui.jsx'

const API = '/api'
const TERMINAL = ['complete', 'incomplete', 'failed']
const STAGES = [
  ['queued', 'Queued'],
  ['classifying', 'Sorting RFP and amendment files'],
  ['reading_pages', 'Reading pages (typed text first, image pages with two readers)'],
  ['extracting_rubric', 'Extracting the evaluation rubric'],
  ['validating', 'Checking every row against the tender pages'],
  ['writing_report', 'Writing the report'],
]

function Progress({ job, onResume }) {
  const idx = STAGES.findIndex(([k]) => k === job.stage)
  const failed = job.status === 'failed'
  return (
    <div className="card progress-card">
      <a className="crumb" href="#/"><Icon name="home" size={13} />All tenders</a>
      <h1>{job.files.filter((f) => f.role === 'rfp' || f.label === 'rfp').map((f) => f.name).join(', ') || 'Tender'}</h1>
      <p className="muted small">Job {job.job_id.slice(0, 8)} · pages read {job.pages_done} / {job.pages_total}
        {job.pages_image_read > 0 && ` · ${job.pages_image_read} from the image`}{job.pages_failed > 0 && ` · ${job.pages_failed} unreadable`}
        {job.extraction_calls > 0 && ` · ${job.extraction_calls} extraction calls`}</p>
      <ol className="stage-list">
        {STAGES.map(([k, label], i) => (
          <li key={k} className={failed ? (i <= idx ? 'failed' : '') : i < idx ? 'done' : i === idx ? 'current' : ''}>
            <span className="stage-dot">{i < idx && !failed ? <Icon name="check" size={12} /> : i + 1}</span>{label}
          </li>
        ))}
      </ol>
      {!TERMINAL.includes(job.status) && <div className="progress-track"><span className="progress-indicator" /></div>}
      <ul className="plain small">
        {job.files.map((f) => <li key={f.name}>{f.name}: <strong>{f.role || f.label}</strong>{f.duplicate_of && <span className="muted"> — duplicate of {f.duplicate_of}, not used</span>}</li>)}
      </ul>
      {failed && (
        <>
          <p className="error-banner" role="alert">{job.error || job.error_code || 'Processing failed.'}</p>
          <button type="button" className="btn" onClick={onResume}>Run again</button>
        </>
      )}
      {job.issues?.length > 0 && <ul className="plain small warn-text">{job.issues.map((i) => <li key={i}>{i}</li>)}</ul>}
    </div>
  )
}

export default function JobPage({ jobId, section, focus, printAll }) {
  const [job, setJob] = useState(null)
  const [rubric, setRubric] = useState(null)
  const [error, setError] = useState('')
  const [poll, setPoll] = useState(0)

  useEffect(() => {
    let active = true
    let timer
    setError('')
    const tick = async () => {
      try {
        const r = await fetch(`${API}/jobs/${jobId}`)
        if (!r.ok) throw new Error(r.status === 404 ? 'This job does not exist (jobs are removed after their retention period).' : 'Could not read the job.')
        const body = await r.json()
        if (!active) return
        setJob(body)
        if (TERMINAL.includes(body.status)) {
          const v = await fetch(`${API}/jobs/${jobId}/rubric`)
          if (v.ok && active) {
            const data = await v.json()
            const listed = await fetch(`${API}/jobs`).then((x) => (x.ok ? x.json() : [])).catch(() => [])
            const summary = listed.find((j) => j.job_id === jobId)
            setJob({ ...data.job, imported: Boolean(summary?.imported), label: summary?.label || '' })
            setRubric(data.rubric)
          }
          return
        }
        timer = window.setTimeout(tick, 2000)
      } catch (e) {
        if (active) setError(e.message)
      }
    }
    tick()
    return () => { active = false; window.clearTimeout(timer) }
  }, [jobId, poll])

  const resume = async () => {
    const r = await fetch(`${API}/jobs/${jobId}/resume`, { method: 'POST' })
    if (r.ok) { setRubric(null); setJob(await r.json()); setPoll((p) => p + 1) }
  }

  if (error) return <div className="card"><a className="crumb" href="#/"><Icon name="home" size={13} />All tenders</a><p className="error-banner">{error}</p></div>
  if (!job) return <div className="card"><p className="muted">Loading…</p></div>
  if (!rubric) return <Progress job={job} onResume={resume} />
  return (
    <>
      {job.status === 'incomplete' && !job.imported && !printAll && (
        <div className="resume-bar"><Chip tone="danger">Incomplete</Chip><span className="small">{job.completeness_problem}</span>
          <button type="button" className="btn small" onClick={resume}>Run again</button></div>
      )}
      <Analysis jobId={jobId} job={job} rubric={rubric} section={section} focus={focus} printAll={printAll} />
    </>
  )
}
